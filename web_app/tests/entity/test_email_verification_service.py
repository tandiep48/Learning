import os
import sys
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from entity.email_verification import service
from entity.email_verification.service import VerificationError, confirm_code, issue_code

SECRET = "test-secret"


@pytest.fixture
def db(monkeypatch):
    """A one-user, one-row stand-in for the session."""
    state = SimpleNamespace(
        user=SimpleNamespace(email="a@example.com", email_verified=False, ui_language=None),
        row=None,
    )
    session = MagicMock()
    query = session.query.return_value.filter.return_value
    query.with_for_update.return_value.first.side_effect = lambda: state.user
    session.get.side_effect = lambda model, key: state.row
    session.add.side_effect = lambda row: setattr(state, "row", row)
    session.delete.side_effect = lambda row: setattr(state, "row", None)
    monkeypatch.setattr(service, "SessionLocal", MagicMock(return_value=session))
    return state


def _refusal(call, *args):
    with pytest.raises(VerificationError) as exc:
        call(*args)
    return exc.value.key


def _wrong(code):
    return f"{(int(code) + 1) % 1_000_000:06d}"


def test_code_verifies_the_account_once(db):
    issued = issue_code(1, SECRET)
    assert len(issued["code"]) == 6 and issued["lang"] == "vi"
    assert issued["code"] not in db.row.code_hash
    confirm_code(1, issued["code"], SECRET)
    assert db.user.email_verified is True and db.row is None
    assert _refusal(confirm_code, 1, issued["code"], SECRET) == "already_verified"
    assert _refusal(issue_code, 1, SECRET) == "already_verified"


def test_resend_waits_a_minute(db):
    first = issue_code(1, SECRET)["code"]
    assert _refusal(issue_code, 1, SECRET) == "wait"
    db.row.sent_at -= timedelta(seconds=61)
    second = issue_code(1, SECRET)["code"]
    if first != second:
        assert _refusal(confirm_code, 1, first, SECRET) == "wrong_code"
    confirm_code(1, second, SECRET)


def test_right_code_stops_working_after_five_wrong_ones(db):
    code = issue_code(1, SECRET)["code"]
    for _ in range(service.MAX_ATTEMPTS):
        assert _refusal(confirm_code, 1, _wrong(code), SECRET) == "wrong_code"
    assert _refusal(confirm_code, 1, code, SECRET) == "too_many_attempts"


def test_expired_code(db):
    code = issue_code(1, SECRET)["code"]
    db.row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    assert _refusal(confirm_code, 1, code, SECRET) == "expired"


def test_code_is_void_once_the_address_changes(db):
    code = issue_code(1, SECRET)["code"]
    db.user.email = "other@example.com"
    assert _refusal(confirm_code, 1, code, SECRET) == "expired"
