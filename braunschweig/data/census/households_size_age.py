"""Joint commune × sex × age × household-size marginal from Zensus 2022.

Loads DESTATIS table ``1000A-3082`` (``Bevölkerung kompakt``,
``Gemeinden × Alter (11 Altersklassen) × Geschlecht × Größe des privaten
Haushalts``) and emits a long-format DataFrame consumed by
``braunschweig.ipf.prepare`` as the fifth IPF margin.

The table reports **persons** (``value_variable_code = PRS002``) — exactly
what the IPF model balances — so cell counts can be used directly as
targets without any HH→persons conversion.

Output schema::

    commune_id : str   (12-digit ARS, matches braunschweig.data.census.population)
    sex        : str   ("male" / "female")
    lower_age  : int   ALTKL2 lower bound (0, 3, 6, 15, 18, 25, 30, 40, 50, 65, 75)
    upper_age  : int   ALTKL2 upper bound exclusive (3, 6, …, 150)
    hh_size    : str   "1" / "2" / "3" / "4" / "5" / "6+"
    weight     : float persons in that cell (0 for ``-`` and ``.``)

``-`` (published zero) and ``.`` (cell not shown) count as zero, any other text that is
no number stops the stage (see ``_parse_value``). The same holds for a table with
other codes than the ones below (see ``_require_the_known_codes``) and for a table
whose cells do not add up to its own total rows (see
``_require_cells_that_add_up_to_the_totals``). ``braunschweig.data.census.households_type``
reads its table with the same functions.
"""

from __future__ import annotations

import json
import os
import zipfile

import numpy as np
import pandas as pd


# ALTKL2 (11 Altersklassen) → (lower, upper) with upper exclusive, as in the published flat file.
ALTKL2_AGE_BOUNDS: dict[str, tuple[int, int]] = {
    "ALT000B002": (0, 3),
    "ALT003B005": (3, 6),
    "ALT006B014": (6, 15),
    "ALT015B017": (15, 18),
    "ALT018B024": (18, 25),
    "ALT025B029": (25, 30),
    "ALT030B039": (30, 40),
    "ALT040B049": (40, 50),
    "ALT050B064": (50, 65),
    "ALT065B074": (65, 75),
    "ALT075BXXX": (75, 150),
}

# HSHGR2 → canonical hh_size bin (matches the 6 bins used downstream).
HSHGR2_SIZE: dict[str, str] = {
    "PERSON01":   "1",
    "PERSON02":   "2",
    "PERSON03":   "3",
    "PERSON04":   "4",
    "PERSON05":   "5",
    "PERSON06UM": "6+",
}

GESCH1_SEX: dict[str, str] = {"GESM": "male", "GESW": "female"}

TABLE = "1000A-3082"
# Code columns of the table and the codes this reader knows for them.
KNOWN_CODES = {"altkl2": ALTKL2_AGE_BOUNDS, "gesch1": GESCH1_SEX, "hshgr2": HSHGR2_SIZE}

# Largest accepted difference between the cells of a Kreis and its total rows, as a share of the total.
# ASSUMPTION: 1 %, i.e. at least three times the largest difference in the published tables, which arises because
# Destatis alters single values slightly for confidentiality and does not show the cells of very small
# municipalities (data records zensus2022_age_sex_size and zensus2022_households_type). A larger difference means
# that the reader loses or doubles persons.
MAXIMUM_TOTAL_DEVIATION = 0.01

# Texts of the value column that stand for zero persons, see _parse_value.
PUBLISHED_ZERO = "-"
NOT_PUBLISHED = "."

# Stage report (written into context.path()): rows the reader left out and cells it counted as zero.
REPORT_FILE_NAME = "households_size_age_report.json"


def configure(context):
    context.config("data_path")
    context.config(
        "braunschweig.households_size_age_path",
        "braunschweig/1000A-3082_de_flat.zip",
    )


def _resolve_path(context) -> str:
    return os.path.join(
        context.config("data_path"),
        context.config("braunschweig.households_size_age_path"),
    )


def _read_csv_from_zip(path: str) -> pd.DataFrame:
    """Read the single CSV inside the 1000A-3082 ZIP with stable dtypes."""
    usecols = [
        "1_variable_attribute_code",  # ARS-12 (Gemeinde)
        "2_variable_attribute_code",  # ALTKL2 code
        "3_variable_attribute_code",  # GESCH1 code
        "4_variable_attribute_code",  # HSHGR2 code
        "value",
        "value_q",
    ]
    with zipfile.ZipFile(path) as zf:
        members = [n for n in zf.namelist() if n.lower().endswith(".csv")]
        if not members:
            raise RuntimeError(f"No CSV inside {path}")
        with zf.open(members[0]) as fh:
            return pd.read_csv(fh, sep=";", dtype=str, usecols=usecols)


def _parse_value(series_value: pd.Series, series_q: pd.Series, path: str) -> pd.Series:
    """Persons of the ``value`` column of the Zensus 2022 1000A flat file at ``path``.

    * ``-`` is a published zero. It can also stand for one or two persons.
    * ``.`` means that the office does not show the cell, because the municipality is very
      small. It is counted as zero, and the stage report holds the number of these cells.
    * ``value_q`` is ``e`` for every number and empty otherwise. It separates nothing and is
      therefore not used.

    The source of these meanings is the data record ``zensus2022_age_sex_size``. Any other text
    that is no number, and an empty value, raises a RuntimeError, because a zero would lose the
    persons of the cell.
    """
    persons = pd.to_numeric(series_value, errors="coerce")
    unreadable = persons.isna() & ~series_value.isin([PUBLISHED_ZERO, NOT_PUBLISHED])
    if unreadable.any():
        texts = series_value[unreadable].fillna("(empty)").unique()[:5]
        raise RuntimeError(
            f"{int(unreadable.sum())} value(s) of {path} are neither a number nor '{PUBLISHED_ZERO}' "
            f"or '{NOT_PUBLISHED}': {', '.join(repr(text) for text in texts)}. Download the table again as flat CSV."
        )
    return persons.fillna(0.0).astype(float)


def _require_cells_that_add_up_to_the_totals(cells: pd.DataFrame, totals: pd.DataFrame, table: str, path: str) -> None:
    """Refuse a table whose cells differ from its own total rows by more than MAXIMUM_TOTAL_DEVIATION.

    Both frames have ``commune_id`` and ``weight`` (persons). They are compared per Kreis (first five
    digits). A Kreis without a total row is refused as well, because nothing vouches for its cells.
    """
    per_kreis = pd.DataFrame({
        "cells": cells.groupby(cells["commune_id"].str[:5])["weight"].sum(),
        "total": totals.groupby(totals["commune_id"].str[:5])["weight"].sum(),
    })
    deviation = (per_kreis["cells"].fillna(0.0) - per_kreis["total"]).abs()
    accepted = deviation <= MAXIMUM_TOTAL_DEVIATION * per_kreis["total"]  # False without a total row
    if not accepted.all():
        refused = per_kreis[~accepted]
        examples = "; ".join(
            f"{kreis}: cells {row.cells:,.0f}, "
            + ("no total row" if pd.isna(row.total) else f"total rows {row.total:,.0f}")
            for kreis, row in refused.fillna({"cells": 0.0}).head(5).iterrows())
        raise RuntimeError(
            f"In {len(refused)} of {len(per_kreis)} Kreise, the cells of {path} do not add up to the total rows "
            f"of the table (accepted: {MAXIMUM_TOTAL_DEVIATION:.0%}): {examples}. Download table {table} again "
            "as flat CSV, with the total rows."
        )


def _require_the_known_codes(df: pd.DataFrame, known_codes: dict[str, dict], table: str, path: str) -> None:
    """Refuse a table whose codes are not exactly the ones its reader knows (``known_codes``, per code column).

    A row with an unknown code has no age class, sex, household size or household type here. A filter would drop
    its persons without a word, and the shares and margins built on the rest would still look complete.
    """
    for column, known in known_codes.items():
        found = set(df[column])
        if found != set(known):
            raise RuntimeError(
                f"The codes of {column.upper()} in {path} are not the ones this reader knows: unknown "
                f"{sorted(found - set(known))}, missing {sorted(set(known) - found)}. Download table "
                f"{table} again as flat CSV; if Destatis changed its classes, change the code tables of the reader."
            )


def _classified_cells(
    df: pd.DataFrame, known_codes: dict[str, dict], table: str, path: str,
) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    """Split a Zensus 2022 1000A flat file into its cells and its total rows, both with their persons (``weight``).

    ``df`` has the columns ``commune_id``, ``value``, ``value_q`` and the code columns of ``known_codes``. A row
    that aggregates over one of the classifying variables has no code there. A cell has all codes, a total row has
    none, and the subtotals in between are left out. The third part of the result holds the counts for the stage
    report.
    """
    codes = list(known_codes)
    totals = df[df[codes].isna().all(axis=1)].dropna(subset=["commune_id"]).copy()
    totals["weight"] = _parse_value(totals["value"], totals["value_q"], path)

    cells = df.dropna(subset=["commune_id", *codes]).copy()
    _require_the_known_codes(cells, known_codes, table, path)
    cells["weight"] = _parse_value(cells["value"], cells["value_q"], path)

    n_published_zero = int((cells["value"] == PUBLISHED_ZERO).sum())
    n_not_published = int((cells["value"] == NOT_PUBLISHED).sum())
    return cells, totals, {
        "rows_read": len(df),
        "rows_left_out_totals_and_subtotals": len(df) - len(cells),
        "cells": len(cells),
        "cells_with_a_number": len(cells) - n_published_zero - n_not_published,
        "cells_published_as_zero": n_published_zero,
        "cells_not_published_counted_as_zero": n_not_published,
        "persons_in_cells": float(cells["weight"].sum()),
        "persons_in_total_rows": float(totals["weight"].sum()),
    }


def _describe_counts(report: dict) -> str:
    """The counts of ``_classified_cells`` for the log line of the stage."""
    return (
        f"total persons = {report['persons_in_cells']:,.0f} "
        f"(total rows of the table: {report['persons_in_total_rows']:,.0f}); "
        f"cells with a number {report['cells_with_a_number']:,}, "
        f"published as zero {report['cells_published_as_zero']:,}, "
        f"not published and counted as zero {report['cells_not_published_counted_as_zero']:,}"
    )


def execute(context) -> pd.DataFrame:
    path = _resolve_path(context)
    df = _read_csv_from_zip(path).rename(columns={
        "1_variable_attribute_code": "commune_id",
        "2_variable_attribute_code": "altkl2",
        "3_variable_attribute_code": "gesch1",
        "4_variable_attribute_code": "hshgr2",
    })

    df, totals, report = _classified_cells(df, KNOWN_CODES, TABLE, path)
    # Written before the comparison with the totals, so that a refused table leaves its counts as well.
    with open(os.path.join(context.path(), REPORT_FILE_NAME), "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2)
    _require_cells_that_add_up_to_the_totals(df, totals, TABLE, path)

    # Map codes → human-readable values and explode age bounds to two cols.
    bounds = df["altkl2"].map(ALTKL2_AGE_BOUNDS)
    df["lower_age"] = bounds.map(lambda t: t[0]).astype(int)
    df["upper_age"] = bounds.map(lambda t: t[1]).astype(int)
    df["sex"] = df["gesch1"].map(GESCH1_SEX).astype("category")
    df["hh_size"] = df["hshgr2"].map(HSHGR2_SIZE).astype("category")

    out = (
        df[["commune_id", "sex", "lower_age", "upper_age", "hh_size", "weight"]]
        .reset_index(drop=True)
    )

    total_persons = float(out["weight"].sum())
    n_communes = out["commune_id"].nunique()
    print(
        "[braunschweig.data.census.households_size_age] "
        f"loaded {len(out):,} cells across {n_communes:,} communes, {_describe_counts(report)}"
    )

    if total_persons <= 0:
        raise RuntimeError(
            f"1000A-3082 returned zero persons — check {path}"
        )

    return out


def validate(context):
    path = _resolve_path(context)
    if not os.path.exists(path):
        raise RuntimeError(
            f"Missing Zensus 2022 1000A-3082 ZIP at {path}. "
            "Download table 1000A-3082 from https://ergebnisse.zensus2022.de."
        )
    return os.path.getsize(path)
