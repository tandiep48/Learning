"""
repository/user_saved_word_repository.py
-----------------------------------------
All database operations for the `user_saved_word` personal word list using
SQLAlchemy.

A row links a user + lesson to one sense of a word (`word_id`). Listing returns the
saved `Vocabulary` senses so callers get pinyin / meanings without a second lookup.
"""

from sqlalchemy.orm import Session

from entity.user_saved_word.entity import UserSavedWord
from entity.vocabulary.entity import Vocabulary
from entity.passage.entity import LessonPassage


class UserSavedWordRepository:
    """Encapsulates all operations on the user ↔ passage ↔ vocabulary list."""

    def __init__(self, session: Session):
        self.session = session

    # ------------------------------------------------------------------
    # READ
    # ------------------------------------------------------------------

    def list_vocab(self, user_id: int, passage_id: str) -> list[Vocabulary]:
        """Every sense the user saved for the passage, ordered by word."""
        return (
            self.session.query(Vocabulary)
            .join(UserSavedWord, UserSavedWord.word_id == Vocabulary.id)
            .filter(
                UserSavedWord.user_id == user_id,
                UserSavedWord.lesson_id == passage_id,
            )
            .order_by(Vocabulary.cn, Vocabulary.id)
            .all()
        )

    def list_vocab_by_book(self, user_id: int, book_code: str) -> list[Vocabulary]:
        """Every sense the user saved anywhere in one book (across its passages),
        deduped and ordered by cn."""
        return (
            self.session.query(Vocabulary)
            .join(UserSavedWord, UserSavedWord.word_id == Vocabulary.id)
            .join(LessonPassage, LessonPassage.lesson_id == UserSavedWord.lesson_id)
            .filter(
                UserSavedWord.user_id == user_id,
                LessonPassage.book_code == book_code,
            )
            .distinct()
            .order_by(Vocabulary.cn, Vocabulary.id)
            .all()
        )

    def list_vocab_by_book_passages(
        self, user_id: int, book_code: str, passage_ids: list[str]
    ) -> list[Vocabulary]:
        """Every sense the user saved in specific passages of one book, deduped and
        ordered by cn. Drives the Book -> Lesson -> Part vocab filter; the
        book_code join ignores any passage_id that is not part of the book."""
        if not passage_ids:
            return []
        return (
            self.session.query(Vocabulary)
            .join(UserSavedWord, UserSavedWord.word_id == Vocabulary.id)
            .join(LessonPassage, LessonPassage.lesson_id == UserSavedWord.lesson_id)
            .filter(
                UserSavedWord.user_id == user_id,
                LessonPassage.book_code == book_code,
                UserSavedWord.lesson_id.in_(passage_ids),
            )
            .distinct()
            .order_by(Vocabulary.cn, Vocabulary.id)
            .all()
        )

    def list_book_passage_ids(self, user_id: int, book_code: str) -> list[str]:
        """Distinct book passages the user has saved words in, ordered by lesson_id.
        A book passage_id encodes {CODE}_{lesson}_{part}, so this drives the
        Book -> Lesson -> Part picker."""
        rows = (
            self.session.query(UserSavedWord.lesson_id)
            .join(LessonPassage, LessonPassage.lesson_id == UserSavedWord.lesson_id)
            .filter(
                UserSavedWord.user_id == user_id,
                LessonPassage.book_code == book_code,
            )
            .distinct()
            .order_by(UserSavedWord.lesson_id)
            .all()
        )
        return [r[0] for r in rows if r[0]]

    def list_vocab_for_users_in_passages(
        self, user_ids: list[int], passage_ids: list[str]
    ) -> list[Vocabulary]:
        """Deduped union of several users' saved senses within a set of passages,
        ordered by cn. Builds the shared word pool for a Learn Together book room."""
        return (
            self.session.query(Vocabulary)
            .join(UserSavedWord, UserSavedWord.word_id == Vocabulary.id)
            .filter(
                UserSavedWord.user_id.in_(user_ids),
                UserSavedWord.lesson_id.in_(passage_ids),
            )
            .distinct()
            .order_by(Vocabulary.cn, Vocabulary.id)
            .all()
        )

    def list_saved(self, user_id: int, passage_id: str) -> list[UserSavedWord]:
        """The user's saved rows for the passage, ordered by word, then sense."""
        return (
            self.session.query(UserSavedWord)
            .filter(
                UserSavedWord.user_id == user_id,
                UserSavedWord.lesson_id == passage_id,
            )
            .order_by(UserSavedWord.cn, UserSavedWord.word_id)
            .all()
        )

    def exists(self, user_id: int, passage_id: str, word_id: int) -> bool:
        """Return True if the user already saved this sense for the passage."""
        return (
            self.session.query(UserSavedWord)
            .filter(
                UserSavedWord.user_id == user_id,
                UserSavedWord.lesson_id == passage_id,
                UserSavedWord.word_id == word_id,
            )
            .first()
            is not None
        )

    # ------------------------------------------------------------------
    # CREATE
    # ------------------------------------------------------------------

    def add(self, user_id: int, passage_id: str, word_id: int, cn: str) -> UserSavedWord:
        """Insert a saved sense; `cn` must be the word of `word_id`."""
        row = UserSavedWord(user_id=user_id, lesson_id=passage_id, word_id=word_id, cn=cn)
        self.session.add(row)
        self.session.flush()
        return row

    # ------------------------------------------------------------------
    # DELETE
    # ------------------------------------------------------------------

    def remove(self, user_id: int, passage_id: str, word_id: int) -> bool:
        """
        Delete a saved sense.

        Returns:
            True if a row was deleted, False if it did not exist.
        """
        deleted = (
            self.session.query(UserSavedWord)
            .filter(
                UserSavedWord.user_id == user_id,
                UserSavedWord.lesson_id == passage_id,
                UserSavedWord.word_id == word_id,
            )
            .delete(synchronize_session=False)
        )
        return deleted > 0
