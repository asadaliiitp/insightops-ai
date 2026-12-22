"""B01/F01: reading, limits and rejections."""

import datetime as dt
from decimal import Decimal

import pytest

from insightops import config
from insightops.config import FIXTURE_DIR
from insightops.errors import ErrorCode
from insightops.ingest import inspect_source, parse_source
from insightops.values import parse_number
from scripts.generate_fixtures import CLEAN, CORRECTED, build

from .helpers import csv_table, literals, rejects, repack, workbook, xlsx_table


def read_fixture(name, sheet=None):
    data = (FIXTURE_DIR / name).read_bytes()
    return parse_source(inspect_source(name, data), data, sheet)


def net_by_store_day(table):
    names = {c.heading: c.column_id for c in table.columns}
    totals = {}
    for row in table.frame.to_dict("records"):
        key = (dt.date.fromisoformat(row[names["Order_Date"]]), row[names["Store_ID"]])
        sign = -1 if row[names["Kind"]] == "RETURN" else 1
        amount = parse_number(row[names["Amount_INR"]])
        totals[key] = totals.get(key, Decimal(0)) + sign * amount
    return totals


def test_equivalent_csv_and_sheet_give_identical_counts_and_totals():
    from_csv = read_fixture("sales_clean.csv")
    from_xlsx = read_fixture("sales_workbook.xlsx", "Orders")
    assert from_csv.columns == from_xlsx.columns
    assert len(from_csv.frame) == len(from_xlsx.frame) == 48
    assert net_by_store_day(from_csv) == net_by_store_day(from_xlsx) == CLEAN
    # Every value matches. Only how a decimal is written may differ, such as 10.50 and 10.5.
    for left, right in zip(literals(from_csv), literals(from_xlsx), strict=True):
        for a, b in zip(left, right, strict=True):
            assert a == b or parse_number(a) == parse_number(b) is not None


def test_fixtures_match_their_generator_and_planned_totals():
    built = build()
    assert built == build()
    for name, content in built.items():
        assert (FIXTURE_DIR / name).read_bytes() == content, name
    assert net_by_store_day(read_fixture("sales_corrected.csv")) == CORRECTED
    incomplete = net_by_store_day(read_fixture("sales_incomplete.csv"))
    assert len(incomplete) == 3 and incomplete.items() <= CORRECTED.items()


def test_literals_leading_zeros_and_row_numbers_survive():
    table = csv_table('ID,Note\n007,"a, b"\nNA, padded \n0,\n')
    assert literals(table) == [("007", "a, b"), ("NA", " padded "), ("0", "")]
    assert table.frame["source_row"].tolist() == [2, 3, 4]
    assert [c.column_id for c in table.columns] == ["c01", "c02"]


def test_bom_quoted_newline_and_unicode():
    data = b"\xef\xbb\xbf" + 'Name,City\n"Two\nlines",पुणे\n'.encode()
    table = parse_source(inspect_source("a.csv", data), data)
    assert table.columns[0].heading == "Name"
    assert literals(table) == [("Two\nlines", "पुणे")]


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("", ErrorCode.EMPTY_FILE),
        ("  \n", ErrorCode.EMPTY_FILE),
        ("a,b\n", ErrorCode.EMPTY_TABLE),
        ("a,b\n,\n", ErrorCode.EMPTY_TABLE),
        ("a,,c\n1,2,3\n", ErrorCode.BLANK_HEADER),
        ("\na,b\n1,2\n", ErrorCode.BLANK_HEADER),
        ("Total, total \n1,2\n", ErrorCode.DUPLICATE_HEADER),
        ("a,b\n1\n", ErrorCode.INCONSISTENT_ROW_WIDTH),
        ("a,b\n1,2,3\n", ErrorCode.INCONSISTENT_ROW_WIDTH),
        ("a,b\n1,2\n\n3,4\n", ErrorCode.INCONSISTENT_ROW_WIDTH),
        ('a,b\n1,"2\n', ErrorCode.UNREADABLE_FILE),
        ("a;b\n1;2\n", ErrorCode.WRONG_DELIMITER),
        ("a\tb\n1\t2\n", ErrorCode.WRONG_DELIMITER),
        ("a,b\n1,\x00\n", ErrorCode.CONTENT_MISMATCH),
    ],
)
def test_bad_csv_is_rejected(text, code):
    with rejects(code) as info:
        csv_table(text)
    assert info.value.file == "test.csv"


def test_width_error_names_the_row():
    with rejects(ErrorCode.INCONSISTENT_ROW_WIDTH) as info:
        csv_table("a,b\n1,2\n3\n")
    assert info.value.rows == (3,)


def test_blank_lines_after_the_table_are_reported():
    table = csv_table("a,b\n1,2\n\n\n")
    assert len(table.frame) == 1
    assert table.notices[0].code == "trailing_blank_lines"


def test_single_column_blank_line_is_a_blank_value():
    assert literals(csv_table("a\n1\n\n3\n")) == [("1",), ("",), ("3",)]


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("a.txt", b"a,b\n1,2", ErrorCode.UNSUPPORTED_FORMAT),
        ("a.xls", b"a", ErrorCode.UNSUPPORTED_FORMAT),
        ("a.xlsx", b"a,b\n1,2", ErrorCode.CONTENT_MISMATCH),
        ("a.csv", workbook([["a"], [1]]), ErrorCode.CONTENT_MISMATCH),
        ("a.csv", b"%PDF-1.7", ErrorCode.CONTENT_MISMATCH),
        ("a.xlsx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 99, ErrorCode.PROTECTED_WORKBOOK),
        ("a.xlsx", b"PK\x03\x04 damaged", ErrorCode.UNREADABLE_FILE),
        ("a.csv", b"x" * (config.MAX_FILE_BYTES + 1), ErrorCode.FILE_TOO_LARGE),
    ],
)
def test_type_and_size_checks(name, data, code):
    with rejects(code):
        inspect_source(name, data)


def test_file_at_the_byte_limit_is_accepted():
    data = b"a\n" + b"x" * (config.MAX_FILE_BYTES - 2)
    assert inspect_source("a.csv", data).byte_size == config.MAX_FILE_BYTES


def test_wrong_encoding_names_the_line():
    data = "a,b\n1,2\ncafé,3\n".encode("latin-1")
    with rejects(ErrorCode.BAD_ENCODING) as info:
        parse_source(inspect_source("a.csv", data), data)
    assert info.value.rows == (3,)


def test_row_and_column_limits():
    full = "a\n" + "1\n" * config.MAX_DATA_ROWS
    assert len(csv_table(full).frame) == config.MAX_DATA_ROWS
    with rejects(ErrorCode.TOO_MANY_ROWS):
        csv_table(full + "1\n")
    header = ",".join(f"h{i}" for i in range(config.MAX_COLUMNS))
    row = ",".join("1" * config.MAX_COLUMNS)
    assert len(csv_table(f"{header}\n{row}\n").columns) == config.MAX_COLUMNS
    with rejects(ErrorCode.TOO_MANY_COLUMNS):
        csv_table(f"{header},x\n{row},1\n")


def test_filename_loses_its_folder():
    assert inspect_source("C:\\Users\\me\\a.csv", b"a\n1").filename == "a.csv"
    assert inspect_source("../../a.csv", b"a\n1").filename == "a.csv"


# --- Workbooks ---------------------------------------------------------------------


def test_sheet_is_never_inferred():
    data = workbook([["a"], [1]])
    info = inspect_source("a.xlsx", data)
    assert info.sheets == ("Data",)
    with rejects(ErrorCode.SHEET_REQUIRED):
        parse_source(info, data)
    with rejects(ErrorCode.SHEET_NOT_FOUND):
        parse_source(info, data, "Other")


def test_workbook_values_become_faithful_text():
    row = ["007", 12, 0.1, 1e-7, 2.0, True, dt.date(2026, 12, 8), dt.datetime(2026, 1, 2, 3, 4)]
    table = xlsx_table([[f"h{i}" for i in range(8)], row, [None, 0]])
    assert literals(table) == [
        ("007", "12", "0.1", "0.0000001", "2", "TRUE", "2026-12-08", "2026-01-02 03:04:00"),
        ("", "0", "", "", "", "", "", ""),
    ]


def test_formulas_are_rejected_with_their_cells():
    with rejects(ErrorCode.FORMULAS_PRESENT) as info:
        xlsx_table([["a", "b"], [1, 2], [3, "=A3*2"]])
    assert "B3" in info.value.message and info.value.rows == (3,)
    with rejects(ErrorCode.FORMULAS_PRESENT):
        xlsx_table([["a", "=1+1"], [1, 2]])


def test_formula_on_another_sheet_does_not_matter():
    def add_sheet(page):
        page.parent.create_sheet("Other")["A1"] = "=1+1"

    assert len(xlsx_table([["a"], [1]], edit=add_sheet).frame) == 1


def test_text_that_looks_like_a_formula_is_kept():
    def as_text(page):
        page["A2"].value = "=not a formula"
        page["A2"].data_type = "s"

    assert literals(xlsx_table([["a"], ["x"]], edit=as_text)) == [("=not a formula",)]


@pytest.mark.parametrize(
    ("rows", "code"),
    [
        ([], ErrorCode.EMPTY_TABLE),
        ([["a", "b"]], ErrorCode.EMPTY_TABLE),
        ([["a", None, "c"], [1, 2, 3]], ErrorCode.BLANK_HEADER),
        ([["Report title"], ["a", "b"], [1, 2]], ErrorCode.INCONSISTENT_ROW_WIDTH),
        ([["a", "A "], [1, 2]], ErrorCode.DUPLICATE_HEADER),
        ([["a"], [1, "stray"]], ErrorCode.INCONSISTENT_ROW_WIDTH),
    ],
)
def test_bad_sheets_are_rejected(rows, code):
    with rejects(code) as info:
        xlsx_table(rows)
    assert info.value.sheet == "Data"


def test_blank_rows_inside_a_sheet_are_kept_with_true_row_numbers():
    table = xlsx_table([["a", "b"], [1, 2], [], [3, 4]])
    assert literals(table)[1] == ("", "")
    assert table.frame["source_row"].tolist() == [2, 3, 4]


def test_values_excel_has_already_changed_are_flagged():
    def edit(page):
        page["A2"].number_format = "00000"

    table = xlsx_table([["Code", "Card", "Rate"], [42, 1234567890123456, "#N/A"]], edit=edit)
    assert literals(table) == [("42", "1234567890123456", "#N/A")]
    assert {n.code for n in table.notices} == {"zero_padded_number", "long_number", "excel_error"}
    assert all(n.rows == (2,) for n in table.notices)


def test_wrong_stored_dimension_does_not_hide_rows():
    data = workbook([["a", "b"], [1, 2], [3, 4]])
    part = "xl/worksheets/sheet1.xml"
    xml = (
        b'<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        b'<dimension ref="A1"/><sheetData>'
        b'<row r="1"><c r="A1" t="inlineStr"><is><t>a</t></is></c>'
        b'<c r="B1" t="inlineStr"><is><t>b</t></is></c></row>'
        b'<row r="2"><c r="A2"><v>1</v></c><c r="B2"><v>2</v></c></row></sheetData></worksheet>'
    )
    data = repack(data, {part: xml})
    table = parse_source(inspect_source("a.xlsx", data), data, "Data")
    assert literals(table) == [("1", "2")]


def test_hostile_archives_are_stopped(monkeypatch):
    good = workbook([["a"], [1]])
    entity = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "b">]><x>&a;</x>'
    with rejects(ErrorCode.UNSAFE_ARCHIVE):
        inspect_source("a.xlsx", repack(good, {"xl/sharedStrings.xml": entity}))
    utf16 = entity.decode().encode("utf-16")
    with rejects(ErrorCode.UNREADABLE_FILE):
        inspect_source("a.xlsx", repack(good, {"xl/workbook.xml": utf16}))
    with rejects(ErrorCode.CONTENT_MISMATCH):
        inspect_source("a.xlsx", repack(good, {}).replace(b"xl/workbook.xml", b"xl/workbxxk.xml"))
    monkeypatch.setattr(config, "MAX_ARCHIVE_BYTES", 1_000_000)
    with rejects(ErrorCode.UNSAFE_ARCHIVE):
        inspect_source("a.xlsx", repack(good, {"xl/media/x.bin": b"0" * 2_000_000}))
