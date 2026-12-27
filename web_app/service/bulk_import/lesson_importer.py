"""
service/bulk_import/lesson_importer.py
---------------------------------------
Imports lessons: one row per dialogue line, with the lesson's own details and the words it
teaches on any of its rows.
"""

from __future__ import annotations

import json
import re

from entity.book.entity import Book
from entity.lesson_line.entity import LessonLine
from entity.passage.entity import LessonPassage
from entity.passage.service import (
    PassageServiceError, _require_matching_tokens, _validate_passage_id,
)
from entity.passage_vocabulary.entity import PassageVocabulary
from entity.validation import hsk_level_variants
from entity.vocabulary.entity import Vocabulary
from entity.vocabulary.repository import VocabRepository
from service.bulk_import.base import (
    ERROR, NEW, UNCHANGED, UPDATE, Importer, Outcome, RowError, set_fields, text, whole_number,
)
from service.bulk_import.parser import Column

_LESSON_FIELDS = ("hsk_level", "book_code", "title_en", "title_vn")
_LEVEL = re.compile(r"(?:HSK ?|H)?([1-9])", re.IGNORECASE)
_HSK_LESSON_ID = re.compile(r"H([1-9])_\d+_\d+")
_WORD = re.compile(r"(.+?)(?:#(\d+))?")
_WORD_SEPARATORS = re.compile(r"[,，、;；|\n]")


def _split_tokens(value: str) -> list[str]:
    if value.startswith("["):
        try:
            tokens = json.loads(value)
        except ValueError:
            raise RowError("tokens is not a valid list.")
    else:
        tokens = value.split("|") if "|" in value else value.split()
    if not all(isinstance(token, str) for token in tokens):
        raise RowError("tokens is not a valid list.")
    return [token.strip() for token in tokens if token.strip()]


class _Batch:
    """The stored rows a batch may touch, loaded with one query per table."""

    def __init__(self, session, rows):
        ids = {cells.get("lesson_id") for _, cells in rows} - {"", None}
        words = {
            match.group(1).strip()
            for _, cells in rows
            for part in _WORD_SEPARATORS.split(cells.get("words", ""))
            if (match := _WORD.fullmatch(part.strip()))
        }
        self.session = session
        self.lessons = {
            lesson.lesson_id: lesson for lesson in
            session.query(LessonPassage).filter(LessonPassage.lesson_id.in_(ids))}
        self.lines = {
            (line.lesson_id, line.line_id): line for line in
            session.query(LessonLine).filter(LessonLine.lesson_id.in_(ids))}
        self.links = {
            (link.lesson_id, link.word_id) for link in
            session.query(PassageVocabulary).filter(PassageVocabulary.lesson_id.in_(ids))}
        self.senses: dict[str, list] = {}
        if words:
            for sense in session.query(Vocabulary).filter(Vocabulary.cn.in_(words)):
                self.senses.setdefault(sense.cn, []).append(sense)
        self.books = {code for (code,) in session.query(Book.book_code)}


class LessonImporter(Importer):
    sheet_name = "Lesson"
    permission = "passage"
    required = ("lesson_id",)
    columns = [
        Column("lesson_id", "Level, lesson and part (required). Repeat it on every line.",
               "H1_2_1", ("passage_id",)),
        Column("hsk_level", "1 to 9. Taken from the lesson_id when blank.", "1"),
        Column("book_code", "Code of an existing book, for book lessons only."),
        Column("title_en", "English title. One row of the lesson is enough.", "Greetings"),
        Column("title_vn", "Vietnamese title.", "Chào hỏi", ("title_vi",)),
        Column("line_id", "Number of the line within the lesson. A line that exists is updated, "
                          "any other is added. Leave blank to change only the lesson itself.", "1"),
        Column("speaker", "Who says the line.", "王芳"),
        Column("content", "Chinese text. Required for a new line.", "你好！你好吗？", ("cn",)),
        Column("pinyin", "Pinyin of the line.", "Nǐ hǎo! Nǐ hǎo ma?"),
        Column("audio_key", "Name of the audio file.", "H1_2_1_1"),
        Column("translation_en", "English translation.", "Hello! How are you?", ("english",)),
        Column("translation_vi", "Vietnamese translation.", "Xin chào! Bạn khỏe không?",
               ("vietnamese", "translation_vn")),
        Column("tokens", "The line split into words with | between them. Needed again when the "
                         "content changes.", "你|好|！|你|好|吗|？"),
        Column("flag", "1 = the trainer quizzes the line (default), 0 = review only.", "1"),
        Column("words", "Words the lesson teaches, with commas between them. They must already be "
                        "in the vocabulary. For a word with several meanings add its ID: 好#123.",
               "你, 好", ("vocabulary",)),
    ]

    def __init__(self):
        self._line_rows: dict[tuple, int] = {}
        self._details: dict[tuple, tuple] = {}  # (lesson_id, field) -> (value, row)
        self._links: list[PassageVocabulary] = []  # saved after the lessons they point at

    def group_key(self, cells):
        return cells.get("lesson_id", "")

    # ── reading a row ──────────────────────────────────────────────────────
    def _read_details(self, batch: _Batch, lesson_id: str, cells: dict) -> dict:
        level = text(cells, "hsk_level")
        if level:
            match = _LEVEL.fullmatch(level)
            if not match:
                raise RowError("hsk_level must be 1 to 9.")
            level = f"H{match.group(1)}"
        book = text(cells, "book_code", 20)
        if book and book not in batch.books:
            raise RowError(f"There is no book {book}. Add it on the Books page first.")
        details = {"hsk_level": level, "book_code": book,
                   "title_en": text(cells, "title_en", 255),
                   "title_vn": text(cells, "title_vn", 255)}
        for name, value in details.items():
            earlier = self._details.get((lesson_id, name))
            if value and earlier and earlier[0] != value:
                raise RowError(f"{name} differs from row {earlier[1]} of the same lesson.")
        return {name: value for name, value in details.items() if value}

    @staticmethod
    def _read_line(cells: dict) -> dict:
        tokens = text(cells, "tokens")
        return {
            "speaker": text(cells, "speaker", 50),
            "content": text(cells, "content"),
            "pinyin": text(cells, "pinyin"),
            "audio_key": text(cells, "audio_key", 100),
            "translation_en": text(cells, "translation_en"),
            "translation_vi": text(cells, "translation_vi"),
            "tokens": _split_tokens(tokens) if tokens else None,
            "flag": whole_number(cells, "flag", 0, 1),
        }

    @staticmethod
    def _read_words(batch: _Batch, cells: dict) -> list[Vocabulary]:
        chosen = []
        for part in _WORD_SEPARATORS.split(cells.get("words", "")):
            match = _WORD.fullmatch(part.strip())
            if not match:
                continue
            cn, word_id = match.group(1).strip(), match.group(2)
            senses = batch.senses.get(cn, [])
            if word_id:
                senses = [s for s in senses if s.id == int(word_id)]
            if not senses:
                raise RowError(f"{part.strip()} is not in the vocabulary. Import the word first.")
            if len(senses) > 1:
                ids = ", ".join(f"{cn}#{s.id}" for s in sorted(senses, key=lambda s: s.id))
                raise RowError(f"{cn} has several meanings. Write one of: {ids}.")
            chosen.append(senses[0])
        return chosen

    # ── applying a row ─────────────────────────────────────────────────────
    @staticmethod
    def _new_lesson(batch: _Batch, lesson_id: str, details: dict) -> LessonPassage:
        details = dict(details)
        if not details.get("hsk_level") and not details.get("book_code"):
            match = _HSK_LESSON_ID.fullmatch(lesson_id)
            prefix = lesson_id.split("_")[0]
            if match:
                details["hsk_level"] = f"H{match.group(1)}"
            elif prefix in batch.books:
                details["book_code"] = prefix
            else:
                raise RowError("A new lesson needs an hsk_level or a book_code.")
        return LessonPassage(lesson_id=lesson_id, **details)

    @staticmethod
    def _check_line(line: LessonLine | None, values: dict) -> None:
        if not line and not values["content"]:
            raise RowError("content is required for a new line.")
        content = values["content"] or line.content
        if values["tokens"] is not None:
            _require_matching_tokens(content, values["tokens"])
        elif line and values["content"]:
            try:
                _require_matching_tokens(content, line.tokens)
            except PassageServiceError:
                raise RowError("The content changed, so enter its tokens again.")

    def _import_row(self, batch: _Batch, row: int, cells: dict) -> Outcome:
        # Everything that can be refused comes first: a refused row changes nothing.
        lesson_id = _validate_passage_id(cells.get("lesson_id"))
        details = self._read_details(batch, lesson_id, cells)
        words = self._read_words(batch, cells)
        values = self._read_line(cells)
        line_id = whole_number(cells, "line_id", 1, 9999)
        line = batch.lines.get((lesson_id, line_id))
        if line_id is not None:
            if (lesson_id, line_id) in self._line_rows:
                raise RowError(f"Same line as row {self._line_rows[lesson_id, line_id]}.")
            self._check_line(line, values)
        elif any(value is not None for value in values.values()):
            raise RowError("line_id is required for a line.")

        lesson = batch.lessons.get(lesson_id)
        created = lesson is None
        changes: dict = {}
        if created:
            lesson = self._new_lesson(batch, lesson_id, details)
            batch.session.add(lesson)
            batch.lessons[lesson_id] = lesson
        else:
            if details.get("hsk_level") in hsk_level_variants(lesson.hsk_level or ""):
                details.pop("hsk_level")  # HSK1 and H1 are the same level
            changes |= set_fields(lesson, details)
        for name, value in details.items():
            self._details.setdefault((lesson_id, name), (value, row))

        if line_id is not None:
            self._line_rows[lesson_id, line_id] = row
            if line:
                changes |= set_fields(line, values)
            else:
                values["flag"] = 1 if values["flag"] is None else values["flag"]
                values["tokens"] = values["tokens"] or []
                line = LessonLine(lesson_id=lesson_id, line_id=line_id, **values)
                batch.session.add(line)
                batch.lines[lesson_id, line_id] = line
                created = True

        added = []
        for sense in words:
            if (lesson_id, sense.id) not in batch.links:
                batch.links.add((lesson_id, sense.id))
                self._links.append(
                    PassageVocabulary(lesson_id=lesson_id, word_id=sense.id, cn=sense.cn))
                added.append(sense.cn)
        if added:
            changes["words"] = [None, "+ " + ", ".join(added)]

        key = lesson_id if line_id is None else f"{lesson_id} line {line_id}"
        action = NEW if created else UPDATE if changes else UNCHANGED
        return Outcome(row, key, action, {} if created else changes)

    def process(self, session, rows):
        batch = _Batch(session, rows)
        outcomes = []
        for row, cells in rows:
            try:
                outcomes.append(self._import_row(batch, row, cells))
            except (RowError, PassageServiceError) as exc:
                outcomes.append(Outcome(row, cells.get("lesson_id", ""), ERROR, error=exc.message))
        return outcomes

    def after_flush(self, session):
        if self._links:
            session.add_all(self._links)
            session.flush()
            VocabRepository(session).refresh_levels(sorted({link.word_id for link in self._links}))
            self._links.clear()
