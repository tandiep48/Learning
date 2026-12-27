"""Importers against a stand-in session: which rows are added, changed or refused."""
import json
import os
import sys

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import entity.lesson_line.entity  # noqa: F401  (registers the mappers)
from entity.book.entity import Book
from entity.grammar_context.entity import GrammarContext
from entity.grammar_rule.entity import GrammarRule
from entity.lesson_line.entity import LessonLine
from entity.passage.entity import LessonPassage
from entity.translation.entity import Translation
from entity.vocabulary.entity import Vocabulary
from service.bulk_import.grammar_context_importer import GrammarContextImporter
from service.bulk_import.grammar_importer import GrammarImporter
from service.bulk_import.lesson_importer import LessonImporter
from service.bulk_import.simple_importers import TranslationImporter, VocabularyImporter


class Query(list):
    def filter(self, *_):
        return self

    order_by = filter

    def all(self):
        return list(self)


class Session:
    """Returns every stored row of a table; the importers narrow them down by key."""
    def __init__(self, *stored):
        self.stored, self.added = stored, []

    def query(self, target):
        if target is Book.book_code:
            return Query([("AML",)])
        return Query(row for row in self.stored if isinstance(row, target))

    def add(self, row):
        self.added.append(row)

    def add_all(self, rows):
        self.added.extend(rows)


def _run(importer, session, *cells):
    return importer.process(session, list(enumerate(cells, start=2)))


def _actions(outcomes):
    return [o.error or o.action for o in outcomes]


# ── vocabulary ─────────────────────────────────────────────────────────────
def _word(id_, cn, pinyin="p", **values):
    return Vocabulary(id=id_, cn=cn, pinyin=pinyin, **values)


def test_vocabulary_adds_updates_and_leaves_blanks_alone():
    known = _word(1, "好", meaning_en="good", meaning_vn="tốt")
    session = Session(known)
    outcomes = _run(VocabularyImporter(), session,
                    {"cn": "好", "pinyin": "", "meaning_en": "fine", "meaning_vn": ""},
                    {"cn": "人", "meaning_en": "person"})
    assert _actions(outcomes) == ["update", "new"]
    assert outcomes[0].changes == {"meaning_en": ["good", "fine"]}
    assert (known.meaning_vn, known.pinyin) == ("tốt", "p")
    assert [w.cn for w in session.added] == ["人"]


def test_vocabulary_word_with_several_meanings():
    a, b = _word(1, "长", "cháng"), _word(2, "长", "zhǎng")
    rows = [{"cn": "长", "meaning_en": "x"}, {"cn": "长", "pinyin": "zhǎng", "meaning_en": "grow"},
            {"cn": "长", "id": "1", "meaning_en": "long"}, {"cn": "长", "id": "9"}]
    actions = _actions(_run(VocabularyImporter(), Session(a, b), *rows))
    assert "Enter the id of one: 1, 2" in actions[0]
    assert actions[1:3] == ["update", "update"]
    assert "no word 长 with id 9" in actions[3]
    assert (a.meaning_en, b.meaning_en) == ("long", "grow")


def test_vocabulary_refuses_repeats_and_bad_cells():
    importer = VocabularyImporter()
    session = Session(_word(1, "好"))
    actions = _actions(_run(importer, session, {"cn": "人"}, {"cn": "人"}, {"cn": "好"},
                            {"cn": "好", "id": "1"}, {"cn": ""}, {"cn": "x" * 101},
                            {"cn": "好", "id": "1.5"}))
    assert actions[0] == "new" and actions[2] == "unchanged"
    assert actions[1] == "Same word as row 2." and actions[3] == "Same word as row 4."
    assert all("must be" in a or "required" in a for a in actions[4:])
    assert len(session.added) == 1


# ── translation ────────────────────────────────────────────────────────────
def test_translation():
    known = Translation(translation_id="H1_2_1", cn="好", vn="tốt")
    session = Session(known)
    actions = _actions(_run(TranslationImporter(), session,
                            {"translation_id": "H1_2_1", "en": "good"},
                            {"translation_id": "H1_2_2", "cn": "人"},
                            {"translation_id": "H1_2_3", "en": "no Chinese"},
                            {"translation_id": "H1_2_2", "cn": "人"},
                            {"translation_id": "lesson 1"}))
    assert actions[:2] == ["update", "new"]
    assert [known.cn, known.vn, known.en] == ["好", "tốt", "good"]
    assert "cn is required" in actions[2] and "row 3" in actions[3] and "H1_2_1" in actions[4]


# ── grammar ────────────────────────────────────────────────────────────────
def _rule(id_, grammar_id, vn, type_=1):
    return GrammarRule(id=id_, grammar_id=grammar_id, type=type_, passage_number=1,
                       vietnamese_content=vn, english_content=None)


def _cells(grammar_id, vn, **more):
    return {"grammar_id": grammar_id, "type": "1", "passage_number": "1",
            "vietnamese_content": vn, **more}


def _reading_order(session):
    return [(r.grammar_id, r.vietnamese_content) for r in [*session.stored, *session.added]]


def test_new_rule_lands_behind_its_own_part():
    session = Session(_rule(5, "H1-2-1", "a"), _rule(6, "H1-2-2", "b"), _rule(7, "H1-2-3", "c"))
    outcomes = _run(GrammarImporter(), session, _cells("H1-2-1", "new"), _cells("H1-2-1", "new 2"))
    assert _actions(outcomes) == ["new", "new"]
    assert _reading_order(session) == [("H1-2-1", "a"), ("H1-2-1", "new"), ("H1-2-1", "new 2"),
                                       ("H1-2-2", "b"), ("H1-2-3", "c")]
    assert [r.id for r in session.stored] == [5, 6, 7]


def test_new_part_goes_before_later_parts():
    session = Session(_rule(5, "H1-2-1", "a"), _rule(7, "H1-2-10", "c"))
    _run(GrammarImporter(), session, _cells("H1-2-2", "b"))
    assert [g for g, _ in _reading_order(session)] == ["H1-2-1", "H1-2-2", "H1-2-10"]


def test_grammar_update_by_id_and_repeat_upload():
    known = _rule(5, "H1-2-1", "a")
    session = Session(known)
    outcomes = _run(GrammarImporter(), session, _cells("H1-2-1", "a"),
                    {"id": "5", "grammar_id": "H1-2-1", "english_content": "A"},
                    {"id": "5", "grammar_id": "H1-2-1"}, {"id": "8", "grammar_id": "H1-2-1"})
    actions = _actions(outcomes)
    assert actions[:2] == ["unchanged", "update"]
    assert "Same id" in actions[2] and "no rule with id 8" in actions[3]
    assert (known.vietnamese_content, known.english_content) == ("a", "A")
    assert session.added == []


def test_grammar_refusals():
    actions = _actions(_run(GrammarImporter(), Session(), _cells("H1_2_1", "a"),
                            _cells("H1-2-1", ""), _cells("H1-2-1", "a", type=""),
                            _cells("H1-2-1", "a", type="6"), _cells("H1-2-1", "{bad", type="4")))
    for action, part in zip(actions, ("H1-2-1", "Enter", "type is", "1 to 5", "JSON")):
        assert part in action


# ── grammar context ────────────────────────────────────────────────────────
def _context(grammar_id, content):
    return GrammarContext(grammar_id=grammar_id, content_json=content)


def test_grammar_context_adds_and_updates():
    padding = "x" * 500
    known = _context("H1-2-1", {"a": padding, "b": "old"})
    same = _context("H1-2-2", {"a": 1, "b": 2})
    session = Session(known, same, _context("H1-2-3", None))
    outcomes = _run(GrammarContextImporter(), session,
                    {"grammar_id": "H1-2-1", "content_json": json.dumps({"a": padding, "b": "new"})},
                    {"grammar_id": "H1-2-2", "content_json": '{"b": 2, "a": 1}'},
                    {"grammar_id": "H1-2-3", "content_json": "[1]"},
                    {"grammar_id": "H1-2-4", "content_json": '{"grammar_id": "H1-2-4"}'})
    assert _actions(outcomes) == ["update", "unchanged", "update", "new"]
    old, new = outcomes[0].changes["content_json"]
    assert "old" in old and "new" in new and len(old) < 200
    assert outcomes[2].changes == {"content_json": [None, "[1]"]}
    assert known.content_json == {"a": padding, "b": "new"}
    assert [c.content_json for c in session.added] == [{"grammar_id": "H1-2-4"}]


def test_grammar_context_blank_content_keeps_the_current_one():
    known = _context("H1-2-1", {"a": 1})
    outcome, = _run(GrammarContextImporter(), Session(known), {"grammar_id": "H1-2-1"})
    assert outcome.action == "unchanged" and known.content_json == {"a": 1}


@pytest.mark.parametrize("cells,message", [
    ({"grammar_id": ""}, "is required"),
    ({"grammar_id": "x" * 51}, "50 characters"),
    ({"grammar_id": "NEW"}, "required for a new"),
    ({"grammar_id": "A", "content_json": '{"a": }'}, "at character 7"),
    ({"grammar_id": "A", "content_json": '{"a": NaN}'}, "not valid JSON"),
    ({"grammar_id": "A", "content_json": '{"a": 1e999}'}, "not valid JSON"),
    ({"grammar_id": "A", "content_json": "[" * 100_000}, "not valid JSON"),
    ({"grammar_id": "A", "content_json": "5"}, "object or list"),
    ({"grammar_id": "A", "content_json": '{"grammar_id": "B"}'}, "for grammar_id B, not A"),
    ({"grammar_id": "TWICE", "content_json": "{}"}, "several contexts"),
])
def test_grammar_context_refusals(cells, message):
    known = _context("A", {"a": 1})
    session = Session(known, _context("TWICE", {}), _context("TWICE", {}))
    outcome, = _run(GrammarContextImporter(), session, cells)
    assert message in outcome.error
    assert session.added == [] and known.content_json == {"a": 1}


def test_grammar_context_refuses_a_repeated_id():
    row = {"grammar_id": "N", "content_json": "{}"}
    actions = _actions(_run(GrammarContextImporter(), Session(), row, row))
    assert actions == ["new", "Same grammar_id as row 2."]


# ── lesson ─────────────────────────────────────────────────────────────────
def _lesson():
    return (LessonPassage(lesson_id="H1_2_1", hsk_level="HSK1", title_en="Old"),
            LessonLine(lesson_id="H1_2_1", line_id=1, content="你好！", tokens=["你", "好", "！"],
                       speaker="A", flag=0))


def test_new_lesson_with_lines_and_words():
    session = Session(_word(4, "好"))
    importer = LessonImporter()
    outcomes = _run(importer, session,
                    {"lesson_id": "H2_1_1", "title_en": "T", "line_id": "1", "content": "好！",
                     "tokens": "好|！", "words": "好"},
                    {"lesson_id": "H2_1_1", "line_id": "2", "content": "好", "words": "好#4"})
    assert _actions(outcomes) == ["new", "new"]
    lesson, first, second = session.added
    assert (lesson.hsk_level, lesson.title_en) == ("H2", "T")
    assert (first.tokens, first.flag, second.tokens) == (["好", "！"], 1, [])
    assert [(w.lesson_id, w.word_id) for w in importer._links] == [("H2_1_1", 4)]


def test_existing_lesson_changes_only_what_is_filled_in():
    lesson, line = _lesson()
    session = Session(lesson, line)
    outcomes = _run(LessonImporter(), session,
                    {"lesson_id": "H1_2_1", "hsk_level": "1", "title_en": "New"},
                    {"lesson_id": "H1_2_1", "line_id": "1", "pinyin": "nǐ hǎo"})
    assert outcomes[0].changes == {"title_en": ["Old", "New"]}
    assert outcomes[1].changes == {"pinyin": [None, "nǐ hǎo"]}
    assert (lesson.hsk_level, line.speaker, line.flag) == ("HSK1", "A", 0)
    assert session.added == []


@pytest.mark.parametrize("cells,message", [
    ({"lesson_id": "H1_2_1", "line_id": "1", "content": "再见"}, "enter its tokens again"),
    ({"lesson_id": "H1_2_1", "line_id": "1", "tokens": "再|见"}, "does not match"),
    ({"lesson_id": "H1_2_1", "line_id": "1", "tokens": '["a", 1]'}, "not a valid list"),
    ({"lesson_id": "H1_2_1", "line_id": "2", "pinyin": "x"}, "content is required"),
    ({"lesson_id": "H1_2_1", "pinyin": "x"}, "line_id is required"),
    ({"lesson_id": "H1_2_1", "words": "没有"}, "Import the word first"),
    ({"lesson_id": "H1_2_1", "words": "长"}, "长#1, 长#2"),
    ({"lesson_id": "H1_2_1", "hsk_level": "10"}, "1 to 9"),
    ({"lesson_id": "XYZ_1_1"}, "hsk_level or a book_code"),
    ({"lesson_id": "XYZ_1_1", "book_code": "XYZ"}, "no book XYZ"),
    ({"lesson_id": "bad id"}, "may only contain"),
])
def test_refused_lesson_rows_change_nothing(cells, message):
    lesson, line = _lesson()
    session = Session(lesson, line, _word(1, "长"), _word(2, "长"))
    before = (lesson.to_dict(), line.to_dict())
    outcome, = _run(LessonImporter(), session, {"title_en": "", **cells})
    assert message in outcome.error
    assert session.added == [] and (lesson.to_dict(), line.to_dict()) == before


def test_rows_of_a_lesson_must_agree():
    actions = _actions(_run(LessonImporter(), Session(*_lesson()),
                            {"lesson_id": "H1_2_1", "title_en": "X"},
                            {"lesson_id": "H1_2_1", "title_en": "Y"},
                            {"lesson_id": "AML_1_9", "title_en": "Z"}))
    assert actions[0] == "update" and "differs from row 2" in actions[1] and actions[2] == "new"
