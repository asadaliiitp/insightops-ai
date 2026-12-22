"""Optional retail reconciliation against a store calendar and independent controls."""

from __future__ import annotations

import datetime as dt
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .contracts import (
    Check,
    CheckException,
    FileType,
    MappingSpec,
    Metric,
    Role,
)
from .errors import ErrorCode, InsightOpsError
from .ingest import ROW_COLUMN, ParsedTable, inspect_source, parse_source
from .typed import TypedEvents
from .values import parse_iso, parse_number

STORE_HEADINGS = ("business_date", "store_id", "is_open")
CONTROL_HEADINGS = ("business_date", "store_id", "expected_count", "expected_net_paise")
MAX_EXCEPTIONS = 100
COMPARISON_DAYS = 7
_REQUIRED = {
    Role.EVENT_DATE: "date",
    Role.STORE_ID: "store",
    Role.TRANSACTION_ID: "transaction ID",
    Role.REVENUE: "sales amount",
}
StoreDay = tuple[dt.date, str]


@dataclass(frozen=True)
class Controls:
    stores: ParsedTable
    expected: ParsedTable
    roster: tuple[str, ...]


@dataclass
class _Findings:
    rule_id: str
    title: str
    remediation: str
    exceptions: list[CheckException] = field(default_factory=list)

    def add(self, what: str, expected: Any = "", observed: Any = "", source: str = "") -> None:
        self.exceptions.append(
            CheckException(what=what, expected=str(expected), observed=str(observed), source=source)
        )

    def done(self) -> Check:
        return Check(
            rule_id=self.rule_id,
            title=self.title,
            state="failed" if self.exceptions else "passed",
            remediation=self.remediation if self.exceptions else "",
            exception_count=len(self.exceptions),
            exceptions=tuple(self.exceptions[:MAX_EXCEPTIONS]),
        )


def parse_control_file(filename: str, data: bytes, headings: tuple[str, ...]) -> ParsedTable:
    """Reject files of the wrong shape. Wrong values inside are reported as failed checks."""
    info = inspect_source(filename, data)
    if info.file_type is not FileType.CSV:
        raise InsightOpsError(
            ErrorCode.CONTROLS_INVALID,
            "Store and control files must be CSV.",
            "Save the file as UTF-8 CSV.",
            file=info.filename,
        )
    table = parse_source(info, data)
    found = {c.heading.casefold(): c.column_id for c in table.columns}
    if set(found) != set(headings):
        raise InsightOpsError(
            ErrorCode.CONTROLS_INVALID,
            f"The headings must be exactly: {', '.join(headings)}.",
            "Correct row 1 and upload the file again.",
            file=info.filename,
            rows=(1,),
        )
    names = {column_id: heading for heading, column_id in found.items()}
    return ParsedTable(table.columns, table.frame.rename(columns=names), table.notices)


def clean_roster(stores: list[str]) -> tuple[str, ...]:
    roster = tuple(sorted({s.strip() for s in stores if s.strip()}))
    if not roster:
        raise InsightOpsError(
            ErrorCode.CONTROLS_INVALID,
            "The list of expected stores is empty.",
            "Enter every store that should report, separated by commas.",
        )
    return roster


def run_checks(
    spec: MappingSpec, events: TypedEvents, net_sales: Metric, controls: Controls
) -> tuple[Check, ...]:
    """Validate the whole file, before any display filter could narrow it."""
    calendar_check, calendar = _calendar(controls)
    expected_check, expected = _expected(controls, calendar)
    mapping_check = _mapping(spec, events, net_sales)
    checks = [mapping_check]
    if mapping_check.state == "failed":
        checks += [
            Check(rule_id=rule, title=title, state="not_run")
            for rule, title in (
                ("R02", "Every sales row is complete and valid"),
                ("R03", "Transactions are unique by store and date"),
            )
        ]
    else:
        checks += [_sales_rows(events), _unique(events)]
    checks.append(calendar_check)
    if mapping_check.state == "failed":
        checks.append(Check(rule_id="R05", title="Sales match open stores", state="not_run"))
    else:
        checks.append(_open_stores(events, calendar, controls.roster))
    checks += [_compared_days(calendar), expected_check]
    if mapping_check.state == "failed":
        checks += [
            Check(rule_id="R08", title="Transaction counts match", state="not_run"),
            Check(rule_id="R09", title="Net sales match", state="not_run"),
        ]
    else:
        checks += _totals(events, expected)
    return tuple(checks)


def _mapping(spec: MappingSpec, events: TypedEvents, net_sales: Metric) -> Check:
    found = _Findings(
        "R01",
        "The mapping supports reconciliation",
        "Complete these points on the Mapping screen, then confirm again.",
    )
    for role, name in _REQUIRED.items():
        if spec.column(role) is None:
            found.add(f"No column is mapped as the {name}")
    if spec.column(Role.EVENT_DATE) and not spec.date_format:
        found.add("The date order is not confirmed")
    for blocker in net_sales.blockers:
        if spec.column(Role.REVENUE):
            found.add(f"{net_sales.name}: {blocker.message}")
    if events.currency and events.currency != "INR":
        found.add("Controls are in paise", "INR", events.currency)
    return found.done()


def _sales_rows(events: TypedEvents) -> Check:
    found = _Findings(
        "R02",
        "Every sales row is complete and valid",
        "Correct these rows in the sales source and upload it as a new revision.",
    )
    problems = {
        "date_unreadable": "Date cannot be read",
        "date_blank": "Date is blank",
        "store_id_blank": "Store is blank",
        "transaction_id_blank": "Transaction ID is blank",
        "amount_blank": "Amount is blank",
    }
    for problem, message in problems.items():
        for row in events.problems.get(problem, ()):
            found.add(message, source=f"sales row {row}")
    amounts = events.frame[Role.REVENUE.value]
    for row, amount in zip(events.frame[ROW_COLUMN], amounts, strict=True):
        if amount == 0:
            found.add("Amount is zero", "a nonzero amount", "0", f"sales row {row}")
    return found.done()


def _unique(events: TypedEvents) -> Check:
    found = _Findings(
        "R03",
        "Transactions are unique by store and date",
        "Remove the repeated transactions at the source and upload a new revision.",
    )
    seen: dict[tuple[Any, ...], list[int]] = {}
    for row, *key in _event_rows(events, Role.EVENT_DATE, Role.STORE_ID, Role.TRANSACTION_ID):
        if None not in key:
            seen.setdefault(tuple(key), []).append(row)
    for (day, store, transaction), rows in seen.items():
        if len(rows) > 1:
            listed = ", ".join(str(r) for r in rows[:10])
            found.add(
                f"Transaction {transaction}, store {store}, {day}",
                "1 row",
                f"{len(rows)} rows",
                f"sales rows {listed}",
            )
    return found.done()


def _event_rows(events: TypedEvents, *roles: Role):
    columns = [ROW_COLUMN, *(r.value for r in roles)]
    return events.frame[columns].itertuples(index=False, name=None)


_OPEN = {"true": True, "yes": True, "1": True, "false": False, "no": False, "0": False}


def _calendar(controls: Controls) -> tuple[Check, dict[StoreDay, bool]]:
    found = _Findings(
        "R04",
        "The store calendar is complete",
        "Correct stores.csv: one row per expected store and date, with is_open true or false.",
    )
    calendar: dict[StoreDay, bool] = {}
    dates: set[dt.date] = set()
    rows = controls.stores.frame[[ROW_COLUMN, *STORE_HEADINGS]]
    for row, day_text, store, open_text in rows.itertuples(index=False, name=None):
        source = f"stores row {row}"
        day, is_open = parse_iso(day_text), _OPEN.get(open_text.strip().lower())
        if day is None or is_open is None or not store.strip():
            found.add(
                "Unreadable calendar row",
                "YYYY-MM-DD, store, true or false",
                f"{day_text}, {store}, {open_text}",
                source,
            )
            continue
        dates.add(day)
        if (day, store) in calendar:
            found.add(f"Store {store}, {day}", "1 row", "repeated", source)
        elif store not in controls.roster:
            found.add(f"Store {store}, {day}", "an expected store", "unknown store", source)
        else:
            calendar[day, store] = is_open
    for day in sorted(dates):
        for store in controls.roster:
            if (day, store) not in calendar:
                found.add(f"Store {store}, {day}", "1 row", "missing", "stores file")
    return found.done(), calendar


def _open_stores(
    events: TypedEvents, calendar: dict[StoreDay, bool], roster: tuple[str, ...]
) -> Check:
    found = _Findings(
        "R05",
        "Sales match open stores",
        "Check the store codes, dates and opening status with the data owner.",
    )
    rows: dict[StoreDay, list[int]] = {}
    for row, day, store in _event_rows(events, Role.EVENT_DATE, Role.STORE_ID):
        if day and store:
            rows.setdefault((day, store), []).append(row)
    for (day, store), numbers in sorted(rows.items()):
        source = f"sales rows {', '.join(str(n) for n in numbers[:10])}"
        observed = f"{len(numbers)} sales row(s)"
        if store not in roster:
            found.add(f"Store {store}, {day}", "an expected store", observed, source)
        elif (day, store) not in calendar:
            found.add(f"Store {store}, {day}", "a date in the calendar", observed, source)
        elif not calendar[day, store]:
            found.add(f"Store {store}, {day}", "closed, no sales", observed, source)
    return found.done()


def _compared_days(calendar: dict[StoreDay, bool]) -> Check:
    """The latest day and the same weekday a week earlier must cover the same open stores."""
    found = _Findings(
        "R06",
        "Compared days have the same open stores",
        "Choose days with the same stores open, or correct the calendar.",
    )
    if not calendar:
        found.add("The calendar has no usable days")
        return found.done()
    open_stores: dict[dt.date, set[str]] = {}
    for (day, store), is_open in calendar.items():
        open_stores.setdefault(day, set()).update({store} if is_open else ())
    latest = max(open_stores)
    if not open_stores[latest]:
        found.add(f"{latest}", "at least one open store", "none")
    prior = latest - dt.timedelta(days=COMPARISON_DAYS)
    if prior in open_stores and open_stores[prior] != open_stores[latest]:
        found.add(
            f"{latest} compared with {prior}",
            ", ".join(sorted(open_stores[prior])) or "none",
            ", ".join(sorted(open_stores[latest])) or "none",
        )
    return found.done()


def _whole(text: str) -> int | None:
    number = parse_number(text)
    return int(number) if number is not None and number == number.to_integral_value() else None


def _expected(
    controls: Controls, calendar: dict[StoreDay, bool]
) -> tuple[Check, dict[StoreDay, tuple[int, int, int]]]:
    found = _Findings(
        "R07",
        "There is one valid control per open store and date",
        "Ask the control owner for a corrected controls.csv. Do not derive it from the sales file.",
    )
    expected: dict[StoreDay, tuple[int, int, int]] = {}
    rows = controls.expected.frame[[ROW_COLUMN, *CONTROL_HEADINGS]]
    for row, day_text, store, count_text, net_text in rows.itertuples(index=False, name=None):
        source = f"controls row {row}"
        day, count, net = parse_iso(day_text), _whole(count_text), _whole(net_text)
        if day is None or count is None or count < 0 or net is None or not store.strip():
            found.add(
                "Unreadable control row",
                "YYYY-MM-DD, store, whole count of 0 or more, whole paise",
                f"{day_text}, {store}, {count_text}, {net_text}",
                source,
            )
        elif (day, store) in expected:
            found.add(f"Store {store}, {day}", "1 control", "repeated", source)
        elif not calendar.get((day, store)):
            found.add(f"Store {store}, {day}", "an open store", "closed or unknown", source)
        elif count == 0 and net != 0:
            found.add(f"Store {store}, {day}", "zero net for zero events", f"{net} paise", source)
        else:
            expected[day, store] = (count, net, row)
    for (day, store), is_open in sorted(calendar.items()):
        if is_open and (day, store) not in expected:
            found.add(f"Store {store}, {day}", "1 valid control", "missing", "controls file")
    return found.done(), expected


def _totals(
    events: TypedEvents, expected: dict[StoreDay, tuple[int, int, int]]
) -> tuple[Check, Check]:
    counts = _Findings(
        "R08",
        "Transaction counts match",
        "Ask the store or feed owner for the missing or extra records, then upload a new revision.",
    )
    nets = _Findings(
        "R09",
        "Net sales match",
        "Find the missing, repeated or wrong amounts with the data owner, then upload a new "
        "revision.",
    )
    observed_count: Counter[StoreDay] = Counter()
    observed_net: Counter[StoreDay] = Counter()
    for _, day, store, amount in _event_rows(events, Role.EVENT_DATE, Role.STORE_ID, Role.REVENUE):
        if day and store:
            observed_count[day, store] += 1
            observed_net[day, store] += amount or 0
    for (day, store), (count, net, row) in sorted(expected.items()):
        where, source = f"Store {store}, {day}", f"controls row {row}"
        if observed_count[day, store] != count:
            counts.add(where, count, observed_count[day, store], source)
        if observed_net[day, store] != net:
            nets.add(where, f"{net} paise", f"{observed_net[day, store]} paise", source)
    return counts.done(), nets.done()


def open_stores_by_date(controls: Controls) -> dict[dt.date, frozenset[str]]:
    """Which stores were open on each covered date. Use only after every check has passed."""
    _, calendar = _calendar(controls)
    days: dict[dt.date, set[str]] = {}
    for (day, store), is_open in calendar.items():
        days.setdefault(day, set()).update({store} if is_open else ())
    return {day: frozenset(stores) for day, stores in days.items()}


def covered_scope(controls: Controls) -> str:
    _, calendar = _calendar(controls)
    days = sorted({day for (day, _), is_open in calendar.items() if is_open})
    stores = {store for (_, store), is_open in calendar.items() if is_open}
    return f"{len(stores)} store(s) on {len(days)} date(s), {days[0]} to {days[-1]}" if days else ""
