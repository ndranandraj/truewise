"""The ranking pages: who is ranked, who is only listed and why, and what each page says. The rules run
on a synthetic table, so no figure here can come from the page being typed; the last tests recount
the committed data and check every link on a built site."""

from __future__ import annotations

import re
from pathlib import Path

import duckdb
import pytest

import pipeline.build_rankings as br
import pipeline.build_sitemap as bsm
from pipeline import rankings as rk

ROOT = Path(__file__).resolve().parents[1]
VC = ROOT / "published" / "value_check.parquet"
INST = ROOT / "published" / "institutions.parquet"
EM_DASH = chr(0x2014)
PASS, FAIL, NONE = "passes_earnings_premium", "fails_earnings_premium", "insufficient_data"
KEY = ("5138", "3")
FIELD = {"cip": "5138", "cred": "3", "name": "Registered Nursing."}


def _write(tmp_path, rows) -> tuple[Path, Path]:
    con = duckdb.connect()
    con.execute(
        "CREATE TABLE v (unitid VARCHAR, opeid6 VARCHAR, inst_name VARCHAR, state VARCHAR, "
        "cip_code VARCHAR, credential_level VARCHAR, earnings_median_4yr DOUBLE, "
        "earnings_median_1yr DOUBLE, earnings_count_4yr INTEGER, debt_median DOUBLE, "
        "value_flag VARCHAR, completers_count DOUBLE)"
    )
    con.executemany("INSERT INTO v VALUES (?,?,?,?,'5138','3',?,?,?,?,?,1)", rows)
    con.execute("CREATE TABLE i (unitid VARCHAR, city VARCHAR)")
    con.executemany("INSERT INTO i VALUES (?,?)", [(r[0], f"City {r[0]}") for r in rows])
    con.execute(f"COPY v TO '{tmp_path / 'value_check.parquet'}' (FORMAT parquet)")
    con.execute(f"COPY i TO '{tmp_path / 'institutions.parquet'}' (FORMAT parquet)")
    return tmp_path / "value_check.parquet", tmp_path / "institutions.parquet"


def _college(u, e4=None, n=None, st="TX", aid=None, e1=None, debt=20000.0, flag=PASS, name=None):
    return (str(u), aid or f"A{u}", name or f"College {u}", st, e4, e1, n, debt, flag)


# UNITIDs far above any real one, so ED's main-campus file cannot reorder them.
ROWS = [
    _college(900001, 90000, 100),
    _college(900002, 80000, 30, name="Zeta College"),  # the smallest group that is ranked
    _college(900003, 80000, 45, name="Alpha <& College"),  # the same figure: a shared rank
    _college(900004, 70000, 60, flag=FAIL, debt=None),
    _college(900005, 60000, 60),
    _college(900006, 99000, 29),  # the highest figure, on too few graduates
    _college(900007, e1=95000),  # one-year earnings only
    _college(900008, flag=NONE),  # nothing published
    # One figure, a campus here and one in California.
    _college(900009, 98000, 500, aid="CHAIN"),
    _college(900010, 98000, 500, aid="CHAIN", st="CA"),
    # One figure, a campus here and one ED's file does not place.
    _college(900011, 97000, 400, aid="PART"),
    _college(900012, 97000, 400, aid="PART", st=None, flag=NONE),
    # One figure, both campuses here.
    _college(900013, 65000, 50, aid="PAIR"),
    _college(900014, 65000, 50, aid="PAIR"),
]


@pytest.fixture
def group(tmp_path):
    vc, inst = _write(tmp_path, ROWS)
    return rk.load(duckdb.connect(), vc, inst)[KEY]


def _ids(rows):
    return [int(r["at"]["unit"]) - 900000 for r in rows]


def test_a_state_page_ranks_only_figures_known_to_be_the_states_own(group):
    sel = rk.select(group, "TX")
    assert _ids(sel["ranked"]) == [1, 3, 2, 4, 13, 5]
    assert _ids(sel["small"]) == [6]
    assert _ids(sel["shared"]) == [9, 11]
    assert _ids(sel["early"]) == [7]
    assert _ids(sel["none"]) == [8]


def test_the_national_page_ranks_a_shared_figure_once(group):
    sel = rk.select(group, None)
    assert _ids(sel["ranked"]) == [9, 11, 1, 3, 2, 4, 13, 5]
    assert sel["shared"] == []
    assert sum(map(len, sel.values())) == len({r[1] for r in ROWS})


def test_equal_figures_share_a_rank_and_the_next_rank_counts_them(group):
    sel = rk.select(group, "TX")
    assert [r["rank"] for r in sel["ranked"]] == [1, 2, 2, 4, 5, 6]


def test_a_figure_and_its_graduate_count_must_come_together(tmp_path):
    vc, inst = _write(tmp_path, [_college(900001, 90000, None)])
    with pytest.raises(SystemExit, match="without the other"):
        rk.load(duckdb.connect(), vc, inst)


def test_campuses_that_share_an_aid_number_but_not_a_figure_stop_the_build(tmp_path):
    rows = [_college(900001, 90000, 40, aid="X"), _college(900002, 80000, 40, aid="X")]
    vc, inst = _write(tmp_path, rows)
    with pytest.raises(SystemExit, match="disagree"):
        rk.load(duckdb.connect(), vc, inst)


def test_a_page_needs_five_ranked_colleges_and_a_degree_page_above_it(group):
    assert rk.pages({KEY: group}, [FIELD]) == {(*KEY, None): 8, (*KEY, "TX"): 6}
    assert rk.pages({KEY: group}, []) == {}
    four = {k: v for k, v in group.items() if k in ("A900001", "A900002", "A900003", "A900004")}
    assert rk.pages({KEY: four}, [FIELD]) == {}


def test_only_a_warehouse_with_graduate_counts_can_be_ranked(tmp_path):
    con = duckdb.connect()
    assert not rk.rankable(con, tmp_path), "nothing there"
    vc, _ = _write(tmp_path, ROWS)
    assert rk.rankable(con, tmp_path)
    con.execute(
        f"COPY (SELECT * EXCLUDE earnings_count_4yr FROM read_parquet('{vc}')) "
        f"TO '{tmp_path / 'less.parquet'}' (FORMAT parquet)"
    )
    (tmp_path / "less.parquet").replace(vc)
    assert not rk.rankable(con, tmp_path), "no counts"


def _ctx(group):
    return {
        "names": {"5138": FIELD["name"]},
        "shared_names": set(),
        "slugs": {"5138": "nursing"},
        "pages": rk.pages({KEY: group}, [FIELD]),
        "profiles": {"900001": "college-one", "900005": "college-five"},
        "programs": {KEY: {"900001": "/college/college-one/nursing/bachelors/"}},
        "smallest": 16,
    }


@pytest.fixture
def texas(group):
    return br.ranking_page(*KEY, "TX", group, _ctx(group))


@pytest.fixture
def national(group):
    return br.ranking_page(*KEY, None, group, _ctx(group))


def _text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))


def _section(html, start, end):
    return html[html.index(start) : html.index(end, html.index(start))]


def test_every_college_is_accounted_for_with_a_reason(texas):
    cover = _text(_section(texas, 'class="rk-cover">', "</p>"))
    assert "6 of the 11 colleges in Texas that offer it are ranked." in cover
    assert "1 has fewer than 30 graduates measured" in cover
    assert "2 share one figure with campuses outside Texas or with no state on record" in cover
    assert "1 has only one-year earnings" in cover
    assert "1 has no earnings published" in cover
    listed = _section(texas, 'id="unranked"', 'id="sources"')
    for u in (900006, 900009, 900011, 900007, 900008):
        assert f"College {u}" in listed


def test_a_campus_with_no_state_on_record_is_never_called_another_state(texas):
    listed = _section(texas, 'id="unranked"', 'id="sources"')
    part = _section(listed, "College 900011", "</li>")
    assert "One figure for its 2 campuses, 1 with no state on record" in part
    chain = _section(listed, "College 900009", "</li>")
    assert "One figure for its 2 campuses, 1 outside Texas" in chain


def test_the_cautions_come_before_the_ranks_and_are_never_folded_away(texas, national):
    for html in (texas, national):
        assert html.index('class="rk-care"') < html.index("<table")
        assert "<details" not in _section(html, "<main", "</main>")
        care = _text(_section(html, 'class="rk-care"', "</div>"))
        assert "more than 1 in 3 of the colleges" in care
        assert "not how much of it is due to the college" in care
    assert "Its graduates may live and work outside Texas." in _text(texas)
    assert "this order adjusts for neither" in _text(national)


def test_an_undergraduate_page_says_how_many_earned_less_than_a_high_school_graduate(texas):
    assert (
        "At 1 of the 6 colleges here, graduates earned less than a typical high-school graduate "
        "in Texas." in _text(texas)
    )


def test_a_graduate_page_makes_no_high_school_comparison(group):
    ranked = rk.select(group, "TX")["ranked"]
    assert "high-school" in br.care(ranked, "3", "TX", True)
    assert "high-school" not in br.care(ranked, "5", "TX", True)


def test_where_the_top_ten_is_one_place_the_national_page_says_so():
    def row(i, st):
        return {"rank": i, "flag": PASS, "at": {"st": st}}

    rows = [row(i, "CA" if i <= 9 else "TX") for i in range(1, 21)]
    assert "9 of the top 10 are in California." in br.care(rows, "3", None, True)
    rows = [row(i, "CA") for i in range(1, 21)]
    assert "All of the top 10 are in California." in br.care(rows, "3", None, True)
    tied = [row(min(i, 10), "CA") for i in range(1, 21)]
    assert "All of the 20 colleges in the top 10 are" in br.care(tied, "3", None, True)
    spread = [row(i, st) for i, st in enumerate(["CA", "TX", "NY", "OH", "FL"] * 4, 1)]
    assert " are in " not in br.care(spread, "3", None, True)


def test_a_college_opens_its_page_for_the_program_where_it_has_one(texas, national):
    for page in (texas, national):
        assert '<a href="/college/college-one/nursing/bachelors/">College 900001</a>' in page
        assert '<a href="/college/college-five/">College 900005</a>' in page, "no page of its own"


def test_rows_give_the_figure_its_graduates_and_an_unknown_debt_in_words(texas):
    rows = re.findall(r"<tr><td class=\"num rk-r\">.*?</tr>", texas)
    assert len(rows) == 6
    assert "College 900001</a>" in rows[0]
    assert "$90,000" in rows[0] and '>100<span class="rk-u"> graduates' in rows[0]
    assert "Alpha &lt;&amp; College" in rows[1], "names are escaped, and ties are by name"
    assert "not published" in rows[3] and "$0" not in rows[3]
    assert "One figure for its 2 campuses<" in rows[4]


def test_the_page_carries_no_script_of_its_own_inline(texas):
    main = _section(texas, "<main", "</main>")
    assert re.findall(r"<script[^>]*>", main) == ['<script src="/assets/rankings.js">']
    assert "style=" not in main


def test_the_script_finds_what_the_page_writes(texas):
    js = (ROOT / "site" / "assets" / "rankings.js").read_text()
    for hook in ('id="rk-tools"', 'class="t rk"', 'data-shown="25"', 'data-more="10"', "rk-c"):
        assert hook in texas
    for used in ('"table.rk"', '"rk-tools"', ".rk-c", ".rk-list[data-more]", "dataset.shown"):
        assert used in js


def test_titles_lead_with_the_degree_and_descriptions_fit(group):
    ranked = rk.select(group, "TX")["ranked"]
    title, desc = br.title_and_desc("5138", FIELD["name"], "3", "TX", ranked)
    assert title.startswith("Bachelor's in Nursing in Texas: ") and len(title) <= 60
    assert len(desc) <= 155 and "four years" in desc and "$75,000" in desc
    long = "Business, Management, Marketing, and Related Support Services, Other."
    title, desc = br.title_and_desc("5299", long, "3", "DC", ranked)
    assert "the District of Columbia" in title and len(desc) <= 155


def test_two_majors_with_one_short_name_do_not_share_a_title(group):
    ranked = rk.select(group, "TX")["ranked"]
    names = {
        "5138": FIELD["name"],
        "4303": "Homeland Security.",
        "4399": "Homeland Security, Law Enforcement, Firefighting and Related Protective "
        "Services, Other.",
    }
    shared = br.shared_short_names(names)
    assert shared == {"4303", "4399"}
    titles = {
        br.title_and_desc(cip, names[cip], "3", "TX", ranked, cip in shared)[0] for cip in shared
    }
    assert len(titles) == 2


def test_the_pages_follow_the_writing_rules(texas, national):
    for html in (texas, national):
        main = _section(html, "<main", "</main>")
        assert EM_DASH not in html
        assert not re.search(r"\b(n/a|N/A|best|worst)\b", _text(main))
        assert "NaN" not in main and "None" not in _text(main)


def test_a_release_whose_graduates_are_not_recorded_stops_the_build(monkeypatch):
    monkeypatch.setattr(br, "SCORECARD_RELEASE", "2027-06-01")
    with pytest.raises(SystemExit, match="COHORTS"):
        br.context(duckdb.connect())


def test_ranking_pages_have_sitemaps_of_their_own(tmp_path, monkeypatch):
    for path in ("colleges", "texas"):
        d = tmp_path / "majors" / "nursing" / "bachelors" / path
        d.mkdir(parents=True)
        (d / "index.html").write_text("x")
    monkeypatch.setattr(bsm, "SITE", tmp_path)
    seg = bsm.collect()
    base = "https://truewise.dev/majors/nursing/bachelors"
    assert seg["rankings"] == [f"{base}/colleges/"]
    assert seg["state-rankings"] == [f"{base}/texas/"]
    assert seg["major-degrees"] == []


def test_the_builder_runs_after_the_pages_it_sits_under_in_every_build():
    for rel in ("preview-build.sh", "Makefile", ".github/workflows/deploy.yml"):
        text = (ROOT / rel).read_text()
        assert text.index("pipeline.build_major_degree_pages") < text.index(
            "pipeline.build_rankings"
        )
        assert text.index("pipeline.build_rankings") < text.index("pipeline.build_sitemap")


def test_the_quoted_rank_movement_is_the_same_on_the_page_and_in_the_methodology():
    method = _text((ROOT / "site" / "methodology" / "index.html").read_text())
    assert (
        "36% of the places in a major's top 10 went to colleges that had not been in it" in method
    )
    assert f"the {br.STABILITY_GROUPS} majors and degrees" in method
    assert br.NEW_TO_TOP10 == "more than 1 in 3"
    assert f"At least {rk.MIN_GRADUATES} graduates measured" in method


def test_a_state_page_links_its_rankings_and_counts_in_the_singular():
    from pipeline.build_college_pages import state_index

    def school(name, decided, fail):
        return (
            name.lower(),
            {"name": name, "city": "Austin", "n_pass": decided - fail, "n_fail": fail},
            "1",
        )

    rows = [("3", "Nursing", "/majors/nursing/bachelors/texas/", 37)]
    schools = [school("One", 1, 1), school("Two", 2, 0)]
    html = state_index("TX", schools, rows)
    assert "1 program with earnings data, 1 falls short" in html
    assert "2 programs with earnings data, 0 fall short" in html
    assert '<a href="#rankings">1 ranking by major</a>' in html
    assert '<a href="/majors/nursing/bachelors/texas/">Nursing</a> <span>37</span>' in html
    assert "ranking" not in _section(state_index("TX", schools), "<main", "</main>")


# --- the committed data -------------------------------------------------------------------------


def test_every_program_in_the_committed_data_is_on_its_page_once():
    """Recounted without pipeline.rankings: plain dictionaries over the rows."""
    con = duckdb.connect()
    groups = rk.load(con, VC, INST)
    rows = con.execute(
        "SELECT opeid6, unitid, state, earnings_median_4yr, earnings_median_1yr, "
        f"earnings_count_4yr FROM read_parquet('{VC}') WHERE cip_code = '5138' "
        "AND credential_level = '3' AND regexp_matches(unitid, '^[0-9]+$')"
    ).fetchall()
    by_aid: dict = {}
    for aid, _, st, e4, e1, n in rows:
        by_aid.setdefault(aid, []).append((st, e4, e1, n))
    for place in (None, "TX", "CA", "PR"):
        here = {a: v for a, v in by_aid.items() if place is None or any(c[0] == place for c in v)}
        ranked = sorted(
            (
                v[0][1]
                for v in here.values()
                if v[0][1] is not None
                and v[0][3] >= 30
                and (place is None or all(c[0] == place for c in v))
            ),
            reverse=True,
        )
        sel = rk.select(groups[KEY], place)
        assert [r["e4"] for r in sel["ranked"]] == ranked
        assert [r["rank"] for r in sel["ranked"]] == [ranked.index(e) + 1 for e in ranked]
        assert sum(map(len, sel.values())) == len(here)


def test_every_link_to_a_ranking_on_a_built_site_has_a_page():
    majors = ROOT / "site" / "majors"
    built = {
        f"/{p.parent.relative_to(ROOT / 'site').as_posix()}/"
        for p in majors.glob("*/*/*/index.html")
    }
    if not built:
        pytest.skip("site not built")
    link = re.compile(r'href="(/majors/[^/"#]+/[^/"#]+/[^/"#]+/)"')
    seen = set()
    for pattern in (
        "majors/*/index.html",
        "majors/*/*/index.html",
        "majors/*/*/*/index.html",
        "colleges/*/index.html",
    ):
        for page in (ROOT / "site").glob(pattern):
            seen |= set(link.findall(page.read_text(encoding="utf-8")))
    assert seen == built, "a link without a page, or a page nothing links to"
