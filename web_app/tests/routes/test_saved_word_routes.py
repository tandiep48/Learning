"""/api/vocab/saved and the sense list of /api/vocab/lookup-batch."""
import os
import sys

import pytest
from flask import Flask

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from entity.user_saved_word.service import UserSavedWordServiceError
from routes.vocab import vocab_routes


class StubUser:
    id = 7
    is_authenticated = True


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(vocab_routes, "current_user", StubUser())
    app = Flask(__name__)
    app.secret_key = "test"
    app.config["LOGIN_DISABLED"] = True
    app.register_blueprint(vocab_routes.vocab_bp)
    with app.test_client() as c:
        yield c


def test_list_returns_each_word_once_and_every_saved_sense(client, monkeypatch):
    senses = [{"word_id": 310, "cn": "还"}, {"word_id": 828, "cn": "还"}, {"word_id": 1, "cn": "书"}]
    calls = []
    monkeypatch.setattr(
        vocab_routes, "get_saved_senses", lambda *args: calls.append(args) or senses
    )

    response = client.get("/api/vocab/saved?lesson_id=GCS_1_1")

    assert response.status_code == 200
    assert response.get_json() == {"lesson_id": "GCS_1_1", "words": ["还", "书"], "senses": senses}
    assert calls == [(7, "GCS_1_1")]


def test_list_requires_lesson_id(client):
    assert client.get("/api/vocab/saved").status_code == 400


@pytest.mark.parametrize("method, target, status", [
    ("post", "add_saved_word", 201),
    ("delete", "remove_saved_word", 200),
])
def test_save_and_remove_pass_the_sense(client, monkeypatch, method, target, status):
    calls = []
    monkeypatch.setattr(
        vocab_routes, target, lambda *args: calls.append(args) or {"word_id": args[2]}
    )

    response = getattr(client, method)(
        "/api/vocab/saved", json={"lesson_id": " GCS_1_1 ", "word_id": 828}
    )

    assert response.status_code == status
    assert calls == [(7, "GCS_1_1", 828)]


@pytest.mark.parametrize("method", ["post", "delete"])
@pytest.mark.parametrize("body", [
    {"lesson_id": "GCS_1_1", "cn": "还"},
    {"lesson_id": "GCS_1_1", "word_id": 0},
    {"lesson_id": "GCS_1_1", "word_id": "abc"},
    {"lesson_id": "  ", "word_id": 828},
    {"word_id": 828},
])
def test_save_and_remove_reject_a_body_without_a_valid_sense(client, monkeypatch, method, body):
    for target in ("add_saved_word", "remove_saved_word"):
        monkeypatch.setattr(vocab_routes, target, lambda *a: pytest.fail("service called"))

    response = getattr(client, method)("/api/vocab/saved", json=body)

    assert response.status_code == 422
    assert response.get_json()["success"] is False


def test_save_maps_service_errors(client, monkeypatch):
    def conflict(*args):
        raise UserSavedWordServiceError("'还' is already in your list.", 409)
    monkeypatch.setattr(vocab_routes, "add_saved_word", conflict)

    response = client.post("/api/vocab/saved", json={"lesson_id": "GCS_1_1", "word_id": 828})

    assert response.status_code == 409
    assert response.get_json() == {"error": "'还' is already in your list."}


def test_lookup_batch_lists_the_senses_to_choose_from(client, monkeypatch):
    senses = [
        {"word_id": 310, "pinyin": "hái", "meaning_vn": "vẫn", "meaning_en": "still",
         "audio_key": "hai_310", "hsk_level": "HSK1"},
        {"word_id": 828, "pinyin": "huán", "meaning_vn": "trả lại", "meaning_en": "return",
         "audio_key": "hai_828", "hsk_level": "HSK2"},
    ]
    monkeypatch.setattr(vocab_routes, "_word_cache", {})
    monkeypatch.setattr(vocab_routes, "get_vocabulary_by_words", lambda words: [{
        "word": "还", "pinyin": "hái; huán", "meaning_vn": "vẫn; trả lại",
        "meaning_en": "still; return", "audio_key": "hai_310", "hsk_level": "HSK1",
        "senses": senses,
    }])

    response = client.get("/api/vocab/lookup-batch?words=还")

    assert response.status_code == 200
    assert response.get_json()["还"]["senses"] == senses
