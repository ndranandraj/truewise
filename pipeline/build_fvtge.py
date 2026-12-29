"""Finding: which colleges had not filed their FVT/GE data, and what the Scorecard shows about them.

Built from two committed sources:
  * published/fvtge_reporting.parquet: ED's list of which of the seven required FVT/GE file
    components each institution had submitted, as compiled on 6 August 2026 (see
    pipeline/build_fvtge_source.py for provenance).
  * published/value_check.parquet: our program-level College Scorecard earnings test.

Two things are published, and they are kept separate on purpose:
  1. ED's reporting status, restated. Counts by sector, component and state, plus every institution
     on ED's list, searchable and downloadable. "Submitted" is ED's word for "a file arrived"; ED has
     not judged completeness. Nothing here says an institution's data is complete or incomplete.
  2. An association in OUR data. Programs at institutions ED lists with components not submitted
     fail the Scorecard earnings-premium test more often. Part of that is composition (more
     for-profit, more certificates), so the page leads with a comparison standardised to sector and
     credential. It is an association, it uses Scorecard earnings rather than any FVT/GE filing, and
     it is not evidence that a missing file hides anything.

Writes site/findings/fvtge-reporting/ (page, institutions.json for the search, CSV).

Usage:
    python -m pipeline.build_fvtge
"""

from __future__ import annotations

import csv
import json
from collections import Counter

import duckdb

from pipeline.build_college_pages import (
    BASE,
    BEACON,
    FOOTER,
    STATE_NAMES,
    esc,
    head,
    sectnav_script,
    state_label,
)
from pipeline.build_fvtge_source import AUG, DEC
from pipeline.build_package_data import SCORECARD_RELEASE
from pipeline.config import ROOT
from pipeline.og_images import card as render_card
from pipeline.program_unit import programs_sql
from pipeline.search_copy import fit
from pipeline.tokens_gen import BAD as OG_BAD

SITE = ROOT / "site"
PUBLISHED = ROOT / "published"
SLUG = "fvtge-reporting"
OUT_DIR = SITE / "findings" / SLUG
# The dateline. UPDATED_ON is an editorial date: advance it when the finding's wording, figures or
# presentation change, never automatically on a cosmetic or unrelated deploy. The data's own date
# ("as of 6 August 2026") comes from ED's compile date and is separate.
PUBLISHED_ON = "23 Sep 2026"
UPDATED_ON = "27 Dec 2026"
# Every version of ED's list that has been counted by this page's method: (compiled, published, listed,
# with a 2024 or 2025 component not submitted). The last one is the finding's and comes from the data.
# August's is checked against its kept file, and the others against ED's spreadsheets where those are
# in data/raw (tests/test_fvtge.py).
EARLIER_VERSIONS = [
    ("2026-08-06", "2026-08-11", 4635, 1932),
    ("2026-08-25", "2026-08-28", 4635, 1796),
    ("2026-09-21", "2026-09-25", 4635, 1551),
    ("2026-10-05", "2026-10-08", 4674, 1396),
    ("2026-11-09", "2026-11-16", 4702, 1218),
]
ED_PAGE = (
    "https://fsapartners.ed.gov/knowledge-center/library/electronic-announcements/2026-08-11/"
    "guidance-fvt/ge-data-reporting-stats-early-implementation-and-next-steps-publication"
)

COMPONENT_LABELS = [
    ("total2223", "Student file, total amounts, 2022-23"),
    ("program2324", "Program file, 2023-24"),
    ("annual2324", "Student file, annual amounts, 2023-24"),
    ("total2324", "Student file, total amounts, 2023-24"),
    ("program2425", "Program file, 2024-25"),
    ("annual2425", "Student file, annual amounts, 2024-25"),
    ("total2425", "Student file, total amounts, 2024-25"),
]
PRIOR = [k for k, _ in COMPONENT_LABELS]  # the seven 2024 and 2025 components
CURRENT_LABELS = [
    ("program2526", "Program file, 2025-26"),
    ("annual2526", "Student file, annual amounts, 2025-26"),
    ("total2526", "Student file, total amounts, 2025-26"),
]
CURRENT = [k for k, _ in CURRENT_LABELS]
SUB, NS, NRS, GONE = (
    "Submitted",
    "Not Submitted",
    "Not Required*",
    "Update: No Longer Required",
)
# ED's definitions, quoted exactly from the Variable Definitions sheet of the finding's list. ED
# widened "No Longer Required" after October, from inactive OPEIDs to its own revised calculation, so
# the page never calls those colleges closed.
ED_DEF = {
    SUB: "Indicates the institution has submitted the associated file at the time these data were "
    "compiled. This does not indicate that the submission was complete or accurate; the onus remains "
    "on institutions to ensure that their submissions are complete and accurate.",
    NS: "Indicates the institution has not submitted the associated file at the time these data were "
    "compiled, and that the Department's records indicate that the institution is expected to submit "
    "the associated file to be compliant with ED's regulations.",
    NRS: "Indicates that the associated file is not required to be reported by the institution at the "
    "current time. However, the asterisk represents that the institution may be required to report the "
    "file during a future Reporting Cycle if the institution meets the reporting requirements under "
    "the Department's regulations.",
    GONE: "Indicates that an institution is no longer required to report FVT data. This may occur for "
    "a variety of reasons, including institutional closure/mergers that occurred after August 6th, "
    "2026, or because of system enhancements that were implemented to improve the Department's process "
    "for conducting the aggregation process described in the regulation and associated guidance.",
}
OUR_LABEL = {
    SUB: "Submitted",
    NS: "Not submitted",
    NRS: "Not required at present",
    GONE: "No longer required",
}
SECTOR_ORDER = ["Public", "Private Non-Profit", "Private For-Profit", "Foreign"]
SECTOR_LABEL = {
    "Public": "Public",
    "Private Non-Profit": "Private nonprofit",
    "Private For-Profit": "Private for-profit",
    "Foreign": "Foreign institutions",
}
CRED_ORDER = ["Undergraduate Certificate or Diploma", "Associate's Degree", "Bachelor's Degree"]
CRED_LABEL = {
    "Undergraduate Certificate or Diploma": "Undergraduate certificate",
    "Associate's Degree": "Associate's degree",
    "Bachelor's Degree": "Bachelor's degree",
}


# ED's words, quoted exactly from the spreadsheet's Overview and Frequencies sheets.
def _con(ed_path=None, vc_path=None):
    con = duckdb.connect()
    ed = ed_path or PUBLISHED / "fvtge_reporting.parquet"
    vc = vc_path or PUBLISHED / "value_check.parquet"
    cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{ed}')").fetchall()]
    # The page's count is the 2024 and 2025 one. August's list had only that and called it num_miss.
    alias = "" if "num_miss" in cols else ", num_miss_prior AS num_miss"
    con.execute(f"CREATE VIEW ed AS SELECT *{alias} FROM read_parquet('{ed}')")
    con.execute(
        # Each program counted once (pipeline/program_unit.py); the join to ED's list is by OPEID6.
        f"CREATE VIEW vc AS SELECT * FROM {programs_sql(vc)} WHERE regexp_matches(unitid, '^[0-9]+$')"
    )
    return con


def compute(con) -> dict:
    q = lambda sql: con.execute(sql).fetchall()  # noqa: E731
    # "Submitted no file" counts colleges with no component marked Submitted: every required one
    # was Not Submitted and the rest Not Required. "All seven" (num_miss = 7) is a subset of it.
    none_filed_sql = "count(*) FILTER (WHERE num_miss > 0 AND NOT (total2223 = 'Submitted' OR program2324 = 'Submitted' OR annual2324 = 'Submitted' OR total2324 = 'Submitted' OR program2425 = 'Submitted' OR annual2425 = 'Submitted' OR total2425 = 'Submitted'))"
    total, missing, all7, none_filed = q(
        "SELECT count(*), count(*) FILTER (WHERE num_miss > 0), count(*) FILTER (WHERE num_miss = 7), "
        f"{none_filed_sql} FROM ed"
    )[0]
    compiled = q("SELECT any_value(compiled) FROM ed")[0][0]

    sectors = []
    for control, n, m, a, nf in q(
        "SELECT control, count(*), count(*) FILTER (WHERE num_miss > 0), "
        f"count(*) FILTER (WHERE num_miss = 7), {none_filed_sql} FROM ed GROUP BY 1"
    ):
        sectors.append({"sector": control, "n": n, "missing": m, "all7": a, "none_filed": nf})
    sectors.sort(
        key=lambda s: SECTOR_ORDER.index(s["sector"]) if s["sector"] in SECTOR_ORDER else 99
    )

    def by_status(labels) -> list[dict]:
        out = []
        for key, label in labels:
            n = dict(q(f"SELECT {key}, count(*) FROM ed GROUP BY 1"))
            unknown = set(n) - set(OUR_LABEL)
            if unknown:
                raise SystemExit(f"{key} has statuses this page does not describe: {unknown}")
            out.append(
                {
                    "key": key,
                    "label": label,
                    "not_submitted": n.get(NS, 0),
                    "not_now": n.get(NRS, 0),
                    "gone": n.get(GONE, 0),
                }
            )
        return out

    components = by_status(COMPONENT_LABELS)

    states = [
        {"state": s, "n": n, "missing": m, "all7": a, "none_filed": nf}
        for s, n, m, a, nf in q(
            "SELECT stabbr, count(*), count(*) FILTER (WHERE num_miss > 0), "
            f"count(*) FILTER (WHERE num_miss = 7), {none_filed_sql} FROM ed GROUP BY 1 ORDER BY 3 DESC, 1"
        )
    ]

    matched = q("SELECT count(DISTINCT e.opeid6) FROM ed e JOIN vc v USING (opeid6)")[0][0]
    # The list's own type counts colleges by sector; the comparison below uses College Scorecard's,
    # because it is per program. ED's two records do not always agree, so the page says how often.
    other_type = q(
        """SELECT count(DISTINCT e.opeid6) FROM ed e JOIN vc v USING (opeid6)
           WHERE v.control <> CASE e.control WHEN 'Private Non-Profit' THEN 'Private, nonprofit'
                                             WHEN 'Private For-Profit' THEN 'Private, for-profit'
                                             ELSE e.control END"""
    )[0][0]

    # The association. Undergraduate programs with an earnings verdict, at institutions on ED's list:
    # the high-school line is the test for these, and the method and the nine-group table say so.
    # Until November 2026 the three figures above the table counted graduate programs too.
    con.execute(
        """CREATE OR REPLACE TEMP VIEW judged AS
        SELECT v.control AS sector, v.credential_desc AS cred, e.num_miss > 0 AS missing,
               v.value_flag = 'fails_earnings_premium' AS fail
        FROM vc v JOIN ed e USING (opeid6)
        WHERE v.value_flag IN ('passes_earnings_premium', 'fails_earnings_premium')
          AND v.credential_level IN ('1', '2', '3')"""
    )
    raw = {
        m: (n, f)
        for m, n, f in q("SELECT missing, count(*), sum(fail::INT) FROM judged GROUP BY 1")
    }
    # Standardise: apply complete filers' fail rate in each sector x credential cell to the missing
    # filers' own mix. Cells with no complete-filer programs cannot be standardised and are reported.
    std = q(
        """WITH cell AS (
             SELECT sector, cred,
                    count(*) FILTER (WHERE missing) AS nm,
                    avg(fail::INT) FILTER (WHERE NOT missing) AS rc
             FROM judged GROUP BY 1, 2)
           SELECT sum(nm * rc) / sum(nm) FILTER (WHERE rc IS NOT NULL),
                  sum(nm) FILTER (WHERE rc IS NULL)
           FROM cell"""
    )[0]
    cells = []
    for sector, cred, nm, fm, nc, fc in q(
        """SELECT sector, cred,
                  count(*) FILTER (WHERE missing), sum(fail::INT) FILTER (WHERE missing),
                  count(*) FILTER (WHERE NOT missing), sum(fail::INT) FILTER (WHERE NOT missing)
           FROM judged GROUP BY 1, 2"""
    ):
        if cred in CRED_ORDER and nm and nc:
            cells.append(
                {
                    "sector": sector,
                    "cred": cred,
                    "n_missing": nm,
                    "fail_missing": fm or 0,
                    "n_complete": nc,
                    "fail_complete": fc or 0,
                }
            )
    order = {"Public": 0, "Private, nonprofit": 1, "Private, for-profit": 2}
    cells.sort(key=lambda c: (order.get(c["sector"], 9), CRED_ORDER.index(c["cred"])))

    all_gone = " AND ".join(f"{c} = '{GONE}'" for c in PRIOR)
    nm, fm = raw.get(True, (0, 0))
    nc, fc = raw.get(False, (0, 0))
    return {
        "compiled": compiled,
        "total": total,
        "missing": missing,
        "all7": all7,
        "none_filed": none_filed,
        "sectors": sectors,
        "components": components,
        "states": states,
        "matched": matched,
        "assoc": {
            "n_missing": nm,
            "fail_missing": fm,
            "n_complete": nc,
            "fail_complete": fc,
            "expected_missing": std[0],
            "unstandardised": std[1] or 0,
        },
        "cells": cells,
        "other_type": other_type,
        "gone": q(f"SELECT count(*) FROM ed WHERE {all_gone}")[0][0],
        "any_cycle": q("SELECT count(*) FROM ed WHERE num_miss_total > 0")[0][0],
        "c26": _cycle_2026(q, total, by_status(CURRENT_LABELS)),
    }


def _cycle_2026(q, listed, components) -> dict:
    """The 2026 cycle: its own population, colleges with any 2026 component to report. Never added to
    the 2024 and 2025 count, and never compared with it as a share."""
    due = " OR ".join(f"{c} IN ('{SUB}', '{NS}')" for c in CURRENT)
    n, missing, all3 = q(
        "SELECT count(*), count(*) FILTER (WHERE num_miss_current > 0), "
        f"count(*) FILTER (WHERE num_miss_current = 3) FROM ed WHERE {due}"
    )[0]
    sectors = [
        {"sector": c, "n": a, "missing": b}
        for c, a, b in q(
            "SELECT control, count(*), count(*) FILTER (WHERE num_miss_current > 0) "
            f"FROM ed WHERE {due} GROUP BY 1"
        )
    ]
    sectors.sort(
        key=lambda x: SECTOR_ORDER.index(x["sector"]) if x["sector"] in SECTOR_ORDER else 99
    )
    return {
        "n": n,
        "missing": missing,
        "all3": all3,
        "listed": listed,
        "nothing_due": listed - n,
        "components": components,
        "sectors": sectors,
    }


def history(con, aug_path=None) -> dict:
    """Where the colleges with something not submitted in August stand in the finding's list."""
    aug = duckdb.connect()
    aug_rows = aug.execute(
        f"SELECT opeid6, {', '.join(PRIOR)} FROM read_parquet(?)",
        [str(aug_path or AUG.default_out)],
    ).fetchall()
    a = {r[0]: r[1:] for r in aug_rows}
    z = {r[0]: r[1:] for r in con.execute(f"SELECT opeid6, {', '.join(PRIOR)} FROM ed").fetchall()}
    fate: Counter = Counter()
    for op, was in a.items():
        due = [i for i, v in enumerate(was) if v == NS]
        if not due:
            continue
        now = z.get(op)
        if now is None:
            raise SystemExit(f"OPEID {op} left ED's list, a case the page does not describe")
        left, then = sum(v == NS for v in now), {now[i] for i in due}
        if left:
            fate["fewer" if left < len(due) else "same_or_more"] += 1
        elif then == {SUB}:
            fate["submitted"] += 1
        elif SUB not in then:
            fate["not_required"] += 1
        else:
            fate["some_of_each"] += 1
    new = [op for op, v in z.items() if NS in v and (op not in a or NS not in a[op])]
    out = {
        "aug_listed": len(a),
        "aug_missing": sum(NS in v for v in a.values()),
        "now_missing": sum(NS in v for v in z.values()),
        "listed_added": sum(op not in a for op in z),
        "new_listed": sum(op not in a for op in new),
        "new_existing": sum(op in a for op in new),
        **{
            k: fate[k]
            for k in ("submitted", "not_required", "some_of_each", "fewer", "same_or_more")
        },
    }
    out["cleared"] = out["submitted"] + out["not_required"] + out["some_of_each"]
    out["still"] = out["fewer"] + out["same_or_more"]
    if (
        out["aug_missing"] != out["cleared"] + out["still"]
        or out["still"] + out["new_listed"] + out["new_existing"] != out["now_missing"]
        or (out["aug_listed"], out["aug_missing"]) != EARLIER_VERSIONS[0][2:]
    ):
        raise SystemExit(f"what changed since August does not add up: {out}")
    return out


def institutions(con) -> list[dict]:
    """One row per institution on ED's list, with what Truewise publishes about it."""
    registry = json.loads((PUBLISHED / "slug_registry.json").read_text())
    have = {r[0] for r in con.execute("DESCRIBE ed").fetchall()}
    keys = [k for k in PRIOR + CURRENT if k in have]
    rows = con.execute(
        f"""SELECT e.opeid6, e.instnm, e.stabbr, e.control, e.num_miss,
                  {"e.num_miss_current" if CURRENT[0] in have else "NULL"} AS current,
                  {", ".join("e." + k for k in keys)},
                  list(DISTINCT v.unitid ORDER BY v.unitid) FILTER (WHERE v.unitid IS NOT NULL) AS unitids,
                  count(v.unitid) AS programs,
                  count(v.unitid) FILTER (WHERE v.value_flag != 'insufficient_data') AS judged,
                  count(v.unitid) FILTER (WHERE v.value_flag = 'fails_earnings_premium') AS fail
           FROM ed e LEFT JOIN vc v USING (opeid6)
           GROUP BY ALL ORDER BY e.stabbr, e.instnm, e.opeid6"""
    ).fetchall()
    out = []
    for r in rows:
        comps = dict(zip(keys, r[6 : 6 + len(keys)], strict=True))
        unitids, programs, judged, fail = r[6 + len(keys) :]
        slugs = [registry[u] for u in unitids or [] if u in registry]
        out.append(
            {
                "opeid6": r[0],
                "name": r[1],
                "state": r[2],
                "sector": r[3],
                "not_submitted": r[4],
                "current": r[5],
                "current_due": any(comps.get(k) in (SUB, NS) for k in CURRENT),
                "components": comps,
                "programs": programs,
                "judged": judged,
                "fail": fail,
                "profile": f"/college/{slugs[0]}/" if len(slugs) == 1 else None,
                "campuses": len(unitids or []),
            }
        )
    return out


def _pct(a, b) -> int:
    return round(100 * a / b) if b else 0


def _date(iso: str) -> str:
    y, m, d = iso.split("-")
    months = [
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    ]
    return f"{int(d)} {months[int(m) - 1]} {y}"


def _pct1(a, b) -> str:
    return f"{100 * a / b:.1f}" if b else "0.0"


def _place_row(x) -> str:
    label = "Foreign institutions" if x["state"] == "FC" else state_label(x["state"])
    return (
        f"<tr><td>{esc(label)}</td><td class='num'>{x['n']:,}</td>"
        f"<td class='num'>{x['missing']:,} ({_pct(x['missing'], x['n'])}%)</td></tr>"
    )


NAV_ITEMS = [
    ("why", "Why it matters"),
    ("changed", "Since August"),
    ("sector", "By sector"),
    ("files", "Which files"),
    ("places", "By state"),
    ("earnings", "Earnings link"),
    ("cycle2026", "The 2026 cycle"),
    ("lookup", "Look up a college"),
    ("method", "Method"),
]


def render_page(s, h) -> str:
    """The finding in the article template approved as Prototype A (design plan, 27 September 2026),
    with the order and the separate 2026 section approved as Prototype J (9 October 2026).

    Styles come from /article.css, loaded by finding pages only, so no other page changes."""
    canonical = f"{BASE}/findings/{SLUG}/"
    when = _date(s["compiled"])
    short_when = when.rsplit(" ", 1)[0]
    total, missing = s["total"], s["missing"]
    a, c26 = s["assoc"], s["c26"]
    first = EARLIER_VERSIONS[0]
    r_miss = 100 * a["fail_missing"] / a["n_missing"]
    r_comp = 100 * a["fail_complete"] / a["n_complete"]
    r_exp = 100 * a["expected_missing"]
    title = "Which colleges had not filed their federal earnings-transparency data?"
    # Within a search result (Prototype P): the list's date stays with its count.
    lead = (
        f"ED's {when} list: {missing:,} of {total:,} colleges had a required 2024 or 2025 FVT/GE file "
        f"not submitted ({first[3]:,} of {first[2]:,} in August)."
    )
    desc = fit(f"{lead} Search by college.", lead)
    ld = f"""  <script type="application/ld+json">
  {{"@context":"https://schema.org","@type":"BreadcrumbList","itemListElement":[
    {{"@type":"ListItem","position":1,"name":"Findings","item":"{BASE}/findings/"}},
    {{"@type":"ListItem","position":2,"name":"FVT/GE reporting status","item":"{canonical}"}}
  ]}}
  </script>
"""
    render_card(
        SITE / "og" / "findings" / f"{SLUG}.png",
        f"Finding · federal reporting status, as of {when}",
        "Colleges that had not filed their FVT/GE data",
        big=f"{missing:,} of {total:,}",
        big_color=OG_BAD,
        sub="At least one required 2024 or 2025 file not submitted, in ED's list.",
    )
    page_head = head(
        title,
        desc,
        canonical,
        ld,
        og_image=f"/og/findings/{SLUG}.png",
        current={"/findings/": "true"},
    ).replace("</head>", '  <link rel="stylesheet" href="/article.css" />\n</head>', 1)

    # Sectors. Foreign institutions are a location group in ED's list, not a sector, so they are
    # stated beside the chart rather than drawn as a fourth bar (review, 27 September).
    real = [x for x in s["sectors"] if x["sector"] != "Foreign"]
    foreign_sector = next((x for x in s["sectors"] if x["sector"] == "Foreign"), None)
    bars = "".join(
        f'<li><span class="bars__name">{esc(SECTOR_LABEL.get(x["sector"], x["sector"]))}</span>'
        f'<span class="bars__track" aria-hidden="true"><span class="bars__fill" '
        f'style="width:{_pct1(x["missing"], x["n"])}%"></span></span>'
        f'<span class="bars__val"><b>{_pct(x["missing"], x["n"])}%</b>{x["missing"]:,} of '
        f"{x['n']:,} colleges</span></li>"
        for x in real
    )
    foreign_note = (
        f"<p>ED lists foreign institutions separately from the three sectors: "
        f"{foreign_sector['missing']:,} of {foreign_sector['n']:,} "
        f"({_pct(foreign_sector['missing'], foreign_sector['n'])}%) had at least one component "
        "not submitted.</p>"
        if foreign_sector
        else ""
    )

    def comp_rows(components) -> str:
        return "".join(
            f"<tr><td>{esc(c['label'])}</td><td class='num'>{c['not_submitted']:,}</td>"
            f"<td class='num'>{c['not_now']:,}</td><td class='num'>{c['gone']:,}</td></tr>"
            for c in components
        )

    comp_head = (
        '<thead><tr><th>Required component</th><th class="num">Not submitted</th>'
        '<th class="num">Not required at present</th><th class="num">No longer required</th></tr></thead>'
    )
    versions = [*EARLIER_VERSIONS, (s["compiled"], DEC.published, total, missing)]
    version_rows = "".join(
        f"<tr><td>{_date(c)}</td><td>{_date(pub)}</td><td class='num'>{n:,}</td>"
        f"<td class='num'>{m:,} ({_pct1(m, n)}%)</td></tr>"
        for c, pub, n, m in versions
    )
    sectors26 = "".join(
        f"<tr><td>{esc(SECTOR_LABEL.get(x['sector'], x['sector']))}</td>"
        f"<td class='num'>{x['n']:,}</td><td class='num'>{x['missing']:,}</td></tr>"
        for x in c26["sectors"]
    )
    defs = "".join(
        f"<li><b>{esc(OUR_LABEL[k])}</b> (ED: &ldquo;{esc(k)}&rdquo;): &ldquo;{esc(v)}&rdquo;</li>"
        for k, v in ED_DEF.items()
    )
    newly = h["new_listed"] + h["new_existing"]

    # Locations. Every code must have a name; ED's list includes territories and the freely
    # associated states (Marshall Islands, Micronesia, Palau) as well as the 50 states and DC.
    unnamed = [
        x["state"] for x in s["states"] if x["state"] not in STATE_NAMES and x["state"] != "FC"
    ]
    if unnamed:
        raise ValueError(f"location codes with no name: {unnamed}")
    places = [x for x in s["states"] if x["state"] in STATE_NAMES]
    foreign = next((x for x in s["states"] if x["state"] == "FC"), None)
    top = sorted(
        [x for x in places if x["n"] >= 30], key=lambda x: (-x["missing"] / x["n"], x["state"])
    )[:8]
    every = sorted(places, key=lambda x: state_label(x["state"])) + ([foreign] if foreign else [])
    top_rows = "".join(_place_row(x) for x in top)
    all_rows = "".join(_place_row(x) for x in every)
    foreign_line = (
        f"<p>Foreign institutions are listed separately by ED: {foreign['missing']:,} of "
        f"{foreign['n']:,} ({_pct(foreign['missing'], foreign['n'])}%) had at least one component "
        "not submitted.</p>"
        if foreign
        else ""
    )
    cells = "".join(
        f"<tr><td>{esc(c['sector'])}, {esc(CRED_LABEL[c['cred']].lower())}</td>"
        f"<td class='num'>{_pct1(c['fail_missing'], c['n_missing'])}% of {c['n_missing']:,}</td>"
        f"<td class='num'>{_pct1(c['fail_complete'], c['n_complete'])}% of {c['n_complete']:,}</td></tr>"
        for c in s["cells"]
    )
    chips = "".join(f'<li><a href="#{i}">{t}</a></li>' for i, t in NAV_ITEMS)
    csv_name = f"fvtge-reporting-{s['compiled']}.csv"
    aug_csv = f"fvtge-reporting-{first[0]}.csv"
    thead = (
        '<thead><tr><th>{}</th><th class="num">Colleges listed</th>'
        '<th class="num">At least one not submitted</th></tr></thead>'
    )

    body = f"""  <main class="wrap art has-rail">
    <aside class="rail" aria-label="On this page"><div class="rail__inner"><h2>On this page</h2><ul>{chips}</ul></div></aside>
    <nav class="crumbs"><a href="/findings/">Findings</a> &rsaquo; FVT/GE reporting status</nav>
    <h1>{esc(title)}</h1>
    <p class="dateline"><span>Published {PUBLISHED_ON}</span><span>updated {UPDATED_ON}</span></p>

    <div class="kf" role="group" aria-labelledby="kf-label">
      <p class="kf__label" id="kf-label">Key finding: 2024 and 2025 cycles</p>
      <div class="kf__figure"><span class="kf__num">{missing:,}</span><span class="kf__of">of {total:,} colleges</span></div>
      <p class="kf__text">({_pct(missing, total)}%) had at least one of the seven required FVT/GE components recorded as
        not submitted on {when}.</p>
      <p class="kf__qual"><b>&ldquo;Submitted&rdquo; does not mean &ldquo;complete&rdquo;.</b> Files
        rejected with errors count as not submitted. Filings after {short_when} are not reflected.</p>
      <p class="kf__more"><span>Of the {missing:,}, <b>{s["none_filed"]:,}</b> had no component recorded as submitted;
          <b>{s["all7"]:,}</b> of those had all seven recorded as not submitted</span>
        <span><b>{first[3]:,}</b> of {first[2]:,} in ED&rsquo;s first list, {_date(first[0])}</span></p>
    </div>

    <aside class="ext" aria-labelledby="ext-h">
      <p><b id="ext-h">Final deadline: 15 January 2027</b> for the 2024, 2025 and 2026 cycles. ED says it will not
        extend it again. These counts are ED&rsquo;s record on {short_when}, not a final outcome.</p>
    </aside>

    <nav class="sectnav" aria-label="Sections">
      <p class="sectnav__label" id="sn-l">{len(NAV_ITEMS)} sections</p>
      <div class="sectnav__scroll"><ul aria-labelledby="sn-l">{chips}</ul></div>
    </nav>{sectnav_script()}

    <section id="why" class="why" aria-labelledby="why-h">
      <h2 id="why-h">Why it matters</h2>
      <p>These files are what the Department intends to use for the program-level data and statistics
        it plans to publish in 2027. The list gives ED&rsquo;s recorded submission status, not the reason a
        file was not submitted. It is a status report, not a finding about any college&rsquo;s programs.</p>
    </section>

    <section id="changed" aria-labelledby="changed-h">
      <h2 id="changed-h">What changed since August</h2>
      <p>Colleges with at least one 2024 or 2025 component recorded as not submitted, in each of the
        {len(versions)} versions of its list that ED has published:</p>
      <div class="tscroll" tabindex="0" role="region" aria-label="Versions of ED&rsquo;s list"><table class="t"><thead><tr><th>Compiled</th><th>Published</th><th class="num">Colleges listed</th><th class="num">At least one not submitted</th></tr></thead><tbody>{version_rows}</tbody></table></div>
      <p>The versions are not strictly comparable. ED has listed {h["listed_added"]:,} more colleges since August, and it
        has stopped requiring reports from others: some closed or merged, and some fell out of scope when ED
        revised how it calculates who must report.</p>
      <p>Of the {h["aug_missing"]:,} colleges with something recorded as not submitted on {_date(first[0])}:</p>
      <ul class="fate">
        <li><b>{h["submitted"]:,}</b> are now recorded as having submitted every component that was outstanding.
          The list carries no submission dates.</li>
        <li><b>{h["not_required"]:,}</b> have nothing recorded as not submitted because ED no longer requires the
          components that were outstanding, not because a submission is recorded.</li>
        <li><b>{h["some_of_each"]:,}</b> are some of each: part now submitted, the rest no longer required.</li>
        <li><b>{h["still"]:,}</b> still have at least one component recorded as not submitted, {h["fewer"]:,} of them
          fewer than in August.</li>
      </ul>
      <p>And <b>{newly:,}</b> colleges now have a component recorded as not submitted that did not in August:
        {h["new_listed"]:,} listed since then, {h["new_existing"]:,} already listed. So {h["aug_missing"]:,} &minus;
        {h["cleared"]:,} + {newly:,} = {missing:,}.</p>
      <p class="hist">ED&rsquo;s August statuses, with today&rsquo;s Truewise figures beside them: <a href="/findings/{SLUG}/{aug_csv}" download>CSV, compiled {_date(first[0])}</a>.</p>
    </section>

    <section id="sector" aria-labelledby="sector-h">
      <h2 id="sector-h">By sector</h2>
      <p class="chart-title">Colleges with at least one required 2024 or 2025 component not submitted, by sector, as
        recorded by ED on {when}</p>
      <ul class="bars" aria-label="Share of listed colleges with at least one required 2024 or 2025 component not submitted, by sector">{bars}</ul>
      <p class="chart-src">Bar length is the share of that sector&rsquo;s listed colleges. Source: ED,
        {DEC.path.name}.</p>
      {foreign_note}
    </section>

    <section id="files" aria-labelledby="files-h">
      <h2 id="files-h">Which files were missing</h2>
      <p>Counts of colleges for each required 2024 or 2025 component, in ED&rsquo;s statuses (defined under
        Method). Submitted is not shown, so the columns do not add up to the {total:,} listed. ED no longer
        requires any of the seven from {s["gone"]:,} colleges, which stay on its list and in the {total:,}.</p>
      <div class="tscroll" tabindex="0" role="region" aria-label="Reporting status by file"><table class="t">{comp_head}<tbody>{comp_rows(s["components"])}</tbody></table></div>
    </section>

    <section id="places" aria-labelledby="places-h">
      <h2 id="places-h">By state and territory</h2>
      <p>The eight states and territories with the highest share of colleges with a 2024 or 2025 component not
        submitted, among those with at least 30 listed colleges.</p>
      <div class="tscroll" tabindex="0" role="region" aria-label="Highest shares by state or territory"><table class="t">{thead.format("State or territory")}<tbody>{top_rows}</tbody></table></div>
      {foreign_line}
      <details class="more"><summary>All {len(every)} locations in ED&rsquo;s list</summary>
        <div class="tscroll" tabindex="0" role="region" aria-label="Every location in ED&rsquo;s list"><table class="t">{thead.format("Location")}<tbody>{all_rows}</tbody></table></div>
      </details>
    </section>

    <section id="earnings" aria-labelledby="earnings-h">
      <h2 id="earnings-h">What the College Scorecard shows about these colleges</h2>
      <p>Using the Scorecard earnings Truewise already publishes, not the FVT/GE files: the share of
        undergraduate programs whose graduates earn less than a typical high-school graduate in their
        state, among programs with a verdict. Colleges are grouped by their 2024 and 2025 status on
        {short_when}; this comparison is not made for the 2026 cycle.</p>
      <div class="stats">
        <div class="stat"><p class="stat__kind">Observed</p><div class="stat__fig">{r_comp:.1f}%</div><p class="stat__lab">nothing recorded as not submitted ({a["fail_complete"]:,} of {a["n_complete"]:,} programs)</p></div>
        <div class="stat stat--est"><p class="stat__kind">Expected</p><div class="stat__fig">{r_exp:.1f}%</div><p class="stat__lab">for the other colleges, after allowing for sector and credential</p></div>
        <div class="stat stat--em"><p class="stat__kind">Observed</p><div class="stat__fig">{r_miss:.1f}%</div><p class="stat__lab">at least one component not submitted ({a["fail_missing"]:,} of {a["n_missing"]:,} programs)</p></div>
      </div>
      <p class="caveat">This is an association, not an explanation. About {r_miss - r_exp:.1f} points of
        the gap remain after allowing for sector and credential, and nothing here shows that a missing
        file hides worse results.</p>
      <p>{s["matched"]:,} of the {total:,} listed colleges have programs in the Scorecard data Truewise publishes; the
        other {total - s["matched"]:,} are in every count above but not in this comparison.</p>
      <details class="more"><summary>The {len(s["cells"])} sector and credential groups</summary>
        <div class="tscroll" tabindex="0" role="region" aria-label="Fail rate by sector and credential"><table class="t"><thead><tr><th>Group</th><th class="num">A component not submitted</th><th class="num">Nothing not submitted</th></tr></thead><tbody>{cells}</tbody></table></div>
      </details>
    </section>

    <section id="cycle2026" class="c26" aria-labelledby="c26-h">
      <p class="c26__tag">A separate count</p>
      <h2 id="c26-h">The 2026 reporting cycle</h2>
      <div class="kf kf--c26" role="group" aria-labelledby="kf26-label">
        <p class="kf__label" id="kf26-label">2026 cycle: award year 2025-26</p>
        <div class="kf__figure"><span class="kf__num">{c26["missing"]:,}</span><span class="kf__of">of {c26["n"]:,} colleges</span></div>
        <p class="kf__text">with a 2026 component to report had at least one of the three recorded as not submitted on
          {when} ({_pct1(c26["missing"], c26["n"])}% of those colleges). {c26["all3"]:,} had all three recorded as not submitted.</p>
      </div>
      <p>The original deadline was 1 October 2026; ED has extended it to 15 January 2027.</p>
      <p>This is a different population from the 2024 and 2025 count, so the two are not added together and their
        shares are not comparable: the 2026 cycle has three components rather than seven, and
        {c26["nothing_due"]:,} of the {c26["listed"]:,} listed colleges had no 2026 component to report. Counting each college
        once, {s["any_cycle"]:,} had something recorded as not submitted for any of the three cycles, which matches the
        &ldquo;approximately 1,200&rdquo; in ED&rsquo;s announcement of {_date(DEC.published)}.</p>
      <p>Counts of colleges for each 2026 component; Submitted is not shown.</p>
      <div class="tscroll" tabindex="0" role="region" aria-label="2026 reporting status by file"><table class="t">{comp_head}<tbody>{comp_rows(c26["components"])}</tbody></table></div>
      <details class="more"><summary>By sector</summary>
        <div class="tscroll" tabindex="0" role="region" aria-label="2026 cycle by sector"><table class="t"><thead><tr><th>Sector</th><th class="num">With a 2026 component to report</th><th class="num">At least one not submitted</th></tr></thead><tbody>{sectors26}</tbody></table></div>
      </details>
    </section>

    <section id="lookup" aria-labelledby="lookup-h">
      <h2 id="lookup-h">Look up a college</h2>
      <div class="lookup">
        <label for="lk-q">College name</label>
        <div class="searchbox"><input id="lk-q" type="search" autocomplete="off" placeholder="e.g. Palomar" aria-describedby="lk-status" /></div>
        <p class="lookup__status" id="lk-status" role="status" aria-live="polite">Type two or more letters of a college&rsquo;s name.</p>
        <ul class="lookup__rows" id="lk-rows"></ul>
        <noscript><p>Searching needs JavaScript. Every college on the list is in the CSV below.</p></noscript>
        <a class="btn btn--secondary" href="/findings/{SLUG}/{csv_name}" download>Download all {total:,}, compiled {when} (CSV)</a>
      </div>
    </section>

    <section id="method" aria-labelledby="method-h">
      <h2 id="method-h">Method and sources</h2>
      <p>Statuses are restated exactly as ED published them. Earnings figures count each program once
        and use Truewise&rsquo;s undergraduate earnings-premium test.</p>
      <details class="more"><summary>Dates</summary><ul>
        <li><b>Reporting cycles and award years.</b> The 2024 cycle covers the 2023-24 award year (and student total amounts for 2022-23), the 2025 cycle the 2024-25 award year, the 2026 cycle the 2025-26 award year.</li>
        <li><b>This list.</b> Compiled by ED on {when} (submissions received by then); published {_date(DEC.published)}.</li>
        <li><b>The first list.</b> Compiled {_date(first[0])}; published {_date(first[1])}.</li>
        <li><b>Deadlines.</b> The 2024 and 2025 cycles were due 30 September and 1 October 2025, and ED&rsquo;s August announcement allowed submissions for both until 15 January 2027. The 2026 cycle was due 1 October 2026; ED later extended it to 15 January 2027.</li>
      </ul></details>
      <details class="more"><summary>ED&rsquo;s statuses, in ED&rsquo;s words</summary><ul>{defs}</ul></details>
      <details class="more"><summary>How the figures were built</summary><ul>
        <li><b>The list.</b> ED&rsquo;s &ldquo;List of Institutions That Previously Submitted FVT/GE Data&rdquo;, attached to electronic announcement GENERAL-26-49, version of {_date(DEC.published)}. It covers colleges open on 6 August 2026 with at least one program that had current or departing federal-aid students and was in a four-digit field with at least 30 federal-aid completers over ED&rsquo;s reporting window.</li>
        <li><b>Counted.</b> A college counts in the 2024 and 2025 figure if any of the seven components is &ldquo;Not Submitted&rdquo;, out of every listed college ({total:,}). &ldquo;No component recorded as submitted&rdquo; means at least one is not submitted and none is submitted; &ldquo;all seven&rdquo; is the part of those with all seven not submitted. The 2026 figure is out of the {c26["n"]:,} colleges with any 2026 component to report. ED&rsquo;s own sheet divides the same {c26["missing"]:,} by all {total:,} listed colleges: {_pct1(c26["missing"], total)}%.</li>
        <li><b>The join.</b> By six-digit OPEID. {s["matched"]:,} of the {total:,} colleges have programs in the Scorecard data Truewise publishes.</li>
        <li><b>The fail rate.</b> Undergraduate programs only, as in the site&rsquo;s headline: graduates&rsquo; median earnings against a typical high-school graduate in the state. Programs without enough data for a verdict are left out of all three rates.</li>
        <li><b>The adjustment.</b> For each sector and credential, the rate for colleges with nothing recorded as not submitted is applied to the other colleges&rsquo; programs and summed. Sector here is the college&rsquo;s type in College Scorecard; ED&rsquo;s list, which the counts by sector use, gives {s["other_type"]:,} of these {s["matched"]:,} colleges another type.</li>
      </ul></details>
      <ul class="srcs"><li>ED, <a href="{ED_PAGE}">GENERAL-26-49</a> and <a href="{DEC.url}">the spreadsheet</a></li>
        <li>College Scorecard, release {SCORECARD_RELEASE}</li>
        <li>Reproduce: <code>published/fvtge_reporting.parquet</code>, <code>published/fvtge_reporting_2026-08-06.parquet</code>, <code>pipeline/build_fvtge.py</code></li></ul>
    </section>
  </main>
"""
    return (
        page_head
        + body
        + LOOKUP_SCRIPT.replace("__CSV__", csv_name)
        + FOOTER
        + BEACON
        + "</body>\n</html>\n"
    )


# Plain script, no template literals. institutions.json (about 90 KB compressed) is fetched on the
# first focus or keystroke, not on page load. Rows are [name, state, not_submitted, programs,
# judged, slug or 0, 2026 not submitted or -1 when nothing was due]. No-result and error messages go to the live status region; a keyboard retry
# returns focus to the search field (Prototype A review, 27 September).
LOOKUP_SCRIPT = r"""  <script>
  (function () {
    var q = document.getElementById("lk-q"), list = document.getElementById("lk-rows"),
        status = document.getElementById("lk-status"), rows = null, loading = false, refocus = false;
    var esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); };
    var norm = function (s) { return String(s || "").toLowerCase().normalize("NFKD")
      .replace(/[^a-z0-9 ]/g, " ").replace(/ +/g, " ").trim(); };
    function row(d) {
      var name = d[5] ? '<a href="/college/' + esc(d[5]) + '/">' + esc(d[0]) + "</a>" : esc(d[0]);
      return '<li><span class="lookup__name">' + name + '</span>' +
        '<span class="lookup__meta">' + esc(d[1]) + " · Truewise earnings verdicts, all levels: " + d[4] +
        " program" + (d[4] === 1 ? "" : "s") + "</span>" +
        '<span class="lookup__count' + (d[2] === 0 ? " lookup__count--none" : "") + '"><b>' + d[2] +
        ' of 7</b>2024 and 2025 not submitted</span>' +
        '<span class="lookup__count lookup__count--c26' +
        (d[6] < 0 ? " lookup__count--na" : d[6] === 0 ? " lookup__count--none" : "") + '">' +
        (d[6] < 0 ? "<b>2026</b>nothing to report" : "<b>" + d[6] + " of 3</b>2026 not submitted") + "</span></li>";
    }
    function load() {
      if (loading || rows) return;
      loading = true;
      status.className = "lookup__status"; status.textContent = "Loading the list of colleges…";
      fetch("/findings/fvtge-reporting/institutions.json").then(function (r) {
        if (!r.ok) throw new Error(r.status); return r.json();
      }).then(function (d) {
        rows = d; loading = false; run();
        if (refocus) { refocus = false; q.focus(); }
      }).catch(function () {
        loading = false; status.className = "lookup__status lookup__status--error";
        status.innerHTML = "The college list did not load. " +
          '<button type="button" class="btn btn--secondary" id="lk-retry">Try again</button> ' +
          'or <a href="/findings/fvtge-reporting/__CSV__">download the CSV</a>.';
        document.getElementById("lk-retry").addEventListener("click", function () { refocus = true; load(); });
      });
    }
    function run() {
      if (!rows) { load(); return; }
      status.className = "lookup__status";
      var t = norm(q.value);
      if (t.length < 2) { list.innerHTML = "";
        status.textContent = "Type two or more letters of a college’s name."; return; }
      var hits = rows.filter(function (d) { return norm(d[0]).indexOf(t) !== -1; });
      if (!hits.length) { list.innerHTML = "";
        status.textContent = "No college on ED’s list matches “" + q.value +
          "”. Try a shorter part of the name, or check the spelling."; return; }
      list.innerHTML = hits.slice(0, 25).map(row).join("");
      status.textContent = hits.length > 25 ? "Showing 25 of " + hits.length + " matches. Keep typing to narrow it."
        : hits.length + " match" + (hits.length === 1 ? "" : "es") + ".";
    }
    q.addEventListener("focus", load);
    q.addEventListener("input", run);
  })();
  </script>
"""


def write_outputs(s, h, inst, inst_aug) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "index.html").write_text(render_page(s, h))
    # Compact rows, [name, state, not_submitted, programs, judged, slug or 0, 2026 or -1]. Loaded
    # only when someone starts typing; field names per row tripled its size.
    (OUT_DIR / "institutions.json").write_text(
        json.dumps(
            [
                [
                    i["name"],
                    i["state"],
                    i["not_submitted"],
                    i["programs"],
                    i["judged"],
                    i["profile"][len("/college/") : -1] if i["profile"] else 0,
                    i["current"] if i["current_due"] else -1,
                ]
                for i in inst
            ],
            separators=(",", ":"),
        )
    )
    _write_csv(inst, s["compiled"], PRIOR + CURRENT)
    # The address the August version was published at keeps working, with ED's August statuses.
    _write_csv(inst_aug, AUG.compiled, PRIOR)


def _write_csv(inst, compiled, keys) -> None:
    both = CURRENT[0] in keys
    with (OUT_DIR / f"fvtge-reporting-{compiled}.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "opeid6",
                "institution",
                "state",
                "sector",
                "components_not_submitted" + ("_2024_2025" if both else ""),
                *(["components_not_submitted_2026"] if both else []),
                *keys,
                "truewise_programs",
                "truewise_programs_with_verdict",
                "truewise_programs_failing",
                "truewise_profile",
                "status_as_of",
            ]
        )
        for i in inst:
            w.writerow(
                [
                    i["opeid6"],
                    i["name"],
                    i["state"],
                    i["sector"],
                    i["not_submitted"],
                    *([i["current"]] if both else []),
                    *[i["components"][k] for k in keys],
                    i["programs"],
                    i["judged"],
                    i["fail"],
                    f"{BASE}{i['profile']}" if i["profile"] else "",
                    compiled,
                ]
            )


def main() -> None:
    con = _con()
    s, h = compute(con), history(con)
    write_outputs(s, h, institutions(con), institutions(_con(AUG.default_out)))
    print(
        f"FVT/GE finding: {s['missing']:,} of {s['total']:,} with a 2024 or 2025 component not submitted "
        f"(as of {s['compiled']}), {s['c26']['missing']:,} of {s['c26']['n']:,} for 2026; "
        f"{s['matched']:,} matched to Scorecard data"
    )
    print(f"wrote -> {OUT_DIR}")


if __name__ == "__main__":
    main()
