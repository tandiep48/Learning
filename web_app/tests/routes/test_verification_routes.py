"""Email verification endpoints, with the service and SMTP replaced."""
import os
import sys

import pytest
from flask import Flask
from flask_login import LoginManager

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from flask_login import UserMixin

from entity.email_verification.service import VerificationError
from routes.auth import verification_routes as routes
from service.mail_service import MailError


class Learner(UserMixin):
    id = 5
    ui_language = "en"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(routes.mail_service, "is_configured", lambda: True)
    app = Flask(__name__)
    app.secret_key = "test-secret"
    manager = LoginManager(app)
    manager.request_loader(lambda req: Learner() if req.headers.get("X-Signed-In") else None)
    manager.unauthorized_handler(lambda: ("", 401))
    app.register_blueprint(routes.verification_bp)
    with app.test_client() as c:
        yield c


SIGNED_IN = {"X-Signed-In": "1"}
SEND = "/api/auth/verify-email/send"
CONFIRM = "/api/auth/verify-email"
ISSUED = {"email": "a@example.com", "code": "012345", "lang": "en"}


def test_signed_out_is_refused(client):
    assert client.post(SEND).status_code == 401
    assert client.post(CONFIRM, json={"code": "123456"}).status_code == 401


def test_send_mails_the_code_but_never_returns_it(client, monkeypatch):
    sent = []
    monkeypatch.setattr(routes, "issue_code", lambda user_id, secret: ISSUED)
    monkeypatch.setattr(routes.mail_service, "send_mail", lambda *args: sent.append(args))
    resp = client.post(SEND, headers=SIGNED_IN)
    assert resp.status_code == 200
    to, _subject, text = sent[0]
    assert to == "a@example.com" and "012345" in text and "15" in text
    assert "012345" not in resp.get_data(as_text=True)


def test_failed_mail_drops_the_code(client, monkeypatch):
    dropped = []

    def fail(*args):
        raise MailError("refused")
    monkeypatch.setattr(routes, "issue_code", lambda user_id, secret: ISSUED)
    monkeypatch.setattr(routes, "discard_code", dropped.append)
    monkeypatch.setattr(routes.mail_service, "send_mail", fail)
    assert client.post(SEND, headers=SIGNED_IN).status_code == 502
    assert dropped == [5]


def test_send_without_smtp(client, monkeypatch):
    monkeypatch.setattr(routes.mail_service, "is_configured", lambda: False)
    assert client.post(SEND, headers=SIGNED_IN).status_code == 503


@pytest.mark.parametrize("code", [None, 123456, "12345", "abcdef", "１２３４５６", ""])
def test_malformed_codes_never_reach_the_service(client, monkeypatch, code):
    monkeypatch.setattr(routes, "confirm_code", lambda *args: pytest.fail("must not be called"))
    assert client.post(CONFIRM, json={"code": code}, headers=SIGNED_IN).status_code == 400


def test_confirm(client, monkeypatch):
    seen = []
    monkeypatch.setattr(routes, "confirm_code", lambda *args: seen.append(args))
    resp = client.post(CONFIRM, json={"code": " 123 456 "}, headers=SIGNED_IN)
    assert resp.get_json()["data"] == {"email_verified": True}
    assert seen == [(5, "123456", "test-secret")]


def test_service_refusal_is_worded(client, monkeypatch):
    def refuse(*args):
        raise VerificationError("too_many_attempts", 429)
    monkeypatch.setattr(routes, "confirm_code", refuse)
    resp = client.post(CONFIRM, json={"code": "123456"}, headers=SIGNED_IN)
    assert resp.status_code == 429
    assert resp.get_json()["error"].startswith("Too many wrong tries")
