"""
service/bulk_import/grammar_context_importer.py
------------------------------------------------
Importer for `grammar_context`: one row per grammar id, with the content as JSON.
"""

from __future__ import annotations

import json

from entity.grammar_context.entity import GrammarContext
from service.bulk_import.base import (
    ERROR, NEW, UNCHANGED, UPDATE, Importer, Outcome, RowError, set_fields, text,
)
from service.bulk_import.parser import Column

_EXAMPLE = {
    "grammar_id": "H1-2-1",
    "lesson_id": "H1_2_1",
    "target_level": "3H1",
    "grammar_points": [{
        "passage_number": 1,
        "source_id": "H1-2-1#1",
        "source_grammar_id": "H1-2-1",
        "title": {"vi": "Lời chào", "en": "Greetings"},
        "match_type": "exact_usage",
        "evidence_lines": [{"line_id": 1, "content": "你好！"}],
        "blocks": [
            {"seq": 1, "type": 1, "kind": "title", "vi": "Lời chào", "en": "Greetings"},
            {"seq": 2, "type": 3, "kind": "example_sentence", "chinese": "你好 (nǐ hǎo)",
             "translations": {"vi": "Xin chào", "en": "Hello"}},
        ],
    }],
}


def _excerpts(old, new) -> list[str | None]:
    """[old, new] cut down to the text around their first difference, for the preview."""
    before, after = (json.dumps(v, ensure_ascii=False, sort_keys=True) for v in (old, new))
    same = next((i for i, (a, b) in enumerate(zip(before, after)) if a != b),
                min(len(before), len(after)))
    start = max(0, same - 40)

    def cut(value: str) -> str:
        return ("…" if start else "") + value[start:start + 160] + \
            ("…" if len(value) > start + 160 else "")

    return [None if old is None else cut(before), cut(after)]


class GrammarContextImporter(Importer):
    sheet_name = "GrammarContext"
    permission = "grammar_context"
    required = ("grammar_id",)
    columns = [
        Column("grammar_id", "Grammar id (required). An id that exists is updated, any other "
                             "is added.", "H1-2-1", ("grammarid",)),
        Column("content_json", "The whole content as JSON, in the same form as on the Grammar "
                               "Contexts page. It replaces the current content. Required for a "
                               "new id. Excel allows 32,767 characters in a cell; use a CSV "
                               "file for longer content.",
               json.dumps(_EXAMPLE, ensure_ascii=False), ("content", "json")),
    ]

    def __init__(self):
        self._row_of: dict[str, int] = {}

    def group_key(self, cells):
        return cells.get("grammar_id", "")

    @staticmethod
    def _content(cells: dict, grammar_id: str):
        raw = text(cells, "content_json")
        if raw is None:
            return None
        try:
            content = json.loads(raw)
            json.dumps(content, allow_nan=False)  # PostgreSQL has no NaN or Infinity
        except json.JSONDecodeError as exc:
            raise RowError(f"content_json is not valid JSON: {exc.msg} at character "
                           f"{exc.pos + 1}.") from None
        except (ValueError, RecursionError):
            raise RowError("content_json is not valid JSON.") from None
        if not isinstance(content, (dict, list)):
            raise RowError("content_json must be a JSON object or list.")
        if isinstance(content, dict) and content.get("grammar_id", grammar_id) != grammar_id:
            raise RowError(f"content_json is for grammar_id {content['grammar_id']}, "
                           f"not {grammar_id}.")
        return content

    def _import_row(self, session, existing: dict, row: int, cells: dict) -> Outcome:
        key = text(cells, "grammar_id", 50)
        if not key:
            raise RowError("grammar_id is required.")
        if key in self._row_of:
            raise RowError(f"Same grammar_id as row {self._row_of[key]}.")
        content = self._content(cells, key)
        current = existing.get(key, [])
        if len(current) > 1:
            raise RowError(f"{key} has several contexts. Edit it on the Grammar Contexts page.")
        if not current and content is None:
            raise RowError("content_json is required for a new grammar_id.")
        self._row_of[key] = row
        if not current:
            session.add(GrammarContext(grammar_id=key, content_json=content))
            return Outcome(row, key, NEW)
        changes = set_fields(current[0], {"content_json": content})
        return Outcome(row, key, UPDATE if changes else UNCHANGED,
                       {name: _excerpts(*pair) for name, pair in changes.items()})

    def process(self, session, rows):
        ids = {cells.get("grammar_id") for _, cells in rows} - {"", None}
        existing: dict[str, list] = {}
        for context in session.query(GrammarContext).filter(
                GrammarContext.grammar_id.in_(ids)).all():
            existing.setdefault(context.grammar_id, []).append(context)
        outcomes = []
        for row, cells in rows:
            try:
                outcomes.append(self._import_row(session, existing, row, cells))
            except RowError as exc:
                outcomes.append(
                    Outcome(row, cells.get("grammar_id", ""), ERROR, error=exc.message))
        return outcomes
