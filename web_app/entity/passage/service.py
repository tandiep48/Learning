"""
service/passage_service.py
----------------------------
Business logic and validation for the Passage (lesson_info + lesson_lines)
CRUD API.

Responsibilities:
  - Validate required fields (passage_id, passage_id format).
  - Guard against duplicate passage_id on create.
  - Manage the SQLAlchemy session lifecycle (commit / rollback).
  - Return plain dicts — no ORM objects leak into the route layer.
"""

from __future__ import annotations

import re
import unicodedata

from sqlalchemy.exc import IntegrityError

from entity.database import SessionLocal
from entity.passage.repository import PassageRepository
from entity.passage_vocabulary.repository import PassageVocabularyRepository
from entity.validation import HSK_LEVELS, optional_str, optional_int, optional_list, optional_one_of, require_int, require_one_of
from entity.vocabulary.repository import VocabRepository


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class PassageServiceError(Exception):
    """Raised for business-rule violations (400/404-level errors)."""
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


_PASSAGE_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]*$")


def _validate_passage_id(passage_id) -> str:
    if passage_id is not None and not isinstance(passage_id, str):
        raise PassageServiceError("Field 'lesson_id' must be a string.")
    pid = (passage_id or "").strip()
    if not pid:
        raise PassageServiceError("Field 'lesson_id' is required.")
    if len(pid) > 100:
        raise PassageServiceError("Field 'lesson_id' must be 100 characters or fewer.")
    if not _PASSAGE_ID_PATTERN.match(pid):
        raise PassageServiceError(
            "Field 'lesson_id' may only contain letters, digits, underscores, and hyphens."
        )
    return pid


def _validate_passage_fields(data: dict) -> dict:
    """The editable passage columns present in `data`, validated."""
    payload: dict = {}
    if "hsk_level" in data:
        payload["hsk_level"] = optional_one_of(PassageServiceError, "hsk_level", data["hsk_level"], HSK_LEVELS)
    for field in ("title_en", "title_vn"):
        if field in data:
            payload[field] = optional_str(PassageServiceError, field, data[field], 255)
    return payload


def _clamp_page_size(page_size: int) -> int:
    return max(1, min(page_size, 100))


def _clamp_page(page: int) -> int:
    return max(1, page)


_LINE_STR_FIELDS = {
    "speaker": 50,
    "content": None,
    "pinyin": None,
    "audio_key": 100,
    "translation_en": None,
    "translation_vi": None,
}


def _validate_line(line: dict, index: int) -> dict:
    """Validate a single line dict (type + length matching lesson_lines columns)."""
    if not isinstance(line, dict):
        raise PassageServiceError(f"lines[{index}] must be an object.")

    clean: dict = dict(line)
    for field, max_len in _LINE_STR_FIELDS.items():
        if field in clean:
            clean[field] = optional_str(PassageServiceError, f"lines[{index}].{field}", clean[field], max_len)
    if "line_id" in clean:
        clean["line_id"] = optional_int(PassageServiceError, f"lines[{index}].line_id", clean["line_id"])
    if "tokens" in clean:
        clean["tokens"] = optional_list(PassageServiceError, f"lines[{index}].tokens", clean["tokens"])
    if "flag" in clean:
        clean["flag"] = require_one_of(PassageServiceError, f"lines[{index}].flag", clean["flag"], {0, 1})
    return clean


def _validate_lines(lines) -> list[dict]:
    """Validate a whole "lines" array, including that no line_id repeats."""
    if not isinstance(lines, list):
        raise PassageServiceError("Field 'lines' must be an array.")
    clean = [_validate_line(line, i) for i, line in enumerate(lines)]
    seen: set[int] = set()
    for line in clean:
        line_id = line.get("line_id")
        if line_id is None:
            continue
        if line_id in seen:
            raise PassageServiceError(f"Line {line_id} appears more than once.", 409)
        seen.add(line_id)
    return clean


def _spoken_text(text: str) -> str:
    """`text` without punctuation, spaces or invisible characters."""
    return "".join(c for c in text if unicodedata.category(c)[0] not in "PZC")


def _require_matching_tokens(content: str | None, tokens: list | None) -> None:
    """
    Non-empty tokens must spell out the content (punctuation aside), because the
    lesson summary and reorder tasks show the tokens instead of the content.
    Empty tokens are allowed: both fall back to the content or skip the line.
    """
    if not tokens:
        return
    if not all(isinstance(token, str) and token for token in tokens):
        raise PassageServiceError("Field 'tokens' must contain only non-empty strings.")
    if _spoken_text("".join(tokens)) != _spoken_text(content or ""):
        raise PassageServiceError("Field 'tokens' does not match the line content.")


def _validate_line_id(line_id) -> int:
    """`line_id` is the caller-facing key for a single line within a passage."""
    if line_id is None:
        raise PassageServiceError("Field 'line_id' is required.")
    return require_int(PassageServiceError, "line_id", line_id)


def _require_passage(repo: PassageRepository, passage_id: str) -> None:
    if not repo.get_by_id(passage_id):
        raise PassageServiceError(f"Passage '{passage_id}' not found.", 404)


# ---------------------------------------------------------------------------
# Service functions
# ---------------------------------------------------------------------------

def list_passages(
    page: int = 1,
    page_size: int = 20,
    hsk_level: str | None = None,
    book_code: str | None = None,
    q: str | None = None,
) -> dict:
    """
    Return a paginated list of passages (without lines).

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
        repo = PassageRepository(session)
        items, total = repo.get_all(
            page=page, page_size=page_size, hsk_level=hsk_level, book_code=book_code, q=q
        )
        total_pages = max(1, (total + page_size - 1) // page_size)
        return {
            "items": [p.to_dict(include_lines=False) for p in items],
            "page": page,
            "page_size": page_size,
            "total": total,
            "total_pages": total_pages,
        }
    finally:
        SessionLocal.remove()


def get_passage(passage_id: str) -> dict:
    """
    Return a single passage with its lines.

    Raises:
        PassageServiceError(404): if not found.
    """
    session = SessionLocal()
    try:
        repo = PassageRepository(session)
        passage = repo.get_by_id(passage_id)
        if not passage:
            raise PassageServiceError(
                f"Passage '{passage_id}' not found.", 404
            )
        return passage.to_dict(include_lines=True)
    finally:
        SessionLocal.remove()


def create_passage(data: dict) -> dict:
    """
    Create a new passage (and optionally its lines).

    Required fields: "passage_id"
    Optional fields: "hsk_level", "title_en", "title_vn", "lines" (list of line objects)

    Line object fields (all optional):
        line_id, speaker, content, pinyin, audio_key,
        translation_en, translation_vi, tokens (list)

    Raises:
        PassageServiceError(400): validation failure or duplicate.
    """
    pid = _validate_passage_id(data.get("lesson_id", ""))
    payload = _validate_passage_fields(data)
    payload["lesson_id"] = pid

    payload["lines"] = _validate_lines(data.get("lines", []))

    session = SessionLocal()
    try:
        repo = PassageRepository(session)
        if repo.get_by_id(pid):
            raise PassageServiceError(
                f"Passage '{pid}' already exists. Use PUT to update it."
            )

        passage = repo.create(payload)
        session.commit()
        return passage.to_dict(include_lines=True)
    except PassageServiceError:
        session.rollback()
        raise
    except IntegrityError:
        session.rollback()
        raise PassageServiceError(f"Passage '{pid}' already exists.")
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


def update_passage(passage_id: str, data: dict) -> dict:
    """
    Update an existing passage.

    Allowed fields: "hsk_level", "title_en", "title_vn", "lines"
    If "lines" is included, all existing lines are replaced.

    Raises:
        PassageServiceError(404): if not found.
        PassageServiceError(400): if validation fails.
    """
    if not data:
        raise PassageServiceError("No fields provided to update.")

    payload = _validate_passage_fields(data)

    if data.get("lines") is not None:
        payload["lines"] = _validate_lines(data["lines"])

    if not payload:
        raise PassageServiceError("No updatable fields provided.")

    session = SessionLocal()
    try:
        repo = PassageRepository(session)
        passage = repo.update(passage_id, payload)
        if not passage:
            raise PassageServiceError(f"Passage '{passage_id}' not found.", 404)
        session.commit()
        return passage.to_dict(include_lines=True)
    except PassageServiceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


# ---------------------------------------------------------------------------
# Content lookups (lesson picker / lesson player)
# ---------------------------------------------------------------------------

def get_passages_summary(hsk_level: str | None = None, lang: str = "en") -> list[dict]:
    """Return every passage's id, hsk_level, line_count and localized title."""
    session = SessionLocal()
    try:
        rows = PassageRepository(session).get_summary(hsk_level)
        return [
            {
                "lesson_id": r[0],
                "hsk_level": r[1],
                "line_count": r[2],
                "title": (r[4] or r[3]) if lang == "vi" else (r[3] or r[4]),
            }
            for r in rows
        ]
    finally:
        SessionLocal.remove()


def get_passage_content(passage_id: str) -> dict | None:
    """
    Return a passage with its lines shaped for the lesson player, or None
    if the passage does not exist.
    """
    session = SessionLocal()
    try:
        passage = PassageRepository(session).get_by_id(passage_id)
        if not passage:
            return None
        lines = [
            {
                "line_id": line.line_id,
                "speaker": line.speaker,
                "content": line.content,
                "pinyin": line.pinyin,
                "audio_key": line.audio_key,
                "translations": {"en": line.translation_en, "vi": line.translation_vi},
                "tokens": line.tokens if line.tokens else [],
                "flag": 1 if line.flag is None else line.flag,
            }
            for line in passage.lines
        ]
        return {
            "lesson_id": passage.lesson_id,
            "hsk_level": passage.hsk_level,
            "book_code": passage.book_code,
            "lines": lines,
        }
    finally:
        SessionLocal.remove()


def get_passage_book_code(passage_id: str) -> str | None:
    """Return a passage's book_code (e.g. 'AML'), or None for regular HSK passages."""
    session = SessionLocal()
    try:
        return PassageRepository(session).get_book_code(passage_id)
    finally:
        SessionLocal.remove()


def get_lesson_passage_ids(prefix: str) -> list[str]:
    """Passage ids that start with `prefix` (e.g. 'H1_2_'), ordered."""
    session = SessionLocal()
    try:
        return PassageRepository(session).get_ids_by_prefix(prefix)
    finally:
        SessionLocal.remove()


def delete_passage(passage_id: str) -> dict:
    """
    Delete a passage with its lines and word links (via cascade), and recalculate the
    HSK level of the words it taught.

    Raises:
        PassageServiceError(404): if not found.
    """
    session = SessionLocal()
    try:
        repo = PassageRepository(session)
        taught = [sense.id for sense in PassageVocabularyRepository(session).list_vocab(passage_id)]
        deleted = repo.delete(passage_id)
        if not deleted:
            raise PassageServiceError(f"Passage '{passage_id}' not found.", 404)
        VocabRepository(session).refresh_levels(taught)
        session.commit()
        return {"message": f"Passage '{passage_id}' and all its lines deleted successfully."}
    except PassageServiceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


# ---------------------------------------------------------------------------
# LessonLine — single-row CRUD, nested under the passage aggregate.
#
# LessonPassage is the aggregate root (entity/passage/repository.py); a line
# is never managed through a standalone lesson_line service. These functions
# let a caller add/update/delete one line without resending the whole
# "lines" array via create_passage/update_passage.
# ---------------------------------------------------------------------------

def list_passage_lines(passage_id: str) -> list[dict]:
    """
    Return every line of a passage, ordered by line_id.

    Raises:
        PassageServiceError(404): if the passage does not exist.
    """
    session = SessionLocal()
    try:
        repo = PassageRepository(session)
        _require_passage(repo, passage_id)
        passage = repo.get_by_id(passage_id)
        return [line.to_dict() for line in passage.lines]
    finally:
        SessionLocal.remove()


def get_passage_line(passage_id: str, line_id: int) -> dict:
    """
    Return a single line by (passage_id, line_id).

    Raises:
        PassageServiceError(404): if the passage or line does not exist.
    """
    session = SessionLocal()
    try:
        repo = PassageRepository(session)
        _require_passage(repo, passage_id)
        line = repo.get_line(passage_id, line_id)
        if not line:
            raise PassageServiceError(f"Line {line_id} not found in passage '{passage_id}'.", 404)
        return line.to_dict()
    finally:
        SessionLocal.remove()


def add_passage_line(passage_id: str, data: dict) -> dict:
    """
    Add a single line to an existing passage.

    Required fields: "line_id"
    Optional fields: speaker, content, pinyin, audio_key,
                      translation_en, translation_vi, tokens (list)

    Raises:
        PassageServiceError(400): validation failure.
        PassageServiceError(404): if the passage does not exist.
        PassageServiceError(409): if the (passage_id, line_id) pair already exists.
    """
    clean = _validate_line(data, 0)
    line_id = _validate_line_id(data.get("line_id"))
    clean["line_id"] = line_id
    _require_matching_tokens(clean.get("content"), clean.get("tokens"))

    session = SessionLocal()
    try:
        repo = PassageRepository(session)
        _require_passage(repo, passage_id)

        if repo.get_line(passage_id, line_id):
            raise PassageServiceError(
                f"Line {line_id} already exists in passage '{passage_id}'. Use PUT to update it.", 409
            )

        line = repo.add_line(passage_id, clean)
        session.commit()
        return line.to_dict()
    except PassageServiceError:
        session.rollback()
        raise
    except IntegrityError:
        session.rollback()
        raise PassageServiceError(
            f"Line {line_id} already exists in passage '{passage_id}'.", 409
        )
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


def update_passage_line(passage_id: str, line_id: int, data: dict) -> dict:
    """
    Update fields on a single existing line.

    Raises:
        PassageServiceError(400): if no fields are provided, or validation fails.
        PassageServiceError(404): if the line does not exist.
        PassageServiceError(409): if changing `line_id` collides with another line.
    """
    if not data:
        raise PassageServiceError("No fields provided to update.")
    clean = _validate_line(data, 0)
    if "line_id" in clean:
        clean["line_id"] = _validate_line_id(clean["line_id"])

    session = SessionLocal()
    try:
        repo = PassageRepository(session)
        current = repo.get_line(passage_id, line_id)
        # Only a change to either side is checked, so older mismatched rows can
        # still have their other fields edited.
        if current and any(
            field in clean and clean[field] != getattr(current, field)
            for field in ("content", "tokens")
        ):
            _require_matching_tokens(
                clean.get("content", current.content), clean.get("tokens", current.tokens)
            )
        line = repo.update_line(passage_id, line_id, clean)
        if not line:
            raise PassageServiceError(f"Line {line_id} not found in passage '{passage_id}'.", 404)
        session.commit()
        return line.to_dict()
    except PassageServiceError:
        session.rollback()
        raise
    except IntegrityError:
        session.rollback()
        raise PassageServiceError(
            f"Line {data.get('line_id')} already exists in passage '{passage_id}'.", 409
        )
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


def reorder_passage_lines(passage_id: str, line_ids) -> list[dict]:
    """
    Reorder a passage's lines. `line_ids` is every current line_id in the wanted
    order; the same numbers are handed out again in that order. Each line keeps
    its audio_key and other fields. lesson_records history is not rewritten.

    Raises:
        PassageServiceError(400): if line_ids is not a list of integers.
        PassageServiceError(404): if the passage does not exist.
        PassageServiceError(409): if line_ids is not exactly the current lines.
    """
    if not isinstance(line_ids, list) or not line_ids:
        raise PassageServiceError("Field 'line_ids' must be a non-empty array.")
    wanted = [require_int(PassageServiceError, "line_ids", value) for value in line_ids]

    session = SessionLocal()
    try:
        repo = PassageRepository(session)
        passage = repo.get_by_id(passage_id)
        if not passage:
            raise PassageServiceError(f"Passage '{passage_id}' not found.", 404)
        by_number = {line.line_id: line for line in passage.lines}
        if None in by_number:
            raise PassageServiceError("A line without a line_id cannot be reordered.", 409)
        if sorted(wanted) != sorted(by_number):
            raise PassageServiceError(
                "The lines of this passage have changed. Reload and try again.", 409
            )

        ordered = [by_number[number] for number in wanted]
        repo.renumber_lines(ordered, sorted(wanted))
        session.commit()
        return [line.to_dict() for line in ordered]
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


def delete_passage_line(passage_id: str, line_id: int) -> dict:
    """
    Delete a single line from a passage.

    Raises:
        PassageServiceError(404): if the line does not exist.
    """
    session = SessionLocal()
    try:
        repo = PassageRepository(session)
        deleted = repo.delete_line(passage_id, line_id)
        if not deleted:
            raise PassageServiceError(f"Line {line_id} not found in passage '{passage_id}'.", 404)
        session.commit()
        return {"message": f"Line {line_id} deleted from passage '{passage_id}'."}
    except PassageServiceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()
