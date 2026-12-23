"""scripts/approve_vocabulary_senses.py: reviewed senses become overrides."""
import os
import sys

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from scripts import approve_vocabulary_senses as av  # noqa: E402
from scripts import clean_vocabulary as cv  # noqa: E402

ROW = {
    "id": "3073", "cn": "吨", "pinyin": "dūn", "zh": "噸", "pos": "Noun",
    "meaning_en": "metric ton", "meaning_vn": "tấn (", "semantic_tags": "Object",
}


def sense(**values):
    return ROW | {"action": "keep", "merge_into": "", "approved": ""} | values


def overrides(*senses):
    current = {
        "3073": ROW, "29161": ROW | {"id": "29161"},
        "70": ROW | {"id": "70", "cn": "会"}, "80": ROW | {"id": "80", "cn": "公吨"},
    }
    return list(av.word_overrides(senses, current))


@pytest.mark.parametrize("marks, approve_all, expected", [
    (("", ""), False, False),
    (("yes", ""), False, True),
    (("", " Y "), False, True),
    (("yes", "no"), False, False),
    (("", ""), True, True),
    (("no", ""), True, False),
])
def test_is_approved(marks, approve_all, expected):
    assert av.is_approved([sense(approved=mark) for mark in marks], approve_all) is expected


def test_unclear_mark_is_rejected():
    with pytest.raises(ValueError):
        av.is_approved([sense(approved="maybe")])


def test_only_changed_columns_become_overrides():
    assert overrides(sense()) == []
    assert overrides(
        sense(action="edit", meaning_vn="tấn (1.000 kg)"),
        sense(id="29161", action="merge", merge_into="3073", meaning_en="", meaning_vn=""),
    ) == [
        ("3073", "edit", "meaning_vn", "tấn (1.000 kg)", ""),
        ("29161", "merge", "", "", "3073"),
    ]


def test_a_merge_may_join_two_spellings():
    assert overrides(sense(action="merge", merge_into="80")) == [("3073", "merge", "", "", "80")]


def test_the_word_itself_can_be_corrected():
    assert overrides(sense(action="edit", new_cn="公吨")) == [("3073", "edit", "cn", "公吨", "")]


@pytest.mark.parametrize("values", [
    {"cn": "顿"},
    {"action": "split"},
    {"action": "merge", "merge_into": "70"},
    {"action": "merge"},
])
def test_wrong_proposals_stop_the_run(values):
    with pytest.raises(ValueError):
        overrides(sense(**values))


def write(path, rows):
    cv.write_csv(path, rows[0], (row.values() for row in rows))


def test_the_later_review_wins(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "clean_row", lambda source: (source, []))
    write(tmp_path / "vocabulary_filled.csv", [ROW])
    for name, meaning in zip(av.REVIEWS, ("tấn", "tấn (1.000 kg)")):
        write(tmp_path / name, [sense(meaning_vn=meaning, approved="yes")])
        assert av.main(["--folder", str(tmp_path)]) == 0
        saved = cv.read_rows(tmp_path / "vocabulary_overrides.csv")
        assert [row["new_value"] for row in saved] == [meaning]


def test_main_keeps_other_overrides_and_skips_unapproved_words(tmp_path, monkeypatch):
    monkeypatch.setattr(cv, "clean_row", lambda source: (source, []))
    write(tmp_path / "vocabulary_filled.csv", [ROW, ROW | {"id": "1", "cn": "你"}])
    write(tmp_path / "vocabulary_sense_review.csv", [
        sense(meaning_vn="tấn", approved="yes"),
        sense(id="1", cn="你", meaning_vn="bạn"),
    ])
    path = tmp_path / "vocabulary_overrides.csv"
    cv.write_csv(path, cv.OVERRIDE_COLUMNS, [
        ("20003", "edit", "pos", "Noun", ""), ("3073", "edit", "pos", "Old", ""),
    ])

    def saved():
        return [(row["id"], row["column"], row["new_value"]) for row in cv.read_rows(path)]

    for _ in range(2):
        assert av.main(["--folder", str(tmp_path)]) == 0
        assert saved() == [("3073", "meaning_vn", "tấn"), ("20003", "pos", "Noun")]
    assert av.main(["--folder", str(tmp_path), "--all"]) == 0
    assert saved()[0] == ("1", "meaning_vn", "bạn")
