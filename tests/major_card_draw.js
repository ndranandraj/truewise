#!/usr/bin/env node
/* Draws every card on /card/ in real browsers and fails if one could mislead or look broken.
 *
 *   node tests/major_card_draw.js              against the built site/
 *
 * The card is a canvas, so the layout check cannot see its text: this records every piece of text as it
 * is drawn. For every college, plain and then with every one of its majors marked, no line may be cut,
 * leave the card, or touch another; and the table below must hold exactly the figures in cards.json.
 * The card uses the visitor's own system font, so each run is repeated in a narrow and a wide one.
 * Then the page itself: search by keyboard, mark a major, save, copy the link and open it again, and
 * the colleges with no card. It fails if it drew nothing. */
"use strict";
const fs = require("fs");
const http = require("http");
const path = require("path");
const { chromium, firefox } = require("playwright");

const SITE = path.resolve(__dirname, "..", "site");
const FONTS = [null, "Arial, 'Liberation Sans'", "Verdana, 'DejaVu Sans'"];
const MIME = { ".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".json": "application/json", ".woff2": "font/woff2", ".svg": "image/svg+xml" };
let failures = 0;
const check = (ok, msg) => { console.log(`${ok ? "ok  " : "FAIL"}  ${msg}`); if (!ok) failures += 1; };

function serve() {
  return new Promise((resolve) => {
    const server = http.createServer((req, res) => {
      let f = path.join(SITE, decodeURIComponent(req.url.split("?")[0]));
      if (fs.existsSync(f) && fs.statSync(f).isDirectory()) f = path.join(f, "index.html");
      if (!fs.existsSync(f)) { res.writeHead(404); return res.end(); }
      res.writeHead(200, { "content-type": MIME[path.extname(f)] || "application/octet-stream" });
      fs.createReadStream(f).pipe(res);
    });
    server.listen(0, "127.0.0.1", () => resolve(server));
  });
}

/* In the page: draw the given colleges and report what went wrong. */
async function drawAll({ slugs, font }) {
  const data = await (await fetch("/card/cards.json")).json();
  const proto = CanvasRenderingContext2D.prototype;
  let calls = [];
  if (font) {
    const d = Object.getOwnPropertyDescriptor(proto, "font");
    Object.defineProperty(proto, "font", { ...d, set(v) { d.set.call(this, v.replace(/-apple-system.*$/, font)); } });
  }
  proto.fillText = function (s, x, y) {
    const w = this.measureText(s).width;
    const l = this.textAlign === "right" ? x - w : x;
    calls.push({ s, l, r: l + w, y, h: Number(this.font.match(/([\d.]+)px/)[1]) });
    // Measured, not painted: 47,000 painted cards take minutes. Save, below, checks a painted one.
  };
  HTMLCanvasElement.prototype.toBlob = function (done) { done(new Blob(["x"])); }; // the saved file has its own check
  history.replaceState = () => {}; // browsers limit how often an address may change
  const money = (v) => `$${v.toLocaleString("en-US")}`;
  const bad = [];
  let cards = 0;
  const look = (where) => {
    cards += 1;
    if (!calls.length) bad.push(`${where}: nothing was drawn`);
    calls.forEach((a, i) => {
      if (a.s.endsWith("…")) bad.push(`${where}: cut "${a.s}"`);
      if (a.l < 60 || a.r > 1020 || a.y > 1330) bad.push(`${where}: off the card "${a.s}"`);
      calls.slice(i + 1).forEach((b) => {
        if (a.l < b.r && b.l < a.r && Math.abs(a.y - b.y) < Math.min(a.h, b.h) * 0.8) bad.push(`${where}: "${a.s}" touches "${b.s}"`);
      });
    });
  };
  for (const slug of slugs) {
    const rows = data.colleges[slug][3];
    calls = [];
    window.TWMajorCard.show(slug, "");
    look(slug);
    const want = rows.map(([i, e, n]) => [data.majors[i][1], money(e), n.toLocaleString("en-US")].join("|")).join("\n");
    const got = [...document.querySelectorAll("#mc-rows tr")].map((t) => [...t.children].map((c) => c.textContent).join("|")).join("\n");
    if (got !== want) bad.push(`${slug}: the table differs from cards.json`);
    const drawn = calls.map((c) => c.s);
    for (const k of [0, rows.length - 1]) if (!drawn.includes(money(rows[k][1]))) bad.push(`${slug}: ${money(rows[k][1])} is not on the card`);
    for (const [i, e] of rows) {
      calls = [];
      window.TWMajorCard.show(slug, data.majors[i][0]);
      look(`${slug} with ${data.majors[i][1]}`);
      const place = rows.filter((r) => r[1] > e).length + 1;
      const t = calls.map((c) => c.s);
      if (!t.some((s) => new RegExp(`(^|: )${place}(st|nd|rd|th) of ${rows.length} majors by pay$`).test(s))) bad.push(`${slug}: wrong place for ${data.majors[i][1]}`);
      if (!t.includes(data.majors[i][1]) || !t.includes(money(e))) bad.push(`${slug}: ${data.majors[i][1]} is not on the card`);
    }
  }
  return { cards, bad: bad.length, first: bad.slice(0, 6) };
}

(async () => {
  for (const f of ["card/index.html", "card/cards.json", "college/search-index.json", "components/search.js"]) {
    if (!fs.existsSync(path.join(SITE, f))) { console.error(`site/${f} is missing: build the site first.`); process.exit(2); }
  }
  const server = await serve();
  const base = `http://127.0.0.1:${server.address().port}/card/`;
  const data = JSON.parse(fs.readFileSync(path.join(SITE, "card/cards.json"), "utf8"));
  const slugs = Object.keys(data.colleges);
  const browsers = { chromium: await chromium.launch(), firefox: await firefox.launch() };
  const errors = [];
  const open = async (b, query = "", opts = {}) => {
    const ctx = await browsers[b].newContext({ viewport: { width: 390, height: 900 }, acceptDownloads: true, ...opts });
    const page = await ctx.newPage();
    page.on("pageerror", (e) => errors.push(`${b}: ${e.message}`));
    await page.goto(base + query);
    await page.waitForSelector("body[data-ready]", { timeout: 20000 });
    return page;
  };

  // Every card, in three fonts, in Chromium; one college in twelve again in Firefox below.
  const PARTS = 2; // each font's colleges are shared between two pages, to run at once
  await Promise.all(FONTS.map(async (font) => {
    const parts = await Promise.all(Array.from({ length: PARTS }, async (_, k) =>
      (await open("chromium")).evaluate(drawAll, { slugs: slugs.filter((_s, i) => i % PARTS === k), font })));
    const r = { cards: 0, bad: 0, first: [] };
    parts.forEach((x) => { r.cards += x.cards; r.bad += x.bad; r.first.push(...x.first); });
    const want = slugs.reduce((n, s) => n + 1 + data.colleges[s][3].length, 0);
    check(r.cards === want && want > 10000, `${r.cards.toLocaleString("en-US")} cards drawn in ${font || "the system font"}`);
    check(r.bad === 0, `none is cut, off the card, overlapping or wrong in ${font || "the system font"}${r.bad ? `: ${r.bad}, e.g. ${r.first.join("; ")}` : ""}`);
  }));
  const some = slugs.filter((_, i) => i % 12 === 0);
  const ff = await (await open("firefox")).evaluate(drawAll, { slugs: some, font: null });
  check(ff.cards > some.length && ff.bad === 0, `${ff.cards} cards drawn in Firefox${ff.bad ? `: ${ff.first.join("; ")}` : ""}`);

  // The page, as a reader uses it.
  const p = await open("chromium", "", { permissions: ["clipboard-read", "clipboard-write"] });
  await p.fill("#mc-q", "ohio state");
  await p.waitForSelector(".h-search [role=option]");
  await p.press("#mc-q", "ArrowDown");
  await p.press("#mc-q", "Enter");
  await p.waitForSelector("#mc-card", { state: "visible" });
  check(/Ohio State University$/.test(await p.textContent("#mc-all-h")), "choosing a college by keyboard opens its card");
  await p.selectOption("#mc-major", { label: "Psychology" });
  check(/Psychology/.test(await p.getAttribute("#mc-card", "aria-label")), "the marked major is in the image's text alternative");
  const [saved] = await Promise.all([p.waitForEvent("download"), p.click("#mc-save")]);
  const png = fs.readFileSync(await saved.path());
  check(/-pay-by-major\.png$/.test(saved.suggestedFilename()) && png.readUInt32BE(16) === 1080 && png.readUInt32BE(20) === 1350, "Save gives a 1080 by 1350 PNG");
  await p.click("#mc-link");
  await p.waitForFunction(() => /copied/i.test(document.getElementById("mc-msg").textContent));
  const link = new URL(await p.evaluate(() => navigator.clipboard.readText()));
  const again = await open("chromium", link.search);
  check((await again.inputValue("#mc-major")) === (await p.inputValue("#mc-major")) && (await again.textContent("#mc-all-h")) === (await p.textContent("#mc-all-h")), "the copied link opens the same card");
  await p.fill("#mc-q", "zzzzqq");
  await p.press("#mc-q", "Enter");
  check(new URL(p.url()).pathname === "/card/", "Enter with nothing chosen stays on the page");

  // Sharing exists on phones, not in a test browser, so a stand-in receives what would be shared.
  const shareCtx = await browsers.chromium.newContext();
  await shareCtx.addInitScript(() => {
    navigator.canShare = () => true;
    navigator.share = async (d) => { window.shared = { name: d.files[0].name, type: d.files[0].type, size: d.files[0].size, text: d.text }; };
  });
  const sp = await shareCtx.newPage();
  await sp.goto(`${base}${link.search}`);
  await sp.click("#mc-share");
  const shared = await sp.waitForFunction(() => window.shared, null, { timeout: 10000 }).then((h) => h.jsonValue(), () => ({}));
  check(shared.type === "image/png" && shared.size > 30000 && /Ohio State University/.test(shared.text) && shared.text.includes(link.search), "Share, where a device has it, sends the image and the link");
  check(!(await p.isVisible("#mc-share")), "and is not offered where a device has not");

  const branch = Object.keys(data.same).find((s) => data.colleges[data.same[s]]);
  const index = JSON.parse(fs.readFileSync(path.join(SITE, "college/search-index.json"), "utf8")).map((r) => r[4]);
  const none = index.find((s) => !data.colleges[s] && !data.few[s] && !data.same[s]);
  for (const [q, re, card, what] of [
    [branch, /is covered by the .* card\.$/, true, "a branch campus"],
    [Object.keys(data.few)[0], /^No card for .*and a card needs five\./, false, "a college with too few majors"],
    [none, /^No card for .* for none of its bachelor's majors/, false, "a college with no such majors"],
    ["no-such-college", /does not match a college/, false, "an address that matches nothing"],
  ]) {
    const z = await open("chromium", `?c=${q}`);
    const t = (await z.textContent("#mc-msg")).trim();
    check(re.test(t) && (await z.isVisible("#mc-card")) === card, `${what} says so: "${t.slice(0, 90)}"`);
  }
  // The data fails to load: the page says so.
  const ctx = await browsers.chromium.newContext();
  const f = await ctx.newPage();
  await f.route("**/card/cards.json", (r) => r.abort());
  await f.goto(base);
  await f.waitForFunction(() => /did not load/.test(document.getElementById("mc-msg").textContent), null, { timeout: 10000 }).then(() => check(true, "a failed load says so"), () => check(false, "a failed load says so"));
  check(errors.length === 0, `no script errors${errors.length ? `: ${errors.slice(0, 3).join("; ")}` : ""}`);

  await Promise.all(Object.values(browsers).map((b) => b.close()));
  server.close();
  console.log(failures ? `\n${failures} failed` : "\nEvery card checked.");
  process.exit(failures ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
