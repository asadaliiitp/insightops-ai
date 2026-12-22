# Timing worksheet: manual against assisted

**No times have been recorded yet.** The target is a 30% lower median time to a correct answer. It
stays unproven until a person fills this in.

## Rules

1. One person does all ten attempts, using a spreadsheet program they know well for the manual ones.
2. File 1 is `fixtures/sales_clean.csv`. File 2 is `fixtures/sales_corrected.csv`. They have the same
   shape and different figures, so an answer cannot be carried over.
3. Follow the order in the table. It alternates which method goes first.
4. Start the clock with the file closed. Stop it when the answer is written down. Importing a file and
   confirming its columns count as assisted time, in the first assisted task on each file.
5. When confirming columns, enter `units` as the quantity unit. Task 4 needs it.
6. A sale adds to net sales and units. A return subtracts from both.
7. Check the answers only after all ten attempts. For a wrong answer, keep working with the clock
   running from where it stopped, until it is right.
8. Write down interruptions. Do not remove slow attempts.

## Record

Person: ____________ Date: ____________ Spreadsheet program: ____________

| Task | Question | First | Second | Manual (s) | Assisted (s) | Wrong tries |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | What are net sales for the whole file? | Manual, file 1 | Assisted, file 2 | | | |
| 2 | How much did net sales change from 8 to 15 December, in rupees and percent? | Assisted, file 1 | Manual, file 2 | | | |
| 3 | Which store fell most between those dates, and by how much? | Manual, file 1 | Assisted, file 2 | | | |
| 4 | How many net units were sold on each date, and what is the change? | Assisted, file 1 | Manual, file 2 | | | |
| 5 | Which category fell most between those dates, and by how much? | Manual, file 1 | Assisted, file 2 | | | |

## Result

| | Manual | Assisted |
| --- | --- | --- |
| Median of the five times (the third when sorted) | | |
| Total of the five times | | |

Reduction = 100 × (manual median − assisted median) ÷ manual median = ______ %

Report the totals as well. A median can hide the time spent on importing and confirming columns.
Five tasks by one person on synthetic files show a direction, not a general saving.

<details>
<summary>Answers. Open only after all ten attempts.</summary>

Calculated from the CSV files with separate code, not with the app.

| Task | File 1 | File 2 |
| --- | --- | --- |
| 1 | INR 180,000.00 | INR 200,000.00 |
| 2 | −INR 20,000.00, −20% | INR 0.00, 0% |
| 3 | Store A, −INR 25,000.00 | Store B, −INR 20,000.00 |
| 4 | 103, then 95: −8 | 118, then 98: −20 |
| 5 | Kitchen, −INR 23,384.88 | Kitchen, −INR 29,456.75 |

</details>
