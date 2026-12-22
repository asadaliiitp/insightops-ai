"""Charts drawn only from an AnalysisResult. They never add up or convert anything."""

from __future__ import annotations

from datetime import UTC, date, datetime

import plotly.graph_objects as go
import streamlit as st

from ..contracts import AnalysisResult, Group
from ..typed import CURRENCIES

# Checked with a colour-blindness validator. Direction is also shown by side, sign and label.
RISE, FALL, NEUTRAL = "#2a78d6", "#e34948", "#8a949c"
INK, MUTED, GRID = "#1B2730", "#5B6770", "#E3E8EC"
LABELLED_POINTS = 8


def _plain(text: str, limit: int = 60) -> str:
    """Plotly reads a little HTML, so names from a file are escaped and shortened."""
    text = text if len(text) <= limit else text[: limit - 1] + "…"
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _scale(result: AnalysisResult) -> float:
    """Money is stored in the smallest unit. The axis uses the main unit, like the labels."""
    return float(10 ** CURRENCIES.get(result.unit, 0))


def _draw(figure: go.Figure, result: AnalysisResult, key: str, height: int):
    figure.update_layout(
        height=height,
        margin={"l": 8, "r": 24, "t": 56, "b": 56},
        title={
            "text": f"{_plain(result.scope_text, 110)}<br><b>{result.trust_label}</b>",
            "font": {"size": 13, "color": MUTED},
            "x": 0,
            "xref": "container",
        },
        showlegend=False,
        bargap=0.35,
        barcornerradius=4,
        plot_bgcolor="#FFFFFF",
        paper_bgcolor="#FFFFFF",
        font={"color": INK, "size": 13},
        hoverlabel={"bgcolor": "#FFFFFF", "font": {"color": INK}},
        dragmode=False,
    )
    figure.update_xaxes(title_font_size=13, tickfont_color=MUTED)
    figure.update_yaxes(title_font_size=13)
    st.plotly_chart(
        figure,
        width="stretch",
        theme=None,
        key=key,
        config={"displayModeBar": False, "scrollZoom": False},
    )


def contributions(result: AnalysisResult, key: str) -> None:
    """Signed change by group, around zero."""
    scale = _scale(result)
    groups = result.groups[::-1]
    values = [float(g.delta) / scale for g in groups]
    figure = go.Figure(
        go.Bar(
            x=values,
            y=[g.group_id for g in groups],
            orientation="h",
            width=0.5,
            marker_color=[
                NEUTRAL if g.members > 1 or not g.delta else RISE if g.delta > 0 else FALL
                for g in groups
            ],
            text=[g.delta_display for g in groups],
            textposition="outside",
            cliponaxis=False,
            constraintext="none",
            textangle=0,
            textfont={"color": INK, "size": 13},
            customdata=[[_plain(g.label), g.prior_display, g.current_display] for g in groups],
            hovertemplate="%{customdata[0]}<br>Change: %{text}<br>From %{customdata[1]} "
            "to %{customdata[2]}<extra></extra>",
        )
    )
    # Labels sit outside the bars, so leave them room on both sides of zero.
    reach = max((abs(v) for v in values), default=0) or 1
    figure.update_xaxes(
        range=[
            -1.5 * reach if min(values) < 0 else 0,
            1.5 * reach if max(values) > 0 else 0.15 * reach,
        ],
        title=f"Change in {result.name.lower()} ({_plain(result.unit)})",
        zeroline=True,
        zerolinecolor=MUTED,
        gridcolor=GRID,
        tickformat="~s",
        fixedrange=True,
    )
    _name_axis(figure, groups)
    _draw(figure, result, key, 150 + 44 * len(groups))


def totals(result: AnalysisResult, key: str) -> None:
    """Total by group, from zero."""
    scale = _scale(result)
    groups = result.groups[::-1]
    values = [float(g.current) / scale for g in groups]
    figure = go.Figure(
        go.Bar(
            x=values,
            y=[g.group_id for g in groups],
            orientation="h",
            width=0.5,
            marker_color=[NEUTRAL if g.members > 1 else RISE for g in groups],
            text=[g.current_display for g in groups],
            textposition="outside",
            cliponaxis=False,
            constraintext="none",
            textangle=0,
            textfont={"color": INK, "size": 13},
            customdata=[_plain(g.label) for g in groups],
            hovertemplate="%{customdata}<br>%{text}<extra></extra>",
        )
    )
    high, low = max(0, *values), min(0, *values)
    room = 0.35 * ((high - low) or 1)
    figure.update_xaxes(
        range=[low - room if low else 0, high + room],
        title=f"{result.name} ({_plain(result.unit)})",
        zeroline=True,
        zerolinecolor=MUTED,
        gridcolor=GRID,
        tickformat="~s",
        fixedrange=True,
    )
    _name_axis(figure, groups)
    _draw(figure, result, key, 150 + 44 * len(groups))


def _name_axis(figure: go.Figure, groups: tuple[Group, ...]) -> None:
    figure.update_yaxes(
        type="category",
        tickmode="array",
        tickvals=[g.group_id for g in groups],
        ticktext=[_plain(g.label, 28) for g in groups],
        automargin=True,
        fixedrange=True,
    )


def trend(result: AnalysisResult, key: str) -> None:
    """One bar per date that has rows. Dates without rows stay empty."""
    scale = _scale(result)
    points = result.points
    labelled = len(points) <= LABELLED_POINTS
    monthly = result.monthly
    day = 86_400_000
    figure = go.Figure(
        go.Bar(
            x=[p.start for p in points],
            y=[float(p.value) / scale for p in points],
            width=day * (18 if monthly else 0.6),
            marker_color=RISE,
            text=[p.display for p in points] if labelled else None,
            textposition="outside" if labelled else "none",
            cliponaxis=False,
            constraintext="none",
            textangle=0,
            textfont={"color": INK, "size": 13},
            customdata=[[p.label, p.display] for p in points],
            hovertemplate="%{customdata[0]}<br>%{customdata[1]}<extra></extra>",
        )
    )
    if labelled:
        figure.update_xaxes(tickvals=[p.start for p in points], ticktext=[p.label for p in points])
    pad = day * (20 if monthly else 1)
    figure.update_xaxes(
        type="date",
        title="Month" if monthly else "Business date",
        range=[
            _milliseconds(points[0].start) - pad,
            _milliseconds(points[-1].start) + pad,
        ],
        showgrid=False,
        fixedrange=True,
    )
    figure.update_yaxes(
        title=f"{result.name} ({_plain(result.unit)})",
        rangemode="tozero",
        zeroline=True,
        zerolinecolor=MUTED,
        gridcolor=GRID,
        tickformat="~s",
        automargin=True,
        fixedrange=True,
    )
    _draw(figure, result, key, 340)


def _milliseconds(day: date) -> int:
    return int(datetime(day.year, day.month, day.day, tzinfo=UTC).timestamp() * 1000)
