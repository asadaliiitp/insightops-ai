"""The synthetic examples offered on first launch, read from generated fixtures."""

from __future__ import annotations

from dataclasses import dataclass

from .config import FIXTURE_DIR
from .errors import ErrorCode, InsightOpsError


@dataclass(frozen=True)
class DemoCase:
    key: str
    title: str
    description: str
    filename: str
    dataset_id: str
    dataset_name: str
    sheet: str | None = None
    # Imported first, so a corrected file is recorded as a revision of the faulty one.
    follows: str | None = None
    controls: str | None = None

    def read(self) -> bytes:
        return read_fixture(self.filename)


def read_fixture(filename: str) -> bytes:
    try:
        return (FIXTURE_DIR / filename).read_bytes()
    except OSError as cause:
        raise InsightOpsError(
            ErrorCode.DEMO_NOT_FOUND,
            "The example files have not been generated.",
            "Run: python -m scripts.generate_fixtures",
            file=filename,
        ) from cause


STORES_FILE = "stores.csv"
DEMO_ROSTER = ("A", "B")

# Fixed IDs, valid as generated ones, keep each example in a dataset of its own.
_CLEAN, _RECOVERY, _WORKBOOK, _STAFF = (f"{n:032x}" for n in range(1, 5))

DEMOS = {
    case.key: case
    for case in (
        DemoCase(
            key="clean",
            title="Clean sales",
            description="Two stores on two dates, seven days apart. CSV.",
            filename="sales_clean.csv",
            dataset_id=_CLEAN,
            dataset_name="Demo: clean sales",
            controls="controls_clean.csv",
        ),
        DemoCase(
            key="incomplete",
            title="Incomplete sales",
            description="Store B sent nothing for the latest date.",
            filename="sales_incomplete.csv",
            dataset_id=_RECOVERY,
            dataset_name="Demo: store recovery",
            controls="controls_recovery.csv",
        ),
        DemoCase(
            key="corrected",
            title="Corrected sales",
            description="Store B restored, saved as revision 2 of the incomplete file.",
            filename="sales_corrected.csv",
            dataset_id=_RECOVERY,
            dataset_name="Demo: store recovery",
            follows="incomplete",
            controls="controls_recovery.csv",
        ),
        DemoCase(
            key="workbook",
            title="Multi-sheet workbook",
            description="The clean sales on the Orders sheet of an Excel file.",
            filename="sales_workbook.xlsx",
            dataset_id=_WORKBOOK,
            dataset_name="Demo: sales workbook",
            controls="controls_clean.csv",
            sheet="Orders",
        ),
        DemoCase(
            key="staff",
            title="Training records",
            description="Not sales data. Includes blanks, repeats and unclear dates.",
            filename="training_records.csv",
            dataset_id=_STAFF,
            dataset_name="Demo: training records",
        ),
    )
}


def demo_controls(dataset_id: str) -> str | None:
    """The independent control file that belongs to a demo dataset."""
    return next((c.controls for c in DEMOS.values() if c.dataset_id == dataset_id), None)
