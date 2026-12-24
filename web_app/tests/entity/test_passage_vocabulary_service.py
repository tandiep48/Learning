import os
import sys
from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import scoped_session, sessionmaker
from sqlalchemy.pool import StaticPool

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import entity.passage.entity  # noqa: E402,F401  (target of the lesson_id foreign key)
from entity.database import Base
from entity.passage_vocabulary import service
from entity.passage_vocabulary.entity import PassageVocabulary
from entity.vocabulary.entity import Vocabulary


def _mock_session():
    """Patch service.SessionLocal so no real DB connection is ever opened."""
    session = MagicMock()
    session_local = MagicMock(return_value=session)
    session_local.remove = MagicMock()
    return session, session_local


class FakeVocab:
    def __init__(self, cn="你好", pinyin="nǐ hǎo", meaning_vn=None, meaning_en=None,
                 audio_key=None, hsk_level=None):
        self.cn = cn
        self.pinyin = pinyin
        self.meaning_vn = meaning_vn
        self.meaning_en = meaning_en
        self.audio_key = audio_key
        self.hsk_level = hsk_level


def test_get_passage_vocab_shapes_rows_with_empty_string_fallback():
    session, session_local = _mock_session()
    repo = MagicMock()
    repo.list_vocab.return_value = [FakeVocab()]

    with patch.object(service, "SessionLocal", session_local), \
         patch.object(service, "PassageVocabularyRepository", return_value=repo):
        result = service.get_passage_vocab("H1_1_1")

    assert result == [{
        "cn": "你好", "pinyin": "nǐ hǎo", "meaning_vn": "", "meaning_en": "",
        "audio_key": "", "hsk_level": "",
    }]
    repo.list_vocab.assert_called_once_with("H1_1_1")
    session_local.remove.assert_called_once()


def test_get_passage_vocab_does_not_require_passage_to_exist():
    session, session_local = _mock_session()
    repo = MagicMock()
    repo.list_vocab.return_value = []

    with patch.object(service, "SessionLocal", session_local), \
         patch.object(service, "PassageVocabularyRepository", return_value=repo):
        assert service.get_passage_vocab("unknown") == []


# ---------------------------------------------------------------------------
# Linking senses, with the real repositories on an in-memory database
# ---------------------------------------------------------------------------

@pytest.fixture
def lessons(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine, tables=[Vocabulary.__table__, PassageVocabulary.__table__])
    factory = scoped_session(sessionmaker(bind=engine))
    factory.add_all([
        Vocabulary(id=70, cn="会", meaning_en="can"), Vocabulary(id=29025, cn="会", meaning_en="will"),
        Vocabulary(id=533, cn="自己", meaning_en="oneself"),
    ])
    factory.commit()
    monkeypatch.setattr(service, "SessionLocal", factory)
    monkeypatch.setattr(service, "_require_passage", lambda session, passage_id: None)
    yield lambda: [row["id"] for row in service.list_passage_vocab("L")["items"]]
    engine.dispose()


def fails(status, action, *args):
    with pytest.raises(service.PassageVocabularyServiceError) as error:
        action("L", *args)
    assert error.value.status_code == status
    return error.value


def test_a_word_with_one_sense_needs_no_word_id(lessons):
    assert service.add_passage_vocab("L", "自己")["word_id"] == 533
    fails(409, service.add_passage_vocab, "自己")
    service.remove_passage_vocab("L", "自己")
    assert lessons() == []
    fails(404, service.remove_passage_vocab, "自己")


def test_a_word_with_several_senses_needs_a_word_id(lessons):
    error = fails(400, service.add_passage_vocab, "会")
    assert [sense["id"] for sense in error.details["senses"]] == [70, 29025]
    fails(404, service.add_passage_vocab, "会", 533)
    fails(404, service.add_passage_vocab, "没有")
    fails(400, service.add_passage_vocab, "会", "x")
    assert lessons() == []


def test_linking_and_unlinking_updates_the_level_of_that_sense(lessons):
    def levels():
        with service.SessionLocal() as session:
            return dict(session.execute(select(Vocabulary.id, Vocabulary.hsk_level)).all())

    service.add_passage_vocab("H3_7_1", "会", 70)
    service.add_passage_vocab("H1_17_1", "会", 70)
    assert levels() == {70: "HSK1", 29025: None, 533: None}
    service.remove_passage_vocab("H1_17_1", "会")
    assert levels()[70] == "HSK3"
    service.remove_passage_vocab("H3_7_1", "会")
    assert levels()[70] is None


def test_a_lesson_shows_only_the_senses_it_teaches_on_one_card(lessons):
    service.add_passage_vocab("L", "会", 29025)
    assert [card["meaning_en"] for card in service.get_passage_vocab("L")] == ["will"]
    service.add_passage_vocab("L", "会", 70)
    assert [card["meaning_en"] for card in service.get_passage_vocab("L")] == ["can; will"]

    fails(400, service.remove_passage_vocab, "会")
    service.remove_passage_vocab("L", "会", "70")
    assert lessons() == [29025]
    service.remove_passage_vocab("L", "会")  # Only one is left, so it is clear which.
    assert lessons() == []
