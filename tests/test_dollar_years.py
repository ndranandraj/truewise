"""Earnings and high-school lines must be in the same year's dollars (pipeline/dollar_years.py).

From launch to the November 2026 data they were not, for one-year earnings, and nothing noticed. The
figures here are made up; the real June and November files were checked by hand (/updates/).
"""

from __future__ import annotations

import re

import pytest

from pipeline import dollar_years as dy
from pipeline.build_package_data import SCORECARD_RELEASE
from pipeline.config import ROOT


def _programs(line: float, n: int = 2000, graduates: int = 200) -> list[tuple[str, str, str]]:
    """Programs whose median pay runs from half to one and a half times `line`, as ED would count them:
    half the graduates of a program with median pay on the line earn more than it."""
    out = []
    for i in range(n):
        pay = line * (0.5 + i / n)
        above = min(max(0.5 + (pay / line - 1), 0), 1)
        out.append((f"{pay:.0f}", f"{above * graduates:.0f}", str(graduates)))
    return out


def test_the_release_on_the_site_has_recorded_equal_dollar_years():
    ok, detail = dy.check_release(SCORECARD_RELEASE)
    assert ok, detail


def test_a_release_nobody_recorded_or_with_different_years_fails(monkeypatch):
    ok, detail = dy.check_release("2099-01-01")
    assert not ok and "no dollar years recorded" in detail
    monkeypatch.setitem(
        dy.RELEASES,
        "2099-01-01",
        {"one_year": 2022, "four_year": 2024, "high_school_lines": 2024},
    )
    assert not dy.check_release("2099-01-01")[0]


def test_restating_a_figure_uses_the_price_index_both_ways():
    assert round(dy.restate(66600, 2022, 2024), -2) == 71400
    assert dy.restate(dy.restate(100, 2022, 2024), 2024, 2022) == pytest.approx(100)


def test_the_implied_line_agrees_or_the_check_fails():
    assert dy.check_one_year_line(_programs(35000), 35678)[0]
    # The June 2026 case: ED counted against a line near $30,000 and the site used $36,082.
    ok, detail = dy.check_one_year_line(_programs(30000), 36082)
    assert not ok and "$36,082" in detail


@pytest.mark.parametrize(
    "rows, national",
    [
        ([], 35678),
        (_programs(35000, n=50), 35678),  # too few programs near the line
        (_programs(35000, graduates=20), 35678),  # too few graduates each to place a program
        ([("PS", "PS", "PS")] * 500, 35678),
        (_programs(35000), None),
    ],
)
def test_a_check_that_cannot_tell_does_not_pass(rows, national):
    ok, detail = dy.check_one_year_line(rows, national)
    assert not ok and "cannot tell" in detail


def test_a_missing_column_stops_rather_than_passes(tmp_path, monkeypatch):
    (tmp_path / "Most-Recent-Cohorts-Institution.csv").write_text("UNITID,EARN_THR_NAT\n1,35678\n")
    (tmp_path / "Most-Recent-Cohorts-Field-of-Study.csv").write_text(
        "UNITID,EARN_MDN_1YR\n1,35000\n"
    )
    monkeypatch.setattr(dy, "RAW_DIR", tmp_path)
    with pytest.raises(SystemExit, match="EARN_GT_THRESHOLD_1YR"):
        dy.main()


def test_the_refresh_and_the_deploy_gate_both_run_it():
    refresh = (ROOT / "refresh.sh").read_text()
    spine, check = refresh.index("pipeline.build_spine"), refresh.index("pipeline.dollar_years")
    assert spine < check < refresh.index("pipeline.value_check")
    assert "check_release(SCORECARD_RELEASE)" in (ROOT / "analysis" / "validate.py").read_text()


def test_the_methodology_states_the_recorded_year():
    text = re.sub(r"\s+", " ", (ROOT / "site" / "methodology" / "index.html").read_text())
    year = dy.RELEASES[SCORECARD_RELEASE]["high_school_lines"]
    assert f"the high-school lines are all stated in {year} dollars" in text
