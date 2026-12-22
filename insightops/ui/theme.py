"""The few styles that Streamlit's own theme settings cannot express."""

from __future__ import annotations

import streamlit as st

_CSS = """
<style>
/* A table's own toolbar would download it without its trust label. */
[data-testid="stElementToolbar"] {display: none}

[data-testid="stMainBlockContainer"] {padding-top: 3.25rem; max-width: 1180px}
[data-testid="stSidebarHeader"] {height: 2.5rem; margin-bottom: 0}

/* Navigation: whole rows are clickable. The radio buttons stay in the page for the keyboard. */
.st-key-page [role="radiogroup"] {gap: 2px; width: 100%}
.st-key-page, .st-key-page [data-testid="stRadio"] {width: 100%}
.st-key-page label:has(input) {
  width: 100%; margin: 0; padding: .45rem .7rem; border-radius: .5rem;
}
.st-key-page label div:has(+ [data-testid="stMarkdownContainer"]) {display: none}
.st-key-page label:has(input):hover {background: #E1E9EF}
.st-key-page label:has(input:checked) {background: #163B54}
.st-key-page label:has(input:checked) * {color: #FFFFFF}
.st-key-page label:has(input:focus-visible) {outline: 2px solid #2A78D6; outline-offset: 2px}

/* The trust status is the first thing to read on every screen about a file. */
[class*="st-key-trust_"] {
  padding: .65rem .9rem; border-left: 4px solid; border-radius: .4rem;
}
.st-key-trust_held {border-color: #C62F2E; background: #FDF1F0}
.st-key-trust_exploratory {border-color: #C96A0A; background: #FFF7EC}
.st-key-trust_reconciled {border-color: #1F7A45; background: #EFF8F2}
.st-key-trust_profile_only {border-color: #2A78D6; background: #EFF5FC}

/* One compact row per column of the file. */
.st-key-column_rows {gap: .35rem}
.st-key-column_rows hr {margin: .4rem 0}
.st-key-column_rows [data-testid="stVerticalBlock"] {gap: 0}

/* A long amount wraps. Streamlit would cut it off and hide digits, so this must win. */
[data-testid="stMetricValue"], [data-testid="stMetricValue"] * {
  white-space: normal !important; overflow: visible !important;
  text-overflow: clip !important; overflow-wrap: anywhere !important;
}
[data-testid="stMetricValue"] {font-size: 1.7rem; line-height: 1.25}
</style>
"""


def apply() -> None:
    st.html(_CSS)
