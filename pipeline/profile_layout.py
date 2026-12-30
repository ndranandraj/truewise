"""The college profile's page sections (design plan Prototype B, approved 27 September 2026).

Ported from design/prototypes/build_profile_proto.py for the profile release. canonical_page in
build_canonical_profiles.py assembles these around the program table:

  summary          the earnings verdict with its coverage in one box, then the average net price
                   for all families (which the calculator never changes)
  cost_section     band-labelled result, inputs as one group, assumptions, method expandable
  program_notes    the notes that change how the table reads, kept visible (R2)
  sources_section  sources and the three no-verdict states defined
  rail             "On this page" and "At a glance", shown from 1200px

About the college and Colleges to compare are in pipeline/profile_basics.py.

The headline counts undergraduate programs, as the site's headline does. Three reasons a program
has no verdict are kept apart throughout: no state benchmark, earnings not published, nothing
reported.
"""

from __future__ import annotations

from pipeline.build_college_pages import esc, known_state, money, state_label

NP_LABELS = ["Under $30k", "$30k to $48k", "$48k to $75k", "$75k to $110k", "$110k and up"]


def _consts():
    from pipeline.build_canonical_profiles import REPORT_URL, SCORECARD_RELEASE

    return REPORT_URL, SCORECARD_RELEASE


def _island(obj) -> str:
    from pipeline.build_profile_pilot import _island_json

    return _island_json(obj)


def counts(rows: list[dict]) -> dict:
    c = dict.fromkeys(("pass", "fail", "nobench", "insufficient", "none"), 0)
    for r in rows:
        c[r["verdict"]] += 1
    c["decided"] = c["pass"] + c["fail"]
    c["total"] = len(rows)
    c["grad_decided"] = sum(1 for r in rows if r.get("grad") and r["verdict"] in ("pass", "fail"))
    c["postbacc_decided"] = sum(
        1 for r in rows if r.get("postbacc") and r["verdict"] in ("pass", "fail")
    )
    c["one_year"] = sum(
        1
        for r in rows
        if r["verdict"] in ("pass", "fail") and r.get("horizon") == "1yr_after_completion"
    )
    return c


def plural(n: int, word: str, many: str | None = None) -> str:
    return f"{n:,} {word if n == 1 else (many or word + 's')}"


def rest_line(c: dict, n_rest: int, every: bool = False) -> str:
    """What the programs without a verdict are, in the three states kept apart. every: the college
    has no verdict at all, so these are all of its programs and there are no "others"."""
    parts = []
    if c["insufficient"]:
        parts.append((c["insufficient"], "no earnings published"))
    if c["nobench"]:
        parts.append((c["nobench"], "earnings but no state benchmark"))
    if c["none"]:
        parts.append((c["none"], "nothing reported"))
    if not parts:
        return ""
    if len(parts) == 1:
        verb = "has" if n_rest == 1 else "have"
        if every:
            who = "It" if n_rest == 1 else f"All {n_rest:,}"
        else:
            who = "The other one" if n_rest == 1 else f"The other {n_rest:,}"
        return f"{who} {verb} {parts[0][1]}."
    listed = [f"{n:,} with {what}" for n, what in parts]
    who = "Of all" if every else "The other"
    return f"{who} {n_rest:,}: " + ", ".join(listed[:-1]) + " and " + listed[-1] + "."


# One line under the verdict box, pointing at the explainer (/earnings-test/, Prototype K2, approved
# 14 November 2026). Which line depends on what the box compared, so it never calls a comparison the
# federal test when it is not: undergraduate verdicts are the test's comparison, made by Truewise on
# published earnings; graduate programs are tested against bachelor's degree holders, which the box
# does not do; and a profile with no verdict gets the link without any claim about its programs.
_RULE_LINK = '<a href="/earnings-test/">What the test is</a>'
RULE_UNDERGRADUATE = (
    "This is the comparison the federal earnings test makes for undergraduate programs. It is "
    "Truewise&rsquo;s calculation on published earnings, not the Department of Education&rsquo;s "
    "result."
)
RULE_GRADUATE = (
    "The federal earnings test compares graduate programs with bachelor&rsquo;s degree holders."
)
RULE_POSTBACC = (
    "The federal earnings test compares post-baccalaureate certificates with high-school graduates, "
    "as it does undergraduate programs. This is Truewise&rsquo;s calculation on published earnings, "
    "not the Department of Education&rsquo;s result."
)
RULE_GRADUATE_MIXED = (
    f"{RULE_GRADUATE} Post-baccalaureate certificates are the exception: it compares them with "
    "high-school graduates."
)
RULE_NO_VERDICT = (
    "The federal earnings test compares an undergraduate program&rsquo;s graduates with high-school "
    "graduates."
)


def undergrad(rows: list[dict]) -> list[dict]:
    """Certificates, associate's and bachelor's: the programs the national headline counts. Every
    row the build makes carries the flag (build_profile_pilot._row_from); a row made by hand without
    it (test fixtures) falls back to "not graduate", the rule before November 2026."""
    return [r for r in rows if r.get("undergrad", not r.get("grad"))]


def headline_rows(rows: list[dict]) -> tuple[list[dict], bool]:
    """The rows a profile's headline counts, and whether they are its undergraduate programs.

    Undergraduate programs where any has a verdict, as the national headline; otherwise every
    credential program (so graduate verdicts, labelled as such), never the non-credential ones
    (CREDLEV 99: teacher certification, preparatory coursework), which no headline counts. On the
    June 2026 data profiles counted those as undergraduate (95 profiles; correction on /updates/).
    ED's November 2026 file lists none, so this changes no page until a release lists them again.
    The search card (build_site), the share image and the search description use this too."""
    ug = undergrad(rows)
    if counts(ug)["decided"]:
        return ug, True
    credentialed = [r for r in rows if not r.get("noncredential")]
    if not counts(credentialed)["decided"] and counts(rows)["decided"]:
        # No such profile today. Its summary would say ED publishes no earnings for the school's
        # programs, which would be false, so the build stops rather than print it.
        raise SystemExit("profile_layout: a profile's only verdicts are non-credential programs")
    return credentialed, False


def postbacc(rows: list[dict]) -> tuple[int, int]:
    """Of the graduate programs with a verdict, how many are post-baccalaureate certificates, which the
    rule compares with high-school graduates, and how many there are in all."""
    grad = [r for r in rows if r.get("grad") and r["verdict"] in ("pass", "fail")]
    return sum(1 for r in grad if r.get("postbacc")), len(grad)


def rule_line(rows: list[dict]) -> str:
    """The sentence about the federal test that fits this profile's summary box."""
    ug = undergrad(rows)
    if counts(ug)["decided"]:
        text = RULE_UNDERGRADUATE
    elif counts(headline_rows(rows)[0])["decided"] or not ug:
        # Verdicts on graduate programs only, or a school that lists graduate programs only.
        n, of = postbacc(rows)
        text = RULE_GRADUATE if not n else RULE_POSTBACC if n == of else RULE_GRADUATE_MIXED
    else:
        text = RULE_NO_VERDICT
    return f'<p class="sum__rule">{text} {_RULE_LINK}</p>'


def summary(meta: dict, rows: list[dict], bench, net_price) -> str:
    """The earnings verdict with its coverage in one box.

    The headline counts undergraduate programs, as the site's headline does: the federal
    earnings-premium test compares them with high-school graduates, so the figure means what it
    says. Graduate comparisons stay in the table, labelled. A school with verdicts only on
    graduate programs falls back to all programs, with that stated."""
    name = esc(meta["name"])
    st = esc(state_label(meta["state"])) if known_state(meta["state"]) else ""
    line = f"a typical {st} high-school graduate" if st else "a typical high-school graduate"
    bench_txt = f" (about {money(bench)} a year)" if bench is not None else ""
    all_c = counts(rows)
    scope, scoped = headline_rows(rows)
    c = counts(scope) if counts(scope)["decided"] else all_c
    kind = "undergraduate programs" if scoped else "programs"
    total = c["total"]

    if c["decided"]:
        fig = (
            f'<div class="kf__figure"><span class="kf__num">{c["pass"]:,}</span>'
            f'<span class="kf__of">of {c["decided"]:,} assessed '
            f"{kind if c['decided'] != 1 else kind[:-1]}</span></div>"
        )
        verb = "has" if c["pass"] == 1 else "have"
        text = f"{verb} graduates earning more than {line}{bench_txt}."
        if c["fail"]:
            text += f" {c['fail']:,} fall{'s' if c['fail'] == 1 else ''} short."
        qual = [f"<b>{c['decided']:,} of {total:,} {kind} could be assessed.</b>"]
        rest = rest_line(c, total - c["decided"])
        if rest:
            qual.append(rest)
        if c["one_year"]:
            qual.append(
                f"{plural(c['one_year'], 'verdict')} use{'s' if c['one_year'] == 1 else ''} "
                "1-year earnings, an earlier career stage."
            )
        n_grad = sum(1 for r in rows if r.get("grad"))
        if scoped and n_grad:
            qual.append(f"The {n_grad:,} graduate programs are in the table.")
        n_nc = sum(1 for r in rows if r.get("noncredential"))
        if n_nc:
            qual.append(
                f"The {plural(n_nc, 'non-credential program')} (teacher certification, preparatory "
                f"coursework) {'is' if n_nc == 1 else 'are'} in the table, outside this count."
            )
        if not scoped and c["grad_decided"]:
            n, of = postbacc(rows)
            if not n:
                qual.append(
                    "These are graduate programs, compared with the high-school line, which is not "
                    "the federal test for them."
                )
            elif n < of:
                qual.append(
                    "These are graduate programs, compared with the high-school line. The federal test "
                    f"uses that line for only {n:,} of them, the post-baccalaureate "
                    f"certificate{'s' if n > 1 else ''}."
                )
            else:
                what = "This is a" if n == 1 else "These are"
                qual.append(
                    f"{what} post-baccalaureate certificate{'' if n == 1 else 's'}, which the federal "
                    "test also compares with high-school graduates."
                )
    else:
        fig = '<p class="kf__none">No earnings verdict</p>'
        reported = total - c["none"]
        if c["nobench"]:
            why = (
                "ED&rsquo;s data gives none for this school"
                if meta.get("in_institution_file")
                else "ED&rsquo;s current institution file has no record of the school, often a sign "
                "it has closed or merged"
            )
            whose = (
                f"{name}&rsquo;s one program"
                if total == 1
                else f"{c['nobench']:,} of {name}&rsquo;s {total:,} programs"
            )
            text = (
                f"ED publishes graduate earnings for {whose}, but there is no state high-school "
                f"benchmark to compare them with: {why}."
            )
        elif reported and total == 1:
            text = (
                f"ED reports {name}&rsquo;s one program, but publishes no graduate earnings for it, "
                "so it cannot be compared with the high-school line."
            )
        elif reported:
            text = (
                f"ED reports {reported:,} of {name}&rsquo;s {total:,} programs, but publishes graduate "
                "earnings for none of them, so none can be compared with the high-school line."
            )
        else:
            many = total != 1
            text = (
                f"ED lists {f'{total:,} programs' if many else 'one program'} for {name} but reports "
                f"no graduate counts, earnings or debt for {'any of them' if many else 'it'}."
            )
        qual = []
        if c["nobench"] or reported:
            qual.append(f"<b>0 of {total:,} programs could be assessed.</b>")
            qual.append(rest_line(c, total, every=True))
        qual.append(
            "This describes what ED published, not how the school&rsquo;s programs perform."
        )

    if net_price and net_price.get("avg") is not None:
        cost = (
            '<p class="sum__cost"><span class="sum__costlab">Average net price, all families</span>'
            f'<span class="sum__costfig">{money(net_price["avg"])}</span> a year '
            '<a href="#cost">By family income</a></p>'
        )
    else:
        cost = (
            '<p class="sum__cost"><span class="sum__costlab">Average net price, all families</span>'
            '<span class="sum__na">not reported</span></p>'
        )
    return (
        '    <div class="kf sum" role="group" aria-labelledby="sum-label">\n'
        '      <p class="kf__label" id="sum-label">Graduate earnings</p>\n'
        f"      {fig}\n"
        f'      <p class="kf__text">{text}</p>\n'
        f'      <p class="kf__qual">{" ".join(qual)}</p>\n'
        "    </div>\n"
        f"    {rule_line(rows)}\n"
        f"    {cost}\n"
    )


# The years the cost total starts at follow the school's usual undergraduate credential (audit V19:
# a certificate school shown "over 4 years" overstated the cost fourfold). Only these three have a
# set length. Non-credential programs (ED level 99) and any other label do not count towards the
# usual credential, so they never bring a length of their own.
CRED_YEARS = {
    "Undergraduate Certificate or Diploma": 1,
    "Associate's Degree": 2,
    "Bachelor's Degree": 4,
}


def default_years(rows: list[dict]) -> int:
    """The cost section's starting years: the length of the undergraduate credential the school
    lists the most programs in.

    A tie used to go to whichever credential a Python set yielded first, which follows the
    per-process string hash, so two builds of the same data could start the same page at different
    years (found 11 October 2026). A tie now goes to the credential with more reported completions
    (IPEDS award counts), compared only when every tied program reports one: a missing count is not
    read as zero. Otherwise, or on equal completions, the shorter credential. With no credential of
    set length, 1 year, so the total equals the yearly price."""
    ug = [r for r in rows if not r.get("grad") and r.get("credential") in CRED_YEARS]
    if not ug:
        return 1
    n: dict[str, int] = {}
    for r in ug:
        n[r["credential"]] = n.get(r["credential"], 0) + 1
    top = max(n.values())
    tied = sorted((c for c, k in n.items() if k == top), key=CRED_YEARS.__getitem__)
    if len(tied) == 1:
        return CRED_YEARS[tied[0]]
    done = {c: [r.get("completers") for r in ug if r["credential"] == c] for c in tied}
    if any(v is None for vals in done.values() for v in vals):
        return CRED_YEARS[tied[0]]
    most = max(sum(vals) for vals in done.values())
    return min(CRED_YEARS[c] for c in tied if sum(done[c]) == most)


def cost_section(meta: dict, rows: list[dict], net_price) -> str:
    _, release = _consts()
    if not net_price or (
        net_price.get("avg") is None
        and not any(b is not None for b in net_price.get("brackets") or [])
    ):
        return (
            '    <section id="cost" aria-labelledby="cost-h">\n'
            '      <h2 id="cost-h">What it would cost</h2>\n'
            '      <p class="cost__empty">ED reports no net price for this school, so there is no cost '
            "figure to show. Its own cost page, or its net price calculator, is the place to check.</p>\n"
            "    </section>\n"
        )
    brackets = list(net_price.get("brackets") or [None] * 5)
    avg = net_price.get("avg")
    years = default_years(rows)
    band_opts = "".join(
        f'<option value="{i}"{"" if b is not None else " disabled"}>'
        f"{lab if b is not None else lab + ' (not reported)'}</option>"
        for i, (lab, b) in enumerate(zip(NP_LABELS, brackets, strict=False))
    )
    avg_opt = (
        '<option value="-1" selected>All families (average)</option>' if avg is not None else ""
    )
    yr_opts = "".join(
        f'<option value="{y}"{" selected" if y == years else ""}>{y} year{"" if y == 1 else "s"}</option>'
        for y in (1, 2, 3, 4, 5, 6)
    )
    first = avg if avg is not None else next(b for b in brackets if b is not None)
    first_lab = (
        "Average for all families"
        if avg is not None
        else f"For families earning {NP_LABELS[brackets.index(first)].lower()}"
    )
    rows_html = "".join(
        f"<tr><td>{lab}</td><td class='num'>{money(b)}</td></tr>"
        for lab, b in zip(NP_LABELS, brackets, strict=False)
        if b is not None
    )
    if avg is not None:
        rows_html += f"<tr><td><b>All families (average)</b></td><td class='num'><b>{money(avg)}</b></td></tr>"
    neg = any(v is not None and v < 0 for v in brackets + [avg])
    neg_note = (
        '<p class="cost__assume">A negative net price means grant aid exceeded the published cost '
        "for that income band: a typical student received more than they paid. It is what ED "
        "reports, not an error.</p>"
        if neg
        else ""
    )
    # 254 schools in the November 2026 release, up from 154: Baylor's under-$30k band reads $45,498
    # beside $24,146 for the next band. It is ED's figure and is shown as published, with a word.
    low, next_up = brackets[0], brackets[1]
    uneven = (
        low is not None and next_up is not None and low > next_up * 1.25 and low - next_up > 2000
    )
    uneven_note = (
        f'<p class="cost__assume">ED reports a higher net price for the lowest income band than for '
        f"the next one up ({money(low)} against {money(next_up)}). That is unusual, but it is what ED "
        "reports, so check it with the school&rsquo;s own net price calculator.</p>"
        if uneven
        else ""
    )
    data = {"brackets": brackets, "avg": avg, "labels": NP_LABELS}
    return f"""    <section id="cost" aria-labelledby="cost-h">
      <h2 id="cost-h">What it would cost</h2>
      <p>Net price is the yearly cost after grants and scholarships, as reported for students who
        received federal aid.</p>
      <div class="cost">
        <fieldset class="cost__inputs"><legend>Work out a total</legend>
          <div class="cost__field"><label for="c-inc">Family income</label><select id="c-inc">{avg_opt}{band_opts}</select></div>
          <div class="cost__field"><label for="c-yrs">Years of study</label><select id="c-yrs">{yr_opts}</select></div>
        </fieldset>
        <div class="cost__out" id="c-out" role="status" aria-live="polite">
          <p class="cost__band" id="c-band">{first_lab}</p>
          <p class="cost__fig"><span class="cost__num" id="c-per">{money(first)}</span> a year</p>
          <p class="cost__total" id="c-total">About {money(first * years)} over {years} year{"" if years == 1 else "s"}, if price and aid stay the same.</p>
        </div>
      </div>
      <p class="cost__assume">This multiplies the reported yearly net price by the years you choose. It
        is not a quote or a prediction: it leaves out interest, price rises and the chance of taking
        longer to finish.</p>
      {neg_note}
      {uneven_note}
      <details class="more"><summary>Net price for every income band</summary>
        <div class="tscroll" tabindex="0" role="region" aria-label="Net price by family income"><table class="t"><thead><tr><th>Family income</th><th class="num">Net price per year</th></tr></thead><tbody>{rows_html}</tbody></table></div>
        <p class="chart-src">College Scorecard, release {release}. Bands with no figure were not reported by the school.</p>
      </details>
      <script type="application/json" id="c-data">{_island(data)}</script>
      <script>
      (function () {{
        var D = JSON.parse(document.getElementById("c-data").textContent);
        var inc = document.getElementById("c-inc"), yrs = document.getElementById("c-yrs");
        var money = function (n) {{ return (n < 0 ? "-$" : "$") + Math.abs(Math.round(n)).toLocaleString(); }};
        function render() {{
          var i = parseInt(inc.value, 10), y = parseInt(yrs.value, 10);
          var per = i < 0 ? D.avg : D.brackets[i];
          var band = i < 0 ? "Average for all families" : "For families earning " + D.labels[i].toLowerCase();
          document.getElementById("c-band").textContent = band;
          document.getElementById("c-per").textContent = money(per);
          document.getElementById("c-total").textContent = "About " + money(per * y) + " over " + y +
            (y === 1 ? " year" : " years") + ", if price and aid stay the same.";
        }}
        inc.addEventListener("change", render); yrs.addEventListener("change", render);
      }})();
      </script>
    </section>
"""


def program_notes(meta: dict, c: dict) -> str:
    """Notes that change how the table reads. Visible, never in an expandable section (R2)."""
    notes = []
    if c["one_year"]:
        notes.append(
            "Earnings are measured four years after graduating where ED publishes them. Where it "
            'does not, the one-year figure is shown and marked <span class="tw-oneyr">1-year '
            "earnings</span>. The two are different career stages and should not be compared as if "
            "measured at the same time."
        )
    if c["grad_decided"]:
        finding = '<a href="/findings/stats-grad-exposure/">the graduate finding</a>'
        marked = "marked <b>above</b> or <b>below HS line</b>"
        n = c["postbacc_decided"]
        if n and n == c["grad_decided"]:
            notes.append(
                "Post-baccalaureate certificates are compared with the same high-school line and "
                f"{marked}. The federal rule compares them with high-school graduates too."
            )
        else:
            but = (
                " Post-baccalaureate certificates are the exception: the rule compares them with "
                "high-school graduates."
                if n
                else ""
            )
            notes.append(
                f"Graduate programs are compared with the same high-school line and {marked}. The "
                "federal rule compares them with bachelor&rsquo;s-degree holders instead; see "
                f"{finding}.{but}"
            )
    if meta.get("shared"):
        k = meta["shared"]
        notes.append(
            f"{plural(k, 'program')} {'is' if k == 1 else 'are'} reported by ED once for every campus "
            f"under one federal ID (OPEID {esc(meta.get('opeid6') or '')}), so the same earnings and "
            "debt appear on each of those campuses&rsquo; pages. Truewise&rsquo;s totals count such "
            "a program once."
        )
    return "".join(f'      <p class="note">{n}</p>\n' for n in notes)


def program_links_note(rows: list[dict]) -> str:
    """Where a program's name leads, on a profile with programs that have a page of their own. The end
    of the section's introduction: from 1100px the section is a grid with one place for a paragraph,
    so a second one would print on top of the first."""
    k = sum(bool(r.get("page")) for r in rows)
    if not k:
        return ""
    return (
        f" A program&rsquo;s name opens its own page where it has one ({k:,} here), and otherwise "
        "the page for its major."
    )


def program_intro(bench, of_state: str) -> tuple[str, str]:
    """(introduction, caption). Without a benchmark nothing is compared, so neither may say
    "against a typical <state> high-school graduate" (review, 27 September)."""
    if bench is not None:
        return (
            f"Median earnings of each program&rsquo;s graduates against a typical {esc(of_state)}"
            f"high-school graduate ({money(bench)} a year).",
            f"Programs by earnings versus a typical {of_state}high-school graduate.",
        )
    return (
        "Median earnings of each program&rsquo;s graduates, where ED publishes them. There is "
        "no state high-school benchmark for this school, so no verdict is possible.",
        "Programs and their published earnings. No benchmark, so no verdicts.",
    )


def sources_section(meta: dict, bench) -> str:
    report_url, release = _consts()
    return f"""    <section id="sources" aria-labelledby="sources-h">
      <h2 id="sources-h">Sources and definitions</h2>
      <ul class="srcs">
        <li>U.S. Department of Education, College Scorecard, release {release}. Earnings are
          medians for graduates who received federal aid. Debt is federal loans only.</li>
        <li>{"The high-school line is ED&rsquo;s state benchmark, " + money(bench) + " a year." if bench is not None else "ED gives no state high-school benchmark for this school."}</li>
        <li><b>Earnings not published</b>: ED reports the program but no earnings figure, usually
          because too few graduates were measured. <b>Nothing reported</b>: ED lists the program with
          no figures at all. Neither is a judgement of the program.</li>
        <li><b>Debt as years of gain</b> is median federal debt divided by how much more graduates
          earn per year than a typical high-school graduate. It is not a repayment time.</li>
      </ul>
      <p class="src-links"><a href="/compare/">Compare with another college</a> &middot; <a href="{report_url}">Report an error</a> &middot; <a href="/methodology/">Methodology</a></p>
    </section>
"""


NAV = [("cost", "Cost"), ("programs", "Programs"), ("sources", "Sources")]


def nav_items(
    about: bool = False, compare: bool = False, same: bool = False
) -> list[tuple[str, str]]:
    """The section links, in page order. About the college and Colleges to compare (November
    2026) are on every live profile; a page built without them keeps the three it always had.
    The same programs at other colleges (pipeline/same_programs.py) comes first where it is
    served: profiles with no undergraduate verdict."""
    items = [("elsewhere", "Same programs")] if same else []
    items.append(("cost", "Cost"))
    if about:
        items.append(("about", "About"))
    items.append(("programs", "Programs"))
    if compare:
        items.append(("compare", "Compare"))
    items.append(("sources", "Sources"))
    return items


def rail(meta: dict, c: dict, net_price, nav: list[tuple[str, str]] | None = None) -> str:
    where = ", ".join(p for p in (meta.get("city"), state_label(meta["state"])) if p)
    facts = [("Location", where)]
    if meta.get("control"):
        facts.append(("Type", meta["control"]))
    facts.append(("All programs with a verdict", f"{c['decided']:,} of {c['total']:,}"))
    avg = (net_price or {}).get("avg")
    facts.append(
        (
            "Average net price, all families",
            f"{money(avg)} a year" if avg is not None else "not reported",
        )
    )
    facts.append(("Data", f"College Scorecard, {_consts()[1]}"))
    dl = "".join(f"<dt>{esc(k)}</dt><dd>{esc(v)}</dd>" for k, v in facts)
    links = "".join(f'<li><a href="#{i}">{t}</a></li>' for i, t in nav or NAV)
    return (
        f'    <aside class="rail" aria-label="{esc(meta["name"])} at a glance"><div class="rail__inner">'
        f"<h2>On this page</h2><ul>{links}</ul>"
        f'<h2 class="rail__h2">At a glance</h2><dl>{dl}</dl></div></aside>\n'
    )
