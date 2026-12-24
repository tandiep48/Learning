"""Pure steps of scripts/migrate_vocabulary.py; no database is touched."""
import os
import sys
from decimal import Decimal

import pytest
from sqlalchemy import (
    Column, Integer, MetaData, Numeric, String, Table, create_engine, insert, select,
)
from sqlalchemy.engine import make_url

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from scripts import migrate_vocabulary as mv  # noqa: E402


def change(id, rule, column="id", after=""):
    return {"id": id, "column": column, "after": after, "rule": rule}


def live(id, cn, **values):
    return {"id": id, "cn": cn, "hsk_level": None, "source": "dictionary"} | values


def strokes(cn, **values):
    return {"cn": cn} | dict.fromkeys(mv.STROKE_COLUMNS, 1) | values


SOURCE = [
    {"id": "533", "cn": "自己"}, {"id": "17840", "cn": "自已"}, {"id": "16831", "cn": "争夺\xa0"},
    {"id": "15186", "cn": "芦兜"}, {"id": "70", "cn": "会"}, {"id": "29025", "cn": "会"},
]
CLEAN = [
    {"id": "533", "cn": "自己"}, {"id": "16831", "cn": "争夺"},
    {"id": "70", "cn": "会"}, {"id": "29025", "cn": "会"},
]
CHANGES = [change("17840", "merge", after="533"), change("15186", "delete")]
RENAMES = {"自已": "自己", "争夺\xa0": "争夺", "芦兜": None}


def test_renames_follow_merges_spelling_fixes_and_deletes():
    assert mv.find_renames(SOURCE, CLEAN, CHANGES) == RENAMES


def test_an_old_spelling_with_two_new_ones_is_refused():
    source = [{"id": "1", "cn": "x"}, {"id": "2", "cn": "x"}]
    clean = [{"id": "1", "cn": "a"}, {"id": "2", "cn": "b"}]
    with pytest.raises(mv.MigrationError, match="more than one new spelling"):
        mv.find_renames(source, clean, [])


def test_rows_keep_csv_ids_and_start_without_a_level():
    old = {row["cn"]: row for row in (
        live(900, "会", hsk_level="HSK1"), live(901, "自己"), live(902, "自已", hsk_level="HSK3"),
        live(70, "第六"), live(5, "朋友们"), live(903, "芦兜"),
    )}
    rows = mv.build_rows(CLEAN, old, RENAMES, 51931)
    assert [(row["id"], row["cn"], row["hsk_level"]) for row in rows] == [
        ("533", "自己", None), ("16831", "争夺", None),
        ("70", "会", None), ("29025", "会", None),
        (51931, "朋友们", None), (51932, "第六", None),
    ]
    assert {row["source"] for row in rows} == {"dictionary"}


def test_csv_text_is_converted_to_column_types():
    table = Table("t", MetaData(), Column("id", Integer), Column("freq", Numeric),
                  Column("cn", String), Column("source", String))
    assert mv.typed({"id": "7", "freq": "0.10", "cn": "你", "extra": "x"}, table) == {
        "id": 7, "freq": Decimal("0.10"), "cn": "你", "source": None,
    }


def test_stroke_differences_accept_any_sense_and_filled_gaps():
    old = {"发": strokes("发", zh="髮"), "近": strokes("近", zh=None), "自已": strokes("自已"),
           "吨": strokes("吨", word_length=2)}
    new = [strokes("发", zh="發"), strokes("发", zh="髮"), strokes("近"), strokes("自己"), strokes("吨")]
    assert list(mv.stroke_differences(old, new, RENAMES)) == [("吨", ["word_length"])]


def test_changes_on_purpose_name_the_old_spelling():
    changes = CHANGES + [change("70", "override", "zh"), change("16831", "text", "cn")]
    assert mv.changed_on_purpose(SOURCE, changes) == {
        ("自已", None), ("芦兜", None), ("会", "zh"), ("争夺\xa0", None),
    }


@pytest.fixture
def links():
    """The linked tables in memory, with the misspelled word in three of them."""
    metadata = MetaData()
    tables = {
        name: Table(name, metadata, *(Column(k, String) for k in key), Column(column, String))
        for name, (column, key) in mv.LINKS.items()
    }
    with create_engine("sqlite://").connect() as conn:
        metadata.create_all(conn)
        conn.execute(insert(tables["learning_units"]), [{"unique_word": "自已"}] * 2)
        conn.execute(insert(tables["user_saved_word"]), [
            {"user_id": "1", "lesson_id": "A", "cn": "自已"},
            {"user_id": "1", "lesson_id": "A", "cn": "自己"},
            {"user_id": "2", "lesson_id": "A", "cn": "自已"},
        ])
        yield conn, tables


def test_links_move_to_the_new_spelling_without_duplicates(links):
    conn, tables = links
    counts = mv.rename_links(conn, tables, RENAMES, mv.linked_words(conn, tables))
    assert counts == {"lesson_vocab_info": 0, "user_saved_word": 1,
                      "learning_units": 2, "vocab_trainer_record": 0}
    saved = tables["user_saved_word"]
    assert sorted(conn.execute(select(saved.c.user_id, saved.c.cn))) == [("1", "自己"), ("2", "自己")]


def test_a_link_to_a_deleted_word_is_refused(links):
    conn, tables = links
    with pytest.raises(mv.MigrationError, match="uses deleted words"):
        mv.rename_links(conn, tables, {"自已": None}, mv.linked_words(conn, tables))


def test_backup_covers_every_table_and_hides_the_password(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(mv.subprocess, "run", lambda command, **options: calls.append((command, options)))
    url = make_url("postgresql://me:secret@db:5433/words?sslmode=require")
    path = mv.back_up(url, tmp_path / "backups", "pg_dump")
    ((command, options),) = calls
    assert path.parent.is_dir() and path.name.startswith("words_")
    assert not any("secret" in part for part in command)
    assert options["env"]["PGPASSWORD"] == "secret" and options["env"]["PGSSLMODE"] == "require"
    assert options["check"] is True
    tables = {part.split("public.")[1] for part in command if part.startswith("--table")}
    assert tables == {"vocabulary", *mv.OLD_TABLES, *mv.LINKS}


def test_apply_needs_the_name_of_the_connected_database(monkeypatch, capsys):
    monkeypatch.setattr(mv, "migrate", lambda *args: pytest.fail("must not run"))
    with pytest.raises(SystemExit):
        mv.main(["--apply", "another_database", "--pg-dump", "pg_dump"])
    assert "does not match" in capsys.readouterr().err


ROWS = [{"id": 70, "cn": "会"}, {"id": 29025, "cn": "会"}, {"id": 468, "cn": "得"},
        {"id": 1218, "cn": "得"}, {"id": 533, "cn": "自己"}]


def review(lesson_id, cn, word_id, approved="yes", added=""):
    return {"lesson_id": lesson_id, "cn": cn, "word_id": str(word_id),
            "approved": approved, "added": added}


def test_lessons_take_the_only_sense_or_the_approved_ones():
    pairs = {("H1_17_1", "会"), ("H2_3_4", "得"), ("H1_3_1", "自己")}
    decisions = [review("H1_17_1", "会", 70), review("H2_3_4", "得", 1218),
                 review("H2_3_4", "得", 468), review("H1_20_1", "会", 29025, added="yes")]
    assert mv.choose_senses(pairs, ROWS, decisions) == [
        ("H1_17_1", "会", 70), ("H1_20_1", "会", 29025), ("H1_3_1", "自己", 533),
        ("H2_3_4", "得", 468), ("H2_3_4", "得", 1218),
    ]


@pytest.mark.parametrize("decisions, message", [
    ([], "has 2 senses and no decision"),
    ([review("H1_17_1", "会", 70, approved="")], "is not approved"),
    ([review("H1_17_1", "会", 70, approved="no")], "is not approved"),
    ([review("H1_17_1", "会", 533)], "533 is not a sense of the word"),
    ([review("H1_17_1", "会", 70), review("H9_9_9", "会", 70)], "is not a lesson word"),
])
def test_an_unclear_lesson_word_is_refused(decisions, message):
    with pytest.raises(mv.MigrationError, match=message):
        mv.choose_senses({("H1_17_1", "会")}, ROWS, decisions)


def test_a_lesson_word_without_a_row_is_refused():
    with pytest.raises(mv.MigrationError, match="has 0 senses"):
        mv.choose_senses({("H1_1_1", "没有")}, ROWS, [])


def test_pinyin_is_corrected_once_and_never_guessed():
    wrong, right = mv.PINYIN_FIXES["H4_19_3", 4]
    # The first 还 of this line really is hái.
    line = "qiánbāo hái zài zhuōzi shàng ， běnlái jīntiān xiǎng hái gěi nǐ de 。"
    fixed = mv.corrected(line, wrong, right, "line")
    assert fixed == "qiánbāo hái zài zhuōzi shàng ， běnlái jīntiān xiǎng huán gěi nǐ de 。"
    assert mv.corrected(fixed, wrong, right, "line") == fixed
    with pytest.raises(mv.MigrationError, match="cannot find"):
        mv.corrected("Nǐ hǎo", wrong, right, "line")
