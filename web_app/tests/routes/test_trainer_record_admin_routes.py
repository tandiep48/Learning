"""
/api/admin/trainer-record: permission split (query = user:read, marking =
user:write) and body validation. The service is patched, so no DB is touched.
"""
import os
import sys
from datetime import date
from types import SimpleNamespace

import pytest
from flask import Flask

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from routes.auth import permissions
from routes.trainer_record import trainer_record_admin_routes as routes

COUNTS = {"vocab_records": 2, "lesson_records": 1, "learners": 1}
BASE = "/api/admin/trainer-record"


@pytest.fixture
def make_client(monkeypatch):
    def make(*perms, signed_in=True):
        monkeypatch.setattr(permissions, "current_user",
                            SimpleNamespace(is_authenticated=signed_in, role="r"))
        monkeypatch.setattr(permissions, "get_permissions", lambda role: frozenset(perms))
        app = Flask(__name__)
        app.register_blueprint(routes.trainer_record_admin_bp)
        return app.test_client()
    return make


@pytest.fixture
def marked(monkeypatch):
    calls = []
    monkeypatch.setattr(routes, "preview_old_data", lambda level: COUNTS)
    monkeypatch.setattr(routes, "mark_old_data", lambda level: calls.append(level) or COUNTS)
    return calls


def test_reader_can_preview_but_not_mark(make_client, marked):
    client = make_client("user:read")
    resp = client.post(f"{BASE}/old-data/query", json={"level": 3})
    assert resp.get_json() == {"success": True, "data": COUNTS}
    assert client.post(f"{BASE}/old-data", json={"level": 3}).status_code == 403
    assert marked == []


def test_signed_out_is_401(make_client, marked):
    assert make_client(signed_in=False).post(f"{BASE}/old-data", json={"level": 3}).status_code == 401


def test_writer_marks_the_level(make_client, marked):
    resp = make_client("user:write").post(f"{BASE}/old-data", json={"level": 3})
    assert resp.status_code == 200
    assert marked == [3]


@pytest.mark.parametrize("body", [{}, {"level": 0}, {"level": 10}, {"level": "3"},
                                  {"level": True}, {"level": 3, "all": True}, []])
def test_invalid_level_is_422(make_client, marked, body):
    assert make_client("user:write").post(f"{BASE}/old-data", json=body).status_code == 422
    assert marked == []


def test_activity_passes_the_validated_query(make_client, monkeypatch):
    seen = {}
    monkeypatch.setattr(routes, "get_activity", lambda **kw: seen.update(kw) or {"items": []})
    resp = make_client("user:read").post(f"{BASE}/activity/query", json={
        "period": "week", "date_from": "2026-11-02", "date_to": "2026-11-29"})
    assert resp.status_code == 200
    assert seen == {"period": "week", "date_from": date(2026, 11, 2),
                    "date_to": date(2026, 11, 29), "include_old": False}


@pytest.mark.parametrize("body", [
    {"date_from": "2026-11-02"},
    {"date_from": "2026-11-30", "date_to": "2026-11-01"},
    {"date_from": "2020-01-01", "date_to": "2026-11-01"},
    {"date_from": "2026-11-01", "date_to": "2026-11-02", "period": "hour"},
    {"date_from": "x' OR 1=1", "date_to": "2026-11-02"},
])
def test_invalid_activity_query_is_422(make_client, body):
    assert make_client("user:read").post(f"{BASE}/activity/query", json=body).status_code == 422
