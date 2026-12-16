"""
is_old_data: every learner query over the trainer records must skip marked rows,
and marking targets exactly one HSK level. Statements are compiled, not executed.
"""
import os
import sys
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from entity.learning.repository import LearningRepository
from entity.record.entity import LessonRecord, PracticeRecord, VocabRecord, live_records
from entity.record.repository import RecordRepository
from entity.trainer_record import service
from entity.trainer_record.repository import TrainerRecordRepository


def _sql(statement):
    return str(statement.compile(dialect=postgresql.dialect(),
                                 compile_kwargs={"literal_binds": True}))


def _executed(session):
    return [_sql(call.args[0]) for call in session.execute.call_args_list]


@pytest.mark.parametrize("repo_cls,method,args", [
    (RecordRepository, "get_learned_words", (1,)),
    (RecordRepository, "get_learned_words_last_3_days", (1,)),
    (RecordRepository, "get_vocab_record_totals", (1,)),
    (RecordRepository, "get_lesson_record_totals", (1,)),
    (RecordRepository, "has_vocab_history", (1,)),
    (RecordRepository, "get_lesson_progress_by_mode", (1, ["H1_1_1"])),
    (LearningRepository, "get_mastered_words_with_recency", (1,)),
    (LearningRepository, "get_mastered_words_total", (1,)),
    (LearningRepository, "get_mastered_words_rows", (1, 10, 0)),
    (LearningRepository, "get_unlearned_words", (1,)),
    (LearningRepository, "get_latest_attempt_at_for_words", (1, ["你"])),
    (LearningRepository, "get_hard_semantic_words_ordered", (1,)),
    (LearningRepository, "get_hard_stroke_words_ordered", (1,)),
])
def test_learner_queries_skip_old_data(repo_cls, method, args):
    session = MagicMock()
    session.execute.return_value.first.return_value = (0, 0)
    session.execute.return_value.scalar.return_value = 0
    getattr(repo_cls(session), method)(*args)
    (sql,) = _executed(session)
    assert "is_old_data IS false" in sql


def test_study_time_and_unsure_words_filter_every_scan():
    session = MagicMock()
    RecordRepository(session).get_time_learned_last_3_days(1)
    LearningRepository(session).get_unsure_words(1)
    time_sql, unsure_sql = _executed(session)
    assert time_sql.count("is_old_data IS false") == 2  # vocab + lesson, not practice
    assert unsure_sql.count("is_old_data IS false") == 2  # mastery status + response times


def test_live_records_leaves_practice_rows_unfiltered():
    assert len(live_records(VocabRecord, 1)) == 2
    assert len(live_records(LessonRecord, 1)) == 2
    assert len(live_records(PracticeRecord, 1)) == 1


def test_mark_old_targets_one_level():
    session = MagicMock()
    session.execute.return_value.rowcount = 3
    assert TrainerRecordRepository(session).mark_old(1) == {
        "vocab_records": 3, "lesson_records": 3,
    }
    vocab_sql, lesson_sql = _executed(session)
    assert vocab_sql.startswith("UPDATE vocab_trainer_record SET is_old_data=true")
    assert "'HSK1', 'H1'" in vocab_sql
    assert lesson_sql.startswith("UPDATE lesson_records SET is_old_data=true")
    # The underscore is escaped, so H1 never matches another prefix.
    assert "H1/_" in lesson_sql
    for sql in (vocab_sql, lesson_sql):
        assert "is_old_data IS false" in sql


def test_mark_old_data_rolls_back_and_raises_on_error():
    session = MagicMock()
    session.execute.side_effect = RuntimeError("db down")
    with patch.object(service, "SessionLocal", MagicMock(return_value=session)):
        with pytest.raises(RuntimeError):
            service.mark_old_data(1)
    session.rollback.assert_called_once()
    session.commit.assert_not_called()
