"""Generate static, crawlable pages per major (field of study): /majors/<slug>/.

Targets "what does a <major> degree pay" searches. Each page bakes: median earnings by
degree level (the degree ladder), the typical range across schools, the Value Check pass
rate, and the BLS job outlook (occupations, projected growth, annual openings) when present.
Then it links to the interactive Careers browser.

Reuses build_careers.build_fields, so every major page shows the same numbers as the app.

Usage (from repo root, after the pipeline has produced value_check.parquet):
    python -m pipeline.build_majors_pages
"""

from __future__ import annotations

from collections import defaultdict

import duckdb

from pipeline import tokens_gen as tk
from pipeline.build_careers import build_fields
from pipeline.build_careers_demand import ep_years
from pipeline.build_college_pages import BASE, BEACON, FOOTER, esc, head, money, slugify
from pipeline.build_package_data import SCORECARD_RELEASE
from pipeline.cip_names import has_plain_name, plain_name, short_label, tidy_official
from pipeline.config import PARQUET_DIR, ROOT
from pipeline.og_images import card as render_card
from pipeline.program_unit import POSTBACC_LEVEL
from pipeline.search_copy import fit

SITE = ROOT / "site"

# Order the degree ladder from shortest credential to longest.
CRED_ORDER = {
    "Undergraduate Certificate or Diploma": 0,
    "Associate's Degree": 1,
    "Bachelor's Degree": 2,
    "Post-baccalaureate Certificate": 3,
    "Graduate/Professional Certificate": 4,
    "Master's Degree": 5,
    "Doctoral Degree": 6,
    "First Professional Degree": 7,
}

# Compact labels for the range chart's left axis (the full names are too long for it).
CRED_SHORT = {
    "Undergraduate Certificate or Diploma": "Certificate",
    "Associate's Degree": "Associate's",
    "Bachelor's Degree": "Bachelor's",
    "Post-baccalaureate Certificate": "Post-bacc cert",
    "Graduate/Professional Certificate": "Grad cert",
    "Master's Degree": "Master's",
    "Doctoral Degree": "Doctoral",
    "First Professional Degree": "First prof",
    "Non-Credential Program (Preparatory Coursework/Teacher Certification)": "Non-credential",
}


def growth_text(g: float) -> str:
    """Signed percent. The median can be -0.0, which formats as "-0%", so add 0.0 to normalise it."""
    return f"{g + 0.0:+g}%"


def _cred_short(cred: str) -> str:
    """Compact label for the chart axis, with a safe fallback so an unmapped credential can
    never overflow the label column."""
    return CRED_SHORT.get(cred) or (cred[:13] + "…" if len(cred) > 14 else cred)


def _k(v) -> str:
    """A compact dollar axis label, e.g. 85000 -> $85k."""
    return f"${round(v / 1000)}k"


def _ladder_chart(creds) -> str:
    """A horizontal range plot: one row per credential, showing the middle-half earnings band
    (25th to 75th percentile of school medians) and the median as a dot, on a shared axis. It
    makes the spread across schools visible, which a column of numbers cannot. Build-time inline
    SVG so it needs no JavaScript and the values live in the accessible description."""
    rows = [
        c
        for c in sorted(creds, key=lambda c: CRED_ORDER.get(c["credential"], 9))
        if c.get("med") is not None and c.get("p25") is not None and c.get("p75") is not None
    ]
    if not rows:
        return ""

    lo = min(c["p25"] for c in rows)
    hi = max(c["p75"] for c in rows)
    if hi <= lo:
        hi = lo + 1
    # A little breathing room on each side.
    pad = (hi - lo) * 0.06
    lo, hi = lo - pad, hi + pad

    # Two geometries, swapped by CSS in pg.css. SVG text is in user units and scales with the
    # viewBox, so one 640-wide chart squeezed into a 350px phone column set its labels at 5.5 to
    # 6px (September 2026 audit, V3). The narrow variant is drawn at phone width, so its 12px
    # labels render at about 12px; the wide one uses 12 to 13px so it stays legible down to 560px.
    wide = _ladder_svg(rows, lo, hi, pad, W=640, x0=132, x1=548, fs=12, fs_big=13, ids="")
    narrow = _ladder_svg(rows, lo, hi, pad, W=340, x0=104, x1=262, fs=12, fs_big=12, ids="M")
    return (
        '    <figure class="ladder-chart ladder--wide" style="margin:8px 0 4px">'
        + wide
        + "</figure>\n"
        '    <figure class="ladder-chart ladder--narrow" style="margin:8px 0 4px">'
        + narrow
        + "</figure>\n"
    )


def _ladder_svg(rows, lo, hi, pad, *, W, x0, x1, fs, fs_big, ids) -> str:
    top, row_h = 20, 30
    plot_b = top + len(rows) * row_h
    H = plot_b + 34

    def sx(v):
        return round(x0 + (v - lo) / (hi - lo) * (x1 - x0), 1)

    # Palette from design/tokens.json (generated), so the ladder cannot drift from the site.
    BAND, DOT, INK, SOFT, FAINT, LINE = (
        tk.LADDER_BAND,
        tk.BRAND,
        tk.INK,
        tk.INK_SOFT,
        tk.INK_FAINT,
        tk.LINE,
    )
    p = [
        f'<svg viewBox="0 0 {W} {H}" width="100%" role="img" '
        f'aria-labelledby="ladderT{ids} ladderD{ids}" style="max-width:{W}px;height:auto;margin:4px 0 2px">',
        f'<title id="ladderT{ids}">Earnings range across schools, by degree level</title>',
        f'<desc id="ladderD{ids}">Each row is a degree level: the bar is the middle half of schools\' '
        "program medians (25th to 75th percentile) and the dot is the overall median. "
        + "; ".join(
            f"{_cred_short(c['credential'])} median {money(c['med'])}, "
            f"{money(c['p25'])} to {money(c['p75'])}"
            for c in rows
        )
        + ".</desc>",
    ]
    # Vertical gridlines + axis labels at lo/mid/hi.
    for v in (lo + pad, (lo + hi) / 2, hi - pad):
        x = sx(v)
        p.append(
            f'<line x1="{x}" y1="{top - 6}" x2="{x}" y2="{plot_b}" stroke="{LINE}" stroke-width="1"/>'
        )
        p.append(
            f'<text x="{x}" y="{plot_b + 16}" text-anchor="middle" font-size="{fs}" fill="{FAINT}">{_k(v)}</text>'
        )
    # Rows.
    for i, c in enumerate(rows):
        cy = top + i * row_h + row_h / 2
        bx, bw = sx(c["p25"]), max(sx(c["p75"]) - sx(c["p25"]), 3)
        p.append(
            # The band tint is only 1.13 on paper, so on its own it is not a visible mark. The
            # design system requires any fill lighter than 3:1 to carry a 1px outline; ink-faint
            # is 5.00 on paper, so the range stays legible in high-contrast and in print.
            f'<rect x="{bx}" y="{cy - 5:.1f}" width="{bw:.1f}" height="10" rx="5" fill="{BAND}" '
            f'stroke="{FAINT}" stroke-width="1"/>'
        )
        p.append(
            f'<circle cx="{sx(c["med"])}" cy="{cy:.1f}" r="4.5" fill="{DOT}" stroke="#fff" stroke-width="1.5"/>'
        )
        p.append(
            f'<text x="{x0 - 8}" y="{cy + 4:.1f}" text-anchor="end" font-size="{fs}" fill="{SOFT}">'
            f"{esc(_cred_short(c['credential']))}</text>"
        )
        p.append(
            f'<text x="{x1 + 8}" y="{cy + 4:.1f}" font-size="{fs_big}" font-weight="600" '
            f'fill="{INK}" style="font-variant-numeric:tabular-nums">{money(c["med"])}</text>'
        )
    p.append("</svg>")
    return "".join(p)


def _json(s) -> str:
    import json as _j

    return _j.dumps(s if s is not None else "")


def _headline(creds) -> dict:
    """Representative row for the headline: prefer Bachelor's, else the most-reported."""
    for c in creds:
        if c["credential"] == "Bachelor's Degree":
            return c
    return max(creds, key=lambda c: c.get("programs") or 0)


TOP_SCHOOLS = 8


def schools_by_completions(con) -> dict[str, tuple[int, list[tuple[str, str, int]]]]:
    """{4-digit CIP: (total colleges reporting it, [(unitid, name, completions), ...])}.

    The selection rule, which the page states in words, is completions: the colleges where the
    most students finish this program. It is a fact about where people study, not a judgement
    about where they should, and the contract's editorial governance requires exactly that. A
    "best colleges for X" module would be a ranking this data cannot support.

    Stating it matters more than usual here. For nursing the rule surfaces Chamberlain, Western
    Governors, Grand Canyon, Walden and Capella, which are large online institutions; unlabelled,
    that list would read as an endorsement by the site that exists to scrutinise them. Labelled, it
    is simply true and useful.

    Ordered by completions then unitid, so a tie cannot move a link between builds.
    """
    vc = PARQUET_DIR / "value_check.parquet"
    if not vc.exists():
        return {}
    rows = con.execute(
        f"""
        SELECT substr(cip_code, 1, 4) AS cip4, unitid, any_value(inst_name) AS nm,
               sum(completers_count) AS completions
        FROM read_parquet('{vc}')
        WHERE regexp_matches(unitid, '^[0-9]+$')
        GROUP BY cip4, unitid
        HAVING sum(completers_count) > 0
        ORDER BY cip4, completions DESC, unitid
        """
    ).fetchall()
    out: dict[str, tuple[int, list]] = {}
    for cip4, unitid, nm, completions in rows:
        total, picks = out.setdefault(cip4, (0, []))
        out[cip4] = (total + 1, picks)
        if len(picks) < TOP_SCHOOLS:
            picks.append((unitid, nm, int(completions)))
    return out


def _schools_module(cip, plain, schools, slugs) -> str:
    """Colleges for this major, linked only where a profile actually exists."""
    total, picks = schools.get(cip[:4], (0, []))
    linked = [(u, nm, c) for u, nm, c in picks if u in slugs]
    if not linked:
        return ""
    p = ['    <h2 class="sec">Where this is studied</h2>\n']
    p.append(
        # "a program in X", so the article never meets the field's first letter: the earlier
        # "complete a {field} program" printed "a accounting program" on every vowel-led field.
        f'    <p class="idline">The {len(linked)} colleges where the most students complete a '
        f"program in {esc(plain)}, of {total:,} that report one. Ordered by number of "
        "completions only: this is where people study it, not a judgement about where to.</p>\n"
    )
    p.append('    <ul class="schoollist">\n')
    for unitid, nm, completions in linked:
        p.append(
            f'      <li><a href="/college/{esc(slugs[unitid])}/">{esc(nm)}</a>'
            f'<span class="meta"> {completions:,} completions</span></li>\n'
        )
    p.append("    </ul>\n")
    return "".join(p)


# How each credential reads in a sentence ("graduates with an associate's degree") and as a word
# before "graduates" in a title. The short labels ("Undergrad cert", "First prof.") are table
# labels: after "a" they printed "with a undergrad cert" on 28 pages until November 2026.
CRED_PHRASE = {
    "Bachelor's": ("a bachelor's degree", "bachelor's"),
    "Master's": ("a master's degree", "master's"),
    "Associate's": ("an associate's degree", "associate's"),
    "Undergrad cert": ("an undergraduate certificate", "certificate"),
    "Doctoral": ("a doctoral degree", "doctoral"),
    "Grad cert": ("a graduate certificate", "graduate-certificate"),
    "First prof.": ("a first professional degree", "professional-degree"),
    "Post-bacc cert": ("a post-baccalaureate certificate", "post-baccalaureate"),
}


def cred_phrase(cred_short: str) -> tuple[str, str]:
    """(sentence phrase, title word) for a credential; an unknown label stops the build rather
    than print a guess."""
    if cred_short not in CRED_PHRASE:
        raise SystemExit(f"build_majors_pages: no wording for the credential {cred_short!r}")
    return CRED_PHRASE[cred_short]


def major_description(field: str, cred_short: str, earn: str) -> str:
    """The figure with its credential, what it is and its horizon, within a search result.

    The figure is the median of program medians (build_fields), so "at the median US program". No
    program count: build_fields counts programs with a verdict, while the median takes in every
    program with earnings, including those with no state line."""
    phrase, word = cred_phrase(cred_short)
    core = (
        f"{field} graduates with {phrase} earned {earn} at the median US program, a few years "
        "after finishing"
    )
    return fit(
        f"{core}. By degree level, with the job outlook.",
        f"{core}.",
        f"{field}, {word}: graduates earned {earn} at the median US program, a few years after "
        "finishing.",
        f"{field}, {word} graduates: {earn} at the median US program, a few years after finishing.",
        f"{field}, {word}: {earn}, the median across US programs, a few years after finishing.",
    )


def card_caption(credential: str) -> str:
    """The share card's caption: the credential the figure belongs to, first.

    Short enough to fit on the card's one line for every credential: a longer wording was cut with an
    ellipsis on all 296 cards for a few hours on 25 December 2026. The card's top line already says
    "median graduate earnings"."""
    return f"{credential} graduates, a few years after finishing."


def ranking_links(creds, slug: str, ranked: dict[str, int]) -> str:
    """A line under the degree table: the degrees whose colleges are ranked (pipeline.rankings)."""
    from pipeline.degree_levels import DEGREE
    from pipeline.rankings import ranking_path

    links = [
        f'<a href="{ranking_path(slug, c["cred"], None)}">{DEGREE[c["cred"]].heading}</a> '
        f"({ranked[c['cred']]:,})"
        for c in sorted(creds, key=lambda c: CRED_ORDER.get(c["credential"], 9))
        if c.get("cred") in ranked
    ]
    if not links:
        return ""
    return (
        '    <p class="rank-links"><b>Colleges ranked by graduate earnings:</b> '
        + ", ".join(links)
        + "</p>\n"
    )


def major_page(cip, name, family, creds, slug, schools=None, slugs=None, ranked=None) -> str:
    canonical = f"{BASE}/majors/{slug}/"
    head_row = _headline(creds)
    lead_earn = money(head_row["med"])
    lead_cred = head_row["cred_short"]
    # Speak the visitor's language in the title and headings, keep the federal label as
    # provenance. The slug is deliberately still built from the official name, so existing
    # indexed URLs do not move.
    plain = plain_name(cip, name)
    official = tidy_official(name)
    show_official = has_plain_name(cip) and official.lower() != plain.lower()
    # Search copy (Prototype P): the field, then the credential, then the figure, so a cut title
    # loses the figure before the words that say whose figure it is.
    phrase, word = cred_phrase(lead_cred)
    field = short_label(cip, name)
    title = f"{field}: {word} graduates earned a median {lead_earn}"
    desc = major_description(field, lead_cred, lead_earn)
    ld = f"""  <script type="application/ld+json">
  {{"@context":"https://schema.org","@type":"BreadcrumbList","itemListElement":[
    {{"@type":"ListItem","position":1,"name":"Majors","item":"{BASE}/majors/"}},
    {{"@type":"ListItem","position":2,"name":{_json(plain)},"item":"{canonical}"}}
  ]}}
  </script>
"""
    # A share card carrying this field's real figure, so a posted link is not a generic card. The
    # caption names the credential first, so an ellipsis on a long field name never takes it
    # (correction, December 2026: the card showed the figure with no credential, and on 49 of the 296
    # cards it is not a bachelor's figure). Earnings, not "salary": that is what ED measures.
    og_path = SITE / "og" / "majors" / f"{slug}.png"
    render_card(
        og_path,
        "College major · median graduate earnings",
        short_label(cip, name),
        big=lead_earn,
        sub=card_caption(head_row["credential"]),
    )
    parts = [
        head(
            title,
            desc,
            canonical,
            ld,
            og_image=f"/og/majors/{slug}.png",
            current={"/majors/": "true"},
        )
    ]
    parts.append('  <main class="wrap pg">\n')
    parts.append(
        f'    <nav class="crumbs"><a href="/majors/">Majors</a> &rsaquo; {esc(plain)}</nav>\n'
    )
    parts.append(f"    <h1>{esc(plain)}</h1>\n")
    idline = esc(family)
    if show_official:
        idline += f' &middot; federal classification: <span class="offname">{esc(official)}</span>'
    parts.append(f'    <p class="idline">{idline}</p>\n')
    parts.append(
        f'    <div class="verdict">{esc(plain)} graduates with {esc(phrase)} typically '
        f"earned about <b>{lead_earn}</b>, measured a few years after finishing (median across US "
        f"programs, College Scorecard).</div>\n"
    )
    parts.append(
        # The button used to open this major in the Careers script's own view, which now forwards
        # here. It opens the list of all majors instead; each degree below has its own page.
        '    <div class="cta-row"><a class="btn" href="/careers/">Compare with other majors '
        "&rarr;</a></div>\n"
    )

    # Degree ladder: a range chart (the visual) above the exact table (the detail).
    parts.append('    <h2 class="sec">Median earnings by degree level</h2>\n')
    parts.append(_ladder_chart(creds))
    parts.append(
        '    <div class="tscroll" tabindex="0" role="region" aria-label="Earnings by degree"><table class="t"><thead><tr><th>Degree</th><th class="num">Median earnings</th>'
        '<th class="num">Typical range</th><th class="num">Schools</th>'
        '<th class="num">Clear the bar</th></tr></thead><tbody>\n'
    )
    # Each degree level has its own page (build_major_degree_pages), built from these same rows.
    from pipeline.degree_levels import degree_path

    for c in sorted(creds, key=lambda c: CRED_ORDER.get(c["credential"], 9)):
        rng = (
            f"{money(c['p25'])} to {money(c['p75'])}"
            if c.get("p25") is not None and c.get("p75") is not None
            else "not assessed"
        )
        passp = "not assessed" if c.get("pass_pct") is None else f"{c['pass_pct']}%"
        # None is unknown; a real 0 is a count and prints as 0.
        nsch = "not reported" if c.get("schools") is None else c["schools"]
        # A row with no level code (a hand-made one) has no page to link to.
        deg = degree_path(slug, c.get("cred"))
        cred_cell = esc(c["credential"])
        if deg:
            cred_cell = f'<a href="{deg}">{cred_cell}</a>'
        parts.append(
            f"      <tr><td>{cred_cell}</td><td class='num'>{money(c['med'])}</td>"
            f"<td class='num'>{rng}</td><td class='num'>{nsch}</td>"
            f"<td class='num'>{passp}</td></tr>\n"
        )
    parts.append("    </tbody></table></div>\n")
    parts.append(ranking_links(creds, slug, ranked or {}))
    has_postbacc = any(c.get("cred") == POSTBACC_LEVEL for c in creds)
    also = " and post-baccalaureate certificates" if has_postbacc else ""
    others = "other graduate programs" if has_postbacc else "graduate programs"
    parts.append(
        # The federal earnings-premium test uses the high-school line for undergraduate programs
        # only; the 2026 rule holds graduate programs to a bachelor's-holder line (correction,
        # December 2026: this note called the column the federal test on graduate rows too).
        '    <p class="src">"Clear the bar" is the share of programs whose graduates out-earn a '
        "typical high-school graduate, the line the federal earnings-premium test uses for "
        f"undergraduate programs{also}. The rule holds {others} to a bachelor&rsquo;s-holder line, "
        "so on a graduate degree&rsquo;s row this is Truewise&rsquo;s comparison, not the federal "
        "test. Typical range is the 25th to 75th percentile of program medians.</p>\n"
    )

    # BLS demand / outlook (from any credential row that carries it).
    demand = next((c["demand"] for c in creds if c.get("demand")), None)
    if demand:
        g = demand.get("growth_pct")
        opn = demand.get("annual_openings")
        # BLS unknowns read "not published", the site rule for BLS figures.
        gtxt = "not published" if g is None else growth_text(g)
        otxt = "not published" if opn is None else f"{int(round(opn)):,}"
        # The projection years come from the data (see build_careers_demand), not from this file.
        ep_start, ep_end = ep_years(demand["vintage"]["ep"])
        parts.append('    <h2 class="sec">Job outlook</h2>\n')
        parts.append(
            f'    <p class="idline">Projected employment growth <b>{gtxt}</b> ({ep_start} to {ep_end}), '
            f"about <b>{otxt}</b> openings a year across the occupations this field commonly leads "
            "to.</p>\n"
        )
        occ = demand.get("occupations") or []
        if occ:
            parts.append(
                '    <div class="tscroll" tabindex="0" role="region" aria-label="Related occupations"><table class="t"><thead><tr><th>Occupation</th><th class="num">Median pay</th>'
                '<th class="num">Growth</th><th class="num">Openings/yr</th></tr></thead><tbody>\n'
            )
            for o in occ:
                w = money(o.get("wage"))
                gr = "not published" if o.get("growth") is None else growth_text(o["growth"])
                op = (
                    "not published"
                    if o.get("openings") is None
                    else f"{int(round(o['openings'])):,}"
                )
                parts.append(
                    f"      <tr><td>{esc(o.get('title'))}</td><td class='num'>{w}</td>"
                    f"<td class='num'>{gr}</td><td class='num'>{op}</td></tr>\n"
                )
            parts.append("    </tbody></table></div>\n")
            parts.append(
                '    <p class="src">Occupation pay and outlook: U.S. Bureau of Labor Statistics '
                "(OEWS wages, Employment Projections). A field maps to several occupations, and the same "
                "occupations serve many majors, so these are the jobs this major commonly leads to, not "
                "positions reserved for its graduates; the openings should not be added up across majors.</p>\n"
            )

    if schools and slugs:
        parts.append(_schools_module(cip, plain, schools, slugs))

    parts.append(
        '    <p class="src">Earnings source: U.S. Department of Education College Scorecard '
        f"(release {SCORECARD_RELEASE}), median earnings of graduates measured up to four years after "
        "completing. Figures describe past graduates and are never a promise. Method: "
        '<a href="/methodology/">methodology</a>. '
        '<a href="https://github.com/ndranandraj/truewise/issues/new?labels=correction&title=Correction">'
        "Report an error</a>.</p>\n"
    )
    parts.append("  </main>\n")
    parts.append(FOOTER)
    parts.append(BEACON)
    parts.append("</body>\n</html>\n")
    return "".join(parts)


def majors_index(by_family) -> str:
    canonical = f"{BASE}/majors/"
    title = "What every college major pays"
    desc = (
        "Browse college majors to see median earnings by degree level, the range across schools, "
        "and the job outlook. Built on public federal data."
    )
    # The header's Majors link opens this page (Prototype R), so it marks itself.
    parts = [head(title, desc, canonical, current={"/majors/": "page"})]
    parts.append('  <main class="wrap pg">\n')
    parts.append('    <nav class="crumbs">Majors</nav>\n')
    parts.append("    <h1>What college majors pay</h1>\n")
    parts.append(
        '    <p class="idline">Median earnings by degree level and job outlook for each field of '
        'study, or <a href="/careers/">explore majors interactively</a>.</p>\n'
    )
    for family in sorted(by_family):
        parts.append(f'    <h2 class="sec">{esc(family)}</h2>\n')
        parts.append('    <ul class="schoollist">\n')
        for name, slug, lead in sorted(by_family[family], key=lambda x: x[0].lower()):
            parts.append(
                f'      <li><a href="/majors/{slug}/">{esc(name)}</a>'
                f'<div class="meta">graduates typically earn about {money(lead)}</div></li>\n'
            )
        parts.append("    </ul>\n")
    parts.append("  </main>\n")
    parts.append(FOOTER)
    parts.append(BEACON)
    parts.append("</body>\n</html>\n")
    return "".join(parts)


def major_slugs(fields) -> dict[str, str]:
    """{4-digit CIP: slug} for every major that gets a page.

    The profile pages link programme rows here, so this map is a URL contract the moment those
    links ship: 6,127 profiles would carry a broken link if a slug moved. Today it is a pure
    function of the name, because no two major names slugify alike, and a test holds that. The
    collision branch below is what would make it order-dependent, which is exactly how the college
    slugs became unstable across processes, so it is written to be noticed rather than relied on.
    """
    majors = {}
    for f in fields:
        majors.setdefault(f["cip"], {"cip": f["cip"], "name": f["name"]})
    slugs, used = {}, set()
    for cip, m in sorted(majors.items(), key=lambda kv: (kv[1]["name"].lower(), kv[0])):
        cand = slugify(m["name"])
        if cand in used:
            cand = f"{cand}-{cip}"
        used.add(cand)
        slugs[cip] = cand
    return slugs


def main() -> None:
    con = duckdb.connect()
    fields = build_fields(con)
    # Reciprocal links: 6,127 profiles point at majors; without this the graph is one-directional.
    #
    # This pulls build_site into the call chain, and build_site binds its own PARQUET_DIR at import
    # time, so a caller that redirects the warehouse elsewhere leaves build_site looking at the
    # original path. Ask exactly the question build_model asks, through build_model's own binding,
    # so the two cannot disagree: with no warehouse there, the major page renders without the
    # colleges module rather than failing to render at all. Its own content does not depend on it.
    from pipeline import build_site as _bs
    from pipeline.build_college_pages import build_slugs, qualifying_schools

    college_slugs: dict[str, str] = {}
    schools_for_cip: dict[str, tuple[int, list]] = {}
    if (_bs.PARQUET_DIR / "value_check.parquet").exists():
        all_schools, _, _ = _bs.build_model(con)
        college_slugs = build_slugs(qualifying_schools(all_schools))
        schools_for_cip = schools_by_completions(con)

    # Group per 4-digit CIP (a "major"): each carries its credential ladder.
    majors: dict[str, dict] = {}
    for f in fields:
        m = majors.setdefault(
            f["cip"], {"cip": f["cip"], "name": f["name"], "family": f["family"], "creds": []}
        )
        m["creds"].append(f)

    slugs = major_slugs(fields)
    from pipeline.rankings import available

    ranked: dict[str, dict[str, int]] = defaultdict(dict)
    for (cip, cred, st), n in available(con, fields).items():
        if st is None:
            ranked[cip][cred] = n

    majors_dir = SITE / "majors"
    majors_dir.mkdir(parents=True, exist_ok=True)
    by_family: dict[str, list] = defaultdict(list)
    for cip, m in majors.items():
        slug = slugs[cip]
        d = majors_dir / slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "index.html").write_text(
            major_page(
                cip,
                m["name"],
                m["family"],
                m["creds"],
                slug,
                schools_for_cip,
                college_slugs,
                ranked[cip],
            )
        )
        # Index by the plain name so the A-Z reads like a person wrote it, while the slug (and
        # therefore the URL) still derives from the official federal label.
        by_family[m["family"]].append(
            (plain_name(cip, m["name"]), slug, _headline(m["creds"])["med"])
        )

    (majors_dir / "index.html").write_text(majors_index(by_family))
    print(f"major pages: {len(majors):,}  |  families: {len(by_family)}")
    print(f"wrote -> {majors_dir}")


if __name__ == "__main__":
    main()
