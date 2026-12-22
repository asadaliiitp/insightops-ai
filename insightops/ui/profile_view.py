"""Profile: what the file contains and what needs attention."""

from __future__ import annotations

import pandas as pd
import streamlit as st

from ..contracts import CandidateType, ColumnProfile, Profile, RowSet, SnapshotView
from ..text import esc
from . import state


def render() -> None:
    view = state.active_view()
    if view is None:
        state.no_file()
        return
    profile = view.profile
    _summary(profile)
    with st.container(border=True):
        words, action = st.columns([3, 1], vertical_alignment="center")
        words.markdown(
            "**Next step:** confirm what the columns mean. If a finding is a real error, correct "
            "the source file first and upload it from Sources as a new revision. This version is "
            "kept."
        )
        with action:
            state.page_button("Continue to Mapping", state.MAPPING)
    st.subheader("Needs attention")
    _findings(view)
    st.subheader(f"First {len(view.preview.rows)} rows")
    _rows(view.preview)
    st.subheader("Columns")
    _columns(profile)


def _summary(profile: Profile) -> None:
    dates = [c for c in profile.columns if c.candidate_type is CandidateType.DATE]
    known = [c for c in dates if c.date_format]
    rows, columns, repeats, attention = st.columns(4)
    rows.metric("Rows", f"{profile.row_count:,}")
    columns.metric("Columns", profile.column_count)
    repeats.metric("Exact repeat rows", f"{profile.duplicate_row_count:,}")
    attention.metric("Warnings", sum(f.severity == "warning" for f in profile.findings))
    for c in known:
        st.caption(
            f"Date coverage: {_range(c)}. Values on {c.observed_dates:,} of "
            f"{c.calendar_days:,} calendar day(s). A date without rows is not proof of no activity."
        )


def _level(severity: str) -> str:
    word = severity.capitalize()
    return f":orange-badge[{word}]" if severity == "warning" else f":gray-badge[{word}]"


def _findings(view: SnapshotView) -> None:
    findings = {f.finding_id: f for f in view.profile.findings}
    if not findings:
        st.success("No blanks, repeats or values that do not fit their column were found.")
        return
    # A plain table wraps long text, so the advice is never cut off. It renders Markdown.
    st.table(
        pd.DataFrame(
            [
                {
                    "Level": _level(f.severity),
                    "Finding": esc(f.message),
                    "What to do": esc(f.next_step),
                    "Rows": f"{f.affected_rows:,}",
                }
                for f in findings.values()
            ]
        ).set_index("Level")
    )
    inspectable = [key for key, f in findings.items() if f.affected_rows]
    chosen = st.selectbox(
        "Show the rows behind a finding",
        inspectable,
        index=None,
        format_func=lambda key: findings[key].message,
        placeholder="Choose a finding",
        disabled=state.busy(),
        key=f"finding_{view.snapshot.snapshot_id}",
    )
    if chosen is None:
        return
    cache = st.session_state.affected
    if chosen not in cache:
        result = state.guarded(state.coordinator().affected_rows, view.snapshot.snapshot_id, chosen)
        if result is None:
            st.rerun()
        cache[chosen] = result
    rows = cache[chosen]
    if rows.total > len(rows.rows):
        st.caption(f"Showing the first {len(rows.rows):,} of {rows.total:,} rows.")
    _rows(rows)


def _rows(rows: RowSet) -> None:
    label = "Source row"
    while label in rows.headings:
        label += " no."
    st.dataframe(
        pd.DataFrame(
            [values for _, values in rows.rows],
            columns=list(rows.headings),
            index=pd.Index([number for number, _ in rows.rows], name=label),
        ),
        width="stretch",
    )


def _range(column: ColumnProfile) -> str:
    if column.date_ambiguous:
        return "Unclear date order"
    if column.minimum is None:
        return ""
    return f"{column.minimum} to {column.maximum}"


def _columns(profile: Profile) -> None:
    st.caption("Types are guesses from the values. They do not decide what a column means.")
    st.dataframe(
        [
            {
                "Column": c.heading,
                "Likely type": c.candidate_type.value,
                "Blank": c.blank_count,
                "Blank %": c.blank_rate * 100,
                "Distinct": c.distinct_count,
                "Zeros": c.zero_count,
                "Do not fit": c.parse_issue_count,
                "Range": _range(c),
                "Examples": ", ".join(c.examples),
            }
            for c in profile.columns
        ],
        hide_index=True,
        width="stretch",
        placeholder="",
        column_config={
            "Blank %": st.column_config.NumberColumn(format="%.1f%%"),
            "Zeros": st.column_config.NumberColumn(help="Real zeros, counted apart from blanks."),
        },
    )
