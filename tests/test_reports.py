"""B06/F06: draft, return, revise, approve, export, and what makes an approval stale."""

import re

import pytest

from insightops.contracts import Filter, TrustStatus
from insightops.errors import ErrorCode
from insightops.text import esc_document

from .helpers import rejects
from .test_runs import confirm


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    monkeypatch.setenv("INSIGHTOPS_MODEL_PROVIDER", "none")


@pytest.fixture
def clean(clean_sales):
    return clean_sales


def compare(app, snapshot):
    app.set_scope(snapshot, *app.period_options(snapshot)[1])


def approve(app, snapshot):
    report = app.current_report(snapshot)
    return app.review_report(snapshot, report.report_id, "approved", "Asha")


def test_the_whole_review_journey(coordinator, clean):
    compare(coordinator, clean)
    first = coordinator.current_report(clean)
    assert first.state == "draft" and "−INR 20,000.00 (−20.00%)" in first.markdown
    with rejects(ErrorCode.NOT_APPROVED):
        coordinator.export_report(clean, first.report_id)
    with rejects(ErrorCode.REVIEW_INVALID):
        coordinator.review_report(clean, first.report_id, "returned", "Asha")
    coordinator.review_report(clean, first.report_id, "returned", "Asha", "Add context")
    with rejects(ErrorCode.REVIEW_INVALID):
        coordinator.review_report(clean, first.report_id, "approved", "Asha")

    second = coordinator.revise_report(clean, first.report_id, "Store A was refitted")
    assert second.revision == first.revision + 1 and second.state == "draft"
    assert "Written by the analyst, not calculated: Store A was refitted" in second.markdown
    approve(coordinator, clean)
    exported = coordinator.export_report(clean, second.report_id)
    assert "approved by Asha" in exported
    kept = {r.revision: r.state for r in coordinator.list_reports(clean)}
    assert kept[first.revision] == "returned" and kept[second.revision] == "approved"

    confirm(coordinator, quantity_unit="boxes")
    with rejects(ErrorCode.REPORT_STALE):
        coordinator.export_report(clean, second.report_id)
    assert coordinator.current_report(clean).state == "draft"


def test_warning_is_on_every_exported_figure(coordinator, clean):
    compare(coordinator, clean)
    text = coordinator.export_report(clean, approve(coordinator, clean).report_id)
    body = text.split("## Not available")[0]
    figures = [line for line in body.splitlines() if "INR " in line or " units" in line]
    assert len(figures) > 6 and all("Completeness unverified" in line for line in figures)


def test_every_figure_line_names_evidence_from_the_appendix(coordinator, clean):
    compare(coordinator, clean)
    text = coordinator.current_report(clean).markdown.replace("\\", "")
    body, appendix = text.split("## Evidence appendix")
    used = set(re.findall(r"E-[0-9a-f]{12}", body))
    assert used and all(f"| {evidence} |" in appendix for evidence in used)
    for line in body.split("## Next steps")[0].splitlines():
        if line.startswith("- Net sales") or line.startswith("- Store_ID"):
            assert re.search(r"\(E-[0-9a-f]{12}/\w+\)$", line), line


def test_drafts_are_automatic_and_not_repeated(coordinator, clean):
    coordinator.evaluate(clean)
    assert len(coordinator.list_reports(clean)) == 1  # Written with the run itself.
    assert coordinator.current_report(clean) == coordinator.current_report(clean)
    compare(coordinator, clean)
    compare(coordinator, clean)
    assert len(coordinator.list_reports(clean)) == 2


def test_new_filters_or_controls_replace_an_approval(coordinator, clean):
    compare(coordinator, clean)
    old = approve(coordinator, clean)
    scope = coordinator.get_scope(clean)
    north = (Filter(column_id="c07", values=("North",)),)
    coordinator.set_scope(clean, scope.current, scope.prior, north)
    with rejects(ErrorCode.REPORT_STALE):
        coordinator.export_report(clean, old.report_id)
    assert "Region is North" in coordinator.current_report(clean).markdown

    newer = approve(coordinator, clean)
    dataset = coordinator.open_snapshot(clean).snapshot.dataset_id
    coordinator.add_demo_controls(dataset)
    with rejects(ErrorCode.REPORT_STALE):
        coordinator.export_report(clean, newer.report_id)
    reconciled = coordinator.current_report(clean)
    assert reconciled.status is TrustStatus.RECONCILED
    assert "Completeness unverified" not in reconciled.markdown
    assert "15 Dec 2026 compared with 8 Dec 2026" in reconciled.markdown
    # Controls prove stores and dates. A split by region must not borrow that claim.
    lines = reconciled.markdown.splitlines()
    region = [line for line in lines if line.startswith("- Region North: ")]
    store = [line for line in lines if line.startswith("- Store\\_ID A: ")]
    assert region and all("Not covered by the controls" in line for line in region)
    assert store and not any("Not covered" in line for line in store)


def test_held_file_has_only_an_exception_log(coordinator):
    snapshot = confirm(coordinator, "incomplete")
    before = approve(coordinator, snapshot.snapshot_id)
    coordinator.add_demo_controls(snapshot.dataset_id)
    report = coordinator.current_report(snapshot.snapshot_id)
    log = coordinator.exception_log(snapshot.snapshot_id)
    for text in (report.markdown, log):
        assert "R08" in text and "180,000" not in text and "Net sales: " not in text
    assert "not a business report" in log
    with rejects(ErrorCode.NOT_APPROVED):
        coordinator.review_report(snapshot.snapshot_id, report.report_id, "approved", "Asha")
    for report_id in (before.report_id, report.report_id):
        with pytest.raises(Exception) as caught:
            coordinator.export_report(snapshot.snapshot_id, report_id)
        assert caught.value.code in (ErrorCode.REPORT_STALE, ErrorCode.NOT_APPROVED)


def test_profile_only_report_has_no_business_figures(coordinator):
    snapshot = coordinator.import_demo("staff").view.snapshot.snapshot_id
    report = approve(coordinator, snapshot)
    text = coordinator.export_report(snapshot, report.report_id)
    assert "PROFILE ONLY" in text and "42 rows" in text and "Whole-file figures" not in text
    with rejects(ErrorCode.REPORT_NOT_FOUND):
        coordinator.exception_log(snapshot)


def test_only_answers_from_this_run_can_be_added(coordinator, clean):
    compare(coordinator, clean)
    answer = coordinator.ask(clean, "Show sales by category")
    report = coordinator.add_finding(clean, answer.answer_id)
    assert "Question: Show sales by category" in report.markdown and "Stationery" in report.markdown
    assert coordinator.add_finding(clean, answer.answer_id) == report
    declined = coordinator.ask(clean, "Forecast sales")
    other = confirm(coordinator, "workbook").snapshot_id
    for snapshot, wrong in (
        (clean, "made-up"),
        (clean, declined.answer_id),
        (other, answer.answer_id),
    ):
        with rejects(ErrorCode.ANSWER_NOT_FOUND):
            coordinator.add_finding(snapshot, wrong)
    confirm(coordinator, quantity_unit="boxes")
    assert "Question:" not in coordinator.current_report(clean).markdown


def test_a_second_window_cannot_decide_an_old_draft(coordinator, clean):
    old = coordinator.current_report(clean)
    compare(coordinator, clean)
    for action in (
        lambda: coordinator.review_report(clean, old.report_id, "approved", "Asha"),
        lambda: coordinator.revise_report(clean, old.report_id, ""),
    ):
        with rejects(ErrorCode.REPORT_STALE):
            action()


def test_file_content_cannot_become_markup(coordinator):
    data = b'Region,Amount\n"<img src=x onerror=alert(1)>",5\n"[x](http://bad.example) | y",6\n'
    snapshot = coordinator.import_source("a|b.csv", data).view.snapshot.snapshot_id
    spec = coordinator.start_mapping(snapshot).spec
    answers = {
        **{"grain": "item", "amount_scale": "major", "amount_basis": "row"},
        **{"currency": "INR", "sign_rule": "signed"},
    }
    spec = type(spec).model_validate(spec.model_dump() | answers)
    coordinator.confirm_mapping(snapshot, spec, expected_revision=0)
    text = coordinator.current_report(snapshot).markdown
    assert "onerror" in text and "\\<img" in text and "<img" not in text.replace("\\<img", "")
    assert not re.search(r"(?<!\\)\]\(", text) and "http://" not in text


def test_escaping_keeps_text_readable():
    assert esc_document("- 1.50 & a_b\n# x") == "\\- 1.50 \\& a\\_b \\# x"
    assert esc_document("2. item") == "2\\. item"


def test_golden_correction_is_reconciled_with_no_change(coordinator):
    snapshot = confirm(coordinator, "incomplete")
    coordinator.add_demo_controls(snapshot.dataset_id)
    assert coordinator.current_report(snapshot.snapshot_id).status is TrustStatus.HELD
    fixed = confirm(coordinator, "corrected").snapshot_id
    report = coordinator.current_report(fixed)
    assert report.status is TrustStatus.RECONCILED
    assert "INR 100,000.00 for 15 Dec 2026, against INR 100,000.00" in report.markdown
    assert "Change: INR 0.00 (0.00%)" in report.markdown
