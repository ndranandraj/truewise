"""How much do the ranks on the ranking pages move between two releases?

ED's November 2026 release updated the one-year earnings and left the four-year ones as they were, so
the movement is measured on one-year figures, between the 2026-06-10 and 2026-11-02 releases. Each
figure pools two graduating classes and the two releases share one of them, so this is less movement
than two separate groups of graduates would show.

Prints the share of each major and degree's top 10 that was in its top 10 before, for colleges with
30 or more graduates measured, over the majors and degrees with 30 or more such colleges in both
releases. pipeline/build_rankings.py quotes it (NEW_TO_TOP10, STABILITY_GROUPS). The graduate counts
come from the newer Field-of-Study file; the older figures from that release's value_check.parquet:

    git show daf301f^:published/value_check.parquet > older.parquet
    python -m analysis.rank_stability older.parquet Most-Recent-Cohorts-Field-of-Study.csv
"""

from __future__ import annotations

import sys

import duckdb

from pipeline.program_unit import PUBLISHED

MIN_GRADUATES = 30
MIN_COLLEGES = 30


def measure(older: str, raw: str, newer: str | None = None) -> tuple[int, int, int]:
    """(majors and degrees measured, places in their top 10s, places held by a college that was in
    the top 10 before)."""
    con = duckdb.connect()
    con.execute("SET enable_progress_bar=false")

    def one_year(path):
        return (
            "SELECT DISTINCT opeid6, cip_code, credential_level, earnings_median_1yr AS e "
            f"FROM read_parquet('{path}') WHERE earnings_median_1yr IS NOT NULL "
            "AND regexp_matches(unitid, '^[0-9]+$')"
        )

    return con.execute(
        f"""WITH n AS (
              SELECT DISTINCT OPEID6 AS opeid6, CIPCODE AS cip_code, CREDLEV AS credential_level
              FROM read_csv('{raw}', all_varchar=true, header=true)
              WHERE regexp_matches(UNITID, '^[0-9]+$')
                AND try_cast(EARN_COUNT_WNE_1YR AS DOUBLE) >= {MIN_GRADUATES}),
            both_ AS (
              SELECT cip_code, credential_level, new.e AS now, old.e AS before
              FROM ({one_year(newer or PUBLISHED / "value_check.parquet")}) new
              JOIN ({one_year(older)}) old USING (opeid6, cip_code, credential_level)
              JOIN n USING (opeid6, cip_code, credential_level)),
            ranked AS (
              SELECT cip_code, credential_level,
                     rank() OVER (PARTITION BY cip_code, credential_level ORDER BY now DESC) AS r_now,
                     rank() OVER (PARTITION BY cip_code, credential_level ORDER BY before DESC) AS r_was,
                     count(*) OVER (PARTITION BY cip_code, credential_level) AS colleges
              FROM both_)
            SELECT count(DISTINCT (cip_code, credential_level)), count(*),
                   count(*) FILTER (WHERE r_was <= 10)
            FROM ranked WHERE colleges >= {MIN_COLLEGES} AND r_now <= 10"""
    ).fetchall()[0]


if __name__ == "__main__":
    groups, places, kept = measure(*sys.argv[1:3])
    print(f"{groups} majors and degrees, {places:,} places in a top 10")
    print(
        f"in the top 10 before: {kept:,} ({100 * kept / places:.0f}%); new to it: {places - kept:,}"
    )
