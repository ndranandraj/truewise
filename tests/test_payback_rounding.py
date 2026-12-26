"""A field's typical debt as years of gain is rounded once, and alike in every DuckDB version.

Found 24 December 2026 by comparing the live site (built with DuckDB 2.0) with a local build (1.5):
the list took the median of program figures already rounded to a tenth and rounded it again. Four
majors were wrong. A tie such as 0.35 also came out as 0.4 in one version and 0.3 in the other, which
no test could see because each build only ever runs one of them. The recount of the published list is
in test_tie_order.py.
"""

from __future__ import annotations

import csv
import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from statistics import median

import duckdb
import pytest

import pipeline.build_lists as bl
import pipeline.build_site as bs
from pipeline.build_updates import CORRECTIONS

ROOT = Path(__file__).resolve().parent.parent
PUBLISHED = ROOT / "published"
SLUG = "fastest-debt-payback-majors"


def _list(tmp_path, monkeypatch, parquet_dir) -> dict[str, tuple[str, int]]:
    """The list as published: {major: (figure, programs)}, read from the CSV the builder writes."""
    monkeypatch.setattr(bl, "PARQUET_DIR", parquet_dir)
    monkeypatch.setattr(bl, "SITE", tmp_path / "site")
    con = duckdb.connect()
    bl._views(con)
    pages = {slug: page for slug, _, page in bl.build_major_lists(con, {})}
    text = (tmp_path / "site" / "data" / "lists" / bl.csv_filename(SLUG)).read_text()
    rows = list(csv.reader(text.splitlines()))[1:]
    assert pages[SLUG].count("<tr>") == len(rows) + 1, "the page and its CSV list the same majors"
    return {r[1]: (r[2], int(r[3].replace(",", ""))) for r in rows}


def _fixture(folder: Path, fields: dict[str, list[tuple[float, float]]]) -> Path:
    """Bachelor's programs from (debt, yearly gain) pairs, with the figure rounded as value_check does."""
    folder.mkdir()
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE vc(unitid VARCHAR, inst_name VARCHAR, state VARCHAR, cip_code VARCHAR, "
        "cip_desc VARCHAR, credential_level VARCHAR, credential_desc VARCHAR, earnings DOUBLE, "
        "earnings_threshold_state DOUBLE, debt_median DOUBLE, debt_payback_years DOUBLE, "
        "value_flag VARCHAR)"
    )
    n = 0
    for i, (field, pairs) in enumerate(fields.items()):
        for debt, gain in pairs:
            n += 1
            shown = Decimal(repr(debt / gain)).quantize(Decimal("0.1"), ROUND_HALF_UP)
            con.execute(
                "INSERT INTO vc VALUES (?,?,'TX',?,?,'3','Bachelor''s Degree',?,30000,?,?,"
                "'passes_earnings_premium')",
                [str(n), f"S{n}", f"{1000 + i}", field, 30000 + gain, debt, max(float(shown), 0.1)],
            )
    con.execute(f"COPY vc TO '{folder / 'value_check.parquet'}' (FORMAT PARQUET)")
    return folder


def test_the_median_is_rounded_once(tmp_path, monkeypatch):
    pq = _fixture(
        tmp_path / "pq",
        {
            # Stored as 0.3 and 0.4, so the median of the stored figures is 0.35 for the first two.
            "Truly Lower": [(3360, 10000)] * 5 + [(3600, 10000)] * 5,  # 0.348
            "Truly Higher": [(3410, 10000)] * 5 + [(3660, 10000)] * 5,  # 0.3535
            "Exact Tie": [(7000, 20000)] * 10,  # 0.35, which DuckDB 2.0's round() makes 0.3
            "Next To Nothing": [(100, 10000)] * 10,  # 0.01: shown as 0.1, never as 0 years
        },
    )
    assert _list(tmp_path, monkeypatch, pq) == {
        "Next To Nothing": ("0.1 yrs", 10),
        "Truly Lower": ("0.3 yrs", 10),
        "Exact Tie": ("0.4 yrs", 10),
        "Truly Higher": ("0.4 yrs", 10),
    }


@pytest.mark.skipif(
    bl.SCORECARD_RELEASE != "2026-11-02", reason="the correction describes this release"
)
def test_the_correction_matches_the_list(tmp_path, monkeypatch):
    got = _list(tmp_path, monkeypatch, PUBLISHED)
    body = next(c["body"] for c in CORRECTIONS if "rounding twice" in c["title"])
    assert f"the list has {len(got)} rows" in body
    business = "Business, Management, Marketing, and Related Support Services, Other"
    for field in ("Construction Engineering", "Insurance", "Information Science/Studies", business):
        assert field in body and got[field][0] == "0.4 yrs"
    assert f"Information Science/Studies ({got['Information Science/Studies'][1]} programs)" in body
    assert f"{business} ({got[business][1]})" in body


def test_the_figure_does_not_use_duckdbs_round():
    """round(0.35, 1) is 0.4 in DuckDB 1.5 and 0.3 in 2.0, so a build on 1.5 alone cannot show it."""
    assert "round(" not in bl.FIELD_PAYBACK


def test_the_lookups_national_medians_are_rounded_once(monkeypatch):
    """Shipped at three places, a median Pell share of 43.485% became 43.5% and read 44%."""
    monkeypatch.setattr(bs, "PARQUET_DIR", PUBLISHED)
    schools, _, shipped = bs.build_model(duckdb.connect())
    decided = [(s["n_pass"], s["n_pass"] + s["n_fail"]) for s in schools.values()]
    values = {
        "pell_median": [s["pell"] for s in schools.values() if s.get("pell") is not None],
        "completion_median": [
            s["completion"] for s in schools.values() if s.get("completion") is not None
        ],
        "pass_rate_median": [n / d for n, d in decided if d],
    }
    assert shipped == {k: median(v) for k, v in values.items()}


def test_nothing_averages_the_rounded_columns():
    """debt_payback_years and debt_to_earnings_ratio are rounded for display: aggregate the inputs."""
    agg = re.compile(
        r"\b(?:median|avg|sum|quantile\w*)\s*\(\s*(?:\w+\.)?(?:debt_payback_years|debt_to_earnings_ratio)"
    )
    assert agg.search("SELECT median(debt_payback_years)") and agg.search(
        "avg(v.debt_payback_years)"
    )
    found = [
        p.name
        for d in ("pipeline", "analysis")
        for p in (ROOT / d).glob("*.py")
        if agg.search(p.read_text())
    ]
    assert not found, found
