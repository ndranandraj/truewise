/* /card/, "Your college, by major" (Prototype V, approved 1 January 2027).
 *
 * Draws the card on a canvas from /card/cards.json (pipeline/build_major_card.py), so the site holds no
 * image file per college. Every figure on the card is also in the table below it, as text. Colours come
 * from the page's tokens. The card's text uses the visitor's own system font, so each line is measured:
 * it shrinks to fit and is cut only as a last resort (tests/major_card_draw.js draws every card, in a
 * narrow and a wide font, and fails if any line is cut, overlaps or leaves the card).
 *
 * The address carries the choice (?c=<college>&m=<field code>), so a copied link reopens the same card.
 */
(function () {
  const $ = (id) => document.getElementById(id);
  const input = $("mc-q"), form = input.form, msg = $("mc-msg"), select = $("mc-major");
  const canvas = $("mc-card"), ctx = canvas.getContext("2d");
  const W = 1080, H = 1350, L = 64, R = W - 64, ENDS = 4;
  const UI = '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif';
  const tokens = {}; // read once: asking again after each new table makes the browser restyle the page
  const token = (n) => (tokens[n] ||= getComputedStyle(document.documentElement).getPropertyValue(`--${n}`).trim());
  const money = (v) => `$${v.toLocaleString("en-US")}`;
  const ordinal = (n) => n + (n % 100 > 10 && n % 100 < 14 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th");
  let data, schools, now = null, file = null;

  const get = (u) => fetch(u).then((r) => { if (!r.ok) throw new Error(`${u} ${r.status}`); return r.json(); });
  const ready = Promise.all([get("/card/cards.json"), get("/college/search-index.json"),
    document.fonts.load('600 64px "Source Serif 4"').catch(() => {})]).then(([d, rows]) => {
    data = d;
    schools = rows.map(([name, city, state, enrollment, slug]) => ({ unitid: slug, name, city, state, enrollment, slug }));
  });

  // Majors with the same figure share a place: "3rd", never an order the data does not give.
  const place = (rows, i) => rows.findIndex((r) => r.earn === rows[i].earn) + 1;

  function text(s, x, y, size, color, { weight = 400, family = UI, align = "left", max = Infinity, min = size } = {}) {
    ctx.textAlign = align;
    ctx.fillStyle = color;
    const set = () => { ctx.font = `${weight} ${size}px ${family}`; };
    set();
    while (size > min && ctx.measureText(s).width > max) { size -= 1; set(); }
    if (ctx.measureText(s).width > max) {
      while (s && ctx.measureText(`${s}…`).width > max) s = s.slice(0, -1).trimEnd();
      s += "…";
    }
    ctx.fillText(s, x, y);
    return ctx.measureText(s).width;
  }

  function wrap(s, max) {
    const lines = [];
    let line = "";
    // A hyphen joins campus names ("University-Main Campus"), so a line may also break after one.
    for (const word of s.split(/(?<=[-/])|\s+/)) {
      const join = line && !/[-/]$/.test(line) ? `${line} ${word}` : line + word;
      if (line && ctx.measureText(join).width > max) { lines.push(line); line = word; } else line = join;
    }
    return lines.concat(line);
  }

  // Which rows the card shows: all of them up to eight, else the four at each end, and the chosen major.
  function shown(rows, yours) {
    if (rows.length <= ENDS * 2) return rows.map((_, i) => i);
    const keep = new Set([...Array(ENDS).keys(), ...Array.from({ length: ENDS }, (_, i) => rows.length - ENDS + i)]);
    if (yours >= 0) keep.add(yours);
    return [...keep].sort((a, b) => a - b);
  }

  function draw() {
    const { name, campuses, rows, yours, where } = now;
    const ink = token("ink"), soft = token("ink-soft"), faint = token("ink-faint"), brand = token("brand");
    const pale = token("brand-300"), line = token("line");
    ctx.fillStyle = token("paper");
    ctx.fillRect(0, 0, W, H);
    ctx.fillStyle = brand;
    ctx.fillRect(0, 0, W, 14);
    const label = text("What graduates earned, by major", L, 86, 31, soft, { weight: 600 });
    text(where, R, 86, 27, faint, { align: "right", max: R - L - label - 24, min: 17 });
    let size = 66, lines;
    do { ctx.font = `600 ${size}px "Source Serif 4", Georgia, serif`; lines = wrap(name, R - L); size -= 2; }
    while (lines.length > 2 && size > 40);
    size += 2;
    let y = 104;
    for (const s of lines) { y += size * 1.08; text(s, L, y, size, ink, { weight: 600, family: '"Source Serif 4", Georgia, serif' }); }
    y += 66;
    const top = rows[0], low = rows[rows.length - 1];
    const placed = yours < 0 ? "" : `${ordinal(place(rows, yours))} of ${rows.length} majors by pay`;
    ctx.font = `600 30px ${UI}`;
    const named = yours < 0 ? "" : `${rows[yours].name}: ${placed}`;
    text(yours >= 0
      ? (ctx.measureText(named).width <= R - L ? named : placed)
      : `${money(top.earn - low.earn)} between the highest and lowest major`,
    L, y, 36, brand, { weight: 600, max: R - L, min: 24 });
    y += 26;

    const list = shown(rows, yours), foot = H - 196;
    const gaps = list.filter((i, k) => k && i !== list[k - 1] + 1).length;
    const rowH = Math.min(150, (foot - y) / (list.length + gaps * 0.5)), barMax = 730;
    const k1 = Math.min(1.3, rowH / 84); // fewer majors, larger rows
    list.forEach((i, k) => {
      if (k && i !== list[k - 1] + 1) {
        const n = i - list[k - 1] - 1, mid = y + rowH * 0.25 + 8;
        const label = `${n} more major${n === 1 ? "" : "s"}`;
        text(label, L, mid, 25, faint);
        const w = ctx.measureText(label).width;
        ctx.fillStyle = line;
        ctx.fillRect(L + w + 16, mid - 9, R - L - w - 16, 2);
        y += rowH * 0.5;
      }
      const r = rows[i], on = yours < 0 || i === yours, mine = i === yours;
      const price = text(money(r.earn), R, y + 35 * k1, Math.round(35 * k1), ink, { weight: 700, align: "right" });
      const room = Math.min(barMax - 5, R - L - price - 24); // a wide system font makes a wide price
      text(r.name, L, y + 34 * k1, Math.round(31 * k1), ink, { weight: mine ? 700 : 400, max: room, min: 17 });
      text(`${r.n.toLocaleString("en-US")} graduates`, R, y + 63 * k1, Math.round(23 * k1), faint, { align: "right" });
      ctx.fillStyle = on ? brand : pale;
      ctx.beginPath();
      const bar = [L, y + 47 * k1, Math.max(4, (r.earn / top.earn) * barMax), 15 * k1];
      if (ctx.roundRect) ctx.roundRect(...bar, [0, 4, 4, 0]); else ctx.rect(...bar);
      ctx.fill();
      y += rowH;
    });

    ctx.fillStyle = line;
    ctx.fillRect(L, H - 178, R - L, 2);
    const note = [
      "Median earnings four years after a bachelor's degree, for graduates who had federal aid.",
      `Classes of ${data.years}, ${data.dollars} dollars. 30+ graduates measured.${campuses > 1 ? ` Covers ${campuses} campuses.` : ""}`,
    ];
    note.forEach((s, i) => text(s, L, H - 140 + i * 32, 23, soft, { max: R - L, min: 18 }));
    text("truewise.dev", L, H - 44, 34, brand, { weight: 700 });
    text(`Source: US Dept. of Education, ${data.release}`, R, H - 44, 24, faint, { align: "right" });
    canvas.setAttribute("aria-label",
      `Card: ${name}${where && `, ${where}`}. Highest: ${top.name}, ${money(top.earn)}. Lowest: ${low.name}, ${money(low.earn)}.` +
      (yours >= 0 ? ` Your major: ${rows[yours].name}, ${money(rows[yours].earn)}, ${ordinal(place(rows, yours))} of ${rows.length} by pay.` : "") +
      " Every figure is in the table below.");
  }

  function address() {
    const q = new URLSearchParams({ c: now.slug });
    if (now.yours >= 0) q.set("m", now.rows[now.yours].cip);
    return `${location.pathname}?${q}`;
  }

  function render() {
    draw();
    // Made now, not on the click: Safari shares a file only straight after the tap.
    file = toPng();
    file.catch(() => {});
    const body = $("mc-rows");
    body.replaceChildren(...now.rows.map((r, i) => {
      const tr = document.createElement("tr"), th = document.createElement("th");
      th.scope = "row";
      th.textContent = r.name + (i === now.yours ? " (your major)" : "");
      tr.append(th, ...[money(r.earn), r.n.toLocaleString("en-US")].map((s) => {
        const td = document.createElement("td"); td.textContent = s; return td;
      }));
      tr.classList.toggle("is-yours", i === now.yours);
      return tr;
    }));
    history.replaceState(null, "", address());
  }

  function show(slug, cip) {
    const asked = schools.find((s) => s.slug === slug);
    if (asked) input.value = asked.name;
    const main = data.same[slug] || slug, c = data.colleges[main];
    const ok = Boolean(c);
    ["mc-major-box", "mc-result", "mc-all"].forEach((id) => { $(id).hidden = !ok; });
    if (!ok) {
      now = null;
      history.replaceState(null, "", location.pathname);
      if (!asked) { msg.textContent = "That link does not match a college. Search for one above."; return; }
      const n = data.few[main] || 0;
      msg.textContent = `No card for ${asked.name}: ED has published this figure for ` +
        `${n ? `only ${n}` : "none"} of its bachelor's majors with 30 or more graduates measured, and a card needs five. `;
      const a = document.createElement("a");
      a.href = `/college/${slug}/`;
      a.textContent = "See the college's page";
      msg.append(a, ".");
      return;
    }
    const rows = c[3].map(([m, earn, n]) => ({ cip: data.majors[m][0], name: data.majors[m][1], earn, n }));
    now = { slug: main, name: c[0], campuses: c[2], where: c[1], rows, yours: rows.findIndex((r) => r.cip === cip) };
    select.replaceChildren(new Option("None chosen", ""), ...[...rows].sort((a, b) => a.name.localeCompare(b.name)).map((r) => new Option(r.name, r.cip)));
    select.value = now.yours >= 0 ? cip : "";
    msg.textContent = main !== slug && asked
      ? `ED publishes one figure for all campuses that share a federal aid number, so ${asked.name} is covered by the ${c[0]} card.`
      : `Card ready for ${c[0]}: ${rows.length} majors.`;
    $("mc-all-h").textContent = `All ${rows.length} majors with a figure at ${c[0]}`;
    $("mc-campus").textContent = c[2] > 1 ? `ED gives one figure for the ${c[2]} campuses that share this federal aid number.` : "";
    const a = $("mc-profile"); a.href = `/college/${main}/`; a.textContent = `Every program at ${c[0]}`;
    render();
  }

  window.TWMajorCard = { show }; // tests/major_card_draw.js draws every card through this

  const box = new window.TWSearchUI.SearchCombobox(form, {
    input, after: form.querySelector(".h-search__row"), provider: window.TWSearch.CollegeSearchProvider,
    data: () => schools, limit: 8, listLabel: "Colleges", loadingText: "Loading colleges…",
    countText: (n) => `${n} college${n === 1 ? "" : "s"}. Use the arrow keys to choose one.`,
    noneText: (q) => `No colleges match ${q}`,
    emptyHTML: () => 'No college matches. Try its own name or its city.',
    onSelect: (r) => { show(r.raw.slug, ""); },
  });
  form.addEventListener("submit", (e) => { e.preventDefault(); box.notify("Choose a college from the list."); });
  select.addEventListener("change", () => {
    now.yours = now.rows.findIndex((r) => r.cip === select.value);
    render();
    msg.textContent = now.yours >= 0 ? `${now.rows[now.yours].name} is marked on the card.` : "No major is marked.";
  });

  const fileName = () => `${now.slug}-pay-by-major.png`;
  const toPng = () => new Promise((ok, no) => canvas.toBlob((b) => (b ? ok(b) : no(new Error("no image"))), "image/png"));
  $("mc-save").addEventListener("click", async () => {
    const a = document.createElement("a");
    a.download = fileName();
    a.href = URL.createObjectURL(await file);
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
    msg.textContent = "Image saved.";
  });
  const probe = new File([new Blob(["x"], { type: "image/png" })], "x.png", { type: "image/png" });
  $("mc-share").hidden = !(navigator.canShare && navigator.canShare({ files: [probe] }));
  $("mc-share").addEventListener("click", async () => {
    try {
      await navigator.share({ files: [new File([await file], fileName(), { type: "image/png" })],
        text: `What graduates earned by major at ${now.name}: ${location.origin}${address()}` });
    } catch (e) { if (e.name !== "AbortError") msg.textContent = "Sharing did not work here. Save the image instead."; }
  });
  $("mc-link").addEventListener("click", async () => {
    try { await navigator.clipboard.writeText(location.origin + address()); msg.textContent = "Link copied."; }
    catch { msg.textContent = `Copy this link: ${location.origin}${address()}`; }
  });

  ready.then(() => {
    const q = new URLSearchParams(location.search);
    box.refresh();
    if (q.get("c")) show(q.get("c"), q.get("m") || "");
    document.body.dataset.ready = "1";
  }).catch(() => { msg.textContent = "The college list did not load. Reload the page to try again."; });
})();
