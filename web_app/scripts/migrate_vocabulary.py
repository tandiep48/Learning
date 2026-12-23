"""Rebuild `vocabulary` from the clean CSV, drop the two tables it replaces, link each lesson
word to one sense, and set the HSK levels (steps 4 to 6 of vocabulary_cleaning_plan.md).

Everything runs in one transaction that is rolled back if any check fails. The tables are
locked while it runs, also without `--apply`, so use a copy for trials on a busy server.

    python scripts/migrate_vocabulary.py                  # run the checks, then roll back
    python scripts/migrate_vocabulary.py --apply NAME     # back up, migrate, commit

NAME must be the database that `.env` (or the DB_* variables) points at.

To undo it, drop the new foreign key and restore the backup. The corrected pinyin stays.

    psql NAME -c "ALTER TABLE lesson_vocab_info DROP CONSTRAINT fk_lesson_vocab_word"
    pg_restore --clean --if-exists --single-transaction -d NAME FILE
"""
import argparse
import os
import shutil
import subprocess
import sys
from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import (
    Integer, MetaData, Numeric, Table, delete, distinct, exists, func, inspect,
    insert, select, text, update,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from entity.vocabulary.levels import level_update  # noqa: E402
from scripts import clean_vocabulary as cv  # noqa: E402

STROKE_COLUMNS = {
    "zh": "VARCHAR(100)",
    "total_strokes_cn": "INTEGER", "total_strokes_zh": "INTEGER",
    "strokes_cn": "TEXT", "strokes_zh": "TEXT", "word_length": "INTEGER",
    "strokes_difficult_cn": "NUMERIC", "strokes_difficult_cn_norm": "NUMERIC",
    "strokes_difficult_zh": "NUMERIC", "strokes_difficult_zh_norm": "NUMERIC",
}
NEW_COLUMNS = STROKE_COLUMNS | {
    "semantic_difficulty": "NUMERIC", "semantic_tags": "TEXT",
    "freq": "NUMERIC", "pos": "VARCHAR(50)", "tags": "TEXT", "corpus_count": "INTEGER",
}
OLD_TABLES = ("sematic_diffculty", "chinese_stroke_info")
# Tables that store a word as text: its column, and the rest of the row's unique key.
LINKS = {
    "lesson_vocab_info": ("cn", ("lesson_id",)),
    "user_saved_word": ("cn", ("user_id", "lesson_id")),
    "learning_units": ("unique_word", ()),
    "vocab_trainer_record": ("word", ()),
}
FOREIGN_KEY_TABLES = {*OLD_TABLES, "lesson_vocab_info", "user_saved_word"}
PINYIN_TABLES = ("lesson_lines", "lesson_info")
# (lesson, line) -> wrong pinyin of 还, correct pinyin. Both tables store it.
PINYIN_FIXES = {
    ("H2_19_2", 4): ("yào hái wǒ", "yào huán wǒ"),
    ("H2_19_2", 5): ("xiànzài hái gěi", "xiànzài huán gěi"),
    ("H3_29_4", 4): ("tāmen huán gěi", "tāmen hái gěi"),
    ("H3_37_2", 2): ("wǎngwǎng huán pǔbiàn", "wǎngwǎng hái pǔbiàn"),
    ("H4_19_3", 4): ("xiǎng hái gěi", "xiǎng huán gěi"),
    ("H4_27_3", 4): ("hé hái shū", "hé huán shū"),
    ("H6_19_2", 3): ("xūyào hái duōshǎo", "xūyào huán duōshǎo"),
    ("H6_19_2", 4): ("qián hái shàng", "qián huán shàng"),
    ("H9_70_2", 3): ("rén hái qián", "rén huán qián"),
}


class MigrationError(Exception):
    """A check failed; nothing may be committed."""


def find_renames(source, clean, changes):
    """Old spelling -> new spelling, or None for a deleted word."""
    final = {row["id"]: row["cn"] for row in clean}
    removed = {c["id"]: c["after"] for c in changes if c["rule"] in ("merge", "delete")}
    words, targets = set(final.values()), defaultdict(set)
    for row in source:
        if row["cn"] not in words:
            target = row["id"]
            while target in removed:
                target = removed[target]
            targets[row["cn"]].add(final.get(target))
    if unclear := [cn for cn, found in targets.items() if len(found) > 1]:
        raise MigrationError(f"words with more than one new spelling: {unclear}")
    return {cn: found.pop() for cn, found in targets.items()}


def build_rows(clean, old, renames, next_id):
    """New `vocabulary` rows: the clean CSV, then the live words that are not in it.

    `old` maps each live word to its row, with the columns of the two old tables. Levels
    are left empty; they are set once the lessons are linked.
    """
    spellings = defaultdict(list)
    for cn in old:
        spellings[renames.get(cn, cn)].append(cn)
    rows = []
    for row in clean:
        live = [old[cn] for cn in sorted(spellings[row["cn"]], key=lambda cn: cn != row["cn"])]
        rows.append(row | {
            "hsk_level": None,
            "source": next((r["source"] for r in live if r["source"]), "dictionary"),
        })
    words = {row["cn"] for row in clean}
    kept = [row for cn, row in old.items() if cn not in words and cn not in renames]
    kept.sort(key=lambda row: row["id"])
    return rows + [row | {"id": next_id + n, "hsk_level": None} for n, row in enumerate(kept)]


def choose_senses(pairs, rows, review):
    """`(lesson_id, cn, word_id)` links for the live `(lesson_id, cn)` pairs.

    A word with one sense needs no decision. The others take the senses approved in
    `review`, which can also add a link that is not in `pairs`.
    """
    senses, chosen, problems = defaultdict(set), defaultdict(set), []
    for row in rows:
        senses[row["cn"]].add(row["id"])
    for row in review:
        pair, word_id = (row["lesson_id"], row["cn"]), int(row["word_id"])
        if row["approved"].strip().lower() != "yes":
            problems.append(f"{pair} is not approved")
        if word_id not in senses[row["cn"]]:
            problems.append(f"{pair}: {word_id} is not a sense of the word")
        if pair not in pairs and not row["added"]:
            problems.append(f"{pair} is reviewed but is not a lesson word")
        chosen[pair].add(word_id)
    for pair in pairs:
        if pair not in chosen:
            if len(senses[pair[1]]) != 1:
                problems.append(f"{pair} has {len(senses[pair[1]])} senses and no decision")
            chosen[pair] = senses[pair[1]]
    if problems:
        raise MigrationError("\n".join(sorted(problems)[:20]))
    return sorted((*pair, word_id) for pair, ids in chosen.items() for word_id in ids)


def typed(row, table):
    """Convert CSV text to the types of `table`; empty text becomes NULL."""
    kinds = {Integer: int, Numeric: Decimal}
    result = {}
    for column in table.columns:
        value = row.get(column.name)
        kind = next((k for t, k in kinds.items() if isinstance(column.type, t)), str)
        result[column.name] = None if value in (None, "") else kind(value)
    return result


def stroke_differences(old, new_rows, renames):
    """`(old word, columns)` for each word whose old stroke data no new sense has."""
    senses = defaultdict(list)
    for row in new_rows:
        senses[row["cn"]].append(row)
    for cn, row in old.items():
        candidates = [
            [c for c in STROKE_COLUMNS if row[c] is not None and row[c] != sense[c]]
            for sense in senses[renames.get(cn, cn)]
        ]
        if candidates and (columns := min(candidates, key=len)):
            yield cn, columns


def changed_on_purpose(source, changes):
    """`(word, column)` pairs that steps 1 to 3 changed; column None means the whole row."""
    words = {row["id"]: row["cn"] for row in source}
    whole = ("merge", "delete")
    return {
        (words[c["id"]], None if c["rule"] in whole or c["column"] == "cn" else c["column"])
        for c in changes
    }


def read_live(conn, tables):
    """Every live word with its semantic and stroke data."""
    vocabulary, semantic, stroke = (tables[n] for n in ("vocabulary", *OLD_TABLES))
    scores = defaultdict(set)
    for row in conn.execute(select(semantic)).mappings():
        scores[row["word_id"]].add((row["sematic_difficulty"], row["tags"]))
    if unclear := [word_id for word_id, values in scores.items() if len(values) > 1]:
        raise MigrationError(f"word ids with several semantic scores: {unclear[:20]}")
    strokes = {row["cn"]: row for row in conn.execute(select(stroke)).mappings()}
    old = {}
    for row in conn.execute(select(vocabulary)).mappings():
        ((difficulty, tags),) = scores.get(row["id"], {(None, None)})
        stroke_row = strokes.get(row["cn"], {})
        old[row["cn"]] = dict(row) | {c: stroke_row.get(c) for c in STROKE_COLUMNS} | {
            "semantic_difficulty": difficulty, "semantic_tags": tags,
        }
    return old


def change_schema(conn):
    """Drop what depends on `vocabulary.cn` being unique, then add the new columns."""
    inspector = inspect(conn)
    for table in inspector.get_table_names():
        for key in inspector.get_foreign_keys(table):
            if key["referred_table"] == "vocabulary":
                if table not in FOREIGN_KEY_TABLES:
                    raise MigrationError(f"unexpected foreign key {key['name']} on {table}")
                conn.execute(text(f'ALTER TABLE {table} DROP CONSTRAINT "{key["name"]}"'))
    for constraint in inspector.get_unique_constraints("vocabulary"):
        if constraint["column_names"] == ["cn"]:
            conn.execute(text(f'ALTER TABLE vocabulary DROP CONSTRAINT "{constraint["name"]}"'))
    added = ", ".join(f"ADD COLUMN {name} {kind}" for name, kind in NEW_COLUMNS.items())
    conn.execute(text(f"ALTER TABLE vocabulary {added}"))
    conn.execute(text("CREATE INDEX IF NOT EXISTS idx_vocab_cn ON vocabulary (cn)"))


def linked_words(conn, tables):
    return {
        name: set(conn.scalars(select(distinct(tables[name].c[column]))))
        for name, (column, _) in LINKS.items()
    }


def rename_links(conn, tables, renames, linked):
    """Move every stored word to its new spelling; returns the rows changed per table."""
    counts = {}
    for name, (column, key) in LINKS.items():
        used = {cn: renames[cn] for cn in linked[name] & renames.keys()}
        if deleted := [cn for cn, new in used.items() if new is None]:
            raise MigrationError(f"{name} uses deleted words: {deleted}")
        table = tables[name]
        counts[name] = 0
        for cn, new in used.items():
            if key:  # The row may already exist with the right spelling.
                twin = table.alias()
                conn.execute(delete(table).where(table.c[column] == cn, exists().where(
                    twin.c[column] == new, *(twin.c[k] == table.c[k] for k in key),
                )))
            counts[name] += conn.execute(
                update(table).where(table.c[column] == cn).values({column: new})
            ).rowcount
    return counts


def check(conn, tables, expected, old, renames, linked, allowed):
    """Compare the loaded table with the old ones; raises MigrationError on any problem."""
    vocabulary = tables["vocabulary"]
    rows = list(conn.execute(select(vocabulary)).mappings())
    words = {row["cn"] for row in rows}
    problems = []

    loaded = {row["id"]: dict(row) for row in rows}
    if loaded != {row["id"]: row for row in expected}:
        problems.append("the loaded rows differ from the prepared rows")
    required = (*STROKE_COLUMNS, "semantic_difficulty", "semantic_tags")
    if empty := sorted({row["cn"] for row in rows if any(row[c] is None for c in required)}):
        problems.append(f"{len(empty)} words without semantic or stroke data: {empty[:20]}")
    if lost := sorted({cn for cn in old if renames.get(cn, cn)} - {
        cn for cn in old if renames.get(cn, cn) in words
    }):
        problems.append(f"{len(lost)} live words are missing: {lost[:20]}")

    differences = list(stroke_differences(old, rows, renames))
    surprising = [
        (cn, columns) for cn, columns in differences
        if (cn, None) not in allowed and any((cn, column) not in allowed for column in columns)
    ]
    if surprising:
        problems.append(f"{len(surprising)} stroke values changed by mistake: {surprising[:20]}")

    for name, after in linked_words(conn, tables).items():
        known_before = {renames.get(cn, cn) for cn in linked[name] if cn in old}
        if missing := sorted((after | known_before) - words - (linked[name] - old.keys())):
            problems.append(f"{name} uses missing words: {missing[:20]}")
    if problems:
        raise MigrationError("\n".join(problems))
    return len(differences)


def link_lessons(conn, rows, review):
    """Give `lesson_vocab_info` a `word_id` and make it part of the key."""
    links = Table("lesson_vocab_info", MetaData(), autoload_with=conn)
    pairs = {tuple(pair) for pair in conn.execute(select(links.c.lesson_id, links.c.cn))}
    chosen = choose_senses(pairs, rows, review)
    inspector = inspect(conn)
    old_key = inspector.get_pk_constraint(links.name)["name"]
    # The key is (lesson_id, cn) in schema.sql, but an unused `id` in databases migrated from
    # `passage_vocabulary`. Those have a unique index on the pair, which two senses would break.
    for index in inspector.get_indexes(links.name):
        if index["unique"] and set(index["column_names"]) == {"lesson_id", "cn"}:
            conn.execute(text(f'DROP INDEX "{index["name"]}"'))
    conn.execute(text(
        f'ALTER TABLE lesson_vocab_info DROP CONSTRAINT "{old_key}", ADD COLUMN word_id INTEGER'
    ))
    conn.execute(text("TRUNCATE lesson_vocab_info"))
    links = Table("lesson_vocab_info", MetaData(), autoload_with=conn)
    conn.execute(insert(links), [
        {"lesson_id": lesson_id, "cn": cn, "word_id": word_id} for lesson_id, cn, word_id in chosen
    ])
    conn.execute(text("ALTER TABLE vocabulary ADD CONSTRAINT uq_vocab_id_cn UNIQUE (id, cn)"))
    conn.execute(text(
        "ALTER TABLE lesson_vocab_info ALTER COLUMN cn SET NOT NULL,"
        " ADD PRIMARY KEY (lesson_id, word_id),"
        " ADD CONSTRAINT fk_lesson_vocab_word FOREIGN KEY (word_id, cn)"
        " REFERENCES vocabulary(id, cn) ON DELETE CASCADE"
    ))
    conn.execute(text("CREATE INDEX idx_lesson_vocab_word ON lesson_vocab_info (word_id)"))
    return {
        "lesson words before": len(pairs),
        "lesson links after": len(chosen),
    }


def corrected(pinyin, wrong, right, where):
    if right in pinyin:
        return pinyin
    if pinyin.count(wrong) != 1:
        raise MigrationError(f"{where}: cannot find {wrong!r} in {pinyin!r}")
    return pinyin.replace(wrong, right)


def fix_pinyin(conn):
    """Correct the pinyin of 还 in both tables that store it; returns the lines changed."""
    lines, info = (Table(name, MetaData(), autoload_with=conn) for name in PINYIN_TABLES)
    changed = 0
    for (lesson_id, line_id), (wrong, right) in PINYIN_FIXES.items():
        line = (lines.c.lesson_id == lesson_id, lines.c.line_id == line_id)
        before = conn.scalar(select(lines.c.pinyin).where(*line)) or ""
        after = corrected(before, wrong, right, f"{lesson_id} line {line_id}")
        conn.execute(update(lines).where(*line).values(pinyin=after))
        changed += before != after

        lesson = info.c.lesson_id == lesson_id
        content = conn.scalar(select(info.c.content).where(lesson))
        entry = next(entry for entry in content["lines"] if entry["line_id"] == line_id)
        entry["pinyin"] = corrected(entry["pinyin"], wrong, right, f"content of {lesson_id}")
        conn.execute(update(info).where(lesson).values(content=content))
    return changed


def migrate(conn, source, clean, changes, review):
    """Run every step on `conn` without committing; returns a report."""
    conn.execute(text("SET LOCAL lock_timeout = '10s'"))
    names = ("vocabulary", *OLD_TABLES, *LINKS)
    conn.execute(text(f"LOCK TABLE {', '.join(names)} IN ACCESS EXCLUSIVE MODE"))
    metadata = MetaData()
    tables = {name: Table(name, metadata, autoload_with=conn) for name in names}
    before = {n: conn.scalar(select(func.count()).select_from(tables[n])) for n in LINKS}

    old, linked = read_live(conn, tables), linked_words(conn, tables)
    renames = {c: n for c, n in find_renames(source, clean, changes).items() if c in old}
    next_id = max(int(row["id"]) for row in source) + 1

    change_schema(conn)
    tables["vocabulary"] = vocabulary = Table("vocabulary", MetaData(), autoload_with=conn)
    rows = [typed(row, vocabulary) for row in build_rows(clean, old, renames, next_id)]
    conn.execute(text("TRUNCATE vocabulary"))
    conn.execute(insert(vocabulary), rows)
    last_id = max(row["id"] for row in rows)
    # Not setval(): a rollback does not undo it, so even a trial would move the live counter.
    sequence = conn.scalar(select(func.pg_get_serial_sequence("vocabulary", "id")))
    conn.execute(text(f"ALTER SEQUENCE {sequence} RESTART WITH {last_id + 1}"))
    renamed = rename_links(conn, tables, renames, linked)

    allowed = changed_on_purpose(source, changes)
    differences = check(conn, tables, rows, old, renames, linked, allowed)
    for name in OLD_TABLES:  # No CASCADE: an unexpected dependency must stop the migration.
        conn.execute(text(f"DROP TABLE {name}"))
    linked_report = link_lessons(conn, rows, review)
    levels = conn.execute(level_update()).rowcount
    pinyin = fix_pinyin(conn)
    return {
        "vocabulary rows before": len(old),
        "vocabulary rows after": len(rows),
        "live words kept that are not in the CSV": len(rows) - len(clean),
        "highest id": last_id,
        "words renamed or deleted": len(renames),
        "words whose stroke data changed on purpose": differences,
    } | {f"{n}: rows, renamed": f"{before[n]}, {renamed[n]}" for n in LINKS} | linked_report | {
        "senses with an HSK level": levels,
        "lines with corrected pinyin": pinyin,
    }


def back_up(url, folder, pg_dump):
    """Save every table the migration rebuilds; returns the file."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{url.database}_{datetime.now():%Y%m%d_%H%M%S}.dump"
    command = [
        pg_dump, "--format=custom", f"--file={path}", f"--host={url.host}",
        f"--port={url.port}", f"--username={url.username}", f"--dbname={url.database}",
        *(f"--table=public.{name}" for name in ("vocabulary", *OLD_TABLES, *LINKS)),
    ]
    environment = os.environ | {"PGPASSWORD": url.password or ""}
    if mode := url.query.get("sslmode"):
        environment["PGSSLMODE"] = mode
    subprocess.run(command, check=True, env=environment)
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder", type=Path, default=cv.DATA_DIR, help="folder of the CSVs")
    parser.add_argument("--apply", metavar="NAME", help="commit; NAME confirms the database")
    parser.add_argument("--pg-dump", default=shutil.which("pg_dump"), help="path of pg_dump")
    args = parser.parse_args(argv)

    from entity.database import engine

    print(f"database: {engine.url.database} on {engine.url.host}")
    if args.apply and args.apply != engine.url.database:
        parser.error(f"--apply {args.apply} does not match the connected database")
    if args.apply and not args.pg_dump:
        parser.error("pg_dump was not found; give its path with --pg-dump")
    if not inspect(engine).has_table(OLD_TABLES[0]):
        print("already migrated")
        return 0
    source, clean, changes = (
        cv.read_rows(args.folder / f"vocabulary_{name}.csv")
        for name in ("filled", "clean", "changes")
    )
    review = cv.read_rows(args.folder / "lesson_vocab_sense_review.csv")
    if args.apply:
        print(f"backup: {back_up(engine.url, args.folder / 'backups', args.pg_dump)}")

    with engine.connect() as conn:
        try:
            report = migrate(conn, source, clean, changes, review)
        except MigrationError as error:
            conn.rollback()
            print(f"FAILED, nothing changed:\n{error}")
            return 1
        for label, value in report.items():
            print(f"{label}: {value}")
        if not args.apply:
            conn.rollback()
            print("all checks passed; rolled back (use --apply to commit)")
            return 0
        conn.commit()
        conn.execute(text("ANALYZE vocabulary"))
        conn.commit()
    print("all checks passed; committed")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
