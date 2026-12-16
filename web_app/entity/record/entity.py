"""
entity/record_entity.py
-------------------------
SQLAlchemy ORM models for the learner activity-record tables that feed the
dashboard statistics/charts:

    vocab_trainer_record — vocab trainer answers
    lesson_records   — lesson trainer answers
    practice_record  — exercise / exam answers

Only the columns needed by the stats/chart queries are relied upon, but the
models mirror the live table columns so they can be reused later.
"""

from sqlalchemy import (
    Column,
    Integer,
    SmallInteger,
    BigInteger,
    String,
    Text,
    Boolean,
    DateTime,
    text,
)
from sqlalchemy.dialects.postgresql import UUID, JSONB
from entity.database import Base


class VocabRecord(Base):
    __tablename__ = "vocab_trainer_record"

    # DB generates the id (schema: DEFAULT uuid_generate_v4()).
    id = Column(UUID(as_uuid=True), primary_key=True, server_default=text("uuid_generate_v4()"))
    user_id = Column(BigInteger)
    session_id = Column(BigInteger)
    mode = Column(String(50))
    word = Column(String(100))
    round_num = Column(Integer)
    game_info = Column(JSONB)
    user_answer = Column(Text)
    is_correct = Column(Boolean)
    response_time_ms = Column(Integer)
    created_at = Column(DateTime(timezone=True))
    updated_at = Column(DateTime(timezone=True))
    # True once the HSK content behind the answer was replaced; see live_records().
    is_old_data = Column(Boolean, nullable=False, server_default=text("false"))


class LessonRecord(Base):
    __tablename__ = "lesson_records"

    id = Column(Integer, primary_key=True)
    user_id = Column(BigInteger)
    session_id = Column(BigInteger)
    lesson_id = Column(String(255))
    line_id = Column(Integer)
    mode = Column(SmallInteger)
    game_info = Column(Text)
    user_answer = Column(Text)
    is_correct = Column(Boolean)
    response_time_ms = Column(Integer)
    created_at = Column(DateTime)
    updated_at = Column(DateTime)
    # True once the HSK content behind the answer was replaced; see live_records().
    is_old_data = Column(Boolean, nullable=False, server_default=text("false"))


class PracticeRecord(Base):
    __tablename__ = "practice_record"

    id = Column(Integer, primary_key=True)
    user_id = Column(BigInteger)
    session_id = Column(BigInteger)
    hsk_level = Column(Integer)
    lesson = Column(String(50))
    question_no = Column(Integer)
    skill = Column(String(50))
    question_type = Column(Integer)
    user_answer = Column(Text)
    is_correct = Column(Boolean)
    created_at = Column(DateTime(timezone=True))
    updated_at = Column(DateTime(timezone=True))
    response_time_ms = Column(Integer)
    category = Column(String(50))


def live_records(model, user_id):
    """WHERE conditions selecting a user's current rows of an activity table.

    Every learner-facing query must use this, so answers marked `is_old_data`
    stop counting everywhere at once. practice_record has no such column.
    """
    conditions = [model.user_id == user_id]
    if hasattr(model, "is_old_data"):
        conditions.append(model.is_old_data.is_(False))
    return conditions
