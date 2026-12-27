"""
entity/user/google_service.py
------------------------------
Finds or creates the account behind a verified Google identity
(service/google_auth_service.py checks the token first).
"""

from __future__ import annotations

import re
import secrets

from sqlalchemy.exc import IntegrityError

from entity.database import SessionLocal
from entity.user.profile_service import MAX_FULL_NAME_LEN
from entity.user.repository import UserRepository
from entity.user.service import MAX_EMAIL_LEN, MAX_USERNAME_LEN, UserServiceError

_USERNAME_TRIES = 20


class UnverifiedAccountError(UserServiceError):
    """The Google email belongs to an account that never proved it owns the address."""
    def __init__(self):
        super().__init__("This email belongs to an unverified account.", 409)


def _free_username(repo: UserRepository, email: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]", "", email.split("@")[0])[:MAX_USERNAME_LEN - 7] or "learner"
    name = base
    for _ in range(_USERNAME_TRIES):
        if not repo.get_by_username(name):
            return name
        name = f"{base}_{secrets.randbelow(1_000_000):06d}"
    raise UserServiceError("Could not pick a username. Please try again.", 503)


def _resolve(repo: UserRepository, identity: dict):
    user = repo.get_by_google_sub(identity["sub"])
    if user:
        return user

    user = repo.get_by_email(identity["email"])
    if user:
        # Linking an unverified account would let whoever registered someone else's
        # address keep a password into the account its real owner now uses.
        if not user.email_verified:
            raise UnverifiedAccountError()
        if user.google_sub:
            raise UserServiceError("This account is linked to another Google account.", 409)
        return repo.update(user.id, {"google_sub": identity["sub"]})

    name = " ".join((identity.get("name") or "").split())
    return repo.create({
        "username": _free_username(repo, identity["email"]),
        "email": identity["email"],
        "password": None,
        "full_name": name[:MAX_FULL_NAME_LEN] or None,
        "google_sub": identity["sub"],
        "email_verified": True,
    })


def get_or_create_google_user(identity: dict) -> dict:
    """
    Return the auth fields of the account for `identity` ({sub, email, name}): the
    linked one, else a verified account with the same email (now linked), else a new
    account with no password.

    Raises:
        UnverifiedAccountError(409): the email is taken by an unverified account.
        UserServiceError: the account cannot be linked or created.
    """
    if len(identity["email"]) > MAX_EMAIL_LEN:
        raise UserServiceError("This email address is too long.")

    # A second try covers two first sign-ins racing to create the same account.
    for attempt in range(2):
        session = SessionLocal()
        try:
            user = _resolve(UserRepository(session), identity)
            session.commit()
            return user.to_auth_dict()
        except IntegrityError:
            session.rollback()
            if attempt:
                raise UserServiceError("Could not create the account. Please try again.", 409)
        except Exception:
            session.rollback()
            raise
        finally:
            SessionLocal.remove()
