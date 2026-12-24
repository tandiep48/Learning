import os
import sys
from unittest.mock import MagicMock, patch

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from entity.user_saved_word import service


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


def test_get_user_saved_vocab_shapes_rows_with_empty_string_fallback():
    session, session_local = _mock_session()
    repo = MagicMock()
    repo.list_vocab.return_value = [FakeVocab()]

    with patch.object(service, "SessionLocal", session_local), \
         patch.object(service, "UserSavedWordRepository", return_value=repo):
        result = service.get_user_saved_vocab(1, "H1_1_1")

    assert result == [{
        "cn": "你好", "pinyin": "nǐ hǎo", "meaning_vn": "", "meaning_en": "",
        "audio_key": "", "hsk_level": "",
    }]
    repo.list_vocab.assert_called_once_with(1, "H1_1_1")
    session_local.remove.assert_called_once()


def test_get_user_saved_vocab_by_book_shapes_rows_with_empty_string_fallback():
    session, session_local = _mock_session()
    repo = MagicMock()
    repo.list_vocab_by_book.return_value = [
        FakeVocab(cn="谢谢", pinyin="xièxie", meaning_en="thanks", hsk_level="1"),
    ]

    with patch.object(service, "SessionLocal", session_local), \
         patch.object(service, "UserSavedWordRepository", return_value=repo):
        result = service.get_user_saved_vocab_by_book(7, "HSK1")

    assert result == [{
        "cn": "谢谢", "pinyin": "xièxie", "meaning_vn": "", "meaning_en": "thanks",
        "audio_key": "", "hsk_level": "1",
    }]
    repo.list_vocab_by_book.assert_called_once_with(7, "HSK1")
    session_local.remove.assert_called_once()


def test_get_user_saved_vocab_by_book_returns_empty_when_no_rows():
    session, session_local = _mock_session()
    repo = MagicMock()
    repo.list_vocab_by_book.return_value = []

    with patch.object(service, "SessionLocal", session_local), \
         patch.object(service, "UserSavedWordRepository", return_value=repo):
        assert service.get_user_saved_vocab_by_book(7, "HSK1") == []

    session_local.remove.assert_called_once()


# ----------------------------------------------------------------------
# get_user_saved_book_passages
# ----------------------------------------------------------------------

def test_get_user_saved_book_passages_returns_repository_rows():
    session, session_local = _mock_session()
    repo = MagicMock()
    repo.list_book_passage_ids.return_value = ["GCS_1_1", "GCS_1_2"]

    with patch.object(service, "SessionLocal", session_local), \
         patch.object(service, "UserSavedWordRepository", return_value=repo):
        result = service.get_user_saved_book_passages(7, "  GCS  ")

    assert result == ["GCS_1_1", "GCS_1_2"]
    repo.list_book_passage_ids.assert_called_once_with(7, "GCS")
    session_local.remove.assert_called_once()


def test_get_user_saved_book_passages_skips_db_without_book_code():
    session, session_local = _mock_session()

    with patch.object(service, "SessionLocal", session_local):
        assert service.get_user_saved_book_passages(7, "") == []
        assert service.get_user_saved_book_passages(7, None) == []

    session_local.assert_not_called()


# ----------------------------------------------------------------------
# get_competition_book_words
# ----------------------------------------------------------------------

def test_get_competition_book_words_shapes_rows_for_the_vocab_trainer():
    session, session_local = _mock_session()
    repo = MagicMock()
    repo.list_vocab_for_users_in_passages.return_value = [
        FakeVocab(cn="书", pinyin="shū", meaning_vn="sách", hsk_level="1"),
    ]

    with patch.object(service, "SessionLocal", session_local), \
         patch.object(service, "UserSavedWordRepository", return_value=repo):
        result = service.get_competition_book_words(["3", 4], ["GCS_1_1"])

    assert result == [{
        "word": "书", "cn": "书", "pinyin": "shū", "meaning_vn": "sách",
        "meaning_en": "", "audio_key": "", "level": "1",
    }]
    repo.list_vocab_for_users_in_passages.assert_called_once_with([3, 4], ["GCS_1_1"])
    session_local.remove.assert_called_once()


def test_get_competition_book_words_skips_db_when_either_side_is_empty():
    session, session_local = _mock_session()

    with patch.object(service, "SessionLocal", session_local):
        assert service.get_competition_book_words([], ["GCS_1_1"]) == []
        assert service.get_competition_book_words([1], []) == []
        assert service.get_competition_book_words(None, None) == []

    session_local.assert_not_called()


# ----------------------------------------------------------------------
# get_saved_senses / add_saved_word / remove_saved_word
# ----------------------------------------------------------------------

class FakeSaved:
    def __init__(self, word_id, cn):
        self.word_id = word_id
        self.cn = cn


def test_get_saved_senses_returns_word_id_and_word():
    session, session_local = _mock_session()
    repo = MagicMock()
    repo.list_saved.return_value = [FakeSaved(310, "还"), FakeSaved(828, "还")]

    with patch.object(service, "SessionLocal", session_local), \
         patch.object(service, "UserSavedWordRepository", return_value=repo):
        result = service.get_saved_senses(7, "GCS_1_1")

    assert result == [{"word_id": 310, "cn": "还"}, {"word_id": 828, "cn": "还"}]
    repo.list_saved.assert_called_once_with(7, "GCS_1_1")
    session_local.remove.assert_called_once()


def _add(word_id=828, *, passage=True, sense=True, exists=False):
    session, session_local = _mock_session()
    repo = MagicMock()
    repo.exists.return_value = exists
    passages, vocab = MagicMock(), MagicMock()
    passages.get_by_id.return_value = object() if passage else None
    vocab.get_by_id.return_value = FakeVocab(cn="还", pinyin="huán") if sense else None

    with patch.object(service, "SessionLocal", session_local), \
         patch.object(service, "PassageRepository", return_value=passages), \
         patch.object(service, "VocabRepository", return_value=vocab), \
         patch.object(service, "UserSavedWordRepository", return_value=repo):
        try:
            return service.add_saved_word(7, "GCS_1_1", word_id), session, repo, None
        except service.UserSavedWordServiceError as error:
            return None, session, repo, error


def test_add_saved_word_stores_the_sense_with_its_word():
    result, session, repo, error = _add()

    assert error is None
    assert result == {"message": "'还' saved.", "lesson_id": "GCS_1_1", "word_id": 828, "cn": "还"}
    repo.add.assert_called_once_with(7, "GCS_1_1", 828, "还")
    session.commit.assert_called_once()


def test_add_saved_word_rejects_an_unknown_passage():
    _, session, repo, error = _add(passage=False)

    assert error.status_code == 404
    repo.add.assert_not_called()
    session.rollback.assert_called_once()


def test_add_saved_word_rejects_an_unknown_sense():
    _, _, repo, error = _add(sense=False)

    assert error.status_code == 404
    assert "828" in error.message
    repo.add.assert_not_called()


def test_add_saved_word_rejects_a_sense_already_saved():
    _, _, repo, error = _add(exists=True)

    assert error.status_code == 409
    repo.exists.assert_called_once_with(7, "GCS_1_1", 828)
    repo.add.assert_not_called()


def test_remove_saved_word_removes_only_that_sense():
    session, session_local = _mock_session()
    repo = MagicMock()
    repo.remove.return_value = True

    with patch.object(service, "SessionLocal", session_local), \
         patch.object(service, "UserSavedWordRepository", return_value=repo):
        result = service.remove_saved_word(7, "GCS_1_1", 828)

    assert result["word_id"] == 828
    repo.remove.assert_called_once_with(7, "GCS_1_1", 828)
    session.commit.assert_called_once()


def test_remove_saved_word_404s_when_not_saved():
    session, session_local = _mock_session()
    repo = MagicMock()
    repo.remove.return_value = False

    with patch.object(service, "SessionLocal", session_local), \
         patch.object(service, "UserSavedWordRepository", return_value=repo):
        try:
            service.remove_saved_word(7, "GCS_1_1", 828)
        except service.UserSavedWordServiceError as error:
            assert error.status_code == 404
        else:
            raise AssertionError("expected a 404")

    session.commit.assert_not_called()
    session.rollback.assert_called_once()
