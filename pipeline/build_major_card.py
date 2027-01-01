"""Build /card/: "Your college, by major", a card a graduate can save and share (Prototype V, approved
1 January 2027).

One page and one data file. The image is drawn in the visitor's browser (site/assets/major-card.js),
so there is no image file per college: the site is close to its plan's limit of 20,000 files.

Rules the card keeps:

* Bachelor's programs, median earnings four years after finishing, 30 or more graduates measured.
* One program per federal aid number x field (pipeline.program_unit). Campuses that share ED's figure
  share one card, under the main campus's name; a branch campus opens that card and the page says so.
* A card needs five or more such majors. Any other college gets the reason, never an empty card.
* The population, the years, the dollars and the number of graduates are on the image itself, because
  the image travels without the page.

Run after the parquet files are staged:
    python -m pipeline.build_major_card
"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict

import duckdb

from pipeline import build_site
from pipeline.build_college_pages import (
    BASE,
    BEACON,
    FOOTER,
    build_slugs,
    head,
    known_state,
    qualifying_schools,
)
from pipeline.build_package_data import SCORECARD_RELEASE
from pipeline.build_rankings import COHORTS
from pipeline.cip_names import plain_name
from pipeline.config import ROOT
from pipeline.og_images import card as render_card
from pipeline.program_unit import programs_sql
from pipeline.rankings import MIN_GRADUATES
from pipeline.search_copy import fit

SITE = ROOT / "site"
SLUG = "card"
MIN_MAJORS = 5
MAIN = re.compile(r"[- ]Main Campus$")
# The one field whose name does not fit on the card at a readable size (87 characters in full).
TOO_LONG = {"4399": "Homeland Security and Related Protective Services, Other"}
TITLE = "Your college, by major: what graduates earned"
DESC = (
    "Look up a college and save a card of its highest- and lowest-paid majors: median earnings four "
    "years after finishing, for graduates who had federal aid."
)


def card_data(con) -> dict:
    """What the page's script draws from.

    majors    [[cip, name], ...]
    colleges  {slug: [name, place, campuses, [[index into majors, earnings, graduates], ...]]},
              highest earnings first
    few       {slug: how many majors qualify}, for colleges with one to four
    same      {branch campus slug: the slug whose card covers it}
    """
    if SCORECARD_RELEASE not in COHORTS:
        raise SystemExit(f"build_major_card: whose earnings does {SCORECARD_RELEASE} publish?")
    years, dollars = COHORTS[SCORECARD_RELEASE]
    src = str(build_site.PARQUET_DIR / "value_check.parquet")
    schools = qualifying_schools(build_site.build_model(con)[0])
    slugs = build_slugs(schools)

    groups = defaultdict(list)
    for row in con.execute(
        f"""SELECT opeid6, unitid, cip_code, cip_desc, earnings, earnings_count_4yr
        FROM {programs_sql(src)}
        WHERE credential_level = '3' AND earnings_horizon = '4yr_after_completion'
          AND earnings_count_4yr >= ?
        ORDER BY opeid6, cip_code, unitid""",  # majors are numbered in this order, in every build
        [MIN_GRADUATES],
    ).fetchall():
        if row[1] in slugs:
            groups[row[0]].append(row)
    campuses = defaultdict(set)  # every campus whose own rows carry one of these figures
    for ope, unit in con.execute(
        """SELECT DISTINCT opeid6, unitid FROM read_parquet(?)
        WHERE credential_level = '3' AND earnings_median_4yr IS NOT NULL
          AND earnings_count_4yr >= ?""",
        [src, MIN_GRADUATES],
    ).fetchall():
        if unit in slugs:
            campuses[ope].add(unit)

    index: dict[tuple, int] = {}
    colleges, few, same = {}, {}, {}
    for ope, rows in sorted(groups.items()):
        # program_unit puts a shared program on the main campus wherever the main campus offers it.
        unit = min(Counter(r[1] for r in rows).items(), key=lambda kv: (-kv[1], kv[0]))[0]
        slug, school = slugs[unit], schools[unit]
        for other in sorted(campuses[ope] - {unit}):
            same[slugs[other]] = slug
        if len(rows) < MIN_MAJORS:
            few[slug] = len(rows)
            continue
        majors = []
        for _, _, cip, desc, earnings, graduates in rows:
            # The plain name in full: short_label cuts "Linguistic, Comparative, and..." to "Linguistic".
            name = TOO_LONG.get(cip) or plain_name(cip, desc)
            majors.append((index.setdefault((cip, name), len(index)), name, earnings, graduates))
        majors.sort(key=lambda m: (-m[2], m[1]))
        place = [school.get("city"), school["state"] if known_state(school["state"]) else None]
        colleges[slug] = [
            # One figure can cover 21 campuses, so the card does not say "Main Campus".
            MAIN.sub("", school["name"]),
            ", ".join(p for p in place if p),
            len(campuses[ope]),
            [[i, int(e), int(n)] for i, _, e, n in majors],
        ]
    # Three names belong to more than one college (Columbia College); the place tells them apart.
    twice = [k for k, n in Counter((c[0], c[1]) for c in colleges.values()).items() if n > 1]
    if twice:
        raise SystemExit(f"build_major_card: two cards would look the same: {twice}")
    return {
        "years": years,
        "dollars": dollars,
        "release": release_label(SCORECARD_RELEASE),
        "majors": [list(k) for k in index],
        "colleges": colleges,
        "few": few,
        "same": same,
    }


def release_label(iso: str) -> str:
    """'2026-11-02' as 'Nov 2026'."""
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    return f"{months[int(iso[5:7]) - 1]} {iso[:4]}"


def render_page(data: dict) -> str:
    canonical = f"{BASE}/{SLUG}/"
    styles = (
        '  <link rel="stylesheet" href="/home.css" />\n'
        '  <link rel="stylesheet" href="/major-card.css" />\n</head>'
    )
    top = head(TITLE, fit(DESC), canonical, og_image=f"/og/{SLUG}.png").replace(
        "</head>", styles, 1
    )
    body = f"""  <main id="main" class="wrap mc">
    <nav class="crumbs"><a href="/">Truewise</a> &rsaquo; Your college, by major</nav>
    <h1>Your college, by major</h1>
    <p class="mc__lede">See what graduates of each major earned, and save the card to share.</p>
    <div class="mc__grid">
      <div class="mc__controls">
        <form class="h-search" action="/value-check/" method="get" role="search">
          <label for="mc-q">College</label>
          <div class="h-search__row"><input id="mc-q" name="q" type="search" placeholder="e.g. Ohio State" autocomplete="off" /></div>
        </form>
        <div id="mc-major-box" hidden>
          <label for="mc-major">Your major (optional)</label>
          <select id="mc-major"></select>
          <p class="mc__hint">It is marked on the card, with its place by pay.</p>
        </div>
        <p id="mc-msg" class="mc__msg" role="status"></p>
        <noscript><p class="mc__msg">The card is drawn in your browser and needs JavaScript. Every figure is also
          on the college&rsquo;s own page: <a href="/colleges/">browse colleges by state</a>.</p></noscript>
      </div>
      <div id="mc-result" class="mc__result" hidden>
        <canvas id="mc-card" width="1080" height="1350" role="img"></canvas>
        <div class="mc__actions">
          <button id="mc-share" type="button" hidden>Share</button>
          <button id="mc-save" type="button">Save image</button>
          <button id="mc-link" type="button" class="is-quiet">Copy link</button>
        </div>
        <p class="mc__hint">The image is made on your device and is not uploaded.</p>
      </div>
    </div>
    <section id="mc-all" class="mc__all" aria-labelledby="mc-all-h" hidden>
      <h2 id="mc-all-h"></h2>
      <p>Median earnings four years after finishing a bachelor&rsquo;s degree, for graduates who had federal
        aid (classes of {data["years"]}, in {data["dollars"]} dollars). Only majors with {MIN_GRADUATES} or more
        graduates measured are listed; the others had fewer, or ED published no figure for them. It records
        what graduates earned, not why. <span id="mc-campus"></span></p>
      <table><thead><tr><th scope="col">Major</th><th scope="col">Median earnings</th><th scope="col">Graduates measured</th></tr></thead>
        <tbody id="mc-rows"></tbody></table>
      <p><a id="mc-profile" href="/colleges/">Browse colleges by state</a></p>
    </section>
    <p class="mc__src">Source: U.S. Department of Education, College Scorecard, release {SCORECARD_RELEASE}.
      <a href="/methodology/">How the figures are made</a></p>
  </main>
"""
    scripts = """  <script defer src="/assets/college-search.js"></script>
  <script defer src="/components/search.js"></script>
  <script defer src="/assets/major-card.js"></script>
"""
    return top + body + FOOTER + scripts + BEACON + "</body>\n</html>\n"


def main() -> None:
    con = duckdb.connect()
    con.execute("SET enable_progress_bar=false")
    data = card_data(con)
    out = SITE / SLUG
    out.mkdir(parents=True, exist_ok=True)
    (out / "cards.json").write_text(
        json.dumps(data, separators=(",", ":"), ensure_ascii=False), encoding="utf-8"
    )
    (out / "index.html").write_text(render_page(data), encoding="utf-8")
    cut = render_card(
        SITE / "og" / f"{SLUG}.png",
        "Your college, by major",
        "What graduates of each major earned",
        big=None,
        sub=f"Look up any of {len(data['colleges']):,} colleges and save the card.",
    )
    if cut:
        raise SystemExit("build_major_card: the share image's caption was cut")
    print(f"major card: {len(data['colleges']):,} colleges, {len(data['majors'])} majors -> {out}")


if __name__ == "__main__":
    main()
