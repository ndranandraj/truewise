"""A post-baccalaureate certificate carries its own flag from the data to the pages (December 2026)."""

from __future__ import annotations

import json

import duckdb

from pipeline.build_profile_pilot import BUILD_ONLY, _row_from
from pipeline.config import ROOT

VC = ROOT / "published" / "value_check.parquet"


def _published(level: str) -> dict:
    con = duckdb.connect()
    cur = con.execute(
        f"SELECT * FROM '{VC}' WHERE credential_level = ? AND value_flag = 'passes_earnings_premium' "
        "ORDER BY unitid, cip_code LIMIT 1",
        [level],
    )
    names = [d[0] for d in cur.description]
    return dict(zip(names, cur.fetchall()[0], strict=True))


def test_only_level_four_is_flagged_and_it_is_still_a_graduate_row():
    flags = {}
    for level in ("1", "3", "4", "5", "8"):
        row = _row_from(_published(level))
        flags[level] = (row["postbacc"], row["grad"])
    assert flags == {
        "1": (False, False),
        "3": (False, False),
        "4": (True, True),
        "5": (False, True),
        "8": (False, True),
    }


def test_the_flag_stays_in_the_build():
    """The notes are written in the HTML, so the browser's copy of the rows does not need it."""
    assert "postbacc" in BUILD_ONLY
    row = {k: v for k, v in _row_from(_published("4")).items() if k not in BUILD_ONLY}
    assert "postbacc" not in json.dumps(row)
