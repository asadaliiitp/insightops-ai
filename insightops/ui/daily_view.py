"""Daily files: open exceptions, running one date, and saving a configuration."""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import pandas as pd
import streamlit as st

from ..configuration import DATE_MARK, MARKER_SUFFIX
from ..contracts import SnapshotView
from ..jobs import Job
from ..saved_runs import JobReport
from ..text import BUSINESS_ZONE, esc, local_time
from . import state

READY = {
    "rename": "It is renamed to its final name when complete",
    "marker": f"A marker file ending in {MARKER_SUFFIX} is added when complete",
}


def exceptions() -> None:
    """Problems first, because each one is a date without a usable result."""
    problems = state.coordinator().list_exceptions()
    if not problems:
        return
    st.subheader("Needs attention")
    jobs = {(j.config_id, j.business_date): j for j in state.coordinator().list_jobs()}
    for problem in problems:
        job = jobs[problem.config_id, problem.business_date]
        key = f"{problem.config_id[:8]}_{problem.business_date}_{problem.kind}"
        with st.container(border=True):
            st.markdown(
                f"**{esc(problem.name)}, {problem.business_date:%d %b %Y}**  \n"
                f"{esc(problem.message)}  \n{esc(problem.next_step)}"
            )
            st.caption(f"First seen {local_time(problem.opened_at)}")
            with st.container(horizontal=True):
                st.button(
                    "Run this date again",
                    key=f"again_{key}",
                    on_click=state.request,
                    args=(_run, problem.name, problem.business_date),
                    disabled=state.busy(),
                )
                if job.snapshot_id:
                    st.button(
                        "Open the file",
                        key=f"inspect_{key}",
                        on_click=state.request,
                        args=(_open, job.snapshot_id),
                        disabled=state.busy(),
                    )


def run_a_date() -> None:
    st.subheader("Daily files")
    saved = {c.config_id: c for c in state.coordinator().list_configurations()}
    if not saved:
        st.info("No configuration is saved yet. Open a file with a confirmed mapping to save one.")
        return
    yesterday = dt.datetime.now(BUSINESS_ZONE).date() - dt.timedelta(days=1)
    left, right = st.columns(2)
    chosen = left.selectbox(
        "Configuration",
        list(saved),
        format_func=lambda key: saved[key].config.name,
        key="config_choice",
        disabled=state.busy(),
    )
    day = right.date_input(
        "Business date",
        value=yesterday,
        max_value=yesterday,
        format="YYYY-MM-DD",
        key="config_date",
        disabled=state.busy(),
    )
    config = saved[chosen].config
    st.caption(
        f"Revision {saved[chosen].revision}. Reads {esc(config.file_pattern)} from "
        f"{esc(config.folder)}. " + ("Uses controls." if config.controls else "No controls.")
    )
    st.button(
        "Process this date",
        type="primary",
        key="run_date",
        on_click=state.request,
        args=(_run, config.name, day),
        disabled=state.busy() or day is None,
    )
    jobs = state.coordinator().list_jobs(chosen)
    if jobs:
        st.table(pd.DataFrame([_job_row(j) for j in jobs[:15]]).set_index("Date"))


_STATE_COLOUR = {"completed": "green", "waiting": "blue", "on_hold": "orange", "failed": "red"}


def _job_row(job: Job) -> dict[str, str]:
    return {
        "Date": f"{job.business_date:%d %b %Y}",
        "State": f":{_STATE_COLOUR.get(job.state, 'gray')}-badge["
        f"{job.state.replace('_', ' ').capitalize()}]",
        "Result": esc(job.message),
        "Automatic tries": str(job.automatic_attempts),
        "Updated": local_time(job.updated_at),
    }


def save_form(view: SnapshotView | None) -> None:
    """Offer to reuse what was confirmed for the open file on later ones."""
    if view is None or view.evaluation.mapping is None:
        return
    with st.expander("Save the open file's setup for daily use"):
        st.markdown(
            "This saves the expected columns, their confirmed meanings and the checks. "
            "A later file that differs is paused, not guessed."
        )
        disabled = state.busy()
        # Keyed by file, so one file never inherits what was typed for another.
        key = f"cfg_{view.snapshot.snapshot_id[:8]}"
        st.text_input(
            "Name",
            value=_name(view.snapshot.dataset_name),
            max_chars=80,
            key=f"{key}_name",
            disabled=disabled,
        )
        st.text_input(
            "Folder",
            placeholder=r"C:\Reports\Inbox",
            help="The full path of the folder where the files arrive.",
            key=f"{key}_folder",
            disabled=disabled,
        )
        st.text_input(
            "File name",
            value=_pattern(view.snapshot.original_filename),
            help=f"Write {DATE_MARK} where the business date goes, such as 2026-12-15.",
            key=f"{key}_pattern",
            disabled=disabled,
        )
        st.radio(
            "How do you know a file is complete?",
            list(READY),
            format_func=READY.get,
            key=f"{key}_ready",
            disabled=disabled,
        )
        controlled = view.evaluation.control_set is not None
        if controlled:
            st.text_input(
                "Stores file", value="stores_{date}.csv", key=f"{key}_stores", disabled=disabled
            )
            st.text_input(
                "Controls file",
                value="controls_{date}.csv",
                key=f"{key}_controls",
                disabled=disabled,
            )
        st.checkbox(
            "Each file has complete sales for its date and the same day a week earlier",
            help="Needed to compare the two dates automatically. Leave it off if you are not sure.",
            key=f"{key}_complete",
            disabled=disabled,
        )
        st.button(
            "Save configuration",
            type="primary",
            key=f"{key}_save",
            on_click=_request_save,
            args=(key, view.snapshot.snapshot_id, controlled),
            disabled=disabled,
        )


def _name(dataset_name: str) -> str:
    """Without its date, a repeated file suggests the name of its own configuration."""
    return re.sub(r", \d{4}-\d\d-\d\d$", "", dataset_name)


def _pattern(filename: str) -> str:
    dated = re.sub(r"\d{4}-\d\d-\d\d", DATE_MARK, filename, count=1)
    name = Path(filename)
    return dated if DATE_MARK in dated else f"{name.stem}_{DATE_MARK}{name.suffix}"


# --- Actions -----------------------------------------------------------------------


def _request_save(key: str, snapshot_id: str, controlled: bool) -> None:
    form = st.session_state
    controls = (form[f"{key}_stores"], form[f"{key}_controls"]) if controlled else None
    values = {
        "name": form[f"{key}_name"],
        "folder": form[f"{key}_folder"],
        "file_pattern": form[f"{key}_pattern"],
        "ready": form[f"{key}_ready"],
        "dates_complete": form[f"{key}_complete"],
        "control_patterns": controls,
    }
    state.request(_save, snapshot_id, values)


def _save(snapshot_id: str, values: dict[str, object]) -> None:
    saved = state.coordinator().save_configuration(snapshot_id, **values)
    st.session_state.message = (
        f"Saved “{esc(saved.config.name)}” as revision {saved.revision}. "
        "You can now process a date below, or schedule it as the README describes."
    )


def _run(name: str, day: dt.date) -> None:
    report = state.coordinator().run_saved(name, day)
    words = f"**{esc(report.name)}, {day:%d %b %Y}:** {esc(_words(report))}"
    st.session_state["message" if report.job.state == "completed" else "warning"] = words


def _words(report: JobReport) -> str:
    return " ".join(
        part for part in (report.job.message, report.note, report.job.next_step) if part
    )


def _open(snapshot_id: str) -> None:
    view = state.coordinator().open_snapshot(snapshot_id)
    state.activate(view, "The file is open. Check its mapping and results.")
    st.session_state.go_to = state.OVERVIEW if view.evaluation.mapping else state.MAPPING
