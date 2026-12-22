"""B04/F04: comparisons, contributions, trends and what stops them."""

import datetime as dt
from decimal import Decimal

import pytest

from insightops.analysis import analyse, build_dataset, default_periods, result_facts
from insightops.config import Settings
from insightops.contracts import (
    AnalysisRequest,
    Evaluation,
    Filter,
    IdScope,
    Intent,
    Mapping,
    Period,
    SignRule,
)
from insightops.errors import ErrorCode
from insightops.quality import assess

from .helpers import SALES_ANSWERS, csv_table, rejects, spec_for

DAY, WEEK_EARLIER = dt.date(2026, 12, 15), dt.date(2026, 12, 8)
ROLES = {"day": "event_date", "amount": "revenue"}
ANSWERS = SALES_ANSWERS | {"sign_rule": SignRule.SIGNED, "id_scope": IdScope.FILE}


def one(day):
    return Period(start=day, end=day)


def dataset(text, extra=None, calendar=None, **answers):
    table = csv_table(text)
    spec = spec_for(table, ROLES | (extra or {}), **ANSWERS | answers)
    evaluation = Evaluation(
        assessment=assess(table.frame, spec, None, controls_required=False),
        run_id="run",
        mapping=Mapping(
            mapping_id="m",
            snapshot_id="s",
            revision=1,
            spec=spec,
            confirmed_at=dt.datetime(2026, 1, 1, tzinfo=dt.UTC),
        ),
    )
    return build_dataset(table.frame, table.columns, evaluation, calendar, Decimal(10))


def sales(prior, current):
    return dataset(f"day,amount\n2026-12-08,{prior}\n2026-12-15,{current}\n")


def ask(
    data, intent=Intent.COMPARISON, current=DAY, prior=WEEK_EARLIER, metric="net_sales", **more
):
    periods = {"current": one(current), "prior": one(prior)} if current else {}
    return analyse(data, AnalysisRequest(intent=intent, metric=metric, **periods | more))


def column(data, heading):
    return next(c for c, h in data.headings.items() if h == heading)


@pytest.mark.parametrize(
    ("prior", "current", "percent", "declined"),
    [
        ("100", "90", "−10.00%", True),
        ("10000", "9001", "−9.99%", False),
        # Just short of the rule must not be shown as having met it.
        ("1000000", "900001", "−9.99%", False),
        ("100", "80", "−20.00%", True),
        ("100", "125", "+25.00%", False),
        ("100", "100", "0.00%", False),
        ("3", "2", "−33.33%", True),
    ],
)
def test_percentage_and_decline_rule(prior, current, percent, declined):
    change = ask(sales(prior, current)).comparison
    assert (change.percent_display, change.declined) == (percent, declined)


@pytest.mark.parametrize("prior", ["0", "-50"])
def test_no_percentage_without_a_positive_baseline(prior):
    result = ask(sales(prior, "10"))
    assert result.comparison.percent_display is None and not result.comparison.declined
    assert result.comparison.delta == (10 - int(prior)) * 100
    assert any("not above zero" in limit for limit in result.limitations)


def test_returns_and_exact_minor_units():
    text = "day,amount,kind\n2026-12-08,0.10,SALE\n2026-12-08,0.20,SALE\n2026-12-15,0.30,SALE\n"
    text += "2026-12-15,0.05,RETURN\n"
    data = dataset(text, {"kind": "event_kind"}, sign_rule=SignRule.KIND)
    change = ask(data).comparison
    assert (change.current, change.prior, change.delta) == (25, 30, -5)
    assert change.delta_display == "−INR 0.05"


def test_missing_dates_are_never_zero():
    result = ask(sales("100", "80"), current=dt.date(2026, 12, 14), prior=dt.date(2026, 12, 7))
    assert not result.available and "no rows" in result.blockers[0].message
    # Partly missing: totals are shown, but nothing that assumes the gap is zero.
    week = Period(start=dt.date(2026, 12, 9), end=DAY)
    before = Period(start=dt.date(2026, 12, 2), end=WEEK_EARLIER)
    result = analyse(
        sales("100", "50"),
        AnalysisRequest(intent=Intent.COMPARISON, metric="net_sales", current=week, prior=before),
    )
    assert result.comparison.delta == -5000
    assert result.comparison.percent_display is None and not result.comparison.declined
    assert any("12 day(s)" in limit for limit in result.limitations)


@pytest.mark.parametrize("bad", ["", "soon"])
def test_rows_without_a_usable_date_stop_a_comparison(bad):
    data = dataset(f"day,amount\n2026-12-08,5\n2026-12-15,5\n{bad},7\n")
    assert "date" in ask(data).blockers[0].message
    assert "date" in ask(data, Intent.TREND, current=None).blockers[0].message


def test_mixed_currency_blocks_every_analysis():
    data = dataset(
        "day,amount,cur\n2026-12-08,5,INR\n2026-12-15,5,USD\n", {"cur": "currency"}, currency=None
    )
    for intent in (Intent.SUMMARY, Intent.TREND, Intent.COMPARISON):
        assert "mixes currencies" in ask(data, intent).blockers[0].message


def test_blank_and_new_groups_are_kept_apart_from_zero():
    text = "day,amount,area\n2026-12-08,10,North\n2026-12-08,4,\n2026-12-15,6,(blank)\n"
    text += "2026-12-15,0,North\n"
    data = dataset(text, {"area": "region"})
    result = ask(data, Intent.BREAKDOWN, dimension=column(data, "area"))
    groups = {g.group_id: g for g in result.groups}
    assert groups["value:North"].current_display == "INR 0.00"
    assert groups["blank"].current_display == "No rows" and groups["blank"].current is None
    # A literal "(blank)" is a name, not a blank cell.
    assert groups["value:(blank)"].prior_display == "No rows"
    assert sum(g.delta for g in result.groups) == result.comparison.delta


def test_contributions_rank_limit_and_reconcile():
    changes = {"a": -5, "b": -5, "c": -40, "d": -1, "e": 30, "f": 9, "g": 8, "h": 7, "i": 0}
    text = "day,amount,area\n"
    for name, change in changes.items():
        text += f"2026-12-08,100,{name}\n2026-12-15,{100 + change},{name}\n"
    data = dataset(text, {"area": "region"})
    result = ask(data, Intent.BREAKDOWN, dimension=column(data, "area"))
    assert [g.label for g in result.groups] == [
        *("c", "a", "b", "e", "f", "g"),
        "All other groups (3)",
    ]
    assert result.groups[-1].delta == 600 and result.groups[-1].members == 3
    assert sum(g.delta for g in result.groups) == result.comparison.delta == 300


def test_top_groups_add_up():
    text = "day,amount,area\n" + "".join(f"2026-12-08,{i},g{i:02d}\n" for i in range(1, 15))
    data = dataset(text, {"area": "region"})
    result = ask(data, Intent.BREAKDOWN, current=None, dimension=column(data, "area"))
    assert result.groups[0].label == "g14" and result.groups[-1].members == 4
    assert sum(g.current for g in result.groups) == result.total == 10500


def test_orders_are_not_split_by_group():
    text = "day,amount,order,item\n2026-12-08,5,1,x\n2026-12-08,6,1,y\n2026-12-15,5,2,x\n"
    data = dataset(text, {"order": "order_id", "item": "product"}, grain="item")
    split = ask(data, Intent.BREAKDOWN, metric="order_count", dimension=column(data, "item"))
    assert "several groups" in split.blockers[0].message
    assert ask(data, metric="order_count").comparison.prior == 1


def test_trend_leaves_gaps_and_groups_long_files_by_month():
    result = ask(sales("5", "6"), Intent.TREND, current=None)
    assert [p.label for p in result.points] == ["8 Dec 2026", "15 Dec 2026"]
    assert any("6 of 8" in limit for limit in result.limitations)
    start = dt.date(2026, 1, 1)
    rows = "".join(f"{start + dt.timedelta(days=i)},1\n" for i in range(120))
    long = ask(dataset("day,amount\n" + rows), Intent.TREND, current=None)
    assert long.monthly and [p.label for p in long.points][:2] == ["Jan 2026", "Feb 2026"]
    assert sum(p.value for p in long.points) == 12000


def test_usual_periods_need_a_finished_day_and_the_week_before():
    data = sales("5", "6")
    assert default_periods(data, dt.date(2026, 12, 22)) == (one(DAY), one(WEEK_EARLIER))
    assert default_periods(data, DAY) is None  # The 15th is not over, and 1 December is absent.
    assert default_periods(dataset("day,amount\n2026-12-15,1\n"), dt.date(2026, 12, 22)) is None


@pytest.mark.parametrize(
    ("current", "prior"),
    [
        (Period(start=dt.date(2026, 12, 14), end=DAY), one(WEEK_EARLIER)),
        (one(WEEK_EARLIER), one(DAY)),
        (one(DAY), one(DAY)),
        (Period(start=DAY, end=WEEK_EARLIER), Period(start=DAY, end=WEEK_EARLIER)),
    ],
)
def test_periods_must_match_in_length_and_not_overlap(current, prior):
    with rejects(ErrorCode.SCOPE_INVALID):
        analyse(
            sales("5", "6"),
            AnalysisRequest(
                intent=Intent.COMPARISON, metric="net_sales", current=current, prior=prior
            ),
        )


def test_filters_narrow_and_must_exist():
    text = "day,amount,area\n2026-12-08,10,North\n2026-12-15,6,North\n2026-12-15,9,\n"
    data = dataset(text, {"area": "region"})
    area = column(data, "area")
    north = Filter(column_id=area, values=("North",))
    result = ask(data, filters=(north,))
    assert result.comparison.delta == -400 and "area is North" in result.scope_text
    blank = ask(
        data, Intent.SUMMARY, current=None, filters=(Filter(column_id=area, values=(None,)),)
    )
    assert blank.total == 900
    for wrong in (
        Filter(column_id=area, values=("South",)),
        Filter(column_id="c02", values=("6",)),
    ):
        with rejects(ErrorCode.SCOPE_INVALID):
            ask(data, filters=(wrong,))


def test_controls_decide_coverage_and_verified_zero():
    text = "day,amount,shop\n2026-12-08,10,A\n2026-12-08,5,B\n2026-12-15,7,A\n"
    both = frozenset({"A", "B"})
    data = dataset(text, {"shop": "store_id"}, {WEEK_EARLIER: both, DAY: both})
    groups = ask(data, Intent.BREAKDOWN, dimension=column(data, "shop")).groups
    assert {g.label: g.current_display for g in groups}["B"] == "INR 0.00"
    outside = dataset(text, {"shop": "store_id"}, {DAY: both})
    assert "do not cover" in ask(outside).blockers[0].message
    uneven = dataset(text, {"shop": "store_id"}, {WEEK_EARLIER: both, DAY: frozenset({"A"})})
    assert "Different stores" in ask(uneven).blockers[0].message


def test_facts_state_only_stored_figures():
    result = ask(sales("100", "80"))
    first, second = result_facts(result)
    assert first.text == (
        "Net sales: INR 80.00 for 15 Dec 2026, against INR 100.00 for 8 Dec 2026. "
        "Change: −INR 20.00 (−20.00%)."
    )
    assert first.evidence_id == f"{result.result_id}/total" and "10%" in second.text


def test_decline_rule_is_configurable_and_prints_plainly(monkeypatch):
    for given, shown in (("10", "10"), ("10.0", "10"), ("7.5", "7.5"), ("100", "100")):
        monkeypatch.setenv("INSIGHTOPS_DECLINE_PERCENT", given)
        assert str(Settings.from_env().decline_percent) == shown
    for wrong in ("0", "-1", "101", "ten"):
        monkeypatch.setenv("INSIGHTOPS_DECLINE_PERCENT", wrong)
        with pytest.raises(ValueError, match="above 0"):
            Settings.from_env()
