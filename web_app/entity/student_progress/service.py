"""
entity/student_progress/service.py
-----------------------------------
Student progress for admins and analysts, as plain dicts. Only accounts with the
student role are visible, and emails are left out. Database errors propagate, so a
failure never looks like a student who did nothing.
"""

from contextlib import contextmanager
from datetime import date, timedelta

from entity.database import SessionLocal
from entity.progress.repository import ProgressRepository
from entity.record.entity import LessonRecord, VocabRecord
from entity.record.repository import RecordRepository
from entity.student_progress.repository import ACTIVITY_SOURCES, StudentProgressRepository
from entity.user.repository import UserRepository
from entity.user_lesson_milestone.service import TOTAL_STEPS, effective_steps

HSK_LEVELS = range(1, 10)
LESSON_MODES = {1: "meaning", 2: "typing", 3: "reorder", 4: "listening"}
RECENT_GAMES = 20

_SUMMARY = ("words_learned", "lessons_done", "study_ms", "active_days")
_MEASURES = (*ACTIVITY_SOURCES, "correct", "study_ms", "active_days")


class StudentProgressError(Exception):
    """A request the service refuses; the route turns it into a JSON error."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


@contextmanager
def _session():
    try:
        yield SessionLocal()
    finally:
        SessionLocal.remove()


def _iso(value):
    return value.isoformat() if value else None


def _student_row(student, summary) -> dict:
    return {
        "id": student["id"],
        "username": student["username"],
        "level": student["level"],
        **{name: int(summary[name]) for name in _SUMMARY},
        "last_active_at": _iso(summary["last_active_at"]),
    }


def _require_student(repo, user_id: int):
    student = repo.get_student(user_id)
    if student is None:
        raise StudentProgressError("Student not found.", 404)
    return student


def list_students(page: int, page_size: int, search: str | None = None) -> dict:
    """One page of students with their key numbers, by username."""
    with _session() as session:
        repo = StudentProgressRepository(session)
        students, total = repo.list_students(page, page_size, search)
        summaries = repo.get_summaries([s["id"] for s in students]) if students else {}
    return {
        "items": [_student_row(s, summaries[s["id"]]) for s in students],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, -(-total // page_size)),
    }


def get_student_progress(user_id: int) -> dict:
    """Everything the student page shows apart from the activity charts."""
    with _session() as session:
        repo = StudentProgressRepository(session)
        student = _require_student(repo, user_id)
        learned = set(RecordRepository(session).get_learned_words(user_id))
        levels = UserRepository(session).get_level_progress_by_level(user_id, learned, HSK_LEVELS)
        return {
            "student": _student_row(student, repo.get_summaries([user_id])[user_id]),
            "current_lesson": _current_lesson(session, repo, user_id),
            "levels": [{"level": level, **counts} for level, counts in levels.items()],
            "milestone_steps": TOTAL_STEPS,
            "lessons": _lessons(repo, user_id, learned),
            "vocab_trainer": [dict(row) for row in repo.get_trainer_modes(VocabRecord, user_id)],
            "lesson_trainer": [
                {**row, "mode": LESSON_MODES.get(row["mode"], str(row["mode"]))}
                for row in repo.get_trainer_modes(LessonRecord, user_id)
            ],
            "practice": [dict(row) for row in repo.get_practice_results(user_id)],
            "competition": _competition(repo.get_competition_games(user_id)),
        }


def _title_id(lesson_id: str) -> str:
    """A lesson's title is stored on its first part: H1_10_3 -> H1_10_1."""
    return f"{lesson_id.rsplit('_', 1)[0]}_1"


def _current_lesson(session, repo, user_id: int):
    row = ProgressRepository(session).get_recent_learning_row(user_id)
    if not row or not row[0]:
        return None
    title_id = _title_id(row[0])
    return {
        "lesson_id": row[0],
        "title": repo.get_titles([title_id]).get(title_id),
        "updated_at": _iso(row[1]),
    }


def _lessons(repo, user_id: int, learned: set) -> list[dict]:
    """Every lesson part the student has touched, most recent first."""
    progress = {row["lesson_id"]: row for row in repo.get_part_progress(user_id)}
    answers = {row["lesson_id"]: row for row in repo.get_lesson_answers(user_id)}
    steps: dict = {}
    for row in repo.get_milestone_steps(user_id):
        steps.setdefault(row["lesson_id"], {})[int(row["step"])] = row["completed_at"]

    lesson_ids = progress.keys() | answers.keys() | steps.keys()
    if not lesson_ids:
        return []
    words = repo.get_lesson_words(lesson_ids)
    titles = repo.get_titles({_title_id(lesson_id) for lesson_id in lesson_ids})

    lessons = []
    for lesson_id in lesson_ids:
        part = progress.get(lesson_id) or {}
        answered = answers.get(lesson_id) or {}
        stored = steps.get(lesson_id, {})
        completed_at = part.get("lesson_trainer_completed_at")
        part_words = words.get(lesson_id)
        mastered = bool(part_words) and part_words <= learned
        last_at = max(
            filter(None, [part.get("updated_at"), answered.get("last_at"), *stored.values()]),
            default=None,
        )
        lessons.append((last_at.timestamp() if last_at else 0, {
            "lesson_id": lesson_id,
            "title": titles.get(_title_id(lesson_id)),
            "steps_done": len(effective_steps(stored, completed_at, lambda: mastered)),
            "completed_at": _iso(completed_at),
            "score_pct": part.get("score_pct"),
            "answers": answered.get("answers", 0),
            "correct": answered.get("correct", 0),
            "last_at": _iso(last_at),
        }))
    lessons.sort(key=lambda item: (-item[0], item[1]["lesson_id"]))
    return [lesson for _, lesson in lessons]


def _competition(games) -> dict:
    """Totals over every game, plus the latest ones. Playing alone always ranks first,
    so only games against someone count as wins."""
    against_others = [g for g in games if g["players"] > 1]
    return {
        "games": len(games),
        "games_against_others": len(against_others),
        "wins": sum(g["rank"] == 1 for g in against_others),
        "points": sum(g["points"] or 0 for g in games),
        "recent": [
            {**game, "finished_at": _iso(game["finished_at"])} for game in games[:RECENT_GAMES]
        ],
    }


def _bucket_starts(period: str, date_from: date, date_to: date):
    """First day of every bucket the range touches, as PostgreSQL's date_trunc gives it."""
    if period == "month":
        day = date_from.replace(day=1)
    elif period == "week":
        day = date_from - timedelta(days=date_from.weekday())
    else:
        day = date_from
    while day <= date_to:
        yield day
        if period == "month":
            day = (day + timedelta(days=32)).replace(day=1)
        else:
            day += timedelta(days=7 if period == "week" else 1)


def get_activity(user_id: int, period: str, date_from: date, date_to: date,
                 include_old: bool = False) -> dict:
    """One student's activity ready to chart: {"totals": {...}, "items": [{"date", ...}]}.

    Every bucket of the range is present, with zeros where the student did nothing, so
    a chart's time axis has no gaps.
    """
    with _session() as session:
        repo = StudentProgressRepository(session)
        _require_student(repo, user_id)
        rows = {
            row["bucket"]: {name: int(row[name]) for name in _MEASURES}
            for row in repo.get_activity(user_id, period, date_from, date_to, include_old)
        }
    empty = dict.fromkeys(_MEASURES, 0)
    return {
        "totals": {name: sum(row[name] for row in rows.values()) for name in _MEASURES},
        "items": [
            {"date": start.isoformat(), **rows.get(start, empty)}
            for start in _bucket_starts(period, date_from, date_to)
        ],
    }
