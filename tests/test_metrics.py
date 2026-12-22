"""B02 and B04 groundwork: exact totals, and every reason a metric is blocked."""

import pytest

from insightops.contracts import AmountBasis, AmountScale, Grain, IdScope, SignRule
from insightops.metrics import REPEATED_TOTALS, compute_metrics
from insightops.typed import read_events

from .helpers import csv_table, spec_for

AMOUNT = {
    "amount_basis": AmountBasis.ROW,
    "amount_scale": AmountScale.MAJOR,
    "currency": "INR",
    "sign_rule": SignRule.SIGNED,
}


def metrics(text, roles, **answers):
    table = csv_table(text)
    spec = spec_for(table, roles, grain=Grain.ITEM, **answers)
    return {m.metric_id: m for m in compute_metrics(spec, read_events(table.frame, spec))}


def reasons(metric):
    assert metric.value is None and metric.display is None
    return " ".join(b.message for b in metric.blockers)


def sales(text, roles=None, **changes):
    return metrics(text, {"amount": "revenue"} | (roles or {}), **(AMOUNT | changes))["net_sales"]


def test_money_is_exact_in_minor_units():
    found = sales("amount\n0.10\n0.20\n-0.05\n")
    assert (found.value, found.display) == ("25", "INR 0.25")
    assert sales("amount\n150\n", amount_scale=AmountScale.MINOR).display == "INR 1.50"
    assert sales("amount\n150\n", currency="JPY").display == "JPY 150"
    big = "9" * 17
    assert sales(f"amount\n{big}.99\n0.01\n").value == str(10**17 * 100)


def test_returns_are_subtracted_exactly_once():
    text = "amount,kind\n100,SALE\n30,return\n"
    kind = {"kind": "event_kind"}
    assert sales(text, kind, sign_rule=SignRule.KIND).value == "7000"
    assert "signs disagree" in reasons(sales(text, kind))
    signed = "amount,kind\n100,SALE\n-30,RETURN\n"
    assert sales(signed, kind).value == "7000"
    assert "already negative" in reasons(sales(signed, kind, sign_rule=SignRule.KIND))


@pytest.mark.parametrize(
    ("text", "roles", "changes", "reason"),
    [
        ("amount\n1\n", {}, {"currency": None}, "currency is not confirmed"),
        ("amount\n1\n", {}, {"amount_scale": None}, "scale is not confirmed"),
        ("amount\n1\n", {}, {"amount_basis": None}, "covers is not confirmed"),
        ("amount\n1\n", {}, {"sign_rule": None}, "returns are recorded is not confirmed"),
        ("amount\n1\n", {}, {"sign_rule": SignRule.KIND}, "needs a sale or return column"),
        ("amount\n1\n2\n3\n4\nx\n", {}, {}, "not numbers (1 row(s): 6)"),
        ("amount\n1.005\n", {}, {}, "finer than the smallest"),
        ("amount,cur\n1,INR\n1,USD\n", {"cur": "currency"}, {}, "mixes currencies: INR, USD"),
        ("amount,cur\n1,INR\n1,\n", {"cur": "currency"}, {}, "have no currency"),
        ("amount,cur\n1,XYZ\n", {"cur": "currency"}, {}, "XYZ is not supported"),
        ("amount,k\n1,SALE\n1,gift\n", {"k": "event_kind"}, {"sign_rule": SignRule.KIND}, "other"),
    ],
)
def test_doubtful_amounts_block_the_total(text, roles, changes, reason):
    assert reason in reasons(sales(text, roles, **changes))


def test_blank_amounts_are_disclosed_not_treated_as_zero():
    found = sales("amount,x\n5,a\n,b\n0,c\n")
    assert found.value == "500"
    assert "1 row(s): 3" in found.notes[0]


ORDERS = {"order": "order_id"}


def test_repeated_order_total_blocks_until_clarified():
    text = "order,amount\n1,500\n1,500\n2,80\n2,80\n2,80\n3,40\n"
    unclear = sales(text, ORDERS, id_scope=IdScope.FILE)
    assert unclear.blockers[0].code == REPEATED_TOTALS and unclear.value is None
    totals = sales(text, ORDERS, id_scope=IdScope.FILE, amount_basis=AmountBasis.ORDER_TOTAL)
    assert "more than once" in reasons(totals)
    checked = sales(text, ORDERS, id_scope=IdScope.FILE, repeats_checked=True)
    assert checked.value == "128000" and "confirmed" in checked.notes[0]


def test_legitimate_repeated_order_ids_count_distinctly():
    text = "order,amount\n1,500\n1,20\n2,80\n,9\n"
    found = metrics(text, ORDERS | {"amount": "revenue"}, id_scope=IdScope.FILE, **AMOUNT)
    assert found["net_sales"].value == "60900"
    assert found["order_count"].value == "2"
    assert "1 row(s): 5" in found["order_count"].notes[0]


def test_one_order_total_per_row_can_be_added():
    text = "order,amount\n1,500\n2,80\n"
    found = sales(text, ORDERS, id_scope=IdScope.FILE, amount_basis=AmountBasis.ORDER_TOTAL)
    assert found.value == "58000"


def test_order_ids_count_within_their_scope():
    text = "order,store,day\n1,A,2026-12-01\n1,B,2026-12-01\n1,A,2026-12-02\n1,A,2026-12-02\n"
    roles = ORDERS | {"store": "store_id", "day": "event_date"}

    def count(scope, **answers):
        return metrics(text, roles, id_scope=scope, **answers)["order_count"]

    assert count(IdScope.FILE).value == "1"
    assert count(IdScope.STORE).value == "2"
    assert count(IdScope.STORE_DAY, date_format="year-month-day").value == "3"
    assert "not mapped" in reasons(count(IdScope.STORE_DAY))
    assert "not confirmed" in reasons(count(None))


def test_row_count_never_stands_in_for_orders():
    assert "order ID" in reasons(metrics("amount\n1\n2\n", {"amount": "revenue"})["order_count"])


def test_quantity_needs_one_confirmed_unit():
    roles, signed = {"n": "quantity"}, {"sign_rule": SignRule.SIGNED}
    assert "unit is not confirmed" in reasons(metrics("n\n1\n2.5\n", roles, **signed)["units"])
    found = metrics("n\n1\n2.5\n", roles, quantity_unit="kg", **signed)["units"]
    assert (found.value, found.display) == ("3.5", "3.5 kg")
