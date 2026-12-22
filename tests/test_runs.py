"""B02, B03 and B07 groundwork: revisions, stale results, races and recovery."""

import pytest

import insightops.pipeline as pipeline
from insightops.contracts import AmountScale, Grain, MappingSpec, TrustStatus
from insightops.errors import ErrorCode

from .helpers import SALES_ANSWERS, rejects


def confirm(coordinator, key="clean", **changes):
    snapshot = coordinator.import_demo(key).view.snapshot
    start = coordinator.start_mapping(snapshot.snapshot_id)
    spec = start.spec.model_copy(update=SALES_ANSWERS | {"quantity_unit": "units"} | changes)
    coordinator.confirm_mapping(snapshot.snapshot_id, spec, expected_revision=start.active_revision)
    return snapshot


def status(coordinator, snapshot):
    return coordinator.evaluate(snapshot.snapshot_id).assessment.status


def shown(coordinator, snapshot):
    metrics = coordinator.evaluate(snapshot.snapshot_id).assessment.metrics
    return {m.metric_id: m.display for m in metrics if m.available}


def test_golden_exploratory_then_reconciled(coordinator):
    snapshot = confirm(coordinator)
    first = coordinator.evaluate(snapshot.snapshot_id)
    assert first.assessment.status is TrustStatus.EXPLORATORY
    assert shown(coordinator, snapshot)["net_sales"] == "INR 180,000.00"
    coordinator.add_demo_controls(snapshot.dataset_id)
    second = coordinator.evaluate(snapshot.snapshot_id)
    assert second.assessment.status is TrustStatus.RECONCILED
    assert second.predecessor_run_id == first.run_id


def test_golden_held_then_corrected_as_a_linked_run(coordinator):
    incomplete = confirm(coordinator, "incomplete")
    coordinator.add_demo_controls(incomplete.dataset_id)
    held = coordinator.evaluate(incomplete.snapshot_id)
    assert held.assessment.status is TrustStatus.HELD and shown(coordinator, incomplete) == {}
    stored = str(held.model_dump())
    assert "180,000" not in stored and "18000000" not in stored

    corrected = coordinator.import_demo("corrected").view
    assert corrected.evaluation.assessment.status is TrustStatus.HELD  # Controls still apply.
    start = coordinator.start_mapping(corrected.snapshot.snapshot_id)
    assert start.origin == "previous_revision" and start.active_revision == 0
    confirm(coordinator, "corrected")
    fixed = coordinator.evaluate(corrected.snapshot.snapshot_id)
    assert fixed.assessment.status is TrustStatus.RECONCILED
    assert fixed.predecessor_run_id == held.run_id
    assert coordinator.evaluate(incomplete.snapshot_id) == held


def test_equivalent_workbook_gives_the_same_figures(coordinator):
    assert shown(coordinator, confirm(coordinator, "clean")) == shown(
        coordinator, confirm(coordinator, "workbook")
    )


def test_remapping_replaces_the_result(coordinator):
    snapshot = confirm(coordinator)
    before = coordinator.evaluate(snapshot.snapshot_id)
    confirm(coordinator, amount_scale=AmountScale.MINOR)
    after = coordinator.evaluate(snapshot.snapshot_id)
    assert after.mapping.revision == 2 and after.run_id != before.run_id
    # Amounts such as 5728.62 cannot be whole paise, so the old total must be gone.
    assert set(shown(coordinator, snapshot)) == {"units"}


def test_identical_confirmation_and_run_are_reused(coordinator):
    snapshot = confirm(coordinator)
    first = coordinator.evaluate(snapshot.snapshot_id)
    confirm(coordinator)
    assert coordinator.evaluate(snapshot.snapshot_id) == first
    one = coordinator.add_demo_controls(snapshot.dataset_id)
    assert coordinator.add_demo_controls(snapshot.dataset_id) == one


def test_confirming_an_outdated_form_is_refused(coordinator):
    snapshot = confirm(coordinator)
    spec = coordinator.start_mapping(snapshot.snapshot_id).spec
    with rejects(ErrorCode.MAPPING_CHANGED):
        coordinator.confirm_mapping(snapshot.snapshot_id, spec, expected_revision=0)
    with rejects(ErrorCode.MAPPING_INVALID):
        coordinator.confirm_mapping(
            snapshot.snapshot_id, MappingSpec(roles={}), expected_revision=1
        )


def test_result_for_a_replaced_mapping_is_not_saved(coordinator, monkeypatch):
    snapshot = confirm(coordinator)
    real, calls = pipeline.assess, []

    def slow_assess(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:  # Someone remaps while the first calculation is running.
            active = coordinator._store.get_mapping(snapshot.snapshot_id)
            changed = active.spec.model_copy(update={"quantity_unit": "boxes"})
            coordinator.confirm_mapping(snapshot.snapshot_id, changed, expected_revision=1)
        return real(*args, **kwargs)

    monkeypatch.setattr(pipeline, "assess", slow_assess)
    found = coordinator.evaluate(snapshot.snapshot_id)
    assert found.mapping.revision == 2
    assert shown(coordinator, snapshot)["units"].endswith("boxes")
    with coordinator._store.transaction() as connection:
        assert connection.execute("SELECT count(*) FROM runs").fetchall() == [(1,)]


def test_technical_failure_is_recorded_apart_and_retried(coordinator, monkeypatch):
    snapshot = confirm(coordinator)

    def runs():
        with coordinator._store.transaction() as connection:
            return connection.execute("SELECT execution_state, status FROM runs").fetchall()

    def broken(*args, **kwargs):
        raise ZeroDivisionError

    with monkeypatch.context() as patch:
        patch.setattr(pipeline, "assess", broken)
        for _ in range(2):
            with rejects(ErrorCode.RUN_FAILED):
                coordinator.evaluate(snapshot.snapshot_id)
        assert runs() == [("failed", None)]
    assert status(coordinator, snapshot) is TrustStatus.EXPLORATORY
    assert runs() == [("completed", "EXPLORATORY")]


def test_lost_control_file_holds_until_restored(coordinator):
    snapshot = confirm(coordinator)
    chosen = coordinator.add_demo_controls(snapshot.dataset_id)
    assert status(coordinator, snapshot) is TrustStatus.RECONCILED
    path = coordinator._store._raw_path(chosen.controls_fingerprint)
    data = path.read_bytes()
    path.chmod(0o600)
    path.unlink()
    assert status(coordinator, snapshot) is TrustStatus.HELD
    path.write_bytes(data)
    assert status(coordinator, snapshot) is TrustStatus.RECONCILED


def test_preview_shows_consequences_without_figures(coordinator):
    snapshot = coordinator.import_demo("clean").view.snapshot
    spec = coordinator.start_mapping(snapshot.snapshot_id).spec
    preview = coordinator.preview_mapping(snapshot.snapshot_id, spec)
    assert "one row" in preview.errors[0]
    ready = spec.model_copy(update=SALES_ANSWERS)
    preview = coordinator.preview_mapping(snapshot.snapshot_id, ready)
    assert preview.errors == () and preview.metrics[0].available
    assert all(m.value is None and m.display is None for m in preview.metrics)


def test_unclear_dates_need_an_answer(coordinator):
    data = b"Date,Amount\n08/12/2026,5\n09/12/2026,6\n"
    snapshot = coordinator.import_source("a.csv", data).view.snapshot
    spec = coordinator.start_mapping(snapshot.snapshot_id).spec
    assert spec.date_format is None
    warnings = coordinator.preview_mapping(snapshot.snapshot_id, spec).warnings
    assert "date order is not chosen" in warnings[0]
    answered = spec.model_copy(update={"date_format": "day-month-year"})
    assert coordinator.preview_mapping(snapshot.snapshot_id, answered).warnings == ()


def test_previous_answers_are_not_offered_after_columns_change(coordinator):
    first = coordinator.import_source("a.csv", b"Amount,Store\n5,A\n").view.snapshot
    spec = coordinator.start_mapping(first.snapshot_id).spec
    spec = spec.model_copy(update={"grain": Grain.ITEM})
    coordinator.confirm_mapping(first.snapshot_id, spec, expected_revision=0)
    renamed = coordinator.import_source(
        "a.csv", b"Amount,Shop\n5,A\n", dataset_id=first.dataset_id
    ).view.snapshot
    assert coordinator.start_mapping(renamed.snapshot_id).origin == "suggested"


def test_suggestions_are_traced_without_rows(coordinator, monkeypatch):
    snapshot = coordinator.import_source("a.csv", b"Name,Amount\nMr Verma,98765\n").view.snapshot
    found = coordinator.suggest_mapping(snapshot.snapshot_id)
    assert coordinator.start_mapping(snapshot.snapshot_id).suggestions == found
    with coordinator._store.transaction() as connection:
        trace = str(connection.execute("SELECT * FROM model_traces").fetchall())
    assert "Verma" not in trace and "98765" not in trace


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    """Keep these tests offline even where a real model is installed."""
    monkeypatch.setenv("INSIGHTOPS_MODEL_PROVIDER", "none")
