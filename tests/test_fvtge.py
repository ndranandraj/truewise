"""The FVT/GE reporting-status finding: what it may claim, and that the page works.

Built from the committed sources in published/, into a temporary directory, so it runs in CI.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from pipeline import build_fvtge as bf


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    out = tmp_path_factory.mktemp("fvtge")
    site = out / "site"
    orig_out, orig_site = bf.OUT_DIR, bf.SITE
    bf.OUT_DIR, bf.SITE = site / "findings" / bf.SLUG, site
    try:
        con = bf._con()
        s = bf.compute(con)
        inst = bf.institutions(con)
        bf.write_outputs(s, bf.history(con), inst, bf.institutions(bf._con(bf.AUG.default_out)))
    finally:
        bf.OUT_DIR, bf.SITE = orig_out, orig_site
    return s, inst, site / "findings" / bf.SLUG


def test_counts_restate_eds_list_exactly(built):
    s, inst, _ = built
    # ED's own Frequencies sheet: 1,056 with a 2024 or 2025 file missing, 307 with all seven, 680 for
    # the 2026 cycle and 421 with all three of it, 1,223 for any cycle, of 4,702.
    assert s["compiled"] == "2026-12-07"
    assert s["total"] == 4702 and len(inst) == 4702
    assert (s["missing"], s["all7"], s["any_cycle"]) == (1056, 307, 1223)
    assert (s["c26"]["missing"], s["c26"]["all3"]) == (680, 421)
    # 307 have all seven Not Submitted; 380 have nothing Submitted at all. The page once called the
    # smaller group "submitted none", which undercounted.
    assert s["none_filed"] == 380


def test_the_page_names_both_counts_correctly(built):
    s, _, out = built
    text = re.sub(r"\s+", " ", (out / "index.html").read_text())
    assert f"{s['none_filed']:,}</b> had no component recorded as submitted" in text
    assert f"{s['all7']:,}</b> of those had all seven recorded as not submitted" in text
    assert "had submitted none" not in text and "None submitted" not in text


def test_the_2026_cycle_is_a_separate_count(built):
    """Different colleges, three components not seven: never added to the main count, nor compared."""
    s, _, out = built
    c = s["c26"]
    assert c["n"] + c["nothing_due"] == s["total"] and c["n"] < s["total"]
    html = (out / "index.html").read_text()
    text = re.sub(r"\s+", " ", html)
    own = text[text.index('<section id="cycle2026"') : text.index('<section id="lookup"')]
    assert f">{c['missing']:,}</span>" in own and f"of {c['n']:,} colleges" in own
    assert "not added together and their shares are not comparable" in own
    assert f"{s['missing'] + c['missing']:,}" not in text, "the two counts are added together"
    # The key finding says which cycles it covers, and leaves the 2026 figure to its own section.
    box = text[text.index('<div class="kf" role') : text.index('<aside class="ext"')]
    assert "Key finding: 2024 and 2025 cycles" in box and f"{c['missing']:,}" not in box


def test_what_changed_since_august_adds_up_and_is_not_all_called_submissions(built):
    s, _, out = built
    h = bf.history(bf._con())
    assert h["aug_missing"] == 1932 and h["now_missing"] == s["missing"]
    assert h["submitted"] + h["not_required"] + h["some_of_each"] + h["still"] == 1932
    text = re.sub(r"\s+", " ", (out / "index.html").read_text())
    own = text[text.index('<section id="changed"') : text.index('<section id="sector"')]
    for k in ("submitted", "not_required", "some_of_each", "still"):
        assert f"<b>{h[k]:,}</b>" in own, k
    assert "no longer requires" in own and "not because a submission is recorded" in own
    assert "not strictly comparable" in own and "carries no submission dates" in own
    # Every version ED has published is in the table, and the sentence above it says how many.
    from pipeline.build_fvtge_source import EARLIER_LISTS

    assert len(bf.EARLIER_VERSIONS) == len(EARLIER_LISTS)
    assert own.count("<tr><td>") == len(EARLIER_LISTS) + 1 and "in each of the 6 versions" in own
    # ED widened "No Longer Required" beyond closures, so the page must not call them all closed.
    assert (
        "some closed or merged, and some fell out of scope" in own and "inactive OPEID" not in text
    )


def test_a_college_leaving_the_list_stops_the_build(tmp_path):
    """The page's four groups do not cover a college ED drops, so it must not be left out quietly."""
    con = bf._con()
    con.execute("CREATE TABLE cut AS SELECT * FROM ed WHERE opeid6 != '001002'")
    con.execute("DROP VIEW ed")
    con.execute("CREATE VIEW ed AS SELECT * FROM cut")
    with pytest.raises(SystemExit, match="left ED's list"):
        bf.history(con)


@pytest.mark.skipif(not bf.DEC.path.exists(), reason="ED's spreadsheets are not in data/raw here")
def test_eds_words_and_earlier_counts_come_from_its_spreadsheets():
    import openpyxl

    from pipeline.config import RAW_DIR

    book = openpyxl.load_workbook(bf.DEC.path, read_only=True)
    said = {
        r[0]: re.sub(r"\s+", " ", str(r[1]))
        for r in book["Variable Definitions"].iter_rows(values_only=True)
        if r and len(r) > 1 and r[1]
    }
    for status, words in bf.ED_DEF.items():
        assert said[status].startswith(words), status
    files = {
        "2026-08-06": RAW_DIR / "FVTGEDataReportingFinal.xlsx",
        "2026-08-25": RAW_DIR / "fvtge-updates" / "FVTGEDataReportingFinalUpdatedAug2826.xlsx",
        "2026-09-21": RAW_DIR / "fvtge-updates" / "FVTGEDataReportingSept252026.xlsx",
        "2026-10-05": RAW_DIR / "fvtge-updates" / "FVTGEDataReportingOct082026.xlsx",
        "2026-11-09": RAW_DIR
        / "fvtge-updates"
        / "FVTTransparencySpreadsheetNovember16thFinal.xlsx",
    }
    for compiled, _, listed, missing in bf.EARLIER_VERSIONS:
        sheet = openpyxl.load_workbook(files[compiled], read_only=True)["Data"]
        rows = list(sheet.iter_rows(values_only=True))
        data = [dict(zip(rows[0], r, strict=False)) for r in rows[1:] if r and r[0]]
        n = sum(any(d[c] == bf.NS for c in bf.PRIOR) for d in data)
        assert (len(data), n) == (listed, missing), compiled


def test_the_page_carries_eds_caveats_and_the_date(built):
    _, _, out = built
    html = (out / "index.html").read_text()
    text = re.sub(r"\s+", " ", html)
    for words in bf.ED_DEF.values():
        assert bf.esc(words) in text
    assert "7 December 2026" in text, "every claim is as of ED's compile date"
    assert "15 January 2027" in text and "1 October 2026" in text
    assert "This is an association, not an explanation." in text
    for word in ("delinquent", "non-compliant", "noncompliant", "hiding", "concealing"):
        assert word not in text.lower(), f"the page must not characterise colleges as {word}"
    assert "—" not in html


def test_the_association_is_standardised_and_every_cell_reported(built):
    s, _, _ = built
    a = s["assoc"]
    raw_missing = a["fail_missing"] / a["n_missing"]
    raw_complete = a["fail_complete"] / a["n_complete"]
    # The adjusted expectation must sit between the two raw rates, or the adjustment is wrong.
    assert raw_complete < a["expected_missing"] < raw_missing
    assert a["unstandardised"] == 0, "every missing-filer program must fall in a comparable cell"
    assert len(s["cells"]) == 9
    # The figures above the table count what the table counts: they once included graduate programs.
    assert sum(c["n_missing"] for c in s["cells"]) == a["n_missing"]
    assert sum(c["n_complete"] for c in s["cells"]) == a["n_complete"]
    assert sum(c["fail_missing"] for c in s["cells"]) == a["fail_missing"]


def test_the_homepage_line_matches_eds_list(built):
    s, _, _ = built
    home = (bf.ROOT / "site" / "index.html").read_text()
    line = re.search(r'<p class="hero-latest">(.*?)</p>', home, re.S)
    assert line, "the homepage should point to the FVT/GE finding"
    text = line.group(1)
    assert f"{s['missing']:,} of {s['total']:,}" in text
    assert "7 December 2026" in text and 'href="/findings/fvtge-reporting/"' in text
    assert "2024 or 2025" in text, "the cycles the count covers belong beside it"


def test_downloads_cover_every_college_on_the_list(built):
    s, _, out = built
    rows = json.loads((out / "institutions.json").read_text())
    assert len(rows) == s["total"]
    csv_lines = (out / f"fvtge-reporting-{s['compiled']}.csv").read_text().strip().splitlines()
    assert len(csv_lines) == s["total"] + 1
    assert csv_lines[0].endswith("status_as_of")
    # A row's 2026 count is -1 when nothing was due, never 0, which would read as all submitted.
    due = [r for r in rows if r[6] >= 0]
    assert len(due) == s["c26"]["n"] and sum(r[6] > 0 for r in due) == s["c26"]["missing"]
    # The August download keeps its address, its columns and ED's August statuses.
    aug = (out / "fvtge-reporting-2026-08-06.csv").read_text().strip().splitlines()
    assert len(aug) == 4636 and aug[0].startswith(
        "opeid6,institution,state,sector,components_not_submitted,total2223,"
    )
    assert "program2526" not in aug[0]


def _jsdom(out, tmp_path, steps, fail_first=False):
    """Run the lookup script in jsdom with institutions.json served by a stubbed fetch."""
    root = bf.ROOT
    if shutil.which("node") is None or not (root / "node_modules" / "jsdom").exists():
        pytest.skip("node or jsdom not installed")
    script = tmp_path / "lookup.js"
    script.write_text(
        """
const fs = require("fs");
const { JSDOM } = require(process.argv[2] + "/node_modules/jsdom");
const html = fs.readFileSync(process.argv[3], "utf8");
const data = JSON.parse(fs.readFileSync(process.argv[4], "utf8"));
let calls = 0; const failFirst = process.argv[5] === "1";
const dom = new JSDOM(html.replace(/<script[^>]*src=[^>]*><\\/script>/g, ""),
  { runScripts: "dangerously", url: "https://truewise.dev/findings/fvtge-reporting/",
    beforeParse(w) { w.fetch = async () => { calls++;
      if (failFirst && calls === 1) return { ok: false, status: 503, json: async () => null };
      return { ok: true, json: async () => data }; }; } });
const w = dom.window, d = w.document, q = d.getElementById("lk-q");
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const snap = () => ({ status: d.getElementById("lk-status").textContent,
  rows: d.querySelectorAll("#lk-rows li").length,
  first: d.querySelector("#lk-rows li") ? d.querySelector("#lk-rows li").textContent : "",
  link: d.querySelector("#lk-rows li a") ? d.querySelector("#lk-rows li a").getAttribute("href") : null,
  focus: d.activeElement ? d.activeElement.id : null, calls });
const type = (v) => { q.value = v; q.dispatchEvent(new w.Event("input")); };
(async () => {
  const out = { before: snap() };
  q.focus(); q.dispatchEvent(new w.Event("focus")); await wait(50);
  out.afterFocus = snap();
  if (failFirst) { d.getElementById("lk-retry").focus(); d.getElementById("lk-retry").click(); await wait(50);
    out.afterRetry = snap(); }
  type("palomar"); await wait(20); out.palomar = snap();
  type("zzqx"); await wait(20); out.none = snap();
  console.log(JSON.stringify(out));
})();
"""
    )
    res = subprocess.run(
        [
            "node",
            str(script),
            str(root),
            str(out / "index.html"),
            str(out / "institutions.json"),
            "1" if fail_first else "0",
        ],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert res.returncode == 0, res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_the_lookup_finds_a_college_and_says_what_truewise_assesses(built, tmp_path):
    _, _, out = built
    got = _jsdom(out, tmp_path, None)
    assert got["before"]["calls"] == 0, "the list loads on first use, not with the page"
    assert got["palomar"]["rows"] >= 1 and "Palomar" in got["palomar"]["first"], got
    assert "of 7" in got["palomar"]["first"], got
    assert "2024 and 2025 not submitted" in got["palomar"]["first"], got
    assert "of 3" in got["palomar"]["first"] and "2026 not submitted" in got["palomar"]["first"], (
        got
    )
    assert "Truewise earnings verdicts, all levels:" in got["palomar"]["first"], got
    assert got["palomar"]["link"] and got["palomar"]["link"].startswith("/college/"), got


def test_no_result_is_announced_in_the_status_region(built, tmp_path):
    _, _, out = built
    got = _jsdom(out, tmp_path, None)
    assert got["none"]["rows"] == 0
    assert "No college on ED" in got["none"]["status"] and "zzqx" in got["none"]["status"], got


def test_a_failed_load_offers_retry_and_returns_focus_to_the_search(built, tmp_path):
    _, _, out = built
    got = _jsdom(out, tmp_path, None, fail_first=True)
    assert "did not load" in got["afterFocus"]["status"], got
    assert got["afterRetry"]["focus"] == "lk-q", got
    assert got["palomar"]["rows"] >= 1, got


def test_the_key_finding_keeps_its_qualifier_beside_the_figure(built):
    """R1: the qualifier that changes the figure's meaning is inside the key-finding box."""
    s, _, out = built
    html = (out / "index.html").read_text()
    text = re.sub(r"\s+", " ", html)
    box = text[text.index('<div class="kf" role') : text.index('<aside class="ext"')]
    assert f'<span class="kf__num">{s["missing"]:,}</span>' in box
    assert f"of {s['total']:,} colleges" in box and "7 December 2026" in box
    assert "does not mean &ldquo;complete&rdquo;" in box
    assert "Files rejected with errors count as not submitted." in box
    assert "Filings after 7 December are not reflected." in box
    # The deadline follows the box, before the section links, so no count reads as final.
    after = text[text.index('<aside class="ext"') : text.index('<nav class="sectnav"')]
    assert "15 January 2027" in after and "not a final outcome" in after
    # Read as "received files count as not submitted" in review; this wording must not come back.
    assert "counts any file received" not in text


def test_the_updates_entry_matches_the_finding(built):
    from pipeline.build_updates import CORRECTIONS

    s, _, _ = built
    h, a, c = bf.history(bf._con()), s["assoc"], s["c26"]
    body = next(x["body"] for x in CORRECTIONS if x["title"].startswith("FVT/GE finding refreshed"))
    pct = lambda n, d: f"{100 * n / d:.1f}%"  # noqa: E731
    for figure in (
        f"{s['missing']:,} of {s['total']:,}",
        "1,932 of 4,635",
        f"{h['submitted']:,} are now recorded",
        f"outstanding from {h['not_required']:,}, and {h['some_of_each']:,} are some of each",
        f"{h['new_listed'] + h['new_existing']:,} colleges are newly",
        f"{c['missing']:,} of the {c['n']:,} colleges",
        pct(a["fail_complete"], a["n_complete"]),
        pct(a["fail_missing"], a["n_missing"]),
        f"{100 * a['expected_missing']:.1f}% would be expected",
    ):
        assert figure in body, figure


def test_locations_are_named_and_foreign_is_not_a_sector(built):
    s, _, out = built
    html = (out / "index.html").read_text()
    sector = html[html.index('id="sector"') : html.index('id="files"')]
    assert "Foreign" not in sector[: sector.index("</ul>")], (
        "the chart shows the three sectors only"
    )
    assert "ED lists foreign institutions separately" in sector
    places = html[html.index('id="places"') : html.index('id="earnings"')]
    assert "eight states and territories" in places
    assert f"All {len(s['states'])} locations in ED&rsquo;s list" in places
    for code in ("PR", "MH", "FM", "PW", "FC"):
        assert f"<td>{code}</td>" not in places, f"{code} must be shown by name"
    assert "Marshall Islands" in places and "Puerto Rico" in places


def test_only_finding_pages_load_the_article_sheet(built):
    _, _, out = built
    assert 'href="/article.css"' in (out / "index.html").read_text()
    for page in ("index.html", "methodology/index.html", "value-check/index.html"):
        assert "article.css" not in (bf.ROOT / "site" / page).read_text(), page
    from pipeline import version_assets

    assert "article.css" in version_assets.SHEETS
    assert "/article.css\n  Cache-Control" in (bf.ROOT / "site" / "_headers").read_text()


def test_the_browser_check_drives_the_lookup_that_exists(built):
    """The deploy's layout check once waited 30s for #fv-q after the lookup was renamed #lk-q, and
    blocked the release. Every id the check uses on this page must be on the page."""
    _, _, out = built
    html = (out / "index.html").read_text()
    probe = (bf.ROOT / "tests" / "layout_probe.js").read_text()
    block = probe[probe.index('label: "finding-fvtge"') : probe.index('label: "list"')]
    ids = set(re.findall(r"#([a-z][\w-]*)", block)) | set(
        re.findall(r'getElementById\("([\w-]+)"\)', block)
    )
    assert ids, "the check should name the elements it drives"
    for i in ids:
        assert f'id="{i}"' in html, f"layout_probe.js uses #{i}, which the page does not have"


def test_the_dateline_carries_both_editorial_dates_in_full(built):
    _, _, out = built
    html = (out / "index.html").read_text()
    assert "<span>Published 23 Sep 2026</span><span>updated 24 Dec 2026</span>" in html


def test_a_passed_deadline_is_not_described_as_upcoming(built):
    """The page said "the 2026 cycle is due 1 October 2026" until after that date passed."""
    _, _, out = built
    text = re.sub(r"\s+", " ", (out / "index.html").read_text())
    assert "is due 1 October 2026" not in text and "was due 1 October 2026" in text


def test_the_section_links_carry_their_script(built):
    """The phone row's script comes straight after the bar, so it runs before the first paint, and
    without it the links wrap (tests/test_sectnav.py, tests/sectnav_focus.js)."""
    from pipeline.build_college_pages import sectnav_script

    _, _, out = built
    html = (out / "index.html").read_text()
    assert html.count('<nav class="sectnav"') == 1
    bar = html[html.index('<nav class="sectnav"') :]
    end = bar.index("</nav>") + len("</nav>")
    assert bar[end:].startswith(sectnav_script())
    assert html.count(sectnav_script()) == 1
