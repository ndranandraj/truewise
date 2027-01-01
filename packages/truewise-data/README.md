# truewise-data

What graduates of US college programs earn, beside what a typical high-school graduate earns, in one
clean table. Derived from the U.S. Department of Education's
[College Scorecard](https://collegescorecard.ed.gov/), November 2026 release. No API key, no
178-column bulk files, no suppression codes to decode, and it works offline.

```bash
pip install truewise-data
```

```python
import truewise_data as tw

programs = tw.load_programs(decided_only=True)  # each undergraduate program once

# Which fields have the most programs whose graduates earn less than a typical HS graduate?
below = programs[programs.value_flag == "fails_earnings_premium"]
print(len(below), "of", len(programs))  # 3891 of 42429
below.groupby("cip_desc").size().sort_values(ascending=False).head(10)

tw.load_value_check()  # one row per campus: for looking up a college
tw.load_summary()  # national and state counts
tw.meta()  # source release, license
```

## Count programs, not rows

The Department of Education publishes earnings for a federal aid number and repeats them on every
campus that shares it. Counting campus rows therefore counts some programs several times.
`load_programs()` returns each program once and reproduces the figures on
[truewise.dev](https://truewise.dev). `load_value_check()` returns every campus row.

## Key columns

| column | meaning |
|---|---|
| `earnings` | median earnings in USD: four years after completion where published, otherwise one year |
| `earnings_horizon` | which of the two `earnings` is |
| `earnings_threshold_state` / `_national` | typical high-school graduate's earnings |
| `earnings_premium_state` / `_national` | earnings minus that line (negative = below it) |
| `value_flag` | `passes_earnings_premium` / `fails_earnings_premium` / `insufficient_data` |
| `debt_median`, `debt_to_earnings_ratio` | median debt at graduation; debt divided by annual earnings |
| `n_campuses`, `program_completers` | campuses sharing the program; completers across all of them |

All columns: [data dictionary](https://github.com/ndranandraj/truewise/blob/main/docs/DATA_DICTIONARY.md).

## What it does not say

- **Most programs have no verdict.** ED withholds figures for small groups. Those are
  `insufficient_data` with empty values, never filled in.
- **These are not ED's official results.** The comparison uses the federal earnings test's idea and
  ED's published lines. The official test uses newer graduates and narrower program definitions.
- **Graduate programs** are compared with bachelor's degree holders by the federal test, not with
  high-school graduates, so `load_programs()` leaves them out unless asked.
- Earnings cover graduates who had federal aid. They describe what was recorded, not why.

## Changes

**0.2.0**
- Data from the November 2026 College Scorecard release (0.1.0 used June 2026).
- New `load_programs()`, which counts each program once, and the columns behind it.
- **Correction:** the 0.1.0 example counted campus rows, so its counts were too high. The one-year
  earnings in 0.1.0 were also in 2022 dollars beside high-school lines in 2024 dollars. See
  [the corrections page](https://truewise.dev/updates/).

## License and citation

Code MIT. **Data CC-BY-4.0**: free to use with attribution to Truewise (<https://truewise.dev>).
Underlying figures are US federal public-domain works. Not affiliated with the U.S. Department of
Education. To cite: [10.5281/zenodo.21781702](https://doi.org/10.5281/zenodo.21781702).
