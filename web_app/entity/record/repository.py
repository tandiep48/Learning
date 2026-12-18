"""
entity/record/repository.py
-----------------------------
All database queries and mutations for the learner activity-record tables
(vocab_records, lesson_records, practice_record) using SQLAlchemy ORM.

No raw SQL strings — all queries go through the ORM session. Session
lifecycle (commit/rollback/remove) is owned by the service layer.
"""

from sqlalchemy import select, func, distinct, case, union_all, cast, insert, literal, BigInteger
from sqlalchemy.orm import Session

from entity.record.entity import VocabRecord, LessonRecord, PracticeRecord, live_records

# A single answer can't realistically take longer than this. Larger values are
# idle time (task left open in a background tab), so they're clamped before
# summing — otherwise one abandoned task inflates a day's total by hours.
PER_ANSWER_MS_CAP = 300_000  # 5 minutes


def learned_words(user_ids):
    """Subquery of (user_id, word) for every word the given users have fully learned:
    typing, listen and meaning all correct in round 1 on the last day they tried it."""
    successful_modes = func.count(
        distinct(case((VocabRecord.is_correct.is_(True), VocabRecord.mode)))
    ).label("successful_modes")
    attempt_date = func.date(VocabRecord.updated_at)
    daily_attempts = (
        select(
            VocabRecord.user_id,
            VocabRecord.word,
            successful_modes,
            func.row_number().over(
                partition_by=(VocabRecord.user_id, VocabRecord.word),
                order_by=attempt_date.desc(),
            ).label("rn"),
        )
        .where(
            VocabRecord.mode.in_(["typing", "listen", "meaning"]),
            VocabRecord.round_num == 1,
            VocabRecord.user_id.in_(user_ids),
            VocabRecord.is_old_data.is_(False),
        )
        .group_by(VocabRecord.user_id, VocabRecord.word, attempt_date)
        .subquery("daily_attempts")
    )
    return (
        select(daily_attempts.c.user_id, daily_attempts.c.word)
        .where(daily_attempts.c.rn == 1, daily_attempts.c.successful_modes == 3)
        .subquery("learned_words")
    )


class RecordRepository:
    """Encapsulates all queries/mutations for the activity-record tables."""

    def __init__(self, session: Session):
        self.session = session

    # ------------------------------------------------------------------
    # READ
    # ------------------------------------------------------------------

    def get_learned_words(self, user_id):
        """
        Words fully learned by the user (3 correct modes in round 1), latest
        mastery day per word only.
        """
        learned = learned_words([user_id])
        return [row[0] for row in self.session.execute(select(learned.c.word)).all()]

    def get_learned_words_last_3_days(self, user_id):
        """
        Cumulative running total of fully-learned words as of each of the 3
        most recent mastery days, oldest -> newest.
        """
        successful_modes = func.count(
            distinct(case((VocabRecord.is_correct.is_(True), VocabRecord.mode)))
        ).label("successful_modes")
        daily_attempts = (
            select(
                VocabRecord.word.label("word"),
                func.date(VocabRecord.updated_at).label("attempt_date"),
                successful_modes,
            )
            .where(
                VocabRecord.mode.in_(["typing", "listen", "meaning"]),
                VocabRecord.round_num == 1,
                *live_records(VocabRecord, user_id),
            )
            .group_by(VocabRecord.word, func.date(VocabRecord.updated_at))
            .cte("daily_attempts")
        )

        rn = func.row_number().over(
            partition_by=daily_attempts.c.word,
            order_by=daily_attempts.c.attempt_date.desc(),
        ).label("rn")
        ranked = select(
            daily_attempts.c.word,
            daily_attempts.c.attempt_date,
            daily_attempts.c.successful_modes,
            rn,
        ).subquery("ranked")
        mastery = (
            select(ranked.c.word, ranked.c.attempt_date.label("mastered_date"))
            .where(ranked.c.rn == 1, ranked.c.successful_modes == 3)
            .cte("mastery")
        )

        per_day = (
            select(mastery.c.mastered_date, func.count().label("new_count"))
            .group_by(mastery.c.mastered_date)
            .cte("per_day")
        )
        cumulative_count = func.sum(per_day.c.new_count).over(
            order_by=per_day.c.mastered_date
        ).label("cumulative_count")
        cumulative = select(per_day.c.mastered_date, cumulative_count).cte("cumulative")

        top3 = (
            select(cumulative.c.mastered_date, cumulative.c.cumulative_count)
            .order_by(cumulative.c.mastered_date.desc())
            .limit(3)
            .subquery("top3")
        )
        final = select(top3.c.mastered_date, top3.c.cumulative_count).order_by(
            top3.c.mastered_date.asc()
        )
        return self.session.execute(final).all()

    def get_time_learned_last_3_days(self, user_id):
        """
        (day, total_ms) for the 3 most recent active days (gaps skipped),
        summed across all three activity tables, oldest -> newest.
        """
        # Clamp each answer to PER_ANSWER_MS_CAP so idle gaps don't inflate the total.
        def _per_table(model):
            return select(
                func.date(model.updated_at).label("day"),
                func.least(
                    func.coalesce(model.response_time_ms, 0),
                    literal(PER_ANSWER_MS_CAP),
                ).label("ms"),
            ).where(*live_records(model, user_id))

        all_time = union_all(
            _per_table(VocabRecord),
            _per_table(LessonRecord),
            _per_table(PracticeRecord),
        ).subquery("all_time")

        total_ms = cast(
            func.coalesce(func.sum(all_time.c.ms), 0), BigInteger
        ).label("total_ms")
        per_day = (
            select(all_time.c.day, total_ms)
            .where(all_time.c.day.isnot(None))
            .group_by(all_time.c.day)
            .order_by(all_time.c.day.desc())
            .limit(3)
        )
        return sorted(self.session.execute(per_day).all(), key=lambda r: r[0])

    def _record_totals(self, model, user_id):
        """(count, total_response_time_ms) across one activity table for a user."""
        row = self.session.execute(
            select(
                func.count(),
                cast(func.coalesce(func.sum(model.response_time_ms), 0), BigInteger),
            ).where(*live_records(model, user_id))
        ).first()
        return (int(row[0] or 0), int(row[1] or 0))

    def get_vocab_record_totals(self, user_id):
        return self._record_totals(VocabRecord, user_id)

    def get_lesson_record_totals(self, user_id):
        return self._record_totals(LessonRecord, user_id)

    def get_practice_record_totals_by_category(self, user_id):
        """[(category, count, time_ms), ...] over practice_record for a user."""
        cat = func.coalesce(PracticeRecord.category, "practice")
        rows = self.session.execute(
            select(
                cat,
                func.count(),
                cast(func.coalesce(func.sum(PracticeRecord.response_time_ms), 0), BigInteger),
            )
            .where(PracticeRecord.user_id == user_id)
            .group_by(cat)
        ).all()
        return [(str(r[0]), int(r[1] or 0), int(r[2] or 0)) for r in rows]

    def has_vocab_history(self, user_id) -> bool:
        """True if the user has any vocab_records entries."""
        return self.session.execute(
            select(VocabRecord.id).where(*live_records(VocabRecord, user_id)).limit(1)
        ).first() is not None

    def get_lesson_progress_by_mode(self, user_id, passage_ids):
        """Per-mode attempt/correct/time totals over lesson_records for the given passages."""
        if not passage_ids:
            return []
        rows = self.session.execute(
            select(
                LessonRecord.mode,
                func.count().label("attempts"),
                func.coalesce(func.sum(case((LessonRecord.is_correct, 1), else_=0)), 0).label("correct"),
                cast(func.coalesce(func.sum(LessonRecord.response_time_ms), 0), BigInteger).label("time_ms"),
            )
            .where(*live_records(LessonRecord, user_id), LessonRecord.lesson_id.in_(passage_ids))
            .group_by(LessonRecord.mode)
            .order_by(LessonRecord.mode)
        ).all()
        return rows

    # ------------------------------------------------------------------
    # CREATE
    # ------------------------------------------------------------------

    def insert_vocab_record(self, user_id, session_id, mode, word, round_num, game_info,
                             user_answer, is_correct, response_time_ms, updated_at):
        self.session.execute(insert(VocabRecord).values(
            user_id=user_id,
            session_id=str(session_id),
            mode=mode,
            word=word,
            round_num=round_num,
            game_info=game_info,
            user_answer=user_answer,
            is_correct=is_correct,
            response_time_ms=response_time_ms,
            updated_at=updated_at,
        ))

    def insert_vocab_records_batch(self, user_id, session_id, records, updated_at):
        """Bulk-insert several vocab_trainer_record rows in one round-trip.

        `records` items are already-normalized dicts with keys: mode, word,
        round_num, game_info, user_answer, is_correct, response_time_ms.
        """
        if not records:
            return
        rows = [
            {
                "user_id": user_id,
                "session_id": str(session_id),
                "mode": r.get("mode"),
                "word": r.get("word"),
                "round_num": r.get("round_num", 1),
                "game_info": r.get("game_info"),
                "user_answer": r.get("user_answer"),
                "is_correct": r.get("is_correct"),
                "response_time_ms": r.get("response_time_ms", 0),
                "updated_at": updated_at,
            }
            for r in records
        ]
        self.session.execute(insert(VocabRecord), rows)  # multi-row insert

    def insert_lesson_record(self, user_id, session_id, passage_id, line_id, mode, game_info,
                              user_answer, is_correct, response_time_ms, updated_at):
        # lesson_records.game_info is TEXT — the JSON string is stored as-is.
        self.session.execute(insert(LessonRecord).values(
            user_id=user_id,
            session_id=str(session_id),
            lesson_id=passage_id,
            line_id=line_id,
            mode=mode,
            game_info=game_info,
            user_answer=user_answer,
            is_correct=is_correct,
            response_time_ms=response_time_ms,
            updated_at=updated_at,
        ))

    def insert_practice_record(self, user_id, session_id, hsk_level, lesson, question_no, skill,
                                question_type, user_answer, is_correct, response_time_ms=None,
                                category='practice'):
        self.session.execute(insert(PracticeRecord).values(
            user_id=user_id,
            session_id=str(session_id),
            hsk_level=hsk_level,
            lesson=str(lesson),
            question_no=question_no,
            skill=skill,
            question_type=question_type,
            user_answer=user_answer,
            is_correct=is_correct,
            response_time_ms=response_time_ms,
            category=category or 'practice',
        ))
