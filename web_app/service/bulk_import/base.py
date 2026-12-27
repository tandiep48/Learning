"""
service/bulk_import/base.py
----------------------------
What every importer shares.

`process` puts a batch's changes on the session and returns one Outcome per row. The
preview rolls the session back and the save commits it, so both run the same code and the
preview cannot disagree with the save. `process` must not flush: a preview writes nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from service.bulk_import.parser import Column

NEW, UPDATE, UNCHANGED, ERROR = "new", "update", "unchanged", "error"
MAX_INT = 2_147_483_647


class RowError(Exception):
    """One row cannot be imported; the others still can."""
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


@dataclass
class Outcome:
    row: int
    key: str
    action: str = UNCHANGED
    changes: dict = field(default_factory=dict)  # field -> [old, new]
    error: str | None = None


def text(cells: dict, name: str, max_len: int | None = None) -> str | None:
    """A cell, or None when blank (= leave the current value alone)."""
    value = cells.get(name) or None
    if value and max_len and len(value) > max_len:
        raise RowError(f"{name} must be {max_len} characters or fewer.")
    return value


def whole_number(cells: dict, name: str, low: int, high: int) -> int | None:
    value = cells.get(name)
    if not value:
        return None
    if not (value.isascii() and value.isdigit()) or not low <= int(value) <= high:
        raise RowError(f"{name} must be a whole number from {low} to {high}.")
    return int(value)


def set_fields(target, values: dict) -> dict:
    """Set the non-blank values that differ. Returns {field: [old, new]}."""
    changes = {}
    for name, value in values.items():
        old = getattr(target, name)
        if value is not None and value != old:
            setattr(target, name, value)
            changes[name] = [old, value]
    return changes


class Importer:
    columns: list[Column]
    required: tuple[str, ...]
    sheet_name: str
    permission: str  # the resource whose :write permission is needed

    def group_key(self, cells: dict) -> str:
        """Rows with the same key are always processed in the same batch."""
        return ""

    def process(self, session, rows: list[tuple[int, dict]]) -> list[Outcome]:
        raise NotImplementedError

    def after_flush(self, session) -> None:
        """Extra work for a save, in the same transaction."""
