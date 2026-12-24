"""
entity/vocabulary_entity.py
----------------------------
SQLAlchemy ORM model for the `vocabulary` table: one row per sense, so a word (`cn`) can
have several rows. Use `entity.vocabulary.cards.word_cards` to show one card per word.

The stroke, semantic and corpus columns are deferred: word queries do not load them.
"""

from sqlalchemy import Column, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import deferred

from entity.database import Base


class Vocabulary(Base):
    __tablename__ = "vocabulary"
    # Target of the (word_id, cn) foreign key of lesson_vocab_info.
    __table_args__ = (UniqueConstraint("id", "cn", name="uq_vocab_id_cn"),)

    id = Column(Integer, primary_key=True, autoincrement=True)
    cn = Column(String(100), nullable=False, index=True)
    pinyin = Column(String(100), nullable=True)
    meaning_en = Column(Text, nullable=True)
    meaning_vn = Column(Text, nullable=True)
    audio_key = Column(String(100), nullable=True)
    hsk_level = Column(String(10), nullable=True)
    source = Column(String(50), nullable=True)

    zh = deferred(Column(String(100)))
    total_strokes_cn = deferred(Column(Integer))
    total_strokes_zh = deferred(Column(Integer))
    strokes_cn = deferred(Column(Text))
    strokes_zh = deferred(Column(Text))
    word_length = deferred(Column(Integer))
    strokes_difficult_cn = deferred(Column(Numeric))
    strokes_difficult_cn_norm = deferred(Column(Numeric))
    strokes_difficult_zh = deferred(Column(Numeric))
    strokes_difficult_zh_norm = deferred(Column(Numeric))
    semantic_difficulty = deferred(Column(Numeric))
    semantic_tags = deferred(Column(Text))
    freq = deferred(Column(Numeric))
    pos = deferred(Column(String(50)))
    tags = deferred(Column(Text))
    corpus_count = deferred(Column(Integer))

    def to_dict(self) -> dict:
        """Serialize the entity to a plain dict for JSON responses."""
        return {
            "id": self.id,
            "cn": self.cn,
            "pinyin": self.pinyin,
            "meaning_en": self.meaning_en,
            "meaning_vn": self.meaning_vn,
            "audio_key": self.audio_key,
            "hsk_level": self.hsk_level,
            "source": self.source,
        }

    def __repr__(self) -> str:
        return f"<Vocabulary id={self.id} cn={self.cn!r} hsk={self.hsk_level!r}>"
