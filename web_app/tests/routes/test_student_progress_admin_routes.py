"""
/api/admin/student-progress: needs student_progress:read, validates bodies and maps
service errors. The service is patched, so no DB is touched.
"""
import os
import sys
from datetime import date
from types import SimpleNamespace

import pytest
from flask import Flask

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from entity.student_progress.service import StudentProgressError
from routes.auth import permissions
from routes.student_progress import student_progress_admin_routes as routes
from routes.trainer_record import trainer_record_admin_bp

BASE = "/api/admin/student-progress"
ANALYST = ("manage:access", "student_progress:read")
RANGE = {"date_from": "2026-11-02", "date_to": "2026-11-29"}


@pytest.fixture
def make_client(monkeypatch):
    def make(*perms, signed_in=True):
        monkeypatch.setattr(permissions, "current_user",
                            SimpleNamespace(is_authenticated=signed_in, role="r"))
        monkeypatch.setattr(permissions, "get_permissions", lambda role: frozenset(perms))
        app = Flask(__name__)
        app.register_blueprint(routes.student_progress_admin_bp)
        app.register_blueprint(trainer_record_admin_bp)
        return app.test_client()
    return make


@pytest.fixture
def calls(monkeypatch):
    seen = []
    monkeypatch.setattr(routes, "list_students", lambda **kw: seen.append(kw) or {"items": []})
    monkeypatch.setattr(routes, "get_student_progress", lambda uid: seen.append(uid) or {"id": uid})
    monkeypatch.setattr(routes, "get_activity", lambda uid, **kw: seen.append((uid, kw)) or {})
    return seen


def _requests(client):
    return [
        client.post(f"{BASE}/query", json={}),
        client.get(f"{BASE}/4"),
        client.post(f"{BASE}/4/activity/query", json=RANGE),
    ]


def test_analyst_can_read_everything_here(make_client, calls):
    assert [r.status_code for r in _requests(make_client(*ANALYST))] == [200, 200, 200]
    assert calls == [
        {"page": 1, "page_size": 20, "search": None},
        4,
        (4, {"period": "day", "date_from": date(2026, 11, 2),
             "date_to": date(2026, 11, 29), "include_old": False}),
    ]


def test_analyst_cannot_touch_old_data(make_client):
    client = make_client(*ANALYST)
    for path in ("old-data", "old-data/query"):
        assert client.post(f"/api/admin/trainer-record/{path}", json={"level": 1}).status_code == 403


@pytest.mark.parametrize("perms,signed_in,status", [
    (("manage:access", "vocab:read"), True, 403), ((), False, 401),
])
def test_other_roles_are_refused(make_client, calls, perms, signed_in, status):
    client = make_client(*perms, signed_in=signed_in)
    assert [r.status_code for r in _requests(client)] == [status] * 3
    assert calls == []


def test_unknown_student_is_404(make_client, monkeypatch):
    def missing(uid):
        raise StudentProgressError("Student not found.", 404)
    monkeypatch.setattr(routes, "get_student_progress", missing)
    resp = make_client(*ANALYST).get(f"{BASE}/4")
    assert resp.status_code == 404
    assert resp.get_json() == {"success": False, "error": "Student not found."}


@pytest.mark.parametrize("path,body", [
    ("query", {"page": 0}),
    ("query", {"role": "admin"}),
    ("4/activity/query", {"date_from": "2026-11-02"}),
    ("4/activity/query", {"date_from": "2026-11-30", "date_to": "2026-11-01"}),
    ("4/activity/query", {"date_from": "2020-01-01", "date_to": "2026-11-01"}),
    ("4/activity/query", {**RANGE, "period": "hour"}),
    ("4/activity/query", {"date_from": "x' OR 1=1", "date_to": "2026-11-02"}),
])
def test_invalid_body_is_422(make_client, calls, path, body):
    assert make_client(*ANALYST).post(f"{BASE}/{path}", json=body).status_code == 422
    assert calls == []
