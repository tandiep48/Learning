"""
repository/passage_repository.py
----------------------------------
All database operations for `lesson_passages` and `lesson_lines`
using SQLAlchemy.

Design note:
  - `LessonPassage` is the aggregate root; `LessonLine` rows are always
    managed through their parent passage.
  - When a passage is deleted, its lines are removed automatically
    (cascade="all, delete-orphan" on the relationship).
"""

from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.orm import Session

from entity.passage.entity import LessonPassage
from entity.lesson_line.entity import LessonLine
from entity.validation import hsk_level_variants


class PassageRepository:
    """Encapsulates all CRUD operations for LessonPassage + LessonLine."""

    def __init__(self, session: Session):
        self.session = session

    # ------------------------------------------------------------------
    # READ
    # ------------------------------------------------------------------

    def get_all(
        self,
        page: int = 1,
        page_size: int = 20,
        hsk_level: Optional[str] = None,
        book_code: Optional[str] = None,
        q: Optional[str] = None,
    ) -> tuple[list[LessonPassage], int]:
        """
        Return a paginated list of passages (without lines) and total count.

        Args:
            page:      1-indexed page number.
            page_size: Items per page (max 100).
            hsk_level: Optional filter (e.g. "HSK1").
            book_code: Optional filter (e.g. "AML").
            q:         Optional case-insensitive part of a passage_id.

        Returns:
            (items, total_count)
        """
        query = self.session.query(LessonPassage)
        if hsk_level:
            query = query.filter(LessonPassage.hsk_level.in_(hsk_level_variants(hsk_level)))
        if book_code:
            query = query.filter(LessonPassage.book_code == book_code)
        if q:
            # autoescape keeps the underscores in ids from acting as wildcards.
            query = query.filter(
                func.lower(LessonPassage.lesson_id).contains(q.lower(), autoescape=True)
            )

        total = query.count()
        items = (
            query.order_by(LessonPassage.hsk_level, LessonPassage.lesson_id)
            .offset((page - 1) * page_size)
            .limit(page_size)
            .all()
        )
        return items, total

    def get_by_id(self, passage_id: str) -> Optional[LessonPassage]:
        """
        Return a single LessonPassage with its lines eagerly loaded,
        or None if not found.
        """
        return self.session.get(LessonPassage, passage_id)

    def get_summary(self, hsk_level: Optional[str] = None):
        """
        Return (lesson_id, hsk_level, line_count, title_en, title_vn) rows
        for every passage, optionally filtered by hsk_level, ordered by id.
        """
        q = (
            select(
                LessonPassage.lesson_id,
                LessonPassage.hsk_level,
                func.count(LessonLine.id).label("line_count"),
                LessonPassage.title_en,
                LessonPassage.title_vn,
            )
            .select_from(LessonPassage)
            .outerjoin(LessonLine, LessonPassage.lesson_id == LessonLine.lesson_id)
        )
        if hsk_level:
            q = q.where(LessonPassage.hsk_level.in_(hsk_level_variants(hsk_level)))
        q = q.group_by(
            LessonPassage.lesson_id, LessonPassage.hsk_level,
            LessonPassage.title_en, LessonPassage.title_vn,
        ).order_by(LessonPassage.lesson_id)
        return self.session.execute(q).all()

    def get_book_code(self, passage_id: str) -> Optional[str]:
        """Return a passage's book_code (e.g. 'AML'), or None if not found."""
        row = self.session.execute(
            select(LessonPassage.book_code).where(LessonPassage.lesson_id == passage_id)
        ).first()
        return row[0] if row else None

    def get_ids_by_prefix(self, prefix: str) -> list[str]:
        """Passage ids that start with `prefix` (e.g. 'H1_2_'), ordered.

        startswith(autoescape=True) rather than a raw LIKE prefix + '%': the
        underscores in a passage-id prefix are LIKE single-character wildcards, so
        'H1_2_%' would also match H1_20_*, H1_21_* … — every lesson sharing the
        first digit. autoescape escapes them so the prefix is matched literally.
        """
        rows = self.session.execute(
            select(LessonPassage.lesson_id)
            .where(LessonPassage.lesson_id.startswith(prefix, autoescape=True))
            .order_by(LessonPassage.lesson_id)
        ).all()
        return [r[0] for r in rows]

    # ------------------------------------------------------------------
    # Shared helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _build_line(passage_id: str, line_data: dict) -> LessonLine:
        return LessonLine(
            lesson_id=passage_id,
            line_id=line_data.get("line_id"),
            speaker=line_data.get("speaker"),
            content=line_data.get("content"),
            pinyin=line_data.get("pinyin"),
            audio_key=line_data.get("audio_key"),
            translation_en=line_data.get("translation_en"),
            translation_vi=line_data.get("translation_vi"),
            tokens=line_data.get("tokens"),
            flag=line_data.get("flag"),
        )

    # ------------------------------------------------------------------
    # CREATE
    # ------------------------------------------------------------------

    def create(self, data: dict) -> LessonPassage:
        """
        Insert a new passage and (optionally) its lines.

        Args:
            data: Dict with keys:
                  - "passage_id"  (required, str)
                  - "hsk_level"   (optional, str)
                  - "title_en", "title_vn" (optional, str)
                  - "lines"       (optional, list of line dicts)

        Returns:
            The newly created LessonPassage.

        Raises:
            IntegrityError: if passage_id already exists.
        """
        passage = LessonPassage(
            lesson_id=data["lesson_id"],
            hsk_level=data.get("hsk_level"),
            title_en=data.get("title_en"),
            title_vn=data.get("title_vn"),
        )
        self.session.add(passage)
        self.session.flush()  # ensure lesson_id is persisted before lines

        for line_data in data.get("lines", []):
            self.session.add(self._build_line(passage.lesson_id, line_data))

        self.session.flush()
        return passage

    # ------------------------------------------------------------------
    # UPDATE
    # ------------------------------------------------------------------

    def update(self, passage_id: str, data: dict) -> Optional[LessonPassage]:
        """
        Update a passage and optionally replace all its lines.

        If "lines" is present in `data`, the existing lines are deleted and
        replaced with the new set.  If "lines" is absent, lines are untouched.

        Args:
            passage_id: Primary key of the passage to update.
            data:       Dict of fields to update.

        Returns:
            The updated LessonPassage, or None if not found.
        """
        passage = self.get_by_id(passage_id)
        if not passage:
            return None

        for field in ("hsk_level", "title_en", "title_vn"):
            if field in data:
                setattr(passage, field, data[field])

        if "lines" in data:
            # Replace lines: delete existing then re-insert
            (
                self.session.query(LessonLine)
                .filter(LessonLine.lesson_id == passage_id)
                .delete(synchronize_session="fetch")
            )
            for line_data in data["lines"]:
                self.session.add(self._build_line(passage_id, line_data))

        self.session.flush()
        # Expire to reload relationship after potential line replacement
        self.session.expire(passage)
        return self.session.get(LessonPassage, passage_id)

    # ------------------------------------------------------------------
    # DELETE
    # ------------------------------------------------------------------

    def delete(self, passage_id: str) -> bool:
        """
        Delete a passage and all its lines (via cascade).

        Returns:
            True if deleted, False if not found.
        """
        passage = self.get_by_id(passage_id)
        if not passage:
            return False
        self.session.delete(passage)
        self.session.flush()
        return True

    # ------------------------------------------------------------------
    # LessonLine — single-row operations (nested under the passage aggregate)
    # ------------------------------------------------------------------

    def get_line(self, passage_id: str, line_id: int) -> Optional[LessonLine]:
        """Return a single LessonLine by (lesson_id, line_id), or None."""
        return (
            self.session.query(LessonLine)
            .filter(LessonLine.lesson_id == passage_id, LessonLine.line_id == line_id)
            .first()
        )

    def add_line(self, passage_id: str, line_data: dict) -> LessonLine:
        """
        Insert a single line into an existing passage.

        Raises:
            IntegrityError: if (passage_id, line_id) already exists.
        """
        line = self._build_line(passage_id, line_data)
        self.session.add(line)
        self.session.flush()
        return line

    def update_line(self, passage_id: str, line_id: int, data: dict) -> Optional[LessonLine]:
        """
        Update allowed fields on a single existing line.

        Returns:
            The updated LessonLine, or None if not found.
        """
        line = self.get_line(passage_id, line_id)
        if not line:
            return None

        updatable_fields = {
            "line_id", "speaker", "content", "pinyin",
            "audio_key", "translation_en", "translation_vi", "tokens", "flag",
        }
        for field in updatable_fields:
            if field in data:
                setattr(line, field, data[field])

        self.session.flush()
        return line

    def renumber_lines(self, lines: list[LessonLine], numbers: list[int]) -> None:
        """
        Give lines[i] the line_id numbers[i]. Rows first move to unused numbers
        so the unique (passage_id, line_id) index never sees a duplicate.
        """
        moves = [(line, number) for line, number in zip(lines, numbers) if line.line_id != number]
        spare = min([0, *numbers])
        for offset, (line, _) in enumerate(moves, start=1):
            line.line_id = spare - offset
        self.session.flush()
        for line, number in moves:
            line.line_id = number
        self.session.flush()

    def delete_line(self, passage_id: str, line_id: int) -> bool:
        """
        Delete a single line from a passage.

        Returns:
            True if deleted, False if not found.
        """
        line = self.get_line(passage_id, line_id)
        if not line:
            return False
        self.session.delete(line)
        self.session.flush()
        return True
