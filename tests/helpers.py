"""Small builders shared by the tests."""

from __future__ import annotations

import io
import zipfile

import pytest
from openpyxl import Workbook

from insightops.contracts import (
    AmountBasis,
    AmountScale,
    Grain,
    IdScope,
    MappingSpec,
    Role,
    SignRule,
)
from insightops.errors import ErrorCode, InsightOpsError
from insightops.ingest import ParsedTable, inspect_source, parse_source


def csv_table(text: str) -> ParsedTable:
    data = text.encode()
    return parse_source(inspect_source("test.csv", data), data)


def workbook(rows: list[list], sheet: str = "Data", edit=None) -> bytes:
    book = Workbook()
    page = book.active
    page.title = sheet
    for row in rows:
        page.append(row)
    if edit:
        edit(page)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def xlsx_table(rows: list[list], edit=None) -> ParsedTable:
    data = workbook(rows, edit=edit)
    return parse_source(inspect_source("test.xlsx", data), data, "Data")


def repack(data: bytes, changes: dict[str, bytes]) -> bytes:
    """Replace or add parts of a workbook archive."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(out, "w", 8) as new:
        parts = {name: old.read(name) for name in old.namelist()} | changes
        for name, content in parts.items():
            new.writestr(name, content)
    return out.getvalue()


def literals(table: ParsedTable) -> list[tuple[str, ...]]:
    return list(table.frame.drop(columns="source_row").itertuples(index=False, name=None))


class rejects:
    """Assert a stable code, a message, a recovery step and no internal detail."""

    def __init__(self, code: ErrorCode) -> None:
        self.code = code
        self._raises = pytest.raises(InsightOpsError)

    def __enter__(self):
        self._info = self._raises.__enter__()
        return self._info

    def __exit__(self, *details):
        handled = self._raises.__exit__(*details)
        error = self._info.value
        assert error.code == self.code
        assert error.message and error.recovery
        assert "Traceback" not in error.message and ":\\" not in error.message
        return handled


def spec_for(table: ParsedTable, roles: dict[str, str], **answers) -> MappingSpec:
    """Build a mapping from headings. Columns that are not named stay undecided."""
    by_heading = {c.heading: c.column_id for c in table.columns}
    chosen: dict[str, Role | None] = dict.fromkeys(by_heading.values())
    chosen |= {by_heading[heading]: Role(role) for heading, role in roles.items()}
    return MappingSpec(roles=chosen, **answers)


SALES_ROLES = {
    "Order_Date": "event_date",
    "Store_ID": "store_id",
    "Transaction_ID": "transaction_id",
    "Kind": "event_kind",
    "Amount_INR": "revenue",
}
SALES_ANSWERS = {
    "grain": Grain.TRANSACTION,
    "id_scope": IdScope.STORE_DAY,
    "date_format": "year-month-day",
    "currency": "INR",
    "amount_scale": AmountScale.MAJOR,
    "amount_basis": AmountBasis.ROW,
    "sign_rule": SignRule.KIND,
}


def settle(app):
    """Drop the disabled buttons drawn while busy, then draw the screen once more.

    The test harness keeps them and would run their callbacks again. A browser removes them.
    """
    _forget_disabled_buttons(app.main)
    return app.run()


def _forget_disabled_buttons(block) -> None:
    for index, child in list(block.children.items()):
        if getattr(child, "type", "") == "button" and child.disabled:
            del block.children[index]
        elif hasattr(child, "children"):
            _forget_disabled_buttons(child)
