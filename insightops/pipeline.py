"""The single coordinator shared by the interface and the command line.

Parsing and profiling run without the store lock. Only reads and writes hold it.
"""

from __future__ import annotations

import hashlib
import logging
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from functools import wraps
from pathlib import Path
from typing import Any

import pandas as pd

from .ai.analyst import Context
from .ai.mapping_assistant import suggest_with_model
from .ai.provider import LocalModel, ModelSettings, ModelUnavailable, model_from
from .analysis import (
    Dataset,
    analyse,
    build_dataset,
    check_scope,
    date_problem,
    default_periods,
    describe_scope,
    result_id,
)
from .config import PREVIEW_ROWS, Settings
from .configuration import (
    SavedConfiguration,
    build_configuration,
    current_rules,
    load_configuration,
)
from .contracts import (
    AnalysisRequest,
    AnalysisResult,
    Answer,
    Blocker,
    Column,
    ControlSet,
    DatasetSummary,
    Dimension,
    Evaluation,
    Filter,
    ImportOutcome,
    Intent,
    Mapping,
    MappingPreview,
    MappingSpec,
    MappingStart,
    Period,
    Profile,
    Report,
    Review,
    RowSet,
    RunSummary,
    Scope,
    Snapshot,
    SnapshotView,
    SourceInfo,
    SuggestionSet,
    TrustStatus,
)
from .controls import (
    CONTROL_HEADINGS,
    STORE_HEADINGS,
    Controls,
    clean_roster,
    open_stores_by_date,
    parse_control_file,
)
from .conversation import answer_choice, answer_question
from .demos import DEMO_ROSTER, DEMOS, STORES_FILE, demo_controls, read_fixture
from .errors import ErrorCode, InsightOpsError
from .ingest import ROW_COLUMN, inspect_source, parse_source
from .jobs import Job, JobException, JobStore, Trigger
from .mapping import mapping_errors, require_valid, starting_spec, suggest_by_rules, tidy_spec
from .metrics import NET_SALES, ORDER_COUNT
from .profile import PROFILE_VERSION, profile_table, rows_for_finding
from .quality import assess, pending, preview
from .reports import (
    REPORT_VERSION,
    ReportInput,
    build_exception_log,
    build_report,
    report_title,
)
from .saved_runs import JobReport, SavedRunner
from .storage import Store
from .text import BUSINESS_ZONE, esc_document, local_time

logger = logging.getLogger(__name__)


class _View(threading.local):
    """What one action or one screen has already read in this thread."""

    def __init__(self) -> None:
        self.depth = 0
        self.evaluations: dict[str, Evaluation] = {}
        self.scopes: dict[str, Scope | None] = {}
        self.profiles: dict[str, Profile] = {}
        self.drafts = True

    def clear(self) -> None:
        self.evaluations.clear()
        self.scopes.clear()
        self.profiles.clear()


def _in_one_view(method: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(method)
    def run(self: Coordinator, *args: Any, **kwargs: Any) -> Any:
        with self.one_view():
            return method(self, *args, **kwargs)

    return run


class Coordinator:
    def __init__(
        self,
        settings: Settings,
        model: LocalModel | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._store = Store(settings)
        self._jobs = JobStore(self._store)
        self._model = model or model_from(ModelSettings.from_env())
        self._clock = clock
        self._threshold = settings.decline_percent
        # The last typed dataset. A run never changes, so its ID is a safe key.
        self._typed: Dataset | None = None
        self._warming = False
        self._view = _View()

    @contextmanager
    def one_view(self) -> Iterator[None]:
        """Read the current run once, so everything inside agrees and the store opens less often.

        This never saves outdated work: every write checks again that its run is still current.
        """
        self._view.depth += 1
        try:
            yield
        finally:
            self._view.depth -= 1
            if not self._view.depth:
                self._view.clear()

    def inspect_source(self, filename: str, data: bytes) -> SourceInfo:
        return inspect_source(filename, data)

    def import_source(
        self, filename: str, data: bytes, *, sheet: str | None = None, dataset_id: str | None = None
    ) -> ImportOutcome:
        """Import a new dataset, or a revision when dataset_id is given."""
        return self._import(filename, data, sheet, origin="upload", dataset_id=dataset_id)

    def import_demo(self, key: str) -> ImportOutcome:
        case = DEMOS.get(key)
        if case is None:
            raise InsightOpsError(
                ErrorCode.DEMO_NOT_FOUND, "That example does not exist.", "Choose a listed example."
            )
        if case.follows:
            self.import_demo(case.follows)
        return self._import(
            case.filename,
            case.read(),
            case.sheet,
            origin="demo",
            dataset_id=case.dataset_id,
            create_dataset=True,
            dataset_name=case.dataset_name,
        )

    def _import(
        self,
        filename: str,
        data: bytes,
        sheet: str | None,
        *,
        origin: str,
        dataset_id: str | None,
        create_dataset: bool = False,
        dataset_name: str | None = None,
    ) -> ImportOutcome:
        info = inspect_source(filename, data)
        found = self._store.find_snapshot(info.fingerprint, sheet, origin, dataset_id)
        if found:
            return ImportOutcome(view=self.open_snapshot(found), created=False)
        table = parse_source(info, data, sheet)
        profile = profile_table(table)
        self._store.save_raw(info, data)
        snapshot_id, created = self._store.add_snapshot(
            info,
            sheet,
            table,
            profile,
            origin=origin,
            dataset_name=dataset_name or info.filename,
            dataset_id=dataset_id,
            create_dataset=create_dataset,
        )
        return ImportOutcome(view=self.open_snapshot(snapshot_id), created=created)

    def profile_snapshot(self, snapshot_id: str) -> Profile:
        """Return the stored profile, rebuilding it if the profiling rules have changed."""
        if known := self._view.profiles.get(snapshot_id):
            return known
        profile = self._store.get_profile(snapshot_id, PROFILE_VERSION)
        if profile is None:
            profile = profile_table(self._store.load_table(snapshot_id))
            self._store.save_profile(snapshot_id, profile)
        if self._view.depth:
            self._view.profiles[snapshot_id] = profile
        return profile

    @_in_one_view
    def open_snapshot(self, snapshot_id: str) -> SnapshotView:
        snapshot = self._store.get_snapshot(snapshot_id)
        self._store.read_raw(snapshot.content_fingerprint)
        head = self._store.load_table(snapshot_id, limit=PREVIEW_ROWS)
        return SnapshotView(
            snapshot=snapshot,
            profile=self.profile_snapshot(snapshot_id),
            preview=_row_set(head.columns, head.frame, snapshot.row_count),
            evaluation=self.evaluate(snapshot_id),
        )

    # --- Mapping --------------------------------------------------------------------

    def suggest_mapping(self, snapshot_id: str) -> SuggestionSet:
        """Ask the local model once. The store is not locked while it thinks."""
        found = suggest_with_model(self.profile_snapshot(snapshot_id), self._model)
        self._store.add_trace(snapshot_id, "mapping", found)
        return found

    def start_mapping(self, snapshot_id: str) -> MappingStart:
        """Begin from the confirmed mapping, the previous revision's, or suggestions."""
        profile = self.profile_snapshot(snapshot_id)
        suggestions = self._store.latest_suggestions(snapshot_id) or suggest_by_rules(profile)
        active = self._store.get_mapping(snapshot_id)
        origin, spec = "suggested", starting_spec(profile, suggestions)
        if active:
            origin, spec = "confirmed", active.spec
        elif earlier := self._previous_mapping(snapshot_id, profile):
            origin, spec = "previous_revision", earlier
        return MappingStart(
            origin=origin,
            spec=spec,
            suggestions=suggestions,
            active_revision=active.revision if active else 0,
        )

    def suggested_spec(self, snapshot_id: str) -> MappingSpec:
        """What Reset returns to."""
        profile = self.profile_snapshot(snapshot_id)
        suggestions = self._store.latest_suggestions(snapshot_id) or suggest_by_rules(profile)
        return starting_spec(profile, suggestions)

    def _previous_mapping(self, snapshot_id: str, profile: Profile) -> MappingSpec | None:
        """Offer the earlier answers only if every column still has the same name and type."""
        previous = self._store.get_snapshot(snapshot_id).predecessor_snapshot_id
        mapping = self._store.get_mapping(previous) if previous else None
        if mapping is None:
            return None
        before = self.profile_snapshot(previous)
        same = [(c.column_id, c.heading, c.candidate_type) for c in before.columns] == [
            (c.column_id, c.heading, c.candidate_type) for c in profile.columns
        ]
        # Equal amounts must be checked again, because the rows are different.
        return mapping.spec.model_copy(update={"repeats_checked": False}) if same else None

    def preview_mapping(self, snapshot_id: str, spec: MappingSpec) -> MappingPreview:
        """Consequences of a mapping before it is confirmed."""
        spec = tidy_spec(spec)
        warnings, metrics = preview(self._store.load_table(snapshot_id).frame, spec)
        return MappingPreview(
            errors=mapping_errors(spec, self.profile_snapshot(snapshot_id)),
            warnings=warnings,
            metrics=metrics,
        )

    def confirm_mapping(
        self, snapshot_id: str, spec: MappingSpec, *, expected_revision: int
    ) -> Mapping:
        spec = tidy_spec(spec)
        require_valid(spec, self.profile_snapshot(snapshot_id))
        self._view.clear()
        return self._store.add_mapping(snapshot_id, spec, expected_revision)

    # --- Controls and trust -----------------------------------------------------------

    def add_controls(
        self,
        dataset_id: str,
        stores: tuple[str, bytes],
        controls: tuple[str, bytes],
        roster: list[str],
    ) -> ControlSet:
        """Attach independent controls. From then on this dataset must satisfy them."""
        expected_stores = clean_roster(roster)
        infos = []
        for (name, data), headings in ((stores, STORE_HEADINGS), (controls, CONTROL_HEADINGS)):
            parse_control_file(name, data, headings)
            info = inspect_source(name, data)
            self._store.save_raw(info, data)
            infos.append(info)
        self._view.clear()
        return self._store.add_control_set(dataset_id, *infos, expected_stores)

    def add_demo_controls(self, dataset_id: str) -> ControlSet:
        name = demo_controls(dataset_id)
        if name is None:
            raise InsightOpsError(
                ErrorCode.DEMO_NOT_FOUND,
                "This example has no control files.",
                "Open one of the sales examples.",
            )
        return self.add_controls(
            dataset_id,
            (STORES_FILE, read_fixture(STORES_FILE)),
            (name, read_fixture(name)),
            list(DEMO_ROSTER),
        )

    def _load_controls(self, chosen: ControlSet | None) -> Controls | None:
        """None also when stored control files are lost or altered, which the policy holds."""
        if chosen is None:
            return None
        try:
            stores = self._store.read_raw(chosen.stores_fingerprint)
            expected = self._store.read_raw(chosen.controls_fingerprint)
        except InsightOpsError:
            return None
        return Controls(
            stores=parse_control_file(chosen.stores_filename, stores, STORE_HEADINGS),
            expected=parse_control_file(chosen.controls_filename, expected, CONTROL_HEADINGS),
            roster=chosen.roster,
        )

    def evaluate(self, snapshot_id: str) -> Evaluation:
        """Return the run for the active mapping and controls, calculating it if needed."""
        if known := self._view.evaluations.get(snapshot_id):
            return known
        found = self._evaluate(snapshot_id)
        if self._view.depth:
            self._view.evaluations[snapshot_id] = found
        return found

    def _evaluate(self, snapshot_id: str) -> Evaluation:
        for _ in range(3):
            mapping, chosen, run = self._store.current_evaluation(snapshot_id)
            if mapping is None:
                return Evaluation(assessment=pending(chosen is not None), control_set=chosen)
            controls = self._load_controls(chosen)
            missing = chosen is not None and controls is None
            if run and not missing:
                return run
            frame = self._store.load_table(snapshot_id).frame
            try:
                found = assess(frame, mapping.spec, controls, controls_required=chosen is not None)
            except Exception as cause:
                logger.exception("Calculation failed")
                self._store.save_failed_run(mapping, chosen)
                raise InsightOpsError(
                    ErrorCode.RUN_FAILED,
                    "The checks could not be completed, so no result is shown.",
                    "Reopen the snapshot to try again. The terminal has the details.",
                ) from cause
            if missing:  # Not saved, so restoring the files is enough to recover.
                return Evaluation(assessment=found, mapping=mapping, control_set=chosen)
            if saved := self._store.save_run(mapping, chosen, found):
                self._draft_automatically(snapshot_id)
                return saved
        raise InsightOpsError(
            ErrorCode.STORE_BUSY,
            "The mapping or controls keep changing in another window.",
            "Wait a moment and reload the page.",
        )

    def _draft_automatically(self, snapshot_id: str) -> None:
        """Every new run gets a draft. A problem here must not hide the run itself."""
        if not self._view.drafts:
            return
        try:
            self.current_report(snapshot_id)
        except InsightOpsError:
            logger.exception("The automatic draft was not written. Reports will try again")

    def list_runs(self) -> tuple[RunSummary, ...]:
        return self._store.list_runs()

    # --- Periods, filters and results ---------------------------------------------------

    def _released(self, snapshot_id: str) -> Evaluation:
        """The current run, if policy lets business figures out."""
        evaluation = self.evaluate(snapshot_id)
        status = evaluation.assessment.status
        if status in (TrustStatus.HELD, TrustStatus.PROFILE_ONLY):
            raise InsightOpsError(
                ErrorCode.RESULT_WITHHELD,
                f"This file is {status.value}, so business figures are not shown.",
                "Overview lists what must be fixed or confirmed first.",
            )
        return evaluation

    def _dataset(self, snapshot_id: str, evaluation: Evaluation) -> Dataset:
        typed = self._typed
        if typed is None or typed.run_id != evaluation.run_id:
            controls = self._load_controls(evaluation.control_set)
            table = self._store.load_table(snapshot_id)
            typed = build_dataset(
                table.frame,
                table.columns,
                evaluation,
                open_stores_by_date(controls) if controls else None,
                self._threshold,
            )
            self._typed = typed
        return typed

    @_in_one_view
    def dimensions(self, snapshot_id: str) -> tuple[Dimension, ...]:
        return self._dataset(snapshot_id, self._released(snapshot_id)).dimensions

    @_in_one_view
    def group_values(self, snapshot_id: str, column_id: str) -> tuple[str | None, ...]:
        return self._dataset(snapshot_id, self._released(snapshot_id)).distinct(column_id)

    @_in_one_view
    def period_options(
        self, snapshot_id: str
    ) -> tuple[tuple[date, ...], tuple[Period, Period] | None, Blocker | None]:
        """Dates in the file, the usual comparison if it has one, and why dates cannot be used."""
        data = self._dataset(snapshot_id, self._released(snapshot_id))
        today = self._clock().astimezone(BUSINESS_ZONE).date()
        return data.observed_dates, default_periods(data, today), date_problem(data)

    @_in_one_view
    def get_scope(self, snapshot_id: str) -> Scope | None:
        """The confirmed periods and filters. Controls that passed confirm the usual ones."""
        evaluation = self._released(snapshot_id)
        if snapshot_id in self._view.scopes:
            return self._view.scopes[snapshot_id]
        scope = self._store.get_scope(evaluation.run_id)
        if scope is None and evaluation.assessment.status is TrustStatus.RECONCILED:
            _, usual, _ = self.period_options(snapshot_id)
            if usual:
                scope = self._store.add_scope(evaluation, *usual, (), "controls")
        if self._view.depth:
            self._view.scopes[snapshot_id] = scope
        return scope

    @_in_one_view
    def set_scope(
        self,
        snapshot_id: str,
        current: Period | None,
        prior: Period | None,
        filters: tuple[Filter, ...] = (),
        *,
        confirmed_by: str = "analyst",
    ) -> Scope:
        """Confirm periods and filters, and write a new draft report for them."""
        evaluation = self._released(snapshot_id)
        filters = tuple(sorted(filters, key=lambda f: f.column_id))
        check_scope(self._dataset(snapshot_id, evaluation), current, prior, filters)
        scope = self._store.add_scope(evaluation, current, prior, filters, confirmed_by)
        self._view.scopes[snapshot_id] = scope
        self._draft_automatically(snapshot_id)
        return scope

    @_in_one_view
    def analyse(
        self, snapshot_id: str, requests: tuple[AnalysisRequest, ...]
    ) -> tuple[AnalysisResult, ...]:
        """Return stored results, calculating and saving only the missing ones."""
        evaluation = self._released(snapshot_id)
        ids = [result_id(evaluation.run_id, self._threshold, r) for r in requests]
        known = self._store.get_results(evaluation.run_id, ids)
        missing = [r for i, r in zip(ids, requests, strict=True) if i not in known]
        if missing:
            data = self._dataset(snapshot_id, evaluation)
            try:
                made = [analyse(data, request) for request in missing]
            except InsightOpsError:
                raise
            except Exception as cause:
                logger.exception("Analysis failed")
                raise InsightOpsError(
                    ErrorCode.RUN_FAILED,
                    "The analysis could not be completed, so no result is shown.",
                    "Try again. The terminal has the details.",
                ) from cause
            self._store.save_results(evaluation, made)
            known |= {r.result_id: r for r in made}
        return tuple(known[i] for i in ids)

    # --- Conversation -------------------------------------------------------------------

    def warm_model(self) -> None:
        """Load the local model in the background, so the first question does not wait for it."""
        if self._warming or not hasattr(self._model, "warm_up"):
            return
        self._warming = True

        def work() -> None:
            try:
                self._model.warm_up()
            except ModelUnavailable as problem:
                logger.info("The local model is not ready: %s", problem)
            finally:
                self._warming = False

        threading.Thread(target=work, daemon=True, name="warm-model").start()

    def conversation(self, snapshot_id: str) -> tuple[Answer, ...]:
        """Answers for the current run only, so files and mappings never share one."""
        run_id = self._askable(snapshot_id).run_id
        return self._store.list_answers(run_id)

    def _askable(self, snapshot_id: str) -> Evaluation:
        evaluation = self.evaluate(snapshot_id)
        if evaluation.assessment.status is TrustStatus.HELD or evaluation.run_id is None:
            raise InsightOpsError(
                ErrorCode.RESULT_WITHHELD,
                "Questions are not available for this file yet.",
                "Confirm the mapping and resolve any failed checks first.",
            )
        return evaluation

    @_in_one_view
    def ask(self, snapshot_id: str, question: str) -> Answer:
        """Answer one question. The store is not locked while the model thinks."""
        evaluation = self._askable(snapshot_id)
        answer = answer_question(
            question,
            self._context(snapshot_id, evaluation),
            self._model,
            lambda requests: self.analyse(snapshot_id, requests),
            self.profile_snapshot(snapshot_id),
            evaluation.run_id,
        )
        self._store.add_answer(evaluation, answer)
        if answer.provider:
            self._store.add_trace(snapshot_id, "chat", answer)
        return answer

    @_in_one_view
    def ask_directly(
        self, snapshot_id: str, intent: Intent, metric: str | None, dimension: str | None
    ) -> Answer:
        """The manual selectors: the same calculations without a model."""
        evaluation = self._askable(snapshot_id)
        request, title = None, "Profile of the file"
        if intent is not Intent.PROFILE:
            context = self._context(snapshot_id, evaluation)
            scope = context.scope
            dated = scope is not None and intent in (Intent.COMPARISON, Intent.BREAKDOWN)
            request = AnalysisRequest(
                intent=intent,
                metric=metric or "",
                dimension=dimension if intent is Intent.BREAKDOWN else None,
                current=scope.current if dated else None,
                prior=scope.prior if dated else None,
                filters=scope.filters if scope else (),
            )
            name = context.metrics[metric].name if metric in context.metrics else "Figure"
            title = f"{name}: {intent.value}"
            if request.dimension:
                heading = {d.column_id: d.heading for d in context.dimensions}
                title += f" by {heading.get(dimension, 'group')}"
        answer = answer_choice(
            request,
            title,
            lambda requests: self.analyse(snapshot_id, requests),
            self.profile_snapshot(snapshot_id),
            evaluation.run_id,
        )
        self._store.add_answer(evaluation, answer)
        return answer

    def _context(self, snapshot_id: str, evaluation: Evaluation) -> Context:
        metrics = {m.metric_id: m for m in evaluation.assessment.metrics}
        if evaluation.assessment.status is TrustStatus.PROFILE_ONLY:
            return Context(metrics=metrics, dimensions=(), values=lambda _: ())
        data = self._dataset(snapshot_id, evaluation)
        answered = [a for a in self._store.list_answers(evaluation.run_id) if a.requests]
        return Context(
            metrics=metrics,
            dimensions=data.dimensions,
            values=data.distinct,
            scope=self.get_scope(snapshot_id),
            previous=answered[-1].requests[0] if answered else None,
        )

    # --- Reports ------------------------------------------------------------------------

    def _report_basis(self, evaluation: Evaluation, scope: Scope | None) -> str:
        """Identifies the results a report describes. Any change makes the report outdated."""
        found = evaluation.assessment
        parts = (
            evaluation.run_id or f"{found.status}|{found.reason}",
            scope.scope_id if scope else "",
            REPORT_VERSION,
            PROFILE_VERSION,
            str(self._threshold),
        )
        return hashlib.sha256("|".join(parts).encode()).hexdigest()

    def _report_state(self, snapshot_id: str) -> tuple[Evaluation, Scope | None, str]:
        evaluation = self.evaluate(snapshot_id)
        held = (TrustStatus.HELD, TrustStatus.PROFILE_ONLY)
        released = evaluation.assessment.status not in held
        scope = self.get_scope(snapshot_id) if released else None
        return evaluation, scope, self._report_basis(evaluation, scope)

    @_in_one_view
    def current_report(self, snapshot_id: str) -> Report:
        """The newest report for the current results, drafting one if they have changed."""
        for attempt in range(3):
            evaluation, scope, basis = self._report_state(snapshot_id)
            latest = self._store.latest_report(snapshot_id)
            if latest and latest[1] == basis:
                return latest[0]
            # Findings from the same run stay valid. Those from another run do not.
            keep = latest and evaluation.run_id and latest[0].run_id == evaluation.run_id
            answers = latest[0].answer_ids if keep else ()
            revision = latest[0].revision if latest else 0
            try:
                return self._draft(snapshot_id, evaluation, scope, basis, revision, answers, "")
            except InsightOpsError as problem:
                # Another process may have written this very draft a moment ago.
                if attempt == 2 or problem.code is not ErrorCode.REPORT_STALE:
                    raise
                self._view.clear()
        raise AssertionError("unreachable")

    def list_reports(self, snapshot_id: str) -> tuple[Report, ...]:
        return self._store.list_reports(snapshot_id)

    def _draft(
        self,
        snapshot_id: str,
        evaluation: Evaluation,
        scope: Scope | None,
        basis: str,
        expected_revision: int,
        answer_ids: tuple[str, ...],
        note: str,
    ) -> Report:
        source = self._report_input(snapshot_id, evaluation, scope, answer_ids, note)
        markdown = build_report(source)
        now = self._clock()

        def build(report_id: str, revision: int, previous: str | None) -> Report:
            return Report(
                report_id=report_id,
                snapshot_id=snapshot_id,
                run_id=evaluation.run_id or "",
                scope_id=scope.scope_id if scope else "",
                revision=revision,
                predecessor_report_id=previous,
                title=report_title(source.snapshot),
                status=evaluation.assessment.status,
                markdown=markdown,
                answer_ids=answer_ids,
                note=note,
                created_at=now,
            )

        return self._store.add_report(evaluation, snapshot_id, basis, expected_revision, build)

    def _report_input(
        self,
        snapshot_id: str,
        evaluation: Evaluation,
        scope: Scope | None,
        answer_ids: tuple[str, ...],
        note: str,
    ) -> ReportInput:
        source = ReportInput(
            snapshot=self._store.get_snapshot(snapshot_id),
            profile=self.profile_snapshot(snapshot_id),
            evaluation=evaluation,
            dates="Not confirmed",
            note=note,
        )
        if evaluation.assessment.status in (TrustStatus.HELD, TrustStatus.PROFILE_ONLY):
            return source
        data = self._dataset(snapshot_id, evaluation)
        results = self.analyse(snapshot_id, self.report_requests(snapshot_id))
        added = [
            a for a in self._store.list_answers(evaluation.run_id) if a.answer_id in answer_ids
        ]
        answers = tuple((a, self.analyse(snapshot_id, a.requests)) for a in added)
        dates = "Not confirmed"
        if scope and scope.current:
            dates = f"{scope.current.text} compared with {scope.prior.text}"
        elif data.observed_dates:
            seen = Period(start=data.observed_dates[0], end=data.observed_dates[-1])
            dates = f"{seen.text} (dates observed in the file)"
        return ReportInput(
            snapshot=source.snapshot,
            profile=source.profile,
            evaluation=evaluation,
            dates=dates,
            scope=scope,
            results=results,
            answers=answers,
            note=note,
        )

    @_in_one_view
    def report_requests(
        self, snapshot_id: str, metric: str | None = None
    ) -> tuple[AnalysisRequest, ...]:
        """The standard analyses for the confirmed scope, for one figure or all of them."""
        evaluation = self._released(snapshot_id)
        data = self._dataset(snapshot_id, evaluation)
        scope = self.get_scope(snapshot_id)
        available = [m.metric_id for m in evaluation.assessment.metrics if m.available]
        current = scope.current if scope else None
        prior = scope.prior if scope else None
        filters = scope.filters if scope else ()
        requests = []
        for name in available if metric is None else [metric]:
            base = {"metric": name, "filters": filters}
            if current:
                requests.append(
                    AnalysisRequest(intent=Intent.COMPARISON, current=current, prior=prior, **base)
                )
            elif filters:
                requests.append(AnalysisRequest(intent=Intent.SUMMARY, **base))
            if data.observed_dates and date_problem(data) is None:
                requests.append(AnalysisRequest(intent=Intent.TREND, **base))
            wide = metric is not None or name == NET_SALES or NET_SALES not in available
            if wide and name != ORDER_COUNT:
                shown = data.dimensions if metric is not None else data.dimensions[:2]
                requests += [
                    AnalysisRequest(
                        intent=Intent.BREAKDOWN,
                        dimension=d.column_id,
                        current=current,
                        prior=prior,
                        **base,
                    )
                    for d in shown
                ]
        return tuple(requests)

    @_in_one_view
    def scope_text(self, snapshot_id: str) -> str:
        data = self._dataset(snapshot_id, self._released(snapshot_id))
        scope = self.get_scope(snapshot_id)
        request = AnalysisRequest(
            intent=Intent.SUMMARY,
            metric="",
            current=scope.current if scope else None,
            prior=scope.prior if scope else None,
            filters=scope.filters if scope else (),
        )
        return describe_scope(data, request)

    @_in_one_view
    def add_finding(self, snapshot_id: str, answer_id: str) -> Report:
        """Put a supported answer into a new draft."""
        latest = self.current_report(snapshot_id)
        known = {a.answer_id: a for a in self.conversation(snapshot_id)}
        answer = known.get(answer_id)
        if answer is None or answer.outcome != "answered" or not answer.requests:
            raise InsightOpsError(
                ErrorCode.ANSWER_NOT_FOUND,
                "That finding does not belong to the current results.",
                "Ask the question again, then add the new answer.",
            )
        if answer_id in latest.answer_ids:
            return latest
        evaluation, scope, basis = self._report_state(snapshot_id)
        return self._draft(
            snapshot_id,
            evaluation,
            scope,
            basis,
            latest.revision,
            (*latest.answer_ids, answer_id),
            latest.note,
        )

    @_in_one_view
    def revise_report(self, snapshot_id: str, report_id: str, note: str) -> Report:
        """Write a new draft after a decision. The decided report is kept unchanged."""
        note = " ".join(note.split())
        latest = self.current_report(snapshot_id)
        if latest.report_id != report_id:
            raise InsightOpsError(
                ErrorCode.REPORT_STALE,
                "This report is no longer the latest.",
                "Open Reports again and use the newest draft.",
            )
        if len(note) > 1000:
            raise InsightOpsError(
                ErrorCode.REVIEW_INVALID, "The note is too long.", "Use at most 1,000 characters."
            )
        evaluation, scope, basis = self._report_state(snapshot_id)
        return self._draft(
            snapshot_id, evaluation, scope, basis, latest.revision, latest.answer_ids, note
        )

    @_in_one_view
    def review_report(
        self, snapshot_id: str, report_id: str, decision: str, reviewer: str, reason: str = ""
    ) -> Report:
        """Approve or return the latest draft. Reviewer names only simulate roles here."""
        reviewer, reason = " ".join(reviewer.split()), " ".join(reason.split())
        problem = None
        if decision not in ("approved", "returned"):
            problem = "Choose to approve or return the report."
        elif not reviewer or len(reviewer) > 60:
            problem = "Enter the reviewer's name, up to 60 characters."
        elif decision == "returned" and not reason:
            problem = "Say why the report is returned."
        elif len(reason) > 1000:
            problem = "Use at most 1,000 characters for the reason."
        if problem:
            raise InsightOpsError(ErrorCode.REVIEW_INVALID, "The review is not complete.", problem)
        evaluation, _, basis = self._report_state(snapshot_id)
        if decision == "approved" and evaluation.assessment.status is TrustStatus.HELD:
            raise InsightOpsError(
                ErrorCode.NOT_APPROVED,
                "A held file cannot have an approved report.",
                "Resolve the failed checks. The exception log can be downloaded separately.",
            )
        review = Review(
            decision=decision, reviewer=reviewer, reason=reason, decided_at=self._clock()
        )
        return self._store.add_review(evaluation, report_id, basis, review)

    @_in_one_view
    def export_report(self, snapshot_id: str, report_id: str, *, record: bool = True) -> str:
        """Recheck everything the approval rested on, then return the Markdown."""
        evaluation, _, basis = self._report_state(snapshot_id)
        report = self._store.add_export(evaluation, report_id, basis, record=record)
        review = report.review
        return (
            f"{report.markdown}\n---\n\nReport revision {report.revision}, approved by "
            f"{esc_document(review.reviewer)} on {local_time(review.decided_at)}. Reviewer names "
            "are labels on one computer, not verified identities.\n"
        )

    def exception_log(self, snapshot_id: str) -> str:
        evaluation = self.evaluate(snapshot_id)
        if evaluation.assessment.status is not TrustStatus.HELD:
            raise InsightOpsError(
                ErrorCode.REPORT_NOT_FOUND,
                "Only a held file has an exception log.",
                "Use Reports for this file.",
            )
        return build_exception_log(
            ReportInput(
                snapshot=self._store.get_snapshot(snapshot_id),
                profile=self.profile_snapshot(snapshot_id),
                evaluation=evaluation,
                dates="Not confirmed",
            )
        )

    def affected_rows(self, snapshot_id: str, finding_id: str, limit: int = 200) -> RowSet:
        table = self._store.load_table(snapshot_id)
        rows = rows_for_finding(table.frame, finding_id, table.notices)
        return _row_set(table.columns, rows.head(limit), len(rows))

    def list_history(self) -> tuple[Snapshot, ...]:
        return self._store.list_snapshots()

    def list_datasets(self) -> tuple[DatasetSummary, ...]:
        """Uploaded datasets that can receive a corrected revision."""
        return tuple(d for d in self._store.list_datasets() if d.origin == "upload")

    # --- Saved configurations and repeated runs -------------------------------------------

    def save_configuration(
        self,
        snapshot_id: str,
        *,
        name: str,
        folder: str,
        file_pattern: str,
        ready: str,
        dates_complete: bool,
        control_patterns: tuple[str, str] | None = None,
    ) -> SavedConfiguration:
        """Save what was confirmed for this file, to reuse it on later ones."""
        config = build_configuration(
            name=name,
            folder=folder,
            file_pattern=file_pattern,
            ready=ready,
            dates_complete=dates_complete,
            control_patterns=control_patterns,
            snapshot=self._store.get_snapshot(snapshot_id),
            profile=self.profile_snapshot(snapshot_id),
            evaluation=self.evaluate(snapshot_id),
            rules=current_rules(self._threshold),
        )
        return self._jobs.save(config, self._clock())

    def list_configurations(self) -> tuple[SavedConfiguration, ...]:
        return self._jobs.configurations()

    def find_configuration(self, name: str) -> SavedConfiguration:
        wanted = " ".join(name.split()).casefold()
        found = [s for s in self._jobs.configurations() if s.config.name.casefold() == wanted]
        if not found:
            raise InsightOpsError(
                ErrorCode.CONFIG_NOT_FOUND,
                "No configuration has that name.",
                "Use the path of a configuration file, or a name listed on Saved runs.",
            )
        return found[0]

    def run_saved(
        self,
        source: Path | str,
        business_date: date | None = None,
        *,
        trigger: Trigger = "manual",
    ) -> JobReport:
        """Process one date from a configuration file or a saved name. Yesterday by default."""
        if isinstance(source, Path):
            saved = self._jobs.save(load_configuration(source), self._clock())
        else:
            saved = self.find_configuration(source)
        runner = SavedRunner(self, self._jobs, self._clock, self._threshold)
        return runner.run(saved, business_date, trigger)

    def list_jobs(self, config_id: str | None = None) -> tuple[Job, ...]:
        return self._jobs.jobs(config_id)

    def list_exceptions(self, *, open_only: bool = True) -> tuple[JobException, ...]:
        return self._jobs.exceptions(open_only=open_only)

    def import_dated(
        self, filename: str, data: bytes, sheet: str | None, dataset_id: str, dataset_name: str
    ) -> str:
        """Import a dated file. A changed file becomes the next revision of its own date."""
        outcome = self._import(
            filename,
            data,
            sheet,
            origin="upload",
            dataset_id=dataset_id,
            create_dataset=True,
            dataset_name=dataset_name,
        )
        return outcome.view.snapshot.snapshot_id

    def active_mapping(self, snapshot_id: str) -> Mapping | None:
        return self._store.get_mapping(snapshot_id)

    def source_rows(self, snapshot_id: str) -> pd.DataFrame:
        return self._store.load_table(snapshot_id).frame

    def covers(self, snapshot_id: str, day: date) -> bool:
        """Whether the file has rows for a date, or its passed controls account for it."""
        data = self._dataset(snapshot_id, self._released(snapshot_id))
        return day in data.observed_dates or (data.calendar is not None and day in data.calendar)

    @contextmanager
    def without_drafts(self) -> Iterator[None]:
        """Hold back automatic drafts while the periods are still being set."""
        self._view.drafts = False
        try:
            yield
        finally:
            self._view.drafts = True

    # --- Example data ---------------------------------------------------------------------

    def list_examples(self) -> tuple[DatasetSummary, ...]:
        return tuple(d for d in self._store.list_datasets() if d.origin == "demo")

    def delete_example(self, dataset_id: str) -> None:
        """Delete an example and everything made from it. Exported files are not touched."""
        self._view.clear()
        self._store.delete_dataset(dataset_id)
        self._typed = None


def _row_set(columns: tuple[Column, ...], frame: pd.DataFrame, total: int) -> RowSet:
    numbers = frame[ROW_COLUMN].tolist()
    values = frame[[c.column_id for c in columns]].itertuples(index=False, name=None)
    return RowSet(
        headings=tuple(c.heading for c in columns),
        rows=tuple(zip(numbers, values, strict=True)),
        total=total,
    )
