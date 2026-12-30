"""Generate /updates/: the public, verifiable log of the FVT Monitor.

Truewise claims it checks the Department of Education's transparency data monthly. This page
is the evidence: one entry per dated snapshot, with the exact source URLs, when it was fetched,
the file size, and a SHA-256 checksum anyone can recompute. Where two consecutive snapshots
both carry a rebuilt dataset, it also reports what actually changed between them.

Nothing here is written by hand. Every entry is read from archive/fvt/<date>/, so the page
cannot claim a check that did not happen.

Usage:
    python -m pipeline.build_updates
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import duckdb

from pipeline.build_college_pages import BASE, BEACON, FOOTER, esc, head
from pipeline.config import ROOT
from pipeline.search_copy import fit

SITE = ROOT / "site"
ARCHIVE = ROOT / "archive" / "fvt"
SNAPSHOT = "value_check_snapshot.parquet"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_source(d: Path) -> dict:
    """Parse the SOURCE.txt provenance file written when the snapshot was taken."""
    meta = {}
    src = d / "SOURCE.txt"
    if src.exists():
        for line in src.read_text().splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                meta[k.strip()] = v.strip()
    return meta


def collect_snapshots() -> list[dict]:
    """One record per dated snapshot directory, newest first."""
    if not ARCHIVE.is_dir():
        return []
    out = []
    for d in sorted(ARCHIVE.iterdir(), reverse=True):
        # monitor_diff writes archive/fvt/diffs/ once two snapshots exist. Listed as a snapshot, it
        # put "last verified diffs" on the homepage.
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name):
            continue
        if not d.is_dir():
            continue
        meta = _read_source(d)
        pq = d / SNAPSHOT
        rec = {
            "date": meta.get("snapshot_date") or d.name,
            "fetched": meta.get("downloaded_utc"),
            "field_of_study": meta.get("field_of_study"),
            "institution": meta.get("institution"),
            "has_dataset": pq.exists(),
            "sha256": _sha256(pq) if pq.exists() else None,
            "size_mb": round(pq.stat().st_size / 1e6, 2) if pq.exists() else None,
            "path": pq,
        }
        if pq.exists():
            con = duckdb.connect()
            rec["rows"] = con.sql(f"SELECT count(*) FROM read_parquet('{pq}')").fetchall()[0][0]
        out.append(rec)
    return out


def diff_between(newer: Path, older: Path) -> dict | None:
    """What changed between two rebuilt snapshots, using the shipped diff logic."""
    try:
        from pipeline.monitor_diff import compute_diff
    except Exception:
        return None
    con = duckdb.connect()
    try:
        con.execute(f"CREATE OR REPLACE TABLE old AS SELECT * FROM read_parquet('{older}')")
        con.execute(f"CREATE OR REPLACE TABLE new AS SELECT * FROM read_parquet('{newer}')")
        d = compute_diff(con)
    except Exception:
        return None
    return {k: (len(v) if hasattr(v, "__len__") else v) for k, v in d.items()}


# Corrections to published figures, newest first. A correction is logged here, in plain words, with
# what the page said before and what it says now, so a reader who quoted the old figure can see why.
CORRECTIONS = [
    {
        "date": "December 2026",
        "title": "Post-baccalaureate certificates: the federal test compares them with high-school graduates",
        "body": (
            "Pages said the federal earnings test compares every graduate program with bachelor's degree "
            "holders. The final rule makes one exception, in its table of earnings lines: a "
            "post-baccalaureate certificate, studied after a bachelor's degree, is compared with "
            "high-school graduates. The statement was wrong on the 11 pages about these certificates, and "
            "left out the exception in notes on 85 college pages, 11 major pages, Value Check, Methodology "
            "and the page that explains the test. No figure or verdict changes, because Truewise already "
            "compared these certificates with the high-school line."
        ),
        "link": "/earnings-test/",
    },
    {
        "date": "December 2026",
        "title": "Graduate-program finding: 472 programs below their federal line, not 1,760 to 3,515",
        "body": (
            "The finding compared every graduate program with one national line for bachelor's degree "
            "holders, $58,000 to $66,000, and gave a range of 1,760 to 3,515 of 11,602 programs. It said that "
            "was a likely overestimate and could not say by how much. The federal rule sets a separate line for "
            "each program, by state and field. The PEER Center has since published those lines, calculated "
            "from the Census survey the rule names, and the finding now uses them: 472 of 11,448 programs are "
            "below their line, and between 440 and 824 depending on where each college's students come from. "
            "The old count also included 90 post-baccalaureate certificates, which the Department of Education "
            "compares with high-school graduates; those are no longer counted. This is still our estimate, not "
            "the Department's result, which it expects in 2027."
        ),
        "link": "/findings/stats-grad-exposure/",
    },
    {
        "date": "December 2026",
        "title": "Compare counts undergraduate programs, as college pages do",
        "body": (
            "Compare counted every program a college reports, graduate programs included, when it "
            "showed how many were measured and how many cleared the high-school line. College pages and "
            "Value Check count undergraduate programs, because the federal earnings test compares "
            "those with high-school graduates and compares graduate programs with bachelor's degree "
            "holders. So the same college could show two different shares on two pages. Compare now "
            "counts undergraduate programs too. On the November 2026 data the share shown changes for "
            "697 of 6,012 colleges. Baylor read 99% of 69 programs and now reads 98% of 52 "
            "undergraduate programs. For 185 of the 697, every program that could be assessed is a "
            "graduate program, so Compare now says not assessed and the graduate results stay on the "
            "college's page. The share is no longer coloured green or red, because the page never explained "
            "where the colour changed. No earnings figure changed."
        ),
        "link": "/compare/",
    },
    {
        "date": "December 2026",
        "title": "College pages counted some non-credential programs as undergraduate",
        "body": (
            "Each college page leads with how many of its undergraduate programs have graduates "
            "earning more than a typical high-school graduate. From 30 September to 24 December "
            "2026 that count included non-credential programs, such as teacher certification and "
            "preparatory coursework, which ED lists apart from certificates and degrees. The "
            "site-wide headline never counted them. On 95 college pages at least one of those "
            "programs had a verdict. Counted correctly, the share was different on 57 of them: "
            "Salina Area Technical College read 1 of 2 and should have read 1 of 1. On 37 the counts were "
            "too high but the share was the same. On the last one, "
            "Alliant International University-San Diego, every program counted was non-credential, so "
            "the page should have led with its graduate programs instead. ED's November 2026 file, "
            "which the site has used since 24 December, lists no non-credential programs, so no page "
            "shows this error now. The rule behind the count is corrected too, so it will not come back "
            "if a later release lists them."
        ),
        "link": "/methodology/#the-headline-number-in-full",
    },
    {
        "date": "December 2026",
        "title": "Six colleges were shown with the wrong type",
        "body": (
            "Grand Canyon University, Waldorf University and the Valley College campuses in Beckley, "
            "Martinsburg and Cleveland were shown as private for-profit, and are now shown as private "
            "nonprofit. The University of Arizona Global Campus was shown as private for-profit, and is "
            "now shown as public. ED's College Scorecard gives a college's type in two files, and for "
            "these six the files disagree. Truewise used the program-level file. It now uses the "
            "institution file, which agrees with ED's December 2026 list of FVT/GE reporting on all "
            "six. The type is printed on each college's profile and in Value Check, and it decides "
            "which colleges a profile suggests for comparison: that list changes on 23 profiles. In "
            "the FVT/GE finding, the counts change in eight of the nine sector and credential groups, "
            "and the rate expected from sector and credential mix stays 15.1%. On the methodology "
            "page, the estimate that also covers programs with no published earnings moves from 10.4% "
            "to 10.5%. The type is also corrected in the downloadable data. No earnings figure, "
            "verdict or headline count changed."
        ),
        "link": "/methodology/#sources",
    },
    {
        "date": "December 2026",
        "title": "State college lists: renamed for what they measure, and ranked on the exact share",
        "body": (
            "The 49 state lists were titled 'Best-value colleges in [state] by graduate earnings'. "
            "They rank colleges by the share of their programs whose graduates earned more than a "
            "typical high-school graduate. Price is not part of that measure, so each list is now "
            "titled 'Colleges in [state]: how often graduates out-earn a high-school graduate'. The "
            "addresses are unchanged. Two things on the lists were wrong. First, the order used "
            "the share rounded to a whole percentage. In Oklahoma a college with 19 of 20 programs "
            "above the line was listed ahead of one with 20 of 21, because both showed as 95% and "
            "its median earnings were higher. Ranked on the exact share, the order of the colleges "
            "shown changes on 22 of the 49 lists, and on 5 (Florida, Minnesota, Missouri, New Jersey "
            "and Pennsylvania) a college with a lower share had been shown while one with a higher "
            "share was left off. Second, colleges with the same share were numbered 1, 2, 3 as if "
            "the share ranked them. That happened on all 49 lists, and on 6 (California, Illinois, "
            "Michigan, New York, Ohio and Texas) every college shown was at 100%. Colleges with the "
            "same share now have the same rank, a sentence above each table says how they are "
            "ordered, and every college tied at the cut-off is shown, so 14 lists run past 25 rows; "
            "Pennsylvania shows 78. Each list's share card named one college as number 1. On every "
            "list that college shared first place, and the card now says how many do. The share is "
            "printed with its counts, for example 19 of 20 (95%), and the download gives the counts "
            "as columns. These counts describe the lists built from the November 2026 data. On the "
            "June data, which the lists used until 24 December, the order changes on 34 lists, and "
            "on 4 a college was left off while one with a lower share was shown. No program count or "
            "earnings figure changed."
        ),
        "link": "/lists/",
    },
    {
        "date": "December 2026",
        "title": "Graduate programs compared with high-school graduates were described as the federal test",
        "body": (
            "Notes on major pages, Careers, Compare, the 49 state college lists and the older college "
            "view in the lookup described the comparison with a typical high-school graduate as the "
            "federal earnings-premium test. The federal test uses that line for undergraduate programs "
            "only; it holds graduate programs to a bachelor's-holder line. On the November 2026 data, "
            "193 of the 296 major pages have a graduate degree row, 291 of the 750 major and degree "
            "combinations in Careers are graduate degrees, and the share shown in Compare counted "
            "graduate programs at 1,544 of 4,962 colleges. So did 751 of the 954 rows then on the state lists. "
            "The notes now say that for graduate programs this is Truewise's comparison, not the "
            "federal test. No figure changed."
        ),
        "link": "/earnings-test/",
    },
    {
        "date": "December 2026",
        "title": "Major share cards: the figure did not say which degree it was for",
        "body": (
            "The image shown when a major page is shared gave one median earnings figure with no "
            "credential. On the November 2026 data, 247 of the 296 cards show a bachelor's figure; the "
            "other 49 show a master's (19), undergraduate certificate (16), associate's (8) or first "
            "professional degree (6) figure, which a reader could take for a bachelor's. The caption "
            'now names the credential first. It also said "salary"; the figure is median earnings. No '
            "figure changed."
        ),
        "link": "/majors/",
    },
    {
        "date": "December 2026",
        "title": "Bachelor's majors with the lowest debt relative to earnings gain: rounding twice misplaced four majors",
        "body": (
            "This list takes each program's debt as years of earnings gain and shows the middle figure "
            "for each major. It used program figures already rounded to one decimal, then rounded the "
            "result again. On the November 2026 data, Construction Engineering and Insurance read 0.3 "
            "years and should have read 0.4. Information Science/Studies (78 programs) and Business, "
            "Management, Marketing, and Related Support Services, Other (16) should have been listed at "
            "0.4 years and were left off. Each figure is now rounded once, and the list has 32 rows "
            "instead of 30. On the June data the same mistake gave Engineering-Related Fields 0.5 years "
            "instead of 0.4, which kept it off the list. The older college view in the lookup, now shown "
            "only when a college's own page cannot be found, had the same mistake in its typical figure, "
            "and its national median Pell share read 44% instead of 43%. College pages were not affected. "
            "The entry below about 21 tied fields also gave the list's length on the June data, 46 rows, "
            "as if it were current; it now says which data it describes."
        ),
        "link": "/lists/fastest-debt-payback-majors/",
    },
    {
        "date": "December 2026",
        "title": "FVT/GE finding refreshed to ED's 11 December list, with the 2026 cycle counted separately",
        "body": (
            "The finding now uses the list ED published on 11 December 2026, compiled on 7 December, "
            "instead of the one compiled on 6 August. 1,056 of 4,702 colleges had at least one required "
            "2024 or 2025 component recorded as not submitted, where August's list showed 1,932 of 4,635. "
            "Of those 1,932, 728 are now recorded as having submitted everything that was outstanding, "
            "ED no longer requires what was outstanding from 154, and 20 are some of each. 26 colleges "
            "are newly recorded with a component not submitted. Every other figure on the page now comes "
            "from the new list too: undergraduate programs fall short of the high-school line 8.2% of the "
            "time at colleges with nothing outstanding and 18.5% at the others, where 15.1% would be "
            "expected from their sectors and credentials. A separate section counts the 2026 cycle: "
            "680 of the 4,423 colleges with a 2026 component to report had at least one not submitted. ED's "
            "August statuses remain available as a CSV."
        ),
        "link": "/findings/fvtge-reporting/",
    },
    {
        "date": "December 2026",
        "title": "New College Scorecard data: the headline moves from 1 in 10 to 1 in 11",
        "body": (
            "The Department of Education published new College Scorecard files on 15 October and "
            "2 November 2026, and every college figure here now comes from them. Undergraduate "
            "programs whose graduates earn less than a typical high-school graduate went from 4,308 "
            "of 41,198 (10.5%) to 3,891 of 42,429 (9.2%). Part of that change is new data, and part "
            "corrects a comparison this site had wrong, described in the next entry. ED's new "
            "high-school lines, based on 2024 Census estimates and lower in most states, would alone "
            "take 10.5% to 9.8%. ED's new one-year earnings, with the programs it added and removed, "
            "would alone take it to 9.9%, and we estimate that most of that step is the correction. "
            "Where ED published a four-year figure in both files, it did not change. ED's new file gives "
            "no high-school line for Puerto Rico, so its 554 programs with a verdict, 47 of which "
            "fell short, now have none. It also dropped 156 schools that had pages here, often a "
            "sign a school has closed or merged; their addresses now lead to a page that lists them."
        ),
        "link": "/methodology/#the-headline-number-in-full",
    },
    {
        "date": "December 2026",
        "title": "Programs judged on one-year earnings were compared with a high-school line in later dollars",
        "body": (
            "Where ED publishes no four-year earnings for a program, this site uses the one-year "
            "figure and marks it. From launch in July 2026 until this update, those one-year figures "
            "were earnings measured in 2020 and 2021 and stated in 2022 dollars, while the high-school "
            "lines beside them were in 2024 dollars. That made these programs look worse than they should have. Restating the one-year figures in "
            "2024 dollars with the Consumer Price Index, we estimate that 206 of the 1,326 "
            "undergraduate programs counted as falling short on one-year earnings would not have, and "
            "that the headline would have been 4,102 of 41,198 (10.0%) instead of 4,308 (10.5%), still "
            "1 in 10. We estimate that wrong verdicts appeared on 213 college pages, and the dollar "
            "gap beside every one-year figure was too low. The 38,287 programs judged on four-year "
            "earnings were not affected. In ED's new files, one-year earnings, four-year earnings and "
            "the high-school lines are all in 2024 dollars, so the comparison is now like for like. "
            "The version 0.1.0 dataset, released in August 2026, still has the old comparison. ED "
            "states dollar years in its data dictionary, not in the data files, and we had not "
            "checked them. A data update now stops if they differ."
        ),
        "link": "/methodology/#the-headline-number-in-full",
    },
    {
        "date": "December 2026",
        "title": "Graduate-program finding: the top of its range rests on a figure in 2022 dollars",
        "body": (
            "The finding compares graduate programs' earnings with one national line for bachelor's "
            "degree holders, $58,000 to $66,000. The top of that range rests on a National Center for "
            "Education Statistics figure of $66,600, which is in 2022 dollars, while the earnings are "
            "in 2024 dollars. The page now says so beside its range. In 2024 dollars that figure is "
            "about $71,400, and 4,560 programs fall below it, against 3,515 at $66,000. The range itself "
            "has not changed yet. The finding still calls it a likely overestimate, because the "
            "federal rule holds each program to the lowest of three figures and exempts many."
        ),
        "link": "/findings/stats-grad-exposure/",
    },
    {
        "date": "December 2026",
        "title": "FVT/GE finding: its earnings figures counted graduate programs",
        "body": (
            "The finding compares how often graduates earn less than a typical high-school graduate "
            "at colleges with and without a missing file. Its three figures, 6.6%, 11.5% and 14.1%, "
            "counted every credential, including graduate programs, while the table beneath them and "
            "the method described undergraduate programs. Counted as the table counts, they were "
            "8.5%, 14.4% and 17.6%. On the new College Scorecard data they are 7.4%, 13.3% and 15.8%. "
            "It remains an association, not an explanation."
        ),
        "link": "/findings/fvtge-reporting/#earnings",
    },
    {
        "date": "December 2026",
        "title": "High schools: students-per-counselor figures that could not be real",
        "body": (
            "High School Compare showed a students-per-counselor ratio for every school that reported "
            "counselors, including filings that cannot be real: Huntington Beach High reports 300 "
            "full-time counselors for 2,721 students, which read as 9:1. These counts are in the "
            "federal data as filed. For the 50 schools reporting ten or more counselors at fewer than "
            "50 students each, Compare now shows the count as filed and no ratio, and those schools "
            "no longer count towards their state's median on High School rankings. Eleven medians "
            "move: eight states by one student, the District of Columbia by three, South Dakota by "
            "five, and Oregon by ten, from 248 to 258. At one school, "
            "Kalama High, one figure fills the counselor, police and guard columns, so its police and "
            "guard answers now read as not reported. The published dataset keeps every count as filed."
        ),
        "link": "/methodology/#k12",
    },
    {
        "date": "December 2026",
        "title": "College lookup and Compare: some percentages read one point off",
        "body": (
            "Pell, first-generation and completion shares were rounded twice, so a school at 16.45% "
            "became 16.5% and then read 17%. On the June data, this put 223 Pell "
            "shares, 200 first-generation shares and 195 completion rates one point off, nearly always "
            "too high. They are now rounded once. College profiles' earnings and cost figures were not "
            "affected."
        ),
        "link": "/methodology/",
    },
    {
        "date": "December 2026",
        "title": "College lookup: website links that did not reach the school",
        "body": (
            "The Department of Education's website field is free text, and the college lookup turned "
            "it into a link as written. Ten schools had a broken link from the value NA, and two had "
            "a broken link because a second address or a sentence followed the first. One linked to "
            "gmail.com, because its email address was entered as a web address. The link now goes to "
            "the first address given, and a value with no real address gives no link. No figures "
            "changed."
        ),
        "link": "/methodology/",
    },
    {
        "date": "December 2026",
        "title": "Bachelor's majors with the lowest debt relative to earnings gain: 21 tied fields were left out",
        "body": (
            "This list stopped at 25 rows, but on the June data 23 fields showed the same figure, 0.5 "
            "years, for its last two places. Two appeared and 21 did not, decided only by how their names "
            "sort, including Registered Nursing (835 programs), Finance (387), Computer and Information "
            "Sciences (351), Economics (317) and Civil Engineering (200). Every field tied at the cut-off "
            "is now shown, which on the June data makes 46 rows. How many rows there are depends on the "
            "data. This change altered no figure."
        ),
        "link": "/lists/fastest-debt-payback-majors/",
    },
    {
        "date": "November 2026",
        "title": "Lists and findings: rows with equal figures could change order between updates",
        "body": (
            "Rows with equal figures had no fixed order, so their order could change from one site "
            "update to the next with no change in the data. This affected five state best-value lists "
            "(Connecticut, DC, Louisiana, Oregon and Virginia), the list of fields with the most "
            "programs below the high-school line that report debt, the graduate-program exposure "
            "finding and the FVT/GE downloads. On the debt list it also changed which fields appeared: "
            "three fields tie at 20 programs for the last two places. Tied rows now have one fixed "
            "order, by name, or by federal ID where names match, and every field tied at the cut-off "
            "is shown, so that list has 26 rows. Same-named schools in the K-12 search also have a "
            "fixed order now. No count, earnings or debt figure changed."
        ),
        "link": "/lists/programs-where-debt-does-not-pay-back/",
    },
    {
        "date": "October 2026",
        "title": "College pages: the cost estimate's starting years could change between updates",
        "body": (
            "The cost section on each college page starts its estimate at the length of the "
            "school's most common undergraduate credential. On 249 college pages two or more "
            "credentials, for example certificates and associate's degrees, are listed in equal "
            "numbers, and since late September that tie was settled differently from one site "
            "update to the next with no change in the data, so the estimated total shown before you "
            "choose a number of years could change. Ties now go to the credential with more "
            "reported completions, and to the shorter credential where a tied program's count is "
            "not published or the counts are equal. Non-credential programs no longer count "
            "towards the most common credential. The estimate multiplies the yearly net price by "
            "the years chosen; it is not the school's own price for a whole program. Yearly net "
            "prices did not change."
        ),
        "link": "/methodology/#the-other-modules-in-brief",
    },
    {
        "date": "October 2026",
        "title": "Compare: college names linked to the wrong profile",
        "body": (
            "On the Compare page, each college's name linked to its profile through a second copy of "
            "the rules that name college pages. That copy had drifted from the list the site "
            "publishes: 33 colleges linked to the profile of a different college with the same name, "
            "11 linked to pages that do not exist, and 1,178 colleges that have a profile had no "
            "link. Names now link through the published list, and a test checks every college. "
            "Separately, the entry below said missing values on the compare page now use the same "
            "terms as college pages. On Compare that was true only of the hidden-gem row. Now the "
            'undergraduates, net price, "Programs measured", Pell grant and completion rows say not '
            'published where ED did not publish the figure; the "Programs clearing the bar" and '
            '"Programs falling short" rows say not assessed where no program could be assessed; and '
            'the "Typical HS-grad benchmark" row says no state benchmark where there is none. No '
            "figures changed."
        ),
        "link": "/compare/",
    },
    {
        "date": "October 2026",
        "title": "Wording clarifications: the ED spot check, and why a comparison is missing",
        "body": (
            "The methodology said our four-year earnings match the Department of Education's "
            'figures "to the dollar". That rested on a 20-program spot check against the College '
            "Scorecard site, and the page now says so: the figures matched in the programs checked. "
            "Separately, the embeddable college card said earnings were privacy-suppressed for every "
            "school it could not compare. At 530 of those 1,178 schools the reason is that there is "
            "no state benchmark; the card now gives the reason that applies. Missing values on the "
            "careers, majors, compare and methodology pages now use the same terms as college pages "
            "(not published, not assessed, no state benchmark), and wording that said programs "
            '"leave graduates" earning more or less now describes what graduates earned. No '
            "figures changed."
        ),
        "link": "/methodology/",
    },
    {
        "date": "September 2026",
        "title": "College pages: new layout, and the summary counts undergraduate programs",
        "body": (
            "The summary at the top of each college page now counts undergraduate programs, as "
            "the site's headline does, because the federal earnings test compares those with "
            "high-school graduates. Graduate programs stay in the table, compared with the same "
            "line and labelled as such. So Baylor's summary reads 49 of 51 assessed undergraduate "
            "programs, where it read 62 of 64 across all programs. The table also says why a "
            "program has no verdict: earnings not published, nothing reported, or no state "
            "benchmark, where it said insufficient data for all three. No figures changed."
        ),
        "link": "/methodology/",
    },
    {
        "date": "September 2026",
        "title": "Two statements on college pages corrected",
        "body": (
            "The entry below said college pages now say when a program's figures are shared with "
            "other campuses. That note was written but did not reach the pages until 27 September; "
            "it now appears on every campus page where it applies. Separately, 31 pages without a "
            "state benchmark (among them the Guam, Northern Marianas, American Samoa and Virgin "
            "Islands colleges) said the Department of Education's institution file had no record "
            "of the school. It does; those schools lack a benchmark for another reason, and the "
            "pages now say only that ED's data gives none. On every page without a benchmark, the "
            "program table's heading and caption no longer describe a comparison with a "
            "high-school graduate that could not be made. No figures changed."
        ),
        "link": "/methodology/",
    },
    {
        "date": "September 2026",
        "title": "Graduate counts now match the College Scorecard site",
        "body": (
            'The "Recent completers" column used a graduate count from a different award year than '
            "the one the Department of Education's College Scorecard site displays, so some programs "
            "showed very different numbers (UCLA's MBA read 3 against ED's 46). Every count now uses "
            "the figure ED displays. Earnings, debt and verdicts are unchanged; the rate weighted by "
            "graduates moved from 9.3% to 9.7%."
        ),
        "link": "/methodology/",
    },
    {
        "date": "September 2026",
        "title": "The headline now counts each undergraduate program once",
        "body": (
            "We said 1 in 11 college programs with reported earnings (5,396 of 60,202) have "
            "graduates who earn less than a typical high-school graduate. Two things were wrong "
            "with that count. The Department of Education reports field-of-study earnings for each "
            "federal institution ID and repeats the same figures on every campus sharing it, and we "
            "counted each campus as a separate program, so shared programs were counted several "
            "times. The count also included graduate programs judged against the high-school line, "
            "which is not how the federal rule judges them. Counting each program once and "
            "limiting the headline to certificates, associate's and bachelor's degrees, the figure "
            "is 1 in 10 (4,308 of 41,198, 10.5%). Across all credentials, counted once, it is 8.1%. "
            "Lists, majors, careers pass rates and both findings were recomputed the same way. "
            "College pages are unchanged except that they now say when a program's figures are "
            "shared with other campuses."
        ),
        "link": "/methodology/",
    },
    {
        "date": "September 2026",
        "title": "Relabelled the debt measure",
        "body": (
            'Profiles called a column "Years to repay" and two lists described majors that "pay '
            'off their debt fastest" and programs "where debt does not pay back". The figure is '
            "median federal debt divided by the yearly earnings gain over a high-school graduate. "
            "It is a ratio, not a repayment time, and the data does not show whether anyone repaid. "
            'It is now labelled "Debt as years of gain", and the list titles say what they measure.'
        ),
        "link": "/methodology/",
    },
]


def render(snaps: list[dict]) -> str:
    canonical = f"{BASE}/updates/"
    title = "Update log: every check of the federal data"
    desc = fit(
        "Every check of the Department of Education's program data, logged with its source, "
        "timestamp and a SHA-256 checksum you can verify yourself."
    )
    p = [head(title, desc, canonical)]
    p.append('  <main class="wrap pg">\n')
    p.append('    <nav class="crumbs">Updates</nav>\n')
    p.append("    <h1>Update log</h1>\n")
    p.append(
        '    <div class="verdict">A monthly job checks that the data we hold is intact and how old '
        "ED&rsquo;s release is. It cannot reach ED&rsquo;s servers, so each new release is fetched by "
        "hand. This page lists every snapshot, gaps included: one entry per snapshot, each with the exact "
        "files fetched, when they were fetched, and a checksum anyone can recompute. The Department of "
        "Education publishes only the current release, so this archive is the history it does not "
        "keep. Corrections to our own figures are listed first.</div>\n"
    )
    p.append('    <h2 class="sec">Corrections</h2>\n')
    for c in CORRECTIONS:
        p.append(
            f'    <div class="upd"><p class="upd-meta">{esc(c["date"])}</p>'
            f"<p><b>{esc(c['title'])}.</b> {esc(c['body'])} "
            f'<a href="{c["link"]}">Method</a>.</p></div>\n'
        )

    if not snaps:
        p.append(
            '    <p class="idline">No snapshots recorded yet. The first release fetched will be '
            "logged here.</p>\n"
        )
    else:
        with_data = [s for s in snaps if s["has_dataset"]]
        p.append(
            f'    <p class="idline">{len(snaps)} snapshot{"" if len(snaps) == 1 else "s"} recorded, '
            f"{len(with_data)} with a rebuilt dataset attached.</p>\n"
        )
        for i, s in enumerate(snaps):
            p.append('    <div class="upd">\n')
            p.append(f'      <h2 class="sec">{esc(s["date"])}</h2>\n')
            if s.get("fetched"):
                p.append(f'      <p class="upd-meta">Fetched {esc(s["fetched"])}</p>\n')
            if s["has_dataset"]:
                p.append(
                    f'      <p class="upd-meta">Rebuilt dataset: {s["rows"]:,} program rows, '
                    f'{s["size_mb"]} MB<br /><span class="mono">SHA-256 {esc(s["sha256"])}</span></p>\n'
                )
                # Report the change against the previous snapshot that also has a dataset.
                prev = next((x for x in snaps[i + 1 :] if x["has_dataset"]), None)
                if prev:
                    d = diff_between(s["path"], prev["path"])
                    if d:
                        p.append(
                            f'      <p class="upd-meta">Compared with {esc(prev["date"])}, counting '
                            "each campus&rsquo;s row: "
                            f"<b>{d.get('newly_failing', 0):,}</b> went from clearing the bar to "
                            f"falling short and <b>{d.get('newly_passing', 0):,}</b> the other way; "
                            f"<b>{d.get('gained_failing', 0) + d.get('gained_passing', 0):,}</b> "
                            f"gained a verdict, <b>{d.get('gained_failing', 0):,}</b> of them falling "
                            f"short; <b>{d.get('lost_verdict', 0):,}</b> lost one; "
                            f"<b>{d.get('added', 0):,}</b> added, <b>{d.get('removed', 0):,}</b> "
                            f"removed; <b>{d.get('earnings_revised', 0):,}</b> had earnings revised "
                            "by $1,000 or more.</p>\n"
                        )
            else:
                p.append(
                    '      <p class="upd-meta">Source files archived; no rebuilt dataset attached to '
                    "this entry.</p>\n"
                )
            for label, key in (
                ("Field of study", "field_of_study"),
                ("Institution", "institution"),
            ):
                if s.get(key):
                    p.append(
                        f'      <p class="upd-src">{label}: <span class="mono">{esc(s[key])}</span></p>\n'
                    )
            p.append("    </div>\n")

    p.append('    <h2 class="sec">Verify a snapshot yourself</h2>\n')
    p.append(
        '    <p class="src">Every snapshot lives in <span class="mono">archive/fvt/&lt;date&gt;/</span> '
        'in the <a href="https://github.com/ndranandraj/truewise">public repository</a>, next to a '
        '<span class="mono">SOURCE.txt</span> recording where it came from. To check one, download it '
        'and run <span class="mono">shasum -a 256 value_check_snapshot.parquet</span>; the result should '
        "match the checksum above. The diff logic is "
        '<span class="mono">pipeline/monitor_diff.py</span>.</p>\n'
    )
    p.append(
        '    <p class="src">Counts describe programs in the Department of Education\'s published data '
        "between two snapshot dates. A program can move because ED revised its earnings figure, because "
        "suppression changed, or because the program was added or withdrawn, so a change here is a "
        'signal to look, not a judgment about a school. Method: <a href="/methodology/">methodology</a>.</p>\n'
    )
    p.append("  </main>\n")
    p.append(FOOTER)
    p.append(BEACON)
    p.append("</body>\n</html>\n")
    return "".join(p)


def stamp_last_verified(snaps: list[dict]) -> str | None:
    """Replace the homepage footer's freshness label with the real date of the newest check.

    The footer used to read "checked monthly", which is a promise about cadence rather than a
    statement of fact: if a monitor run is missed, the badge silently becomes untrue (an audit
    caught it reading "checked monthly" 32 days after the last recorded fetch). Stamping the
    actual date from archive/fvt/ means the label can only ever say something we can prove, and
    it degrades honestly on its own when a run is skipped.
    """
    if not snaps:
        return None
    newest = snaps[0].get("date")
    home = SITE / "index.html"
    # The homepage is absent in unit tests that render the log into a temp tree; stamping is a
    # side effect of the real build, not a precondition for producing the log.
    if not newest or not home.exists():
        return None
    html = home.read_text()
    new = re.sub(
        r'(<a href="/updates/">)(?:checked monthly|last verified [0-9]{4}-[0-9]{2}-[0-9]{2})(</a>)',
        rf"\1last verified {newest}\2",
        html,
    )
    if new != html:
        home.write_text(new)
    return newest


def main() -> None:
    snaps = collect_snapshots()
    out = SITE / "updates"
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(render(snaps))
    verified = stamp_last_verified(snaps)
    print(
        f"updates: {len(snaps)} snapshot(s) -> {out}"
        + (f" | last verified {verified}" if verified else "")
    )


if __name__ == "__main__":
    main()
