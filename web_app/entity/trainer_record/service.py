"""
entity/trainer_record/service.py
---------------------------------
Admin operations on learners' trainer answers. Manages the session lifecycle;
database errors propagate so an admin never sees a failure as "0 records".
"""

from entity.database import SessionLocal
from entity.trainer_record.repository import TrainerRecordRepository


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
