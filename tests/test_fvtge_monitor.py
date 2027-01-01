"""pipeline/fvtge_monitor.py and fvtge_monitor_run.py, against the monitor contract (v5).

No network. ED's side is a page and files held in memory; GitHub's side is a list of issues and the
reports of earlier runs. A World lives through a series of days, so what one run leaves for the next
(the report, the issue text) is exercised the way it is used.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import io
import json
import re
import zipfile

import pytest
import requests
import test_fvtge_report_reader as RT
import test_fvtge_source as T

from pipeline import build_fvtge_source as S
from pipeline import fvtge_monitor as M
from pipeline import fvtge_monitor_run as G

FILES = "https://fsapartners.ed.gov/sites/default/files"
OLD, NEWEST = f"{FILES}/2026-10/Oct.xlsx", f"{FILES}/2026-12/Dec.xlsx"
JAN, JAN2 = f"{FILES}/2027-01/Jan19.xlsx", f"{FILES}/2027-01/Jan26.xlsx"
WORKFLOW = S.ROOT / ".github" / "workflows" / "fvtge-monitor.yml"
HTML = b"<!DOCTYPE html><title>Access denied</title>"


def page(links, title="(GENERAL-26-49) Guidance on FVT/GE Data Reporting"):
    """The parts of ED's announcement the monitor reads, as ED writes them."""
    rows = "".join(
        f'<li><a href="{u.replace("https://fsapartners.ed.gov", "")}" data-id="1">List of Institutions '
        "That Previously Submitted FVT/GE&nbsp;Data</a></li>"
        for u in links
    )
    return f"<html><h1><span>{title}</span></h1><ul>{rows}</ul></html>".encode()


@pytest.fixture(scope="module")
def books(tmp_path_factory):
    """Two registered releases and the files ED might serve, each a real workbook."""
    tmp = tmp_path_factory.mktemp("lists")

    def book(name, base, url, said=None, **kw):
        (tmp / name).mkdir()
        rel = RT._good(tmp / name, base, phrase=said, **kw)
        return dataclasses.replace(rel, url=url), rel.path.read_bytes()

    more = [T._row(S.DEC, "00100" + str(n)) for n in range(2, 7)]
    more[0] = T._row(S.DEC, "001002", prior=["Not Submitted"] * 7)
    odd = [T._row(S.DEC, "001001", prior=["Pending @octocat"] + ["Submitted"] * 6)]
    out = {"old": book("old", S.OCT, OLD), "newest": book("newest", S.DEC, NEWEST)}
    out["jan"] = book("jan", S.DEC, JAN, "compiled on January 19th, 2027", rows=more)
    out["jan2"] = book("jan2", S.DEC, JAN2, "compiled on January 26th, 2027")
    out["status"] = book("status", S.DEC, JAN, "compiled on January 19th, 2027", rows=odd)
    out["freq"] = book(
        "freq", S.DEC, JAN, "compiled on January 19th, 2027", freq_edit=lambda f: f.delete_rows(6)
    )
    out["layout"] = book(
        "layout", S.DEC, JAN, "compiled on January 19th, 2027", header=[*S.DEC.columns, "new_col"]
    )
    return out


class Hub:
    """GitHub, as far as the monitor can tell."""

    def __init__(self, world):
        self.world, self.all, self.log, self.refuse = world, {}, [], set()
        self.past, self.unreadable = [], False  # (run, report or None), newest first

    def issues(self):
        if self.unreadable:
            raise G.Undelivered("GET issues: HTTP 502")
        return [
            M.Issue(n, i["open"], i["created"], i["body"], M.read_marker(i["body"], n))
            for n, i in sorted(self.all.items(), reverse=True)
        ]

    def act(self, a, number):
        number = a.number or number
        if a.do in self.refuse:
            raise G.Undelivered(f"{a.do}: HTTP 403")
        self.log.append((self.world.day, a.do, a.issue_class, number or len(self.all) + 1))
        if a.do == "open":
            number = len(self.all) + 1
            at = self.world.now.isoformat()
            self.all[number] = {
                "class": a.issue_class, "open": True, "created": at, "body": a.text, "said": [],
            }  # fmt: skip
        elif a.do == "comment":
            self.all[number]["said"].append(a.text)
        elif a.do == "update":
            self.all[number]["body"] = a.text
        else:
            self.all[number]["open"] = a.do == "reopen"
        return number

    def runs(self, this_run):
        return [r for r, _ in self.past if r["id"] != this_run]

    def report(self, run_id):
        return next(rep for r, rep in self.past if r["id"] == run_id)


class World:
    def __init__(self, books, start="2027-01-05"):
        self.books = books
        self.links = [NEWEST, OLD]
        self.serves = {NEWEST: books["newest"][1], OLD: books["old"][1]}
        self.fails = {}  # address, or "page" -> the error
        self.registry = M.Registry((books["old"][0], books["newest"][0]))
        self.live, self.hub, self.asked, self.html = "2026-12-07", Hub(self), [], None
        self.day, self.n, self.trial = start, 0, False

    @property
    def now(self):
        return dt.datetime.fromisoformat(f"{self.day}T13:17:00+00:00")

    def get(self, what, url):
        self.asked.append((what, url))
        error = self.fails.get("page" if what == M.PAGE else url)
        at = self.now.isoformat()
        if error:
            return M.Fetch(what, url, False, error, at=at)
        body = (self.html or page(self.links)) if what == M.PAGE else self.serves[url]
        return M.Fetch(what, url, True, status=200, final_url=url, at=at, body=body)

    def run(self, day=None, event="schedule", lose_report=False):
        """One run on `day`. Its report is kept for the next, as the uploaded artifact would be."""
        self.day = day or (self.now + dt.timedelta(days=1)).date().isoformat()
        self.n += 1
        self.asked = []
        run = {
            "id": self.n, "url": f"https://github.com/x/y/actions/runs/{self.n}", "event": event,
            "branch": "main", "commit": "abc", "started": self.now.isoformat(), "trial": self.trial,
        }  # fmt: skip
        facts = {
            "registry": self.registry,
            "live": self.live,
            "accepted": lambda s: "commit abc1234",
        }
        r = G.run_once(
            hub=self.hub,
            get=self.get,
            now=self.now,
            run=run,
            manual=event != "schedule",
            facts=facts,
        )
        r = json.loads(json.dumps(r))  # what the next run reads is what was saved
        done = r["execution"]["completed"] and not self.trial and not lose_report
        past = {
            "id": self.n, "created_at": self.now.isoformat(), "html_url": run["url"],
            "conclusion": "success" if r["execution"]["completed"] else "failure",
        }  # fmt: skip
        self.hub.past.insert(0, (past, r if done else None))
        return r

    def days(self, n, **kw):
        return [self.run(**kw) for _ in range(n)]

    def post(self, name, url=JAN):
        self.links = [url, *self.links]
        self.serves[url] = self.books[name][1]

    def register(self, name, **change):
        rel = dataclasses.replace(self.books[name][0], **change)
        kept = tuple(r for r in self.registry.releases if r.compiled != rel.compiled)
        self.registry = M.Registry((*kept, rel))

    def issue(self, kind):
        (found,) = [i for i in self.hub.all.values() if i["class"] == kind]
        return found


@pytest.fixture
def world(books, monkeypatch):
    # The synthetic January releases need their own compile dates before they can be registered.
    for name, compiled in (("jan", "2027-01-19"), ("jan2", "2027-01-26")):
        rel, body = books[name]
        books[name] = (dataclasses.replace(rel, compiled=compiled, published=compiled), body)
    return World(books)


def states(r):
    return [s["state"] for s in r["states"]]


def did(r):
    return [(a["do"], a["class"]) for a in r["issue_actions"] if a["do"] != "update"]


def checks(r):
    return r["source_checks"]["value"]


# ---- what ED's page and files show ---------------------------------------------------------------


def test_unchanged_needs_the_page_the_link_and_the_file(world):
    r = world.run()
    assert states(r) == [3] and checks(r) == "succeeded" and r["review"]["value"] == ["none"]
    assert r["execution"]["completed"] and r["issue_actions"] == []
    assert [w for w, _ in world.asked] == [M.PAGE, M.REGISTERED], (
        "older lists are not fetched again"
    )
    assert r["clocks"]["last_verified_unchanged"] == world.now.isoformat()
    assert "not checked" in " ".join(r["notes"])


@pytest.mark.parametrize("error", ["HTTP 403", "timed out"])
@pytest.mark.parametrize("where", ["page", NEWEST])
def test_a_failed_request_is_never_unchanged_and_does_not_stop_the_other(world, error, where):
    world.fails[where] = error
    r = world.run()
    assert states(r) == [1] and checks(r) == "failed"
    assert r["source_checks"]["failing"][0]["error"] == error
    assert len(world.asked) == 2, "each request is made whatever became of the other"
    if where == "page":
        assert r["source_checks"]["files"][NEWEST]["result"] == "intact", "still reported"
        assert r["versions"]["seen"].startswith("unknown")
    assert r["execution"]["completed"], "a source failure is not a monitor failure"
    assert r["clocks"]["last_verified_unchanged"] == "unknown"


@pytest.mark.parametrize(
    "html, said",
    [
        (page([NEWEST]).replace(b".xlsx", b".pdf"), "links no spreadsheet"),
        (page([NEWEST], title="Search the Knowledge Center"), "GENERAL-26-49"),
        (HTML, "GENERAL-26-49"),
    ],
)
def test_a_page_that_is_not_the_announcement_is_not_understood(world, html, said):
    world.html = html
    r = world.run()
    assert states(r) == [2] and said in r["states"][0]["detail"] and checks(r) == "failed"


def test_a_new_link_is_reported_with_both_populations_apart(world):
    world.post("jan")
    r = world.run()
    assert states(r) == [4] and checks(r) == "succeeded"
    assert r["review"]["value"] == ["new version pending"]
    assert r["versions"]["seen"] == "compiled 2027-01-19, not registered"
    body = world.issue(M.NEW)["body"]
    assert "2024 and 2025 reporting cycles: 1 of 5 institutions" in body
    assert "2026 reporting cycle: 0 of 5 institutions" in body
    assert "5 institutions, 3 in the newest registered list; 3 added, 1 no longer listed" in body
    assert f"SHA-256: `{world.books['jan'][0].sha256}`" in body


@pytest.mark.parametrize("error", ["HTTP 403", "timed out"])
def test_a_new_link_that_cannot_be_downloaded_is_both_new_and_failed(world, error):
    world.post("jan")
    world.fails[JAN] = error
    r = world.run()
    assert states(r) == [1, 4] and checks(r) == "failed"
    assert r["versions"]["seen"].startswith("unknown")
    assert f"Counts unavailable: the download failed ({error})" in world.issue(M.NEW)["body"]


@pytest.mark.parametrize("body", [HTML, "cut"])
def test_a_new_link_whose_download_is_no_workbook(world, body):
    world.post("jan")
    world.serves[JAN] = world.serves[JAN][:4000] if body == "cut" else body
    r = world.run()
    assert states(r) == [6, 4] and checks(r) == "failed"
    assert "Counts unavailable: the download is not a usable workbook" in world.issue(M.NEW)["body"]


@pytest.mark.parametrize(
    "name, said", [("status", "statuses"), ("freq", "frequencies"), ("layout", "columns")]
)
def test_a_new_list_that_fails_a_check_gives_no_counts(world, name, said):
    world.post(name)
    r = world.run()
    body = world.issue(M.NEW)["body"]
    assert states(r) == [4] and checks(r) == "succeeded", "it was fetched and opened"
    assert f"Check of {said}: failed" in body and "Counts unavailable" in body
    assert "components not submitted" not in body


def test_nothing_from_eds_file_can_mention_anybody_or_end_the_hidden_line(world):
    world.post("status")
    world.run()
    body = world.issue(M.NEW)["body"]
    assert "@octocat" in body
    shown = re.sub(r"`[^`]*`", "", re.sub(r"<!--.*-->", "", body))
    assert "@" not in shown
    nasty = {"a": "--> @x <!-- `"}
    assert M.marker(nasty).count("-->") == 1
    assert json.loads(re.search(r"(\{.*\}) -->\Z", M.marker(nasty)).group(1)) == nasty
    assert M.code("a`b\n@c") == "`a'b @c`"


def test_changed_bytes_under_the_registered_address(world):
    world.serves[NEWEST] = world.books["jan2"][1]
    r = world.run()
    assert states(r) == [5] and checks(r) == "succeeded"
    assert r["review"]["value"] == ["changed file pending"]
    body = world.issue(M.CHANGED)["body"]
    assert world.books["newest"][0].sha256 in body and world.books["jan2"][0].sha256 in body


@pytest.mark.parametrize("body", [HTML, "cut"])
def test_a_registered_address_that_serves_no_workbook_is_unusable_not_changed(world, body):
    world.serves[NEWEST] = world.serves[NEWEST][:4000] if body == "cut" else body
    r = world.run()
    assert states(r) == [6] and checks(r) == "failed" and r["review"]["value"] == ["none"]


def test_a_new_link_and_a_changed_file_are_both_kept(world):
    world.post("jan")
    world.serves[NEWEST] = world.books["jan2"][1]
    r = world.run()
    assert states(r) == [5, 4]
    assert r["review"]["value"] == ["changed file pending", "new version pending"] or set(
        r["review"]["value"]
    ) == {"changed file pending", "new version pending"}
    assert "Comparison with the newest registered list unavailable" in world.issue(M.NEW)["body"]


def test_a_page_that_dropped_the_newest_link_is_not_unchanged(world):
    world.run()
    unchanged = world.now.isoformat()
    world.links = [OLD]
    r = world.run()
    assert states(r) == [7] and checks(r) == "succeeded"
    assert r["clocks"]["last_verified_unchanged"] == unchanged, "it does not advance"
    assert did(r) == [("open", M.GONE)]
    assert "behind the registry" in " ".join(r["notes"])
    assert "unchanged" not in G.in_words(r).replace("Last verified unchanged", "")
    world.fails[NEWEST] = "HTTP 403"
    assert states(world.run()) == [1, 7]


def test_a_routine_replacement_is_a_new_version_only(world):
    world.links = [OLD]
    world.post("jan")
    r = world.run()
    assert states(r) == [4] and did(r) == [("open", M.NEW)]
    assert "(2026-12-07) is no longer linked" in world.issue(M.NEW)["body"]
    world.register("jan")
    assert states(world.run()) == [3]


def test_a_new_link_with_known_bytes_says_so_and_still_waits(world):
    world.links = [JAN, *world.links]
    world.serves[JAN] = world.books["old"][1]
    r = world.run()
    assert states(r) == [4] and r["review"]["value"] == ["new version pending"]
    assert "the same as the list compiled 2026-10-05" in world.issue(M.NEW)["body"]


def test_eds_own_page_as_recorded_links_every_list_in_the_registry_and_no_other():
    html = (S.ROOT / "tests" / "fixtures" / "fvtge_announcement_2026-12-11.html").read_text()
    links, problem = M.read_page(html, S.ANNOUNCEMENT + "-updated-dec-11-2026")
    reg = G.registry()
    assert not problem and len(links) == 6
    assert set(links) == {M.normal(r.url) for r in (*reg.releases, *reg.unused)}


def test_links_are_recognised_however_they_are_written():
    html = (
        b"<p>GENERAL-26-49 List of Institutions That Previously Submitted FVT/GE Data</p>"
        b"<a class='x' href='/a/One.XLSX?v=2'>1</a><a href=\"https://FSAPARTNERS.ed.gov/a/Two.xlsx#s\">2</a>"
        b'<a href="/a/three.csv">3</a><a href="/a/One.XLSX">1</a><a href="/a/notice.pdf">4</a>'
    ).decode()
    links, problem = M.read_page(html, S.ANNOUNCEMENT + "-updated-dec-11-2026")
    host = "https://fsapartners.ed.gov/a"
    assert links == (f"{host}/One.XLSX", f"{host}/Two.xlsx", f"{host}/three.csv") and not problem


# ---- signals, clocks and check failures -----------------------------------------------------------


def test_a_first_run_that_fails_alerts_at_once_and_invents_no_clock(world):
    world.fails["page"] = "HTTP 403"
    r = world.run()
    assert did(r) == [("open", M.FAILURE)] and r["execution"]["completed"]
    assert r["clocks"]["last_successful_source_check"] == "unknown"
    assert r["mode"]["deadline"] == "unknown"
    assert "last successful check is unknown" in world.issue(M.FAILURE)["body"]
    assert "history starts here" in " ".join(r["notes"])


def test_a_first_run_that_succeeds_starts_the_clock_there(world):
    r = world.run()
    assert r["clocks"]["last_successful_source_check"] == world.now.isoformat()
    assert r["carry"]["starts"] == world.now.isoformat() and "history starts here" in str(
        r["notes"]
    )
    assert "history starts here" not in str(world.run()["notes"])


def test_daily_an_issue_opens_once_two_days_pass_without_a_successful_check(world):
    world.run("2027-01-05")
    world.fails["page"] = "timed out"
    first = world.run("2027-01-06")
    assert checks(first) == "failed" and did(first) == []
    assert did(world.run("2027-01-07")) == [("open", M.FAILURE)]
    assert did(world.run("2027-01-08")) == [], "one issue, updated"
    assert len(world.hub.all) == 1


def test_recovery_closes_the_failure_issue_while_a_review_waits(world):
    world.post("jan")
    world.fails["page"] = "HTTP 403"
    world.run()
    world.fails.clear()
    r = world.run()
    assert ("close", M.FAILURE) in did(r) and ("open", M.NEW) in did(r)
    assert not world.issue(M.FAILURE)["open"] and world.issue(M.NEW)["open"]
    assert states(r) == [4], "it did not need the list to be unchanged"


def test_a_recovery_that_github_refuses_to_close_is_closed_by_the_next_run(world):
    """The issue's text is written last, so it never says recovered while the issue is still open."""
    world.fails["page"] = "HTTP 403"
    world.run()
    world.fails.clear()
    world.hub.refuse = {"close"}
    assert not world.run()["execution"]["completed"] and world.issue(M.FAILURE)["open"]
    assert "could not be checked" in world.issue(M.FAILURE)["body"]
    world.hub.refuse = set()
    world.run()
    issue = world.issue(M.FAILURE)
    assert not issue["open"] and issue["body"].startswith("The source can be checked again")
    assert "could not be checked" not in issue["body"]


def test_a_recovered_issue_that_a_person_reopens_is_used_again_or_closed_again(world):
    world.fails["page"] = "HTTP 403"
    world.run("2027-01-05")
    world.fails.clear()
    world.run()
    world.issue(M.FAILURE)["open"] = True
    world.run()
    assert not world.issue(M.FAILURE)["open"]
    world.issue(M.FAILURE)["open"] = True
    world.fails["page"] = "timed out"
    world.run()
    body = world.issue(M.FAILURE)["body"]
    assert "could not be checked" in body and "timed out" in body and '"failing"' in body


def test_on_a_day_with_no_check_the_issue_says_what_failed_last_time(world):
    world.run("2026-11-02")
    world.fails["page"] = "HTTP 403"
    world.run("2026-11-10")
    world.run("2026-11-16")
    assert "`HTTP 403`" in world.issue(M.FAILURE)["body"]
    r = world.run("2026-11-16")
    assert checks(r) == "unavailable" and did(r) == [], (
        "a day with no check changes nothing it says"
    )


def test_what_fails_is_commented_on_only_when_it_changes(world):
    world.fails["page"] = "HTTP 403"
    world.run()
    assert did(world.run()) == []
    world.fails["page"] = "timed out"
    assert did(world.run()) == [("comment", M.FAILURE)]


def test_failure_reminders_are_weekly_on_the_same_issue_and_move_no_clock(world):
    world.fails["page"] = "HTTP 403"
    runs = [world.run("2027-02-01"), *world.days(15)]
    said = [i for i, r in enumerate(runs) if ("comment", M.FAILURE) in did(r)]
    assert said == [7, 14] and len(world.hub.all) == 1
    reminders = world.issue(M.FAILURE)["said"]
    assert all(t.startswith("**Check-failure reminder**") and "HTTP 403" in t for t in reminders)
    assert all(r["execution"]["completed"] for r in runs)
    assert {r["clocks"]["last_successful_source_check"] for r in runs} == {"unknown"}
    world.fails.clear()
    world.run(event="workflow_dispatch")
    assert not world.issue(M.FAILURE)["open"]
    assert len(world.issue(M.FAILURE)["said"]) == 3, "the last one says it recovered"
    world.days(10)
    assert len(world.issue(M.FAILURE)["said"]) == 3


def test_a_recovery_within_a_week_sends_no_reminder(world):
    world.fails["page"] = "HTTP 403"
    world.run()
    world.days(5)
    world.fails.clear()
    world.run()
    assert [t.split("**")[1] for t in world.issue(M.FAILURE)["said"]] == ["Recovered."]


def test_a_failure_issue_closed_too_early_is_reopened_not_duplicated(world):
    world.fails["page"] = "HTTP 403"
    world.run()
    world.issue(M.FAILURE)["open"] = False
    assert did(world.run()) == [("comment", M.FAILURE), ("reopen", M.FAILURE)]
    assert len(world.hub.all) == 1


def test_an_old_failure_that_ended_is_not_reopened_by_a_new_one(world):
    world.fails["page"] = "HTTP 403"
    world.run("2027-01-05")
    world.issue(M.FAILURE)["open"] = False  # by a person, before the recovery
    world.fails.clear()
    assert did(world.run()) == [], "the recovery is recorded without reopening or commenting"
    world.fails["page"] = "HTTP 403"
    world.run()
    assert did(world.run()) == [("open", M.FAILURE)] and len(world.hub.all) == 2


def test_failed_attempts_are_listed_and_never_move_the_last_success(world):
    world.run("2027-01-05")
    ok = world.now.isoformat()
    world.fails[NEWEST] = "timed out"
    r = world.run()
    assert r["clocks"]["last_successful_source_check"] == ok
    (a,) = r["clocks"]["failed_attempts"]
    assert (a["url"], a["error"], a["at"]) == (NEWEST, "timed out", world.now.isoformat())


# ---- the cadence ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "day, cadence",
    [
        ("2026-12-31", "weekly"),
        ("2027-01-01", "daily"),
        ("2027-01-31", "daily"),
        ("2027-02-01", "monthly"),
    ],
)
def test_the_date_decides_the_mode_unless_something_waits(day, cadence):
    now = dt.datetime.fromisoformat(f"{day}T13:17:00+00:00")
    assert M.mode(now, False)[0] == cadence and M.mode(now, True)[0] == "daily"


def test_weekly_days_with_nothing_due_ask_ed_nothing_and_claim_nothing(world):
    world.run("2026-11-02")
    ok = world.now.isoformat()
    for r in world.days(6):
        assert world.asked == [] and checks(r) == "unavailable"
        assert r["source_checks"]["why"].startswith("none due") and states(r) == []
        assert r["execution"]["completed"] and r["issue_actions"] == []
        assert r["clocks"]["last_successful_source_check"] == ok
        assert r["clocks"]["last_verified_unchanged"] == ok
        assert r["versions"]["seen"].startswith("not looked at")
        assert "nchanged**" not in G.in_words(r)
    assert checks(world.run()) == "succeeded", "the seventh day"


def test_two_failed_weekly_checks_reach_the_fourteen_day_threshold(world):
    world.run("2026-11-02")
    world.fails["page"] = "HTTP 403"
    runs = world.days(14)
    opened = [i + 1 for i, r in enumerate(runs) if ("open", M.FAILURE) in did(r)]
    assert opened == [14]
    assert [i + 1 for i, r in enumerate(runs) if checks(r) == "failed"] == [7, 14]


def test_a_deadline_that_passes_on_a_day_with_no_check_opens_the_issue_then(world):
    world.run("2026-11-02")
    world.fails["page"] = "HTTP 403"
    world.run("2026-11-10")  # a day late, so the next is due on the 17th
    r = world.run("2026-11-16")
    assert checks(r) == "unavailable" and did(r) == [("open", M.FAILURE)]
    assert r["execution"]["completed"]


@pytest.mark.parametrize(
    "last, by",
    [("2026-12-26", "2027-01-03"), ("2026-12-19", "2027-01-02")],
    ids=["6 days", "13 days"],
)
def test_tightening_never_calls_a_check_missed_before_one_was_due_nor_moves_a_deadline_later(
    world, last, by
):
    world.run(last, event="workflow_dispatch")
    world.fails["page"] = "HTTP 403"
    r = world.run("2027-01-01")
    assert r["mode"]["cadence"] == "daily" and r["mode"]["deadline"] == by
    assert did(r) == []
    (change,) = r["mode"]["changes"]
    assert (change["from"], change["to"], change["deadline"]) == ("weekly", "daily", by)
    assert did(world.run("2027-01-02")) == ([("open", M.FAILURE)] if by == "2027-01-02" else [])


def test_loosening_counts_from_the_last_success_not_from_the_change(world):
    world.run("2027-01-30")
    world.fails["page"] = "HTTP 403"
    world.run("2027-01-31")
    r = world.run("2027-02-01")
    assert r["mode"]["cadence"] == "monthly" and r["mode"]["deadline"] == "2027-03-16"
    assert checks(r) == "unavailable"


def test_a_change_of_cadence_never_closes_a_failure_issue(world):
    world.run("2027-01-28")
    world.fails["page"] = "HTTP 403"
    world.run("2027-01-29")
    world.run("2027-01-30")
    world.run("2027-01-31")
    world.run("2027-02-01")
    assert world.issue(M.FAILURE)["open"]


def test_the_next_success_ends_the_first_deadline_of_a_new_mode(world):
    world.run("2026-12-31", event="workflow_dispatch")
    world.run("2027-01-01")
    assert world.run("2027-01-02")["mode"]["deadline"] == "2027-01-04"


def test_a_check_started_by_hand_is_always_made(world):
    world.run("2026-11-02")
    assert checks(world.run("2026-11-03", event="workflow_dispatch")) == "succeeded"


# ---- review: what waits for a person, and what ends it ----------------------------------------------


def test_a_waiting_review_is_daily_completed_and_reminded_weekly(world):
    world.post("jan")
    runs = [world.run("2027-02-10"), *world.days(14)]
    assert all(checks(r) == "succeeded" and r["execution"]["completed"] for r in runs)
    assert {r["mode"]["cadence"] for r in runs} == {"daily"}, "February would be monthly"
    assert len(world.hub.all) == 1 and did(runs[0]) == [("open", M.NEW)]
    assert [i for i, r in enumerate(runs) if did(r) == [("comment", M.NEW)]] == [7, 14]
    assert all(t.startswith("**Review reminder**") for t in world.issue(M.NEW)["said"])
    assert runs[-1]["clocks"]["review_pending_since"].startswith("2027-02-10")


def test_registration_on_main_ends_it_with_one_comment_and_the_issue_left_open(world):
    world.post("jan")
    world.run("2027-02-10")
    world.run("2027-02-11")
    world.register("jan")
    r = world.run("2027-02-12")
    assert r["mode"]["cadence"] == "monthly" and did(r) == [("comment", M.NEW)]
    assert "registered, commit abc1234" in world.issue(M.NEW)["said"][0]
    assert world.issue(M.NEW)["open"] and r["review"]["value"] == [
        "registered but not yet published"
    ]
    assert checks(r) == "unavailable", "the last check was yesterday and the mode is monthly again"
    assert [x["issue_actions"] for x in world.days(20)] == [[]] * 20


def test_registration_and_then_closing_is_not_reopened(world):
    world.post("jan")
    world.run("2027-02-10")
    world.register("jan")
    world.issue(M.NEW)["open"] = False
    runs = world.days(3)
    assert not world.issue(M.NEW)["open"] and [did(r) for r in runs] == [[], [], []]
    assert runs[-1]["mode"]["cadence"] == "monthly"


def test_registering_one_of_two_leaves_the_other_waiting(world):
    world.post("jan")
    world.run("2027-02-10")
    world.post("jan2", JAN2)
    assert did(world.run()) == [("comment", M.NEW)], "one issue holds both"
    world.register("jan")
    r = world.run()
    assert did(r) == [("comment", M.NEW)] and r["mode"]["cadence"] == "daily"
    assert [o["status"] for o in r["review"]["observations"]] == ["resolved", "pending"]
    world.register("jan2")
    assert world.run()["mode"]["cadence"] == "monthly"


def test_a_registration_with_other_contents_resolves_nothing(world):
    world.post("jan")
    world.run()
    world.register("jan", sha256="0" * 64)
    r = world.run()
    assert "new version pending" in r["review"]["value"]


def test_an_issue_closed_while_its_link_is_there_is_reopened(world):
    world.post("jan")
    world.run("2027-02-10")
    world.issue(M.NEW)["open"] = False
    r = world.run()
    assert did(r) == [("comment", M.NEW), ("reopen", M.NEW)] and r["mode"]["cadence"] == "daily"
    assert world.issue(M.NEW)["said"][0].startswith("**Reopened.**")


def test_a_withdrawn_link_is_said_once_and_ends_when_a_person_closes_it(world):
    world.post("jan")
    world.run("2027-02-10")
    world.links.remove(JAN)
    r = world.run()
    assert did(r) == [("comment", M.NEW)] and r["mode"]["cadence"] == "daily"
    assert "Reversed on ED's side" in world.issue(M.NEW)["said"][0]
    assert did(world.run()) == []
    world.issue(M.NEW)["open"] = False
    world.run()
    r = world.run()
    assert r["mode"]["cadence"] == "monthly" and checks(r) == "unavailable"


def test_a_link_that_comes_back_is_waiting_again(world):
    world.post("jan")
    world.run()
    world.links.remove(JAN)
    world.run()
    world.links.insert(0, JAN)
    assert did(world.run()) == [("comment", M.NEW)]
    assert world.issue(M.NEW)["said"][-1].startswith("**Back again.**")


@pytest.mark.parametrize("gone", [True, False])
def test_an_issue_closed_while_the_page_fails_waits_for_the_next_understood_page(world, gone):
    world.post("jan")
    world.run("2027-02-10")
    world.issue(M.NEW)["open"] = False
    world.fails["page"] = "HTTP 403"
    for r in world.days(3):
        assert r["mode"]["cadence"] == "daily" and not world.issue(M.NEW)["open"]
    world.fails.clear()
    if gone:
        world.links.remove(JAN)
    r = world.run()
    assert (("reopen", M.NEW) in did(r)) is not gone
    world.fails["page"] = "HTTP 403"  # once decided, a later failure does not ask again
    assert world.run()["mode"]["cadence"] == ("monthly" if gone else "daily")


def test_a_failed_fetch_ends_no_review(world):
    world.post("jan")
    world.run("2027-02-10")
    world.fails["page"] = "HTTP 403"
    r = world.run()
    assert r["mode"]["cadence"] == "daily" and r["review"]["value"] == ["new version pending"]
    assert world.issue(M.NEW)["open"] and did(r) == []


def test_a_changed_file_is_resolved_by_registering_its_new_contents(world):
    world.serves[NEWEST] = world.books["jan2"][1]
    world.run("2027-02-10")
    world.register("newest", sha256=world.books["jan2"][0].sha256)
    r = world.run()
    assert did(r) == [("comment", M.CHANGED)] and r["mode"]["cadence"] == "monthly"


def test_a_changed_file_that_changes_back_waits_for_a_person(world):
    world.serves[NEWEST] = world.books["jan2"][1]
    world.run("2027-02-10")
    world.serves[NEWEST] = world.books["newest"][1]
    r = world.run()
    assert states(r) == [3] and r["mode"]["cadence"] == "daily"
    assert "Reversed on ED's side" in world.issue(M.CHANGED)["said"][0]
    world.issue(M.CHANGED)["open"] = False
    world.run()
    assert world.run()["mode"]["cadence"] == "monthly"


def test_a_changed_file_closed_while_it_still_differs_is_reopened(world):
    world.serves[NEWEST] = world.books["jan2"][1]
    world.run()
    world.issue(M.CHANGED)["open"] = False
    assert ("reopen", M.CHANGED) in did(world.run())


def test_a_changed_file_that_cannot_be_fetched_is_neither_back_nor_settled(world):
    world.serves[NEWEST] = world.books["jan2"][1]
    world.run("2027-02-10")
    world.fails[NEWEST] = "HTTP 403"
    r = world.run()
    assert r["review"]["observations"][0]["status"] == "pending"
    assert world.issue(M.CHANGED)["said"] == [] and r["mode"]["cadence"] == "daily"
    world.issue(M.CHANGED)["open"] = False
    assert world.run()["mode"]["cadence"] == "daily", "closing it settles nothing yet"


def test_a_changed_file_is_still_looked_at_after_a_newer_list_is_registered(world):
    """Otherwise nothing could ever settle it, and checks would stay daily for good."""
    world.serves[NEWEST] = world.books["jan2"][1]
    world.run("2027-02-10")
    world.post("jan")
    world.register("jan")
    world.run()
    assert (M.REGISTERED, NEWEST) in world.asked and (M.REGISTERED, JAN) in world.asked
    world.serves[NEWEST] = world.books["newest"][1]
    world.run()
    assert "Reversed on ED's side" in world.issue(M.CHANGED)["said"][-1]


def test_different_contents_again_are_said(world):
    world.serves[NEWEST] = world.books["jan2"][1]
    world.run()
    world.serves[NEWEST] = world.books["jan"][1]
    assert did(world.run()) == [("comment", M.CHANGED)]
    assert world.books["jan"][0].sha256 in world.issue(M.CHANGED)["said"][0]


def test_a_missing_link_is_settled_by_a_person_marking_it_withdrawn(world):
    world.links = [OLD]
    world.run("2027-02-10")
    assert all(r.withdrawn is None for r in world.registry.releases), "never set by the monitor"
    world.register("newest", withdrawn=S.Withdrawn("2027-02-10", "2027-02-11", "ED's notice"))
    r = world.run(event="workflow_dispatch")
    assert states(r) == [3] and (M.REGISTERED, OLD) in world.asked, "the next-newest is checked"
    assert "marked withdrawn on 2027-02-11: `ED's notice`" in world.issue(M.GONE)["said"][0]
    assert "The live finding uses it" in " ".join(r["notes"])
    assert r["versions"] == {
        "seen": "compiled 2026-10-05",
        "registered": "compiled 2026-10-05",
        "live": "compiled 2026-12-07",
    }


def test_a_missing_link_that_returns_waits_for_a_person(world):
    world.links = [OLD]
    world.run("2027-02-10")
    world.links = [NEWEST, OLD]
    r = world.run()
    assert did(r) == [("comment", M.GONE)] and r["mode"]["cadence"] == "daily"
    world.issue(M.GONE)["open"] = False
    world.run()
    assert world.run()["mode"]["cadence"] == "monthly"


def test_a_missing_link_closed_while_still_missing_is_reopened(world):
    world.links = [OLD]
    world.run()
    world.issue(M.GONE)["open"] = False
    assert ("reopen", M.GONE) in did(world.run())


def test_a_missing_link_is_resolved_by_a_newer_registered_and_linked_list(world):
    world.links = [OLD]
    world.run("2027-02-10")
    world.post("jan")
    world.register("jan")
    r = world.run()
    assert did(r) == [("comment", M.GONE)] and states(r) == [3]


def test_the_same_file_after_a_settled_issue_is_a_new_issue(world):
    world.post("jan")
    world.run()
    world.links.remove(JAN)
    world.run()
    world.hub.all[1]["open"] = False
    world.run()
    world.links.insert(0, JAN)
    assert did(world.run()) == [("open", M.NEW)] and len(world.hub.all) == 2


# ---- lost history, incomplete runs and delivery -----------------------------------------------------


def test_lost_history_keeps_the_review_and_says_what_it_does_not_know(world):
    world.post("jan")
    world.run("2027-02-10")
    world.hub.past = []
    r = world.run("2027-02-15")
    assert r["mode"]["cadence"] == "daily" and "history starts here" in str(r["notes"])
    assert r["clocks"]["review_pending_since"].startswith("2027-02-10"), "read from the issue"
    assert len(world.hub.all) == 1


def test_a_run_whose_report_was_lost_is_listed_and_is_not_history(world):
    world.run("2027-01-05")
    world.run("2027-01-06", lose_report=True)
    r = world.run("2027-01-08")
    assert r["earlier_runs"]["last_completed"]["started"].startswith("2027-01-05")
    assert [x["at"][:10] for x in r["earlier_runs"]["not_completed_since"]] == ["2027-01-06"]
    assert r["earlier_runs"]["days_without_a_run"] == ["2027-01-07"]


@pytest.mark.parametrize("refused", ["open", "update", "comment", "reopen", "close"])
def test_an_undelivered_action_is_a_monitor_failure_and_is_tried_again(world, refused):
    """For a source failure and for a review alike. The report names the action and nothing that
    depends on it is done, so the next run finds the work still there."""
    world.post("jan")
    world.fails[NEWEST] = "HTTP 403"
    world.run("2027-01-05") if refused != "open" else None
    if refused == "reopen":
        for i in world.hub.all.values():
            i["open"] = False
    if refused == "close":
        world.fails.clear()
    world.hub.refuse = {refused}
    r = world.run("2027-01-12")
    assert not r["execution"]["completed"] and "not delivered" in r["execution"]["why"]
    failed = [a for a in r["issue_actions"] if a["result"] == "failed"]
    assert failed and all(a["do"] == refused and a["error"] for a in failed)
    if refused in ("open", "reopen", "update"):
        assert {a["class"] for a in failed} == {M.FAILURE, M.NEW}, (
            "one refusal does not stop the other"
        )
    assert r["source_checks"]["requests"], "what was seen is still reported"
    world.hub.refuse = set()
    r = world.run("2027-01-13")
    assert r["execution"]["completed"]
    assert [x["at"][:10] for x in r["earlier_runs"]["not_completed_since"]] == ["2027-01-12"]
    if refused == "comment":
        assert ("comment", M.NEW) in did(r), "the reminder that was lost is sent"


@pytest.mark.parametrize("how", ["refused", "damaged"])
def test_when_its_own_issues_cannot_be_read_it_still_looks_but_writes_nothing(world, how):
    world.post("jan")
    world.run()
    if how == "refused":
        world.hub.unreadable = True
    else:
        world.issue(M.NEW)["body"] = "edited by hand"
    before = len(world.hub.log)
    r = world.run()
    assert not r["execution"]["completed"] and states(r) == [4]
    assert len(world.hub.log) == before and len(world.hub.all) == 1, "no second issue"


def test_a_quiet_day_on_which_its_issues_cannot_be_read_is_not_a_completed_run(world):
    world.hub.unreadable = True
    r = world.run()
    assert r["issue_actions"] == [] and not r["execution"]["completed"]
    assert "could not be read" in r["execution"]["why"]


def test_a_trial_reports_and_changes_nothing(world):
    world.trial = True
    world.post("jan")
    world.fails[NEWEST] = "HTTP 403"
    r = world.run(event="workflow_dispatch")
    assert states(r) == [1, 4] and world.hub.all == {} and world.hub.log == []
    assert {a["result"] for a in r["issue_actions"]} == {"not made: this is a trial"}
    assert "**Trial**" in G.in_words(r)


def test_a_sequence_of_every_kind_of_day_always_gives_a_full_report(world):
    """A long run of random days: every report is complete, at most one issue of a kind is open, and
    unchanged is never said beside anything else."""
    import random

    rng = random.Random(7)
    world.day = "2026-12-20"
    for _ in range(150):
        world.fails = {
            u: rng.choice(["HTTP 403", "timed out"])
            for u in ("page", NEWEST, JAN)
            if rng.random() < 0.15
        }
        world.links = [u for u in (JAN, NEWEST, OLD) if rng.random() < 0.8]
        world.serves[JAN] = world.books["jan"][1]
        world.serves[NEWEST] = world.books["jan2" if rng.random() < 0.1 else "newest"][1]
        for i in world.hub.all.values():
            i["open"] = i["open"] and rng.random() > 0.05
        r = world.run()
        assert r["execution"]["completed"] and set(r) >= G.REQUIRED
        assert 3 not in states(r) or states(r) == [3]
        assert G.in_words(r)
        kinds = [i["class"] for i in world.hub.all.values() if i["open"]]
        assert len(kinds) == len(set(kinds))
        waiting = M.unresolved(r["review"]["observations"])
        assert (r["mode"]["cadence"] == "daily") or not waiting
        assert (
            checks(r) != "failed"
            or r["clocks"]["last_successful_source_check"] != r["run"]["started"]
        )


# ---- the runner: requests, GitHub, files and the exit code -------------------------------------------


class Reply:
    def __init__(self, status=200, body=b"", url=None, kind="text/html", data=None):
        self.status_code, self.url, self.ok = status, url, status < 400
        self.headers, self._body, self._data = {"content-type": kind}, body, data
        self.content = body

    def iter_content(self, n):
        yield from (self._body[i : i + n] for i in range(0, len(self._body), n))

    def json(self):
        return self._data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Session:
    """Answers in turn; an exception is raised."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []

    def _next(self, *said):
        self.sent.append(said)
        a = self.answers.pop(0)
        if isinstance(a, Exception):
            raise a
        a.url = a.url or said[1]
        return a

    def get(self, url, **kw):
        return self._next("GET", url, kw)

    def request(self, method, url, **kw):
        return self._next(method, url, kw)


def test_a_refusal_is_the_answer_and_is_not_asked_again():
    s = Session(Reply(403))
    f = G.fetch(M.PAGE, S.ANNOUNCEMENT, s, wait=0)
    assert not f.ok and f.error == "HTTP 403" and len(s.sent) == 1
    assert s.sent[0][2]["headers"] == G.HEADERS, "the project's own agent"


@pytest.mark.parametrize(
    "first", [requests.Timeout("x"), requests.ConnectionError("x"), Reply(503)]
)
def test_a_passing_fault_is_asked_once_more(first):
    f = G.fetch(M.PAGE, S.ANNOUNCEMENT, Session(first, Reply(200, b"ok")), wait=0)
    assert f.ok and f.body == b"ok" and f.attempts == 2


def test_two_faults_are_a_failure_in_stable_words():
    s = Session(requests.Timeout("at 0x1"), requests.Timeout("at 0x2"))
    f = G.fetch(M.PAGE, S.ANNOUNCEMENT, s, wait=0)
    assert (f.ok, f.error, f.attempts) == (False, "timed out", 2)


def test_other_hosts_are_neither_asked_nor_believed(monkeypatch):
    s = Session()
    assert not G.fetch(M.CANDIDATE, "https://example.com/a.xlsx", s, wait=0).ok and s.sent == []
    assert not G.fetch(M.CANDIDATE, NEWEST.replace("https", "http"), s, wait=0).ok
    f = G.fetch(
        M.PAGE, S.ANNOUNCEMENT, Session(Reply(200, b"x", url="https://login.ed.gov/")), wait=0
    )
    assert not f.ok and "redirected away" in f.error
    monkeypatch.setattr(G, "MOST_BYTES", 10)
    f = G.fetch(M.CANDIDATE, NEWEST, Session(Reply(200, b"x" * 11)), wait=0)
    assert not f.ok and "larger than" in f.error


def test_a_fetch_is_reported_without_its_contents():
    d = M.Fetch(M.PAGE, "u", True, status=200, body=b"secret").as_dict()
    assert d["bytes"] == 6 and len(d["sha256"]) == 64 and d["method"] == "GET" and "body" not in d
    assert M.Fetch(M.PAGE, "u", False, "HTTP 403").as_dict()["sha256"] is None


def _hub(*answers):
    return G.GitHub("someone/repo", "tok-123", Session(*answers), wait=0)


def test_github_is_retried_when_busy_but_a_write_that_timed_out_is_not_repeated():
    assert _hub(Reply(502), Reply(429), Reply(200)).call("PATCH", "issues/1").ok
    hub = _hub(requests.Timeout("x"), Reply(201))
    with pytest.raises(G.Undelivered, match="POST issues"):
        hub.call("POST", "issues")
    assert len(hub.session.sent) == 1
    with pytest.raises(G.Undelivered, match="HTTP 403") as e:
        _hub(Reply(403)).call("POST", "issues")
    assert "tok-123" not in str(e.value)


def test_an_issue_is_opened_for_the_owner_and_later_acts_use_its_number():
    hub = _hub(Reply(201, data={"number": 9}), Reply(201))
    act = M.Act("open", M.NEW, None, "body", "why")
    n = hub.act(act, None)
    hub.act(dataclasses.replace(act, do="comment"), n)
    (_, _, kw), (_, url, _) = hub.session.sent
    assert kw["json"]["assignees"] == ["someone"] and kw["json"]["labels"] == [G.LABEL]
    assert url.endswith("/issues/9/comments")


def test_only_issues_the_monitor_opened_are_read():
    body = M.marker(
        {
            "class": M.FAILURE,
            "status": "failing",
            "failing": [],
            "reminded": "2027-01-05T00:00:00+00:00",
        }
    )
    mine = {"number": 3, "state": "open", "created_at": "2027-01-05T13:17:00Z", "body": body}
    theirs = {**mine, "number": 4, "user": {"login": "stranger"}}
    hub = _hub(Reply(data=[{**mine, "user": {"login": G.BOT}}, theirs]))
    assert [i.number for i in hub.issues()] == [3]


def test_history_comes_from_this_workflows_own_runs_on_main():
    def run(n, event="schedule", status="completed"):
        at = "2027-01-05T13:17:00Z"
        return {"id": n, "event": event, "status": status, "created_at": at, "html_url": "u", "conclusion": "success"}  # fmt: skip

    def zipped(report):
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            z.writestr("report.json", json.dumps(report))
        return Reply(body=b.getvalue())

    good = dict.fromkeys(G.REQUIRED, {}) | {
        "execution": {"completed": True},
        "carry": dict(M.NO_HISTORY),
    }
    art = {"id": 5, "name": G.ARTIFACT["completed"], "expired": False}
    runs = [run(9), run(8, "pull_request"), run(7), run(6), run(5)]
    hub = _hub(
        Reply(data={"workflow_runs": runs}),
        Reply(data={"artifacts": [{**art, "name": G.INCOMPLETE}]}),
        Reply(data={"artifacts": [art]}),
        zipped(good),
    )
    got, why, since = G.last_completed(hub, this_run=9)
    assert got == good and why == "" and len(since) == 1
    assert "branch=main" in hub.session.sent[0][1]
    asked = [u for _, u, _ in hub.session.sent if u.endswith("/artifacts")]
    assert [u.split("/")[-2] for u in asked] == ["7", "6"], "not this run, nor a pull request's"
    failed = good | {"execution": {"completed": False}}
    hub = _hub(
        Reply(data={"workflow_runs": [run(5)]}), Reply(data={"artifacts": [art]}), zipped(failed)
    )
    assert G.last_completed(hub, 9)[0] is None, "whatever it was called"
    for bad in (Reply(500), Reply(data={}), Reply(data=None)):
        got, why, _ = G.last_completed(_hub(*[bad] * 3), this_run=9)
        assert got is None and "could not be read" in why
    other = good | {"carry": {"old": 1}}
    hub = _hub(
        Reply(data={"workflow_runs": [run(5)]}), Reply(data={"artifacts": [art]}), zipped(other)
    )
    assert G.last_completed(hub, 9)[1] == "the last report was written by another version"


@pytest.fixture
def local(monkeypatch, tmp_path):
    for k in (
        "GITHUB_TOKEN",
        "GITHUB_REPOSITORY",
        "GITHUB_REF",
        "GITHUB_OUTPUT",
        "GITHUB_EVENT_NAME",
    ):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    return tmp_path


def test_a_crash_leaves_an_incomplete_report_and_a_red_run(local, monkeypatch, capsys):
    def boom():
        raise RuntimeError("no data")

    monkeypatch.setattr(G, "live_version", boom)
    assert G.main(["--out", str(local / "out")]) == 1
    r = json.loads((local / "out" / "report.json").read_text())
    assert r["execution"] == {"completed": False, "why": "RuntimeError: no data"}
    assert "not completed" in (local / "out" / "report.md").read_text()
    monkeypatch.setenv("GITHUB_REF", "refs/heads/main")
    monkeypatch.setenv("GITHUB_REPOSITORY", "someone/repo")
    monkeypatch.setenv("GITHUB_TOKEN", "tok-123")
    assert G.main(["--out", str(local / "out")]) == 1
    assert f"artifact={G.INCOMPLETE}" in (local / "output").read_text()
    assert "tok-123" not in (local / "out" / "report.json").read_text() + capsys.readouterr().out


def test_a_local_run_is_a_trial_against_the_real_registry(local, monkeypatch):
    """The registry, the published file and the git history are the real ones; only ED is not asked."""
    links = [r.url for r in S.RELEASES.values()] + [x.url for x in S.UNUSED_LISTS]

    def get(what, url):
        if what == M.PAGE:
            return M.Fetch(what, url, True, final_url=url, at=G.utc().isoformat(), body=page(links))
        return M.Fetch(what, url, False, "timed out", at=G.utc().isoformat())

    monkeypatch.setattr(G, "fetch", get)
    assert G.main(["--out", str(local / "out")]) == 0
    r = json.loads((local / "out" / "report.json").read_text())
    assert r["run"]["trial"] and states(r) == [1], "every list ED links today is known"
    assert r["versions"]["live"] == r["versions"]["registered"]
    assert f"artifact={G.ARTIFACT['trial']}" in (local / "output").read_text()


def test_the_registry_knows_every_list_once_and_can_be_marked_withdrawn():
    reg = G.registry()
    urls = [M.normal(r.url) for r in (*reg.releases, *reg.unused)]
    assert len(urls) == len(set(urls)) == 6 and reg.newest.url == S.SOURCE_URL
    assert all(re.fullmatch(r"[0-9a-f]{64}", r.sha256) for r in (*reg.releases, *reg.unused))
    w = S.Withdrawn("2027-01-20", "2027-01-21", "why")
    gone = [dataclasses.replace(r, withdrawn=w) for r in reg.releases]
    with pytest.raises(ValueError, match="every registered release"):
        _ = M.Registry(tuple(gone)).newest


def test_the_notification_test_runs_on_main_only(local, monkeypatch):
    assert G.main(["--notification-test"]) == 1
    hub = _hub(Reply(201, data={"number": 7}), Reply(201))
    G.notification_test(hub)
    (_, _, first), (_, url, _) = hub.session.sent
    assert first["json"]["title"].startswith("TEST:") and first["json"]["labels"] == [G.TEST_LABEL]
    assert first["json"]["assignees"] == ["someone"] and url.endswith("/issues/7/comments")


def test_the_workflow_keeps_the_signals_apart():
    text = WORKFLOW.read_text()
    live = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "schedule:" not in live, "not before the tests on the real services"
    perms = re.search(r"^permissions:\n((?:  .*\n)+)", text, re.M).group(1)
    assert sorted(re.findall(r"(\w+): (\w+)", perms)) == [
        ("actions", "read"), ("contents", "read"), ("issues", "write"),
    ]  # fmt: skip
    steps = re.findall(r"- name: (.+)", live)
    order = ["Check ED's list and keep the issues current", "Save the report", "Tell Healthchecks the run completed"]  # fmt: skip
    assert [s for s in steps if s in order] == order, (
        "checks and issues, then the report, then the ping"
    )
    ok, bad = (
        live.split(f"- name: Tell Healthchecks the run {w}")[1] for w in ("completed", "failed")
    )
    main = "github.ref == 'refs/heads/main'"
    assert f"if: success() && env.CHECK == 'true' && {main}" in ok.split("run:")[0]
    assert f"if: failure() && env.CHECK == 'true' && {main}" in bad and "$PING/fail" in bad
    assert "hc-ping" not in text and text.count("secrets.HC_PING_FVTGE") == 2
    assert "continue-on-error" not in live and "|| true" not in live


def test_nothing_here_can_publish():
    for f in ("fvtge_monitor.py", "fvtge_monitor_run.py"):
        text = (S.ROOT / "pipeline" / f).read_text()
        for word in (
            "push",
            "COPY ",
            "to_parquet",
            "write_table",
            "source.write",
            "source.read_rows",
        ):
            assert not re.search(rf"[\"'(. ]{re.escape(word)}[\"'( ]", text), f"{f}: {word}"
