/* The layout and interaction probe: one measurement pass over a rendered page.
 *
 * WHY THIS EXISTS, and why it is a separate file from the harness.
 *
 * Three browser review rounds on work whose tests were green found seven defects. Two of my own
 * tests passed while agreeing with a bug, because jsdom has no layout engine: every offsetWidth is
 * 0, every getBoundingClientRect is a rectangle of zeroes, and an assertion about geometry against
 * zeroes is an assertion about nothing. So the smoke suites cannot see overflow, clipping, tap
 * target size or anything else that depends on a box actually being laid out.
 *
 * This file holds ONLY the measurement, as one self-contained function with no imports, no closure
 * over anything, and no Node APIs. That makes it runnable three ways from a single source of truth:
 *
 *   1. Playwright:      page.evaluate(probe, options)
 *   2. Any DevTools:    paste `(<the function>)()` into the console
 *   3. The in-app browser, via its javascript tool
 *
 * The third route is what made it possible to get real findings from the live site on a machine
 * where no browser binary could be installed. If the probe imported anything, that would not work.
 *
 * WHAT IT DELIBERATELY DOES NOT DO. It does not click. Focus recovery and live-region announcement
 * are properties of what happens AFTER an interaction, and a probe that drove its own interactions
 * would be asserting over a page state it invented. The harness drives; the probe measures. The two
 * focus helpers below exist to be called by the harness at the moment it chooses.
 */

"use strict";

/** Widths from the agreed scope. 320 is the narrowest phone still in real use, 390 is the modern
 *  iPhone, 768 is the tablet breakpoint the program table stacks at, 1280 is a laptop. */
const WIDTHS = [
  { label: "320", width: 320, height: 720, mobile: true },
  { label: "390", width: 390, height: 844, mobile: true },
  { label: "768", width: 768, height: 1024, mobile: false },
  { label: "desktop", width: 1280, height: 900, mobile: false },
];

/** The six agreed routes. Penn State is the 489-program giant: since 30 September every row is in its HTML and the
 *  table reveals 20 at a time, which the reveal step exercises;
 *  Agape is the all-insufficient profile where every row must say why it has no verdict.
 *
 *  Compare CARRIES SCHOOLS ON PURPOSE. The first real run measured `/compare/` bare, which is a
 *  search box and nothing else, and reported it clean at all four widths. The reason Compare is in
 *  this list at all is the metric-major card stacking below 929px, and that layout does not exist
 *  until schools are selected: the run was a clean sweep over the one state the route was added to
 *  exercise. Penn State, UCLA and Baylor are three real unitids with contrasting coverage.
 *
 *  `kind` tells the harness which interaction driver applies. Careers is not a `tw-table`; it has
 *  its own `cr-*` markup and its own live region, and treating "no .tw-table" as "nothing to drive"
 *  silently skipped every Careers interaction while the report said clean.
 */
/* Open the homepage's search suggestions: type a query with many long names and wait for the list.
 * Throws if it never opens, so the route fails rather than measuring the page with the list closed. */
async function openHomeSuggestions(page) {
  await page.waitForSelector("#h-q");
  await page.fill("#h-q", "institute of technology");
  await page.waitForSelector('.h-search [role="option"]', { timeout: 8000 });
}

/* /card/: wait for the card the address asks for. */
async function openCard(page) {
  await page.waitForSelector("#mc-rows tr", { timeout: 15000 });
}

const ROUTES = [
  { label: "homepage", path: "/", kind: "static" },
  /* The homepage with its search suggestions open (November 2026): the list exists only after typing,
   * so the route opens it before measuring, at every width and at 200% text (enlargedPrepare), with
   * eight long names. Choosing one must open the profile; Enter with nothing chosen must search Value
   * Check, as the form does without the script. */
  { label: "homepage-suggestions", path: "/", kind: "flow",
    prepare: openHomeSuggestions,
    enlargedPrepare: openHomeSuggestions,
    check: async (page) => {
      const findings = [];
      const shown = await page.locator('.h-search [role="option"]').count();
      if (shown < 2) findings.push({ kind: "home-suggestions", blocking: true,
        detail: `Typing in the homepage search showed ${shown} suggestions.` });
      await page.press("#h-q", "ArrowDown");
      await page.press("#h-q", "Enter");
      let landed = "";
      try {
        await page.waitForURL(/\/college\/[a-z0-9-]+\/$/, { timeout: 8000 });
        landed = new URL(page.url()).pathname;
      } catch (e) {
        findings.push({ kind: "home-open-profile", blocking: true,
          detail: `Enter on a suggestion stayed at ${page.url()} instead of opening /college/<slug>/.` });
      }
      // A fresh homepage, not goBack(): if Enter went nowhere there is no page to go back to, and the
      // next step would wait out its timeout and end the run instead of reporting a finding.
      await page.goto(new URL("/", page.url()).href, { waitUntil: "load" });
      await page.waitForSelector("#h-q");
      await page.fill("#h-q", "baylor");
      await page.press("#h-q", "Enter");
      let searched = "";
      try {
        await page.waitForURL(/\/value-check\/\?q=baylor$/, { timeout: 8000 });
        searched = new URL(page.url()).pathname + new URL(page.url()).search;
      } catch (e) {
        findings.push({ kind: "home-search-submits", blocking: true,
          detail: `Enter with nothing chosen went to ${page.url()} instead of /value-check/?q=baylor.` });
      }
      return { findings, steps: [{ step: "suggest", shown }, { step: "enter-opens-profile", landed }, { step: "enter-searches", searched }] };
    } },
  /* /card/ with a card open: it exists only after a college is chosen. The canvas's own text is checked by
   * tests/major_card_draw.js; this measures the page around it, at every width and at 200% text. */
  { label: "card", path: "/card/", kind: "static" },
  { label: "card-open", path: "/card/?c=pennsylvania-state-university-main-campus&m=4201", kind: "flow",
    prepare: openCard,
    enlargedPrepare: openCard,
    check: async (page) => {
      const st = await page.evaluate(() => ({
        rows: document.querySelectorAll("#mc-rows tr").length,
        yours: (document.querySelector("#mc-rows tr.is-yours") || {}).textContent || "",
        label: document.getElementById("mc-card").getAttribute("aria-label") || "",
      }));
      const findings = [];
      if (st.rows < 50) findings.push({ kind: "card-rows", blocking: true, detail: `The table under the card has ${st.rows} majors.` });
      if (!/Psychology/.test(st.yours) || !/Your major: Psychology/.test(st.label)) findings.push({ kind: "card-major", blocking: true,
        detail: "The major in the address is not marked in the table and named in the image's text alternative." });
      return { findings, steps: [{ step: "open-card", ...st }] };
    } },
  /* Value Check, ready: a search must produce results and the label must say the list is loaded. */
  { label: "value-check", path: "/value-check/", kind: "flow",
    check: async (page) => {
      const findings = [];
      await page.fill("#q", "baylor");
      await page.waitForTimeout(600);
      const st = await page.evaluate(() => ({
        results: document.querySelectorAll("#results li").length,
        label: (document.querySelector('label[for="q"]') || {}).textContent || "",
      }));
      if (!st.results) findings.push({ kind: "vc-no-results", blocking: true, detail: 'Typing "baylor" produced no results.' });
      if (!/^Search [\d,]+ colleges/.test(st.label)) findings.push({ kind: "vc-label", blocking: true,
        detail: `After a successful search the label reads "${st.label}".` });
      // Choosing a school must open its canonical profile, not the old in-page view that
      // overflowed at every width (September 2026 audit, V1 and V2).
      await page.press("#q", "Enter");
      let landed = "";
      try {
        await page.waitForURL(/\/college\/[a-z0-9-]+\/$/, { timeout: 8000 });
        landed = new URL(page.url()).pathname;
      } catch (e) {
        findings.push({ kind: "vc-open-profile", blocking: true,
          detail: `Enter on a result stayed at ${page.url()} instead of opening /college/<slug>/.` });
      }
      return { findings, steps: [{ step: "search-baylor", ...st }, { step: "enter-opens-profile", landed }] };
    } },
  /* Value Check, failed: the college list is blocked. The page must say so and offer a way on. */
  { label: "value-check-failed", path: "/value-check/", kind: "flow",
    setup: async (page) => { await page.route("**/data/schools.json", (r) => r.abort()); },
    prepare: async (page) => { await page.waitForFunction(
      () => /did not load/.test((document.getElementById("rescount") || {}).textContent || ""), null, { timeout: 8000 }); },
    check: async (page) => {
      const st = await page.evaluate(() => ({
        label: (document.querySelector('label[for="q"]') || {}).textContent || "",
        retry: !!document.getElementById("vc-retry"),
        browse: !!document.querySelector('#rescount a[href="/colleges/"]'),
      }));
      const findings = [];
      if (!st.retry || !st.browse) findings.push({ kind: "vc-failed", blocking: true,
        detail: `The failed state offers retry=${st.retry}, browse link=${st.browse}.` });
      return { findings, steps: [{ step: "failed-state", ...st }] };
    } },
  { label: "penn-state", path: "/college/pennsylvania-state-university-main-campus/", kind: "twtable" },
  { label: "agape", path: "/college/agape-college-of-business-and-science/", kind: "twtable" },
  /* UCLA's table needed 19px more than the old 860px cap at 1280 and scrolled; it guards the
   * full-width Programs column (profile layout, October 2026). */
  { label: "ucla", path: "/college/university-of-california-los-angeles/", kind: "twtable" },
  { label: "compare", path: "/compare/?schools=214777,110662,223232", kind: "compare" },
  { label: "careers", path: "/careers/", kind: "careers" },
  /* An old Careers address. Until November 2026 a major and degree opened in place on Careers, at
   * ?field=<code>&cred=<level>; each now has its own page and the old address must forward to it.
   * `prepare` waits for the forward and fails by timing out if the page stays on Careers, so what is
   * measured is the page a reader lands on. The enlarged-text pass waits for that page's figure. */
  { label: "careers-old-address", path: "/careers/?field=1107&cred=5", kind: "static",
    enlargedReady: [".md .kf__num"],
    prepare: async (page) => {
      await page.waitForURL(/\/majors\/computer-science\/masters\/$/, { timeout: 10000 });
      await page.waitForSelector(".md h1", { timeout: 10000 });
    } },
  { label: "k12-hub", path: "/k12/", kind: "static" },
  { label: "k12-rankings", path: "/k12/rankings/", kind: "static" },
  { label: "k12-compare", path: "/k12/compare/", kind: "static" },
  /* K-12 Compare with two schools added, measured in that state, then Remove driven by keyboard. */
  { label: "k12-compare-2", path: "/k12/compare/", kind: "flow",
    prepare: async (page) => {
      for (const name of ["Stuyvesant High School", "Lane Technical"]) {
        await page.fill("#q", name);
        await page.waitForSelector("#results button[data-k]", { timeout: 10000 });
        await page.click("#results button[data-k]");
        await page.waitForTimeout(300);
      }
      await page.waitForSelector("#cmp tbody tr", { timeout: 10000 });
    },
    check: async (page) => {
      const findings = [];
      const n = await page.locator("#cmp button.rm").count();
      if (n !== 2) return { findings: [{ kind: "k12-remove", blocking: true,
        detail: `Expected two Remove buttons after adding two schools, found ${n}.` }], steps: [] };
      await page.locator("#cmp button.rm").first().focus();
      await page.keyboard.press("Enter");
      await page.waitForTimeout(100);
      const st = await page.evaluate(() => ({
        left: document.querySelectorAll("#cmp button.rm").length,
        focus: document.activeElement && (document.activeElement.matches("#cmp button.rm") || document.activeElement.id === "q"),
      }));
      if (st.left !== 1) findings.push({ kind: "k12-remove", blocking: true, detail: "Enter on Remove did not remove the school." });
      if (!st.focus) findings.push({ kind: "k12-focus", blocking: true, detail: "Focus was lost after removing a school." });
      return { findings, steps: [{ step: "keyboard-remove", ...st }] };
    } },
  { label: "k12-courses", path: "/k12/advanced-courses/", kind: "static" },
  /* A school's page: rendered by script, so both passes wait for its heading. Stuyvesant's name has the
   * longest single word of the examples, which widened a 320px page at 200% text (October 2026). */
  /* A populated search: result cards with long CRDC names, the state that let "INTERNATIONAL" run
   * past its card at doubled text (October 2026). */
  { label: "k12-search", path: "/k12/advanced-courses/?q=international", kind: "static",
    enlargedReady: [".school-card"],
    prepare: async (page) => { await page.waitForSelector(".school-card", { timeout: 10000 }); } },
  { label: "k12-school", path: "/k12/advanced-courses/?school=362058002877", kind: "static",
    enlargedReady: [".sch-head h1"],
    prepare: async (page) => { await page.waitForSelector(".sch-head h1", { timeout: 10000 }); } },
  { label: "methodology", path: "/methodology/", kind: "static" },
  { label: "embed-docs", path: "/about/embed/", kind: "static" },
  { label: "major", path: "/majors/computer-science/", kind: "static" },
  { label: "finding", path: "/findings/stats-grad-exposure/", kind: "static" },
  /* The FVT/GE finding's college lookup, driven: a name must produce rows with the status, and a
   * name with no match must be announced in the status region, not left silent. */
  { label: "finding-fvtge", path: "/findings/fvtge-reporting/", kind: "flow",
    check: async (page) => {
      await page.fill("#lk-q", "palomar");
      await page.waitForSelector("#lk-rows li", { timeout: 10000 }).catch(() => {});
      const st = await page.evaluate(() => ({
        rows: document.querySelectorAll("#lk-rows li").length,
        first: ((document.querySelector("#lk-rows li") || {}).textContent || "").replace(/\s+/g, " "),
        status: (document.getElementById("lk-status") || {}).textContent || "",
      }));
      await page.fill("#lk-q", "zzqx");
      await page.waitForTimeout(200);
      const none = await page.evaluate(() => ({
        rows: document.querySelectorAll("#lk-rows li").length,
        status: (document.getElementById("lk-status") || {}).textContent || "",
      }));
      const findings = [];
      if (!st.rows || !/of 7/.test(st.first)) findings.push({ kind: "fvtge-search", blocking: true,
        detail: `Searching "palomar" returned no rows (status: "${st.status}").` });
      if (none.rows || !/No college on ED/.test(none.status)) findings.push({ kind: "fvtge-no-result", blocking: true,
        detail: `Searching "zzqx" did not announce a no-result message (status: "${none.status}").` });
      return { findings, steps: [{ step: "search-palomar", ...st }, { step: "search-no-match", ...none }] };
    } },
  { label: "list", path: "/lists/best-value-colleges-ca/", kind: "static" },
  /* The update log. An archived fetch timestamp (2026-09-12T06:09:08.423960Z) is one long word and
   * pushed the page to 348px on a 320px phone at native 200% text (PR #18 acceptance, October 2026).
   * Both passes require a timestamp-bearing snapshot entry, so a log without one cannot pass. */
  { label: "updates", path: "/updates/", kind: "static",
    enlargedReady: ['.upd-meta:has-text("Fetched 20")'],
    prepare: async (page) => { await page.waitForSelector('.upd-meta:has-text("Fetched 20")', { timeout: 10000 }); } },
  /* The earnings-test explainer: an article page with three tables and a numbered list. */
  { label: "earnings-test", path: "/earnings-test/", kind: "static" },
  // A page per major and degree: a large group with a 20-row college table, and the one field
  // that carries the tipped-jobs note.
  { label: "major-degree", path: "/majors/registered-nursing-nursing-administration-nursing-research-and-clinical-nursing/bachelors/", kind: "static" },
  { label: "major-degree-tipped", path: "/majors/cosmetology-and-related-personal-grooming-services/certificate/", kind: "static" },
  /* The ranking pages. National: 776 rows in the page, 25 shown; finding a college must keep its
   * national rank, and "Show all" must show every row. By state: the page with all four reasons for
   * not ranking a college. */
  { label: "ranking", path: "/majors/registered-nursing-nursing-administration-nursing-research-and-clinical-nursing/bachelors/colleges/", kind: "flow",
    enlargedReady: ["#rk-q", "table.rk tbody tr"],
    check: async (page) => {
      const findings = [];
      const bad = (detail) => findings.push({ kind: "ranking", blocking: true, detail });
      const shown = () => page.$$eval("table.rk tbody tr", (rows) => rows.filter((r) => r.getClientRects().length).map((r) => r.querySelector(".rk-r").textContent.trim()));
      await page.waitForSelector("#rk-q", { timeout: 10000 });
      const total = await page.$$eval("table.rk tbody tr", (rows) => rows.length);
      const first = (await shown()).length;
      if (first !== 25 || total <= 25) bad(`${first} of ${total} rows shown at first, not 25.`);
      await page.fill("#rk-q", "fullerton");
      const found = await shown();
      if (found.length !== 1 || Number(found[0]) < 2) bad(`Searching "fullerton" showed ranks [${found}], not one college with its national rank.`);
      await page.fill("#rk-q", "");
      await page.click(".rk-more button");
      const all = (await shown()).length;
      if (all !== total) bad(`"Show all" showed ${all} of ${total} rows.`);
      return { findings, steps: [{ step: "ranking", total, first, found: found.join(","), all }] };
    } },
  { label: "ranking-state", path: "/majors/cosmetology-and-related-personal-grooming-services/certificate/texas/", kind: "static",
    enlargedReady: ["table.rk tbody tr", "#unranked"] },
  /* A page per program: compared in its state and nationally; one figure for campuses in several
   * states, with the tipped-jobs note; and a small group with no debt published. */
  { label: "program", path: "/college/california-state-university-fullerton/registered-nursing-nursing-administration-nursing-research-and-clinical-nursing/bachelors/", kind: "static",
    enlargedReady: [".pg-cmp tbody tr", "#others table.rk tbody tr"] },
  { label: "program-campuses", path: "/college/milan-institute-san-antonio-ingram/cosmetology-and-related-personal-grooming-services/certificate/", kind: "static",
    enlargedReady: [".pg-cmp tbody tr", "#others table.rk tbody tr"] },
  { label: "program-small", path: "/college/santa-monica-college/liberal-arts-and-sciences-general-studies-and-humanities/associates/", kind: "static",
    enlargedReady: [".pg-cmp tbody tr", ".pg-facts dl"] },
  { label: "state-colleges", path: "/colleges/tx/", kind: "static", enlargedReady: ["#rankings .rank-index"] },
  /* Opening a major on Careers goes to that major and degree's own page. The row's link must be a
   * real link there: a click that stays on Careers, or lands anywhere else, is a blocking finding. */
  { label: "careers-open-major", path: "/careers/", kind: "flow",
    check: async (page) => {
      await page.waitForSelector("#list a[data-cip]", { timeout: 10000 });
      const href = await page.getAttribute("#list a[data-cip]", "href");
      const findings = [];
      const st = { href, url: "", heading: "" };
      if (!/^\/majors\/[a-z0-9-]+\/[a-z0-9-]+\/$/.test(href || "")) {
        findings.push({ kind: "major-link", blocking: true,
          detail: `The first major on Careers links to "${href}", not to a major and degree page.` });
        return { findings, steps: [{ step: "open-major", ...st }] };
      }
      await page.click("#list a[data-cip]");
      try {
        await page.waitForURL((u) => u.pathname === href, { timeout: 10000 });
        await page.waitForSelector(".md h1", { timeout: 10000 });
        st.url = new URL(page.url()).pathname;
        st.heading = ((await page.textContent(".md h1")) || "").trim();
      } catch (e) {
        findings.push({ kind: "major-link", blocking: true,
          detail: `Opening the first major on Careers (${href}) did not reach its page: ${String(e).split("\n")[0]}` });
      }
      if (!findings.length && !st.heading)
        findings.push({ kind: "major-link", blocking: true,
          detail: `${href} opened with no heading, so the page a reader lands on was not established.` });
      return { findings, steps: [{ step: "open-major", ...st }] };
    } },
];

/* ------------------------------------------------------------------------------------------- */

/**
 * Measure one page at its current viewport size. Returns a plain JSON-safe object.
 *
 * @param {{minTarget?: number, tolerance?: number}} [opts]
 */
function probe(opts) {
  const o = opts || {};
  /* WCAG 2.2 Target Size (Minimum) is 24 by 24 CSS pixels. Using 24 rather than the 44 from the
   * older iOS guidance keeps this a standards check rather than a taste check, so a failure is
   * arguable in one direction only. */
  const MIN_TARGET = o.minTarget || 24;
  /* Sub-pixel rounding routinely puts a box at 390.4px in a 390px viewport. A 1px tolerance keeps
   * that from being reported as a defect; anything genuinely overflowing exceeds it by far more. */
  const TOL = o.tolerance == null ? 1 : o.tolerance;

  /* Measure against the width that was ASKED for, not the one the browser reports. A mobile browser
   * widens its layout viewport to fit content that overflows, so a 320px request on a page with a
   * 370px citation reported innerWidth 370, the document measured 370 against 370, and the check
   * called Methodology clean at 320px. The requested width is the phone the reader actually has. */
  const intended = o.intendedWidth || window.innerWidth;
  const vw = intended;

  /* A viewport of zero is not a narrow viewport. It happens when the page is measured before the
   * browser has laid anything out, or in a hidden pane, and every box then reports as overflowing a
   * 0px window. The first live run of this probe did exactly that and returned four confident
   * findings about a page it had not measured, which is the reachability probe's own bug in a new
   * place: a conclusion drawn from a measurement that never happened. Refuse instead.
   */
  if (!vw || vw < 200) {
    return {
      inconclusive: true,
      viewport: { width: vw, height: window.innerHeight },
      url: location.pathname + location.search,
      findings: [],
      blocking: 0,
      detail:
        `Viewport reported ${vw}px, which is not a real layout. Nothing was measured, and this is ` +
        `not a pass.`,
    };
  }

  const findings = [];
  const add = (kind, blocking, detail, extra) =>
    findings.push(Object.assign({ kind, blocking, detail }, extra || {}));

  if (o.intendedWidth && window.innerWidth > o.intendedWidth + TOL) {
    add("viewport-widened", true,
      `The browser widened the layout viewport to ${window.innerWidth}px for a ${o.intendedWidth}px ` +
      `screen, which it only does when content forces it: something on this page is wider than ` +
      `the phone.`);
  }

  const describe = (el) => {
    if (!el || !el.tagName) return "(none)";
    const id = el.id ? "#" + el.id : "";
    const cls = el.className && typeof el.className === "string"
      ? "." + el.className.trim().split(/\s+/).slice(0, 3).join(".")
      : "";
    const text = (el.textContent || "").trim().replace(/\s+/g, " ").slice(0, 40);
    return el.tagName.toLowerCase() + id + cls + (text ? ` "${text}"` : "");
  };

  const visible = (el, rect) => {
    if (rect.width === 0 && rect.height === 0) return false;
    const cs = getComputedStyle(el);
    return cs.visibility !== "hidden" && cs.display !== "none" && cs.opacity !== "0";
  };

  /* An ancestor that scrolls horizontally ON PURPOSE. The program tables ship a
   * .tw-table__scroll wrapper precisely so a wide table can be swiped rather than breaking the
   * page, and there are ~2,821 such wrappers across the site. Reporting their contents as overflow
   * would bury the real findings under thousands of false ones, which is how a check stops being
   * read at all. */
  const inScroller = (el) => {
    for (let p = el.parentElement; p && p !== document.documentElement; p = p.parentElement) {
      const ox = getComputedStyle(p).overflowX;
      if (ox === "auto" || ox === "scroll" || ox === "hidden") return true;
    }
    return false;
  };

  /* --- 1. Horizontal overflow ------------------------------------------------------------- */

  const docOverflow = document.documentElement.scrollWidth - vw;
  if (docOverflow > TOL) {
    add("overflow-document", true,
      `The page is ${document.documentElement.scrollWidth}px wide in a ${vw}px viewport, so it ` +
      `scrolls sideways by ${docOverflow}px.`);
  }

  const offenders = [];
  const all = document.body ? document.body.querySelectorAll("*") : [];
  for (const el of all) {
    const rect = el.getBoundingClientRect();
    if (!visible(el, rect)) continue;
    const over = Math.round(rect.right - vw);
    const under = Math.round(-rect.left);
    if (over <= TOL && under <= TOL) continue;
    if (inScroller(el)) continue;
    offenders.push({ el, selector: describe(el), overRight: over, overLeft: under, width: Math.round(rect.width) });
  }
  /* Report only the OUTERMOST offender in each chain. A 600px table in a 320px viewport otherwise
   * reports itself plus every cell, and the reader has to work out which one to fix. */
  const outermost = offenders.filter(
    (f) => !offenders.some((g) => g !== f && g.el.contains(f.el)),
  );
  for (const f of outermost) {
    add("overflow-element", true,
      `${f.selector} extends ${Math.max(f.overRight, f.overLeft)}px past the ${vw}px viewport ` +
      `(element is ${f.width}px wide) and is not inside a scrollable wrapper.`,
      { selector: f.selector });
  }

  /* --- 2. Element geometry ----------------------------------------------------------------- */

  /* Text cut off by an overflow:hidden ancestor is invisible in a screenshot diff and invisible to
   * jsdom, but a reader simply loses the end of the sentence. */
  const clipped = [];
  for (const el of all) {
    const cs = getComputedStyle(el);
    if (cs.overflow !== "hidden" && cs.overflowX !== "hidden") continue;
    if (el.scrollWidth - el.clientWidth <= TOL) continue;
    if (!el.textContent || !el.textContent.trim()) continue;
    if (el.querySelector("*")) continue; // leaf text nodes only, so we name the element that clips
    const rect = el.getBoundingClientRect();
    if (!visible(el, rect)) continue;
    clipped.push(el);
    add("clipped-text", true,
      `${describe(el)} hides ${el.scrollWidth - el.clientWidth}px of its own text behind ` +
      `overflow:hidden, so the end of it cannot be read or scrolled to.`,
      { selector: describe(el) });
  }

  /* WCAG 2.2 Target Size (Minimum), 2.5.8, is NOT a bare size threshold, and reading it as one is
   * how this check nearly shipped as noise.
   *
   * The first version reported every control under 24px. On one profile page that was 22 findings,
   * including every footer link and every column sort button. All 22 were compliant, because the
   * success criterion exempts an undersized target whose 24px-diameter circle does not intersect a
   * neighbouring target. Twenty-two findings, zero defects: a check nobody would read twice.
   *
   * So the rule implemented here is the spacing exception as written. For each undersized target,
   * put a 24px circle on its centre, then ask whether that circle reaches:
   *   - another UNDERSIZED target's circle  -> centre distance under 24px
   *   - any other target's BOUNDING BOX     -> nearest point of that box within 12px
   * Only then is it a finding. The box form matters: a wide link sitting one line below a short one
   * is missed entirely by a centre-to-centre test, because the centres are far apart horizontally
   * while the boxes are 10px apart vertically.
   */
  /* POINTER targets only. A focusable scroll region (`<div class="tw-table__scroll" tabindex="0"
   * role="region">`) is keyboard-scrollable, not clickable, so it is not a target under a criterion
   * about pointer input. Counting it as one made every link inside the table "overlap" it, because
   * a child always intersects its own container: 22 findings on Careers alone, all of them the
   * wrapper reporting its own contents. */
  const POINTER = 'a[href], button, input:not([type="hidden"]), select, textarea, [role="button"], [role="link"], [role="checkbox"], [role="radio"], [role="tab"], [role="menuitem"]';
  const targetEls = document.querySelectorAll(POINTER);
  const targets = [];
  for (const el of targetEls) {
    const rect = el.getBoundingClientRect();
    if (!visible(el, rect)) continue;
    /* A link inside a paragraph of running text is exempt under the Inline exception. A text-node
     * sibling is the cheap test for "this link sits in a sentence". */
    const inSentence =
      el.tagName === "A" &&
      el.parentElement &&
      Array.from(el.parentElement.childNodes).some(
        (n) => n.nodeType === 3 && n.textContent.trim().length > 0,
      );
    targets.push({
      el, rect, inSentence,
      cx: rect.left + rect.width / 2,
      cy: rect.top + rect.height / 2,
      under: rect.width < MIN_TARGET || rect.height < MIN_TARGET,
    });
  }

  const radius = MIN_TARGET / 2;
  const small = [];
  for (const t of targets) {
    if (!t.under || t.inSentence) continue;
    let hit = null;
    let nearest = Infinity;
    for (const o of targets) {
      if (o === t) continue;
      /* A target never conflicts with its own ancestor or descendant. Nested targets are a
       * different defect (and an HTML validity error when it is a link inside a link); the spacing
       * criterion is about two targets a finger could confuse, which containment is not. */
      if (o.el.contains(t.el) || t.el.contains(o.el)) continue;
      let gap;
      if (o.under) {
        gap = Math.hypot(o.cx - t.cx, o.cy - t.cy) - MIN_TARGET;
      } else {
        const dx = Math.max(o.rect.left - t.cx, 0, t.cx - o.rect.right);
        const dy = Math.max(o.rect.top - t.cy, 0, t.cy - o.rect.bottom);
        gap = Math.hypot(dx, dy) - radius;
      }
      if (gap < nearest) { nearest = gap; hit = o; }
    }
    if (nearest >= 0) continue; // spacing exception applies, so it conforms
    small.push(describe(t.el));
    add("tap-target", false,
      `${describe(t.el)} is ${Math.round(t.rect.width)} by ${Math.round(t.rect.height)} CSS px, ` +
      `and its 24px target circle overlaps ${describe(hit.el)} by ${Math.abs(Math.round(nearest))}px, ` +
      `so WCAG 2.2 Target Size (Minimum) is not met by size or by spacing.`,
      { selector: describe(t.el) });
  }

  const h1 = document.querySelector("h1");
  const headings = h1
    ? {
        text: (h1.textContent || "").trim().replace(/\s+/g, " ").slice(0, 80),
        fontSize: Math.round(parseFloat(getComputedStyle(h1).fontSize) * 10) / 10,
        height: Math.round(h1.getBoundingClientRect().height),
      }
    : null;

  /* --- 3. Live regions and the count line -------------------------------------------------- */

  const liveRegions = Array.from(
    document.querySelectorAll('[aria-live], [role="status"], [role="alert"]'),
  ).map((el) => ({
    selector: describe(el),
    role: el.getAttribute("role") || "",
    politeness: el.getAttribute("aria-live") || "",
    text: (el.textContent || "").trim().replace(/\s+/g, " "),
  }));

  /* The program table states its own count in prose. Read the first number out of it and compare it
   * against the rows actually in the tbody. "Show all 489 programs" once rendered 160 while
   * announcing 489: three statements about one table, and the loudest was the false one. That
   * defect is invisible to any check that reads only one of the three. */
  const countEl = document.querySelector(".tw-table__count");
  const tbody = document.querySelector(".tw-table tbody");
  let countLine = null;
  if (countEl && tbody) {
    const text = (countEl.textContent || "").trim().replace(/\s+/g, " ");
    const numbers = (text.match(/[\d,]+/g) || []).map((n) => parseInt(n.replace(/,/g, ""), 10));
    const renderedRows = tbody.querySelectorAll("tr").length;
    countLine = { text, numbers, renderedRows };
    /* The claim is only checkable when the line is of the "Showing X of Y" shape: X must be the
     * rows on screen. When the page is filtered or the tail failed, the line says something else
     * and is reported verbatim rather than judged, because a check that guesses at prose is the
     * pattern-matches-prose failure in a new costume. */
    if (/^Showing /.test(text) && numbers.length >= 1 && numbers[0] !== renderedRows) {
      add("count-mismatch", true,
        `The table says "${text}" but the tbody holds ${renderedRows} rows. The page is stating a ` +
        `number it is not displaying.`);
    }
  }

  /* --- 4. Honesty sentinels ---------------------------------------------------------------- */

  /* The standing rule is that unknown is never rendered as a known value. The build-time honesty
   * scan covers the static HTML; this covers what JavaScript puts on screen afterwards, which the
   * scan never sees. */
  /* Two classes of sentinel, because one rule for both produces a false positive on this site's own
   * honest copy.
   *
   * HARD sentinels are never English. "undefined" and "NaN" appearing anywhere in the rendered text
   * mean a value failed to resolve, full stop.
   *
   * SOFT sentinels are also ordinary words or legitimate values. Agape's profile opens "None of
   * Agape College of Business and Science's 8 programs have enough data", which is the page saying
   * exactly the honest thing it is supposed to say. Scanning innerText for "None" flags that
   * sentence, and a check that fires on correct copy trains its reader to ignore it. So a soft
   * sentinel counts only when it is the ENTIRE text of a leaf element or table cell, which is what
   * a stringified null actually looks like when it lands in a rendered field.
   */
  const bodyText = document.body ? document.body.innerText || "" : "";
  for (const s of ["undefined", "NaN"]) {
    if (new RegExp(`(^|[\\s>(\\[])${s}([\\s<).,\\]]|$)`).test(bodyText)) {
      add("sentinel-rendered", true,
        `The rendered text contains "${s}", which means a value failed to resolve and reached the ` +
        `page as if it were data.`);
    }
  }
  const SOFT = ["None", "null", "nan", "NULL", "-9", "-8", "-11"];
  for (const el of document.querySelectorAll("td, th, dd, span, li, p")) {
    if (el.querySelector("*")) continue;
    const txt = (el.textContent || "").trim();
    if (!SOFT.includes(txt)) continue;
    const rect = el.getBoundingClientRect();
    if (!visible(el, rect)) continue;
    add("sentinel-rendered", true,
      `${describe(el)} renders "${txt}" as its whole value. Unknown must say why it is missing ("not published", "not reported"), ` +
      `never a sentinel and never 0.`,
      { selector: describe(el) });
  }

  /* --- 5. College profile layout ---------------------------------------------------------- */
  /* October 2026: the rail used to be positioned over the whole page, so the program table was
   * capped at 860px and tables that needed a little more (UCLA, Harvard, Irvine Valley) scrolled
   * and cut off their last column while the space beside them stayed empty. The rail now ends where
   * Programs starts and the table uses the full column. */
  const progs = document.querySelector(".prof #programs");
  if (progs) {
    const rail = document.querySelector(".prof .rail");
    const pr = progs.getBoundingClientRect();
    if (rail && visible(rail, rail.getBoundingClientRect())) {
      const rr = rail.getBoundingClientRect();
      if (rr.bottom > pr.top + TOL && rr.left < pr.right - TOL) {
        add("profile-rail-over-programs", true,
          `The rail reaches ${Math.round(rr.bottom - pr.top)}px into Programs, so the program table ` +
          `cannot use the full column.`);
      }
    }
    const sc = progs.querySelector(".tw-table__scroll");
    /* At 768px and below rows stack into cards, which are not meant to scroll at all. The general
     * overflow check skips anything inside a scroll wrapper, so a six-figure premium running 6px
     * past its card at 320px (UCLA, Harvard) went unreported. */
    if (vw <= 768 && sc && sc.scrollWidth - sc.clientWidth > TOL) {
      add("profile-card-overflow", true,
        `Content in the stacked program cards runs ${sc.scrollWidth - sc.clientWidth}px past the card ` +
        `at ${vw}px; cards must fit the screen.`);
    }
    if (vw >= 1200 && sc && sc.scrollWidth - sc.clientWidth > TOL) {
      add("profile-table-scrolls", true,
        `The program table scrolls sideways by ${sc.scrollWidth - sc.clientWidth}px at ${vw}px, where ` +
        `the full column should fit it.`);
    }
  }

  return {
    viewport: { width: vw, height: window.innerHeight, dpr: window.devicePixelRatio || 1 },
    url: location.pathname + location.search,
    title: document.title,
    documentScrollWidth: document.documentElement.scrollWidth,
    headings,
    countLine,
    liveRegions,
    counts: {
      overflowing: outermost.length,
      clipped: clipped.length,
      smallTargets: small.length,
    },
    findings,
    blocking: findings.filter((f) => f.blocking).length,
  };
}

/* ------------------------------------------------------------------------------------------- */

/** Identify whatever currently holds focus, including the caret position for text inputs.
 *
 *  Focus falling to <body> after a reveal is the specific defect this catches: the reader presses
 *  "Show all", the table re-renders, the button they pressed no longer exists, and a keyboard user
 *  is silently returned to the top of the document. */
function focusState() {
  const a = document.activeElement;
  if (!a || a === document.body) {
    return { onBody: true, key: null, selector: "body", caret: null };
  }
  const holder = a.closest ? a.closest("[data-tw-focus]") : null;
  let caret = null;
  try {
    if (a.selectionStart != null) caret = a.selectionStart;
  } catch (_) {
    /* selectionStart throws on input types that do not support selection. Not a finding. */
  }
  const cls = a.className && typeof a.className === "string"
    ? "." + a.className.trim().split(/\s+/).slice(0, 2).join(".")
    : "";
  return {
    onBody: false,
    key: holder ? holder.getAttribute("data-tw-focus") : null,
    selector: a.tagName.toLowerCase() + (a.id ? "#" + a.id : "") + cls,
    text: (a.textContent || a.value || "").trim().replace(/\s+/g, " ").slice(0, 40),
    caret,
  };
}

/** Read every live region's current text, for comparing before and after an interaction. */
function liveText() {
  return Array.from(document.querySelectorAll('[aria-live], [role="status"], [role="alert"]'))
    .map((el) => (el.textContent || "").trim().replace(/\s+/g, " "))
    .filter(Boolean);
}

/** Doubles every element's text size without compounding: each computed size is read first, then
 *  set to twice that. Chromium has no text-only zoom, so this stands in for it; the header script
 *  re-checks on the resize event this dispatches (and its ResizeObserver sees the logo grow). */
function doubleText() {
  const els = [document.documentElement, ...document.querySelectorAll("body, body *")];
  const sizes = els.map((e) => parseFloat(getComputedStyle(e).fontSize));
  els.forEach((e, i) => e.style.setProperty("font-size", sizes[i] * 2 + "px", "important"));
  window.dispatchEvent(new Event("resize"));
}

/** The header at enlarged text (October 2026): no header item overlaps another or runs past the
 *  screen, the logo and Find a college stay visible, and the links stay reachable (in the row, or
 *  through a visible menu button). Header only: other content at enlarged text is not judged here. */
function headerProbe() {
  const h = document.querySelector(".site-header");
  // No header is a failure to measure, never a clean result.
  if (!h) return { findings: [{ kind: "header-enlarged-missing", blocking: true, detail: "No .site-header on the page, so the header was not checked at doubled text." }] };
  const findings = [];
  const vw = document.documentElement.clientWidth;
  const vis = (e) => { if (!e) return false; const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== "hidden"; };
  const name = (e) => (e.textContent || e.getAttribute("aria-label") || e.className || e.tagName).trim().slice(0, 24);
  const items = [h.querySelector(".brand"), h.querySelector(".brand-tagline"), ...h.querySelectorAll("nav > a"), h.querySelector(".nav-toggle summary")].filter(vis);
  for (const e of items) {
    const r = e.getBoundingClientRect();
    if (r.right > vw + 1 || r.left < -1) findings.push({ kind: "header-enlarged-offscreen", blocking: true, detail: `"${name(e)}" runs past the screen at doubled text (${Math.round(r.left)} to ${Math.round(r.right)} in ${vw}px).` });
  }
  for (let i = 0; i < items.length; i++) for (let j = i + 1; j < items.length; j++) {
    const a = items[i].getBoundingClientRect(), b = items[j].getBoundingClientRect();
    if (Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1) findings.push({ kind: "header-enlarged-overlap", blocking: true, detail: `"${name(items[i])}" overlaps "${name(items[j])}" at doubled text.` });
  }
  if (!vis(h.querySelector(".brand")) || !vis(h.querySelector(".nav-cta"))) findings.push({ kind: "header-enlarged-hidden", blocking: true, detail: "The logo or Find a college is hidden at doubled text." });
  const rowLinks = [...h.querySelectorAll("nav > a:not(.nav-cta)")].filter(vis);
  if (!rowLinks.length && !vis(h.querySelector(".nav-toggle summary"))) findings.push({ kind: "header-enlarged-unreachable", blocking: true, detail: "At doubled text the links are hidden and the menu button is not visible." });
  return { findings, state: [...h.classList].filter((c) => c.startsWith("hdr-")).join(" ") };
}

/** The program table at enlarged text (October 2026): stacked cards fit (nothing runs past a card)
 *  and no premium is split from its sign. Profiles only; the desktop table may scroll (the agreed
 *  fallback), so only the sign is judged there. */
function tableEnlargedProbe() {
  const findings = [];
  const sc = document.querySelector(".prof #programs .tw-table__scroll");
  if (!sc) return { findings };
  const t = sc.querySelector(".tw-table");
  const stacked = t && getComputedStyle(t.querySelector("thead")).display === "none";
  if (stacked) {
    const over = sc.scrollWidth - sc.clientWidth;
    if (over > 1) findings.push({ kind: "table-enlarged-card-overflow", blocking: true, detail: `At doubled text the program cards run ${over}px past their column.` });
    for (const tr of [...t.querySelectorAll("tbody tr")].slice(0, 30)) {
      const edge = tr.getBoundingClientRect().right;
      const past = [...tr.querySelectorAll("td, th, td *, th *")].find((e) => { const b = e.getBoundingClientRect(); return b.width && b.right > edge + 1; });
      if (past) { findings.push({ kind: "table-enlarged-value-cut", blocking: true, detail: `At doubled text "${(past.textContent || "").trim().slice(0, 24)}" runs past its card.` }); break; }
    }
  }
  const split = [...document.querySelectorAll(".tw-prem__val")].slice(0, 60).filter((v) => v.getClientRects().length > 1).length;
  if (split) findings.push({ kind: "table-enlarged-sign-split", blocking: true, detail: `At doubled text ${split} premium figure(s) break between the sign and the number.` });
  return { findings };
}

/** No page wider than the screen at enlarged text (October 2026): the FVT/GE association boxes, the
 *  Careers detail figures and article headings once widened 320px pages by 25 to 76px with doubled
 *  text. Content inside a deliberate horizontal scroller (a table wrapper, the section links) does
 *  not count; the document itself must fit. */
function pageEnlargedProbe() {
  const vw = document.documentElement.clientWidth;
  const over = document.documentElement.scrollWidth - vw;
  if (over <= 1) return { findings: [] };
  const inScroller = (n) => { for (let e = n; e && e !== document.body; e = e.parentElement) { const o = getComputedStyle(e).overflowX; if (o === "auto" || o === "scroll" || o === "hidden") return true; } return false; };
  let src = "";
  const tw = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  for (let n; (n = tw.nextNode());) {
    if (!n.textContent.trim() || inScroller(n.parentElement)) continue;
    const r = document.createRange(); r.selectNodeContents(n); const b = r.getBoundingClientRect();
    if (b.width && b.right > vw + 1) { src = ` First text past the edge: "${n.textContent.trim().slice(0, 40)}" in ${n.parentElement.tagName.toLowerCase()}.${(n.parentElement.getAttribute("class") || "").split(" ")[0]}.`; break; }
  }
  return { findings: [{ kind: "page-enlarged-overflow", blocking: true, detail: `At doubled text the page is ${over}px wider than the ${vw}px screen.${src}` }] };
}

/** Text stays inside the box it is drawn in (October 2026). At 200% text on a 320px phone the High
 *  Schools lookup's result cards let "INTERNATIONAL" run 5px past the card's border while the page
 *  itself still fitted, so the document-width checks above passed. A box here is any element that
 *  draws both a left and a right border (cards, labels, framed panels); text inside a deliberate
 *  scroller is skipped, as above. Reports the first few boxes, each once. */
function boxedTextProbe() {
  const scrolls = (e) => { const o = getComputedStyle(e).overflowX; return o === "auto" || o === "scroll" || o === "hidden"; };
  const inScroller = (n, stop) => { for (let e = n; e && e !== stop; e = e.parentElement) if (scrolls(e)) return true; return false; };
  const findings = [];
  for (const box of document.querySelectorAll("body *")) {
    if (findings.length >= 5) break;
    const cs = getComputedStyle(box);
    const bl = parseFloat(cs.borderLeftWidth), br = parseFloat(cs.borderRightWidth);
    if (!(bl > 0 && br > 0) || cs.borderLeftStyle === "none" || cs.borderRightStyle === "none") continue;
    if (cs.display === "inline" || cs.display === "none" || scrolls(box)) continue;
    const r = box.getBoundingClientRect();
    if (!r.width || !r.height) continue;
    const left = r.left + bl, right = r.right - br;
    const tw = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
    for (let n; (n = tw.nextNode());) {
      if (!n.textContent.trim() || inScroller(n.parentElement, box)) continue;
      const range = document.createRange(); range.selectNodeContents(n);
      const past = Math.max(0, ...[...range.getClientRects()].filter((q) => q.width).map((q) => Math.max(q.right - right, left - q.left)));
      if (past > 1) {
        const cls = (box.getAttribute("class") || "").split(" ")[0];
        findings.push({ kind: "text-past-box", blocking: true, detail: `At doubled text "${n.textContent.trim().slice(0, 40)}" runs ${Math.round(past)}px past the border of ${box.tagName.toLowerCase()}${cls ? "." + cls : ""}.` });
        break;
      }
    }
  }
  return { findings };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { probe, focusState, liveText, doubleText, headerProbe, tableEnlargedProbe, pageEnlargedProbe, boxedTextProbe, WIDTHS, ROUTES };
}
