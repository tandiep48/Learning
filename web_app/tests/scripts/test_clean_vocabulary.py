"""Rules of scripts/clean_vocabulary.py, using real rows of the vocabulary CSV."""
import csv
import os
import sys

import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from scripts import clean_vocabulary as cv  # noqa: E402


def source_row(**values):
    row = {
        "id": "1", "cn": "你", "zh": "你", "py": "nǐ", "audio_key": "ni_1",
        "freq": "0.862172943", "pos": "Pronoun", "vn": "bạn", "en": "you (singular)",
        "tags": "h1, second person, singular", "sematic_difficulty": "2.0",
        "sematic_tags": "Abstract, Grammar", "total_strokes_cn": "7",
        "total_strokes_zh": "7", "strokes_cn": "[7]", "strokes_zh": "[7]",
        "word_length": "1", "strokes_difficult_cn": "4.85203026391962",
        "strokes_difficult_cn_norm": "0.174638962053696",
        "strokes_difficult_zh": "4.85203026391962",
        "strokes_difficult_zh_norm": "0.125207082187738", "corpus_count": "24591.0",
    }
    return row | values


def cleaned(**values):
    return cv.clean_row(source_row(**values))[0]


def problems(*rows):
    return {(p[0], p[2], p[4]) for p in cv.find_problems([cleaned(**row) for row in rows])}


def test_columns_are_renamed_and_untouched_values_kept():
    row = cleaned()
    assert (row["pinyin"], row["meaning_en"], row["meaning_vn"]) == ("nǐ", "you (singular)", "bạn")
    assert (row["semantic_difficulty"], row["semantic_tags"]) == ("2.0", "Abstract, Grammar")
    assert row["strokes_difficult_cn"] == "4.85203026391962"
    assert not {"py", "en", "vn", "sematic_difficulty", "sematic_tags"} & row.keys()


@pytest.mark.parametrize("before, after", [
    ("Ngành kiến \u200b\u200b\u200b\u200btrúc", "Ngành kiến trúc"),
    ("t   xù", "t xù"),
    ("a\u0306n", "ăn"),
    ("zhēngduó \xa0", "zhēngduó"),
])
def test_clean_text(before, after):
    assert cv.clean_text(before) == after


@pytest.mark.parametrize("before, after", [
    ("unique, sole,only", "unique, sole, only"),
    ("sắp , sẽ", "sắp, sẽ"),
    ("động, lỗ, hầm, ,", "động, lỗ, hầm"),
    ("hold … in both hands,", "hold … in both hands"),
    ("đâm, chọc, kích thích；", "đâm, chọc, kích thích"),
    ("reception, (press）conference", "reception, (press) conference"),
    ("thể hình, khổ người。", "thể hình, khổ người."),
])
def test_meaning_punctuation(before, after):
    assert cleaned(en=before)["meaning_en"] == after


@pytest.mark.parametrize("value", [
    "More than 100,000",
    "đánh bóng (bóng rổ, bóng chuyền,...)",
    "đường chạy (đường thi chạy,…)",
    "(literally “beautiful eyebrows,” but used to mean “cute girl”)",
    "... percent",
    "MIÊU:",
    "combination of the sounds of “了（le）” and “啊（a）”",
])
def test_meaning_is_left_alone(value):
    assert cleaned(vn=value)["meaning_vn"] == value


@pytest.mark.parametrize("before, after", [
    ("Verb/Noun", "Verb / Noun"),
    ("Adjective/Number", "Adjective / Numeral"),
    ("Idiom / Verb phrase", "Idiom / Verb Phrase"),
    ("Verb-Object Phrase", "Verb-Object Phrase"),
])
def test_pos(before, after):
    assert cleaned(pos=before)["pos"] == after


@pytest.mark.parametrize("before, after", [
    ("h1, second person, singular", "second person, singular"),
    ("finance, business, h7", "finance, business"),
    ("Finance, Gaming, finance", "finance, gaming"),
    ("h7", ""),
    ("h10n1, h8", "h10n1, h8"),
])
def test_tags(before, after):
    assert cleaned(tags=before)["tags"] == after


def test_corpus_count_is_an_integer_and_empty_stays_empty():
    assert cleaned()["corpus_count"] == "24591"
    assert cleaned(corpus_count="0.0")["corpus_count"] == "0"
    assert cleaned(corpus_count="", freq="")["corpus_count"] == ""


def test_strokes_follow_a_removed_hidden_character():
    row = cleaned(
        cn="争夺\xa0", zh="爭奪\xa0", strokes_cn="[6, 6, 0]", strokes_zh="[8, 14, 0]",
        total_strokes_cn="12", total_strokes_zh="22", word_length="3",
    )
    assert (row["cn"], row["word_length"], row["strokes_cn"]) == ("争夺", "2", "[6, 6]")
    assert (row["strokes_zh"], row["total_strokes_zh"]) == ("[8, 14]", "22")
    assert row["strokes_difficult_cn"] == "6.59167373200866"


def test_stroke_formula_matches_the_source():
    expected = source_row()
    for script in ("cn", "zh"):
        columns = cv.stroke_columns(script, [7])
        assert columns.pop(f"strokes_{script}") == "[7]"
        for column, value in columns.items():
            assert float(value) == pytest.approx(float(expected[column]), rel=1e-12)


def test_audio_key_is_never_changed():
    assert cleaned(audio_key=" hai_828 ")["audio_key"] == " hai_828 "


def test_every_change_is_logged():
    _, changes = cv.clean_row(source_row(en="pavilion,kiosk", tags="place", corpus_count=""))
    assert changes == [("meaning_en", "pavilion,kiosk", "pavilion, kiosk", "comma_spacing")]


def test_a_clean_row_has_no_problems():
    assert problems({}) == set()


@pytest.mark.parametrize("values, column, problem", [
    ({"vn": "MIÊU:"}, "meaning_vn", "reading_only"),
    ({"vn": "tấn ("}, "meaning_vn", "unclosed_bracket"),
    ({"en": "bản sao"}, "meaning_en", "vietnamese_in_english"),
    ({"vn": "nói, rằng。说,"}, "meaning_vn", "chinese_in_meaning"),
    ({"en": ","}, "meaning_en", "empty"),
    ({"strokes_cn": "[7, 1]"}, "strokes_cn", "wrong_strokes"),
])
def test_problems_are_reported(values, column, problem):
    assert ("1", column, problem) in problems(values)


def test_a_meaning_after_a_reading_is_not_reading_only():
    assert problems({"vn": "PHÚC: hạnh phúc"}) == set()


def test_duplicates_are_reported_but_different_senses_are_not():
    assert problems({}, {"id": "2", "en": "thou"}) == set()
    assert problems({}, {"id": "2"}) == {("1", "id", "duplicate_entry"), ("2", "id", "duplicate_entry")}
    assert ("1", "id", "duplicate_id") in problems({}, {"en": "thou"})


def write_source(folder, *rows):
    path = folder / "vocabulary_filled.csv"
    with open(path, "w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, source_row())
        writer.writeheader()
        writer.writerows(rows)
    return path


def test_clean_file_is_written_only_when_no_problem_is_left(tmp_path):
    path = write_source(tmp_path, source_row(vn="MIÊU:"))
    assert cv.main(["--source", str(path)]) == 0
    assert (tmp_path / "vocabulary_draft.csv").exists()
    assert not (tmp_path / "vocabulary_clean.csv").exists()
    assert [r["problem"] for r in cv.read_rows(tmp_path / "vocabulary_review.csv")] == ["reading_only"]

    write_source(tmp_path, source_row())
    assert cv.main(["--source", str(path)]) == 0
    assert (tmp_path / "vocabulary_clean.csv").exists()
    assert not (tmp_path / "vocabulary_draft.csv").exists()


def test_check_writes_nothing_and_returns_the_result(tmp_path):
    path = write_source(tmp_path, source_row(vn="MIÊU:"))
    before = path.read_bytes()
    assert cv.main(["--source", str(path), "--check"]) == 1
    assert [p.name for p in tmp_path.iterdir()] == [path.name]
    assert path.read_bytes() == before


@pytest.mark.parametrize("word, before, after", [
    ("福", "PHÚC: hạnh phúc", "hạnh phúc"),
    ("静", "Tịnh, Tĩnh: yên tĩnh, lặng", "yên tĩnh, lặng"),
    ("大海", "Đại Hải: biển khơi", "biển khơi"),
    ("苗", "MIÊU:", "MIÊU:"),
    ("舞厅", "Phòng khiêu vũ: vũ trường", "Phòng khiêu vũ: vũ trường"),
    ("大年", "năm đủ: 30 ngày", "năm đủ: 30 ngày"),
])
def test_reading_before_a_meaning_is_removed(word, before, after):
    assert cv.strip_reading(before, word) == after


def test_same_english_is_reported_for_one_word_only():
    terrace = {"cn": "台", "en": "platform", "vn": "sân thượng"}
    forum = terrace | {"id": "2", "en": "Platform", "vn": "nền tảng"}
    assert problems(terrace, forum) == {
        ("1", "meaning_en", "same_english"), ("2", "meaning_en", "same_english"),
    }
    assert problems(terrace, forum | {"cn": "坛"}) == set()


def override(row_id, action, column="", new_value="", merge_into=""):
    return dict(zip(cv.OVERRIDE_COLUMNS, (row_id, action, column, new_value, merge_into)))


def overridden(*overrides):
    rows = [cleaned(), cleaned(id="2"), cleaned(id="3", zh="隻", strokes_zh="[10]")]
    return cv.apply_overrides(rows, overrides)


def test_overrides_edit_merge_and_delete():
    rows, changes = overridden(
        override("1", "edit", "meaning_en", "thou"),
        override("2", "merge", merge_into="1"),
        override("3", "delete"),
    )
    assert [(row["id"], row["meaning_en"]) for row in rows] == [("1", "thou")]
    assert changes == [
        ("1", "你", "meaning_en", "you (singular)", "thou", "override"),
        ("2", "你", "id", "2", "1", "merge"),
        ("3", "你", "id", "3", "", "delete"),
    ]


def test_new_traditional_form_updates_the_strokes():
    row = overridden(override("1", "edit", "zh", "隻"))[0][0]
    assert (row["zh"], row["strokes_zh"], row["total_strokes_zh"]) == ("隻", "[10]", "10")
    assert row["strokes_cn"] == "[7]"


@pytest.mark.parametrize("overrides", [
    [override("9", "edit", "pos", "Noun")],
    [override("1", "edit", "audio_key", "x")],
    [override("1", "edit", "id", "5")],
    [override("1", "edit", "nothing", "x")],
    [override("1", "replace", "pos", "Noun")],
    [override("1", "edit", "pos", "Noun"), override("1", "edit", "pos", "Verb")],
    [override("1", "edit", "zh", "龘")],
    [override("2", "merge")],
    [override("2", "merge", merge_into="9")],
    [override("2", "merge", merge_into="2")],
    [override("2", "merge", merge_into="3"), override("3", "delete")],
    [override("2", "edit", "pos", "Noun"), override("2", "delete")],
])
def test_wrong_overrides_stop_the_run(overrides):
    with pytest.raises(ValueError):
        overridden(*overrides)


def test_main_applies_the_overrides_file(tmp_path):
    path = write_source(tmp_path, source_row(vn="MIÊU:"))
    cv.write_csv(
        tmp_path / "vocabulary_overrides.csv", cv.OVERRIDE_COLUMNS,
        [("1", "edit", "meaning_vn", "mầm, mạ", "")],
    )
    assert cv.main(["--source", str(path)]) == 0
    assert cv.read_rows(tmp_path / "vocabulary_clean.csv")[0]["meaning_vn"] == "mầm, mạ"


@pytest.mark.parametrize("before, after, found", [
    ("Adjective, Abstract", "Abstract", set()),
    ("Object, Location", "Object", set()),
    ("Pronoun", "Pronoun", {("1", "semantic_tags", "unknown_semantic_tag")}),
])
def test_semantic_tags(before, after, found):
    assert cleaned(sematic_tags=before)["semantic_tags"] == after
    assert problems({"sematic_tags": before}) == found
