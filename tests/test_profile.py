"""F01: types, blanks, repeats, dates and the rows behind each finding."""

from decimal import Decimal

import pytest

from insightops.contracts import CandidateType
from insightops.errors import ErrorCode
from insightops.profile import profile_table, rows_for_finding
from insightops.values import parse_number

from .helpers import csv_table, rejects, xlsx_table


def column(values):
    """Profile one column. The second column keeps blank values from being blank lines."""
    table = csv_table("x,row\n" + "".join(f'"{v}",{i}\n' for i, v in enumerate(values)))
    return profile_table(table).columns[0]


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["1", "-2", "0"], CandidateType.INTEGER),
        (["1.5", "2"], CandidateType.DECIMAL),
        (["1,234.50", "12,34,567"], CandidateType.DECIMAL),
        (["007", "8"], CandidateType.IDENTIFIER),
        (["2026-12-08"], CandidateType.DATE),
        (["8-Dec-2026", "09 December 2026"], CandidateType.DATE),
        (["2026-12-08 10:30:00"], CandidateType.DATE),
        (["yes", "No"], CandidateType.BOOLEAN),
        (["NA", "x"], CandidateType.TEXT),
        (["", " "], CandidateType.EMPTY),
        (["2026-02-30"], CandidateType.TEXT),
        (["nan", "inf"], CandidateType.TEXT),
    ],
)
def test_candidate_types(values, expected):
    assert column(values).candidate_type is expected


@pytest.mark.parametrize("text", ["1,23", "1,2345", "", "1 2", "٣", "0x1", "1,,000"])
def test_doubtful_numbers_are_not_guessed(text):
    assert parse_number(text) is None


def test_numbers_are_exact():
    assert parse_number("0.1") + parse_number("0.2") == Decimal("0.3")


def test_blanks_zeros_and_literal_na_are_different():
    c = column(["0", "", "0.00", " ", "NA", "5", "6", "7", "8"])
    assert (c.blank_count, c.zero_count, c.parse_issue_count) == (2, 2, 1)
    assert c.nonblank_count == 7 and c.blank_rate == pytest.approx(2 / 9)
    assert (c.minimum, c.maximum) == ("0", "8")


def test_date_order_is_settled_only_by_evidence():
    clear = column(["08/12/2026", "15/12/2026"])
    assert clear.date_format == "day-month-year"
    assert (clear.minimum, clear.maximum) == ("2026-12-08", "2026-12-15")
    assert (clear.observed_dates, clear.calendar_days) == (2, 8)
    assert column(["12/08/2026", "12/15/2026"]).date_format == "month-day-year"
    unclear = column(["08/12/2026", "09/12/2026"])
    assert unclear.date_ambiguous
    assert unclear.minimum is None and unclear.date_format is None
    assert not column(["05/05/2026"]).date_ambiguous  # Both orders give the same day.


def test_findings_count_the_same_rows_they_show():
    table = csv_table(
        "id,day,amount,empty\n1,01/02/2026,10,\n2,03/04/2026,oops,\n1,01/02/2026,10,\n"
        "3,,30,\n4,05/06/2026,40,\n5,05/06/2026,50,\n"
    )
    profile = profile_table(table)
    rows = {
        f.finding_id: rows_for_finding(table.frame, f.finding_id, table.notices)
        for f in profile.findings
    }
    assert {key: r["source_row"].tolist() for key, r in rows.items()} == {
        "duplicate_rows:table": [2, 4],
        "ambiguous_dates:c02": [2, 3, 4, 6, 7],
        "parse_issues:c03": [3],
        "blanks:c02": [5],
        "empty_column:c04": [2, 3, 4, 5, 6, 7],
    }
    assert all(f.affected_rows == len(rows[f.finding_id]) for f in profile.findings)
    assert profile.duplicate_row_count == 1 and profile.row_count == 6


def test_blank_rows_are_not_called_repeats():
    table = xlsx_table([["a", "b"], [1, 2], [], [], [3, 4]])
    profile = profile_table(table)
    assert (profile.blank_row_count, profile.duplicate_row_count) == (2, 0)
    assert [f.finding_id for f in profile.findings] == ["blank_rows:table"]
    rows = rows_for_finding(table.frame, "blank_rows:table", table.notices)
    assert rows["source_row"].tolist() == [3, 4]


def test_import_notices_become_findings():
    def edit(page):
        page["A3"].number_format = "0000"

    table = xlsx_table([["Code"], [1], [2]], edit=edit)
    finding = profile_table(table).findings[0]
    assert finding.finding_id == "zero_padded_number:c01"
    rows = rows_for_finding(table.frame, finding.finding_id, table.notices)
    assert rows["source_row"].tolist() == [3]


@pytest.mark.parametrize("finding", ["", "nope:table", "blanks:c99", "nope:c01"])
def test_unknown_finding(finding):
    table = csv_table("a\n1\n")
    with rejects(ErrorCode.FINDING_NOT_FOUND):
        rows_for_finding(table.frame, finding, table.notices)
