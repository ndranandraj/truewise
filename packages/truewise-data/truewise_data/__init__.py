"""truewise-data, clean US college program value data in two lines of Python.

    import truewise_data as tw
    programs = tw.load_programs()     # each program once: use this to count
    campuses = tw.load_value_check()  # one row per campus: use this to look up a college

Data derives from the U.S. Department of Education's College Scorecard
(Field-of-Study + Institution files), cleaned and joined so the federal
earnings-premium comparison is ready to use. See https://truewise.dev.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources
from typing import Any

__version__ = "0.2.0"

__all__ = [
    "load_programs",
    "load_value_check",
    "load_summary",
    "meta",
    "DATA_VERSION",
    "__version__",
]

# Scorecard credential levels: certificate, associate's, bachelor's.
UNDERGRADUATE = ("1", "2", "3")


def _data_file(name: str):
    return resources.files(__name__).joinpath("data", name)


@lru_cache(maxsize=1)
def meta() -> dict[str, Any]:
    """Dataset provenance: Scorecard release, generation date, row count, license."""
    with _data_file("meta.json").open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_value_check(decided_only: bool = False):
    """Return the Value Check table as a pandas DataFrame, one row per campus.

    One row per institution x 4-digit CIP x credential level. ED repeats a program's figures on every
    campus that shares its federal aid number, so do not count these rows: use load_programs().
    Key columns:
      earnings                     median earnings (USD), four years after completion where ED
                                   publishes it, otherwise one year after
      earnings_horizon             which of the two it is
      earnings_threshold_state     typical HS-grad earnings in the school's state (USD)
      earnings_premium_state       earnings - threshold (USD; negative = below)
      value_flag                   passes_earnings_premium | fails_earnings_premium | insufficient_data
      debt_median, debt_to_earnings_ratio

    Suppressed (small-cohort) values are NULL, never imputed. Pass decided_only=True
    to drop rows with insufficient data.
    """
    import pandas as pd

    with resources.as_file(_data_file("value_check.parquet")) as path:
        df = pd.read_parquet(path)
    if decided_only:
        df = df[df["value_flag"] != "insufficient_data"].reset_index(drop=True)
    return df


def load_programs(decided_only: bool = False, undergraduate_only: bool = True):
    """Return each program once, as every figure on truewise.dev counts them.

    A program is a federal aid number (opeid6) x 4-digit CIP x credential level. The row kept is ED's
    main campus where it has a verdict. Two columns describe the whole program: n_campuses, and
    program_completers (completers_count is the one campus's own).

    Undergraduate by default (certificates, associate's, bachelor's). The federal test compares
    graduate programs with bachelor's degree holders, so this table's high-school comparison is not
    the federal test for them; pass undergraduate_only=False to include them anyway.
    """
    df = load_value_check(decided_only=decided_only)
    df = df[df["counted_once"]]
    if undergraduate_only:
        df = df[df["credential_level"].isin(UNDERGRADUATE)]
    return df.drop(columns="counted_once").reset_index(drop=True)


def load_summary() -> dict[str, Any]:
    """National + state Value Check summary (fail rates, worst fields, by-state counts)."""
    with _data_file("summary.json").open("r", encoding="utf-8") as fh:
        return json.load(fh)


DATA_VERSION: str = meta().get("scorecard_release", "unknown")
