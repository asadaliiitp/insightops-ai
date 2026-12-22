"""Saved runs: daily files, and every check and calculation run on this computer."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from ..contracts import RunSummary
from ..text import esc, local_time
from . import daily_view, state


def render() -> None:
    daily_view.exceptions()
    daily_view.save_form(state.active_view())
    daily_view.run_a_date()
    _history()


def _history() -> None:
    st.subheader("Saved runs")
    runs = state.coordinator().list_runs()
    if not runs:
        st.info("Nothing has been run yet. Confirm a mapping and its run appears here.")
        return
    labels = {r.run_id: _label(r) for r in runs}
    chosen = st.selectbox(
        "Run", list(labels), format_func=labels.get, key="saved_run", disabled=state.busy()
    )
    run = next(r for r in runs if r.run_id == chosen)
    st.button(
        "Open its file",
        type="primary",
        key="open_run",
        on_click=state.request,
        args=(_open, run.snapshot_id),
        disabled=state.busy(),
    )
    st.caption("Opening a file always shows its latest mapping and controls.")
    short = {r.run_id: r.run_id[:8] for r in runs}
    st.table(
        pd.DataFrame(
            [
                {
                    "Run": short[r.run_id],
                    "File": esc(f"{r.original_filename}, revision {r.snapshot_revision}"),
                    "Mapping": str(r.mapping_revision),
                    "Controls": str(r.control_revision or "None"),
                    "Result": r.status.value if r.status else "Did not finish",
                    "Follows": short.get(r.predecessor_run_id, "None"),
                    "Time": local_time(r.created_at),
                }
                for r in runs
            ]
        ).set_index("Run")
    )


def _label(run: RunSummary) -> str:
    result = run.status.value if run.status else "did not finish"
    when = local_time(run.created_at)
    return f"{run.dataset_name}, revision {run.snapshot_revision}: {result}, {when}"


def _open(snapshot_id: str) -> None:
    view = state.coordinator().open_snapshot(snapshot_id)
    state.activate(view, "The file is open with its latest results.")
    st.session_state.go_to = state.OVERVIEW
