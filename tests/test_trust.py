"""B03/F03: the four statuses and every retail rule."""

import pytest

from insightops.contracts import Grain, SignRule, TrustStatus
from insightops.controls import (
    CONTROL_HEADINGS,
    STORE_HEADINGS,
    Controls,
    clean_roster,
    parse_control_file,
)
from insightops.errors import ErrorCode
from insightops.quality import assess

from .helpers import SALES_ANSWERS, SALES_ROLES, csv_table, rejects, spec_for

HEAD = "Order_Date,Store_ID,Transaction_ID,Kind,Amount_INR\n"
SALES = (
    "2026-12-08,A,1,SALE,100\n2026-12-08,B,1,SALE,50\n"
    "2026-12-15,A,1,SALE,90\n2026-12-15,A,2,RETURN,10\n"
)
STORES = "2026-12-08,A,true\n2026-12-08,B,true\n2026-12-15,A,true\n2026-12-15,B,true\n"
# Store B sold nothing on the 15th, which needs an explicit zero.
CONTROLS = "2026-12-08,A,1,10000\n2026-12-08,B,1,5000\n2026-12-15,A,2,8000\n2026-12-15,B,0,0\n"


def controls(stores=STORES, expected=CONTROLS, roster="AB"):
    def table(headings, rows):
        return parse_control_file("c.csv", (",".join(headings) + "\n" + rows).encode(), headings)

    return Controls(table(STORE_HEADINGS, stores), table(CONTROL_HEADINGS, expected), tuple(roster))


def judge(sales=SALES, supplied=None, *, required=None, roles=SALES_ROLES, **changes):
    table = csv_table(HEAD + sales)
    spec = spec_for(table, roles, **(SALES_ANSWERS | changes))
    required = supplied is not None if required is None else required
    return assess(table.frame, spec, supplied, controls_required=required)


def failed(found):
    assert found.status is TrustStatus.HELD
    assert all(m.value is None and m.display is None for m in found.metrics)
    assert all(m.blockers[0].message.startswith("Withheld") for m in found.metrics)
    return {c.rule_id for c in found.checks if c.state == "failed"}


def test_no_controls_is_exploratory_with_a_warning():
    found = judge()
    assert found.status is TrustStatus.EXPLORATORY
    assert "Completeness unverified" in found.reason
    assert found.metrics[0].display == "INR 230.00"


def test_matching_controls_and_explicit_zero_reconcile():
    found = judge(supplied=controls())
    assert found.status is TrustStatus.RECONCILED
    assert "2 store(s) on 2 date(s)" in found.reason
    assert all(c.state == "passed" for c in found.checks) and len(found.checks) == 10


def test_missing_mapping_or_controls_never_release_a_required_dataset():
    frame = csv_table(HEAD + SALES).frame
    assert assess(frame, None, None, controls_required=True).status is TrustStatus.HELD
    assert assess(frame, None, None, controls_required=False).status is TrustStatus.PROFILE_ONLY
    assert judge(required=True).status is TrustStatus.HELD
    roles = {k: v for k, v in SALES_ROLES.items() if k != "Store_ID"}
    assert "R01" in failed(judge(supplied=controls(), roles=roles))


@pytest.mark.parametrize(
    ("sales", "rules"),
    [
        (SALES.replace("2026-12-08,B,1,SALE,50\n", ""), {"R08", "R09"}),
        (SALES.replace("SALE,90", "SALE,91"), {"R09"}),
        (SALES.replace("A,2,RETURN", "A,1,RETURN"), {"K01", "R03"}),
        (SALES.replace("RETURN,10", "RETURN,0"), {"R02", "R09"}),
        (SALES.replace("SALE,50", "SALE,"), {"R02", "R09"}),
        (SALES.replace("08,B,1", "08,,1"), {"R02", "R08", "R09"}),
        (SALES + "2026-12-15,C,1,SALE,5\n", {"R05"}),
        (SALES + "2026-12-16,A,1,SALE,5\n", {"R05"}),
        (SALES.replace("SALE,50", "GIFT,50"), {"R01"}),
        (SALES.replace("RETURN,10", "RETURN,-10"), {"R01"}),
    ],
)
def test_faulty_sales_are_held(sales, rules):
    assert failed(judge(sales, controls())) == rules


@pytest.mark.parametrize(
    ("stores", "rules"),
    [
        (STORES.replace("2026-12-15,B,true\n", ""), {"R04", "R06", "R07"}),
        (STORES + "2026-12-15,B,true\n", {"R04"}),
        (STORES + "2026-12-15,C,true\n", {"R04"}),
        (STORES.replace("15,A,true", "15,A,maybe"), {"R04", "R05", "R06", "R07"}),
        (STORES.replace("08,B,true", "08,B,false"), {"R05", "R06", "R07"}),
        (STORES.replace("true", "false"), {"R05", "R06", "R07"}),
    ],
)
def test_faulty_calendar_is_held(stores, rules):
    assert failed(judge(supplied=controls(stores=stores))) == rules


@pytest.mark.parametrize(
    ("expected", "rules"),
    [
        (CONTROLS.replace("2026-12-15,B,0,0\n", ""), {"R07"}),
        (CONTROLS + "2026-12-15,B,0,0\n", {"R07"}),
        (CONTROLS.replace("B,0,0", "B,0,5"), {"R07"}),
        (CONTROLS.replace("B,0,0", "B,-1,0"), {"R07"}),
        (CONTROLS.replace("B,0,0", "B,0.5,0"), {"R07"}),
        (CONTROLS.replace("B,0,0", "B,,"), {"R07"}),
        (CONTROLS + "2026-12-15,C,1,5\n", {"R07"}),
        (CONTROLS.replace("A,2,8000", "A,3,8000"), {"R08"}),
        (CONTROLS.replace("A,2,8000", "A,2,-8000"), {"R09"}),
    ],
)
def test_faulty_controls_are_held(expected, rules):
    assert failed(judge(supplied=controls(expected=expected))) == rules


def test_negative_net_can_reconcile():
    sales = "2026-12-08,A,1,RETURN,20\n"
    found = judge(sales, controls("2026-12-08,A,true\n", "2026-12-08,A,1,-2000\n", "A"))
    assert found.status is TrustStatus.RECONCILED and found.metrics[0].display == "INR −20.00"


def test_exceptions_say_expected_found_and_where():
    found = judge(SALES.replace("SALE,90", "SALE,91"), controls())
    problem = next(c for c in found.checks if c.rule_id == "R09").exceptions[0]
    assert (problem.expected, problem.observed) == ("8000 paise", "8100 paise")
    assert problem.what == "Store A, 2026-12-15" and problem.source == "controls row 4"


def test_confirmed_unique_key_violation_holds_without_controls():
    repeated = SALES + "2026-12-15,A,2,SALE,5\n"
    assert failed(judge(repeated)) == {"K01"}
    assert judge(repeated, grain=Grain.ITEM).status is TrustStatus.EXPLORATORY


def test_mapping_without_a_business_figure_is_profile_only():
    assert judge(roles={"Order_Date": "event_date"}).status is TrustStatus.PROFILE_ONLY
    assert judge(sign_rule=None).status is TrustStatus.PROFILE_ONLY


def test_signed_file_reconciles_without_negating_twice():
    signed = SALES.replace("RETURN,10", "RETURN,-10")
    found = judge(signed, controls(), sign_rule=SignRule.SIGNED)
    assert found.status is TrustStatus.RECONCILED


def test_control_files_with_the_wrong_shape_are_rejected():
    with rejects(ErrorCode.CONTROLS_INVALID):
        parse_control_file("c.csv", b"a,b\n1,2\n", STORE_HEADINGS)
    with rejects(ErrorCode.CONTROLS_INVALID):
        clean_roster([" ", ""])
