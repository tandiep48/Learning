"""
entity/trainer_record/service.py
---------------------------------
Admin operations on learners' trainer answers. Manages the session lifecycle;
database errors propagate so an admin never sees a failure as "0 records".
"""

from datetime import date, timedelta

from entity.database import SessionLocal
from entity.trainer_record.repository import TrainerRecordRepository


_MEASURES = (
    "vocab_answers", "lesson_answers", "correct_answers", "study_ms", "active_learners",
)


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


def get_activity(period: str, date_from: date, date_to: date, include_old: bool = False) -> dict:
    """Trainer activity ready to chart: {"totals": {...}, "items": [{"date", ...}]}.

    Every bucket of the range is present, with zeros where nobody trained, so a
    chart's time axis has no gaps.
    """
    try:
        repo = TrainerRecordRepository(SessionLocal())
        rows = {
            row["bucket"]: row
            for row in repo.get_activity(period, date_from, date_to, include_old)
        }
        totals = repo.get_activity_totals(date_from, date_to, include_old)
    finally:
        SessionLocal.remove()

    def measures(row):
        return {name: int(row[name]) if row else 0 for name in _MEASURES}

    return {
        "totals": measures(totals),
        "items": [
            {"date": start.isoformat(), **measures(rows.get(start))}
            for start in _bucket_starts(period, date_from, date_to)
        ],
    }


def preview_old_data(level: int) -> dict:
    """What mark_old_data(level) would change, without changing it."""
    try:
        return TrainerRecordRepository(SessionLocal()).count_live(level)
    finally:
        SessionLocal.remove()


def mark_old_data(level: int) -> dict:
    """Mark a level's current trainer answers as old, so learner queries skip them."""
    session = SessionLocal()
    try:
        marked = TrainerRecordRepository(session).mark_old(level)
        session.commit()
        return marked
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()
