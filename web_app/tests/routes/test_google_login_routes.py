"""POST /api/auth/google and GET /api/auth/config. Google itself is never called."""
import os
import sys

import pytest
from flask import Flask
from flask_login import LoginManager

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from google.auth import exceptions as google_exceptions

from entity.user.google_service import UnverifiedAccountError
from routes.auth import auth_routes
from service import google_auth_service, mail_service

CLIENT_ID = "test-client.apps.googleusercontent.com"
CLAIMS = {"sub": "g-1", "email": "new@example.com", "email_verified": True, "name": "New One"}
ROW = {"id": 7, "username": "new", "email": "new@example.com", "password": None, "level": 1,
       "full_name": "New One", "email_verified": True, "google_linked": True}


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", CLIENT_ID)
    monkeypatch.setattr(auth_routes, "avatar_url", lambda path: None)
    monkeypatch.setattr(auth_routes, "get_permissions", lambda role: frozenset())
    monkeypatch.setattr(auth_routes, "record_login", lambda user_id: None)
    monkeypatch.setattr(auth_routes, "get_or_create_google_user", lambda identity: ROW)
    app = Flask(__name__)
    app.secret_key = "test-secret"
    LoginManager(app).user_loader(
        lambda uid: auth_routes._build_user(ROW) if uid == "7" else None)
    app.register_blueprint(auth_routes.auth_bp)
    with app.test_client() as c:
        yield c


def _google_returns(monkeypatch, result):
    def verify(token, request, audience, clock_skew_in_seconds=0):
        assert audience == CLIENT_ID
        if isinstance(result, Exception):
            raise result
        return result
    monkeypatch.setattr(google_auth_service.id_token, "verify_oauth2_token", verify)


def _sign_in(client):
    return client.post("/api/auth/google", json={"credential": "token"})


def test_config_tells_whether_google_is_on(client, monkeypatch):
    assert client.get("/api/auth/config").get_json()["data"] == {"google_client_id": CLIENT_ID}
    monkeypatch.setenv("GOOGLE_CLIENT_ID", " ")
    assert client.get("/api/auth/config").get_json()["data"] == {"google_client_id": None}


def test_valid_token_starts_a_session(client, monkeypatch):
    _google_returns(monkeypatch, CLAIMS)
    body = _sign_in(client).get_json()
    assert body["data"]["username"] == "new"
    assert body["data"]["verification_required"] is False
    assert client.get("/api/auth/me").status_code == 200


@pytest.mark.parametrize("result,status", [
    (ValueError("Token expired"), 401),
    (google_exceptions.GoogleAuthError("Wrong issuer"), 401),
    (google_exceptions.TransportError("down"), 502),
    ({**CLAIMS, "email_verified": False}, 403),
])
def test_refused_tokens_start_no_session(client, monkeypatch, result, status):
    _google_returns(monkeypatch, result)
    assert _sign_in(client).status_code == status
    assert client.get("/api/auth/me").status_code == 401


def test_missing_credential_and_missing_setup(client, monkeypatch):
    assert client.post("/api/auth/google", json={"credential": 5}).status_code == 400
    monkeypatch.delenv("GOOGLE_CLIENT_ID")
    assert _sign_in(client).status_code == 503


def test_email_of_an_unverified_account_is_refused(client, monkeypatch):
    def refuse(identity):
        raise UnverifiedAccountError()
    _google_returns(monkeypatch, CLAIMS)
    monkeypatch.setattr(auth_routes, "get_or_create_google_user", refuse)
    assert _sign_in(client).status_code == 409


def test_google_only_account_cannot_sign_in_with_a_password(client, monkeypatch):
    monkeypatch.setattr(auth_routes, "get_user_by_username", lambda username: ROW)
    resp = client.post("/api/auth/login", json={"username": "new", "password": "anything1"})
    assert resp.status_code == 401


@pytest.mark.parametrize("mail_on", [True, False])
def test_reminder_only_while_mail_works(client, monkeypatch, mail_on):
    monkeypatch.setattr(mail_service, "is_configured", lambda: mail_on)
    user = auth_routes._build_user({**ROW, "email_verified": False})
    assert auth_routes._serialize_user(user)["verification_required"] is mail_on
