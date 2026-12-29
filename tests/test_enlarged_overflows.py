"""Page overflows outside the tables at enlarged text (October 2026).

With doubled text, the FVT/GE association boxes widened a 320px page by 76px, the Careers detail
figures by 25px, article headings and source notes by long words, and file paths and a DOI link on
methodology and findings by up to 217px. Adding 320px to the pass found two more: the Methodology
heading (one long word) and the K-12 ranking rows. The Value Check fallback's Sort select ran 77px
off a 390px screen at normal size. The layout check's enlarged-text pass now fails any page wider than the screen
(pageEnlargedProbe); these pin the rules that keep each case fixed.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE = ROOT / "site"


def _css(rel: str) -> str:
    return re.sub(r"/\*.*?\*/", "", (SITE / rel).read_text(), flags=re.S)


def test_fvtge_boxes_let_the_label_move_below_the_figure():
    css = _css("article.css")
    m = re.search(r"@media \(max-width: 520px\) \{\n  \.stats \{.*?\n\}", css, re.S)
    assert m, "the phone block for the association boxes is missing"
    phone = m.group(0)
    assert ".stats { grid-template-columns: minmax(0, 1fr); }" in phone
    assert (
        "display: flex; flex-wrap: wrap" in phone
        and ".stat__lab { margin: 0; flex: 1 1 0; }" in phone
    )
    assert ".art h1, .chart-src { overflow-wrap: break-word; }" in css


def test_careers_phone_cards_respond_to_text_size():
    page = _css("careers/index.html")
    assert "@container cr-card (max-width: 12em)" in page
    assert ".cr-table tbody tr { container: cr-card / inline-size; }" in page


def test_major_degree_figure_is_sized_from_its_box_and_never_split():
    """The view a major opened in on Careers is gone (November 2026); its headline figure is now the
    major and degree page's. At 200% text "$84,253" was 31px wider than a 320px screen."""
    css = _css("article.css")
    # A container query styles what is inside the container: the box is the container, the figure
    # is inside it.
    assert ".md .kf { container: md-kf / inline-size; }" in css
    assert ".md .kf__num { font-size: clamp(40px, 10cqi, 64px); }" in css
    small = css.split("@container md-kf (max-width: 14em)", 1)[1].split("\n", 1)[0]
    assert ".md .kf__num { font-size: 24px; }" in small
    # An amount is never split between digits ("$148,4" / "63"): no break-anywhere on the figure.
    assert not re.search(r"\.kf__num[^{]*\{[^}]*overflow-wrap", css)


def test_k12_ranking_rows_stack_at_enlarged_text():
    page = _css("k12/rankings/index.html")
    assert ".bars { container: k12-bars / inline-size; }" in page
    block = page.split("@container k12-bars (max-width: 12em)", 1)[1].split("\n    }\n", 1)[0]
    assert (
        "grid-template-columns: minmax(0, 1fr) auto" in block
        and ".bars .st { grid-column: 1 / -1; }" in block
    )


def test_footer_link_groups_stack_at_enlarged_text():
    """The footer's "Research" heading ran 6px past a 320px screen at enlarged text in the deploy
    job's Firefox (Linux fonts), on every page, and blocked the deploy of PR #11."""
    css = _css("styles.css")
    assert ".site-footer { container: site-foot / inline-size; }" in css
    block = css.split("@container site-foot (max-width: 16em)", 1)[1].split("\n}\n", 1)[0]
    assert ".site-footer .foot { grid-template-columns: minmax(0, 1fr); }" in block


def test_value_check_fallback_search_and_sort_may_wrap():
    page = _css("value-check/index.html")
    assert ".vc-tools { display: flex; gap: 8px; flex-wrap: wrap; }" in page
    assert ".vc-tools select { max-width: 100%; min-width: 0; }" in page


def test_long_words_paths_and_links_may_break_in_prose():
    css = _css("styles.css")
    assert ":where(.art, .doc, .pg) code { overflow-wrap: anywhere; }" in css
    assert ":where(.art, .doc, .pg) a { overflow-wrap: break-word; }" in css
    # The Methodology heading, one long word, overflowed a 320px phone at enlarged text.
    assert ":where(.art, .doc, .pg) h1 { overflow-wrap: break-word; hyphens: auto; }" in css
    assert '<main class="wrap doc' in (SITE / "methodology" / "index.html").read_text()
    assert ".h-hero h1, .h-band__stat { overflow-wrap: break-word; }" in _css("home.css")


def test_program_names_may_break_inside_a_card_at_enlarged_text():
    """The cell allows it; the link inside must too, or a shared link rule takes it back: "Communications
    and Media" ran UCLA's cards 14px past their column at doubled text on a 320px phone."""
    css = re.sub(r"/\*.*?\*/", "", (ROOT / "components" / "components.css").read_text(), flags=re.S)
    block = re.search(r"\.tw-prog \{[^}]*\}", css)
    assert block and "overflow-wrap: anywhere;" in block.group(0)


def test_update_log_timestamps_may_break_and_the_log_is_measured():
    """An archived fetch timestamp (2026-09-12T06:09:08.423960Z) is one long word. In the plain
    .upd-meta line it pushed /updates/ to 348px on a 320px phone at native 200% text; .mono already
    wrapped, but the timestamp is not in it (PR #18 acceptance, 27 October 2026)."""
    from pipeline.build_college_pages import PG_CSS

    m = re.search(r"^\.upd-meta \{[^}]*\}", PG_CSS, re.M)
    assert m and "overflow-wrap: anywhere;" in m.group(0), (
        "update-log metadata must be able to wrap"
    )
    probe = (ROOT / "tests" / "layout_probe.js").read_text()
    assert '{ label: "updates", path: "/updates/"' in probe, (
        "/updates/ must be a layout-check route"
    )
    assert """enlargedReady: ['.upd-meta:has-text("Fetched 20")']""" in probe, (
        "the enlarged pass must wait for a timestamp-bearing entry, or an empty log passes"
    )


def test_layout_check_fails_pages_wider_than_the_screen_at_enlarged_text():
    probe = (ROOT / "tests" / "layout_probe.js").read_text()
    check = (ROOT / "tests" / "layout_check.js").read_text()
    assert (
        "function pageEnlargedProbe()" in probe
        and '"page-enlarged-overflow", blocking: true' in probe
    )
    # The page-width probe stays in the enlarged pass; boxedTextProbe (text inside its bordered box,
    # October 2026) runs beside it.
    assert "probes: [headerProbe, tableEnlargedProbe, pageEnlargedProbe, boxedTextProbe]" in check
    assert '"text-past-box", blocking: true' in probe
    enlarged = (ROOT / "tests" / "layout_enlarged.js").read_text()
    assert '{ label: "320", width: 320' in enlarged, "the enlarged pass must cover 320px phones"


def test_enlarged_pass_uses_native_text_zoom_and_checks_it_applied():
    """Pinning every element's size (the Chromium simulation) blocks the container queries these fixes
    rely on, so the pass runs in Firefox with native 200% text-only zoom, installed in the deploy job,
    and blocks if the body text was not really enlarged."""
    check = (ROOT / "tests" / "layout_check.js").read_text()
    assert '"ui.textScaleFactor": 200' in check and '"browser.display.os-zoom-behavior": 2' in check
    assert "enlargedBrowser.newContext" in check and "doubleText: nativeZoom" in check
    deploy = (ROOT / ".github" / "workflows" / "deploy.yml").read_text()
    assert "npx playwright install --with-deps chromium firefox" in deploy
    enlarged = (ROOT / "tests" / "layout_enlarged.js").read_text()
    assert '"enlarged-not-applied", blocking: true' in enlarged
