"""
routes/passage_vocab_crud_routes.py
------------------------------------
CRUD API Blueprint for the `lesson_vocab_info` join table — the vocabulary
words that appear inside a given passage.

Every endpoint requires a role permission (see routes.auth.permissions).

Prefix: /api/admin/passage/<passage_id>/vocabulary

Endpoints:
    GET    /api/admin/passage/<passage_id>/vocabulary        → list linked words (with details)
    POST   /api/admin/passage/<passage_id>/vocabulary        → link a word   (body: {"cn": "你好", "word_id"?: 5})
    DELETE /api/admin/passage/<passage_id>/vocabulary/<cn>   → unlink a word (query: ?word_id=5)

`word_id` picks the sense. It is required only when the word has several senses (POST) or
the passage links several of them (DELETE); the 400 reply then lists them in
`details.senses`.
"""

from flask import Blueprint, request, jsonify

from entity.passage_vocabulary.service import (
    PassageVocabularyServiceError,
    list_passage_vocab,
    add_passage_vocab,
    remove_passage_vocab,
)
from routes.auth.permissions import guard_admin_blueprint

passage_vocab_crud_bp = Blueprint(
    "passage_vocab_crud",
    __name__,
    url_prefix="/api/admin/passage/<string:passage_id>/vocabulary",
)
guard_admin_blueprint(passage_vocab_crud_bp, "passage")


def _ok(data, status_code: int = 200):
    return jsonify({"success": True, "data": data}), status_code


def _error(message: str, status_code: int, details: dict | None = None):
    body = {"success": False, "error": message}
    if details:
        body["details"] = details
    return jsonify(body), status_code


def _handle_service_error(exc: PassageVocabularyServiceError):
    return _error(exc.message, exc.status_code, exc.details)


# ---------------------------------------------------------------------------
# GET /api/admin/passage/<passage_id>/vocabulary
# ---------------------------------------------------------------------------
@passage_vocab_crud_bp.route("", methods=["GET"])
def list_passage_vocab_endpoint(passage_id: str):
    """List all vocabulary words linked to a passage."""
    try:
        result = list_passage_vocab(passage_id)
        return _ok(result, 200)
    except PassageVocabularyServiceError as exc:
        return _handle_service_error(exc)


# ---------------------------------------------------------------------------
# POST /api/admin/passage/<passage_id>/vocabulary
# Body (JSON): { "cn": "你好", "word_id"?: 5 }
# ---------------------------------------------------------------------------
@passage_vocab_crud_bp.route("", methods=["POST"])
def add_passage_vocab_endpoint(passage_id: str):
    """Link an existing vocabulary word to a passage."""
    data = request.get_json(silent=True)
    if not data or not isinstance(data, dict):
        return _error("Request body must be a JSON object.", 400)
    try:
        result = add_passage_vocab(passage_id, data.get("cn", ""), data.get("word_id"))
        return _ok(result, 201)
    except PassageVocabularyServiceError as exc:
        return _handle_service_error(exc)


# ---------------------------------------------------------------------------
# DELETE /api/admin/passage/<passage_id>/vocabulary/<cn>?word_id=5
# ---------------------------------------------------------------------------
@passage_vocab_crud_bp.route("/<string:cn>", methods=["DELETE"])
def remove_passage_vocab_endpoint(passage_id: str, cn: str):
    """Remove the link between a passage and a vocabulary word."""
    try:
        result = remove_passage_vocab(passage_id, cn, request.args.get("word_id"))
        return _ok(result, 200)
    except PassageVocabularyServiceError as exc:
        return _handle_service_error(exc)
