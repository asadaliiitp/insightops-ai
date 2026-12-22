"""Session state, one action at a time, and the active snapshot."""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

import streamlit as st
from streamlit.delta_generator import DeltaGenerator

from ..analysis import RECONCILED
from ..config import Settings
from ..contracts import SnapshotView
from ..errors import ErrorCode, InsightOpsError
from ..pipeline import Coordinator
from ..text import esc

logger = logging.getLogger(__name__)
SOURCES, PROFILE, MAPPING, OVERVIEW = "Sources", "Profile", "Mapping", "Overview"
ASK, REPORTS, RUNS = "Ask", "Reports", "Saved runs"


@st.cache_resource
def _coordinator(settings: Settings) -> Coordinator:
    return Coordinator(settings)


def coordinator() -> Coordinator:
    return _coordinator(Settings.from_env())


def busy() -> bool:
    return st.session_state.get("pending") is not None


def request(action: Callable[..., None], *args: Any) -> None:
    """Button callback: record the work so this run can draw every control disabled first."""
    st.session_state.pending = (action, args)
    clear_messages()


def clear_messages() -> None:
    """A message belongs to the file or screen that caused it."""
    st.session_state.error = None
    st.session_state.message = None
    st.session_state.warning = None


def run_pending(body: DeltaGenerator) -> None:
    action, args = st.session_state.pending
    with st.spinner("Working on it…"):
        guarded(action, *args)
    st.session_state.pending = None
    body.empty()  # The next run may draw another screen, so leave no old controls behind.
    st.rerun()


def guarded(action: Callable[..., Any], *args: Any) -> Any:
    """Run an action and keep any failure as a message the user can act on."""
    try:
        return action(*args)
    except InsightOpsError as error:
        st.session_state.error = error
    except Exception:
        logger.exception("Unexpected failure")
        st.session_state.error = InsightOpsError(
            ErrorCode.STORE_FAILED,
            "Something unexpected went wrong. Your saved snapshots were not changed.",
            "Try again. If it repeats, the terminal running InsightOps has the details.",
        )
    return None


def active_view() -> SnapshotView | None:
    return st.session_state.get("view")


def activate(view: SnapshotView, message: str) -> None:
    st.session_state.view = view
    st.session_state.affected = {}
    st.session_state.message = message
    st.session_state.go_to = PROFILE
    # An opaque local ID, so a browser refresh reopens the same snapshot.
    st.query_params["snapshot"] = view.snapshot.snapshot_id


def close_file() -> None:
    """Forget the open file, for example because it was deleted."""
    st.session_state.view = None
    st.session_state.affected = {}
    st.query_params.pop("snapshot", None)


def go(page: str) -> None:
    clear_messages()
    st.session_state.go_to = page


def trust_badge(label: str) -> str:
    return f":{'green' if label == RECONCILED else 'orange'}-badge[{label}]"


def no_file() -> None:
    """The same way forward on every screen that needs a file."""
    st.info("No file is open. Upload one or try an example.")
    page_button("Go to Sources", SOURCES)


def page_button(label: str, page: str, *, primary: bool = True) -> None:
    st.button(
        label,
        type="primary" if primary else "secondary",
        on_click=go,
        args=(page,),
        disabled=busy(),
        key=f"to_{page.lower().replace(' ', '_')}",
    )


def refresh() -> None:
    """Fetch the trust status on every run, so another window's change is never missed."""
    view = active_view()
    if view is None or busy():
        return
    evaluation = guarded(coordinator().evaluate, view.snapshot.snapshot_id)
    if evaluation is None:
        messages()
        st.stop()  # Without a current status, nothing about this file may be shown.
    st.session_state.view = view.model_copy(update={"evaluation": evaluation})
    st.session_state.refreshed_at = datetime.now(UTC)


def messages() -> None:
    error: InsightOpsError | None = st.session_state.get("error")
    if error:
        where = [f"File: {esc(error.file)}"] if error.file else []
        where += [f"Sheet: {esc(error.sheet)}"] if error.sheet else []
        if error.rows:
            where.append("Row: " + ", ".join(f"{row:,}" for row in error.rows))
        st.error(
            f"**{esc(error.message)}**\n\n{esc(error.recovery)}\n\n"
            + " · ".join([*where, f"Code: {esc(error.code)}"])
        )
    elif message := st.session_state.get("message"):
        st.success(message)
    elif warning := st.session_state.get("warning"):
        st.warning(warning)


def restore_from_address() -> None:
    snapshot_id = st.query_params.get("snapshot")
    if snapshot_id and active_view() is None and not busy():
        view = guarded(coordinator().open_snapshot, snapshot_id)
        if view is None:
            del st.query_params["snapshot"]
        else:
            st.session_state.view = view
            st.session_state.affected = {}
            st.session_state.setdefault("go_to", PROFILE)
