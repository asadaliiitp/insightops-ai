"""The trust policy. Every screen, answer and export must use its result."""

from __future__ import annotations

import pandas as pd

from .contracts import (
    Assessment,
    Blocker,
    Check,
    CheckException,
    Grain,
    MappingSpec,
    Metric,
    Role,
    TrustStatus,
)
from .controls import Controls, covered_scope, run_checks
from .ingest import ROW_COLUMN
from .metrics import NET_SALES, compute_metrics, without_value
from .typed import TypedEvents, read_events, scoped_ids

POLICY_VERSION = "1"
_KEYED_GRAIN = {Grain.ORDER: Role.ORDER_ID, Grain.TRANSACTION: Role.TRANSACTION_ID}


def assess(
    frame: pd.DataFrame,
    spec: MappingSpec | None,
    controls: Controls | None,
    *,
    controls_required: bool,
) -> Assessment:
    """Apply the rules in order: held, profile only, reconciled, exploratory."""
    if spec is None:
        return pending(controls_required)
    if controls_required and controls is None:
        return Assessment(
            status=TrustStatus.HELD,
            reason="Controls supplied earlier are missing, so nothing can be released.",
        )
    events = read_events(frame, spec)
    metrics = compute_metrics(spec, events)
    checks: tuple[Check, ...] = tuple(filter(None, [_grain_check(spec, events)]))
    if controls:
        net_sales = next(m for m in metrics if m.metric_id == NET_SALES)
        checks += run_checks(spec, events, net_sales, controls)

    # A rule is only left unrun when another has failed, so failures alone decide.
    broken = [c for c in checks if c.state == "failed"]
    if broken:
        return Assessment(
            status=TrustStatus.HELD,
            reason=f"Business figures are withheld. {len(broken)} rule(s) not met, the first being "
            f"“{broken[0].title}”.",
            checks=checks,
            metrics=tuple(_withhold(m) for m in metrics),
        )
    if not any(m.available for m in metrics):
        return Assessment(
            status=TrustStatus.PROFILE_ONLY,
            reason="The confirmed columns do not support a business figure yet.",
            checks=checks,
            metrics=metrics,
        )
    if controls:
        return Assessment(
            status=TrustStatus.RECONCILED,
            reason=f"Transaction counts and net sales match independent controls for "
            f"{covered_scope(controls)}. Nothing else is verified.",
            checks=checks,
            metrics=tuple(_limit_scope(m) for m in metrics),
        )
    return Assessment(
        status=TrustStatus.EXPLORATORY,
        reason="Completeness unverified. No independent controls were supplied.",
        checks=checks,
        metrics=metrics,
    )


def preview(frame: pd.DataFrame, spec: MappingSpec) -> tuple[tuple[str, ...], tuple[Metric, ...]]:
    """Warnings and metric availability for an unconfirmed mapping, without any figure."""
    events = read_events(frame, spec)
    warnings = []
    if spec.column(Role.EVENT_DATE) and not spec.date_format:
        warnings.append("The date order is not chosen, so nothing that depends on dates can run.")
    if unread := events.problems.get("date_unreadable"):
        warnings.append(f"{len(unread):,} date(s) do not fit the chosen date order.")
    check = _grain_check(spec, events)
    if check and check.state == "failed":
        warnings.append(
            f"{check.exception_count:,} {spec.grain.value} ID(s) appear on more than one row. "
            "Confirming this puts the file on hold."
        )
    return tuple(warnings), tuple(without_value(m) for m in compute_metrics(spec, events))


def pending(controls_required: bool) -> Assessment:
    if controls_required:
        return Assessment(
            status=TrustStatus.HELD,
            reason="This dataset must match its controls. Confirm the mapping so they can run.",
        )
    return Assessment(
        status=TrustStatus.PROFILE_ONLY,
        reason="Column meanings are not confirmed, so no business figures are shown.",
    )


def _withhold(metric: Metric) -> Metric:
    return without_value(metric).model_copy(
        update={
            "blockers": (
                Blocker(message="Withheld while checks fail.", fix="Resolve the failed checks."),
            ),
            "notes": (),
        }
    )


def _limit_scope(metric: Metric) -> Metric:
    if metric.metric_id == NET_SALES or not metric.available:
        return metric
    return metric.model_copy(update={"notes": (*metric.notes, "Not covered by the controls.")})


def _grain_check(spec: MappingSpec, events: TypedEvents) -> Check | None:
    """Confirming one row per order or transaction makes its ID a unique key."""
    role = _KEYED_GRAIN.get(spec.grain)
    if role is None or spec.column(role) is None or spec.id_scope is None:
        return None
    ids = scoped_ids(events, role, spec.id_scope)
    if ids is None:
        return None
    repeated = ids[ids.duplicated(keep=False)]
    groups: dict[tuple, list[int]] = {}
    for key, row in zip(repeated, events.frame.loc[repeated.index, ROW_COLUMN], strict=True):
        groups.setdefault(key, []).append(row)
    title = f"Each {spec.grain.value} appears on one row"
    if not groups:
        return Check(rule_id="K01", title=title, state="passed")
    return Check(
        rule_id="K01",
        title=title,
        state="failed",
        remediation="Remove the repeats at the source, or correct what one row represents or "
        "where its ID is unique.",
        exception_count=len(groups),
        exceptions=tuple(
            CheckException(
                what=" / ".join(str(part) for part in key),
                expected="1 row",
                observed=f"{len(rows)} rows",
                source=f"rows {', '.join(str(r) for r in rows[:10])}",
            )
            for key, rows in list(groups.items())[:100]
        ),
    )
