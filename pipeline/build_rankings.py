"""Ranking pages: each major and degree's colleges by graduate earnings, nationally and by state.

    /majors/<major>/<degree>/colleges/    every college that can be ranked
    /majors/<major>/<degree>/<state>/     the ones in one state

Design approved 29 December 2026 (Prototype T). What is ranked, and what is only listed, is decided
in pipeline.rankings. The page says how to read the ranks before it gives them, names one figure,
and counts every college it does not rank with the reason. All rows are in the HTML; the script
(site/assets/rankings.js) shows the first ones and adds a search box, so nothing depends on it.

Runs after build_major_degree_pages, whose pages these sit under and link to.

    python -m pipeline.build_rankings
"""

from __future__ import annotations

import json
import shutil
import statistics
from collections import Counter

import duckdb

from pipeline import build_careers as bc
from pipeline import program_pages
from pipeline.build_college_pages import (
    BASE,
    BEACON,
    FOOTER,
    UNKNOWN_STATE_LABEL,
    esc,
    head,
    known_state,
    money,
    state_label,
)
from pipeline.build_major_degree_pages import REPORT_URL, profile_slugs
from pipeline.build_majors_pages import major_slugs
from pipeline.build_package_data import SCORECARD_RELEASE
from pipeline.cip_names import plain_name, short_label
from pipeline.config import ROOT
from pipeline.degree_levels import DEGREE, degree_path
from pipeline.program_unit import UNDERGRAD_LEVELS
from pipeline.rankings import MIN_GRADUATES, UNDECIDED, load, pages, ranking_path, select
from pipeline.search_copy import fit

SITE = ROOT / "site"
SHOWN = 25  # rows the script shows first
TITLE_MAX = 60
TERRITORIES = {"PR", "GU", "VI", "AS", "MP"}

# The graduates whose four-year earnings each release publishes, from the cohort maps in ED's data
# dictionary (pipeline/dollar_years.py records the dollar years the same way). A release with no
# entry stops the build: whose earnings these are is not guessed.
COHORTS = {"2026-11-02": ("2017-18 and 2018-19", 2024)}

# Of the colleges in a major's top 10 on one-year earnings in the 2026-11-02 release, the share that
# were in it in the 2026-06-10 release: 64%, so 36% were new. Colleges with 30 or more graduates
# measured, in the 159 majors and degrees with 30 or more of them in both releases. ED updated only
# the one-year figures in that release, so this is measured on those (analysis/rank_stability.py).
NEW_TO_TOP10 = "more than 1 in 3"
STABILITY_GROUPS = 159


def _n(k: int, one: str, many: str) -> str:
    return f"{k:,} {one if k == 1 else many}"


def in_place(st: str) -> str:
    """The place's name as it reads after "in" or "outside"."""
    return "the District of Columbia" if st == "DC" else state_label(st)


def _where(c: dict, st: str | None) -> str:
    """City and state on the national page, city alone on a state's own page."""
    if st is not None:
        return esc(c["city"] or "")
    if not known_state(c["st"]):
        return UNKNOWN_STATE_LABEL
    return esc(", ".join(x for x in (c["city"], state_label(c["st"])) if x))


def _campuses(r: dict, st: str | None) -> str:
    """Whose figure it is, where one figure covers several campuses."""
    if r["n_campuses"] == 1:
        return ""
    note = f"One figure for its {r['n_campuses']} campuses"
    if r["outside"]:
        return f"{note}, {r['outside']} outside {esc(in_place(st))}"
    if r["unplaced"]:
        return f"{note}, {r['unplaced']} with no state on record"
    return note


def _college(
    r: dict, st: str | None, profiles: dict[str, str], programs: dict[str, str] | None = None
) -> str:
    """The college, linked to its page for this program where it has one, else to its profile."""
    c = r["at"]
    name = esc(c["name"])
    slug = profiles.get(c["unit"])
    href = (programs or {}).get(c["unit"]) or (f"/college/{slug}/" if slug else None)
    if href:
        name = f'<a href="{esc(href)}">{name}</a>'
    lines = [x for x in (_where(c, st), _campuses(r, st)) if x]
    return name + "".join(f'<span class="rk-sub">{x}</span>' for x in lines)


def table(
    ranked: list[dict],
    st: str | None,
    profiles: dict[str, str],
    programs: dict[str, str] | None = None,
) -> str:
    """Rank, college, the figure, the graduates behind it, and debt. The words in .rk-u take the
    column headings' place where the rows are laid out without them (phones, enlarged text)."""
    body = []
    for r in ranked:
        debt = (
            f'{money(r["debt"])}<span class="rk-u"> debt</span>'
            if r["debt"] is not None
            else '<span class="rk-na"><span class="rk-u">debt </span>not published</span>'
        )
        body.append(
            f'<tr><td class="num rk-r">{r["rank"]:,}</td>'
            f'<td class="rk-c">{_college(r, st, profiles, programs)}</td>'
            f'<td class="num rk-e">{money(r["e4"])}</td>'
            f'<td class="num rk-n">{int(r["n"]):,}<span class="rk-u"> graduates</span></td>'
            f'<td class="num rk-d">{debt}</td></tr>'
        )
    return (
        f'<div class="rk-wrap"><table class="t rk" data-shown="{SHOWN}"><thead><tr>'
        '<th class="num">Rank</th><th>College</th><th class="num">Median earnings</th>'
        '<th class="num">Graduates measured</th><th class="num">Median debt</th>'
        "</tr></thead><tbody>\n" + "\n".join(body) + "\n</tbody></table></div>"
    )


def care(ranked: list[dict], cred: str, st: str | None, has_states: bool) -> str:
    """What changes how the ranks should be read. Always visible, and before the ranks."""
    items = []
    if st is None:
        see = ' <a href="#states">Rank within one state</a>' if has_states else ""
        top = [r for r in ranked if r["rank"] <= 10]
        states = [r["at"]["st"] for r in top if known_state(r["at"]["st"])]
        lead = max(sorted(set(states)), key=states.count) if states else None
        share = ""
        if lead and len(ranked) >= 20 and states.count(lead) >= 4:
            k = states.count(lead)
            of = "the top 10" if len(top) == 10 else f"the {len(top)} colleges in the top 10"
            share = f"{'All' if k == len(top) else k} of {of} are in {esc(in_place(lead))}. "
        items.append(
            f"<b>Place matters.</b> {share}Pay and living costs differ by state, and this order "
            f"adjusts for neither.{see}"
        )
    else:
        items.append(
            "<b>Place matters.</b> A college is listed where its campus is. Its graduates may live "
            f"and work outside {esc(in_place(st))}."
        )
    if cred in UNDERGRAD_LEVELS:
        judged = [r for r in ranked if r["flag"] != UNDECIDED]
        low = sum(r["flag"] == "fails_earnings_premium" for r in judged)
        if low:
            pool = f"{_n(len(judged), 'college', 'colleges')} here"
            if len(judged) < len(ranked):
                pool += " that can be compared"
            count = f"At {low:,} of the {pool}" if low < len(judged) else f"At all {pool}"
            whose = "their state" if st is None else esc(in_place(st))
            items.append(
                f"<b>A high rank can still be low pay.</b> {count}, graduates earned less than a "
                f"typical high-school graduate in {whose}."
            )
    items.append(
        f"<b>Ranks shift.</b> When ED last updated one-year earnings, {NEW_TO_TOP10} of the "
        "colleges in a major&rsquo;s top 10 were new to it."
    )
    items.append(
        "<b>Earnings are not a grade.</b> They record what graduates earned, not how much of it is "
        "due to the college."
    )
    return (
        '<div class="rk-care" role="note" aria-label="Before you read the ranks">'
        '<p class="rk-care__h">Before you read the ranks</p><ul>'
        + "".join(f"<li>{i}</li>" for i in items)
        + "</ul></div>"
    )


def elsewhere(shared: list[dict], st: str) -> str:
    """Where the other campuses behind these figures are, as far as ED's file says."""
    known, unknown = (any(r[k] for r in shared) for k in ("outside", "unplaced"))
    places = [f"outside {esc(in_place(st))}"] if known else []
    if unknown:
        places.append("with no state on record")
    return " or ".join(places)


def coverage(sel: dict[str, list[dict]], st: str | None) -> str:
    """How many of the colleges that offer the degree are ranked, and why the rest are not."""
    total = sum(map(len, sel.values()))
    offer = f"{total:,} colleges{f' in {esc(in_place(st))}' if st else ''} that offer it"
    why = []
    if sel["small"]:
        why.append(
            f"{_n(len(sel['small']), 'has', 'have')} fewer than {MIN_GRADUATES} graduates measured"
        )
    if sel["shared"]:
        why.append(
            f"{_n(len(sel['shared']), 'shares', 'share')} one figure with campuses "
            f"{elsewhere(sel['shared'], st)}"
        )
    if sel["early"]:
        why.append(f"{_n(len(sel['early']), 'has', 'have')} only one-year earnings")
    if sel["none"]:
        why.append(f"{_n(len(sel['none']), 'has', 'have')} no earnings published")
    if not why:
        return f"All {offer} are ranked."
    return (
        f"{len(sel['ranked']):,} of the {offer} are ranked. {'; '.join(why)}. "
        '<a class="rk-nb" href="#unranked">Not ranked</a>'
    )


def _list(rows: list[dict], st: str | None, profiles: dict[str, str], figure=None) -> str:
    items = "".join(
        f"<li>{_college(r, st, profiles)}{f'<b>{figure(r)}</b>' if figure else ''}</li>"
        for r in rows
    )
    return f'<ul class="rk-list" data-more="10">{items}</ul>'


def unranked(
    sel: dict, st: str | None, profiles: dict[str, str], nat: str, has_states: bool
) -> str:
    """Every college without a rank, by reason. The national page counts the ones with no earnings
    and leaves their names to the state rankings."""
    parts = []
    if sel["small"]:
        rows = _list(
            sel["small"],
            st,
            profiles,
            lambda r: f'{money(r["e4"])} <span class="rk-of">{int(r["n"])} graduates</span>',
        )
        parts.append(
            f"<h3>Fewer than {MIN_GRADUATES} graduates measured ({len(sel['small']):,})</h3>"
            "<p>A few people can move a small group&rsquo;s figure a long way, so these are listed "
            f"by name, not ranked.</p>{rows}"
        )
    if sel["shared"]:
        place = elsewhere(sel["shared"], st)
        parts.append(
            f"<h3>One figure with campuses {place} ({len(sel['shared']):,})</h3>"
            "<p>ED measures these campuses together, so the figure is not a result for "
            f"{esc(in_place(st))} alone. Listed by name. The national page covers them: "
            f'<a href="{nat}">all colleges</a>.</p>'
            + _list(sel["shared"], st, profiles, lambda r: money(r["e4"]))
        )
    if sel["early"]:
        parts.append(
            f"<h3>Only one-year earnings published ({len(sel['early']):,})</h3>"
            "<p>One year after finishing is an earlier career stage, so these are listed by name, "
            f"not ranked.</p>{_list(sel['early'], st, profiles, lambda r: money(r['e1']))}"
        )
    if sel["none"]:
        why = (
            "This usually means too few graduates were measured. It is not a judgement of the "
            "program."
        )
        if st is None:
            names = (
                ' Each <a href="#states">state ranking</a> names the ones there.'
                if has_states
                else ""
            )
            rows = ""
        else:
            names, rows = "", _list(sel["none"], st, profiles)
        parts.append(
            f"<h3>No earnings published ({len(sel['none']):,})</h3><p>{why}{names}</p>{rows}"
        )
    if not parts:
        return ""
    return (
        '<section id="unranked" aria-labelledby="unranked-h"><h2 id="unranked-h">Not ranked</h2>'
        + "\n".join(parts)
        + "</section>"
    )


def shared_short_names(names: dict[str, str]) -> set[str]:
    """Majors whose title-length name is another major's too: "Homeland Security" and "Homeland
    Security, Law Enforcement, ... Other". Their titles use the whole name, or two pages would match."""
    count = Counter(short_label(cip, name) for cip, name in names.items())
    return {cip for cip, name in names.items() if count[short_label(cip, name)] > 1}


def title_and_desc(
    cip: str, name: str, cred: str, st: str | None, ranked: list, whole_name: bool = False
) -> tuple[str, str]:
    """The degree, field and place first, so a title a search result cuts still names the page."""
    level, plain = DEGREE[cred], plain_name(cip, name)
    short = plain if whole_name else short_label(cip, name)
    where = f" in {in_place(st)}" if st else ""
    n = f"{len(ranked):,} colleges"
    lead = f"{level.title} in {short}{where}: "
    options = [
        f"{lead}{n} ranked by graduate earnings",
        f"{lead}{n} by graduate earnings",
        f"{lead}colleges by graduate earnings",
        f"{lead}colleges by graduate pay",
        f"{lead}colleges by pay",
    ]
    title = next((t for t in options if len(t) <= TITLE_MAX), options[-1])
    adj = level.adjective.replace("&rsquo;", "'")
    mid = money(statistics.median(r["e4"] for r in ranked))
    desc = fit(
        f"{n}{where} ranked by what {adj} graduates in {plain} earned four years after finishing. "
        f"The middle one: {mid}.",
        f"{n}{where} ranked by what {level.title.lower()} graduates in {short} earned four years "
        f"on. The middle one: {mid}.",
        f"{n}{where} ranked by graduate earnings four years after finishing. The middle one: "
        f"{mid}.",
    )
    return title, desc


def _quartiles(values: list[float]) -> tuple[float, float]:
    q = statistics.quantiles(values, n=4, method="inclusive")
    return q[0], q[2]


def ranking_page(cip: str, cred: str, st: str | None, group: dict, ctx: dict) -> str:
    name, slug, count = ctx["names"][cip], ctx["slugs"][cip], ctx["pages"]
    profiles = ctx["profiles"]
    level, plain = DEGREE[cred], plain_name(cip, name)
    sel = select(group, st)
    ranked = sel["ranked"]
    if len(ranked) != count[(cip, cred, st)]:
        raise SystemExit(f"rankings: {cip} {cred} {st} ranks {len(ranked)}, listed as {count}")
    states = [s for c, d, s in count if (c, d) == (cip, cred) and s]
    nat = ranking_path(slug, cred, None)
    canonical = f"{BASE}{ranking_path(slug, cred, st)}"
    title, desc = title_and_desc(cip, name, cred, st, ranked, cip in ctx["shared_names"])
    trail = [
        ("Majors", "/majors/"),
        (plain, f"/majors/{slug}/"),
        (level.heading.replace("&rsquo;", "'"), degree_path(slug, cred)),
        ("Colleges by earnings", nat),
    ]
    if st:
        trail.append((state_label(st), ranking_path(slug, cred, st)))
    ld = (
        '  <script type="application/ld+json">\n  '
        + json.dumps(
            {
                "@context": "https://schema.org",
                "@type": "BreadcrumbList",
                "itemListElement": [
                    {"@type": "ListItem", "position": i, "name": t, "item": f"{BASE}{u}"}
                    for i, (t, u) in enumerate(trail, 1)
                ],
            }
        ).replace("<", "\\u003c")
        + "\n  </script>\n"
    )
    page_head = head(title, desc, canonical, ld, current={"/majors/": "true"}).replace(
        "</head>",
        '  <link rel="stylesheet" href="/article.css" />\n'
        '  <link rel="stylesheet" href="/rankings.css" />\n</head>',
        1,
    )
    crumbs = " &rsaquo; ".join(f'<a href="{u}">{esc(t)}</a>' for t, u in trail[:-1])
    earn = [r["e4"] for r in ranked]
    lo, hi = _quartiles(earn)
    facts = [
        ("The middle ranked college", money(statistics.median(earn))),
        ("Half of the ranked colleges", f"{money(lo)} to {money(hi)}"),
    ]
    if st and (cip, cred, None) in count:
        us = statistics.median(r["e4"] for r in select(group, None)["ranked"])
        facts.append(("The middle ranked college nationally", money(us)))
    dl = "".join(f"<div><dt>{k}</dt><dd><b>{v}</b></dd></div>" for k, v in facts)
    side = (
        '<section class="side-panel"><h2 class="side-panel__h">At a glance</h2>'
        f'<dl class="rk-facts">{dl}</dl></section>'
    )
    if states:
        if st:
            heading = "Other places"
            all_us = (
                f'<p class="rk-us"><a href="{nat}">All {count[(cip, cred, None)]:,} colleges, '
                "nationally</a></p>"
            )
        else:
            kind = "state or territory" if TERRITORIES & set(states) else "state"
            heading, all_us = f"Rank within one {kind}", ""
        here = {st: ' aria-current="page"'}
        items = "".join(
            f'<li><a href="{ranking_path(slug, cred, s)}"{here.get(s, "")}>{esc(state_label(s))}</a> '
            f"<span>{count[(cip, cred, s)]:,}</span></li>"
            for s in states
        )
        side += (
            f'\n      <section class="side-panel" id="states"><h2 class="side-panel__h">{heading}'
            f'</h2>{all_us}<ul class="rk-states">{items}</ul></section>'
        )
    ties = len({r["rank"] for r in ranked}) < len(ranked)
    tie_note = (
        '<p class="chart-src">Colleges with the same figure share a rank and are listed by name.</p>'
        if ties
        else ""
    )
    years, dollars = COHORTS[SCORECARD_RELEASE]
    where = f" in {esc(in_place(st))}" if st else ""
    state_rule = (
        " On a state page they are ranked only if every campus is on record in the state."
        if st
        else ""
    )
    body = f"""  <main class="wrap art md rkp">
    <nav class="crumbs">{crumbs} &rsaquo; {esc(trail[-1][0])}</nav>
    <h1>{level.heading} in {esc(plain)}{where}: colleges ranked by graduate earnings</h1>
    <p class="rk-lede">Ranked by one figure: the median earnings of each college&rsquo;s graduates four years after finishing.</p>
    <p class="rk-cover">{coverage(sel, st)}</p>
    <div class="rk-grid"><div class="rk-main">
      {care(ranked, cred, st, bool(states))}
      <div id="rk-tools"></div>
      {table(ranked, st, profiles, ctx["programs"].get((cip, cred)))}
      <script src="/assets/rankings.js"></script>
      {tie_note}
      {unranked(sel, st, profiles, nat, bool(states))}
      <section id="sources" aria-labelledby="sources-h">
        <h2 id="sources-h">Sources and definitions</h2>
        <ul class="srcs">
          <li>U.S. Department of Education, College Scorecard, release {SCORECARD_RELEASE}. Earnings are medians for graduates who received federal aid and were working and not enrolled four years after finishing: here, people who finished in {years}, in {dollars} dollars.</li>
          <li><b>Graduates measured</b> is ED&rsquo;s count of the people behind the figure. ED&rsquo;s smallest published group is {ctx["smallest"]}, and this page ranks none under {MIN_GRADUATES}.</li>
          <li><b>Median debt</b> is federal loans only, at graduation.</li>
          <li><b>One figure for several campuses:</b> ED measures campuses that share one federal aid number together, so they take one place.{state_rule}</li>
          <li><b>Ranks shift:</b> measured on the {STABILITY_GROUPS} majors and degrees with 30 or more such colleges in both of ED&rsquo;s 2026 releases. <a href="/methodology/#rankings">How we rank</a></li>
        </ul>
        <p class="md-next"><a class="btn" href="{degree_path(slug, cred)}">What this degree pays</a>
          <a class="btn btn--secondary" href="/compare/">Compare colleges</a>
          <a class="btn btn--text" href="{REPORT_URL}">Report an error</a></p>
      </section>
    </div>
    <aside class="rk-side" aria-label="About this ranking">
      {side}
    </aside>
    </div>
  </main>
"""
    return page_head + body + FOOTER + BEACON + "</body>\n</html>\n"


def context(con) -> tuple[dict, dict]:
    """(programs by major and degree, everything a page needs besides its own rows)."""
    if SCORECARD_RELEASE not in COHORTS:
        raise SystemExit(
            f"build_rankings: whose earnings does {SCORECARD_RELEASE} publish? Add COHORTS"
        )
    fields = bc.build_fields(con)
    groups = load(con)
    names = {f["cip"]: f["name"] for f in fields}
    profiles = profile_slugs(con)
    # {(cip, cred): {UNITID: address}} for the programs with a page of their own.
    programs: dict[tuple, dict[str, str]] = {}
    for (unit, cip, cred), path in program_pages.available(con, profiles).items():
        programs.setdefault((cip, cred), {})[unit] = path
    return groups, {
        "names": names,
        "shared_names": shared_short_names(names),
        "slugs": major_slugs(fields),
        "pages": pages(groups, fields),
        "profiles": profiles,
        "programs": programs,
        "smallest": min(int(p["n"]) for g in groups.values() for p in g.values() if p["n"]),
    }


def main() -> None:
    con = duckdb.connect()
    groups, ctx = context(con)
    majors = SITE / "majors"
    # A place that no longer has enough colleges must not keep its old page in a local tree.
    for old in majors.glob("*/*/*/"):
        if old.is_dir():
            shutil.rmtree(old)
    for cip, cred, st in ctx["pages"]:
        d = SITE / ranking_path(ctx["slugs"][cip], cred, st).strip("/")
        if not (d.parent / "index.html").exists():
            raise SystemExit(
                f"build_rankings: {d.parent} has no page. Run build_major_degree_pages first"
            )
        d.mkdir(parents=True, exist_ok=True)
        html = ranking_page(cip, cred, st, groups[(cip, cred)], ctx)
        (d / "index.html").write_text(html, encoding="utf-8")
    national = sum(st is None for _, _, st in ctx["pages"])
    print(f"ranking pages: {national:,} national, {len(ctx['pages']) - national:,} by state")
    print(f"wrote -> {majors}/<major>/<degree>/<colleges or state>/")


if __name__ == "__main__":
    main()
