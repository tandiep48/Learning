"""
service/bulk_import/parser.py
------------------------------
Turns an uploaded .xlsx or .csv file into rows of text, and builds the templates.
Nothing here touches the database, so it can run in a real thread (see jobs.run_blocking).
"""

from __future__ import annotations

import csv
import io
import re
import zipfile
from dataclasses import dataclass, field

import openpyxl
from openpyxl.styles import Font

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_UNZIPPED_BYTES = 60 * 1024 * 1024  # an .xlsx is a zip: stops a small file that unpacks huge
MAX_ROWS = 20_000


class ImportFileError(Exception):
    """The file as a whole cannot be read."""


@dataclass(frozen=True)
class Column:
    name: str
    help: str
    example: str = ""
    aliases: tuple[str, ...] = ()


@dataclass
class ParsedFile:
    rows: list[tuple[int, dict]] = field(default_factory=list)  # (row number in the file, cells)
    ignored_columns: list[str] = field(default_factory=list)


def _cell_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value).replace("\x00", "").strip()


def _header_name(value) -> str:
    return re.sub(r"[\s\-]+", "_", _cell_text(value).lower())


def _xlsx_rows(data: bytes, sheet_name: str):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(info.file_size for info in archive.infolist()) > MAX_UNZIPPED_BYTES:
                raise ImportFileError("The workbook is too large. Split it into smaller files.")
        book = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except ImportFileError:
        raise
    except Exception as exc:  # openpyxl raises many kinds of error on a damaged file
        raise ImportFileError("The file is not a readable .xlsx workbook.") from exc
    try:
        names = {name.strip().lower(): name for name in book.sheetnames}
        sheet = book[names.get(sheet_name.lower(), book.sheetnames[0])]
        yield from sheet.iter_rows(values_only=True)
    finally:
        book.close()


def _csv_rows(data: bytes):
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ImportFileError('Save the file as "CSV UTF-8" and upload it again.') from exc
    header = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=header.count)
    try:
        yield from csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    except csv.Error as exc:
        raise ImportFileError(f"The CSV file cannot be read: {exc}.") from exc


def parse_file(filename: str, data: bytes, columns: list[Column], required: tuple[str, ...],
               sheet_name: str) -> ParsedFile:
    """
    Read the rows under the header line; blank rows are skipped.

    Raises:
        ImportFileError: wrong type, damaged, missing a required column, empty or too long.
    """
    extension = filename.rsplit(".", 1)[-1].lower()
    if extension == "xlsx":
        lines = _xlsx_rows(data, sheet_name)
    elif extension == "csv":
        lines = _csv_rows(data)
    else:
        raise ImportFileError("Upload an .xlsx or .csv file.")

    known = {alias: c.name for c in columns for alias in (c.name, *c.aliases)}
    headers = [_header_name(cell) for cell in next(lines, ())]
    names = [known.get(header) for header in headers]
    duplicates = {name for name in names if name and names.count(name) > 1}
    if duplicates:
        raise ImportFileError(f"Column appears twice: {', '.join(sorted(duplicates))}.")
    missing = [name for name in required if name not in names]
    if missing:
        raise ImportFileError(f"Missing column in the first row: {', '.join(missing)}.")

    parsed = ParsedFile(ignored_columns=[
        header for header, name in zip(headers, names) if header and not name])
    for number, line in enumerate(lines, start=2):
        cells = {name: _cell_text(value) for name, value in zip(names, line) if name}
        if not any(cells.values()):
            continue
        if len(parsed.rows) == MAX_ROWS:
            raise ImportFileError(f"The file has more than {MAX_ROWS:,} rows. Split it up.")
        parsed.rows.append((number, cells))
    if not parsed.rows:
        raise ImportFileError("The file has no rows under its header line.")
    return parsed


def build_template(columns: list[Column], sheet_name: str) -> bytes:
    """An .xlsx with the header line and one example row, plus a sheet explaining the columns."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = sheet_name
    sheet.append([c.name for c in columns])
    sheet.append([c.example for c in columns])
    guide = book.create_sheet("Guide")
    guide.append(["Column", "What to enter"])
    for column in columns:
        guide.append([column.name, column.help])
    guide.append([])
    guide.append(["", "Blank cells leave the current value alone. Nothing is ever deleted."])
    guide.append(["", "Replace the example row before uploading."])
    for page in (sheet, guide):
        for cell in page[1]:
            cell.font = Font(bold=True)
        for cells in page.columns:
            page.column_dimensions[cells[0].column_letter].width = 22
    guide.column_dimensions["B"].width = 100
    output = io.BytesIO()
    book.save(output)
    return output.getvalue()
