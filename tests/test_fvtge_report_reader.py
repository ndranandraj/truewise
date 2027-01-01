"""pipeline/fvtge_report_reader.py: what a new ED list contains, reported and never published.

The strict reader and this one are held together by parity: every bad file the strict reader's tests
refuse must be a failed check of the same rule here. Those cases are read from the strict reader's own
test module, so a case added there is tested here too, and a rule added to the strict reader with no
case here fails test_every_refusal_of_the_strict_reader_is_covered.
"""

from __future__ import annotations

import ast
import dataclasses
import inspect as pyinspect
import io
import json
import random
import re
import sys
import zipfile

import openpyxl
import pytest
import test_fvtge_source as T

from pipeline import build_fvtge_source as S
from pipeline import fvtge_report_reader as R

FINDING = ("columns", "identifiers", "statuses", "derived counts", "frequencies")


def _full(rel):
    """The strict reader's fixture with the Variable Definitions sheet ED always includes, which that
    reader does not look at and this one does. Registered again as itself."""
    wb = openpyxl.load_workbook(rel.path)
    if "Variable Definitions" not in wb.sheetnames:
        wb.create_sheet("Variable Definitions").append(["Variable", "Definition"])
    wb.save(rel.path)
    return dataclasses.replace(rel, sha256=S.sha256(rel.path))


def _good(tmp_path, base=S.DEC, rows=None, **kw):
    rows = rows or [
        T._row(base, "001001"),
        T._row(base, "001002", prior=["Not Submitted"] * 7, current=["Not Submitted"] * 3)
        if base is not S.AUG
        else T._row(base, "001002", prior=["Not Submitted"] * 7),
        T._row(base, "001003", prior=["Submitted"] * 6 + ["Not Submitted"]),
    ]
    return _full(T._book(tmp_path / "good.xlsx", base, rows, **kw))


def _failed(x):
    return {c.name for c in x.checks if c.status == R.FAILED}


# ---- parity with the strict reader -------------------------------------------------------------

RULES = (  # the strict reader's refusals, and the check that must fail for each
    (r"SHA-256 differs", "registered"),
    (r"sheet does not say", "compile date"),
    (r"changed the Data sheet's columns", "columns"),
    (r"not six digits|appears twice|missing name or state", "identifiers"),
    (r"unknown submission status", "statuses"),
    (r"components are Not Submitted|which disagrees with", "derived counts"),
    (r"Frequencies", "frequencies"),
)


def _rule(message: str) -> str:
    hits = [check for pattern, check in RULES if re.search(pattern, message)]
    assert len(hits) == 1, f"no one check is named for this refusal: {message}"
    return hits[0]


def _cases_of(test):
    mark = next(m for m in test.pytestmark if m.name == "parametrize")
    return mark.args[1]


def _raw(rows, rel):
    return [[d.get(c) for c in rel.columns] for d in rows]


def _no_dimensions(rel):
    """The same workbook without the optional record of each sheet's size. With it, openpyxl pads every
    row to the widest, so a stray cell shows up as a changed header instead."""
    with zipfile.ZipFile(rel.path) as z:
        parts = {n: re.sub(rb"<dimension [^>]*/>", b"", z.read(n)) for n in z.namelist()}
    with zipfile.ZipFile(rel.path, "w") as z:
        for name, body in parts.items():
            z.writestr(name, body)
    return dataclasses.replace(rel, sha256=S.sha256(rel.path))


def _bad_books(tmp_path):
    """Every bad input in the strict reader's tests, as (label, release)."""
    n = 0

    def book(rel, rows, **kw):
        nonlocal n
        n += 1
        return T._book(tmp_path / f"bad{n}.xlsx", rel, rows, **kw)

    for change, message in _cases_of(T.test_a_bad_row_is_refused_by_its_own_rule):
        rows = T._oct_rows()
        change(rows)
        yield message, book(S.OCT, rows)
    for rel, edit, message in _cases_of(
        T.test_the_frequencies_sheet_has_exactly_the_releases_groups
    ):
        yield message, book(rel, T._oct_rows() if rel is S.OCT else T._aug_rows(), freq_edit=edit)

    rows = T._oct_rows()
    raw = _raw(rows, S.OCT)
    raw[2][0] = None
    yield "a row with no OPEID", book(S.OCT, rows, raw_rows=raw)
    raw = _raw(rows, S.OCT)
    raw.insert(1, [0] * len(S.OCT.columns))
    yield "a row of zeros", book(S.OCT, rows, raw_rows=raw)
    cols = list(S.OCT.columns)
    cols[-1], cols[-2] = cols[-2], cols[-1]
    yield "two columns swapped", book(S.OCT, rows, header=cols)
    yield "another date", book(S.OCT, rows, phrase="compiled on November 2nd, 2026")
    old = [T._row(S.DEC, "001001", prior=["Not Required"] + ["Submitted"] * 6)]
    yield "a status ED dropped", book(S.DEC, old)

    def edit_first(match, col, value):
        def edit(ws):
            row = next(r for r in ws.iter_rows(min_row=3) if match(r))
            row[col].value = value(row[col].value)

        return edit

    counted = edit_first(
        lambda r: r[1].value == "Not Submitted" and isinstance(r[2].value, int), 2, lambda v: v + 1
    )
    yield "a wrong count", book(S.OCT, rows, freq_edit=counted)
    share = edit_first(lambda r: r[1].value == "Not Submitted", 2, lambda v: 12.34)
    yield "a wrong percentage", book(S.AUG, T._aug_rows(), freq_edit=share)

    def unlist(ws):
        gone = "Update: No Longer Required"
        row = next(r for r in ws.iter_rows(min_row=3) if r[1].value == gone and not r[0].value)
        for c in row:
            c.value = None

    yield "a value the sheet leaves out", book(S.OCT, rows, freq_edit=unlist)
    yield "a renamed column", book(S.OCT, rows, freq_edit=lambda ws: ws.cell(1, 3, "Count"))
    # Two refusals the strict reader's own tests do not reach.
    yield "a stray cell", _no_dimensions(book(S.OCT, rows, freq_edit=lambda ws: ws.cell(3, 7, "x")))
    blank = lambda ws: ws.cell(T._first_row_of(ws, "control"), 2).__setattr__("value", None)  # noqa: E731
    yield "no outcome", book(S.OCT, rows, freq_edit=blank)
    # Last: the right file under another release's checksum.
    yield "other bytes", dataclasses.replace(book(S.OCT, rows), sha256=S.OCT.sha256)


def test_every_bad_file_the_strict_reader_refuses_fails_the_same_rule_here(tmp_path):
    seen = 0
    for label, rel in _bad_books(tmp_path):
        with pytest.raises(SystemExit) as refused:
            S.read_rows(rel)
        x = R.inspect(rel.path.read_bytes(), [rel])
        check = x.check(_rule(str(refused.value)))
        assert check.status == R.FAILED and check.found, f"{label}: {refused.value}"
        if check.name != "registered":
            assert x.counts is None and check.name in x.counts_unavailable, label
        seen += 1
    assert seen >= 30


def test_every_refusal_of_the_strict_reader_is_covered(tmp_path, monkeypatch):
    """Each refuse() in the strict reader's rules is reached by a case above, so none can be missing
    from the parity test without this failing."""
    source = S.__loader__.get_source(S.__name__)
    calls = [
        (node.lineno, node.end_lineno)
        for fn in ast.parse(source).body
        if isinstance(fn, ast.FunctionDef) and fn.name in ("read_rows", "check_frequencies")
        for node in ast.walk(fn)
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "refuse"
    ]
    reached = set()

    def refuse(msg):
        line = sys._getframe(1).f_lineno
        reached.add(next(c for c in calls if c[0] <= line <= c[1]))
        raise SystemExit(msg)

    monkeypatch.setattr(S, "refuse", refuse)
    for _, rel in _bad_books(tmp_path):
        with pytest.raises(SystemExit):
            S.read_rows(rel)
    assert len(calls) > 15 and set(calls) - reached == set()


def test_random_damage_is_never_clean_here_and_refused_there(tmp_path):
    """Many small edits to good files, not chosen by hand: whenever the strict reader refuses, a check
    here fails, and whenever every check here passes, the strict reader accepts."""
    rng = random.Random(20261229)
    pool = [
        None,
        "",
        0,
        1,
        7,
        6.5,
        True,
        "N/A",
        "Submitted",
        "Not Submitted",
        "Not Required",
        "001001",
    ]
    good = {
        base.compiled: _good(tmp_path / base.compiled, base).path.read_bytes()
        for base in (S.AUG, S.OCT, S.DEC)
        if (tmp_path / base.compiled).mkdir() is None
    }
    refused = accepted = 0
    for i in range(150):
        base = rng.choice((S.AUG, S.OCT, S.DEC))
        wb = openpyxl.load_workbook(io.BytesIO(good[base.compiled]))
        for _ in range(rng.randint(1, 2)):
            ws = wb[rng.choice(("Data", "Frequencies"))]
            ws.cell(rng.randint(1, ws.max_row), rng.randint(1, ws.max_column)).value = rng.choice(
                pool
            )
        path = tmp_path / "damaged.xlsx"
        wb.save(path)
        rel = dataclasses.replace(base, path=path, sha256=S.sha256(path))
        x = R.inspect(path.read_bytes(), [rel])
        try:
            S.read_rows(rel)
            accepted += 1
            assert not _failed(x), (i, _failed(x))
        except AssertionError:
            raise
        except (SystemExit, Exception):  # a crash there is a refusal too
            refused += 1
            assert _failed(x) and x.counts is None, i
    assert refused > 100 and accepted > 0


# ---- a good file -------------------------------------------------------------------------------


@pytest.mark.parametrize("base", [S.AUG, S.OCT, S.DEC], ids=lambda r: r.compiled)
def test_a_good_registered_file_passes_every_check(tmp_path, base):
    rel = _good(tmp_path, base)
    x = R.inspect(rel.path.read_bytes(), [rel])
    assert [c.status for c in x.checks] == [R.PASSED] * len(R.CHECKS)
    assert x.registered_as == x.compared_with == x.compiled == base.compiled
    assert x.listed == 3 and x.counts_unavailable == "" and x.usable


def test_a_new_list_in_a_known_layout_is_reported_with_both_populations_apart(tmp_path):
    """The 2026 cycle has its own denominator: only colleges that had to report something in it."""
    gone = ["Update: No Longer Required"] * 3
    rows = [
        T._row(S.DEC, "001001", current=gone),
        T._row(S.DEC, "001002", prior=["Not Submitted"] * 7, current=gone),
        T._row(S.DEC, "001003", current=["Submitted", "Not Submitted", "Submitted"]),
        T._row(S.DEC, "001004"),
    ]
    said = "compiled on January 19th, 2027"
    rel = _good(tmp_path, S.DEC, rows, phrase=said)
    x = R.inspect(rel.path.read_bytes())  # against the real registry, which does not hold it
    assert x.registered_as is None and x.compared_with == "2026-12-07"
    assert _failed(x) == {"registered"}, "being new is the only thing to say against it"
    assert x.compiled == "2027-01-19"
    prior, current = x.counts
    assert (prior.missing, prior.of, prior.components) == (1, 4, 7)
    assert (current.missing, current.of, current.components) == (1, 2, 3)
    assert prior.of_what != current.of_what
    assert "1 of 2 institutions required to report" in R.describe(x, "new.xlsx")


def test_the_registry_is_the_default_and_is_not_changed(tmp_path):
    before = dict(S.RELEASES)
    R.inspect(_good(tmp_path).path.read_bytes())
    assert before == S.RELEASES


# ---- content that is wrong: everything is listed, and nothing is counted -----------------------


def test_every_fault_in_a_known_layout_is_listed_not_only_the_first(tmp_path):
    rows = T._oct_rows()
    rows[0].update(control="Tribal", program2526="Pending")
    rows[1].update(num_miss_prior=6)
    rows[2].update(opeid6="1003")
    rel = _full(T._book(tmp_path / "bad.xlsx", S.OCT, rows, freq_edit=T._drop_group("annual2425")))
    x = R.inspect(rel.path.read_bytes(), [rel])
    assert _failed(x) == {"identifiers", "statuses", "derived counts", "frequencies"}
    assert len(x.check("identifiers").found) == 2
    assert x.check("statuses").found == (
        "program2526 has a status the 2026-10-05 release does not: 'Pending', on 1 row",
    )
    assert "num_miss_prior is 6, but 7 components" in x.check("derived counts").found[0]
    assert x.check("frequencies").found == ("there is no group for 'annual2425'",)
    assert x.counts is None
    for name in ("identifiers", "statuses", "derived counts", "frequencies"):
        assert f"{name}: failed" in x.counts_unavailable


@pytest.mark.parametrize(
    ("edit", "said"),
    [
        # The same right count twice: nothing disagrees, so only the repeat itself can be reported.
        (T._earlier_duplicate("control", "Public", 2, 66.7), "is listed more than once"),
        (T._stray_after_note, "has an outcome but no variable"),
        (T._add_group("num_miss_2027", (0, 3, 100)), "counted group 'num_miss_2027' is not in"),
    ],
)
def test_the_frequencies_check_gives_the_reason_not_only_a_failure(tmp_path, edit, said):
    rel = _full(T._book(tmp_path / "bad.xlsx", S.OCT, T._oct_rows(), freq_edit=edit))
    x = R.inspect(rel.path.read_bytes(), [rel])
    found = x.check("frequencies").found
    assert len(found) == 1 and said in found[0], found
    assert _failed(x) == {"frequencies"}


def test_a_status_from_an_earlier_release_says_so_and_is_not_mapped(tmp_path):
    rows = [T._row(S.DEC, f"00100{i}", prior=["Not Required"] + ["Submitted"] * 6) for i in "12"]
    x = R.inspect(
        _good(tmp_path, S.DEC, rows, phrase="compiled on May 3rd, 2027").path.read_bytes()
    )
    found = x.check("statuses").found
    assert len(found) == 1 and "'Not Required', on 2 rows" in found[0]
    assert "the 2026-10-05 release had it" in found[0]
    assert x.check("derived counts").status == R.PASSED, "the later checks still ran"
    assert x.counts is None


# ---- a layout nobody has registered ------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda c: [*c, "program2627"], "column 'program2627' is not in the 2026-12-07 release"),
        (lambda c: [x for x in c if x != "control"], "column 'control' of the 2026-12-07 release"),
        (lambda c: [c[1], c[0], *c[2:]], "column 'instnm' is where the 2026-12-07 release has"),
        (lambda c: [*c[:-1], c[0]], "column 'opeid6' appears 2 times"),
    ],
)
def test_an_unknown_layout_is_named_and_what_needs_it_is_not_evaluated(tmp_path, change, said):
    rel = _good(tmp_path, header=change(list(S.DEC.columns)), phrase="compiled on May 3rd, 2027")
    x = R.inspect(rel.path.read_bytes())
    assert any(said in f for f in x.check("columns").found), x.check("columns").found
    for name in ("identifiers", "statuses", "derived counts", "frequencies"):
        c = x.check(name)
        assert c.status == R.NOT_EVALUATED and c.why and not c.found
    assert x.check("workbook").status == x.check("compile date").status == R.PASSED
    assert x.compared_with is None and x.listed is None and x.counts is None
    assert "identifiers: not evaluated" in x.counts_unavailable


def _with_sheets(rel, edit):
    wb = openpyxl.load_workbook(rel.path)
    edit(wb)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


@pytest.mark.parametrize("gone", R.SHEETS)
def test_a_missing_sheet_is_named_and_the_rest_still_runs(tmp_path, gone):
    x = R.inspect(_with_sheets(_good(tmp_path), lambda wb: wb.remove(wb[gone])))
    assert x.check("sheets").found == (f"there is no {gone} sheet",)
    assert x.counts is None
    if gone == "Data":
        assert {x.check(n).status for n in FINDING} == {R.NOT_EVALUATED}
    else:
        assert x.check("derived counts").status == R.PASSED
        freq = R.NOT_EVALUATED if gone == "Frequencies" else R.PASSED
        assert x.check("frequencies").status == freq


def test_a_new_sheet_is_named(tmp_path):
    x = R.inspect(_with_sheets(_good(tmp_path), lambda wb: wb.create_sheet("Changes")))
    assert x.check("sheets").found == ("sheet 'Changes' is new",) and x.counts is None


@pytest.mark.parametrize(
    ("said", "n"), [("current", 0), ("compiled on May 3rd, 2027, compiled on May 4th, 2027", 2)]
)
def test_a_new_list_must_give_one_compile_date(tmp_path, said, n):
    x = R.inspect(_good(tmp_path, phrase=said).path.read_bytes())
    assert f"gives {n} compile dates" in x.check("compile date").found[0]
    assert x.compiled is None and x.counts is None


# ---- not a workbook at all ---------------------------------------------------------------------


def _damaged_inside(data: bytes) -> bytes:
    """A whole zip that opens, with a sheet cut short: it fails only when the rows are read."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as a, zipfile.ZipFile(out, "w") as b:
        for name in a.namelist():
            body = a.read(name)
            b.writestr(name, body[: len(body) // 2] if "worksheets/sheet" in name else body)
    return out.getvalue()


@pytest.mark.parametrize(
    "spoil",
    [
        lambda d: b"",
        lambda d: b"<!DOCTYPE html><html><body>Access denied</body></html>",
        lambda d: d[: len(d) // 2],
        lambda d: b"PK\x03\x04" + b"not a zip",
        _damaged_inside,
    ],
    ids=["empty", "a web page", "cut short", "a false zip", "a sheet cut short"],
)
def test_a_body_that_is_not_a_workbook_is_said_to_be_that_and_nothing_else(tmp_path, spoil):
    body = spoil(_good(tmp_path).path.read_bytes())
    x = R.inspect(body)
    assert not x.usable and x.check("workbook").found
    said = x.check("workbook").found[0]
    zipped = body.startswith(b"PK")
    assert (
        "does not open as a workbook" if zipped else "the body is not a zip file; it starts with"
    ) in said
    rest = [c for c in x.checks if c.name not in ("workbook", "registered")]
    assert {c.status for c in rest} == {R.NOT_EVALUATED}
    assert all(c.why for c in rest) and x.counts is None and x.listed is None


# ---- it reports, and only reports --------------------------------------------------------------


def test_it_has_no_way_to_write_or_publish():
    tree = ast.parse(pyinspect.getsource(R))
    imported = {
        a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names
    }
    assert not imported & {"duckdb", "os", "shutil", "tempfile", "pandas", "subprocess", "requests"}
    taken = {
        a.name
        for n in ast.walk(tree)
        if isinstance(n, ast.ImportFrom) and n.module == "pipeline.build_fvtge_source"
        for a in n.names
    }
    assert not taken & {"write", "read_rows", "main", "check_frequencies"}
    called = {
        n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
        for n in ast.walk(tree)
        if isinstance(n, ast.Call)
    }
    assert not called & {"open", "write", "write_text", "write_bytes", "save", "mkdir", "unlink"}


def test_the_command_prints_and_leaves_nothing_behind(tmp_path, capsys):
    path = _good(tmp_path).path
    before = {p: p.read_bytes() for p in tmp_path.iterdir()}
    R.main([str(path)])
    assert "registered: failed" in capsys.readouterr().out
    assert {p: p.read_bytes() for p in tmp_path.iterdir()} == before


def test_the_json_report_has_every_check_and_none_of_eds_rows(tmp_path):
    x = R.inspect(_good(tmp_path).path.read_bytes())
    text = json.dumps(x.as_dict())
    assert [c["name"] for c in x.as_dict()["checks"]] == list(R.CHECKS)
    assert "A College" not in text and "001002" not in text
    assert "A College" not in repr(x), "a log line must not print the file either"


def test_a_long_list_of_failures_is_cut_for_a_person_and_says_so(tmp_path):
    rows = [T._row(S.DEC, f"0010{i:02d}", control="Tribal") for i in range(14)]
    x = R.inspect(_good(tmp_path, S.DEC, rows).path.read_bytes())
    assert len(x.check("identifiers").found) == 14
    assert "and 4 more" in R.describe(x, "new.xlsx")


# ---- what changed since the last list ----------------------------------------------------------


def test_the_comparison_names_what_was_added_and_removed(tmp_path):
    old = R.inspect(_good(tmp_path).path.read_bytes())
    rows = [T._row(S.DEC, op) for op in ("001002", "001003", "001009", "000999")]
    new = R.inspect(_good(tmp_path, S.DEC, rows).path.read_bytes())
    got, why = R.compare(new, old)
    assert why == "" and (got.listed_before, got.listed_now) == (3, 4)
    assert got.added == ("000999", "001009") and got.removed == ("001001",)


def test_a_comparison_with_a_list_that_could_not_be_read_is_unavailable(tmp_path):
    good = R.inspect(_good(tmp_path).path.read_bytes())
    bad = R.inspect(b"<html>")
    assert R.compare(bad, good) == (None, "the new list's identifiers: not evaluated")
    assert R.compare(good, bad) == (None, "the earlier list's identifiers: not evaluated")
    twice = R.inspect(
        _good(tmp_path, S.DEC, [T._row(S.DEC, "001001"), T._row(S.DEC, "001001")]).path.read_bytes()
    )
    assert R.compare(twice, good)[0] is None


# ---- ED's own files: local evidence only (skipped in CI) ---------------------------------------

UPDATES = S.RAW_DIR / "fvtge-updates"
REAL = [  # file, colleges missing for 2024 and 2025, listed, missing for 2026, required for 2026
    (S.AUG.path, 1932, 4635, None, None),
    (S.OCT.path, 1396, 4674, 1007, 4478),
    (UPDATES / "FVTTransparencySpreadsheetNovember16thFinal.xlsx", 1218, 4702, 841, 4438),
    (S.DEC.path, 1056, 4702, 680, 4423),
]


@pytest.mark.parametrize(
    ("path", "missing", "listed", "m26", "of26"), REAL, ids=lambda v: str(v)[-24:]
)
def test_eds_real_lists_give_the_findings_counts(path, missing, listed, m26, of26):
    if not path.exists():
        pytest.skip("ED's file is not in data/raw here")
    x = R.inspect(path.read_bytes())
    assert _failed(x) <= {"registered"}
    assert (x.counts[0].missing, x.counts[0].of) == (missing, listed)
    if m26 is not None:
        assert (x.counts[1].missing, x.counts[1].of) == (m26, of26)


@pytest.mark.parametrize(
    "name", ["FVTGEDataReportingFinalUpdatedAug2826.xlsx", "FVTGEDataReportingSept252026.xlsx"]
)
def test_eds_real_lists_in_an_unregistered_layout_are_not_counted(name):
    path = UPDATES / name
    if not path.exists():
        pytest.skip("ED's file is not in data/raw here")
    x = R.inspect(path.read_bytes())
    assert _failed(x) == {"registered", "columns"} and x.counts is None
    assert any("'program2526'" in f for f in x.check("columns").found)
