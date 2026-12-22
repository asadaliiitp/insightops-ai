"""Typed records passed between ingestion, storage and the interface."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class FileType(StrEnum):
    CSV = "csv"
    XLSX = "xlsx"


class CandidateType(StrEnum):
    INTEGER = "integer"
    DECIMAL = "decimal"
    DATE = "date"
    BOOLEAN = "boolean"
    IDENTIFIER = "identifier"
    TEXT = "text"
    EMPTY = "empty"


class TrustStatus(StrEnum):
    HELD = "HELD"
    PROFILE_ONLY = "PROFILE ONLY"
    RECONCILED = "RECONCILED"
    EXPLORATORY = "EXPLORATORY"


class Column(Record):
    column_id: str
    position: int
    heading: str


class Notice(Record):
    """Something the importer noticed. It never changed a value because of it."""

    code: str
    message: str
    column_id: str | None = None
    rows: tuple[int, ...] = ()


class SourceInfo(Record):
    filename: str
    file_type: FileType
    fingerprint: str
    byte_size: int
    sheets: tuple[str, ...] = ()


class ColumnProfile(Record):
    column_id: str
    heading: str
    candidate_type: CandidateType
    nonblank_count: int
    blank_count: int
    blank_rate: float
    distinct_count: int
    zero_count: int | None = None
    parse_issue_count: int = 0
    minimum: str | None = None
    maximum: str | None = None
    date_format: str | None = None
    date_ambiguous: bool = False
    observed_dates: int | None = None
    calendar_days: int | None = None
    examples: tuple[str, ...] = ()


class Finding(Record):
    """A quality observation whose source rows can be listed on demand."""

    finding_id: str
    kind: str
    severity: Literal["warning", "info"]
    message: str
    next_step: str
    affected_rows: int
    column_id: str | None = None


class Profile(Record):
    profile_version: str
    row_count: int
    column_count: int
    duplicate_row_count: int
    blank_row_count: int
    columns: tuple[ColumnProfile, ...]
    findings: tuple[Finding, ...]


class Snapshot(Record):
    snapshot_id: str
    dataset_id: str
    dataset_name: str
    origin: Literal["upload", "demo"]
    original_filename: str
    file_type: FileType
    sheet_name: str | None
    content_fingerprint: str
    revision: int
    predecessor_snapshot_id: str | None
    row_count: int
    column_count: int
    imported_at: datetime


class DatasetSummary(Record):
    dataset_id: str
    name: str
    origin: Literal["upload", "demo"]
    latest_revision: int


class RowSet(Record):
    """Literal source rows. The first value of each row is its source row number."""

    headings: tuple[str, ...]
    rows: tuple[tuple[int, tuple[str, ...]], ...]
    total: int


# --- Mapping -----------------------------------------------------------------------


class Role(StrEnum):
    EVENT_DATE = "event_date"
    REVENUE = "revenue"
    QUANTITY = "quantity"
    ORDER_ID = "order_id"
    TRANSACTION_ID = "transaction_id"
    STORE_ID = "store_id"
    PRODUCT = "product"
    REGION = "region"
    CATEGORY = "category"
    EVENT_KIND = "event_kind"
    CURRENCY = "currency"
    DIMENSION = "dimension"
    IGNORE = "ignore"


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Grain(StrEnum):
    ORDER = "order"
    ITEM = "item"
    TRANSACTION = "transaction"
    OTHER = "other"


class IdScope(StrEnum):
    FILE = "file"
    STORE = "store"
    STORE_DAY = "store_day"


class AmountBasis(StrEnum):
    ROW = "row"
    ORDER_TOTAL = "order_total"


class AmountScale(StrEnum):
    MAJOR = "major"
    MINOR = "minor"


class SignRule(StrEnum):
    SIGNED = "signed"
    KIND = "kind"


class MappingSpec(Record):
    """Everything the analyst confirms. None means undecided and blocks what depends on it."""

    roles: dict[str, Role | None]
    grain: Grain | None = None
    id_scope: IdScope | None = None
    date_format: str | None = None
    currency: str | None = None
    amount_scale: AmountScale | None = None
    amount_basis: AmountBasis | None = None
    repeats_checked: bool = False
    sign_rule: SignRule | None = None
    quantity_unit: str | None = None

    def column(self, role: Role) -> str | None:
        return next((c for c, r in self.roles.items() if r is role), None)


class Mapping(Record):
    mapping_id: str
    snapshot_id: str
    revision: int
    spec: MappingSpec
    confirmed_at: datetime


class Suggestion(Record):
    column_id: str
    role: Role | None
    confidence: Confidence
    reason: str


class SuggestionSet(Record):
    """mode says who produced it: a real model, or the built-in heading rules."""

    mode: Literal["model", "rules"]
    fields: tuple[Suggestion, ...]
    provider: str | None = None
    model: str | None = None
    latency_ms: int | None = None
    fallback_reason: str | None = None


class MappingStart(Record):
    """Starting values for the mapping form."""

    origin: Literal["confirmed", "previous_revision", "suggested"]
    spec: MappingSpec
    suggestions: SuggestionSet
    active_revision: int


# --- Trust and metrics -------------------------------------------------------------


class CheckException(Record):
    """One place where a check failed."""

    what: str
    expected: str = ""
    observed: str = ""
    source: str = ""


class Check(Record):
    rule_id: str
    title: str
    state: Literal["passed", "failed", "not_run"]
    remediation: str = ""
    exception_count: int = 0
    exceptions: tuple[CheckException, ...] = ()


class Blocker(Record):
    message: str
    fix: str
    code: str = ""


class Metric(Record):
    """One metric over the whole file. value is set only when policy allows it."""

    metric_id: str
    metric_version: str
    name: str
    formula: str
    unit: str = ""
    value: str | None = None
    display: str | None = None
    blockers: tuple[Blocker, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def available(self) -> bool:
        return not self.blockers


class MappingPreview(Record):
    """What a mapping would allow. Errors stop confirmation. It never carries a figure."""

    errors: tuple[str, ...]
    warnings: tuple[str, ...]
    metrics: tuple[Metric, ...]


class ControlSet(Record):
    control_set_id: str
    dataset_id: str
    revision: int
    stores_filename: str
    stores_fingerprint: str
    controls_filename: str
    controls_fingerprint: str
    roster: tuple[str, ...]
    created_at: datetime


class Assessment(Record):
    status: TrustStatus
    reason: str
    checks: tuple[Check, ...] = ()
    metrics: tuple[Metric, ...] = ()


class Evaluation(Record):
    assessment: Assessment
    run_id: str | None = None
    predecessor_run_id: str | None = None
    mapping: Mapping | None = None
    control_set: ControlSet | None = None


# --- Periods and analysis ----------------------------------------------------------


class Period(Record):
    """Whole business dates, both ends included."""

    start: date
    end: date

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    @property
    def text(self) -> str:
        ends = [f"{d.day} {d:%b %Y}" for d in (self.start, self.end)]
        return ends[0] if self.start == self.end else " to ".join(ends)


class Filter(Record):
    """Keep rows whose literal value is one of these. None stands for a blank."""

    column_id: str
    values: tuple[str | None, ...]


class Dimension(Record):
    column_id: str
    heading: str
    role: Role


class Scope(Record):
    """The periods and filters in use for one run."""

    scope_id: str
    run_id: str
    revision: int
    current: Period | None = None
    prior: Period | None = None
    filters: tuple[Filter, ...] = ()
    confirmed_by: Literal["analyst", "controls", "configuration"]
    created_at: datetime


class Intent(StrEnum):
    PROFILE = "profile"
    SUMMARY = "summary"
    TREND = "trend"
    COMPARISON = "comparison"
    BREAKDOWN = "breakdown"


class AnalysisRequest(Record):
    intent: Intent
    metric: str
    dimension: str | None = None
    current: Period | None = None
    prior: Period | None = None
    filters: tuple[Filter, ...] = ()


class Comparison(Record):
    current: Decimal
    prior: Decimal
    delta: Decimal
    current_display: str
    prior_display: str
    delta_display: str
    percent_display: str | None
    declined: bool
    threshold: Decimal


class Point(Record):
    """One date or month of a trend. Dates without rows have no point."""

    label: str
    start: date
    value: Decimal
    display: str


class Group(Record):
    """One group of a breakdown. Without a comparison, only the current side is set.

    A side without rows has no value, which is not the same as a verified zero.
    """

    group_id: str
    label: str
    current: Decimal | None = None
    prior: Decimal | None = None
    delta: Decimal | None = None
    current_display: str = "No rows"
    prior_display: str = "No rows"
    delta_display: str = ""
    members: int = 1


class AnalysisResult(Record):
    """The one object behind a chart, its totals, an answer and the report evidence."""

    result_id: str
    run_id: str
    request: AnalysisRequest
    name: str
    formula: str
    unit: str
    scope_text: str
    # What may be claimed about this figure, which can be less than about the file.
    trust_label: str
    total: Decimal | None = None
    total_display: str | None = None
    comparison: Comparison | None = None
    dimension_heading: str | None = None
    points: tuple[Point, ...] = ()
    monthly: bool = False
    groups: tuple[Group, ...] = ()
    blockers: tuple[Blocker, ...] = ()
    limitations: tuple[str, ...] = ()

    @property
    def available(self) -> bool:
        return not self.blockers


class Fact(Record):
    """A sentence built from stored results. evidence_id names the figure it states."""

    evidence_id: str
    text: str


class Answer(Record):
    """One reply in a conversation. mode says how the question was understood."""

    answer_id: str
    run_id: str
    question: str
    outcome: Literal["answered", "clarify", "declined"]
    mode: Literal["model", "rules", "manual"]
    provider: str | None = None
    model: str | None = None
    latency_ms: int | None = None
    fallback_reason: str | None = None
    tools: tuple[str, ...] = ()
    message: str = ""
    # Questions the user can choose instead of typing again.
    choices: tuple[str, ...] = ()
    requests: tuple[AnalysisRequest, ...] = ()
    result_ids: tuple[str, ...] = ()
    facts: tuple[Fact, ...] = ()
    scope_text: str = ""
    trust_label: str = ""
    formula: str = ""
    limitations: tuple[str, ...] = ()
    created_at: datetime


# --- Reports -----------------------------------------------------------------------


class Review(Record):
    decision: Literal["approved", "returned"]
    reviewer: str
    reason: str
    decided_at: datetime


class Report(Record):
    report_id: str
    snapshot_id: str
    run_id: str
    scope_id: str
    revision: int
    predecessor_report_id: str | None = None
    title: str
    status: TrustStatus
    markdown: str
    answer_ids: tuple[str, ...] = ()
    note: str = ""
    created_at: datetime
    review: Review | None = None

    @property
    def state(self) -> str:
        return self.review.decision if self.review else "draft"


class RunSummary(Record):
    run_id: str
    snapshot_id: str
    dataset_name: str
    original_filename: str
    snapshot_revision: int
    mapping_revision: int
    control_revision: int | None
    execution_state: Literal["completed", "failed"]
    status: TrustStatus | None
    reason: str
    predecessor_run_id: str | None
    created_at: datetime


class SnapshotView(Record):
    snapshot: Snapshot
    profile: Profile
    preview: RowSet
    evaluation: Evaluation


class ImportOutcome(Record):
    view: SnapshotView
    created: bool
