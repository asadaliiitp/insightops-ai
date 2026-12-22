"""Read one CSV, or one chosen XLSX sheet, as literal text.

Every value is kept exactly as text beside its source row number. Limits are checked
while streaming, before a full table exists in memory. Workbook content is never executed.
"""

from __future__ import annotations

import csv
import hashlib
import io
import re
import zipfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import PurePath, PureWindowsPath
from typing import Any

import openpyxl
import pandas as pd
from openpyxl.utils import get_column_letter

from . import config
from .contracts import Column, FileType, Notice, SourceInfo
from .errors import ErrorCode, InsightOpsError
from .values import is_blank

PARSER_VERSION = "1"
ROW_COLUMN = "source_row"
_OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
_ZIP_MAGIC = b"PK\x03\x04"
_ZERO_PADDED_FORMAT = re.compile(r"0{2,}")


@dataclass(frozen=True)
class ParsedTable:
    columns: tuple[Column, ...]
    # source_row (int) followed by c01, c02, ... holding literal text. "" means empty.
    frame: pd.DataFrame
    notices: tuple[Notice, ...]


def clean_filename(filename: str) -> str:
    """Drop any folder part and control characters from a browser-supplied name."""
    name = PurePath(PureWindowsPath(filename).name).name
    return "".join(ch for ch in name if ch.isprintable()).strip()[:200] or "unnamed"


def inspect_source(filename: str, data: bytes) -> SourceInfo:
    """Check size and real content, and list worksheets without choosing one."""
    filename = clean_filename(filename)
    try:
        file_type = _detect_type(filename, data)
        sheets: tuple[str, ...] = ()
        if file_type is FileType.XLSX:
            _check_archive(data)
            workbook = _open_workbook(data)
            try:
                sheets = tuple(ws.title for ws in workbook.worksheets)
            finally:
                workbook.close()
            if not sheets:
                raise InsightOpsError(
                    ErrorCode.EMPTY_FILE,
                    "The workbook has no worksheets.",
                    "Save the data on a normal worksheet and upload the file again.",
                )
    except InsightOpsError as error:
        raise error.located(filename, None) from error.__cause__
    return SourceInfo(
        filename=filename,
        file_type=file_type,
        fingerprint=hashlib.sha256(data).hexdigest(),
        byte_size=len(data),
        sheets=sheets,
    )


def parse_source(info: SourceInfo, data: bytes, sheet: str | None = None) -> ParsedTable:
    try:
        if info.file_type is FileType.CSV:
            return _parse_csv(data)
        if sheet is None:
            raise InsightOpsError(
                ErrorCode.SHEET_REQUIRED,
                "This workbook needs a worksheet choice.",
                "Choose the sheet that holds the data. InsightOps does not guess.",
            )
        if sheet not in info.sheets:
            raise InsightOpsError(
                ErrorCode.SHEET_NOT_FOUND,
                "The chosen worksheet is not in this workbook.",
                "Choose one of the listed sheets.",
            )
        return _parse_xlsx(data, sheet)
    except InsightOpsError as error:
        raise error.located(info.filename, sheet) from error.__cause__


# --- File checks -------------------------------------------------------------------


def _detect_type(filename: str, data: bytes) -> FileType:
    if not data:
        raise InsightOpsError(
            ErrorCode.EMPTY_FILE, "The file is empty.", "Export the data again and re-upload."
        )
    if len(data) > config.MAX_FILE_BYTES:
        raise InsightOpsError(
            ErrorCode.FILE_TOO_LARGE,
            f"The file is {len(data):,} bytes. The limit is {config.MAX_FILE_BYTES:,}.",
            "Export a shorter period or fewer columns.",
        )
    suffix = PurePath(filename).suffix.lower()
    if suffix not in {".csv", ".xlsx"}:
        raise InsightOpsError(
            ErrorCode.UNSUPPORTED_FORMAT,
            "Only .csv and .xlsx files are supported.",
            "Save the data as UTF-8 CSV or as an Excel .xlsx workbook.",
        )
    if data.startswith(_OLE_MAGIC):
        raise InsightOpsError(
            ErrorCode.PROTECTED_WORKBOOK,
            "This is a password-protected workbook or an older .xls file.",
            "Remove the password in Excel and save a copy as .xlsx.",
        )
    is_zip = data.startswith(_ZIP_MAGIC)
    if suffix == ".xlsx":
        if not is_zip:
            raise InsightOpsError(
                ErrorCode.CONTENT_MISMATCH,
                "The name ends in .xlsx but the content is not an Excel workbook.",
                "Open the file in Excel and save it as .xlsx.",
            )
        return FileType.XLSX
    if is_zip or data.startswith(b"%PDF"):
        raise InsightOpsError(
            ErrorCode.CONTENT_MISMATCH,
            "The name ends in .csv but the content is not text.",
            "Export the data as UTF-8 CSV, or use the correct file extension.",
        )
    return FileType.CSV


def _check_archive(data: bytes) -> None:
    """Measure real expansion in small chunks. Declared sizes cannot be trusted."""
    unsafe = "Open the workbook in Excel, copy the values to a new workbook and save it."
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = archive.infolist()
            names = {m.filename for m in members}
            if len(members) > config.MAX_ARCHIVE_MEMBERS:
                raise InsightOpsError(
                    ErrorCode.UNSAFE_ARCHIVE, "The workbook contains too many parts.", unsafe
                )
            if any(m.flag_bits & 0x1 for m in members):
                raise InsightOpsError(
                    ErrorCode.PROTECTED_WORKBOOK,
                    "The workbook is encrypted.",
                    "Remove the password in Excel and save a copy as .xlsx.",
                )
            if "[Content_Types].xml" not in names or "xl/workbook.xml" not in names:
                raise InsightOpsError(
                    ErrorCode.CONTENT_MISMATCH,
                    "The file is a zip archive, not an Excel workbook.",
                    "Upload the .xlsx workbook itself.",
                )
            expanded = 0
            for member in members:
                tail = b""
                with archive.open(member) as part:
                    while chunk := part.read(1 << 20):
                        expanded += len(chunk)
                        if expanded > config.MAX_ARCHIVE_BYTES:
                            raise InsightOpsError(
                                ErrorCode.UNSAFE_ARCHIVE,
                                "The workbook expands to more data than is allowed.",
                                unsafe,
                            )
                        # Excel never writes a DTD. One here means an entity attack.
                        if member.filename.endswith((".xml", ".rels")):
                            window = tail + chunk
                            if b"<!DOCTYPE" in window or b"<!ENTITY" in window:
                                raise InsightOpsError(
                                    ErrorCode.UNSAFE_ARCHIVE,
                                    "The workbook contains XML that Excel does not produce.",
                                    unsafe,
                                )
                            tail = chunk[-16:]
    except (zipfile.BadZipFile, NotImplementedError, EOFError, OSError, RuntimeError) as cause:
        raise _unreadable_workbook() from cause
    except Exception as cause:
        if isinstance(cause, InsightOpsError):
            raise
        raise _unreadable_workbook() from cause  # zlib and lzma raise their own types


def _unreadable_workbook() -> InsightOpsError:
    return InsightOpsError(
        ErrorCode.UNREADABLE_FILE,
        "The workbook is damaged or could not be read.",
        "Open it in Excel, save a new .xlsx copy and upload that.",
    )


def _open_workbook(data: bytes) -> Any:
    try:
        # data_only=False keeps formulas visible so they can be rejected, not trusted.
        return openpyxl.load_workbook(
            io.BytesIO(data), read_only=True, data_only=False, keep_links=False
        )
    except Exception as cause:
        raise _unreadable_workbook() from cause


# --- Shared table rules ------------------------------------------------------------


def _build_columns(header: list[str]) -> tuple[Column, ...]:
    if len(header) > config.MAX_COLUMNS:
        raise InsightOpsError(
            ErrorCode.TOO_MANY_COLUMNS,
            f"The table has {len(header):,} columns. The limit is {config.MAX_COLUMNS}.",
            "Remove columns you do not need and re-upload.",
            rows=(1,),
        )
    blanks = [get_column_letter(i) for i, name in enumerate(header, 1) if is_blank(name)]
    if not header or blanks:
        where = f" in column {', '.join(blanks[:5])}" if blanks else ""
        raise InsightOpsError(
            ErrorCode.BLANK_HEADER,
            f"Row 1 has a blank heading{where}.",
            "Put one heading above every column in row 1. Remove title rows above the table.",
            rows=(1,),
        )
    seen: dict[str, str] = {}
    for name in header:
        key = name.strip().casefold()
        if key in seen:
            raise InsightOpsError(
                ErrorCode.DUPLICATE_HEADER,
                f"Row 1 repeats a heading: “{seen[key].strip()}” and “{name.strip()}”.",
                "Give every column a different heading. Case and outer spaces are ignored.",
                rows=(1,),
            )
        seen[key] = name
    return tuple(
        Column(column_id=f"c{i:02d}", position=i, heading=name.strip())
        for i, name in enumerate(header, 1)
    )


def _check_row_limit(count: int) -> None:
    if count > config.MAX_DATA_ROWS:
        raise InsightOpsError(
            ErrorCode.TOO_MANY_ROWS,
            f"The table has more than {config.MAX_DATA_ROWS:,} data rows.",
            "Export a shorter period or split the file.",
        )


def _finish(
    columns: tuple[Column, ...],
    rows: list[list[str]],
    row_numbers: list[int],
    notices: list[Notice],
) -> ParsedTable:
    if not any(not is_blank(value) for row in rows for value in row):
        raise InsightOpsError(
            ErrorCode.EMPTY_TABLE,
            "There are headings but no data rows.",
            "Check that you exported the right file or chose the right sheet.",
        )
    frame = pd.DataFrame(rows, columns=[c.column_id for c in columns], dtype="str")
    frame.insert(0, ROW_COLUMN, pd.Series(row_numbers, dtype="int64"))
    return ParsedTable(columns, frame, tuple(notices))


# --- CSV ---------------------------------------------------------------------------


def _decode(data: bytes) -> str:
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as cause:
        line = data.count(b"\n", 0, cause.start) + 1
        raise InsightOpsError(
            ErrorCode.BAD_ENCODING,
            f"The file is not valid UTF-8. The first problem is on line {line:,}.",
            "In Excel, choose Save As and pick “CSV UTF-8 (Comma delimited)”.",
            rows=(line,),
        ) from cause
    if "\x00" in text:
        raise InsightOpsError(
            ErrorCode.CONTENT_MISMATCH,
            "The file contains binary data, not CSV text.",
            "Export the data again as UTF-8 CSV.",
        )
    return text


def _check_delimiter(text: str) -> None:
    lines = [line for line in text.splitlines()[:5] if line.strip()]
    if len(lines) < 2 or "," in lines[0]:
        return
    for mark, name in ((";", "semicolons"), ("\t", "tabs"), ("|", "vertical bars")):
        if mark in lines[0] and all(line.count(mark) == lines[0].count(mark) for line in lines):
            raise InsightOpsError(
                ErrorCode.WRONG_DELIMITER,
                f"The columns are separated by {name}, not commas.",
                "Save the file as comma-delimited CSV.",
                rows=(1,),
            )


def _parse_csv(data: bytes) -> ParsedTable:
    text = _decode(data)
    if is_blank(text):
        raise InsightOpsError(
            ErrorCode.EMPTY_FILE, "The file is empty.", "Export the data again and re-upload."
        )
    _check_delimiter(text)
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    rows: list[list[str]] = []
    pending_blank = 0  # Blank lines matter only if data follows them.
    try:
        columns = _build_columns(next(reader))
        width = len(columns)
        for number, row in enumerate(reader, 2):
            if not row:
                pending_blank += 1
                continue
            if pending_blank:
                if width > 1:
                    raise _row_width_error(number - pending_blank, 0, width)
                rows.extend([""] for _ in range(pending_blank))
                pending_blank = 0
            if len(row) != width:
                raise _row_width_error(number, len(row), width)
            rows.append(row)
            _check_row_limit(len(rows))
    except csv.Error as cause:
        raise InsightOpsError(
            ErrorCode.UNREADABLE_FILE,
            f"The CSV has broken quoting near line {reader.line_num:,}.",
            "Check for an unmatched double quote, then export the file again.",
            rows=(reader.line_num,),
        ) from cause
    notices = []
    if pending_blank:
        notices.append(
            Notice(
                code="trailing_blank_lines",
                message=f"{pending_blank:,} empty line(s) after the last row are not data rows.",
            )
        )
    return _finish(columns, rows, list(range(2, len(rows) + 2)), notices)


def _row_width_error(row: int, found: int, expected: int) -> InsightOpsError:
    return InsightOpsError(
        ErrorCode.INCONSISTENT_ROW_WIDTH,
        f"Row {row:,} has {found} value(s) but the heading row has {expected}.",
        "Check for missing or extra commas, or an unquoted comma inside a value.",
        rows=(row,),
    )


# --- XLSX --------------------------------------------------------------------------


def _cell_text(value: Any) -> str:
    """Write a stored cell value as text without adding precision or zeros."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        number = Decimal(repr(value))
        return str(int(number)) if number == number.to_integral_value() else f"{number:f}"
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time(0) else value.isoformat(" ")
    if isinstance(value, date | time):
        return value.isoformat()
    if isinstance(value, timedelta):
        return str(value)
    return str(value)


def _sheet_rows(sheet: Any) -> Iterator[tuple[int, list[Any]]]:
    """Yield (row number, cells) with trailing empty cells removed."""
    # The stored dimension can be wrong and would silently cut data, so ignore it.
    sheet.reset_dimensions()
    for number, cells in enumerate(sheet.iter_rows(), 1):
        last = len(cells)
        while last and _is_empty(cells[last - 1]):
            last -= 1
        yield number, list(cells[:last])


def _is_empty(cell: Any) -> bool:
    return cell.value is None or cell.value == ""


def _parse_xlsx(data: bytes, sheet_name: str) -> ParsedTable:
    workbook = _open_workbook(data)
    try:
        return _read_sheet(_sheet_rows(workbook[sheet_name]))
    except InsightOpsError:
        raise
    except Exception as cause:
        raise _unreadable_workbook() from cause
    finally:
        workbook.close()


def _read_sheet(source: Iterable[tuple[int, list[Any]]]) -> ParsedTable:
    iterator = iter(source)
    _, header_cells = next(iterator, (1, []))
    formulas = [c.coordinate for c in header_cells if c.data_type == "f"]
    header = [_cell_text(c.value) for c in header_cells]
    if not header and not any(cells for _, cells in iterator):
        raise InsightOpsError(
            ErrorCode.EMPTY_TABLE,
            "The chosen sheet is empty.",
            "Choose the sheet that holds the data.",
        )
    if formulas:
        raise _formula_error(formulas, (1,))
    columns = _build_columns(header)
    width = len(columns)
    rows: list[list[str]] = []
    numbers: list[int] = []
    formula_rows: list[int] = []
    flagged: dict[tuple[str, int], list[int]] = {}
    pending: list[int] = []
    for number, cells in iterator:
        if not cells:
            pending.append(number)
            continue
        if pending:
            _check_row_limit(len(rows) + len(pending))
            rows.extend([""] * width for _ in pending)
            numbers.extend(pending)
            pending = []
        if len(cells) > width:
            raise InsightOpsError(
                ErrorCode.INCONSISTENT_ROW_WIDTH,
                f"Row {number:,} has a value in column {get_column_letter(len(cells))}, "
                "which has no heading.",
                "Add a heading in row 1 or clear the stray cells.",
                rows=(number,),
            )
        row = [""] * width
        for i, cell in enumerate(cells):
            value = cell.value
            if value is None:
                continue
            kind = cell.data_type
            if kind == "f":
                formulas.append(cell.coordinate)
                if not formula_rows or formula_rows[-1] != number:
                    formula_rows.append(number)
                continue
            row[i] = value if type(value) is str else _cell_text(value)
            if kind == "e":
                flagged.setdefault(("excel_error", i), []).append(number)
            elif kind == "n" and type(value) in (int, float):
                if abs(value) >= 10**15:
                    flagged.setdefault(("long_number", i), []).append(number)
                if _ZERO_PADDED_FORMAT.fullmatch(cell.number_format or ""):
                    flagged.setdefault(("zero_padded_number", i), []).append(number)
        rows.append(row)
        numbers.append(number)
        _check_row_limit(len(rows))
    if formulas:
        raise _formula_error(formulas, tuple(formula_rows[:20]))
    return _finish(columns, rows, numbers, _cell_notices(columns, flagged))


def _formula_error(cells: list[str], rows: tuple[int, ...]) -> InsightOpsError:
    return InsightOpsError(
        ErrorCode.FORMULAS_PRESENT,
        f"The sheet has {len(cells):,} formula cell(s), for example {', '.join(cells[:5])}.",
        "Copy the table, use Paste Special > Values in a new sheet, and upload that copy.",
        rows=rows,
    )


_CELL_NOTICES = {
    "excel_error": "contains Excel error values such as #N/A. They are kept as text",
    "long_number": (
        "stores numbers of 16 or more digits. Excel keeps only 15, so the last digits may "
        "already be wrong. Export long codes as text"
    ),
    "zero_padded_number": (
        "displays leading zeros in Excel but stores plain numbers. The zeros are not in the "
        "file and were not added back. Export codes as text"
    ),
}


def _cell_notices(
    columns: tuple[Column, ...], flagged: dict[tuple[str, int], list[int]]
) -> list[Notice]:
    return [
        Notice(
            code=code,
            message=f"“{columns[i].heading}” {_CELL_NOTICES[code]}.",
            column_id=columns[i].column_id,
            rows=tuple(rows),
        )
        for (code, i), rows in sorted(flagged.items(), key=lambda item: (item[0][1], item[0][0]))
    ]
