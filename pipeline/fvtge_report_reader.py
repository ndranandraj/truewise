"""Say what is in one of ED's FVT/GE reporting spreadsheets, without publishing it.

The strict reader (pipeline.build_fvtge_source) stops at its first refusal and accepts only registered
bytes. That is right for publishing, and no use for looking at a list ED has just posted, which is by
definition unregistered. This reader takes the bytes of a workbook and returns observations:

  * Every check says passed, failed (with everything that was found) or not evaluated (with why). A
    failure never stops a later check that can still run, and a check that did not run is never a pass.
  * A layout no registered release has (a new, missing or moved column) is reported by name, and the
    checks that need the layout are not evaluated. In a known layout every rule runs and every failure
    is listed.
  * Counts are given only when every check they rest on was evaluated and passed. Otherwise they are
    unavailable, with the reason.
  * It cannot publish: it has no output path, writes no file, and only reads the registry. The strict
    reader is still the only route to a Parquet file, and none of its rules are used or changed here.
    tests/test_fvtge_report_reader.py holds the two together: whatever the strict reader refuses must
    be a failed check here.

What a file is compared with: the registered release whose SHA-256 it has, or, for an unregistered
file, the newest registered release with the same Data columns.

Usage (from repo root), to look at a downloaded list before registering it:
    python -m pipeline.fvtge_report_reader data/raw/fvtge-updates/NEW.xlsx     # prints; writes nothing
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl

from pipeline.build_fvtge_source import (
    CONTROLS,
    CURRENT,
    FREQ_IDENTIFIERS,
    PRIOR,
    RELEASES,
    Release,
)

PASSED, FAILED, NOT_EVALUATED = "passed", "failed", "not evaluated"

# In the order they are reported. "registered" is an observation about the file, not about its
# contents, so it is the one check that a count does not rest on: a new list is never registered.
CHECKS = (
    "workbook",
    "registered",
    "compile date",
    "sheets",
    "columns",
    "identifiers",
    "statuses",
    "derived counts",
    "frequencies",
)
COUNTS_REST_ON = tuple(c for c in CHECKS if c != "registered")

SHEETS = ("Overview", "Variable Definitions", "Frequencies", "Data")  # in every version so far
OPTIONAL_SHEETS = ("Technical",)  # from 28 August; it then holds the compile date
CYCLES = {PRIOR: "2024 and 2025 reporting cycles", CURRENT: "2026 reporting cycle"}


@dataclass(frozen=True)
class Check:
    name: str
    status: str
    found: tuple[str, ...] = ()  # everything that failed
    why: str = ""  # why it was not evaluated


@dataclass(frozen=True)
class Count:
    """Colleges with at least one required component not submitted, for one group of cycles."""

    cycle: str
    components: int
    missing: int
    of: int
    of_what: str
    compiled: str


@dataclass(frozen=True)
class Inspection:
    sha256: str
    size: int
    registered_as: str | None
    compared_with: str | None
    compiled: str | None  # ED's own compile date, from its text
    updated: str | None  # ED's own "UPDATE m/d/yyyy" line
    checks: tuple[Check, ...]
    listed: int | None  # institution rows; None when the Data sheet could not be read as one
    counts: tuple[Count, ...] | None
    counts_unavailable: str
    # The institution rows, for compare(). Never printed or saved.
    rows: tuple[dict, ...] = field(default=(), repr=False)

    def check(self, name: str) -> Check:
        return next(c for c in self.checks if c.name == name)

    @property
    def usable(self) -> bool:
        """A valid workbook at all (the monitor's state 6 is the opposite)."""
        return self.check("workbook").status == PASSED

    def as_dict(self) -> dict:
        """For the monitor's JSON report. The rows stay out: they are ED's file, not an observation."""
        return {
            "sha256": self.sha256,
            "bytes": self.size,
            "registered_as": self.registered_as,
            "compared_with": self.compared_with,
            "compiled": self.compiled,
            "updated": self.updated,
            "checks": [
                {"name": c.name, "status": c.status, "found": list(c.found), "why": c.why}
                for c in self.checks
            ],
            "listed": self.listed,
            "counts": None if self.counts is None else [vars(c) for c in self.counts],
            "counts_unavailable": self.counts_unavailable,
        }


def _q(value) -> str:
    """A value from the file, as it would be typed, and never longer than a line."""
    text = repr(value)
    return text if len(text) <= 80 else text[:77] + "..."


def _blank(value) -> bool:
    return value is None or value == ""


def _open(data: bytes) -> tuple[dict[str, list[tuple]], str]:
    """Every sheet's rows, or why the bytes are not a workbook. Reading is part of the check: a
    truncated sheet opens and fails only when its rows are read."""
    if not data.startswith(b"PK\x03\x04"):
        return {}, f"the body is not a zip file; it starts with {_q(data[:24])}"
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True)
        return {ws.title: [tuple(r) for r in ws.iter_rows(values_only=True)] for ws in wb}, ""
    except Exception as exc:  # any failure to open it is the observation, whatever openpyxl raises
        return {}, f"it does not open as a workbook ({type(exc).__name__}: {str(exc)[:120]})"


def _text(sheets: dict[str, list[tuple]], *names: str) -> str:
    return " ".join(str(c) for n in names for r in sheets.get(n, []) for c in r if c)


def _dates(text: str) -> list[str]:
    """Each compile date the text gives ("compiled on October 5th, 2026"), once, as ISO dates."""
    out = []
    for month, day, year in re.findall(
        r"compiled on ([A-Z][a-z]+) (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})", text
    ):
        try:
            when = dt.datetime.strptime(f"{month} {day} {year}", "%B %d %Y").date().isoformat()
        except ValueError:
            continue
        if when not in out:
            out.append(when)
    return out


def _updated(text: str) -> str | None:
    m = re.search(r"UPDATE (\d{1,2})/(\d{1,2})/(\d{4})", text)
    try:
        return dt.date(int(m[3]), int(m[1]), int(m[2])).isoformat() if m else None
    except ValueError:
        return None


def _column_findings(header: tuple, releases: list[Release]) -> list[str]:
    """How the header differs from the registered layout it is closest to, column by column."""
    near = max(releases, key=lambda r: (len(set(r.columns) & set(header)), r.compiled))
    name = f"the {near.compiled} release"
    out = [f"column {_q(c)} is not in {name}" for c in header if c not in near.columns]
    out += [f"column {_q(c)} of {name} is missing" for c in near.columns if c not in header]
    out += [f"column {_q(c)} appears {n} times" for c, n in Counter(header).items() if n > 1]
    shared = [c for c in header if c in near.columns]
    order = [c for c in near.columns if c in header]
    if len(shared) == len(order):
        out += [
            f"column {_q(a)} is where {name} has {_q(b)}"
            for a, b in zip(shared, order, strict=True)
            if a != b
        ]
    return out


def _identifier_findings(numbered: list[tuple[int, dict, tuple]]) -> list[str]:
    out, seen = [], Counter()
    for n, d, beyond in numbered:
        op = d["opeid6"]
        if not isinstance(op, str) or len(op) != 6 or not op.isdigit():
            out.append(f"row {n} has OPEID {_q(op)}, not six digits as text")
        seen[op if isinstance(op, str) else _q(op)] += 1
        for col, what in (("instnm", "name"), ("stabbr", "state")):
            if not d[col]:
                out.append(f"row {n} (OPEID {_q(op)}) has no {what}")
        if d["control"] not in CONTROLS:
            out.append(f"row {n} (OPEID {_q(op)}) has an unknown control {_q(d['control'])}")
        if beyond:
            out.append(f"row {n} (OPEID {_q(op)}) has values beyond the last column")
    out += [f"OPEID {op} appears {k} times" for op, k in seen.items() if k > 1 and op != "None"]
    return out or ([] if numbered else ["the Data sheet lists no institutions"])


def _status_findings(body: list[dict], ref: Release, releases: list[Release]) -> list[str]:
    """Every status the compared release does not have, with its count. Nothing is mapped."""
    earlier = {s: r.compiled for r in reversed(releases) for s in r.statuses}  # the latest wins
    comps = [c for c in ref.columns if c in PRIOR + CURRENT]
    new = Counter((c, _q(d[c])) for d in body for c in comps if not _known(d[c], ref.statuses))
    names = {_q(s): when for s, when in earlier.items()}
    return [
        f"{col} has a status the {ref.compiled} release does not: {status}, on {n:,} "
        f"row{'s' if n > 1 else ''}"
        + (f" (the {names[status]} release had it)" if status in names else "")
        for (col, status), n in new.items()
    ]


def _known(value, statuses: frozenset[str]) -> bool:
    return isinstance(value, str) and value in statuses


def _derived_findings(numbered: list[tuple[int, dict, tuple]], ref: Release) -> list[str]:
    out = []
    for n, d, _ in numbered:
        for num, (group, flag, yes, no) in ref.counts.items():
            ns = sum(d[c] == "Not Submitted" for c in group)
            at = f"row {n} (OPEID {_q(d['opeid6'])})"
            if type(d[num]) is not int or d[num] != ns:
                out.append(f"{at}: {num} is {_q(d[num])}, but {ns} components are Not Submitted")
            if d[flag] != (yes if ns else no):
                out.append(f"{at}: {flag} is {_q(d[flag])}, which disagrees with {ns} missing")
    return out


def _frequency_findings(rows: list[tuple], ref: Release, body: list[dict]) -> list[str]:
    """ED's Frequencies sheet against the rows, both ways: every fault, not the first."""
    width = len(ref.freq_header)
    if not rows or tuple(rows[0]) != ref.freq_header:
        return [f"the Frequencies header is {_q(rows[0] if rows else None)}, not {ref.freq_header}"]
    has_count = "Count (N)" in ref.freq_header
    out: list[str] = []
    listed: dict[str, dict[str, tuple]] = {}
    identifiers: set[str] = set()
    extra: set[str] = set()
    var = None
    for n, r in enumerate(rows[1:], start=2):
        r = r + (None,) * (width - len(r))
        if all(_blank(v) for v in r):
            continue
        if not all(_blank(v) for v in r[width:]):
            out.append(f"row {n} has values beyond the {width} columns")
        head, outcome, *vals = r[:width]
        if isinstance(head, str) and head.startswith("Note") and all(_blank(v) for v in r[1:]):
            var = None  # a note ends the group above it
            continue
        if not _blank(head):
            var = str(head)
        if var is None:
            out.append(f"row {n} has an outcome but no variable")
            continue
        if var in FREQ_IDENTIFIERS:
            once = var not in identifiers and not _blank(head)
            if not once or _blank(outcome) or any(v != "N/A" for v in vals):
                out.append(f"row {n}: {var} is an identifier, listed once with N/A only")
            identifiers.add(var)
            continue
        if var not in ref.freq_groups:
            if var not in extra:
                out.append(f"counted group {_q(var)} is not in the {ref.compiled} release")
            extra.add(var)
            continue
        group = listed.setdefault(var, {})
        if _blank(outcome):
            out.append(f"row {n} ({var}) has no outcome")
            continue
        key = str(outcome)
        if key in group:
            out.append(f"{var} = {_q(key)} is listed more than once")
            continue
        count, pct = vals if has_count else (None, vals[0])
        if has_count and type(count) is not int:
            out.append(f"{var} = {_q(key)} has count {_q(count)}, not a whole number")
        if type(pct) not in (int, float):
            out.append(f"{var} = {_q(key)} has percentage {_q(pct)}, not a number")
        group[key] = (count, pct)
    for var in ref.freq_groups:
        if var not in listed:
            out.append(f"there is no group for {_q(var)}")
            continue
        actual = Counter(str(d[var]) for d in body)
        for key, (count, pct) in listed[var].items():
            got = actual.get(key, 0)
            if has_count:
                if type(count) is int and count != got:
                    out.append(f"{var} = {_q(key)} is given as {count:,}; the rows give {got:,}")
            elif type(pct) in (int, float) and body:
                places = len(str(pct).split(".")[1]) if "." in str(pct) else 0
                if round(100 * got / len(body), places) != round(float(pct), places):
                    share = 100 * got / len(body)
                    out.append(f"{var} = {_q(key)} is given as {pct}%; the rows give {share:.4f}%")
        unlisted = sorted(set(actual) - set(listed[var]))
        if unlisted:
            out.append(f"{var} has {', '.join(map(_q, unlisted))} in the rows, not listed")
    return out


def _counts(body: list[dict], ref: Release, compiled: str) -> tuple[Count, ...]:
    """Each group of cycles on its own, with its own denominator, as the finding counts them."""
    out = []
    for num, (group, *_rest) in ref.counts.items():
        if group not in CYCLES:
            continue  # ED's total over both, which is not a third population
        if group == PRIOR:
            due, what = body, "institutions listed"
        else:
            due = [d for d in body if any(d[c] in ("Submitted", "Not Submitted") for c in group)]
            what = "institutions required to report at least one component"
        missing = sum(d[num] > 0 for d in due)
        out.append(Count(CYCLES[group], len(group), missing, len(due), what, compiled))
    return tuple(out)


def inspect(data: bytes, releases: Iterable[Release] | None = None) -> Inspection:
    """Everything that can be said about these bytes. Never raises on a bad file, and writes nothing."""
    known = sorted(
        RELEASES.values() if releases is None else releases, key=lambda r: r.compiled, reverse=True
    )
    sha = hashlib.sha256(data).hexdigest()
    registered = next((r for r in known if r.sha256 == sha), None)
    checks: dict[str, Check] = {}

    def record(name: str, found: list[str]) -> None:
        checks[name] = Check(name, FAILED if found else PASSED, tuple(found))

    def skip(why: str, *names: str) -> None:
        for name in names:
            checks[name] = Check(name, NOT_EVALUATED, why=why)

    record("registered", [] if registered else ["these bytes are not a registered release"])
    sheets, problem = _open(data)
    record("workbook", [problem] if problem else [])
    compiled = updated = ref = None
    numbered: list[tuple[int, dict, tuple]] = []
    layout = ("identifiers", "statuses", "derived counts", "frequencies")
    if problem:
        skip("the file is not a usable workbook", "compile date", "sheets", "columns", *layout)
    else:
        text = _text(sheets, "Overview", *OPTIONAL_SHEETS)
        updated, dates = _updated(text), _dates(text)
        compiled = dates[0] if len(dates) == 1 else None
        found = []
        if registered:
            where, phrase = registered.compile_sheet, registered.compile_phrase
            if phrase not in _text(sheets, where):
                found.append(f"the {where} sheet does not say {_q(phrase)}; it gives {dates}")
        elif not compiled:
            found.append(f"ED's text gives {len(dates)} compile dates, not one: {dates}")
        record("compile date", found)

        expected = (*SHEETS, *OPTIONAL_SHEETS)
        record(
            "sheets",
            [f"there is no {s} sheet" for s in SHEETS if s not in sheets]
            + [f"sheet {_q(s)} is new" for s in sheets if s not in expected],
        )
        data_rows = sheets.get("Data")
        if data_rows is None:
            skip("there is no Data sheet", "columns", *layout)
        else:
            header = tuple(data_rows[0]) if data_rows else ()
            same = [r for r in known if r.columns == header]
            ref = registered if registered in same else (same[0] if same else None)
            if registered and ref is not registered:
                ref = None  # a registered release must have its own columns
            against = [registered] if registered else known
            record("columns", [] if ref else _column_findings(header, against))
            if ref is None:
                skip("the Data sheet's columns are not a registered layout", *layout)
            else:
                width = len(ref.columns)
                for n, r in enumerate(data_rows[1:], start=2):
                    if all(_blank(v) for v in r):
                        continue
                    r = r + (None,) * (width - len(r))
                    beyond = tuple(v for v in r[width:] if not _blank(v))
                    numbered.append((n, dict(zip(ref.columns, r[:width], strict=True)), beyond))
                body = [d for _, d, _ in numbered]
                record("identifiers", _identifier_findings(numbered))
                record("statuses", _status_findings(body, ref, known))
                record("derived counts", _derived_findings(numbered, ref))
                if "Frequencies" in sheets:
                    record("frequencies", _frequency_findings(sheets["Frequencies"], ref, body))
                else:
                    skip("there is no Frequencies sheet", "frequencies")

    blocking = [c for c in COUNTS_REST_ON if checks[c].status != PASSED]
    counts = None
    if not blocking:
        counts = _counts([d for _, d, _ in numbered], ref, compiled)
    return Inspection(
        sha256=sha,
        size=len(data),
        registered_as=registered.compiled if registered else None,
        compared_with=ref.compiled if ref else None,
        compiled=compiled,
        updated=updated,
        checks=tuple(checks[c] for c in CHECKS),
        listed=len(numbered) if ref else None,
        counts=counts,
        counts_unavailable="; ".join(f"{c}: {checks[c].status}" for c in blocking),
        rows=tuple(d for _, d, _ in numbered),
    )


@dataclass(frozen=True)
class Comparison:
    listed_before: int
    listed_now: int
    added: tuple[str, ...]  # OPEIDs
    removed: tuple[str, ...]


def compare(new: Inspection, old: Inspection) -> tuple[Comparison | None, str]:
    """Which institutions a list adds and drops, or None and why it cannot be said. The counts of
    each list are in its own inspection; they are not subtracted here."""
    for which, x in (("new", new), ("earlier", old)):
        if x.check("identifiers").status != PASSED:
            return None, f"the {which} list's identifiers: {x.check('identifiers').status}"
    a, b = {d["opeid6"] for d in old.rows}, {d["opeid6"] for d in new.rows}
    return Comparison(len(a), len(b), tuple(sorted(b - a)), tuple(sorted(a - b))), ""


def describe(x: Inspection, name: str, shown: int = 10) -> str:
    """The inspection in words, for a person. Long lists of failures are cut, and say so."""
    out = [
        f"{name}: {x.size:,} bytes, SHA-256 {x.sha256}",
        f"  registered as: {x.registered_as or 'not registered'}",
        f"  compared with: {x.compared_with or 'nothing (no registered layout matches)'}",
        f"  ED compiled it: {x.compiled or 'unknown'}; ED's update line: {x.updated or 'none'}",
    ]
    for c in x.checks:
        out.append(f"  {c.name}: {c.status}" + (f" ({c.why})" if c.why else ""))
        out += [f"      {f}" for f in c.found[:shown]]
        if len(c.found) > shown:
            out.append(f"      and {len(c.found) - shown:,} more")
    if x.counts is None:
        out.append(f"  counts: unavailable ({x.counts_unavailable})")
    for c in x.counts or ():
        out.append(
            f"  {c.cycle}: {c.missing:,} of {c.of:,} {c.of_what} have at least one of the "
            f"{c.components} components not submitted"
        )
    return "\n".join(out)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    ap.add_argument("file", type=Path)
    path = ap.parse_args(argv).file
    print(describe(inspect(path.read_bytes()), path.name))


if __name__ == "__main__":
    main()
