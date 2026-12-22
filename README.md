# InsightOps AI

**Ask questions about a spreadsheet you have never seen, and get answers a reviewer can check.**

InsightOps AI is a local application for analysts. It shows what a file contains, which conclusions
the file supports, and where every number came from. A small language model on your own computer reads
the questions. It never calculates a figure or writes an answer.

![The answer to "Why did sales fall?", listing the stores, regions and categories behind the change](docs/images/ask.png)

## What it does

- **Profiles a CSV or Excel sheet** and lists its problems with their source rows. It repairs nothing.
- **Suggests what each column means,** and waits for a person to confirm it.
- **Compares two periods** and shows which groups account for the change, without claiming a cause.
- **Checks sales against independent control totals.** If they do not match, all figures are withheld.
- **Drafts a report** in which every figure has an evidence ID. Changed data makes an approval invalid.
- **Processes daily files** with a saved setup, and pauses when a file changes.

| Which store accounts for the drop | What happens when a store's records are missing |
| --- | --- |
| ![Bar chart: store A down INR 25,000, store B up INR 5,000](docs/images/by_store.png) | ![A held file: expected 12 transactions for store B, found 0](docs/images/held.png) |

## How it is built

Python, Streamlit, DuckDB, pandas, Pydantic, Plotly and Ollama.

- **The model picks the question, not the answer.** It may only choose one of five operations in a fixed
  format. Code checks that choice, calculates and writes every sentence.
- **Money is exact.** Amounts are whole paise, never floating-point numbers.
- **Repeating a step is safe.** Each write is one transaction behind a file lock, so a crash or two
  runs at once leave one result.

| Measured on one Windows laptop | Result |
| --- | --- |
| Offline tests | 334 passed |
| Tests with the real model, `qwen2.5:3b` | 3 passed |
| Import through calculated figures, 10,000 rows, median of five runs | 1.64 s |
| Answer to a question, median of five | 1.23 s |

This is a local demonstration tested on synthetic data, not a production system. No time saving has
been measured with people. [PROGRESS.md](PROGRESS.md) lists all results and limitations, and
[docs/architecture.md](docs/architecture.md) explains the design decisions.

## Set up

Needs Python 3.11 or newer. Run these from the project folder.

PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
```

Linux or macOS:

```sh
python3 -m venv .venv
source .venv/bin/activate
```

Then, in either shell:

```sh
python -m pip install -r requirements.txt
python -m scripts.generate_fixtures
python -m streamlit run app.py --server.address 127.0.0.1
```

Open http://127.0.0.1:8501, choose **Try demo** and open **Clean sales**. Restart the app after
editing its code.

## Trust labels

| Label | Meaning |
| --- | --- |
| HELD | A required check failed or could not run. Figures are withheld and the evidence is listed. |
| PROFILE ONLY | No confirmed mapping, or no business figure is available. |
| RECONCILED | Counts and net sales match independent controls, for the stated stores and dates only. |
| EXPLORATORY | Figures are available, but nobody has verified that the file is complete. |

To see them, open **Incomplete sales**, continue to **Mapping**, answer the questions and confirm.
Then choose the example controls on **Overview**.

| Question | Answer for the sales examples |
| --- | --- |
| What does one row represent? | One sale or return transaction |
| Where is each ID unique? | Within each store and date |
| What does each amount cover? | Only its own row |
| Which unit are amounts written in? | The main unit, such as rupees |
| Which one unit are all quantities in? | `units`. Optional: without it, quantities are not totalled |

The file goes from EXPLORATORY to HELD. Open **Corrected sales** and confirm again for RECONCILED.

## Compare, ask and report

1. On **Overview**, confirm two periods of equal length. The app suggests the last complete day and
   the same weekday a week earlier. Filters are optional.
2. On **Ask**, type a question such as "Why did sales fall?" and follow up with "Break that down by
   region". The selectors at the bottom do the same without a model.
3. On **Reports**, a draft is already waiting. Approve it, or return it with a reason and revise it.
   Only the latest approved report can be exported, and any change to its inputs makes it outdated.

See a [sample approved report](docs/sample_report.md). Forecasts, causes and dates outside the
confirmed periods are declined rather than guessed.

A drop of 10% or more is flagged as a decline. Set `INSIGHTOPS_DECLINE_PERCENT` to change the rule.

## Daily files

Save a setup once, then process each day's file with it.

1. Open a file with a confirmed mapping. On **Saved runs**, open **Save the open file's setup for
   daily use**. Enter the folder and a file name with `{date}` in it, such as `sales_{date}.csv`.
2. Process a date on the same screen, or from the command line:

```sh
python -m insightops.cli run --name "Daily sales"
python -m insightops.cli run --config configs/demo.json --date 2026-12-15
python -m insightops.cli status
```

Without `--date`, yesterday in India is processed. Use `--name` for setups saved in the app and
`--config` for a file. The demo configuration covers three cases: 2026-12-15 reconciles, nothing
arrives for 2026-12-16, and 2026-12-17 has a renamed column.

- **A file must arrive complete.** Write it under another name and rename it at the end, or choose
  the marker option and add an empty `sales_2026-12-15.csv.ready` last. With controls, all three
  files are needed, each with its own marker.
- **A changed file pauses.** Missing, new or renamed columns, other types, another date order or
  another currency need your confirmation. So do changed calculation rules.
- **Running twice is safe.** The same input keeps its run, its report and its approval. A corrected
  file with the same name becomes the next revision.
- **Nothing is approved or sent automatically.** Each run leaves a draft on **Reports**.

| Exit code | Meaning |
| --- | --- |
| 0 | Completed |
| 1 | Failed for a technical reason, or the command could not run |
| 2 | Wrong command |
| 3 | On hold, needs a person. For `status`: open exceptions |
| 4 | Waiting for the one retry |

### Schedule it

The app installs no scheduled task. To run at 08:00 with a retry at 08:15 on Windows, change the two
names below and run this in PowerShell. The computer's time zone must be India Standard Time.

```powershell
$project = "C:\path\to\PxS"
$name = "Daily sales"
$action = New-ScheduledTaskAction -Execute "$project\.venv\Scripts\python.exe" `
  -Argument "-m insightops.cli run --name `"$name`" --scheduled" -WorkingDirectory $project
$trigger = New-ScheduledTaskTrigger -Daily -At 08:00
$trigger.Repetition = (New-ScheduledTaskTrigger -Once -At 08:00 `
  -RepetitionInterval (New-TimeSpan -Minutes 15) `
  -RepetitionDuration (New-TimeSpan -Hours 1)).Repetition
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable
Register-ScheduledTask -TaskName "InsightOps $name" -Action $action -Trigger $trigger -Settings $settings
```

To remove it: `Unregister-ScheduledTask -TaskName "InsightOps Daily sales"`.

With cron, if your version supports `CRON_TZ`:

```sh
CRON_TZ=Asia/Kolkata
0,15,30 8 * * * cd /path/to/PxS && .venv/bin/python -m insightops.cli run --name "Daily sales" --scheduled
```

The extra starts are harmless: `--scheduled` allows one try and one retry per date, and the count is
kept in the store. If a file is still missing after that, supply it and process the date by hand.

## Retail controls (optional)

Attach these on **Overview** and list every store you expect, separated by commas.

- `stores.csv`: `business_date`, `store_id`, `is_open`
- `controls.csv`: `business_date`, `store_id`, `expected_count`, `expected_net_paise`

The expected values must come from another system, not from the file being checked. Once a dataset
has controls, every later revision must pass them too.

## Local model (optional)

A model served by [Ollama](https://ollama.com) on this computer can suggest column meanings and read
questions. Without one, built-in rules do both and are labelled that way. The app never downloads a
model and refuses addresses outside this computer.

For mapping, the model receives column headings and type statistics. For a question, it receives the
question, the headings and the names of the available figures. It never receives rows, and it never
writes a figure or a sentence of an answer.

After installing Ollama, this downloads the default model:

```sh
ollama pull qwen2.5:3b
```

| Variable | Default |
| --- | --- |
| `INSIGHTOPS_MODEL_PROVIDER` | `ollama` |
| `INSIGHTOPS_MODEL_URL` | `http://127.0.0.1:11434` |
| `INSIGHTOPS_MODEL` | `qwen2.5:3b` |
| `INSIGHTOPS_MODEL_TIMEOUT` | `60` (seconds) |

Tested with Ollama 0.40.25 and `qwen2.5:3b` on an RTX 3050 laptop GPU with 4 GB: about 1 to 2
seconds for a question and 6 to 9 seconds for a mapping. The first load after installing took over a
minute. Later loads took 3 to 4 seconds.

## Check

```sh
python -m pytest -q -m "not live_model"
python -m pytest -q -m live_model
python -m ruff check .
python -m scripts.benchmark
```

The second command needs a running local model and is skipped as BLOCKED without one.

## What it accepts

- UTF-8 CSV with commas, or an unprotected `.xlsx` with one sheet that you choose.
- Up to 10,000,000 bytes, 50,000 data rows and 100 columns, with headings in row 1.
- Values only. Sheets containing formulas are rejected with the cells listed.

Nothing is repaired, removed or filled in. Problems are listed with their source rows.

## Your data

To remove an example with everything made from it, use **Sources**, **Try demo**, **Delete example
data**. Reports you exported are separate files and stay where you saved them.

Files are stored in `data/`, which Git ignores. Set `INSIGHTOPS_DATA_DIR` to use another folder.
The server listens on this computer only and Streamlit usage reporting is off. All fixtures are
synthetic.

`requirements.txt` is locked from `pyproject.toml`. To update it:

```sh
uv pip compile pyproject.toml --extra dev --universal --python-version 3.11 -o requirements.txt
```

## More

- [Two-minute walkthrough](docs/walkthrough.md), with short answers to likely questions
- [Architecture, schema and one design decision per day](docs/architecture.md)
- [Acceptance scenarios and their tests](docs/acceptance.md)
- [Benchmark log](docs/benchmark.md)
- [Sample approved report](docs/sample_report.md)
- [Timing worksheet](docs/timing_worksheet.md), still to be filled in by a person
