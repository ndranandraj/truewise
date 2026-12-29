"""Profile headlines count certificates, associate's and bachelor's only (correction, December 2026).

What these guard:
  * a non-credential program (CREDLEV 99: teacher certification, preparatory coursework) counted in
    a profile's undergraduate headline, which the national headline never counts;
  * the search card, the share image, the search description, the colleges to compare or the same
    programs in the state counting differently from the page;
  * a summary that hides where the non-credential programs went;
  * the counts the corrections log quotes, recomputed from the data.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pytest

import pipeline.build_site as bs
import pipeline.profile_copy as pc
import pipeline.profile_layout as pl
import pipeline.same_programs as sp
from pipeline.build_updates import CORRECTIONS

ROOT = Path(__file__).resolve().parent.parent


def _entry():
    title = "College pages counted some non-credential programs as undergraduate"
    return next(c for c in CORRECTIONS if c["title"] == title)


def _r(verdict, level):
    return {
        "verdict": verdict,
        "grad": level in ("4", "5", "6", "7", "8"),
        "undergrad": level in ("1", "2", "3"),
        "noncredential": level == "99",
        "horizon": "4yr_after_completion",
        "program": "X",
        "credential": "Y",
        "earnings": 50000,
        "premium": 10000,
        "debt": None,
        "payback": None,
        "completers": 10,
    }


def test_the_headline_counts_certificates_associates_and_bachelors_only():
    rows = [_r("pass", "1"), _r("fail", "99"), _r("pass", "5")]
    scope, scoped = pl.headline_rows(rows)
    assert scoped and pl.counts(scope)["pass"] == 1 and pl.counts(scope)["decided"] == 1


def test_with_no_undergraduate_verdict_the_headline_never_falls_back_to_non_credential_programs():
    rows = [_r("pass", "99"), _r("pass", "99"), _r("pass", "5"), _r("insufficient", "3")]
    scope, scoped = pl.headline_rows(rows)
    assert not scoped
    assert pl.counts(scope)["decided"] == 1, "graduate verdicts only, the non-credential ones apart"
    assert "graduate programs with bachelor" in pl.rule_line(rows)


def test_a_profile_whose_only_verdicts_are_non_credential_stops_the_build():
    with pytest.raises(SystemExit, match="only verdicts are non-credential"):
        pl.headline_rows([_r("pass", "99"), _r("insufficient", "1")])


def test_the_summary_counts_without_them_and_says_where_they_are():
    meta = {"name": "Salina Area Technical College", "state": "KS", "city": "Salina"}
    rows = [_r("pass", "1"), _r("fail", "99")] + [_r("insufficient", "99")] * 3
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", pl.summary(meta, rows, 34887, None)))
    assert "1 of 1 assessed undergraduate program" in text
    assert (
        "The 4 non-credential programs (teacher certification, preparatory coursework) are in the "
        "table, outside this count." in text
    )
    one = re.sub(r"<[^>]+>", " ", pl.summary(meta, [_r("pass", "1"), _r("fail", "99")], 1, None))
    assert "The 1 non-credential program (teacher certification, preparatory coursework) is in" in (
        re.sub(r"\s+", " ", one)
    )


def test_the_search_data_counts_the_same_way():
    assert [bs._level(c) for c in ("1", "2", "3", "4", "8", "99", None, "")] == [
        "ug",
        "ug",
        "ug",
        "grad",
        "grad",
        "nc",
        "nc",
        "nc",
    ]
    card = (ROOT / "site" / "value-check" / "index.html").read_text()
    assert 's.n_nc_programs ? "No undergraduate programs:" : "Graduate programs only:"' in card
    assert "${s.n_insuff_nc} non-credential" in card


def test_the_share_image_and_the_description_use_the_same_scope():
    for path in ("pipeline/build_college_pages.py", "pipeline/profile_copy.py"):
        src = (ROOT / path).read_text()
        assert "headline_rows(rows)" in src, path
    for path in sorted((ROOT / "pipeline").glob("*.py")):
        src = path.read_text()
        assert 'not r.get("grad")]' not in src, f"{path.name} still scopes by 'not graduate'"


def test_the_description_counts_what_the_summary_counts():
    meta = {"name": "Salina Area Technical College", "state": "KS", "city": "Salina"}
    both = pc.description(meta, [_r("pass", "1"), _r("fail", "99")])
    assert "1 of 1 assessed undergraduate program " in both, both
    graduate = pc.description(meta, [_r("fail", "99"), _r("pass", "5"), _r("pass", "7")])
    assert "2 of 2 assessed graduate programs " in graduate, graduate


def test_a_non_credential_programs_earnings_do_not_keep_a_college_from_the_same_programs_section(
    tmp_path,
):
    import duckdb

    con = duckdb.connect()
    con.execute(
        """CREATE TABLE v (unitid VARCHAR, opeid6 VARCHAR, state VARCHAR, cip_code VARCHAR,
           cip_desc VARCHAR, credential_level VARCHAR, completers_count INTEGER, earnings DOUBLE,
           earnings_horizon VARCHAR, earnings_threshold_state DOUBLE, value_flag VARCHAR)"""
    )
    passes, none, four = "passes_earnings_premium", "insufficient_data", "4yr_after_completion"
    con.executemany(
        "INSERT INTO v VALUES (?,?,'KS','1204','Cosmetology.',?,9,?,?,30000,?)",
        [
            ("1", "000001", "1", None, None, none),  # its one certificate has no earnings
            ("1", "000001", "99", 40000, four, passes),  # its non-credential program has
            ("2", "000002", "1", 41000, four, passes),  # the same certificate, elsewhere in Kansas
        ],
    )
    out = tmp_path / "v.parquet"
    con.execute(f"COPY v TO '{out}' (FORMAT parquet)")
    assert set(sp.load(con, out)) == {"1"}


def test_the_flags_stay_out_of_the_data_each_page_carries():
    from pipeline.build_profile_pilot import for_page

    rows = [_r("pass", "1"), _r("fail", "99")]
    assert all(not {"undergrad", "noncredential"} & set(r) for r in for_page(rows))
    assert [r["verdict"] for r in for_page(rows)] == ["pass", "fail"]
    assert "undergrad" in rows[0], "the rows the headline counts keep theirs"
    for path in ("pipeline/build_canonical_profiles.py", "pipeline/build_profile_pilot.py"):
        assert '"rows": for_page(static_rows)' in (ROOT / path).read_text(), path


JUNE_VC = "bb6e95ca619b625b773afbb9cf7a24284012fbeb8706652349071479fb0bf018"
NOVEMBER_VC = "20a25416df49387e80b2f47a7e960ef25d444344198a1018c4ba55f97691c302"
VC = ROOT / "published" / "value_check.parquet"


@pytest.mark.skipif(
    not VC.exists() or hashlib.sha256(VC.read_bytes()).hexdigest() != NOVEMBER_VC,
    reason="the statement is about the 2026-11-02 release",
)
def test_the_november_release_lists_no_non_credential_programs_as_the_correction_says():
    import duckdb

    levels = duckdb.sql(f"SELECT DISTINCT credential_level FROM '{VC}'").fetchall()
    assert {x[0] for x in levels} == set("12345678")
    assert "lists no non-credential programs" in _entry()["body"]


@pytest.mark.skipif(
    not VC.exists() or hashlib.sha256(VC.read_bytes()).hexdigest() != JUNE_VC,
    reason="the counts are the 2026-06-10 release's",
)
def test_the_counts_in_the_correction_reproduce_from_the_june_release(monkeypatch):
    import duckdb

    from pipeline.build_college_pages import qualifying_schools
    from pipeline.build_profile_pilot import all_profiles

    # The committed data, so this runs on a clean checkout (CI has no data/parquet).
    monkeypatch.setattr(bs, "PARQUET_DIR", ROOT / "published")
    con = duckdb.connect()
    schools, _, _ = bs.build_model(con)
    profiles = all_profiles(con)
    changed = share = moved = 0
    for u, s in qualifying_schools(schools).items():
        rows = profiles.get(u, ({}, []))[1]
        old = pl.counts([r for r in rows if not r.get("grad")])
        if not old["decided"]:
            continue
        scope, scoped = pl.headline_rows(rows)
        new = pl.counts(scope)
        if scoped and (new["pass"], new["decided"]) == (old["pass"], old["decided"]):
            continue
        changed += 1
        if not scoped:
            moved += 1
            assert s["name"] == "Alliant International University-San Diego"
            # Its graduate verdicts alone, never its non-credential ones.
            assert (new["pass"], new["decided"]) == (14, 14)
        elif old["pass"] * new["decided"] != new["pass"] * old["decided"]:
            share += 1
        if s["name"] == "Salina Area Technical College":
            meta = {"name": s["name"], "state": s["state"], "city": s.get("city")}
            text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", pl.summary(meta, rows, 1, None)))
            assert "1 of 1 assessed undergraduate program" in text
            assert "The 4 non-credential programs" in text
        # The search card counts what the page counts.
        ug = pl.undergrad(rows)
        assert (s["n_ug_pass"], s["n_ug_programs"]) == (pl.counts(ug)["pass"], len(ug))
    assert (changed, share, moved) == (95, 57, 1)
    body = _entry()["body"]
    for figure in (
        "On 95 college pages",
        "different on 57 of them",
        "On 37 the counts",
        "last one",
    ):
        assert figure in body, figure
