"""The lines the federal rule would set for graduate programs (pipeline/grad_lines.py)."""

from __future__ import annotations

import csv

import pytest

from pipeline import grad_lines as gl


def _rows():
    with gl.SOURCE.open() as f:
        return [r for r in csv.DictReader(f) if r["level"] == "graduate"]


def test_the_file_is_the_one_that_was_checked(tmp_path):
    gl.Lines()  # the kept file passes
    changed = tmp_path / "lines.csv"
    changed.write_bytes(gl.SOURCE.read_bytes().replace(b"47246.59", b"47246.60"))
    with pytest.raises(SystemExit, match="not the file that was checked"):
        gl.Lines(changed)


def test_a_release_nobody_has_checked_stops_the_build(monkeypatch):
    with pytest.raises(SystemExit, match="no lines are recorded for release"):
        gl.Lines(release="2027-06-01")
    monkeypatch.setitem(gl.LINES, "2026-11-02", {"dollars": 2023, "survey": "2018 to 2022"})
    with pytest.raises(SystemExit, match="different years' dollars"):
        gl.Lines(release="2026-11-02")


def test_the_line_is_the_colleges_state_and_the_programs_two_digit_field():
    lines = gl.Lines()
    by = {(r["state"], r["field"]): r for r in _rows()}
    for st, cip in (("CA", "4407"), ("TX", "1107"), ("NY", "5009"), ("PR", "1312")):
        want = by[(gl.FIPS[st], cip[:2])]
        got = lines.in_state(st, cip)
        assert (got.amount, got.basis) == (float(want["threshold"]), want["based_on"])
        assert lines.national(cip).amount == float(by[("any", cip[:2])]["threshold"])
    # Texas and California differ, so the state is really used.
    assert lines.in_state("TX", "1107") != lines.in_state("CA", "1107")


def test_no_state_or_a_place_the_survey_leaves_out_has_no_line():
    lines = gl.Lines()
    assert lines.in_state(None, "4407") is None
    assert lines.in_state("GU", "4407") is None


def test_a_field_with_no_bachelors_field_gets_the_line_for_all_fields():
    lines = gl.Lines()
    assert "60" not in lines.fields  # medical residency programs
    assert lines.national("6001") == lines.national("0000")
    assert lines.in_state("CA", "6001").basis == "ba_state"


def test_every_state_and_field_has_a_line_and_the_national_field_never_raises_one():
    """The rule takes the lowest, so an in-state line is never above the same field's national figure."""
    lines = gl.Lines()
    assert len(gl.FIPS) == len(set(gl.FIPS.values())) == 52
    for st in gl.FIPS:
        for field in lines.fields:
            here = lines._line[(gl.FIPS[st], field)]
            away = lines._line[("any", field)]
            assert here.amount > 0
            if here.basis == gl.ONE_DOLLAR:
                assert here.amount == 1
            elif away.basis == "ba_national_field":
                assert here.amount <= away.amount, (st, field)
