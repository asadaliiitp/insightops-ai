"""Process one dated file with a saved configuration. The app and the command line share this."""

from __future__ import annotations

import datetime as dt
import logging
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from .config import MAX_FILE_BYTES
from .configuration import (
    MARKER_SUFFIX,
    Configuration,
    SavedConfiguration,
    current_rules,
    drift,
    file_name,
    mapping_for,
)
from .contracts import Evaluation, Period, Record, TrustStatus
from .errors import ErrorCode, InsightOpsError
from .jobs import FAILED, MISSING, REJECTED, Claim, Job, JobStore, Outcome, Trigger
from .text import BUSINESS_ZONE

if TYPE_CHECKING:
    from .pipeline import Coordinator

logger = logging.getLogger(__name__)
WEEK = dt.timedelta(days=7)
# Problems of this computer or moment. Everything else is a problem of the file.
_TECHNICAL = frozenset(
    {
        ErrorCode.STORE_BUSY,
        ErrorCode.STORE_FAILED,
        ErrorCode.RUN_FAILED,
        ErrorCode.RESULT_STALE,
        ErrorCode.REPORT_STALE,
        ErrorCode.SOURCE_ALTERED,
    }
)


class JobReport(Record):
    """What a run did, in words that suit the screen and the command line."""

    name: str
    job: Job
    status: TrustStatus | None = None
    report_revision: int | None = None
    note: str = ""


class _NotReady(Exception):
    """A required file is absent or still being written."""


class SavedRunner:
    def __init__(
        self,
        coordinator: Coordinator,
        jobs: JobStore,
        clock: Callable[[], dt.datetime],
        decline_percent: object,
    ) -> None:
        self._app = coordinator
        self._jobs = jobs
        self._clock = clock
        self._rules = current_rules(decline_percent)

    def _now(self) -> dt.datetime:
        return self._clock().astimezone(BUSINESS_ZONE)

    def run(
        self, saved: SavedConfiguration, business_date: dt.date | None, trigger: Trigger
    ) -> JobReport:
        now = self._now()
        day = business_date or now.date() - dt.timedelta(days=1)
        if day >= now.date():
            raise InsightOpsError(
                ErrorCode.CONFIG_INVALID,
                f"{day} is not over yet in India, so its file cannot be complete.",
                "Choose yesterday or an earlier date.",
            )
        claim = self._jobs.claim(saved, day, trigger, now, _retry_time(saved.config, now))
        if claim.attempt_id is None:
            return self._report(saved, claim.job, claim.refused)
        try:
            outcome = self._process(saved, day, claim)
        except _NotReady as problem:
            outcome = _not_ready(str(problem), claim, trigger)
        except InsightOpsError as problem:
            technical = problem.code in _TECHNICAL
            if technical:
                logger.exception("The saved run did not finish")
            outcome = Outcome(
                state="failed" if technical else "on_hold",
                kind=FAILED if technical else REJECTED,
                message=problem.message,
                next_step=problem.recovery,
            )
        except Exception:
            logger.exception("The saved run failed unexpectedly")
            outcome = Outcome(
                state="failed",
                kind=FAILED,
                message="The run stopped because of an unexpected error.",
                next_step="Run it again. The log has the details.",
            )
        job = self._jobs.finish(saved, claim, outcome, self._now())
        note = "" if job.message == outcome.message else outcome.message
        return self._report(saved, job, note)

    def _report(self, saved: SavedConfiguration, job: Job, note: str) -> JobReport:
        status = revision = None
        if job.snapshot_id and job.run_id:
            runs = {r.run_id: r.status for r in self._app.list_runs()}
            status = runs.get(job.run_id)
            reports = {r.report_id: r.revision for r in self._app.list_reports(job.snapshot_id)}
            revision = reports.get(job.report_id)
        return JobReport(
            name=saved.config.name, job=job, status=status, report_revision=revision, note=note
        )

    # --- Steps ----------------------------------------------------------------------------

    def _process(self, saved: SavedConfiguration, day: dt.date, claim: Claim) -> Outcome:
        config = saved.config
        name = file_name(config.file_pattern, day)
        sales = _read(config, name)
        controls = None
        if config.controls:
            # Read every input first, so a missing control never leaves a half-checked result.
            files = [
                file_name(p, day)
                for p in (config.controls.stores_pattern, config.controls.controls_pattern)
            ]
            controls = [(file, _read(config, file)) for file in files]
        dataset_id = config.dataset_id(day)
        snapshot_id = self._app.import_dated(
            name, sales, config.sheet, dataset_id, f"{config.name}, {day}"
        )
        if controls:
            self._app.add_controls(dataset_id, *controls, list(config.controls.roster))
        mapped = self._apply_mapping(config, snapshot_id, claim.job)
        if isinstance(mapped, Outcome):
            return mapped
        return self._calculate(config, day, snapshot_id, mapped)

    def _apply_mapping(
        self, config: Configuration, snapshot_id: str, job: Job
    ) -> Outcome | str | None:
        """Confirm the saved mapping, or pause. Return the mapping this job confirmed, if any."""
        profile = self._app.profile_snapshot(snapshot_id)
        active = self._app.active_mapping(snapshot_id)
        if active and active.mapping_id != job.applied_mapping_id:
            wanted = None
            if not drift(config, profile, self._app.source_rows(snapshot_id), self._rules):
                wanted = mapping_for(config, profile)
            # An identical mapping came from a run beside this one. Any other is the analyst's.
            return active.mapping_id if active.spec == wanted else None
        problems = drift(config, profile, self._app.source_rows(snapshot_id), self._rules)
        if problems:
            return Outcome(
                state="on_hold",
                kind="drift",
                message=f"Paused because the file changed: {'; '.join(problems)}.",
                next_step="Open the file, confirm its mapping, then run this date again. Save the "
                "configuration again if the change is permanent.",
                snapshot_id=snapshot_id,
            )
        spec = mapping_for(config, profile)
        try:
            return self._app.confirm_mapping(
                snapshot_id, spec, expected_revision=active.revision if active else 0
            ).mapping_id
        except InsightOpsError as problem:
            other = self._app.active_mapping(snapshot_id)
            if problem.code is not ErrorCode.MAPPING_CHANGED or other is None:
                raise
            return other.mapping_id if other.spec == spec else None

    def _calculate(
        self, config: Configuration, day: dt.date, snapshot_id: str, mapping_id: str | None
    ) -> Outcome:
        with self._app.without_drafts():
            evaluation = self._app.evaluate(snapshot_id)
            released = evaluation.assessment.status in (
                TrustStatus.RECONCILED,
                TrustStatus.EXPLORATORY,
            )
            compared = released and self._confirm_dates(config, day, snapshot_id)
        # Drafted once, after the periods are known. Nothing is ever approved or sent here.
        report = self._app.current_report(snapshot_id)
        found = {
            "snapshot_id": snapshot_id,
            "applied_mapping_id": mapping_id,
            "run_id": evaluation.run_id,
            "report_id": report.report_id,
        }
        problem = self._problem(config, day, snapshot_id, evaluation)
        if problem:
            return Outcome(state="on_hold", **problem, **found)
        message = f"{evaluation.assessment.status.value}. A draft report is ready for review."
        if not compared:
            message += " No comparison was made, because the dates were not confirmed or not found."
        return Outcome(
            state="completed", message=message, next_step="Review the draft on Reports.", **found
        )

    def _problem(
        self, config: Configuration, day: dt.date, snapshot_id: str, evaluation: Evaluation
    ) -> dict[str, str] | None:
        found = evaluation.assessment
        if found.status is TrustStatus.HELD:
            return {
                "kind": "checks",
                "message": found.reason,
                "next_step": "Open the file to see the failed checks. A corrected file with the "
                "same name is processed as a new revision.",
            }
        available = {m.metric_id for m in found.metrics if m.available}
        lost = [m for m in found.metrics if m.metric_id in set(config.metrics) - available]
        if lost or found.status is TrustStatus.PROFILE_ONLY:
            why = lost[0].blockers[0].message if lost else found.reason
            names = ", ".join(m.name for m in lost) or "Business figures"
            return {
                "kind": "figures",
                "message": f"{names} could not be calculated. {why}",
                "next_step": "Open the file, correct the source or its mapping, then run again.",
            }
        if any(c.role == "event_date" for c in config.columns) and not self._app.covers(
            snapshot_id, day
        ):
            return {
                "kind": "date",
                "message": f"The file has no rows for {day}. This does not mean zero sales.",
                "next_step": "Ask the data owner for the complete file, then run this date again.",
            }
        return None

    def _confirm_dates(self, config: Configuration, day: dt.date, snapshot_id: str) -> bool:
        """Compare this date with a week earlier, if that was promised or is controlled."""
        scope = self._app.get_scope(snapshot_id)
        if scope and scope.confirmed_by == "analyst":
            return scope.current is not None
        usable = config.dates_complete or config.controls is not None
        if not usable or not all(self._app.covers(snapshot_id, d) for d in (day, day - WEEK)):
            return scope is not None and scope.current is not None
        self._app.set_scope(
            snapshot_id,
            Period(start=day, end=day),
            Period(start=day - WEEK, end=day - WEEK),
            confirmed_by="configuration",
        )
        return True


def _retry_time(config: Configuration, now: dt.datetime) -> dt.datetime:
    """The configured retry time, or the same delay from now if that has already passed."""
    first, retry = (
        dt.datetime.combine(now.date(), t, BUSINESS_ZONE) for t in (config.run_at, config.retry_at)
    )
    return retry if now < retry else now + (retry - first)


def _not_ready(problem: str, claim: Claim, trigger: Trigger) -> Outcome:
    job = claim.job
    waits = job.retry_at is not None and job.automatic_attempts == 1
    if waits:
        when = job.retry_at.astimezone(BUSINESS_ZONE)
        step = f"The next scheduled run from {when:%H:%M} IST tries once more."
    elif trigger == "scheduled":
        step = "The one retry has been used. Supply the file, then run this date by hand."
    else:
        step = "Supply the file, then run this date again."
    return Outcome(
        state="waiting" if waits else "on_hold", kind=MISSING, message=problem, next_step=step
    )


def _read(config: Configuration, name: str) -> bytes:
    """Read a finished file. A partly written one counts as not ready."""
    path = Path(config.folder) / name
    marker = path.with_name(name + MARKER_SUFFIX)
    if not path.is_file():
        raise _NotReady(f"{name} has not arrived.")
    if config.ready == "marker" and not marker.is_file():
        raise _NotReady(f"{name} has arrived, but its marker {marker.name} has not.")
    try:
        with path.open("rb") as handle:
            # One byte over the limit is enough for the importer to refuse it.
            return handle.read(MAX_FILE_BYTES + 1)
    except OSError as cause:
        raise _NotReady(f"{name} is still in use by another program.") from cause
