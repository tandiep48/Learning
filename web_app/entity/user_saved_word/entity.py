"""
entity/user_saved_word/entity.py
---------------------------------
SQLAlchemy ORM model for the `user_saved_word` table — a user's personal word
list, one row per (user, lesson, sense) they saved.

`cn` repeats the word of `word_id`, so the list can be shown by word. The composite
foreign key keeps the two in step.

Schema reference (schema.sql):
    user_id     BIGINT       -- FK → users(id)                ON DELETE CASCADE
    lesson_id   VARCHAR(100) -- FK → lesson_info(lesson_id)   ON DELETE CASCADE
    word_id     INTEGER      -- FK (word_id, cn) → vocabulary(id, cn) ON DELETE CASCADE
    cn          VARCHAR(100)
    created_at  TIMESTAMPTZ
    PRIMARY KEY (user_id, lesson_id, word_id)
"""

from sqlalchemy import (
    BigInteger, Column, DateTime, ForeignKey, ForeignKeyConstraint, Integer, String, func,
)
from entity.database import Base


class UserSavedWord(Base):
    __tablename__ = "user_saved_word"
    __table_args__ = (
        ForeignKeyConstraint(
            ["word_id", "cn"], ["vocabulary.id", "vocabulary.cn"],
            name="fk_saved_word_sense", ondelete="CASCADE",
        ),
    )

    user_id = Column(
        BigInteger,
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    lesson_id = Column(
        String(100),
        ForeignKey("lesson_info.lesson_id", ondelete="CASCADE"),
        primary_key=True,
    )
    word_id = Column(Integer, primary_key=True, autoincrement=False, index=True)
    cn = Column(String(100), nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    def to_dict(self) -> dict:
        """Serialize to a plain dict for JSON responses."""
        return {
            "user_id": self.user_id,
            "lesson_id": self.lesson_id,
            "word_id": self.word_id,
            "cn": self.cn,
        }

    def __repr__(self) -> str:
        return (
            f"<UserSavedWord user_id={self.user_id} lesson_id={self.lesson_id!r} "
            f"word_id={self.word_id} cn={self.cn!r}>"
        )
