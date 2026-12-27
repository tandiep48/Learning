import os
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from sqlalchemy.exc import IntegrityError

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from entity.user import google_service, profile_service, service
from entity.user.google_service import UnverifiedAccountError, get_or_create_google_user
from entity.user.profile_service import update_profile
from entity.user.service import UserServiceError

IDENTITY = {"sub": "g-1", "email": "Ann.Lee+x@example.com", "name": " Ann   Lee "}


@pytest.fixture
def repo(monkeypatch):
    repo = MagicMock()
    repo.get_by_google_sub.return_value = None
    repo.get_by_email.return_value = None
    repo.get_by_username.return_value = None
    repo.create.return_value.to_auth_dict.return_value = {"id": 9}
    for module in (google_service, profile_service, service):
        monkeypatch.setattr(module, "SessionLocal", MagicMock())
        monkeypatch.setattr(module, "UserRepository", lambda session: repo)
    return repo


# ── profile ────────────────────────────────────────────────────────────────
def test_profile_saves_only_known_fields(repo):
    update_profile(1, {"full_name": "  Mèo   Con ", "target_level": "9", "learning_goal": "exam",
                       "daily_goal_minutes": 20, "role": "admin", "email_verified": True})
    repo.update.assert_called_once_with(1, {
        "full_name": "Mèo Con", "target_level": 9, "learning_goal": "exam",
        "daily_goal_minutes": 20})


def test_blank_clears_a_field(repo):
    update_profile(1, {"full_name": "", "target_level": None, "learning_goal": ""})
    repo.update.assert_called_once_with(
        1, {"full_name": None, "target_level": None, "learning_goal": None})


@pytest.mark.parametrize("data", [
    {}, {"role": "admin"}, {"full_name": 5}, {"full_name": "x" * 101}, {"full_name": "a\x00b"},
    {"target_level": 0}, {"target_level": 10}, {"target_level": True}, {"learning_goal": "fame"},
    {"daily_goal_minutes": 4}, {"daily_goal_minutes": 481}, {"daily_goal_minutes": "x"},
])
def test_bad_profile_is_refused(repo, data):
    with pytest.raises(UserServiceError) as exc:
        update_profile(1, data)
    assert exc.value.status_code == 400
    repo.update.assert_not_called()


# ── email change ───────────────────────────────────────────────────────────
@pytest.mark.parametrize("email,reset", [("NEW@example.com", True), ("OLD@example.com", False)])
def test_new_email_must_be_verified_again(repo, email, reset):
    repo.get_by_id.return_value = SimpleNamespace(email="old@example.com")
    service.update_user(1, {"email": email})
    assert ("email_verified" in repo.update.call_args.args[1]) is reset


# ── Google ─────────────────────────────────────────────────────────────────
def test_first_google_sign_in_creates_a_verified_account(repo):
    assert get_or_create_google_user(IDENTITY) == {"id": 9}
    assert repo.create.call_args.args[0] == {
        "username": "Ann.Leex", "email": "Ann.Lee+x@example.com", "password": None,
        "full_name": "Ann Lee", "google_sub": "g-1", "email_verified": True}


def test_taken_username_gets_a_suffix(repo):
    repo.get_by_username.side_effect = [object(), None]
    get_or_create_google_user(IDENTITY)
    username = repo.create.call_args.args[0]["username"]
    assert username.startswith("Ann.Leex_") and len(username) <= 50


def test_linked_account_is_reused_even_after_an_email_change(repo):
    repo.get_by_google_sub.return_value = SimpleNamespace(to_auth_dict=lambda: {"id": 3})
    assert get_or_create_google_user(IDENTITY) == {"id": 3}
    repo.get_by_email.assert_not_called()
    repo.create.assert_not_called()


def test_verified_account_with_the_same_email_is_linked(repo):
    repo.get_by_email.return_value = SimpleNamespace(id=4, email_verified=True, google_sub=None)
    get_or_create_google_user(IDENTITY)
    repo.update.assert_called_once_with(4, {"google_sub": "g-1"})


@pytest.mark.parametrize("verified,sub,error", [
    (False, None, UnverifiedAccountError), (True, "g-other", UserServiceError)])
def test_accounts_that_must_not_be_linked(repo, verified, sub, error):
    repo.get_by_email.return_value = SimpleNamespace(id=4, email_verified=verified, google_sub=sub)
    with pytest.raises(error) as exc:
        get_or_create_google_user(IDENTITY)
    assert exc.value.status_code == 409
    repo.update.assert_not_called()


def test_a_lost_creation_race_finds_the_winner(repo):
    winner = MagicMock()
    winner.to_auth_dict.return_value = {"id": 11}
    repo.get_by_google_sub.side_effect = [None, winner]
    repo.create.side_effect = IntegrityError("", {}, Exception())
    assert get_or_create_google_user(IDENTITY) == {"id": 11}
