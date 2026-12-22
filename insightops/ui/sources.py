"""Sources: upload a file, try an example, or reopen saved work."""

from __future__ import annotations

import streamlit as st

from .. import config
from ..contracts import FileType, Snapshot, SourceInfo
from ..demos import DEMOS
from ..text import esc, local_time
from . import state

NEW_DATASET = ""


_STEPS = (
    ("1. Open a file", "See its rows, blanks, repeats and doubtful values. Nothing is changed."),
    ("2. Confirm its columns", "The app suggests what each one means. You decide."),
    ("3. Compare, ask, report", "Every figure shows its source and how far to trust it."),
)


def render() -> None:
    if state.active_view() is None:
        for (title, text), column in zip(_STEPS, st.columns(3), strict=True):
            with column.container(border=True, height="stretch"):
                st.markdown(f"**{title}**  \n{text}")
    st.subheader("Choose a source")
    upload, demo, history = st.tabs(["Upload", "Try demo", "Local history"])
    with upload:
        _upload()
    with demo:
        _demo()
    with history:
        _history()


# --- Actions -----------------------------------------------------------------------


def _import_upload(filename: str, data: bytes, sheet: str | None, dataset_id: str) -> None:
    outcome = state.coordinator().import_source(
        filename, data, sheet=sheet, dataset_id=dataset_id or None
    )
    snapshot = outcome.view.snapshot
    state.activate(
        outcome.view,
        f"Imported {snapshot.row_count:,} row(s) as revision {snapshot.revision}."
        if outcome.created
        else "This content was already imported, so the saved snapshot was reopened.",
    )


def _import_demo(key: str) -> None:
    outcome = state.coordinator().import_demo(key)
    state.activate(outcome.view, "Example ready. All example data is synthetic.")


def _open(snapshot_id: str) -> None:
    state.activate(state.coordinator().open_snapshot(snapshot_id), "Reopened from local history.")


def _delete_example(dataset_id: str, name: str) -> None:
    state.coordinator().delete_example(dataset_id)
    view = state.active_view()
    if view and view.snapshot.dataset_id == dataset_id:
        state.close_file()
    st.session_state.message = f"Deleted {esc(name)} and everything made from it."


# --- Panels ------------------------------------------------------------------------


def _upload() -> None:
    st.markdown(
        f"**Limits:** UTF-8 comma-delimited CSV or unprotected XLSX, up to "
        f"{config.MAX_FILE_BYTES // 1_000_000} MB, {config.MAX_DATA_ROWS:,} rows and "
        f"{config.MAX_COLUMNS} columns. Headings must be in row 1. "
        "Formulas are rejected, so upload a values-only copy."
    )
    file = st.file_uploader(
        "CSV or XLSX file",
        type=["csv", "xlsx"],
        disabled=state.busy(),
        on_change=state.clear_messages,
        key="upload",
    )
    if file is None:
        st.caption("Files stay on this computer.")
        return
    info = _inspect(file)
    if info is None:
        return
    sheet = None
    if info.file_type is FileType.XLSX:
        sheet = st.selectbox(
            "Worksheet",
            info.sheets,
            index=None,
            placeholder="Choose the sheet that holds the data",
            disabled=state.busy(),
            key=f"sheet_{file.file_id}",
        )
    dataset_id = _choose_dataset()
    st.button(
        "Import and profile",
        type="primary",
        disabled=state.busy() or (info.file_type is FileType.XLSX and sheet is None),
        on_click=state.request,
        args=(_import_upload, info.filename, file.getvalue(), sheet, dataset_id),
        key="import",
    )


def _inspect(file) -> SourceInfo | None:
    """Check each uploaded file once, not on every rerun."""
    if st.session_state.get("inspected_id") != file.file_id:
        info = state.guarded(state.coordinator().inspect_source, file.name, file.getvalue())
        st.session_state.inspected_id = file.file_id
        st.session_state.inspected = info
        if info is None:
            st.rerun()  # Errors are shown at the top of the page.
    return st.session_state.inspected


def _choose_dataset() -> str:
    datasets = {d.dataset_id: d for d in state.guarded(state.coordinator().list_datasets) or ()}
    if not datasets:
        return NEW_DATASET
    return st.selectbox(
        "Save as",
        [NEW_DATASET, *datasets],
        format_func=lambda key: (
            f"Revision {datasets[key].latest_revision + 1} of {datasets[key].name}"
            if key
            else "A new dataset"
        ),
        help="Choose a revision when this file corrects one you imported before. "
        "The earlier version is kept.",
        disabled=state.busy(),
        key="save_as",
    )


def _demo() -> None:
    st.markdown("Synthetic files that work offline. Start with **Clean sales**.")
    cases = list(DEMOS.values())
    for first in range(0, len(cases), 3):
        for case, column in zip(cases[first : first + 3], st.columns(3), strict=False):
            with column.container(border=True, height="stretch", vertical_alignment="distribute"):
                st.markdown(f"**{case.title}**  \n{case.description}")
                st.button(
                    "Open",
                    type="primary" if case.key == "clean" else "secondary",
                    key=f"demo_{case.key}",
                    help=f"Open the {case.title.lower()} example",
                    disabled=state.busy(),
                    on_click=state.request,
                    args=(_import_demo, case.key),
                    width="stretch",
                )
    _delete()


def _delete() -> None:
    examples = {d.dataset_id: d for d in state.guarded(state.coordinator().list_examples) or ()}
    if not examples:
        return
    with st.expander("Delete example data"):
        chosen = st.selectbox(
            "Example",
            list(examples),
            format_func=lambda key: examples[key].name,
            disabled=state.busy(),
            key="delete_choice",
        )
        st.markdown(
            "This permanently deletes the example with its files, mappings, controls, runs, "
            "answers and reports on this computer. Reports you downloaded are separate and stay "
            "where you saved them. Your own uploads are not affected."
        )
        sure = st.checkbox(
            "Yes, delete this example permanently",
            key=f"delete_sure_{chosen}",
            disabled=state.busy(),
        )
        st.button(
            "Delete example",
            key="delete_example",
            disabled=state.busy() or not sure,
            on_click=state.request,
            args=(_delete_example, chosen, examples[chosen].name),
        )


def _history() -> None:
    snapshots = {s.snapshot_id: s for s in state.guarded(state.coordinator().list_history) or ()}
    if not snapshots:
        st.info("Nothing saved yet. Upload a file or open an example first.")
        return
    chosen = st.selectbox(
        "Saved snapshot",
        list(snapshots),
        format_func=lambda key: _label(snapshots[key]),
        disabled=state.busy(),
        key="history_choice",
    )
    st.button(
        "Open snapshot",
        type="primary",
        disabled=state.busy(),
        on_click=state.request,
        args=(_open, chosen),
        key="open_history",
    )
    st.dataframe(
        [
            {
                "Dataset": s.dataset_name,
                "File": s.original_filename,
                "Sheet": s.sheet_name or "",
                "Revision": s.revision,
                "Rows": s.row_count,
                "Columns": s.column_count,
                "Imported": local_time(s.imported_at),
            }
            for s in snapshots.values()
        ],
        hide_index=True,
        width="stretch",
    )


def _label(snapshot: Snapshot) -> str:
    sheet = f", sheet {snapshot.sheet_name}" if snapshot.sheet_name else ""
    return (
        f"{snapshot.dataset_name}{sheet}, revision {snapshot.revision} "
        f"({local_time(snapshot.imported_at)})"
    )
