"""Generate the data bundled inside the `truewise-data` pip package.

Reads data/parquet/value_check.parquet and writes, into the package's data dir:
  * value_check.parquet - clean program-level table (real institutions only), one row per campus,
                          with the row that stands for each program marked (counted_once)
  * summary.json        - national + state summary (copied from the site build)
  * meta.json           - dataset version + provenance

Keeping the bundled data small (compact columns, decided + insufficient) means the
package installs offline with no download. Run after the pipeline + summary.

Usage (from repo root):
    python -m pipeline.build_package_data
"""

from __future__ import annotations

import datetime as dt
import json
import shutil

import duckdb

from pipeline.config import PARQUET_DIR, ROOT
from pipeline.program_unit import programs_sql
from pipeline.sorted_parquet import PROGRAM_KEY, write_sorted_parquet

PKG_DATA = ROOT / "packages" / "truewise-data" / "truewise_data" / "data"
SCORECARD_RELEASE = "2026-11-02"  # College Scorecard bulk release the data derives from

COLUMNS = [
    "unitid",
    "opeid6",
    "inst_name",
    "state",
    "control",
    "cip_code",
    "cip_desc",
    "credential_level",
    "credential_desc",
    "completers_count",
    "earnings",
    "earnings_horizon",
    "earnings_threshold_state",
    "earnings_threshold_national",
    "earnings_premium_state",
    "earnings_premium_national",
    "fails_ep_state",
    "value_flag",
    "debt_median",
    "debt_to_earnings_ratio",
    "debt_payback_years",
]

# ED repeats one program's figures on every campus that shares a federal aid number, so counting rows
# counts some programs several times: 4,803 failing undergraduate rows for 3,891 programs in the
# November 2026 data. Version 0.1.0 left users to find that out. These columns say which row to count,
# by the rule every figure on the site uses (pipeline/program_unit.py).
PROGRAM_COLUMNS = ["counted_once", "n_campuses", "program_completers"]


def main() -> None:
    vc = PARQUET_DIR / "value_check.parquet"
    if not vc.exists():
        raise SystemExit("No value_check.parquet, run the pipeline first.")
    PKG_DATA.mkdir(parents=True, exist_ok=True)

    con = duckdb.connect()
    out = PKG_DATA / "value_check.parquet"
    write_sorted_parquet(
        con,
        f"""(
            SELECT {", ".join(f"v.{c}" for c in COLUMNS)},
                   p.unitid IS NOT NULL AS counted_once,
                   p.n_campuses,
                   p.completers_count AS program_completers
            FROM read_parquet('{vc}') v
            LEFT JOIN {programs_sql(vc)} p
              USING (unitid, opeid6, cip_code, credential_level)
            WHERE regexp_matches(v.unitid, '^[0-9]+$')
        )""",
        PROGRAM_KEY,
        out,
        "COMPRESSION zstd",
    )
    n = con.execute(f"SELECT count(*) FROM read_parquet('{out}')").fetchone()[0]

    summary_src = ROOT / "site" / "data" / "value_check_summary.json"
    if summary_src.exists():
        shutil.copyfile(summary_src, PKG_DATA / "summary.json")

    (PKG_DATA / "meta.json").write_text(
        json.dumps(
            {
                "dataset": "truewise-value-check",
                "scorecard_release": SCORECARD_RELEASE,
                "generated": dt.date.today().isoformat(),
                "rows": n,
                "source": "U.S. Dept. of Education College Scorecard (Field-of-Study + Institution)",
                "license": "CC-BY-4.0",
                "homepage": "https://truewise.dev",
            },
            indent=2,
        )
    )
    print(f"bundled {n:,} rows -> {out}")
    print(f"wrote -> {PKG_DATA}/summary.json, meta.json")


if __name__ == "__main__":
    main()
