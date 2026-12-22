# Two-minute walkthrough

## Before you start

Do this once, a few minutes earlier.

1. Start Ollama and the app. Ask one question on any file, so the model is already loaded.
2. If **Clean sales** was used before, delete it under **Sources**, **Try demo**, **Delete example data**.
3. Fill the daily files. The second and third commands end on hold on purpose.

```powershell
python -m insightops.cli run --config configs/demo.json --date 2026-12-15
```

```powershell
python -m insightops.cli run --config configs/demo.json --date 2026-12-16
```

```powershell
python -m insightops.cli run --config configs/demo.json --date 2026-12-17
```

## The walkthrough

| Time | Do | Say |
| --- | --- | --- |
| 0:00 | **Sources**, **Try demo**, open **Clean sales** | "An unfamiliar spreadsheet arrives. First question: what is in it? Nothing is repaired or guessed." |
| 0:15 | **Mapping**. Answer the four questions, confirm | "The app suggests what columns mean. A person confirms, because a wrong meaning gives a wrong total." |
| 0:40 | **Overview**. Confirm the periods | "Sales fell 20%. Every figure says completeness unverified, because nobody has checked the file." |
| 0:55 | **Ask**: "Why did sales fall?" Then "Break that down by region" | "A small model on this laptop reads the question. Code does the sums. It shows what changed and says it cannot prove a cause." |
| 1:15 | **Overview**, **Use the example controls** | "Independent totals now match, so the label becomes reconciled, for these stores and dates only." |
| 1:30 | **Reports**. Enter a name, approve, export | "Every number carries an evidence ID. If the data changes, this approval stops working." |
| 1:45 | **Saved runs**, **Needs attention** | "Daily files run the same way. One never arrived and one has a renamed column. Both wait for a person." |

## If someone asks

- **How does mapping work?** Heading rules or the local model suggest a meaning. The model sees headings
  and type statistics, never cell values. The analyst confirms what a row is, the unit, the currency
  and how returns are written. Unanswered questions switch off the figures that depend on them.
- **What do the trust labels mean?** HELD hides all figures because a check failed. PROFILE ONLY has no
  confirmed figure. RECONCILED matches independent controls. EXPLORATORY is usable but unverified.
- **How are answers grounded?** The model may only pick one of five operations. Fixed code calculates,
  writes the sentence and attaches the evidence. An invented figure or citation has nowhere to go.
- **What if a write fails, or two runs collide?** Each write is one transaction behind a file lock, so
  it happens completely or not at all. Every step recognises work that is already there, so running
  again is safe.
- **How do retries work?** An automatic run gets one try and one retry per date. The count is saved
  before any work, so a restart cannot add more. After that a person decides.
- **Is it production-ready?** No. It is one user on one computer, tested on synthetic data. Reviewer
  names are labels, and no time saving has been measured with people.
