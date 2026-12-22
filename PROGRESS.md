# Progress

Last updated 23 December 2026.

| Stage | State |
| --- | --- |
| Day 1: import, profile, snapshots, examples | Done |
| Day 2: mapping, trust policy, retail controls | Done, with a real local model |
| Day 3: comparisons, charts, chat, reports, run history | Done, with a real local model |
| Day 4: saved configurations, daily runs, drift, retry, races | Done, with a simulated clock |
| Day 5: acceptance, benchmark, clean setup, handoff | Done, except timings with a person |

## Acceptance

Each required scenario is matched to its test in [docs/acceptance.md](docs/acceptance.md).

| ID | State | Evidence |
| --- | --- | --- |
| B01/F01 | Pass | `tests/test_ingest.py`, `tests/test_profile.py`, `tests/test_ui.py` |
| B02/F02 | Pass | `tests/test_mapping.py`, `tests/test_metrics.py`, `tests/test_runs.py`, `tests/test_live_model.py` |
| B03/F03 | Pass | `tests/test_trust.py`, `tests/test_analyst.py`. A held file refuses filters, questions and results. |
| B04/F04 | Pass | `tests/test_analysis.py`, `tests/test_metrics.py` |
| B05/F05 | Pass | `tests/test_analyst.py` with a simulated model, `tests/test_live_model.py` with the real one |
| B06/F06 | Pass | `tests/test_reports.py`, `tests/test_ui_analysis.py` |
| B07/F07 | Pass | `tests/test_saved_runs.py`, `tests/test_storage.py`, `tests/test_ui_daily.py`. No scheduled task was installed. |

## Checks run

Windows 11, Python 3.12.4, 16 logical processors, 16 GB memory, RTX 3050 laptop GPU with 4 GB.

| Check | Outcome |
| --- | --- |
| Clean folder, new environment, `pip install -r requirements.txt` | Installed in 95 s, `pip check` clean, regenerated fixtures identical |
| Clean folder: `python -m pytest -q -m "not live_model"` | 334 passed in 3 min 12 s, as one process |
| Clean folder: `python -m pytest -q -m live_model` | 3 passed |
| Clean folder: live tests with the model address switched off | 3 skipped as BLOCKED, none passed |
| Clean folder: demo configuration for 15 December, app start | RECONCILED, exit code 0. The page answered. |
| Project folder: all offline tests after the 23 December screen changes | 335 passed, run as separate parts at the same time |
| Browser, 23 December: all seven screens, a held file, keyboard menu; Profile at 420 pixels wide | Worked. The clean folder, benchmark and walkthrough were not repeated. |
| `python -m scripts.benchmark` | Median 1.64 s, target under 10 s. All totals matched. |
| Two-minute walkthrough rehearsed in the browser, real model | Every step worked. The app itself needed about 9 s in total. |
| Live tests with Ollama 0.40.25 and `qwen2.5:3b` | 3 passed |
| `python -m ruff check .` | Clean |
| Golden 1 in the browser: clean sales, no controls | EXPLORATORY, −INR 20,000.00, −20.00%, warning on every figure |
| Golden 2 in the browser: matching controls | RECONCILED, store A −25,000 and store B +5,000 |
| Golden 3: missing store, then corrected | HELD, then RECONCILED at INR 100,000.00 with zero change. Browser on day 2, comparison by test. |
| Golden 4 in the browser: training records | Profile-only report, no figures carried over |
| Command line: demo dates 15, 16 and 17 December | Reconciled, missing with one exception, paused on a renamed column |
| Command line and app on one store | The app showed the command line's runs and exceptions at once |
| Browser: open a paused file, setup form, delete an example | Worked |
| Two processes run the same date at once, by test | One snapshot, one run, one report, no exception |
| Simulated write failure in four steps, by test | Nothing half-saved, one exception, clean second run |
| Task Scheduler definition from the README | Built in memory only. Never registered or fired. |
| Browser: ask, follow up, add to report, approve, export | Worked. 17 warnings in the exported file. |

## Timings

Five runs of 10,000 rows, each on an empty store. Full table: [docs/benchmark.md](docs/benchmark.md).

| Step | Median |
| --- | --- |
| Import through aggregation | 1.64 s |
| Local model: suggest a mapping | 9.41 s |
| Local model: answer a question | 1.23 s |

At the limit of 50,000 rows, one earlier run took 2.3 s to import and 2.9 s for checks, figures and the
first draft. The first load of the model after installing took over a minute, and later loads 3 to 4 s.

**Time saved for a person: not measured.** [The worksheet](docs/timing_worksheet.md) is ready.

## What real use changed on day 3

- The model called a training score "sales amount" with high confidence. Suggestions that drive
  figures now also need support from the heading. Otherwise they are shown as "Perhaps…".
- The decline badge read "1E+1% or more". Fixed.
- A line break could separate a minus sign from its figure. Fixed with a true minus sign.
- Splits by product or region carried the RECONCILED label, although controls check only stores and
  dates. Each result now has its own label.

## What testing changed on day 4

- The retry message promised a retry at 08:15 even without a scheduler. It now says that the next
  scheduled run tries again.
- A setup could have been saved from a held file, with no figures to expect later. That is refused.
- The fake model server in one test file outlived its test and could crash Python at exit, after all
  tests had passed. It now closes first. The app was not affected.

## What the day 5 check changed

- The contract asks for the last refresh in the header. It was missing and is now shown.
- The README did not mention the quantity unit, without which net quantity is not available.

## What changed in the screens on 23 December

Only the layout changed. Calculations, trust rules and stored data did not.

- The trust status is a coloured banner under the title, always with its name in words.
- Mapping shows one short row per column. Whole-file figures sit side by side.
- Screens with no file open have a button to Sources, and Overview leads on to Ask and Reports.
- The browser check found that a very long amount was cut off with "…". It now wraps, and a test keeps
  the rule in place.

## Known limitations

- The model is small. It reads short English questions about one figure and one group. Code catches
  known mistakes, but it can still misread unusual wording. Every answer shows its scope for that reason.
- Dates in a question are not interpreted beyond the two confirmed periods.
- Order counts cannot be split by group, because one order can belong to several.
- The model takes 8 to 10 seconds for a mapping. The heading rules are instant and already shown.
- The live tests cover a few questions, not a measured accuracy rate.
- Dates with two-digit years, and amounts with currency symbols or brackets, are read as text.
- A column counts as numbers or dates when at least 80% of its values fit. The rest are listed.
- Expected stores are entered with commas between them, so a store ID cannot contain a comma.
- Table download buttons are hidden, not removed. Business figures are not shown in such tables.
- Reviewer names are labels. Nobody's identity is checked.
- The 08:00 run and 08:15 retry were tested with a simulated clock, not by a real scheduler. The cron
  lines were not tested at all.
- If the computer is off from 08:00 to 09:00, Windows starts the run late, but nothing starts the
  retry. The exception stays open until someone processes the date.
- With the rename option, the app trusts the final name. A file written slowly under that name could
  be read too early. Controls or the marker option guard against this.
- Saved setups cannot be deleted or edited in the app. Saving again under the same name revises one.
- Only examples can be deleted in the app, not uploads.
- Streamlit's static file server sometimes logs an error of its own during the first page load.
- Only Windows was tested.

## What is simulated

- All example data is synthetic, and so are the control totals.
- Reviewer names stand in for real roles.
- The 08:00 run and its retry used a simulated clock.
- Most tests use a fake model. Only the live tests, the benchmark and the browser checks used the real one.

## Next unfinished check

The five matched tasks in [docs/timing_worksheet.md](docs/timing_worksheet.md), done by a person. After
that: one real scheduled morning, and a run on Linux or macOS.
