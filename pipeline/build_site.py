"""Generate the static JSON that powers the Value Check site pages.

Reads data/parquet/value_check.parquet and writes, under site/value-check/data/:
  * schools.json          - one entry per school (search index + headline counts)
  * programs/<STATE>.json  - that state's programs, grouped by UNITID, with flags

State-sharding keeps the file count small (~50) and each file a reasonable size,
so the whole thing serves statically with no backend. The web app loads schools.json
once for search, then fetches a single state file when a school is opened.

Usage (from repo root, after the pipeline has produced value_check.parquet):
    python -m pipeline.build_site
"""

from __future__ import annotations

import json
import re
from collections import defaultdict

import duckdb

from pipeline.config import PARQUET_DIR, ROOT

_URL_HOST = re.compile(
    r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*\.[a-z]{2,}$", re.I
)


def clean_school_url(raw: str | None) -> str | None:
    """A school's INSTURL as a link that goes to the school, or None when it cannot.

    ED's field is free text. It holds "NA", two addresses joined by "and", a sentence after the
    address, and an email address written as a URL: "https://imbeautyschool@gmail.com/" would send
    a reader to gmail.com. Keep the first address and drop any fragment. A value with no real host,
    or with credentials in it, gives no link rather than a wrong one.
    """
    words = (raw or "").split()
    if not words:
        return None
    first = words[0].split("#", 1)[0]
    scheme, sep, rest = first.partition("://")
    if not sep:
        scheme, rest = "", first
    elif scheme.lower() not in ("http", "https"):
        return None
    host, slash, path = rest.partition("/")
    host = host.rstrip(".")
    if not _URL_HOST.match(host):
        return None
    return f"{scheme}{sep}{host}{slash}{path}"


OUT_DIR = ROOT / "site" / "value-check" / "data"


def _round(x, n=0):
    if x is None:
        return None
    return int(round(x)) if n == 0 else round(x, n)


def display_city(city: str | None) -> str | None:
    """A city ED reports in capitals ("CANAL WINCHESTER"), in ordinary case for display.

    Eleven schools in the June 2026 release carry theirs that way, and it reached search results,
    titles and profiles as shouting. Only plain all-letter names are changed: a name whose case
    cannot be derived from its letters ("MCALLEN", "O'FALLON", "ST. LOUIS") stays as ED wrote it,
    since a wrong guess would put a misspelling where a correct, if loud, name was. The published
    parquet keeps ED's value; this is for what a reader sees.
    """
    if not city or not city.isupper():
        return city
    words = city.split()
    if not all(w.isalpha() for w in words) or any(w.startswith(("MC", "MAC")) for w in words):
        return city
    return " ".join(w.capitalize() for w in words)


def _level(credlev) -> str:
    """CREDLEV 1-3 undergraduate ("ug"), 4-8 graduate ("grad"), anything else, CREDLEV 99 in the
    data, non-credential ("nc")."""
    c = str(credlev or "")
    if c in {"1", "2", "3"}:
        return "ug"
    if c in {"4", "5", "6", "7", "8"}:
        return "grad"
    return "nc"


def build_model(con) -> tuple[dict, dict, dict]:
    """Read the parquet source and return (schools, by_state, benchmarks).

    Shared by the JSON builder (this module) and the static-HTML page builder
    (build_college_pages), so every page shows the same aggregates as the app.
    """
    vc = PARQUET_DIR / "value_check.parquet"
    if not vc.exists():
        raise SystemExit("No value_check.parquet, run the pipeline first.")
    # Real institutions only (numeric UNITID); Scorecard also carries national
    # aggregate rows we don't want as "schools".
    rows = con.execute(
        f"""
        SELECT unitid, inst_name, coalesce(state, 'ZZ') AS state, control,
               cip_code, cip_desc, credential_level, credential_desc,
               completers_count, earnings, earnings_horizon,
               earnings_threshold_state, earnings_premium_state,
               debt_median, debt_to_earnings_ratio, debt_payback_years,
               value_flag
        FROM read_parquet('{vc}')
        WHERE regexp_matches(unitid, '^[0-9]+$')
        -- unitid last so tied rows have ONE order. Without it DuckDB may return same-named
        -- institutions in a different order per process, which is what let slug assignment drift.
        -- The registry is the real guarantee; this removes the source of the nondeterminism.
        ORDER BY inst_name, cip_desc, credential_level, unitid
        """
    ).fetchall()

    schools: dict[str, dict] = {}
    by_state: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))

    for r in rows:
        (
            unitid,
            name,
            state,
            control,
            cip,
            cip_desc,
            credlev,
            cred_desc,
            completers,
            earn,
            horizon,
            thr,
            prem,
            debt,
            dte,
            payback,
            flag,
        ) = r
        if unitid is None:
            continue
        s = schools.setdefault(
            unitid,
            {
                "unitid": unitid,
                "name": name,
                "state": state,
                "control": control,
                "threshold": None,  # per-school (state HS-grad benchmark); dedupes off programs
                "n_programs": 0,
                "n_fail": 0,
                "n_pass": 0,
                "n_insufficient": 0,
                "n_insuff_ug": 0,  # insufficient-data programs, split by level
                "n_insuff_grad": 0,
                # Undergraduate counts, for the search card: the profile's summary leads with
                # undergraduate programs, so the card one click earlier must count the same ones
                # (Value Check review, 2 October 2026). "Undergraduate" is CREDLEV 1-3, as the
                # profile's headline and the national headline count it; CREDLEV 99 is not a
                # credential and is counted apart (correction, December 2026).
                "n_ug_programs": 0,
                "n_ug_pass": 0,
                "n_ug_fail": 0,
                "n_nc_programs": 0,
                "n_insuff_nc": 0,
            },
        )
        if s["threshold"] is None and thr is not None:
            s["threshold"] = _round(thr)
        s["n_programs"] += 1
        s["n_fail"] += flag == "fails_earnings_premium"
        s["n_pass"] += flag == "passes_earnings_premium"
        level = _level(credlev)
        if level == "ug":
            s["n_ug_programs"] += 1
            s["n_ug_fail"] += flag == "fails_earnings_premium"
            s["n_ug_pass"] += flag == "passes_earnings_premium"
        elif level == "nc":
            s["n_nc_programs"] += 1
        if flag == "insufficient_data":
            s["n_insufficient"] += 1
            s[f"n_insuff_{level}"] += 1

        name = (cip_desc or "").rstrip(". ")  # CIP titles carry trailing periods
        if flag == "insufficient_data":
            # Suppressed programs carry name + credential only (small), so the profile
            # can list them behind a "Not enough data" pill without bloating the shard.
            by_state[state][unitid].append(
                {"program": name, "credential": cred_desc, "flag": "insufficient"}
            )
            continue
        by_state[state][unitid].append(
            {
                "cip": cip,
                "program": name,
                "credential": cred_desc,
                "flag": flag,
                "earnings": _round(earn),
                "horizon": horizon,
                "debt": _round(debt),
                "debt_to_earnings": _round(dte, 3),
                "payback": _round(payback, 1),
                "completers": _round(completers),
            }
        )

    # Merge school identity + net-price-by-income (Affordability) from the institutions table.
    inst_path = PARQUET_DIR / "institutions.parquet"
    if inst_path.exists():
        # Repayment columns arrived later than the rest; a snapshot taken before that still
        # builds, it just has no repayment section. Select them only when present.
        have = {
            r[0]
            for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{inst_path}')").fetchall()
        }
        repay_cols = [
            "repay_completers_n",
            "repay_default",
            "repay_default_is_max",
            "repay_paid_in_full",
            "repay_paid_in_full_is_max",
            "repay_3yr_declining",
            "repay_3yr_declining_is_max",
        ]
        sel_repay = ", ".join(c if c in have else f"NULL AS {c}" for c in repay_cols)
        ident = {
            r[0]: r[1:]
            for r in con.execute(
                f"""SELECT unitid, city, school_url, enrollment, net_price_avg,
                       net_price_0_30k, net_price_30_48k, net_price_48_75k,
                       net_price_75_110k, net_price_110k_plus,
                       pell_share, first_gen_share, completion_rate,
                       {sel_repay}
                    FROM read_parquet('{inst_path}')"""
            ).fetchall()
        }
        for s in schools.values():
            row = ident.get(s["unitid"])
            if not row:
                continue
            (
                city,
                url,
                enr,
                npa,
                b1,
                b2,
                b3,
                b4,
                b5,
                pell,
                first_gen,
                compl,
                rep_n,
                rep_dflt,
                rep_dflt_max,
                rep_paid,
                rep_paid_max,
                rep_dec,
                rep_dec_max,
            ) = row
            city = display_city(city)
            # Loan repayment. ED censors small rates as "<= x", so each value ships with a
            # flag saying it is an upper bound; the site renders those as "x% or less" and
            # never averages or ranks them as if exact.
            repay = {}
            if rep_n is not None:
                repay["n"] = int(rep_n)
            for key, val, is_max in (
                ("default", rep_dflt, rep_dflt_max),
                ("paid_in_full", rep_paid, rep_paid_max),
                ("declining_3yr", rep_dec, rep_dec_max),
            ):
                if val is not None:
                    repay[key] = round(val, 4)
                    if is_max:
                        repay[key + "_is_max"] = True
            if repay:
                s["repayment"] = repay
            s["city"] = city
            s["url"] = clean_school_url(url)
            s["enrollment"] = int(enr) if enr else None
            brackets = [_round(b1), _round(b2), _round(b3), _round(b4), _round(b5)]
            if npa is not None or any(b is not None for b in brackets):
                s["net_price"] = {"avg": _round(npa), "brackets": brackets}
            # Mobility: access (Pell / first-gen share) + completion. Stored as fractions.
            if pell is not None:
                # Four places, as ED publishes them. At three, the page's own rounding rounded twice:
                # Baylor's 16.45% became 16.5% and then read 17%.
                s["pell"] = round(pell, 4)
            if first_gen is not None:
                # Kept whole: ED publishes ten places, and trimming to four rounded twice again
                # (Gadsden State's 51.495% became 51.50% and read 52%).
                s["first_gen"] = first_gen
            if compl is not None:
                s["completion"] = round(compl, 4)

    # Rule-based "hidden gem": a school that beats the national median on all three of
    # access (Pell share), completion, and the earnings-premium pass rate. Transparent
    # thresholds, no weighted index. Benchmarks are shipped so the site can explain them.
    def _pass_rate(s):
        decided = s["n_pass"] + s["n_fail"]
        return s["n_pass"] / decided if decided else None

    pell_vals = sorted(s["pell"] for s in schools.values() if s.get("pell") is not None)
    compl_vals = sorted(
        s["completion"] for s in schools.values() if s.get("completion") is not None
    )
    pr_vals = sorted(v for s in schools.values() if (v := _pass_rate(s)) is not None)

    def _median(v):
        if not v:
            return None
        m = len(v) // 2
        return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2

    med_pell, med_compl, med_pr = _median(pell_vals), _median(compl_vals), _median(pr_vals)
    benchmarks = {
        # Kept whole, as the shares are: at three places the page rounded twice (a median Pell share
        # of 43.485% became 43.5% and read 44%).
        "pell_median": med_pell,
        "completion_median": med_compl,
        "pass_rate_median": med_pr,
    }
    for s in schools.values():
        pr = _pass_rate(s)
        # Three states, not two. A school missing any of the three inputs cannot be judged against
        # the rule, and the old bool() made that False, so Compare printed "No" for 1,566 schools
        # (about a quarter) that had never been assessed. None means "insufficient data".
        known = (
            med_pell is not None
            and s.get("pell") is not None
            and s.get("completion") is not None
            and pr is not None
        )
        s["hidden_gem"] = (
            bool(s["pell"] >= med_pell and s["completion"] >= med_compl and pr >= med_pr)
            if known
            else None
        )

    return schools, by_state, benchmarks


def main() -> None:
    con = duckdb.connect()
    schools, by_state, benchmarks = build_model(con)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "programs").mkdir(exist_ok=True)

    index = sorted(schools.values(), key=lambda x: (x["name"] or "").lower())
    # The page reads a missing count as none, and most releases have no non-credential programs.
    zero = ("n_nc_programs", "n_insuff_nc")
    index = [{k: v for k, v in s.items() if v or k not in zero} for s in index]
    (OUT_DIR / "schools.json").write_text(
        json.dumps(
            {"generated": True, "benchmarks": benchmarks, "schools": index},
            separators=(",", ":"),
        )
    )
    prog_dir = OUT_DIR / "programs"
    for state, by_school in by_state.items():
        (prog_dir / f"{state}.json").write_text(json.dumps(by_school, separators=(",", ":")))
    # Neutralize any stale state file from a previous run that has no data now.
    for existing in prog_dir.glob("*.json"):
        if existing.stem not in by_state:
            existing.write_text("{}")

    print(f"schools: {len(index):,}  |  state files: {len(by_state)}")
    print(f"wrote -> {OUT_DIR}")


if __name__ == "__main__":
    main()
