"""B07: saved configurations, drift, one exception, one retry, races and recovery."""

import datetime as dt
import json
import shutil
import subprocess
import sys
from decimal import Decimal

import duckdb
import pytest

import insightops.pipeline as pipeline
from insightops import cli
from insightops.config import FIXTURE_DIR, PROJECT_ROOT, Settings
from insightops.configuration import current_rules, drift, load_configuration
from insightops.contracts import TrustStatus
from insightops.errors import ErrorCode, InsightOpsError
from insightops.pipeline import Coordinator
from insightops.profile import profile_table
from insightops.storage import Store
from insightops.text import BUSINESS_ZONE

from .helpers import csv_table, rejects

DAY = dt.date(2026, 12, 15)
MISSING_DAY = dt.date(2026, 12, 16)
DRIFT_DAY = dt.date(2026, 12, 17)


class Clock:
    def __init__(self, moment="2026-12-20 12:00"):
        self.set(moment)

    def set(self, moment):
        self.now = dt.datetime.fromisoformat(moment).replace(tzinfo=BUSINESS_ZONE)

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def daily(settings, clock, monkeypatch):
    monkeypatch.setenv("INSIGHTOPS_MODEL_PROVIDER", "none")
    return Coordinator(settings, clock=clock)


@pytest.fixture
def inbox(tmp_path):
    return shutil.copytree(FIXTURE_DIR / "inbox", tmp_path / "inbox")


@pytest.fixture
def config(tmp_path, inbox):
    """The demo configuration pointed at a private inbox. Call it with changes to vary it."""

    def write(**changes):
        content = json.loads((PROJECT_ROOT / "configs/demo.json").read_text(encoding="utf-8"))
        path = tmp_path / "config.json"
        path.write_text(json.dumps(content | {"folder": "inbox"} | changes), encoding="utf-8")
        return path

    return write


def edit(path, old, new):
    text = path.read_bytes().decode()
    assert old in text
    path.write_bytes(text.replace(old, new).encode())


def reports(app, job):
    return app.list_reports(job.snapshot_id)


# --- Configuration files -----------------------------------------------------------------


def test_demo_configuration_matches_the_current_rules_and_files():
    config = load_configuration(PROJECT_ROOT / "configs/demo.json")
    assert config.rules == current_rules(Decimal(10))
    table = csv_table((FIXTURE_DIR / "inbox/sales_2026-12-15.csv").read_bytes().decode())
    assert drift(config, profile_table(table), table.frame, config.rules) == ()


@pytest.mark.parametrize(
    "changes",
    [
        {"file_pattern": "../{date}.csv"},
        {"file_pattern": "sales.csv"},
        {"file_pattern": "C:{date}.csv"},
        {"retry_at": "08:00:00"},
        {"surprise": 1},
        {"columns": []},
    ],
)
def test_unsafe_or_incomplete_configurations_are_refused(config, changes):
    with rejects(ErrorCode.CONFIG_INVALID):
        load_configuration(config(**changes))


def test_unreadable_configuration_is_refused(tmp_path):
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    for name in ("bad.json", "absent.json"):
        with rejects(ErrorCode.CONFIG_INVALID):
            load_configuration(tmp_path / name)


# --- Normal processing -------------------------------------------------------------------


def test_run_reconciles_compares_and_drafts_once(daily, config):
    first = daily.run_saved(config(), DAY)
    assert first.job.state == "completed" and first.status is TrustStatus.RECONCILED
    (draft,) = reports(daily, first.job)
    assert "INR 80,000.00" in draft.markdown and "−20.00%" in draft.markdown
    assert draft.review is None  # Automation never approves.
    daily.review_report(first.job.snapshot_id, draft.report_id, "approved", "Reviewer")

    again = daily.run_saved(config(), DAY)
    assert again.job.run_id == first.job.run_id and again.job.report_id == draft.report_id
    (kept,) = reports(daily, again.job)
    assert kept.review.decision == "approved"
    assert len(daily.list_runs()) == len(daily.list_history()) == 1
    assert daily.list_exceptions(open_only=False) == ()
    assert len(daily.list_configurations()) == 1 and daily.list_configurations()[0].revision == 1


def test_yesterday_is_an_indian_date(daily, config, clock):
    clock.now = dt.datetime(2026, 12, 15, 19, 0, tzinfo=dt.UTC)  # 00:30 on the 16th in India.
    assert daily.run_saved(config()).job.business_date == DAY
    with rejects(ErrorCode.CONFIG_INVALID):
        daily.run_saved(config(), MISSING_DAY)


def test_without_controls_the_result_stays_exploratory(daily, config):
    report = daily.run_saved(config(controls=None), DAY)
    assert report.status is TrustStatus.EXPLORATORY
    assert "Completeness unverified" in reports(daily, report.job)[0].markdown


def test_dates_nobody_confirmed_are_not_compared(daily, config):
    report = daily.run_saved(config(controls=None, dates_complete=False), DAY)
    assert report.job.state == "completed" and "No comparison was made" in report.job.message
    assert "−20.00%" not in reports(daily, report.job)[0].markdown


def test_configuration_saved_from_an_open_file_works(daily, inbox, config):
    snapshot = daily.run_saved(config(), DAY).job.snapshot_id
    values = {
        "folder": str(inbox),
        "file_pattern": "sales_{date}.csv",
        "ready": "rename",
        "dates_complete": True,
    }
    with rejects(ErrorCode.CONFIG_INVALID):  # Its controls may not be dropped.
        daily.save_configuration(snapshot, name="Mine", **values)
    patterns = ("stores_{date}.csv", "controls_{date}.csv")
    saved = daily.save_configuration(snapshot, name="Mine", control_patterns=patterns, **values)
    assert saved.revision == 1
    report = daily.run_saved(" mine ", DAY)
    assert report.job.state == "completed" and report.status is TrustStatus.RECONCILED
    with rejects(ErrorCode.CONFIG_INVALID):
        daily.save_configuration(
            snapshot, name="Mine", control_patterns=patterns, **values | {"folder": "nowhere"}
        )
    with rejects(ErrorCode.CONFIG_NOT_FOUND):
        daily.run_saved("Other", DAY)


# --- Missing files and the retry -----------------------------------------------------------


def test_missing_file_opens_one_exception_and_retries_once(settings, config, clock, inbox):
    path = config()

    def scheduled(at):
        clock.set(at)
        # A new coordinator each time, as after a restart of the computer.
        return Coordinator(settings, clock=clock).run_saved(path, trigger="scheduled")

    first = scheduled("2026-12-17 08:00")
    assert first.job.business_date == MISSING_DAY and first.job.state == "waiting"
    assert first.job.retry_at.astimezone(BUSINESS_ZONE).time() == dt.time(8, 15)
    early = scheduled("2026-12-17 08:05")
    assert early.job.automatic_attempts == 1 and "not due" in early.note
    second = scheduled("2026-12-17 08:15")
    assert second.job.state == "on_hold" and second.job.automatic_attempts == 2
    third = scheduled("2026-12-17 08:30")
    assert third.job.automatic_attempts == 2 and "used up" in third.note

    app = Coordinator(settings, clock=clock)
    (problem,) = app.list_exceptions(open_only=False)
    assert problem.kind == "missing" and problem.resolved_at is None
    assert problem.opened_at.astimezone(BUSINESS_ZONE).time() == dt.time(8, 0)
    assert app.list_history() == ()

    # The file arrives later. A person runs the date, and the same exception closes.
    for kind in ("sales", "stores", "controls"):
        for old, new in (("2026-12-15", "2026-12-16"), ("2026-12-08", "2026-12-09")):
            source = inbox / f"{kind}_2026-12-15.csv"
            target = inbox / f"{kind}_2026-12-16.csv"
            if not target.exists():
                shutil.copy(source, target)
            edit(target, old, new)
    done = app.run_saved(path, MISSING_DAY)
    assert done.job.state == "completed" and done.status is TrustStatus.RECONCILED
    assert app.list_exceptions() == ()
    assert len(app.list_exceptions(open_only=False)) == 1


def test_file_that_arrives_before_the_retry_is_processed(daily, config, clock, inbox):
    held_back = inbox / "sales_2026-12-15.csv"
    held_back.rename(inbox / "sales_2026-12-15.part")
    clock.set("2026-12-16 08:00")
    assert daily.run_saved(config(), trigger="scheduled").job.state == "waiting"
    (inbox / "sales_2026-12-15.part").rename(held_back)
    clock.set("2026-12-16 08:15")
    assert daily.run_saved(config(), trigger="scheduled").job.state == "completed"
    assert daily.list_exceptions() == ()


def test_late_start_still_leaves_time_before_the_retry(daily, config, clock):
    clock.set("2026-12-17 11:00")
    job = daily.run_saved(config(), trigger="scheduled").job
    assert job.retry_at.astimezone(BUSINESS_ZONE).time() == dt.time(11, 15)


def test_missing_control_file_holds_everything_back(daily, config, inbox):
    (inbox / "controls_2026-12-15.csv").unlink()
    report = daily.run_saved(config(), DAY)
    assert report.job.state == "on_hold" and "controls_2026-12-15.csv" in report.job.message
    assert daily.list_history() == ()


def test_marker_must_exist(daily, config, inbox):
    path = config(ready="marker")
    assert "marker" in daily.run_saved(path, DAY).job.message
    for file in list(inbox.glob("*2026-12-15.csv")):
        file.with_name(file.name + ".ready").touch()
    assert daily.run_saved(path, DAY).job.state == "completed"


def test_moving_a_processed_file_away_keeps_its_result(daily, config, inbox):
    done = daily.run_saved(config(), DAY)
    (inbox / "sales_2026-12-15.csv").unlink()
    later = daily.run_saved(config(), DAY)
    assert later.job.state == "completed" and later.job.run_id == done.job.run_id
    assert "has not arrived" in later.note and daily.list_exceptions() == ()


# --- Drift ---------------------------------------------------------------------------------


def test_renamed_column_pauses_until_an_analyst_confirms(daily, config):
    paused = daily.run_saved(config(), DRIFT_DAY)
    assert paused.job.state == "on_hold" and paused.job.run_id is None
    assert "“Amount_INR” is missing" in paused.job.message
    snapshot = paused.job.snapshot_id
    assert daily.active_mapping(snapshot) is None and daily.list_runs() == ()
    assert [e.kind for e in daily.list_exceptions()] == ["drift"]

    # The analyst maps the new heading. The next run uses that mapping and leaves it alone.
    columns = {c.heading: c.column_id for c in daily.profile_snapshot(snapshot).columns}
    saved = load_configuration(config())
    roles = {columns.get(c.heading, columns["Amount"]): c.role for c in saved.columns}
    spec = daily.start_mapping(snapshot).spec.model_copy(
        update={"roles": roles, **saved.answers.model_dump()}
    )
    mine = daily.confirm_mapping(snapshot, spec, expected_revision=0)
    done = daily.run_saved(config(), DRIFT_DAY)
    assert done.job.state == "completed" and done.status is TrustStatus.RECONCILED
    assert daily.active_mapping(snapshot) == mine and daily.list_exceptions() == ()


SALES = "Day,Shop,Sold,Money,Note\n2026-12-15,A,2,10.50,INR\n"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (SALES, None),
        ("Money,Note,Day,Shop,Sold\n10.50,INR,2026-12-15,A,2\n", None),  # Only reordered.
        (SALES.replace("10.50", "ten"), "“Money” now holds text"),
        (SALES.replace("2026-12-15", "15/12/2026"), "“Day” now writes dates as"),
        (SALES.replace("INR", "USD"), "“Note” now holds USD, not INR"),
        (SALES.replace("Note", "Extra,Note").replace("INR", "x,INR"), "“Extra” is new"),
    ],
)
def test_each_kind_of_drift(text, expected):
    base = json.loads((PROJECT_ROOT / "configs/demo.json").read_text(encoding="utf-8"))
    roles = {
        "Day": ("date", "event_date"),
        "Shop": ("text", "store_id"),
        "Sold": ("integer", "quantity"),
        "Money": ("decimal", "revenue"),
        "Note": ("text", "currency"),
    }
    base["columns"] = [{"heading": h, "type": t, "role": r} for h, (t, r) in roles.items()]
    from insightops.configuration import Configuration

    saved = Configuration.model_validate(base)
    table = csv_table(text)
    found = drift(saved, profile_table(table), table.frame, saved.rules)
    assert (found == ()) if expected is None else any(expected in f for f in found)


def test_changed_rules_pause_too(settings, config, clock):
    strict = Settings(settings.data_dir, 5, Decimal(5))
    report = Coordinator(strict, clock=clock).run_saved(config(), DAY)
    assert report.job.state == "on_hold" and "rules changed" in report.job.message


# --- Checks and corrections ------------------------------------------------------------------


def test_failed_controls_hold_and_a_correction_is_a_linked_revision(daily, config, inbox):
    file = inbox / "sales_2026-12-15.csv"
    good = file.read_bytes()
    lines = good.splitlines(keepends=True)
    file.write_bytes(b"".join(lines[:-1]))
    held = daily.run_saved(config(), DAY)
    assert held.job.state == "on_hold" and held.status is TrustStatus.HELD
    assert "80,000" not in reports(daily, held.job)[0].markdown
    file.write_bytes(good)
    fixed = daily.run_saved(config(), DAY)
    assert fixed.job.state == "completed" and fixed.status is TrustStatus.RECONCILED
    old, new = (daily.open_snapshot(j.job.snapshot_id).snapshot for j in (held, fixed))
    assert new.revision == 2 and new.predecessor_snapshot_id == old.snapshot_id
    assert daily.list_exceptions() == ()


def test_file_without_the_date_is_not_zero_sales(daily, config, inbox):
    file = inbox / "sales_2026-12-15.csv"
    rows = [r for r in file.read_bytes().splitlines(keepends=True) if b"2026-12-15" not in r]
    file.write_bytes(b"".join(rows))
    report = daily.run_saved(config(controls=None), DAY)
    assert report.job.state == "on_hold" and "does not mean zero" in report.job.message


def test_unreadable_file_is_the_files_problem(daily, config, inbox):
    (inbox / "sales_2026-12-15.csv").write_bytes(b"a,a\n1,2\n")
    report = daily.run_saved(config(), DAY)
    assert report.job.state == "on_hold"
    assert [e.kind for e in daily.list_exceptions()] == ["rejected"]


# --- Failures and races ----------------------------------------------------------------------


@pytest.mark.parametrize("method", ["add_snapshot", "save_run", "add_scope", "add_report"])
def test_write_failure_is_surfaced_and_safe_to_retry(daily, config, monkeypatch, method):
    """Fail inside the transaction, after the writes and before the commit."""
    real = getattr(Store, method)
    original = Store.transaction

    def failing(self, *args, **kwargs):
        from contextlib import contextmanager

        @contextmanager
        def broken(store):
            with original(store) as connection:
                yield connection
                raise duckdb.IOException("simulated disk failure")

        with monkeypatch.context() as patch:
            patch.setattr(Store, "transaction", broken)
            return real(self, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Store, method, failing)
        failed = daily.run_saved(config(), DAY)
    assert failed.job.state == "failed" and "simulated" not in failed.job.message
    assert [e.kind for e in daily.list_exceptions()] == ["failed"]
    done = daily.run_saved(config(), DAY)
    assert done.job.state == "completed" and daily.list_exceptions() == ()
    assert len(daily.list_history()) == len(daily.list_runs()) == len(reports(daily, done.job)) == 1


def test_crash_counts_as_an_attempt_and_the_retry_finishes(daily, config, clock, monkeypatch):
    clock.set("2026-12-16 08:00")
    with monkeypatch.context() as patch:

        def power_cut(*args, **kwargs):
            raise KeyboardInterrupt

        patch.setattr(pipeline, "assess", power_cut)
        with pytest.raises(KeyboardInterrupt):
            daily.run_saved(config(), trigger="scheduled")
    (job,) = daily.list_jobs()
    assert job.state == "running" and job.automatic_attempts == 1
    clock.set("2026-12-16 08:15")
    done = daily.run_saved(config(), trigger="scheduled")
    assert done.job.state == "completed" and done.job.automatic_attempts == 2


def test_late_failure_does_not_undo_a_finished_job(daily, config, monkeypatch):
    path = config()
    real = pipeline.SavedRunner._process

    def overtaken(self, *args):
        with monkeypatch.context() as patch:
            patch.setattr(pipeline.SavedRunner, "_process", real)
            assert daily.run_saved(path, DAY).job.state == "completed"
        raise InsightOpsError(ErrorCode.STORE_BUSY, "Busy.", "Try again.")

    with monkeypatch.context() as patch:
        patch.setattr(pipeline.SavedRunner, "_process", overtaken)
        late = daily.run_saved(path, DAY)
    assert late.job.state == "completed" and late.note == "Busy."
    assert daily.list_exceptions() == ()


def test_manual_and_scheduled_processes_race_without_duplicates(settings, config, monkeypatch):
    """Two real processes start the same date at the same moment."""
    monkeypatch.setenv("INSIGHTOPS_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("INSIGHTOPS_LOCK_TIMEOUT", "40")
    monkeypatch.setenv("INSIGHTOPS_MODEL_PROVIDER", "none")
    code = (
        "import sys; from insightops import cli; print('ready', flush=True); "
        "sys.stdin.readline(); sys.exit(cli.main(sys.argv[1:]))"
    )
    command = ["run", "--config", str(config()), "--date", str(DAY)]
    racers = [
        subprocess.Popen(
            [sys.executable, "-c", code, *command, *extra],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            cwd=PROJECT_ROOT,
        )
        for extra in ([], ["--scheduled"])
    ]
    for racer in racers:
        assert racer.stdout.readline().strip() == "ready"
    for racer in racers:
        racer.stdin.write("go\n")
        racer.stdin.flush()
    results = [racer.communicate(timeout=80)[0] for racer in racers]
    assert [racer.returncode for racer in racers] == [0, 0], results
    app = Coordinator(settings)
    (job,) = app.list_jobs()
    assert job.state == "completed" and job.automatic_attempts == 1
    assert len(app.list_history()) == len(app.list_runs()) == len(reports(app, job)) == 1
    assert app.list_exceptions(open_only=False) == ()


# --- Command line -----------------------------------------------------------------------------


def test_command_line_codes_and_status(settings, config, clock, monkeypatch, capsys):
    monkeypatch.setenv("INSIGHTOPS_DATA_DIR", str(settings.data_dir))
    monkeypatch.setenv("INSIGHTOPS_MODEL_PROVIDER", "none")
    path = str(config())

    def run(*arguments):
        code = cli.main(arguments, clock=clock)
        captured = capsys.readouterr()
        return code, captured.out + captured.err

    assert run("status") == (cli.DONE, "Open exceptions: 0\n")
    code, text = run("run", "--config", path, "--date", "2026-12-15")
    assert code == cli.DONE and "completed" in text
    clock.set("2026-12-17 08:00")
    code, text = run("run", "--config", path, "--scheduled")
    assert code == cli.WAITING and "08:15" in text
    code, text = run("run", "--name", "Demo daily sales", "--date", "2026-12-16")
    assert code == cli.WAITING  # A manual try does not cancel the automatic retry.
    code, text = run("run", "--config", "absent.json")
    assert code == cli.FAILED and "CONFIG_INVALID" in text
    code, text = run("status")
    assert code == cli.NEEDS_ATTENTION and "Open exceptions: 1" in text
