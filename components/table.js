/* Accessible program / comparison table (Stage 3, component B5).
 *
 * Renders a school's programs (or a side-by-side comparison) with coverage stated first, sortable
 * columns, rows without a verdict kept visible and labelled by why ("earnings not published", "nothing reported", "no state benchmark"), and a mobile layout that keeps every
 * value's column label. Pure rendering + sort; data mapping (parquet -> row shape) happens at
 * adoption in Stage 4/5.
 *
 * Row shape (all figures already computed; nulls mean "not measured"):
 *   { program, credential, earnings, premium, verdict: "pass"|"fail"|"nobench"|"insufficient"|"none",
 *     horizon: "4yr_after_completion"|"1yr_after_completion"|null, debt, payback, completers }
 * horizon is null unless a real assessed earnings value is displayed; a "1-year earnings" marker
 * renders beside the earnings figure when horizon is the 1-year window, identically to the static row.
 *
 * Contract:
 *   new ProgramTable(root, {
 *     rows, coverage: { measured, total }, caption, baseline,   // baseline: HS-grad $ for context
 *   })
 *
 * Accessibility: real <table> with <caption>, <th scope>, sortable columns are <button>s inside the
 * header cell with aria-sort on the active column; the premium bar is decorative (aria-hidden) and
 * the number is the real content; a missing value reads "not published", "not assessed" or "not reported", never 0 or blank.
 */
(function (global) {
  const esc = (s) =>
    (s || "").replace(
      /[&<>"]/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c],
    );
  // The sign goes OUTSIDE the currency symbol: "$-2,533" reads as a bug rather than a
  // number. A Scorecard net price genuinely goes negative when grant aid exceeds the
  // published cost, so the figure is real and stays, correctly written.
  const money = (n) =>
    n == null ? null : (n < 0 ? "-$" : "$") + Math.abs(Math.round(n)).toLocaleString();
  const INSUF = '<span class="tw-td__insuf">not published</span>';
  const NONE = '<span class="tw-td__insuf">not reported</span>';
  const UNASSESSED = '<span class="tw-td__insuf">not assessed</span>';

  // Columns: key, label, kind (num sorts numeric, text sorts alpha), and how to render a cell.
  const COLUMNS = [
    { key: "program", label: "Program", kind: "text", get: (r) => r.program },
    { key: "credential", label: "Degree", kind: "text", get: (r) => r.credential, sortable: false },
    { key: "earnings", label: "Median earnings", kind: "num", get: (r) => r.earnings },
    { key: "premium", label: "vs a high-school grad", kind: "num", get: (r) => r.premium },
    { key: "verdict", label: "Verdict", kind: "text", get: (r) => r.verdict, sortable: false },
    { key: "debt", label: "Median debt", kind: "num", get: (r) => r.debt },
    { key: "payback", label: "Debt as years of gain", kind: "num", get: (r) => r.payback },
    { key: "completers", label: "Recent completers", kind: "num", get: (r) => r.completers },
  ];

  let seq = 0;
  const PAGE = 20; // programmes revealed at a time; the rest are one click away, never hidden

  class ProgramTable {
    constructor(root, opts) {
      this.root = root;
      this.o = opts || {};
      this.rows = (this.o.rows || []).slice();
      // remaining = programs not yet loaded (the progressive tail). onMore() fetches them.
      this.remaining = this.o.onMore && this.o.remaining > 0 ? this.o.remaining : 0;
      this.sortKey = null;
      this.sortDir = 1;
      // Search and filter state. All three are empty by default, which matters: the first thing a
      // visitor sees must be every program, including the suppressed ones.
      this.query = "";
      this.verdict = "";
      this.credential = "";
      this.shown = PAGE;
      // Tail state. `remaining` above is what has not been fetched; these two say what happened
      // when we tried. They exist so the count line can describe the set it actually searched
      // rather than the set it wishes it had: see _countLine.
      this.tailLoading = false;
      this.tailFailed = false;
      // Unique per instance so each control's <label for> points at its own field even when a page
      // renders more than one table.
      this.uid = "tw-t" + ++seq;
      this._render();
    }

    /* Pull the tail in before searching, filtering or sorting.
     *
     * 245 profiles ship 150 rows and keep the rest behind a fetch. Searching, filtering and sorting
     * all ran over the loaded rows only, so on those pages "nursing" searched 150 of 489 programs
     * and reported its result against 489; sorting by earnings returned the top of the loaded slice
     * and called it the top; and the Degree menu omitted any credential that appeared only in the
     * tail, so a filter the school needed was not offered at all. None of that was visible: the
     * numbers looked authoritative and were drawn from part of the set.
     *
     * Any intent to interact now loads the whole set first. Interaction is the signal, not page
     * load, so the weight saving that justifies the tail is kept for the reader who only reads. The
     * interaction still applies immediately to what is loaded, so nothing waits on the network, and
     * the view re-renders over the complete set when it lands.
     *
     * Idempotent and safe to call on every keystroke: one fetch, and after a failure it is not
     * retried on a timer. A failure is not hidden, it changes what the count line is allowed to
     * claim. */
    _ensureWholeSet() {
      if (this.remaining <= 0 || this.tailLoading || this.tailFailed || !this.o.onMore) return;
      this.tailLoading = true;
      const unsearched = this.remaining; // captured now; `remaining` is cleared on success
      this._announce(`Loading the remaining ${unsearched} programs so the whole list is searched.`);
      Promise.resolve(this.o.onMore()).then(
        (extra) => {
          this.rows = this.rows.concat(extra || []);
          this.remaining = 0;
          this.tailLoading = false;
          this._completeRender();
          this._announce(`All ${this.rows.length} programs are now searched.`);
        },
        () => {
          // Keep `remaining` as it is. It is the number we must now disclose as unsearched.
          this.tailLoading = false;
          this.tailFailed = true;
          this._completeRender();
          // The disclosure has to be spoken, not only drawn. Someone whose focus stayed in the
          // search box sees nothing change except a sentence above the table, and a screen reader
          // does not read a paragraph that quietly replaced another one. Without this the reader is
          // told the result is complete by the silence.
          this._announce(
            `${unsearched} programs could not be loaded and have not been searched. ` +
              `The result covers the ${this.rows.length} programs that are loaded.`,
          );
        },
      );
    }

    /* Re-render after an async tail, putting focus and the caret back.
     *
     * The hint is taken HERE, immediately before the render that destroys the markup, and not when
     * the fetch was started. Taking it at the start was wrong in a way only a real browser shows:
     * the fetch begins on the first keystroke and the reader keeps typing, so by the time it lands
     * the snapshot is several characters stale. Typing "History" and having the tail arrive put the
     * caret back to 0, and the next character produced "xHistory". */
    _completeRender() {
      const hint = this._focusHint();
      this._render();
      this._restoreFocus(hint);
    }

    /* Where focus and the caret are, so an async re-render can put them back.
     *
     * Identity comes from `data-tw-focus`, which every control renders, rather than from `id`. Only
     * the search box and the two filter selects have ids: the desktop sort buttons and the direction
     * toggle do not, so an id-only hint returned null for them and focus fell to <body> when the
     * tail landed on a sorted table. An attribute the markup owns survives the re-render, which is
     * exactly what an id was being used for. */
    _focusHint() {
      const active = typeof document !== "undefined" ? document.activeElement : null;
      if (!active || !this.root.contains(active)) return null;
      const el = active.closest("[data-tw-focus]");
      if (!el) return null;
      let caret = null;
      try {
        caret = el.selectionStart;
      } catch (e) {
        /* not a text field */
      }
      return { key: el.getAttribute("data-tw-focus"), caret };
    }

    _restoreFocus(hint) {
      if (!hint) return;
      const el = this.root.querySelector(`[data-tw-focus="${hint.key}"]`);
      if (!el) return;
      el.focus();
      if (hint.caret != null && el.setSelectionRange) {
        try {
          el.setSelectionRange(hint.caret, hint.caret);
        } catch (e) {
          /* not a text field on this browser */
        }
      }
    }

    _announce(text) {
      const status = this.root.querySelector(".tw-table__status");
      if (status) status.textContent = text;
    }

    /* Speak whatever the count line currently says, disclosure included.
     *
     * One helper rather than the same three lines copied into each handler, because the copy is how
     * this broke: the filters refilled the live region after re-rendering and search did not, so
     * typing after a failed tail left the disclosure visible on screen and absent from the
     * accessibility tree. The count line is already the single place that decides what may be
     * claimed, so reading from it means the spoken and the drawn version cannot disagree. */
    _announceCount() {
      const count = this.root.querySelector(".tw-table__count");
      if (count) this._announce(count.textContent);
    }

    /* Rows matching the current search and filters, before the reveal limit.
     *
     * Suppressed programs are filtered like any other row rather than being special-cased. Hiding
     * them by default would be the dishonest move and does not happen: every filter starts empty,
     * so the opening view is the complete list, and the count line below always reports against
     * the full set rather than the visible slice. */
    _matching() {
      const q = this.query.trim().toLowerCase();
      return this.rows.filter((r) => {
        if (this.verdict && r.verdict !== this.verdict) return false;
        if (this.credential && (r.credential || "") !== this.credential) return false;
        if (!q) return true;
        return (
          String(r.program || "").toLowerCase().includes(q) ||
          String(r.credential || "").toLowerCase().includes(q)
        );
      });
    }

    _credentials() {
      return [...new Set(this.rows.map((r) => r.credential).filter(Boolean))].sort();
    }

    /* Search, two filters and the live count.
     *
     * A profile can carry 150 programs in a table about 47,000px tall on a phone, which is not an
     * interface: reaching one programme meant scrolling past every other. These narrow the set
     * before the reveal limit does, so a phone user can answer "what about nursing" directly. */
    _controls() {
      const cred = this._credentials();
      const opt = (v, label, cur) =>
        `<option value="${esc(v)}"${cur === v ? " selected" : ""}>${esc(label)}</option>`;
      return (
        `<div class="tw-filters">` +
        `<div class="tw-field tw-field--grow">` +
        `<label class="tw-field__label" for="${this.uid}-q">Search programs</label>` +
        `<input class="tw-field__input" id="${this.uid}-q" data-tw-focus="q" type="search" autocomplete="off"` +
        ` placeholder="e.g. nursing" value="${esc(this.query)}" />` +
        `</div>` +
        `<div class="tw-field">` +
        `<label class="tw-field__label" for="${this.uid}-v">Verdict</label>` +
        `<select class="tw-field__input" id="${this.uid}-v" data-tw-focus="verdict">` +
        opt("", "All programs", this.verdict) +
        opt("pass", "Clears the bar", this.verdict) +
        opt("fail", "Falls short", this.verdict) +
        opt("insufficient", "Earnings not published", this.verdict) +
        (this.rows.some((r) => r.verdict === "nobench") ? opt("nobench", "No state benchmark", this.verdict) : "") +
        (this.rows.some((r) => r.verdict === "none") ? opt("none", "Nothing reported", this.verdict) : "") +
        `</select></div>` +
        (cred.length > 1
          ? `<div class="tw-field">` +
            `<label class="tw-field__label" for="${this.uid}-c">Degree</label>` +
            `<select class="tw-field__input" id="${this.uid}-c" data-tw-focus="credential">` +
            opt("", "All degrees", this.credential) +
            cred.map((c) => opt(c, c, this.credential)).join("") +
            `</select></div>`
          : "") +
        `</div>`
      );
    }

    /* What the visitor is looking at, stated against the whole set rather than the visible slice.
       "Showing 20 of 150" is honest; "20 programs" would imply the school has 20.

       The harder rule, and the reason this function is longer than it looks like it should be: a
       match count may only be stated against the set that was actually searched. "3 of 489 programs
       match" while 339 of those 489 sit unfetched is a claim about rows this code has never seen,
       and it is the same failure as the ZZ hub giving 461 unassessable schools a clean bill of
       health. So when the tail is still loading or has failed, the denominator shrinks to what is
       loaded and the gap is named rather than averaged away. */
    _countLine(matched) {
      const loaded = this.rows.length;
      const total = loaded + this.remaining;
      const filtered = this.query || this.verdict || this.credential;
      const visible = Math.min(this.shown, matched);
      let text;
      if (filtered && this.tailFailed && this.remaining > 0) {
        // The honest form of a partial search: both numbers true, and the gap stated as a gap.
        text =
          `${matched} of the ${loaded} programs loaded match. ` +
          `${this.remaining} more could not be loaded, so they have not been searched`;
      } else if (filtered && this.tailLoading && this.remaining > 0) {
        text = `${matched} of ${loaded} match so far, still loading the other ${this.remaining}`;
      } else if (filtered) {
        text = `${matched} of ${total} programs match`;
        if (visible < matched) text += `, showing the first ${visible}`;
      } else if (this.tailFailed && this.remaining > 0) {
        // Clearing the search after a failed tail used to return this line to "Showing 20 of 489
        // programs", which says all 489 are in the list and 469 are one click away. They are not:
        // the fetch that would bring them failed. The disclosure belongs here too, not only while a
        // filter happens to be active, or it vanishes the moment someone empties the search box.
        text =
          `Showing ${visible} of the ${loaded} programs loaded. ` +
          `${this.remaining} more could not be loaded`;
      } else if (visible < total) {
        // Not a search claim, a reveal claim: every one of the `total` is in the list, and this
        // says how many of them are on screen. Honest while the tail is unfetched.
        text = `Showing ${visible} of ${total} programs`;
      } else {
        text = `All ${total} programs`;
      }
      return `<p class="tw-table__count">${esc(text)}</p>`;
    }

    /* Apply a sort the same way whoever asked for it: the column header button on desktop, or the
       mobile select. Repeating the active key flips direction; a new key starts numeric columns
       high-to-low, which is what someone sorting by earnings means. */
    _applySort(key) {
      if (this.sortKey === key) this.sortDir *= -1;
      else {
        this.sortKey = key;
        this.sortDir = COLUMNS.find((c) => c.key === key).kind === "num" ? -1 : 1;
      }
    }

    /* Visible sort control for phone widths, where the header row is display:none.
     *
     * The header row used to be clipped to 1px instead, which left its six sort buttons focusable:
     * a keyboard user tabbed through six controls they could not see, on every profile page. The
     * header is now genuinely removed at that width (each cell already carries its own column name
     * through data-label) and sorting moves here, where it can be seen. */
    _sortControl() {
      const opts = COLUMNS.filter((c) => c.sortable !== false)
        .map(
          (c) =>
            `<option value="${c.key}"${this.sortKey === c.key ? " selected" : ""}>${esc(c.label)}</option>`,
        )
        .join("");
      const asc = this.sortDir === 1;
      const dirLabel = this.sortKey && COLUMNS.find((c) => c.key === this.sortKey).kind === "num"
        ? asc ? "Lowest first" : "Highest first"
        : asc ? "A to Z" : "Z to A";
      return (
        `<div class="tw-sort">` +
        `<label class="tw-sort__label" for="${this.uid}">Sort by</label>` +
        `<select class="tw-sort__select" id="${this.uid}" data-tw-focus="sortsel">` +
        `<option value=""${this.sortKey ? "" : " selected"}>Table order</option>${opts}</select>` +
        (this.sortKey
          ? `<button type="button" class="tw-sort__dir" data-tw-focus="sortdir">${dirLabel}</button>`
          : "") +
        `</div>`
      );
    }

    _paybackCell(r) {
      // Mirrors payback_text in pipeline/build_profile_pilot.py.
      if (r.payback != null) return this._num(r.payback, (v) => v.toFixed(1) + " yrs");
      if (r.verdict === "nobench") return '<span class="tw-td__insuf">no benchmark</span>';
      if (r.verdict === "fail" && r.debt != null) return '<span class="tw-td__insuf">no earnings gain</span>';
      return r.verdict === "none" ? NONE : UNASSESSED;
    }

    _verdictCell(r) {
      // Mirrors verdict_chip in pipeline/build_profile_pilot.py.
      if (r.verdict === "insufficient") return `<span class="tw-verdict tw-verdict--insuf">earnings not published</span>`;
      if (r.verdict === "none") return `<span class="tw-verdict tw-verdict--none">nothing reported</span>`;
      if (r.verdict === "nobench") return `<span class="tw-verdict tw-verdict--insuf">no state benchmark</span>`;
      const early = r.horizon === "1yr_after_completion" ? " (1-yr)" : "";
      const pass = r.verdict === "pass";
      if (r.grad) {
        return `<span class="tw-verdict tw-verdict--${pass ? "pass" : "fail"}">${pass ? "above" : "below"} HS line${early}</span>`;
      }
      return `<span class="tw-verdict tw-verdict--${pass ? "pass" : "fail"}">${pass ? "clears the bar" : "falls short"}${early}</span>`;
    }

    _premiumCell(r) {
      if (r.premium == null && r.verdict === "nobench") return '<span class="tw-td__insuf">no benchmark</span>';
      if (r.premium == null) return r.verdict === "none" ? NONE : UNASSESSED;
      const sign = r.premium >= 0 ? "+" : "-";
      const mag = money(Math.abs(r.premium));
      // Decorative bar; the signed number is the accessible content.
      const cls = r.premium >= 0 ? "pos" : "neg";
      return `<span class="tw-prem"><span class="tw-prem__bar tw-prem__bar--${cls}" aria-hidden="true"></span>` +
        `<span class="tw-prem__val">${sign}${esc(mag)}</span></span>`;
    }

    _num(v, fmt) {
      if (v == null) return this._none ? NONE : INSUF;
      return esc(fmt ? fmt(v) : String(v));
    }

    _sorted(source) {
      const rows0 = source || this.rows;
      if (!this.sortKey) return rows0;
      const col = COLUMNS.find((c) => c.key === this.sortKey);
      const rows = rows0.slice();
      rows.sort((a, b) => {
        const av = col.get(a);
        const bv = col.get(b);
        // Insufficient/null always sinks to the bottom regardless of direction.
        const an = av == null;
        const bn = bv == null;
        if (an && bn) return 0;
        if (an) return 1;
        if (bn) return -1;
        if (col.kind === "num") return (av - bv) * this.sortDir;
        return String(av).localeCompare(String(bv)) * this.sortDir;
      });
      return rows;
    }

    _render() {
      const cov = this.o.coverage;
      const covLine = cov
        ? `<p class="tw-table__coverage"><b>${cov.measured} of ${cov.total}</b> programs could be assessed` +
          ` <span class="tw-table__covnote">${Math.round((100 * cov.measured) / cov.total)}% have an earnings verdict</span></p>`
        : "";
      const baseLine = this.o.baseline
        ? `<p class="tw-table__baseline">Compared with a typical high-school graduate earning about ${esc(money(this.o.baseline))}/yr.</p>`
        : "";

      const head = COLUMNS.map((c) => {
        const sortable = c.sortable !== false;
        const active = this.sortKey === c.key;
        // aria-sort only belongs on a sortable column; active shows the direction, others "none".
        const ariaSort = sortable ? ` aria-sort="${active ? (this.sortDir === 1 ? "ascending" : "descending") : "none"}"` : "";
        const inner = sortable
          ? `<button type="button" class="tw-th__sort${active ? " is-active" : ""}" data-key="${c.key}"` +
            ` data-tw-focus="sort-${c.key}">` +
            `${esc(c.label)}<span class="tw-th__arrow" aria-hidden="true">${active ? (this.sortDir === 1 ? " ▲" : " ▼") : ""}</span></button>`
          : esc(c.label);
        return `<th scope="col" class="tw-th tw-th--${c.kind}"${ariaSort}>${inner}</th>`;
      }).join("");

      const matched = this._matching();
      const body = this._sorted(matched)
        .slice(0, this.shown)
        .map((r) => {
          const suppressed = r.verdict === "insufficient" || r.verdict === "none";
          this._none = r.verdict === "none";
          const cells = [
            `<th scope="row" class="tw-td tw-td--program" data-label="Program">` +
              // Same rule and same markup as the static row, so enhancement never moves a link.
              (r.page
                ? `<a class="tw-prog" href="${esc(r.page)}">${esc(r.program)}</a>`
                : r.major
                  ? `<a class="tw-prog" href="/majors/${esc(r.major)}/">${esc(r.program)}</a>`
                  : esc(r.program)) +
              `</th>`,
            `<td class="tw-td" data-label="Degree">${esc(r.credential || "")}</td>`,
            `<td class="tw-td tw-td--num" data-label="Median earnings">` +
              `<span class="tw-val">${this._num(r.earnings, money)}` +
              (r.horizon === "1yr_after_completion" && r.earnings != null
                ? '<span class="tw-oneyr">1-year earnings</span>'
                : "") +
              `</span></td>`,
            `<td class="tw-td tw-td--num" data-label="vs a high-school grad">${this._premiumCell(r)}</td>`,
            `<td class="tw-td" data-label="Verdict">${this._verdictCell(r)}</td>`,
            `<td class="tw-td tw-td--num" data-label="Median debt">${this._num(r.debt, money)}</td>`,
            `<td class="tw-td tw-td--num" data-label="Debt as years of gain">${this._paybackCell(r)}</td>`,
            `<td class="tw-td tw-td--num" data-label="Recent completers">${this._num(r.completers, (v) => v.toLocaleString())}</td>`,
          ].join("");
          return `<tr class="tw-tr${suppressed ? " tw-tr--insuf" : ""}">${cells}</tr>`;
        })
        .join("");

      // Progressive tail: when programs remain unloaded, offer a "Show all N" control. Loading them
      // appends to this.rows so sorting and filtering then operate over the complete set.
      /* Two different "more"s, in the order a visitor meets them. First reveal the rest of what
         is already loaded, a page at a time, so the opening view is readable; only once that is
         exhausted does the tail fetch appear. Each states its own number, so nothing about the
         size of the list is hidden behind a vague label. */
      const hidden = matched.length - Math.min(this.shown, matched.length);
      const more =
        hidden > 0
          ? `<button type="button" class="tw-more" data-count="${hidden}">` +
            `Show ${Math.min(PAGE, hidden)} more</button>`
          : this.remaining > 0
            ? `<button type="button" class="tw-showall" data-count="${this.remaining}">` +
              `Show all ${this.rows.length + this.remaining} programs</button>`
            : "";

      this.root.innerHTML =
        covLine +
        baseLine +
        this._controls() +
        this._countLine(matched.length) +
        this._sortControl() +
        `<div class="tw-table__scroll" tabindex="0" role="region" aria-label="Programs and earnings"><table class="tw-table">` +
        (this.o.caption ? `<caption class="tw-table__caption">${esc(this.o.caption)}</caption>` : "") +
        `<thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>` +
        more +
        `<p class="tw-table__status" role="status" aria-live="polite"></p>`;

      /* "Show all N programs": fetch the tail AND reveal it.
       *
       * It used to do only the first half. The rows were merged and `shown` was left at whatever the
       * reveal had reached, so pressing "Show all 489 programs" on a page at 160 displayed 160, the
       * count line said "Showing 160 of 489 programs", and the live region said "All 489 programs
       * shown". Three statements, and the loudest one was false: a screen-reader user was told the
       * list was complete while 329 rows were still behind a button that had just disappeared.
       *
       * The button's label is a promise about what will be on screen, so the reveal limit is set to
       * the merged count before rendering. The announcement is then derived from what is actually
       * rendered rather than asserted, which is the only version that cannot drift from the DOM. */
      const showAll = this.root.querySelector(".tw-showall");
      if (showAll) {
        showAll.addEventListener("click", async () => {
          const firstNew = Math.min(this.shown, this.rows.length);
          showAll.disabled = true;
          showAll.textContent = "Loading...";
          try {
            const extra = await this.o.onMore();
            this.rows = this.rows.concat(extra || []);
            this.remaining = 0;
            this.shown = this.rows.length; // the button said "all", so show all
            this._render();
            // Focus the first row that appeared, for the reason in the reveal handler below: the
            // button is gone now, so focusing it left focus on <body>.
            const visible = this.root.querySelectorAll(".tw-table tbody .tw-tr");
            const landing = visible[firstNew] || visible[visible.length - 1];
            if (landing) {
              landing.setAttribute("tabindex", "-1");
              landing.focus();
            }
            this._announce(`${visible.length} programs shown, the whole list.`);
          } catch (e) {
            showAll.disabled = false;
            showAll.textContent = "Could not load. Try again";
            this.tailFailed = true;
            this._announce(
              `Could not load the remaining ${this.remaining} programs. ` +
                `Still showing the ${this.rows.length} that are loaded.`,
            );
          }
        });
      }

      /* Any intent to interact pulls the tail in. focusin rather than click or input, because the
         Degree menu is built from the loaded rows: a credential that only appears in the tail is
         missing from the options, so the fetch has to start before the menu opens rather than after
         a choice is made from an incomplete list. */
      const filters = this.root.querySelector(".tw-filters");
      if (filters) filters.addEventListener("focusin", () => this._ensureWholeSet());

      this.root.querySelectorAll(".tw-th__sort").forEach((btn) =>
        btn.addEventListener("click", () => {
          const key = btn.dataset.key;
          // Sorting 150 of 489 rows and presenting the result as the top of the list is the same
          // defect as searching part of the set: the tail has to be in before the order means
          // anything.
          this._ensureWholeSet();
          this._applySort(key);
          // Re-rendering replaces the markup and would drop focus to <body>; restore it to the same
          // sort button so a keyboard or screen-reader user is not thrown back to the page top.
          this._render();
          const restored = this.root.querySelector(`.tw-th__sort[data-key="${key}"]`);
          if (restored) restored.focus();
        }),
      );

      // Mobile sort control. Same focus-restoration reasoning as the header buttons above.
      const sortSel = this.root.querySelector(".tw-sort__select");
      if (sortSel) {
        sortSel.addEventListener("change", () => {
          this._ensureWholeSet();
          const key = sortSel.value;
          if (!key) {
            this.sortKey = null;
            this.sortDir = 1;
          } else if (this.sortKey !== key) {
            this.sortKey = key;
            this.sortDir = COLUMNS.find((c) => c.key === key).kind === "num" ? -1 : 1;
          }
          this._render();
          const restored = this.root.querySelector(".tw-sort__select");
          if (restored) restored.focus();
          const status = this.root.querySelector(".tw-table__status");
          if (status) {
            const col = COLUMNS.find((c) => c.key === this.sortKey);
            status.textContent = col ? `Sorted by ${col.label}.` : "Table order restored.";
          }
        });
      }
      const sortDir = this.root.querySelector(".tw-sort__dir");
      if (sortDir) {
        sortDir.addEventListener("click", () => {
          this.sortDir *= -1;
          this._render();
          const restored = this.root.querySelector(".tw-sort__dir");
          if (restored) restored.focus();
        });
      }

      /* Search and filters. Each re-render replaces the markup, so focus and, for the text field,
         the caret have to be put back deliberately: without that, typing a second character would
         land on <body>. Every change resets the reveal to the first page, or a narrowed set would
         still open at whatever position the previous, wider set had been scrolled to. */
      const restore = (sel, caret) => {
        const el = this.root.querySelector(sel);
        if (!el) return;
        el.focus();
        if (caret != null && el.setSelectionRange) {
          try {
            el.setSelectionRange(caret, caret);
          } catch (e) {
            /* not a text input on this browser; focus alone is enough */
          }
        }
      };

      const search = this.root.querySelector(`#${this.uid}-q`);
      if (search) {
        search.addEventListener("input", () => {
          this._ensureWholeSet();
          const caret = search.selectionStart;
          this.query = search.value;
          this.shown = PAGE;
          this._render();
          restore(`#${this.uid}-q`, caret);
          // Every render destroys the live region and builds an empty one, so anything it was
          // saying is gone. The two filters below always refilled it and search did not, which
          // silently erased the failed-tail disclosure the moment someone typed: the sentence stayed
          // on screen and a screen-reader user heard nothing, about the limitation OR the count.
          this._announceCount();
        });
      }
      for (const [field, key] of [["v", "verdict"], ["c", "credential"]]) {
        const el = this.root.querySelector(`#${this.uid}-${field}`);
        if (!el) continue;
        el.addEventListener("change", () => {
          this._ensureWholeSet();
          this[key] = el.value;
          this.shown = PAGE;
          this._render();
          restore(`#${this.uid}-${field}`);
          this._announceCount();
        });
      }

      /* Reveal the next page of what is already loaded. Distinct from "Show all", which fetches.
       *
       * Focus goes to the first row that just appeared, not back to the button. Two reasons, and the
       * second is a plain bug the first hides:
       *
       * 1. The button sits below the new rows, so focusing it puts a keyboard or screen-reader user
       *    past the twenty rows they just asked for. They would have to go back up to read what they
       *    revealed, which is the opposite of continuing.
       * 2. On the last click the button is removed, because nothing is left to reveal. There was
       *    nothing to focus, so focus fell to <body> and a keyboard user was returned to the top of
       *    the document at exactly the moment they finished opening the list.
       *
       * The row is the content, so it is the right destination either way, and it always exists.
       * tabindex="-1" makes it focusable without adding a tab stop. */
      const moreBtn = this.root.querySelector(".tw-more");
      if (moreBtn) {
        moreBtn.addEventListener("click", () => {
          const firstNew = this.shown; // 0-based index of the first row about to appear
          this.shown += PAGE;
          this._render();
          const rows = this.root.querySelectorAll(".tw-table tbody .tw-tr");
          const landing = rows[firstNew] || rows[rows.length - 1];
          if (landing) {
            landing.setAttribute("tabindex", "-1");
            landing.focus();
          }
          const count = this.root.querySelector(".tw-table__count");
          const added = rows.length - firstNew;
          this._announce(
            count ? `${added} more programs shown. ${count.textContent}` : `${added} more shown.`,
          );
        });
      }
    }
  }

  const api = { ProgramTable, COLUMNS };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  global.TWTable = api;
})(typeof window !== "undefined" ? window : globalThis);
