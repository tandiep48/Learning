"""
service/bulk_import/simple_importers.py
----------------------------------------
Importers where one row of the file is one row of a table: vocabulary and translation.
"""

from __future__ import annotations

import re

from entity.translation.entity import Translation
from entity.vocabulary.entity import Vocabulary
from service.bulk_import.base import (
    ERROR, MAX_INT, NEW, UNCHANGED, UPDATE, Importer, Outcome, RowError, set_fields, text,
    whole_number,
)
from service.bulk_import.parser import Column


class VocabularyImporter(Importer):
    sheet_name = "Vocabulary"
    permission = "vocab"
    required = ("cn",)
    columns = [
        Column("id", "Only to update one meaning of a word that has several: the ID shown on "
                     "the Vocabulary page. Otherwise leave blank."),
        Column("cn", "Chinese word (required). A word that exists is updated, any other is added.",
               "你好", ("word", "chinese")),
        Column("pinyin", "Pinyin with tone marks.", "nǐ hǎo"),
        Column("meaning_en", "English meaning.", "hello", ("english",)),
        Column("meaning_vn", "Vietnamese meaning.", "xin chào", ("vietnamese", "meaning_vi")),
        Column("audio_key", "Name of the audio file."),
        Column("source", "Where the word comes from."),
    ]

    def __init__(self):
        self._row_of: dict = {}  # word id, or the text of a word this file adds -> its row

    def group_key(self, cells):
        return cells.get("cn", "")

    def _find(self, senses: list[Vocabulary], word_id: int | None, cn: str, pinyin: str | None):
        """The sense a row means, or None when the word is new."""
        if word_id is not None:
            sense = next((s for s in senses if s.id == word_id), None)
            if not sense:
                raise RowError(f"There is no word {cn} with id {word_id}.")
            return sense
        same_word = [s for s in senses if s.cn == cn]
        if len(same_word) > 1 and pinyin:
            same_pinyin = [s for s in same_word if s.pinyin == pinyin]
            same_word = same_pinyin if len(same_pinyin) == 1 else same_word
        if len(same_word) > 1:
            ids = ", ".join(str(s.id) for s in sorted(same_word, key=lambda s: s.id))
            raise RowError(f"{cn} has several meanings. Enter the id of one: {ids}.")
        return same_word[0] if same_word else None

    def _import_row(self, session, senses, row: int, cells: dict) -> Outcome:
        cn = text(cells, "cn", 100)
        if not cn:
            raise RowError("cn is required.")
        values = {
            "pinyin": text(cells, "pinyin", 100),
            "meaning_en": text(cells, "meaning_en"),
            "meaning_vn": text(cells, "meaning_vn"),
            "audio_key": text(cells, "audio_key", 100),
            "source": text(cells, "source", 50),
        }
        word_id = whole_number(cells, "id", 1, MAX_INT)
        if word_id is None and cn in self._row_of:
            raise RowError(f"Same word as row {self._row_of[cn]}.")
        sense = self._find(senses, word_id, cn, values["pinyin"])
        key = sense.id if sense else cn
        if key in self._row_of:
            raise RowError(f"Same word as row {self._row_of[key]}.")
        self._row_of[key] = row

        if sense:
            changes = set_fields(sense, values)
            return Outcome(row, cn, UPDATE if changes else UNCHANGED, changes)
        session.add(Vocabulary(cn=cn, **values))
        return Outcome(row, cn, NEW)

    def process(self, session, rows):
        words = {cells.get("cn") for _, cells in rows} - {"", None}
        senses = session.query(Vocabulary).filter(Vocabulary.cn.in_(words)).all()
        by_word: dict[str, list] = {}
        for sense in senses:
            by_word.setdefault(sense.cn, []).append(sense)
        outcomes = []
        for row, cells in rows:
            cn = cells.get("cn", "")
            try:
                outcomes.append(self._import_row(session, by_word.get(cn, []), row, cells))
            except RowError as exc:
                outcomes.append(Outcome(row, cn, ERROR, error=exc.message))
        return outcomes


class TranslationImporter(Importer):
    sheet_name = "Translation"
    permission = "passage"  # translations are part of a lesson
    required = ("translation_id",)
    columns = [
        Column("translation_id", "Level, lesson and sentence number (required). An id that "
                                 "exists is updated, any other is added.", "H1_2_1", ("id",)),
        Column("cn", "Chinese sentence. Required for a new id.", "你好吗？", ("chinese",)),
        Column("vn", "Vietnamese translation.", "Bạn có khỏe không?", ("vietnamese", "vi")),
        Column("en", "English translation.", "How are you?", ("english",)),
    ]
    _ID = re.compile(r"[A-Za-z0-9]+_\d+_\d+")

    def __init__(self):
        self._row_of: dict[str, int] = {}

    def _import_row(self, session, existing: dict, row: int, cells: dict) -> Outcome:
        key = text(cells, "translation_id", 100)
        if not key or not self._ID.fullmatch(key):
            raise RowError("translation_id must look like H1_2_1.")
        if key in self._row_of:
            raise RowError(f"Same translation_id as row {self._row_of[key]}.")
        values = {name: text(cells, name) for name in ("cn", "vn", "en")}
        current = existing.get(key)
        if not current and not values["cn"]:
            raise RowError("cn is required for a new translation.")
        self._row_of[key] = row
        if current:
            changes = set_fields(current, values)
            return Outcome(row, key, UPDATE if changes else UNCHANGED, changes)
        session.add(Translation(translation_id=key, **values))
        return Outcome(row, key, NEW)

    def process(self, session, rows):
        ids = {cells.get("translation_id") for _, cells in rows} - {"", None}
        found = session.query(Translation).filter(Translation.translation_id.in_(ids)).all()
        existing = {t.translation_id: t for t in found}
        outcomes = []
        for row, cells in rows:
            try:
                outcomes.append(self._import_row(session, existing, row, cells))
            except RowError as exc:
                outcomes.append(
                    Outcome(row, cells.get("translation_id", ""), ERROR, error=exc.message))
        return outcomes
