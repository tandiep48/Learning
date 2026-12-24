"""Clean the vocabulary CSV (steps 1 to 3 of vocabulary_cleaning_plan.md).

Reads `vocabulary_filled.csv` and never edits it. After the automatic rules it applies
the approved fixes in `vocabulary_overrides.csv`, if that file exists. Writes, next to it:
  vocabulary_changes.csv  every changed value and the rule that changed it
  vocabulary_review.csv   problems that need a person to decide
  vocabulary_clean.csv    the result, only when no problem is left
  vocabulary_draft.csv    the result while problems remain; do not load it

    python scripts/clean_vocabulary.py           # write the files
    python scripts/clean_vocabulary.py --check   # report only, exit 1 on problems
"""
import argparse
import csv
import json
import math
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[3]
SOURCE = DATA_DIR / "vocabulary_filled.csv"

RENAMED = {
    "py": "pinyin",
    "en": "meaning_en",
    "vn": "meaning_vn",
    "sematic_difficulty": "semantic_difficulty",
    "sematic_tags": "semantic_tags",
}
MEANINGS = ("meaning_en", "meaning_vn")
REQUIRED = ("cn", "pinyin", *MEANINGS)
SEMANTIC_TAGS = {"Abstract", "Action", "Emotion", "Grammar", "Object", "Sensory"}
POS_NAMES = {"Number": "Numeral", "Verb phrase": "Verb Phrase"}

# Highest raw stroke difficulty in the source; the `_norm` columns are relative to it.
STROKE_MAX = {"cn": 27.7832060318119, "zh": 38.7520432481958}

INVISIBLE = re.compile("[\u00ad\u200b-\u200f\u2028-\u202e\u2060\ufeff]")
ODD_SPACE = re.compile(r"[^\S ]")
CJK = re.compile("[\u3400-\u9fff]")
LEVEL_TAG = re.compile(r"h[1-7]")
READING = re.compile(r"([^\W\d_]+(?:[ /,]+[^\W\d_]+)*)\s*:\s*(?=\S)")
HEADER_ONLY = re.compile(r"[^\W\d_]+(?:[ /,]+[^\W\d_]+)*\s*:")
VIETNAMESE = re.compile("[ăđơưạảấầẩẫậắằẳẵặẹẻẽếềểễệỉịọỏốồổỗộớờởỡợụủứừửữựỳỵỷỹ]", re.I)
FULL_WIDTH = {"，": ", ", "；": "; ", "：": ": ", "。": ". ", "（": " (", "）": ") "}

OVERRIDE_COLUMNS = ("id", "action", "column", "new_value", "merge_into")
PROTECTED = {"id", "audio_key"}


def clean_text(value):
    value = INVISIBLE.sub("", unicodedata.normalize("NFC", value))
    return re.sub(" {2,}", " ", ODD_SPACE.sub(" ", value)).strip()


def widen_punctuation(value):
    """Full-width to normal punctuation. Text that quotes Chinese is left for review."""
    if CJK.search(value) or not any(mark in value for mark in FULL_WIDTH):
        return value
    for mark, plain in FULL_WIDTH.items():
        value = value.replace(mark, plain)
    value = re.sub(r"\s+([,;:.)])", r"\1", re.sub(r"\(\s+", "(", value))
    return re.sub(" {2,}", " ", value).strip()


def space_commas(value):
    value = re.sub(r"\s+,", ",", value)
    value = re.sub(r",{2,}", ",", value)
    # `1,000`, `,...` and a closing quote or bracket keep their comma as it is.
    return re.sub(r",(?=[^\s\d.…”’\"')])", ", ", value)


def strip_trailing_separator(value):
    return value.rstrip(" ,;，；")


def strip_reading(value, word):
    """Drop the Sino-Vietnamese reading before a meaning: `PHÚC: hạnh phúc`."""
    header = READING.match(value)
    if header and header[1][0].isupper():
        readings = re.split(r"\s*[/,]\s*", header[1])
        if all(len(reading.split()) == len(word) for reading in readings):
            return value[header.end():]
    return value


def clean_pos(value):
    return " / ".join(POS_NAMES.get(p, p) for p in (p.strip() for p in value.split("/")))


def clean_tags(value):
    tags = dict.fromkeys(tag.strip().lower() for tag in value.split(","))
    return ", ".join(tag for tag in tags if tag and not LEVEL_TAG.fullmatch(tag))


def clean_semantic_tags(value):
    """Drop tags such as `Adjective`, unless no real semantic tag would be left."""
    return ", ".join(tag for tag in value.split(", ") if tag in SEMANTIC_TAGS) or value


def clean_count(value):
    return str(int(float(value))) if value else ""


def stroke_columns(script, strokes):
    """All columns derived from one stroke list (`script` is `cn` or `zh`)."""
    mean_square = sum(n * n for n in strokes) / len(strokes)
    difficulty = math.sqrt(mean_square) * math.log(1 + len(strokes))
    return {
        f"strokes_{script}": json.dumps(strokes),
        f"total_strokes_{script}": str(sum(strokes)),
        f"strokes_difficult_{script}": f"{difficulty:.15g}",
        f"strokes_difficult_{script}_norm": f"{difficulty / STROKE_MAX[script]:.15g}",
    }


def kept_strokes(before, after, strokes):
    """Drop the stroke counts of the characters that cleaning removed."""
    kept, position = [], 0
    for char, count in zip(before, strokes, strict=True):
        if position < len(after) and char == after[position]:
            kept.append(count)
            position += 1
    if position != len(after):
        raise ValueError(f"cannot align strokes of {before!r} with {after!r}")
    return kept


def clean_row(source):
    """Return `(row, changes)`; a change is `(column, before, after, rule)`."""
    row = {RENAMED.get(column, column): value for column, value in source.items()}
    changes = []

    def apply(column, rule, value):
        if value != row[column]:
            changes.append((column, row[column], value, rule))
            row[column] = value

    words = {script: row[script] for script in STROKE_MAX}
    for column in row:
        if column != "audio_key":
            apply(column, "text", clean_text(row[column]))
    for column in MEANINGS:
        apply(column, "full_width", widen_punctuation(row[column]))
        apply(column, "comma_spacing", space_commas(row[column]))
        apply(column, "trailing_separator", strip_trailing_separator(row[column]))
    apply("meaning_vn", "reading", strip_reading(row["meaning_vn"], row["cn"]))
    apply("pos", "pos", clean_pos(row["pos"]))
    apply("tags", "tags", clean_tags(row["tags"]))
    apply("semantic_tags", "semantic_tags", clean_semantic_tags(row["semantic_tags"]))
    apply("corpus_count", "integer", clean_count(row["corpus_count"]))
    for script, before in words.items():
        if row[script] != before:
            strokes = kept_strokes(before, row[script], json.loads(row[f"strokes_{script}"]))
            for column, value in stroke_columns(script, strokes).items():
                apply(column, "strokes", value)
    apply("word_length", "strokes", str(len(row["cn"])))
    return row, changes


def stroke_counts(rows):
    """Stroke count of every character, as most rows of the file give it."""
    counts = defaultdict(Counter)
    for row in rows:
        for script in STROKE_MAX:
            for char, count in zip(row[script], json.loads(row[f"strokes_{script}"])):
                counts[char][count] += 1
    return {char: count.most_common(1)[0][0] for char, count in counts.items()}


def apply_overrides(rows, overrides):
    """Apply the approved fixes. Return `(rows left, changes)`, as `clean_row` logs them."""
    by_id = {row["id"]: row for row in rows}
    strokes = None
    changes, edited, removed = [], set(), {}

    def apply(row, column, value):
        if value != row[column]:
            changes.append((row["id"], row["cn"], column, row[column], value, "override"))
            row[column] = value

    for override in overrides:
        row, action, column = by_id.get(override["id"]), override["action"], override["column"]
        if row is None:
            raise ValueError(f"unknown id: {override}")
        if action in ("merge", "delete"):
            if row["id"] in removed or (action == "merge") != bool(override["merge_into"]):
                raise ValueError(f"bad {action}: {override}")
            removed[row["id"]] = override["merge_into"]
            changes.append((row["id"], row["cn"], "id", row["id"], override["merge_into"], action))
            continue
        if action != "edit" or column not in row or column in PROTECTED:
            raise ValueError(f"cannot apply: {override}")
        if (row["id"], column) in edited:
            raise ValueError(f"edited twice: {override}")
        edited.add((row["id"], column))
        if column in STROKE_MAX:
            strokes = strokes or stroke_counts(rows)
            unknown = [char for char in override["new_value"] if char not in strokes]
            if unknown:
                raise ValueError(f"no stroke count for {unknown}: {override}")
        apply(row, column, override["new_value"])
        if column in STROKE_MAX:
            counts = [strokes[char] for char in row[column]]
            for name, value in stroke_columns(column, counts).items():
                apply(row, name, value)
            apply(row, "word_length", str(len(row["cn"])))

    for row_id, target in removed.items():
        if target and (target not in by_id or target in removed):
            raise ValueError(f"{row_id} merges into {target}, which is not in the result")
        if any(edited_id == row_id for edited_id, _ in edited):
            raise ValueError(f"{row_id} is both edited and removed")
    return [row for row in rows if row["id"] not in removed], changes


def row_problems(row):
    """Yield `(column, problem)` for everything a rule cannot decide."""
    for column in REQUIRED:
        if not row[column]:
            yield column, "empty"
    for column in ("cn", "zh", "pinyin", *MEANINGS):
        if clean_text(row[column]) != row[column]:
            yield column, "hidden_character"
    for column in MEANINGS:
        value = row[column]
        if HEADER_ONLY.fullmatch(value):
            yield column, "reading_only"
        if value.count("(") != value.count(")"):
            yield column, "unclosed_bracket"
        if value != strip_trailing_separator(value):
            yield column, "trailing_separator"
        if CJK.search(value) and any(mark in value for mark in FULL_WIDTH):
            yield column, "chinese_in_meaning"
    if VIETNAMESE.search(row["meaning_en"]):
        yield "meaning_en", "vietnamese_in_english"
    if any(LEVEL_TAG.fullmatch(tag) for tag in row["tags"].split(", ")):
        yield "tags", "level_tag"
    if not set(row["semantic_tags"].split(", ")) <= SEMANTIC_TAGS:
        yield "semantic_tags", "unknown_semantic_tag"
    if row["word_length"] != str(len(row["cn"])):
        yield "word_length", "wrong_length"
    for script in STROKE_MAX:
        strokes = json.loads(row[f"strokes_{script}"])
        if len(strokes) != len(row[script]) or str(sum(strokes)) != row[f"total_strokes_{script}"]:
            yield f"strokes_{script}", "wrong_strokes"


def find_problems(rows):
    """All problems in the file as `(id, cn, column, value, problem)`."""
    problems, ids = [], Counter()
    entries, english = defaultdict(list), defaultdict(list)
    for row in rows:
        problems += [(row["id"], row["cn"], c, row[c], p) for c, p in row_problems(row)]
        ids[row["id"]] += 1
        entries[tuple(row[column] for column in REQUIRED)].append(row)
        english[row["cn"], row["meaning_en"].casefold()].append(row)
    problems += [(i, "", "id", i, "duplicate_id") for i, n in ids.items() if n > 1]
    duplicates = [same for same in entries.values() if len(same) > 1]
    # Exact duplicates are already in `duplicates`.
    unclear = [
        same for same in english.values()
        if len({(row["pinyin"], row["meaning_en"], row["meaning_vn"]) for row in same}) > 1
    ]
    for groups, column, problem in (
        (duplicates, "id", "duplicate_entry"),
        (unclear, "meaning_en", "same_english"),
    ):
        for same in groups:
            others = ", ".join(row["id"] for row in same)
            problems += [(row["id"], row["cn"], column, others, problem) for row in same]
    return problems


def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as file:
        return list(csv.DictReader(file))


def write_csv(path, header, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(header)
        writer.writerows(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--source", type=Path, default=SOURCE)
    parser.add_argument("--check", action="store_true", help="report without writing files")
    args = parser.parse_args(argv)

    rows, changes = [], []
    for source in read_rows(args.source):
        row, row_changes = clean_row(source)
        rows.append(row)
        changes += [(row["id"], row["cn"], *change) for change in row_changes]
    overrides = args.source.parent / "vocabulary_overrides.csv"
    if overrides.exists():
        rows, approved = apply_overrides(rows, read_rows(overrides))
        changes += approved
    problems = find_problems(rows)

    print(f"rows: {len(rows)}")
    for title, counts in (
        ("changes", Counter((c[5], c[2]) for c in changes)),
        ("problems", Counter((p[4], p[2]) for p in problems)),
    ):
        print(f"{title}: {counts.total()}")
        for (kind, column), count in sorted(counts.items()):
            print(f"  {kind:<22}{column:<26}{count}")
    if args.check:
        return 1 if problems else 0

    folder = args.source.parent
    result, stale = folder / "vocabulary_clean.csv", folder / "vocabulary_draft.csv"
    if problems:
        result, stale = stale, result
    stale.unlink(missing_ok=True)
    write_csv(result, rows[0], (row.values() for row in rows))
    write_csv(
        folder / "vocabulary_changes.csv",
        ("id", "cn", "column", "before", "after", "rule"),
        changes,
    )
    write_csv(
        folder / "vocabulary_review.csv",
        ("id", "cn", "column", "value", "problem"),
        problems,
    )
    print(f"wrote {result.name}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
