"""
service/bulk_import/grammar_importer.py
----------------------------------------
Imports `grammar_rule` rows.

A lesson page reads its rules in id order and starts a section at each type 1 row, so a
rule added to part 1 must not land behind part 2. The new rule is placed where it belongs
and the contents of the lesson's later rules move along to the next ids.
"""

from __future__ import annotations

import json
import re

from entity.grammar_rule.entity import GrammarRule
from entity.grammar_rule.service import GRAMMAR_TYPES
from service.bulk_import.base import (
    ERROR, MAX_INT, NEW, UNCHANGED, UPDATE, Importer, Outcome, RowError, set_fields, text,
    whole_number,
)
from service.bulk_import.parser import Column

_FIELDS = ("grammar_id", "type", "passage_number", "vietnamese_content", "english_content")
_GRAMMAR_ID = re.compile(r"(H[1-9]-\d+)-(\d+)")
_TABLE_TYPE = 4


def _part(grammar_id: str) -> int:
    match = _GRAMMAR_ID.fullmatch(grammar_id)
    return int(match.group(2)) if match else 0


def _values(rule: GrammarRule) -> dict:
    return {name: getattr(rule, name) for name in _FIELDS}


def _position(rules: list[GrammarRule], grammar_id: str) -> int:
    """Where a new rule of this part goes: behind the part's last rule."""
    part = _part(grammar_id)
    return next(
        (i + 1 for i in range(len(rules) - 1, -1, -1) if _part(rules[i].grammar_id) <= part), 0)


class GrammarImporter(Importer):
    sheet_name = "Grammar"
    permission = "grammar_rule"
    required = ("grammar_id",)
    columns = [
        Column("id", "Only to update a rule: the ID shown on the Grammar Rules page. Leave "
                     "blank to add the row at the end of its grammar_id."),
        Column("grammar_id", "Level, lesson and part (required).", "H1-2-1", ("grammarid",)),
        Column("type", "1 = section title, 2 to 5 = the kinds of content under it. Required "
                       "for a new rule.", "1"),
        Column("passage_number", "Number of the section within the part.", "1"),
        Column("vietnamese_content", "Vietnamese text (for type 4, the table as JSON).",
               "Câu hỏi với 吗", ("vietnamese",)),
        Column("english_content", "English text (for type 4, the table as JSON).",
               "Questions with 吗", ("english",)),
    ]

    def __init__(self):
        self._row_of: dict[int, int] = {}

    def group_key(self, cells):
        match = _GRAMMAR_ID.fullmatch(cells.get("grammar_id", ""))
        return match.group(1) if match else ""

    @staticmethod
    def _read(cells: dict) -> dict:
        grammar_id = text(cells, "grammar_id", 50)
        if not grammar_id or not _GRAMMAR_ID.fullmatch(grammar_id):
            raise RowError("grammar_id must look like H1-2-1.")
        return {
            "grammar_id": grammar_id,
            "type": whole_number(cells, "type", min(GRAMMAR_TYPES), max(GRAMMAR_TYPES)),
            "passage_number": whole_number(cells, "passage_number", 1, 999),
            "vietnamese_content": text(cells, "vietnamese_content"),
            "english_content": text(cells, "english_content"),
        }

    @staticmethod
    def _check_table(values: dict, type_: int | None) -> None:
        if type_ != _TABLE_TYPE:
            return
        for name in ("vietnamese_content", "english_content"):
            value = values[name]
            if value and value.startswith("{"):
                try:
                    json.loads(value)
                except ValueError:
                    raise RowError(f"{name} is not valid JSON.")

    def _import_row(self, session, rules: list, row: int, cells: dict) -> Outcome:
        rule_id = whole_number(cells, "id", 1, MAX_INT)
        values = self._read(cells)
        key = values["grammar_id"]
        if rule_id is not None:
            rule = next((r for r in rules if r.id == rule_id and r.grammar_id == key), None)
            if not rule:
                raise RowError(f"{key} has no rule with id {rule_id}.")
            if rule_id in self._row_of:
                raise RowError(f"Same id as row {self._row_of[rule_id]}.")
            self._check_table(values, values["type"] or rule.type)
            self._row_of[rule_id] = row
            changes = set_fields(rule, values)
            return Outcome(row, key, UPDATE if changes else UNCHANGED, changes)

        if values["type"] is None:
            raise RowError("type is required for a new rule.")
        if not (values["vietnamese_content"] or values["english_content"]):
            raise RowError("Enter vietnamese_content or english_content.")
        self._check_table(values, values["type"])
        # Uploading the same file twice must not add its rules twice.
        if any(r.id is not None and _values(r) == values for r in rules):
            return Outcome(row, key, UNCHANGED)
        rules.insert(_position(rules, key), GrammarRule(**values))
        return Outcome(row, key, NEW)

    @staticmethod
    def _store(session, rules: list) -> None:
        """Give the rules, now in reading order, ascending ids."""
        stored = [rule for rule in rules if rule.id is not None]
        contents = [_values(rule) for rule in rules]
        for rule, values in zip(stored, contents):
            for name, value in values.items():
                if getattr(rule, name) != value:
                    setattr(rule, name, value)
        session.add_all([GrammarRule(**values) for values in contents[len(stored):]])

    def process(self, session, rows):
        lessons: dict[str, list] = {}
        for _, cells in rows:
            lesson = self.group_key(cells)
            if lesson and lesson not in lessons:
                lessons[lesson] = (
                    session.query(GrammarRule)
                    .filter(GrammarRule.grammar_id.like(f"{lesson}-%"))
                    .order_by(GrammarRule.id).all())
        outcomes = []
        for row, cells in rows:
            rules = lessons.get(self.group_key(cells), [])
            try:
                outcomes.append(self._import_row(session, rules, row, cells))
            except RowError as exc:
                outcomes.append(Outcome(row, cells.get("grammar_id", ""), ERROR, error=exc.message))
        for rules in lessons.values():
            if any(rule.id is None for rule in rules):
                self._store(session, rules)
        return outcomes
