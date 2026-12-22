"""Time import through aggregation, five times on fresh stores. Model time is kept apart.

Every run uses different synthetic rows and checks its total against a sum made here, so a fast
wrong answer fails instead of counting.
"""

from __future__ import annotations

import argparse
import logging
import os
import platform
import random
import statistics
import sys
import tempfile
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from importlib.metadata import version
from pathlib import Path

from insightops.ai.mapping_assistant import suggest_with_model
from insightops.ai.provider import ModelSettings, ModelUnavailable, OllamaModel
from insightops.config import PROJECT_ROOT, Settings
from insightops.contracts import AmountBasis, AmountScale, Grain, IdScope, SignRule
from insightops.metrics import NET_SALES
from insightops.pipeline import Coordinator
from insightops.text import local_time

RUNS, TARGET_SECONDS = 5, 10
LOG_FILE = PROJECT_ROOT / "docs" / "benchmark.md"
HEADINGS = (
    "Order_Date,Store_ID,Transaction_ID,Item_Name,Category,Region,Units_Sold,Amount_INR,"
    "Currency,Kind"
)
ANSWERS = {
    "grain": Grain.TRANSACTION,
    "id_scope": IdScope.STORE_DAY,
    "date_format": "year-month-day",
    "amount_scale": AmountScale.MAJOR,
    "amount_basis": AmountBasis.ROW,
    "sign_rule": SignRule.KIND,
    "quantity_unit": "units",
}
QUESTIONS = (
    "Why did sales change?",
    "Break that down by region",
    "Which store contributed most?",
    "Show me the sales trend",
    "What are total sales?",
)


def make_file(rows: int, seed: int) -> tuple[bytes, int]:
    """Synthetic sales over 180 dates, and their net total in paise."""
    rng = random.Random(seed)
    lines, net = [HEADINGS], 0
    for i in range(rows):
        paise = rng.randrange(10_000, 9_999_900)
        returned = i % 20 == 0
        net += -paise if returned else paise
        lines.append(
            f"{date(2026, 6, 1) + timedelta(days=i % 180)},S{rng.randrange(40)},{i:07d},"
            f"P{rng.randrange(500)},C{rng.randrange(12)},R{rng.randrange(5)},"
            f"{rng.randrange(1, 9)},{paise // 100}.{paise % 100:02d},INR,"
            f"{'RETURN' if returned else 'SALE'}"
        )
    return "\n".join(lines).encode(), net


def timed_run(folder: Path, rows: int, seed: int) -> dict[str, float]:
    data, expected = make_file(rows, seed)
    app = Coordinator(Settings(data_dir=folder))
    steps: dict[str, float] = {}

    def step(name: str, work: Callable[[], object]) -> object:
        started = time.perf_counter()
        result = work()
        steps[name] = time.perf_counter() - started
        return result

    outcome = step("Import and profile", lambda: app.import_source("sales.csv", data))
    snapshot = outcome.view.snapshot.snapshot_id
    spec = app.start_mapping(snapshot).spec.model_copy(update=ANSWERS)
    step(
        "Save the confirmed mapping",
        lambda: app.confirm_mapping(snapshot, spec, expected_revision=0),
    )
    found = step("Checks, figures and first draft", lambda: app.evaluate(snapshot))
    _, usual, _ = app.period_options(snapshot)
    step("Confirm periods and draft again", lambda: app.set_scope(snapshot, *usual))
    requests = app.report_requests(snapshot, NET_SALES)
    step("Comparison, trend and every split", lambda: app.analyse(snapshot, requests))

    shown = next(m.display for m in found.assessment.metrics if m.metric_id == NET_SALES)
    wanted = f"INR {expected // 100:,}.{expected % 100:02d}"
    if shown != wanted:
        raise SystemExit(f"Wrong total in run {seed}: {shown} instead of {wanted}")
    return steps


def table(runs: list[dict[str, float]]) -> list[str]:
    rows = [("Total", [sum(run.values()) for run in runs])]
    rows += [(name, [run[name] for run in runs]) for name in runs[0]]
    lines = ["| Step | Median | Fastest | Slowest |", "| --- | --- | --- | --- |"]
    for name, seconds in rows:
        cells = (statistics.median(seconds), min(seconds), max(seconds))
        lines.append(f"| {name} | " + " | ".join(f"{cell:.2f} s" for cell in cells) + " |")
    return lines


def time_model(folder: Path) -> list[str]:
    """Time the real local model, or say plainly that it was not measured."""
    settings = ModelSettings.from_env()
    model = OllamaModel(settings)
    if settings.provider != "ollama":
        return ["Not measured: the local model is switched off."]
    try:
        model.warm_up()
    except ModelUnavailable as problem:
        return [f"Not measured: {problem}"]
    app = Coordinator(Settings(data_dir=folder), model)
    mapping, asking = [], []
    for seed in range(1, RUNS + 1):
        view = app.import_source("sales.csv", make_file(500, seed)[0]).view
        snapshot = view.snapshot.snapshot_id
        started = time.perf_counter()
        found = suggest_with_model(app.profile_snapshot(snapshot), model)
        if found.mode != "model":
            return [f"Not measured: a mapping fell back to rules. {found.fallback_reason}"]
        mapping.append(time.perf_counter() - started)
    spec = app.start_mapping(snapshot).spec.model_copy(update=ANSWERS)
    app.confirm_mapping(snapshot, spec, expected_revision=0)
    app.set_scope(snapshot, *app.period_options(snapshot)[1])
    for question in QUESTIONS:
        started = time.perf_counter()
        answer = app.ask(snapshot, question)
        if answer.mode != "model":
            return [f"Not measured: “{question}” fell back to rules. {answer.fallback_reason}"]
        asking.append(time.perf_counter() - started)
    return [
        f"Model `{settings.model}`, already loaded, five times each.",
        "",
        *table([{"x": s} for s in mapping])[:2],
        *(
            table([{name: s} for s in seconds])[3]
            for name, seconds in (("Suggest a mapping", mapping), ("Answer a question", asking))
        ),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rows", type=int, default=10_000)
    parser.add_argument("--save", action="store_true", help=f"write {LOG_FILE.name} in docs")
    options = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary)
        # The first run also loads libraries, so it is not one of the five.
        timed_run(folder / "warm-up", 500, 0)
        runs = [timed_run(folder / str(n), options.rows, n) for n in range(1, RUNS + 1)]
        model = time_model(folder / "model")
    median = statistics.median(sum(run.values()) for run in runs)
    met = median < TARGET_SECONDS
    lines = [
        "# Benchmark log",
        "",
        f"Written by `python -m scripts.benchmark --save` on {local_time(datetime.now(UTC))}.",
        "",
        f"- Computer: {platform.system()} {platform.release()}, "
        f"{os.cpu_count()} logical processors",
        f"- Versions: Python {platform.python_version()}, "
        + ", ".join(f"{name} {version(name)}" for name in ("duckdb", "pandas", "streamlit")),
        "",
        "## Import through aggregation",
        "",
        f"{RUNS} runs of {options.rows:,} synthetic rows and 10 columns, each on an empty store. "
        "Every total matched an independent sum.",
        "",
        *table(runs),
        "",
        f"Target: a median under {TARGET_SECONDS} seconds. "
        f"**{'Met' if met else 'Not met'}**, at {median:.2f} seconds.",
        "",
        "Not included: starting Python, drawing the screen and the time a person needs to confirm.",
        "",
        "## Local model",
        "",
        *model,
        "",
    ]
    text = "\n".join(lines)
    print(text)
    if options.save:
        LOG_FILE.write_text(text, encoding="utf-8", newline="\n")
    return 0 if met else 1


if __name__ == "__main__":
    if not sys.stdout.isatty() and hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
