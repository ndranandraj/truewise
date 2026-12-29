"""Generate a static page per program: /college/<college>/<major>/<degree>/ (Prototype U, approved
29 December 2026). Which programs, and why: pipeline.program_pages.

A page says, in order: what graduates earned and how many were measured; how that compares with a
high-school graduate and with the middle college for the degree, in the state and nationally; debt, cost
and size; the same degree at other colleges; and other programs at the college. Ranks and middles are the
ranking pages' own (pipeline.rankings.select), so a program and its ranking cannot disagree.

    python -m pipeline.build_program_pages
"""

from __future__ import annotations

import json
import math
import shutil
import statistics
from collections import Counter, defaultdict

import duckdb

from pipeline import build_careers as bc
from pipeline import build_rankings as br
from pipeline import profile_layout as pl
from pipeline.build_college_pages import (
    BASE,
    BEACON,
    FOOTER,
    SITE,
    esc,
    head,
    known_state,
    money,
    state_label,
)
from pipeline.build_major_degree_pages import REPORT_URL, TIPPED_CIP4
from pipeline.build_package_data import SCORECARD_RELEASE
from pipeline.cip_names import plain_name, short_label
from pipeline.degree_levels import DEGREE, degree_path
from pipeline.program_pages import (
    NONCREDENTIAL,
    PAGES,
    Program,
    completions,
    qualifying,
)
from pipeline.program_unit import programs_sql
from pipeline.rankings import MIN_GRADUATES, ranking_path, select
from pipeline.search_copy import fit

SMALL_GROUP = 50  # under this the page says a few people can move the figure
SMALL_PART = 5  # completions in one year over this many times the graduates measured: say so
OTHERS = 5  # other colleges listed
ALSO = 6  # other programs listed
# Who the one-year figures in each release describe (the cohort maps in ED's dictionary, as
# pipeline.dollar_years records them). Not the people behind the four-year figures.
ONE_YEAR_COHORTS = {"2026-11-02": "2020-21 or 2021-22"}
AXIS_STEP = 10_000
WORDS = {1: "one", 2: "two", 3: "three", 4: "four", 5: "five"}


def versus(own: float, other: float) -> str:
    """The gap between the two figures as printed, so a reader's own subtraction agrees."""
    d = round(own) - round(other)
    return "the same" if d == 0 else f"{money(abs(d))} {'more' if d > 0 else 'less'}"


def strip(axis: tuple, own: float, mid: float | None, band: tuple | None = None) -> str:
    """One row's picture: the middle half of colleges as a bar, the figure compared as a tick, and
    this program as the dark line that runs through every row. Hidden from screen readers, because
    the row's own cells give each number."""
    lo, hi = axis

    def x(v: float) -> float:
        return round(100 * (v - lo) / (hi - lo), 2)

    parts = ['<line class="pg-axis" x1="0" x2="100" y1="50" y2="50"/>']
    if band:
        wide = max(x(band[1]) - x(band[0]), 0.6)
        parts.append(
            f'<rect class="pg-band" x="{x(band[0])}" y="26" width="{wide:.2f}" height="48"/>'
        )
    if mid is not None:
        parts.append(f'<line class="pg-mid" x1="{x(mid)}" x2="{x(mid)}" y1="18" y2="82"/>')
    parts.append(f'<line class="pg-own" x1="{x(own)}" x2="{x(own)}" y1="0" y2="100"/>')
    return (
        '<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true" '
        f'focusable="false">{"".join(parts)}</svg>'
    )


class Context:
    """Everything a page needs besides its own program."""

    def __init__(self, con):
        if SCORECARD_RELEASE not in ONE_YEAR_COHORTS:
            raise SystemExit(
                f"build_program_pages: whose one-year earnings does {SCORECARD_RELEASE} publish? "
                "Add ONE_YEAR_COHORTS"
            )
        self.groups, ctx = br.context(con)
        self.names, self.majors, self.profiles = ctx["names"], ctx["slugs"], ctx["profiles"]
        self.shared_names, self.rankings = ctx["shared_names"], ctx["pages"]
        vc = bc.PARQUET_DIR / "value_check.parquet"
        inst = bc.PARQUET_DIR / "institutions.parquet"
        self.done = completions(con, vc)
        # Each program's earnings as its profile shows them: four-year, else one-year.
        self.shown = {
            (cip, cred, aid): (e, horizon)
            for aid, cip, cred, e, horizon in con.execute(
                "SELECT coalesce(opeid6, 'unit:' || unitid), cip_code, credential_level, earnings, "
                f"earnings_horizon FROM {programs_sql(vc)}"
            ).fetchall()
        }
        # The high-school line of the campus a page names, never another campus's. programs_sql takes
        # any campus with a verdict, which gave a Puerto Rico page its Miami campus's Florida line.
        self.line, self.control = {}, {}
        for unit, line, control in con.execute(
            "SELECT unitid, max(earnings_threshold_state), any_value(control) "
            f"FROM read_parquet('{vc}') GROUP BY 1"
        ).fetchall():
            self.line[unit], self.control[unit] = line, control
        self.price = dict(
            con.execute(f"SELECT unitid, net_price_avg FROM read_parquet('{inst}')").fetchall()
        )
        self.degree_pages = {
            (f["cip"], f["cred"]) for f in bc.build_fields(con) if f["cred"] in DEGREE
        }
        self.here: dict[str, list] = defaultdict(list)  # aid number: its programs
        self.debt: dict[tuple, float | None] = {}
        for key, group in self.groups.items():
            debts = [p["debt"] for p in group.values() if p["debt"] is not None]
            self.debt[key] = statistics.median(debts) if debts else None
            for aid in group:
                self.here[aid].append(key)
        self.programs = qualifying(self.groups, self.done, self.majors, self.profiles)[:PAGES]
        self.path = {p.key: p.path for p in self.programs}
        # Two aid numbers can carry one college name: those pages say the city as well.
        self.same_name = Counter(
            (p.cip, p.cred, self.group(p)["campuses"][0]["name"]) for p in self.programs
        )
        self._ranked: dict[tuple, list] = {}

    def group(self, p: Program) -> dict:
        return self.groups[(p.cip, p.cred)][p.aid]

    def ranked(self, cip: str, cred: str, st: str | None) -> list[dict]:
        """A ranking page's colleges, or [] where there is no such page."""
        key = (cip, cred, st)
        if key not in self.rankings:
            return []
        if key not in self._ranked:
            self._ranked[key] = select(self.groups[(cip, cred)], st)["ranked"]
        return self._ranked[key]


def _own_row(ranked: list[dict], data: dict) -> dict | None:
    units = {c["unit"] for c in data["campuses"]}
    return next((r for r in ranked if r["at"]["unit"] in units), None)


def measured(data: dict, done: int) -> str:
    """Whose earnings these are. Beside the figure, because each sentence changes what it means."""
    n, campuses = int(data["n"]), data["campuses"]
    years = br.COHORTS[SCORECARD_RELEASE][0].replace(" and ", " or ")
    out = [
        f"<b>{n:,} graduates were measured.</b> They finished in {years}, had received federal aid, "
        "and were working and not enrolled."
    ]
    if done > SMALL_PART * n:
        out.append(
            f"That is a small part of the people who finish: {done:,} completions were reported in "
            "the latest year alone."
        )
    if n < SMALL_GROUP:
        out.append("With a group this small, a few people can move the figure a long way.")
    if len(campuses) > 1:
        states = Counter(c["st"] for c in campuses if known_state(c["st"]))
        where = ""
        if len(states) > 1:
            least = "at least " if sum(states.values()) < len(campuses) else ""
            where = f" in {least}{len(states)} states"
        out.append(
            f"ED gives one figure for all {len(campuses)} campuses{where} that share this "
            "college&rsquo;s federal aid number."
        )
    return " ".join(out)


def peers(cx: Context, p: Program, data: dict, st: str) -> dict[str | None, dict]:
    """The ranking the program is in: {state or None for the country: count, rank, middle, half}."""
    out = {}
    for where in (st, None):
        ranked = cx.ranked(p.cip, p.cred, where)
        own = _own_row(ranked, data)
        if own:
            pay = [r["e4"] for r in ranked]
            q1, _, q3 = statistics.quantiles(pay, n=4, method="inclusive")
            out[where] = {
                "n": len(pay),
                "rank": own["rank"],
                "mid": statistics.median(pay),
                "half": (q1, q3),
            }
    return out


def sentence(own: float, line: float | None, found: dict, st: str, undergraduate: bool) -> str:
    """The comparison in words. A graduate program leads with other colleges: the high-school line is
    not the federal test for it, and the sentence uses it only where there is nothing else."""
    place = esc(br.in_place(st))
    parts = [
        f"{versus(own, found[w]['mid'])} {at}"
        for w, at in ((st, f"in {place}"), (None, "nationally"))
        if w in found
    ]
    out, who = [], "its graduates"
    if line is not None and (undergraduate or not parts):
        gap = versus(own, line)
        than = "as" if gap == "the same" else "than"
        out.append(f"Its graduates earned {gap} {than} a typical high-school graduate in {place}.")
        who = "they"
    if parts:
        out.append(
            f"Against the middle college for this degree, {who} earned {' and '.join(parts)}."
        )
    if line is None:
        out.append(
            f"There is no high-school benchmark for {place}, so that comparison was not assessed."
        )
    return " ".join(out)


def missing_comparison(cx: Context, p: Program, data: dict, found: dict, st: str) -> str:
    """Why a comparison is not there."""
    place = esc(br.in_place(st))
    if None not in found:
        why = "Fewer than five colleges nationwide can be ranked for this degree, so it has no ranking."
    elif st in found:
        return ""
    elif {c["st"] for c in data["campuses"]} != {st}:
        why = (
            f"There is no comparison within {place}: ED gives one figure for all "
            f"{len(data['campuses'])} campuses, and not all of them are on record there."
        )
    else:
        why = (
            f"There is no comparison within {place}: fewer than five of its colleges can be ranked "
            "for this degree."
        )
    return f'<p class="note">{why}</p>'


def compare_table(cx: Context, p: Program, data: dict, found: dict, st: str) -> str:
    own, line = data["e4"], cx.line.get(p.unit)
    place, slug = esc(br.in_place(st)), cx.majors[p.cip]
    values = [own, *(x for q in found.values() for x in q["half"])]
    if line is not None:
        values.append(line)
    axis = (
        math.floor(min(values) * 0.96 / AXIS_STEP) * AXIS_STEP,
        math.ceil(max(values) * 1.03 / AXIS_STEP) * AXIS_STEP,
    )

    def row(name: str, sub: str, picture: str, figure: str, gap: str) -> str:
        sub = f'<span class="rk-sub">{sub}</span>' if sub else ""
        return (
            f'<tr><th scope="row">{name}{sub}</th><td class="pg-bar">{picture}</td>'
            f'<td class="num">{figure}</td><td class="num pg-d">{gap}</td></tr>'
        )

    elsewhere = {c["st"] for c in data["campuses"]} != {st}
    school = row(
        f"A typical high-school graduate in {place}",
        "the main campus&rsquo;s state" if elsewhere else "",
        strip(axis, own, line),
        money(line) if line is not None else "no state benchmark",
        f"<b>{versus(own, line)}</b>" if line is not None else "not assessed",
    )
    rows = []
    for where, q in found.items():
        lo, hi = q["half"]
        rows.append(
            row(
                f"The middle college in {place}" if where else "The middle college nationally",
                f'This program is <a href="{ranking_path(slug, p.cred, where)}">number '
                f"{q['rank']:,} of {q['n']:,}</a>. Half of colleges are between {money(lo)} and "
                f"{money(hi)}.",
                strip(axis, own, q["mid"], q["half"]),
                money(q["mid"]),
                f"<b>{versus(own, q['mid'])}</b>",
            )
        )
    rows = [school, *rows] if p.undergraduate else [*rows, school]
    key = [("own", "this program"), ("mid", "the figure it is compared with")]
    if found:
        key.append(("band", "the middle half of colleges"))
    # Each mark stays on the line of its label when the key wraps on a phone.
    keys = " ".join(
        f'<span class="pg-ki"><span class="pg-k pg-k--{mark}"></span> {text}</span>'
        for mark, text in key
    )
    return (
        '<div class="pg-wrap"><table class="t pg-cmp"><thead><tr><th>Compared with</th>'
        f'<th class="pg-bar"><span class="pg-ends"><span>${axis[0] // 1000:,}k</span>'
        f"<span>${axis[1] // 1000:,}k</span></span></th>"
        '<th class="num">Median earnings</th><th class="num">This program</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table></div>\n"
        f'      <p class="pg-key">{keys}</p>'
    )


def rule(p: Program, line: float | None) -> str:
    """What the high-school comparison is, and is not."""
    link = '<a href="/earnings-test/">What the test is</a>'
    if not p.undergraduate:
        not_it = " So the high-school comparison here is not that test." if line is not None else ""
        return f'<p class="md-rule">{pl.RULE_GRADUATE}{not_it} {link}</p>'
    if line is None:
        text = pl.RULE_NO_VERDICT
    else:
        text = (
            "The high-school line is the one the federal earnings test uses for undergraduate "
            "programs. This is Truewise&rsquo;s comparison, not the Department of "
            "Education&rsquo;s result."
        )
    tipped = ""
    if p.cip in TIPPED_CIP4:
        tipped = (
            '\n      <p class="caveat">The federal rule holds programs for tipped jobs, '
            f"{TIPPED_CIP4[p.cip]} among them, out of its first rounds: ED does not pass or fail "
            "them while it evaluates tax year 2025 or earlier. "
            '<a href="/earnings-test/#held">Held out at first</a></p>'
        )
    return f'<p class="md-rule">{text} {link}</p>{tipped}'


def facts(cx: Context, p: Program, data: dict) -> str:
    """Debt, the one-year figure, completions and price, each with what it covers."""
    missing = '<span class="pg-na">not published</span>'
    mid = cx.debt[(p.cip, p.cred)]
    rows = [
        (
            "Median debt at graduation",
            money(data["debt"]) if data["debt"] is not None else None,
            "Federal loans only."
            + (f" The middle program nationally: {money(mid)}." if mid is not None else ""),
        ),
        (
            "One year after finishing",
            money(data["e1"]) if data["e1"] is not None else None,
            f"What a later group earned ({ONE_YEAR_COHORTS[SCORECARD_RELEASE]}). These are "
            "different people, so the gap is not a raise."
            if data["e1"] is not None
            else "",
        ),
        (
            "Completions, latest year",
            f"{p.completions:,}",
            "As reported to the Department of Education"
            + (", all campuses added." if len(data["campuses"]) > 1 else "."),
        ),
    ]
    if p.undergraduate:
        price = cx.price.get(p.unit)
        rows.append(
            (
                "Average net price, whole college",
                f"{money(price)}<small> a year</small>" if price is not None else None,
                "After grants, for undergraduates with federal aid. "
                f'<a href="/college/{cx.profiles[p.unit]}/#cost">By family income</a>',
            )
        )
    items = "".join(
        f"<div><dt>{name}</dt><dd>{f'<b>{value}</b>' if value else missing}"
        f"{f'<span>{note}</span>' if note else ''}</dd></div>"
        for name, value, note in rows
    )
    return (
        '<aside class="side-panel pg-facts" aria-labelledby="facts-h">'
        f'<h2 class="side-panel__h" id="facts-h">Debt, cost and size</h2><dl>{items}</dl></aside>'
    )


def others(cx: Context, p: Program, data: dict, st: str) -> str:
    """The same degree elsewhere: the ranked colleges with the most completions and this one, by
    rank. Within the state where it has a ranking this program is in, else the country."""
    for where in (st, None):
        ranked = cx.ranked(p.cip, p.cred, where)
        own = _own_row(ranked, data)
        if own:
            break
    else:
        return ""
    aid_of = {c["unit"]: a for a, q in cx.groups[(p.cip, p.cred)].items() for c in q["campuses"]}

    def key(r: dict) -> tuple[str, str, str]:
        return p.cip, p.cred, aid_of[r["at"]["unit"]]

    rest = sorted(
        (r for r in ranked if r is not own),
        key=lambda r: (-cx.done.get(key(r), 0), int(r["at"]["unit"])),
    )[:OTHERS]
    rows = []
    for r in sorted([*rest, own], key=lambda r: (r["rank"], r["at"]["name"].lower())):
        c = r["at"]
        name, city = esc(c["name"]), c["city"]
        if r is own:
            name = f'{name} <span class="md-tag">This page</span>'
        else:
            href = cx.path.get(key(r))
            if href is None and c["unit"] in cx.profiles:
                href = f"/college/{cx.profiles[c['unit']]}/"
            name = f'<a href="{href}">{name}</a>' if href else name
        state = state_label(c["st"]) if where is None and known_state(c["st"]) else None
        sub = esc(", ".join(x for x in (city, state) if x))
        debt = (
            f'{money(r["debt"])}<span class="rk-u"> debt</span>'
            if r["debt"] is not None
            else '<span class="rk-na"><span class="rk-u">debt </span>not published</span>'
        )
        rows.append(
            f"<tr{' class=' + chr(34) + 'md-cur' + chr(34) if r is own else ''}>"
            f'<td class="num rk-r">{r["rank"]:,}</td>'
            f'<td class="rk-c">{name}<span class="rk-sub">{sub}</span></td>'
            f'<td class="num rk-e">{money(r["e4"])}</td>'
            f'<td class="num rk-n">{int(r["n"]):,}<span class="rk-u"> graduates</span></td>'
            f'<td class="num rk-d">{debt}</td></tr>'
        )
    at, slug = (f"in {esc(br.in_place(st))}" if where else "nationally"), cx.majors[p.cip]
    if len(rows) == len(ranked):
        lead = f"All {len(ranked)} ranked colleges {at}, in rank order."
    else:
        lead = (
            f"The {WORDS[len(rest)]} other ranked colleges {at} with the most completions, and this "
            "one, in rank order."
        )
    links = f'<a href="{ranking_path(slug, p.cred, where)}">All {len(ranked):,} ranked colleges {at}</a>'
    if where and (p.cip, p.cred, None) in cx.rankings:
        links += (
            f' &middot; <a href="{ranking_path(slug, p.cred, None)}">All '
            f"{cx.rankings[(p.cip, p.cred, None)]:,} nationally</a>"
        )
    return f"""<section id="others" aria-labelledby="others-h">
      <h2 id="others-h">The same degree at other colleges</h2>
      <p>{lead} Ranks move from year to year, and they adjust for neither pay nor living costs in each place.</p>
      <div class="rk-wrap"><table class="t rk"><thead><tr><th class="num">Rank</th><th>College</th><th class="num">Median earnings</th><th class="num">Graduates measured</th><th class="num">Median debt</th></tr></thead><tbody>
{chr(10).join(rows)}
</tbody></table></div>
      <p class="md-rank">{links}</p>
    </section>"""


def also(cx: Context, p: Program) -> str:
    """Other programs at the college: this major at other levels first, then by completions."""
    found = []
    for cip, cred in cx.here[p.aid]:
        earnings, horizon = cx.shown.get((cip, cred, p.aid), (None, None))
        if (cip, cred) == (p.cip, p.cred) or earnings is None:
            continue
        if cip not in cx.names or cred not in DEGREE or cred == NONCREDENTIAL:
            continue
        done = cx.done.get((cip, cred, p.aid), 0)
        found.append(((cip != p.cip, -done, cip, cred), cip, cred, earnings, horizon))
    if not found:
        return ""
    items = []
    for _, cip, cred, earnings, horizon in sorted(found)[:ALSO]:
        name = f"{esc(plain_name(cip, cx.names[cip]))}, {DEGREE[cred].heading.lower()}"
        href = cx.path.get((cip, cred, p.aid))
        name = f'<a href="{href}">{name}</a>' if href else name
        early = (
            '<span class="rk-sub">1-year earnings</span>'
            if horizon == "1yr_after_completion"
            else ""
        )
        items.append(f"<li><span>{name}</span><b>{money(earnings)}{early}</b></li>")
    return f"""<section id="also" aria-labelledby="also-h">
      <h2 id="also-h">Other programs here</h2>
      <p>What graduates earned: this major at other levels first, then the programs most students finish.</p>
      <ul class="pg-also">{"".join(items)}</ul>
      <p class="md-rank"><a href="/college/{cx.profiles[p.unit]}/#programs">Every program at this college</a></p>
    </section>"""


def title_and_desc(cx: Context, p: Program, data: dict) -> tuple[str, str]:
    """The major and the college first, so a title a search result cuts still names the page."""
    college, city = data["campuses"][0]["name"], data["campuses"][0]["city"]
    if cx.same_name[(p.cip, p.cred, college)] > 1 and city:
        college = f"{college}, {city}"
    level, plain = DEGREE[p.cred].title, plain_name(p.cip, cx.names[p.cip])
    short = plain if p.cip in cx.shared_names else short_label(p.cip, cx.names[p.cip])
    options = [
        f"{short} at {college}: {level} graduate earnings",
        f"{short} at {college}: {level} earnings",
        f"{short} ({level}) at {college}",
    ]
    title = next((t for t in options if len(t) <= br.TITLE_MAX), options[-1])
    pay = f"earned a median {money(data['e4'])} four years after finishing."
    desc = fit(
        f"{level} graduates in {plain} at {college} {pay} How that compares, and what they borrowed.",
        f"{level} graduates in {short} at {college} {pay} How that compares.",
        f"{level}, {short}, {college}: graduates {pay}",
        f"{college}: these {level} graduates {pay}",
    )
    return title, desc


def program_page(cx: Context, p: Program) -> str:
    data = cx.group(p)
    main = data["campuses"][0]
    college, st = main["name"], main["st"]
    slug, major, level = cx.profiles[p.unit], cx.majors[p.cip], DEGREE[p.cred]
    plain, line = plain_name(p.cip, cx.names[p.cip]), cx.line.get(p.unit)
    title, desc = title_and_desc(cx, p, data)
    trail = [
        ("Colleges", "/colleges/"),
        (state_label(st), f"/colleges/{st.lower()}/"),
        (college, f"/college/{slug}/"),
        (f"{plain}, {level.heading.lower().replace('&rsquo;', chr(39))}", p.path),
    ]
    crumbs = {
        "@context": "https://schema.org",
        "@type": "BreadcrumbList",
        "itemListElement": [
            {"@type": "ListItem", "position": i, "name": t, "item": f"{BASE}{u}"}
            for i, (t, u) in enumerate(trail, 1)
        ],
    }
    ld = (
        '  <script type="application/ld+json">\n  '
        + json.dumps(crumbs).replace("<", "\\u003c")
        + "\n  </script>\n"
    )
    page_head = head(title, desc, f"{BASE}{p.path}", ld).replace(
        "</head>",
        '  <link rel="stylesheet" href="/article.css" />\n'
        '  <link rel="stylesheet" href="/rankings.css" />\n'
        '  <link rel="stylesheet" href="/programs.css" />\n</head>',
        1,
    )
    links = " &rsaquo; ".join(f'<a href="{u}">{esc(t)}</a>' for t, u in trail[:-1])
    where = ", ".join(x for x in (main["city"], state_label(st)) if x)
    control = cx.control.get(p.unit)
    found = peers(cx, p, data, st)
    years, dollars = br.COHORTS[SCORECARD_RELEASE]
    if (p.cip, p.cred) in cx.degree_pages:
        up = (degree_path(major, p.cred), "What this degree pays everywhere")
    else:
        up = (f"/majors/{major}/", "This major at every degree level")
    body = f"""  <main class="wrap art md rkp pgp">
    <nav class="crumbs">{links} &rsaquo; {esc(plain)}, {level.heading.lower()}</nav>
    <h1>{level.heading} in {esc(plain)} at {esc(college)}</h1>
    <p class="idline">{esc(where)}{f" &middot; {esc(control)}" if control else ""}</p>
    <div class="pg-top">
    <div class="kf" role="group" aria-labelledby="kf-label">
      <p class="kf__label" id="kf-label">Median graduate earnings</p>
      <div class="kf__figure"><span class="kf__num">{money(data["e4"])}</span><span class="kf__of">a year, four years after finishing</span></div>
      <p class="kf__text">Half of the graduates measured earned more than this, and half earned less.</p>
      <p class="kf__qual">{measured(data, p.completions)}</p>
    </div>
    <section id="compare" aria-labelledby="compare-h">
      <h2 id="compare-h">How that compares</h2>
      <p class="pg-say">{sentence(data["e4"], line, found, st, p.undergraduate)}</p>
      {missing_comparison(cx, p, data, found, st)}
      {compare_table(cx, p, data, found, st)}
      <p class="note">Pay and living costs differ by place, and nothing here adjusts for them. Earnings record what graduates earned, not how much of it is due to the college.</p>
      {rule(p, line)}
    </section>
    {facts(cx, p, data)}
    </div>
    <div class="pg-low">
    {others(cx, p, data, st)}
    {also(cx, p)}
    </div>
    <section id="sources" aria-labelledby="sources-h">
      <h2 id="sources-h">Sources and definitions</h2>
      <ul class="srcs">
        <li>U.S. Department of Education, College Scorecard, release {SCORECARD_RELEASE}. Earnings are medians for graduates who received federal aid and were working and not enrolled four years after finishing: here, people who finished in {years}, in {dollars} dollars.</li>
        <li><b>The middle college</b> is the median of the colleges that can be ranked for this degree: those with {MIN_GRADUATES} or more graduates measured. <a href="/methodology/#rankings">How we rank</a></li>
        <li><b>A record, not a forecast.</b> These are past graduates. People who left before finishing are not counted.</li>
      </ul>
      <p class="md-next"><a class="btn" href="/college/{slug}/">{esc(college)}</a>
        <a class="btn btn--secondary" href="{up[0]}">{up[1]}</a>
        <a class="btn btn--text" href="{REPORT_URL}">Report an error</a></p>
    </section>
  </main>
"""
    return page_head + body + FOOTER + BEACON + "</body>\n</html>\n"


def main() -> None:
    cx = Context(duckdb.connect())
    colleges = SITE / "college"
    # A program that no longer has a page must not keep its old one in a local tree. A profile's own
    # folder holds only files, so every folder inside one is a major from this builder.
    for old in colleges.glob("*/*/"):
        if old.is_dir():
            shutil.rmtree(old)
    for p in cx.programs:
        d = SITE / p.path.strip("/")
        if not (colleges / cx.profiles[p.unit] / "index.html").exists():
            raise SystemExit(
                f"build_program_pages: {p.path} has no college page. Run build_college_pages first"
            )
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(program_page(cx, p), encoding="utf-8")
    units = len({p.unit for p in cx.programs})
    print(f"program pages: {len(cx.programs):,} programs at {units:,} colleges")
    print(f"wrote -> {colleges}/<college>/<major>/<degree>/")


if __name__ == "__main__":
    main()
