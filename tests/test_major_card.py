"""/card/, "Your college, by major" (pipeline/build_major_card.py).

What these guard: a figure on a card that ED did not publish, a college left without a card and without
the reason, a shared figure credited to one campus, a clipped major name, two cards nobody can tell
apart, and a card whose qualifiers stay behind on the page when the image travels.
tests/major_card_draw.js draws every card in real browsers; these need no browser.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

import duckdb
import pytest

import pipeline.build_major_card as mc
from pipeline import build_site

ROOT = Path(__file__).resolve().parent.parent
PUBLISHED = ROOT / "published"
SCRIPT = (ROOT / "site" / "assets" / "major-card.js").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def data():
    mp = pytest.MonkeyPatch()
    mp.setattr(build_site, "PARQUET_DIR", PUBLISHED)
    con = duckdb.connect()
    con.execute("SET enable_progress_bar=false")
    yield mc.card_data(con)
    mp.undo()


@pytest.fixture(scope="module")
def published():
    """{federal aid number: {(field, earnings, graduates)}} and {campus: aid number}, from the published
    file with none of the builder's code."""
    con = duckdb.connect()
    con.execute("SET enable_progress_bar=false")
    figures, aid = defaultdict(set), {}
    for unit, ope, cip, earn, n in con.execute(
        """SELECT unitid, opeid6, cip_code, earnings_median_4yr, earnings_count_4yr
        FROM read_parquet(?) WHERE credential_level = '3' AND earnings_median_4yr IS NOT NULL
        AND earnings_count_4yr >= 30 AND regexp_matches(unitid, '^[0-9]+$')""",
        [str(PUBLISHED / "value_check.parquet")],
    ).fetchall():
        figures[ope].add((cip, int(earn), int(n)))
        aid[unit] = ope
    return figures, aid


@pytest.fixture(scope="module")
def unit_of():
    return {s: u for u, s in json.loads((PUBLISHED / "slug_registry.json").read_text()).items()}


def test_every_card_carries_exactly_the_published_figures(data, published, unit_of):
    figures, aid = published
    for slug, (_, _, _, rows) in data["colleges"].items():
        got = [(data["majors"][i][0], e, n) for i, e, n in rows]
        assert len(got) == len(set(got)), slug
        assert set(got) == figures[aid[unit_of[slug]]], slug


def test_every_college_has_a_card_or_its_count(data, published, unit_of):
    figures, aid = published
    carded = {aid[unit_of[s]] for s in data["colleges"]}
    counted = {aid[unit_of[s]]: n for s, n in data["few"].items()}
    assert carded == {o for o, v in figures.items() if len(v) >= mc.MIN_MAJORS}
    assert counted == {o: len(v) for o, v in figures.items() if len(v) < mc.MIN_MAJORS}
    assert len(data["colleges"]) > 800


def test_a_branch_campus_opens_the_card_that_covers_it(data, published, unit_of):
    _, aid = published
    campuses = defaultdict(set)
    for unit, ope in aid.items():
        campuses[ope].add(unit)
    for branch, main in data["same"].items():
        assert main in data["colleges"] or main in data["few"]
        assert aid[unit_of[branch]] == aid[unit_of[main]] and branch != main
    for slug, (name, _, n, _) in data["colleges"].items():
        assert n == len(campuses[aid[unit_of[slug]]]), slug
        assert "Main Campus" not in name, slug
    assert data["same"]["arizona-state-university-digital-immersion"].startswith("arizona-state")


def test_majors_run_from_highest_to_lowest(data):
    for slug, (_, _, _, rows) in data["colleges"].items():
        keys = [(-e, data["majors"][i][1]) for i, e, _ in rows]
        assert keys == sorted(keys), slug


def test_a_major_keeps_its_whole_name_and_is_named_once_per_card(data):
    names = dict(data["majors"])
    assert (
        "Linguistic" not in names.values()
    )  # short_label's cut of "Linguistic, Comparative, and..."
    assert names["4399"] == mc.TOO_LONG["4399"] and names["4303"] != names["4399"]
    for slug, (_, _, _, rows) in data["colleges"].items():
        shown = [data["majors"][i][1] for i, _, _ in rows]
        assert len(shown) == len(set(shown)), slug


def test_no_two_cards_look_the_same_and_no_placeholder_is_printed(data):
    heads = [(c[0], c[1]) for c in data["colleges"].values()]
    assert len(heads) == len(set(heads))
    assert len({h for h in heads if h[0] == "Columbia College"}) > 1  # told apart by place
    for name, place in heads:
        assert name and "ZZ" not in place and "None" not in place, name


def test_two_builds_of_the_same_data_give_the_same_file():
    """DuckDB returns unordered rows in any order, and a set of strings follows Python's hash seed: the
    first version numbered the majors differently in every build (1 January 2027)."""
    code = (
        "import duckdb, hashlib, json, pathlib, sys\n"
        "from pipeline import build_site\n"
        "import pipeline.build_major_card as mc\n"
        "build_site.PARQUET_DIR = pathlib.Path(sys.argv[1])\n"
        "con = duckdb.connect()\n"
        "con.execute('SET enable_progress_bar=false')\n"
        "print('sum', hashlib.sha256(json.dumps(mc.card_data(con)).encode()).hexdigest())\n"
    )
    runs = [
        subprocess.Popen(
            [sys.executable, "-c", code, str(PUBLISHED)],
            cwd=ROOT,
            env={**os.environ, "PYTHONHASHSEED": seed},
            stdout=subprocess.PIPE,
            text=True,
        )
        for seed in ("1", "2", "3")
    ]
    sums = [next(x for x in r.communicate()[0].splitlines() if x.startswith("sum")) for r in runs]
    assert len(set(sums)) == 1, sums


def test_an_unchecked_release_stops_the_build(monkeypatch):
    monkeypatch.setattr(mc, "SCORECARD_RELEASE", "2030-01-01")
    with pytest.raises(SystemExit, match="2030-01-01"):
        mc.card_data(duckdb.connect())


def test_the_years_and_dollars_come_from_the_release(data):
    years, dollars = mc.COHORTS[mc.SCORECARD_RELEASE]
    assert (data["years"], data["dollars"]) == (years, dollars)
    assert mc.release_label("2026-11-02") == "Nov 2026" == data["release"]
    assert "${data.years}, ${data.dollars} dollars" in SCRIPT and "${data.release}" in SCRIPT
    assert not re.search(r"20(1|2)\d-\d\d|Nov 20", SCRIPT), "a year is typed into the script"


def test_the_image_carries_its_own_qualifiers():
    """The image is shared without the page, so what it measures, and of whom, is drawn on it."""
    note = re.search(r"const note = \[(.*?)\];", SCRIPT, re.S).group(1)
    for words in (
        "Median earnings four years after a bachelor's degree",
        "graduates who had federal aid",
        f"{mc.MIN_GRADUATES}+ graduates measured",
        "Covers ${campuses} campuses",
    ):
        assert words in note, words
    assert "graduates`, R," in SCRIPT, "each major's number of graduates is no longer drawn"


def test_the_page(data):
    page = mc.render_page(data)
    assert chr(0x2014) not in page + SCRIPT
    for words in (
        "graduates who had federal",
        "It records\n        what graduates earned, not why",
        "the others had fewer, or ED published no figure",
        "needs JavaScript",
        'role="img"',
        'role="status"',
        'href="/methodology/"',
    ):
        assert words in page, words
    ids = set(re.findall(r'id="(mc-[a-z-]+)"', page))
    assert set(re.findall(r'\$\("(mc-[a-z-]+)"\)', SCRIPT)) <= ids
    assert set(re.findall(r'"(mc-[a-z-]+)"', SCRIPT)) <= ids
    css = (ROOT / "site" / "major-card.css").read_text()
    assert not re.search(r"#[0-9a-fA-F]{3,8}\b(?![^{]*\{)", css), "a raw colour in major-card.css"
    assert not re.search(r"[\"'`]#[0-9a-fA-F]{3,8}[\"'`]", SCRIPT), "a raw colour in the script"


def test_the_builder_writes_one_page_and_one_data_file(tmp_path, monkeypatch):
    monkeypatch.setattr(mc, "SITE", tmp_path)
    monkeypatch.setattr(build_site, "PARQUET_DIR", PUBLISHED)
    mc.main()
    made = {p.relative_to(tmp_path).as_posix() for p in tmp_path.rglob("*") if p.is_file()}
    assert made == {"card/index.html", "card/cards.json", "og/card.png"}


def test_every_build_makes_the_page_before_the_sitemap():
    for f in ("preview-build.sh", "Makefile", ".github/workflows/deploy.yml"):
        text = (ROOT / f).read_text()
        at = text.index("pipeline.build_major_card")
        assert (
            text.index("pipeline.build_components") < at < text.index("pipeline.build_sitemap")
        ), f
    from pipeline import build_sitemap
    from pipeline.build_college_pages import FOOTER

    assert "/card/" in build_sitemap.STATIC
    assert '<a href="/card/">Your college, by major</a>' in FOOTER


def test_both_jobs_draw_every_card_in_a_browser():
    for f in ("ci.yml", "deploy.yml"):
        assert "node tests/major_card_draw.js" in (ROOT / ".github" / "workflows" / f).read_text()
