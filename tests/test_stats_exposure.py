"""The graduate finding: programs below the line the federal rule would set for each of them."""

from __future__ import annotations

import csv
import hashlib
import re

import duckdb
import pytest

import pipeline.build_stats_exposure as bse
from pipeline.build_updates import CORRECTIONS
from pipeline.config import ROOT
from pipeline.grad_lines import Lines

VC_COLS = (
    "unitid VARCHAR, inst_name VARCHAR, state VARCHAR, credential_level VARCHAR, credential_desc VARCHAR, "
    "cip_code VARCHAR, cip_desc VARCHAR, earnings_median_4yr DOUBLE, earnings_count_4yr DOUBLE"
)
# Worked by hand from the kept file: California computer science 70,870.39 in state and 61,545.23 elsewhere;
# social work 47,246.59 both; music (visual and performing arts) in New York, see the file.
ROWS = [
    ("100", "A", "CA", "5", "Master's Degree", "1107", "Computer Science.", 65000, 80),  # in state
    (
        "101",
        "B",
        "CA",
        "5",
        "Master's Degree",
        "4407",
        "Social Work.",
        47246,
        12,
    ),  # below both, small
    ("102", "C", "CA", "5", "Master's Degree", "4407", "Social Work.", 47247, 40),  # just above
    (
        "103",
        "D",
        "CA",
        "6",
        "Doctoral Degree",
        "1107",
        "Computer Science.",
        61000,
        40,
    ),  # below both
    ("104", "E", None, "5", "Master's Degree", "4407", "Social Work.", 20000, 40),  # no state
    ("105", "F", "CA", "4", "Post-baccalaureate Certificate", "4407", "Social Work.", 20000, 40),
    ("106", "G", "CA", "3", "Bachelor's Degree", "4407", "Social Work.", 20000, 40),
    ("107", "H", "CA", "5", "Master's Degree", "4407", "Social Work.", None, None),  # not published
    ("108", "I", "CA", "8", "Graduate Certificate", "4407", "Social Work.", 90000, 40),
]


@pytest.fixture()
def built(tmp_path, monkeypatch):
    pq = tmp_path / "parquet"
    pq.mkdir()
    con = duckdb.connect()
    con.execute(f"CREATE TABLE value_check({VC_COLS})")
    con.executemany(f"INSERT INTO value_check VALUES ({','.join('?' * 9)})", ROWS)
    con.execute(f"COPY value_check TO '{pq / 'value_check.parquet'}' (FORMAT PARQUET)")
    monkeypatch.setattr(bse, "PARQUET_DIR", pq)
    monkeypatch.setattr(bse, "SITE", tmp_path / "site")
    monkeypatch.setattr(bse, "field_slugs", lambda con: {"4407": "social-work"})
    bse.main()
    lines = Lines()
    programs, total = bse.load(duckdb.connect(), lines)
    folder = tmp_path / "site" / "findings" / "stats-grad-exposure"
    return bse.compute(programs, total, lines), folder


def _text(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def test_each_program_is_held_to_its_own_line(built):
    s, _ = built
    assert (
        s["total"] == 7
    )  # masters, doctoral, graduate certificate; not the certificate after a bachelor's
    assert s["with_earnings"] == 6
    assert s["no_state"] == 1
    assert (s["n"], s["below"]) == (5, 3)
    assert (s["low"], s["high"], s["all_away"]) == (2, 3, 2)
    assert s["by_cred"] == [("5", 3, 2), ("6", 1, 1), ("7", 0, 0), ("8", 1, 0)]
    assert (s["small"], s["small_below"]) == (1, 1)
    assert [(f["name"], f["below"], f["n"]) for f in s["fields"]] == [
        ("Computer Science", 2, 2),
        ("Social Work", 1, 3),
    ]


def test_the_figure_keeps_its_range_and_its_owner_beside_it(built):
    _, folder = built
    h = (folder / "index.html").read_text()
    box = _text(h[h.index('<div class="kf"') : h.index('<aside class="ext"')])
    assert "our estimate, not ED&rsquo;s result" in box
    assert "3 of 5 graduate programs" in box
    assert "It could be 2 to 3." in box
    assert "1 of the 3 have earnings measured for fewer than 30 graduates" in box
    assert "ED publishes no four-year earnings for 1 of 7 graduate programs" in box
    notice = _text(h[h.index('<aside class="ext"') : h.index('<nav class="sectnav"')])
    assert "No program has been tested yet." in notice and "not a forecast" in notice
    assert "—" not in h and "&mdash;" not in h
    # Nothing on the page depends on opening a section to learn that the count is a range or an estimate.
    closed = re.sub(r"(?s)<details.*?</details>", "", h)
    assert "It could be" in closed and "ED has not published its lines" in closed


def test_a_degree_with_no_program_has_no_row(built):
    _, folder = built
    h = (folder / "index.html").read_text()
    table = h[h.index('id="degree"') : h.index('id="field"')]
    assert "Doctoral degree" in table and "First professional" not in table


def test_the_file_lets_a_reader_make_both_counts_again(built):
    s, folder = built
    rows = list(csv.DictReader((folder / bse.CSV_NAME).open()))
    assert len(rows) == s["with_earnings"]
    assert all(v.strip() for r in rows for v in r.values()), "a blank cell does not say why"
    here = [r["below_that_line"] == "yes" for r in rows]
    away = [r["below_that_other_line"] == "yes" for r in rows]
    known = [r["state"] != "not on record" for r in rows]
    assert sum(here) == s["below"]
    assert sum(a and k for a, k in zip(away, known, strict=True)) == s["all_away"]
    e = next(r for r in rows if r["college"] == "E")
    assert e["line_if_half_or_more_students_in_state"] == "no state on record"
    assert e["below_that_line"] == "no state on record"


def test_the_index_lists_the_finding_under_its_present_title(built):
    _, folder = built
    page, idx = (folder / "index.html").read_text(), (folder.parent / "index.html").read_text()
    h1 = re.search(r"<h1>(.*?)</h1>", page).group(1)
    assert 'href="/findings/stats-grad-exposure/"' in idx and h1 in idx


# The November 2026 file. A new release changes every count, so the published words are checked against it only.
VC = ROOT / "published" / "value_check.parquet"
NOVEMBER = "7f4532f60490455e0a64cd5b2c151658bc0adde860240d54cc9230e1f14bc215"


@pytest.mark.skipif(
    hashlib.sha256(VC.read_bytes()).hexdigest() != NOVEMBER, reason="not the November 2026 file"
)
def test_the_correction_states_what_the_november_data_gives(monkeypatch):
    monkeypatch.setattr(bse, "PARQUET_DIR", VC.parent)
    con, lines = duckdb.connect(), Lines()
    s = bse.compute(*bse.load(con, lines), lines)
    body = next(c for c in CORRECTIONS if c["title"].startswith("Graduate-program finding: 472"))[
        "body"
    ]
    assert f"{s['below']:,} of {s['n']:,} programs are below their line" in body
    assert f"between {s['low']:,} and {s['high']:,} depending" in body
    # What the page said before, from the same file: one line for all, certificates after a bachelor's included.
    old = con.execute(
        f"""SELECT count(*), count(*) FILTER (WHERE earnings_median_4yr < 58000),
                   count(*) FILTER (WHERE earnings_median_4yr < 66000),
                   count(*) FILTER (WHERE credential_level = '4')
            FROM {bse.programs_sql(VC)} WHERE credential_level IN ('4', '5', '6', '7', '8')
              AND regexp_matches(unitid, '^[0-9]+$') AND earnings_median_4yr IS NOT NULL"""
    ).fetchall()[0]
    assert f"{old[1]:,} to {old[2]:,} of {old[0]:,} programs" in body
    assert f"included {old[3]} post-baccalaureate certificates" in body
    page = bse.render_page.__code__.co_consts
    said = " ".join(" ".join(c for c in page if isinstance(c, str)).split())
    assert f"said {old[1]:,} to {old[2]:,} of {old[0]:,} fell below" in said
