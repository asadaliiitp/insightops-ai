"""Overview: what may be concluded, what may not, and the controls behind it."""

from __future__ import annotations

from datetime import date

import pandas as pd
import streamlit as st

from ..contracts import (
    AnalysisResult,
    Check,
    Filter,
    Intent,
    Metric,
    Period,
    Scope,
    SnapshotView,
    TrustStatus,
)
from ..controls import CONTROL_HEADINGS, STORE_HEADINGS
from ..demos import demo_controls
from ..text import esc, local_time
from . import charts, state


def render() -> None:
    view = state.active_view()
    if view is None:
        state.no_file()
        return
    evaluation = view.evaluation
    if evaluation.mapping is None:
        st.info("**Next step:** confirm what the columns mean.")
        state.page_button("Go to Mapping", state.MAPPING)
    else:
        assessment = evaluation.assessment
        if assessment.status is TrustStatus.HELD:
            _failures(assessment.checks)
        else:
            _figures(view, assessment.metrics)
            if assessment.status is not TrustStatus.PROFILE_ONLY:
                _analysis(view)
            _unavailable(assessment.metrics)
        _checks(assessment.checks)
    _controls(view)


def _figures(view: SnapshotView, metrics: tuple[Metric, ...]) -> None:
    shown = [m for m in metrics if m.available]
    if not shown:
        return
    st.subheader("Whole-file figures")
    for metric, column in zip(shown, st.columns(max(2, len(shown))), strict=False):
        with column.container(border=True, height="stretch"):
            st.metric(metric.name, metric.display)
            if view.evaluation.assessment.status is TrustStatus.EXPLORATORY:
                st.markdown(":orange-badge[Completeness unverified]")
            st.caption(
                f"{esc(metric.formula)}. Source: revision {view.snapshot.revision}, all rows."
            )
            for note in metric.notes:
                st.caption(esc(note))


# --- Periods, filters and charts ----------------------------------------------------


def _analysis(view: SnapshotView) -> None:
    coordinator, snapshot_id = state.coordinator(), view.snapshot.snapshot_id
    scope = coordinator.get_scope(snapshot_id)
    st.subheader("Periods and filters")
    _scope_form(view, scope)
    names = {m.metric_id: m.name for m in view.evaluation.assessment.metrics if m.available}
    st.subheader("Analysis")
    metric = next(iter(names))
    if len(names) > 1:
        metric = st.selectbox(
            "Figure", list(names), format_func=names.get, key="figure", disabled=state.busy()
        )
    requests = coordinator.report_requests(snapshot_id, metric)
    results = state.guarded(coordinator.analyse, snapshot_id, requests)
    if results is None:
        state.messages()
        return
    if not results:
        st.info("Map a date or a group column to see a trend or a breakdown.")
        return
    splits = [r for r in results if r.request.intent is Intent.BREAKDOWN]
    for result in results:
        if result.request.intent is not Intent.BREAKDOWN:
            _result(result)
    if splits:
        headings = {r.request.dimension: r.dimension_heading for r in splits}
        chosen = st.selectbox(
            "Split by", list(headings), format_func=headings.get, key="split", disabled=state.busy()
        )
        _result(next(r for r in splits if r.request.dimension == chosen))
    with st.container(horizontal=True):
        state.page_button("Ask a question", state.ASK)
        state.page_button("Review the report", state.REPORTS, primary=False)


def _result(result: AnalysisResult) -> None:
    title = {
        Intent.SUMMARY: result.name,
        Intent.COMPARISON: f"{result.name}: later against earlier period",
        Intent.TREND: f"{result.name} over time",
        Intent.BREAKDOWN: f"{result.name} by {result.dimension_heading}",
    }[result.request.intent]
    with st.container(border=True):
        st.markdown(f"**{esc(title)}**")
        if not result.available:
            for blocker in result.blockers:
                st.info(esc(f"{blocker.message} {blocker.fix}"))
            return
        if result.request.intent is Intent.TREND:
            charts.trend(result, f"chart_{result.result_id}")
        elif result.request.intent is Intent.BREAKDOWN:
            draw = charts.contributions if result.comparison else charts.totals
            draw(result, f"chart_{result.result_id}")
            _group_table(result)
        elif result.comparison:
            _comparison(result)
        else:
            st.markdown(f"**{esc(result.total_display)}** {state.trust_badge(result.trust_label)}")
        limits = [f"Evidence {result.result_id}. {result.formula}.", *result.limitations]
        st.caption("  \n".join(esc(line) for line in limits))


def _comparison(result: AnalysisResult) -> None:
    change, request = result.comparison, result.request
    later, earlier, delta = st.columns(3)
    for column, name, value in (
        (later, request.current.text, change.current_display),
        (earlier, request.prior.text, change.prior_display),
        (delta, "Change", change.delta_display),
    ):
        column.metric(name, value)
    words = []
    if change.percent_display:
        words.append(f"**{esc(change.percent_display)}**")
    if change.declined:
        words.append(f":red-badge[Decline: {change.threshold}% or more]")
    words.append(state.trust_badge(result.trust_label))
    st.markdown(" ".join(words))


def _group_table(result: AnalysisResult) -> None:
    rows = []
    for g in result.groups:
        row = {result.dimension_heading: esc(g.label)}
        if result.comparison:
            row |= {
                "Earlier": esc(g.prior_display),
                "Later": esc(g.current_display),
                "Change": esc(g.delta_display),
            }
        else:
            row["Total"] = esc(g.current_display)
        rows.append(row)
    total = {result.dimension_heading: "All groups"}
    if change := result.comparison:
        total |= {
            "Earlier": esc(change.prior_display),
            "Later": esc(change.current_display),
            "Change": esc(change.delta_display),
        }
    else:
        total["Total"] = esc(result.total_display)
    with st.expander("Show as a table"):
        st.table(pd.DataFrame([*rows, total]).set_index(result.dimension_heading))


def _scope_form(view: SnapshotView, scope: Scope | None) -> None:
    coordinator, snapshot_id = state.coordinator(), view.snapshot.snapshot_id
    observed, usual, problem = coordinator.period_options(snapshot_id)
    st.markdown(f"**In use:** {esc(coordinator.scope_text(snapshot_id))}")
    # Keyed by revision, so the form always restarts from what is confirmed.
    key = f"{view.evaluation.run_id}_{scope.revision if scope else 0}"
    confirmed = scope is not None and scope.current is not None
    current = prior = None
    if not confirmed and problem is None:
        st.info(
            "**Next step:** confirm the two periods to compare. The dates below were seen in the "
            "file. Only you can tell whether they are complete."
        )
    with st.expander("Change periods or filters", expanded=not confirmed):
        if problem:
            st.info(esc(f"Periods cannot be compared. {problem.message} {problem.fix}"))
        elif len(observed) < 2:
            st.info("The file has fewer than two dates, so there is nothing to compare.")
        else:
            st.caption(f"Dates in the file: {Period(start=observed[0], end=observed[-1]).text}.")
            chosen = (scope.current, scope.prior) if confirmed else usual or (None, None)
            left, right = st.columns(2)
            with left:
                current = _period_input("Later period", chosen[0], observed, f"later_{key}")
            with right:
                prior = _period_input("Earlier period", chosen[1], observed, f"earlier_{key}")
        filters = _filter_inputs(snapshot_id, scope, key)
        ready = (current is None) == (prior is None)
        actions = st.container(horizontal=True)
        actions.button(
            "Confirm periods and filters",
            type="primary",
            key="confirm_scope",
            disabled=state.busy() or not ready or not (current or filters or scope),
            on_click=state.request,
            args=(_set_scope, snapshot_id, current, prior, filters),
        )
        actions.button(
            "Reset filters",
            key="reset_filters",
            disabled=state.busy() or not (scope and scope.filters),
            on_click=state.request,
            args=(
                _set_scope,
                snapshot_id,
                scope.current if scope else None,
                scope.prior if scope else None,
                (),
            ),
        )


def _period_input(
    label: str, chosen: Period | None, observed: tuple[date, ...], key: str
) -> Period | None:
    picked = st.date_input(
        label,
        (chosen.start, chosen.end) if chosen else (),
        min_value=observed[0],
        max_value=observed[-1],
        format="YYYY-MM-DD",
        key=key,
        disabled=state.busy(),
        help="Pick a first and a last day. For one day, pick it twice.",
    )
    return Period(start=picked[0], end=picked[1]) if len(picked) == 2 else None


def _filter_inputs(snapshot_id: str, scope: Scope | None, key: str) -> tuple[Filter, ...]:
    active = {f.column_id: f.values for f in (scope.filters if scope else ())}
    chosen = []
    for dimension in state.coordinator().dimensions(snapshot_id):
        values = state.coordinator().group_values(snapshot_id, dimension.column_id)
        picked = st.multiselect(
            f"Only these: {esc(dimension.heading)}",
            values,
            default=active.get(dimension.column_id, ()),
            format_func=lambda v: "(blank)" if v is None else v,
            placeholder="All",
            key=f"filter_{dimension.column_id}_{key}",
            disabled=state.busy(),
        )
        if picked:
            chosen.append(Filter(column_id=dimension.column_id, values=tuple(picked)))
    return tuple(chosen)


def _set_scope(
    snapshot_id: str, current: Period | None, prior: Period | None, filters: tuple[Filter, ...]
) -> None:
    scope = state.coordinator().set_scope(snapshot_id, current, prior, filters)
    st.session_state.message = (
        f"Periods and filters are confirmed (revision {scope.revision}). A new draft report is "
        "ready."
    )


def _unavailable(metrics: tuple[Metric, ...]) -> None:
    missing = [m for m in metrics if not m.available]
    if not missing:
        return
    st.subheader("Not available")
    st.table(
        pd.DataFrame(
            [
                {
                    "Figure": m.name,
                    "Why": esc(" ".join(b.message for b in m.blockers)),
                    "What would help": esc(" ".join(b.fix for b in m.blockers)),
                }
                for m in missing
            ]
        ).set_index("Figure")
    )


def _failures(checks: tuple[Check, ...]) -> None:
    st.subheader("What must be fixed")
    failed = [c for c in checks if c.state == "failed"]
    if not failed:
        st.error("The stored control files are missing or altered. Upload them again below.")
    for check in failed:
        st.markdown(f"**{check.rule_id} not met: {esc(check.title)}**  \n{esc(check.remediation)}")
        st.dataframe(
            [
                {
                    "Where": e.what,
                    "Expected": e.expected,
                    "Found": e.observed,
                    "Source": e.source,
                }
                for e in check.exceptions
            ],
            hide_index=True,
            width="stretch",
        )
        if check.exception_count > len(check.exceptions):
            st.caption(f"Showing {len(check.exceptions):,} of {check.exception_count:,} problems.")


def _checks(checks: tuple[Check, ...]) -> None:
    if not checks:
        return
    words = {"passed": "Passed", "failed": "Failed", "not_run": "Not run"}
    with st.expander(f"All checks ({len(checks)})"):
        st.table(
            pd.DataFrame(
                [
                    {"Check": c.rule_id, "Rule": esc(c.title), "Result": words[c.state]}
                    for c in checks
                ]
            ).set_index("Check")
        )


# --- Controls ----------------------------------------------------------------------


def _add_controls(dataset_id: str, stores, controls, roster: str) -> None:
    state.coordinator().add_controls(dataset_id, stores, controls, roster.split(","))
    st.session_state.message = "Controls are attached and the checks have run."


def _add_demo_controls(dataset_id: str) -> None:
    state.coordinator().add_demo_controls(dataset_id)
    st.session_state.message = "Example controls are attached and the checks have run."


def _controls(view: SnapshotView) -> None:
    st.subheader("Independent controls")
    dataset_id = view.snapshot.dataset_id
    current = view.evaluation.control_set
    if current:
        st.markdown(
            f"Control set {current.revision}, added {local_time(current.created_at)}: "
            f"{esc(current.stores_filename)} and {esc(current.controls_filename)}. Every revision "
            "of this dataset must now match its controls."
        )
    else:
        st.markdown(
            "Optional, for retail sales. Daily counts and totals from a separate system show "
            "whether this file is complete. Once added, they stay required for this dataset."
        )
        if demo_controls(dataset_id):
            st.button(
                "Use the example controls",
                on_click=state.request,
                args=(_add_demo_controls, dataset_id),
                disabled=state.busy(),
                key="demo_controls",
            )
    with st.expander("Replace the controls" if current else "Upload controls"):
        st.caption(
            f"Stores file headings: {', '.join(STORE_HEADINGS)}. "
            f"Controls file headings: {', '.join(CONTROL_HEADINGS)}. "
            "Dates are YYYY-MM-DD. Never build the controls from the sales file itself."
        )
        revision = current.revision if current else 0
        stores = st.file_uploader(
            "Stores file", type=["csv"], disabled=state.busy(), key=f"stores_{revision}"
        )
        controls = st.file_uploader(
            "Controls file", type=["csv"], disabled=state.busy(), key=f"controls_{revision}"
        )
        roster = st.text_input(
            "All stores that should report, separated by commas",
            ", ".join(current.roster) if current else "",
            disabled=state.busy(),
            key=f"roster_{revision}",
        )
        ready = stores is not None and controls is not None and bool(roster.strip())
        st.button(
            "Attach controls",
            disabled=state.busy() or not ready,
            on_click=state.request,
            args=(
                _add_controls,
                dataset_id,
                (stores.name, stores.getvalue()) if stores else None,
                (controls.name, controls.getvalue()) if controls else None,
                roster,
            ),
            key="attach_controls",
        )
