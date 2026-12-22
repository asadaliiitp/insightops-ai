"""Local persistence: immutable raw files plus a DuckDB store behind a process lock."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd
import pyarrow as pa
from filelock import FileLock, Timeout

from .config import Settings
from .contracts import (
    AnalysisResult,
    Answer,
    Assessment,
    Check,
    Column,
    ControlSet,
    DatasetSummary,
    Evaluation,
    FileType,
    Filter,
    Mapping,
    MappingSpec,
    Metric,
    Notice,
    Period,
    Profile,
    Report,
    Review,
    RunSummary,
    Scope,
    Snapshot,
    SourceInfo,
    SuggestionSet,
    TrustStatus,
)
from .errors import ErrorCode, InsightOpsError
from .ingest import PARSER_VERSION, ROW_COLUMN, ParsedTable
from .metrics import METRIC_VERSION
from .quality import POLICY_VERSION

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"
_SNAPSHOT_ID = re.compile(r"[0-9a-f]{32}")
_SNAPSHOT_QUERY = """
    SELECT s.snapshot_id, s.dataset_id, d.name AS dataset_name, d.origin, s.original_filename,
           f.file_type, s.sheet_name, s.content_fingerprint, s.revision,
           s.predecessor_snapshot_id, s.row_count, s.column_count, s.imported_at
    FROM snapshots s JOIN datasets d USING (dataset_id) JOIN source_files f
      USING (content_fingerprint)
"""


WHOLE_FILE = "whole_file"
_RUN_KEY = """
    snapshot_id = ? AND mapping_id = ? AND control_set_id = ? AND policy_version = ?
    AND metric_version = ? AND period_key = ?
"""


def new_id() -> str:
    return uuid.uuid4().hex


def _rows_table(snapshot_id: str) -> str:
    """The only identifier ever placed in SQL text, so it must be one we generated."""
    if not _SNAPSHOT_ID.fullmatch(snapshot_id):
        raise _missing_snapshot()
    return f"rows_{snapshot_id}"


def _missing_snapshot() -> InsightOpsError:
    return InsightOpsError(
        ErrorCode.SNAPSHOT_NOT_FOUND,
        "That saved snapshot does not exist.",
        "Choose another snapshot from Local history, or import the file again.",
    )


class Store:
    def __init__(self, settings: Settings) -> None:
        self._timeout = settings.lock_timeout
        self._raw_dir = settings.data_dir / "raw"
        self._db_path = settings.data_dir / "insightops.duckdb"
        self._lock_path = settings.data_dir / "insightops.lock"
        self._raw_dir.mkdir(parents=True, exist_ok=True)

    # --- Connection, lock and schema ------------------------------------------------

    @contextmanager
    def transaction(self) -> Iterator[duckdb.DuckDBPyConnection]:
        """Lock, open, commit or roll back, close, then unlock, always in that order."""
        try:
            with FileLock(self._lock_path, timeout=self._timeout):
                connection = duckdb.connect(
                    str(self._db_path), config={"enable_external_access": "false"}
                )
                try:
                    connection.execute("SET TimeZone = 'UTC'")
                    connection.execute("BEGIN")
                    try:
                        self._migrate(connection)
                        yield connection
                        connection.execute("COMMIT")
                    except BaseException:
                        self._rollback(connection)
                        raise
                finally:
                    connection.close()
        except Timeout as cause:
            raise InsightOpsError(
                ErrorCode.STORE_BUSY,
                "Another InsightOps process is using the local store.",
                "Wait a moment and try again. Nothing was changed.",
            ) from cause
        except duckdb.Error as cause:
            raise InsightOpsError(
                ErrorCode.STORE_FAILED,
                "The local store could not complete this step. Nothing was saved.",
                "Check free disk space and try again. Retrying is safe.",
            ) from cause

    @staticmethod
    def _rollback(connection: duckdb.DuckDBPyConnection) -> None:
        # DuckDB may already have ended the failed transaction itself.
        with suppress(duckdb.Error):
            connection.execute("ROLLBACK")

    @staticmethod
    def _migrate(connection: duckdb.DuckDBPyConnection) -> None:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version INTEGER PRIMARY KEY, name VARCHAR NOT NULL, checksum VARCHAR NOT NULL, "
            "applied_at TIMESTAMPTZ NOT NULL)"
        )
        applied = dict(
            connection.execute("SELECT version, checksum FROM schema_migrations").fetchall()
        )
        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            version = int(path.name[:4])
            sql = path.read_text(encoding="utf-8")
            checksum = hashlib.sha256(sql.encode()).hexdigest()
            if version in applied:
                if applied[version] != checksum:
                    raise InsightOpsError(
                        ErrorCode.STORE_FAILED,
                        "The local store was created by a different version of InsightOps.",
                        "Use the version that created it, or point to a new data folder.",
                    )
                continue
            connection.execute(sql)
            connection.execute(
                "INSERT INTO schema_migrations VALUES (?, ?, ?, ?)",
                [version, path.stem, checksum, datetime.now(UTC)],
            )

    # --- Raw files ------------------------------------------------------------------

    def _raw_path(self, fingerprint: str) -> Path:
        return self._raw_dir / fingerprint[:2] / fingerprint

    def save_raw(self, info: SourceInfo, data: bytes) -> None:
        """Write once under the content hash. Retrying after a failure is harmless."""
        path = self._raw_path(info.fingerprint)
        if path.exists():
            self.read_raw(info.fingerprint)
            return
        path.parent.mkdir(exist_ok=True)
        temporary = path.with_name(f"{path.name}.{new_id()}.tmp")
        try:
            with temporary.open("xb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                temporary.replace(path)
            except PermissionError:
                # Windows: another import of the same bytes finished first.
                if not path.exists():
                    raise
            path.chmod(stat.S_IREAD)
        except OSError as cause:
            raise InsightOpsError(
                ErrorCode.STORE_FAILED,
                "The original file could not be saved. Nothing was imported.",
                "Check free disk space and try again.",
            ) from cause
        finally:
            temporary.unlink(missing_ok=True)

    def read_raw(self, fingerprint: str) -> bytes:
        path = self._raw_path(fingerprint)
        data = path.read_bytes() if path.exists() else b""
        if hashlib.sha256(data).hexdigest() != fingerprint:
            raise InsightOpsError(
                ErrorCode.SOURCE_ALTERED,
                "The stored original is missing or no longer matches its fingerprint.",
                "Do not rely on this snapshot. Import the file into a new data folder.",
            )
        return data

    # --- Snapshots ------------------------------------------------------------------

    def find_snapshot(
        self, fingerprint: str, sheet: str | None, origin: str, dataset_id: str | None
    ) -> str | None:
        with self.transaction() as connection:
            return self._find(connection, fingerprint, sheet, origin, dataset_id)

    @staticmethod
    def _find(
        connection: duckdb.DuckDBPyConnection,
        fingerprint: str,
        sheet: str | None,
        origin: str,
        dataset_id: str | None,
    ) -> str | None:
        """Without a dataset, any earlier import of the same content and sheet matches."""
        row = first_row(
            connection,
            "SELECT s.snapshot_id FROM snapshots s JOIN datasets d USING (dataset_id) "
            "WHERE s.content_fingerprint = $fingerprint AND s.sheet_name = $sheet "
            "AND s.control_fingerprint = '' AND d.origin = $origin "
            "AND ($dataset::VARCHAR IS NULL OR s.dataset_id = $dataset) "
            "ORDER BY s.imported_at LIMIT 1",
            {
                "fingerprint": fingerprint,
                "sheet": sheet or "",
                "origin": origin,
                "dataset": dataset_id,
            },
        )
        return row[0] if row else None

    def add_snapshot(
        self,
        info: SourceInfo,
        sheet: str | None,
        table: ParsedTable,
        profile: Profile,
        *,
        origin: str,
        dataset_name: str,
        dataset_id: str | None,
        create_dataset: bool = False,
    ) -> tuple[str, bool]:
        """Save everything or nothing. Return the snapshot ID and whether it is new.

        create_dataset allows a fixed dataset_id that may not exist yet.
        """
        with self.transaction() as connection:
            # Another process may have imported the same file while this one was parsing.
            if found := self._find(connection, info.fingerprint, sheet, origin, dataset_id):
                return found, False
            now = datetime.now(UTC)
            self._require_original(info)
            known = dataset_id is not None and first_row(
                connection,
                "SELECT 1 FROM datasets WHERE dataset_id = ? AND origin = ?",
                [dataset_id, origin],
            )
            if dataset_id is None or (create_dataset and not known):
                dataset_id = dataset_id or new_id()
                connection.execute(
                    "INSERT INTO datasets VALUES (?, ?, ?, ?)",
                    [dataset_id, dataset_name, origin, now],
                )
            elif not known:
                raise InsightOpsError(
                    ErrorCode.DATASET_NOT_FOUND,
                    "The dataset to revise does not exist.",
                    "Choose another dataset, or import the file as a new one.",
                )
            previous = first_row(
                connection,
                "SELECT snapshot_id, revision FROM snapshots WHERE dataset_id = ? "
                "ORDER BY revision DESC LIMIT 1",
                [dataset_id],
            )
            snapshot_id = new_id()
            connection.execute(
                "INSERT INTO source_files VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                [info.fingerprint, info.file_type.value, info.byte_size, now],
            )
            self._write_rows(connection, snapshot_id, table)
            connection.execute(
                "INSERT INTO snapshots (snapshot_id, dataset_id, content_fingerprint, sheet_name, "
                "original_filename, revision, predecessor_snapshot_id, row_count, column_count, "
                "columns_json, notices_json, parser_version, imported_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    snapshot_id,
                    dataset_id,
                    info.fingerprint,
                    sheet or "",
                    info.filename,
                    previous[1] + 1 if previous else 1,
                    previous[0] if previous else None,
                    profile.row_count,
                    profile.column_count,
                    json.dumps([c.model_dump() for c in table.columns]),
                    json.dumps([n.model_dump() for n in table.notices]),
                    PARSER_VERSION,
                    now,
                ],
            )
            self._write_profile(connection, snapshot_id, profile)
            return snapshot_id, True

    @staticmethod
    def _write_rows(
        connection: duckdb.DuckDBPyConnection, snapshot_id: str, table: ParsedTable
    ) -> None:
        schema = pa.schema(
            [(ROW_COLUMN, pa.int64())] + [(c.column_id, pa.string()) for c in table.columns]
        )
        rows = pa.Table.from_pandas(table.frame, schema=schema, preserve_index=False)
        connection.register("incoming_rows", rows)
        connection.execute(
            f"CREATE TABLE {_rows_table(snapshot_id)} AS SELECT * FROM incoming_rows"
        )
        connection.unregister("incoming_rows")

    @staticmethod
    def _write_profile(
        connection: duckdb.DuckDBPyConnection, snapshot_id: str, profile: Profile
    ) -> None:
        connection.execute(
            "INSERT INTO profiles VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
            [snapshot_id, profile.profile_version, profile.model_dump_json(), datetime.now(UTC)],
        )

    def save_profile(self, snapshot_id: str, profile: Profile) -> None:
        with self.transaction() as connection:
            self._write_profile(connection, snapshot_id, profile)

    def get_snapshot(self, snapshot_id: str) -> Snapshot:
        with self.transaction() as connection:
            found = records(connection, _SNAPSHOT_QUERY + "WHERE s.snapshot_id = ?", [snapshot_id])
        if not found:
            raise _missing_snapshot()
        return _snapshot(found[0])

    def list_snapshots(self) -> tuple[Snapshot, ...]:
        with self.transaction() as connection:
            found = records(
                connection, _SNAPSHOT_QUERY + "ORDER BY s.imported_at DESC, s.revision DESC", []
            )
        return tuple(_snapshot(record) for record in found)

    def list_datasets(self) -> tuple[DatasetSummary, ...]:
        with self.transaction() as connection:
            found = records(
                connection,
                "SELECT d.dataset_id, d.name, d.origin, max(s.revision) AS latest_revision "
                "FROM datasets d JOIN snapshots s USING (dataset_id) "
                "GROUP BY ALL ORDER BY max(s.imported_at) DESC",
                [],
            )
        return tuple(DatasetSummary(**record) for record in found)

    def get_profile(self, snapshot_id: str, version: str) -> Profile | None:
        with self.transaction() as connection:
            row = first_row(
                connection,
                "SELECT profile_json FROM profiles WHERE snapshot_id = ? AND profile_version = ?",
                [snapshot_id, version],
            )
        return Profile.model_validate_json(row[0]) if row else None

    def delete_dataset(self, dataset_id: str) -> None:
        """Delete an example dataset with everything made from it. Uploads are refused."""
        with self.transaction() as connection:
            owner = first_row(
                connection, "SELECT origin FROM datasets WHERE dataset_id = ?", [dataset_id]
            )
            if not owner or owner[0] != "demo":
                raise InsightOpsError(
                    ErrorCode.DATASET_NOT_FOUND,
                    "Only example datasets can be deleted here.",
                    "Choose an example that has been opened.",
                )
            snapshots = [
                row[0]
                for row in connection.execute(
                    "SELECT snapshot_id FROM snapshots WHERE dataset_id = ?", [dataset_id]
                ).fetchall()
            ]
            of_run = "run_id IN (SELECT run_id FROM runs WHERE list_contains(?, snapshot_id))"
            of_report = (
                "report_id IN (SELECT report_id FROM reports WHERE list_contains(?, snapshot_id))"
            )
            for table in ("run_checks", "run_metrics", "scopes", "results", "answers"):
                connection.execute(f"DELETE FROM {table} WHERE {of_run}", [snapshots])
            for table in ("report_reviews", "report_exports"):
                connection.execute(f"DELETE FROM {table} WHERE {of_report}", [snapshots])
            for table in ("reports", "runs", "mappings", "model_traces", "profiles", "snapshots"):
                connection.execute(
                    f"DELETE FROM {table} WHERE list_contains(?, snapshot_id)", [snapshots]
                )
            for snapshot_id in snapshots:
                connection.execute(f"DROP TABLE {_rows_table(snapshot_id)}")
            connection.execute("DELETE FROM control_sets WHERE dataset_id = ?", [dataset_id])
            connection.execute("DELETE FROM datasets WHERE dataset_id = ?", [dataset_id])
        self._remove_unused_files()

    def _require_original(self, info: SourceInfo) -> None:
        """Deleting an example can remove a file that was stored just before this write."""
        if not self._raw_path(info.fingerprint).exists():
            raise InsightOpsError(
                ErrorCode.STORE_FAILED,
                "The original file was removed while it was being saved.",
                "Try again. Nothing was saved.",
            )

    def _remove_unused_files(self) -> None:
        """Remove originals that no snapshot or control set uses, after their rows are gone."""
        with self.transaction() as connection:
            unused = connection.execute(
                "DELETE FROM source_files WHERE content_fingerprint NOT IN "
                "(SELECT content_fingerprint FROM snapshots UNION "
                "SELECT stores_fingerprint FROM control_sets UNION "
                "SELECT controls_fingerprint FROM control_sets) RETURNING content_fingerprint"
            ).fetchall()
            for (fingerprint,) in unused:
                path = self._raw_path(fingerprint)
                with suppress(OSError):  # A leftover file is harmless and is reused if needed.
                    path.chmod(stat.S_IWRITE | stat.S_IREAD)
                    path.unlink()

    # --- Suggestions, mappings and controls -------------------------------------------

    def add_trace(self, snapshot_id: str, purpose: str, found: SuggestionSet | Answer) -> None:
        """Record how a model request went. It holds no prompt and no source rows."""
        private = {"question", "message", "choices", "facts", "scope_text"}
        hidden = private if isinstance(found, Answer) else set()
        with self.transaction() as connection:
            connection.execute(
                "INSERT INTO model_traces VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    new_id(),
                    snapshot_id,
                    purpose,
                    found.mode,
                    found.provider,
                    found.model,
                    found.latency_ms,
                    found.fallback_reason,
                    found.model_dump_json(exclude=hidden),
                    datetime.now(UTC),
                ],
            )

    def latest_suggestions(self, snapshot_id: str) -> SuggestionSet | None:
        with self.transaction() as connection:
            row = first_row(
                connection,
                "SELECT suggestions_json FROM model_traces WHERE snapshot_id = ? "
                "AND purpose = 'mapping' ORDER BY created_at DESC LIMIT 1",
                [snapshot_id],
            )
        return SuggestionSet.model_validate_json(row[0]) if row else None

    def get_mapping(self, snapshot_id: str) -> Mapping | None:
        with self.transaction() as connection:
            return _active_mapping(connection, snapshot_id)

    def add_mapping(self, snapshot_id: str, spec: MappingSpec, expected_revision: int) -> Mapping:
        """Save a new revision, unless someone else confirmed one since the form was opened."""
        with self.transaction() as connection:
            active = _active_mapping(connection, snapshot_id)
            if (active.revision if active else 0) != expected_revision:
                raise InsightOpsError(
                    ErrorCode.MAPPING_CHANGED,
                    "This mapping was changed in another window.",
                    "Reload the page, review the current mapping and confirm again.",
                )
            if active and active.spec == spec:
                return active
            mapping = Mapping(
                mapping_id=new_id(),
                snapshot_id=snapshot_id,
                revision=expected_revision + 1,
                spec=spec,
                confirmed_at=datetime.now(UTC),
            )
            connection.execute(
                "INSERT INTO mappings VALUES (?, ?, ?, ?, ?)",
                [
                    mapping.mapping_id,
                    snapshot_id,
                    mapping.revision,
                    spec.model_dump_json(),
                    mapping.confirmed_at,
                ],
            )
            return mapping

    def add_control_set(
        self, dataset_id: str, stores: SourceInfo, controls: SourceInfo, roster: tuple[str, ...]
    ) -> ControlSet:
        with self.transaction() as connection:
            active = _active_controls(connection, dataset_id)
            if active and (
                active.stores_fingerprint,
                active.controls_fingerprint,
                active.roster,
            ) == (stores.fingerprint, controls.fingerprint, roster):
                return active
            now = datetime.now(UTC)
            for info in (stores, controls):
                self._require_original(info)
                connection.execute(
                    "INSERT INTO source_files VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    [info.fingerprint, info.file_type.value, info.byte_size, now],
                )
            created = ControlSet(
                control_set_id=new_id(),
                dataset_id=dataset_id,
                revision=active.revision + 1 if active else 1,
                stores_filename=stores.filename,
                stores_fingerprint=stores.fingerprint,
                controls_filename=controls.filename,
                controls_fingerprint=controls.fingerprint,
                roster=roster,
                created_at=now,
            )
            values = created.model_dump()
            values["roster"] = json.dumps(roster)
            connection.execute(
                "INSERT INTO control_sets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", list(values.values())
            )
            return created

    # --- Runs -----------------------------------------------------------------------

    def current_evaluation(
        self, snapshot_id: str
    ) -> tuple[Mapping | None, ControlSet | None, Evaluation | None]:
        """The active mapping and controls, and the finished run for exactly that pair."""
        with self.transaction() as connection:
            owner = first_row(
                connection, "SELECT dataset_id FROM snapshots WHERE snapshot_id = ?", [snapshot_id]
            )
            if not owner:
                raise _missing_snapshot()
            mapping = _active_mapping(connection, snapshot_id)
            controls = _active_controls(connection, owner[0])
            run = _find_run(connection, mapping, controls) if mapping else None
        return mapping, controls, run

    def save_run(
        self, mapping: Mapping, controls: ControlSet | None, assessment: Assessment
    ) -> Evaluation | None:
        """Save a finished run with its checks and metrics. None if its inputs were replaced."""
        with self.transaction() as connection:
            if not _still_current(connection, mapping, controls):
                return None
            if found := _find_run(connection, mapping, controls):
                return found
            run_id = _insert_run(
                connection, mapping, controls, "completed", assessment.status, assessment.reason
            )
            for i, check in enumerate(assessment.checks):
                connection.execute(
                    "INSERT INTO run_checks VALUES (?, ?, ?, ?, ?)",
                    [run_id, i, check.rule_id, check.state, check.model_dump_json()],
                )
            for i, metric in enumerate(assessment.metrics):
                connection.execute(
                    "INSERT INTO run_metrics VALUES (?, ?, ?, ?)",
                    [run_id, i, metric.metric_id, metric.model_dump_json()],
                )
            return _find_run(connection, mapping, controls)

    def save_failed_run(self, mapping: Mapping, controls: ControlSet | None) -> None:
        """Record a technical failure. It has no trust status and never counts as a result."""
        with self.transaction() as connection:
            if _still_current(connection, mapping, controls) and not _find_run(
                connection, mapping, controls
            ):
                _insert_run(
                    connection, mapping, controls, "failed", None, "The calculation did not finish."
                )

    def list_runs(self) -> tuple[RunSummary, ...]:
        with self.transaction() as connection:
            found = records(
                connection,
                "SELECT r.run_id, r.snapshot_id, d.name AS dataset_name, s.original_filename, "
                "s.revision AS snapshot_revision, m.revision AS mapping_revision, "
                "c.revision AS control_revision, r.execution_state, r.status, r.reason, "
                "r.predecessor_run_id, r.created_at "
                "FROM runs r JOIN snapshots s USING (snapshot_id) JOIN datasets d "
                "USING (dataset_id) JOIN mappings m ON m.mapping_id = r.mapping_id "
                "LEFT JOIN control_sets c ON c.control_set_id = r.control_set_id "
                "ORDER BY r.created_at DESC",
                [],
            )
        return tuple(RunSummary(**record) for record in found)

    # --- Scopes, results and answers ----------------------------------------------------

    def get_scope(self, run_id: str) -> Scope | None:
        with self.transaction() as connection:
            return _active_scope(connection, run_id)

    def add_scope(
        self,
        evaluation: Evaluation,
        current: Period | None,
        prior: Period | None,
        filters: tuple[Filter, ...],
        confirmed_by: str,
    ) -> Scope:
        with self.transaction() as connection:
            _require_current(connection, evaluation)
            active = _active_scope(connection, evaluation.run_id)
            wanted = (current, prior, filters)
            if active and (active.current, active.prior, active.filters) == wanted:
                return active
            scope = Scope(
                scope_id=new_id(),
                run_id=evaluation.run_id,
                revision=active.revision + 1 if active else 1,
                current=current,
                prior=prior,
                filters=filters,
                confirmed_by=confirmed_by,
                created_at=datetime.now(UTC),
            )
            connection.execute(
                "INSERT INTO scopes VALUES (?, ?, ?, ?, ?)",
                [
                    scope.scope_id,
                    scope.run_id,
                    scope.revision,
                    scope.model_dump_json(),
                    scope.created_at,
                ],
            )
            return scope

    def get_results(self, run_id: str, result_ids: list[str]) -> dict[str, AnalysisResult]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT result_id, result_json FROM results "
                "WHERE run_id = ? AND list_contains(?::VARCHAR[], result_id)",
                [run_id, result_ids],
            ).fetchall()
        return {key: AnalysisResult.model_validate_json(text) for key, text in rows}

    def save_results(self, evaluation: Evaluation, results: list[AnalysisResult]) -> None:
        with self.transaction() as connection:
            _require_current(connection, evaluation)
            for result in results:
                connection.execute(
                    "INSERT INTO results VALUES (?, ?, ?, ?) ON CONFLICT DO NOTHING",
                    [
                        result.result_id,
                        result.run_id,
                        result.model_dump_json(),
                        datetime.now(UTC),
                    ],
                )

    def add_answer(self, evaluation: Evaluation, answer: Answer) -> None:
        with self.transaction() as connection:
            _require_current(connection, evaluation)
            connection.execute(
                "INSERT INTO answers SELECT ?, ?, coalesce(max(position), 0) + 1, ?, ? "
                "FROM answers WHERE run_id = ?",
                [
                    answer.answer_id,
                    answer.run_id,
                    answer.model_dump_json(),
                    answer.created_at,
                    answer.run_id,
                ],
            )

    def list_answers(self, run_id: str) -> tuple[Answer, ...]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT answer_json FROM answers WHERE run_id = ? ORDER BY position", [run_id]
            ).fetchall()
        return tuple(Answer.model_validate_json(text) for (text,) in rows)

    # --- Reports ------------------------------------------------------------------------

    def latest_report(self, snapshot_id: str) -> tuple[Report, str] | None:
        """The newest report and the key of the results it was made from."""
        with self.transaction() as connection:
            return _latest_report(connection, snapshot_id)

    def list_reports(self, snapshot_id: str) -> tuple[Report, ...]:
        with self.transaction() as connection:
            return tuple(r for r, _ in _reports(connection, snapshot_id))

    def add_report(
        self,
        evaluation: Evaluation,
        snapshot_id: str,
        basis_key: str,
        expected_revision: int,
        build: Callable[[str, int, str | None], Report],
    ) -> Report:
        """Append a draft, unless another window appended one or replaced its inputs."""
        with self.transaction() as connection:
            _require_current(connection, evaluation, snapshot_id)
            latest = _latest_report(connection, snapshot_id)
            revision = latest[0].revision if latest else 0
            if revision != expected_revision:
                raise _stale_report()
            report = build(new_id(), revision + 1, latest[0].report_id if latest else None)
            connection.execute(
                "INSERT INTO reports VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    report.report_id,
                    snapshot_id,
                    report.run_id,
                    report.scope_id,
                    report.revision,
                    report.predecessor_report_id,
                    basis_key,
                    report.model_dump_json(exclude={"review"}),
                    report.created_at,
                ],
            )
            return report

    def add_review(
        self, evaluation: Evaluation, report_id: str, basis_key: str, review: Review
    ) -> Report:
        with self.transaction() as connection:
            report = _current_report(connection, evaluation, report_id, basis_key)
            if report.review:
                raise InsightOpsError(
                    ErrorCode.REVIEW_INVALID,
                    "This draft already has a decision.",
                    "Revise it into a new draft to change the outcome.",
                )
            connection.execute(
                "INSERT INTO report_reviews VALUES (?, ?, ?, ?, ?)",
                [report_id, *review.model_dump().values()],
            )
            return report.model_copy(update={"review": review})

    def add_export(
        self, evaluation: Evaluation, report_id: str, basis_key: str, *, record: bool
    ) -> Report:
        """Recheck that this exact report is approved and still describes current results."""
        with self.transaction() as connection:
            report = _current_report(connection, evaluation, report_id, basis_key)
            if report.state != "approved" or report.status is TrustStatus.HELD:
                raise InsightOpsError(
                    ErrorCode.NOT_APPROVED,
                    "Only an approved report can be exported.",
                    "Ask a reviewer to approve the latest draft.",
                )
            if record:
                digest = hashlib.sha256(report.markdown.encode()).hexdigest()
                connection.execute(
                    "INSERT INTO report_exports VALUES (?, ?, ?, ?)",
                    [new_id(), report_id, digest, datetime.now(UTC)],
                )
            return report

    def load_table(self, snapshot_id: str, limit: int | None = None) -> ParsedTable:
        with self.transaction() as connection:
            meta = first_row(
                connection,
                "SELECT columns_json, notices_json FROM snapshots WHERE snapshot_id = ?",
                [snapshot_id],
            )
            if not meta:
                raise _missing_snapshot()
            rows = connection.sql(
                f"SELECT * FROM {_rows_table(snapshot_id)} ORDER BY {ROW_COLUMN} LIMIT ?",
                params=[limit],
            ).to_arrow_table()
        frame = rows.to_pandas()
        text = [name for name in frame.columns if name != ROW_COLUMN]
        return ParsedTable(
            columns=tuple(Column(**c) for c in json.loads(meta[0])),
            frame=frame.astype(dict.fromkeys(text, pd.StringDtype(na_value=float("nan")))),
            notices=tuple(Notice(**n) for n in json.loads(meta[1])),
        )


def _active_mapping(connection: duckdb.DuckDBPyConnection, snapshot_id: str) -> Mapping | None:
    row = first_row(
        connection,
        "SELECT mapping_id, revision, spec_json, confirmed_at FROM mappings "
        "WHERE snapshot_id = ? ORDER BY revision DESC LIMIT 1",
        [snapshot_id],
    )
    if not row:
        return None
    return Mapping(
        mapping_id=row[0],
        snapshot_id=snapshot_id,
        revision=row[1],
        spec=MappingSpec.model_validate_json(row[2]),
        confirmed_at=row[3],
    )


def _active_controls(connection: duckdb.DuckDBPyConnection, dataset_id: str) -> ControlSet | None:
    found = records(
        connection,
        "SELECT * FROM control_sets WHERE dataset_id = ? ORDER BY revision DESC LIMIT 1",
        [dataset_id],
    )
    if not found:
        return None
    roster = tuple(json.loads(found[0].pop("roster_json")))
    return ControlSet(**found[0], roster=roster)


def _still_current(
    connection: duckdb.DuckDBPyConnection, mapping: Mapping, controls: ControlSet | None
) -> bool:
    owner = first_row(
        connection, "SELECT dataset_id FROM snapshots WHERE snapshot_id = ?", [mapping.snapshot_id]
    )
    return (
        owner is not None
        and _active_mapping(connection, mapping.snapshot_id) == mapping
        and _active_controls(connection, owner[0]) == controls
    )


def _require_current(
    connection: duckdb.DuckDBPyConnection, evaluation: Evaluation, snapshot_id: str | None = None
) -> None:
    """Refuse to save work whose mapping, controls or rule versions were replaced meanwhile."""
    mapping, controls = evaluation.mapping, evaluation.control_set
    if mapping is None:
        owner = first_row(
            connection, "SELECT dataset_id FROM snapshots WHERE snapshot_id = ?", [snapshot_id]
        )
        current = (
            owner is not None
            and _active_mapping(connection, snapshot_id) is None
            and _active_controls(connection, owner[0]) == controls
        )
    else:
        current = _still_current(connection, mapping, controls)
        if current and evaluation.run_id:
            run = _find_run(connection, mapping, controls)
            current = run is not None and run.run_id == evaluation.run_id
    if not current:
        raise InsightOpsError(
            ErrorCode.RESULT_STALE,
            "The mapping or controls changed while this was being prepared, so it was not saved.",
            "Reload the page and try again.",
        )


def _active_scope(connection: duckdb.DuckDBPyConnection, run_id: str) -> Scope | None:
    row = first_row(
        connection,
        "SELECT scope_json FROM scopes WHERE run_id = ? ORDER BY revision DESC LIMIT 1",
        [run_id],
    )
    return Scope.model_validate_json(row[0]) if row else None


def _reports(connection: duckdb.DuckDBPyConnection, snapshot_id: str) -> list[tuple[Report, str]]:
    found = records(
        connection,
        "SELECT p.report_json, p.basis_key, v.decision, v.reviewer, v.reason, v.decided_at "
        "FROM reports p LEFT JOIN report_reviews v USING (report_id) "
        "WHERE p.snapshot_id = ? ORDER BY p.revision DESC",
        [snapshot_id],
    )
    reports = []
    for record in found:
        report = Report.model_validate_json(record.pop("report_json"))
        key = record.pop("basis_key")
        review = Review(**record) if record["decision"] else None
        reports.append((report.model_copy(update={"review": review}), key))
    return reports


def _latest_report(
    connection: duckdb.DuckDBPyConnection, snapshot_id: str
) -> tuple[Report, str] | None:
    return next(iter(_reports(connection, snapshot_id)), None)


def _stale_report() -> InsightOpsError:
    return InsightOpsError(
        ErrorCode.REPORT_STALE,
        "This report is no longer the latest, or its results have changed.",
        "Open Reports again and use the newest draft.",
    )


def _current_report(
    connection: duckdb.DuckDBPyConnection, evaluation: Evaluation, report_id: str, basis_key: str
) -> Report:
    row = first_row(connection, "SELECT snapshot_id FROM reports WHERE report_id = ?", [report_id])
    if not row:
        raise InsightOpsError(
            ErrorCode.REPORT_NOT_FOUND, "That report does not exist.", "Open Reports again."
        )
    _require_current(connection, evaluation, row[0])
    report, key = _latest_report(connection, row[0])
    if report.report_id != report_id or key != basis_key:
        raise _stale_report()
    if report.scope_id:
        active = _active_scope(connection, report.run_id)
        if active is None or active.scope_id != report.scope_id:
            raise _stale_report()
    return report


def _run_key(mapping: Mapping, controls: ControlSet | None) -> list[str]:
    return [
        mapping.snapshot_id,
        mapping.mapping_id,
        controls.control_set_id if controls else "",
        POLICY_VERSION,
        METRIC_VERSION,
        WHOLE_FILE,
    ]


def _insert_run(
    connection: duckdb.DuckDBPyConnection,
    mapping: Mapping,
    controls: ControlSet | None,
    execution_state: str,
    status: TrustStatus | None,
    reason: str,
) -> str:
    key = _run_key(mapping, controls)
    # Only a failed attempt can still be here, and this attempt replaces it.
    connection.execute(f"DELETE FROM runs WHERE {_RUN_KEY}", key)
    previous = first_row(
        connection,
        "SELECT r.run_id FROM runs r JOIN snapshots s USING (snapshot_id) "
        "WHERE r.execution_state = 'completed' AND s.dataset_id = "
        "(SELECT dataset_id FROM snapshots WHERE snapshot_id = ?) "
        "ORDER BY r.created_at DESC LIMIT 1",
        [mapping.snapshot_id],
    )
    run_id = new_id()
    connection.execute(
        "INSERT INTO runs VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            run_id,
            *key,
            previous[0] if previous else None,
            execution_state,
            status.value if status else None,
            reason,
            datetime.now(UTC),
        ],
    )
    return run_id


def _find_run(
    connection: duckdb.DuckDBPyConnection, mapping: Mapping, controls: ControlSet | None
) -> Evaluation | None:
    row = first_row(
        connection,
        "SELECT run_id, predecessor_run_id, status, reason FROM runs "
        f"WHERE execution_state = 'completed' AND {_RUN_KEY}",
        _run_key(mapping, controls),
    )
    if not row:
        return None
    checks = connection.execute(
        "SELECT check_json FROM run_checks WHERE run_id = ? ORDER BY position", [row[0]]
    ).fetchall()
    metrics = connection.execute(
        "SELECT metric_json FROM run_metrics WHERE run_id = ? ORDER BY position", [row[0]]
    ).fetchall()
    return Evaluation(
        assessment=Assessment(
            status=TrustStatus(row[2]),
            reason=row[3],
            checks=tuple(Check.model_validate_json(c) for (c,) in checks),
            metrics=tuple(Metric.model_validate_json(m) for (m,) in metrics),
        ),
        run_id=row[0],
        predecessor_run_id=row[1],
        mapping=mapping,
        control_set=controls,
    )


def first_row(connection: duckdb.DuckDBPyConnection, sql: str, parameters: Any) -> tuple | None:
    """Read the whole result: DuckDB refuses new work while one is partly fetched."""
    rows = connection.execute(sql, parameters).fetchall()
    return rows[0] if rows else None


def records(
    connection: duckdb.DuckDBPyConnection, sql: str, parameters: list[Any]
) -> list[dict[str, Any]]:
    cursor = connection.execute(sql, parameters)
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]


def _snapshot(record: dict[str, Any]) -> Snapshot:
    return Snapshot(
        **record
        | {"sheet_name": record["sheet_name"] or None, "file_type": FileType(record["file_type"])}
    )
