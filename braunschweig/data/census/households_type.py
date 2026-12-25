"""Auxiliary commune × hh-size × hh-type table from Zensus 2022 (1000A-2081).

The ``(commune, hh_size)`` size margin aggregated from this table (summing over
``hh_type``) is consumed by the IPF as its optional fifth margin when
``braunschweig.ipf.use_household_size_margin`` is enabled -- see
``braunschweig.ipf.prepare._build_household_size_margin`` (the flag defaults to
off, in which case the IPF is unchanged). The full ``hh_size x hh_type`` cross is
NOT added as a balanced margin: doing so would roughly double the cell count for
marginal benefit. The table is also read by the population-validation harness
(``braunschweig.analysis.population_validation``) to cross-check the synthesized
household sizes against the Zensus Familien-Haushaltstyp axis.

Output schema::

    commune_id : str   (12-digit ARS)
    hh_size    : str   "1" / "2" / "3" / "4" / "5" / "6+"
    hh_type    : str   "single" / "couple" / "couple_with_children" /
                       "single_parent" / "other_multi"
    weight     : float persons in that cell (Insgesamt rows excluded; 0 for ``-`` and ``.``)

A table with other codes than the ones below, with a value that is no number, or with cells that do
not add up to its own total rows stops the run. The functions for this are the ones of
``braunschweig.data.census.households_size_age``, which reads the sister table 1000A-3082.

Note: the value is PERSONS living in a household of the given (size, type), not
household counts: the ZGB total lands in the ~1.135 M person range (the Zensus 2022
ZGB population), well above the ZGB household count. A cache-gated regression test
pinned this until 2026-09-25, when it was removed because it skipped on every
checkout; ADR-0053 records the fact.
"""

from __future__ import annotations

import json
import os
import zipfile

import pandas as pd

from braunschweig import synpp_tokens
from braunschweig.data.census import households_size_age as _households_size_age
from braunschweig.data.census.households_size_age import (
    HSHGR2_SIZE,
    _classified_cells,
    _describe_counts,
    _require_cells_that_add_up_to_the_totals,
)

# This stage reads its table with the functions of the sister module, so a change there has to devalidate it.
_HELPER_MODULES = (_households_size_age,)


# HSHTP1 (HH-Typ nach Familien) — 5 mutually exclusive classes.
# NOTE: code labels differ from the GENESIS schema (1000A-2087 uses
# "HSH-PAAR-KIND" etc.); 1000A-2081 ships shorter codes.
HSHTP1_TYPE: dict[str, str] = {
    "HSH-EIN":    "single",                # Einpersonenhaushalt
    "PAAR-KINDX": "couple",                # Paare ohne Kind(er)
    "PAAR-KIND":  "couple_with_children",  # Paare mit Kind(ern)
    "ALLEINERZ":  "single_parent",         # Alleinerziehende
    "HSH-MEHR":   "other_multi",           # Mehrpersonenhaushalte ohne Kernfamilie
}

TABLE = "1000A-2081"
# Code columns of the table and the codes this reader knows for them.
KNOWN_CODES = {"hshgr2": HSHGR2_SIZE, "hshtp1": HSHTP1_TYPE}

# Stage report (written into context.path()): rows the reader left out and cells it counted as zero.
REPORT_FILE_NAME = "households_type_report.json"


# Default 1000A-2081 archive name, kept in sync with the configure() default so a
# standalone (context-free) caller resolves the same file the stage uses.
DEFAULT_HOUSEHOLDS_TYPE_PATH = "braunschweig/1000A-2081_de_flat.zip"


def configure(context):
    context.config("data_path")
    context.config(
        "braunschweig.households_type_path",
        DEFAULT_HOUSEHOLDS_TYPE_PATH,
    )


def _path_for_data_path(data_path: str) -> str:
    """Resolve the 1000A-2081 archive from a bare ``data_path`` string.

    This mirrors :func:`_resolve_path` but does not require a synpp ``context``,
    so the validation harness (``braunschweig.analysis.population_validation``)
    can read the same per-commune household-size source the IPF size margin uses
    without spinning up a synpp pipeline. The default archive name is the same
    one ``configure`` registers; a config override is therefore NOT reflected
    here, which is acceptable because no project config overrides this key.
    """
    return os.path.join(data_path, DEFAULT_HOUSEHOLDS_TYPE_PATH)


def _resolve_path(context) -> str:
    return os.path.join(
        context.config("data_path"),
        context.config("braunschweig.households_type_path"),
    )


def _read_csv_from_zip(path: str) -> pd.DataFrame:
    usecols = [
        "1_variable_attribute_code",  # ARS-12
        "2_variable_attribute_code",  # HSHGR2
        "3_variable_attribute_code",  # HSHTP1
        "value",
        "value_q",
    ]
    with zipfile.ZipFile(path) as zf:
        members = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not members:
            raise RuntimeError(f"No CSV inside {path}")
        with zf.open(members[0]) as fh:
            # GENESIS exports are UTF-8 with BOM; ``utf-8-sig`` strips the BOM
            # so the first header name is not prefixed with it.
            return pd.read_csv(fh, sep=";", dtype=str, usecols=usecols,
                               encoding="utf-8-sig")


def _parse_long(df: pd.DataFrame, path: str, report_path: str | None = None) -> tuple[pd.DataFrame, dict]:
    """Parse the raw 1000A-2081 frame read from ``path`` into ``commune_id x hh_size x hh_type``.

    Shared by :func:`execute` and the context-free
    :func:`load_household_size_by_commune` so both apply identical checks and
    suppression handling. Returns the table and its counts (rows left out, cells
    counted as zero). ``report_path`` receives the counts before the comparison with
    the total rows, so that a refused table leaves them as well.
    """
    df = df.rename(columns={
        "1_variable_attribute_code": "commune_id",
        "2_variable_attribute_code": "hshgr2",
        "3_variable_attribute_code": "hshtp1",
    })
    df, totals, report = _classified_cells(df, KNOWN_CODES, TABLE, path)
    if report_path is not None:
        with open(report_path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2)
    _require_cells_that_add_up_to_the_totals(df, totals, TABLE, path)

    df["hh_size"] = df["hshgr2"].map(HSHGR2_SIZE).astype("category")
    df["hh_type"] = df["hshtp1"].map(HSHTP1_TYPE).astype("category")

    return df[["commune_id", "hh_size", "hh_type", "weight"]].reset_index(drop=True), report


def load_household_size_by_commune(data_path: str, scope_prefixes) -> pd.DataFrame:
    """Per-commune household-size distribution from Zensus 2022 1000A-2081.

    Context-free counterpart of the stage's per-commune size source (the same
    table :func:`braunschweig.ipf.prepare._build_household_size_margin` consumes).
    Aggregates over ``hh_type`` to give one weight per
    ``(commune_id, hh_size)`` cell, restricted to communes whose 5-digit Kreis
    prefix is in ``scope_prefixes``. Used by the validation harness target
    loader; no synpp context required.

    Returns columns ``[commune_id, hh_size, weight]`` where ``weight`` is PERSONS
    living in a household of that size class (the 1000A statistic reports persons,
    not household counts), suppressed cells = 0.
    """
    path = _path_for_data_path(data_path)
    df, report = _parse_long(_read_csv_from_zip(path), path)
    print(f"[braunschweig.data.census.households_type] {path}: {_describe_counts(report)}")
    df["commune_id"] = df["commune_id"].astype(str)
    scope = {str(p) for p in scope_prefixes}
    df = df[df["commune_id"].str[:5].isin(scope)]
    out = (df.groupby(["commune_id", "hh_size"], observed=True, as_index=False)["weight"]
             .sum())
    if out.empty or out["weight"].sum() <= 0:
        raise RuntimeError(
            f"No Zensus 1000A-2081 persons for scope {sorted(scope)} "
            f"under {data_path}"
        )
    return out


def execute(context) -> pd.DataFrame:
    path = _resolve_path(context)
    out, report = _parse_long(_read_csv_from_zip(path), path, os.path.join(context.path(), REPORT_FILE_NAME))
    print(
        "[braunschweig.data.census.households_type] "
        f"loaded {len(out):,} cells, {_describe_counts(report)}"
    )
    return out


def validate(context):
    path = _resolve_path(context)
    if not os.path.exists(path):
        raise RuntimeError(
            f"Missing Zensus 2022 1000A-2081 ZIP at {path}. "
            "Download from https://ergebnisse.zensus2022.de."
        )
    return {
        "table_size": os.path.getsize(path),
        "helpers": synpp_tokens.source_token(_HELPER_MODULES, (), stage_label=__name__ + ".validate()"),
    }
