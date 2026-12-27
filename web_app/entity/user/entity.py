"""
entity/user_entity.py
-----------------------
SQLAlchemy ORM model for the `users` table.

Schema reference (schema.sql):
    id        BIGSERIAL PRIMARY KEY
    username  VARCHAR(50)  NOT NULL UNIQUE
    email     VARCHAR(254) NOT NULL UNIQUE
    password  VARCHAR(255)                   -- werkzeug password hash; NULL = Google sign-in only
    level     SMALLINT     DEFAULT 1
    role      VARCHAR(30)  NOT NULL DEFAULT 'student' REFERENCES roles(name)
    ... plus preferences, profile details, activity dates and sign-in state (below)

Note: `to_dict()` never exposes the password hash.
"""

from sqlalchemy import (
    Boolean, Column, BigInteger, DateTime, ForeignKey, SmallInteger, String, Text, false, func,
)
from entity.database import Base
from entity.role.entity import Role  # noqa: F401  (registers the roles table the FK points at)


class User(Base):
    __tablename__ = "users"

    id = Column(BigInteger, primary_key=True, autoincrement=True)
    username = Column(String(50), nullable=False, unique=True)
    email = Column(String(254), nullable=False, unique=True)
    password = Column(String(255), nullable=True)
    level = Column(SmallInteger, nullable=True, default=1)
    # Profile / preferences
    avatar_path = Column(Text, nullable=True)
    hanzi_font = Column(Text, nullable=True)
    hanzi_script = Column(Text, nullable=True)
    ui_language = Column(Text, nullable=True)
    role = Column(String(30), ForeignKey("roles.name"), nullable=False, default="student")
    # Profile details, all optional (entity/user/profile_service.py)
    full_name = Column(String(100), nullable=True)
    target_level = Column(SmallInteger, nullable=True)
    learning_goal = Column(String(20), nullable=True)
    daily_goal_minutes = Column(SmallInteger, nullable=True)
    # Activity dates; created_at is NULL for accounts older than the column
    created_at = Column(DateTime(timezone=True), nullable=True, server_default=func.now())
    last_login_at = Column(DateTime(timezone=True), nullable=True)
    # Sign-in state
    email_verified = Column(Boolean, nullable=False, server_default=false())
    google_sub = Column(String(255), nullable=True, unique=True)

    def profile_dict(self) -> dict:
        """The details a learner edits on the profile page."""
        return {
            "full_name": self.full_name,
            "target_level": self.target_level,
            "learning_goal": self.learning_goal,
            "daily_goal_minutes": self.daily_goal_minutes,
        }

    def _account_dict(self) -> dict:
        return {
            **self.profile_dict(),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "last_login_at": self.last_login_at.isoformat() if self.last_login_at else None,
            "email_verified": bool(self.email_verified),
            "google_linked": self.google_sub is not None,
        }

    def to_dict(self) -> dict:
        """Serialize to a plain dict for JSON responses (password excluded)."""
        return {
            "id": self.id,
            "username": self.username,
            "email": self.email,
            "level": self.level,
            "role": self.role,
            **self._account_dict(),
        }

    def to_auth_dict(self) -> dict:
        """Serialize including the password hash, for Flask-Login internal use only."""
        return {
            "id": self.id,
            "username": self.username,
            "email": self.email,
            "password": self.password,
            "level": self.level,
            "avatar_path": self.avatar_path,
            "hanzi_font": self.hanzi_font,
            "hanzi_script": self.hanzi_script,
            "ui_language": self.ui_language,
            "role": self.role,
            **self._account_dict(),
        }

    def __repr__(self) -> str:
        return f"<User id={self.id} username={self.username!r} level={self.level!r}>"
