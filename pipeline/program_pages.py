"""Which programs have a page of their own, and at what address (Prototype U, approved 29 December 2026).

One module, so the pages (pipeline.build_program_pages) and everything that links to them (college
profiles, ranking pages) cannot disagree about which exist.

A program is one federal aid number x field x degree, as ED measures it (pipeline.program_unit).
Campuses that share a figure share a page, at the main campus. The rules:
  * MIN_GRADUATES or more graduates measured four years after finishing, as on the ranking pages.
  * MIN_COMPLETIONS or more completions in the latest year, all campuses added.
  * The college is in ED's current institution file, so it has a state on record. ED lists the others
    without one; most have closed.
  * Of those, the PAGES with the most completions, whatever their graduates earned. Choosing by
    earnings would leave out the pages a student most needs to see.

This is a pilot (review of 13 November 2026, Phase 2). The set is chosen from the current release, so a
data refresh adds some pages and drops others: decide what a dropped address should do before the first
refresh after launch.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from pipeline import build_careers as bc
from pipeline.build_college_pages import known_state
from pipeline.degree_levels import DEGREE
from pipeline.program_unit import UNDERGRAD_LEVELS
from pipeline.rankings import MIN_GRADUATES, load, rankable

PAGES = 3000
MIN_COMPLETIONS = 30
NONCREDENTIAL = "99"


@dataclass(frozen=True)
class Program:
    cip: str
    cred: str
    aid: str  # federal aid number, or unit:<UNITID> where a college has none
    unit: str  # the main campus, whose name the page carries
    path: str
    completions: int

    @property
    def key(self) -> tuple[str, str, str]:
        return self.cip, self.cred, self.aid

    @property
    def undergraduate(self) -> bool:
        return self.cred in UNDERGRAD_LEVELS


def program_path(college_slug: str, major_slug: str, cred: str) -> str:
    """A program page's address: /college/<college>/<major>/<degree>/. A URL contract, like the
    profile and degree addresses it is made of."""
    return f"/college/{college_slug}/{major_slug}/{DEGREE[cred].slug}/"


def completions(con, vc: Path) -> dict[tuple[str, str, str], int]:
    """{(cip, cred, aid number): completions in the latest year}, campuses added."""
    return {
        (cip, cred, aid): int(n or 0)
        for aid, cip, cred, n in con.execute(
            f"""SELECT coalesce(opeid6, 'unit:' || unitid), cip_code, credential_level,
                       sum(completers_count)
                FROM read_parquet('{vc}') WHERE regexp_matches(unitid, '^[0-9]+$') GROUP BY 1, 2, 3"""
        ).fetchall()
    }


def qualifying(
    groups: dict, done: dict, majors: dict[str, str], profiles: dict[str, str]
) -> list[Program]:
    """Every program that could have a page, most completions first. `majors` and `profiles` give the
    address parts: {cip: slug} and {UNITID: slug}. A tie goes to the lower UNITID, then the field."""
    out = []
    for (cip, cred), group in groups.items():
        if cip not in majors or cred not in DEGREE or cred == NONCREDENTIAL:
            continue
        for aid, p in group.items():
            main, n = p["campuses"][0], done.get((cip, cred, aid), 0)
            if p["e4"] is None or p["n"] < MIN_GRADUATES or n < MIN_COMPLETIONS:
                continue
            if not known_state(main["st"]) or main["unit"] not in profiles:
                continue
            path = program_path(profiles[main["unit"]], majors[cip], cred)
            out.append(Program(cip, cred, aid, main["unit"], path, n))
    return sorted(out, key=lambda p: (-p.completions, int(p.unit), p.cip, p.cred))


def available(
    con, profiles: dict[str, str], folder: Path | None = None
) -> dict[tuple[str, str, str], str]:
    """{(UNITID, cip, cred): address} for a page that only needs to link. The UNITID is the main
    campus's, because the page is about the college by that name. {} for a build from a fixture."""
    from pipeline.build_majors_pages import major_slugs

    folder = folder or bc.PARQUET_DIR
    if not rankable(con, folder):
        return {}
    vc = folder / "value_check.parquet"
    chosen = qualifying(
        load(con, vc, folder / "institutions.parquet"),
        completions(con, vc),
        major_slugs(bc.build_fields(con)),
        profiles,
    )[:PAGES]
    return {(p.unit, p.cip, p.cred): p.path for p in chosen}
