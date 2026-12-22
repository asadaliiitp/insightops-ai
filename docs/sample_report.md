# InsightOps report: Demo: clean sales

- File: sales\_clean.csv
- Source revision: 1, imported 22 Dec 2026, 22:00 IST
- Business dates: 15 Dec 2026 compared with 8 Dec 2026

## Data status: EXPLORATORY

Completeness unverified. No independent controls were supplied.

## Data quality

- The file has 48 rows and 10 columns. (P-shape)
- 0 row(s) exactly repeat an earlier row. (P-repeats)
- The profile raised no warnings. (P-warnings)

## Whole-file figures

| Figure | Value | Evidence |
| --- | --- | --- |
| Net sales | INR 180,000.00 (Completeness unverified) | M-net\_sales |
| Net quantity | 198 units (Completeness unverified) | M-units |

## Findings

### Net sales

15 Dec 2026 compared with 8 Dec 2026

- Net sales: INR 80,000.00 for 15 Dec 2026, against INR 100,000.00 for 8 Dec 2026. Change: −INR 20,000.00 (−20.00%). (Completeness unverified) (E-39b7b8eeb07d/total)
- This meets the decline rule: a drop of 10% or more. (Completeness unverified) (E-39b7b8eeb07d/decline)

### Net sales over time

Whole file

- Net sales went from INR 100,000.00 (8 Dec 2026) to INR 80,000.00 (15 Dec 2026). (Completeness unverified) (E-1760d1c22dd2/range)

### Net sales by Store\_ID

15 Dec 2026 compared with 8 Dec 2026

- Store\_ID A: −INR 25,000.00 (from INR 60,000.00 to INR 35,000.00). (Completeness unverified) (E-4f34d52f8b92/group1)
- Store\_ID B: +INR 5,000.00 (from INR 40,000.00 to INR 45,000.00). (Completeness unverified) (E-4f34d52f8b92/group2)

### Net sales by Region

15 Dec 2026 compared with 8 Dec 2026

- Region North: −INR 25,000.00 (from INR 60,000.00 to INR 35,000.00). (Completeness unverified) (E-27307520dbb4/group1)
- Region South: +INR 5,000.00 (from INR 40,000.00 to INR 45,000.00). (Completeness unverified) (E-27307520dbb4/group2)

### Net quantity

15 Dec 2026 compared with 8 Dec 2026

- Net quantity: 95 units for 15 Dec 2026, against 103 units for 8 Dec 2026. Change: −8 units (−7.76%). (Completeness unverified) (E-a89755440bf8/total)

### Net quantity over time

Whole file

- Net quantity went from 103 units (8 Dec 2026) to 95 units (15 Dec 2026). (Completeness unverified) (E-ebd0f426bf52/range)

## Findings added by the analyst

### Question: Why did sales fall?

15 Dec 2026 compared with 8 Dec 2026

These groups account for the change in the figures. The data cannot show what caused it.

- Net sales: INR 80,000.00 for 15 Dec 2026, against INR 100,000.00 for 8 Dec 2026. Change: −INR 20,000.00 (−20.00%). (Completeness unverified) (E-39b7b8eeb07d/total)
- This meets the decline rule: a drop of 10% or more. (Completeness unverified) (E-39b7b8eeb07d/decline)
- Store\_ID A: −INR 25,000.00 (from INR 60,000.00 to INR 35,000.00). (Completeness unverified) (E-4f34d52f8b92/group1)
- Store\_ID B: +INR 5,000.00 (from INR 40,000.00 to INR 45,000.00). (Completeness unverified) (E-4f34d52f8b92/group2)
- Region North: −INR 25,000.00 (from INR 60,000.00 to INR 35,000.00). (Completeness unverified) (E-27307520dbb4/group1)
- Region South: +INR 5,000.00 (from INR 40,000.00 to INR 45,000.00). (Completeness unverified) (E-27307520dbb4/group2)
- Category Kitchen: −INR 23,384.88 (from INR 34,791.74 to INR 11,406.86). (Completeness unverified) (E-c8844d51dd5f/group1)
- Category Bags: −INR 7,748.23 (from INR 16,313.59 to INR 8,565.36). (Completeness unverified) (E-c8844d51dd5f/group2)
- Category Stationery: −INR 3,244.41 (from INR 28,116.95 to INR 24,872.54). (Completeness unverified) (E-c8844d51dd5f/group3)
- Category Lighting: +INR 14,404.75 (from INR 16,511.27 to INR 30,916.02). (Completeness unverified) (E-c8844d51dd5f/group4)
- All other groups (1): −INR 27.23 (from INR 4,266.45 to INR 4,239.22). (Completeness unverified) (E-c8844d51dd5f/group5)
- The analyst confirmed these dates. The file cannot prove them complete.

## Not available

- Orders: No column is mapped as an order ID.

## Next steps

- Ask the data owner for independent daily counts and totals, then attach them as controls.
- Ask the owners of Store\_ID A about the decrease. The figures do not show its cause.
- Ask the owners of Region North about the decrease. The figures do not show its cause.

## Limitations

- Completeness unverified. No independent controls were supplied.
- The analyst confirmed these dates. The file cannot prove them complete.
- 6 of 8 calendar day(s) have no rows. They are left out and are not counted as zero.
- Nothing in the source file was repaired, removed or filled in.

## Evidence appendix

- File fingerprint (SHA-256): 61a81636a5c2d7fdf4c463af449a52fdb3493b1ba04864d0de465f13d02c8f9f
- Source revision: 1
- Mapping revision: 1
- Run: 3a679f25574c46b5a581e5ea30708052
- Periods and filters: revision 1

### Checks

| Check | Rule | Result |
| --- | --- | --- |
| K01 | Each transaction appears on one row | passed |

### Figures

Every row comes from source revision 1. An ID such as E-1a2b/total belongs to the row E-1a2b.

| Evidence | Figure | Formula | Unit | Periods and filters | Value |
| --- | --- | --- | --- | --- | --- |
| P-shape | Stored profile | Counted from the imported rows |  | Whole file |  |
| P-repeats | Stored profile | Counted from the imported rows |  | Whole file |  |
| P-warnings | Stored profile | Counted from the imported rows |  | Whole file |  |
| M-net\_sales | Net sales | Sum of sales minus returns, in whole minor units | INR | Whole file | INR 180,000.00 |
| M-units | Net quantity | Sum of quantity, with returns subtracted once | units | Whole file | 198 units |
| E-39b7b8eeb07d | Net sales (comparison) | Sum of sales minus returns, in whole minor units | INR | 15 Dec 2026 compared with 8 Dec 2026 | INR 80,000.00, against INR 100,000.00. Change: −INR 20,000.00 |
| E-1760d1c22dd2 | Net sales (trend) | Sum of sales minus returns, in whole minor units | INR | Whole file | 2 dated values |
| E-4f34d52f8b92 | Net sales (breakdown) | Sum of sales minus returns, in whole minor units | INR | 15 Dec 2026 compared with 8 Dec 2026 | INR 80,000.00, against INR 100,000.00. Change: −INR 20,000.00 |
| E-27307520dbb4 | Net sales (breakdown) | Sum of sales minus returns, in whole minor units | INR | 15 Dec 2026 compared with 8 Dec 2026 | INR 80,000.00, against INR 100,000.00. Change: −INR 20,000.00 |
| E-a89755440bf8 | Net quantity (comparison) | Sum of quantity, with returns subtracted once | units | 15 Dec 2026 compared with 8 Dec 2026 | 95 units, against 103 units. Change: −8 units |
| E-ebd0f426bf52 | Net quantity (trend) | Sum of quantity, with returns subtracted once | units | Whole file | 2 dated values |
| E-c8844d51dd5f | Net sales (breakdown) | Sum of sales minus returns, in whole minor units | INR | 15 Dec 2026 compared with 8 Dec 2026 | INR 80,000.00, against INR 100,000.00. Change: −INR 20,000.00 |

---

Report revision 3, approved by Demo reviewer on 22 Dec 2026, 22:00 IST. Reviewer names are labels on one computer, not verified identities.
