"""
entity/passage_vocabulary_entity.py
------------------------------------
SQLAlchemy ORM model for the `lesson_vocab_info` join table: the senses a lesson teaches.

`cn` repeats the word of `word_id`, because learner records are stored by word. The
composite foreign key keeps the two in step.
"""

from sqlalchemy import Column, ForeignKey, ForeignKeyConstraint, Integer, String
from entity.database import Base


class PassageVocabulary(Base):
    __tablename__ = "lesson_vocab_info"
    __table_args__ = (
        ForeignKeyConstraint(
            ["word_id", "cn"], ["vocabulary.id", "vocabulary.cn"],
            name="fk_lesson_vocab_word", ondelete="CASCADE",
        ),
    )

    lesson_id = Column(
        String(100),
        ForeignKey("lesson_info.lesson_id", ondelete="CASCADE"),
        primary_key=True,
    )
    word_id = Column(Integer, primary_key=True, autoincrement=False, index=True)
    cn = Column(String(100), nullable=False)

    def to_dict(self) -> dict:
        """Serialize to a plain dict for JSON responses."""
        return {
            "lesson_id": self.lesson_id,
            "word_id": self.word_id,
            "cn": self.cn,
        }

    def __repr__(self) -> str:
        return (
            f"<PassageVocabulary lesson_id={self.lesson_id!r} "
            f"word_id={self.word_id!r} cn={self.cn!r}>"
        )
