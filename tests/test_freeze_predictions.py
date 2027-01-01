"""The frozen predictions: the files match their checksums, the README's figures and the published data."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from pathlib import Path

import duckdb
import pytest

from analysis import freeze_predictions as fp
from pipeline.program_unit import PUBLISHED

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "predictions" / "2027-01-01"
README = re.sub(r"\s+", " ", (FROZEN / "README.md").read_text())
SUMMARY = json.loads((FROZEN / "summary.json").read_text())


def _rows():
    with (FROZEN / "programs.csv").open(newline="") as fh:
        return list(csv.DictReader(fh))


def test_frozen_files_have_not_changed():
    lines = (FROZEN / "SHA256SUMS.txt").read_text().split("\n")
    sums = dict(reversed(line.split("  ")) for line in lines if line)
    assert set(sums) == {"programs.csv", "summary.json"}
    for name, digest in sums.items():
        assert hashlib.sha256((FROZEN / name).read_bytes()).hexdigest() == digest, name


def test_each_program_once_and_on_the_side_its_figures_say():
    rows = _rows()
    assert len({(r["opeid6"], r["cip_code"], r["credential_level"]) for r in rows}) == len(rows)
    assert {r["credential_level"] for r in rows} == {"1", "2", "3"}
    for r in rows:
        below = int(r["earnings"]) < int(r["line_state"])
        assert r["prediction"] == ("below" if below else "above")
        assert (float(r["gap_state"]) < 0) == below or float(r["gap_state"]) == 0


def test_readme_states_the_frozen_counts():
    rows = _rows()
    assert (
        f"**{len(rows):,} undergraduate programs** at {len({r['opeid6'] for r in rows}):,}"
        in README
    )
    for basis in ("four_year", "one_year"):
        mine = [r for r in rows if r["basis"] == basis]
        below = [r for r in mine if r["prediction"] == "below"]
        near = [r for r in mine if r["near_line"] == "true"]
        near_below = [r for r in below if r["near_line"] == "true"]
        n = SUMMARY["predictions"][basis]
        assert (len(mine), len(below), len(near_below), len(near) - len(near_below)) == (
            n["programs"],
            n["below"],
            n["below_near"],
            n["above_near"],
        )
        assert (
            f"| {len(mine):,} | {len(below):,} ({100 * len(below) / len(mine):.1f}%) | "
            f"{len(near_below):,} | {len(near) - len(near_below):,} |" in README
        )
    four, one = (SUMMARY["predictions"][b] for b in ("four_year", "one_year"))
    assert (
        f"{four['differs_on_national_line']} four-year rows and "
        f"{one['differs_on_national_line']} one-year rows" in README
    )
    assert f"({100 * (1 - four['below'] / four['programs']):.1f}% if nothing changes)" in README


def test_readme_states_the_past_changes():
    past = SUMMARY["past_changes"]
    for band in past["one_year"]["bands"][:-1]:
        share = f"{100 * band['below_in_newer'] / band['programs']:.0f}%"
        assert f"| {band['programs']:,} | {share} |" in README
    top = past["one_year"]["bands"][-1]
    assert f"| {top['programs']:,} | {top['below_in_newer']} programs |" in README
    assert sum(b["programs"] for b in past["one_year"]["bands"]) == past["one_year"]["programs"]
    assert (
        f"Of the {past['one_year']['below_in_older']:,} below the line in June, "
        f"{past['one_year']['below_in_both']:,} were still below it" in README
    )
    line = past["four_year_line_only"]
    assert line["earnings_changed"] == 0
    assert f"{line['changed_sides']} of {line['programs']:,} programs" in README


def test_it_was_frozen_from_the_published_data():
    """Skips once a newer release replaces the published file, which the frozen one must not follow."""
    source = PUBLISHED / "value_check.parquet"
    if hashlib.sha256(source.read_bytes()).hexdigest() != SUMMARY["value_check_sha256"]:
        pytest.skip("the published data has moved on since the freeze")
    con = fp.connect()
    fp.freeze(con, source)
    assert fp.counts(con) == SUMMARY["predictions"]
    got = con.execute(
        "SELECT opeid6, cip_code, credential_level, earnings, line_state, prediction FROM frozen "
        "ORDER BY 1, 2, 3"
    ).fetchall()
    keys = "opeid6 cip_code credential_level earnings line_state prediction".split()
    assert [tuple(map(str, r)) for r in got] == [tuple(r[k] for k in keys) for r in _rows()]
    missing = con.execute(
        f"SELECT count(*) FROM {fp.programs_sql(source)} WHERE {fp.undergrad()} "
        "AND value_flag = 'insufficient_data'"
    ).fetchall()[0][0]
    assert f"Another {missing:,} undergraduate programs have no row" in README


def test_a_frozen_file_is_never_rewritten(tmp_path):
    (tmp_path / "programs.csv").write_text("kept")
    with pytest.raises(SystemExit, match="never rewritten"):
        fp.main([str(tmp_path), "older.parquet"])
    assert (tmp_path / "programs.csv").read_text() == "kept"


def test_a_program_exactly_on_the_line_is_not_below():
    """The rule: earnings equal to the threshold are not below it."""
    con = duckdb.connect()
    got = con.execute(
        "SELECT prediction, near_line FROM (SELECT " + fp.COLUMNS.format(near=fp.NEAR) + " FROM "
        "(SELECT '1' opeid6, '1' unitid, 'A' inst_name, 'TX' state, 'Public' control, '0101' cip_code, "
        "'F' cip_desc, '3' credential_level, 'B' credential_desc, 1 n_campuses, "
        "'4yr_after_completion' earnings_horizon, 30000.0 earnings, 40 earnings_count_4yr, "
        "30000.0 earnings_threshold_state, 31000.0 earnings_threshold_national))"
    ).fetchall()
    assert got == [("above", True)]
