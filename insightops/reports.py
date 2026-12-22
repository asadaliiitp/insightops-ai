"""Write a report from stored results. No model is involved and nothing is recalculated."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field

from .analysis import NOT_COVERED, RECONCILED, UNVERIFIED, combined_facts, profile_facts
from .contracts import (
    AnalysisResult,
    Answer,
    Check,
    Evaluation,
    Fact,
    Profile,
    Scope,
    Snapshot,
    TrustStatus,
)
from .metrics import NET_SALES
from .text import esc_document as esc
from .text import local_time

REPORT_VERSION = "1"


@dataclass(frozen=True)
class ReportInput:
    snapshot: Snapshot
    profile: Profile
    evaluation: Evaluation
    dates: str
    scope: Scope | None = None
    results: tuple[AnalysisResult, ...] = ()
    # Findings the analyst added from the conversation, with the results behind them.
    answers: tuple[tuple[Answer, tuple[AnalysisResult, ...]], ...] = ()
    note: str = ""
    evidence: list[tuple[str, ...]] = field(default_factory=list)


def report_title(snapshot: Snapshot) -> str:
    return f"InsightOps report: {snapshot.dataset_name}"


def build_report(source: ReportInput) -> str:
    """Markdown for the current status. Held and profile-only files get restricted content."""
    status = source.evaluation.assessment.status
    parts = [_heading(source), _status(source), _quality(source)]
    if status is TrustStatus.HELD:
        parts.append(_failed_checks(source.evaluation.assessment.checks))
    elif status is not TrustStatus.PROFILE_ONLY:
        parts += [_figures(source), _findings(source), _added(source)]
    parts += [_unavailable(source), _next_steps(source), _limitations(source)]
    if source.note:
        parts.append(
            f"## Analyst note\n\nWritten by the analyst, not calculated: {esc(source.note)}"
        )
    parts.append(_appendix(source))
    return "\n\n".join(p for p in parts if p) + "\n"


def _label(label: str) -> str:
    """Repeated on every figure, so the warning survives copying a single line."""
    return "" if label in ("", RECONCILED) else f" ({label})"


def _table(headings: tuple[str, ...], rows: Iterable[tuple[str, ...]]) -> str:
    lines = [headings, tuple("---" for _ in headings), *rows]
    return "\n".join(f"| {' | '.join(line)} |" for line in lines)


def _bullets(items: Iterable[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


def _heading(source: ReportInput) -> str:
    s = source.snapshot
    where = f"File: {esc(s.original_filename)}"
    if s.sheet_name:
        where += f", sheet {esc(s.sheet_name)}"
    return f"# {esc(report_title(s))}\n\n" + _bullets(
        [
            where,
            f"Source revision: {s.revision}, imported {local_time(s.imported_at)}",
            f"Business dates: {esc(source.dates)}",
        ]
    )


def _status(source: ReportInput) -> str:
    found = source.evaluation.assessment
    return f"## Data status: {found.status.value}\n\n{esc(found.reason)}"


def _quality(source: ReportInput) -> str:
    facts = profile_facts(source.profile)
    source.evidence.extend(
        (f.evidence_id, "Stored profile", "Counted from the imported rows", "", "Whole file", "")
        for f in facts
    )
    return "## Data quality\n\n" + _bullets(_cited(f) for f in facts)


def _cited(fact: Fact, label: str = "") -> str:
    return f"{esc(fact.text)}{label} ({esc(fact.evidence_id)})"


def _figures(source: ReportInput) -> str:
    rows = []
    for metric in source.evaluation.assessment.metrics:
        if not metric.available:
            continue
        evidence = f"M-{metric.metric_id}"
        exploratory = source.evaluation.assessment.status is TrustStatus.EXPLORATORY
        covered = metric.metric_id == NET_SALES
        label = _label(UNVERIFIED if exploratory else "" if covered else NOT_COVERED)
        rows.append((esc(metric.name), esc(metric.display) + label, esc(evidence)))
        source.evidence.append(
            (evidence, metric.name, metric.formula, metric.unit, "Whole file", metric.display)
        )
    return "## Whole-file figures\n\n" + _table(("Figure", "Value", "Evidence"), rows)


def _record(source: ReportInput, result: AnalysisResult) -> None:
    change = result.comparison
    value = result.total_display or f"{len(result.points)} dated values"
    if change:
        value += f", against {change.prior_display}. Change: {change.delta_display}"
    source.evidence.append(
        (
            result.result_id,
            f"{result.name} ({result.request.intent.value})",
            result.formula,
            result.unit,
            result.scope_text,
            value,
        )
    )


def _findings(source: ReportInput) -> str:
    sections = []
    for result, facts in combined_facts(r for r in source.results if r.available):
        _record(source, result)
        title = result.name
        if result.dimension_heading:
            title += f" by {result.dimension_heading}"
        elif result.points:
            title += " over time"
        lines = _bullets(_cited(f, _label(result.trust_label)) for f in facts)
        sections.append(f"### {esc(title)}\n\n{esc(result.scope_text)}\n\n{lines}")
    if not sections:
        return ""
    return "\n\n".join(["## Findings", *sections])


def _added(source: ReportInput) -> str:
    sections = []
    for answer, results in source.answers:
        labels = {r.result_id: r.trust_label for r in results}
        for result in results:
            _record(source, result)
        lines = [
            _cited(f, _label(labels.get(f.evidence_id.split("/")[0], ""))) for f in answer.facts
        ]
        lines += [esc(limit) for limit in answer.limitations if UNVERIFIED not in limit]
        text = f"### Question: {esc(answer.question)}\n\n{esc(answer.scope_text)}"
        if answer.message:
            text += f"\n\n{esc(answer.message)}"
        sections.append(f"{text}\n\n{_bullets(dict.fromkeys(lines))}")
    return "\n\n".join(["## Findings added by the analyst", *sections]) if sections else ""


def _failed_checks(checks: tuple[Check, ...]) -> str:
    parts = ["## What must be fixed", "Business figures are withheld until these checks pass."]
    failed = [c for c in checks if c.state == "failed"]
    if not failed:
        parts.append("The required control files are missing or altered, or have not been run.")
    for check in failed:
        rows = [
            (esc(e.what), esc(e.expected), esc(e.observed), esc(e.source)) for e in check.exceptions
        ]
        parts.append(
            f"### {check.rule_id}: {esc(check.title)}\n\n{esc(check.remediation)}\n\n"
            + _table(("Where", "Expected", "Found", "Source"), rows)
        )
        if check.exception_count > len(rows):
            parts.append(f"Showing {len(rows):,} of {check.exception_count:,} problems.")
    return "\n\n".join(parts)


def _unavailable(source: ReportInput) -> str:
    if source.evaluation.assessment.status is TrustStatus.HELD:
        return ""
    missing = [m for m in source.evaluation.assessment.metrics if not m.available]
    lines = [f"{m.name}: {' '.join(b.message for b in m.blockers)}" for m in missing]
    lines += [
        f"{r.name}, {r.request.intent.value}: {' '.join(b.message for b in r.blockers)}"
        for r in source.results
        if not r.available
    ]
    return "## Not available\n\n" + _bullets(map(esc, lines)) if lines else ""


def _next_steps(source: ReportInput) -> str:
    found = source.evaluation.assessment
    steps = []
    if source.evaluation.mapping is None:
        steps.append("Confirm what the columns mean on the Mapping screen.")
    if found.status is TrustStatus.HELD:
        steps += [c.remediation for c in found.checks if c.state == "failed"]
    elif found.status is TrustStatus.EXPLORATORY:
        steps.append(
            "Ask the data owner for independent daily counts and totals, then attach them as "
            "controls."
        )
    for result in source.results:
        declines = [g.label for g in result.groups if g.delta and g.delta < 0 and g.members == 1]
        if result.comparison and declines:
            steps.append(
                f"Ask the owners of {result.dimension_heading} {', '.join(declines)} about the "
                "decrease. The figures do not show its cause."
            )
    steps += [f.next_step for f in source.profile.findings if f.severity == "warning"][:5]
    steps = list(dict.fromkeys(steps)) or ["No action is needed from the checks that were run."]
    return "## Next steps\n\n" + _bullets(map(esc, steps))


def _limitations(source: ReportInput) -> str:
    found = source.evaluation.assessment
    limits = {
        TrustStatus.HELD: "This is an exception report. It contains no business figures.",
        TrustStatus.PROFILE_ONLY: "This report describes the file only. It contains no business "
        "figures.",
        TrustStatus.RECONCILED: "Only the stated stores, dates, counts and net sales were checked.",
        TrustStatus.EXPLORATORY: "Completeness unverified. No independent controls were supplied.",
    }
    lines = [limits[found.status]]
    lines += [limit for r in source.results if r.available for limit in r.limitations]
    lines.append("Nothing in the source file was repaired, removed or filled in.")
    return "## Limitations\n\n" + _bullets(esc(line) for line in dict.fromkeys(lines))


def _appendix(source: ReportInput) -> str:
    evaluation, s = source.evaluation, source.snapshot
    basis = [
        f"File fingerprint (SHA-256): {s.content_fingerprint}",
        f"Source revision: {s.revision}",
    ]
    if evaluation.mapping:
        basis.append(f"Mapping revision: {evaluation.mapping.revision}")
    if evaluation.control_set:
        basis.append(f"Control set: {evaluation.control_set.revision}")
    if evaluation.run_id:
        basis.append(f"Run: {evaluation.run_id}")
    if source.scope:
        basis.append(f"Periods and filters: revision {source.scope.revision}")
    checks = [
        (c.rule_id, esc(c.title), c.state.replace("_", " ")) for c in evaluation.assessment.checks
    ]
    rows = [tuple(esc(cell) for cell in row) for row in dict.fromkeys(source.evidence)]
    parts = ["## Evidence appendix", _bullets(basis)]
    if checks:
        parts += ["### Checks", _table(("Check", "Rule", "Result"), checks)]
    parts += [
        "### Figures",
        f"Every row comes from source revision {s.revision}. An ID such as E-1a2b/total "
        "belongs to the row E-1a2b.",
        _table(("Evidence", "Figure", "Formula", "Unit", "Periods and filters", "Value"), rows),
    ]
    return "\n\n".join(parts)


def build_exception_log(source: ReportInput) -> str:
    """For held files only. Separate from reports and never subject to approval."""
    s = source.snapshot
    return (
        "\n\n".join(
            [
                f"# Exception log: {esc(s.dataset_name)}",
                "This is not a business report. Business figures are withheld.",
                _bullets(
                    [
                        f"File: {esc(s.original_filename)}",
                        f"Source revision: {s.revision}",
                        f"Status: {source.evaluation.assessment.status.value}",
                    ]
                ),
                _failed_checks(source.evaluation.assessment.checks),
            ]
        )
        + "\n"
    )
