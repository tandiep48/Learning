import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from entity.passage.entity import LessonPassage
from entity.passage.repository import PassageRepository
from entity.lesson_line.entity import LessonLine
from entity.passage_vocabulary.entity import PassageVocabulary
from entity.progress.repository import ProgressRepository
from entity.validation import hsk_level_variants


def _sqlite_session() -> Session:
    engine = create_engine("sqlite://")
    LessonPassage.__table__.create(engine)
    return Session(engine)


def test_prefix_matches_only_its_lesson_not_sibling_lessons():
    """Regression: the prefix underscores must be literal, not LIKE single-char
    wildcards. 'H1_2_' must not drag in H1_20_*, H1_21_* (same first digit)."""
    session = _sqlite_session()
    try:
        session.add_all(
            [
                LessonPassage(lesson_id="H1_2_1"),
                LessonPassage(lesson_id="H1_2_2"),
                # Sibling lessons the unescaped "_" wildcard used to swallow.
                LessonPassage(lesson_id="H1_20_1"),
                LessonPassage(lesson_id="H1_21_1"),
                LessonPassage(lesson_id="H1_1_1"),
            ]
        )
        session.commit()

        ids = PassageRepository(session).get_ids_by_prefix("H1_2_")
    finally:
        session.close()

    assert ids == ["H1_2_1", "H1_2_2"]


def test_hsk_level_variants_handles_both_hsk_and_h_prefixes():
    assert hsk_level_variants("HSK1") == ["HSK1", "H1"]
    assert hsk_level_variants("h1") == ["HSK1", "H1"]
    assert hsk_level_variants("7") == ["HSK7", "H7"]
    assert hsk_level_variants("") == []


def test_passage_and_picker_vocab_queries_match_both_hsk_and_h_levels():
    engine = create_engine("sqlite://")
    LessonPassage.__table__.create(engine)
    LessonLine.__table__.create(engine)
    # Create lesson_vocab_info directly without FK constraints for lightweight SQLite test.
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE lesson_vocab_info (lesson_id VARCHAR(100), word_id INTEGER, cn VARCHAR(100), PRIMARY KEY (lesson_id, word_id))"
        )
    session = Session(engine)
    try:
        session.add_all([
            LessonPassage(lesson_id="H1_2_1", hsk_level="HSK1"),
            LessonPassage(lesson_id="H1_16_1", hsk_level="H1"),
            LessonPassage(lesson_id="H7_1_1", hsk_level="H7"),
            PassageVocabulary(lesson_id="H1_2_1", word_id=1, cn="你"),
            PassageVocabulary(lesson_id="H1_2_1", word_id=2, cn="你"),  # Another sense.
            PassageVocabulary(lesson_id="H1_16_1", word_id=3, cn="早饭"),
            PassageVocabulary(lesson_id="H7_1_1", word_id=4, cn="高瞻远瞩"),
        ])
        session.commit()

        p_repo = PassageRepository(session)
        assert [r[0] for r in p_repo.get_summary("HSK1")] == ["H1_16_1", "H1_2_1"]
        assert [r[0] for r in p_repo.get_summary("H1")] == ["H1_16_1", "H1_2_1"]
        assert [r[0] for r in p_repo.get_summary("HSK7")] == ["H7_1_1"]

        items, total = p_repo.get_all(hsk_level="HSK1")
        assert total == 2
        assert {p.lesson_id for p in items} == {"H1_2_1", "H1_16_1"}

        prog_repo = ProgressRepository(session)
        assert prog_repo.get_passage_vocab_rows("HSK1") == [
            ("H1_16_1", "早饭"),
            ("H1_2_1", "你"),
        ]
        assert prog_repo.get_passage_vocab_words("H1_2_1") == ["你"]
        assert prog_repo.get_passage_vocab_rows("HSK7") == [("H7_1_1", "高瞻远瞩")]
    finally:
        session.close()
