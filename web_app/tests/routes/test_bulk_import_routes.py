import io
import os
import sys
from types import SimpleNamespace

import pytest
from flask import Flask
from flask_login import LoginManager, UserMixin

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from routes.auth import permissions
from routes.bulk_import import bulk_import_routes as routes
from service.bulk_import.jobs import ImportJobError
from service.bulk_import.parser import ImportFileError


class Editor(UserMixin):
    id = 3
    role = "editor"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(permissions, "get_permissions", lambda role: {"vocab:write", "vocab:read"})
    monkeypatch.setattr(routes, "create_job", lambda *args: {"args": [str(a) for a in args[:3]]})
    app = Flask(__name__)
    app.secret_key = "test-secret"
    LoginManager(app).request_loader(lambda req: Editor() if req.headers.get("X-In") else None)
    app.register_blueprint(routes.bulk_import_bp)
    with app.test_client() as c:
        yield c


IN = {"X-In": "1"}
BASE = "/api/admin/import"


def _post(client, kind="vocabulary", data=b"cn", headers=IN):
    return client.post(f"{BASE}/{kind}", data={"file": (io.BytesIO(data), "a.csv")}, headers=headers)


def test_upload_needs_the_write_permission_of_its_kind(client):
    assert _post(client).status_code == 202
    assert _post(client, "lesson").status_code == 403
    assert _post(client, "translation").status_code == 403
    assert _post(client, "grammar_context").status_code == 403
    assert _post(client, "users").status_code == 404
    assert _post(client, headers={}).status_code == 401


def test_job_needs_the_permission_too(client, monkeypatch):
    job = SimpleNamespace(kind="grammar", to_dict=lambda: {"id": "j"})
    monkeypatch.setattr(routes, "find_job", lambda job_id, user_id: job)
    monkeypatch.setattr(routes, "save_job", lambda j: j.to_dict())
    assert client.get(f"{BASE}/jobs/j", headers=IN).status_code == 403
    assert client.post(f"{BASE}/jobs/j/save", headers=IN).status_code == 403
    job.kind = "vocabulary"
    assert client.get(f"{BASE}/jobs/j", headers=IN).status_code == 200
    assert client.post(f"{BASE}/jobs/j/save", headers=IN).status_code == 202
    assert client.get(f"{BASE}/jobs/j").status_code == 401


def test_unknown_job(client):
    assert client.get(f"{BASE}/jobs/missing", headers=IN).status_code == 404


def test_file_problems(client, monkeypatch):
    assert client.post(f"{BASE}/vocabulary", headers=IN).status_code == 400
    assert _post(client, data=b"x" * (routes.MAX_FILE_BYTES + 1)).status_code == 413
    for error, status in ((ImportFileError("bad"), 400), (ImportJobError("busy", 409), 409)):
        def fail(*args, error=error):
            raise error
        monkeypatch.setattr(routes, "create_job", fail)
        resp = _post(client)
        assert resp.status_code == status and resp.get_json()["error"] == str(error)


def test_template_downloads(client):
    resp = client.get(f"{BASE}/vocabulary/template", headers=IN)
    assert resp.status_code == 200 and resp.data[:2] == b"PK"
