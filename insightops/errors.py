"""Failures that a user can understand and act on."""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    UNSUPPORTED_FORMAT = "UNSUPPORTED_FORMAT"
    CONTENT_MISMATCH = "CONTENT_MISMATCH"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    TOO_MANY_ROWS = "TOO_MANY_ROWS"
    TOO_MANY_COLUMNS = "TOO_MANY_COLUMNS"
    UNSAFE_ARCHIVE = "UNSAFE_ARCHIVE"
    PROTECTED_WORKBOOK = "PROTECTED_WORKBOOK"
    UNREADABLE_FILE = "UNREADABLE_FILE"
    BAD_ENCODING = "BAD_ENCODING"
    WRONG_DELIMITER = "WRONG_DELIMITER"
    EMPTY_FILE = "EMPTY_FILE"
    EMPTY_TABLE = "EMPTY_TABLE"
    BLANK_HEADER = "BLANK_HEADER"
    DUPLICATE_HEADER = "DUPLICATE_HEADER"
    INCONSISTENT_ROW_WIDTH = "INCONSISTENT_ROW_WIDTH"
    FORMULAS_PRESENT = "FORMULAS_PRESENT"
    SHEET_REQUIRED = "SHEET_REQUIRED"
    SHEET_NOT_FOUND = "SHEET_NOT_FOUND"
    DATASET_NOT_FOUND = "DATASET_NOT_FOUND"
    SNAPSHOT_NOT_FOUND = "SNAPSHOT_NOT_FOUND"
    FINDING_NOT_FOUND = "FINDING_NOT_FOUND"
    DEMO_NOT_FOUND = "DEMO_NOT_FOUND"
    SOURCE_ALTERED = "SOURCE_ALTERED"
    MAPPING_INVALID = "MAPPING_INVALID"
    MAPPING_CHANGED = "MAPPING_CHANGED"
    CONTROLS_INVALID = "CONTROLS_INVALID"
    SCOPE_INVALID = "SCOPE_INVALID"
    RESULT_WITHHELD = "RESULT_WITHHELD"
    RESULT_STALE = "RESULT_STALE"
    QUESTION_INVALID = "QUESTION_INVALID"
    ANSWER_NOT_FOUND = "ANSWER_NOT_FOUND"
    REPORT_NOT_FOUND = "REPORT_NOT_FOUND"
    REPORT_STALE = "REPORT_STALE"
    REVIEW_INVALID = "REVIEW_INVALID"
    NOT_APPROVED = "NOT_APPROVED"
    CONFIG_INVALID = "CONFIG_INVALID"
    CONFIG_NOT_FOUND = "CONFIG_NOT_FOUND"
    RUN_FAILED = "RUN_FAILED"
    STORE_BUSY = "STORE_BUSY"
    STORE_FAILED = "STORE_FAILED"


class InsightOpsError(Exception):
    """A stable code, what happened, and what to do next. Never holds internal paths."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        recovery: str,
        *,
        file: str | None = None,
        sheet: str | None = None,
        rows: tuple[int, ...] = (),
    ) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.recovery = recovery
        self.file = file
        self.sheet = sheet
        self.rows = rows

    def located(self, file: str, sheet: str | None) -> InsightOpsError:
        """Add the source being read, keeping anything already recorded."""
        self.file = self.file or file
        self.sheet = self.sheet or sheet
        return self
