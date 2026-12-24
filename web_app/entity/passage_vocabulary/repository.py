"""
repository/passage_vocabulary_repository.py
--------------------------------------------
All database operations for the `lesson_vocab_info` join table using SQLAlchemy.

A row links a passage to one sense of a word (`word_id`). Listing returns the full
`Vocabulary` rows so callers get pinyin / meanings without a second lookup.
"""

from typing import Optional

from sqlalchemy.orm import Session

from entity.passage_vocabulary.entity import PassageVocabulary
from entity.vocabulary.entity import Vocabulary


class PassageVocabularyRepository:
    """Encapsulates all operations on the passage ↔ vocabulary link table."""

    def __init__(self, session: Session):
        self.session = session

    def list_vocab(self, passage_id: str, cn: Optional[str] = None) -> list[Vocabulary]:
        """The senses linked to a passage, ordered by word; only those of `cn` if given."""
        query = (
            self.session.query(Vocabulary)
            .join(PassageVocabulary, PassageVocabulary.word_id == Vocabulary.id)
            .filter(PassageVocabulary.lesson_id == passage_id)
        )
        if cn is not None:
            query = query.filter(PassageVocabulary.cn == cn)
        return query.order_by(Vocabulary.cn, Vocabulary.id).all()

    def add(self, passage_id: str, sense: Vocabulary) -> PassageVocabulary:
        """Link a sense to a passage and return the link."""
        link = PassageVocabulary(lesson_id=passage_id, word_id=sense.id, cn=sense.cn)
        self.session.add(link)
        self.session.flush()
        return link

    def remove(self, passage_id: str, word_id: int) -> None:
        """Delete the link between a passage and a sense."""
        (
            self.session.query(PassageVocabulary)
            .filter(
                PassageVocabulary.lesson_id == passage_id,
                PassageVocabulary.word_id == word_id,
            )
            .delete(synchronize_session=False)
        )
