"""
entity/vocabulary/levels.py
----------------------------
The HSK level of a sense is the lowest level among the HSK lessons that link to it, and
NULL when none does. It is never entered by hand.

The number words are the one exception: number_part.py teaches them without any link.
"""

from sqlalchemy import case, func, select, update

from entity.passage_vocabulary.entity import PassageVocabulary
from entity.vocabulary.entity import Vocabulary

# 零 and 一 to 十 (the first rows of number_part.NUMBER_ROWS).
NUMBER_WORD_IDS = range(59, 70)
_HSK_LESSON_ID = "^H[1-9]_[0-9]+_[0-9]+$"  # Book lessons such as AML_1_1 have no level.


def level_update(word_ids: list[int] | None = None):
    """UPDATE that corrects the level of the given senses, or of every sense."""
    taught = (
        select("HSK" + func.min(func.substr(PassageVocabulary.lesson_id, 2, 1)))
        .where(
            PassageVocabulary.word_id == Vocabulary.id,
            PassageVocabulary.lesson_id.regexp_match(_HSK_LESSON_ID),
        )
        .correlate(Vocabulary)
        .scalar_subquery()
    )
    level = case((Vocabulary.id.in_(NUMBER_WORD_IDS), "HSK1"), else_=taught)
    statement = update(Vocabulary).where(Vocabulary.hsk_level.is_distinct_from(level))
    if word_ids is not None:
        statement = statement.where(Vocabulary.id.in_(word_ids))
    return statement.values(hsk_level=level)
