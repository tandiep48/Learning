"""
entity/trainer_record/schemas.py
---------------------------------
Pydantic v2 request models for /api/admin/trainer-record.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class OldDataRequest(BaseModel):
    """The HSK level (1-9) whose trainer answers are previewed or marked old."""

    model_config = ConfigDict(extra="forbid")

    level: int = Field(ge=1, le=9, strict=True)
