"""Command line: process a dated file with a saved configuration, or list what needs attention."""

from __future__ import annotations

import argparse
import logging
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime
from pathlib import Path

from .config import Settings
from .errors import InsightOpsError
from .pipeline import Coordinator
from .saved_runs import JobReport
from .text import local_time

# A scheduler can tell these apart. 2 is taken by argparse for a wrong command.
DONE, FAILED, NEEDS_ATTENTION, WAITING = 0, 1, 3, 4
_EXIT = {"completed": DONE, "waiting": WAITING, "on_hold": NEEDS_ATTENTION}


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m insightops.cli", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="process one business date")
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", type=Path, help="path of a configuration file")
    source.add_argument("--name", help="name of a configuration saved in the app")
    run.add_argument(
        "--date", type=date.fromisoformat, help="business date as YYYY-MM-DD (default: yesterday)"
    )
    run.add_argument(
        "--scheduled",
        action="store_true",
        help="count this as an automatic run: one try and one retry per date",
    )
    commands.add_parser("status", help="list open exceptions and recent dates")
    return parser


def main(
    argv: Sequence[str] | None = None, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> int:
    if not sys.stdout.isatty():
        # A redirected Windows stream may lack characters such as the true minus sign.
        for stream in (sys.stdout, sys.stderr):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
    options = _parser().parse_args(argv)
    try:
        settings = Settings.from_env()
        _log_to_file(settings)
        app = Coordinator(settings, clock=clock)
        if options.command == "status":
            return _status(app)
        trigger = "scheduled" if options.scheduled else "manual"
        report = app.run_saved(options.config or options.name, options.date, trigger=trigger)
    except InsightOpsError as problem:
        print(f"{problem.message}\n{problem.recovery}\nCode: {problem.code}", file=sys.stderr)
        return FAILED
    except ValueError as problem:  # A setting from the environment is wrong.
        print(problem, file=sys.stderr)
        return FAILED
    _print(report)
    return _EXIT.get(report.job.state, FAILED)


def _log_to_file(settings: Settings) -> None:
    folder = settings.data_dir / "logs"
    folder.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=folder / "cli.log",
        encoding="utf-8",
        level=logging.WARNING,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def _print(report: JobReport) -> None:
    job = report.job
    print(f"{report.name}, {job.business_date}: {job.state.replace('_', ' ')}")
    print(job.message)
    if report.note:
        print(report.note)
    if job.next_step:
        print(f"Next: {job.next_step}")
    if report.report_revision:
        print(f"Report: revision {report.report_revision}")


def _status(app: Coordinator) -> int:
    problems = app.list_exceptions()
    print(f"Open exceptions: {len(problems)}")
    for problem in problems:
        print(f"- {problem.name}, {problem.business_date}: {problem.message}")
        print(f"  Next: {problem.next_step}")
    names = {c.config_id: c.config.name for c in app.list_configurations()}
    for job in app.list_jobs()[:10]:
        when = local_time(job.updated_at)
        state = job.state.replace("_", " ")
        print(f"{names[job.config_id]}, {job.business_date}: {state}, {when}")
    return NEEDS_ATTENTION if problems else DONE


if __name__ == "__main__":
    sys.exit(main())
