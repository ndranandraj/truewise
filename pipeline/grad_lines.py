"""The line the federal earnings test would hold each graduate program to.

The final rule (91 FR 40136, 1 July 2026; 34 CFR 668.2, page 40281) compares a graduate program with
working adults aged 25 to 34 whose highest degree is a bachelor's and who are not enrolled. Its line is the
LOWEST of three medians: the college's state, the same field in that state, and the same field nationally.
Where the Census survey has fewer than 16 people in a field and state, the line is $1 (page 40159), which no
program falls below. If fewer than half of a college's students come from its own state, only the two
national figures are used: all fields, and the same field.

ED has not published the lines it will use. PEER Center computed them from the Census survey and released
them under CC BY 4.0; the file is kept unchanged in pipeline/sources/ (see the README there). Its
survey years, 2019 to 2023, end in the year the latest of these graduates' earnings were measured, and its
dollars are 2024's, as the earnings' are. LINES records that for each release, so a refresh to a release
nobody has checked stops the build.

Post-baccalaureate certificates (credential level 4) are not here: ED's table of lines compares them with
high-school graduates (Table 5.5, page 40213).
"""

from __future__ import annotations

import csv
import hashlib
from dataclasses import dataclass
from pathlib import Path

from pipeline.build_package_data import SCORECARD_RELEASE
from pipeline.dollar_years import RELEASES

SOURCE = Path(__file__).parent / "sources" / "peer_thresholds_2019_2023.csv"
SHA256 = "aea22008170169344279b78ef015e1d19dc13ce9cfd8b4bb8bd0fcd1fa6ec147"
# release -> the dollar year of the lines, and the survey years behind them. ED's data dictionary gives
# this release's four-year earnings as measured in 2022 and 2023.
LINES = {"2026-11-02": {"dollars": 2024, "survey": "2019 to 2023"}}

GRADUATE = ("5", "6", "7", "8")  # master's, doctoral, first professional, graduate certificate
NO_FIELD = "other"  # the file's name for a field no bachelor's degree maps to
ONE_DOLLAR = "ba_state_field_1dollar_rule"
FIPS = {
    # fmt: off
    "AL": "01",
    "AK": "02",
    "AZ": "04",
    "AR": "05",
    "CA": "06",
    "CO": "08",
    "CT": "09",
    "DE": "10",
    "DC": "11",
    "FL": "12",
    "GA": "13",
    "HI": "15",
    "ID": "16",
    "IL": "17",
    "IN": "18",
    "IA": "19",
    "KS": "20",
    "KY": "21",
    "LA": "22",
    "ME": "23",
    "MD": "24",
    "MA": "25",
    "MI": "26",
    "MN": "27",
    "MS": "28",
    "MO": "29",
    "MT": "30",
    "NE": "31",
    "NV": "32",
    "NH": "33",
    "NJ": "34",
    "NM": "35",
    "NY": "36",
    "NC": "37",
    "ND": "38",
    "OH": "39",
    "OK": "40",
    "OR": "41",
    "PA": "42",
    "RI": "44",
    "SC": "45",
    "SD": "46",
    "TN": "47",
    "TX": "48",
    "UT": "49",
    "VT": "50",
    "VA": "51",
    "WA": "53",
    "WV": "54",
    "WI": "55",
    "WY": "56",
    "PR": "72",
    # fmt: on
}


@dataclass(frozen=True)
class Line:
    amount: float
    basis: str  # which figure was the lowest, in the file's own names


class Lines:
    def __init__(self, path: Path = SOURCE, release: str = SCORECARD_RELEASE):
        if release not in LINES:
            raise SystemExit(
                f"grad_lines: no lines are recorded for release {release}. Read when its four-year "
                "earnings were measured, find lines for those survey years, and add it to LINES"
            )
        if LINES[release]["dollars"] != RELEASES[release]["four_year"]:
            raise SystemExit(
                "grad_lines: the lines and the earnings are in different years' dollars"
            )
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise SystemExit(f"grad_lines: {path.name} is not the file that was checked")
        self._line = {
            (r["state"], r["field"]): Line(float(r["threshold"]), r["based_on"])
            for r in csv.DictReader(data.decode("utf-8").splitlines())
            if r["level"] == "graduate"
        }
        self.fields = {field for _, field in self._line}

    def _field(self, cip: str) -> str:
        return cip[:2] if cip[:2] in self.fields else NO_FIELD

    def in_state(self, state: str | None, cip: str) -> Line | None:
        """The line at a college with at least half its students from its own state. None when the college
        has no state on record, or one the survey file does not cover."""
        return self._line.get((FIPS.get(state or "", ""), self._field(cip)))

    def national(self, cip: str) -> Line:
        """The line at a college with fewer than half its students from its own state."""
        return self._line[("any", self._field(cip))]
