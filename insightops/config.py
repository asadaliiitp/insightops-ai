"""Runtime settings and fixed import limits."""

from __future__ import annotations

import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FIXTURE_DIR = PROJECT_ROOT / "fixtures"

MAX_FILE_BYTES = 10_000_000
MAX_DATA_ROWS = 50_000
MAX_COLUMNS = 100
PREVIEW_ROWS = 10

# XLSX files are zip archives: bound what they may expand to before parsing them.
MAX_ARCHIVE_BYTES = 200_000_000
MAX_ARCHIVE_MEMBERS = 2_000


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    lock_timeout: float = 10.0
    # A drop of at least this percentage is flagged. Stored with every result.
    decline_percent: Decimal = Decimal(10)

    @classmethod
    def from_env(cls) -> Settings:
        data_dir = os.environ.get("INSIGHTOPS_DATA_DIR") or PROJECT_ROOT / "data"
        timeout = os.environ.get("INSIGHTOPS_LOCK_TIMEOUT") or 10
        return cls(
            data_dir=Path(data_dir).resolve(),
            lock_timeout=float(timeout),
            decline_percent=_percent(os.environ.get("INSIGHTOPS_DECLINE_PERCENT") or "10"),
        )


def _percent(text: str) -> Decimal:
    try:
        value = Decimal(text)
    except InvalidOperation:
        value = Decimal(0)
    if not 0 < value <= 100:
        raise ValueError("INSIGHTOPS_DECLINE_PERCENT must be above 0 and at most 100")
    # Written plainly, so 10 and 10.0 are one rule and neither prints as 1E+1.
    return Decimal(f"{value.normalize():f}")
