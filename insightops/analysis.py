"""Exact comparisons, contributions and trends for one confirmed run.

Every figure on a chart, in an answer and in a report comes from an AnalysisResult made here.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal, localcontext
from functools import cached_property

import pandas as pd

from .contracts import (
    AnalysisRequest,
    AnalysisResult,
    Blocker,
    Column,
    Comparison,
    Dimension,
    Evaluation,
    Fact,
    Filter,
    Group,
    Intent,
    MappingSpec,
    Metric,
    Period,
    Point,
    Profile,
    Role,
    TrustStatus,
)
from .errors import ErrorCode, InsightOpsError
from .ingest import ROW_COLUMN
from .metrics import (
    METRIC_VERSION,
    MINUS,
    NET_SALES,
    ORDER_COUNT,
    UNITS,
    format_money,
    format_quantity,
)
from .typed import TypedEvents, exact_sum, read_events, scoped_ids
from .values import is_blank

ANALYSIS_VERSION = "1"
GROUPING_ROLES = (Role.STORE_ID, Role.REGION, Role.CATEGORY, Role.PRODUCT, Role.DIMENSION)
WEEK = dt.timedelta(days=7)
TOP_CHANGES = 3
TOP_GROUPS = 10
MAX_DAILY_POINTS = 92
BLANK = "(blank)"
UNVERIFIED, RECONCILED, NOT_COVERED = (
    "Completeness unverified",
    "Reconciled",
    "Not covered by the controls",
)
_NO_ROWS_FIX = "Choose dates that the file covers, or clear the filters."


@dataclass(frozen=True)
class Dataset:
    """Typed rows of one run, with what is needed to describe results honestly."""

    run_id: str
    spec: MappingSpec
    status: TrustStatus
    metrics: Mapping[str, Metric]
    events: TypedEvents
    raw: pd.DataFrame
    headings: Mapping[str, str]
    # Open stores by date, from controls that passed. None without controls.
    calendar: Mapping[dt.date, frozenset[str]] | None = None
    threshold: Decimal = Decimal(10)
    _atoms: dict[str, list] = field(default_factory=dict)

    @cached_property
    def dimensions(self) -> tuple[Dimension, ...]:
        found = [
            Dimension(column_id=column, heading=self.headings[column], role=role)
            for column, role in self.spec.roles.items()
            if role in GROUPING_ROLES
        ]
        return tuple(sorted(found, key=lambda d: GROUPING_ROLES.index(d.role)))

    @cached_property
    def dates(self) -> list[dt.date | None]:
        name = Role.EVENT_DATE.value
        return self.events.frame[name].tolist() if name in self.events.frame else []

    @cached_property
    def observed_dates(self) -> tuple[dt.date, ...]:
        return tuple(sorted({d for d in self.dates if d}))

    def labels(self, column_id: str) -> list[str | None]:
        return [None if is_blank(v) else v for v in self.raw[column_id].tolist()]

    def distinct(self, column_id: str) -> tuple[str | None, ...]:
        found = set(self.labels(column_id))
        return (*sorted(v for v in found if v is not None), *([None] if None in found else []))

    def atoms(self, metric: str) -> list:
        """What each row adds to the metric: an amount, a quantity, or an order ID."""
        if metric not in self._atoms:
            if metric == ORDER_COUNT:
                ids = scoped_ids(self.events, Role.ORDER_ID, self.spec.id_scope)
                values = ids.reindex(self.events.frame.index).tolist()
                self._atoms[metric] = [v if isinstance(v, tuple) else None for v in values]
            else:
                role = Role.REVENUE if metric == NET_SALES else Role.QUANTITY
                self._atoms[metric] = self.events.frame[role.value].tolist()
        return self._atoms[metric]

    def total(self, metric: str, atoms: Iterable) -> Decimal | None:
        """None when no row has a value, because absence is not zero."""
        present = [a for a in atoms if a is not None]
        if not present:
            return None
        if metric == ORDER_COUNT:
            return Decimal(len(set(present)))
        return exact_sum(Decimal(a) for a in present)

    def show(self, metric: str, value: Decimal) -> str:
        if metric == NET_SALES:
            return format_money(int(value), self.events.currency)
        if metric == UNITS:
            return f"{format_quantity(value)} {self.spec.quantity_unit}"
        return f"{value:,}"

    def show_change(self, metric: str, value: Decimal) -> str:
        sign = "+" if value > 0 else MINUS if value < 0 else ""
        return sign + self.show(metric, abs(value))


def build_dataset(
    frame: pd.DataFrame,
    columns: tuple[Column, ...],
    evaluation: Evaluation,
    calendar: Mapping[dt.date, frozenset[str]] | None,
    threshold: Decimal,
) -> Dataset:
    spec = evaluation.mapping.spec
    events = read_events(frame, spec)
    raw = frame.set_index(ROW_COLUMN).loc[events.frame[ROW_COLUMN].tolist()]
    return Dataset(
        run_id=evaluation.run_id,
        spec=spec,
        status=evaluation.assessment.status,
        metrics={m.metric_id: m for m in evaluation.assessment.metrics},
        events=events,
        raw=raw,
        headings={c.column_id: c.heading for c in columns},
        calendar=calendar,
        threshold=threshold,
    )


# --- Scope -------------------------------------------------------------------------


def _date_blockers(data: Dataset) -> list[Blocker]:
    if data.spec.column(Role.EVENT_DATE) is None:
        return [Blocker(message="No column is mapped as the date.", fix="Map the date column.")]
    if not data.spec.date_format:
        return [
            Blocker(
                message="The date order is not confirmed.",
                fix="Choose the date order on the Mapping screen.",
            )
        ]
    return [
        Blocker(
            message=f"{len(data.events.problems[problem]):,} row(s) {what}, so they cannot be "
            "placed in a period.",
            fix="Correct these dates in the source.",
        )
        for problem, what in (
            ("date_unreadable", "have a date that cannot be read"),
            ("date_blank", "have no date"),
        )
        if problem in data.events.problems
    ]


def date_problem(data: Dataset) -> Blocker | None:
    """Why this file cannot be split by date, if it cannot."""
    return next(iter(_date_blockers(data)), None)


def default_periods(data: Dataset, today: dt.date) -> tuple[Period, Period] | None:
    """The last complete day and the same weekday a week earlier, if the file has both."""
    if _date_blockers(data):
        return None
    known = {*data.observed_dates, *(data.calendar or ())}
    latest = max((d for d in known if d < today), default=None)
    if latest is None or latest - WEEK not in known:
        return None
    prior = latest - WEEK
    return Period(start=latest, end=latest), Period(start=prior, end=prior)


def check_scope(
    data: Dataset, current: Period | None, prior: Period | None, filters: tuple[Filter, ...]
) -> None:
    def refuse(message: str, fix: str) -> None:
        raise InsightOpsError(ErrorCode.SCOPE_INVALID, message, fix)

    if (current is None) != (prior is None):
        refuse("A comparison needs two periods.", "Choose both periods.")
    if current and prior:
        if current.days < 1 or prior.days < 1:
            refuse("A period ends before it starts.", "Choose an end date on or after the start.")
        if current.days != prior.days:
            refuse(
                f"The periods have different lengths ({current.days} and {prior.days} days).",
                "Choose two periods with the same number of days.",
            )
        if prior.end >= current.start:
            refuse(
                "The earlier period must end before the later one starts.",
                "Choose two periods that do not overlap.",
            )
    allowed = {d.column_id for d in data.dimensions}
    for chosen in filters:
        if chosen.column_id not in allowed or not chosen.values:
            refuse("That column cannot be used as a filter.", "Choose a listed column and value.")
        if not set(chosen.values) <= set(data.distinct(chosen.column_id)):
            refuse("A chosen filter value is not in this file.", "Choose from the listed values.")


def _kept(data: Dataset, filters: tuple[Filter, ...]) -> list[bool]:
    kept = [True] * len(data.events.frame)
    for chosen in filters:
        values = set(chosen.values)
        kept = [k and v in values for k, v in zip(kept, data.labels(chosen.column_id), strict=True)]
    return kept


def describe_scope(data: Dataset, request: AnalysisRequest) -> str:
    parts = []
    if request.current and request.prior:
        parts.append(f"{request.current.text} compared with {request.prior.text}")
    else:
        parts.append("Whole file")
    for chosen in request.filters:
        values = " or ".join(BLANK if v is None else v for v in chosen.values)
        parts.append(f"{data.headings[chosen.column_id]} is {values}")
    return "; ".join(parts)


def _only_stores(data: Dataset, request: AnalysisRequest) -> bool:
    """Controls prove net sales by store and date. Any other split goes beyond them."""
    store = data.spec.column(Role.STORE_ID)
    used = {f.column_id for f in request.filters} | {request.dimension or store}
    return request.metric == NET_SALES and used <= {store}


def _verified_zero(data: Dataset, request: AnalysisRequest, days: Iterable[dt.date]) -> bool:
    """No rows, but passed controls cover every day, so the total really is zero."""
    return (
        data.calendar is not None
        and _only_stores(data, request)
        and all(day in data.calendar for day in days)
    )


def _trust_label(data: Dataset, request: AnalysisRequest) -> str:
    if data.status is TrustStatus.EXPLORATORY:
        return UNVERIFIED
    return RECONCILED if _only_stores(data, request) else NOT_COVERED


def _limits(data: Dataset, request: AnalysisRequest) -> list[str]:
    limits = []
    if data.status is TrustStatus.EXPLORATORY:
        limits.append("Completeness unverified. No independent controls were supplied.")
        if request.current:
            limits.append("The analyst confirmed these dates. The file cannot prove them complete.")
    elif not _only_stores(data, request):
        limits.append("Controls cover net sales by store and date, but not this figure or split.")
    return [*limits, *data.metrics[request.metric].notes]


# --- Calculations ------------------------------------------------------------------


def result_id(data_run: str, threshold: Decimal, request: AnalysisRequest) -> str:
    key = f"{data_run}|{ANALYSIS_VERSION}|{METRIC_VERSION}|{threshold}|{request.model_dump_json()}"
    return f"E-{hashlib.sha256(key.encode()).hexdigest()[:12]}"


def analyse(data: Dataset, request: AnalysisRequest) -> AnalysisResult:
    metric = data.metrics.get(request.metric)
    if metric is None or request.intent is Intent.PROFILE:
        raise InsightOpsError(
            ErrorCode.QUESTION_INVALID, "That figure does not exist.", "Choose a listed figure."
        )
    check_scope(data, request.current, request.prior, request.filters)
    dimension = next((d for d in data.dimensions if d.column_id == request.dimension), None)
    result = AnalysisResult(
        result_id=result_id(data.run_id, data.threshold, request),
        run_id=data.run_id,
        request=request,
        name=metric.name,
        formula=metric.formula,
        unit=metric.unit,
        scope_text=describe_scope(data, request),
        trust_label=_trust_label(data, request),
        dimension_heading=dimension.heading if dimension else None,
        limitations=tuple(_limits(data, request)),
    )
    blockers = list(metric.blockers)
    if not blockers and (request.intent is Intent.TREND or request.current):
        blockers += _date_blockers(data)
    if request.intent is Intent.BREAKDOWN:
        if dimension is None:
            blockers.append(
                Blocker(message="That column cannot be used for groups.", fix="Choose a group.")
            )
        elif request.metric == ORDER_COUNT:
            blockers.append(
                Blocker(
                    message="One order can belong to several groups, so order counts by group do "
                    "not add up.",
                    fix="Break down net sales or quantity instead.",
                )
            )
    if blockers:
        return result.model_copy(update={"blockers": tuple(blockers)})
    calculate = {
        Intent.SUMMARY: _summary,
        Intent.TREND: _trend,
        Intent.COMPARISON: _comparison,
        Intent.BREAKDOWN: _breakdown,
    }[request.intent]
    with localcontext(prec=80):
        return result.model_copy(update=calculate(data, request, result))


def _no_rows(what: str) -> dict:
    return {
        "blockers": (
            Blocker(
                message=f"The file has no rows for {what}. Missing dates are never counted as "
                "zero.",
                fix=_NO_ROWS_FIX,
            ),
        )
    }


def _summary(data: Dataset, request: AnalysisRequest, result: AnalysisResult) -> dict:
    kept = _kept(data, request.filters)
    atoms = data.atoms(request.metric)
    total = data.total(request.metric, (a for a, k in zip(atoms, kept, strict=True) if k))
    if total is None:
        return _no_rows("this selection")
    return {"total": total, "total_display": data.show(request.metric, total)}


def _trend(data: Dataset, request: AnalysisRequest, result: AnalysisResult) -> dict:
    days: dict[dt.date, list] = {}
    kept = _kept(data, request.filters)
    for day, atom, keep in zip(data.dates, data.atoms(request.metric), kept, strict=True):
        if keep:
            days.setdefault(day, []).append(atom)
    if _verified_zero(data, request, ()):
        for day in data.calendar or ():
            days.setdefault(day, [0])
    monthly = len(days) > MAX_DAILY_POINTS
    buckets: dict[dt.date, list] = {}
    for day, atoms in days.items():
        buckets.setdefault(day.replace(day=1) if monthly else day, []).extend(atoms)
    points = []
    for start in sorted(buckets):
        value = data.total(request.metric, buckets[start])
        if value is not None:
            label = f"{start:%b %Y}" if monthly else f"{start.day} {start:%b %Y}"
            points.append(
                Point(
                    label=label,
                    start=start,
                    value=value,
                    display=data.show(request.metric, value),
                )
            )
    if not points:
        return _no_rows("this selection")
    limits = list(result.limitations)
    span = (max(days) - min(days)).days + 1
    if gaps := span - len(days):
        where = "are missing from their months" if monthly else "are left out"
        limits.append(
            f"{gaps:,} of {span:,} calendar day(s) have no rows. They {where} and are not "
            "counted as zero."
        )
    return {"points": tuple(points), "monthly": monthly, "limitations": tuple(limits)}


def _calendar_days(period: Period) -> list[dt.date]:
    return [period.start + dt.timedelta(days=i) for i in range(period.days)]


def _coverage(data: Dataset, request: AnalysisRequest) -> tuple[list[Blocker], int]:
    """Problems that stop a comparison, and how many of its days have no rows."""
    current, prior = _calendar_days(request.current), _calendar_days(request.prior)
    if data.calendar is not None:
        outside = [d for d in (*current, *prior) if d not in data.calendar]
        if outside:
            return [
                Blocker(
                    message=f"The controls do not cover {len(outside)} day(s) of these periods.",
                    fix="Choose dates that the controls cover, or add controls for them.",
                )
            ], 0
        if any(data.calendar[c] != data.calendar[p] for c, p in zip(current, prior, strict=True)):
            return [
                Blocker(
                    message="Different stores were open on the compared days.",
                    fix="Choose days with the same stores open.",
                )
            ], 0
        return [], 0
    observed = set(data.observed_dates)
    for period, days in ((request.current, current), (request.prior, prior)):
        if not observed.intersection(days):
            return list(_no_rows(period.text)["blockers"]), 0
    return [], sum(d not in observed for d in (*current, *prior))


def _sides(data: Dataset, request: AnalysisRequest, labels: list) -> dict[object, tuple]:
    """Atoms by label, split into the current and the prior period."""
    sides: dict[object, tuple[list, list]] = {}
    kept = _kept(data, request.filters)
    rows = zip(data.dates, data.atoms(request.metric), labels, kept, strict=True)
    for day, atom, label, keep in rows:
        if not keep:
            continue
        if request.current.start <= day <= request.current.end:
            sides.setdefault(label, ([], []))[0].append(atom)
        elif request.prior.start <= day <= request.prior.end:
            sides.setdefault(label, ([], []))[1].append(atom)
    return sides


def _comparison(data: Dataset, request: AnalysisRequest, result: AnalysisResult) -> dict:
    if request.current is None:
        return {
            "blockers": (
                Blocker(
                    message="No periods are confirmed.", fix="Confirm two periods on Overview."
                ),
            )
        }
    blockers, missing = _coverage(data, request)
    if blockers:
        return {"blockers": tuple(blockers)}
    sides = _sides(data, request, [None] * len(data.dates)).get(None, ([], []))
    totals = []
    for period, atoms in zip((request.current, request.prior), sides, strict=True):
        total = data.total(request.metric, atoms)
        if total is None:
            if not _verified_zero(data, request, _calendar_days(period)):
                return _no_rows(f"{period.text} in this selection")
            total = Decimal(0)
        totals.append(total)
    current, prior = totals
    delta = current - prior
    limits = list(result.limitations)
    percent = None
    if missing:
        limits.append(
            f"{missing} day(s) in these periods have no rows, so no percentage or decline flag "
            "is shown."
        )
    elif prior <= 0:
        limits.append(
            "No percentage or decline flag is shown, because the earlier total is not above zero."
        )
    else:
        # Cut rather than rounded, so a drop just short of the rule never looks like it met it.
        cut = (100 * delta / prior).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        percent = f"{cut:+,}%".replace("-", MINUS) if cut else "0.00%"
    show = data.show
    return {
        "total": current,
        "total_display": show(request.metric, current),
        "limitations": tuple(limits),
        "comparison": Comparison(
            current=current,
            prior=prior,
            delta=delta,
            current_display=show(request.metric, current),
            prior_display=show(request.metric, prior),
            delta_display=data.show_change(request.metric, delta),
            percent_display=percent,
            declined=percent is not None and 100 * delta <= -data.threshold * prior,
            threshold=data.threshold,
        ),
    }


def _group_id(value: str | None) -> str:
    return "blank" if value is None else f"value:{value}"


def _breakdown(data: Dataset, request: AnalysisRequest, result: AnalysisResult) -> dict:
    labels = data.labels(request.dimension)
    if request.current is None:
        return _top_groups(data, request, labels)
    whole = _comparison(data, request, result)
    if "blockers" in whole:
        return whole
    changes = []
    for value, sides in _sides(data, request, labels).items():
        current, prior = (data.total(request.metric, atoms) for atoms in sides)
        if current is None and prior is None:
            continue
        # With passed controls, an open store without rows is a verified zero.
        zero = Decimal(0) if _verified_zero(data, request, ()) else None
        current, prior = (zero if side is None else side for side in (current, prior))
        delta = (current or Decimal(0)) - (prior or Decimal(0))
        changes.append(_changed(data, request.metric, value, current, prior, delta))
    changes.sort(key=lambda g: (g.delta, g.group_id))
    declines = [g for g in changes if g.delta < 0][:TOP_CHANGES]
    offsets = sorted((g for g in changes if g.delta > 0), key=lambda g: (-g.delta, g.group_id))
    shown = [*declines, *offsets[:TOP_CHANGES]]
    rest = [g for g in changes if g not in shown]
    if rest:
        shown.append(_remainder(data, request.metric, rest, compared=True))
    if sum(g.delta for g in shown) != whole["comparison"].delta:
        raise ArithmeticError("Group changes do not add up to the total change")
    return whole | {"groups": tuple(shown)}


def _changed(
    data: Dataset,
    metric: str,
    value: str | None,
    current: Decimal | None,
    prior: Decimal | None,
    delta: Decimal,
) -> Group:
    return Group(
        group_id=_group_id(value),
        label=BLANK if value is None else value,
        current=current,
        prior=prior,
        delta=delta,
        current_display="No rows" if current is None else data.show(metric, current),
        prior_display="No rows" if prior is None else data.show(metric, prior),
        delta_display=data.show_change(metric, delta),
    )


def _remainder(data: Dataset, metric: str, rest: list[Group], *, compared: bool) -> Group:
    def add(side: str) -> Decimal:
        return exact_sum(getattr(g, side) or Decimal(0) for g in rest)

    label = f"All other groups ({len(rest):,})"
    current = add("current")
    shown = Group(
        group_id="remainder",
        label=label,
        current=current,
        current_display=data.show(metric, current),
        members=len(rest),
    )
    if not compared:
        return shown
    prior, delta = add("prior"), add("delta")
    return shown.model_copy(
        update={
            "prior": prior,
            "prior_display": data.show(metric, prior),
            "delta": delta,
            "delta_display": data.show_change(metric, delta),
        }
    )


def _top_groups(data: Dataset, request: AnalysisRequest, labels: list[str | None]) -> dict:
    kept = _kept(data, request.filters)
    atoms: dict[str | None, list] = {}
    for label, atom, keep in zip(labels, data.atoms(request.metric), kept, strict=True):
        if keep and atom is not None:
            atoms.setdefault(label, []).append(atom)
    if not atoms:
        return _no_rows("this selection")
    groups = []
    for value, found in atoms.items():
        total = data.total(request.metric, found)
        groups.append(
            Group(
                group_id=_group_id(value),
                label=BLANK if value is None else value,
                current=total,
                current_display=data.show(request.metric, total),
            )
        )
    groups.sort(key=lambda g: (-g.current, g.group_id))
    total = exact_sum(g.current for g in groups)
    shown, rest = groups[:TOP_GROUPS], groups[TOP_GROUPS:]
    if rest:
        shown = [*shown, _remainder(data, request.metric, rest, compared=False)]
    if exact_sum(g.current for g in shown) != total:
        raise ArithmeticError("Groups do not add up to the total")
    return {
        "groups": tuple(shown),
        "total": total,
        "total_display": data.show(request.metric, total),
    }


# --- Sentences ---------------------------------------------------------------------


def result_facts(result: AnalysisResult) -> tuple[Fact, ...]:
    """Plain sentences. Each states only figures stored in the result."""

    def fact(part: str, text: str) -> Fact:
        return Fact(evidence_id=f"{result.result_id}/{part}", text=text)

    if not result.available:
        return ()
    request, change = result.request, result.comparison
    facts = []
    if change:
        size = f" ({change.percent_display})" if change.percent_display else ""
        facts.append(
            fact(
                "total",
                f"{result.name}: {change.current_display} for {request.current.text}, against "
                f"{change.prior_display} for {request.prior.text}. Change: "
                f"{change.delta_display}{size}.",
            )
        )
        if change.declined:
            facts.append(
                fact(
                    "decline",
                    f"This meets the decline rule: a drop of {change.threshold}% or more.",
                )
            )
    elif result.points:
        points = result.points
        high = max(points, key=lambda p: p.value)
        low = min(points, key=lambda p: p.value)
        facts.append(
            fact(
                "range",
                f"{result.name} went from {points[0].display} ({points[0].label}) to "
                f"{points[-1].display} ({points[-1].label}).",
            )
        )
        if len(points) > 2:
            facts.append(
                fact(
                    "extremes",
                    f"Highest: {high.display} ({high.label}). Lowest: {low.display} ({low.label}).",
                )
            )
    else:
        facts.append(fact("total", f"{result.name}: {result.total_display}."))
    for i, group in enumerate(result.groups, 1):
        where = f"{result.dimension_heading} {group.label}"
        if group.group_id == "remainder":
            where = group.label
        if change:
            text = (
                f"{where}: {group.delta_display} (from {group.prior_display} to "
                f"{group.current_display})."
            )
        else:
            text = f"{where}: {group.current_display}."
        facts.append(fact(f"group{i}", text))
    return tuple(facts)


def combined_facts(results: Iterable[AnalysisResult]) -> list[tuple[AnalysisResult, list[Fact]]]:
    """Facts by result. Breakdowns of one comparison share its total, so it is stated once."""
    stated: list[tuple[str, Comparison]] = []
    combined = []
    for result in results:
        facts = list(result_facts(result))
        key = (result.name, result.comparison)
        if result.comparison and key in stated and result.groups:
            facts = [f for f in facts if "/group" in f.evidence_id]
        elif result.comparison:
            stated.append(key)
        combined.append((result, facts))
    return combined


def profile_facts(profile: Profile) -> tuple[Fact, ...]:
    """What may be said about any file, mapped or not."""
    facts = [
        Fact(
            evidence_id="P-shape",
            text=f"The file has {profile.row_count:,} rows and {profile.column_count} columns.",
        ),
        Fact(
            evidence_id="P-repeats",
            text=f"{profile.duplicate_row_count:,} row(s) exactly repeat an earlier row.",
        ),
    ]
    facts += [
        Fact(evidence_id=f"P-{f.finding_id}", text=f.message)
        for f in profile.findings
        if f.severity == "warning"
    ]
    if len(facts) == 2:
        facts.append(Fact(evidence_id="P-warnings", text="The profile raised no warnings."))
    return tuple(facts)
