"""
entity/email_verification/service.py
-------------------------------------
Issues and checks the 6-digit code that proves an account owns its email address.

Sending the mail is the caller's job (routes/auth/verification_routes.py), so no
database transaction stays open while SMTP is slow.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from entity.database import SessionLocal
from entity.email_verification.entity import EmailVerification
from entity.user.entity import User

CODE_TTL = timedelta(minutes=15)
RESEND_AFTER = timedelta(seconds=60)
MAX_ATTEMPTS = 5


class VerificationError(Exception):
    """A refused request; `key` names its message under "verification." in web_app/i18n."""
    def __init__(self, key: str, status_code: int = 400):
        super().__init__(key)
        self.key = key
        self.status_code = status_code


def _hash(code: str, user_id: int, secret: str) -> str:
    # Keyed, because a plain hash of six digits is reversed in no time.
    return hmac.new(secret.encode(), f"{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


def _locked_user(session, user_id: int) -> User:
    """The unverified user, row-locked so parallel requests take turns."""
    user = session.query(User).filter(User.id == user_id).with_for_update().first()
    if not user:
        raise VerificationError("not_found", 404)
    if user.email_verified:
        raise VerificationError("already_verified", 409)
    return user


def issue_code(user_id: int, secret: str) -> dict:
    """
    Replace the user's code and return {"email", "code", "lang"} to send.

    Raises:
        VerificationError: already verified, or the last code is under a minute old.
    """
    now = datetime.now(timezone.utc)
    session = SessionLocal()
    try:
        user = _locked_user(session, user_id)
        row = session.get(EmailVerification, user_id)
        if row and row.email == user.email and now - row.sent_at < RESEND_AFTER:
            raise VerificationError("wait", 429)
        if not row:
            row = EmailVerification(user_id=user_id)
            session.add(row)

        code = f"{secrets.randbelow(1_000_000):06d}"
        row.email = user.email
        row.code_hash = _hash(code, user_id, secret)
        row.attempts = 0
        row.sent_at = now
        row.expires_at = now + CODE_TTL
        issued = {"email": user.email, "code": code, "lang": user.ui_language or "vi"}
        session.commit()
        return issued
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


def discard_code(user_id: int) -> None:
    """Drop a code whose mail could not be sent, so the user can retry at once."""
    session = SessionLocal()
    try:
        session.query(EmailVerification).filter(EmailVerification.user_id == user_id).delete()
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()


def confirm_code(user_id: int, code: str, secret: str) -> None:
    """
    Mark the account verified when `code` matches.

    Raises:
        VerificationError: wrong, expired or missing code, or too many wrong tries.
    """
    session = SessionLocal()
    try:
        user = _locked_user(session, user_id)
        row = session.get(EmailVerification, user_id)
        if not row or row.email != user.email or datetime.now(timezone.utc) >= row.expires_at:
            raise VerificationError("expired")
        if row.attempts >= MAX_ATTEMPTS:
            raise VerificationError("too_many_attempts", 429)
        if not hmac.compare_digest(row.code_hash, _hash(code, user_id, secret)):
            row.attempts += 1
            session.commit()
            raise VerificationError("wrong_code")

        user.email_verified = True
        session.delete(row)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        SessionLocal.remove()
