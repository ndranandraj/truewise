"""Graduate programs under the federal earnings test: how many fall below the line the rule sets for them.

The rule (91 FR 40136, 1 July 2026) holds a graduate program to the lowest of up to three medians for
bachelor's degree holders, by state and field, not to one national line (pipeline/grad_lines.py has the rule
and the source of the lines). Until December 2026 this page used one national band, $58,000 to $66,000, and
gave 1,760 to 3,515 programs, labelled a likely overestimate. It now applies each program's own line.

What ED's published files do not say is where a college's students come from, and that decides which of two
lines applies. So the page leads with the in-state line, and states beside it the lowest and highest counts
that any mix of the two lines could give.

One release of earnings, not a forecast: a program loses Direct Loans only after two failing years in three.

Writes /findings/stats-grad-exposure/ (page and CSV), its share card, and the /findings/ index.

Usage:
    python -m pipeline.build_stats_exposure
"""

from __future__ import annotations

import csv
import io
from collections import Counter, defaultdict
from statistics import median, quantiles

import duckdb

from pipeline import build_careers
from pipeline.build_college_pages import (
    BASE,
    BEACON,
    FOOTER,
    esc,
    head,
    money,
    sectnav_script,
)
from pipeline.build_earnings_test import FR_URL
from pipeline.build_fvtge import _date, _pct1
from pipeline.build_fvtge_source import DEC
from pipeline.build_majors_pages import major_slugs
from pipeline.build_package_data import SCORECARD_RELEASE
from pipeline.cip_names import plain_name
from pipeline.config import PARQUET_DIR, ROOT
from pipeline.degree_levels import DEGREE
from pipeline.dollar_years import RELEASES
from pipeline.grad_lines import GRADUATE, LINES, ONE_DOLLAR, Lines
from pipeline.og_images import card as render_card
from pipeline.program_unit import programs_sql
from pipeline.search_copy import fit
from pipeline.tokens_gen import BAD as OG_BAD

SITE = ROOT / "site"
SLUG = "stats-grad-exposure"
# UPDATED_ON is an editorial date: advance it when the finding's wording, figures or presentation change.
PUBLISHED_ON = "25 Jul 2026"
UPDATED_ON = "29 Dec 2026"
PEER_PAGE = "https://www.peer-center.org/research/acs-earnings-thresholds"
CC_BY = "https://creativecommons.org/licenses/by/4.0/"
CSV_NAME = f"graduate-programs-and-lines-{SCORECARD_RELEASE}.csv"
FIELDS_SHOWN = 12
SMALL = (
    30  # the rule's minimum number of graduates before it adds earlier years or similar programs
)

# ED's own estimate, in the final rule: Table 5.12, panel A, column 3 (91 FR 40223), percent of programs.
ED_ESTIMATE = {"5": "4.2", "6": "0.7", "7": "2.0", "8": "2.0"}
# Which figure turned out lowest, as a reader would say it.
BASIS = {
    "ba_national_field": "The same field, nationally",
    "ba_state_field": "The same field, in the college&rsquo;s state",
    "ba_state": "All bachelor&rsquo;s holders in the state",
    ONE_DOLLAR: "Set at $1: too few people surveyed",
}

NAV_ITEMS = [
    ("degree", "By degree"),
    ("field", "By field"),
    ("line", "How the line is set"),
    ("firm", "How firm this is"),
    ("changed", "What changed"),
    ("method", "Method"),
]


def load(con, lines: Lines) -> tuple[list[dict], int]:
    """Every graduate program with a published four-year median, with both of its lines, and how many
    graduate programs there are in all."""
    vc = PARQUET_DIR / "value_check.parquet"
    if not vc.exists():
        raise SystemExit("No value_check.parquet, run the pipeline first.")
    cols = (
        "unitid, inst_name, state, cip_code, cip_desc, credential_level, "
        "earnings_median_4yr, earnings_count_4yr"
    )
    rows = con.execute(
        f"""SELECT {cols} FROM {programs_sql(vc)}
            WHERE credential_level IN {GRADUATE} AND regexp_matches(unitid, '^[0-9]+$')
            ORDER BY unitid, cip_code, credential_level"""
    ).fetchall()
    out = []
    for unitid, name, state, cip, desc, cred, earn, counted in rows:
        if earn is None:
            continue
        here, away = lines.in_state(state, cip), lines.national(cip)
        out.append(
            {
                "unitid": unitid,
                "college": name,
                "state": state,
                "cip": cip,
                "field": plain_name(cip, desc),
                "cred": cred,
                "earn": earn,
                "counted": counted,
                "here": here,
                "away": away,
                "below_here": None if here is None else earn < here.amount,
                "below_away": earn < away.amount,
            }
        )
    return out, len(rows)


def compute(programs: list[dict], total: int, lines: Lines) -> dict:
    judged = [p for p in programs if p["here"] is not None]
    if not judged:
        raise SystemExit("no graduate program has both four-year earnings and a line")
    below = [p for p in judged if p["below_here"]]

    def moved(by: float) -> int:
        return sum(p["earn"] < p["here"].amount * by for p in judged)

    groups = defaultdict(list)
    for p in judged:
        groups[p["cip"]].append(p)
    fields = []
    for cip, ps in groups.items():
        n = sum(p["below_here"] for p in ps)
        if n:
            real = [p["here"].amount for p in ps if p["here"].basis != ONE_DOLLAR]
            fields.append(
                {
                    "cip": cip,
                    "name": ps[0]["field"],
                    "below": n,
                    "n": len(ps),
                    "line": median(real),
                }
            )
    fields.sort(key=lambda f: (-f["below"], f["n"], f["name"].lower(), f["cip"]))
    real_lines = [p["here"].amount for p in judged if p["here"].basis != ONE_DOLLAR]
    quarters = (
        quantiles(real_lines, n=4, method="inclusive") if len(real_lines) > 1 else real_lines * 3
    )
    small = [p for p in judged if p["counted"] is not None and p["counted"] < SMALL]
    # The page explains these two fields in words, so the words are checked against the lines.
    health, social = lines.national("51"), lines.national("44")
    if (health.basis, social.basis) != ("ba_national", "ba_national_field"):
        raise SystemExit("the health and social work sentence no longer matches the lines")
    return {
        "total": total,
        "with_earnings": len(programs),
        "no_state": len(programs) - len(judged),
        "n": len(judged),
        "below": len(below),
        "low": sum(p["below_here"] and p["below_away"] for p in judged),
        "high": sum(p["below_here"] or p["below_away"] for p in judged),
        "all_away": sum(p["below_away"] for p in judged),
        "by_cred": [
            (
                c,
                sum(p["cred"] == c for p in judged),
                sum(p["cred"] == c for p in below),
            )
            for c in GRADUATE
        ],
        "fields": fields,
        "basis": Counter(p["here"].basis for p in judged),
        "line_q1": quarters[0],
        "line_q3": quarters[2],
        "near": sum(
            p["here"].basis != ONE_DOLLAR
            and abs(p["earn"] - p["here"].amount) <= 0.05 * p["here"].amount
            for p in judged
        ),
        "down5": moved(0.95),
        "up5": moved(1.05),
        "small": len(small),
        "small_below": sum(p["below_here"] for p in small),
        "counts_known": sum(p["counted"] is not None for p in judged),
        "health": health,
        "social": social,
        "ca_cs": lines.in_state("CA", "1107"),
        "ca_social": lines.in_state("CA", "4407"),
    }


def csv_text(programs: list[dict]) -> str:
    """Every program with published earnings, with both lines, so either count can be made again."""
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(
        [
            "unitid",
            "college",
            "state",
            "cip4",
            "field",
            "degree",
            "graduates_measured",
            "median_earnings_4yr",
            "line_if_half_or_more_students_in_state",
            "line_set_by",
            "below_that_line",
            "line_if_most_students_from_elsewhere",
            "below_that_other_line",
        ]
    )
    yes = {True: "yes", False: "no", None: "no state on record"}
    for p in programs:
        here = p["here"]
        w.writerow(
            [
                p["unitid"],
                p["college"],
                p["state"] or "not on record",
                p["cip"],
                p["field"],
                DEGREE[p["cred"]].title,
                "not published" if p["counted"] is None else int(p["counted"]),
                int(p["earn"]),
                "no state on record" if here is None else f"{here.amount:.2f}",
                "no state on record" if here is None else here.basis,
                yes[p["below_here"]],
                f"{p['away'].amount:.2f}",
                yes[p["below_away"]],
            ]
        )
    return buf.getvalue()


def field_slugs(con) -> dict[str, str]:
    """Majors with a page, by field code; {} where the build has nothing to make them from."""
    if not (build_careers.PARQUET_DIR / "value_check.parquet").exists():
        return {}
    return major_slugs(build_careers.build_fields(con))


def render_page(s: dict, slugs: dict[str, str]) -> str:
    canonical = f"{BASE}/findings/{SLUG}/"
    title = "How many graduate programs fall below the new federal earnings line?"
    n, below, low, high = s["n"], s["below"], s["low"], s["high"]
    share, one_in = _pct1(below, n), round(n / below)
    # Within a search result (Prototype P), the range stays with the count.
    lead = (
        f"By our estimate {below:,} of {n:,} US graduate programs ({share}%) fall below their federal "
        f"earnings line; {low:,} to {high:,}"
    )
    desc = fit(
        f"{lead} depending on where students come from.",
        f"{lead}, by students' home states.",
        f"{lead} in all.",
    )
    ld = f"""  <script type="application/ld+json">
  {{"@context":"https://schema.org","@type":"BreadcrumbList","itemListElement":[
    {{"@type":"ListItem","position":1,"name":"Findings","item":"{BASE}/findings/"}},
    {{"@type":"ListItem","position":2,"name":"Graduate programs and the federal earnings line","item":"{canonical}"}}
  ]}}
  </script>
"""
    cut = render_card(
        SITE / "og" / "findings" / f"{SLUG}.png",
        "Finding · federal earnings test",
        "Graduate programs below their federal line",
        big=f"{below:,} of {n:,}",
        big_color=OG_BAD,
        sub=f"Truewise's estimate, not ED's result. Range: {low:,} to {high:,}.",
    )
    if cut:
        raise SystemExit("the graduate finding's share-card caption does not fit")
    page_head = head(
        title,
        desc,
        canonical,
        ld,
        og_image=f"/og/findings/{SLUG}.png",
        current={"/findings/": "true"},
    ).replace("</head>", '  <link rel="stylesheet" href="/article.css" />\n</head>', 1)

    dollars = RELEASES[SCORECARD_RELEASE]["four_year"]
    survey = LINES[SCORECARD_RELEASE]["survey"]
    cred_rows = "".join(
        f"<tr><td>{DEGREE[c].heading}</td><td class='num'>{b:,} of {k:,}</td>"
        f"<td class='num'>{_pct1(b, k)}%</td><td class='num'>{ED_ESTIMATE[c]}%</td></tr>"
        for c, k, b in s["by_cred"]
        if k
    )

    def field_name(f) -> str:
        slug = slugs.get(f["cip"])
        name = esc(f["name"])
        return f'<a href="/majors/{slug}/">{name}</a>' if slug else name

    top = s["fields"][:FIELDS_SHOWN]
    field_rows = "".join(
        f"<tr><td>{field_name(f)}</td><td class='num'>{f['below']:,} of {f['n']:,}</td>"
        f"<td class='num'>{_pct1(f['below'], f['n'])}%</td><td class='num'>{money(f['line'])}</td></tr>"
        for f in top
    )
    in_top = sum(f["below"] for f in top)
    basis_rows = "".join(
        f"<tr><td>{label}</td><td class='num'>{s['basis'][b]:,}</td></tr>"
        for b, label in BASIS.items()
        if s["basis"][b]
    )
    chips = "".join(f'<li><a href="#{i}">{t}</a></li>' for i, t in NAV_ITEMS)

    def table(label: str, thead: str, rows: str) -> str:
        return (
            f'<div class="tscroll" tabindex="0" role="region" aria-label="{label}"><table class="t">'
            f"<thead><tr>{thead}</tr></thead><tbody>{rows}</tbody></table></div>"
        )

    body = f"""  <main class="wrap art gp has-rail">
    <aside class="rail" aria-label="On this page"><div class="rail__inner"><h2>On this page</h2><ul>{chips}</ul></div></aside>
    <nav class="crumbs"><a href="/findings/">Findings</a> &rsaquo; Graduate programs and the federal line</nav>
    <h1>{esc(title)}</h1>
    <p class="dateline"><span>Published {PUBLISHED_ON}</span><span>updated {UPDATED_ON}</span></p>

    <div class="kf" role="group" aria-labelledby="kf-label">
      <p class="kf__label" id="kf-label">Key finding: our estimate, not ED&rsquo;s result</p>
      <div class="kf__figure"><span class="kf__num">{below:,}</span><span class="kf__of">of {n:,} graduate programs</span></div>
      <p class="kf__text">({share}%, about 1 in {one_in}) have graduates whose median earnings are below the line the new
        federal rule would set for that program.</p>
      <p class="kf__qual"><b>It could be {low:,} to {high:,}.</b> A program&rsquo;s line depends on whether at least half of
        the college&rsquo;s students come from its own state, which the data we use does not say. The count assumes they do;
        the range covers every college where they do not. <a href="#firm">Other reasons it could differ</a></p>
      <p class="kf__more"><span><b>{s["small_below"]:,}</b> of the {below:,} have earnings measured for fewer than {SMALL}
          graduates; ED will combine small programs with others, so their results may differ</span>
        <span>ED publishes no four-year earnings for <b>{s["total"] - s["with_earnings"]:,}</b> of {s["total"]:,} graduate
          programs</span></p>
    </div>

    <aside class="ext" aria-labelledby="ext-h">
      <p><b id="ext-h">No program has been tested yet.</b> ED expects its first results in 2027. A program loses federal
        loans only after falling below its line in two of any three years in a row, from July 2028 at the earliest. This
        page is one release of earnings, not a forecast. <a href="/earnings-test/">How the test works</a></p>
    </aside>

    <nav class="sectnav" aria-label="Sections">
      <p class="sectnav__label" id="sn-l">{len(NAV_ITEMS)} sections</p>
      <div class="sectnav__scroll"><ul aria-labelledby="sn-l">{chips}</ul></div>
    </nav>{sectnav_script()}

    <section id="degree" aria-labelledby="degree-h">
      <h2 id="degree-h">By degree</h2>
      <p>ED published its own estimate with the rule, from records it does not release program by program. It is set
        beside ours as a check. The two use different graduates and different programs, so they are not expected to
        match.</p>
      {table("Programs below their line, by degree", '<th>Degree</th><th class="num">Below the line</th><th class="num">Share</th><th class="num">ED&rsquo;s estimate</th>', cred_rows)}
      <p class="chart-src">ED&rsquo;s estimate: final rule, Table 5.12 (91 FR 40223), share of programs that would fail.</p>
    </section>

    <section id="field" aria-labelledby="field-h">
      <h2 id="field-h">By field</h2>
      <p>The {len(top)} fields with the most programs below their line hold {in_top:,} of the {below:,}. Large fields can
        have many programs here and still a small share, so read both columns.</p>
      {table("Fields with the most programs below their line", '<th>Field</th><th class="num">Below the line</th><th class="num">Share</th><th class="num">Middle line</th>', field_rows)}
      <p class="chart-src">Middle line: the median of the lines for that field&rsquo;s programs, which differ by state.
        Lines set at $1 are left out of it.</p>
      <p>The line matters as much as the earnings. The Census survey records a bachelor&rsquo;s degree by broad field only.
        Counseling programs classed under health are therefore grouped with nursing, and bachelor&rsquo;s holders in health
        typically earn no less than bachelor&rsquo;s holders overall. The field gives these programs no lower line, and
        nationally theirs is the figure for all bachelor&rsquo;s holders, {money(s["health"].amount)}. Social work has a field
        figure that is lower: {money(s["social"].amount)}.</p>
    </section>

    <section id="line" aria-labelledby="line-h">
      <h2 id="line-h">How the line is set</h2>
      <p>The rule does not hold graduate programs to one national figure. Each is compared with working adults aged 25 to
        34 whose highest degree is a bachelor&rsquo;s and who are not enrolled, and its line is the <b>lowest</b> of three
        medians: everyone like that in the college&rsquo;s state, those with a bachelor&rsquo;s in the same field in that state,
        and those with one in the same field nationally.</p>
      <p>In California the line for a computer science program is {money(s["ca_cs"].amount)}; for a social work program it is
        {money(s["ca_social"].amount)}. Leaving out lines set at $1, the middle half of
        these programs have lines between {money(s["line_q1"])} and {money(s["line_q3"])}. Which figure was the lowest:</p>
      {table("Which figure sets the line", '<th>Lowest figure</th><th class="num">Programs</th>', basis_rows)}
      <p>Where the survey has fewer than 16 people with that field in that state, the rule sets the line at $1, and no
        program falls below it.</p>
      <p>If fewer than half of a college&rsquo;s students come from its own state, only two figures are used: all
        bachelor&rsquo;s holders nationally, and the same field nationally. If that were so at every college, the count would
        be {s["all_away"]:,}.</p>
    </section>

    <section id="firm" aria-labelledby="firm-h">
      <h2 id="firm-h">How firm this is</h2>
      <ul>
        <li><b>Many programs sit close to their line.</b> {s["near"]:,} have median earnings within 5% of it, above or below.
          If every line were 5% lower the count would be {s["down5"]:,}; if 5% higher, {s["up5"]:,}.</li>
        <li><b>Many programs are small.</b> {s["small"]:,} of the {n:,} have earnings measured for fewer than {SMALL}
          graduates, and {s["small_below"]:,} of those are below their line. ED will add earlier years, then similar programs
          at the same college, until it has {SMALL}, and gives no result where it cannot.</li>
        <li><b>ED has not published its lines.</b> We use lines the PEER Center calculated from the same Census survey, for
          {survey}. ED says its lines will match the year in which graduates&rsquo; earnings are measured, so they will
          differ. Lines for one field in a small state can rest on few people.</li>
        <li><b>It is one release.</b> A median moves from year to year, and the rule acts only on two years in three.</li>
      </ul>
    </section>

    <section id="changed" aria-labelledby="changed-h">
      <h2 id="changed-h">What changed on this page</h2>
      <p>Until December 2026 this page compared every graduate program with one national line, $58,000 to $66,000, and
        said 1,760 to 3,515 of 11,602 fell below. It called that a likely overestimate and could not say by how much. With
        each program&rsquo;s own line the count is {below:,}, or at most {high:,} whichever line applies. The old count also included 90 post-baccalaureate certificates, which ED compares with
        high-school graduates; they are no longer counted here. <a href="/updates/">Corrections and updates</a></p>
    </section>

    <section id="method" aria-labelledby="method-h">
      <h2 id="method-h">Method and sources</h2>
      <p>Each program is counted once per college. Earnings and lines are both in {dollars} dollars.</p>
      <p><a class="btn btn--secondary" href="/findings/{SLUG}/{CSV_NAME}" download>Download all {s["with_earnings"]:,} programs with both lines (CSV)</a></p>
      <details class="more"><summary>Which programs are counted</summary><ul>
        <li>Master&rsquo;s, doctoral and first professional degrees and graduate certificates. {s["with_earnings"]:,} of
          {s["total"]:,} have a published median for the fourth year after finishing, the measure the rule uses.</li>
        <li>{s["no_state"]:,} of those are at colleges missing from ED&rsquo;s current institution file, so no state is on record
          and their line cannot be known. They are left out: {n:,} remain.</li></ul></details>
      <details class="more"><summary>How the figures were built</summary><ul>
        <li><b>The lines.</b> PEER Center&rsquo;s earnings thresholds, by state and two-digit field, from the Census Bureau&rsquo;s
          American Community Survey, {survey}. A field with no matching bachelor&rsquo;s field gets the line for all fields.</li>
        <li><b>Below.</b> The program&rsquo;s median is lower than its line. Equal to it is not below.</li>
        <li><b>The range.</b> {low:,} programs are below both of the lines they could be given; {high:,} are below at least
          one. Any mix of the two lines gives a count between them.</li>
        <li><b>ED&rsquo;s own total.</b> The final rule says about 3,302 programs could fail in the first year, undergraduate and
          graduate together (91 FR 40275). It does not list them.</li>
      </ul></details>
      <ul class="srcs"><li>PEER Center, <a href="{PEER_PAGE}">earnings thresholds, November 2026</a>, <a href="{CC_BY}">CC BY 4.0</a>, unchanged</li>
        <li>College Scorecard, release {SCORECARD_RELEASE}</li>
        <li><a href="{FR_URL}">Final rule</a>, 91 FR 40136, 1 July 2026; the line is defined at 34 CFR 668.2</li>
        <li>Reproduce: <code>published/value_check.parquet</code>, <code>pipeline/sources/</code>, <code>pipeline/grad_lines.py</code>, <code>pipeline/build_stats_exposure.py</code></li></ul>
    </section>
  </main>
"""
    return page_head + body + FOOTER + BEACON + "</body>\n</html>\n"


# The findings this module publishes, as directory names under site/findings/. This is the
# authoritative list: pipeline/prune_orphans.py checks the built tree against it, so a retired
# finding cannot linger on disk and ship from a local deploy (site/findings/data-audit/ did).
PUBLISHED_FINDINGS = ("stats-grad-exposure", "fvtge-reporting")


def render_index() -> str:
    canonical = f"{BASE}/findings/"
    title = "Findings: reproducible numbers from US education data"
    desc = (
        "Truewise findings: each a reproducible number from public federal education data, with the "
        "method and the dataset behind it."
    )
    # The header's Findings link opens this page (Prototype R), so it marks itself.
    p = [head(title, desc, canonical, current={"/findings/": "page"})]
    p.append('  <main class="wrap pg">\n')
    p.append('    <nav class="crumbs">Findings</nav>\n')
    p.append("    <h1>Findings</h1>\n")
    p.append(
        '    <p class="idline">Each finding is a reproducible number from public federal data, with '
        "its method and dataset. Corrections welcome.</p>\n"
    )
    p.append('    <ul class="schoollist">\n')
    p.append(
        '      <li><a href="/findings/fvtge-reporting/">Which colleges had not filed their federal '
        'earnings-transparency data?</a><div class="meta">The Department of Education\u2019s list of '
        f"colleges that had not submitted required FVT/GE files as of {_date(DEC.compiled)}, searchable, with "
        "what the College Scorecard shows about them.</div></li>\n"
    )
    p.append(
        '      <li><a href="/findings/stats-grad-exposure/">How many graduate programs fall below the '
        'new federal earnings line?</a><div class="meta">An estimate made with the line the rule would set '
        "for each program, by state and field, beside the Department of Education\u2019s own estimate.</div></li>\n"
    )
    p.append("    </ul>\n")
    p.append("  </main>\n")
    p.append(FOOTER)
    p.append(BEACON)
    p.append("</body>\n</html>\n")
    return "".join(p)


def main() -> None:
    con = duckdb.connect()
    lines = Lines()
    programs, total = load(con, lines)
    s = compute(programs, total, lines)
    out = SITE / "findings" / SLUG
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(render_page(s, field_slugs(con)))
    (out / CSV_NAME).write_text(csv_text(programs))
    (SITE / "findings" / "index.html").write_text(render_index())
    print(
        f"graduate programs below their line: {s['below']:,} of {s['n']:,} "
        f"({s['low']:,} to {s['high']:,} whichever line applies)"
    )
    print(f"wrote -> {SITE / 'findings'}")


if __name__ == "__main__":
    main()
