"""
routes/auth/lesson_access.py
----------------------------
Free learning: a visitor without an account may study the first lessons of every HSK
level. Everything else needs a sign-in. The same rule is shown in the web app by
yi-chinese-manage/lib/lessons/freeLessons.ts; keep the two in step.
"""

import re

from flask import current_app
from flask_login import current_user

FREE_LESSONS_PER_LEVEL = 2
# A visitor's request names the parts of one lesson; this only stops oversized lists.
MAX_GUEST_PARTS = 50

_HSK_PART = re.compile(r"H[1-9]_([1-9][0-9]*)_[0-9]+")


def is_free_lesson(lesson_id) -> bool:
    """True for a part id such as "H2_1_3" that belongs to a free lesson."""
    match = _HSK_PART.fullmatch(lesson_id) if isinstance(lesson_id, str) else None
    return bool(match) and int(match.group(1)) <= FREE_LESSONS_PER_LEVEL


def is_guest() -> bool:
    # LOGIN_DISABLED switches Flask-Login's own checks off, so it does the same here.
    return not (current_app.config.get("LOGIN_DISABLED") or current_user.is_authenticated)


def lesson_access_error(*lesson_ids):
    """None when the caller may open every given part, else the usual 401 response."""
    if not is_guest():
        return None
    if 0 < len(lesson_ids) <= MAX_GUEST_PARTS and all(map(is_free_lesson, lesson_ids)):
        return None
    return current_app.login_manager.unauthorized()
