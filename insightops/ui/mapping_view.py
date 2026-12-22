"""Mapping: review suggestions, answer what the file cannot tell us, and confirm."""

from __future__ import annotations

from enum import StrEnum

import pandas as pd
import streamlit as st

from ..contracts import (
    AmountBasis,
    AmountScale,
    ColumnProfile,
    Grain,
    IdScope,
    MappingPreview,
    MappingSpec,
    MappingStart,
    Role,
    SignRule,
    SnapshotView,
    Suggestion,
    SuggestionSet,
)
from ..mapping import ROLE_NAMES, compatible_roles, tidy_spec
from ..metrics import REPEATED_TOTALS
from ..text import esc
from ..typed import CURRENCIES
from ..values import DATE_READERS
from . import state

UNDECIDED = "Not decided"
_GRAINS = {
    Grain.ITEM: "One line of an order",
    Grain.ORDER: "One whole order",
    Grain.TRANSACTION: "One sale or return transaction",
    Grain.OTHER: "Something else",
}
_SCOPES = {
    IdScope.FILE: "Across the whole file",
    IdScope.STORE: "Within each store",
    IdScope.STORE_DAY: "Within each store and date",
}
_BASES = {
    AmountBasis.ROW: "Only its own row",
    AmountBasis.ORDER_TOTAL: "The whole order",
}
_SCALES = {
    AmountScale.MAJOR: "The main unit, such as rupees",
    AmountScale.MINOR: "The smallest unit, such as paise",
}
_SIGNS = {
    SignRule.KIND: "Amounts are positive, and a column says SALE or RETURN",
    SignRule.SIGNED: "Returns are already negative, or there are none",
}
_CONFIDENCE = {"high": "green", "medium": "blue", "low": "gray"}
_DATE_ORDERS = {name: name.capitalize() for name in DATE_READERS}


def render() -> None:
    view = state.active_view()
    if view is None:
        state.no_file()
        return
    form = _form(view)
    if form is None:
        return
    start: MappingStart = form["start"]
    st.subheader("What does each column mean?")
    _origin(start)
    _suggestion_buttons(view, start.suggestions)
    prefix = f"map_{form['generation']}"
    roles = _roles(view, form["base"], start.suggestions, prefix)
    st.subheader("What the file cannot tell us")
    spec = _questions(view, form["base"], roles, prefix)
    st.subheader("What this mapping allows")
    spec, preview = _consequences(view, form["base"], spec, prefix)
    form["draft"] = spec
    st.button(
        "Confirm mapping",
        type="primary",
        disabled=state.busy() or preview is None or bool(preview.errors),
        on_click=state.request,
        args=(_confirm, view.snapshot.snapshot_id, spec, start.active_revision),
        key="confirm_mapping",
    )


# --- Form state --------------------------------------------------------------------


def _form(view: SnapshotView) -> dict | None:
    """Keep unconfirmed choices while the analyst visits other screens."""
    form = st.session_state.get("mapping_form")
    if form is None or form["snapshot"] != view.snapshot.snapshot_id:
        start = state.guarded(state.coordinator().start_mapping, view.snapshot.snapshot_id)
        if start is None:
            state.messages()
            return None
        return _new_form(view.snapshot.snapshot_id, start, start.spec)
    first = view.profile.columns[0].column_id
    if f"map_{form['generation']}_{first}" not in st.session_state:
        return _new_form(form["snapshot"], form["start"], form["draft"])
    return form


def _new_form(snapshot_id: str, start: MappingStart, spec: MappingSpec) -> dict:
    generation = st.session_state.get("mapping_generation", 0) + 1
    st.session_state.mapping_generation = generation
    st.session_state.mapping_form = {
        "snapshot": snapshot_id,
        "generation": generation,
        "start": start,
        "base": spec,
        "draft": spec,
    }
    return st.session_state.mapping_form


# --- Actions -----------------------------------------------------------------------


def _confirm(snapshot_id: str, spec: MappingSpec, revision: int) -> None:
    mapping = state.coordinator().confirm_mapping(snapshot_id, spec, expected_revision=revision)
    st.session_state.mapping_form = None
    st.session_state.message = f"Mapping {mapping.revision} is confirmed."
    st.session_state.go_to = state.OVERVIEW


def _ask_model(snapshot_id: str) -> None:
    found = state.coordinator().suggest_mapping(snapshot_id)
    _restart(snapshot_id)
    if found.mode == "model":
        st.session_state.message = (
            "The local model answered. Check every suggestion before confirming."
        )
    else:
        st.session_state.warning = "The local model was not used. Heading rules were used instead."


def _reset(snapshot_id: str) -> None:
    _restart(snapshot_id)
    st.session_state.message = "The form is back to the suggestions. Nothing was confirmed."


def _restart(snapshot_id: str) -> None:
    start = state.coordinator().start_mapping(snapshot_id)
    _new_form(snapshot_id, start, state.coordinator().suggested_spec(snapshot_id))


# --- Sections ----------------------------------------------------------------------


def _origin(start: MappingStart) -> None:
    if start.origin == "confirmed":
        st.markdown(
            f"Mapping {start.active_revision} is in use. Confirming a change replaces its results."
        )
    elif start.origin == "previous_revision":
        st.info(
            "These answers come from the previous revision of this file, which has the same "
            "columns. Check them and confirm again."
        )


def _suggestion_buttons(view: SnapshotView, suggestions: SuggestionSet) -> None:
    if suggestions.mode == "model":
        st.markdown(
            f"**Suggested by AI:** {esc(suggestions.model or '')} on this computer, in "
            f"{(suggestions.latency_ms or 0) / 1000:.1f} seconds."
        )
    else:
        reason = (
            f" The local model was not used: {esc(suggestions.fallback_reason)}"
            if suggestions.fallback_reason
            else ""
        )
        st.markdown(f"**Suggested by heading rules, not AI.**{reason}")
    actions = st.container(horizontal=True)
    snapshot_id = view.snapshot.snapshot_id
    actions.button(
        "Ask the local model",
        help="Sends headings and value statistics to the model on this computer. "
        "Cell values are not sent. This can take a minute.",
        disabled=state.busy(),
        on_click=state.request,
        args=(_ask_model, snapshot_id),
        key="ask_model",
    )
    actions.button(
        "Reset to suggestions",
        disabled=state.busy(),
        on_click=state.request,
        args=(_reset, snapshot_id),
        key="reset_mapping",
    )


def _roles(
    view: SnapshotView, base: MappingSpec, suggestions: SuggestionSet, prefix: str
) -> dict[str, Role | None]:
    st.caption("Only meanings that fit a column's values are offered.")
    suggested = {s.column_id: s for s in suggestions.fields}
    roles = {}
    with st.container(border=True, key="column_rows"):
        for i, c in enumerate(view.profile.columns):
            if i:
                st.divider()
            roles[c.column_id] = _role(
                c, base.roles.get(c.column_id), suggested[c.column_id], prefix
            )
    return roles


def _role(
    column: ColumnProfile, current: Role | None, suggestion: Suggestion, prefix: str
) -> Role | None:
    about, advice, choice = st.columns([3, 4, 3], vertical_alignment="center")
    examples = ", ".join(e[:40] for e in column.examples) or "no values"
    name = ROLE_NAMES[suggestion.role] if suggestion.role else UNDECIDED
    about.markdown(f"**{esc(column.heading)}**")
    about.caption(f"{column.candidate_type.value}, such as {esc(examples)}")
    level = suggestion.confidence.value
    advice.markdown(f"Suggestion: {name} :{_CONFIDENCE[level]}-badge[{level} confidence]")
    advice.caption(f"{esc(suggestion.reason)}.")
    # Streamlit uses None for "nothing selected", so "Not decided" needs its own value.
    options = ["", *compatible_roles(column.candidate_type)]
    chosen = choice.selectbox(
        f"Meaning of {column.heading}",
        options,
        index=options.index(current) if current in options else 0,
        format_func=lambda role: ROLE_NAMES[role] if role else UNDECIDED,
        label_visibility="collapsed",
        disabled=state.busy(),
        key=f"{prefix}_{column.column_id}",
    )
    return chosen or None


class _Pairs:
    """Two questions per row, in reading order for the keyboard as well."""

    def __init__(self) -> None:
        self._free: list = []

    def next(self):
        if not self._free:
            self._free = list(st.columns(2))
        return self._free.pop(0)


def _choose(
    pairs: _Pairs,
    label: str,
    options: dict,
    current: StrEnum | str | None,
    key: str,
    help_: str = "",
):
    keys = list(options)
    return pairs.next().selectbox(
        label,
        keys,
        index=keys.index(current) if current in keys else None,
        format_func=options.get,
        placeholder="Choose",
        help=help_ or None,
        disabled=state.busy(),
        key=key,
    )


def _questions(
    view: SnapshotView, base: MappingSpec, roles: dict[str, Role | None], prefix: str
) -> MappingSpec:
    """Ask only what the chosen meanings require."""
    spec = MappingSpec(roles=roles)
    pairs = _Pairs()
    answers: dict[str, object] = {
        "grain": _choose(
            pairs, "What does one row represent?", _GRAINS, base.grain, f"{prefix}_grain"
        )
    }
    if spec.column(Role.ORDER_ID) or spec.column(Role.TRANSACTION_ID):
        answers["id_scope"] = _choose(
            pairs,
            "Where is each order or transaction ID unique?",
            _SCOPES,
            base.id_scope,
            f"{prefix}_scope",
            "Some stores restart their numbering, so the same ID can mean different orders.",
        )
    if date_column := spec.column(Role.EVENT_DATE):
        column = next(c for c in view.profile.columns if c.column_id == date_column)
        if column.date_ambiguous:
            st.warning(
                f"Dates such as {esc(column.examples[0])} can be read as day-month or month-day. "
                "Ask the data owner if you are not sure."
            )
        answers["date_format"] = _choose(
            pairs,
            "In what order are dates written?",
            _DATE_ORDERS,
            base.date_format or column.date_format,
            f"{prefix}_date_{date_column}",
        )
    if spec.column(Role.REVENUE):
        answers["amount_basis"] = _choose(
            pairs,
            "What does each amount cover?",
            _BASES,
            base.amount_basis,
            f"{prefix}_basis",
            "An order total repeated on every line would be counted several times.",
        )
        answers["amount_scale"] = _choose(
            pairs,
            "Which unit are amounts written in?",
            _SCALES,
            base.amount_scale,
            f"{prefix}_scale",
        )
        if not spec.column(Role.CURRENCY):
            answers["currency"] = _choose(
                pairs,
                "Which currency are all amounts in?",
                {code: code for code in CURRENCIES},
                base.currency,
                f"{prefix}_currency",
            )
    if spec.column(Role.REVENUE) or spec.column(Role.QUANTITY):
        answers["sign_rule"] = _choose(
            pairs, "How are returns recorded?", _SIGNS, base.sign_rule, f"{prefix}_sign"
        )
    if spec.column(Role.QUANTITY):
        unit = pairs.next().text_input(
            "Which one unit are all quantities in?",
            base.quantity_unit or "",
            max_chars=30,
            placeholder="For example: pieces",
            disabled=state.busy(),
            key=f"{prefix}_unit",
        )
        answers["quantity_unit"] = " ".join(unit.split()) or None
    return spec.model_copy(update=answers)


def _preview(view: SnapshotView, spec: MappingSpec) -> MappingPreview | None:
    key = (view.snapshot.snapshot_id, spec.model_dump_json())
    cached = st.session_state.get("mapping_preview")
    if cached is None or cached[0] != key:
        found = state.guarded(state.coordinator().preview_mapping, view.snapshot.snapshot_id, spec)
        if found is None:
            return None
        cached = st.session_state.mapping_preview = (key, found)
    return cached[1]


def _consequences(
    view: SnapshotView, base: MappingSpec, spec: MappingSpec, prefix: str
) -> tuple[MappingSpec, MappingPreview | None]:
    asked = spec.model_copy(update={"repeats_checked": False})
    preview = _preview(view, asked)
    if preview and any(b.code == REPEATED_TOTALS for m in preview.metrics for b in m.blockers):
        st.warning(
            "Every order with several rows shows one amount on all of its rows. This usually means "
            "an order total was copied onto each line."
        )
        checked = st.checkbox(
            "I checked the source: these are separate row amounts that happen to be equal",
            base.repeats_checked,
            disabled=state.busy(),
            key=f"{prefix}_repeats",
        )
        if checked:
            asked = spec.model_copy(update={"repeats_checked": True})
            preview = _preview(view, asked)
    spec = tidy_spec(asked)
    if preview is None:
        state.messages()
        return spec, None
    st.table(
        pd.DataFrame(
            [
                {
                    "Figure": m.name,
                    "Result": ":green-badge[Available]"
                    if m.available
                    else ":gray-badge[Not available]",
                    "Why": esc(" ".join(b.message for b in m.blockers)),
                    "What would help": esc(" ".join(b.fix for b in m.blockers)),
                }
                for m in preview.metrics
            ]
        ).set_index("Figure")
    )
    for warning in preview.warnings:
        st.warning(esc(warning))
    for error in preview.errors:
        st.error(f"**Needed before confirming:** {esc(error)}")
    return spec, preview
