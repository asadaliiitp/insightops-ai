"""Persistent state of repeated runs: one job per configuration and business date."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Literal

import duckdb

from .configuration import Configuration, SavedConfiguration
from .contracts import Record
from .storage import Store, first_row, new_id, records

Trigger = Literal["manual", "scheduled"]
AUTOMATIC_ATTEMPTS = 2  # The run itself and one retry.
MISSING, REJECTED, FAILED = "missing", "rejected", "failed"


class Job(Record):
    config_id: str
    business_date: dt.date
    config_revision: int
    state: Literal["running", "waiting", "on_hold", "failed", "completed"]
    message: str
    next_step: str
    automatic_attempts: int
    retry_at: dt.datetime | None
    version: int
    snapshot_id: str | None = None
    applied_mapping_id: str | None = None
    run_id: str | None = None
    report_id: str | None = None
    updated_at: dt.datetime


class JobException(Record):
    config_id: str
    name: str
    business_date: dt.date
    kind: str
    message: str
    next_step: str
    opened_at: dt.datetime
    resolved_at: dt.datetime | None


@dataclass(frozen=True)
class Claim:
    """Permission to work on a job. refused explains why an automatic run does nothing."""

    job: Job
    attempt_id: str | None = None
    refused: str = ""


@dataclass(frozen=True)
class Outcome:
    """How an attempt ended. kind names the exception, or is empty when nothing is wrong."""

    state: Literal["waiting", "on_hold", "failed", "completed"]
    message: str
    next_step: str = ""
    kind: str = ""
    snapshot_id: str | None = None
    applied_mapping_id: str | None = None
    run_id: str | None = None
    report_id: str | None = None


class JobStore:
    def __init__(self, store: Store) -> None:
        self._store = store

    # --- Configurations -----------------------------------------------------------------

    def save(self, config: Configuration, now: dt.datetime) -> SavedConfiguration:
        """Save a new revision, or return the current one if nothing changed."""
        with self._store.transaction() as connection:
            latest = _latest(connection, config.config_id)
            if latest and latest.config == config:
                return latest
            saved = SavedConfiguration(
                config_id=config.config_id,
                revision=latest.revision + 1 if latest else 1,
                config=config,
                saved_at=now,
            )
            connection.execute(
                "INSERT INTO configurations VALUES (?, ?, ?, ?, ?)",
                [saved.config_id, saved.revision, config.name, config.model_dump_json(), now],
            )
            return saved

    def find(self, config_id: str) -> SavedConfiguration | None:
        with self._store.transaction() as connection:
            return _latest(connection, config_id)

    def configurations(self) -> tuple[SavedConfiguration, ...]:
        with self._store.transaction() as connection:
            found = records(
                connection,
                "SELECT config_id, revision, config_json, saved_at FROM configurations "
                "QUALIFY revision = max(revision) OVER (PARTITION BY config_id) ORDER BY name",
                [],
            )
        return tuple(_saved(record) for record in found)

    # --- Jobs ---------------------------------------------------------------------------

    def claim(
        self,
        saved: SavedConfiguration,
        business_date: dt.date,
        trigger: Trigger,
        now: dt.datetime,
        retry_at: dt.datetime,
    ) -> Claim:
        """Register an attempt before any work, so a crash still counts as one."""
        key = [saved.config_id, business_date]
        with self._store.transaction() as connection:
            job = _job(connection, key)
            automatic = trigger == "scheduled"
            if automatic and job:
                if job.automatic_attempts >= AUTOMATIC_ATTEMPTS:
                    return Claim(job, refused="The automatic run and its one retry are used up.")
                if job.automatic_attempts and job.retry_at and now < job.retry_at:
                    return Claim(job, refused="The retry is not due yet.")
            if job is None:
                connection.execute(
                    "INSERT INTO jobs (config_id, business_date, config_revision, state, message, "
                    "next_step, automatic_attempts, version, updated_at) "
                    "VALUES (?, ?, ?, 'running', 'Processing has started.', '', 0, 0, ?)",
                    [*key, saved.revision, now],
                )
            if automatic:
                first = job is None or job.automatic_attempts == 0
                connection.execute(
                    "UPDATE jobs SET automatic_attempts = automatic_attempts + 1, retry_at = ?, "
                    "updated_at = ? WHERE config_id = ? AND business_date = ?",
                    [retry_at if first else None, now, *key],
                )
            attempt_id = new_id()
            connection.execute(
                "INSERT INTO job_attempts VALUES (?, ?, ?, ?, ?, NULL, NULL)",
                [attempt_id, *key, trigger, now],
            )
            return Claim(_job(connection, key), attempt_id)

    def finish(
        self, saved: SavedConfiguration, claim: Claim, outcome: Outcome, now: dt.datetime
    ) -> Job:
        """Save the result of an attempt with its exception, in one transaction."""
        key = [claim.job.config_id, claim.job.business_date]
        with self._store.transaction() as connection:
            connection.execute(
                "UPDATE job_attempts SET finished_at = ?, outcome = ? WHERE attempt_id = ?",
                [now, outcome.kind or outcome.state, claim.attempt_id],
            )
            job = _job(connection, key)
            overtaken = job.version != claim.job.version
            if outcome.kind == MISSING and job.snapshot_id:
                return job  # The file was processed before and has since been moved away.
            if outcome.kind == FAILED and overtaken:
                return job  # Another attempt finished this work meanwhile.
            connection.execute(
                "UPDATE jobs SET config_revision = ?, state = ?, message = ?, next_step = ?, "
                "version = version + 1, snapshot_id = coalesce(?, snapshot_id), "
                "applied_mapping_id = coalesce(?, applied_mapping_id), run_id = ?, report_id = ?, "
                "updated_at = ? WHERE config_id = ? AND business_date = ?",
                [
                    saved.revision,
                    outcome.state,
                    outcome.message,
                    outcome.next_step,
                    outcome.snapshot_id,
                    outcome.applied_mapping_id,
                    outcome.run_id,
                    outcome.report_id,
                    now,
                    *key,
                ],
            )
            connection.execute(
                "UPDATE job_exceptions SET resolved_at = ? WHERE config_id = ? "
                "AND business_date = ? AND kind <> ? AND resolved_at IS NULL",
                [now, *key, outcome.kind],
            )
            if outcome.kind:
                connection.execute(
                    "INSERT INTO job_exceptions VALUES (?, ?, ?, ?, ?, ?, NULL) "
                    "ON CONFLICT DO UPDATE SET message = excluded.message, "
                    "next_step = excluded.next_step, resolved_at = NULL",
                    [*key, outcome.kind, outcome.message, outcome.next_step, now],
                )
            return _job(connection, key)

    def jobs(self, config_id: str | None = None) -> tuple[Job, ...]:
        with self._store.transaction() as connection:
            found = records(
                connection,
                "SELECT * FROM jobs WHERE $id::VARCHAR IS NULL OR config_id = $id "
                "ORDER BY business_date DESC, config_id",
                {"id": config_id},
            )
        return tuple(Job(**record) for record in found)

    def exceptions(self, *, open_only: bool = True) -> tuple[JobException, ...]:
        with self._store.transaction() as connection:
            found = records(
                connection,
                "SELECT e.config_id, c.name, e.business_date, e.kind, e.message, e.next_step, "
                "e.opened_at, e.resolved_at FROM job_exceptions e JOIN "
                "(SELECT config_id, arg_max(name, revision) AS name FROM configurations "
                "GROUP BY config_id) c USING (config_id) "
                "WHERE e.resolved_at IS NULL OR NOT $open ORDER BY e.business_date DESC, c.name",
                {"open": open_only},
            )
        return tuple(JobException(**record) for record in found)


def _job(connection: duckdb.DuckDBPyConnection, key: list[object]) -> Job | None:
    found = records(connection, "SELECT * FROM jobs WHERE config_id = ? AND business_date = ?", key)
    return Job(**found[0]) if found else None


def _saved(record: dict[str, object]) -> SavedConfiguration:
    text = record.pop("config_json")
    return SavedConfiguration(**record, config=Configuration.model_validate_json(text))


def _latest(connection: duckdb.DuckDBPyConnection, config_id: str) -> SavedConfiguration | None:
    row = first_row(
        connection,
        "SELECT revision, config_json, saved_at FROM configurations WHERE config_id = ? "
        "ORDER BY revision DESC LIMIT 1",
        [config_id],
    )
    if not row:
        return None
    return _saved(
        {"config_id": config_id, "revision": row[0], "config_json": row[1], "saved_at": row[2]}
    )
