// Headless smoke test for site/compare/index.html against the real generated schools.json.
// Runs the page's actual JS in a minimal DOM stub and asserts rendered cells match the data.
// Usage: node tests/compare_smoke.js   (requires site/value-check/data/schools.json to exist)
const fs = require("fs");

const html = fs.readFileSync("site/compare/index.html", "utf8");

// Take the page's APPLICATION script, not merely the first inline block on the page.
//
// This used to be `html.match(/<script>...`, which grabs whichever inline script appears first. The
// moment a second one was added above it (a two-line layout-shift reservation that has to run before
// #cmp paints) the test silently evaluated that instead, and then died on `add is not defined`: an
// error about the page's code, raised because the test had loaded the wrong code. Nothing about the
// application had changed.
//
// The largest inline block is the application by a wide margin, and a length comparison cannot be
// fooled by document order the way an index can.
const inline = Array.from(html.matchAll(/<script(?![^>]*\ssrc=)[^>]*>([\s\S]*?)<\/script>/g))
  .map((m) => m[1]);
if (!inline.length) throw new Error("site/compare/index.html has no inline script to run");
const js = inline.reduce((a, b) => (b.length > a.length ? b : a));
if (!/function render|const render|renderCompare/.test(js)) {
  throw new Error(
    "the largest inline script does not look like the compare application; refusing to assert " +
    "against whatever this is rather than reporting a pass over the wrong code",
  );
}
const data = JSON.parse(fs.readFileSync("site/value-check/data/schools.json", "utf8")).schools;
// The published slug map: the page links every college's name through it.
const SLUG_MAP = JSON.parse(fs.readFileSync("site/college/slug-map.json", "utf8"));

const mk = () => ({
  innerHTML: "",
  value: "",
  textContent: "",
  style: {},
  addEventListener() {},
  querySelectorAll: () => [],
  querySelector: () => null,
  focus() {},
});
const els = {
  q: mk(),
  results: mk(),
  cmp: mk(),
  live: mk(),
  "income-row": mk(),
  income: Object.assign(mk(), { value: "-1" }),
  // The selected-college labels and the controls around the search (Prototype I).
  picks: mk(),
  "add-box": mk(),
  "add-label": mk(),
  full: mk(),
  examples: mk(),
};
global.document = { getElementById: (id) => els[id] || mk() };
global.window = { addEventListener() {} };
// The shared alias/search module both pickers load; inject it as the page would.
global.TWSearch = require("../site/assets/college-search.js");
// Record what the page does to history. Adding a school must PUSH, so each addition is a real
// navigation that analytics can see and the back button can undo; removing must REPLACE, or back
// would silently re-add a school someone just dismissed.
const HISTORY = [];
global.location = { search: "", pathname: "/compare/" };
const applyUrl = (url) => {
  const i = url.indexOf("?");
  global.location.search = i === -1 ? "" : url.slice(i);
};
global.history = {
  pushState(_s, _t, url) {
    HISTORY.push(["push", url]);
    applyUrl(url);
  },
  replaceState(_s, _t, url) {
    HISTORY.push(["replace", url]);
    applyUrl(url);
  },
};
// Each URL gets its own file, as the server would serve it.
global.fetch = async (url) =>
  String(url).includes("/college/slug-map.json")
    ? { ok: true, json: async () => SLUG_MAP }
    : { ok: true, json: async () => ({ schools: data }) };
global.setTimeout = (f) => f();
global.clearTimeout = () => {};
// Real enough to read back what the page just wrote, which is what applyFromUrl() parses.
global.URLSearchParams = class {
  constructor(qs) {
    this.p = new Map(
      String(qs || "")
        .replace(/^\?/, "")
        .split("&")
        .filter(Boolean)
        .map((kv) => kv.split("=").map(decodeURIComponent)),
    );
  }
  get(k) {
    return this.p.has(k) ? this.p.get(k) : null;
  }
};

eval(js);

const txt = () => els.cmp.innerHTML.replace(/<[^>]*>/g, "|").replace(/\|+/g, "|");
let fails = 0;
const ck = (name, cond) => {
  console.log((cond ? "PASS  " : "FAIL  ") + name);
  if (!cond) fails++;
};

(async () => {
  await add("223232"); // Baylor University
  await add("110538"); // California State University-Chico
  let o = txt();
  // Undergraduate programs, as each profile and Value Check count them; expected values come from
  // the data, so a refresh changes both sides together.
  const ugLine = (u) => {
    const s = data.find((x) => x.unitid === u), d = s.n_ug_pass + s.n_ug_fail;
    return { pct: Math.round((100 * s.n_ug_pass) / d), d, total: s.n_ug_programs, fail: s.n_ug_fail };
  };
  for (const [u, name] of [["223232", "Baylor"], ["110538", "Chico"]]) {
    const e = ugLine(u);
    ck(`${name}: ${e.pct}% of ${e.d} assessed, ${e.d} of ${e.total} could be assessed`,
      o.includes(`${e.pct}% |of ${e.d} assessed`) && o.includes(`|${e.d} of ${e.total}|`));
  }
  ck("Baylor on the November 2026 data: 98% of 52 assessed (99% of 69 counting graduate programs)", o.includes("98% |of 52 assessed"));
  ck("no pass-rate colouring", !/class="(good|bad)"/.test(els.cmp.innerHTML));
  ck("net price averages 44,441 and 14,157", o.includes("$44,441") && o.includes("$14,157"));
  ck("state thresholds 33,516 and 36,661", o.includes("$33,516") && o.includes("$36,661"));
  ck("Pell 16% and 46%", o.includes("16%") && o.includes("46%"));
  ck("completion 82% and 60%", o.includes("82%") && o.includes("60%"));
  ck("enrollment 14,785 and 13,631", o.includes("14,785") && o.includes("13,631"));
  ck("links to pre-rendered college page", /href="\/college\/baylor-university\//.test(els.cmp.innerHTML));

  els.income.value = "0"; // Under $30k
  render();
  o = txt();
  ck("income selector reprices to under-30k (45,498 / 9,227)", o.includes("$45,498") && o.includes("$9,227"));
  ck("row label switches to per-income", o.includes("Net price at this income"));
  els.income.value = "-1";
  render();

  // The selected colleges' labels carry the only Remove controls, one per college, so the count
  // of them is the observable proxy for the internal picked[] list.
  const cols = () =>
    new Set(
      Array.from(els.picks.innerHTML.matchAll(/data-rm="([^"]+)"/g), (m) => m[1]),
    ).size;
  ck("Remove is not inside the comparison", !els.cmp.innerHTML.includes("data-rm"));

  ck("duplicate add is ignored", (await add("223232"), cols() === 2));

  const others = data.filter((s) => s.n_pass + s.n_fail > 5 && s.unitid !== "223232" && s.unitid !== "110538");
  for (const s of others.slice(0, 5)) await add(s.unitid);
  ck("maximum of 4 schools enforced", cols() === 4);

  remove("223232");
  ck("remove works", cols() === 3);

  const thin = data.find((s) => !s.net_price && s.n_pass + s.n_fail >= 1);
  if (thin) {
    await add(thin.unitid);
    ck("school without net price shows 'not published'", txt().includes("not published"));
  }

  // No state benchmark: no program there can be assessed, and the page must give that reason rather
  // than a share, a zero or a claim that nothing was published.
  const noBench = data.find((s) => s.threshold == null && s.n_ug_programs > 1);
  global.location.search = `?schools=${noBench.unitid}`;
  await applyFromUrl();
  const nb = txt();
  ck(
    `no benchmark: 0 of ${noBench.n_ug_programs}, and the reason`,
    nb.includes(`0 of ${noBench.n_ug_programs}| |none could be assessed: no state benchmark`) &&
      nb.includes("no state benchmark") && !nb.includes("could be assessed;"),
  );
  // Row by row: "Hidden gem" can read "not assessed" too, so counting the words is not enough.
  for (const label of ["Above the high-school line", "Below the high-school line"]) {
    ck(`no benchmark: "${label}" reads not assessed`, nb.includes(`|${label}|not assessed|`));
  }
  global.location.search = "?schools=110538";
  await applyFromUrl();

  // Escaping, observed: a school name containing "&" must render as "&amp;", not raw.
  const amp = data.find((s) => (s.name || "").includes("&") && s.n_pass + s.n_fail >= 1);
  if (amp) {
    await add(amp.unitid);
    const h = els.cmp.innerHTML;
    // The escaped form must be present, and no bare "&" from the name may survive.
    ck(
      "school name with & is HTML-escaped",
      h.includes(amp.name.replace(/&/g, "&amp;")) && !h.includes(amp.name),
    );
  }

  // The advertised aliases must resolve in Compare's picker (the audit's "UCLA" defect).
  const topName = (query) => {
    const hits = TWSearch.searchSchools(data, query);
    return hits[0] ? hits[0].name : "(none)";
  };
  ck('Compare resolves "UCLA" (advertised on the page)', topName("ucla").includes("California-Los Angeles"));
  ck('Compare resolves "Baylor" to the University', topName("baylor") === "Baylor University");
  ck('Compare resolves "ut austin" to UT Austin', topName("ut austin").includes("Texas at Austin"));

  // The phone presentation. The sticky-label table was the interim repair and it failed its own
  // acceptance: at 320px one school still overflowed the 280px content box, and with two or more
  // schools a fragment of the outgoing column sat between the sticky label and the next full
  // column, so a phone user read partial words and partial numbers. Below the swap width the table
  // is replaced by metric-major cards, which removes the horizontal axis and keeps the schools
  // adjacent, since stacking one school per card would put the two compared figures a scroll apart.
  // That width was 700px when the cards were written and is 929px now, derived in
  // test_the_compare_swap_matches_what_the_table_needs_at_capacity from the table's own
  // declarations, so it is deliberately not restated here.
  await add("223232");
  await add("110538");
  const out = els.cmp.innerHTML;
  const metrics = (out.match(/<section class="cmp-metric">/g) || []).length;
  // Body rows only: the header row starts with the empty corner <td>, so it does not match.
  const tableRows = (out.match(/<tr><th>/g) || []).length;
  ck("phone view exists", out.includes('class="cmp-stack"'));
  ck(
    `one card per metric (${metrics} cards vs ${tableRows} table rows)`,
    metrics > 0 && metrics === tableRows,
  );

  // Same numbers in both renderings, or the phone view is quietly a different product.
  const picked2 = new Set(
    Array.from(els.picks.innerHTML.matchAll(/data-rm="([^"]+)"/g), (m) => m[1]),
  );
  const cells = Array.from(out.matchAll(/<tr><th>[^<]*<\/th>(.*?)<\/tr>/g), (m) =>
    Array.from(m[1].matchAll(/<td>(.*?)<\/td>/g), (c) => c[1]),
  ).flat();
  const dds = Array.from(out.matchAll(/<dd>(.*?)<\/dd>/g), (m) => m[1]);
  ck(
    `every table value appears in the phone view (${cells.length} cells, ${dds.length} entries)`,
    cells.length > 0 && cells.length === dds.length && cells.every((c, i) => c === dds[i]),
  );
  ck(
    `each card names every school it lists (${picked2.size} schools)`,
    picked2.size > 1 && (out.match(/<dt>/g) || []).length === metrics * picked2.size,
  );

  /* History behaviour. Compare used replaceState throughout, which does not register as a
     navigation, so additions and completed comparisons were invisible to analytics that only see
     pageviews. Adding pushes; removing replaces, or the back button would re-add a school someone
     just dismissed. This is the measurement itself, so it is asserted rather than assumed. */
  // Reset through the page's own code path rather than by reaching into its state.
  global.location.search = "";
  await applyFromUrl();
  HISTORY.length = 0;
  await add("223232");
  ck("adding a school pushes a history entry", HISTORY.at(-1)[0] === "push");
  ck("the pushed URL carries the school", HISTORY.at(-1)[1] === "?schools=223232");
  await add("110538");
  ck(
    "a completed two-school comparison is a single URL",
    HISTORY.at(-1)[0] === "push" && HISTORY.at(-1)[1] === "?schools=223232,110538",
  );
  remove("110538");
  ck("removing replaces rather than pushes", HISTORY.at(-1)[0] === "replace");
  remove("223232");
  ck("emptying returns to the bare path", HISTORY.at(-1)[1] === "/compare/");

  // A shared link must not manufacture one history entry per school: init used to replay add()
  // per id, so opening a four-school link buried the referring page four steps back.
  HISTORY.length = 0;
  global.location.search = "?schools=223232,110538";
  await applyFromUrl();
  ck("a shared link restores both schools", cols() === 2);
  ck("a shared link pushes nothing", HISTORY.length === 0);

  // And back must rebuild the comparison, not just the address bar.
  global.location.search = "?schools=223232";
  await applyFromUrl();
  ck("going back rebuilds the comparison", cols() === 1 && txt().includes("Baylor"));

  /* Profile links (October 2026). The page used to rebuild each college's address from its name
     with a copy of the naming rules. Slugs come from the slug registry and cannot be recomputed, so
     the copy sent some names to another college's profile, some to pages that do not exist, and
     gave many colleges no link at all. Two layers of checks:
       1. Fixed fixtures, independent of the data: a small school list and map in which the old
          rules give each kind of wrong answer. These always run.
       2. Every college in the real data links to its own existing profile. The three defect kinds
          are counted for the record, but an empty kind is reported, not failed: a legitimate data
          refresh can remove the last case, and the fixtures still cover it. What does fail is a
          pass that measured nothing. */
  const linkFor = async (unitid) => {
    global.location.search = "?schools=" + unitid;
    await applyFromUrl();
    const m = els.cmp.innerHTML.match(/<div class="schname">(<a href="([^"]+)">)?/);
    return m && m[2] ? m[2] : null;
  };
  const realFetch = global.fetch;
  const fixture = (schools, map) => {
    global.fetch = async (url) =>
      String(url).includes("/college/slug-map.json")
        ? { ok: true, json: async () => map }
        : { ok: true, json: async () => ({ schools }) };
  };
  // The page caches what it loaded, so each fixture needs a fresh copy of the page's script.
  const freshPage = () => eval(js + "\n;({ applyFromUrl })");
  const school = (unitid, name, state, verdicts) =>
    ({ unitid, name, state, city: "", n_pass: verdicts, n_fail: 0, n_insufficient: 1, threshold: 30000 });
  {
    // Old rules, alphabetical then by order: the first "Academy of Example" takes the bare slug and
    // the second gets "-wi". The registry assigned them the other way round, as it does for real
    // colleges whose slugs were set before a namesake appeared.
    const schools = [
      school("900001", "Academy of Example", "MO", 3),
      school("900002", "Academy of Example", "WI", 3),
      school("900003", "Example College", "OK", 2), // old rules: "example-college"; registry: "-ok"
      school("900004", "Unassessed Institute", "TX", 0), // old rules: no link at all
    ];
    const map = { 900001: "academy-of-example-mo", 900002: "academy-of-example", 900003: "example-college-ok", 900004: "unassessed-institute" };
    fixture(schools, map);
    const page = freshPage();
    const at = async (u) => {
      global.location.search = "?schools=" + u;
      await page.applyFromUrl();
      const m = els.cmp.innerHTML.match(/<div class="schname">(<a href="([^"]+)">)?/);
      return m && m[2] ? m[2] : null;
    };
    ck("fixture, wrong school: a namesake links to its own profile", (await at("900001")) === "/college/academy-of-example-mo/");
    ck("fixture, wrong school: the other namesake too", (await at("900002")) === "/college/academy-of-example/");
    ck("fixture, missing page: the registry's slug, not a recomputed one", (await at("900003")) === "/college/example-college-ok/");
    ck("fixture, formerly absent: a college with no verdict still links", (await at("900004")) === "/college/unassessed-institute/");
    // The map cannot be fetched: the comparison still renders, names unlinked, nothing guessed.
    global.fetch = async (url) => {
      if (String(url).includes("/college/slug-map.json")) throw new Error("blocked");
      return { ok: true, json: async () => ({ schools }) };
    };
    const offline = freshPage();
    global.location.search = "?schools=900001";
    await offline.applyFromUrl();
    ck("map unavailable: the comparison renders with the name unlinked",
      els.cmp.innerHTML.includes("Academy of Example") && !/<div class="schname"><a /.test(els.cmp.innerHTML));
  }
  global.fetch = realFetch;
  eval(js); // back to the page as loaded with the real data

  const oldSlugs = (() => {
    const slugify = (n) => (n || "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "school";
    const used = new Set(), out = {};
    [...data].sort((a, b) => ((a.name || "").toLowerCase() < (b.name || "").toLowerCase() ? -1 : 1)).forEach((s) => {
      if (s.n_pass + s.n_fail < 1) return;
      const base = slugify(s.name);
      let c = base;
      if (used.has(c)) c = base + "-" + (s.state || "").toLowerCase();
      if (used.has(c)) c = base + "-" + s.unitid;
      used.add(c);
      out[s.unitid] = c;
    });
    return out;
  })();
  const owner = Object.fromEntries(Object.entries(SLUG_MAP).map(([u, slug]) => [slug, u]));
  const kinds = { wrongSchool: 0, missingPage: 0, formerlyAbsent: 0 };
  let right = 0, checked = 0;
  for (const s of data) {
    const now = SLUG_MAP[s.unitid], was = oldSlugs[s.unitid];
    if (!was) kinds.formerlyAbsent++;
    else if (was !== now) owner[was] ? kinds.wrongSchool++ : kinds.missingPage++;
    checked++;
    if (now && (await linkFor(s.unitid)) === `/college/${now}/` && fs.existsSync(`site/college/${now}/index.html`)) right++;
  }
  console.log(`      old-rule defects in this data: ${kinds.wrongSchool} wrong school, ${kinds.missingPage} missing page, ${kinds.formerlyAbsent} formerly absent`);
  ck(`the dataset-wide pass measured colleges (${checked})`, checked > 1000);
  ck(`every college links to its own existing profile (${right} of ${checked})`, right === checked);

  console.log(fails ? "\n" + fails + " FAILURE(S)" : "\nALL COMPARE CHECKS PASSED");
  process.exit(fails ? 1 : 0);
})();
