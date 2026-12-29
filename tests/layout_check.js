#!/usr/bin/env node
/* The layout and interaction check: decision B.
 *
 *   node tests/layout_check.js              against the built site/ directory
 *   node tests/layout_check.js --live       against https://truewise.dev
 *   node tests/layout_check.js --url X      against any base URL, for a preview deploy
 *   node tests/layout_check.js --open       leave the browser visible
 *   node tests/layout_check.js --perf       also time each route (5 cold runs, adds minutes)
 *   node tests/layout_check.js --perf --record-baseline   write tests/perf_baseline.json
 *
 * Six routes at four widths, plus the interactions the static probe cannot trigger itself. Writes
 * screenshots, a JSON result and a markdown report to layout-check-<stamp>/, and exits non-zero on
 * a blocking finding.
 *
 * WHY IT EXISTS. Three rounds of browser review on work whose tests were green found seven defects.
 * The suite could not have found any of them: jsdom has no layout engine, so every rectangle it
 * reports is zero, and two of my own assertions passed while agreeing with a bug. Everything about
 * geometry, overflow and post-interaction focus was simply outside what the tests could observe.
 *
 * WHAT IT REFUSES TO DO. It will not report a pass it has not earned. If the browser is missing, if
 * the server does not come up, or if it completes zero page-states, it exits non-zero and says so.
 * A check that returns green over nothing is the exact defect this release spent three weeks on:
 * the old monitor looked healthy for two months while accumulating nothing, and the reachability
 * probe drew a conclusion about a server it had never reached. A harness that cannot fail for the
 * right reason is decoration.
 */

"use strict";

const fs = require("fs");
const path = require("path");
const http = require("http");

const { probe, focusState, headerProbe, tableEnlargedProbe, pageEnlargedProbe, boxedTextProbe, WIDTHS, ROUTES } = require("./layout_probe.js");
const perf = require("./perf_probe.js");
const { makeShot } = require("./layout_shot.js");
const { ENLARGED_WIDTHS, enlargedPass } = require("./layout_enlarged.js");

const BASELINE = path.resolve(__dirname, "perf_baseline.json");

const ROOT = path.resolve(__dirname, "..");
const SITE = path.join(ROOT, "site");

const args = process.argv.slice(2);
const flag = (n) => args.includes(n);
const valueOf = (n) => { const i = args.indexOf(n); return i === -1 ? null : args[i + 1]; };

/* ---------------------------------------------------------------------------------------------
 * Preconditions, each with its own message. "Something went wrong" costs more time than it saves.
 * ------------------------------------------------------------------------------------------- */

let chromium, firefox;
try {
  ({ chromium, firefox } = require("playwright"));
} catch (_) {
  console.error(
    "playwright is not installed.\n\n" +
    "  npm install                      (installs from package.json)\n" +
    "  npx playwright install chromium firefox  (downloads the browsers)\n",
  );
  process.exit(2);
}

const MIME = {
  ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
  ".js": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8",
  ".png": "image/png", ".svg": "image/svg+xml", ".xml": "application/xml",
  ".woff2": "font/woff2", ".csv": "text/csv; charset=utf-8", ".txt": "text/plain; charset=utf-8",
};

/** Serve site/ the way Cloudflare does: a directory maps to its index.html. Without that, every
 *  route in ROUTES 404s and the run reports a clean sweep over six error pages. */
function serve(dir) {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      let p = decodeURIComponent(req.url.split("?")[0]);
      let file = path.join(dir, p);
      try {
        if (fs.existsSync(file) && fs.statSync(file).isDirectory()) file = path.join(file, "index.html");
        if (!fs.existsSync(file)) { res.writeHead(404); return res.end("not found"); }
        res.writeHead(200, { "content-type": MIME[path.extname(file)] || "application/octet-stream" });
        fs.createReadStream(file).pipe(res);
      } catch (e) {
        res.writeHead(500); res.end(String(e));
      }
    });
    server.listen(0, "127.0.0.1", () => resolve({ server, port: server.address().port }));
  });
}

/* ---------------------------------------------------------------------------------------------
 * The interactions. The probe measures; this drives.
 * ------------------------------------------------------------------------------------------- */

const tableState = () => {
  const el = document.querySelector(".tw-table__count");
  const tb = document.querySelector(".tw-table tbody");
  const st = document.querySelector(".tw-table__status");
  return {
    count: el ? el.textContent.trim().replace(/\s+/g, " ") : null,
    rows: tb ? tb.querySelectorAll("tr").length : null,
    status: st ? st.textContent.trim().replace(/\s+/g, " ") : "",
    hasReveal: !!document.querySelector(".tw-more, .tw-showall"),
  };
};

/* The Careers page is NOT a tw-table. It has its own cr-* markup, its own live region (#cr-live) and
 * its own Show-more, and it carries the same three obligations: the count must match the rows, the
 * change must be announced, and focus must land on content rather than <body>. The first real run
 * reported "no program table on this route" and skipped all of it, which read as clean. */
const careersState = () => {
  const c = document.getElementById("count");
  const live = document.getElementById("cr-live");
  const tb = document.querySelector("#list .cr-table tbody");
  return {
    count: c ? c.textContent.trim().replace(/\s+/g, " ") : null,
    rows: tb ? tb.querySelectorAll("tr").length : null,
    status: live ? live.textContent.trim().replace(/\s+/g, " ") : "",
    hasMore: !!document.getElementById("cr-more"),
  };
};

async function careersInteractions(page) {
  const findings = [];
  const steps = [];
  const before = await page.evaluate(careersState);
  if (before.rows == null) {
    return { findings: [{ kind: "careers-missing", blocking: true, detail:
      "Careers rendered no #list table, so its interactions could not be driven and nothing about " +
      "them was established." }], steps };
  }

  if (before.hasMore) {
    await page.evaluate(() => document.getElementById("cr-more").click());
    await page.waitForTimeout(900);
    const after = await page.evaluate(careersState);
    const focus = await page.evaluate(focusState);
    steps.push({ step: "show-more", before, after, focus });
    if (focus.onBody) {
      findings.push({ kind: "careers-focus", blocking: true, detail:
        "Show more on Careers left focus on <body> rather than the first revealed row." });
    }
    if (!after.status) {
      findings.push({ kind: "careers-silent", blocking: true, detail:
        "Show more on Careers changed the list and #cr-live stayed empty." });
    }
    const claimed = (after.count.match(/^Showing ([\d,]+) of/) || [])[1];
    if (claimed && +claimed.replace(/,/g, "") !== after.rows) {
      findings.push({ kind: "careers-count", blocking: true, detail:
        `Careers says "${after.count}" but rendered ${after.rows} rows.` });
    }
  }

  /* The announcement is checked against what the region said BEFORE the search, not merely against
   * emptiness. An empty region is silent; a region still holding the previous sentence is worse,
   * because it is a confident false statement. Careers shipped exactly that: reveal 50 rows, then
   * search, and the region kept reading "25 more shown. Showing 50 of 738" over a list of 13. */
  const preSearchStatus = (await page.evaluate(careersState)).status;
  await page.evaluate(() => {
    const q = document.getElementById("q");
    q.focus(); q.value = "nursing"; q.dispatchEvent(new Event("input", { bubbles: true }));
  });
  await page.waitForTimeout(900);
  const after = await page.evaluate(careersState);
  steps.push({ step: "search", typed: "nursing", preSearchStatus, after });

  const claimed = (after.count.match(/^(?:Showing )?([\d,]+)/) || [])[1];
  if (claimed && after.rows != null && +claimed.replace(/,/g, "") < after.rows) {
    findings.push({ kind: "careers-search-count", blocking: true, detail:
      `Careers search says "${after.count}" while rendering ${after.rows} rows.` });
  }
  if (!after.status) {
    findings.push({ kind: "careers-search-silent", blocking: true, detail:
      `Searching Careers changed the list to "${after.count}" and the live region is empty.` });
  } else if (after.status === preSearchStatus && preSearchStatus) {
    findings.push({ kind: "careers-search-stale", blocking: true, detail:
      `Searching Careers changed the list to "${after.count}" but the live region still reads ` +
      `"${after.status}", which is now false.` });
  }
  return { findings, steps };
}

/* The phone menu: open it, see its links, reach them by keyboard, follow one. It opened empty on
 * every page for weeks because a desktop-only run never opened it. */
async function menuInteractions(page) {
  const findings = [];
  const steps = [];
  const toggle = page.locator(".site-header .nav-toggle summary");
  if (!(await toggle.count()) || !(await toggle.isVisible())) {
    return { findings: [{ kind: "menu-missing", blocking: true,
      detail: "No visible menu button in the header at phone width, so the rest of the site is unreachable except by the logo." }], steps };
  }
  await toggle.click();
  const links = page.locator(".site-header .nav-toggle .menu a");
  const n = await links.count();
  let visible = 0;
  for (let i = 0; i < n; i++) if (await links.nth(i).isVisible()) visible++;
  steps.push({ step: "open-menu", links: n, visible });
  if (!n || visible !== n) {
    findings.push({ kind: "menu-empty", blocking: true,
      detail: `The menu opened with ${visible} of ${n} links visible.` });
    return { findings, steps };
  }
  await toggle.focus();
  await page.keyboard.press("Tab");
  const focused = await page.evaluate(() => !!document.activeElement.closest(".nav-toggle .menu"));
  steps.push({ step: "tab-into-menu", focused });
  if (!focused) findings.push({ kind: "menu-keyboard", blocking: true,
    detail: "Tab from the open menu button did not reach the first menu link." });
  const href = await links.first().getAttribute("href");
  await Promise.all([page.waitForLoadState("load").catch(() => {}), links.first().click()]);
  const path = await page.evaluate(() => location.pathname + location.hash);
  steps.push({ step: "follow-link", href, landed: path });
  if (!path.startsWith(href.split("#")[0])) findings.push({ kind: "menu-follow", blocking: true,
    detail: `Following the first menu link (${href}) landed on ${path}.` });
  await page.goBack({ waitUntil: "load" }).catch(() => {});
  return { findings, steps };
}

/* Compare carries schools in its URL, so the only thing to establish here is that they actually
 * arrived. If they did not, every "clean" at every width described an empty page. */
async function compareInteractions(page) {
  const state = await page.evaluate(() => ({
    schools: document.querySelectorAll("table thead th").length,
    hasTable: !!document.querySelector("table"),
    rows: document.querySelectorAll("table tbody tr").length,
  }));
  if (!state.hasTable || state.rows === 0) {
    return { findings: [{ kind: "compare-empty", blocking: true, detail:
      "Compare rendered no comparison table, so the stacked-card layout this route exists to " +
      "exercise was never on screen and the width results describe an empty page." }], steps: [] };
  }
  return { findings: [], steps: [{ step: "load-with-schools", ...state }] };
}

/* ---------------------------------------------------------------------------------------------
 * Timing. Several cold runs per route, median reported with its spread.
 *
 * Each run gets a FRESH context so the HTTP cache, the connection pool and the font cache all start
 * empty. Reusing one context makes run 2 onward measure a warm cache, the median then describes a
 * repeat visitor, and the number quietly stops answering the question it was asked.
 * ------------------------------------------------------------------------------------------- */

async function measureRoute(browser, base, route, log) {
  const runs = [];
  let selfTest = null;
  for (let i = 0; i < perf.CONDITIONS.runs; i++) {
    const ctx = await browser.newContext({
      viewport: perf.CONDITIONS.viewport,
      isMobile: true,
      hasTouch: true,
      deviceScaleFactor: 1,
    });
    const page = await ctx.newPage();
    await page.addInitScript(perf.installObservers);

    /* Throttling is applied through CDP, which is Chromium-only. If it is unavailable the run must
     * say the numbers are unthrottled rather than present them as if the conditions held. */
    let throttled = false;
    try {
      const cdp = await ctx.newCDPSession(page);
      await cdp.send("Network.enable");
      await cdp.send("Network.emulateNetworkConditions", perf.CONDITIONS.network);
      await cdp.send("Emulation.setCPUThrottlingRate", { rate: perf.CONDITIONS.cpuThrottlingRate });
      throttled = true;
    } catch (e) {
      log(`    throttling unavailable: ${String(e).split("\n")[0]}`);
    }

    try {
      await page.goto(base + route.path, { waitUntil: "load", timeout: 60000 });
      /* LCP is only final once the page stops producing candidates. Settle, then read. */
      await page.waitForTimeout(2500);
      const r = await page.evaluate(perf.readPerf);
      /* Prove the attribution on the first run of each route, after the real numbers are read so
       * the self-test's own shift cannot contaminate them. */
      if (i === 0) selfTest = await page.evaluate(perf.attributionSelfTest);
      runs.push({ ...r, throttled });
    } catch (e) {
      runs.push({ error: String(e).split("\n")[0], throttled });
    }
    await ctx.close();
  }

  const ok = runs.filter((r) => !r.error);
  const summary = {
    attribution: selfTest,
    runs: runs.length,
    completed: ok.length,
    throttled: ok.every((r) => r.throttled),
    worstShifts: ok.flatMap((r) => r.shifts || []).sort((a, b) => b.value - a.value).slice(0, 4),
    lcp: perf.summarise(ok.map((r) => r.lcp)),
    cls: perf.summarise(ok.map((r) => r.cls)),
    tbt: perf.summarise(ok.map((r) => r.tbt)),
    fcp: perf.summarise(ok.map((r) => r.fcp)),
    transferKB: perf.summarise(ok.map((r) => r.transferKB)),
    raw: runs,
  };
  return summary;
}

async function interactions(page, route, w) {
  /* At phone width every route also gets the menu check. It runs LAST, because it follows a link
   * and comes back, which would discard a prepared state (schools added, a blocked download). */
  const own = await interactionsFor(page, route, w);
  if (!(w && w.label === "390")) return own;
  const menu = await menuInteractions(page);
  const ownRan = !own.skipped;
  return {
    findings: [...(own.findings || []), ...menu.findings],
    steps: [...(ownRan ? own.steps || [] : []), ...menu.steps],
  };
}

async function interactionsFor(page, route, w) {
  if (route.check) return route.check(page, w);
  if (route.kind === "careers") return careersInteractions(page);
  if (route.kind === "compare") return compareInteractions(page);
  if (route.kind === "static" || !route.kind) return { skipped: "static route, no interactive table", findings: [], steps: [] };

  const out = [];
  const findings = [];
  const before = await page.evaluate(tableState);
  if (before.rows == null) {
    return { findings: [{ kind: "table-missing", blocking: true, detail:
      `${route.label} is declared a program-table route and rendered no .tw-table, so none of its ` +
      `interactions were driven.` }], steps: out };
  }

  /* 1. REVEAL. Three things must agree afterwards: the rows rendered, the count line, and what was
   *    announced. "Show all 489 programs" once rendered 160 while announcing 489, and the loudest
   *    of the three statements was the false one. */
  if (before.hasReveal) {
    const label = await page.evaluate(() => {
      const b = document.querySelector(".tw-showall") || document.querySelector(".tw-more");
      b.focus(); const t = b.textContent.trim(); b.click(); return t;
    });
    await page.waitForTimeout(2500);
    const after = await page.evaluate(tableState);
    const focus = await page.evaluate(focusState);
    out.push({ step: "reveal", label, before, after, focus });

    const claimed = (after.count.match(/[\d,]+/g) || []).map((n) => +n.replace(/,/g, ""));
    if (/^Showing /.test(after.count) && claimed[0] !== after.rows) {
      findings.push({ kind: "reveal-count", blocking: true, detail:
        `After "${label}" the table says "${after.count}" but rendered ${after.rows} rows.` });
    }
    if (focus.onBody) {
      findings.push({ kind: "reveal-focus", blocking: true, detail:
        `After "${label}" focus fell to <body>, so a keyboard reader is returned to the top of the ` +
        `document instead of to the rows that just appeared.` });
    }
    if (!after.status) {
      findings.push({ kind: "reveal-silent", blocking: true, detail:
        `After "${label}" the live region is empty, so the change was drawn and never announced.` });
    }
  }

  /* 2. SORT. The sort buttons carry no id, so focus restoration is keyed on data-tw-focus. A sort
   *    that drops focus to <body> is invisible to a screenshot and obvious to a keyboard user. */
  /*    Sort with the control a reader at this width actually has. On a phone the header row is
   *    removed and sorting moves to the visible "Sort by" select; the first version of this step
   *    clicked the hidden header button by script at 390, which no reader can do, and reported the
   *    focus loss that followed as a defect in the page. */
  const label = await page.evaluate(() => {
    const visible = (el) => !!el && el.getClientRects().length > 0 && getComputedStyle(el).visibility !== "hidden";
    const b = document.querySelector("button.tw-th__sort");
    const sel = document.querySelector("select.tw-sort__select");
    if (!b && !sel) return { none: true };
    if (visible(b)) { b.focus(); const t = b.textContent.trim(); b.click(); return { label: t }; }
    if (!visible(sel)) return { hidden: true };
    const opt = [...sel.options].find((o) => o.value);
    sel.focus(); sel.value = opt.value; sel.dispatchEvent(new Event("change", { bubbles: true }));
    return { label: opt.textContent.trim() + " (Sort by select)" };
  });
  if (label.hidden) {
    findings.push({ kind: "sort-unreachable", blocking: true, detail:
      "The table can be sorted, but no sort control is visible at this width." });
  } else if (!label.none) {
    await page.waitForTimeout(700);
    const focus = await page.evaluate(focusState);
    const aria = await page.evaluate(() =>
      [...document.querySelectorAll("th[aria-sort]")].map((t) => t.getAttribute("aria-sort")));
    out.push({ step: "sort", label: label.label, focus, ariaSort: aria });
    if (focus.onBody) {
      findings.push({ kind: "sort-focus", blocking: true, detail:
        `Sorting by "${label.label}" dropped focus to <body>.` });
    }
    if (!aria.some((v) => v === "ascending" || v === "descending")) {
      findings.push({ kind: "sort-aria", blocking: true, detail:
        `Sorting by "${label.label}" left every th aria-sort at "none", so the sorted column is not ` +
        `announced.` });
    }
  }

  /* 3. SEARCH. The caret check is the one that matters. The focus hint used to be taken when the
   *    tail fetch STARTED rather than immediately before the render, so a reader who typed
   *    "History" got the caret restored to position 0 and the next keystroke produced "xHistory". */
  const hasSearch = await page.evaluate(() => !!document.querySelector('[data-tw-focus="q"]'));
  if (hasSearch) {
    await page.evaluate(() => {
      const q = document.querySelector('[data-tw-focus="q"]');
      q.focus(); q.value = "nursing"; q.dispatchEvent(new Event("input", { bubbles: true }));
    });
    await page.waitForTimeout(2500);
    const after = await page.evaluate(tableState);
    const focus = await page.evaluate(focusState);
    out.push({ step: "search", typed: "nursing", after, focus });

    if (focus.key !== "q") {
      findings.push({ kind: "search-focus", blocking: true, detail:
        `After typing, focus is on ${focus.selector} rather than the search field.` });
    } else if (focus.caret !== "nursing".length) {
      findings.push({ kind: "search-caret", blocking: true, detail:
        `The caret was restored to ${focus.caret} instead of ${"nursing".length}, so the next ` +
        `keystroke would land in the middle of what the reader typed.` });
    }
    if (!after.status) {
      findings.push({ kind: "search-silent", blocking: true, detail:
        `The result count changed to "${after.count}" and the live region is empty. The filters ` +
        `announce and search does not, which is how the failed-load disclosure was erased.` });
    }
    const m = (after.count.match(/^([\d,]+) of/) || [])[1];
    if (m && +m.replace(/,/g, "") !== after.rows) {
      findings.push({ kind: "search-count", blocking: true, detail:
        `Search says "${after.count}" but rendered ${after.rows} rows.` });
    }
  }

  return { findings, steps: out };
}

/* ------------------------------------------------------------------------------------------- */

function markdown(result) {
  const L = [];
  L.push(`# Layout and interaction check, ${result.startedAt}`);
  L.push("");
  L.push(`Base: \`${result.base}\`. ${result.states} page-states across ` +
         `${result.routes.length} routes and ${WIDTHS.length} widths.`);
  L.push("");
  L.push(result.blocking === 0
    ? `**No blocking findings.** ${result.advisory} advisory.`
    : `**${result.blocking} blocking findings.** ${result.advisory} advisory.`);
  L.push("");
  L.push("| Route | " + WIDTHS.map((w) => w.label).join(" | ") + " | Enlarged text | Interactions |");
  L.push("|---" .repeat(WIDTHS.length + 3) + "|");
  for (const r of result.routes) {
    const cells = WIDTHS.map((w) => {
      const s = r.widths[w.label];
      if (!s) return "not run";
      const b = s.findings.filter((f) => f.blocking).length;
      const a = s.findings.length - b;
      return b ? `**${b} blocking**` : a ? `${a} advisory` : "clean";
    });
    /* One cell per width that drove interactions. "n/a" rather than a blank or the word clean: a
     * route whose interactions were never driven has established nothing about them. */
    const icell = Object.entries(r.interactions).map(([wl, ix]) => `${wl}: ` + (
      ix.skipped ? `n/a, ${ix.skipped}`
      : ix.findings.length ? `**${ix.findings.length} blocking**`
      : ix.steps.length ? `${ix.steps.map((s) => s.step).join(", ")}: clean`
      : "**none driven**")).join("; ") || "**none driven**";
    /* Enlarged text: every enlarged width, by name, so a width outside WIDTHS is never "not run" by
     * omission; a route the pass did not reach says so rather than reading as clean. */
    const ecell = r.enlarged
      ? Object.entries(r.enlarged).map(([wl, fs]) => {
        const b = fs.filter((f) => f.blocking).length;
        return `${wl}: ${b ? `**${b} blocking**` : "clean"}`;
      }).join("; ")
      : "**not run**";
    L.push(`| ${r.label} | ${cells.join(" | ")} | ${ecell} | ${icell} |`);
  }
  L.push("");

  const all = [];
  for (const r of result.routes) {
    for (const w of WIDTHS) {
      const s = r.widths[w.label];
      if (s) for (const f of s.findings) all.push({ where: `${r.label} @ ${w.label}`, ...f });
    }
    for (const [wl, ix] of Object.entries(r.interactions)) {
      for (const f of ix.findings || []) all.push({ where: `${r.label} (interaction @ ${wl})`, ...f });
    }
    for (const [wl, fs] of Object.entries(r.enlarged || {})) {
      for (const f of fs) all.push({ where: `${r.label} (enlarged text @ ${wl})`, ...f });
    }
    if (r.perf) {
      for (const f of (r.perf.regressions || [])) all.push({ where: `${r.label} (timing)`, ...f });
      for (const f of (r.perf.clsFindings || [])) all.push({ where: `${r.label} (timing)`, ...f });
    }
  }
  if (all.length) {
    L.push("## Findings");
    L.push("");
    for (const f of all.filter((x) => x.blocking)) L.push(`- **${f.where}** ${f.kind}: ${f.detail}`);
    for (const f of all.filter((x) => !x.blocking)) L.push(`- ${f.where} ${f.kind}: ${f.detail}`);
    L.push("");
  }
  const timed = result.routes.filter((r) => r.perf);
  if (timed.length) {
    const unthrottled = timed.filter((r) => !r.perf.throttled);
    L.push("## Timing");
    L.push("");
    L.push(`${perf.CONDITIONS.runs} cold runs per route at ${perf.CONDITIONS.viewport.width}px, ` +
           `CPU throttled ${perf.CONDITIONS.cpuThrottlingRate}x, network 1.6 Mbps / 150ms. Median ` +
           `first, range in brackets.`);
    L.push("");
    L.push("| Route | LCP ms | CLS | TBT ms | FCP ms | Transfer KB |");
    L.push("|---|---|---|---|---|---|");
    const cell = (s) => (s.median == null ? "not reported" : `${s.median} (${s.min}-${s.max})`);
    for (const r of timed) {
      L.push(`| ${r.label} | ${cell(r.perf.lcp)} | ${cell(r.perf.cls)} | ${cell(r.perf.tbt)} | ` +
             `${cell(r.perf.fcp)} | ${cell(r.perf.transferKB)} |`);
    }
    L.push("");
    /* The shift attribution, printed next to the number that caused the worry. A CLS total with no
     * named element sends the reader hunting, and layout shift only appears under throttling, so the
     * hunt usually fails on a fast browser and the number gets dismissed. */
    const shifty = timed.filter((r) => (r.perf.worstShifts || []).length &&
                                       r.perf.cls.median > perf.CLS_GOOD);
    if (shifty.length) {
      L.push("### What moved");
      L.push("");
      L.push("Layout shift appears on a slow connection and vanishes on a fast one, so these are");
      L.push("recorded during the throttled run rather than left for someone to reproduce by hand.");
      L.push("");
      for (const r of shifty) {
        const at = r.perf.attribution;
        const trust = !at ? " — attribution self-test did not run"
          : at.attributed ? ""
          : " — **attribution UNRELIABLE on this route**: a forced 320px shift at the top of the "
            + "viewport produced no attributed entry, so the element names below are not evidence";
        L.push(`**${r.label}** (CLS ${r.perf.cls.median})${trust}`);
        L.push("");
        for (const s of r.perf.worstShifts) {
          L.push(`- \`${s.value}\` at ${s.at}ms: ${s.sources.join("; ") || "(no source recorded)"}`);
        }
        L.push("");
      }
    }

    L.push("**LCP and TBT are recorded, not graded.** Nothing here is compared to the 2.5s Core Web");
    L.push("Vitals threshold. That threshold matters where Google has field data, and the Chrome UX");
    L.push("Report has none for this origin on either device type, so it currently decides nothing.");
    L.push("The margin it was meant to settle was 3ms, and the range in each bracket above shows how");
    L.push("much larger ordinary run-to-run variance is than that.");
    L.push("");
    L.push(`A finding is raised only when a median moves past the recorded baseline by more than ` +
           `${Math.round((perf.REGRESSION.lcp.factor - 1) * 100)}% AND at least ` +
           `${perf.REGRESSION.lcp.floor}ms for LCP, which is the size of change that means someone ` +
           `shipped something heavy rather than that the machine was busy.`);
    L.push("");
    L.push(`**CLS is different, and does get an absolute threshold**: over ${perf.CLS_GOOD} is ` +
           `advisory, over ${perf.CLS_POOR} is blocking. The LCP argument does not transfer. That ` +
           `was a 3ms margin inside a 100ms spread; layout shift here was measured at 0.345 against ` +
           `a 0.1 target with four of six routes at exactly 0, so the margin is wide and the ` +
           `measurement is quiet. It is also not a proxy for a ranking signal: it is content moving ` +
           `under someone's finger as they reach for it, which is a defect whether or not Google is ` +
           `watching.`);
    if (!result.baseline) {
      L.push("");
      L.push("**No baseline was recorded when this ran**, so nothing above was compared to anything." +
             " Write one with `--perf --record-baseline`.");
    }
    if (unthrottled.length) {
      L.push("");
      L.push("**Throttling did not apply on " + unthrottled.map((r) => r.label).join(", ") +
             "**, so those timings describe this machine at full speed and are not comparable to " +
             "the rest.");
    }
    L.push("");
  }

  L.push("## What this run did NOT check");
  L.push("");
  L.push("Colour contrast (that is `tests/test_contrast.py`, which recomputes WCAG ratios from the");
  L.push("palette), screen-reader output as actually spoken, and anything on a route outside the " +
    ROUTES.length);
  L.push("above. Only these page-states were measured, and a clean result says nothing about the");
  L.push("other 6,542 pages.");
  L.push("");
  const skipped = result.routes.filter((r) => Object.values(r.interactions).some((ix) => ix.skipped));
  if (skipped.length) {
    L.push("Some interactions were not driven on " +
      skipped.map((r) => `**${r.label}** (${Object.values(r.interactions).find((ix) => ix.skipped).skipped})`).join(", ") +
      ". Those routes are measured for layout only; nothing about their behaviour is established here.");
  }
  return L.join("\n");
}

async function main() {
  const live = flag("--live");
  const custom = valueOf("--url");
  let server = null, base;

  if (custom) base = custom.replace(/\/$/, "");
  else if (live) base = "https://truewise.dev";
  else {
    if (!fs.existsSync(path.join(SITE, "index.html"))) {
      console.error(`No built site at ${SITE}. Run \`make site\` or \`./preview-build.sh\` first, ` +
                    `or pass --live to check production.`);
      process.exit(2);
    }
    const s = await serve(SITE);
    server = s.server;
    base = `http://127.0.0.1:${s.port}`;
  }

  const stamp = new Date().toISOString().replace(/[:.]/g, "-").slice(0, 19);
  const outDir = path.join(ROOT, `layout-check-${stamp}`);
  fs.mkdirSync(path.join(outDir, "screenshots"), { recursive: true });
  const shot = makeShot(outDir);

  /* Load the recorded baseline BEFORE the run, so a regression is measured against something that
   * was written down rather than against whatever this run happens to produce. */
  let baseline = null;
  if (flag("--perf") && fs.existsSync(BASELINE)) {
    try {
      baseline = JSON.parse(fs.readFileSync(BASELINE, "utf8")).routes || null;
    } catch (e) {
      console.error(`perf_baseline.json could not be read (${e.message}); timings will be recorded ` +
                    `and nothing will be called a regression.`);
    }
  }

  let browser, enlargedBrowser;
  // The enlarged-text pass zooms in the browser itself (see below), so its "doubling" step is empty.
  const nativeZoom = function nativeZoom() {};
  try {
    browser = await chromium.launch({ headless: !flag("--open") });
    enlargedBrowser = await firefox.launch({
      headless: !flag("--open"),
      firefoxUserPrefs: { "ui.textScaleFactor": 200, "browser.display.os-zoom-behavior": 2 },
    });
  } catch (e) {
    /* The npm package installs without the browser binary, so this is the normal first-run state
     * rather than a broken machine. Say which command fixes it instead of printing a stack. */
    if (server) server.close();
    console.error(
      "Chromium or Firefox could not start, so NOTHING was checked. This is not a pass.\n\n" +
      "  npx playwright install chromium firefox\n\n" +
      `Underlying error: ${String(e).split("\n")[0]}`,
    );
    process.exit(2);
  }
  const result = {
    startedAt: new Date().toISOString(), base, states: 0, blocking: 0, advisory: 0, routes: [],
    baseline,
  };

  try {
    for (const route of ROUTES) {
      const entry = { label: route.label, path: route.path, widths: {}, interactions: {} };
      for (const w of WIDTHS) {
        const ctx = await browser.newContext({
          viewport: { width: w.width, height: w.height },
          deviceScaleFactor: 1,
          isMobile: w.mobile,
          hasTouch: w.mobile,
        });
        /* Only the site under test is fetched. The pages also load Cloudflare's analytics beacon from
         * another host, and when that host was slow the whole run timed out on the homepage before
         * measuring anything. A third party's latency is not a finding about this site. */
        const siteHost = new URL(base).host;
        await ctx.route("**/*", (r) =>
          new URL(r.request().url()).host === siteHost ? r.continue() : r.abort());
        const page = await ctx.newPage();
        const url = base + route.path;
        /* setup runs before navigation (for example, blocking a data file to reach a failure state);
         * prepare runs after load and before measuring (for example, adding schools to a comparison),
         * so the page is measured in the state a reader actually reaches, not only as first served. */
        if (route.setup) await route.setup(page);
        /* A page that never settles is a finding about that page and width, not a reason to abandon
         * the other routes. One timeout used to throw out of the loop and end the run with nothing
         * measured. */
        let resp;
        try {
          try {
            resp = await page.goto(url, { waitUntil: "networkidle", timeout: 30000 });
          } catch (first) {
            /* One retry. A single stalled request once timed out Penn State at desktop while the
             * same page passed at the other three widths in the same run; without a retry that
             * stall would block a deploy. A page that genuinely hangs fails twice and is reported. */
            console.log(`  retrying ${route.label} @ ${w.label} after: ${String(first).split("\n")[0]}`);
            resp = await page.goto(url, { waitUntil: "networkidle", timeout: 30000 });
          }
        } catch (e) {
          entry.widths[w.label] = { findings: [{ kind: "load-timeout", blocking: true,
            detail: `${url} did not finish loading: ${String(e).split("\n")[0]}` }] };
          result.blocking++;
          await ctx.close();
          continue;
        }

        /* A 404 that gets measured and reported as clean is worse than a crash. */
        if (resp && resp.status() >= 400) {
          entry.widths[w.label] = { findings: [{ kind: "http", blocking: true,
            detail: `${url} returned ${resp.status()}, so nothing on this route was measured.` }] };
          result.blocking++;
          await ctx.close();
          continue;
        }

        let prepared = null;
        if (route.prepare && !(resp && resp.status() >= 400)) {
          try { prepared = await route.prepare(page); }
          catch (e) { prepared = { error: String(e).split("\n")[0] }; }
        }
        if (prepared && prepared.error) {
          entry.widths[w.label] = { findings: [{ kind: "prepare-failed", blocking: true,
            detail: `Could not reach the state this route measures: ${prepared.error}` }] };
          result.blocking++;
          await ctx.close();
          continue;
        }
        const r = await page.evaluate(probe, { intendedWidth: w.width });
        /* The probe refuses to measure a zero-width viewport. If that happens under Playwright the
         * viewport was not applied, which invalidates the whole state rather than the page. */
        if (r.inconclusive) {
          entry.widths[w.label] = { findings: [{ kind: "inconclusive", blocking: true,
            detail: `${r.detail} Expected ${w.width}px.` }] };
          result.blocking++;
          await ctx.close();
          continue;
        }
        await shot(page, `${route.label}-${w.label}.png`, r.findings);
        entry.widths[w.label] = r;
        result.states++;
        result.blocking += r.findings.filter((f) => f.blocking).length;
        result.advisory += r.findings.filter((f) => !f.blocking).length;

        /* Interactions run at 390 as well as desktop. Phone controls are not the desktop controls at
         * a smaller size: the menu, the stacked cards and the switchers only exist at phone width, and
         * a desktop-only run passed while the mobile menu opened empty on every page. */
        if (w.label === "desktop" || w.label === "390") {
          const got = await interactions(page, route, w);
          entry.interactions[w.label] = got;
          result.blocking += (got.findings || []).length;
          const before = r.findings.length;
          await shot(page, `${route.label}-${w.label}-after-interaction.png`, r.findings);
          result.advisory += r.findings.length - before;
        }
        await ctx.close();
      }
      /* Enlarged text: each route loaded fresh at each enlarged width at 200% text, judged by the
       * probes (blocking). A load that fails, returns an error status, or never renders the header or
       * the route's own ready selectors is itself a blocking finding (tests/layout_enlarged.js). */
      entry.enlarged = {};
      for (const ew of ENLARGED_WIDTHS) {
        // Firefox with native text-only zoom at 200%: layout rules (container queries, responsive
        // sizes) apply before the zoom, as for a reader. Chromium has no text-only zoom, and pinning
        // every element's size (doubleText) blocks exactly those rules. Firefox has no isMobile.
        const ectx = await enlargedBrowser.newContext({ viewport: { width: ew.width, height: ew.height }, deviceScaleFactor: 1 });
        const ehost = new URL(base).host; // only the site under test is fetched, as above
        await ectx.route("**/*", (r) => new URL(r.request().url()).host === ehost ? r.continue() : r.abort());
        const epage = await ectx.newPage();
        const found = await enlargedPass(epage, base + route.path, { probes: [headerProbe, tableEnlargedProbe, pageEnlargedProbe, boxedTextProbe], ready: route.enlargedReady || [], prepare: route.enlargedPrepare || null, doubleText: nativeZoom });
        // Kept apart from entry.widths: the report lists them under their own heading and column, so
        // a finding at a width outside WIDTHS (769, 1280) is never hidden from the reader.
        entry.enlarged[ew.label] = found;
        result.blocking += found.filter((f) => f.blocking).length;
        await ectx.close();
      }
      if (flag("--perf")) {
        entry.perf = await measureRoute(browser, base, route, (m) => console.log(m));
        /* Two independent judgements. Regression is 'worse than it was'; the CLS threshold is
         * 'bad regardless of what it was', which a baseline comparison can never say, because a
         * baseline recorded on a bad day makes that day the standard. */
        const r = perf.regressions(route.label, entry.perf, (result.baseline || {})[route.label]);
        const c = perf.clsFindings(route.label, entry.perf);
        entry.perf.regressions = r;
        entry.perf.clsFindings = c;
        result.blocking += r.length + c.filter((f) => f.blocking).length;
        result.advisory += c.filter((f) => !f.blocking).length;
      }

      result.routes.push(entry);
      /* Interaction findings count too. The first extended run printed "ok" beside two routes whose
       * only blocking findings came from interactions, while the total said 2 blocking. */
      const b = Object.values(entry.widths).reduce(
        (n, s) => n + s.findings.filter((f) => f.blocking).length, 0)
        + Object.values(entry.interactions).reduce((n, ix) => n + (ix.findings || []).length, 0)
        // Enlarged-text findings count too: without them a route printed "ok" while its 320px
        // enlarged pass was blocking the deploy (October 2026).
        + Object.values(entry.enlarged || {}).reduce((n, fs) => n + fs.filter((f) => f.blocking).length, 0);
      const t = entry.perf
        ? `  LCP ${entry.perf.lcp.median}ms (${entry.perf.lcp.min}-${entry.perf.lcp.max}), ` +
          `CLS ${entry.perf.cls.median}, TBT ${entry.perf.tbt.median}ms`
        : "";
      console.log(`${b ? "FAIL" : "ok  "}  ${route.label}${t}`);
    }
  } finally {
    await browser.close();
    await enlargedBrowser.close();
    if (server) server.close();
  }

  /* The refusal to claim a pass over nothing. */
  const expected = ROUTES.length * WIDTHS.length;
  if (result.states === 0) {
    console.error("\nINCONCLUSIVE: zero page-states were measured. This is not a pass.");
    process.exit(2);
  }

  fs.writeFileSync(path.join(outDir, "result.json"), JSON.stringify(result, null, 2));
  fs.writeFileSync(path.join(outDir, "report.md"), markdown(result));

  /* Recording a baseline is an explicit act, never a side effect of a run. If every run rewrote it,
   * a slow drift would move the baseline along with it and the comparison would always pass: the
   * check would be measuring itself. */
  if (flag("--perf") && flag("--record-baseline")) {
    const routes = {};
    for (const r of result.routes) {
      if (!r.perf) continue;
      routes[r.label] = {
        lcp: r.perf.lcp, cls: r.perf.cls, tbt: r.perf.tbt,
        fcp: r.perf.fcp, transferKB: r.perf.transferKB,
        throttled: r.perf.throttled,
      };
    }
    const unthrottled = Object.values(routes).filter((r) => !r.throttled);
    if (unthrottled.length) {
      console.error(`\nRefusing to record a baseline: throttling did not apply on ` +
                    `${unthrottled.length} route(s), so these numbers describe an unthrottled ` +
                    `machine and nothing could be honestly compared against them later.`);
      process.exit(2);
    }
    fs.writeFileSync(BASELINE, JSON.stringify({
      recordedAt: new Date().toISOString(),
      base, conditions: perf.CONDITIONS,
      note: "Recorded on one machine under fixed throttling. Comparable only to runs from the " +
            "same machine under the same conditions. Not a Core Web Vitals verdict.",
      routes,
    }, null, 2));
    console.log(`\nBaseline written to ${path.relative(ROOT, BASELINE)} for ` +
                `${Object.keys(routes).length} routes.`);
  }

  console.log(`\n${result.states} of ${expected} page-states measured.`);
  console.log(`${result.blocking} blocking, ${result.advisory} advisory.`);
  console.log(`Report: ${path.relative(ROOT, outDir)}/report.md`);

  if (result.states < expected) {
    console.error(`\nINCONCLUSIVE: ${expected - result.states} page-states did not run.`);
    process.exit(2);
  }
  process.exit(result.blocking ? 1 : 0);
}

main().catch((e) => { console.error(e); process.exit(2); });
