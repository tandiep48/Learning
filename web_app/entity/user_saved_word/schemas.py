"""
entity/user_saved_word/schemas.py
----------------------------------
Pydantic v2 request model for POST / DELETE /api/vocab/saved.
"""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


class SavedWordBody(BaseModel):
    """One sense (`word_id`) of a word, saved to or removed from a lesson's list."""

    model_config = ConfigDict(extra="ignore")

    lesson_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    word_id: int = Field(gt=0)
