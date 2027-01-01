"""Freeze, before ED's first official earnings test, what today's public data says about each program.

ED will publish the first results of the federal earnings test in 2027. This writes one dated row per
undergraduate program that has published earnings now: which side of its high-school line it is on, and
how far from it. predictions/<date>/README.md says how the file will be scored. Once it is public the
file does not change; a mistake found later is described beside it.

It also measures how often programs changed sides between ED's last two releases, which is why the file
marks programs near the line. Only the one-year figures moved between those releases, and the two share
one of their two graduating classes. June 2026's one-year earnings were in 2022 dollars, so they are
restated in 2024 dollars before they meet that release's line.

    git show daf301f^:published/value_check.parquet > older.parquet
    python -m analysis.freeze_predictions predictions/2027-01-01 older.parquet
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

import duckdb

from pipeline.build_package_data import SCORECARD_RELEASE
from pipeline.dollar_years import CPI_U
from pipeline.program_unit import PUBLISHED, programs_sql, undergrad

NEAR = 0.10  # within 10% of the line, either way
BANDS = [-0.2, -0.1, 0.0, 0.1, 0.2, 0.5]  # edges of the bands the past changes are reported in

COLUMNS = """
    opeid6, unitid, inst_name, state, control, cip_code, cip_desc, credential_level, credential_desc,
    n_campuses,
    CASE earnings_horizon WHEN '4yr_after_completion' THEN 'four_year' ELSE 'one_year' END AS basis,
    CAST(earnings AS BIGINT) AS earnings,
    CASE WHEN earnings_horizon = '4yr_after_completion' THEN earnings_count_4yr END
        AS graduates_measured,
    CAST(earnings_threshold_state AS BIGINT) AS line_state,
    CAST(earnings_threshold_national AS BIGINT) AS line_national,
    round(earnings / earnings_threshold_state - 1, 4) AS gap_state,
    round(earnings / earnings_threshold_national - 1, 4) AS gap_national,
    CASE WHEN earnings < earnings_threshold_state THEN 'below' ELSE 'above' END AS prediction,
    CASE WHEN earnings < earnings_threshold_national THEN 'below' ELSE 'above' END
        AS prediction_national_line,
    abs(earnings / earnings_threshold_state - 1) <= {near} AS near_line
"""


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect()
    con.execute("SET enable_progress_bar=false")
    return con


def freeze(con, value_check: Path | str) -> None:
    """Create table `frozen`: one row per undergraduate program with a verdict today."""
    con.execute(
        f"CREATE TABLE frozen AS SELECT {COLUMNS.format(near=NEAR)} FROM {programs_sql(value_check)} "
        f"WHERE {undergrad()} AND value_flag != 'insufficient_data'"
    )


def counts(con) -> dict:
    out = {}
    for basis in ("four_year", "one_year"):
        row = con.execute(
            "SELECT count(*), count(*) FILTER (WHERE prediction = 'below'), "
            "count(*) FILTER (WHERE prediction = 'below' AND NOT near_line), "
            "count(*) FILTER (WHERE prediction = 'below' AND near_line), "
            "count(*) FILTER (WHERE prediction = 'above' AND near_line), "
            "count(*) FILTER (WHERE prediction = 'above' AND NOT near_line), "
            "count(*) FILTER (WHERE prediction != prediction_national_line) "
            f"FROM frozen WHERE basis = '{basis}'"
        ).fetchall()[0]
        keys = (
            "programs below below_clear below_near above_near above_clear differs_on_national_line"
        )
        out[basis] = dict(zip(keys.split(), row, strict=True))
    return out


def past_changes(con, older: Path | str, newer: Path | str) -> dict:
    """How often a program changed sides between two releases, by how far from the line it was."""
    restate = CPI_U[2024] / CPI_U[2022]
    con.execute(
        f"""CREATE TABLE moved AS
        SELECT o.earnings_median_1yr * {restate} / o.earnings_threshold_state - 1 AS was,
               n.earnings_median_1yr / n.earnings_threshold_state - 1 AS now
        FROM {programs_sql(older)} o
        JOIN {programs_sql(newer)} n USING (opeid6, cip_code, credential_level)
        WHERE o.{undergrad()} AND o.earnings_median_1yr > 0 AND n.earnings_median_1yr > 0
          AND o.earnings_threshold_state > 0 AND n.earnings_threshold_state > 0"""
    )
    edges = [None, *BANDS, None]
    bands = []
    for lo, hi in zip(edges, edges[1:], strict=False):
        where = " AND ".join(
            [f"was >= {lo}"] * (lo is not None) + [f"was < {hi}"] * (hi is not None)
        )
        n, below = con.execute(
            f"SELECT count(*), count(*) FILTER (WHERE now < 0) FROM moved WHERE {where}"
        ).fetchall()[0]
        bands.append({"from": lo, "to": hi, "programs": n, "below_in_newer": below})
    total, was, now, both = con.execute(
        "SELECT count(*), count(*) FILTER (WHERE was < 0), count(*) FILTER (WHERE now < 0), "
        "count(*) FILTER (WHERE was < 0 AND now < 0) FROM moved"
    ).fetchall()[0]
    # The four-year earnings are identical in the two releases, so every change there is ED's new line.
    line = con.execute(
        f"""SELECT count(*), count(*) FILTER (WHERE o.earnings_median_4yr != n.earnings_median_4yr),
            count(*) FILTER (WHERE (o.earnings_median_4yr < o.earnings_threshold_state)
                                != (n.earnings_median_4yr < n.earnings_threshold_state))
        FROM {programs_sql(older)} o
        JOIN {programs_sql(newer)} n USING (opeid6, cip_code, credential_level)
        WHERE o.{undergrad()} AND o.earnings_median_4yr > 0 AND n.earnings_median_4yr > 0
          AND o.earnings_threshold_state > 0 AND n.earnings_threshold_state > 0"""
    ).fetchall()[0]
    return {
        "one_year": {
            "programs": total,
            "below_in_older": was,
            "below_in_newer": now,
            "below_in_both": both,
            "bands": bands,
        },
        "four_year_line_only": dict(
            zip(("programs", "earnings_changed", "changed_sides"), line, strict=True)
        ),
    }


def main(argv: list[str]) -> None:
    if len(argv) != 2:
        raise SystemExit(__doc__)
    out, older = Path(argv[0]), Path(argv[1])
    target = out / "programs.csv"
    if target.exists():
        raise SystemExit(f"{target} exists. A frozen file is never rewritten.")
    newer = PUBLISHED / "value_check.parquet"
    con = connect()
    freeze(con, newer)
    out.mkdir(parents=True, exist_ok=True)
    con.execute(
        f"COPY (SELECT * FROM frozen ORDER BY opeid6, cip_code, credential_level) TO '{target}' "
        "(HEADER, DELIMITER ',')"
    )
    summary = {
        "frozen_on": out.name,
        "scorecard_release": SCORECARD_RELEASE,
        "value_check_sha256": hashlib.sha256(newer.read_bytes()).hexdigest(),
        "near_line": NEAR,
        "predictions": counts(con),
        "past_changes": past_changes(con, older, newer),
    }
    (out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    sums = [
        f"{hashlib.sha256((out / f).read_bytes()).hexdigest()}  {f}"
        for f in ("programs.csv", "summary.json")
    ]
    (out / "SHA256SUMS.txt").write_text("\n".join(sums) + "\n")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main(sys.argv[1:])
