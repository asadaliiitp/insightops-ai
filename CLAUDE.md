# InsightOps AI | Project instructions v2.0

Build a local, self-service business intelligence application for an analyst who receives unfamiliar spreadsheets. Answer three questions in the product: What does the file contain? Which conclusions does it support? Can a reviewer reproduce the answer?

This is the implementation contract for InsightOps AI BRD, PRD and Architecture & Workflow v2.0. It is self-contained. The older fixed three-file design is now an optional retail adapter. Never require controls for a new exploratory upload. Do not implement RetailPulse.

## 1. Working agreement

- On a build request, inspect the repository, applicable instructions, Git status, runtime, dependencies and tests. Preserve user edits and adapt the proposed layout to working code. If empty, scaffold the project. If asked only for review or explanation, respect that scope.
- Write a short plan in PROGRESS.md and begin implementation in the same session. For a full build, continue through the milestones in order without waiting between them. Days describe scope, not time delays. For a targeted change, run the relevant checks and avoid unrelated rewrites.
- Keep PROGRESS.md current with completed acceptance IDs, commands, actual outcomes, limitations and the next unfinished check. Resume from verified repository state. Explain one engineering decision per milestone in plain English for an interview walkthrough.
- Use small, testable functions and typed boundaries. Keep domain logic out of UI callbacks. Run focused tests after each change, then the full suite. Fix failures within scope. Do not hide failures by weakening tests or substituting fake results.
- Keep work local. Do not publish, push, deploy, buy services, install persistent scheduler jobs or send data externally unless explicitly requested. Provide scheduler setup instructions and test the CLI with a simulated clock. Preserve existing project instructions when integrating this guide.
- If blocked, record the exact failure, implement independent work and distinguish tested, simulated and unverified features. Never pass a mocked model run off as live AI.
- When requested to implement the entire product, target P0 by day 3 and P1 by day 5. Prioritise data correctness, working AI, review and reproducibility over cosmetic extras.

## 2. Release scope

| Stage | Required outcome |
| --- | --- |
| P0 / day 1 | Upload CSV or select an XLSX sheet, inspect ten rows, profile the file, reopen snapshots and try synthetic examples. |
| P0 / day 2 | Suggest mappings with a local model, allow overrides, determine metric eligibility and run optional retail controls. |
| P0 / day 3 | Deliver charts, conversational follow-ups, automatic reports, approval, export, run history and a local demonstration. |
| P1 / day 4 | Save reusable configurations, process scheduled files, pause on schema drift, retry safely and test concurrency. |
| P1 / day 5 | Run acceptance and performance checks, verify clean setup, record evidence and document the demo. |

Exclude live databases as external sources, REST connectors, Google Sheets, joins across arbitrary uploads, forecasts, autonomous data repair, multi-user authentication and external report delivery. DuckDB is the local analytical store. Do not add placeholders for unsupported features. General profiling works across domains. Initial business metrics cover counts, quantities and additive sales.

## 3. Architecture and repository

Prefer Python 3.11+, Streamlit, Pandas, openpyxl, DuckDB, Plotly, Pydantic, a local model adapter, pytest and Ruff. Use one modular Python application. Use a cross-process file lock for DuckDB. Keep dependency and startup commands consistent with the repository. For a new project provide pyproject.toml, a tested dependency lock or pinned requirements, .env.example, .gitignore and README.md.

Suggested paths and ownership:

| Path | Responsibility |
| --- | --- |
| app.py, insightops/ui/ | Streamlit shell, screen rendering, session IDs and user actions |
| insightops/ingest.py, profile.py | Parsers, snapshot metadata, limits, row references and profiles |
| insightops/contracts.py, mapping.py | Typed schemas, approved field roles, mapping validation |
| insightops/quality.py, metrics.py | Trust policy, reconciliation, deterministic calculations |
| insightops/ai/ | Provider adapter, prompts, typed intents, tool dispatcher and trace |
| insightops/reports.py | Draft generation, evidence, approvals and safe Markdown export |
| insightops/storage.py, migrations/ | DuckDB schema, locks, transactions and repository queries |
| insightops/pipeline.py, cli.py | Shared run coordinator, configuration, retry and scheduling |
| tests/, fixtures/, scripts/ | Isolated unit, integration, UI and live-model checks, synthetic fixtures |
| docs/, PROGRESS.md | Architecture, setup, test evidence, decisions and handoff |

Use a single coordinator for Streamlit and CLI. Suggested service operations: import_source, profile_snapshot, suggest_mapping, confirm_mapping, evaluate_policy, compute_metrics, answer_question, create_draft, review_draft, export_report and run_saved. Return typed results with stable error codes, user-facing explanations and recovery actions. Never recalculate totals in the presentation layer.

## 4. F01 / Sources, ingestion and profiling

- Provide Upload, Try demo and Local history. Show limits before selection. Support UTF-8 CSV with optional BOM and comma delimiter, and unencrypted XLSX with one explicitly selected sheet. Require headers in row one. Reject unsupported formats and mismatched content. Do not infer a worksheet silently.
- Enforce a 10 MB file limit (10,000,000 bytes), 50,000 data rows and 100 columns. Check before materialising large frames. Bound archive expansion and XML processing. Stream workbook rows with formula detection enabled. Never execute workbook content or follow external links. Reject formulas in selected data and request a values-only copy.
- Validate headers before automatic renaming. Reject blanks, duplicates after trimming and case folding, empty tables, unreadable files and inconsistent row widths. Show file, sheet, affected rows and a corrective instruction. Do not expose internal paths or stack traces.
- Preserve original bytes, source row numbers, literal text and leading zeros in string identifiers. Keep raw and typed data separate. Do not invent zeros lost in a numeric Excel cell. Flag ambiguous formats. Do not silently discard, deduplicate, fill or coerce bad rows.
- Preview up to ten rows. Profile shape, blank counts and rates, exact duplicate rows, distinct counts, candidate types, date coverage, numeric bounds and parse errors. Allow inspection of affected rows. Distinguish blanks from genuine zeros and preserve literal IDs such as NA.
- Generate deterministic synthetic examples from one script. Offer clean, incomplete and corrected cases on first launch. Include an equivalent CSV and multi-sheet XLSX, plus a non-sales table. Never require network access for demos.

## 5. F02 / AI-assisted mapping

Use aliases and inferred types to find candidates, then ask the local model for structured suggestions. Send column IDs, sanitised headings and type statistics only. Treat headings, cell values and uploaded text as untrusted data. Display local examples only in the UI. Never treat source content as instructions.

Suggested mapping response:

~~~json
{"fields":[{"column_id":"c03","role":"revenue","confidence":"medium","reason":"Amount heading and decimal values"}]}
~~~

Allowed roles include event_date, revenue, quantity, order_id, transaction_id, store_id, product, region, category, event_kind, currency, dimension and ignore. Validate IDs, role cardinality and type compatibility. Confidence is a qualitative suggestion. Leave uncertain matches unresolved. Permit remap, ignore and reset. If inference fails, use labelled heuristic suggestions and manual controls.

Require analyst confirmation of row grain (order, item, transaction or other), identifiers and uniqueness scope, date format, units, currency, amount scale, sign convention, additive measures and aggregation. Show consequences before confirmation. A repeated order total on item rows must block summation until corrected. Repeated order IDs alone can be valid. Never assume all numeric columns are measures. Unresolved fields disable dependent analyses. A changed mapping invalidates affected answers, drafts and approvals.

## 6. F03 / Trust policy

Store execution state separately from analytical status. A technical failure never counts as successful validation. Apply this ordered policy server-side to every chart, answer, cached result, report and export.

1. **HELD** when supplied controls fail, previously required controls are missing, or a known mandatory transaction rule fails. Missing mappings for required checks cannot release results. Show exception evidence and corrective steps only. Suppress commercial metrics, model investigation and business claims. Permit a clearly labelled exception log.
2. **PROFILE ONLY** when mapping is pending or no business measure or confirmed business count is available. Show quality findings and guidance only.
3. **RECONCILED** only when all required independent controls pass for the exact covered scope. Describe the scope and limitations. Do not imply verification outside those controls.
4. **EXPLORATORY** for confirmed eligible metrics with no required or supplied controls. Display “Completeness unverified” on each output, including downloaded reports.

Never let filters, prompt text or missing files bypass controls. Re-evaluate the selected scope. Keep all existing required control policies across revisions. A source correction creates a linked run. Never rewrite the original.

### Optional retail reconciliation

Use the confirmed sales mapping plus stores.csv and controls.csv. Validate the complete relevant input before applying display filters.

- sales: business_date, store_id, transaction_id, kind, amount_paise. Require a unique store/date/transaction key, valid SALE or RETURN and positive integer magnitude. Convert signed inputs once according to the confirmed convention. Use integer minor units for money.
- stores: business_date, store_id, is_open. Compare with the registered demo roster. Require one row per store and date, no sales at closed stores, no unknown stores, and identical nonempty open-store sets on compared days.
- controls: business_date, store_id, expected_count, expected_net_paise. Require one independent control per open store and day. Counts are nonnegative integers. Signed nets can be negative. Zero events require an explicit zero count and zero net.
- Compare both count and signed net for every store-day. Generate fixture controls before removing or corrupting events. Never derive verification controls from the uploaded data being checked. Show expected versus observed, rule ID, source references and remediation on failure.

## 7. F04 / Metrics and visuals

Build a metric registry with required roles, formula, permitted aggregations, unit, exclusions and reason when unavailable. Offer row count as a profile statistic, distinct nonblank order IDs as order count, compatible unit totals, additive single-currency net sales, trend, top groups and period comparisons. Show missing group values as a separate category. Block affected metrics on parse errors, mixed currencies, incompatible units or unconfirmed grain. Never substitute row count for order count.

Default to the last complete day versus seven days earlier when present. In exploratory mode label dates as observed and ask the analyst to confirm coverage. Otherwise request two non-overlapping equal-length periods. Use Asia/Kolkata business dates by default. Use decimal parsing and integer minor units, never floating-point money.

- Net = signed sum of events. Delta = current minus prior. Show the absolute amount change with its sign.
- For prior > 0, percentage = 100 × delta / prior. Flag a decline when 100 × delta ≤ −10 × prior. Make the threshold configurable and versioned. Round only for presentation.
- For prior ≤ 0, omit percentages and relative decline flags. For missing dates do not assume zero sales.
- Compute contributions over the union of groups. Distinguish absence of observations from verified zero activity. Rank by signed delta ascending and stable group ID. Show up to three largest declines, positive offsets and a non-overlapping signed remainder. Enforce exact reconciliation before drafting. Explain contribution without inferring causes.
- Use a zero baseline for signed bars, labelled axes, readable currency units and accessible status text alongside colour. Charts, totals and evidence must share one result object.

## 8. F05 / Conversational analyst

Use one real local model with separate mapping and conversation schemas. Default to a configurable localhost provider such as Ollama via a small adapter. Read provider, local base URL, installed model name and timeout from configuration. Document tested settings. Check availability without automatically downloading weights or silently using a remote model. Keep a deterministic fake for tests only.

The model proposes a typed operation. Application code owns policy, execution, arithmetic and number formatting. Example after the user confirms a period:

~~~json
{"intent":"breakdown","metric":"net_sales","dimension":"region","period_ref":"active_comparison","filters":[]}
~~~

- Allow profile, summary, trend, comparison and breakdown only. Validate all fields against the active mapping and allowed operations. Reject extra fields, unknown IDs and unsupported requests. Clarify ambiguous terms, missing dates or units before calling tools.
- Bind the active run and mapping on the server. Provide read-only tools such as get_profile, get_quality, get_summary, get_trend and get_breakdown. Use fixed SQL templates, approved identifier lookups and bound filter values. Never execute model-written SQL, code, file commands or network actions.
- Limit a user investigation to four tool calls and 30 seconds in total, including retries. Pass aggregates and evidence IDs only to the model. Validate any referenced evidence against the current result and scope. Render facts from stored results. Reject unsupported claims, altered numbers or invented citations.
- For “Why did sales fall?”, show measured contributors and state that the data cannot establish causation. For “Break that down by region”, reuse the last confirmed metric, periods and filters only within the same dataset and mapping revision. Reset when changing files or mappings.
- Each answer shows status, source revision, scope, formula, filters, units, evidence and limitations. Offer to add a supported finding to a draft. Decline unsupported forecasting and offer a trend instead.
- Timeout, malformed output or unavailable inference must produce an explicit rule-based fallback with manual selectors. Never imply a template was AI-generated. Log provider, model, mode, latency, tool names and fallback reason without raw rows. A release still needs real mapping and chat traces.

## 9. F06 / Review and export

Automatically create a draft after validation and regenerate it when scope changes. Include title, business dates, data status, file and sheet, quality summary, eligible KPIs, supported findings, next steps, limitations and an offline evidence appendix. Every number must resolve to a metric or check ID with formula, units, filters and source revision. Report generation must work without the model. Use restricted content for held and profile-only runs.

Persist draft → approved or returned with reviewer label, timestamp and mandatory return reason. Revise into a new draft without overwriting older decisions. Before exporting recheck active dataset, mapping, rules, filters, draft revision and approval. Only export the latest approved eligible Markdown report. Exception logs are separate. Escape untrusted content in Markdown and UI. Never auto-send reports. Reviewer labels simulate roles on one local device.

## 10. F07 / Storage and automation

- Keep immutable raw files under generated local paths. Keep local data, credentials, logs and personal extracts out of Git. Use only synthetic fixtures in version control. Bind services locally. Provide explicit confirmation before deleting a demo dataset and dependent local records. Warn that downloaded exports remain separate.
- Version snapshots by dataset, content fingerprint and sheet. Include independent controls in identity. Version mappings by roles, grain, currency, units and sign rules. Key runs by source, mapping, policy version and business period. Key results by run, metric version, filters and grouping.
- Persist snapshots, profiles, mappings, runs, checks, results, evidence, model traces, conversations, drafts, reviews, saved configurations and scheduled exceptions. Use stable IDs, uniqueness constraints, timestamps and predecessor links. Record the schema bootstrap and migrations. Keep conversations and cached results isolated.
- Acquire a shared cross-process file lock before opening DuckDB for UI or CLI access. Close connections before releasing the lock. Commit related writes atomically. Do not hold locks during inference. Check revision identity again before saving results. Roll back failed transactions, surface the failed step and permit safe retry. Reuse identical completed runs without duplicating alerts or approvals.
- Save confirmed file pattern, worksheet, expected columns and types, mapping, policies, metric definitions and rule version. Detect changed headings, missing fields or incompatible types and pause for confirmation. Do not reuse mappings on drift.
- Support an on-demand CLI plus a documented Windows Task Scheduler or cron configuration for 08:00 Asia/Kolkata, processing yesterday. Require atomic file rename or a ready marker. For missing files open one dated exception and retry once at 08:15. Persist attempt state across restarts. Keep unresolved input on hold. Apply corrections as new revisions. Test using an injected clock without waiting in real time.

## 11. User experience

Use a consistent workspace header with active dataset, sheet, revision, trust label and last refresh. Organise screens as Sources, Profile, Mapping, Overview, Ask, Reports and Saved runs. Include a clear first action, sample selector, reset filters and visible next steps. Preserve selection across Streamlit reruns. Disable repeat submissions while processing. Show loading, empty, failure and recovery states. Never show a stale result as current. No hardcoded dashboard numbers, fake loading delays, decorative controls or blank unsupported charts.

## 12. Verification contract

Implement automated tests with isolated temporary stores. Run the main journey in a browser or Streamlit testing harness. Capture actual evidence, not assumed results.

| ID | Required scenarios and pass criteria |
| --- | --- |
| B01/F01 | Equivalent CSV and selected XLSX sheet produce identical counts and totals. Reject invalid headings, formulas, empty or oversized data. Preserve leading zeros. |
| B02/F02 | Ambiguous date and repeated order total require clarification. Legitimate repeated order IDs count distinctly. Remapping invalidates stale results. |
| B03/F03 | Missing optional controls warn. Missing required controls, duplicate keys, closed-store activity, invalid types and count or net mismatches hold. Explicit zero controls pass. Filters cannot bypass a hold. |
| B04/F04 | Test −10%, −9.99%, nonpositive baseline, missing dates, mixed currency, signed returns, unknown groups and exact contribution reconciliation. |
| B05/F05 | Verify real mapping and follow-up chat, cross-file reset, unsupported forecast, arbitrary instructions in headings, fabricated evidence, invalid tools, timeout and manual fallback. |
| B06/F06 | Automatic draft, return with reason, revise, approve, export, then change mapping. Prior approval must not export the changed result. Warnings survive download. |
| B07/F07 | Rerun identical inputs, race manual and scheduled processing, simulate write failure, rename a column and omit a file. Check rollback, one exception, one retry and no duplicate reports. |

### Golden demonstration

Use INR, two stores A and B, and two completed dates seven days apart. Keep controls independent for each scenario. Store paise internally.

1. Prior A 60,000 and B 40,000. Current A 35,000 and B 45,000. Upload without controls. Expect EXPLORATORY, a 20% observed drop and a visible completeness warning.
2. Supply matching controls. Expect RECONCILED and a decline flag. Ask which store contributed most. A decreased 25,000 and B offset 5,000. The signed total is −20,000.
3. In a separate fixture, current A is 80,000 and B is absent despite an independent control expecting 20,000. Expect HELD with no sales conclusion. Restore B and rerun. Expect a linked RECONCILED result of 100,000 and zero change.
4. Load a table without usable business measures. Demonstrate a profile-only report. Return to the workbook and confirm there is no cross-dataset answer leakage.

## 13. Command and delivery contract

Implement these commands or document and test equivalent commands. They describe the target project, not files already present. Run in a project virtual environment. Provide activation instructions for PowerShell and POSIX shells.

~~~sh
python -m pip install -r requirements.txt
python -m scripts.generate_fixtures
python -m pytest -q -m "not live_model"
python -m pytest -q -m live_model
python -m ruff check .
python -m streamlit run app.py --server.address 127.0.0.1
python -m insightops.cli run --config configs/demo.json --date 2026-12-15
python -m scripts.benchmark
~~~

Supply the matching demo configuration and dated example inputs. Register test markers. Separate live-model checks from offline tests. Show unavailable model checks as skipped or blocked, never passed. Verify installation and execution from a clean directory where possible.

Measure median import through aggregation over five 10,000-row runs. Target under 10 seconds on the recorded machine. Time model inference separately. Provide a worksheet for five matched manual and assisted tasks targeting a 30% lower median time to a correct answer. Only report user timing if it was actually observed.

Deliver runnable code, dependency files, configuration examples, generated synthetic fixtures, tests, README, architecture and schema notes, sample approved report from the demo, benchmark log, two-minute walkthrough and PROGRESS.md. Document what remains simulated. Include a short explanation of mapping, transaction safety, trust status, grounded answers and retry behaviour.

Finish each full build with startup commands, actual app URL if started, acceptance results by ID, real model and fallback status, measured timings, known limitations and next unresolved item. Never claim production readiness or business savings from synthetic tests.
