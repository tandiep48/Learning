"""
entity/email_verification/entity.py
------------------------------------
SQLAlchemy ORM model for `email_verifications`: the latest code emailed to each
unverified account. Only a keyed hash of the code is stored.
"""

from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, SmallInteger, String

from entity.database import Base
from entity.user.entity import User  # noqa: F401  (registers the users table the FK points at)


class EmailVerification(Base):
    __tablename__ = "email_verifications"

    user_id = Column(BigInteger, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    email = Column(String(254), nullable=False)
    code_hash = Column(String(64), nullable=False)
    attempts = Column(SmallInteger, nullable=False, default=0)
    sent_at = Column(DateTime(timezone=True), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
