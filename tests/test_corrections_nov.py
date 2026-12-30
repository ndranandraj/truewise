"""Corrections found during Phase 1 (November 2026, published December 2026).

What these guard:
  * the high-school comparison called the federal test where graduate programs are counted (major pages,
    Careers, Compare, the state lists, the fallback college view);
  * a major share card giving a figure with no credential;
  * the methodology's cosmetology figure without the rule's treatment of tipped jobs;
  * the counts the corrections log quotes, recomputed from the data they describe.
"""

from __future__ import annotations

import collections
import hashlib
import re
from pathlib import Path

import duckdb
import pytest

import pipeline.build_majors_pages as bm
from pipeline.build_updates import CORRECTIONS

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
GRAD = {
    "Master's Degree",
    "Doctoral Degree",
    "Graduate/Professional Certificate",
    "First Professional Degree",
    "Post-baccalaureate Certificate",
}


def _cred(credential, short, med):
    return {
        "credential": credential,
        "cred_short": short,
        "med": med,
        "programs": 10,
        "schools": 10,
        "p25": None,
        "p75": None,
        "pass_pct": 50,
        "cip": "5104",
        "cip2": "51",
        "cred": "5",
        "demand": None,
        "family": "Health Professions",
        "name": "Dentistry.",
    }


def test_the_major_page_says_the_line_is_the_federal_one_for_undergraduates_only(
    tmp_path, monkeypatch
):
    cards = []
    monkeypatch.setattr(bm, "SITE", tmp_path / "site")
    monkeypatch.setattr(bm, "render_card", lambda *a, **k: cards.append((a, k)))
    creds = [_cred("Master's Degree", "Master's", 216728.0)]
    page = bm.major_page("5104", "Dentistry.", "Health Professions", creds, "dentistry")
    assert "(the federal earnings-premium test)" not in page
    assert "the line the federal earnings-premium test uses for undergraduate programs" in page
    assert "Truewise&rsquo;s comparison, not the federal test" in page
    # The share card names the credential first, so an ellipsis cannot take it.
    (_, kwargs) = cards[0]
    assert kwargs["sub"].startswith("Master's Degree graduates")
    assert "salary" not in kwargs["sub"]


def test_careers_says_the_same():
    # Careers opens each major and degree on its own page, so the note is there now: a graduate
    # degree's page says the comparison is not the federal test, and Careers makes no such claim.
    from pipeline import build_major_degree_pages as mdp

    html = (SITE / "careers" / "index.html").read_text()
    assert "(the federal earnings-premium test)" not in html
    assert not CLAIM.search(re.sub(r"\s+", " ", html))
    m = {"decided": 10, "n_pass": 9, "n_fail": 1}
    graduate = mdp.against_line(m, "1107", "5")
    assert "compares graduate programs with bachelor&rsquo;s degree holders" in graduate
    assert "So this comparison is not that test." in graduate
    assert "for undergraduate programs" in mdp.against_line(m, "1107", "3")
    # The rule compares these with high-school graduates, so their page does not say it does not.
    certificate = mdp.against_line(m, "2203", "4")
    assert "compares post-baccalaureate certificates with high-school graduates" in certificate
    assert "not that test" not in certificate and "bachelor" not in certificate


def test_a_major_with_these_certificates_says_which_line_the_rule_uses(monkeypatch):
    monkeypatch.setattr(bm, "render_card", lambda *a, **k: None)
    masters = _cred("Master's Degree", "Master's", 60000.0)
    certificate = {
        **_cred("Post-baccalaureate Certificate", "Post-bacc cert", 50000.0),
        "cred": "4",
    }
    page = bm.major_page("2203", "Legal Support.", "Law", [masters, certificate], "x")
    assert "for undergraduate programs and post-baccalaureate certificates." in page
    assert "holds other graduate programs to" in page
    without = bm.major_page("2203", "Legal Support.", "Law", [masters], "x")
    assert "post-baccalaureate certificates" not in without


CLAIM = re.compile(r"\(\s*the\s+federal\s+\W*earnings-premium\W*\s+test\s*\)")


def _flat(path: Path) -> str:
    return re.sub(r"\s+", " ", path.read_text())


@pytest.mark.parametrize(
    "path",
    [
        "site/value-check/index.html",
        "pipeline/build_majors_pages.py",
    ],
)
def test_every_note_says_what_the_line_is_for_graduate_programs(path):
    text = re.sub(r'"\s*"', "", _flat(ROOT / path)).replace("&rsquo;", "'")
    assert not CLAIM.search(text)
    assert "for undergraduate programs" in text
    assert "bachelor's-holder line" in text
    assert "Truewise's comparison, not the federal test" in text


def test_compare_counts_undergraduate_programs_and_says_whose_calculation_it_is():
    text = _flat(SITE / "compare" / "index.html")
    assert not CLAIM.search(text)
    assert "Program counts are of undergraduate programs, as on each college's profile" in text
    assert "which the federal rule compares with bachelor's degree holders" in text
    assert (
        "it is Truewise's calculation on published earnings, not the Department of Education's"
        in text
    )


def test_the_state_lists_say_it_in_the_opening_line_and_the_note():
    text = re.sub(r'"\s*f?"', "", _flat(ROOT / "pipeline/build_lists.py")).replace("&rsquo;", "'")
    assert not CLAIM.search(text)
    assert "programs, undergraduate and graduate together, whose graduates earned more" in text
    assert "Truewise's comparison and not the federal earnings test" in text
    assert "compares graduate programs with bachelor's degree holders" in text


def test_no_page_calls_the_comparison_the_federal_test():
    # Committed pages always; the major pages and lists too once a build has written them. The
    # homepage's dataset description says "modeled on the federal earnings-premium test", which is so.
    pages = [q for q in SITE.rglob("index.html") if q.relative_to(SITE).parts[0] != "college"]
    assert len(pages) >= 10
    assert CLAIM.search("graduate (the federal\n   “earnings-premium” test).")
    bad = [str(q.relative_to(SITE)) for q in pages if CLAIM.search(q.read_text())]
    assert not bad, bad[:5]


def test_the_methodology_cosmetology_figure_carries_the_tipped_jobs_rule():
    html = (SITE / "methodology" / "index.html").read_text()
    item = re.search(r"<li><b>Cosmetology\.</b>(.*?)</li>", html, re.S).group(1)
    assert "96%" in item
    assert "tipped jobs" in re.sub(r"\s+", " ", item)


@pytest.mark.parametrize(
    "name", ["Dentistry", "Registered Nursing, Nursing Administration, Nursing Research"]
)
def test_no_major_card_caption_is_cut(tmp_path, name):
    # Drawn with this machine's font, so CI measures it with the one the deploy uses.
    for credential in [
        *sorted(GRAD),
        "Bachelor's Degree",
        "Associate's Degree",
        "Undergraduate Certificate or Diploma",
    ]:
        cut = bm.render_card(
            tmp_path / "c.png",
            "College major",
            name,
            big="$216,728",
            sub=bm.card_caption(credential),
        )
        assert cut is False, credential


def test_the_card_caption_puts_the_credential_first():
    for credential in ("Bachelor's Degree", "Undergraduate Certificate or Diploma"):
        assert bm.card_caption(credential).startswith(f"{credential} graduates, ")


# The 2 November 2026 release, with six colleges' types corrected on 27 December 2026.
NOVEMBER_VC = "7f4532f60490455e0a64cd5b2c151658bc0adde860240d54cc9230e1f14bc215"
VC = ROOT / "published" / "value_check.parquet"


@pytest.mark.skipif(
    not VC.exists() or hashlib.sha256(VC.read_bytes()).hexdigest() != NOVEMBER_VC,
    reason="the counts are the November 2026 release's",
)
def test_the_counts_in_the_corrections_reproduce_from_the_november_release(monkeypatch):
    from pipeline import build_careers, build_lists

    monkeypatch.setattr(build_careers, "PARQUET_DIR", ROOT / "published", raising=False)
    fields = build_careers.build_fields(duckdb.connect())
    by_cip = collections.defaultdict(list)
    for f in fields:
        by_cip[f["cip"]].append(f)
    grad_rows = sum(1 for f in fields if f["credential"] in GRAD)
    with_grad = sum(1 for c in by_cip.values() if any(f["credential"] in GRAD for f in c))
    heads = collections.Counter(bm._headline(c)["credential"] for c in by_cip.values())
    assert sum(heads.values()) == len(by_cip)

    con = duckdb.connect()
    con.execute(
        f"""CREATE VIEW school AS SELECT unitid, any_value(state) AS st, any_value(inst_name) AS nm,
            count(*) FILTER (WHERE value_flag != 'insufficient_data') AS n,
            count(*) FILTER (WHERE value_flag = 'passes_earnings_premium') AS ok,
            count(*) FILTER (WHERE value_flag != 'insufficient_data'
                             AND credential_level IN ('4', '5', '6', '7', '8')) AS grad,
            median(earnings) AS med FROM '{VC}' GROUP BY unitid"""
    )
    compare = con.execute(
        "SELECT count(*) FILTER (WHERE grad > 0), count(*) FROM school WHERE n > 0"
    ).fetchone()
    listed = con.execute(
        f"""WITH e AS (SELECT * FROM school WHERE n >= {build_lists.MIN_SCHOOL_PROGRAMS} AND st IS NOT NULL
                       QUALIFY count(*) OVER (PARTITION BY st) >= 5)
            SELECT st, grad FROM e QUALIFY row_number() OVER (PARTITION BY st ORDER BY
                round(100.0 * ok / n) DESC, round(med) DESC, lower(nm), unitid) <= {build_lists.TOP_N}"""
    ).fetchall()
    listed = [(st, grad) for st, grad in listed if build_lists.known_state(st)]

    by_title = {c["title"].split(":")[0]: c["body"] for c in CORRECTIONS}
    graduate = by_title[
        "Graduate programs compared with high-school graduates were described as the federal test"
    ]
    cards = by_title["Major share cards"]
    for figure in (
        f"{with_grad} of the {len(by_cip)} major pages",
        f"{grad_rows} of the {len(fields)} major and degree combinations",
        f"{compare[0]:,} of {compare[1]:,} colleges",
        f"the {len({st for st, _ in listed})} state college lists",
        f"{sum(grad > 0 for _, grad in listed)} of the {len(listed)} rows then on the state lists",
    ):
        assert figure in graduate, figure
    bachelors, masters = heads["Bachelor's Degree"], heads["Master's Degree"]
    associates = heads["Associate's Degree"]
    for figure in (
        f"{bachelors} of the {len(by_cip)} cards show a bachelor's",
        f"the other {len(by_cip) - bachelors} show",
        f"master's ({masters})",
        f"undergraduate certificate ({heads['Undergraduate Certificate or Diploma']})",
        f"associate's ({associates})",
        f"first professional degree ({heads['First Professional Degree']})",
    ):
        assert figure in cards, figure


@pytest.mark.skipif(
    not VC.exists() or hashlib.sha256(VC.read_bytes()).hexdigest() != NOVEMBER_VC,
    reason="the counts are the November 2026 release's",
)
def test_the_compare_correction_reproduces_from_the_data():
    import duckdb

    ug = "credential_level IN ('1', '2', '3')"
    ok, yes = "value_flag = 'passes_earnings_premium'", "value_flag != 'insufficient_data'"
    rows = duckdb.sql(
        f"""SELECT count(*) FILTER (WHERE {ok}), count(*) FILTER (WHERE {yes}),
                   count(*) FILTER (WHERE {ok} AND {ug}), count(*) FILTER (WHERE {yes} AND {ug}),
                   any_value(inst_name) FROM '{VC}' WHERE unitid != 'NA' GROUP BY unitid"""
    ).fetchall()

    def shown(a, n):  # the page's Math.round(100 * a / n), or no share at all
        return int(100 * a / n + 0.5) if n else None

    changed = [r for r in rows if shown(r[0], r[1]) != shown(r[2], r[3])]
    lost = [r for r in changed if r[1] and not r[3]]
    baylor = next(r for r in rows if r[4] == "Baylor University")
    body = next(c for c in CORRECTIONS if c["title"].startswith("Compare counts undergrad"))["body"]
    assert f"changes for {len(changed)} of {len(rows):,} colleges" in body
    assert f"For {len(lost)} of the {len(changed)}" in body
    assert f"{shown(*baylor[:2])}% of {baylor[1]} programs" in body
    assert f"{shown(*baylor[2:4])}% of {baylor[3]} undergraduate programs" in body


@pytest.mark.skipif(
    not VC.exists() or hashlib.sha256(VC.read_bytes()).hexdigest() != NOVEMBER_VC,
    reason="the counts describe the November 2026 file",
)
def test_the_certificate_correction_counts_the_pages_it_names(monkeypatch):
    from pipeline import build_careers as bc

    body = next(c for c in CORRECTIONS if c["title"].startswith("Post-baccalaureate certificates"))[
        "body"
    ]
    con = duckdb.connect()
    colleges = con.execute(
        f"""SELECT count(DISTINCT unitid) FROM '{VC}' WHERE credential_level = '4'
              AND value_flag != 'insufficient_data' AND regexp_matches(unitid, '^[0-9]+$')"""
    ).fetchall()[0][0]
    # A major shows a degree, and gives it a page, only with enough programs to describe.
    monkeypatch.setattr(bc, "PARQUET_DIR", VC.parent)
    majors = sum(f["cred"] == "4" for f in bc.build_fields(con))
    assert f"{colleges} college pages" in body
    assert (
        f"{majors} major pages" in body and f"the {majors} pages about these certificates" in body
    )


def test_the_explanatory_pages_make_the_same_exception():
    from pipeline import build_earnings_test as et

    text = _flat(SITE / "methodology" / "index.html")
    assert "Post-baccalaureate certificates are not in it either" in text
    text = _flat(SITE / "value-check" / "index.html")
    assert "for undergraduate programs and post-baccalaureate certificates and holds other" in text
    rows = re.findall(r"<tr><td>(.*?)</td>", _flat(Path(et.__file__)))
    first = next(r for r in rows if r.startswith("Undergraduate certificate"))
    assert "post-baccalaureate certificate" in first
