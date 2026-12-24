"""
service/passage_vocabulary_service.py
--------------------------------------
Business logic and validation for the passage ↔ vocabulary link CRUD API.

Responsibilities:
  - Ensure the passage exists before listing / mutating its words.
  - Find the sense to link or unlink, and ask for `word_id` when the word has several.
  - Guard against duplicate links.
  - Recalculate the HSK level of a word whose links change.
  - Manage the SQLAlchemy session lifecycle (commit / rollback).
  - Return plain dicts — no ORM objects leak into the route layer.
"""

from __future__ import annotations

from sqlalchemy.exc import IntegrityError

from entity.database import SessionLocal
from entity.passage.repository import PassageRepository
from entity.vocabulary.cards import word_cards
from entity.vocabulary.entity import Vocabulary
from entity.vocabulary.repository import VocabRepository
from entity.passage_vocabulary.repository import PassageVocabularyRepository
from entity.validation import optional_int, require_str


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class PassageVocabularyServiceError(Exception):
    """Raised for business-rule violations (400/404/409-level errors)."""
    def __init__(self, message: str, status_code: int = 400, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.details = details


def _require_passage(session, passage_id: str) -> None:
    """Raise 404 if the passage does not exist."""
    if not PassageRepository(session).get_by_id(passage_id):
        raise PassageVocabularyServiceError(
            f"Passage '{passage_id}' not found.", 404
        )


def _choose_sense(senses: list[Vocabulary], cn: str, word_id: int | None, missing: str) -> Vocabulary:
    """
    The sense of `cn` that `word_id` names; `word_id` may be left out when there is only one.

    Raises:
        PassageVocabularyServiceError(404): `missing`, if no sense matches.
        PassageVocabularyServiceError(400): if a choice is needed; `details` lists the senses.
    """
    if word_id is not None:
        senses = [sense for sense in senses if sense.id == word_id]
    if not senses:
        raise PassageVocabularyServiceError(missing, 404)
    if len(senses) > 1:
        raise PassageVocabularyServiceError(
            f"'{cn}' has several meanings. Send the 'word_id' of one of them.",
            details={"senses": [sense.to_dict() for sense in senses]},
        )
    return senses[0]


# ---------------------------------------------------------------------------
# Service functions
# ---------------------------------------------------------------------------

def list_passage_vocab(passage_id: str) -> dict:
    """
    Return every vocabulary word linked to a passage.

    Returns:
        { "passage_id": str, "items": [<vocab dict>, ...], "total": int }

    Raises:
        PassageVocabularyServiceError(404): if the passage does not exist.
    """
    session = SessionLocal()
    try:
        _require_passage(session, passage_id)
        repo = PassageVocabularyRepository(session)
        items = repo.list_vocab(passage_id)
        return {
            "lesson_id": passage_id,
            "items": [v.to_dict() for v in items],
            "total": len(items),
        }
    finally:
        SessionLocal.remove()


def get_passage_vocab(passage_id: str) -> list[dict]:
    """
    Vocabulary words linked to a passage, shaped for the lesson player /
    trainer: one card per word, with the senses this passage teaches. Unlike
    `list_passage_vocab`, does not require the passage to exist — an unknown
    passage simply has no linked words.
    """
    session = SessionLocal()
    try:
        return word_cards(PassageVocabularyRepository(session).list_vocab(passage_id))
    finally:
        SessionLocal.remove()


def add_passage_vocab(passage_id: str, cn: str, word_id: int | None = None) -> dict:
    """
    Link one sense of an existing vocabulary word to a passage.

    Args:
        passage_id: Target passage.
        cn:         Chinese word — must already exist in `vocabulary`.
        word_id:    The sense to link. Required when the word has several.

    Raises:
        PassageVocabularyServiceError(400): if `cn` is missing, or `word_id` is needed.
        PassageVocabularyServiceError(404): if the passage or word does not exist.
        PassageVocabularyServiceError(409): if the link already exists.
    """
    cn = require_str(PassageVocabularyServiceError, "cn", cn, 100)
    word_id = optional_int(PassageVocabularyServiceError, "word_id", word_id)

    session = SessionLocal()
    try:
        _require_passage(session, passage_id)

        vocab_repo = VocabRepository(session)
        sense = _choose_sense(
            vocab_repo.get_by_words([cn]), cn, word_id,
            f"Vocabulary '{cn}' does not exist. Create the word first." if word_id is None
            else f"'{cn}' has no meaning with word_id={word_id}.",
        )
        repo = PassageVocabularyRepository(session)
        if any(linked.id == sense.id for linked in repo.list_vocab(passage_id, cn)):
            raise PassageVocabularyServiceError(
                f"'{cn}' is already linked to passage '{passage_id}'.", 409
            )

        repo.add(passage_id, sense)
        vocab_repo.refresh_levels([sense.id])
        session.commit()
        return {
            "message": f"'{cn}' linked to passage '{passage_id}'.",
            "lesson_id": passage_id,
            "word_id": sense.id,
            "cn": cn,
        }
    except PassageVocabularyServiceError:
        session.rollback()
        raise
    except IntegrityError:
        session.rollback()
        raise PassageVocabularyServiceError(
            f"'{cn}' is already linked to passage '{passage_id}'.", 409
        )
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


def remove_passage_vocab(passage_id: str, cn: str, word_id: int | None = None) -> dict:
    """
    Remove the link between a passage and one sense of a word.

    Raises:
        PassageVocabularyServiceError(400): if the passage links several senses of the
            word and `word_id` does not say which.
        PassageVocabularyServiceError(404): if the link does not exist.
    """
    cn = (cn or "").strip()
    word_id = optional_int(PassageVocabularyServiceError, "word_id", word_id)
    session = SessionLocal()
    try:
        repo = PassageVocabularyRepository(session)
        sense = _choose_sense(
            repo.list_vocab(passage_id, cn), cn, word_id,
            f"'{cn}' is not linked to passage '{passage_id}'.",
        )
        repo.remove(passage_id, sense.id)
        VocabRepository(session).refresh_levels([sense.id])
        session.commit()
        return {"message": f"'{cn}' unlinked from passage '{passage_id}'."}
    except PassageVocabularyServiceError:
        session.rollback()
        raise
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()
