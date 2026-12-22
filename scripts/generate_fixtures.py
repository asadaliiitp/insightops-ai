"""Write every synthetic example. The same bytes come out on every run and machine.

Controls and the store calendar are fixed from the planned totals before any event is
removed, so they stay independent of the files they will later check.
"""

from __future__ import annotations

import csv
import io
import random
import re
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path

from openpyxl import Workbook

from insightops.config import FIXTURE_DIR

PRIOR, CURRENT = date(2026, 12, 8), date(2026, 12, 15)
REGIONS = {"A": "North", "B": "South"}
PRODUCTS = {
    "Notebook": "Stationery",
    "Desk Lamp": "Lighting",
    "Backpack": "Bags",
    "Water Bottle": "Kitchen",
}
HEADINGS = [
    "Order_Date", "Store_ID", "Transaction_ID", "Kind", "Item_Name", "Category", "Region",
    "Units_Sold", "Amount_INR", "Currency",
]  # fmt: skip
CONTROL_HEADER = ["business_date", "store_id", "expected_count", "expected_net_paise"]
STORE_HEADER = ["business_date", "store_id", "is_open"]
SALES_PER_STORE_DAY = 11

# Net rupees by (date, store), taken from the golden demonstration.
CLEAN = {(PRIOR, "A"): 60_000, (PRIOR, "B"): 40_000, (CURRENT, "A"): 35_000, (CURRENT, "B"): 45_000}
# Dated files for the saved configuration in configs/demo.json. Nothing arrives for the 16th,
# and the file for the 17th has a renamed column.
INBOX = "inbox"
DRIFTED = {
    (date(2026, 12, 10), "A"): 50_000,
    (date(2026, 12, 10), "B"): 30_000,
    (date(2026, 12, 17), "A"): 55_000,
    (date(2026, 12, 17), "B"): 31_000,
}
CORRECTED = CLEAN | {(CURRENT, "A"): 80_000, (CURRENT, "B"): 20_000}


def sales_events(plan: dict[tuple[date, str], int], seed: int) -> list[list[str]]:
    """Eleven sales and one return per store-day, adding up exactly to the planned net."""
    rng = random.Random(seed)
    rows, serial = [], 0
    for (day, store), net_rupees in plan.items():
        returned = rng.randrange(20_000, 90_000)
        remaining = net_rupees * 100 + returned
        average = remaining // SALES_PER_STORE_DAY
        amounts = [
            rng.randrange(average // 2, average * 5 // 4) for _ in range(SALES_PER_STORE_DAY - 1)
        ]
        amounts.append(remaining - sum(amounts))
        for i, paise in enumerate([*amounts, returned]):
            serial += 1
            item = rng.choice(list(PRODUCTS))
            rows.append(
                [
                    day.isoformat(),
                    store,
                    f"{serial:06d}",
                    "RETURN" if i == SALES_PER_STORE_DAY else "SALE",
                    "" if i == 4 and store == "B" else item,
                    "" if i == 4 and store == "B" else PRODUCTS[item],
                    REGIONS[store],
                    str(rng.randint(1, 9)),
                    f"{Decimal(paise) / 100:.2f}",
                    "INR",
                ]
            )
    return rows


def control_rows(plan: dict[tuple[date, str], int]) -> list[list[str]]:
    return [
        [day.isoformat(), store, str(SALES_PER_STORE_DAY + 1), str(rupees * 100)]
        for (day, store), rupees in plan.items()
    ]


def store_rows(plan: dict[tuple[date, str], int]) -> list[list[str]]:
    return [[day.isoformat(), store, "true"] for day, store in plan]


def _dated(
    day: str, plan: dict[tuple[date, str], int], events: list[list[str]], header: list[str]
) -> dict[str, bytes]:
    return {
        f"{INBOX}/sales_{day}.csv": csv_bytes(header, events),
        f"{INBOX}/stores_{day}.csv": csv_bytes(STORE_HEADER, store_rows(plan)),
        f"{INBOX}/controls_{day}.csv": csv_bytes(CONTROL_HEADER, control_rows(plan)),
    }


def training_records() -> list[list[str]]:
    rng = random.Random(3)
    teams = ["Support", "Finance", "Field", "Design"]
    rows = []
    for i in range(1, 41):
        # Days stay at 12 or below, so day-month and month-day are both possible.
        completed = f"{rng.randint(1, 12):02d}/{rng.randint(1, 12):02d}/2026"
        score = "absent" if i in (9, 27) else str(rng.randint(0, 20) * 5)
        rows.append(
            [
                f"{i:04d}",
                rng.choice(teams),
                "" if i % 13 == 0 else rng.choice(["Safety", "Privacy", "First aid"]),
                completed,
                score,
                "NA" if i % 10 == 0 else rng.choice(["Online", "Classroom"]),
            ]
        )
    return [*rows, rows[4], rows[17]]


def csv_bytes(header: list[str], rows: list[list[str]]) -> bytes:
    out = io.StringIO(newline="")
    csv.writer(out, lineterminator="\r\n").writerows([header, *rows])
    return out.getvalue().encode("utf-8")


def workbook_bytes(rows: list[list[str]]) -> bytes:
    """Dates, units and amounts are real Excel values. Transaction IDs stay text."""
    book = Workbook()
    notes = book.active
    notes.title = "Read me"
    notes.append(["Synthetic workbook. The sales table is on the Orders sheet."])
    orders = book.create_sheet("Orders")
    orders.append(HEADINGS)
    for row in rows:
        cells = [value or None for value in row]
        cells[0] = date.fromisoformat(row[0])
        cells[7] = int(row[7])
        cells[8] = float(row[8])
        orders.append(cells)
    stores = book.create_sheet("Stores")
    stores.append(["Store_ID", "Region"])
    for item in REGIONS.items():
        stores.append(item)
    raw = io.BytesIO()
    book.save(raw)
    return _without_timestamps(raw.getvalue())


def _without_timestamps(data: bytes) -> bytes:
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data)) as source,
        zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as target,
    ):
        for name in sorted(source.namelist()):
            content = source.read(name)
            if name == "docProps/core.xml":
                content = re.sub(rb"\d{4}-\d\d-\d\dT[\d:]+Z", b"2026-01-01T00:00:00Z", content)
            entry = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
            entry.create_system = 0
            target.writestr(entry, content)
    return out.getvalue()


def build() -> dict[str, bytes]:
    clean = sales_events(CLEAN, seed=1)
    corrected = sales_events(CORRECTED, seed=2)
    incomplete = [r for r in corrected if (r[0], r[1]) != (CURRENT.isoformat(), "B")]
    renamed = ["Amount" if h == "Amount_INR" else h for h in HEADINGS]
    return {
        **_dated("2026-12-15", CLEAN, clean, HEADINGS),
        **_dated("2026-12-17", DRIFTED, sales_events(DRIFTED, seed=4), renamed),
        "sales_clean.csv": csv_bytes(HEADINGS, clean),
        "sales_incomplete.csv": csv_bytes(HEADINGS, incomplete),
        "sales_corrected.csv": csv_bytes(HEADINGS, corrected),
        "sales_workbook.xlsx": workbook_bytes(clean),
        "training_records.csv": csv_bytes(
            ["Badge_No", "Team", "Course", "Completed_On", "Score", "Mode"], training_records()
        ),
        "controls_clean.csv": csv_bytes(CONTROL_HEADER, control_rows(CLEAN)),
        "controls_recovery.csv": csv_bytes(CONTROL_HEADER, control_rows(CORRECTED)),
        "stores.csv": csv_bytes(STORE_HEADER, store_rows(CLEAN)),
    }


def main(target: Path = FIXTURE_DIR) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for name, content in build().items():
        (target / name).parent.mkdir(exist_ok=True)
        (target / name).write_bytes(content)
        print(f"{name}: {len(content):,} bytes")


if __name__ == "__main__":
    main()
