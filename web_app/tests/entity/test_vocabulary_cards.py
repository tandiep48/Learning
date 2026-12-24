import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from entity.vocabulary.cards import word_cards
from entity.vocabulary.entity import Vocabulary


def sense(cn, pinyin, en, vn, audio=None, level=None):
    return Vocabulary(cn=cn, pinyin=pinyin, meaning_en=en, meaning_vn=vn, audio_key=audio, hsk_level=level)


def test_the_senses_of_a_word_share_one_card():
    cards = word_cards([
        sense("会", "huì", "can", "biết", "hui_70", "HSK2"),
        sense("还", "hái", "still", "vẫn", "hai_310", "HSK1"),
        sense("会", "huì", "will", "sẽ", "hui_70", "HSK1"),
        sense("还", "huán", "return", "trả lại", "hai_828", "HSK2"),
    ])
    assert cards == [
        {"cn": "会", "pinyin": "huì", "meaning_en": "can; will", "meaning_vn": "biết; sẽ",
         "audio_key": "hui_70", "hsk_level": "HSK1"},
        {"cn": "还", "pinyin": "hái; huán", "meaning_en": "still; return",
         "meaning_vn": "vẫn; trả lại", "audio_key": "hai_310", "hsk_level": "HSK1"},
    ]


def test_empty_values_become_empty_text():
    assert word_cards([sense("扎", None, "", None), sense("扎", "zā", "tie", None)]) == [
        {"cn": "扎", "pinyin": "zā", "meaning_en": "tie", "meaning_vn": "",
         "audio_key": "", "hsk_level": ""},
    ]
    assert word_cards([]) == []
