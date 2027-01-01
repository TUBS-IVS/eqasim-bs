"""Prepare the optional private-household inputs for a Braunschweig MiD run."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
from pathlib import Path
import tempfile

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import yaml

from braunschweig import config_compose
from braunschweig.data.census import employment_change as change
from braunschweig.population.config import KEY_CELLS_100M, KEY_CELLS_1KM, KEY_METHOD
from braunschweig.popsim import cells as grid_cells, control_spec, mid
from braunschweig.popsim import employment_grid, minor_child_targets as children, school_age, student_level
from braunschweig.popsim import zensus_employment_age as employment
from braunschweig.popsim.prepared_cells import clean_col_name, read_columns_by_clean_name
from braunschweig.popsim.ownership_grid import RS7_CLASSES
from braunschweig.popsim.stage.config_keys import (
    KEY_FAMILY_CONTROLS, KEY_INCOME_BALANCE, KEY_KREISE, KEY_OWNERSHIP_GRID, KEY_WORK_DIR,
    KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS, KEY_PRIVATE_HOUSEHOLDS_ONLY,
    KEY_BUILDING_TYPE_CONTROL, KEY_SEED_RESOLVE_VOCATIONAL_DEGREE, KEY_LONE_PARENT_FURTHER_ADULT_SHARE,
    EMPLOYMENT_GRID_AGE_SHAPE_KREIS_BY_SEX, KEY_EMPLOYMENT_GRID, KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE,
    KEY_KREIS_CONTROLS, KEY_STUDENT_EMPLOYMENT_CONCEPT,
)
from braunschweig.popsim.stage.tilt_columns import tilt_extra_load_columns
from braunschweig.synthesis.locations.cell_building_signals import HOME_READ_COLUMNS, HOME_SIGNAL_COLUMNS

CELL = "GITTER_ID_100m"
PARENT = "GITTER_ID_1km"
ARS = "RegionalSchlüssel_ARS"
RAW_DWELLINGS = "Insgesamt_Wohnungen_Wohnungen_nach_Zahl_der_Raeume_100m-Gitter"
BY_TYPE = "Insgesamt_Wohnungen_Wohnung_Gebaeudetyp_Groesse_100m-Gitter_adj"
TWO_PERSON = "2_Personen_Groesse_des_privaten_Haushalts_100m-Gitter"
HOUSEHOLDS = "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter_adj"
SIZES = ["1_Person_Groesse_des_privaten_Haushalts_100m-Gitter", TWO_PERSON,
         *(f"{n}_Personen_Groesse_des_privaten_Haushalts_100m-Gitter" for n in (3, 4, 5)),
         "6_Personen_und_mehr_Groesse_des_privaten_Haushalts_100m-Gitter"]
#: Persons or households by which a fractional cell may miss a rule before the import stops.
CELL_TOLERANCE = 0.5
#: Largest change of the share of lone parents among families with minors since the census. The
#: official share moves by less than half a point in three years, a larger change is a defect.
LONE_PARENT_SHIFT = 0.01
FILES = ("cells_100m", "cells_1km", "control_keys", "household_controls", "with_minors_soft")
RELEASE = "braunschweig.population.popsim.regional_release"
# Canonical JSON digest of the independently issued CleanCensus receipt.
BS2025_RECEIPT = "51d0c0e3081e8cf502c12790f090799a68076b514f55296a0ebfcd332f3c5ded"
# The rate evidence and the prepared table are an eqasim input pair, separate
# from the CleanCensus receipt. Renaming a package cannot approve another pair.
EMPLOYMENT_CHANGE = "f84e739d07be58256f86aa5e114898de1f73fe90c8d3c28e9b91b84fc573c261"
EMPLOYMENT_TABLE = "fc0862573f2d8a893381a2953a61f06b6ffa5b38114424c543c4ceaaf82fde36"
#: Census-date residents outside private households per cell, after ``clean_col_name``.
OUTSIDE = "Pers_ausserhalb_HH_100m_Gitter"
#: Largest rounding difference in persons between a cell's private and all residents.
PERSONS_TOLERANCE = 1e-6
#: Last single age of the grids. It also holds everybody older.
LAST_AGE = 100

logger = logging.getLogger(__name__)


def read_release():
    path = Path(__file__).resolve().parents[3] / "configs/releases/bs-2025.json"
    return json.loads(path.read_bytes())


def bundle_id(release):
    """Bind the stage paths and batch work directory to all input digests."""
    encoded = json.dumps(release, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()[:12]


def check_production(options, release):
    """Verify the reviewed private grid, families and county controls before cache reuse."""
    if (release.get("employment_change_sha256") != EMPLOYMENT_CHANGE
            or release.get("prepared_sha256", {}).get("kreis_controls/kreis_erwerbsstatus.parquet") != EMPLOYMENT_TABLE):
        raise ValueError("Unexpected employment change evidence or county table")
    receipt = {k: v for k, v in release.items()
               if k not in ("prepared_sha256", "student_table_sha256", "employment_change_sha256")}
    encoded = json.dumps(receipt, sort_keys=True, separators=(",", ":")).encode()
    if hashlib.sha256(encoded).hexdigest() != BS2025_RECEIPT:
        raise ValueError("Unexpected CleanCensus regional receipt")
    tag = bundle_id(release)
    name = "bs-2025-" + tag
    required = {
        RELEASE: name, KEY_METHOD: "popsim_mid", KEY_FAMILY_CONTROLS: "minor_child_1km",
        KEY_EMPLOYMENT_GRID: "on", KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE: EMPLOYMENT_GRID_AGE_SHAPE_KREIS_BY_SEX,
        KEY_STUDENT_EMPLOYMENT_CONCEPT: True, KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS: False,
        KEY_PRIVATE_HOUSEHOLDS_ONLY: False,  # the grid holds private residents only (ADR-0312)
        KEY_BUILDING_TYPE_CONTROL: "surroundings", KEY_SEED_RESOLVE_VOCATIONAL_DEGREE: True,
        KEY_LONE_PARENT_FURTHER_ADULT_SHARE: 0.27,
        "cache_share_enabled": False, "cache_share_export": False,
    }
    for key, expected in required.items():
        value = options.get(key)
        if type(value) is not type(expected) or value != expected:
            raise ValueError(f"{key} must be {expected!r}, got {value!r}")
    counties = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]
    if sorted(options.get(KEY_KREISE, [])) != counties:
        raise ValueError(f"{KEY_KREISE} must include exactly {counties}")
    # Both the synthesis and home placement stages declare the grid path. A changed
    # input therefore invalidates their stage hashes even in a reused run cache.
    home = Path(options[KEY_CELLS_100M]).parent
    if home.name != name:
        raise ValueError(f"{KEY_CELLS_100M} must be inside {name}")
    if not Path(options[KEY_WORK_DIR]).name.endswith("_" + tag):
        raise ValueError(f"{KEY_WORK_DIR} must end in _{tag}")
    for key, filename in ((KEY_CELLS_100M, "private_100m.parquet"), (KEY_CELLS_1KM, "families_1km.parquet"),
                          (KEY_KREIS_CONTROLS, "kreis_controls")):
        if Path(options[key]) != home / filename:
            raise ValueError(f"{key} must point to {home / filename}")
    tables = {"private_100m.parquet", "families_1km.parquet", "kreis_controls/kreis_erwerbsstatus.parquet",
              "kreis_controls/kreis_schulabschluss.parquet", "kreis_controls/kreis_berufl_abschluss.parquet"}
    if set(release["prepared_sha256"]) != tables:
        raise ValueError("Expected both grids and exactly three county tables")
    students = Path(options["data_path"]) / student_level.STUDENT_LEVEL_TABLE_RELPATH
    # Git checks the same tracked CSV out as CRLF on Windows and LF on Linux.
    if hashlib.sha256(students.read_bytes().replace(b"\r\n", b"\n")).hexdigest() != release["student_table_sha256"]:
        raise ValueError("Student employment correction checksum mismatch")
    for filename in sorted(tables):
        path = home / filename
        if not path.is_file():
            raise FileNotFoundError(f"Missing {path}. See docs/population/DATA_LAYOUT.md#optional-annual-estimates")
        if digest(path) != release["prepared_sha256"][filename]:
            raise ValueError(f"Annual input checksum mismatch for {filename}")


def digest(path: Path) -> str:
    result = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            result.update(chunk)
    return result.hexdigest()


def verify(source: Path, year: int) -> dict:
    manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
    if (manifest["method"] != "district_calibration" or manifest["year"] != year
            or manifest["reference_date"] != f"{year}-12-31"
            or manifest["conflicts"]["unresolved_cells"] or manifest["conflicts"]["unassigned_ars"]):
        raise ValueError(f"Expected a complete regional CleanCensus export for December {year}")
    for key in FILES:
        name = f"{key}.parquet"
        if digest(source / name) != manifest["outputs_sha256"][name]:
            raise ValueError(f"CleanCensus checksum mismatch for {name}")
    return manifest


def private_grid(frame: pd.DataFrame) -> pd.DataFrame:
    """Derive every age field used by the MiD catalogue from private residents."""
    if frame.columns[0] != CELL or not frame[CELL].is_unique or frame[CELL].isna().any():
        raise ValueError("Expected distinct 100 m cell identifiers in the first column")
    singles = [f"{sex}_AGE_{age}" for sex in ("M", "F") for age in range(101)]
    ages = frame[["private_" + name for name in singles]].to_numpy().reshape(len(frame), 2, 101)
    if (not np.isfinite(ages).all() or ages.min() < -1e-8
            or not np.allclose(ages.sum((1, 2)), frame.private_estimate, atol=1e-6, rtol=0)
            or not np.allclose(frame.private_estimate + frame.outside_estimate,
                               frame.POP_TOTAL_100m_adj, atol=1e-6, rtol=0)):
        raise ValueError("Inconsistent private and non-private populations")
    # Keep identifiers, categories and housing features. Drop census-date and all-resident views.
    features = [c for c in frame if not c.startswith(("reference_2022_", "private_", "M_AGE_",
                "F_AGE_", "AGE_", "M_TOTAL", "F_TOTAL", "POP_TOTAL_", "outside_estimate",
                "Pers_ausserhalb_HH_")) and "_Alter_in_" not in c]
    result = frame[features].copy()
    values = {"POP_TOTAL_100m_adj": frame.private_estimate.to_numpy()}
    for prefix, counts in (("M_", ages[:, 0]), ("F_", ages[:, 1]), ("", ages.sum(1))):
        if prefix:
            values[prefix + "TOTAL"] = counts.sum(1)
        for age in range(101):
            values[f"{prefix}AGE_{age}"] = counts[:, age]
        for lo, hi in ([(i, i + 10) for i in range(0, 80, 10)]
                       + [(80, 101), (10, 15), (15, 18), (18, 20)]):
            label = str(hi - 1) if hi < 101 else "plus"
            values[f"{prefix}AGE_{lo}_{label}_agg"] = counts[:, lo:hi].sum(1)
    return pd.concat([result, pd.DataFrame(values, index=frame.index)], axis=1)


def add_reference(grid, cells, reference):
    """Keep annual columns and restore only missing census-date building and rent signals."""
    wanted = set(HOME_READ_COLUMNS).union(tilt_extra_load_columns(True, []))
    missing = wanted.difference(grid.columns.map(clean_col_name))
    raw = {clean_col_name(c): c for c in pq.ParquetFile(reference).schema.names}
    required = missing.intersection(HOME_SIGNAL_COLUMNS).difference(raw)
    if RAW_DWELLINGS not in raw.values():
        required.add(RAW_DWELLINGS)
    if required:
        raise ValueError(f"Incomplete 100 m reference, missing {sorted(required)}")
    columns = [raw[name] for name in sorted(missing.intersection(raw))] + [RAW_DWELLINGS]
    source = pd.read_parquet(reference, columns=[CELL, *columns], filters=[(CELL, "in", cells[CELL].tolist())])
    index = source.set_index(CELL, verify_integrity=True)
    observed = cells.has_reference_2022
    if not cells[CELL].isin(index.index).equals(observed):
        raise ValueError("Reference coverage differs from the annual 100 m grid")
    restored = index.reindex(cells[CELL]).set_axis(grid.index)
    # Cells added after the census keep unknown historical signals. No neighbour imputation.
    return pd.concat([grid.drop(columns=[RAW_DWELLINGS], errors="ignore"), restored], axis=1)


def multi_bounds(controls, target):
    """Feasible two-or-more-adult counts given sizes, minors and households with minors."""
    sizes = controls[["hh_2", "hh_3", "hh_4", "hh_5", "hh_6plus"]].to_numpy()
    members = controls.size_6plus_members.to_numpy()
    young = (controls.private_estimate - controls.adults).to_numpy()
    k = target.to_numpy()
    extra = np.broadcast_to(np.arange(5, dtype=float), sizes.shape).copy()
    extra[:, -1] = np.maximum(4., np.divide(members, sizes[:, -1],
                                           out=np.zeros(len(k)), where=sizes[:, -1] > 0) - 2)
    # One-adult households consume n - 2 additional minors, smallest sizes first.
    cost = sizes * extra
    spare = (young - k)[:, None] - (cost.cumsum(1) - cost)
    single = np.minimum(sizes, np.divide(spare.clip(min=0), extra,
                                         out=sizes.copy(), where=extra > 0)).sum(1)
    # The largest k households can accommodate the most minors. A second adult costs one place.
    larger = sizes[:, ::-1].cumsum(1)[:, ::-1] - sizes
    capacity = (np.minimum(sizes, (k[:, None] - larger).clip(min=0)) * (extra + 1)).sum(1)
    lower = np.maximum(k - single, 0)
    upper = np.minimum.reduce([k, sizes[:, 1:].sum(1), capacity - young])
    if (not np.isfinite(upper).all() or (lower > upper + 1e-6).any() or (young + 1e-6 < k).any()):
        raise ValueError("No compatible household split for private minors")
    return lower, np.maximum(lower, upper)


def family_grid(squares, controls, minors):
    """Keep annual child-household totals, with the original split as a soft prior.

    The split is bounded by the households of the whole square, because PopulationSim receives the
    family targets per square. Bounds per cell would turn couples into lone parents wherever the
    fractional estimates place a family and the larger households of its square in different cells.
    """
    if not controls.index.is_unique or not minors.index.equals(controls.index):
        raise ValueError("Misaligned child-household controls")
    table = squares.rename(columns=clean_col_name).set_index(PARENT, verify_integrity=True)
    summed = ["households", "hh_2", "hh_3", "hh_4", "hh_5", "hh_6plus", "size_6plus_members",
              "private_estimate", "adults"]
    total = controls.assign(target=minors.with_minors_by_size).groupby("parent")[[*summed, "target"]].sum()
    total["lower"], total["upper"] = multi_bounds(total, total.target)
    if (not np.isfinite(minors.with_minors_by_size).all()
            or (minors.with_minors_by_size < -1e-7).any()
            or (minors.with_minors_by_size > controls.households + 1e-7).any()):
        raise ValueError("Invalid annual child-household totals")
    columns = list(children.LONE_PARENT_SOURCES + children.COUPLE_SOURCES)
    counts = table[columns].reindex(total.index, fill_value=0.)
    if not np.isfinite(counts).all().all() or counts.min().min() < -1e-7:
        raise ValueError("Invalid family counts")
    available = counts.sum(axis=1)
    missing = (available <= 0) & (total.target > 1e-7)
    if missing.any() and available.sum() <= 0:
        raise ValueError("No reference for the family split")
    shares = counts.div(available.where(available > 0), axis=0)
    # When a square has no family reference, use the regional composition explicitly.
    shares = shares.fillna(counts.sum() / max(available.sum(), 1e-12))
    multi = shares[list(children.COUPLE_SOURCES)].sum(axis=1) * total.target
    feasible = multi.clip(lower=total.lower, upper=total.upper)
    result = counts.copy()
    partial = {}
    for label, fields, target in [("one_adult", children.LONE_PARENT_SOURCES, total.target - feasible),
                                  ("multi_adult", children.COUPLE_SOURCES, feasible)]:
        part = counts[list(fields)]
        # Report missing subcategories separately from completely empty family tables.
        use_region = ~missing & part.sum(axis=1).eq(0) & target.gt(1e-7)
        partial[label] = {"squares": int(use_region.sum()),
                          "households": float(target[use_region].sum())}
        if part.sum().sum() <= 0 and target.max() > 1e-7:
            raise ValueError("No regional reference for a required family type")
        within = part.div(part.sum(axis=1).replace(0, np.nan), axis=0)
        ratio = within.fillna(part.sum() / max(part.sum().sum(), 1e-12))
        result[list(fields)] = ratio.mul(target.clip(lower=0.), axis=0)
    result[children.FAMILY_TABLE_HOUSEHOLDS] = total.households
    regional_rate = float(total.target[missing].sum() / max(total.target.sum(), 1e-12))
    report = {"reference_families_with_minors": float(available.sum()), "squares": len(total),
              "regional_split_rate": regional_rate,
              "regional_split_warning": regional_rate > children.DEFAULT_FALLBACK_WARN_HOUSEHOLD_RATE,
              "missing_reference_squares": int((~total.index.isin(table.index)).sum()),
              "regional_split_squares": int(missing.sum()),
              "regional_within_type": partial,
              "regional_split_households": float(total.target[missing].sum()),
              "bounded_squares": int(((feasible - multi).abs() > 1e-7).sum()),
              "with_minors": float(total.target.sum())}
    return result.rename_axis(PARENT).reset_index(), report


def check_consistency(grid, families, reference):
    """Stop if the targets of one cell or square cannot all be true. Returns the largest gaps.

    PopulationSim fits contradicting targets as well as it can and reports no error, so the annual
    estimate is checked before the run. ``families`` holds the squares of this year, ``reference``
    those of the census, of which only the same squares count.
    """
    reference = reference.rename(columns=clean_col_name)
    reference = reference[reference[PARENT].isin(families[PARENT])]
    persons, households = grid["POP_TOTAL_100m_adj"], grid[HOUSEHOLDS]
    sizes = grid[SIZES]
    ages = {low: grid[[f"{s}_AGE_{a}" for s in "MF" for a in range(low, LAST_AGE + 1)]].sum(axis=1) for low in (0, 18)}
    square = families.set_index(PARENT)[list(children.LONE_PARENT_SOURCES + children.COUPLE_SOURCES)].sum(axis=1)
    minors = (ages[0] - ages[18]).groupby(grid[PARENT]).sum().reindex(square.index, fill_value=0.)
    gaps = {
        "household sizes do not add up to the households": ((sizes.sum(axis=1) - households).abs(), 1e-6),
        "ages do not add up to the residents": ((ages[0] - persons).abs(), 1e-6),
        "the household sizes need more residents than live there": (sizes.mul(range(1, 7)).sum(axis=1) - persons, CELL_TOLERANCE),
        "there are more households than adults": (households - ages[18], CELL_TOLERANCE),
        "there are more families than minors": (square - minors, CELL_TOLERANCE),
    }
    for text, (gap, limit) in gaps.items():
        bad = ~(gap <= limit)
        if bad.any():
            where = (grid[CELL] if gap.index.equals(grid.index) else gap.index.to_series())[bad]
            raise ValueError(f"Contradicting targets in {int(bad.sum())} cells or squares, {text}: {where.head(3).tolist()}")
    lone = {}
    for name, table in (("lone_parent_share", families), ("lone_parent_share_2022", reference)):
        counts = table[list(children.LONE_PARENT_SOURCES)].sum().sum(), table[list(children.COUPLE_SOURCES)].sum().sum()
        lone[name] = float(counts[0] / max(sum(counts), 1e-12))
    if not abs(lone["lone_parent_share"] - lone["lone_parent_share_2022"]) <= LONE_PARENT_SHIFT:
        raise ValueError(f"The share of lone parents among families with minors moved from {lone['lone_parent_share_2022']:.3f} "
                         f"in 2022 to {lone['lone_parent_share']:.3f}")
    largest = [float(gap.clip(lower=0).max()) for gap, _ in gaps.values()]
    return dict(cells=len(grid), size_gap=largest[0], persons_short=largest[2], households_without_adult=largest[3],
                families_above_minors=largest[4], **lone)


def county_populations(grid, codes, age_cols):
    """Use cell ARS for the employment grid, dominant square county for education."""
    counties = grid[ARS].str[:5]
    ages = grid[age_cols]
    invalid = (~np.isfinite(ages) | (ages < -1e-8)).any(axis=1)
    if invalid.any() or not grid[CELL].is_unique or set(counties) != set(codes):
        raise ValueError(f"Invalid population by sex and age for {codes}: {counties[invalid].unique()}")
    geo = grid[[CELL, ARS, "POP_TOTAL_100m_adj"]].rename(columns={CELL: "ZENSUS100m"})
    geo["ZENSUS1km"] = geo.ZENSUS100m.map(grid_cells.derive_1km_parent_id)
    resolved = mid.resolved_kreis_per_cell(geo, ars_col=ARS)
    if set(resolved) != set(codes):
        raise ValueError(f"Missing dominant county for education in {codes}")
    moved = resolved.ne(counties)
    changes = dict(cells=int(moved.sum()), persons=float(geo.loc[moved, "POP_TOTAL_100m_adj"].sum()))
    return ages.groupby(counties).sum().loc[codes], ages.groupby(resolved).sum().loc[codes], changes


def read_census(path, codes, age_cols):
    """Census-date residents of the configured grid, with those outside private households as OUTSIDE."""
    found = [name for name in pq.ParquetFile(path).schema.names if clean_col_name(name) == OUTSIDE]
    if len(found) != 1:
        raise ValueError(f"{path}: the census rates need one column {OUTSIDE} (after clean_col_name) with the "
                         f"residents outside private households, found {found}")
    # Read the complete configured population, including cells absent in the annual extract.
    census = pd.read_parquet(path, columns=[CELL, ARS, TWO_PERSON, "POP_TOTAL_100m_adj", *found, *age_cols],
                             filters=[[(ARS, ">=", k), (ARS, "<=", k + "9999999")] for k in codes])
    return census.rename(columns={found[0]: OUTSIDE})


def annual_outside(households, cells, age_cols):
    """Annual residents outside private households by cell, sex and age: all minus private residents.

    ``households`` is the private grid of the raw annual frame ``cells`` (:func:`private_grid`). The
    result keeps its private population, so both are assigned to the same dominant counties.
    """
    absent = [name for name in age_cols if name not in cells]
    if absent:
        raise ValueError(f"The annual grid lacks {len(absent)} age columns of all residents: {absent[:5]}")
    if not np.array_equal(households[CELL], cells[CELL]):
        raise ValueError("The private and the raw annual grid must hold the same cells in the same order")
    outside = cells[age_cols].to_numpy() - households[age_cols].to_numpy()
    if not np.isfinite(outside).all() or outside.min() < -PERSONS_TOLERANCE:
        raise ValueError("Annual private residents exceed all residents of the same sex and age, "
                         f"or an age is missing (smallest difference {outside.min()} persons)")
    if not np.allclose(outside.sum(1), cells.outside_estimate, atol=PERSONS_TOLERANCE, rtol=0):
        raise ValueError("The annual ages of residents outside private households do not add up to outside_estimate")
    # Only rounding differences within the tolerance are left below zero.
    ages = pd.DataFrame(outside.clip(min=0), columns=age_cols, index=households.index)
    return pd.concat([households[[CELL, ARS, "POP_TOTAL_100m_adj"]], ages], axis=1)


def private_census_ages(residents, outside, annual, label):
    """Estimate the census-date residents of private households by county, sex and single age.

    The census grid counts residents outside private households only as a total per cell.

    ASSUMPTION: within a county, the residents outside private households have the same profile by sex
    and single age at the census date as in the annual grid. ``outside`` (census-date total per county)
    is distributed like ``annual`` (annual counts by age) and subtracted from ``residents``.

    FALLBACK for a county whose annual grid shows nobody outside private households: ASSUMPTION that
    their profile is that of all its census-date residents. Counted in the report and logged.

    The estimate is not cut off at zero: that would change the county total. Rates use sums over age
    ranges, and a range without private residents stops the preparation. The report counts such ages.
    """
    fallback = (outside > PERSONS_TOLERANCE) & (annual.sum(axis=1) <= PERSONS_TOLERANCE)
    profile = annual.copy()
    profile.loc[fallback] = residents.loc[fallback]
    shares = profile.div(profile.sum(axis=1).replace(0., 1.), axis=0)
    private = residents - shares.mul(outside, axis=0)
    below = private.where(private < -PERSONS_TOLERANCE)
    ages_below, persons_below = int(below.notna().sum().sum()), float(below.abs().sum().sum())
    affected, counties = int(fallback.sum()), len(residents)
    logger.log(logging.WARNING if affected else logging.INFO,
               "[census.estimation] %s: census residents outside private households by annual sex and age "
               "profile in %d/%d counties (%.1f%%), by the profile of all census residents in %d/%d (%.1f%%) %s. "
               "Estimated private residents below zero in %d single ages (%.2f persons)",
               label, counties - affected, counties, 100 * (1 - affected / counties),
               affected, counties, 100 * affected / counties, fallback.index[fallback].tolist(),
               ages_below, persons_below)
    return private, dict(residents=float(outside.sum()), counties=counties,
                         fallback_counties=fallback.index[fallback].tolist(), fallback_rate=affected / counties,
                         ages_below_zero=ages_below, persons_below_zero=persons_below)


def class_ages(label):
    """First and last age of a published class such as 60-67 or 68+ (open classes end at LAST_AGE)."""
    low, _, high = label.rstrip("+").partition("-")
    return int(low), int(high or LAST_AGE)


def county_targets(options, households, cells, year, baseline, *, employment_change=None):
    """Project census rates onto private residents before the student adjustment.

    The comparison holds the rates constant (ADR-0307). For the annual package,
    only employment changes. ASSUMPTION: the relative trend in insured employment
    also applies to the wider employed population within a county, sex and age group.
    """
    codes = options[KEY_KREISE]
    age_cols = [f"{sex}_AGE_{age}" for sex in "MF" for age in range(LAST_AGE + 1)]
    path = Path(options[KEY_CELLS_100M])
    census = read_census(path, codes, age_cols)

    old, education_old, moved_old = county_populations(census, codes, [*age_cols, OUTSIDE])
    new, education_new, moved_new = county_populations(households, codes, age_cols)
    profile, education_profile, _ = county_populations(
        annual_outside(households, cells, age_cols), codes, age_cols)
    private, estimate = private_census_ages(old[age_cols], old[OUTSIDE], profile, "employment")
    education_private, education_estimate = private_census_ages(
        education_old[age_cols], education_old[OUTSIDE], education_profile, "education")
    audit, limited = [], []
    trend = None
    if employment_change is not None:
        if year != 2025:
            raise ValueError("Employment change applies to the 2025 estimate only")
        residents = cells[age_cols].groupby(cells[ARS].str[:5]).sum().loc[codes]
        trend, details = change.factors(employment_change, old[age_cols], residents)

    def transfer(label, counts, low, high, sexes="MF", *, remainder=False, projected=None, rows=audit):
        """Check and project the ``counts`` of one age range. ``projected`` holds targets of finer classes."""
        columns = [f"{s}_AGE_{a}" for s in sexes for a in range(low, min(high, LAST_AGE) + 1)
                   if not remainder or a < 20 or a >= 70]
        everyone, base, current = (frame[columns].sum(axis=1) for frame in (
            (old, private, new) if label == "employed" else (education_old, education_private, education_new)))
        total = counts.sum(axis=1, skipna=False)
        # The tables count private residents of the county itself (cell ARS), so counts above ``own`` are
        # impossible, also where the assignment of squares for education adds residents to the county.
        # Where it removes some, fewer than counted can be left: the counts are limited to them and reported.
        own = private[columns].sum(axis=1)
        excess = (total - base).where(total > base + 1e-6, 0.)
        bad = ((base <= 0) | (current < 0) | (counts < 0).any(axis=1)
               | ~np.isfinite(total) | (total > own + 1e-6))
        if bad.any():
            raise ValueError(f"Impossible {label} targets ({sexes}, {low}-{high}) for {base.index[bad].tolist()}")
        scaled = counts.mul(current / (base + excess), axis=0) if projected is None else projected
        if (scaled.sum(axis=1) > current + 1e-6).any():
            raise ValueError(f"Annual {label} targets exceed eligible residents ({sexes}, {low}-{high})")
        for k in excess.index[excess > 0]:
            limited.append(dict(kreis=k, control=label, age_min=low, age_max=min(high, LAST_AGE),
                                persons=float(excess[k])))
        for k in codes:
            rows.append(dict(kreis=k, control=label, sex=sexes, age_min=low, age_max=min(high, LAST_AGE),
                             residents_2022=float(everyone[k]), private_residents_2022=float(base[k]),
                             private_residents=float(current[k]),
                             persons_above_residents_2022=float(excess[k]),
                             rate_2022=float(total[k] / base[k]), target=float(scaled.loc[k].sum())))
        return scaled

    directory = Path(options[KEY_KREIS_CONTROLS])
    data = Path(options["data_path"])
    inputs = []

    def load(name):
        source = directory / name
        inputs.append(source)
        table = pd.read_parquet(source)
        table["ARS_kreis"] = table.ARS_kreis.astype(str).str.zfill(5)
        missing = set(codes).difference(table.ARS_kreis)
        if missing:
            raise ValueError(f"Missing counties in {name}: {sorted(missing)}")
        return table.set_index("ARS_kreis", verify_integrity=True).loc[codes]

    if options[KEY_EMPLOYMENT_GRID_AGE_SHAPE_SOURCE] != EMPLOYMENT_GRID_AGE_SHAPE_KREIS_BY_SEX:
        raise ValueError("Annual employment requires the 2022 county and sex specific age source")
    levels = load("kreis_erwerbsstatus.parquet")
    source = data / "braunschweig/popsim" / employment.KREIS_EMPLOYED_BY_AGE_FILE
    inputs.append(source)
    shape = employment.read_kreis_employed_by_age(source)
    index = pd.MultiIndex.from_product([codes, list("MF"), employment.KREIS_AGE_CLASSES])
    values = shape.set_index(["region", "sex", "age_class"], verify_integrity=True)
    values = values.employed_persons.reindex(index)
    if not np.isfinite(values).all() or (values < 0).any():
        raise ValueError(f"Incomplete employment age distribution for {codes}")
    by_sex = values.groupby(level=[0, 1]).transform("sum")
    if (by_sex <= 0).any():
        raise ValueError(f"No employed persons in the age distribution: {by_sex.index[by_sex <= 0].tolist()}")
    shares = values / by_sex
    employed = pd.DataFrame(index=levels.index)
    employed["annual_target_year"] = year
    for sex, field in employment_grid._SEX:
        targets = {}
        for band, low, high in employment.AGE_GROUPS:
            # Employment differs strongly between the published classes of a grid group, so each class
            # keeps its own rate. ASSUMPTION: the class 15-19 is projected with the residents aged 15 to
            # 19 it was counted among. Its target then joins 16_29 including age 15 (ADR-0137).
            classes = [c for c in employment.KREIS_AGE_CLASSES if employment._KREIS_CLASS_TO_GROUP[c] == band]
            counts = pd.DataFrame({c: levels[field] * shares.xs((sex, c), level=(1, 2)) for c in classes})
            parts = {c: [] for c in classes}
            projected = pd.concat([transfer("employed", counts[[c]], *class_ages(c), sex, rows=parts[c])
                                   for c in classes], axis=1)
            if trend is not None:
                # The SV and census age classes differ. Only the grid bands can be aligned.
                scale = trend.xs((sex, band), level=(1, 2)).reindex(codes)
                unadjusted = projected.sum(axis=1)
                projected = projected.mul(scale, axis=0)
            transfer("employed", counts, low, high, sex, projected=projected)
            targets[band] = projected.sum(axis=1)
            # The student adjustment is looked up per grid group. Classes stay details of the group row.
            for i, row in enumerate(audit[-len(codes):]):
                if trend is not None:
                    row.update(fixed_rate_target=float(unadjusted.iloc[i]), change_factor=float(scale.iloc[i]))
                row["published_classes"] = [
                    {"age_class": c, **{key: value for key, value in parts[c][i].items()
                                        if key not in ("kreis", "control", "sex")}} for c in classes]
        total = pd.DataFrame(targets).sum(axis=1)
        employed[field] = total
        for band, target in targets.items():
            employed[f"annual_share_{sex}_{band}"] = target.div(total.where(total > 0)).fillna(0.)
    employed["ERWERBSTAT_KURZ_STP"] = new.sum(axis=1)
    employed["ERWERBSTAT_KURZ_STP__11"] = employed[[f for _, f in employment_grid._SEX]].sum(axis=1)
    corrections = {}
    grid_on = str(options.get(KEY_EMPLOYMENT_GRID, "off")).strip().lower() == "on"
    if grid_on and options.get(KEY_STUDENT_EMPLOYMENT_CONCEPT, True):
        inputs.append(data / student_level.STUDENT_LEVEL_TABLE_RELPATH)
        students = student_level.read_student_level_table(data, codes)
        corrections = student_level.employed_students_by_grid_group(students)
        gross = employed.reset_index()
        lowered = employment_grid.students_lowered_kreis_levels(
            gross, employment_grid.annual_shares(gross), corrections, codes)
        # The grid applies A2 to the sex-specific gross counts at run time. The
        # county total used for validation must already match the resulting net grid.
        employed["ERWERBSTAT_KURZ_STP__11"] -= lowered.groupby("KREIS").students_counted_employed_persons.sum()
    for row in audit:
        band = f"{row['age_min']}_{row['age_max']}"
        row["student_adjustment"] = float(corrections.get((row["kreis"], row["sex"], band), 0.))
        row["net_target"] = row["target"] - row["student_adjustment"]

    # 2000S-2038 reports both sexes together. Carry the two disjoint degree classes
    # jointly, including the 15-19 and 70+ remainder of the all-age school controls.
    inputs.append(school_age.path(data))
    school = load("kreis_schulabschluss.parquet")
    ages = school_age.add_targets(school.reset_index(), data).set_index("ARS_kreis")
    parts = [f"SCHULABS_STP__{i}" for i in (21, 22, 23)]
    high_col = "SCHULABS_STP__24"
    other = school[parts].sum(axis=1, skipna=False)
    if (school[parts] < 0).any().any() or not np.isfinite(other).all():
        raise ValueError(f"Invalid school totals for {codes}")
    remaining = pd.DataFrame({"high": school[high_col], "other_completed": other})
    annual_school = pd.DataFrame(index=school.index)
    for lo, hi in school_age.BANDS:
        fields = {group: f"school_age_{group}_{lo}_{hi}" for group in school_age.CLASSES}
        counts = ages[list(fields.values())].rename(columns={v: k for k, v in fields.items()})
        remaining -= counts
        annual_school[list(fields.values())] = transfer("completed", counts, lo, hi).to_numpy()
    remainder = transfer("completed outside 20-69", remaining, 15, 100, remainder=True)
    for group in school_age.CLASSES:
        remainder[group] += annual_school.filter(like=f"school_age_{group}_").sum(axis=1)
    annual_school[high_col] = remainder.high
    annual_school[parts] = school[parts].mul(remainder.other_completed / other.replace(0., 1.), axis=0)
    vocational = load("kreis_berufl_abschluss.parquet")
    sources = [field for c in control_spec.tier3_controls() if c.name.startswith("beruflabschluss_")
               for field in c.census_source]
    training = transfer("vocational", vocational[sources], control_spec.TIER3_PERSON_MIN_AGE, 100)
    logger.log(logging.WARNING if limited else logging.INFO,
               "[census.estimation] county rates used as counted %d/%d (%.1f%%), limited to the residents left "
               "by the assignment of squares to counties %d/%d (%.1f%%), %.0f persons: %s",
               len(audit) - len(limited), len(audit), 100 * (1 - len(limited) / len(audit)),
               len(limited), len(audit), 100 * len(limited) / len(audit),
               sum(item["persons"] for item in limited), [(item["kreis"], item["control"]) for item in limited])
    tables = {"kreis_erwerbsstatus.parquet": employed.reset_index(),
              "kreis_schulabschluss.parquet": annual_school.reset_index(),
              "kreis_berufl_abschluss.parquet": training.reset_index()}
    production = census.set_index(CELL)[TWO_PERSON]
    reference = baseline.set_axis(households[CELL])
    shared = production.index.intersection(reference.index)
    basis = dict(census_grid=str(path), census_grid_sha256=digest(path),
                 production_cells=len(census), production_only_cells=len(census) - len(shared),
                 common_cells=len(shared), annual_only_cells=len(households) - len(shared),
                 two_person_absolute_difference_common_cells=float(
                     (production.loc[shared] - reference.loc[shared]).abs().sum()),
                 denominator="Complete 2022 census grid, estimated residents of private households "
                             "(all residents minus those outside private households, whose sex and age "
                             "profile is assumed to be that of the annual grid), before student correction",
                 employment="One rate per published age class, summed to the grid groups. rate_2022 of a "
                            "group row is its pooled census rate, not the factor of the target.",
                 outside_private_households_2022=dict(employment=estimate, education=education_estimate),
                 geography="Employment by cell ARS. School and vocational by dominant 1 km county in each grid.",
                 counts_limited_to_residents=limited,
                 reassigned_2022=moved_old, reassigned_annual=moved_new,
                 annual="Private households only. The annual input already excludes non-private residents.",
                 comparison="Changes can reflect grid version, population definition and year.",
                 school="Both sexes pooled in 2000S-2038. High and other completed are disjoint.",
                 inputs_sha256={str(file): digest(file) for file in inputs})
    if trend is not None:
        basis.update(employment_change=details,
                     employment="Published class targets at fixed rates, then the 2022-25 SV change by grid "
                                "band before student correction. The 65+ component retains its base rate.")
    return tables, basis, audit


def prepare(source: Path, output: Path, year: int, config: dict, reference: Path, *,
            employment_sources: Path | None = None) -> dict:
    """Materialize an isolated run config without editing the project defaults."""
    if output.exists():
        raise FileExistsError(output)
    options = config["config"]
    if RELEASE in options:
        raise ValueError("Prepare from the census-date overlay, not an already annual run")
    if options[KEY_METHOD] != "popsim_mid" or options[KEY_FAMILY_CONTROLS] != "minor_child_1km":
        raise ValueError("Annual estimates require the MiD pipeline with 1 km child targets")
    manifest = verify(source, year)
    data = {name: pd.read_parquet(source / f"{name}.parquet") for name in FILES}
    cells = data["cells_100m"]
    if (str(options.get(KEY_OWNERSHIP_GRID, "on")).strip().lower() == "on"
            or options.get(KEY_INCOME_BALANCE, True)):
        if ("RegioStaR7" not in cells or not pd.to_numeric(
                cells["RegioStaR7"], errors="coerce").isin(RS7_CLASSES).all()):
            raise ValueError("The selected run requires a valid RegioStaR7 for every 100 m cell")
    keys = data["control_keys"].set_index("cell_id", verify_integrity=True)
    units = data["household_controls"]
    if (set(cells[ARS].str[:5]) != set(options[KEY_KREISE]) or not cells.year.eq(year).all()
            or set(keys.index) != set(cells[CELL]) or set(keys.control_id) != set(units.index)
            or not keys.parent.loc[cells[CELL]].reset_index(drop=True).equals(cells[PARENT])
            or not keys.ars.loc[cells[CELL]].reset_index(drop=True).equals(cells[ARS])
            or not keys.control_id.map(units.parent).equals(keys.parent)
            or not keys.control_id.map(units.ars).equals(keys.ars)):
        raise ValueError("Region, year or control geography differs from the requested run")
    households = add_reference(private_grid(cells), cells, reference)
    if (not data["cells_1km"][PARENT].is_unique
            or set(data["cells_1km"][PARENT]) != set(units.parent)):
        raise ValueError("Invalid annual 1 km coverage")
    squares = read_columns_by_clean_name(options[KEY_CELLS_1KM], children.SQUARE_COLUMNS)
    families, report = family_grid(squares, units, data["with_minors_soft"])
    report["consistency"] = check_consistency(households, families, squares)
    records = None if employment_sources is None else change.read_counts(employment_sources, options[KEY_KREISE])
    tables, population_basis, rates = county_targets(
        options, households, cells, year, cells["reference_2022_" + TWO_PERSON], employment_change=records)
    if records is not None:
        population_basis["employment_sources"] = change.SOURCES
        evidence = json.dumps(population_basis["employment_change"], sort_keys=True,
                              separators=(",", ":"), allow_nan=False).encode()
        report["employment_change_sha256"] = hashlib.sha256(evidence).hexdigest()
    report.update(population_basis=population_basis, county_rates=rates,
                  family_reference=str(options[KEY_CELLS_1KM]),
                  family_reference_sha256=digest(Path(options[KEY_CELLS_1KM])),
                  family_split="2022 lone-parent and couple shares applied to annual households with minors",
                  home_reference=str(reference), annual_dwellings=float(cells.dwellings.sum()),
                  census_dwellings_by_building_type=float(cells[BY_TYPE].sum()))
    population = manifest["population"]
    if not np.allclose([households.POP_TOTAL_100m_adj.sum(), cells.outside_estimate.sum(),
                        units.households.sum()], [population["private_estimate"],
                        population["outside_estimate"], population["households"]], atol=1e-6, rtol=0):
        raise ValueError("Inconsistent CleanCensus region totals")
    tilt = tilt_extra_load_columns(True, [])
    missing = sorted(set(tilt) - set(households.columns.map(clean_col_name)))
    report = {**{k: manifest.get(k) for k in (
        "release_status", "release_blockers", "territory_status", "coverage_status", "study")}, **report}
    if "conflict_status" in manifest:
        report["conflict_status"] = manifest["conflict_status"]
    report.update(year=year, source_manifest_sha256=digest(source / "manifest.json"),
                  reference_sha256=digest(reference),
                  cells_without_reference=int((~cells.has_reference_2022).sum()),
                  missing_optional_income_columns=missing,
                  population=population, controls=len(units),
                  pooled_cells=int(keys.resolution.ne("100m").sum()),
                  family_warnings=manifest["family_warnings"])
    folder = output.resolve()
    work = str(folder / "cache")
    settings = {KEY_CELLS_100M: str(folder / "private_100m.parquet"),
                KEY_CELLS_1KM: str(folder / "families_1km.parquet"),
                KEY_KREIS_CONTROLS: str(folder / "kreis_controls"),
                KEY_WORK_DIR: str(folder / "popsim"),
                KEY_PRIVATE_HOUSEHOLDS_ONLY: False,  # private_grid keeps nobody else
                "cache_share_enabled": False, "cache_share_export": False,
                "analysis_working_directory": work, "output_path": str(folder / "output"),
                "output_prefix": options.get("output_prefix", "braunschweig_") + f"{year}_"}
    run, _ = config_compose.deep_merge(config, {"working_directory": work, "config": settings})
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as temp:
        dest = Path(temp) / "annual"
        dest.mkdir()
        households.to_parquet(dest / "private_100m.parquet", index=False, compression="zstd")
        families.to_parquet(dest / "families_1km.parquet", index=False)
        (dest / "kreis_controls").mkdir()
        for name, table in tables.items():
            table.to_parquet(dest / "kreis_controls" / name, index=False)
        (dest / "run.yml").write_text(yaml.safe_dump(run, sort_keys=False), encoding="utf-8")
        (dest / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False), encoding="utf-8")
        dest.rename(folder)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True, help="Harmonized 100 m census extract")
    parser.add_argument("--year", type=int, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--base", type=Path, default=Path("configs/base_bs.yml"))
    parser.add_argument("--overlay", type=Path, required=True)
    parser.add_argument("--employment-sources", type=Path, help="Directory with the two June 13111-06-02-4 tables")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    run = config_compose.compose(args.base, args.overlay)
    print(json.dumps(prepare(args.source, args.output, args.year, run, args.reference,
                             employment_sources=args.employment_sources), indent=2))


if __name__ == "__main__":
    main()
