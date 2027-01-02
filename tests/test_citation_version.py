"""CITATION.cff, the README's citation and the package name one version.

Zenodo archives the repository as it stands when a release is published, and that copy cannot be changed:
on 1 January 2027 the citation still said 0.1.0 when 0.2.0 was ready to release."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _one(path: str, pattern: str) -> str:
    found = re.findall(pattern, (ROOT / path).read_text(encoding="utf-8"), flags=re.M)
    assert len(found) == 1, (path, found)
    return found[0]


def test_every_place_names_the_same_version():
    version = _one("packages/truewise-data/pyproject.toml", r'^version = "([^"]+)"')
    assert (
        _one("packages/truewise-data/truewise_data/__init__.py", r'^__version__ = "([^"]+)"')
        == version
    )
    assert _one("CITATION.cff", r"^version: (\S+)") == version
    for page in ("README.md", "site/methodology/index.html"):
        assert _one(page, r"\(Version ([\d.]+)\) \[Data set") == version, page


def test_the_citation_year_is_the_release_year():
    year = _one("CITATION.cff", r'^date-released: "(\d{4})-\d\d-\d\d"')
    for page in ("README.md", "site/methodology/index.html"):
        assert _one(page, r"Anandraj\. \((\d{4})\)\. Truewise") == year, page
