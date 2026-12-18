"""
entity/student_progress/repository.py
--------------------------------------
Read-only queries behind the admin/analyst reports on students: who they are, what
they have learned and when they studied. Receives a session; never writes.
"""

from datetime import date, timedelta

from sqlalchemy import BigInteger, Date, DateTime, cast, false, func, literal, select, union_all
from sqlalchemy.orm import Session

from entity.competition.entity import (
    CompetitionRoom, CompetitionScore, CompetitionSession, CompetitionVocabAnswer,
)
from entity.passage.entity import LessonPassage
from entity.passage_vocabulary.entity import PassageVocabulary
from entity.record.entity import LessonRecord, PracticeRecord, VocabRecord, live_records
from entity.record.repository import PER_ANSWER_MS_CAP, learned_words
from entity.role.service import DEFAULT_ROLE
from entity.user.entity import User
from entity.user_lesson_milestone.entity import UserLessonMilestone
from entity.user_lesson_part_progress.entity import UserLessonPartProgress

ACTIVITY_SOURCES = ("vocab", "lesson", "practice", "competition")

_TIMESTAMP = DateTime(timezone=True)


def _capped_ms(column):
    """Capped like the learner charts, so an idle tab doesn't count as study; a few
    stored times are negative, which would subtract from a total."""
    return func.greatest(
        0, func.least(func.coalesce(column, 0), literal(PER_ANSWER_MS_CAP))
    )


def _study_ms(ms):
    return cast(func.coalesce(func.sum(ms), 0), BigInteger).label("study_ms")


def _tally(model):
    return (
        func.count().label("answers"),
        func.count().filter(model.is_correct.is_(True)).label("correct"),
        _study_ms(_capped_ms(model.response_time_ms)),
    )


def _answers(user_ids):
    """One row per answer the users gave anywhere in the app."""
    def part(source, model, at):
        return select(
            literal(source).label("source"),
            model.user_id.label("user_id"),
            # lesson_records stores its time without a zone; the others have one.
            cast(at, _TIMESTAMP).label("at"),
            model.is_correct.label("is_correct"),
            _capped_ms(model.response_time_ms).label("ms"),
            (model.is_old_data if hasattr(model, "is_old_data") else false()).label("is_old"),
        ).where(model.user_id.in_(user_ids))

    return union_all(
        part("vocab", VocabRecord, VocabRecord.updated_at),
        part("lesson", LessonRecord, LessonRecord.updated_at),
        part("practice", PracticeRecord, PracticeRecord.updated_at),
        part("competition", CompetitionVocabAnswer, CompetitionVocabAnswer.submitted_at),
    ).cte("answers")


class StudentProgressRepository:
    """Encapsulates all student-progress reads."""

    def __init__(self, session: Session):
        self.session = session

    def _rows(self, stmt):
        return self.session.execute(stmt).mappings().all()

    # ------------------------------------------------------------------
    # Students
    # ------------------------------------------------------------------

    def list_students(self, page: int, page_size: int, search: str | None):
        """(students on the page, total) by username. Accounts with another role are
        never listed."""
        where = [User.role == DEFAULT_ROLE]
        if search:
            where.append(User.username.icontains(search, autoescape=True))
        total = self.session.execute(select(func.count(User.id)).where(*where)).scalar() or 0
        rows = self._rows(
            select(User.id, User.username, User.level).where(*where)
            .order_by(func.lower(User.username), User.id)
            .offset((page - 1) * page_size).limit(page_size)
        )
        return rows, total

    def get_student(self, user_id: int):
        """The student, or None when the id is unknown or has another role."""
        return self.session.execute(
            select(User.id, User.username, User.level)
            .where(User.id == user_id, User.role == DEFAULT_ROLE)
        ).mappings().first()

    def get_summaries(self, user_ids) -> dict:
        """{user_id: key numbers}. Old data is left out, except that last_active_at is
        about when they studied, not about what still counts."""
        answers = _answers(user_ids)
        live = answers.c.is_old.is_(False)
        activity = select(
            answers.c.user_id,
            func.max(answers.c.at).label("last_active_at"),
            func.count(cast(answers.c.at, Date).distinct()).filter(live).label("active_days"),
            cast(func.sum(answers.c.ms).filter(live), BigInteger).label("study_ms"),
        ).group_by(answers.c.user_id).subquery()

        learned = learned_words(user_ids)
        words = select(
            learned.c.user_id, func.count().label("words_learned")
        ).group_by(learned.c.user_id).subquery()

        progress = UserLessonPartProgress
        lessons = select(
            progress.user_id, func.count(progress.lesson_trainer_completed_at).label("lessons_done")
        ).where(progress.user_id.in_(user_ids)).group_by(progress.user_id).subquery()

        rows = self._rows(
            select(
                User.id,
                activity.c.last_active_at,
                func.coalesce(activity.c.active_days, 0).label("active_days"),
                func.coalesce(activity.c.study_ms, 0).label("study_ms"),
                func.coalesce(words.c.words_learned, 0).label("words_learned"),
                func.coalesce(lessons.c.lessons_done, 0).label("lessons_done"),
            )
            .outerjoin(activity, activity.c.user_id == User.id)
            .outerjoin(words, words.c.user_id == User.id)
            .outerjoin(lessons, lessons.c.user_id == User.id)
            .where(User.id.in_(user_ids))
        )
        return {row["id"]: row for row in rows}

    # ------------------------------------------------------------------
    # Activity over time
    # ------------------------------------------------------------------

    def get_activity(self, user_id: int, period: str, date_from: date, date_to: date,
                     include_old: bool):
        """Answers per source and study time per day/week/month, oldest first; empty
        buckets are absent."""
        answers = _answers([user_id])
        bucket = cast(func.date_trunc(period, answers.c.at), Date).label("bucket")
        stmt = select(
            bucket,
            *(func.count().filter(answers.c.source == source).label(source)
              for source in ACTIVITY_SOURCES),
            func.count().filter(answers.c.is_correct.is_(True)).label("correct"),
            _study_ms(answers.c.ms),
            func.count(cast(answers.c.at, Date).distinct()).label("active_days"),
        ).where(
            answers.c.at >= date_from,
            answers.c.at < date_to + timedelta(days=1),
        ).group_by(bucket).order_by(bucket)
        if not include_old:
            stmt = stmt.where(answers.c.is_old.is_(False))
        return self._rows(stmt)

    # ------------------------------------------------------------------
    # Results per area
    # ------------------------------------------------------------------

    def get_trainer_modes(self, model, user_id: int):
        """Results per mode of the vocab or lesson trainer (VocabRecord/LessonRecord)."""
        return self._rows(
            select(model.mode, *_tally(model))
            .where(*live_records(model, user_id))
            .group_by(model.mode).order_by(model.mode)
        )

    def get_practice_results(self, user_id: int):
        category = func.coalesce(PracticeRecord.category, "practice").label("category")
        skill = func.coalesce(PracticeRecord.skill, "unknown").label("skill")
        return self._rows(
            select(category, skill, *_tally(PracticeRecord))
            .where(PracticeRecord.user_id == user_id)
            .group_by(category, skill).order_by(category, skill)
        )

    def get_competition_games(self, user_id: int):
        """Every ranked game the student scored in, newest first."""
        score = CompetitionScore
        mine = select(score.session_id).where(score.user_id == user_id)
        players = (
            select(score.session_id, func.count().label("players"))
            .where(score.session_id.in_(mine))
            .group_by(score.session_id).subquery()
        )
        return self._rows(
            select(
                score.session_id,
                CompetitionSession.finished_at,
                CompetitionRoom.category,
                CompetitionRoom.level,
                score.total_points.label("points"),
                score.rank,
                players.c.players,
            )
            .join(CompetitionSession, CompetitionSession.id == score.session_id)
            .join(CompetitionRoom, CompetitionRoom.id == CompetitionSession.room_id)
            .join(players, players.c.session_id == score.session_id)
            .where(score.user_id == user_id, CompetitionSession.status == "ranked")
            .order_by(score.session_id.desc())
        )

    # ------------------------------------------------------------------
    # Lessons
    # ------------------------------------------------------------------

    def get_part_progress(self, user_id: int):
        progress = UserLessonPartProgress
        return self._rows(
            select(progress.lesson_id, progress.lesson_trainer_completed_at,
                   progress.score_pct, progress.updated_at)
            .where(progress.user_id == user_id)
        )

    def get_milestone_steps(self, user_id: int):
        step = UserLessonMilestone
        return self._rows(
            select(step.lesson_id, step.step, step.completed_at).where(step.user_id == user_id)
        )

    def get_lesson_answers(self, user_id: int):
        """Lesson-trainer answers per lesson part."""
        return self._rows(
            select(
                LessonRecord.lesson_id,
                *_tally(LessonRecord),
                cast(func.max(LessonRecord.updated_at), _TIMESTAMP).label("last_at"),
            )
            .where(*live_records(LessonRecord, user_id))
            .group_by(LessonRecord.lesson_id)
        )

    def get_lesson_words(self, lesson_ids) -> dict:
        """{lesson_id: set of its words}; a part without vocabulary is absent."""
        words: dict = {}
        for row in self._rows(
            select(PassageVocabulary.lesson_id, PassageVocabulary.cn)
            .where(PassageVocabulary.lesson_id.in_(lesson_ids))
        ):
            words.setdefault(row["lesson_id"], set()).add(row["cn"])
        return words

    def get_titles(self, lesson_ids) -> dict:
        """{lesson_id: English title} for the parts that have one."""
        return {
            row["lesson_id"]: row["title_en"]
            for row in self._rows(
                select(LessonPassage.lesson_id, LessonPassage.title_en)
                .where(LessonPassage.lesson_id.in_(lesson_ids), LessonPassage.title_en.isnot(None))
            )
        }
