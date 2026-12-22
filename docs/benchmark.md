# Benchmark log

Written by `python -m scripts.benchmark --save` on 22 Dec 2026, 22:30 IST.

- Computer: Windows 11, 16 logical processors
- Versions: Python 3.12.4, duckdb 2.0.1, pandas 3.1.2, streamlit 1.59.1

## Import through aggregation

5 runs of 10,000 synthetic rows and 10 columns, each on an empty store. Every total matched an independent sum.

| Step | Median | Fastest | Slowest |
| --- | --- | --- | --- |
| Total | 1.64 s | 1.62 s | 1.70 s |
| Import and profile | 0.33 s | 0.32 s | 0.34 s |
| Save the confirmed mapping | 0.07 s | 0.07 s | 0.07 s |
| Checks, figures and first draft | 0.75 s | 0.75 s | 0.81 s |
| Confirm periods and draft again | 0.36 s | 0.35 s | 0.36 s |
| Comparison, trend and every split | 0.12 s | 0.12 s | 0.13 s |

Target: a median under 10 seconds. **Met**, at 1.64 seconds.

Not included: starting Python, drawing the screen and the time a person needs to confirm.

## Local model

Model `qwen2.5:3b`, already loaded, five times each.

| Step | Median | Fastest | Slowest |
| --- | --- | --- | --- |
| Suggest a mapping | 9.41 s | 7.82 s | 9.64 s |
| Answer a question | 1.23 s | 1.19 s | 1.31 s |
