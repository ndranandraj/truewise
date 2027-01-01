"""What the monitor of ED's FVT/GE reporting list may conclude, and what it must do about it.

ED replaces this list on its announcement page without notice, and the finding is built from one
registered version at a time. This module holds the rules (the monitor contract, version 5, decided
8 November 2026). It touches no network, no GitHub and no file: pipeline.fvtge_monitor_run does that and
passes in what it got, so every state can be tested.

Three signals are kept apart and never stand in for one another:
  * execution: did the run finish and deliver every issue action? (decided in fvtge_monitor_run)
  * source checks: did every required request succeed, with usable content?
  * review: is something waiting for a person?

Rules that are easy to break:
  * "Unchanged" needs the page understood, every link on it known, the newest registered release still
    linked, and that file downloaded with its registered checksum. Anything less is not unchanged.
  * A failure of one request never hides what another showed. Every observation is kept.
  * Absence of evidence resolves nothing. A fact on `main` resolves an observation; a reversal on ED's
    side is only reported, and resolves it once a person has closed the issue.
  * An unknown clock is unknown. No earlier success is invented, and no deadline is computed from it.
  * Dates are UTC, and a period is counted in dates, so a run that starts a few minutes early or late
    does not change what is due.
"""

from __future__ import annotations

import copy
import datetime as dt
import html
import json
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from hashlib import sha256
from urllib.parse import urljoin, urlsplit

from pipeline.build_fvtge_source import ANNOUNCEMENT, EarlierList, Release
from pipeline.fvtge_report_reader import Inspection, compare, inspect

HOST = "fsapartners.ed.gov"
PAGE_SAYS = ("GENERAL-26-49", "List of Institutions That Previously Submitted FVT/GE Data")
SPREADSHEET = r"[^\"'#?]+\.(?:xlsx|xlsm|xlsb|xls|ods|csv|zip)"

STATES = {
    1: "could not check",
    2: "page not understood",
    3: "verified unchanged",
    4: "new version",
    5: "registered file changed",
    6: "download not usable",
    7: "newest registered link gone",
}
HEADLINE_ORDER = (1, 2, 6, 5, 7, 4, 3)  # which one leads the report; it never removes another
SOURCE_FAILURES = {1, 2, 6}

PAGE, REGISTERED, CANDIDATE = "announcement page", "registered workbook", "candidate workbook"
NEW, CHANGED, GONE, FAILURE = "new version", "changed file", "withdrawn link", "check failure"
TITLES = {
    NEW: "FVT/GE list: ED has posted a version that is not registered",
    CHANGED: "FVT/GE list: a registered file now has different contents",
    GONE: "FVT/GE list: ED's page no longer links the newest registered version",
    FAILURE: "FVT/GE list: the source could not be checked",
}

# ---- cadence (Truewise's policy, not ED's timetable) --------------------------------------------
WEEKLY, DAILY, MONTHLY = "weekly", "daily", "monthly"
EVERY = {WEEKLY: 7, DAILY: 1, MONTHLY: 30}  # days from the last attempted check to the next
SILENCE = {WEEKLY: 14, DAILY: 2, MONTHLY: 45}  # days without a successful check before an issue
DEADLINE_WINDOW = (dt.date(2027, 1, 1), dt.date(2027, 1, 31))
REMIND_EVERY = 7


class BadMarker(ValueError):
    """One of the monitor's own issues cannot be read, so what is unresolved is not known."""


def normal(url: str) -> str:
    """An address without its query or fragment, so the same file is recognised however it is linked."""
    u = urlsplit(url)
    return f"{u.scheme.lower()}://{u.netloc.lower()}{u.path}"


def days(later: dt.datetime, earlier: str) -> int:
    return (later.date() - dt.datetime.fromisoformat(earlier).date()).days


@dataclass(frozen=True)
class Fetch:
    """One GET, whatever came of it. `error` is short and stable, so the same failure reads the same
    tomorrow; `detail` is what the library said."""

    what: str
    url: str
    ok: bool
    error: str = ""
    detail: str = ""
    status: int | None = None
    final_url: str | None = None
    content_type: str | None = None
    at: str = ""
    attempts: int = 1
    body: bytes = field(default=b"", repr=False)

    def as_dict(self) -> dict:
        out = {k: v for k, v in vars(self).items() if k != "body"}
        got = len(self.body) if self.ok else None
        return {
            "method": "GET",
            **out,
            "bytes": got,
            "sha256": sha256(self.body).hexdigest() if self.ok else None,
        }


@dataclass(frozen=True)
class Registry:
    """The releases and earlier lists Truewise has looked at, as they are on `main`."""

    releases: tuple[Release, ...]
    unused: tuple[EarlierList, ...] = ()

    @property
    def newest(self) -> Release:
        """The release a check is made against: the latest one no person has marked withdrawn."""
        live = [r for r in self.releases if r.withdrawn is None]
        if not live:
            raise ValueError("every registered release is marked withdrawn")
        return max(live, key=lambda r: r.compiled)

    def at(self, url: str) -> list[Release | EarlierList]:
        return [r for r in (*self.releases, *self.unused) if normal(r.url) == url]

    def shas(self, url: str) -> set[str]:
        return {r.sha256 for r in self.at(url)}

    def with_sha(self, sha: str) -> list[Release | EarlierList]:
        return [r for r in (*self.releases, *self.unused) if r.sha256 == sha]


def read_page(text: str, final_url: str) -> tuple[tuple[str, ...], str]:
    """(the spreadsheets the announcement links, what is wrong). A page is understood only if it names
    itself and its list, and links at least one spreadsheet."""
    plain = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text)))
    missing = [s for s in PAGE_SAYS if s not in plain]
    if missing:
        return (), "the page does not say " + " or ".join(f'"{m}"' for m in missing)
    found = re.findall(
        rf"<a\b[^>]*?\bhref\s*=\s*[\"']({SPREADSHEET})(?:[#?][^\"']*)?[\"']", text, re.I
    )
    links = tuple(dict.fromkeys(normal(urljoin(final_url, html.unescape(h))) for h in found))
    return links, "" if links else "the page links no spreadsheet"


@dataclass(frozen=True)
class File:
    """A workbook this run asked for. `result`: intact, changed, new, not usable, not downloaded."""

    fetch: Fetch
    result: str
    inspection: Inspection | None = None


@dataclass
class Look:
    """Everything one run saw at ED."""

    requests: list[Fetch]
    links: tuple[str, ...] | None  # None: the page was not fetched or not understood
    files: dict[str, File]
    states: list[dict]

    @property
    def failing(self) -> list[dict]:
        return [
            {"what": s["what"], "url": s["url"], "error": s["detail"]}
            for s in self.states
            if s["state"] in SOURCE_FAILURES
        ]

    @property
    def unchanged(self) -> bool:
        return any(s["state"] == 3 for s in self.states)


def look(get: Callable[[str, str], Fetch], registry: Registry, recheck: Iterable[str] = ()) -> Look:
    """Make the run's requests, each whatever became of the others, and say which states they show.
    `recheck` are registered addresses with an unresolved change, which only a new download can settle."""
    newest = registry.newest
    newest_url = normal(newest.url)
    states: list[dict] = []

    def state(n: int, what: str, url: str, detail: str) -> None:
        states.append({"state": n, "name": STATES[n], "what": what, "url": url, "detail": detail})

    page = get(PAGE, ANNOUNCEMENT)
    requests, links = [page], None
    if not page.ok:
        state(1, PAGE, page.url, page.error)
    else:
        found, problem = read_page(page.body.decode("utf-8", "replace"), page.final_url or page.url)
        if problem:
            state(2, PAGE, page.final_url or page.url, problem)
        else:
            links = found

    candidates = [u for u in links or () if not registry.at(u)]
    files: dict[str, File] = {}
    wanted = [(REGISTERED, u) for u in dict.fromkeys((newest_url, *map(normal, recheck)))]
    for what, url in wanted + [(CANDIDATE, u) for u in candidates]:
        f = get(what, url)
        requests.append(f)
        seen = inspect(f.body, registry.releases) if f.ok else None
        if what == CANDIDATE:
            state(4, what, url, "linked on ED's page and not in the registry")
        if seen is None:
            files[url] = File(f, "not downloaded")
            state(1, what, url, f.error)
        elif not seen.usable:
            files[url] = File(f, "not usable", seen)
            state(6, what, url, "the download is not a usable workbook")
        elif what == CANDIDATE:
            files[url] = File(f, "new", seen)
        else:
            held = {newest.sha256} if url == newest_url else registry.shas(url)
            files[url] = File(f, "intact" if seen.sha256 in held else "changed", seen)
            if seen.sha256 not in held:
                state(5, what, url, f"SHA-256 is now {seen.sha256}")

    if links is not None and newest_url not in links and not candidates:
        state(7, PAGE, newest_url, "every link on ED's page is an older registered version")
    if not states and links is not None and newest_url in links:
        state(3, PAGE, newest_url, "every link is known, and the newest file is as registered")
    return Look(requests, links, files, states)


# ---- observations: what waits for a person ------------------------------------------------------
# status: pending, or reversed (ED undid it and nobody has closed the issue) -> unresolved;
#         resolved (a fact on main) or settled (reversed, then closed by a person) -> final.
UNRESOLVED = ("pending", "reversed")


def unresolved(observations: Iterable[dict]) -> list[dict]:
    return [o for o in observations if o["status"] in UNRESOLVED]


def about(file: File, newest: File | None) -> list[str]:
    """What a downloaded list says, for the person who will review it. Never a finding."""
    x = file.inspection
    if file.result == "not downloaded":
        return [f"Counts unavailable: the download failed ({file.fetch.error})."]
    if file.result == "not usable":
        return ["Counts unavailable: the download is not a usable workbook."]
    out = [f"ED compiled it: {x.compiled or 'unknown'}. ED's update line: {x.updated or 'none'}."]
    for c in x.checks:
        if c.name == "registered" or c.status == "passed":
            continue
        out.append(f"Check of {c.name}: {c.status}" + (f" ({c.why})." if c.why else "."))
        out += [f"- {code(f)}" for f in c.found[:5]]
        if len(c.found) > 5:
            out.append(f"- and {len(c.found) - 5:,} more")
    for c in x.counts or ():
        out.append(
            f"{c.cycle[0].upper()}{c.cycle[1:]}: {c.missing:,} of {c.of:,} {c.of_what} have at least one "
            f"of {c.components} components not submitted."
        )
    if x.counts is None:
        out.append(f"Counts unavailable ({x.counts_unavailable}).")
    if newest is None or newest.inspection is None or newest.result != "intact":
        out.append(
            "Comparison with the newest registered list unavailable: it was not read intact."
        )
    else:
        c, why = compare(x, newest.inspection)
        out.append(
            f"Listed: {c.listed_now:,} institutions, {c.listed_before:,} in the newest registered list; "
            f"{len(c.added):,} added, {len(c.removed):,} no longer listed."
            if c
            else f"Comparison with the newest registered list unavailable: {why}."
        )
    return out


def observe(seen: Look, registry: Registry, now: dt.datetime) -> list[dict]:
    """This run's observations that need a person."""
    newest = registry.newest
    newest_file = seen.files.get(normal(newest.url))
    out = []

    def add(kind: str, url: str, sha: str | None, compiled: str | None, says: list[str]) -> None:
        out.append(
            {
                "kind": kind,
                "url": url,
                "compiled": compiled,
                "sha256": [sha] if sha else [],
                "first_seen": now.isoformat(),
                "last_seen": now.isoformat(),
                "status": "pending",
                "says": says,
            }
        )

    for s in seen.states:
        f = seen.files.get(s["url"])
        x = f.inspection if f and f.result not in ("not downloaded", "not usable") else None
        if s["state"] == 4:
            says = about(f, newest_file)
            same = registry.with_sha(x.sha256) if x else []
            if same:
                says.insert(0, f"Its bytes are the same as the list compiled {same[0].compiled}.")
            if normal(newest.url) not in seen.links:
                says.append(f"The newest registered list ({newest.compiled}) is no longer linked.")
            add(NEW, s["url"], x and x.sha256, x and x.compiled, says)
        elif s["state"] == 5:
            held = ", ".join(f"`{h}`" for h in sorted(registry.shas(s["url"])))
            says = [f"Registered SHA-256: {held}.", *about(f, newest_file)]
            add(CHANGED, s["url"], x.sha256, x.compiled, says)
        elif s["state"] == 7:
            f = newest_file
            says = [
                f"ED's page links {len(seen.links)} spreadsheets, all older registered versions. This "
                "says what was seen, not why: ED may have withdrawn the list, moved it or made an error.",
                f"At its registered address the file is: {f.result}"
                + (f" ({f.fetch.error})." if f.result == "not downloaded" else "."),
            ]
            add(GONE, s["url"], newest.sha256, newest.compiled, says)
    return out


def judge(o: dict, registry: Registry, seen: Look | None) -> str:
    """resolved (a fact on main), present, reversed (ED undid it), or unknown (not seen this run)."""
    url = o["url"]
    links = seen.links if seen else None
    if o["kind"] == NEW:
        held = registry.shas(url)
        if held and (not o["sha256"] or held & set(o["sha256"])):
            return "resolved"
        return "unknown" if links is None else "present" if url in links else "reversed"
    if o["kind"] == CHANGED:
        if o["sha256"][-1] in registry.shas(url):
            return "resolved"
        f = seen.files.get(url) if seen else None
        if f is None or f.result not in ("intact", "changed"):
            return "unknown"
        return "reversed" if f.result == "intact" else "present"
    its = [r for r in registry.releases if r.compiled == o["compiled"]]
    if any(r.withdrawn for r in its):
        return "resolved"
    if links is None:
        return "unknown"
    newest = registry.newest
    if newest.compiled > o["compiled"] and normal(newest.url) in links:
        return "resolved"
    return "reversed" if url in links else "present"


def settled_by(o: dict, registry: Registry, accepted: Callable[[str], str]) -> str:
    """The fact on `main` that resolved an observation, for the one comment that says so."""
    if o["kind"] == GONE:
        for r in registry.releases:
            if r.compiled == o["compiled"] and r.withdrawn:
                w = r.withdrawn
                return f"marked withdrawn on {w.decided}: {code(w.reason)}"
        return f"a newer list is registered, {accepted(registry.newest.sha256)}"
    held = registry.shas(o["url"])
    sha = next((h for h in reversed(o["sha256"]) if h in held), min(held))
    return f"registered, {accepted(sha)}"


# ---- cadence ------------------------------------------------------------------------------------


def mode(now: dt.datetime, waiting: bool) -> tuple[str, str]:
    """(cadence, why). An unresolved observation overrides the date."""
    first, last = DEADLINE_WINDOW
    if waiting:
        return DAILY, "an observation is waiting for review"
    if now.date() < first:
        return WEEKLY, "before ED's deadline window"
    if now.date() <= last:
        return DAILY, "ED's deadline window, 1 to 31 January 2027"
    return MONTHLY, "after ED's deadline window"


def deadline(cadence: dict, last_success: str | None) -> dt.date | None:
    """The date by which a successful check is needed, or None when the last one is unknown."""
    if last_success is None:
        return None
    if cadence["cap"]:
        return dt.date.fromisoformat(cadence["cap"])
    last = dt.datetime.fromisoformat(last_success).date()
    return last + dt.timedelta(days=SILENCE[cadence["name"]])


def move(cadence: dict | None, name: str, now: dt.datetime, last_success: str | None) -> dict:
    """The cadence after a change of mode. Tightening never moves an existing deadline later, and never
    calls a check missed before one was due; loosening counts from the last success, not from today."""
    if cadence and cadence["name"] == name:
        return cadence
    new = {"name": name, "since": now.isoformat(), "cap": None}
    if cadence and SILENCE[name] < SILENCE[cadence["name"]]:
        old = deadline(cadence, last_success)
        if old:
            new["cap"] = min(old, now.date() + dt.timedelta(days=SILENCE[name])).isoformat()
    return new


def due(
    cadence: dict, last_attempt: str | None, now: dt.datetime, manual: bool
) -> tuple[bool, str]:
    if manual:
        return True, "started by hand"
    if last_attempt is None:
        return True, "no earlier check is on record"
    if cadence["name"] == DAILY:
        return True, "checked every day in this mode"
    ago, every = days(now, last_attempt), EVERY[cadence["name"]]
    if ago >= every:
        return True, f"{ago} days since the last attempted check"
    return False, f"none due: {ago} of {every} days since the last attempted check"


# ---- issues -------------------------------------------------------------------------------------


def code(text: str, most: int = 300) -> str:
    """Text from outside, as inline code: it cannot mention anybody, link or break the page."""
    flat = re.sub(r"\s+", " ", str(text)).replace("`", "'").strip()
    return f"`{flat[:most]}{'...' if len(flat) > most else ''}`"


def marker(data: dict) -> str:
    """The line the monitor reads back from its own issue. Escaped so nothing in it can end the
    comment early."""
    said = json.dumps(data, sort_keys=True, ensure_ascii=True)
    said = said.replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<!-- fvtge-monitor {said} -->"


def read_marker(body: str | None, number: int) -> dict:
    m = re.search(r"<!-- fvtge-monitor (\{.*\}) -->\s*\Z", body or "")
    try:
        data = json.loads(m.group(1))
        dt.datetime.fromisoformat(data["reminded"])
        if data["class"] == FAILURE:
            need, parts = {"what", "url", "error"}, data["failing"]
            if data["status"] not in ("failing", "recovered"):
                raise ValueError
        else:
            need = {
                "kind",
                "url",
                "compiled",
                "sha256",
                "first_seen",
                "last_seen",
                "status",
                "says",
            }
            parts = data["observations"]
        if data["class"] not in TITLES or any(need - set(p) for p in parts):
            raise ValueError
        return data
    except (AttributeError, KeyError, TypeError, ValueError):
        raise BadMarker(
            f"the monitor's own line in issue {number} is missing or damaged, so what it holds is unknown"
        ) from None


@dataclass(frozen=True)
class Issue:
    number: int
    open: bool
    created: str
    body: str
    marker: dict


@dataclass(frozen=True)
class Act:
    """One thing to do on GitHub. In a group, a later act is made only if the earlier ones were."""

    do: str  # open, update, comment, reopen, close
    issue_class: str
    number: int | None  # None: the issue this group opens
    text: str
    why: str


@dataclass
class _Draft:
    """One review issue while it is being worked out."""

    kind: str
    issue: Issue | None
    data: dict
    acts: list[Act] = field(default_factory=list)
    open: bool = True
    live: bool = True  # anything unresolved at the start, or added now

    def say(self, do: str, text: str, why: str) -> None:
        self.acts.append(Act(do, self.kind, self.issue and self.issue.number, text, why))


NEXT_STEPS = {
    NEW: "**What to do.** Download it, read ED's Overview and Technical notes, and register it in "
    "`RELEASES` (`pipeline/build_fvtge_source.py`) in a reviewed pull request, or list it in "
    "`UNUSED_LISTS` with the reason. Daily checks for it end at the first run after that merges.",
    CHANGED: "**What to do.** Compare the two files. If the new contents are right, register them for "
    "this address in a reviewed pull request.",
    GONE: "**What to do.** Look at ED's page. Only a person can say that ED withdrew a list: if it did, "
    "set `withdrawn` on that release, with the reason, in a reviewed pull request.",
}


def _versions(v: dict) -> str:
    return (
        f"ED's newest on the page: {v['seen']}. Newest registered: {v['registered']}. "
        f"Used by the live finding: {v['live']}."
    )


def _review_body(d: _Draft, versions: dict, run_url: str) -> str:
    out = []
    for o in d.data["observations"]:
        sha = f"`{o['sha256'][-1]}`" if o["sha256"] else "unknown (not downloaded)"
        out += [f"### {code(o['url'].rsplit('/', 1)[-1])}: {o['status']}", ""]
        out += [f"Release: {code(o['url'], 500)}", f"SHA-256: {sha}", ""]
        out += [f"First seen {o['first_seen'][:10]}, last seen {o['last_seen'][:10]} (UTC).", ""]
        out += [*o["says"], ""]
    out += [NEXT_STEPS[d.kind], "", _versions(versions), ""]
    out += [
        "Opened by the FVT/GE list monitor. Only a person closes this issue. It says what ED's page and "
        f"files showed, and is not a finding. Last updated by [this run]({run_url}).",
        "",
        marker(d.data),
    ]
    return "\n".join(out)


def plan_review(
    issues: list[Issue],
    seen: Look | None,
    registry: Registry,
    now: dt.datetime,
    versions: dict,
    run_url: str,
    accepted: Callable[[str], str],
) -> tuple[list[list[Act]], list[dict]]:
    """(what to do on the review issues, every observation with its status after this run)."""
    fresh = {(o["kind"], o["url"]): o for o in (observe(seen, registry, now) if seen else [])}
    drafts = []
    for issue in issues:
        data = copy.deepcopy(issue.marker)
        d = _Draft(data["class"], issue, data, open=issue.open)
        d.live = bool(unresolved(data["observations"]))
        drafts.append(d)
        for o in unresolved(data["observations"]):
            name = code(o["url"].rsplit("/", 1)[-1])
            verdict = judge(o, registry, seen)
            if verdict == "resolved":
                o["status"] = "resolved"
                if d.open:
                    d.say(
                        "comment",
                        f"**Resolved on `main`** ({settled_by(o, registry, accepted)}): "
                        f"{name} is dealt with in the registry. No more reminders. Close this issue when "
                        "you are ready.",
                        "the observation is resolved on main",
                    )
            elif verdict == "present":
                new = fresh.pop((o["kind"], o["url"]), None)
                moved = bool(new and new["sha256"] and new["sha256"][-1] not in o["sha256"])
                back = o["status"] == "reversed"
                o.update(status="pending", last_seen=now.isoformat())
                if new:
                    o["sha256"] += new["sha256"] if moved else []
                    o["compiled"] = new["compiled"] or o["compiled"]
                    if new["sha256"] or not o["sha256"]:
                        o["says"] = new["says"]
                if not d.open:
                    d.open, data["reminded"] = True, now.isoformat()
                    d.say(
                        "comment",
                        f"**Reopened.** {name} is still as reported and is not resolved on `main`.",
                        "say why it is reopened",
                    )
                    d.say("reopen", "", "closed while its observation is still there")
                elif back:
                    d.say(
                        "comment", f"**Back again.** {name} is as first reported.", "it came back"
                    )
                elif moved:
                    d.say(
                        "comment",
                        f"**New contents.** {name} was downloaded with SHA-256 `{o['sha256'][-1]}`.",
                        "the observation changed",
                    )
            elif verdict == "reversed":
                if not d.open:
                    o["status"] = "settled"
                elif o["status"] == "pending":
                    o["status"] = "reversed"
                    d.say(
                        "comment",
                        f"**Reversed on ED's side.** What was reported about {name} is no longer so. "
                        "Something ED published has changed twice, so checks stay daily until a person "
                        "closes this issue.",
                        "the observation reversed",
                    )
    for (kind, _), o in fresh.items():
        d = next((d for d in drafts if d.kind == kind and d.open), None)
        if d is None:
            data = {"class": kind, "observations": [o], "reminded": now.isoformat()}
            d = _Draft(kind, None, data)
            drafts.append(d)
            continue
        d.data["observations"].append(o)
        if d.issue is None:
            continue
        d.live = True
        d.say("comment", f"**Another one.** {code(o['url'], 500)}", "a further observation")

    groups = []
    for d in drafts:
        if not d.live:
            continue
        waiting = unresolved(d.data["observations"])
        if d.issue is None:
            d.say("open", _review_body(d, versions, run_url), "an observation needs a person")
        elif d.open and waiting and days(now, d.data["reminded"]) >= REMIND_EVERY:
            d.data["reminded"] = now.isoformat()
            lines = [f"- {code(o['url'], 500)}, first seen {o['first_seen'][:10]}" for o in waiting]
            d.say(
                "comment",
                "\n".join(["**Review reminder**", "", *lines, "", _versions(versions)]),
                "weekly review reminder",
            )
        if d.issue is not None and (d.open or d.data != d.issue.marker):
            d.say("update", _review_body(d, versions, run_url), "keep the issue current")
        if d.acts:
            groups.append(d.acts)
    return groups, [o for d in drafts for o in d.data["observations"]]


def _failing(failing: list[dict]) -> list[str]:
    return [f"- {f['what']}, {code(f['url'], 500)}: {code(f['error'])}" for f in failing]


def _failure_body(data: dict, clocks: str, run_url: str) -> str:
    if data["status"] == "recovered":
        said = ["The source can be checked again: every required request succeeded."]
    else:
        said = [
            "ED's page or files could not be checked. This says nothing about whether the list changed.",
            "",
            "In the last attempted check:",
            *(_failing(data["failing"]) or ["- nothing failed; no check has succeeded since"]),
        ]
    return "\n".join(
        [
            *said,
            "",
            clocks,
            "",
            "Opened by the FVT/GE list monitor, which closes it after a successful check. Last updated "
            f"by [this run]({run_url}).",
            "",
            marker(data),
        ]
    )


def plan_failure(
    issues: list[Issue],
    seen: Look | None,
    before: list[dict],
    now: dt.datetime,
    last_success: str | None,
    by: dt.date | None,
    run_url: str,
) -> list[list[Act]]:
    """What to do on the check-failure issue. `last_success` and `by` are as they stand after this run;
    `before` is what failed in the last attempted check, for a day on which none was due. In each group
    the issue's own text comes last, so it never says something was done that GitHub refused."""

    def act(do: str, number: int | None, text: str, why: str) -> Act:
        return Act(do, FAILURE, number, text, why)

    clocks = _since(last_success, by, now)
    if seen and not seen.failing:  # a successful source check, whatever is waiting for review
        groups = []
        for i in issues:
            done = {**i.marker, "status": "recovered", "failing": []}
            record = act(
                "update", i.number, _failure_body(done, clocks, run_url), "record the recovery"
            )
            said = "**Recovered.** Every required request succeeded with usable content."
            why = "the source could be checked again"
            if i.open:
                close = act("close", i.number, "", why)
                groups.append([act("comment", i.number, said, why), close, record])
            elif i.marker["status"] == "failing":  # a person closed it before the recovery
                groups.append([record])
        return groups

    failing = seen.failing if seen else before
    current = next((i for i in issues if i.open), None)
    if current is None:
        unknown = seen is not None and last_success is None
        if not unknown and not (by is not None and now.date() >= by):
            return []
        data = {
            "class": FAILURE,
            "status": "failing",
            "failing": failing,
            "reminded": now.isoformat(),
        }
        body = _failure_body(data, clocks, run_url)
        left = next((i for i in issues if i.marker["status"] == "failing"), None)
        if left is None:
            why = "the last successful check is unknown" if unknown else "the deadline has passed"
            return [[act("open", None, body, why)]]
        said = f"**Reopened.** The source has still not been checked successfully. {clocks}"
        return [
            [
                act("comment", left.number, said, "say why it is reopened"),
                act("reopen", left.number, "", "closed before the source recovered"),
                act("update", left.number, body, "keep the issue current"),
            ]
        ]

    data, acts = {**current.marker, "status": "failing"}, []
    if failing != data["failing"]:
        data["failing"] = failing
        said = "\n".join(["**What fails has changed.**", "", *_failing(failing)])
        acts.append(act("comment", current.number, said, "what fails has changed"))
    if days(now, data["reminded"]) >= REMIND_EVERY:
        data["reminded"] = now.isoformat()
        open_for = f"The issue has been open for {days(now, current.created)} days. {clocks}"
        said = "\n".join(["**Check-failure reminder**", "", *_failing(failing), "", open_for])
        acts.append(act("comment", current.number, said, "weekly check-failure reminder"))
    body = _failure_body(data, clocks, run_url)
    return [[*acts, act("update", current.number, body, "keep the issue current")]]


def _since(last_success: str | None, by: dt.date | None, now: dt.datetime) -> str:
    if last_success is None:
        return "The last successful check is unknown, so no deadline can be given."
    return (
        f"The last successful check was on {last_success[:10]}, {days(now, last_success)} days ago. "
        f"The next was needed by {by}."
    )


# ---- one run ------------------------------------------------------------------------------------
NO_HISTORY = {
    "last_success": None,
    "last_unchanged": None,
    "last_attempt": None,
    "last_failing": [],
    "failed_attempts": [],
    "cadence": None,
    "starts": None,
}


def _seen_newest(seen: Look | None, registry: Registry) -> str:
    """The newest list on ED's page, or why that is not known."""
    if seen is None:
        return "not looked at: no check was due"
    if seen.links is None:
        return "unknown: ED's page could not be read"
    found = []
    for url in seen.links:
        known = registry.at(url)
        x = seen.files[url].inspection if not known else None
        compiled = max(k.compiled for k in known) if known else x and x.compiled
        if not compiled:
            return "unknown: a version that is not registered could not be read"
        found.append((compiled, "" if known else ", not registered"))
    compiled, note = max(found)
    return f"compiled {compiled}{note}"


def assess(
    *,
    now: dt.datetime,
    registry: Registry,
    issues: list[Issue],
    history: dict | None,
    no_history: str,
    get: Callable[[str, str], Fetch],
    live: str,
    accepted: Callable[[str], str],
    manual: bool,
    run_url: str,
) -> tuple[dict, list[list[Act]]]:
    """One run: (its report, the issue actions it requires). `history` is the last completed run's
    `carry`, `live` the compile date the published finding uses, and `accepted` says which commit on
    `main` a checksum arrived with. Delivering the actions, and whether the run counts as completed, is
    the caller's part."""
    old = history or NO_HISTORY
    review = [i for i in issues if i.marker["class"] != FAILURE]
    failures = [i for i in issues if i.marker["class"] == FAILURE]
    held = [o for i in review for o in unresolved(i.marker["observations"])]
    moves = []

    def into(cadence: dict | None, waiting: bool, last_success: str | None) -> tuple[dict, str]:
        name, why = mode(now, waiting)
        new = move(cadence, name, now, last_success)
        if cadence and new is not cadence:
            by = deadline(new, last_success)
            moves.append(
                {
                    "from": cadence["name"],
                    "to": name,
                    "why": why,
                    "at": now.isoformat(),
                    "deadline": by.isoformat() if by else "unknown",
                }
            )
        return new, why

    cadence, _ = into(
        old["cadence"],
        any(judge(o, registry, None) != "resolved" for o in held),
        old["last_success"],
    )
    check, why_due = due(cadence, old["last_attempt"], now, manual)
    recheck = [o["url"] for o in held if o["kind"] == CHANGED]
    seen = look(get, registry, recheck) if check else None

    last_success = old["last_success"]
    if seen and not seen.failing:
        last_success = now.isoformat()
        cadence = {**cadence, "cap": None}
    newest = registry.newest
    withdrawn = [r for r in registry.releases if r.withdrawn]
    versions = {
        "seen": _seen_newest(seen, registry),
        "registered": f"compiled {newest.compiled}",
        "live": f"compiled {live}",
    }
    review_acts, observations = plan_review(
        review, seen, registry, now, versions, run_url, accepted
    )
    waiting = unresolved(observations)
    cadence, why_mode = into(cadence, bool(waiting), last_success)
    by = deadline(cadence, last_success)
    groups = (
        plan_failure(failures, seen, old["last_failing"], now, last_success, by, run_url)
        + review_acts
    )

    attempts = [a for a in old["failed_attempts"] if days(now, a["at"]) <= 30]
    attempts += [
        {"at": f.at, "what": f.what, "url": f.url, "error": f.error}
        for f in (seen.requests if seen else [])
        if not f.ok
    ]
    pending = list(dict.fromkeys(f"{o['kind']} pending" for o in waiting))
    notes = [
        "Older registered lists were not downloaded again, so their contents were not checked."
    ]
    if newest.compiled > live:
        pending.append("registered but not yet published")
        notes.append(
            f"The live finding uses the list compiled {live}; the newest registered is {newest.compiled}."
        )
    for r in withdrawn:
        w = r.withdrawn
        said = f"The list compiled {r.compiled} is marked withdrawn (decided {w.decided}): {code(w.reason)}."
        notes.append(said + (" The live finding uses it." if r.compiled == live else ""))
    if seen and any(s["state"] == 7 for s in seen.states):
        notes.append("ED's page is behind the registry: it links only older registered lists.")
    if history is None:
        notes.append(f"No earlier report could be read ({no_history}), so the history starts here.")
    checks = "unavailable" if seen is None else "failed" if seen.failing else "succeeded"
    report = {
        "source_checks": {
            "value": checks,
            "why": why_due,
            "failing": seen.failing if seen else [],
            "requests": [f.as_dict() for f in seen.requests] if seen else [],
            "page_links": list(seen.links) if seen and seen.links is not None else None,
            "files": {
                u: {"result": f.result, "read": f.inspection.as_dict() if f.inspection else None}
                for u, f in (seen.files if seen else {}).items()
            },
        },
        "states": [
            s for n in HEADLINE_ORDER for s in (seen.states if seen else []) if s["state"] == n
        ],
        "review": {"value": pending or ["none"], "observations": observations},
        "versions": versions,
        "mode": {
            "cadence": cadence["name"],
            "why": why_mode,
            "since": cadence["since"],
            "deadline": by.isoformat() if by else "unknown",
            "changes": moves,
        },
        "clocks": {
            "last_successful_source_check": last_success or "unknown",
            "last_verified_unchanged": (
                now.isoformat() if seen and seen.unchanged else old["last_unchanged"] or "unknown"
            ),
            "failed_attempts": attempts,
            "review_pending_since": min((o["first_seen"] for o in waiting), default=None),
            "review_last_seen": max((o["last_seen"] for o in waiting), default=None),
            "source_age": {
                "newest_registered": newest.compiled,
                "newest_on_page": versions["seen"],
            },
            "newest_registered_reached_main": accepted(newest.sha256),
        },
        "notes": notes,
        "carry": {
            "last_success": last_success,
            "last_unchanged": now.isoformat() if seen and seen.unchanged else old["last_unchanged"],
            "last_attempt": now.isoformat() if seen else old["last_attempt"],
            "last_failing": seen.failing if seen else old["last_failing"],
            "failed_attempts": attempts,
            "cadence": cadence,
            "starts": old["starts"] or now.isoformat(),
        },
    }
    return report, groups
