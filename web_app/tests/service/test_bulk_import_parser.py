import io
import os
import sys
import zipfile

import openpyxl
import pytest

sys.path.append(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))

from service.bulk_import import parser
from service.bulk_import.jobs import IMPORTERS
from service.bulk_import.parser import Column, ImportFileError, build_template, parse_file

COLUMNS = [Column("cn", "", "你好", ("word",)), Column("pinyin", ""), Column("level", "")]


def _parse(name, data):
    return parse_file(name, data, COLUMNS, ("cn",), "Words")


def _xlsx(*rows, title="Words"):
    book = openpyxl.Workbook()
    book.active.title = "Notes"
    sheet = book.create_sheet(title)
    for row in rows:
        sheet.append(row)
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()


def test_xlsx_finds_the_sheet_and_keeps_row_numbers():
    parsed = _parse("a.XLSX", _xlsx(["Word", " Pinyin ", "Level", "Extra"], ["好", "hǎo", 2.0, "x"],
                                    [None, None, None, "only ignored"], ["人", None, 3]))
    assert parsed.rows == [(2, {"cn": "好", "pinyin": "hǎo", "level": "2"}),
                           (4, {"cn": "人", "pinyin": "", "level": "3"})]
    assert parsed.ignored_columns == ["extra"]


@pytest.mark.parametrize("text", ["cn,pinyin\n好,\"a, b\"\n", "cn;pinyin\r\n好;a, b\r\n"])
def test_csv(text):
    assert _parse("a.csv", text.encode("utf-8-sig")).rows == [(2, {"cn": "好", "pinyin": "a, b"})]


@pytest.mark.parametrize("name,data,message", [
    ("a.xls", b"x", "Upload an .xlsx"),
    ("a.xlsx", b"not a zip", "not a readable"),
    ("a.csv", "cn\n好".encode("gbk"), "CSV UTF-8"),
    ("a.csv", b"pinyin\nx", "Missing column"),
    ("a.csv", b"", "Missing column"),
    ("a.csv", b"cn,word\nx,y", "appears twice"),
    ("a.csv", b"cn\n\n , \n", "no rows"),
])
def test_unreadable_files(name, data, message):
    with pytest.raises(ImportFileError, match=message):
        _parse(name, data)


def test_limits(monkeypatch):
    monkeypatch.setattr(parser, "MAX_ROWS", 2)
    with pytest.raises(ImportFileError, match="more than 2 rows"):
        _parse("a.csv", b"cn\na\nb\nc")
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("big", b"0" * (parser.MAX_UNZIPPED_BYTES + 1))
    with pytest.raises(ImportFileError, match="too large"):
        _parse("a.xlsx", bomb.getvalue())


@pytest.mark.parametrize("kind", IMPORTERS)
def test_every_template_reads_back(kind):
    importer = IMPORTERS[kind]
    data = build_template(importer.columns, importer.sheet_name)
    parsed = parse_file("t.xlsx", data, importer.columns, importer.required, importer.sheet_name)
    assert parsed.rows[0][1] == {c.name: c.example for c in importer.columns}
    assert parsed.ignored_columns == []
