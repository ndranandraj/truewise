# Before the first official earnings test: what the public data says now

Frozen on **1 January 2027**, before the U.S. Department of Education (ED) published any official
result of the federal earnings test. ED has said it will publish the first results in 2027.

`programs.csv` has one row for each of **42,429 undergraduate programs** at 4,046 institutions (six-digit
federal aid numbers) whose graduates' earnings are public today. It records which side of the
high-school line each program is on, and how far from it. When ED's results are out, they will be
compared with this file by the rules below.

This is the simplest possible prediction: **nothing changes sides.** It is not ED's result, it does not
say a program will lose federal loans, and it is not advice about any college.

## What the file says

| | Programs | Below the line | Of those, within 10% of it | Above, but within 10% |
|---|---|---|---|---|
| Four-year earnings (the main set) | 37,158 | 2,637 (7.1%) | 1,114 | 1,567 |
| One-year earnings only | 5,271 | 1,254 (23.8%) | 472 | 559 |

Another 104,257 undergraduate programs have no row, because their earnings or their line is not
published. They are unknown, not passes.

## Why results will differ

| | This file | The official test (34 CFR 668.2 and 668.403, 91 FR 40136) |
|---|---|---|
| Graduates | Classes of 2017-18 and 2018-19 (four-year figures) | The class four award years before the latest earnings data, with earlier classes added when it has fewer than 30 students |
| Program | Federal aid number, four-digit field, credential level | The same, but by six-digit field, widened to four digits only for small programs |
| Line | ED's published high-school line for the college's state | The state line for the year of the earnings, or the national line where fewer than half of students come from the state |

`prediction_national_line` gives each answer against the national line: 698 four-year rows and 271
one-year rows would change.

## How often programs have changed sides before

Between ED's June and November 2026 releases, 27,727 undergraduate programs have a one-year figure in
both. The two releases share one of their two graduating classes. June's earnings are restated in 2024
dollars with the Consumer Price Index.

| In June, compared with the line | Programs | Below it in November |
|---|---|---|
| More than 20% below | 4,036 | 79% |
| 10 to 20% below | 2,372 | 50% |
| Up to 10% below | 2,711 | 26% |
| Up to 10% above | 2,846 | 12% |
| 10 to 20% above | 2,555 | 5% |
| 20 to 50% above | 5,376 | 1% |
| 50% or more above | 7,831 | 3 programs |

Of the 9,119 below the line in June, 5,097 were still below it in November. This describes one change of
release, on one-year earnings, for classes that finished around the pandemic. It is not a rate to expect
in 2027. It is the reason a "below" here is a weaker statement than an "above".

The line moves too. ED's four-year earnings were the same in both releases, and 248 of 37,158 programs
still changed sides because ED updated the line.

## How it will be scored

Written before any result was public.

1. **What is compared.** ED's first *final* results. Any draft is compared too and labelled as a draft.
2. **Matching.** By six-digit OPEID, four-digit field and credential level. Where ED has several six-digit
   fields inside one row here, the row is matched if they all agree, and otherwise counted as "mixed" and
   reported separately.
3. **The main figures**, for four-year rows: of programs marked below, the share ED finds failing; and of
   programs ED finds failing, the share marked below. Overall accuracy is reported only beside the
   accuracy of marking every program "above" (92.9% if nothing changes), because that alone looks
   impressive.
4. **By distance from the line**, near (within 10%) and clear, and for one-year rows separately.
5. **Why rows changed**, where ED's figures allow it: new earnings, a new line, or the national line.
6. **What nobody could see.** How many programs ED judges that have no row here, and how many fail.
7. Everything is reported whatever it shows, including if the file does badly.

Graduate programs are left out: the test compares them with bachelor's degree holders, and ED has not
published those lines.

## Files

- `programs.csv`: the frozen rows. `gap_state` is earnings divided by the state line, minus one.
  `near_line` is true within 10% either way.
- `summary.json`: the counts above, and the checksum of the data they came from.
- `SHA256SUMS.txt`: checksums. Once public, none of these files change. A mistake found later is
  described in this README under a dated heading.

Built by `analysis/freeze_predictions.py` from ED's 2 November 2026 College Scorecard release. Data
CC-BY-4.0, from US federal public-domain sources. Truewise is not affiliated with the U.S. Department of
Education.
