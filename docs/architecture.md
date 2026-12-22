# Architecture and schema

Describes what exists after day 5.

## Modules

| Module | Responsibility |
| --- | --- |
| `app.py`, `insightops/ui/` | Screens and session state. No calculations. |
| `insightops/pipeline.py` | `Coordinator`, the only entry point for the interface |
| `insightops/ingest.py` | File checks and CSV/XLSX parsing into literal text |
| `insightops/values.py` | Strict number and date readers that return nothing rather than guess |
| `insightops/profile.py` | Column types, findings, and the rows behind each finding |
| `insightops/mapping.py` | Allowed roles, heading rules, mapping validation |
| `insightops/ai/` | Local model adapter and mapping prompt |
| `insightops/typed.py` | Exact dates, amounts and quantities under a confirmed mapping |
| `insightops/metrics.py` | Metric registry: formula, required roles, reasons when unavailable |
| `insightops/controls.py` | Retail rules R01 to R09 |
| `insightops/quality.py` | Trust policy |
| `insightops/analysis.py` | Periods, comparisons, contributions, trends and the sentences about them |
| `insightops/ai/analyst.py` | Proposed operation, and the checks on it before anything runs |
| `insightops/conversation.py` | One question in, one stored answer out |
| `insightops/reports.py`, `text.py` | Markdown reports, exception logs and safe escaping |
| `insightops/configuration.py` | Saved setups, drift checks and matching a mapping by heading |
| `insightops/jobs.py` | Persistent jobs, attempts and exceptions |
| `insightops/saved_runs.py`, `cli.py` | One dated run, shared by the app and the command line |
| `insightops/storage.py`, `migrations/` | Raw files, DuckDB, lock, transactions |
| `insightops/contracts.py`, `errors.py` | Typed records, stable error codes and recovery steps |
| `insightops/demos.py`, `scripts/generate_fixtures.py` | Synthetic examples |

## Import path

1. Check the size, extension and real content. For XLSX, measure actual expansion and reject DTDs.
2. Stream rows, stopping at the first limit or structural error.
3. Profile the literal text. No lock is held up to this point.
4. Save the original bytes under their SHA-256 hash.
5. In one transaction, save the rows, snapshot and profile.

Cells are stored as text (`""` for empty), beside their source row number. Typed values are derived
when needed and never replace the text.

## From mapping to figures

1. Suggest a role for each column, from the local model or from heading rules. Both pass the same
   checks, and anything that does not fit is left undecided.
2. The analyst answers what the file cannot tell: row grain, ID scope, date order, currency, amount
   scale, what an amount covers, and how returns are recorded.
3. Preview the consequences, then save the answers as a numbered mapping revision. If the mapping
   changed in another window meanwhile, the save is refused.
4. Run the checks and metrics, decide the status, and save the run.

The model gets column IDs, cleaned headings and type statistics. Its reply must match a fixed JSON
shape. Every request is recorded in `model_traces` with its mode, time and fallback reason. No lock
is held while it runs.

## Trust policy

The first rule that applies wins:

1. **HELD**: a check failed, or this dataset has controls and they could not run.
2. **PROFILE ONLY**: no confirmed mapping, or no business figure is available.
3. **RECONCILED**: every control check passed.
4. **EXPLORATORY**: everything else.

A held run saves its checks but no figures, so no later screen can show them by mistake.

A run is identified by snapshot, mapping, control set, policy version, metric version and period.
The same inputs reuse the saved run. Any change makes a new one that points to its predecessor.
Whether a run finished is stored separately from its trust status.

## One result behind every figure

`analysis.py` returns an `AnalysisResult` with exact values, their display text, the scope, the
limitations and a trust label. Charts, answers and reports only read it. Its ID is a hash of the run,
rule versions, periods, filters and grouping, so equal requests share one stored result.

- A date without rows is missing, not zero. It becomes zero only when passed controls say so.
- Group changes must add up exactly to the total change, or no result is shown.
- Percentages are cut to two decimals, not rounded, so −9.999% never looks like −10%.
- Controls prove net sales by store and date. Other splits say "Not covered by the controls".

## From question to answer

1. Rules decline forecasts, unknown figures and unconfirmed dates before any model is asked.
2. The local model proposes one operation in a fixed JSON shape. Extra fields, such as a figure or an
   evidence ID, are refused.
3. Code checks the proposal against the words of the question, the mapping and the confirmed periods.
   It asks back when something is unclear.
4. At most four fixed calculations run, and stored sentences are shown with their evidence IDs.

The model has 28 seconds. If it fails, built-in rules read the question and the answer says so. A
conversation belongs to one run, so another file or mapping starts a new one.

## Reports

Every new run and every confirmed scope writes a draft. Each draft stores a key made from its run,
scope and rule versions. Approval and export compare that key with the current one in the same
transaction, so an outdated report is refused. Decisions are never edited: a revision is a new report.

Within one action or screen, the run is read once. Every write still checks that it is current.

## Daily runs

A configuration plus a business date is one job. Each date has its own dataset, so a corrected file
is a linked revision and never mixes with another day.

1. The attempt is counted in its own transaction before any work. A crash therefore uses it up, and
   a restart cannot grant extra ones. Automatic runs get two: the run and one retry.
2. All input files are read before anything is imported. A missing one opens an exception.
3. The file is compared with the saved columns, types, date order, currency and rule versions. Any
   difference pauses the job. Without one, the mapping is matched by heading, not by position.
4. The usual checks, figures and draft follow, through the same code as the app.
5. The result and its exception are saved together. There is one row per date and kind of problem,
   so a repeated problem updates its row, and a completed run closes it.

A mapping that an analyst confirmed is used as it is and never replaced. No lock is held between
steps. Two runs of the same date can overlap, because every write returns the existing record when
the same one is already there. A late technical failure cannot undo a job that has finished.

## Schema

| Table | Holds |
| --- | --- |
| `schema_migrations` | Applied migrations with checksums. A changed migration is refused. |
| `datasets` | One line of work: an upload or a demo |
| `source_files` | One row per distinct file content |
| `snapshots` | One imported sheet, its revision number and predecessor |
| `profiles` | Profile JSON per snapshot and profile version |
| `rows_<snapshot_id>` | Literal rows of one snapshot |
| `model_traces` | One row per suggestion request |
| `mappings` | Confirmed mapping revisions per snapshot |
| `control_sets` | Control files and expected stores per dataset |
| `runs`, `run_checks`, `run_metrics` | Status, check evidence and figures of each run |
| `scopes` | Confirmed periods and filters of a run |
| `results` | Stored analysis results |
| `answers` | The conversation of a run |
| `reports`, `report_reviews`, `report_exports` | Report revisions, final decisions and exports |
| `configurations` | Revisions of saved setups |
| `jobs`, `job_attempts`, `job_exceptions` | State, tries and problems per setup and date |

A snapshot is unique by dataset, content fingerprint, sheet and control fingerprint. That last
column stays empty: controls belong to the run identity, so attaching them does not copy the file.
References are checked in code, not by foreign keys.

## Locking and failure

Every access takes a file lock, opens DuckDB, commits or rolls back, closes, then unlocks. If a
write fails, no database row survives. The raw file may remain, and a retry reuses it.

## Decision for the day 1 walkthrough

**Keep every cell as text and store the type as an opinion about it.** Most spreadsheet tools
convert on load, which turns `00042` into `42`, `NA` into a blank and `03/04/2026` into whichever
date the library prefers. None of that can be undone later. Here the text is the record, and the
profile only says "this looks like a date, and 2 values do not fit". The cost is parsing again when
values are needed. The gain is that a reviewer can always compare a result with the original file.

## Decision for the day 2 walkthrough

**The model suggests, the analyst confirms, and ordinary code decides.** A model can guess that
`Amount_INR` is revenue. It cannot know whether an order total is repeated on every item row, and
guessing wrong would double the sales. So the model only proposes column roles from a fixed list. A
person confirms the facts that change the arithmetic, and tested code does the sums and applies the
trust policy. The cost is a few questions before the first figure. The gain is that a wrong
suggestion cannot reach a total unless someone confirms it, and the app still works with no model.

## Decision for the day 3 walkthrough

**The model picks the question, not the answer.** A small local model is good at seeing that "Why did
sales fall?" asks for a comparison. It is bad at arithmetic, and it will state a wrong number with
confidence. So it may only choose from five operations. Code does the sums, writes the sentences and
attaches the evidence. The cost is that answers sound plain and unusual questions are turned down.
The gain is that no figure in an answer or a report was written by a model, and every one can be
traced to a stored result.

## Decision for the day 4 walkthrough

**Make repeating safe instead of trying to run exactly once.** Computers restart, schedulers fire
twice, and people click while a job is running. Preventing all of that would need one long lock, and
a crash could leave it stuck. Instead, every step can be repeated: the same file, mapping, periods and
report are recognised and reused. So the answer to almost any failure is "run it again". The cost is
that two overlapping runs may do the same calculation twice. The gain is that they still leave one
run, one report and at most one exception.

## Decision for the day 5 walkthrough

**Measure only what was really measured.** The benchmark compares every total with a sum it makes
itself, so a fast wrong answer fails. Model time is listed apart, because it depends on the graphics
card and would hide the speed of the calculations. The time saved for a person is not estimated at
all. There is a worksheet for it, and it says that nobody has filled it in. The cost is a less
impressive summary. The gain is that every number in it can be repeated.
