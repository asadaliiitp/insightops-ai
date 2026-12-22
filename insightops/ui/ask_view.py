"""Ask: questions about the open file, answered from stored results."""

from __future__ import annotations

import streamlit as st

from ..contracts import Answer, Intent, SnapshotView, TrustStatus
from ..text import esc, local_time
from . import state

_INTENTS = {
    Intent.SUMMARY: "Total",
    Intent.COMPARISON: "Compare the confirmed periods",
    Intent.BREAKDOWN: "Split by group",
    Intent.TREND: "Trend over time",
    Intent.PROFILE: "Rows, columns and quality",
}


def render() -> None:
    view = state.active_view()
    if view is None:
        state.no_file()
        return
    evaluation = view.evaluation
    st.subheader("Ask about this file")
    if evaluation.mapping is None or evaluation.run_id is None:
        st.info("**Next step:** confirm what the columns mean. Then you can ask questions here.")
        state.page_button("Go to Mapping", state.MAPPING)
        return
    if evaluation.assessment.status is TrustStatus.HELD:
        st.error("This file is on hold, so questions are off. Overview lists what must be fixed.")
        state.page_button("Go to Overview", state.OVERVIEW)
        return
    snapshot_id = view.snapshot.snapshot_id
    state.coordinator().warm_model()
    released = evaluation.assessment.status is not TrustStatus.PROFILE_ONLY
    if released:
        st.markdown(f"**Scope:** {esc(state.coordinator().scope_text(snapshot_id))}")
    st.chat_input(
        "For example: Why did sales fall?",
        key="question",
        max_chars=300,
        disabled=state.busy(),
        on_submit=_submit,
        args=(snapshot_id,),
    )
    st.caption(
        "A model on this computer reads the question. The app calculates every figure and writes "
        "every sentence."
    )
    answers = state.coordinator().conversation(snapshot_id)
    if not answers:
        st.markdown("**Try one of these**")
        _starters(snapshot_id, released)
    added = _in_report(view)
    for i, answer in enumerate(reversed(answers)):
        _answer(view, answer, latest=i == 0, added=answer.answer_id in added)
    _manual(view, released)


def _submit(snapshot_id: str) -> None:
    if text := (st.session_state.question or "").strip():
        state.request(_ask, snapshot_id, text)


def _ask(snapshot_id: str, question: str) -> None:
    state.coordinator().ask(snapshot_id, question)


def _starters(snapshot_id: str, released: bool) -> None:
    questions = ["How many rows are there?"]
    if released:
        questions = ["What are the totals by group?", "Show the trend", *questions]
        scope = state.coordinator().get_scope(snapshot_id)
        if scope and scope.current:
            questions = ["Why did the figure change?", *questions[1:]]
    _choices(snapshot_id, tuple(questions), "starter")


def _choices(snapshot_id: str, questions: tuple[str, ...], key: str) -> None:
    row = st.container(horizontal=True)
    for i, question in enumerate(questions):
        row.button(
            esc(question),
            key=f"{key}_{i}",
            on_click=state.request,
            args=(_ask, snapshot_id, question),
            disabled=state.busy(),
        )


def _in_report(view: SnapshotView) -> tuple[str, ...]:
    reports = state.coordinator().list_reports(view.snapshot.snapshot_id)
    return reports[0].answer_ids if reports else ()


def _source(answer: Answer) -> str:
    seconds = f"{(answer.latency_ms or 0) / 1000:.1f} seconds"
    if answer.mode == "model":
        return f"Question read by {esc(answer.model)} on this computer, in {seconds}."
    if answer.mode == "manual":
        return "Chosen with the selectors, not AI."
    if answer.fallback_reason:
        return (
            f"Read by built-in rules, not AI. The local model was not used: "
            f"{esc(answer.fallback_reason)}"
        )
    return "Decided by built-in rules, not AI."


def _answer(view: SnapshotView, answer: Answer, *, latest: bool, added: bool) -> None:
    snapshot_id = view.snapshot.snapshot_id
    with st.container(border=True):
        st.markdown(f"##### {esc(answer.question)}")
        if answer.message:
            st.markdown(esc(answer.message))
        if answer.facts:
            st.markdown("\n".join(f"- {esc(f.text)}" for f in answer.facts))
        if answer.trust_label:
            st.markdown(state.trust_badge(answer.trust_label))
        if latest and answer.choices:
            _choices(snapshot_id, answer.choices, "choice")
        st.caption(_source(answer))
        if answer.outcome == "answered":
            with st.expander("How this was worked out"):
                lines = [
                    f"Scope: {esc(answer.scope_text)}",
                    f"Formula: {esc(answer.formula)}",
                    f"Source: revision {view.snapshot.revision}, mapping "
                    f"{view.evaluation.mapping.revision}, answered {local_time(answer.created_at)}",
                    f"Evidence: {esc(', '.join(answer.result_ids) or 'stored profile')}",
                    f"Steps: {esc(', '.join(answer.tools))}",
                    *(f"Limitation: {esc(limit)}" for limit in answer.limitations),
                ]
                st.markdown("\n".join(f"- {line}" for line in lines))
        if answer.outcome == "answered" and answer.requests:
            st.button(
                "Added to the report" if added else "Add to the report",
                key=f"add_{answer.answer_id}",
                disabled=added or state.busy(),
                on_click=state.request,
                args=(_add, snapshot_id, answer.answer_id),
            )


def _add(snapshot_id: str, answer_id: str) -> None:
    report = state.coordinator().add_finding(snapshot_id, answer_id)
    st.session_state.message = f"Added to draft {report.revision}. Open Reports to review it."


def _manual(view: SnapshotView, released: bool) -> None:
    snapshot_id = view.snapshot.snapshot_id
    with st.expander("Choose the analysis yourself"):
        intents = list(_INTENTS) if released else [Intent.PROFILE]
        intent = st.selectbox(
            "Analysis",
            intents,
            format_func=_INTENTS.get,
            key="manual_intent",
            disabled=state.busy(),
        )
        metric = dimension = None
        if intent is not Intent.PROFILE:
            names = {m.metric_id: m.name for m in view.evaluation.assessment.metrics if m.available}
            metric = st.selectbox(
                "Figure",
                list(names),
                format_func=names.get,
                key="manual_metric",
                disabled=state.busy(),
            )
        if intent is Intent.BREAKDOWN:
            groups = {d.column_id: d.heading for d in state.coordinator().dimensions(snapshot_id)}
            dimension = st.selectbox(
                "Group",
                list(groups),
                format_func=groups.get,
                key="manual_group",
                disabled=state.busy(),
            )
        st.button(
            "Run analysis",
            key="manual_run",
            on_click=state.request,
            args=(_run, snapshot_id, intent, metric, dimension),
            disabled=state.busy(),
        )


def _run(snapshot_id: str, intent: Intent, metric: str | None, dimension: str | None) -> None:
    state.coordinator().ask_directly(snapshot_id, intent, metric, dimension)
