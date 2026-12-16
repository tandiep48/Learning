"""
entity/trainer_record/repository.py
------------------------------------
Admin queries over all learners' trainer answers (vocab_trainer_record and
lesson_records): activity over time, and marking a level's answers as old data.

The learner-facing reads of the same tables live in entity/record.
"""

from datetime import date, timedelta

from sqlalchemy import (
    BigInteger, Date, cast, exists, func, literal, select, union, union_all, update,
)
from sqlalchemy.orm import Session

from entity.passage_vocabulary.entity import PassageVocabulary
from entity.record.entity import LessonRecord, VocabRecord
from entity.record.repository import PER_ANSWER_MS_CAP
from entity.validation import hsk_level_variants
from entity.vocabulary.entity import Vocabulary

_HSK_LESSON_ID = r"^H[0-9]+_"


def _live_lesson_answers(level: int):
    return [
        LessonRecord.is_old_data.is_(False),
        LessonRecord.lesson_id.startswith(f"H{level}_", autoescape=True),
    ]


def _live_vocab_answers(level: int):
    """Vocab answers carry only the word, so its level comes from the lessons that
    teach it, or from the vocabulary table when no HSK lesson does."""
    taught = select(PassageVocabulary.cn).where(
        PassageVocabulary.lesson_id.startswith(f"H{level}_", autoescape=True)
    )
    untaught = select(Vocabulary.cn).where(
        Vocabulary.hsk_level.in_(hsk_level_variants(f"HSK{level}")),
        ~exists().where(
            PassageVocabulary.cn == Vocabulary.cn,
            PassageVocabulary.lesson_id.regexp_match(_HSK_LESSON_ID),
        ),
    )
    return [VocabRecord.is_old_data.is_(False), VocabRecord.word.in_(union(taught, untaught))]


def _answers(period: str, date_from: date, date_to: date, include_old: bool):
    """One row per vocab or lesson answer in the (inclusive) date range, tagged with
    the first day of the day/week/month it falls in."""
    def part(model, source):
        stmt = select(
            literal(source).label("source"),
            cast(func.date_trunc(period, model.updated_at), Date).label("bucket"),
            model.user_id.label("user_id"),
            model.is_correct.label("is_correct"),
            # Capped like the learner charts, so an idle tab doesn't count as study;
            # a few stored times are negative, which would subtract from the total.
            func.greatest(0, func.least(
                func.coalesce(model.response_time_ms, 0), literal(PER_ANSWER_MS_CAP)
            )).label("ms"),
        ).where(
            model.updated_at >= date_from,
            model.updated_at < date_to + timedelta(days=1),
        )
        return stmt if include_old else stmt.where(model.is_old_data.is_(False))

    return union_all(part(VocabRecord, "vocab"), part(LessonRecord, "lesson")).cte("answers")


def _measures(answers):
    return (
        func.count().filter(answers.c.source == "vocab").label("vocab_answers"),
        func.count().filter(answers.c.source == "lesson").label("lesson_answers"),
        func.count().filter(answers.c.is_correct.is_(True)).label("correct_answers"),
        cast(func.coalesce(func.sum(answers.c.ms), 0), BigInteger).label("study_ms"),
        func.count(answers.c.user_id.distinct()).label("active_learners"),
    )


class TrainerRecordRepository:
    """Cross-learner queries/mutations for the trainer-record tables."""

    def __init__(self, session: Session):
        self.session = session

    def get_activity(self, period: str, date_from: date, date_to: date, include_old: bool):
        """Activity measures per day/week/month, oldest first; empty buckets are absent."""
        answers = _answers(period, date_from, date_to, include_old)
        return self.session.execute(
            select(answers.c.bucket, *_measures(answers))
            .group_by(answers.c.bucket)
            .order_by(answers.c.bucket)
        ).mappings().all()

    def get_activity_totals(self, date_from: date, date_to: date, include_old: bool):
        """The same measures over the whole range. Learners are counted once, so this
        is not the sum of the buckets."""
        answers = _answers("day", date_from, date_to, include_old)
        return self.session.execute(select(*_measures(answers))).mappings().one()

    def count_live(self, level: int) -> dict:
        """How many current answers, from how many learners, belong to an HSK level."""
        vocab, lesson = _live_vocab_answers(level), _live_lesson_answers(level)

        def count(model, where):
            return self.session.execute(
                select(func.count()).select_from(model).where(*where)
            ).scalar() or 0

        learners = union(
            select(VocabRecord.user_id).where(*vocab),
            select(LessonRecord.user_id).where(*lesson),
        ).subquery()
        return {
            "vocab_records": count(VocabRecord, vocab),
            "lesson_records": count(LessonRecord, lesson),
            "learners": self.session.execute(
                select(func.count(learners.c.user_id))
            ).scalar() or 0,
        }

    def mark_old(self, level: int) -> dict:
        """Flag every current answer of an HSK level; returns the rows changed."""
        def mark(model, where):
            return self.session.execute(
                update(model).where(*where).values(is_old_data=True)
                .execution_options(synchronize_session=False)
            ).rowcount

        return {
            "vocab_records": mark(VocabRecord, _live_vocab_answers(level)),
            "lesson_records": mark(LessonRecord, _live_lesson_answers(level)),
        }
