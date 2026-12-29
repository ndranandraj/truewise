"""A college's type comes from ED's institution file (correction, December 2026).

ED's College Scorecard gives public, private nonprofit or private for-profit in two files. For six
colleges in the 2 November 2026 release they disagree, and Truewise had used the program-level one.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest

from pipeline import build_fvtge
from pipeline.build_updates import CORRECTIONS
from pipeline.program_unit import programs_sql, undergrad

ROOT = Path(__file__).resolve().parent.parent
PUBLISHED = ROOT / "published"
PACKAGE = ROOT / "packages/truewise-data/truewise_data/data/value_check.parquet"
SIX = {
    "104717": ("001074", "Private, nonprofit"),  # Grand Canyon University
    "154022": ("001881", "Public"),  # The University of Arizona Global Campus
    "154518": ("001895", "Private, nonprofit"),  # Waldorf University
    "377652": ("030844", "Private, nonprofit"),  # Valley College-Beckley
    "377661": ("026094", "Private, nonprofit"),  # Valley College-Martinsburg
    "494250": ("026094", "Private, nonprofit"),  # Valley College-Cleveland
}
LIST_WORDS = {
    "Private Non-Profit": "Private, nonprofit",
    "Private For-Profit": "Private, for-profit",
}

FOS = """UNITID,OPEID6,INSTNM,CONTROL,CIPCODE,CIPDESC,CREDLEV,CREDDESC,IPEDSCOUNT1,EARN_MDN_1YR,EARN_MDN_4YR,DEBT_ALL_STGP_EVAL_MDN
100,000100,Changed College,"Private, for-profit",0101,Computer Science.,3,Bachelor's Degree,120,40000,60000,20000
200,000200,Same College,Public,0101,Computer Science.,3,Bachelor's Degree,120,40000,60000,20000
300,000300,Unlisted College,"Private, for-profit",0101,Computer Science.,3,Bachelor's Degree,120,40000,60000,20000
400,000400,Odd Code College,Public,0101,Computer Science.,3,Bachelor's Degree,120,40000,60000,20000
"""
INST = """UNITID,INSTNM,CONTROL,CITY,STABBR,INSTURL,UGDS,EARN_THR_STATE,EARN_THR_NAT
100,Changed College,2,Testville,TX,a.edu,900,35000,36000
200,Same College,1,Testville,TX,b.edu,900,35000,36000
400,Odd Code College,NA,Testville,TX,c.edu,900,35000,36000
"""


def _rows(sql):
    return duckdb.connect().execute(sql).fetchall()


def test_the_institution_file_decides_the_type_where_it_lists_the_college(tmp_path, monkeypatch):
    import pipeline.build_spine as spine

    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "Most-Recent-Cohorts-Field-of-Study.csv").write_text(FOS)
    (raw / "Most-Recent-Cohorts-Institution.csv").write_text(INST)
    monkeypatch.setattr(spine, "DB_PATH", tmp_path / "tw.duckdb", raising=False)
    monkeypatch.setattr(spine, "PARQUET_DIR", tmp_path / "parquet", raising=False)
    monkeypatch.setattr(spine, "RAW_DIR", raw)
    spine.main()
    got = dict(_rows(f"SELECT unitid, control FROM '{tmp_path / 'parquet' / 'fos.parquet'}'"))
    assert got == {
        "100": "Private, nonprofit",
        "200": "Public",
        "300": "Private, for-profit",  # not in the institution file: the only type ED gives
        "400": "Public",  # a code the file does not define never blanks a type
    }


@pytest.mark.parametrize(
    "vc", [PUBLISHED / "value_check.parquet", PACKAGE], ids=["site", "package"]
)
def test_the_published_type_is_the_institution_files_for_the_six_colleges(vc):
    got = dict(
        _rows(
            f"SELECT DISTINCT unitid, control FROM '{vc}' "
            f"WHERE unitid IN ({', '.join(repr(u) for u in SIX)})"
        )
    )
    assert got == {u: kind for u, (_, kind) in SIX.items()}


def test_eds_reporting_list_agrees_on_all_six():
    """The correction says so, so it is checked against the list."""
    ed = dict(_rows(f"SELECT opeid6, control FROM '{PUBLISHED / 'fvtge_reporting.parquet'}'"))
    assert {o: LIST_WORDS.get(ed[o], ed[o]) for o, _ in SIX.values()} == dict(SIX.values())


def test_the_finding_says_how_many_types_differ_between_eds_two_records():
    con = build_fvtge._con()  # its "vc" counts each program once, as the finding does
    s = build_fvtge.compute(con)
    ed = dict(con.execute("SELECT opeid6, control FROM ed").fetchall())
    other = {
        o
        for o, kind in con.execute("SELECT DISTINCT opeid6, control FROM vc").fetchall()
        if o in ed and LIST_WORDS.get(ed[o], ed[o]) != kind
    }
    assert s["other_type"] == len(other) > 0
    page = " ".join((ROOT / "pipeline" / "build_fvtge.py").read_text().split())
    assert 'gives {s["other_type"]:,} of these {s["matched"]:,} colleges another type' in page


def test_the_correction_quotes_the_finding_as_it_now_stands():
    entry = next(
        c for c in CORRECTIONS if c["title"] == "Six colleges were shown with the wrong type"
    )
    s = build_fvtge.compute(build_fvtge._con())
    assert f"stays {100 * s['assoc']['expected_missing']:.1f}%" in entry["body"]
    assert len(s["cells"]) == 9 and "eight of the nine" in entry["body"]
    # 10.452%: rounded once. Through four decimals (0.1045) it would print as 10.4%.
    rate = json.loads((PACKAGE.parent / "summary.json").read_text())[
        "fail_rate_poststratified_all_programs"
    ]
    assert f"moves from 10.4% to {100 * rate:.1f}%" in entry["body"]
    assert "@" not in entry["body"]  # no placeholder left behind


def test_the_package_summary_describes_the_data_beside_it():
    """The package went out of step with itself in November 2026: that release's programs beside the
    June summary. Both files come from one published table, so the counts must agree."""
    s = json.loads((PACKAGE.parent / "summary.json").read_text())
    got = _rows(
        f"""SELECT count(*), count(*) FILTER (WHERE value_flag != 'insufficient_data'),
                   count(*) FILTER (WHERE value_flag = 'fails_earnings_premium')
            FROM {programs_sql(PUBLISHED / "value_check.parquet")} WHERE {undergrad()}"""
    )[0]
    assert got == (
        s["programs_total"],
        s["programs_decided"],
        s["programs_fail_earnings_premium"],
    )
