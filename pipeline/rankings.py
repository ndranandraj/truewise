"""Which colleges a ranking page ranks, which it only lists, and which pages exist.

One module, so the pages (pipeline.build_rankings) and every page that links to them (the major,
major-and-degree and state pages) work from the same rows. Rules approved 29 December 2026:

  * One figure: ED's median earnings FOUR years after finishing. A college with only a one-year
    figure is listed without a rank, because one year is an earlier career stage.
  * A program is one federal aid number (OPEID6) x field x degree. Campuses that share one share
    its figure, so they take one place.
  * A figure measured on fewer than MIN_GRADUATES graduates is listed, not ranked. With those
    groups ranked, one of them held first place on 326 of 654 national pages, and small groups move
    most between releases (analysis/rank_stability.py).
  * On a state page a program is ranked only if every campus that shares its figure is on record
    in that state. Otherwise the figure is not known to be a result for the state: one that is
    mostly a chain's California campuses once led nursing in Texas.
  * Equal figures share a rank.
  * A page exists where at least MIN_COLLEGES colleges can be ranked.
"""

from __future__ import annotations

from pathlib import Path

from pipeline import build_careers as bc
from pipeline.build_college_pages import known_state, slugify, state_label
from pipeline.degree_levels import DEGREE, degree_path
from pipeline.program_unit import MAIN_CAMPUS, programs_sql

MIN_COLLEGES = 5
MIN_GRADUATES = 30
NATIONAL = "colleges"  # the national page's own address part; no state slug can equal it

UNDECIDED = "insufficient_data"
# Why a college is on the page without a rank, in the order the page gives them.
UNRANKED = ("small", "shared", "early", "none")


def ranking_path(major_slug: str, cred: str, st: str | None) -> str:
    """A ranking's address: /majors/<major>/<degree>/colleges/ or /majors/<major>/<degree>/<state>/.
    A URL contract, like the degree page's address it sits under."""
    return f"{degree_path(major_slug, cred)}{NATIONAL if st is None else slugify(state_label(st))}/"


def load(con, vc: Path | None = None, inst: Path | None = None) -> dict[tuple, dict[str, dict]]:
    """{(cip, cred): {aid number: program}} for every program ED lists. Each program carries its
    figures once and every campus that shares them, the main campus first."""
    vc = vc or bc.PARQUET_DIR / "value_check.parquet"
    inst = inst or bc.PARQUET_DIR / "institutions.parquet"
    rows = con.execute(
        f"""SELECT coalesce(v.opeid6, 'unit:' || v.unitid), v.cip_code, v.credential_level,
                   v.unitid, v.inst_name, v.state, i.city, v.earnings_median_4yr,
                   v.earnings_median_1yr, v.earnings_count_4yr, v.debt_median, v.value_flag
            FROM read_parquet('{vc}') v
            LEFT JOIN read_parquet('{inst}') i ON i.unitid = v.unitid
            LEFT JOIN read_parquet('{MAIN_CAMPUS}') m
                   ON CAST(m.unitid AS VARCHAR) = v.unitid
            WHERE regexp_matches(v.unitid, '^[0-9]+$')
            ORDER BY m.unitid IS NULL, CAST(v.unitid AS BIGINT), v.cip_code, v.credential_level"""
    ).fetchall()
    out: dict[tuple, dict[str, dict]] = {}
    for aid, cip, cred, unit, name, st, city, e4, e1, n, debt, flag in rows:
        if (e4 is None) != (n is None):
            raise SystemExit(
                f"rankings: {unit} {cip} {cred} has a figure or a count without the other"
            )
        group = out.setdefault((cip, cred), {})
        p = group.setdefault(aid, {"e4": e4, "e1": e1, "n": n, "debt": debt, "campuses": []})
        if (p["e4"], p["n"]) != (e4, n):
            raise SystemExit(f"rankings: campuses under {aid} disagree on {cip} {cred}")
        if p["debt"] is None:
            p["debt"] = debt
        if p["e1"] is None:
            p["e1"] = e1
        p["campuses"].append({"unit": unit, "name": name, "st": st, "city": city, "flag": flag})
    want = con.execute(
        f"SELECT count(*) FROM {programs_sql(vc)} WHERE regexp_matches(unitid, '^[0-9]+$')"
    ).fetchall()[0][0]
    have = sum(map(len, out.values()))
    if have != want:
        raise SystemExit(f"rankings: {have:,} programs here, {want:,} in program_unit")
    return out


def select(group: dict[str, dict], st: str | None) -> dict[str, list[dict]]:
    """The programs one page covers, each named by the campus the page is about, split into
    "ranked" and the four reasons for not ranking (UNRANKED). Every program covered is in exactly
    one of the five lists."""
    out: dict[str, list[dict]] = {"ranked": [], **{k: [] for k in UNRANKED}}
    for p in group.values():
        here = [c for c in p["campuses"] if st is None or c["st"] == st]
        if not here:
            continue
        others = [c for c in p["campuses"] if st is not None and c["st"] != st]
        row = {
            **p,
            "at": here[0],
            "flag": next((c["flag"] for c in here if c["flag"] != UNDECIDED), UNDECIDED),
            "n_campuses": len(p["campuses"]),
            "outside": sum(known_state(c["st"]) for c in others),
            "unplaced": sum(not known_state(c["st"]) for c in others),
        }
        if p["e4"] is None:
            where = "none" if p["e1"] is None else "early"
        elif others:
            where = "shared"
        else:
            where = "small" if p["n"] < MIN_GRADUATES else "ranked"
        out[where].append(row)
    by_name = lambda r: (r["at"]["name"].lower(), int(r["at"]["unit"]))  # noqa: E731
    out["ranked"].sort(key=lambda r: (-r["e4"], *by_name(r)))
    for k in UNRANKED:
        out[k].sort(key=by_name)
    rank, last = 0, None
    for i, r in enumerate(out["ranked"], 1):
        if r["e4"] != last:
            rank, last = i, r["e4"]
        r["rank"] = rank
    return out


def pages(groups: dict, fields: list[dict]) -> dict[tuple[str, str, str | None], int]:
    """{(cip, cred, state or None): colleges ranked} for every ranking page. Only a major and
    degree with a page of its own has rankings, because they sit below it."""
    out: dict[tuple[str, str, str | None], int] = {}
    for f in sorted(fields, key=lambda f: (f["cip"], f["cred"])):
        key = (f["cip"], f["cred"])
        if key not in groups or f["cred"] not in DEGREE:
            continue
        places = {c["st"] for p in groups[key].values() for c in p["campuses"]}
        for st in [None, *sorted((s for s in places if known_state(s)), key=state_label)]:
            n = len(select(groups[key], st)["ranked"])
            if n >= MIN_COLLEGES:
                out[(*key, st)] = n
    return out


def rankable(con, folder: Path) -> bool:
    """Whether a warehouse folder can be ranked from: both tables, with the graduate counts. A
    hand-made fixture cannot, and a page built from one links to no ranking."""
    vc = folder / "value_check.parquet"
    if not vc.exists() or not (folder / "institutions.parquet").exists():
        return False
    cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM read_parquet('{vc}')").fetchall()}
    return "earnings_count_4yr" in cols


def available(con, fields: list[dict]) -> dict[tuple[str, str, str | None], int]:
    """pages() for a page that only needs to link; {} where there is nothing to rank from."""
    folder = bc.PARQUET_DIR
    if not rankable(con, folder):
        return {}
    vc, inst = folder / "value_check.parquet", folder / "institutions.parquet"
    return pages(load(con, vc, inst), fields)
