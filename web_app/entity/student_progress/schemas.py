"""
entity/student_progress/schemas.py
-----------------------------------
Pydantic v2 request models for /api/admin/student-progress.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, model_validator

from entity.query_schemas import PaginatedQuery, trimmed_str

MAX_RANGE_DAYS = {"day": 366, "week": 366 * 3, "month": 366 * 10}

SearchStr = trimmed_str(100)


class StudentQuery(PaginatedQuery):
    """Validated username search + pagination for the student list."""

    search: SearchStr = None


class ActivityQuery(BaseModel):
    """Study activity per day, week or month between two dates (both included)."""

    model_config = ConfigDict(extra="forbid")

    period: Literal["day", "week", "month"] = "day"
    date_from: date
    date_to: date
    # Also count the answers marked is_old_data.
    include_old: bool = False

    @model_validator(mode="after")
    def _bounded_range(self):
        if self.date_from > self.date_to:
            raise ValueError("date_from must not be after date_to")
        limit = MAX_RANGE_DAYS[self.period]
        if (self.date_to - self.date_from).days > limit:
            raise ValueError(f"the range must be {limit} days or fewer per {self.period}")
        return self
