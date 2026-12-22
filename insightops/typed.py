"""Turn confirmed columns into exact typed values, listing every row that does not fit.

Money becomes whole minor units (paise, cents). Nothing here uses floating point.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from decimal import Decimal, localcontext
from typing import Any

import pandas as pd

from .contracts import AmountScale, IdScope, MappingSpec, Role, SignRule
from .ingest import ROW_COLUMN
from .values import DATE_READERS, is_blank, parse_number

# Digits after the decimal point in each supported currency.
CURRENCIES = {
    "INR": 2,
    "USD": 2,
    "EUR": 2,
    "GBP": 2,
    "AED": 2,
    "SGD": 2,
    "AUD": 2,
    "CAD": 2,
    "JPY": 0,
    "KWD": 3,
}
SALE, RETURN = "SALE", "RETURN"
_UNREADABLE = object()


@dataclass
class TypedEvents:
    """frame has source_row plus one column per mapped role. Unusable values are None."""

    frame: pd.DataFrame
    currency: str | None = None
    # Source rows by problem, such as "amount_unreadable".
    problems: dict[str, list[int]] = field(default_factory=dict)
    currencies_found: tuple[str, ...] = ()


def _convert(series: pd.Series, reader: Callable[[str], Any]) -> list[Any]:
    """Read each distinct literal once. Blank gives None, a misfit gives _UNREADABLE."""
    known = {}
    for text in series.unique():
        value = None if is_blank(text) else reader(text)
        known[text] = _UNREADABLE if value is None and not is_blank(text) else value
    return [known[text] for text in series]


def _read_quantity(text: str) -> Decimal | None:
    """Accept only sizes that the working precision below holds exactly."""
    number = parse_number(text)
    if number is None or abs(number) >= 10**18 or number.as_tuple().exponent < -30:
        return None
    return number


def exact_sum(values: Iterable[Decimal]) -> Decimal:
    with localcontext(prec=80):
        return sum(values, Decimal(0))


def read_events(frame: pd.DataFrame, spec: MappingSpec) -> TypedEvents:
    with localcontext(prec=80):
        return _read_events(frame, spec)


def _read_events(frame: pd.DataFrame, spec: MappingSpec) -> TypedEvents:
    rows = frame[ROW_COLUMN].tolist()
    values = frame.drop(columns=ROW_COLUMN)
    # Fully blank rows are reported by the profile. They are not events.
    keep = ~values.apply(lambda c: (c == "") | c.str.isspace()).all(axis=1).to_numpy()
    values = values[keep]
    rows = [row for row, kept in zip(rows, keep, strict=True) if kept]
    events = TypedEvents(pd.DataFrame({ROW_COLUMN: rows}))

    def flag(problem: str, bad: list[bool]) -> None:
        found = [row for row, is_bad in zip(rows, bad, strict=True) if is_bad]
        if found:
            events.problems[problem] = found

    def read(role: Role, reader: Callable[[str], Any], name: str) -> list[Any] | None:
        column = spec.column(role)
        if column is None:
            return None
        result = _convert(values[column], reader)
        flag(f"{name}_unreadable", [v is _UNREADABLE for v in result])
        flag(f"{name}_blank", [v is None for v in result])
        return [None if v is _UNREADABLE else v for v in result]

    def store(role: Role, result: list[Any] | None) -> None:
        if result is not None:
            events.frame[role.value] = pd.Series(result, dtype="object")

    if spec.date_format:
        store(Role.EVENT_DATE, read(Role.EVENT_DATE, DATE_READERS[spec.date_format], "date"))
    for role in (Role.STORE_ID, Role.TRANSACTION_ID, Role.ORDER_ID):
        store(role, read(role, str, role.value))
    kinds = read(Role.EVENT_KIND, _read_kind, "kind")
    store(Role.EVENT_KIND, kinds)
    codes = read(Role.CURRENCY, lambda text: text.strip().upper(), "currency")
    if codes is None:
        events.currency = spec.currency
    else:
        events.currencies_found = tuple(sorted({c for c in codes if c}))
        if len(events.currencies_found) == 1:
            events.currency = events.currencies_found[0]

    def signed(amounts: list[Decimal | None], name: str) -> list[Decimal | None]:
        """Apply the confirmed sign rule exactly once."""
        if kinds is None or spec.sign_rule is None:
            return amounts
        pairs = list(zip(amounts, kinds, strict=True))
        if spec.sign_rule is SignRule.KIND:
            flag(f"{name}_already_signed", [a is not None and a < 0 for a, _ in pairs])
            return [None if a is None or k is None else -a if k == RETURN else a for a, k in pairs]
        conflicts = [
            a is not None and ((k == RETURN and a > 0) or (k == SALE and a < 0)) for a, k in pairs
        ]
        flag(f"{name}_sign_conflict", conflicts)
        return amounts

    quantities = read(Role.QUANTITY, _read_quantity, "quantity")
    if quantities is not None:
        store(Role.QUANTITY, signed(quantities, "quantity"))
    amounts = read(Role.REVENUE, _read_quantity, "amount")
    if amounts is not None and spec.amount_scale and events.currency in CURRENCIES:
        places = CURRENCIES[events.currency] if spec.amount_scale is AmountScale.MAJOR else 0
        minor = [None if a is None else a.scaleb(places) for a in signed(amounts, "amount")]
        too_fine = [m is not None and m != m.to_integral_value() for m in minor]
        flag("amount_too_precise", too_fine)
        store(
            Role.REVENUE,
            [None if m is None or bad else int(m) for m, bad in zip(minor, too_fine, strict=True)],
        )
    return events


def _read_kind(text: str) -> str | None:
    kind = text.strip().upper()
    return kind if kind in (SALE, RETURN) else None


SCOPE_ROLES: dict[IdScope, tuple[Role, ...]] = {
    IdScope.FILE: (),
    IdScope.STORE: (Role.STORE_ID,),
    IdScope.STORE_DAY: (Role.STORE_ID, Role.EVENT_DATE),
}


def scoped_ids(events: TypedEvents, role: Role, scope: IdScope) -> pd.Series | None:
    """Each row's identifier with the store or date it is unique within. None if not possible."""
    columns = [r.value for r in (*SCOPE_ROLES[scope], role)]
    if any(c not in events.frame for c in columns):
        return None
    present = events.frame[columns].notna().all(axis=1)
    keys = events.frame.loc[present, columns].itertuples(index=False, name=None)
    return pd.Series(list(keys), index=events.frame.index[present], dtype="object")


def repeated_order_totals(events: TypedEvents, scope: IdScope) -> int:
    """Count multi-row orders if every one repeats a single amount on all of its rows.

    That pattern usually means an order total was copied onto each line.
    """
    ids = scoped_ids(events, Role.ORDER_ID, scope)
    if ids is None or Role.REVENUE.value not in events.frame:
        return 0
    amounts: dict[Any, list[int | None]] = {}
    for key, amount in zip(ids, events.frame.loc[ids.index, Role.REVENUE.value], strict=True):
        amounts.setdefault(key, []).append(amount)
    several = [a for a in amounts.values() if len(a) > 1]
    return len(several) if all(len(set(a)) == 1 for a in several) else 0
