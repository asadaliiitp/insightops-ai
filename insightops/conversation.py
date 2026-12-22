"""One question in, one stored answer out. Every sentence comes from a stored result."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

from .ai.analyst import (
    MAX_QUESTION,
    Context,
    Plan,
    Reply,
    make_plan,
    propose,
    propose_by_rules,
    refuse_early,
)
from .ai.provider import LocalModel, ModelUnavailable
from .analysis import RECONCILED, profile_facts, result_facts
from .contracts import AnalysisRequest, AnalysisResult, Answer, Intent, Profile
from .errors import ErrorCode, InsightOpsError

QUESTION_SECONDS = 30.0
CAUSE_NOTE = (
    "These groups account for the change in the figures. The data cannot show what caused it."
)
TOOLS = {
    Intent.SUMMARY: "get_summary",
    Intent.TREND: "get_trend",
    Intent.COMPARISON: "get_comparison",
    Intent.BREAKDOWN: "get_breakdown",
}
Calculate = Callable[[tuple[AnalysisRequest, ...]], tuple[AnalysisResult, ...]]


def clean_question(question: str) -> str:
    question = " ".join(question.split())
    if not question or len(question) > MAX_QUESTION:
        raise InsightOpsError(
            ErrorCode.QUESTION_INVALID,
            f"A question needs 1 to {MAX_QUESTION} characters.",
            "Ask one short question about this file.",
        )
    return question


def answer_question(
    question: str,
    context: Context,
    model: LocalModel | None,
    calculate: Calculate,
    profile: Profile,
    run_id: str,
) -> Answer:
    """Understand the question with the local model, or with labelled rules if it is unavailable."""
    question = clean_question(question)
    started = time.monotonic()
    trace: dict = {"mode": "rules"}
    decision: Plan | Reply | None = refuse_early(question, context)
    if decision is None:
        operation = None
        if model is None:
            trace["fallback_reason"] = "No local model is configured."
        else:
            trace |= {"provider": model.settings.provider, "model": model.settings.model}
            try:
                operation = propose(question, context, model, QUESTION_SECONDS - 2)
                trace["mode"] = "model"
            except ModelUnavailable as problem:
                trace["fallback_reason"] = str(problem)
        operation = operation or propose_by_rules(question, context)
        decision = (
            make_plan(question, operation, context)
            if operation
            else Reply(
                "clarify",
                "The built-in rules could not read that question. Choose an analysis below, or "
                "name a figure and a group.",
            )
        )
    answer = _carry_out(question, decision, calculate, profile, run_id, trace)
    return answer.model_copy(update={"latency_ms": round((time.monotonic() - started) * 1000)})


def answer_choice(
    request: AnalysisRequest | None,
    title: str,
    calculate: Calculate,
    profile: Profile,
    run_id: str,
) -> Answer:
    """Run an analysis picked from the manual selectors. No model is involved."""
    plan = Plan((request,)) if request else Plan(profile=True)
    return _carry_out(title, plan, calculate, profile, run_id, {"mode": "manual"})


def _shared_label(results: list[AnalysisResult]) -> str:
    """The weakest claim wins, because a reader sees one label for the whole answer."""
    labels = list(dict.fromkeys(r.trust_label for r in results))
    if len(labels) > 1 and RECONCILED in labels:
        return "Total reconciled, but some splits are not covered by the controls"
    return labels[0]


def _carry_out(
    question: str,
    decision: Plan | Reply,
    calculate: Calculate,
    profile: Profile,
    run_id: str,
    trace: dict,
) -> Answer:
    base = trace | {
        "answer_id": uuid.uuid4().hex,
        "run_id": run_id,
        "question": question,
        "created_at": datetime.now(UTC),
    }
    if isinstance(decision, Reply):
        return Answer(
            **base, outcome=decision.outcome, message=decision.message, choices=decision.choices
        )
    if decision.profile:
        return Answer(
            **base,
            outcome="answered",
            tools=("get_profile",),
            facts=profile_facts(profile),
            scope_text="Whole file",
            formula="Counts taken from the stored profile",
        )
    results = calculate(decision.requests)
    usable = [r for r in results if r.available]
    tools = tuple(TOOLS[r.request.intent] for r in results)
    if not usable:
        blocker = results[0].blockers[0]
        return Answer(
            **base, outcome="declined", tools=tools, message=f"{blocker.message} {blocker.fix}"
        )
    limits = [limit for r in usable for limit in r.limitations]
    limits += [f"{r.dimension_heading}: {b.message}" for r in results for b in r.blockers]
    messages = [*decision.notes, *([CAUSE_NOTE] if decision.causal else [])]
    facts = []
    for i, result in enumerate(usable):
        # Breakdowns of one comparison share its total, so state that total once.
        repeated = i > 0 and result.comparison and result.comparison == usable[0].comparison
        skip = ("/total", "/decline") if repeated else ()
        facts += [f for f in result_facts(result) if not f.evidence_id.endswith(skip or ("\0",))]
    return Answer(
        **base,
        outcome="answered",
        tools=tools,
        message=" ".join(messages),
        requests=decision.requests,
        result_ids=tuple(r.result_id for r in usable),
        facts=tuple(facts),
        scope_text=usable[0].scope_text,
        trust_label=_shared_label(usable),
        formula=usable[0].formula,
        limitations=tuple(dict.fromkeys(limits)),
    )
