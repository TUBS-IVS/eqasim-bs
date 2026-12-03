"""Place types of workplaces and the pilot fit of the shift-place weights (issue #709, task 3b).

A worker at a *shift place* (production, logistics, care) is assumed to be more likely to have an
early, late or evening day than a worker at an ordinary place. SrV cannot observe the kind of
workplace, so the weight ``w`` ("a shift place counts ``w`` times as much as an ordinary place when
the people of a class are distributed over workplaces") is fitted across work-destination units of
the SrV destination table: for each class the share ``y`` of the class in a unit is regressed on the
unit's share ``x`` of the positive building work weight that lies in shift places,

    y = a + b x          (weighted with the Kish effective sample size of the unit).

``a`` is the rate at ordinary places, ``a + b`` the rate at shift places. Every resulting weight is
an ASSUMPTION informed by SrV, never an SrV estimate. The rule of :func:`fit_place_rates` is, in this
order: (1) fewer than three units or no variation in ``x``: not identified; (2) slope not clearly
positive: no evidence, no weight (a flat or falling line must never end at the largest weight);
(3) rate at shift places outside 0..1: not identified; (4) ``a > 0``: the weight is the ratio of the
point values, bounded to ``[1, max_weight]``; (5) ``a <= 0``: the line meets zero before the share of
shift places does, the data give no ratio, the weight is the bound (ASSUMPTION "practically no such
days at ordinary places", stated before these data were read).

Fallback transparency: units without respondents, buildings without a municipality and buildings
without positive work weight are counted and logged as rates; buildings without a municipality
raise above ``max_unmapped_rate``.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

PLACE_TYPES = ("production", "logistics", "care", "other")
SHIFT_PLACE_TYPES = ("production", "logistics", "care")
OK, BOUND, NO_EVIDENCE, NOT_IDENTIFIED = "ok", "ordinary_rate_not_positive", "no_evidence", "not_identified"

#: What the SrV sample cannot show about a work-destination unit. The ONE wording: the headers of the destination
#: table (scripts/extract_srv_work_time_classes.py) and of the shift-place weights
#: (scripts/estimate_shift_place_weight.py) are written from it, the data records point here.
SAMPLE_LIMITS = (
    "Sample limits: SrV surveys the residents of the seven surveyed districts only, so a destination unit in "
    "Wolfsburg holds in-commuters only (Wolfsburg residents are not surveyed), and commuters from outside the region "
    "are missing in every unit; a unit's shares describe the surveyed residents who work there, not all its workers")

#: classes fitted; evening copies the late weight (ASSUMPTION)
FIT_CLASSES = ("early", "late")
FIT_UNIT_KINDS = ("municipality", "district_rest")
DEFAULT_MAX_WEIGHT = 50.0
#: z value of the two-sided 95 % interval
Z95 = 1.96
#: share of the positive-weight buildings that may lie in no destination unit before the fit raises
#: (ASSUMPTION about what a clean ledger looks like; every building of the release has a ledger entry)
DEFAULT_MAX_UNMAPPED_RATE = 0.01
EVENING_SOURCE = "late weight (ASSUMPTION)"
#: reasons a unit is left out of the fit of a class (``fit_frame``)
REASON_NO_RESPONDENTS = "no respondents"
REASON_NO_BUILDING_WEIGHT = "no positive building work weight"
REASON_NO_CLASS_SHARE = "class share missing"
FIT_COLUMNS = ["shift_class", "status", "slope", "se_slope", "rate_ordinary", "se_ordinary", "rate_shift",
               "weight", "bound_in_force", "intercept_significantly_negative"]
LEAVE_ONE_OUT_COLUMNS = ["left_out_unit", "shift_class", "status", "slope", "se_slope", "rate_ordinary", "se_ordinary",
                         "rate_shift", "weight", "bound_in_force"]


# ---------------------------------------------------------------------------------------- readers
def read_place_types(path) -> pd.DataFrame:
    """Read the committed place-type table ``bosserhof_class, place_type`` (``#`` lines are comments).

    Raises
    ------
    ValueError
        On a missing column, a duplicate use class or a place type outside ``PLACE_TYPES``; the message
        names the use class.
    """
    table = pd.read_csv(path, comment="#", dtype=str, skipinitialspace=True)
    missing = {"bosserhof_class", "place_type"} - set(table.columns)
    if missing:
        raise ValueError("place type table %s lacks the columns %s" % (Path(path).name, sorted(missing)))
    table = table[["bosserhof_class", "place_type"]].apply(lambda column: column.str.strip())
    duplicated = table["bosserhof_class"][table["bosserhof_class"].duplicated()].tolist()
    if duplicated:
        raise ValueError("use class %s appears twice in the place type table" % duplicated)
    for use_class, place_type in zip(table["bosserhof_class"], table["place_type"]):
        if place_type not in PLACE_TYPES:
            raise ValueError("use class '%s' has the place type '%s'; the types are %s"
                             % (use_class, place_type, PLACE_TYPES))
    return table


def read_destination_table(path) -> pd.DataFrame:
    """Read the SrV destination table (``#`` header lines skipped; ``unit_id`` stays a string)."""
    return pd.read_csv(path, comment="#", dtype={"unit_kind": str, "unit_id": str})


def read_candidate_buildings(buildings_path, building_municipalities_path) -> pd.DataFrame:
    """Candidate buildings with use class, work weight and the municipality of the release ledger.

    The building file is read with the stage reader of the work potentials
    (``braunschweig.data.building_potentials.load_potentials``), so the use class is its cleaned
    ``bosserhof_class_clean`` and the work weight its ``potential_work`` (column ``assigned_Workers``).
    The building-to-municipality table of the release (columns ``building_id, ags``) names the
    municipality of every building by the source building id; a building that is not in it gets no
    municipality (counted by :func:`shift_weight_share_by_unit`).
    """
    from braunschweig.data.building_potentials import load_potentials

    gdf = load_potentials(str(buildings_path))
    ledger = pd.read_csv(building_municipalities_path, dtype=str, usecols=["building_id", "ags"])
    if not ledger["building_id"].is_unique:
        raise ValueError("%s names a building twice" % Path(building_municipalities_path).name)
    municipality = gdf["source_building_id"].map(dict(zip(ledger["building_id"], ledger["ags"])))
    return pd.DataFrame({"building_id": gdf["source_building_id"].to_numpy(),
                         "bosserhof_class": gdf["bosserhof_class_clean"].to_numpy(),
                         "municipality": municipality.to_numpy(),
                         "work_weight": gdf["potential_work"].to_numpy(dtype=float)})


# ---------------------------------------------------------------------------------- weight share
def _unit_of(municipality: pd.Series, units: pd.DataFrame) -> pd.Series:
    """Unit id of each building: its own municipality row, else the rest row of its district, else NaN."""
    municipal_units = set(units.loc[units["unit_kind"] == "municipality", "unit_id"])
    rest_units = set(units.loc[units["unit_kind"] == "district_rest", "unit_id"])
    municipality = municipality.astype(object)
    district_rest = municipality.map(lambda ags: ags[:5] + "_rest" if isinstance(ags, str) else None)
    own = municipality.where(municipality.isin(municipal_units))
    rest = district_rest.where(district_rest.isin(rest_units))
    return own.where(own.notna(), rest)


def shift_weight_share_by_unit(buildings: pd.DataFrame, place_types: pd.DataFrame, units: pd.DataFrame,
                               *, max_unmapped_rate: float = DEFAULT_MAX_UNMAPPED_RATE) -> pd.DataFrame:
    """Share of the POSITIVE building work weight that lies in shift places, per destination unit.

    Parameters
    ----------
    buildings : pandas.DataFrame
        ``bosserhof_class`` (cleaned use class), ``municipality`` (8-digit AGS of the release ledger,
        NaN when the ledger has none) and ``work_weight``.
    place_types : pandas.DataFrame
        ``bosserhof_class, place_type``; must cover every use class of ``buildings``.
    units : pandas.DataFrame
        The destination table (``unit_kind, unit_id``); only the municipality and district-rest rows are
        used. A building belongs to its own municipality row if there is one, else to the district-rest
        row ``<district>_rest`` of its district (the first five digits of the AGS), which is by
        construction all municipalities of the district without an own row.
    max_unmapped_rate : float
        Largest share (count) of the positive-weight buildings that may lie in no unit.

    Returns
    -------
    pandas.DataFrame
        ``unit_kind, unit_id, n_buildings, positive_weight, shift_weight, shift_weight_share``
        (NaN share where a unit holds no positive weight); counts in ``.attrs``.

    Raises
    ------
    ValueError
        A use class missing from ``place_types`` (named), a NaN work weight, or more than
        ``max_unmapped_rate`` of the positive-weight buildings without a unit.
    """
    unknown = sorted(set(buildings["bosserhof_class"]) - set(place_types["bosserhof_class"]))
    if unknown:
        raise ValueError("use class(es) %s missing from the place type table; add them before fitting" % unknown)
    if buildings["work_weight"].isna().any():
        raise ValueError("%d buildings have a NaN work weight" % int(buildings["work_weight"].isna().sum()))
    types = buildings["bosserhof_class"].map(dict(zip(place_types["bosserhof_class"], place_types["place_type"])))
    positive = buildings["work_weight"] > 0
    n_nonpositive = int((~positive).sum())
    logger.info("[shift place fit] %d of %d buildings have no positive work weight (%.1f%%) and are left out",
                n_nonpositive, len(buildings), 100.0 * n_nonpositive / max(len(buildings), 1))

    frame = pd.DataFrame({"unit_id": _unit_of(buildings["municipality"], units),
                          "weight": buildings["work_weight"],
                          "is_shift": types.isin(SHIFT_PLACE_TYPES)})[positive.to_numpy()]
    n_positive = len(frame)
    n_unmapped = int(frame["unit_id"].isna().sum())
    unmapped_weight = float(frame.loc[frame["unit_id"].isna(), "weight"].sum())
    rate = n_unmapped / n_positive if n_positive else 0.0
    logger.info("[shift place fit] units found for %d of %d positive-weight buildings (%.2f%%); %d without a "
                "municipality or district unit (%.2f%% of the buildings, %.2f%% of the weight)",
                n_positive - n_unmapped, n_positive, 100.0 * (1 - rate), n_unmapped, 100.0 * rate,
                100.0 * unmapped_weight / max(float(frame["weight"].sum()), 1e-12))
    if rate > max_unmapped_rate:
        raise ValueError("%d of %d positive-weight buildings (%.2f%%) are without a municipality or district unit; "
                         "the limit is %.2f%%" % (n_unmapped, n_positive, 100.0 * rate, 100.0 * max_unmapped_rate))
    mapped = frame.dropna(subset=["unit_id"])
    grouped = pd.DataFrame({"n_buildings": mapped.groupby("unit_id").size(),
                            "positive_weight": mapped.groupby("unit_id")["weight"].sum(),
                            "shift_weight": mapped[mapped["is_shift"]].groupby("unit_id")["weight"].sum()})
    wanted = units[units["unit_kind"].isin(FIT_UNIT_KINDS)][["unit_kind", "unit_id"]].reset_index(drop=True)
    out = wanted.merge(grouped, left_on="unit_id", right_index=True, how="left")
    out[["n_buildings", "positive_weight", "shift_weight"]] = out[["n_buildings", "positive_weight",
                                                                     "shift_weight"]].fillna(0.0)
    out["n_buildings"] = out["n_buildings"].astype(int)
    with np.errstate(invalid="ignore", divide="ignore"):
        out["shift_weight_share"] = np.where(out["positive_weight"] > 0,
                                             out["shift_weight"] / out["positive_weight"], np.nan)
    out.attrs.update(n_buildings=len(buildings), n_positive=n_positive, n_nonpositive=n_nonpositive,
                     n_unmapped=n_unmapped, unmapped_rate=rate, unmapped_weight=unmapped_weight)
    return out


# ------------------------------------------------------------------------------------- fit frame
def fit_frame(destination: pd.DataFrame, shares: pd.DataFrame, *, classes=FIT_CLASSES,
              exclude_units=()) -> pd.DataFrame:
    """Long table ``unit, shift_class, n_effective, share, shift_weight_share`` for the fit.

    Only municipality and district-rest rows enter (they do not overlap; the group rows would count
    workers twice). A unit is left out of the fit of a class for one of three reasons, logged as a
    WARNING and recorded per class in ``.attrs["left_out"]`` (a list of ``{"unit", "shift_class",
    "reason"}``): :data:`REASON_NO_RESPONDENTS` (``n_effective`` 0), :data:`REASON_NO_BUILDING_WEIGHT`
    (no shift weight share) or :data:`REASON_NO_CLASS_SHARE` (the class share is missing). A unit
    left out for one class only is still in the fit of the others. Units in ``exclude_units`` are
    dropped on purpose (``.attrs["excluded"]``).
    """
    parts = destination[destination["unit_kind"].isin(FIT_UNIT_KINDS)]
    merged = parts.merge(shares[["unit_kind", "unit_id", "shift_weight_share"]], on=["unit_kind", "unit_id"], how="left")
    excluded = [u for u in merged["unit_id"] if u in set(exclude_units)]
    merged = merged[~merged["unit_id"].isin(set(exclude_units))]
    left_out, rows = [], []
    for _, unit in merged.iterrows():
        unit_reason = None
        if not unit["n_effective"] > 0:
            unit_reason = REASON_NO_RESPONDENTS
        elif pd.isna(unit["shift_weight_share"]):
            unit_reason = REASON_NO_BUILDING_WEIGHT
        for shift_class in classes:
            reason = unit_reason or (REASON_NO_CLASS_SHARE if pd.isna(unit["share_" + shift_class]) else None)
            if reason:
                left_out.append({"unit": unit["unit_id"], "shift_class": shift_class, "reason": reason})
                logger.warning("[shift place fit] unit %s left out of the fit for class %s: %s",
                               unit["unit_id"], shift_class, reason)
                continue
            rows.append({"unit": unit["unit_id"], "shift_class": shift_class,
                         "n_effective": float(unit["n_effective"]), "share": float(unit["share_" + shift_class]),
                         "shift_weight_share": float(unit["shift_weight_share"])})
    out = pd.DataFrame(rows, columns=["unit", "shift_class", "n_effective", "share", "shift_weight_share"])
    out.attrs["left_out"] = left_out
    out.attrs["excluded"] = excluded
    logger.info("[shift place fit] %d units in the fit, %d unit x class pairs left out (%s), %d excluded on purpose "
                "(%s)", out["unit"].nunique(), len(left_out), describe_left_out(left_out), len(excluded),
                ", ".join(excluded) or "none")
    return out


def describe_left_out(left_out) -> str:
    """``"<unit>: <reason>"`` (or ``"<unit>: <class> <reason>, ..."``) per left-out unit, units separated by ``"; "``, for logs and headers.

    The classes are named only when the unit is left out of some classes, not of all of the ones
    it was checked for (a unit in the fit of another class is never called left out as a whole).
    """
    if not left_out:
        return "none"
    by_unit = {}
    for record in left_out:
        by_unit.setdefault(record["unit"], []).append(record)
    parts = []
    for unit, records in by_unit.items():
        reasons = sorted({r["reason"] for r in records})
        if len(reasons) == 1 and records[0]["reason"] != REASON_NO_CLASS_SHARE:
            parts.append("%s: %s" % (unit, reasons[0]))
        else:
            parts.append("%s: %s" % (unit, ", ".join("%s %s" % (r["shift_class"], r["reason"]) for r in records)))
    return "; ".join(parts)


# -------------------------------------------------------------------------------------------- fit
def _wls(x: np.ndarray, y: np.ndarray, w: np.ndarray):
    """Weighted straight line with classical standard errors; returns ``a, b, se_a, se_b``."""
    design = np.column_stack([np.ones_like(x), x])
    inverse = np.linalg.inv(design.T @ (design * w[:, None]))
    beta = inverse @ (design.T @ (w * y))
    residual = y - design @ beta
    sigma2 = max(float(np.sum(w * residual ** 2)) / (len(x) - 2), 0.0)
    errors = np.sqrt(np.diag(sigma2 * inverse))
    return float(beta[0]), float(beta[1]), float(errors[0]), float(errors[1])


def _fit_one(unit_rows: pd.DataFrame, shift_class: str, max_weight: float) -> dict:
    row = {"shift_class": shift_class, "status": NOT_IDENTIFIED, "slope": np.nan, "se_slope": np.nan,
           "rate_ordinary": np.nan, "se_ordinary": np.nan, "rate_shift": np.nan, "weight": np.nan,
           "bound_in_force": False, "intercept_significantly_negative": False}
    if unit_rows[["share", "shift_weight_share", "n_effective"]].isna().any().any():
        raise ValueError("class %s: the fit table holds missing values" % shift_class)
    if (unit_rows["n_effective"] <= 0).any():
        raise ValueError("class %s: a unit with n_effective <= 0 must be left out before the fit" % shift_class)
    x = unit_rows["shift_weight_share"].to_numpy(float)
    if len(x) < 3 or np.ptp(x) < 1e-9:
        return row  # rule 1
    a, b, se_a, se_b = _wls(x, unit_rows["share"].to_numpy(float), unit_rows["n_effective"].to_numpy(float))
    row.update(slope=b, se_slope=se_b, rate_ordinary=a, se_ordinary=se_a, rate_shift=a + b,
               intercept_significantly_negative=bool(a + Z95 * se_a < 0))
    if b - Z95 * se_b <= 0:
        row["status"] = NO_EVIDENCE  # rule 2
        return row
    if not 0.0 <= a + b <= 1.0:
        return row  # rule 3, the status stays not identified
    if a > 0:  # rule 4: the ratio of the POINT values; the uncertainty of a does not move it to the bound
        row.update(status=OK, weight=float(min(max((a + b) / a, 1.0), max_weight)))
    else:  # rule 5
        row.update(status=BOUND, weight=float(max_weight), bound_in_force=True)
    return row


def fit_place_rates(units: pd.DataFrame, *, max_weight: float = DEFAULT_MAX_WEIGHT) -> pd.DataFrame:
    """Per class a weighted straight-line fit of the class share on the shift weight share.

    Parameters
    ----------
    units : pandas.DataFrame
        ``unit, shift_class, n_effective, share, shift_weight_share``: ONLY municipality and
        district-rest rows, see :func:`fit_frame`.
    max_weight : float
        The bound of the weight (ASSUMPTION, fixed before the data were read).

    Returns
    -------
    pandas.DataFrame
        One row per class of ``FIT_CLASSES`` (and any other class present) with the columns
        ``FIT_COLUMNS``; the rule is in the module docstring. A class with no unit at all (every
        class share missing) is a row with the status ``not_identified``, so the other classes'
        results survive. ``weight`` is NaN unless the status is ``ok`` or
        ``ordinary_rate_not_positive``.
    """
    present = set(units["shift_class"].unique())
    names = list(FIT_CLASSES) + sorted(present - set(FIT_CLASSES))
    rows = [_fit_one(units[units["shift_class"] == name], name, max_weight) for name in names]
    empty = [name for name in names if name not in present]
    if empty:
        logger.warning("[shift place fit] class(es) %s have no usable unit: status %s, no weight",
                       empty, NOT_IDENTIFIED)
    return pd.DataFrame(rows, columns=FIT_COLUMNS)


def leave_one_out(units: pd.DataFrame, *, max_weight: float = DEFAULT_MAX_WEIGHT) -> pd.DataFrame:
    """Refit each class once without each of its units: which units carry the fit.

    Parameters
    ----------
    units : pandas.DataFrame
        The fit table of :func:`fit_frame` (``unit, shift_class, n_effective, share,
        shift_weight_share``).
    max_weight : float
        The bound of the weight, as in :func:`fit_place_rates`.

    Returns
    -------
    pandas.DataFrame
        One row per (left-out unit, class) for every unit in that class's fit, columns
        :data:`LEAVE_ONE_OUT_COLUMNS`; the rule of every row is the one of :func:`fit_place_rates`.
    """
    rows = []
    for shift_class, group in units.groupby("shift_class", sort=True):
        for unit in sorted(group["unit"].unique()):
            fit = _fit_one(group[group["unit"] != unit], shift_class, max_weight)
            rows.append({"left_out_unit": unit, **fit})
    return pd.DataFrame(rows, columns=LEAVE_ONE_OUT_COLUMNS)


def weights_table(fit: pd.DataFrame) -> pd.DataFrame:
    """The table the owner confirms: early, late and evening with weight and source.

    ``source`` is ``fit`` (status ok), ``assumption_at_cap`` (status bound), ``none (<status>)`` (no
    weight). Evening copies the late row with the source ``late weight (ASSUMPTION)``; it has no weight
    when late has none.
    """
    by_class = fit.set_index("shift_class")
    missing = [c for c in FIT_CLASSES if c not in by_class.index]
    if missing:
        raise ValueError("the fit has no row for class %s" % missing)

    def source(row) -> str:
        return {OK: "fit", BOUND: "assumption_at_cap"}.get(row["status"], "none (%s)" % row["status"])

    rows = []
    for shift_class in FIT_CLASSES:
        row = by_class.loc[shift_class].to_dict()
        rows.append({**row, "shift_class": shift_class, "source": source(row)})
    evening = dict(rows[-1])
    evening.update(shift_class="evening", source=EVENING_SOURCE)
    rows.append(evening)
    columns = ["shift_class", "status", "weight", "source"] + [c for c in FIT_COLUMNS[2:] if c != "weight"]
    return pd.DataFrame(rows)[columns].reset_index(drop=True)
