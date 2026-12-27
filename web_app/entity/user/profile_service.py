"""
entity/user/profile_service.py
-------------------------------
The optional details a learner keeps on their profile page, and the last-login date.
"""

from __future__ import annotations

from datetime import datetime, timezone

from entity.database import SessionLocal
from entity.user.repository import UserRepository
from entity.user.service import UserServiceError
from entity.validation import optional_int, optional_one_of, optional_str

LEARNING_GOALS = frozenset({"exam", "study", "work", "travel", "culture", "other"})
MAX_FULL_NAME_LEN = 100
MIN_TARGET_LEVEL, MAX_TARGET_LEVEL = 1, 9
MIN_DAILY_MINUTES, MAX_DAILY_MINUTES = 5, 480


def clean_full_name(value) -> str | None:
    """A name or nickname with its inner spaces collapsed, or None when blank."""
    name = optional_str(UserServiceError, "full_name", value)
    name = " ".join(name.split()) if name else None
    if name and not name.isprintable():
        raise UserServiceError("Field 'full_name' contains characters that cannot be shown.")
    return optional_str(UserServiceError, "full_name", name, MAX_FULL_NAME_LEN)


def _optional_range(field: str, value, low: int, high: int) -> int | None:
    number = optional_int(UserServiceError, field, value)
    if number is not None and not low <= number <= high:
        raise UserServiceError(f"Field '{field}' must be between {low} and {high}.")
    return number


_VALIDATORS = {
    "full_name": clean_full_name,
    "target_level": lambda v: _optional_range(
        "target_level", v, MIN_TARGET_LEVEL, MAX_TARGET_LEVEL),
    "learning_goal": lambda v: optional_one_of(
        UserServiceError, "learning_goal", v, LEARNING_GOALS),
    "daily_goal_minutes": lambda v: _optional_range(
        "daily_goal_minutes", v, MIN_DAILY_MINUTES, MAX_DAILY_MINUTES),
}


def update_profile(user_id: int, data: dict) -> dict:
    """
    Save the profile details present in `data`; null or "" clears one.

    Raises:
        UserServiceError(400): validation failure or nothing to update.
        UserServiceError(404): the user does not exist.
    """
    payload = {field: check(data[field]) for field, check in _VALIDATORS.items() if field in data}
    if not payload:
        raise UserServiceError("No updatable fields provided.")

    session = SessionLocal()
    try:
        user = UserRepository(session).update(user_id, payload)
        if not user:
            raise UserServiceError(f"User with id={user_id} not found.", 404)
        session.commit()
        return user.profile_dict()
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


def record_login(user_id: int) -> None:
    """Stamp the last-login date. Signing in never fails because of it."""
    session = SessionLocal()
    try:
        UserRepository(session).update(user_id, {"last_login_at": datetime.now(timezone.utc)})
        session.commit()
    except Exception as e:
        print(f"record_login failed: {e}")
        session.rollback()
    finally:
        SessionLocal.remove()
