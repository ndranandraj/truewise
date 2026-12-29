/* Ranking pages (pipeline/build_rankings.py): show the first rows, show the rest on request, and find one
 * college by typing. Every row is in the page, so without this script nothing is missing. A row keeps
 * its rank however it is found. */
(function () {
  const table = document.querySelector("table.rk");
  const box = document.getElementById("rk-tools");
  if (!table || !box) return;
  const rows = Array.from(table.tBodies[0].rows);
  const shown = Number(table.dataset.shown);
  const count = (n) => n.toLocaleString("en-US");
  const norm = (s) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/&/g, " and ").replace(/[^a-z0-9]+/g, " ").trim();

  // On a phone the rows are laid out as blocks, and some browsers then stop announcing them as a table.
  table.setAttribute("role", "table");
  table.querySelectorAll("thead, tbody").forEach((el) => el.setAttribute("role", "rowgroup"));
  table.querySelectorAll("tr").forEach((el) => el.setAttribute("role", "row"));
  table.querySelectorAll("th").forEach((el) => el.setAttribute("role", "columnheader"));
  table.querySelectorAll("td").forEach((el) => el.setAttribute("role", "cell"));

  /** Focus the first link in an element, or the element itself where it has none. */
  const land = (el) => {
    const a = el.querySelector("a");
    if (!a) el.tabIndex = -1;
    (a || el).focus();
  };
  const moreButton = (label, act) => {
    const p = document.createElement("p");
    const b = document.createElement("button");
    p.className = "rk-more";
    b.type = "button";
    b.className = "btn btn--secondary";
    b.textContent = label;
    b.addEventListener("click", act);
    p.append(b);
    return p;
  };

  // A few rows past the first screenful are shown rather than put behind a button.
  if (rows.length > shown + 5) {
    const text = rows.map((r) => norm(r.querySelector(".rk-c").textContent));
    let all = false;
    box.className = "rk-tools";
    box.innerHTML =
      '<div><label for="rk-q">Find a college in this ranking</label>' +
      '<input id="rk-q" class="control" type="search" autocomplete="off" placeholder="College or city" /></div>' +
      '<p class="rk-status" role="status" aria-live="polite"></p>';
    const q = box.querySelector("input");
    const status = box.querySelector("[role=status]");
    const more = moreButton(`Show all ${count(rows.length)} colleges`, () => {
      all = true;
      draw();
      land(rows[shown]);
    });
    table.parentNode.after(more);

    const draw = () => {
      const words = norm(q.value).split(" ").filter(Boolean);
      let n = 0;
      rows.forEach((r, i) => {
        const hit = words.length ? words.every((w) => text[i].includes(w)) : all || i < shown;
        r.hidden = !hit;
        if (hit) n += 1;
      });
      more.hidden = all || words.length > 0;
      if (!words.length) {
        status.textContent = all ? `Showing all ${count(rows.length)}` : `Showing the first ${shown} of ${count(rows.length)}`;
      } else if (n) {
        status.textContent = `${count(n)} ${n === 1 ? "college matches" : "colleges match"}`;
      } else {
        // The section with the colleges that are not ranked is not on every page.
        status.textContent = "No ranked college matches." + (document.getElementById("unranked") ? " It may be listed under Not ranked." : "");
      }
    };
    q.addEventListener("input", draw);
    draw();
  }

  // The lists of colleges without a rank come after this script in the page.
  const shorten = () =>
    document.querySelectorAll(".rk-list[data-more]").forEach((ul) => {
      const items = Array.from(ul.children);
      const k = Number(ul.dataset.more);
      if (items.length <= k + 5) return;
      items.slice(k).forEach((li) => { li.hidden = true; });
      const more = moreButton(`Show all ${count(items.length)}`, () => {
        items.forEach((li) => { li.hidden = false; });
        more.remove();
        land(items[k]);
      });
      ul.after(more);
    });
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", shorten);
  else shorten();
})();
