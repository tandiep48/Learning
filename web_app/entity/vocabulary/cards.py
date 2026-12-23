"""
entity/vocabulary/cards.py
---------------------------
Turns `vocabulary` rows into word cards.

`vocabulary` has one row per sense, but learners study, save and master a word by its
text, and every client keys its cards by `cn`. So the senses of a word share one card.
"""

from entity.vocabulary.entity import Vocabulary


def _join(values) -> str:
    return "; ".join(dict.fromkeys(value for value in values if value))


def word_cards(senses: list[Vocabulary]) -> list[dict]:
    """One card per word, in the order the words first appear in `senses`.

    Pinyin and meanings are joined in the order given. The audio is the first sense's,
    and the level is the lowest one.
    """
    words: dict[str, list[Vocabulary]] = {}
    for sense in senses:
        words.setdefault(sense.cn, []).append(sense)
    return [
        {
            "cn": cn,
            "pinyin": _join(s.pinyin for s in group),
            "meaning_vn": _join(s.meaning_vn for s in group),
            "meaning_en": _join(s.meaning_en for s in group),
            "audio_key": next((s.audio_key for s in group if s.audio_key), ""),
            "hsk_level": min((s.hsk_level for s in group if s.hsk_level), default=""),
        }
        for cn, group in words.items()
    ]
