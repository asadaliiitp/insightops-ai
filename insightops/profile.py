"""Describe a table without changing it or deciding what it means commercially."""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from .contracts import CandidateType, Column, ColumnProfile, Finding, Notice, Profile
from .errors import ErrorCode, InsightOpsError
from .ingest import ROW_COLUMN, ParsedTable
from .values import BOOLEANS, DATE_READERS, has_leading_zero, is_blank, parse_number

PROFILE_VERSION = "1"
# A column is a candidate number or date when at least this share of its values reads as one.
# The rest are reported as parse issues, never dropped.
TYPE_THRESHOLD = 0.8
EXAMPLE_COUNT = 3


@dataclass
class _Reading:
    """What one column looks like. bad_values are literals that do not fit the type."""

    candidate_type: CandidateType
    bad_values: frozenset[str] = frozenset()
    details: dict[str, object] = field(default_factory=dict)


def _read_column(counts: dict[str, int]) -> _Reading:
    """Classify distinct nonblank literals, weighted by how many rows hold each."""
    total = sum(counts.values())
    if not total:
        return _Reading(CandidateType.EMPTY)
    if all(value.strip().lower() in BOOLEANS for value in counts):
        return _Reading(CandidateType.BOOLEAN)
    # One leading zero is enough: reading the column as numbers would corrupt that code.
    if any(has_leading_zero(value) for value in counts):
        return _Reading(CandidateType.IDENTIFIER)

    numbers = {v: n for v in counts if (n := parse_number(v)) is not None}
    if sum(counts[v] for v in numbers) >= TYPE_THRESHOLD * total:
        whole = all(n == n.to_integral_value() for n in numbers.values())
        return _Reading(
            CandidateType.INTEGER if whole else CandidateType.DECIMAL,
            frozenset(counts.keys() - numbers.keys()),
            {
                "minimum": f"{min(numbers.values()):f}",
                "maximum": f"{max(numbers.values()):f}",
                "zero_count": sum(counts[v] for v, n in numbers.items() if n == 0),
            },
        )
    return _read_dates(counts, total) or _Reading(CandidateType.TEXT)


def _read_dates(counts: dict[str, int], total: int) -> _Reading | None:
    readings = {}
    for name, reader in DATE_READERS.items():
        dates = {v: d for v in counts if (d := reader(v)) is not None}
        readings[name] = (sum(counts[v] for v in dates), dates)
    best = max(readings, key=lambda name: readings[name][0])
    covered, dates = readings[best]
    if covered < TYPE_THRESHOLD * total:
        return None
    bad = frozenset(counts.keys() - dates.keys())
    day_first, month_first = readings["day-month-year"], readings["month-day-year"]
    if (
        best in ("day-month-year", "month-day-year")
        and day_first[0] == month_first[0]
        and day_first[1] != month_first[1]
    ):
        # Both orders fit equally well, so no range is shown until the analyst decides.
        return _Reading(CandidateType.DATE, bad, {"date_ambiguous": True})
    observed = set(dates.values())
    first, last = min(observed), max(observed)
    return _Reading(
        CandidateType.DATE,
        bad,
        {
            "date_format": best,
            "minimum": first.isoformat(),
            "maximum": last.isoformat(),
            "observed_dates": len(observed),
            "calendar_days": (last - first).days + 1,
        },
    )


def _value_counts(series: pd.Series) -> tuple[dict[str, int], int]:
    counts = series.value_counts(sort=False, dropna=False).to_dict()
    blanks = sum(counts.pop(v) for v in [v for v in counts if is_blank(v)])
    return counts, blanks


def _profile_column(column: Column, series: pd.Series) -> ColumnProfile:
    counts, blanks = _value_counts(series)
    reading = _read_column(counts)
    return ColumnProfile(
        column_id=column.column_id,
        heading=column.heading,
        candidate_type=reading.candidate_type,
        nonblank_count=len(series) - blanks,
        blank_count=blanks,
        blank_rate=blanks / len(series),
        distinct_count=len(counts),
        parse_issue_count=sum(counts[v] for v in reading.bad_values),
        examples=tuple(list(counts)[:EXAMPLE_COUNT]),
        **reading.details,
    )


def _blank_rows(frame: pd.DataFrame) -> pd.Series:
    mask = pd.Series(True, index=frame.index)
    for name in frame.columns:
        if not mask.any():
            break
        mask &= (frame[name] == "") | frame[name].str.isspace()
    return mask


def _duplicate_rows(values: pd.DataFrame, blank: pd.Series) -> pd.Series:
    """Every member of a repeated group, so a reviewer can compare the copies."""
    return values.duplicated(keep=False) & ~blank


def profile_table(table: ParsedTable) -> Profile:
    values = table.frame.drop(columns=ROW_COLUMN)
    blank = _blank_rows(values)
    extra_copies = int((values.duplicated(keep="first") & ~blank).sum())
    in_groups = int(_duplicate_rows(values, blank).sum()) if extra_copies else 0
    columns = tuple(_profile_column(c, values[c.column_id]) for c in table.columns)
    return Profile(
        profile_version=PROFILE_VERSION,
        row_count=len(values),
        column_count=len(columns),
        duplicate_row_count=extra_copies,
        blank_row_count=int(blank.sum()),
        columns=columns,
        findings=_findings(columns, table.notices, extra_copies, in_groups, int(blank.sum())),
    )


def _findings(
    columns: tuple[ColumnProfile, ...],
    notices: tuple[Notice, ...],
    extra_copies: int,
    in_groups: int,
    blank_rows: int,
) -> tuple[Finding, ...]:
    found: list[Finding] = []

    def add(kind: str, severity: str, count: int, message: str, step: str, col=None) -> None:
        found.append(
            Finding(
                finding_id=f"{kind}:{col or 'table'}",
                kind=kind,
                severity=severity,
                message=message,
                next_step=step,
                affected_rows=count,
                column_id=col,
            )
        )

    if extra_copies:
        add(
            "duplicate_rows",
            "warning",
            in_groups,
            f"{extra_copies:,} row(s) exactly repeat an earlier row.",
            "Check whether these are real repeats or a double export. Nothing was removed.",
        )
    if blank_rows:
        add(
            "blank_rows",
            "warning",
            blank_rows,
            f"{blank_rows:,} row(s) are completely blank.",
            "Remove them in the source if they are not meaningful. They are still counted.",
        )
    for c in columns:
        if c.parse_issue_count:
            add(
                "parse_issues",
                "warning",
                c.parse_issue_count,
                f"“{c.heading}” looks like {c.candidate_type} data, but "
                f"{c.parse_issue_count:,} value(s) do not fit.",
                "Correct these values in the source and upload a new revision.",
                c.column_id,
            )
        if c.date_ambiguous:
            add(
                "ambiguous_dates",
                "warning",
                c.nonblank_count - c.parse_issue_count,
                f"“{c.heading}” could be day-month or month-day.",
                "Re-export with dates as YYYY-MM-DD, or confirm the order with the data owner.",
                c.column_id,
            )
        if c.candidate_type is CandidateType.EMPTY:
            add(
                "empty_column",
                "info",
                c.blank_count,
                f"“{c.heading}” has no values.",
                "Check whether the export should have filled it.",
                c.column_id,
            )
        elif c.blank_count > blank_rows:
            add(
                "blanks",
                "info",
                c.blank_count,
                f"“{c.heading}” is blank in {c.blank_count:,} row(s) ({c.blank_rate:.1%}).",
                "Blanks are not zeros. Check whether these values should exist.",
                c.column_id,
            )
    for notice in notices:
        add(
            notice.code,
            "warning" if notice.rows else "info",
            len(notice.rows),
            notice.message,
            "Compare these cells with the original workbook." if notice.rows else "None needed.",
            notice.column_id,
        )
    return tuple(sorted(found, key=lambda f: f.severity != "warning"))


def rows_for_finding(
    frame: pd.DataFrame, finding_id: str, notices: tuple[Notice, ...]
) -> pd.DataFrame:
    """Recompute the affected rows from the stored literals, so counts and rows agree."""
    kind, _, target = finding_id.partition(":")
    for notice in notices:
        if notice.code == kind and (notice.column_id or "table") == target:
            return frame[frame[ROW_COLUMN].isin(notice.rows)]
    values = frame.drop(columns=ROW_COLUMN)
    if target == "table":
        blank = _blank_rows(values)
        if kind == "blank_rows":
            return frame[blank]
        if kind == "duplicate_rows":
            repeated = frame[_duplicate_rows(values, blank)]
            # Keep copies next to each other, groups in order of first appearance.
            groups = repeated.groupby(list(values.columns), sort=False, dropna=False).ngroup()
            return repeated.loc[groups.sort_values(kind="stable").index]
    elif target in values.columns:
        series = values[target]
        counts, _ = _value_counts(series)
        if kind in ("blanks", "empty_column"):
            return frame[~series.isin(list(counts))]
        bad = _read_column(counts).bad_values
        if kind == "parse_issues":
            return frame[series.isin(list(bad))]
        if kind == "ambiguous_dates":
            return frame[series.isin(list(counts.keys() - bad))]
    raise InsightOpsError(
        ErrorCode.FINDING_NOT_FOUND,
        "That finding is not part of this file.",
        "Choose a finding from the current profile.",
    )
