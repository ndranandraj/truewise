"""Run the monitor of ED's FVT/GE reporting list once (.github/workflows/fvtge-monitor.yml).

pipeline.fvtge_monitor decides; this module asks ED, reads and writes the monitor's issues, and saves
the report. The order is fixed: checks, issue actions, report, then (in the workflow) upload and ping.

A run is completed when every required issue action was delivered and the report has every field. Its
exit code says only that: 0 for a completed run whatever ED's page showed, 1 for a run that did not
complete. So a red run always means the monitor itself failed.

It never commits, never changes the registry, the published files or the site, and never retries a
refusal. A run that is not on `main` is a trial: it reads and reports, and changes nothing.

Usage:
    python -m pipeline.fvtge_monitor_run --out monitor-out     # without a GitHub token: a local trial
    python -m pipeline.fvtge_monitor_run --notification-test   # on main only: one labelled test issue
"""

from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from urllib.parse import urlsplit

import duckdb
import requests

from pipeline import build_fvtge_source as source
from pipeline import fvtge_monitor as M
from pipeline.config import ROOT
from pipeline.download import HEADERS

WORKFLOW = "fvtge-monitor.yml"
LABEL, TEST_LABEL = "fvtge-monitor", "fvtge-monitor-test"
BOT = "github-actions[bot]"
ARTIFACT = {"completed": "fvtge-monitor-report", "trial": "fvtge-monitor-trial"}
INCOMPLETE = "fvtge-monitor-incomplete"
MOST_BYTES = 30_000_000
MOST_SECONDS = 120
REQUIRED = {
    "run",
    "execution",
    "source_checks",
    "states",
    "review",
    "versions",
    "mode",
    "clocks",
    "notes",
    "issue_actions",
    "earlier_runs",
    "carry",
}


def utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0)


# ---- ED -----------------------------------------------------------------------------------------


def fetch(what: str, url: str, session=requests, wait: float = 10) -> M.Fetch:
    """One GET as the project's own agent. A timeout, a dropped connection or a 5xx is asked once more;
    a refusal is the answer. Never raises."""

    def failed(error: str, detail: str = "", **kw) -> M.Fetch:
        return M.Fetch(what, url, False, error, detail[:300], at=utc().isoformat(), **kw)

    if urlsplit(url).hostname != M.HOST or urlsplit(url).scheme != "https":
        return failed(f"not on {M.HOST}, so it was not requested")
    for attempt in (1, 2):
        out = None
        try:
            with session.get(url, headers=HEADERS, timeout=(15, 60), stream=True) as r:
                seen = {
                    "status": r.status_code,
                    "final_url": r.url,
                    "content_type": r.headers.get("content-type"),
                    "attempts": attempt,
                }
                if urlsplit(r.url).hostname != M.HOST:
                    return failed(f"redirected away from {M.HOST}", **seen)
                if not 200 <= r.status_code < 300:
                    out = failed(f"HTTP {r.status_code}", **seen)
                    if r.status_code < 500:
                        return out
                else:
                    body, started = bytearray(), time.monotonic()
                    for part in r.iter_content(1 << 16):
                        body += part
                        if len(body) > MOST_BYTES:
                            return failed(f"larger than {MOST_BYTES:,} bytes", **seen)
                        if time.monotonic() - started > MOST_SECONDS:
                            raise requests.Timeout("the download took too long")
                    return M.Fetch(what, url, True, at=utc().isoformat(), body=bytes(body), **seen)
        except requests.Timeout as exc:
            out = failed("timed out", str(exc), attempts=attempt)
        except requests.RequestException as exc:
            out = failed("the connection failed", str(exc), attempts=attempt)
        if attempt == 1:
            time.sleep(wait)
    return out


# ---- GitHub -------------------------------------------------------------------------------------


class Undelivered(RuntimeError):
    """GitHub refused or did not answer."""


class GitHub:
    """The few calls the monitor needs. The token goes in a header and is never printed."""

    def __init__(self, repo: str, token: str, session=requests, wait: float = 5):
        self.repo, self.session, self.wait = repo, session, wait
        self.owner = repo.split("/")[0]
        self.api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def call(self, method: str, path: str, **kw):
        """Tried three times when GitHub says it is busy or broken. A write that timed out is not sent
        again: it may have been made."""
        url, why = f"{self.api}/repos/{self.repo}/{path}", ""
        for attempt in (1, 2, 3):
            try:
                r = self.session.request(method, url, headers=self.headers, timeout=(15, 60), **kw)
            except requests.RequestException as exc:
                why = type(exc).__name__
                if method != "GET":
                    break
            else:
                if r.ok:
                    return r
                why = f"HTTP {r.status_code}"
                if r.status_code < 500 and r.status_code != 429:
                    break
            if attempt < 3:
                time.sleep(self.wait * attempt)
        raise Undelivered(f"{method} {path.split('?')[0]}: {why}")

    def pages(self, path: str, key: str | None = None, most: int = 10) -> list[dict]:
        out = []
        for n in range(1, most + 1):
            part = self.call(
                "GET", f"{path}{'&' if '?' in path else '?'}per_page=100&page={n}"
            ).json()
            part = part[key] if key else part
            out += part
            if len(part) < 100:
                return out
        raise Undelivered(f"GET {path.split('?')[0]}: more than {most} pages")

    def issues(self) -> list[M.Issue]:
        """The monitor's own issues, newest first, open and closed. Anyone may write the label or a
        look-alike line, so only issues its own account opened count."""
        out = []
        for i in self.pages(f"issues?labels={LABEL}&state=all&sort=created&direction=desc"):
            if "pull_request" in i or (i.get("user") or {}).get("login") != BOT:
                continue
            out.append(
                M.Issue(
                    i["number"],
                    i["state"] == "open",
                    i["created_at"].replace("Z", "+00:00"),
                    i["body"] or "",
                    M.read_marker(i["body"], i["number"]),
                )
            )
        return out

    def act(self, a: M.Act, number: int | None) -> int:
        """Make one issue action. Returns the issue's number."""
        number = a.number or number
        if a.do == "open":
            made = {
                "title": M.TITLES[a.issue_class],
                "body": a.text,
                "labels": [LABEL],
                "assignees": [self.owner],
            }
            return self.call("POST", "issues", json=made).json()["number"]
        if a.do == "comment":
            self.call("POST", f"issues/{number}/comments", json={"body": a.text})
        elif a.do == "update":
            self.call("PATCH", f"issues/{number}", json={"body": a.text})
        elif a.do == "reopen":
            self.call("PATCH", f"issues/{number}", json={"state": "open"})
        elif a.do == "close":
            said = {"state": "closed", "state_reason": "completed"}
            self.call("PATCH", f"issues/{number}", json=said)
        else:
            raise ValueError(a.do)
        return number

    def runs(self, this_run: int) -> list[dict]:
        """This workflow's earlier finished runs on main, newest first. A pull request cannot add to
        them: only a schedule or a person with write access starts them."""
        path = f"actions/workflows/{WORKFLOW}/runs?branch=main"
        got = self.call("GET", f"{path}&per_page=100").json()["workflow_runs"]
        return [
            r
            for r in got
            if r["id"] != this_run
            and r["event"] in ("schedule", "workflow_dispatch")
            and r["status"] == "completed"
        ]

    def report(self, run_id: int) -> dict | None:
        """The report a completed run uploaded, or None when it uploaded none."""
        found = self.call("GET", f"actions/runs/{run_id}/artifacts").json()["artifacts"]
        mine = [a for a in found if a["name"] == ARTIFACT["completed"] and not a["expired"]]
        if not mine:
            return None
        body = self.call("GET", f"actions/artifacts/{mine[0]['id']}/zip").content
        with zipfile.ZipFile(io.BytesIO(body)) as z:
            return json.loads(z.read("report.json"))


def last_completed(hub: GitHub, this_run: int) -> tuple[dict | None, str, list[dict]]:
    """(the last completed run's report, why there is none, the runs since then that did not complete).
    A lost history is a fact to report, not a failure of the monitor."""
    since: list[dict] = []
    try:
        for r in hub.runs(this_run):
            got = hub.report(r["id"])
            if got and got["execution"]["completed"] and REQUIRED <= set(got):
                if set(M.NO_HISTORY) != set(got["carry"]):
                    return None, "the last report was written by another version", since
                return got, "", since
            since.append(
                {"at": r["created_at"], "url": r["html_url"], "conclusion": r["conclusion"]}
            )
    except (Undelivered, KeyError, ValueError, TypeError, zipfile.BadZipFile) as exc:
        return None, f"it could not be read: {type(exc).__name__}", since
    return None, "no completed run is on record", since


def days_without_a_run(last: dict | None, since: list[dict], now: dt.datetime) -> list[str]:
    """Dates after the last completed run on which nothing ran at all. Only once a schedule ran: before
    that, no run was expected."""
    if not last or last["run"]["event"] != "schedule":
        return []
    day = dt.datetime.fromisoformat(last["run"]["started"]).date() + dt.timedelta(days=1)
    ran, out = {r["at"][:10] for r in since}, []
    while day < now.date():
        if day.isoformat() not in ran:
            out.append(day.isoformat())
        day += dt.timedelta(days=1)
    return out


# ---- the repository -----------------------------------------------------------------------------


def git(*args: str) -> str:
    got = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=120)
    return got.stdout.strip() if got.returncode == 0 else ""


def accepted(sha: str) -> str:
    """When a checksum reached the registry on main, and in which commit."""
    said = git(
        "log", "--first-parent", "-m", "--reverse", "--format=%h %cs", f"-S{sha}", "--",
        "pipeline/build_fvtge_source.py",
    )  # fmt: skip
    if not said:
        return f"as read at commit {git('rev-parse', '--short', 'HEAD') or 'unknown'}"
    commit, day = said.splitlines()[0].split()
    return f"commit {commit} on {day}"


def live_version() -> str:
    """The compile date of the list the published finding uses."""
    file = ROOT / "published" / "fvtge_reporting.parquet"
    got = duckdb.execute("SELECT DISTINCT compiled FROM read_parquet(?)", [str(file)]).fetchall()
    if len(got) != 1:
        raise ValueError(f"{file.name} gives {len(got)} compile dates, not one")
    return str(got[0][0])


def registry() -> M.Registry:
    return M.Registry(tuple(source.RELEASES.values()), source.UNUSED_LISTS)


# ---- the run ------------------------------------------------------------------------------------


def deliver(
    groups: list[list[M.Act]], hub: GitHub | None, trial: bool, unread: str = ""
) -> list[dict]:
    """Make the issue actions. One that fails stops the rest of its own issue, so what the issue says it
    holds is never ahead of what was said, and the next run tries again. Other issues go on. When the
    monitor's issues could not be read (`unread`), nothing is written: it might open a second issue."""
    out = []
    for group in groups:
        number, broken = None, False
        for a in group:
            said = {"do": a.do, "class": a.issue_class, "issue": a.number or number, "why": a.why}
            if trial:
                said["result"] = "not made: this is a trial"
            elif unread:
                said["result"] = f"not attempted: {unread}"
            elif broken:
                said["result"] = "not attempted: an earlier action on the same issue failed"
            else:
                try:
                    number = hub.act(a, number)
                    said.update(issue=number, result="done")
                except Undelivered as exc:
                    broken = True
                    said.update(result="failed", error=str(exc))
            out.append(said)
    return out


def run_once(*, hub, get, now, run: dict, manual: bool, facts: dict) -> dict:
    """Everything up to the report. Raises only what stops the run; the caller records it."""
    history, why, since, unread = None, "this run has no access to GitHub", [], ""
    issues: list[M.Issue] = []
    if hub:
        history, why, since = last_completed(hub, run["id"])
        try:
            issues = hub.issues()
        except (Undelivered, M.BadMarker) as exc:  # ED is still asked, but the run cannot complete
            unread = f"the monitor's issues could not be read ({exc})"
    report, groups = M.assess(
        now=now,
        registry=facts["registry"],
        issues=issues,
        history=history["carry"] if history else None,
        no_history=why,
        get=get,
        live=facts["live"],
        accepted=facts["accepted"],
        manual=manual,
        run_url=run["url"],
    )
    report["run"] = run
    report["earlier_runs"] = {
        "last_completed": {k: history["run"][k] for k in ("started", "url")}
        if history
        else "unknown",
        "not_completed_since": since,
        "days_without_a_run": days_without_a_run(history, since, now),
    }
    report["issue_actions"] = deliver(groups, hub, run["trial"], unread)
    lost = [
        a for a in report["issue_actions"] if a["result"].startswith(("failed", "not attempted"))
    ]
    undone = f"{len(lost)} required issue actions were not delivered" if lost else ""
    report["execution"] = {"completed": not (lost or unread), "why": unread or undone}
    missing = REQUIRED - set(report)
    if missing:
        raise ValueError(f"the report has no {sorted(missing)}")
    return report


def in_words(r: dict) -> str:
    """The report for a person, for the run's summary page."""
    run, done = r["run"], r["execution"]
    out = [f"# FVT/GE list monitor, {run['started'][:16].replace('T', ' ')} UTC", ""]
    if run["trial"]:
        out += [
            f"**Trial** on `{run['branch']}`: it reports only. No issue was changed, no ping.",
            "",
        ]
    out += ["| Signal | |", "|---|---|"]
    out.append(
        f"| Execution | {'completed' if done['completed'] else '**not completed**: ' + done['why']} |"
    )
    if "source_checks" not in r:
        return "\n".join([*out, "", "The run stopped before it could report anything else."])
    checks = r["source_checks"]
    out.append(f"| Source checks | {checks['value']} ({checks['why']}) |")
    out.append(f"| Review | {', '.join(r['review']['value'])} |")
    out += ["", "## What ED showed", ""]
    out += [
        f"- **{s['name'].capitalize()}**: {s['what']}, {M.code(s['url'], 500)}. {M.code(s['detail'])}"
        for s in r["states"]
    ] or ["- Nothing was requested, so nothing can be said about the list."]
    v, c, m = r["versions"], r["clocks"], r["mode"]
    out += ["", "## Versions and clocks", ""]
    out += [
        f"- Newest on ED's page: {v['seen']}",
        f"- Newest registered: {v['registered']} ({c['newest_registered_reached_main']})",
        f"- Used by the live finding: {v['live']}",
        f"- Last successful source check: {c['last_successful_source_check']}",
        f"- Last verified unchanged: {c['last_verified_unchanged']}",
        f"- Last completed run before this one: {r['earlier_runs']['last_completed']}",
        f"- Mode: {m['cadence']} ({m['why']}); a successful check is needed by {m['deadline']}",
    ]
    for x in r["earlier_runs"]["not_completed_since"]:
        out.append(f"- Did not complete: {x['at']} ({x['conclusion']}) {x['url']}")
    for day in r["earlier_runs"]["days_without_a_run"]:
        out.append(f"- No run at all on {day}")
    out += ["", "## Issue actions", ""]
    out += [
        f"- {a['do']} ({a['class']}): {a['result']}{' ' + a['error'] if 'error' in a else ''}"
        for a in r["issue_actions"]
    ] or ["- None required."]
    return "\n".join([*out, "", *(f"- {n}" for n in r["notes"]), ""])


def save(report: dict, out: Path) -> str:
    """Write the report, tell the workflow what to call it, and return that name."""
    done, trial = report["execution"]["completed"], report["run"]["trial"]
    name = ARTIFACT["trial"] if trial else ARTIFACT["completed"] if done else INCOMPLETE
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.json").write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n")
    (out / "report.md").write_text(in_words(report) + "\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a") as f:
            f.write(f"artifact={name}\n")
    return name


def notification_test(hub: GitHub) -> None:
    """Show that a new issue and a later comment reach the owner's inbox. GitHub accepting them does
    not show it: a person confirms, and closes the issue."""
    body = (
        "This is a test of the FVT/GE list monitor's notifications. Nothing is wrong.\n\n"
        "Two emails should arrive: one for this issue, one for the comment below. Please note the date "
        "they arrived, then close this issue."
    )
    made = {
        "title": "TEST: FVT/GE list monitor notifications",
        "body": body,
        "labels": [TEST_LABEL],
        "assignees": [hub.owner],
    }
    number = hub.call("POST", "issues", json=made).json()["number"]
    hub.call("POST", f"issues/{number}/comments", json={"body": "Test comment: the second email."})
    print(f"opened test issue {number} and commented on it")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("--out", type=Path, default=Path("monitor-out"))
    ap.add_argument("--notification-test", action="store_true")
    a = ap.parse_args(argv)
    env = os.environ
    repo, token = env.get("GITHUB_REPOSITORY"), env.get("GITHUB_TOKEN")
    hub = GitHub(repo, token) if repo and token else None
    on_main = bool(hub) and env.get("GITHUB_REF") == "refs/heads/main"
    if a.notification_test:
        if not on_main:
            print("the notification test runs on main only", file=sys.stderr)
            return 1
        notification_test(hub)
        return 0
    number, now = int(env.get("GITHUB_RUN_ID", "0")), utc()
    run = {
        "id": number,
        "url": f"{env.get('GITHUB_SERVER_URL', 'https://github.com')}/{repo}/actions/runs/{number}"
        if hub
        else "a local run",
        "event": env.get("GITHUB_EVENT_NAME", "local"),
        "branch": env.get("GITHUB_REF_NAME") or git("branch", "--show-current"),
        "commit": git("rev-parse", "HEAD"),
        "started": now.isoformat(),
        "trial": not on_main,
    }
    try:
        facts = {"registry": registry(), "live": live_version(), "accepted": accepted}
        report = run_once(
            hub=hub, get=fetch, now=now, run=run, manual=run["event"] != "schedule", facts=facts
        )
    except (Exception, SystemExit) as exc:  # kept as evidence, and the run does not count
        why = f"{type(exc).__name__}: {exc}"[:500]
        report = {"run": run, "execution": {"completed": False, "why": why}}
    name = save(report, a.out)
    print(in_words(report))
    print(f"saved {a.out / 'report.json'} as {name}")
    return 0 if report["execution"]["completed"] else 1


if __name__ == "__main__":
    sys.exit(main())
