"""The page per program: which programs get one, what it says, and what links to it. The rules run on
made-up programs; the pages are built from the committed data and recounted here with plain queries."""

from __future__ import annotations

import re
import statistics
from collections import Counter
from pathlib import Path

import duckdb
import pytest

import pipeline.build_program_pages as bpp
import pipeline.build_sitemap as bsm
from pipeline import program_pages as pp
from pipeline import rankings as rk

ROOT = Path(__file__).resolve().parents[1]
PUBLISHED = ROOT / "published"
VC = PUBLISHED / "value_check.parquet"
EM_DASH = chr(0x2014)

# --- which programs -----------------------------------------------------------------------------


def _program(unit, e4=50_000.0, n=100, st="TX"):
    campus = {"unit": unit, "name": f"College {unit}", "st": st, "city": "Town", "flag": ""}
    return {"e4": e4, "e1": None, "n": n, "debt": None, "campuses": [campus]}


def _choose(group, done, cred="3", profiles=None):
    key = ("5138", cred)
    counts = {(*key, a): n for a, n in done.items()}
    return pp.qualifying(
        {key: group}, counts, {"5138": "nursing"}, profiles or {p: f"c-{p}" for p in "123456789"}
    )


def test_a_program_needs_enough_graduates_enough_completions_and_a_college_on_record():
    group = {
        "keeps": _program("1", n=30),
        "few graduates": _program("2", n=29),
        "few completions": _program("3"),
        "no figure": _program("4", e4=None, n=None),
        "no state": _program("5", st=None),
        "no profile": _program("77"),
    }
    done = dict.fromkeys(group, 30) | {"few completions": 29}
    assert [p.aid for p in _choose(group, done)] == ["keeps"]
    assert _choose(group, done)[0].path == "/college/c-1/nursing/bachelors/"
    assert _choose(group, done, cred="99") == [], "not a credential"


def test_the_most_completions_come_first_whatever_the_graduates_earned():
    group = {
        "low pay": _program("3", e4=15_000.0),
        "high pay": _program("1", e4=150_000.0),
        "tie": _program("2", e4=90_000.0),
    }
    chosen = _choose(group, {"low pay": 900, "high pay": 40, "tie": 40})
    assert [p.aid for p in chosen] == ["low pay", "high pay", "tie"], "a tie goes to the lower id"


def test_campuses_that_share_a_figure_have_their_completions_added(tmp_path):
    con = duckdb.connect()
    con.execute(
        f"""COPY (SELECT * FROM (VALUES ('1','A','5138','3',20.0), ('2','A','5138','3',15.0),
            ('3',NULL,'5138','3',NULL), ('x','B','5138','3',9.0))
            t(unitid, opeid6, cip_code, credential_level, completers_count))
            TO '{tmp_path / "v.parquet"}' (FORMAT parquet)"""
    )
    done = pp.completions(con, tmp_path / "v.parquet")
    assert done == {("5138", "3", "A"): 35, ("5138", "3", "unit:3"): 0}


def test_a_build_from_a_fixture_links_to_no_program_page(tmp_path):
    assert pp.available(duckdb.connect(), {}, tmp_path) == {}


# --- the pages, from the committed data ----------------------------------------------------------


@pytest.fixture(scope="module")
def cx():
    from pipeline import build_careers, build_site

    with pytest.MonkeyPatch.context() as m:
        m.setattr(build_careers, "PARQUET_DIR", PUBLISHED)
        m.setattr(build_site, "PARQUET_DIR", PUBLISHED)
        yield bpp.Context(duckdb.connect())


def _find(cx, college, cip, cred):
    return next(
        p
        for p in cx.programs
        if (p.cip, p.cred) == (cip, cred) and cx.group(p)["campuses"][0]["name"] == college
    )


def _text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def _main(html):
    return html[html.index("<main") : html.index("</main>")]


NURSING = ("California State University-Fullerton", "5138", "3")
SMALL = ("Santa Monica College", "2401", "2")
CAMPUSES = ("Milan Institute-San Antonio Ingram", "1204", "1")
GRADUATE = ("Harvard University", "2201", "7")


def test_the_pilot_is_the_largest_programs_each_at_one_address(cx):
    assert len(cx.programs) == pp.PAGES == len({p.path for p in cx.programs})
    counts = [p.completions for p in cx.programs]
    assert counts == sorted(counts, reverse=True)
    assert all(
        re.fullmatch(r"/college/[a-z0-9-]+/[a-z0-9-]+/[a-z-]+/", p.path) for p in cx.programs
    )
    below = sum(cx.group(p)["e4"] < (cx.line[p.unit] or 0) for p in cx.programs)
    assert below > 100, "low earners are not left out"


def test_the_main_figures_are_the_ones_ed_published_for_the_college_named(cx):
    """Every program, against its main campus's own row. A Puerto Rico page once took the Florida
    line of another campus under the same aid number."""
    con = duckdb.connect()
    rows = {
        (u, c, k): (e4, n, line)
        for u, c, k, e4, n, line in con.execute(
            "SELECT unitid, cip_code, credential_level, earnings_median_4yr, earnings_count_4yr, "
            f"earnings_threshold_state FROM read_parquet('{VC}')"
        ).fetchall()
    }
    unlined = 0
    for p in cx.programs:
        data = cx.group(p)
        assert (data["e4"], data["n"], cx.line[p.unit]) == rows[(p.unit, p.cip, p.cred)], p.path
        if cx.line[p.unit] is None:
            unlined += 1
            page = _main(bpp.program_page(cx, p))
            assert "no state benchmark" in page and "not assessed" in page
            assert "a typical high-school graduate in" not in bpp.sentence(
                data["e4"], None, {}, data["campuses"][0]["st"], p.undergraduate
            )
    assert unlined > 5, "the case is in the data"


def test_a_rank_and_a_middle_are_the_ranking_pages_own(cx):
    p = _find(cx, *NURSING)
    text = _text(_main(bpp.program_page(cx, p)))
    for st, name in (("CA", "in California"), (None, "nationally")):
        ranked = rk.select(cx.groups[(p.cip, p.cred)], st)["ranked"]
        own = next(r for r in ranked if r["at"]["unit"] == p.unit)
        middle = statistics.median(r["e4"] for r in ranked)
        assert f"The middle college {name} This program is number {own['rank']}" in text
        assert f"of {len(ranked)}" in text
        assert bpp.money(middle) in text


def test_a_gap_is_the_difference_of_the_two_figures_printed():
    assert bpp.money(84_699.5) == "$84,700"
    assert bpp.versus(119_353, 84_699.5) == "$34,653 more", "not $34,654"
    assert bpp.versus(30_765, 33_516) == "$2,751 less"
    assert bpp.versus(40_000, 40_000.4) == "the same"


def test_the_sentence_gives_each_gap_and_says_what_was_not_compared():
    both = {"CA": {"mid": 118_577}, None: {"mid": 84_700}}
    say = bpp.sentence(119_353, 36_661, both, "CA", True)
    assert say == (
        "Its graduates earned $82,692 more than a typical high-school graduate in California. "
        "Against the middle college for this degree, they earned $776 more in California and "
        "$34,653 more nationally."
    )
    graduate = bpp.sentence(119_353, 36_661, both, "CA", False)
    assert "high-school" not in graduate and graduate.startswith("Against the middle college")
    assert "typical high-school graduate" in bpp.sentence(119_353, 36_661, {}, "CA", False)
    none = bpp.sentence(20_000, None, {}, "PR", True)
    assert none == (
        "There is no high-school benchmark for Puerto Rico, so that comparison was not assessed."
    )


def test_the_graduates_measured_and_what_limits_the_figure_sit_beside_it(cx):
    box = {}
    for name, who in (("nursing", NURSING), ("small", SMALL), ("campuses", CAMPUSES)):
        page = bpp.program_page(cx, _find(cx, *who))
        box[name] = _text(page[page.index('class="kf"') : page.index('id="compare"')])
        assert "graduates were measured." in box[name] and "had received federal aid" in box[name]
        assert "<details" not in _main(page)
    assert "a few people can move the figure" in box["small"]
    assert "a small part of the people who finish" in box["small"]
    assert "a few people can move" not in box["nursing"]
    assert "ED gives one figure for all 6 campuses in at least 3 states" in box["campuses"]


def test_a_graduate_page_never_calls_the_high_school_line_the_federal_test(cx):
    page = _text(_main(bpp.program_page(cx, _find(cx, *GRADUATE))))
    assert "compares graduate programs with bachelor&rsquo;s degree holders" in page
    assert "So the high-school comparison here is not that test." in page
    assert "Average net price" not in page, "the published price is for undergraduates"
    under = _text(_main(bpp.program_page(cx, _find(cx, *NURSING))))
    assert "not the Department of Education&rsquo;s result" in under
    assert "tipped jobs" not in under
    assert "tipped jobs" in _text(_main(bpp.program_page(cx, _find(cx, *CAMPUSES))))


def test_what_ed_does_not_publish_says_so(cx):
    page = bpp.program_page(cx, _find(cx, *SMALL))
    side = _text(page[page.index('class="side-panel pg-facts"') : page.index("</aside>")])
    assert "Median debt at graduation not published" in side
    assert "One year after finishing not published" in side
    for p in cx.programs[::150]:
        text = _text(_main(bpp.program_page(cx, p)))
        assert not re.search(r"\b(None|nan)\b|\$0\b", text), p.path


def test_the_one_year_figure_is_never_a_raise(cx):
    page = _text(bpp.program_page(cx, _find(cx, *NURSING)))
    assert "What a later group earned (2020-21 or 2021-22). These are different people" in page


def test_every_mark_is_on_the_picture_and_the_picture_is_only_a_picture(cx):
    for p in cx.programs[::25]:
        data = cx.group(p)
        st = data["campuses"][0]["st"]
        table = bpp.compare_table(cx, p, data, bpp.peers(cx, p, data, st), st)
        marks = [float(x) for x in re.findall(r' x1?="(-?[\d.]+)"', table)]
        assert marks and all(0 <= x <= 100 for x in marks), p.path
        assert table.count("<svg") == table.count('aria-hidden="true"')
        key = table[table.index('class="pg-key"') :]
        assert (
            key.count('<span class="pg-ki"><span class="pg-k ') == key.count("pg-k--") in (2, 3)
        ), "a mark can wrap away from its label"


def test_other_colleges_are_in_rank_order_with_this_one_marked(cx):
    p = _find(cx, *NURSING)
    page = bpp.others(cx, p, cx.group(p), "CA")
    ranks = [int(x) for x in re.findall(r'rk-r">(\d+)<', page)]
    assert ranks == sorted(ranks) and len(ranks) == bpp.OTHERS + 1
    assert page.count("This page") == 1 and page.count('class="md-cur"') == 1
    links = re.findall(r'rk-c"><a href="([^"]+)"', page)
    assert len(links) == bpp.OTHERS
    known = set(cx.path.values())
    assert all(x in known or re.fullmatch(r"/college/[a-z0-9-]+/", x) for x in links)


def test_titles_are_never_shared_and_descriptions_fit(cx):
    found = [bpp.title_and_desc(cx, p, cx.group(p)) for p in cx.programs]
    assert [t for t, n in Counter(t for t, _ in found).items() if n > 1] == []
    assert [d for d, n in Counter(d for _, d in found).items() if n > 1] == []
    assert max(len(d) for _, d in found) <= 155


def test_the_pages_follow_the_writing_rules(cx):
    for who in (NURSING, SMALL, CAMPUSES, GRADUATE):
        page = bpp.program_page(cx, _find(cx, *who))
        assert EM_DASH not in page
        assert page.count("<h1") == 1
        assert "<script" not in _main(page), "no script of its own"
        assert "/programs.css" in page and "/rankings.css" in page


def test_a_release_whose_one_year_graduates_are_not_recorded_stops_the_build(monkeypatch):
    monkeypatch.setattr(bpp, "SCORECARD_RELEASE", "2027-06-01")
    with pytest.raises(SystemExit, match="ONE_YEAR_COHORTS"):
        bpp.Context(None)


# --- what links to them --------------------------------------------------------------------------


def test_a_profile_row_opens_the_programs_own_page_with_and_without_the_script():
    from pipeline.build_profile_pilot import _program_cell

    row = {"program": "Nursing", "major": "nursing", "page": "/college/x/nursing/bachelors/"}
    assert (
        _program_cell(row) == '<a class="tw-prog" href="/college/x/nursing/bachelors/">Nursing</a>'
    )
    del row["page"]
    assert 'href="/majors/nursing/"' in _program_cell(row)
    js = (ROOT / "components" / "table.js").read_text()
    assert js.index("r.page") < js.index("r.major\n"), "the script asks for the page first too"


def test_only_the_college_a_page_names_links_to_it(cx):
    p = _find(cx, *CAMPUSES)
    units = [c["unit"] for c in cx.group(p)["campuses"]]
    from pipeline import build_careers, build_site
    from pipeline.build_profile_pilot import all_profiles

    with pytest.MonkeyPatch.context() as m:
        m.setattr(build_careers, "PARQUET_DIR", PUBLISHED)
        m.setattr(build_site, "PARQUET_DIR", PUBLISHED)
        con = duckdb.connect()
        pages = pp.available(con, cx.profiles, PUBLISHED)
        rows = all_profiles(con, VC, pages)
    assert set(pages.values()) == set(cx.path.values()), "the links and the pages agree"
    linked = [u for u in units if p.path in {r.get("page") for r in rows[u][1]}]
    assert linked == [p.unit]
    assert sum("page" in r for _, rs in rows.values() for r in rs) == pp.PAGES


def test_a_profile_says_where_a_name_leads_only_where_it_leads_somewhere_new():
    from pipeline.profile_layout import program_links_note

    assert program_links_note([{"program": "x"}]) == ""
    note = _text(program_links_note([{"page": "/a/"}, {"page": "/b/"}, {}]))
    assert "opens its own page where it has one (2 here)" in note


def test_the_program_section_keeps_one_introduction():
    """From 1100px .progs is a grid that puts every loose paragraph in one cell: the sentence about
    links was once a paragraph of its own, and printed on top of the introduction."""
    css = (ROOT / "site" / "profile.css").read_text()
    assert ".progs > p:not(.tw-source) { grid-column: 1; grid-row: 2;" in css
    source = (ROOT / "pipeline" / "build_canonical_profiles.py").read_text()
    section = source[source.index('id="programs"') : source.index("*table,")]
    assert section.count("<p>") == 1 and "{intro}{pl.program_links_note(rows)}</p>" in section


def test_program_pages_have_a_sitemap_of_their_own(tmp_path, monkeypatch):
    for path in ("x", "x/nursing/bachelors"):
        d = tmp_path / "college" / path
        d.mkdir(parents=True)
        (d / "index.html").write_text("x")
    monkeypatch.setattr(bsm, "SITE", tmp_path)
    seg = bsm.collect()
    assert seg["programs"] == ["https://truewise.dev/college/x/nursing/bachelors/"]
    assert seg["college"] == ["https://truewise.dev/college/x/"]


def test_the_builder_runs_after_the_pages_it_sits_under_in_every_build():
    for rel in ("preview-build.sh", "Makefile", ".github/workflows/deploy.yml"):
        text = (ROOT / rel).read_text()
        at = text.index("pipeline.build_program_pages")
        assert text.index("pipeline.build_college_pages") < at
        assert text.index("pipeline.build_rankings") < at < text.index("pipeline.build_sitemap")


def test_the_layout_check_opens_pages_that_the_build_writes(cx):
    probe = (ROOT / "tests" / "layout_probe.js").read_text()
    routes = re.findall(r'path: "(/college/[a-z0-9-]+/[a-z0-9-]+/[a-z-]+/)"', probe)
    assert len(routes) == 3
    assert set(routes) <= {p.path for p in cx.programs}, "a route with no page"


def test_the_methodology_states_the_rules_the_build_uses():
    text = _text((ROOT / "site" / "methodology" / "index.html").read_text())
    assert f"The {pp.PAGES:,} programs that the most students finish" in text
    assert f"for at least {rk.MIN_GRADUATES} graduates" in text
    assert f"reports at least {pp.MIN_COMPLETIONS} completions" in text


def test_on_a_built_site_every_program_page_is_linked_from_its_college():
    college = ROOT / "site" / "college"
    built = {
        f"/{p.parent.relative_to(ROOT / 'site').as_posix()}/"
        for p in college.glob("*/*/*/index.html")
    }
    if not built:
        pytest.skip("site not built")
    link = re.compile(r'href="(/college/[^/"#]+/[^/"#]+/[^/"#]+/)"')
    own, others = set(), set()
    for page in college.glob("*/index.html"):
        found = set(link.findall(page.read_text(encoding="utf-8")))
        assert all(x.startswith(f"/college/{page.parent.name}/") for x in found)
        own |= found
    for pattern in ("college/*/*/*/index.html", "majors/*/*/*/index.html"):
        for page in (ROOT / "site").glob(pattern):
            others |= set(link.findall(page.read_text(encoding="utf-8")))
    assert own == built, "a page its college does not link to, or a link with no page"
    assert others <= built, "a link with no page"
