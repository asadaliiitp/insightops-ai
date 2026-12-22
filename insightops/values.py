"""Strict readers for literal text. They return None rather than guess."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from decimal import Decimal

_PLAIN = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,3})?")
# Western 1,234,567 and Indian 12,34,567 grouping.
_GROUPED = re.compile(r"[+-]?[0-9]{1,3}(?:(?:,[0-9]{3})+|(?:,[0-9]{2})+,[0-9]{3})(?:\.[0-9]+)?")
_TIME = r"(?:[T ][0-9]{1,2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]+)?)?)?"
_ISO = re.compile(r"([0-9]{4})([-/])([0-9]{1,2})\2([0-9]{1,2})" + _TIME)
_NUMERIC_DATE = re.compile(r"([0-9]{1,2})([-/.])([0-9]{1,2})\2([0-9]{4})" + _TIME)
_NAMED_DATE = re.compile(r"([0-9]{1,2})[- ]([A-Za-z]{3,9})[- ,]+([0-9]{4})" + _TIME)
_MONTHS = [
    *("january", "february", "march", "april", "may", "june"),
    *("july", "august", "september", "october", "november", "december"),
]
_MONTH_NUMBERS = {name: i for i, name in enumerate(_MONTHS, 1)} | {
    name[:3]: i for i, name in enumerate(_MONTHS, 1)
}
BOOLEANS = frozenset({"true", "false", "yes", "no"})


def is_blank(text: str) -> bool:
    return not text or text.isspace()


def parse_number(text: str) -> Decimal | None:
    text = text.strip()
    if _PLAIN.fullmatch(text):
        return Decimal(text)
    if _GROUPED.fullmatch(text):
        return Decimal(text.replace(",", ""))
    return None


def has_leading_zero(text: str) -> bool:
    """True for codes such as 00042 whose zeros a number would lose. 0 and 0.5 are numbers."""
    text = text.strip()
    return len(text) > 1 and text[0] == "0" and text.isascii() and text.isdigit()


def _date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_iso(text: str) -> date | None:
    match = _ISO.fullmatch(text.strip())
    return _date(int(match[1]), int(match[3]), int(match[4])) if match else None


def parse_day_first(text: str) -> date | None:
    match = _NUMERIC_DATE.fullmatch(text.strip())
    return _date(int(match[4]), int(match[3]), int(match[1])) if match else None


def parse_month_first(text: str) -> date | None:
    match = _NUMERIC_DATE.fullmatch(text.strip())
    return _date(int(match[4]), int(match[1]), int(match[3])) if match else None


def parse_named_month(text: str) -> date | None:
    match = _NAMED_DATE.fullmatch(text.strip())
    month = _MONTH_NUMBERS.get(match[2].lower()) if match else None
    return _date(int(match[3]), month, int(match[1])) if match and month else None


DATE_READERS: dict[str, Callable[[str], date | None]] = {
    "year-month-day": parse_iso,
    "day-month-year": parse_day_first,
    "month-day-year": parse_month_first,
    "day-month name-year": parse_named_month,
}
