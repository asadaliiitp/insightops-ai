"""F07 groundwork: immutability, rollback, revisions and the cross-process lock."""

import subprocess
import sys
import textwrap

import duckdb
import pytest

from insightops.config import PROJECT_ROOT, Settings
from insightops.contracts import TrustStatus
from insightops.errors import ErrorCode
from insightops.pipeline import Coordinator
from insightops.storage import Store

from .helpers import rejects, workbook

FIRST, SECOND = b"id,n\n001,1\n002,\n", b"id,n\n001,1\n002,2\n"


def test_reopening_after_restart_returns_the_same_snapshot(settings):
    before = Coordinator(settings).import_source("a.csv", FIRST).view
    after = Coordinator(settings).open_snapshot(before.snapshot.snapshot_id)
    assert after == before
    assert after.preview.rows == ((2, ("001", "1")), (3, ("002", "")))
    assert after.evaluation.assessment.status is TrustStatus.PROFILE_ONLY


def test_same_content_is_not_stored_twice(coordinator):
    one = coordinator.import_source("a.csv", FIRST)
    two = coordinator.import_source("renamed.csv", FIRST)
    assert one.created and not two.created
    assert one.view == two.view
    assert len(coordinator.list_history()) == 1


def test_sheets_are_separate_snapshots(coordinator):
    def add(page):
        page.parent.create_sheet("Two").append(["b"])
        page.parent["Two"].append([2])

    data = workbook([["a"], [1]], edit=add)
    one = coordinator.import_source("a.xlsx", data, sheet="Data").view.snapshot
    two = coordinator.import_source("a.xlsx", data, sheet="Two").view.snapshot
    assert one.dataset_id != two.dataset_id
    assert one.content_fingerprint == two.content_fingerprint


def test_correction_links_to_the_original(coordinator):
    first = coordinator.import_source("a.csv", FIRST).view
    dataset = first.snapshot.dataset_id
    second = coordinator.import_source("fixed.csv", SECOND, dataset_id=dataset).view.snapshot
    assert (second.revision, second.predecessor_snapshot_id) == (2, first.snapshot.snapshot_id)
    assert coordinator.open_snapshot(first.snapshot.snapshot_id) == first
    with rejects(ErrorCode.DATASET_NOT_FOUND):
        coordinator.import_source("b.csv", b"z\n1\n", dataset_id="missing")


def test_failed_write_leaves_nothing_and_can_be_retried(coordinator, monkeypatch):
    def fail(*_):
        raise duckdb.IOException("disk full at C:\\secret")

    with monkeypatch.context() as patch:
        patch.setattr(Store, "_write_profile", staticmethod(fail))
        with rejects(ErrorCode.STORE_FAILED):
            coordinator.import_source("a.csv", FIRST)
    assert coordinator.list_history() == ()
    with coordinator._store.transaction() as connection:
        tables = {row[0] for row in connection.execute("SHOW TABLES").fetchall()}
    assert not [name for name in tables if name.startswith("rows_")]
    assert coordinator.import_source("a.csv", FIRST).created


def test_changed_original_is_detected(coordinator, settings):
    snapshot = coordinator.import_source("a.csv", FIRST).view.snapshot
    path = next(p for p in (settings.data_dir / "raw").rglob("*") if p.is_file())
    assert path.read_bytes() == FIRST
    with pytest.raises(PermissionError):
        path.write_bytes(b"changed")
    path.chmod(0o600)
    path.write_bytes(b"changed")
    with rejects(ErrorCode.SOURCE_ALTERED):
        coordinator.open_snapshot(snapshot.snapshot_id)


@pytest.mark.parametrize("bad", ["", "missing", "0" * 32, "x; DROP TABLE snapshots"])
def test_unknown_snapshot(coordinator, bad):
    with rejects(ErrorCode.SNAPSHOT_NOT_FOUND):
        coordinator.open_snapshot(bad)
    with rejects(ErrorCode.SNAPSHOT_NOT_FOUND):
        coordinator.affected_rows(bad, "blanks:c01")


def test_affected_rows_come_from_the_stored_table(coordinator):
    snapshot = coordinator.import_source("a.csv", FIRST).view.snapshot
    rows = coordinator.affected_rows(snapshot.snapshot_id, "blanks:c02")
    assert rows.total == 1 and rows.rows == ((3, ("002", "")),)


def test_changed_migration_is_refused(coordinator):
    coordinator.list_history()
    with coordinator._store.transaction() as connection:
        connection.execute("UPDATE schema_migrations SET checksum = 'other'")
    with rejects(ErrorCode.STORE_FAILED):
        coordinator.list_history()


def test_demos_keep_uploads_apart_and_link_the_correction(coordinator):
    corrected = coordinator.import_demo("corrected").view.snapshot
    assert corrected.revision == 2 and corrected.predecessor_snapshot_id
    assert not coordinator.import_demo("incomplete").created
    assert len(coordinator.list_history()) == 2
    assert coordinator.list_datasets() == ()  # Only uploads can receive revisions.


# --- Two real processes ------------------------------------------------------------


def start(code, settings):
    return subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(code), str(settings.data_dir)],
        cwd=PROJECT_ROOT,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )


def test_busy_store_reports_instead_of_corrupting(settings):
    Store(settings)
    holder = start(
        """
        import sys
        from filelock import FileLock
        with FileLock(sys.argv[1] + "/insightops.lock"):
            print("held", flush=True)
            sys.stdin.readline()
        """,
        settings,
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        impatient = Coordinator(Settings(settings.data_dir, lock_timeout=0.2))
        with rejects(ErrorCode.STORE_BUSY):
            impatient.list_history()
    finally:
        holder.communicate("done\n", timeout=20)
    assert impatient.list_history() == ()


def test_two_processes_importing_together_store_one_snapshot(settings):
    code = """
        import pathlib, sys
        from insightops.config import Settings
        from insightops.pipeline import Coordinator
        coordinator = Coordinator(Settings(pathlib.Path(sys.argv[1]), 30))
        print("ready", flush=True)
        sys.stdin.readline()
        print(coordinator.import_source("a.csv", b"id\\n1\\n2\\n").created)
        """
    racers = [start(code, settings) for _ in range(2)]
    for racer in racers:
        assert racer.stdout.readline().strip() == "ready"
    for racer in racers:
        racer.stdin.write("go\n")
        racer.stdin.flush()
    created = [racer.communicate(timeout=60)[0].strip() for racer in racers]
    assert sorted(created) == ["False", "True"]
    assert len(Coordinator(settings).list_history()) == 1


def test_deleting_an_example_removes_only_that_example(coordinator, settings):
    from insightops.demos import read_fixture

    from .test_runs import confirm

    clean = confirm(coordinator)
    coordinator.add_demo_controls(clean.dataset_id)
    coordinator.evaluate(clean.snapshot_id)
    answer = coordinator.ask(clean.snapshot_id, "Why did sales fall?")
    report = coordinator.add_finding(clean.snapshot_id, answer.answer_id)
    coordinator.review_report(clean.snapshot_id, report.report_id, "approved", "Reviewer")
    coordinator.export_report(clean.snapshot_id, report.report_id)
    mine = coordinator.import_source("mine.csv", read_fixture("sales_clean.csv")).view.snapshot
    staff = coordinator.import_demo("staff").view.snapshot

    with rejects(ErrorCode.DATASET_NOT_FOUND):
        coordinator.delete_example(mine.dataset_id)
    coordinator.delete_example(clean.dataset_id)

    assert {s.snapshot_id for s in coordinator.list_history()} == {
        mine.snapshot_id,
        staff.snapshot_id,
    }
    with rejects(ErrorCode.SNAPSHOT_NOT_FOUND):
        coordinator.open_snapshot(clean.snapshot_id)
    # The upload shares its bytes with the deleted example and must still open.
    assert coordinator.source_rows(mine.snapshot_id).shape[0] == 48
    assert coordinator.start_mapping(mine.snapshot_id).active_revision == 0
    with coordinator._store.transaction() as connection:
        left = {
            table: connection.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0]
            for table in (
                "runs", "run_checks", "run_metrics", "scopes", "results", "answers", "reports",
                "report_reviews", "report_exports", "mappings", "control_sets",
            )
        }  # fmt: skip
        tables = connection.execute(
            "SELECT count(*) FROM duckdb_tables() WHERE table_name LIKE 'rows_%'"
        ).fetchone()[0]
        files = connection.execute("SELECT count(*) FROM source_files").fetchone()[0]
    assert set(left.values()) == {0} and files == 2
    assert tables == 2
    assert confirm(coordinator).revision == 1  # The example can be opened afresh.
