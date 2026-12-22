"""Reports: the automatic draft, the review and the export."""

from __future__ import annotations

import streamlit as st

from ..contracts import Report, TrustStatus
from ..text import esc, local_time
from . import state

_STATE = {
    "draft": ("blue", "DRAFT"),
    "approved": ("green", "APPROVED"),
    "returned": ("orange", "RETURNED"),
}


def render() -> None:
    view = state.active_view()
    if view is None:
        state.no_file()
        return
    snapshot_id = view.snapshot.snapshot_id
    report = state.guarded(state.coordinator().current_report, snapshot_id)
    if report is None:
        state.messages()
        return
    colour, word = _STATE[report.state]
    st.subheader("Report")
    st.markdown(
        f":{colour}-badge[{word}] Revision {report.revision}, "
        f"written {local_time(report.created_at)}"
    )
    if report.status is TrustStatus.HELD:
        _held(snapshot_id)
    else:
        with st.container(border=True):
            if report.state == "draft":
                _review(snapshot_id, report)
            else:
                _decided(snapshot_id, report)
    with st.container(border=True):
        # Every value from the file was escaped when the report was written.
        st.markdown(report.markdown)
    _history(snapshot_id)


def _held(snapshot_id: str) -> None:
    st.error("This file is on hold, so its report cannot be approved or exported.")
    st.download_button(
        "Download the exception log",
        state.coordinator().exception_log(snapshot_id),
        file_name="insightops-exception-log.md",
        mime="text/markdown",
        key="exception_log",
        on_click="ignore",
    )


def _review(snapshot_id: str, report: Report) -> None:
    st.markdown("Review the draft below, then approve it or return it with a reason.")
    # Keyed by report, so text typed for one draft never decides another.
    left, right = st.columns(2)
    reviewer = left.text_input(
        "Reviewer name",
        key=f"reviewer_{report.report_id}",
        max_chars=60,
        disabled=state.busy(),
        help="A label only. This computer does not check who you are.",
    )
    reason = right.text_input(
        "Reason (needed to return it)",
        key=f"reason_{report.report_id}",
        max_chars=1000,
        disabled=state.busy(),
    )
    actions = st.container(horizontal=True)
    named = bool(reviewer.strip())
    actions.button(
        "Approve",
        type="primary",
        key="approve",
        disabled=state.busy() or not named,
        on_click=state.request,
        args=(_decide, snapshot_id, report.report_id, "approved", reviewer, reason),
    )
    actions.button(
        "Return",
        key="return",
        disabled=state.busy() or not named or not reason.strip(),
        on_click=state.request,
        args=(_decide, snapshot_id, report.report_id, "returned", reviewer, reason),
    )


def _decide(snapshot_id: str, report_id: str, decision: str, reviewer: str, reason: str) -> None:
    state.coordinator().review_report(snapshot_id, report_id, decision, reviewer, reason)
    st.session_state.message = f"The report was {decision}."


def _decided(snapshot_id: str, report: Report) -> None:
    review = report.review
    verb = "Approved" if review.decision == "approved" else "Returned"
    text = f"{verb} by {esc(review.reviewer)} on {local_time(review.decided_at)}."
    if review.reason:
        text += f" Reason: {esc(review.reason)}"
    st.markdown(text)
    if review.decision == "approved":
        coordinator = state.coordinator()

        def export() -> str:
            """Runs at the click, so a change in another window still blocks the download."""
            return coordinator.export_report(snapshot_id, report.report_id)

        st.download_button(
            "Export the approved report",
            export,
            file_name=f"insightops-report-r{report.revision}.md",
            mime="text/markdown",
            type="primary",
            key="export",
            on_click="ignore",
        )
    note = st.text_area(
        "Analyst note for the next draft",
        report.note,
        key=f"note_{report.report_id}",
        max_chars=1000,
        disabled=state.busy(),
    )
    st.button(
        "Revise into a new draft",
        key="revise",
        disabled=state.busy(),
        on_click=state.request,
        args=(_revise, snapshot_id, report.report_id, note),
    )


def _revise(snapshot_id: str, report_id: str, note: str) -> None:
    report = state.coordinator().revise_report(snapshot_id, report_id, note)
    st.session_state.message = f"Draft {report.revision} is ready. The earlier decision is kept."


def _history(snapshot_id: str) -> None:
    earlier = state.coordinator().list_reports(snapshot_id)[1:]
    if not earlier:
        return
    with st.expander(f"Earlier revisions ({len(earlier)})"):
        for report in earlier:
            text = f"**Revision {report.revision}**, {report.status.value}, {report.state}"
            if report.review:
                text += f" by {esc(report.review.reviewer)}"
                if report.review.reason:
                    text += f": {esc(report.review.reason)}"
            st.markdown(text)
