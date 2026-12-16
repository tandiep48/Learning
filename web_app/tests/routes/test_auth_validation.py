"""
Credential validation on /api/auth/login, /token and /register: malformed input
is refused before any lookup, and SQL-looking text is only ever treated as data.
"""
import os
import sys

import pytest
from flask import Flask
from flask_login import LoginManager
from sqlalchemy.dialects import postgresql
from werkzeug.security import generate_password_hash

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from entity.user.repository import UserRepository
from entity.user.service import UserServiceError, _validate_password, _validate_username
from routes.auth import auth_routes

SPACED_PASSWORD = "old pass phrase"


def _user(password):
    return {"id": 1, "username": "learner", "email": "l@example.com", "level": 1,
            "password": generate_password_hash(password)}


@pytest.fixture
def lookups(monkeypatch):
    """Usernames that reached the database lookup."""
    seen = []

    def lookup(username):
        seen.append(username)
        return _user(SPACED_PASSWORD) if username == "learner" else None

    monkeypatch.setattr(auth_routes, "get_user_by_username", lookup)
    monkeypatch.setattr(auth_routes, "username_or_email_exists",
                        lambda username, email: seen.append(username) or False)
    monkeypatch.setattr(auth_routes, "avatar_url", lambda path: None)
    monkeypatch.setattr(auth_routes, "get_permissions", lambda role: frozenset())
    return seen


@pytest.fixture
def client(lookups):
    app = Flask(__name__)
    app.secret_key = "test-secret"
    LoginManager(app).user_loader(lambda uid: None)
    app.register_blueprint(auth_routes.auth_bp)
    with app.test_client() as c:
        yield c


@pytest.mark.parametrize("path", ["/api/auth/login", "/api/auth/token"])
@pytest.mark.parametrize("body", [
    {"username": "   ", "password": "secret123"},
    {"username": "learner", "password": "   "},
    {"username": "two words", "password": "secret123"},
    {"username": "tab\tname", "password": "secret123"},
    {"username": "nul\x00name", "password": "secret123"},
    {"username": {"$ne": None}, "password": "secret123"},
    {"username": "learner", "password": ["secret123"]},
    ["learner", "secret123"],
])
def test_malformed_credentials_never_reach_the_database(client, lookups, path, body):
    resp = client.post(path, json=body)
    assert resp.status_code == 400
    assert resp.get_json()["success"] is False
    assert lookups == []


def test_oversized_credentials_are_refused_without_a_lookup(client, lookups):
    for body in ({"username": "a" * 51, "password": "x"},
                 {"username": "learner", "password": "x" * 256}):
        assert client.post("/api/auth/login", json=body).status_code == 401
    assert lookups == []


def test_sql_text_is_just_an_unknown_username(client, lookups):
    resp = client.post("/api/auth/login", json={"username": "'OR'1'='1'--", "password": "x"})
    assert resp.status_code == 401
    assert lookups == ["'OR'1'='1'--"]


def test_username_lookup_is_parameterized():
    from sqlalchemy.orm import Query
    from entity.user.entity import User
    captured = {}

    class Session:
        def query(self, *entities):
            return Query(entities, session=None)

    original = Query.first
    Query.first = lambda q: captured.update(q=q)
    try:
        UserRepository(Session()).get_by_username("x'; DROP TABLE users;--")
    finally:
        Query.first = original
    compiled = captured["q"].statement.compile(dialect=postgresql.dialect())
    assert "DROP TABLE" not in str(compiled)
    assert "x'; DROP TABLE users;--" in compiled.params.values()
    assert User.__tablename__ in str(compiled)


def test_login_still_accepts_an_existing_password_with_spaces(client):
    resp = client.post("/api/auth/login",
                       json={"username": " learner ", "password": SPACED_PASSWORD})
    assert resp.status_code == 200


@pytest.mark.parametrize("username,password", [
    ("new user", "secret123"),
    ("newuser", "secret 123"),
])
def test_register_rejects_whitespace(client, lookups, username, password):
    resp = client.post("/api/auth/register", json={
        "username": username, "email": "n@example.com", "password": password})
    assert resp.status_code == 400
    assert lookups == []


def test_service_validators_reject_whitespace():
    with pytest.raises(UserServiceError):
        _validate_username("new user")
    with pytest.raises(UserServiceError):
        _validate_password("secret 123")
    assert _validate_username(" newuser ") == "newuser"
    assert _validate_password("secret123") == "secret123"
