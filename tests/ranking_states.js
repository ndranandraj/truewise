// The ranking pages' script (site/assets/rankings.js): what a reader can do with a long ranking.
//
// Runs the real script in jsdom on a page shaped like the builder's. tests/test_rankings.py checks that
// the builder writes the names used here; the layout check drives a built page in a real browser.
//
// Usage: node tests/ranking_states.js   (no built site needed)
const fs = require("fs");
const { JSDOM } = require("jsdom");
const src = fs.readFileSync("site/assets/rankings.js", "utf8");

let failures = 0;
const check = (ok, msg) => {
  console.log(`${ok ? "ok  " : "FAIL"}  ${msg}`);
  if (!ok) failures += 1;
};

/** A ranking of `n` colleges; number 40 has a name with an accent and an ampersand, and no link. */
function boot(n, { unranked = 0, section = unranked > 0 } = {}) {
  const row = (i) =>
    `<tr><td class="num rk-r">${i}</td><td class="rk-c">${i === 40 ? "Universidad de Bayam\u00f3n Arts &amp; Sciences" : `<a href="/college/c${i}/">College ${i}</a>`}<span class="rk-sub">Town ${i}, Texas</span></td><td class="num rk-e">$1</td></tr>`;
  const items = Array.from({ length: unranked }, (_, i) => `<li><a href="/college/u${i}/">Unranked ${i}</a></li>`).join("");
  const dom = new JSDOM(
    `<main><div id="rk-tools"></div><div class="rk-wrap"><table class="t rk" data-shown="25"><thead><tr><th>Rank</th><th>College</th><th>Median earnings</th></tr></thead><tbody>${Array.from({ length: n }, (_, i) => row(i + 1)).join("")}</tbody></table></div>` +
      (section ? `<section id="unranked"><ul class="rk-list" data-more="10">${items}</ul></section>` : "") + "</main>",
    { runScripts: "outside-only", url: "https://truewise.dev/" },
  );
  const w = dom.window;
  w.eval(src);
  // jsdom has finished parsing, or fires this itself; either way the lists are shortened once.
  if (w.document.readyState === "loading") w.document.dispatchEvent(new w.Event("DOMContentLoaded"));
  const $ = (q) => w.document.querySelector(q);
  const rows = () => Array.from(w.document.querySelectorAll("table.rk tbody tr"));
  return {
    w, $, rows,
    ranks: () => rows().filter((r) => !r.hidden).map((r) => Number(r.cells[0].textContent)),
    type: (v) => { $("#rk-q").value = v; $("#rk-q").dispatchEvent(new w.Event("input", { bubbles: true })); },
    status: () => $(".rk-status").textContent,
  };
}

{
  const p = boot(60, { unranked: 3 });
  const more = p.$(".rk-more button");
  check(p.ranks().length === 25 && p.ranks()[24] === 25, "the first 25 are shown");
  check(p.status() === "Showing the first 25 of 60", "and the page says how many there are");
  check(more.textContent === "Show all 60 colleges" && more.type === "button", "a button offers the rest, by number");
  check(p.$('label[for="rk-q"]') !== null && p.$(".rk-status").getAttribute("aria-live") === "polite", "the box has a label and its results are announced");

  p.type("college 57");
  check(p.ranks().join() === "57", "a college past the first 25 is found, with its own rank");
  check(p.status() === "1 college matches", "the count is said in the singular");
  check(p.$(".rk-more").hidden, "the button is out of the way while searching");
  p.type("bayamon arts and sci");
  check(p.ranks().join() === "40", "accents and ampersands do not hide a college");
  p.type("town 33");
  check(p.ranks().join() === "33", "a college is found by its town");
  p.type("zzqx");
  check(p.ranks().length === 0 && p.status() === "No ranked college matches. It may be listed under Not ranked.", "no match says where else to look");
  p.type("");
  check(p.ranks().length === 25 && !p.$(".rk-more").hidden, "clearing the box goes back to the first 25");

  more.click();
  check(p.ranks().length === 60 && p.status() === "Showing all 60", "Show all shows every college");
  check(p.w.document.activeElement === p.rows()[25].querySelector("a"), "and the keyboard lands on the first new one");
  p.type("zzqx"); p.type("");
  check(p.ranks().length === 60, "searching afterwards does not fold the list again");
  check(p.$("table").getAttribute("role") === "table" && p.rows()[0].cells[0].getAttribute("role") === "cell", "the table is still announced as one where rows are laid out as blocks");
}
{
  const p = boot(30);
  check(p.ranks().length === 30 && p.$("#rk-q") === null && p.$(".rk-more") === null, "a ranking only a few rows longer is shown whole, with no controls");
}
{
  const p = boot(31);
  p.type("zzqx");
  check(p.status() === "No ranked college matches.", "a page with nothing unranked does not point to a section it lacks");
}
{
  const p = boot(5, { unranked: 40 });
  const items = Array.from(p.w.document.querySelectorAll(".rk-list li"));
  check(items.filter((li) => !li.hidden).length === 10, "a long unranked list shows ten");
  const b = p.$(".rk-more button");
  check(b.textContent === "Show all 40", "with a button for the rest");
  b.click();
  check(items.every((li) => !li.hidden) && p.$(".rk-more") === null, "which shows them all and goes away");
  check(p.w.document.activeElement === items[10].querySelector("a"), "and the keyboard lands on the first new one there too");
}
{
  const dom = new JSDOM("<main></main>", { runScripts: "outside-only" });
  let threw = false;
  try { dom.window.eval(src); } catch { threw = true; }
  check(!threw, "on a page with no ranking the script does nothing");
}
console.log(failures ? `\n${failures} failed` : "\nall passed");
process.exit(failures ? 1 : 0);
