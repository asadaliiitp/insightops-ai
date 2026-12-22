"""Page frame: navigation, workspace header and messages."""

from __future__ import annotations

import streamlit as st

from ..contracts import SnapshotView, TrustStatus
from ..text import esc, local_time
from . import (
    ask_view,
    mapping_view,
    overview,
    profile_view,
    reports_view,
    runs_view,
    sources,
    state,
    theme,
)

PAGES = {
    state.SOURCES: sources.render,
    state.PROFILE: profile_view.render,
    state.MAPPING: mapping_view.render,
    state.OVERVIEW: overview.render,
    state.ASK: ask_view.render,
    state.REPORTS: reports_view.render,
    state.RUNS: runs_view.render,
}
ICONS = {
    state.SOURCES: "folder_open",
    state.PROFILE: "table_chart",
    state.MAPPING: "rule",
    state.OVERVIEW: "monitoring",
    state.ASK: "chat",
    state.REPORTS: "description",
    state.RUNS: "history",
}
BADGE = {
    TrustStatus.HELD: "red",
    TrustStatus.PROFILE_ONLY: "blue",
    TrustStatus.RECONCILED: "green",
    TrustStatus.EXPLORATORY: "orange",
}


def main() -> None:
    st.set_page_config(page_title="InsightOps AI", layout="wide")
    theme.apply()
    state.restore_from_address()
    if target := st.session_state.pop("go_to", None):
        st.session_state.page = target
    with st.sidebar:
        st.title("InsightOps AI")
        page = st.radio(
            "Screen",
            list(PAGES),
            key="page",
            format_func=lambda name: f":material/{ICONS[name]}: {name}",
            label_visibility="collapsed",
            disabled=state.busy(),
            on_change=state.clear_messages,
        )
        st.caption("Runs on this computer only.")
    state.refresh()
    _header(state.active_view())
    state.messages()
    # A clearable placeholder makes the browser redraw the page and lose its scroll position,
    # so use one only while an action is about to replace the screen.
    body = st.empty() if state.busy() else None
    with body.container() if body else st.container(), state.coordinator().one_view():
        PAGES[page]()
    if body:
        state.run_pending(body)


def _header(view: SnapshotView | None) -> None:
    if view is None:
        st.title("What does this file contain?")
        st.markdown("Open a spreadsheet to see its contents and quality before using it.")
        return
    s = view.snapshot
    st.title(esc(s.dataset_name))
    parts = [f"File: {esc(s.original_filename)}"]
    if s.sheet_name:
        parts.append(f"Sheet: {esc(s.sheet_name)}")
    revision = f"Revision {s.revision}"
    if s.predecessor_snapshot_id:
        revision += f" (follows revision {s.revision - 1})"
    parts += [revision, f"Imported {local_time(s.imported_at)}"]
    if mapping := view.evaluation.mapping:
        parts.append(f"Mapping {mapping.revision} confirmed {local_time(mapping.confirmed_at)}")
    if refreshed := st.session_state.get("refreshed_at"):
        parts.append(f"Last refreshed {local_time(refreshed)}")
    st.caption(" · ".join(parts))
    trust = view.evaluation.assessment
    with st.container(key=f"trust_{trust.status.name.lower()}"):
        st.markdown(f":{BADGE[trust.status]}-badge[{trust.status.value}] {esc(trust.reason)}")
