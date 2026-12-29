"""Are the earnings and the high-school lines in the same year's dollars?

From launch in July 2026 to the November 2026 data, they were not: ED's one-year earnings were in 2022
dollars and its high-school lines in 2024 dollars, so programs judged on one-year earnings looked worse
than they should have. ED states dollar years in its data dictionary, not in the data files, and nothing
here looked. Two checks now do, and each fails when it cannot tell:

  * RELEASES records, by hand, what ED's dictionary says for the release the site uses. A refresh to a
    release that is not recorded, or whose years differ, fails analysis.validate, which blocks a deploy.
    Read the FieldOfStudy_Cohort_Map and Institution_Cohort_Map sheets of
    https://collegescorecard.ed.gov/files/CollegeScorecardDataDictionary.xlsx
  * check_one_year_line() asks the data. ED counts, for each program, the graduates who earned more than
    a high-school graduate, so programs with about half their graduates above ED's line have a median
    pay close to it. If that is far from the published national line, the two do not belong together.
    June 2026: about $30,100 against $36,082. November 2026: about $35,100 against $35,678.

    python -m pipeline.dollar_years     # run by refresh.sh, on the raw files; exit 1 if they differ
"""

from __future__ import annotations

import csv
from collections.abc import Iterable
from pathlib import Path
from statistics import median

from pipeline.config import RAW_DIR, SUPPRESSION_SENTINELS

RELEASES = {
    "2026-11-02": {
        "one_year": 2024,  # graduates of 2020-21 and 2021-22, measured in 2022 and 2023
        "four_year": 2024,  # graduates of 2017-18 and 2018-19, measured in 2022 and 2023
        "high_school_lines": 2024,  # 2024 American Community Survey, five years pooled
    },
}

# Consumer Price Index for All Urban Consumers, U.S. city average, annual averages (BLS). Used only to
# say what a figure in one year's dollars is worth in another's, and always labelled as our restatement.
CPI_U = {2022: 292.655, 2024: 313.689}

MIN_GRADUATES = 100  # below this ED's counts are too coarse to place a program near the line
MIN_PROGRAMS = 100  # fewer programs near the line than this is no answer
TOLERANCE = 0.05  # two years of prices moved 7% from 2022 to 2024


def restate(amount: float, year: int, to: int) -> float:
    """`amount`, stated in `year` dollars, in `to` dollars."""
    return amount * CPI_U[to] / CPI_U[year]


def check_release(release: str) -> tuple[bool, str]:
    """(passed, detail) for the dollar years recorded for `release`."""
    years = RELEASES.get(release)
    if years is None:
        return False, f"{release} has no dollar years recorded in pipeline/dollar_years.py"
    text = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in years.items())
    return len(set(years.values())) == 1, f"dollar years: {text}"


def _num(value: str | None) -> float | None:
    value = (value or "").strip()
    if value in SUPPRESSION_SENTINELS:
        return None
    try:
        return float(value)
    except ValueError:
        return None


def implied_line(rows: Iterable[tuple[str, str, str]]) -> tuple[float | None, int]:
    """The high-school line ED used, from (median, graduates above it, graduates counted) per program."""
    near = []
    for pay, above, counted in rows:
        pay, above, counted = _num(pay), _num(above), _num(counted)
        if pay is None or above is None or counted is None or counted < MIN_GRADUATES:
            continue
        if 0.45 <= above / counted <= 0.55:
            near.append(pay)
    return (median(near), len(near)) if near else (None, 0)


def check_one_year_line(
    rows: Iterable[tuple[str, str, str]], national: float | None
) -> tuple[bool, str]:
    """(passed, detail): does ED's own one-year line agree with the national line we compare with?"""
    line, n = implied_line(rows)
    if line is None or n < MIN_PROGRAMS or not national:
        return False, f"cannot tell: {n} programs near ED's line, national line {national}"
    gap = line / national - 1
    return abs(gap) <= TOLERANCE, (
        f"ED's counts put its one-year high-school line near ${line:,.0f} ({n:,} programs); the "
        f"national line is ${national:,.0f}, a difference of {gap:+.1%}"
    )


def _columns(path: Path, names: tuple[str, ...]) -> Iterable[tuple[str, ...]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        header = next(reader)
        missing = [n for n in names if n not in header]
        if missing:
            raise SystemExit(
                f"{path.name} has no {', '.join(missing)}, so dollar years are unchecked"
            )
        at = [header.index(n) for n in names]
        for row in reader:
            yield tuple(row[i] for i in at)


def main() -> None:
    programs = RAW_DIR / "Most-Recent-Cohorts-Field-of-Study.csv"
    schools = RAW_DIR / "Most-Recent-Cohorts-Institution.csv"
    lines = {_num(v) for (v,) in _columns(schools, ("EARN_THR_NAT",))} - {None}
    if len(lines) != 1:
        raise SystemExit(f"expected one national high-school line, found {sorted(lines)}")
    rows = _columns(programs, ("EARN_MDN_1YR", "EARN_GT_THRESHOLD_1YR", "EARN_COUNT_WNE_1YR"))
    ok, detail = check_one_year_line(rows, lines.pop())
    if not ok:
        raise SystemExit(
            f"Earnings and high-school lines may be in different dollars. {detail}.\n"
            "Read the cohort maps in ED's data dictionary before going on (pipeline/dollar_years.py)."
        )
    print(f"  dollar years agree: {detail}")


if __name__ == "__main__":
    main()
