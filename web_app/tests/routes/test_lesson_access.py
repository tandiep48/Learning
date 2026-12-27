"""Free learning: what a visitor without an account may read."""
import os
import sys

import pytest
from flask import Flask, jsonify
from flask_login import LoginManager, UserMixin

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from routes.auth.lesson_access import is_free_lesson
from routes.lesson import lesson_routes
from routes.translation import translation_routes
from routes.vocab import vocab_routes


class Learner(UserMixin):
    id = 1
    ui_language = "vi"


@pytest.fixture
def client(monkeypatch):
    lines = [{"tokens": ["你", "好"]}]
    monkeypatch.setattr(lesson_routes, "get_passage_content", lambda pid: {"lines": lines})
    monkeypatch.setattr(lesson_routes, "get_passage_vocab", lambda pid: [])
    monkeypatch.setattr(lesson_routes, "get_passage_book_code", lambda pid: None)
    monkeypatch.setattr(lesson_routes, "get_grammar_for_lesson", lambda level, lesson: [])
    monkeypatch.setattr(lesson_routes, "build_lesson_tasks", lambda ids, mode, lang: [{"lang": lang}])
    monkeypatch.setattr(translation_routes, "get_lesson_translations", lambda level, lesson: [])
    monkeypatch.setattr(vocab_routes, "get_passage_content", lambda pid: {"lines": lines})
    monkeypatch.setattr(vocab_routes, "get_passage_vocab", lambda pid: [])
    monkeypatch.setattr(vocab_routes, "get_passage_book_code", lambda pid: None)
    monkeypatch.setattr(vocab_routes, "_word_cache", {"好": {"pinyin": "hǎo"}, "人": {"pinyin": "rén"}})
    monkeypatch.setattr(vocab_routes, "get_vocabulary_by_words", lambda words: [])
    app = Flask(__name__)
    app.secret_key = "test-secret"
    manager = LoginManager(app)
    manager.request_loader(lambda req: Learner() if req.headers.get("X-In") else None)
    manager.unauthorized_handler(lambda: (jsonify({"error": "Authentication required."}), 401))
    for bp in (lesson_routes.lesson_bp, translation_routes.translation_bp, vocab_routes.vocab_bp):
        app.register_blueprint(bp)
    with app.test_client() as c:
        yield c


@pytest.mark.parametrize("lesson_id,free", [
    ("H1_1_1", True), ("H9_2_14", True), ("H1_3_1", False), ("H1_20_1", False),
    ("H1_5_99", False), ("H79_1_1", False), ("H10_1_1", False), ("AML_1_1", False),
    ("H1_2", False), ("H1_2_%", False), ("H1_0_1", False), ("H1_2_1 ", False), ("", False),
    (None, False), (["H1_1_1"], False),
])
def test_first_two_lessons_of_each_level_are_free(lesson_id, free):
    assert is_free_lesson(lesson_id) is free


def _get(path):
    return lambda c, **kw: c.get(path, **kw)


def _post(path, body):
    return lambda c, **kw: c.post(path, json=body, **kw)


@pytest.mark.parametrize("free,locked", [
    (_get("/api/lesson/passage/H2_2_1"), _get("/api/lesson/passage/H2_3_1")),
    (_get("/api/lesson/vocab/H2_1_1"), _get("/api/lesson/vocab/AML_1_1")),
    (_get("/api/lesson/grammar/H2_2_1"), _get("/api/lesson/grammar/H2_3_1")),
    (_get("/api/translation/lesson?hsk_level=HSK2&lesson=2"),
     _get("/api/translation/lesson?hsk_level=HSK2&lesson=x3")),
    (_get("/api/translation/lesson?hsk_level=2&lesson=1"),
     _get("/api/translation/lesson?hsk_level=2&lesson=12")),
    (_post("/api/lesson/start", {"lesson_ids": ["H1_2_1", "H1_2_2"], "mode": "master"}),
     _post("/api/lesson/start", {"lesson_ids": ["H1_2_1", "H1_3_1"], "mode": "master"})),
    (_post("/api/vocab/words", {"lesson_id": "H1_2_1"}),
     _post("/api/vocab/words", {"lesson_id": "H1_2_1", "words": ["人"]})),
    (_get("/api/vocab/lookup-batch?lesson_id=H1_2_1&words=好"),
     _get("/api/vocab/lookup-batch?words=好")),
])
def test_visitors_get_free_lessons_only(client, free, locked):
    assert free(client).status_code == 200
    assert locked(client).status_code == 401
    assert locked(client, headers={"X-In": "1"}).status_code == 200


def test_visitors_cannot_send_huge_lists(client):
    body = {"lesson_ids": ["H1_2_1"] * 51}
    assert client.post("/api/lesson/start", json=body).status_code == 401


def test_visitors_look_up_only_the_words_of_the_lesson(client):
    resp = client.get("/api/vocab/lookup-batch?lesson_id=H1_2_1&words=好,人")
    assert list(resp.get_json()) == ["好"]


def test_progress_still_needs_an_account(client):
    for path in ("/api/lesson/submit", "/api/lesson/part-complete", "/api/lesson/milestone",
                 "/api/vocab/submit-batch", "/api/vocab/saved"):
        assert client.post(path, json={"lesson_id": "H1_2_1"}).status_code == 401


def test_language_of_a_visitor_comes_from_the_browser(client):
    def lang(**headers):
        body = {"lesson_id": "H1_2_1"}
        return client.post("/api/lesson/start", json=body, headers=headers).get_json()["tasks"][0]["lang"]
    assert lang() == "vi"
    assert lang(**{"X-UI-Language": "en"}) == "en"
    assert lang(**{"X-UI-Language": "xx"}) == "vi"
    assert lang(**{"X-UI-Language": "en", "X-In": "1"}) == "vi"  # the account's own setting wins
