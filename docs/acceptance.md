# Acceptance scenarios and their tests

Every scenario in section 12 of the project contract, and where it is checked. All tests use
temporary stores. "Real model" marks checks that ran against `qwen2.5:3b`. Every other model reply in
the tests is simulated.

| ID | Scenario | Test |
| --- | --- | --- |
| B01 | CSV and sheet give the same counts and totals | `test_ingest`: equivalent_csv_and_sheet…; `test_runs`: equivalent_workbook… |
| B01 | Bad headings, formulas, empty and oversized files | `test_ingest`: bad_csv…, formulas_are_rejected…, row_and_column_limits, type_and_size_checks |
| B01 | Leading zeros | `test_ingest`: literals_leading_zeros… |
| B02 | Ambiguous date | `test_profile`: date_order…; `test_runs`: unclear_dates…; `test_ui_mapping`: unclear_date_order… |
| B02 | Repeated order total, legitimate repeated IDs | `test_metrics`: repeated_order_total…, legitimate_repeated_order_ids… |
| B02 | Remapping replaces old results | `test_runs`: remapping…, result_for_a_replaced_mapping… |
| B03 | Missing optional and required controls | `test_trust`: no_controls…, missing_mapping_or_controls… |
| B03 | Duplicate keys, closed stores, bad types, mismatches | `test_trust`: faulty_sales…, faulty_calendar…, faulty_controls… |
| B03 | Explicit zero | `test_trust`: matching_controls_and_explicit_zero… |
| B03 | Filters cannot bypass a hold | `test_analyst`: held_and_unmapped…; `test_ui_analysis`: held_file… |
| B04 | −10%, −9.99%, nonpositive baseline | `test_analysis`: percentage_and_decline_rule, no_percentage_without… |
| B04 | Missing dates, mixed currency, signed returns | `test_analysis`: missing_dates…, mixed_currency…, returns_and_exact… |
| B04 | Unknown groups, exact contributions | `test_analysis`: blank_and_new_groups…, contributions_rank… |
| B05 | Mapping and follow-up chat | `test_live_model` (real model); `test_analyst`: follow_up… |
| B05 | Cross-file reset | `test_analyst`: a_new_file_or_mapping…; `test_ui_analysis`: no_answers_leak… |
| B05 | Forecast, instructions in headings | `test_analyst`: forecasts…, instructions_in_headings…; `test_mapping`: heading_instructions… |
| B05 | Fabricated evidence, invalid tools, timeout, fallback | `test_analyst`: fabricated_output…, without_a_model…; `test_mapping`: adapter_times_out |
| B06 | Draft, return, revise, approve, export, change | `test_reports`: the_whole_review_journey, new_filters_or_controls… |
| B06 | Warnings survive download | `test_reports`: warning_is_on_every_exported_figure |
| B07 | Identical inputs, no duplicate reports | `test_saved_runs`: run_reconciles_compares_and_drafts_once |
| B07 | Manual and scheduled race | `test_saved_runs`: manual_and_scheduled_processes_race… (two processes) |
| B07 | Write failure and rollback | `test_saved_runs`: write_failure…; `test_storage`: failed_write… |
| B07 | Renamed column | `test_saved_runs`: renamed_column…, each_kind_of_drift |
| B07 | Missing file, one exception, one retry | `test_saved_runs`: missing_file… (simulated clock) |

Golden demonstration: scenarios 1 and 2 in `test_runs`: golden_exploratory…, 3 in `test_reports`:
golden_correction…, 4 in `test_ui_analysis`: no_answers_leak….
