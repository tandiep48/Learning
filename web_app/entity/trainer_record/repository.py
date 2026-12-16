"""
entity/trainer_record/repository.py
------------------------------------
Marks an HSK level's trainer answers (vocab_trainer_record and lesson_records) as
old data, across all learners.

The learner-facing reads of the same tables live in entity/record, and the
per-student reports in entity/student_progress.
"""

from sqlalchemy import exists, func, select, union, update
from sqlalchemy.orm import Session

from entity.passage_vocabulary.entity import PassageVocabulary
from entity.record.entity import LessonRecord, VocabRecord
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


class TrainerRecordRepository:
    """Cross-learner queries/mutations for the trainer-record tables."""

    def __init__(self, session: Session):
        self.session = session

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
