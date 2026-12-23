"""Turn approved proposals into overrides (steps 2 and 3 of vocabulary_cleaning_plan.md).

Reads `vocabulary_sense_review.csv`, then `vocabulary_row_review.csv`; for an id approved in
both, the later file counts. A word is approved when the `approved` column of any of its
rows says yes and none says no. The proposed columns are used as they stand in the file, so
a proposal can be corrected there first. Overrides of rows in neither file are kept.

    python scripts/approve_vocabulary_senses.py         # the words marked yes
    python scripts/approve_vocabulary_senses.py --all   # every word not marked no

Then run `clean_vocabulary.py` to apply them.
"""
import argparse
import sys
from collections import defaultdict
from pathlib import Path

sys.path.append(str(Path(__file__).resolve().parents[1]))

from scripts import clean_vocabulary as cv  # noqa: E402

REVIEWS = ("vocabulary_sense_review.csv", "vocabulary_row_review.csv")
# Proposal column -> vocabulary column. A review file may leave some of them out.
EDITABLE = {"new_cn": "cn"} | {
    column: column
    for column in ("pinyin", "zh", "pos", "meaning_en", "meaning_vn", "semantic_tags")
}
YES, NO = {"yes", "y", "x"}, {"no", "n"}


def is_approved(senses, approve_all=False):
    marks = {sense["approved"].strip().lower() for sense in senses}
    if unknown := marks - YES - NO - {""}:
        raise ValueError(f"{senses[0]['cn']}: approved must be yes, no or empty, not {unknown}")
    return not marks & NO and (approve_all or bool(marks & YES))


def word_overrides(senses, current):
    """Overrides for one word. `current` maps each id to its row after the automatic rules."""
    for sense in senses:
        row, action, target = current[sense["id"]], sense["action"], sense["merge_into"]
        if row["cn"] != sense["cn"]:
            raise ValueError(f"{sense['id']} is {row['cn']}, not {sense['cn']}")
        if action in ("merge", "delete"):
            # Two spellings of a word, such as `T 恤` and `T恤`, always share a character.
            if action == "merge" and not set(row["cn"]) & set(current.get(target, {}).get("cn", "")):
                raise ValueError(f"{sense['id']} merges into {target}, another word")
            yield (sense["id"], action, "", "", target if action == "merge" else "")
        elif action in ("keep", "edit"):
            for proposed, column in EDITABLE.items():
                if sense.get(proposed, row[column]) != row[column]:
                    yield (sense["id"], "edit", column, sense[proposed], "")
        else:
            raise ValueError(f"{sense['id']}: unknown action {action!r}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder", type=Path, default=cv.DATA_DIR)
    parser.add_argument("--all", action="store_true", help="approve every word not marked no")
    args = parser.parse_args(argv)

    reviews = [cv.read_rows(args.folder / n) for n in REVIEWS if (args.folder / n).exists()]
    needed = {sense[key] for review in reviews for sense in review for key in ("id", "merge_into")}
    current = {
        source["id"]: cv.clean_row(source)[0]
        for source in cv.read_rows(args.folder / "vocabulary_filled.csv")
        if source["id"] in needed
    }

    accepted = {}
    for name, review in zip(REVIEWS, reviews):
        words = defaultdict(list)
        for sense in review:
            words[sense["cn"]].append(sense)
        approved = [senses for senses in words.values() if is_approved(senses, args.all)]
        for senses in approved:
            accepted |= {sense["id"]: [] for sense in senses}
            for override in word_overrides(senses, current):
                accepted[override[0]].append(override)
        print(f"{name}: approved {len(approved)} of {len(words)} words")

    path = args.folder / "vocabulary_overrides.csv"
    reviewed = {sense["id"] for review in reviews for sense in review}
    overrides = [
        tuple(row[column] for column in cv.OVERRIDE_COLUMNS)
        for row in (cv.read_rows(path) if path.exists() else ())
        if row["id"] not in reviewed
    ]
    overrides += (override for row in accepted.values() for override in row)
    overrides.sort(key=lambda override: int(override[0]))
    cv.write_csv(path, cv.OVERRIDE_COLUMNS, overrides)
    print(f"wrote {len(overrides)} overrides")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
