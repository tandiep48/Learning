"""
service/vocab_service.py
--------------------------
Business logic and validation for the Vocabulary CRUD API.

Responsibilities:
  - Validate required/optional fields.
  - Guard against duplicate `cn` values on create.
  - Manage the SQLAlchemy session lifecycle (commit / rollback).
  - Return plain dicts — no ORM objects leak into the route layer.
"""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError

from entity.database import SessionLocal
from entity.vocabulary.cards import word_cards
from entity.vocabulary.repository import VocabRepository
from entity.validation import require_str, optional_str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class VocabServiceError(Exception):
    """Raised for business-rule violations (400-level errors)."""
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code




def _validate_vocab_payload(data: dict) -> dict:
    """
    Validate the optional vocabulary fields present in `data` (type + length,
    matching the `vocabulary` table's column sizes). `cn` is validated by the
    caller since it has different required/duplicate-check semantics on
    create vs. update. `hsk_level` is ignored: it comes from the lessons.
    """
    payload: dict = {}
    if "pinyin" in data:
        payload["pinyin"] = optional_str(VocabServiceError, "pinyin", data["pinyin"], 100)
    if "meaning_en" in data:
        payload["meaning_en"] = optional_str(VocabServiceError, "meaning_en", data["meaning_en"])
    if "meaning_vn" in data:
        payload["meaning_vn"] = optional_str(VocabServiceError, "meaning_vn", data["meaning_vn"])
    if "audio_key" in data:
        payload["audio_key"] = optional_str(VocabServiceError, "audio_key", data["audio_key"], 100)
    if "source" in data:
        payload["source"] = optional_str(VocabServiceError, "source", data["source"], 50)
    return payload


def _clamp_page_size(page_size: int) -> int:
    return max(1, min(page_size, 100))


def _clamp_page(page: int) -> int:
    return max(1, page)


# ---------------------------------------------------------------------------
# Service functions
# ---------------------------------------------------------------------------

def list_vocab(
    page: int = 1,
    page_size: int = 20,
    hsk_level: str | None = None,
    search: str | None = None,
) -> dict:
    """
    Return a paginated list of vocabulary entries.

    Returns:
        {
            "items":       [...],
            "page":        int,
            "page_size":   int,
            "total":       int,
            "total_pages": int,
        }
    """
    page = _clamp_page(page)
    page_size = _clamp_page_size(page_size)

    session = SessionLocal()
    try:
        repo = VocabRepository(session)
        items, total = repo.get_all(
            page=page,
            page_size=page_size,
            hsk_level=hsk_level or None,
            search=(search or "").strip() or None,
        )
        total_pages = max(1, (total + page_size - 1) // page_size)
        return {
            "items": [v.to_dict() for v in items],
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
        }
    finally:
        SessionLocal.remove()


def get_vocab(vocab_id: int) -> dict:
    """
    Return a single vocabulary entry by ID.

    Raises:
        VocabServiceError(404): if not found.
    """
    session = SessionLocal()
    try:
        repo = VocabRepository(session)
        vocab = repo.get_by_id(vocab_id)
        if not vocab:
            raise VocabServiceError(f"Vocabulary with id={vocab_id} not found.", 404)
        return vocab.to_dict()
    finally:
        SessionLocal.remove()


def create_vocab(data: dict) -> dict:
    """
    Create a new vocabulary entry.

    Required fields: "cn"

    Raises:
        VocabServiceError(400): if "cn" is missing, the wrong type, or already exists.
    """
    cn = require_str(VocabServiceError, "cn", data.get("cn"), 100)
    payload = _validate_vocab_payload(data)
    payload["cn"] = cn

    session = SessionLocal()
    try:
        repo = VocabRepository(session)

        # Duplicate guard
        if repo.get_by_cn(cn):
            raise VocabServiceError(
                f"Vocabulary '{cn}' already exists. Use PUT to update it."
            )

        vocab = repo.create(payload)
        session.commit()
        return vocab.to_dict()
    except VocabServiceError:
        session.rollback()
        raise
    except IntegrityError:
        session.rollback()
        raise VocabServiceError(f"Vocabulary '{cn}' already exists.")
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


def update_vocab(vocab_id: int, data: dict) -> dict:
    """
    Update an existing vocabulary entry.

    Raises:
        VocabServiceError(404): if not found.
        VocabServiceError(400): if the new `cn` value conflicts with another entry.
    """
    if not data:
        raise VocabServiceError("No fields provided to update.")

    payload = _validate_vocab_payload(data)
    if "cn" in data:
        payload["cn"] = require_str(VocabServiceError, "cn", data["cn"], 100)

    session = SessionLocal()
    try:
        repo = VocabRepository(session)
        vocab = repo.get_by_id(vocab_id)
        if not vocab:
            raise VocabServiceError(f"Vocabulary with id={vocab_id} not found.", 404)
        # A word may have several senses, so only a rename onto another word is refused.
        if payload.get("cn", vocab.cn) != vocab.cn and repo.get_by_cn(payload["cn"]):
            raise VocabServiceError("A vocabulary entry with that 'cn' already exists.")
        vocab = repo.update(vocab_id, payload)
        session.commit()
        return vocab.to_dict()
    except VocabServiceError:
        session.rollback()
        raise
    except IntegrityError:
        session.rollback()
        raise VocabServiceError("This word is linked to a lesson, so its 'cn' cannot change.")
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


# ---------------------------------------------------------------------------
# Content lookups (course-wide vocab access used by the trainer/dashboard)
# ---------------------------------------------------------------------------

def get_course_vocab(hsk_level: str | None = None):
    """One row per word as a pandas DataFrame, ordered by hsk_level then id.

    With `hsk_level`, only the words and senses of that level.
    """
    import pandas as pd

    session = SessionLocal()
    try:
        cards = word_cards(VocabRepository(session).get_all_ordered(hsk_level))
        return pd.DataFrame(
            cards, columns=["cn", "pinyin", "meaning_vn", "meaning_en", "audio_key", "hsk_level"],
        ).rename(columns={"cn": "word", "hsk_level": "level"})
    finally:
        SessionLocal.remove()


def get_existing_vocab_words(words: list[str]) -> set[str]:
    """The subset of `words` that exist in the vocabulary table.

    One indexed query. Use this instead of get_course_vocab() whenever you only need
    to know WHICH words exist — get_course_vocab() loads every row into a DataFrame
    and is not cached.
    """
    if not words:
        return set()

    session = SessionLocal()
    try:
        return set(VocabRepository(session).get_existing_words(words))
    finally:
        SessionLocal.remove()


def get_all_vn_meanings() -> list[str]:
    """Every distinct, non-empty Vietnamese meaning."""
    session = SessionLocal()
    try:
        return VocabRepository(session).get_distinct_vn_meanings()
    finally:
        SessionLocal.remove()


def get_vocabulary_by_words(words: list[str]) -> list[dict]:
    """One card per word, with all its senses joined (used by the dashboard word cards).

    `senses` lists each sense apart, with its `word_id`, so a learner can pick the one
    to save.
    """
    words = [w for w in (words or []) if w]
    if not words:
        return []
    session = SessionLocal()
    try:
        senses = VocabRepository(session).get_by_words(words)
        by_word: dict[str, list[dict]] = {}
        for sense in senses:
            by_word.setdefault(sense.cn, []).append({
                "word_id": sense.id,
                "pinyin": sense.pinyin or "",
                "meaning_vn": sense.meaning_vn or "",
                "meaning_en": sense.meaning_en or "",
                "audio_key": sense.audio_key or "",
                "hsk_level": sense.hsk_level or "",
            })
        cards = word_cards(senses)
        for card in cards:
            card["senses"] = by_word[card["cn"]]
            card["word"] = card.pop("cn")
        return cards
    finally:
        SessionLocal.remove()


def delete_vocab(vocab_id: int) -> dict:
    """
    Delete a vocabulary entry by ID.

    Raises:
        VocabServiceError(404): if not found.
    """
    session = SessionLocal()
    try:
        repo = VocabRepository(session)
        deleted = repo.delete(vocab_id)
        if not deleted:
            raise VocabServiceError(f"Vocabulary with id={vocab_id} not found.", 404)
        session.commit()
        return {"message": f"Vocabulary id={vocab_id} deleted successfully."}
    except VocabServiceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()
