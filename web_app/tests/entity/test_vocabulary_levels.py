import os
import sys

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

import entity.passage.entity  # noqa: F401  (target of the lesson_id foreign key)
from entity.database import Base
from entity.passage_vocabulary.entity import PassageVocabulary
from entity.vocabulary.entity import Vocabulary
from entity.vocabulary.levels import NUMBER_WORD_IDS
from entity.vocabulary.repository import VocabRepository
from number_part import NUMBER_ROWS


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[Vocabulary.__table__, PassageVocabulary.__table__])
    with Session(engine) as session:
        session.add_all([
            Vocabulary(id=59, cn="一"),
            Vocabulary(id=310, cn="还", hsk_level="HSK3"),
            Vocabulary(id=828, cn="还", hsk_level="HSK1"),
            Vocabulary(id=900, cn="简称", hsk_level="H7"),
            PassageVocabulary(lesson_id="H3_7_1", word_id=310, cn="还"),
            PassageVocabulary(lesson_id="H1_30_1", word_id=310, cn="还"),
            PassageVocabulary(lesson_id="H2_19_2", word_id=828, cn="还"),
            PassageVocabulary(lesson_id="AML_1_1", word_id=900, cn="简称"),
        ])
        session.commit()
        yield session
    engine.dispose()


def levels(session):
    return dict(session.execute(select(Vocabulary.id, Vocabulary.hsk_level)).all())


def test_a_sense_takes_the_lowest_level_of_its_own_hsk_lessons(session):
    assert VocabRepository(session).refresh_levels() == 4
    assert levels(session) == {59: "HSK1", 310: "HSK1", 828: "HSK2", 900: None}
    assert VocabRepository(session).refresh_levels() == 0


def test_only_the_given_senses_change(session):
    VocabRepository(session).refresh_levels([828])
    assert levels(session) == {59: None, 310: "HSK3", 828: "HSK2", 900: "H7"}
    assert VocabRepository(session).refresh_levels([]) == 0


def test_the_number_words_match_the_number_part():
    assert {row[1] for row in NUMBER_ROWS[:11]} == set(NUMBER_WORD_IDS)
