"""Per-household vehicle generation (Task F5 / spec component A4).

Replaces the legacy one-car-per-person ``default_car`` fleet with exactly the
household's MiD-H7 ``number_of_cars`` vehicles per household, each owned by a
licensed adult of that household and typed via the KBA/HBEFA per-vehicle
generative chain (:mod:`braunschweig.synthesis.vehicles.fleet_sampling_de`).

Design (spec A4)
----------------
For every household:

1. ``number_of_cars`` is the MiD H7 household car count (broadcast per person in
   the enriched stage). It is aggregated back to ONE value per household via the
   max (every member carries the same household value; max is robust to any
   per-person inconsistency, matching
   :func:`braunschweig.synthesis.population.enriched._derive_car_availability_consistent`).
2. A household with ``number_of_cars == 0`` produces NO vehicle.
3. Otherwise exactly ``number_of_cars`` vehicles are emitted and assigned to the
   household's licensed adults (``has_license`` and ``age >= ADULT_AGE``),
   **highest-need first** -- ordered by descending age (a deterministic,
   reproducible proxy for car need; oldest licensed adult first), tie-broken by
   ascending ``person_id`` so the assignment is fully deterministic. The first
   ``number_of_cars`` licensed adults each receive one car.
4. If ``number_of_cars`` exceeds the number of licensed adults, the surplus cars
   still belong to the household and are assigned round-robin over the licensed
   adults (so a 2-licensed-adult household with 3 cars gives one adult 2 cars).
5. If a household has cars but NO licensed adult (rare; e.g. an elderly couple
   without a recorded licence), the cars are assigned to the OLDEST adult of the
   household and the event is counted and logged (no-silent-fallback rule). No
   car is ever dropped.

"3+" handling
-------------
MiD H7 tops out at "3 or more" (``number_of_cars == 3`` means 3+). A small
empirical tail (4th/5th car) would require the KBA FZ 3 per-Gemeinde mean cars
per household; that table is NOT among the committed derived CSVs of this fleet
work (see ``eqasim-data/data/braunschweig/kba/derived/``), so the 3+ category is
kept at 3 vehicles. This is documented here and is a conservative lower bound:
inflating 3 -> 4+ without the FZ 3 reference would be an undocumented data
assumption (prohibited by CLAUDE.md). When FZ 3 is extracted, expand here.

Car-frame columns for F4
------------------------
:func:`build_household_car_frame` emits one row per household car with the
columns :func:`braunschweig.synthesis.vehicles.fleet_sampling_de.sample_fleet`
requires:

  * ``economic_status`` -- the household's MiD economic status (from the owner's
    enriched ``economic_status``; constant within a household).
  * ``kreis_ags5`` -- ``"03" + Kreis3`` derived from the home commune's 12-digit
    ARS (``ARS[2:5]`` is the Kreis 3-digit, consistent with
    :func:`braunschweig.data.bbsr.regiostar.ars_to_ags8` and the KBA Kennziffer).
  * ``gemeinde`` -- the home Gemeinde NAME, upper-cased, matching the
    ``gemeinde`` key of ``kba_gemeinde_private_bev.csv`` (FZ 27.17). Derived from
    the RegioStaR reference (``commune_id`` -> ``name``) so it agrees with the
    extraction.
  * ``raumtyp`` -- the home RegioStaR-7 code (71..77), from the RegioStaR
    reference (``commune_id`` -> ``regiostar7``) via the AGS-8 join.
  * ``owner_age`` -- the assigned owner's age in years (float). Input-only:
    consumed by the wohnmobile holder-age tilt in
    :func:`~braunschweig.synthesis.vehicles.fleet_sampling_de.sample_fleet`
    (issue #315) and dropped again before the writer -- it is never a vehicle
    attribute.

plus ``household_id`` and ``owner_id`` (the assigned licensed adult's
``person_id``) carried through to the writer.

Holder before the car
---------------------
With ``fleet_holder_first_enabled`` (#910) the holder of a car (private, company, other) is drawn before the car itself
(:mod:`braunschweig.synthesis.vehicles.holder_first`), the company cars go to the workers of the household, and private and
company cars are two draws of the sampler with the tables of their holder. Otherwise :func:`holder.apply_holder` gives the
finished cars a holder, and the owner stays the one of the rules above.

Exchange of the finished cars
-----------------------------
With ``fleet_car_matching_enabled`` (#929) the private cars of a household go to its licensed adults with the longest day, and
then the finished cars change places between comparable households, so that the kind of car goes with the distance of the day,
the kind of house and the size of the household (:mod:`braunschweig.synthesis.vehicles.car_matching`). This is the last step
on the cars; parking and charging follow it, because they depend on the drive type.

Off-equivalence
---------------
The vehicles stage selects this module only for ``vehicles_method:"household"``.
For ``vehicles_method:"default"`` the legacy
``synthesis.vehicles.cars.default`` stage is used unchanged (byte-identical).
:func:`legacy_one_car_per_person` reproduces that exact frame and is used by the
OFF-equivalence test only.
"""

from __future__ import annotations

from dataclasses import replace
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig import constants, synpp_tokens
from braunschweig.data.bbsr import regiostar as _regiostar
from braunschweig.data.bbsr.regiostar import ars_to_ags8
from braunschweig.data.kba import catalogue_additions, fleet_tables, hsn_tsn, vehicle_emissions, vehicle_type_codes
from braunschweig.popsim.fallback_rates import FALLBACK_WARN_THRESHOLD, log_fallback_rate
from braunschweig.synthesis.vehicles import age_assignment, holder, holder_first, power, residential_parking
from braunschweig.synthesis.vehicles import car_matching, day_distance
from braunschweig.synthesis.vehicles import (
    adac, emission_assignment, emission_evidence, emission_variants, fleet_joint, hbefa_detail, model_age,
    registered_proportions, variant_power,
)
from braunschweig.synthesis.vehicles import fleet_sampling_de as fleet
# Minimum age for a person to be a car-owning adult. The legal Pkw driving age in Germany is 18 (Klasse B; matches
# ``LICENSE_MIN_AGE`` in the enriched stage). ``has_license`` already forces sub-18 persons to no-licence, but the explicit
# adult floor is kept for clarity and robustness.
from braunschweig.synthesis.vehicles.car_matching import ADULT_AGE

# Helpers whose code this stage runs: synpp hashes only this module's source, so their
# source goes into the stage token (audit C2, ADR-0136). ``fleet`` and ``hsn_tsn`` are the
# modules imported above; ``fleet_tables`` is imported inside ``execute`` and the rest is
# reached through them, so those are hashed by name. ``_regiostar`` is the declared stage
# ``braunschweig.data.bbsr.regiostar`` imported as a library (``ars_to_ags8``): the DAG edge
# covers its output, not this code (ADR-0194). ``day_distance`` reads the own-workplace marker through
# ``braunschweig.popsim.trips``; that module and its import closure are hashed by name, too.
_HELPER_MODULES = (hsn_tsn, catalogue_additions, fleet, _regiostar, age_assignment, holder, power, residential_parking,
                   variant_power, model_age, adac, vehicle_emissions, vehicle_type_codes, emission_evidence,
                   emission_assignment, emission_variants, fleet_joint, hbefa_detail, registered_proportions, holder_first,
                   car_matching, day_distance, constants)
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.data.kba.feasible_fuels",
    "braunschweig.data.kba.fleet_tables",
    "braunschweig.ipf.joint_age_size",
    "braunschweig.synthesis.locations.university_assignment",
    "braunschweig.synthesis.vehicles.age_income",
    "braunschweig.synthesis.vehicles.euro_phase_in",
    "braunschweig.synthesis.vehicles.fleet_validation",
    "braunschweig.synthesis.vehicles.hbefa",
    "braunschweig.synthesis.vehicles.model_given_powertrain",
    "braunschweig.synthesis.vehicles.segment",
    "braunschweig.synthesis.vehicles.wohnmobile_age",
    "braunschweig.calibration.work_time_classes",
    "braunschweig.data.mid.reference_tables",
    "braunschweig.data.mid.status_by_hhtype",
    "braunschweig.popsim.attributes",
    "braunschweig.popsim.chain_matching",
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.escort_pairing",
    "braunschweig.popsim.mid_day_placement",
    "braunschweig.popsim.missing",
    "braunschweig.popsim.plan_validation",
    "braunschweig.popsim.seed",
    "braunschweig.popsim.time_imputation",
    "braunschweig.popsim.trips",
    "braunschweig.population.socioprofessional_class",
    "data.hts.entd.cleaned",
    "data.hts.hts",
    "synthesis.population.matched",
)

logger = logging.getLogger(__name__)

#: MiD H7 caps the car count at "3 or more". A value of 3 therefore means 3+.
#: Without the KBA FZ 3 per-Gemeinde mean (not a committed derived CSV) the 3+
#: tail is kept at exactly 3 vehicles (documented in the module docstring).
NUMBER_OF_CARS_CAP = 3

#: The register of regular work locations (:mod:`braunschweig.synthesis.regular_locations.stage`), read with
#: ``fleet_holder_first_enabled``.
REGISTER_STAGE = "braunschweig.synthesis.regular_locations.stage"
#: Boolean column of the vehicles with ``fleet_holder_first_enabled``: the one car per owner that the population writer
#: names for the mode ``car`` (``matsim.scenario.population.OWNER_MAIN_CAR_COLUMN``).
OWNER_MAIN_CAR = "owner_main_car"
#: What ``fleet_holder_first_enabled`` needs: key -> (default of the key, value it must have).
HOLDER_FIRST_NEEDS = {
    "fleet_holder_enabled": (True, True),
    "fleet_household_margins_enabled": (True, True),
    "fleet_powertrain_first_enabled": (True, True),
    "fleet_consistency_v2": (True, True),
    "fleet_model_brands": (True, True),
    "braunschweig.regular_locations.enabled": (True, True),
    # With traffic zones the register names a zone and not the municipality, so the work town is unknown.
    "taz_work_location_choice": (False, False),
}

#: What ``fleet_car_matching_enabled`` needs, in the form of ``HOLDER_FIRST_NEEDS``: the holder is a border of the exchange.
CAR_MATCHING_NEEDS = {"fleet_holder_first_enabled": (True, True)}
#: The stages of the day with ``fleet_car_matching_enabled``: the place of every activity, the trips of the simulated day with
#: the legs that end at a gate (``portal_leg``), and the day before the gates replace the places outside the region.
LOCATIONS_STAGE = "synthesis.population.spatial.locations"
FINAL_TRIPS_STAGE = "synthesis.population.trips.final"
REPORTED_TRIPS_STAGE = "braunschweig.synthesis.commute_day.trips_day_stage"
#: Columns of the frame before the draw whose combinations are the strata of the exchange. ``ags8`` is the municipality.
#: ``grid_ev_share`` is the electric share of the 5 km cell as the draw used it, not the cell itself: the cells of a
#: municipality with the same share are one class, and so are those without one. In the two cities of company fleets no cell has
#: one (:func:`_without_grid_factor_in_company_fleet_cities`). The counts the draw was fitted to stay all the same.
STRATUM_COLUMNS = ("kreis_ags5", "ags8", "grid_ev_share", "economic_status", "holder_type", "marque_group")
#: Marks the random numbers of the exchange (the number of its issue).
_CAR_MATCHING_SPAWN_KEY = (929,)
#: The report counts the cars in strata with fewer cars than this. The exchange has little choice there.
SMALL_STRATUM_CARS = 10


def _kreis_ags5_from_ars(commune_id: str) -> str:
    """Kreis AGS-5 (``"03" + Kreis3`` inside NDS) from a home ARS.

    The 12-digit ARS is Land(2)+RB(1)+Kreis(2)+VG(4)+Gem(3); the AGS-5 Kreis code
    is Land(2)+RB(1)+Kreis(2) = ``ARS[0:5]`` (e.g. ``031010000000`` ->
    ``03101``). For an 8-digit AGS the Kreis-5 is likewise ``AGS[0:5]``. The
    leading ``03`` is the Niedersachsen Land prefix, so this equals
    ``"03" + Kreis3`` and is consistent with the KBA Kennziffer and
    :func:`braunschweig.data.bbsr.regiostar.ars_to_ags8`.
    """
    s = str(commune_id)
    return s[:5]


def build_household_car_frame(df_persons: pd.DataFrame, df_homes: pd.DataFrame,
                              df_regiostar: pd.DataFrame, *,
                              include_ags: bool = False) -> pd.DataFrame:
    """Build the one-row-per-household-car frame F4 consumes.

    Parameters
    ----------
    df_persons : enriched population with at least ``household_id``,
        ``person_id``, ``age``, ``has_license``, ``number_of_cars`` (MiD H7,
        household value broadcast per person) and ``economic_status``.
    df_homes : home zones with ``household_id`` and ``commune_id`` (12-digit ARS).
    df_regiostar : RegioStaR reference with ``commune_id`` (8-digit AGS),
        ``name`` (Gemeinde name) and ``regiostar7`` (RS7 code).

    Returns
    -------
    DataFrame with one row per emitted vehicle carrying ``household_id``,
    ``owner_id`` and the F4 columns ``economic_status, kreis_ags5, gemeinde,
    raumtyp``. 0-car households contribute no row.
    """
    required = {"household_id", "person_id", "age", "has_license",
                "number_of_cars", "economic_status"}
    missing = required - set(df_persons.columns)
    if missing:
        raise ValueError(
            "build_household_car_frame: df_persons is missing required columns "
            f"{sorted(missing)}"
        )
    # Any missing person_id is refused, owner or not. This is stricter than the former
    # per-household loop, which failed (with a bare KeyError from a NaN dict key) only
    # when such a person became a car owner; an id-less person is invalid input either way.
    n_missing_person_ids = int(df_persons["person_id"].isna().sum())
    if n_missing_person_ids:
        raise ValueError(
            f"build_household_car_frame: {n_missing_person_ids} person row(s) have no "
            "person_id; every person needs an id before cars are assigned")

    # Home commune (12-digit ARS) per household -> Kreis AGS-5 + AGS-8 join key.
    homes = df_homes[["household_id", "commune_id"]].drop_duplicates("household_id").copy()
    homes["commune_id"] = homes["commune_id"].astype(str)
    homes["kreis_ags5"] = homes["commune_id"].map(_kreis_ags5_from_ars)
    homes["ags8"] = homes["commune_id"].map(ars_to_ags8)

    # RegioStaR reference -> Gemeinde name (upper-cased, FZ 27.17 key) + RS7.
    rs = df_regiostar[["commune_id", "name", "regiostar7"]].copy()
    rs["commune_id"] = rs["commune_id"].astype(str)
    rs = rs.rename(columns={"commune_id": "ags8", "name": "gemeinde",
                            "regiostar7": "raumtyp"})
    # A missing name stays missing (``None``): ``astype(str)`` would turn it into the
    # fake label "NAN" (Langelsheim, prod100_20261031). The fleet's Gemeinde tilt
    # counts a missing label as a Gemeinde fallback (``normalize_gemeinde_name``
    # maps it to ""); the count of such cars is logged below.
    has_name = rs["gemeinde"].notna()
    rs["gemeinde"] = rs["gemeinde"].astype(object).where(has_name, None)
    rs.loc[has_name, "gemeinde"] = (
        rs.loc[has_name, "gemeinde"].astype(str).str.strip().str.upper())
    homes = homes.merge(rs[["ags8", "gemeinde", "raumtyp"]], on="ags8", how="left")

    # Vectorised over all households (audit H: the former per-household groupby
    # loop took 36 of the stage's 49 min at 100 %). The grouping below is the one
    # the loop iterated: same keys, same ascending key order, NaN keys dropped.
    grouped = df_persons.groupby("household_id", sort=True)
    household_cars = grouped["number_of_cars"].max()
    household_ids = household_cars.index
    # Household position (0..n-1 in ascending household_id order) of every person;
    # -1 marks a missing household_id, which the loop never visited.
    # (``ngroup`` returns NaN for those rows, so the codes are converted explicitly.)
    household_code = grouped.ngroup().fillna(-1).to_numpy(dtype=np.int64)

    # ``int(max)`` per household: truncation toward zero. A missing (NaN, pd.NA) or
    # infinite max made ``int()`` raise there; it is re-raised below.
    cars_float = household_cars.to_numpy(dtype=np.float64, na_value=np.nan)
    finite = np.isfinite(cars_float)
    number_of_cars = np.zeros(len(household_ids), dtype=np.int64)
    number_of_cars[finite] = np.trunc(cars_float[finite]).astype(np.int64)
    has_cars = finite & (number_of_cars > 0)

    # First-occurrence home row per household. ``merge`` duplicates a home when
    # RegioStaR has duplicate AGS rows; the former per-household loop selected the
    # first merged row in both of its lookup modes (the filtered path took
    # ``home.iloc[0]``), so one first-occurrence index reproduces it (the retired
    # ``fleet_home_lookup`` switch: ADR-0122 amendment 2026-11-16).
    home_first = homes.drop_duplicates("household_id", keep="first")
    home_position = pd.Index(home_first["household_id"]).get_indexer(household_ids)

    # Raise for the first household (ascending id) the loop would have failed on.
    bad = ~finite | (has_cars & (home_position < 0))
    if bad.any():
        first_bad = int(np.flatnonzero(bad)[0])
        if not finite[first_bad]:
            # The same ``int()`` call on the same value as the former loop, so the
            # exception is whatever it raised for that type (e.g. ValueError for a
            # float NaN, OverflowError for inf, TypeError for a nullable pd.NA).
            int(household_cars.iloc[first_bad])
            raise ValueError(
                f"build_household_car_frame: non-finite number_of_cars "
                f"{household_cars.iloc[first_bad]!r} for household "
                f"{household_ids[first_bad]}")
        raise ValueError(
            f"build_household_car_frame: no home commune for household "
            f"{household_ids[first_bad]}"
        )

    owner_rows, owner_fallback = _assign_owners(
        df_persons, household_code, number_of_cars, has_cars)
    _log_owner_fallback_rates(owner_fallback, n_car_households=int(has_cars.sum()),
                              n_cars=int(number_of_cars[has_cars].sum()))

    cars_per_owning_household = number_of_cars[has_cars]
    car_household = np.repeat(np.flatnonzero(has_cars), cars_per_owning_household)
    car_home = home_position[car_household]
    # economic_status of the household's first person row in input order.
    valid_rows = np.flatnonzero(household_code >= 0)
    present_codes, first_index = np.unique(household_code[valid_rows], return_index=True)
    first_person_row = np.full(len(household_ids), -1, dtype=np.int64)
    first_person_row[present_codes] = valid_rows[first_index]
    status_values = df_persons["economic_status"].to_numpy()
    economic_status = np.repeat(
        np.array([str(value) for value in status_values[first_person_row[has_cars]]],
                 dtype=object),
        cars_per_owning_household)
    owner_age = _owner_ages(df_persons, household_code, owner_rows)

    column_values = {
        "household_id": household_ids.to_numpy()[car_household],
        "owner_id": df_persons["person_id"].to_numpy()[owner_rows],
        "economic_status": economic_status,
        "kreis_ags5": home_first["kreis_ags5"].to_numpy()[car_home],
        "gemeinde": home_first["gemeinde"].to_numpy()[car_home],
        "raumtyp": home_first["raumtyp"].to_numpy()[car_home],
        # Issue #315: the assigned owner's age feeds the wohnmobile holder-age
        # tilt (input-only column, dropped before the writer).
        "owner_age": owner_age,
    }
    if include_ags:
        column_values["ags8"] = home_first["ags8"].to_numpy()[car_home]
    columns = list(column_values)
    # Built from row tuples on purpose: ``from_records`` infers each column's dtype
    # from the emitted values only (e.g. int64 when every car household has an
    # integer id even if the input column is object), exactly as the former
    # per-car record construction did, including the all-object empty frame.
    df_cars = pd.DataFrame.from_records(
        list(zip(*(values.tolist() for values in column_values.values()))),
        columns=columns,
    )
    # Fallback transparency: cars whose home Gemeinde has no name (home code absent
    # from the RegioStaR reference, or a reference row without a name) get no
    # Gemeinde tilt. Named here because a merger missing from the reference sheet
    # surfaced only as a fake label before (ADR-0180).
    no_name = df_cars["gemeinde"].isna()
    if no_name.any():
        logger.warning(
            "[vehicles.household] %d car(s) in %d household(s) have no Gemeinde "
            "name (%.2f%% of %d cars; home AGS-8 codes: %s): Gemeinde tilt falls "
            "back to the Kreis share.",
            int(no_name.sum()), int(df_cars.loc[no_name, "household_id"].nunique()),
            100.0 * float(no_name.mean()), len(df_cars),
            sorted(homes.loc[homes["household_id"].isin(
                df_cars.loc[no_name, "household_id"]), "ags8"].unique().tolist()),
        )
    return df_cars


def _assign_owners(df_persons: pd.DataFrame, household_code: np.ndarray,
                   number_of_cars: np.ndarray, has_cars: np.ndarray):
    """Return the owner row of every car plus the fallback counts.

    Parameters
    ----------
    df_persons : persons frame (``age``, ``person_id``, ``has_license``).
    household_code : per person row, the household's position in ascending
        ``household_id`` order (``-1`` = no household id; such rows are ignored).
    number_of_cars : per household, the truncated ``number_of_cars`` maximum.
    has_cars : per household, whether it emits cars (finite count > 0).

    Returns
    -------
    ``(owner_rows, fallback_counts)``: ``owner_rows`` are positional row indices
    into ``df_persons``, one per car, households in ascending ``household_id``
    order and cars in emission order within each. ``fallback_counts`` holds the
    car households and cars of the two fallback tiers: ``adult_households`` /
    ``adult_cars`` (no licensed adult, cars to the first adult) and
    ``minor_households`` / ``minor_cars`` (no adult at all, cars to the first
    person: a minor or a person of unknown age).

    Within a household the persons are ordered highest-need first: descending age
    (missing age last), tie-broken by ascending ``person_id``, remaining ties in
    input order (stable sort). Licensed adults (``has_license`` and ``age >=
    ADULT_AGE``) receive car ``k`` as ``ordered[k % n_licensed]``: one each to the
    leading adults, surplus cars round-robin. A household with cars but no
    licensed adult gives every car to its first adult in that order, or to its
    first person when it has no adult (zero-licensed-adult fallback, counted so the
    caller can log it; no car is ever dropped).
    """
    n_households = len(number_of_cars)
    valid_rows = np.flatnonzero(household_code >= 0)
    work = pd.DataFrame({
        "_household": household_code[valid_rows],
        # ``.array`` keeps nullable dtypes (Int64 with pd.NA sorts like NaN: last).
        "age": df_persons["age"].array[valid_rows],
        "person_id": df_persons["person_id"].array[valid_rows],
        "_row": valid_rows,
    })
    # One multi-key lexsort; stable, so it reproduces the former per-household
    # ``sort_values(["age", "person_id"], ascending=[False, True])`` of each group.
    work = work.sort_values(["_household", "age", "person_id"],
                            ascending=[True, False, True])
    sorted_household = work["_household"].to_numpy()
    sorted_row = work["_row"].to_numpy()
    sorted_age = work["age"]

    # A pd.NA in a mask (nullable age) counts as False, as in the former boolean
    # row selection ``group[mask]``.
    licensed_flag = (
        df_persons["has_license"].fillna(False) & (df_persons["age"] >= ADULT_AGE)
    ).fillna(False).to_numpy(dtype=bool)
    is_licensed = licensed_flag[sorted_row]
    is_adult = (sorted_age >= ADULT_AGE).fillna(False).to_numpy(dtype=bool)

    # Licensed adults are contiguous per household in sorted order.
    licensed_rows = sorted_row[is_licensed]
    n_licensed = np.bincount(sorted_household[is_licensed], minlength=n_households)
    licensed_start = np.cumsum(n_licensed) - n_licensed

    # Fallback owner: first adult in sorted order, else first person.
    fallback_row = np.full(n_households, -1, dtype=np.int64)
    first_codes, first_index = np.unique(sorted_household, return_index=True)
    fallback_row[first_codes] = sorted_row[first_index]
    adult_codes, adult_index = np.unique(sorted_household[is_adult], return_index=True)
    fallback_row[adult_codes] = sorted_row[is_adult][adult_index]

    owning = np.flatnonzero(has_cars)
    cars = number_of_cars[owning]
    car_household = np.repeat(owning, cars)
    car_rank = np.arange(len(car_household)) - np.repeat(np.cumsum(cars) - cars, cars)
    car_n_licensed = n_licensed[car_household]
    licensed_car = car_n_licensed > 0
    owner_rows = np.empty(len(car_household), dtype=np.int64)
    owner_rows[licensed_car] = licensed_rows[
        licensed_start[car_household[licensed_car]]
        + car_rank[licensed_car] % car_n_licensed[licensed_car]]
    owner_rows[~licensed_car] = fallback_row[car_household[~licensed_car]]

    has_adult = np.zeros(n_households, dtype=bool)
    has_adult[adult_codes] = True
    fallback_households = n_licensed[owning] == 0
    adult_tier = fallback_households & has_adult[owning]
    minor_tier = fallback_households & ~has_adult[owning]
    fallback_counts = {
        "adult_households": int(adult_tier.sum()),
        "adult_cars": int(cars[adult_tier].sum()),
        "minor_households": int(minor_tier.sum()),
        "minor_cars": int(cars[minor_tier].sum()),
    }
    return owner_rows, fallback_counts


def _log_owner_fallback_rates(fallback_counts: dict, *, n_car_households: int,
                              n_cars: int) -> None:
    """Log the licensed-adult (primary) vs fallback owner rate (CLAUDE.md "Fallback
    transparency"), over car households and over cars, with the shared threshold.

    Log only: a high rate is a WARNING, never an error, and no output changes.
    """
    n_fallback_households = (fallback_counts["adult_households"]
                             + fallback_counts["minor_households"])
    n_fallback_cars = fallback_counts["adult_cars"] + fallback_counts["minor_cars"]
    household_share = log_fallback_rate(
        logger, "vehicles.household.owner_households", n_fallback_households,
        n_car_households, what="car households without a licensed adult")
    car_share = log_fallback_rate(
        logger, "vehicles.household.owner_cars", n_fallback_cars, n_cars,
        what="cars of households without a licensed adult")
    if n_fallback_households:
        level = (logging.WARNING
                 if max(household_share, car_share) > FALLBACK_WARN_THRESHOLD
                 else logging.INFO)
        logger.log(
            level,
            "[vehicles.household.owner] fallback tiers: no licensed adult, cars to "
            "the oldest adult: %d household(s), %d car(s); no adult at all, cars to "
            "the oldest person (a minor or of unknown age): %d household(s), %d car(s)",
            fallback_counts["adult_households"], fallback_counts["adult_cars"],
            fallback_counts["minor_households"], fallback_counts["minor_cars"])


def _owner_ages(df_persons: pd.DataFrame, household_code: np.ndarray,
                owner_rows: np.ndarray) -> np.ndarray:
    """``float`` age of each owner, keyed by (household, ``person_id``).

    The age is the one of the LAST row of the household carrying the owner's
    ``person_id`` (input order), matching the former per-household
    ``dict(zip(person_id, age))`` lookup when a household repeats a person_id.
    """
    valid_rows = np.flatnonzero(household_code >= 0)
    keys = pd.DataFrame({
        "_household": household_code[valid_rows],
        "person_id": df_persons["person_id"].to_numpy()[valid_rows],
    })
    valid_key = keys.groupby(
        ["_household", "person_id"], sort=False, dropna=False).ngroup().to_numpy()
    key_code = np.full(len(df_persons), -1, dtype=np.int64)
    key_code[valid_rows] = valid_key
    # Last occurrence of each key = first occurrence in the reversed row order.
    unique_keys, reversed_index = np.unique(valid_key[::-1], return_index=True)
    last_row = np.full(len(unique_keys), -1, dtype=np.int64)
    last_row[unique_keys] = valid_rows[::-1][reversed_index]
    ages = df_persons["age"].to_numpy()
    return np.array([float(age) for age in ages[last_row[key_code[owner_rows]]]],
                    dtype=np.float64)


def assign_vehicle_ids(df_cars: pd.DataFrame) -> pd.DataFrame:
    """Attach a unique ``vehicle_id`` and ``mode`` to each household car.

    Vehicle ids are ``"<owner_id>:car:<k>"`` with ``k`` the per-owner running
    index, so an owner with several household cars gets distinct ids while a
    single-car owner still reads cleanly. The frame is returned in input order.
    """
    df = df_cars.copy()
    df["mode"] = "car"
    per_owner_index = df.groupby("owner_id").cumcount()
    df["vehicle_id"] = (
        df["owner_id"].astype(str) + ":car:" + per_owner_index.astype(str))
    return df


def legacy_one_car_per_person(df_persons: pd.DataFrame) -> pd.DataFrame:
    """Reproduce the legacy one-car-per-person frame (OFF path reference).

    Mirrors ``synthesis/vehicles/cars/default.py`` exactly: one ``car`` vehicle
    per person, ``vehicle_id = "<person_id>:car"``, ``type_id = "default_car"``.
    Used by the OFF-equivalence test; the production OFF path uses the unchanged
    legacy stage directly.
    """
    df = df_persons[["person_id"]].copy().rename(columns={"person_id": "owner_id"})
    df["mode"] = "car"
    df["vehicle_id"] = df["owner_id"].astype(str) + ":car"
    df["type_id"] = "default_car"
    return df


# --------------------------------------------------------------------------- #
# Pure helpers for the 5 km EV grid tilt (T9b)
# --------------------------------------------------------------------------- #

def grid_ev_share_for_homes(homes_gdf, grid_df: pd.DataFrame) -> pd.Series:
    """Assign each household the EV share of the 5 km grid cell it falls in.

    Reprojects home points from EPSG:25832 to EPSG:3857, then assigns each
    point to the grid cell whose ``[minx, maxx] x [miny, maxy]`` bounds
    contain it (a spatial join via geopandas).  Returns a ``pd.Series``
    indexed by ``household_id`` with the ``ev_share`` of the matched cell.

    Households that fall outside all cells, or whose matched cell is
    ``suppressed`` or has a NaN ``ev_share``, receive ``NaN``.  The
    matched/unmatched count is logged so the fallback rate is observable
    (no-silent-fallback rule).

    Parameters
    ----------
    homes_gdf:
        GeoDataFrame with at least ``household_id`` and ``geometry``
        (EPSG:25832 points).
    grid_df:
        DataFrame with columns ``cell_id, ev_share, minx, miny, maxx, maxy,
        suppressed`` (EPSG:3857 cell bounds) as returned by
        :func:`braunschweig.data.kba.fleet_tables.load_ev_grid`.

    Returns
    -------
    pd.Series indexed by ``household_id`` with dtype ``float64``.
    NaN for unmatched/suppressed/invalid cells.
    """
    import geopandas as gpd
    from shapely.geometry import box

    # Reproject home points from EPSG:25832 to EPSG:3857 for spatial join.
    homes = homes_gdf[["household_id", "geometry"]].copy()
    homes = homes.to_crs("EPSG:3857")

    # Build grid cell polygons (box) from bounds.
    if grid_df.empty:
        logger.warning(
            "[vehicles.household] grid_ev_share_for_homes: empty grid DataFrame; "
            "all %d households will get NaN ev_share (fallback to Gemeinde tilt).",
            len(homes),
        )
        return pd.Series(np.nan, index=homes_gdf["household_id"], dtype=float,
                         name="ev_share")

    # Mark suppressed / NaN rows so we can assign NaN after the join.
    grid = grid_df.copy()
    grid["_ev_share_effective"] = grid.apply(
        lambda r: np.nan if (r["suppressed"] or not np.isfinite(r.get("ev_share", np.nan)))
        else float(r["ev_share"]),
        axis=1,
    )
    cell_geoms = [
        box(row["minx"], row["miny"], row["maxx"], row["maxy"])
        for _, row in grid.iterrows()
    ]
    gdf_cells = gpd.GeoDataFrame(
        grid[["cell_id", "_ev_share_effective"]].copy(),
        geometry=cell_geoms,
        crs="EPSG:3857",
    )

    # Spatial join: each home point -> containing cell.
    joined = gpd.sjoin(
        homes.rename(columns={"geometry": "geometry"}),
        gdf_cells,
        how="left",
        predicate="within",
    )

    # Defensive dedup: with predicate="within" a point strictly inside a cell
    # matches exactly one cell, so a well-formed tiling grid yields no duplicates
    # (the real edge case is a boundary/exterior point matching NONE, handled by
    # the left join -> NaN). Keep one row per household as a harmless safeguard
    # against any degenerate overlapping-cell input.
    joined = joined.drop_duplicates(subset=["household_id"], keep="first")

    matched = int(joined["_ev_share_effective"].notna().sum())
    total = len(homes)
    unmatched = total - matched
    (logger.warning if unmatched > total * 0.5 else logger.info)(
        "[vehicles.household] grid_ev_share_for_homes: "
        "matched %d/%d households (%.1f%%); unmatched/suppressed %d (%.1f%%) "
        "-> NaN (fallback to Gemeinde tilt).",
        matched, total, 100.0 * matched / total if total else 0.0,
        unmatched, 100.0 * unmatched / total if total else 0.0,
    )

    result = joined.set_index("household_id")["_ev_share_effective"]
    result.name = "ev_share"
    return result


def gemeinde_grid_mean(df: pd.DataFrame) -> pd.Series:
    """Household-weighted mean ``grid_ev_share`` within each commune.

    For each household in ``df``, returns the mean of ``grid_ev_share`` over
    all households sharing the same ``commune_id``, excluding NaN shares.
    When all shares in a commune are NaN the mean is NaN.

    Because every household in the same commune gets the SAME mean, the ratio
    ``grid_ev_share / gemeinde_grid_mean`` averages to ~1 within a commune
    (household-weighted). The mean electric share of the commune still falls
    where its cells differ much
    (:meth:`~braunschweig.synthesis.vehicles.fleet_sampling_de.PowertrainModel._apply_grid_tilt`);
    ``fleet_district_shares_after_place_factors_enabled`` restores the one of the district.

    Parameters
    ----------
    df:
        DataFrame with at least ``household_id``, ``commune_id`` and
        ``grid_ev_share`` columns.

    Returns
    -------
    pd.Series indexed by ``household_id``.
    """
    # nanmean: NaN shares are excluded (skipna=True is the pandas default).
    # Use a reset-index copy so the transform index matches the household_id
    # assignment and there are no alignment surprises with non-default indices.
    work = df[["household_id", "commune_id", "grid_ev_share"]].reset_index(drop=True)
    commune_mean = (
        work.groupby("commune_id")["grid_ev_share"]
        .transform("mean")  # default skipna=True -> NaN-excluded mean per commune
    )
    result = pd.Series(
        commune_mean.values,
        index=work["household_id"],
        name="gemeinde_grid_mean",
        dtype=float,
    )
    return result


def _without_grid_factor_in_company_fleet_cities(df_cars: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    """Take the grid factor from the cars at home in Braunschweig and Wolfsburg; returns the cars and their count per district.

    ASSUMPTION (#913): the pattern of the cells of these two cities is that of their company sites and not of the homes. Their
    registrations are dominated by company fleets (ADR-0290), and the grid counts all registrations, without a split by holder.

    Both grid values become ``None``, which asks the sampler for no grid factor. ``NaN`` would count these cars as a fallback
    of the factor (:meth:`~braunschweig.synthesis.vehicles.fleet_sampling_de.PowertrainModel._apply_grid_tilt`). The means of
    the municipalities are formed before, so no other district changes.
    """
    skipped = df_cars["kreis_ags5"].isin(fleet_tables.COMPANY_FLEET_CITIES)
    grid = {column: df_cars[column].astype(object).where(~skipped, None) for column in ("grid_ev_share", "gemeinde_grid_mean")}
    counts = df_cars.loc[skipped, "kreis_ags5"].value_counts()
    logger.info(
        "[vehicles.household] 5 km grid factor not applied to %d of %d cars, whose home is in a city of company fleets (%s); "
        "they count neither as primary nor as fallback of the factor.", int(skipped.sum()), len(df_cars), counts.to_dict())
    return df_cars.assign(**grid), {district: int(cars) for district, cars in counts.items()}


# --------------------------------------------------------------------------- #
# synpp stage: vehicles_method == "household"
# --------------------------------------------------------------------------- #
#: Allowed values for the electric-share calibration mode (``fleet_electric_calibration``).
#: ``"kreis_mix_gemeinde_grid_bev_tilt"`` (default) adds a per-household
#: sub-communal 5 km grid tilt on top of the Gemeinde tilt; the grid CSV
#: ``kba_ev_grid.csv`` must be present.  When the CSV is absent the mode falls
#: back to Gemeinde-only (logged).  ``"kreis_mix_gemeinde_bev_tilt"`` is the
#: legacy Gemeinde-only mode (no grid CSV needed).
FLEET_ELECTRIC_CALIBRATIONS = (
    "kreis_mix_gemeinde_bev_tilt",
    "kreis_mix_gemeinde_grid_bev_tilt",
)


def _residential_context(cars, sampled):
    """Housing class of each car's household for the parking and charging distributions: ``building_type_3class``.

    Always the MiD ``haustyp`` class, which codes the settlement surroundings, also in a run whose homes are placed
    by a drawn own building (``home_cell.household_type_column``, issue #927): the MiD tables this class is
    looked up in are split by ``haustyp``, so the surroundings are the matching class. Never a building census.
    """
    column = "building_type_3class"
    if column not in sampled:
        logger.info("[vehicles.household] No housing class on this population. "
                    "Using the parking distributions without a housing split.")
        return pd.Series(index=cars.index, dtype=object)
    homes = sampled[["household_id", column]].drop_duplicates()
    if homes["household_id"].duplicated().any():
        raise ValueError("Inconsistent building_type_3class within a sampled household")
    return cars["household_id"].map(homes.set_index("household_id")[column])


def _configure_holder_first(context):
    """Read the switches of the draw of the holder before the car, check what they need and request the register.

    Raises ``ValueError`` with both keys for a missing requirement, never falls back to the holder after the car.
    """
    active = context.config("fleet_holder_first_enabled", True)
    site_marques = context.config("fleet_site_marques_enabled", True)
    share = context.config("fleet_site_marque_share", 1.0)
    if not context.config("fleet_model_enabled", True):
        return
    if not active:
        if site_marques:
            raise ValueError("fleet_site_marques_enabled needs fleet_holder_first_enabled: true. "
                             "Set fleet_site_marques_enabled: false as well.")
        return
    for key, (default, needed) in HOLDER_FIRST_NEEDS.items():
        if bool(context.config(key, default)) != needed:
            raise ValueError(f"fleet_holder_first_enabled needs {key}: {str(needed).lower()}. Change it, or set "
                             "fleet_holder_first_enabled and fleet_site_marques_enabled to false.")
    if site_marques and not 0 < share <= 1:
        raise ValueError(f"fleet_site_marque_share is {share}, expected a value in (0, 1]")
    context.stage(REGISTER_STAGE)


def _draw_holders(df_cars, df_persons, register, data_path, random_seed, marque_share):
    """Holder and owner of every car slot before the car is drawn (#910).

    ``df_cars`` has ``car_slot``, ``ags8`` and today's owners. ``marque_share`` is ``None`` without the marques of the work
    sites. Returns the cars with ``holder_type``, ``holder_source_level`` and, with a share, ``marque_group``, the marques
    per group for ``sample_fleet`` (else ``None``), and the counts for the report of the stage.
    """
    rule = holder_first.read_rule(data_path)
    _, mid_holders, regional = holder.read_tables(data_path)
    covered = df_cars["ags8"].astype(str).isin(holder.coverage(regional).index)
    report = {}
    person_class, group, report["work_groups"] = holder_first.work_classes(df_persons, register, rule)
    df_cars, report["draw"] = holder_first.draw_holders(
        df_cars, group, rule, covered, holder.national_other_share(mid_holders), random_seed)
    df_cars, report["owners"] = holder_first.assign_company_car_owners(
        df_cars, df_persons, person_class, rule, random_seed)
    marques_of = None
    if marque_share is not None:
        df_cars["marque_group"], marques_of, report["marques"] = holder_first.marque_groups(
            df_cars, register, fleet_tables.load_site_marques(data_path), marque_share, random_seed)
    return df_cars, marques_of, report


def _owner_main_car(df_vehicles, fleet_is_main=None):
    """Whether a car is the one its owner drives, and the counts for the report.

    The plans have one car per person. An owner of several cars drives the first company car, else the first car, in the
    order of the frame, which is the one of the car slots. A routing car is the only car of its person.

    ``fleet_is_main``: the choice of :func:`_match_cars` for the cars of the fleet, which stand before the routing cars.
    """
    company = df_vehicles["holder_type"].eq("company").to_numpy(dtype=bool)
    if fleet_is_main is None:
        company_first = np.argsort(~company, kind="stable")
        is_main = np.empty(len(df_vehicles), dtype=bool)
        is_main[company_first] = ~df_vehicles["owner_id"].iloc[company_first].duplicated().to_numpy()
    else:
        is_main = np.ones(len(df_vehicles), dtype=bool)
        is_main[:len(fleet_is_main)] = fleet_is_main
    counts = {"owners_of_several_cars": int(df_vehicles.loc[~is_main, "owner_id"].nunique()),
              "cars_not_driven": int((~is_main).sum()), "company_cars_not_driven": int((company & ~is_main).sum())}
    logger.info("[vehicles.household] main cars of %d owners: %s", int(is_main.sum()), counts)
    return is_main, counts


def _compare_holders(df_spec, data_path):
    """The registration and the company cars per household of the drawn holders against both surveys, for the report."""
    metadata, _, regional = holder.read_tables(data_path)
    cars = df_spec.reset_index(drop=True)
    area = holder.coverage(regional)["area"].reindex(cars["ags8"].astype(str)).reset_index(drop=True)
    holders = cars["holder_type"].to_numpy()
    summary = {"registration": holder.registration_exposure(holders, area, regional),
               "company_counts": holder.company_counts(cars, holders, area.notna(), metadata, regional)}
    logger.info("[vehicles.household] holders against the surveys: %s", summary)
    return summary


def _configure_car_matching(context):
    """Read the switches of the exchange of finished cars, check what it needs and request the stages of the day.

    Raises ``ValueError`` with both keys for a missing requirement, never falls back to the cars as drawn.
    """
    active = context.config("fleet_car_matching_enabled", True)
    rounds = context.config("fleet_car_matching_rounds", 40)
    if not active or not context.config("fleet_model_enabled", True):
        return
    for key, (default, needed) in CAR_MATCHING_NEEDS.items():
        if bool(context.config(key, default)) != needed:
            raise ValueError(f"fleet_car_matching_enabled needs {key}: {str(needed).lower()}. Change it, or set "
                             "fleet_car_matching_enabled to false.")
    if isinstance(rounds, bool) or not isinstance(rounds, int) or rounds < 1:
        raise ValueError(f"fleet_car_matching_rounds is {rounds!r}, expected a whole number from 1")
    for stage in (LOCATIONS_STAGE, FINAL_TRIPS_STAGE, REPORTED_TRIPS_STAGE, "synthesis.population.sampled"):
        context.stage(stage)


def _place_traits(places, is_main, days, df_persons, building_type):
    """The traits of each place for the exchange, and how many owners have no distance.

    ``places`` has one row per car with ``household_id`` and ``owner_id``; ``days`` is the frame of
    :func:`day_distance.person_days`. The day of a car is the one of its owner; a car its owner does not drive has none.
    Without a distance of the owner (NaN or no row) the day counts as ``none``, which is the fallback logged here.
    """
    of_owner = days.reindex(places["owner_id"])
    km = of_owner["day_km"].to_numpy(dtype=float)
    missing = np.isnan(km)
    house = building_type.map(car_matching.HOUSE_OF_BUILDING_TYPE)
    members = df_persons.groupby("household_id").size().reindex(places["household_id"]).to_numpy()
    cars = places.groupby("household_id")["household_id"].transform("size").to_numpy()
    traits = pd.DataFrame({
        "day": car_matching.day_codes(np.where(is_main & ~missing, km, 0.0),
                                      of_owner["works"].eq(True).to_numpy(dtype=bool)),
        "house": house.fillna("unknown").to_numpy(),
        "persons": np.array(car_matching.PERSONS)[np.minimum(members, len(car_matching.PERSONS)) - 1],
        "cars": np.array(car_matching.CARS)[np.minimum(cars, len(car_matching.CARS)) - 1]}, index=places.index)
    return traits, is_main & missing


def _match_cars(df_spec, df_cars, df_persons, days, sampled, data_path, random_seed, rounds):
    """Give the private cars to the adults with the longest day and let the finished cars change places (#929).

    ``df_spec``: the finished cars; ``df_cars``: the frame before the draw, with the same ``vehicle_id``. What stands in
    ``df_cars`` belongs to the place (household, owner, home, holder) and stays. Every other column of ``df_spec`` was
    added by the draw or a later step, describes the car and moves with it. So a step that adds a column of the place has to
    run after this one, as parking and charging do, or add it before the draw.

    ``sampled``: the population with the kind of house, see :func:`_residential_context`. The cars of a stratum
    (``STRATUM_COLUMNS``; a missing value is a class of its own) change places by the factors of
    :func:`car_matching.read_factors`. Motorhomes stay where they are, but their owner can change like that of any private car.

    Returns the cars sorted by ``household_id`` and ``car_slot``, with ``car_slot`` and new vehicle ids, whether each is
    the main car of its owner, and the counts for the report.
    """
    places = df_cars.sort_values(["household_id", "car_slot"], ignore_index=True)
    row_of = pd.Index(df_spec["vehicle_id"]).get_indexer(places["vehicle_id"])
    if len(df_spec) != len(places) or (row_of < 0).any():
        raise RuntimeError(f"The finished cars are not those before the draw: {len(df_spec)} against {len(places)}, "
                           f"{int((row_of < 0).sum())} without a counterpart")
    cars = df_spec.iloc[row_of].reset_index(drop=True)
    cars["car_slot"] = places["car_slot"]

    owners, owner_report = car_matching.private_owners_by_day(cars, df_persons, days["day_km"])
    is_main = owners["is_main"].to_numpy(dtype=bool)
    another_owner = owners["owner_id"].ne(cars["owner_id"]).to_numpy()
    cars["owner_id"] = owners["owner_id"]
    traits, without_day = _place_traits(cars, is_main, days, df_persons, _residential_context(cars, sampled))

    # Numbers instead of values, because all missing values of a column get the same one.
    strata = pd.DataFrame({column: pd.factorize(places[column].to_numpy())[0] for column in STRATUM_COLUMNS if column in places})
    stratum = strata.groupby(list(strata.columns)).ngroup().to_numpy()

    motorhome = cars["segment"].eq(car_matching.MOTORHOME_SEGMENT).to_numpy(dtype=bool)
    takes_part = np.flatnonzero(~motorhome)
    factors = car_matching.read_factors(data_path)
    rng = np.random.default_rng(np.random.SeedSequence(random_seed, spawn_key=_CAR_MATCHING_SPAWN_KEY))
    place, exchange_report = car_matching.exchange(
        car_matching.car_codes(cars.iloc[takes_part]), traits.iloc[takes_part], stratum[takes_part], factors, rng,
        rounds=rounds)
    source = np.arange(len(cars))
    source[takes_part] = takes_part[place]
    for column in cars.columns.difference(places.columns, sort=False):
        cars[column] = cars[column].array.take(source)

    traits, main_cars = traits.iloc[takes_part], is_main[takes_part]
    n_without_day = int(without_day[takes_part].sum())
    counts = {name: {label: int(number) for label, number in traits[name].value_counts().reindex(labels, fill_value=0).items()}
              for name, labels in (("day", car_matching.DAYS), ("house", car_matching.HOUSES))}
    log_fallback_rate(logger, "vehicles.household.car_matching.day", n_without_day, int(main_cars.sum()),
                      what="main cars whose owner has no distance of the day count as cars without a trip")
    log_fallback_rate(logger, "vehicles.household.car_matching.house", counts["house"]["unknown"], len(takes_part),
                      what="cars at a home without one of the two known kinds of house")
    log_fallback_rate(logger, "vehicles.household.car_matching.stratum", exchange_report["alone_in_stratum"], len(takes_part),
                      what="cars alone in their stratum have no partner and stay where they were drawn")
    stratum_sizes = np.unique(stratum[takes_part], return_counts=True)[1]
    in_small_strata = int(stratum_sizes[stratum_sizes < SMALL_STRATUM_CARS].sum())
    report = {"strength": factors.strength, "rounds": rounds, "stratum_columns": list(strata.columns),
              "strata": len(stratum_sizes), "motorhomes_left_out": int(motorhome.sum()),
              "motorhomes_with_another_owner": int((another_owner & motorhome).sum()),
              "cars_in_small_strata": {"strata_under_cars": SMALL_STRATUM_CARS, "cars": in_small_strata,
                                       "share": in_small_strata / len(takes_part) if len(takes_part) else 0.0},
              "person_days": days.attrs["report"], "owners": owner_report, "exchange": exchange_report,
              "day_of_the_main_car": {"main_cars": int(main_cars.sum()), "without_a_distance": n_without_day},
              "cars_by_day": counts["day"], "cars_by_house": counts["house"]}
    logger.info("[vehicles.household] exchange of finished cars: %s", report)
    return assign_vehicle_ids(cars), is_main, report


def _draw_home_parking(context, df_spec, data_path, random_seed):
    """Parking and charging at home for the cars with ``car_slot``; returns them and the counts for the report."""
    report = {}
    df_spec["building_type_3class"] = _residential_context(df_spec, context.stage("synthesis.population.sampled"))
    df_spec = residential_parking.apply_home_parking(
        df_spec, data_path, random_seed, report=report,
        regional_targets=context.config("fleet_regional_parking_charging_enabled"),
        district_targets=context.config("fleet_district_parking_enabled"),
        socket_unknown=context.config("fleet_socket_location_unknown_enabled"))
    return df_spec, report


def configure(context):
    context.stage("synthesis.population.enriched")
    context.stage("synthesis.population.spatial.home.zones")
    context.stage("braunschweig.data.bbsr.regiostar")
    # T9b: home locations (with geometry) are needed to assign each household
    # to its 5 km EV grid cell.  The stage is always declared in configure so
    # the synpp cache key includes it; whether it is actually USED at runtime
    # depends on the ``fleet_electric_calibration`` mode and grid CSV availability.
    context.stage("synthesis.population.spatial.home.locations")
    context.config("data_path")
    context.config("random_seed")
    context.config("hbefa_segment_size_map", None)
    # Fleet model switches (Task F7). All flag-gated with the spec defaults; with
    # the German fleet disabled the stage reproduces the legacy one-car-per-person
    # default_car fleet byte-identically (OFF-equivalence).
    model_enabled = context.config("fleet_model_enabled", True)
    context.config("fleet_holder_enabled", True)
    context.config("fleet_area_age_enabled", True)
    context.config("fleet_power_conditioning_enabled", True)
    context.config("fleet_variant_age_power_enabled", True)
    context.config("fleet_model_age_matching_enabled", True)
    context.config("fleet_adac_catalogue_enabled", True)
    context.config("fleet_kba_emissions_enabled", True)
    context.config("fleet_euro_cross_age_enabled", True)
    context.config("fleet_euro_variant_exchange_enabled", True)
    context.config("fleet_joint_age_power_euro_enabled", True)
    context.config("fleet_hbefa_detail_enabled", True)
    context.config("fleet_power_age_margins_enabled", True)
    context.config("fleet_regional_power_enabled", True)
    context.config("fleet_strict_engine_matching_enabled", True)
    parking = context.config("fleet_home_parking_charging_enabled", True)
    context.config("fleet_regional_parking_charging_enabled", True)
    context.config("fleet_district_parking_enabled", True)
    context.config("fleet_socket_location_unknown_enabled", True)
    if model_enabled and parking:
        context.stage("synthesis.population.sampled")
    context.config("fleet_model_brands", True)
    # Additive HSN/TSN engine attributes (power kW/PS, displacement ccm, a
    # representative HSN/TSN and the dominant fuel) matched onto every vehicle by
    # brand + model family. Default True. OFF -> the five engine columns are
    # absent and the writer emits no engine attributes (byte-identical). Requires
    # fleet_model_brands (the matcher keys on brand/model); with brands off the
    # attach is skipped.
    context.config("fleet_hsn_tsn_attributes", True)
    # Task 9: end-to-end consistency_v2 flag. When True (default) the v2 path in
    # sample_fleet is active (sonstige redistribution + model-feasible powertrain
    # mask + per-Kreis electric rake). When False the legacy path is used, which
    # is byte-identical to the pre-plan output for every existing column.
    context.config("fleet_consistency_v2", True)
    context.config("fleet_kba_bev_only_enabled", True)
    # ADR-0290: draw drive type and Euro class from the mix of household cars per Kreis
    # (private cars plus the company cars households use) and tilt the electric share by the
    # private cars per Gemeinde. False -> the mix of all registered cars, company fleets
    # included (byte-identical to the fleet before the switch).
    context.config("fleet_household_margins_enabled", True)
    # ADR-0291: draw the drive type from the shares of the place and the household first, then the
    # model series from the national stock of its segment and drive type. False -> the series first,
    # which then restricts the drive type (byte-identical to the fleet before the switch). Only
    # active with fleet_consistency_v2 and fleet_model_brands.
    context.config("fleet_powertrain_first_enabled", True)
    # ADR-0299: the Euro class and the part of Euro 6 follow the registration years of a car, and petrol and diesel types
    # without a KBA emission code have the classes of their years. False -> a class is only excluded if it came after the
    # oldest year of the age band (byte-identical to the fleet before the switch).
    context.config("fleet_euro_by_registration_year_enabled", True)
    # ADR-0300: ages, model series, power classes and vehicle types stay near the cars registered in Germany; the ratio
    # bounds how far the survey and the Euro classes lift a share. False -> no bound (byte-identical to the fleet before
    # the switch). Only active with fleet_consistency_v2 and fleet_model_brands. The cars without a KBA segment stay a group
    # of their own only with fleet_powertrain_first_enabled and fleet_strict_engine_matching_enabled, whose engine step knows
    # their types. An unusable ratio stops the build of the stage graph.
    registered_proportions.limit_or_none(
        context.config("fleet_registered_proportions_enabled", True),
        context.config("fleet_registered_proportions_max_ratio", registered_proportions.DEFAULT_MAX_RATIO))
    # #910: draw the holder of a car from employment, workplace, status and home before the car, give company cars to the
    # workers of the household and draw private and company cars from tables of their own. False -> the holder follows from
    # the finished car (byte-identical to the fleet before the switch). fleet_site_marques_enabled gives company cars of
    # owners at a listed work site a marque of that site; fleet_site_marque_share, in (0, 1], is the share that gets one.
    _configure_holder_first(context)
    # #929: give the private cars to the adults with the longest day and let finished cars change places between comparable
    # households; fleet_car_matching_rounds is the number of offers per car. False -> owners and cars as drawn
    # (byte-identical to the fleet before the switch).
    _configure_car_matching(context)
    # #913: the rake of the draw aims at the district's own drive type shares, so the factors of the municipality and of the
    # 5 km grid cell only move electric cars between the places of a district. False -> it aims at the mean of the shares
    # with both factors, which loses electric cars where the cells differ much (byte-identical to the fleet before the
    # switch). Only active with fleet_powertrain_first_enabled, fleet_consistency_v2 and fleet_model_brands.
    context.config("fleet_district_shares_after_place_factors_enabled", True)
    # Task 4 (Plan-2): income->age tilt flag. When True (default) the v2 path
    # applies the economic_status -> age gradient (Feature B); False -> no tilt,
    # byte-identical to pre-Feature-B. Only active when consistency_v2 is also
    # True (the tilt lives inside the v2 block of sample_fleet).
    context.config("fleet_age_income_coupling", True)
    # Task B2: EV-income tilt flag. When True (default) the v2 path applies
    # f_pt(status) = clip(P(pt|status)/P(pt|all), 0.2, 5.0), pt in {bev, phev},
    # from the committed MiD 2023 powertrain-by-economic-status table -- a
    # within-Kreis redistribution toward higher-status households that leaves
    # the per-Kreis electric AGGREGATE (Task 7 rake target) unchanged. False,
    # or an absent mid2023_antrieb_by_status.csv (server-generated, not always
    # present locally), disables the tilt (byte-identical). Only active when
    # consistency_v2 is also True (the tilt lives inside the v2 block of
    # sample_fleet).
    context.config("fleet_ev_income_tilt", True)
    # Task B5: Euro-6 substage (6ab/6d-temp/6d) conditional draw flag. When
    # True (default) the v2 path refines a combustion vehicle's headline
    # "euro6" draw into one of the three real Euro-6 substages via the
    # per-Kreis / national FZ 27.4 fallback chain (see
    # fleet_sampling_de.Euro6SubstageModel). False, consistency_v2=False, or
    # absent substage CSVs (server-generated, not always present locally)
    # leave the plain "euro6" label (byte-identical).
    context.config("fleet_euro6_substage", True)
    # Issue #315: wohnmobile holder-age tilt flag. When True (default) AND
    # consistency_v2 is True, sample_fleet tilts the segment pmf's wohnmobile
    # mass by the assigned owner's age class against the KBA 2025-04-01
    # holder-age reference (kba_wohnmobile_holder_age.csv), with a global
    # calibration scalar keeping the expected national wohnmobile share exact
    # (ADR-0093). False keeps the untilted pmf (byte-identical; the tilt
    # consumes no RNG). The reference CSV is COMMITTED, so with the flag ON its
    # absence raises instead of silently disabling the feature.
    context.config("fleet_wohnmobile_age_tilt", True)
    # Issue #317: per-Gemeinde BEV-vs-PHEV composition tilt. When True (default)
    # the Gemeinde electric tilt no longer scales both electric powertrains by
    # ONE combined factor (the only option while the 2026 per-Gemeinde source
    # publishes no split, ADR-0086): the FZ 27.17 per-Gemeinde BEV:PHEV ratio
    # supplies the STRUCTURE while the combined share keeps supplying the LEVEL
    # (ADR-0125). The composition is rescaled so a Gemeinde's electric TOTAL is
    # untouched, and Gemeinden without a usable ratio keep factor 1.0 (counted
    # and logged). False restores the pre-#317 behaviour byte-identically. No effect
    # with fleet_household_margins_enabled, where BEV and PHEV have their own factor.
    context.config("fleet_gemeinde_bev_composition_tilt", True)
    # T9b: default is the new grid-tilt mode; falls back gracefully to Gemeinde-
    # only when kba_ev_grid.csv is absent.  The legacy Gemeinde-only mode
    # ("kreis_mix_gemeinde_bev_tilt") remains supported for explicit rollback.
    context.config("fleet_electric_calibration",
                   "kreis_mix_gemeinde_grid_bev_tilt")
    # #913: no factor of the 5 km grid for homes in Braunschweig and Wolfsburg. ASSUMPTION: their registrations describe
    # company fleets (ADR-0290), and the grid counts all registrations without a split by holder. False -> the factor applies
    # there, too (byte-identical to the fleet before the switch). Only active with the grid factor itself.
    context.config("fleet_grid_tilt_skips_company_fleet_cities_enabled", True)
    # Optional override for the KBA derived-CSV directory. Default None -> the
    # readers (braunschweig.data.kba.fleet_tables) resolve the tables under
    # ``data_path``; the key is registered so an explicit override invalidates the
    # synpp cache and is documented in one place.
    context.config("kba_fleet_paths", None)


def validate(context):
    """Hash the consumed empirical inputs, including local replacements in the same path."""
    tables = []
    local_inputs = []
    model_enabled = context.config("fleet_model_enabled")
    if model_enabled:
        if context.config("fleet_holder_enabled"):
            tables.extend(holder.HOLDER_FILES)
        if context.config("fleet_holder_first_enabled"):
            tables.append(holder_first.RULE_FILE)
        if context.config("fleet_car_matching_enabled"):
            tables.append(car_matching.FACTORS_FILE)
        if context.config("fleet_area_age_enabled") and context.config("fleet_consistency_v2"):
            tables.append(age_assignment.TABLE)
        if context.config("fleet_hsn_tsn_attributes") and context.config("fleet_model_brands"):
            if context.config("fleet_strict_engine_matching_enabled"):
                tables.append(power.PLUG_IN_POWER_FILE)
                if context.config("fleet_powertrain_first_enabled") and context.config("fleet_consistency_v2"):
                    tables.extend([catalogue_additions.TABLE, catalogue_additions.DISPLACEMENT_TABLE,
                                   fleet_tables.VEHICLE_TYPES_TABLE, fleet_tables.AGE_FUEL_TABLE])
            if context.config("fleet_power_conditioning_enabled"):
                local_inputs.append(power.POWER_TARGETS_RELATIVE_PATH.name)
                if (context.config("fleet_strict_engine_matching_enabled")
                        and context.config("fleet_variant_age_power_enabled")):
                    if context.config("fleet_model_age_matching_enabled"):
                        local_inputs.append(variant_power.MODEL_TABLE)
                        tables.append(power.PLUG_IN_SUPPLEMENT)
                        if context.config("fleet_adac_catalogue_enabled"):
                            local_inputs.append(adac.TABLE)
                        if context.config("fleet_consistency_v2") and context.config("fleet_kba_emissions_enabled"):
                            local_inputs.append(vehicle_emissions.TABLE)
                            if context.config("fleet_powertrain_first_enabled"):
                                local_inputs.append(vehicle_type_codes.TABLE)
                    else:
                        local_inputs.append(variant_power.TABLE)
                if context.config("fleet_regional_power_enabled"):
                    tables.append(power.REGIONAL_POWER_FILE)
        if context.config("fleet_home_parking_charging_enabled"):
            tables.extend(residential_parking.PARKING_FILES)
            if context.config("fleet_regional_parking_charging_enabled"):
                tables.append(residential_parking.REGIONAL_FILE)
                if context.config("fleet_district_parking_enabled"):
                    tables.append(residential_parking.DISTRICT_FILE)
    token = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    if model_enabled:
        override = context.config("kba_fleet_paths")
        root = Path(override if override is not None else context.config("data_path"))
        derived = root / fleet_tables.KBA_SUBDIR
        consistent = context.config("fleet_consistency_v2") and context.config("fleet_model_brands")
        paths = fleet_tables.draw_paths(
            root, household_margins=context.config("fleet_household_margins_enabled"),
            powertrain_first=consistent and context.config("fleet_powertrain_first_enabled"),
            registered_ages=consistent and context.config("fleet_registered_proportions_enabled"),
            holder_first=context.config("fleet_holder_first_enabled"))
        if context.config("fleet_holder_first_enabled"):
            holder_first.read_rule(root)  # a missing one names the script that writes it
            if context.config("fleet_site_marques_enabled"):
                paths.update(fleet_tables.existing_paths(root, [fleet_tables.SITE_MARQUES_TABLE]))
        if context.config("fleet_car_matching_enabled"):
            car_matching.read_factors(root)  # an unusable or missing file names itself and the script that writes it
        if fleet_tables.VEHICLE_TYPES_TABLE in tables:  # a missing one names the script that writes it
            fleet_tables.existing_paths(root, [fleet_tables.VEHICLE_TYPES_TABLE])
        if (context.config("fleet_electric_calibration") == "kreis_mix_gemeinde_grid_bev_tilt"
                and (derived / fleet_tables.EV_GRID_TABLE).exists()):
            tables.append(fleet_tables.EV_GRID_TABLE)
        paths.update({name: derived / name for name in tables})
        # Git may convert line endings on checkout. Local builds retain byte identity.
        token["fleet_inputs"] = {
            name: synpp_tokens.text_file_sha256(path) for name, path in paths.items()
        } | {
            name: synpp_tokens.input_file_sha256(derived / name, name) for name in local_inputs
        }
        # Only strict matching requires the type catalogue; the other settings use it where it exists.
        catalogue = root / hsn_tsn.HSN_TSN_RELATIVE_PATH
        if power.PLUG_IN_POWER_FILE in tables or catalogue.exists():
            token["fleet_inputs"][catalogue.name] = synpp_tokens.input_file_sha256(catalogue, catalogue.name)
    return token


def execute(context):
    df_persons = context.stage("synthesis.population.enriched")
    df_homes = context.stage("synthesis.population.spatial.home.zones")
    df_regiostar = context.stage("braunschweig.data.bbsr.regiostar")

    # All defaults are registered in configure(); the execute context's config()
    # takes the key alone (see tests/test_execute_context_config_contract.py).
    data_path = context.config("data_path")
    random_seed = context.config("random_seed")
    size_map = context.config("hbefa_segment_size_map")
    fleet_model_enabled = bool(context.config("fleet_model_enabled"))
    model_brands = bool(context.config("fleet_model_brands"))
    hsn_tsn_attributes = bool(context.config("fleet_hsn_tsn_attributes"))
    consistency_v2 = bool(context.config("fleet_consistency_v2"))
    age_income_coupling = bool(context.config("fleet_age_income_coupling"))
    ev_income_tilt = bool(context.config("fleet_ev_income_tilt"))
    euro6_substage = bool(context.config("fleet_euro6_substage"))
    wohnmobile_age_tilt = bool(context.config("fleet_wohnmobile_age_tilt"))
    gemeinde_bev_composition_tilt = bool(
        context.config("fleet_gemeinde_bev_composition_tilt"))
    electric_calibration = context.config("fleet_electric_calibration")
    # Optional explicit KBA derived-CSV directory; default None -> use data_path.
    kba_fleet_paths = context.config("kba_fleet_paths")
    fleet_data_path = kba_fleet_paths if kba_fleet_paths is not None else data_path

    # OFF switch: the German fleet model disabled -> emit the legacy
    # one-car-per-person default_car fleet (byte-identical to
    # synthesis.vehicles.cars.default), so a single config flag turns the whole
    # fleet feature off even while vehicles_method stays "household".
    if not fleet_model_enabled:
        logger.info(
            "[vehicles.household] fleet_model_enabled=False -> legacy "
            "one-car-per-person default_car fleet (OFF).")
        return _legacy_default_fleet(df_persons)

    if electric_calibration not in FLEET_ELECTRIC_CALIBRATIONS:
        raise ValueError(
            f"unknown fleet_electric_calibration '{electric_calibration}' "
            f"(supported: {FLEET_ELECTRIC_CALIBRATIONS})"
        )

    euro_by_registration_year = bool(context.config("fleet_euro_by_registration_year_enabled"))
    max_ratio = registered_proportions.limit_or_none(
        context.config("fleet_registered_proportions_enabled"), context.config("fleet_registered_proportions_max_ratio"))
    if max_ratio is not None and not (consistency_v2 and model_brands):
        logger.info("[vehicles.household] fleet_registered_proportions_enabled has no effect: the draw keeps the limit only "
                    "with fleet_consistency_v2 and fleet_model_brands, so the engine step has none either.")
        max_ratio = None
    draw_holder = context.config("fleet_holder_enabled")
    draw_parking = context.config("fleet_home_parking_charging_enabled")
    draw_holder_first = context.config("fleet_holder_first_enabled")
    match_cars = context.config("fleet_car_matching_enabled")
    df_cars = build_household_car_frame(df_persons, df_homes, df_regiostar,
                                        include_ags=draw_holder)
    if draw_holder or draw_parking:
        df_cars["car_slot"] = df_cars.groupby("household_id", sort=False).cumcount()
    if draw_holder_first:
        df_cars, marques_of, holder_first_report = _draw_holders(
            df_cars, df_persons, context.stage(REGISTER_STAGE)["register"], fleet_data_path, random_seed,
            context.config("fleet_site_marque_share") if context.config("fleet_site_marques_enabled") else None)
    df_cars = assign_vehicle_ids(df_cars)

    report = {}
    # T9b: grid EV tilt -- attach per-household grid_ev_share + gemeinde_grid_mean
    # columns when the grid-tilt mode is requested and the grid CSV is available.
    # On ANY of {grid CSV absent, home.locations unavailable, empty join}: do NOT
    # add the columns and fall back to Gemeinde-only tilt (no-silent-fallback rule).
    if electric_calibration == "kreis_mix_gemeinde_grid_bev_tilt":
        _grid_cols_added = False
        _grid_failure_logged = False
        try:
            from braunschweig.data.kba import fleet_tables as ft
            grid_df = ft.load_ev_grid(fleet_data_path)
            # Home locations stage provides per-household geometry (EPSG:25832)
            # + commune_id.
            df_home_locs = context.stage(
                "synthesis.population.spatial.home.locations")
            # The home locations frame has household_id + commune_id + geometry.
            # Build the per-household grid ev_share via spatial join.
            ev_series = grid_ev_share_for_homes(df_home_locs, grid_df)
            # Attach grid_ev_share to df_cars (join on household_id).
            df_cars = df_cars.join(
                ev_series.rename("grid_ev_share"), on="household_id", how="left")
            # Attach commune_id for the Gemeinde mean computation.
            commune_map = (
                df_home_locs[["household_id", "commune_id"]]
                .drop_duplicates("household_id")
                .set_index("household_id")["commune_id"]
            )
            df_cars["_commune_id_grid"] = df_cars["household_id"].map(commune_map)
            # Compute per-Gemeinde household-weighted mean of grid_ev_share.
            # We need the mean indexed by household_id over the car frame (one row
            # per car, multiple cars per household).  Build a household-level
            # helper frame first so each household contributes exactly once to
            # the mean, then broadcast back.
            hh_grid = (
                df_cars[["household_id", "_commune_id_grid", "grid_ev_share"]]
                .drop_duplicates("household_id")
                .rename(columns={"_commune_id_grid": "commune_id"})
            )
            hh_grid_mean = gemeinde_grid_mean(hh_grid)
            df_cars = df_cars.join(
                hh_grid_mean.rename("gemeinde_grid_mean"),
                on="household_id", how="left",
            )
            df_cars = df_cars.drop(columns=["_commune_id_grid"])
            _grid_cols_added = True
            logger.info(
                "[vehicles.household] fleet_electric_calibration=%s: "
                "grid tilt columns attached (grid_ev_share + gemeinde_grid_mean).",
                electric_calibration,
            )
        except FileNotFoundError:
            # One WARNING per failure: the generic "grid tilt not active" line below
            # is skipped once a specific failure has been logged.
            _grid_failure_logged = True
            logger.warning(
                "[vehicles.household] fleet_electric_calibration=%s: "
                "kba_ev_grid.csv absent -> falling back to Gemeinde-only tilt "
                "(grid tilt not active, no grid columns on df_cars).",
                electric_calibration,
            )
        except Exception as exc:  # noqa: BLE001 -- log (with traceback) and degrade gracefully
            # exc_info=True captures the full traceback so an UNEXPECTED failure
            # here (e.g. a wrong column name, a geopandas/shapely import error, a
            # CRS mismatch) is diagnosable from the run log instead of being
            # silently masked as a graceful fallback (no-silent-fallback rule).
            _grid_failure_logged = True
            logger.warning(
                "[vehicles.household] fleet_electric_calibration=%s: "
                "grid tilt setup failed (%s) -> falling back to Gemeinde-only "
                "tilt (no grid columns on df_cars).",
                electric_calibration, exc, exc_info=True,
            )
        if not _grid_cols_added and not _grid_failure_logged:
            logger.warning(
                "[vehicles.household] grid tilt not active for this run; "
                "Gemeinde-only tilt will be used."
            )
        # Behind the handler above, which would turn a defect here into a fallback.
        if _grid_cols_added and context.config("fleet_grid_tilt_skips_company_fleet_cities_enabled"):
            df_cars, report["grid_factor_not_applied"] = _without_grid_factor_in_company_fleet_cities(df_cars)

    logger.info(
        "[vehicles.household] %d vehicles for %d households (mean %.2f cars/HH "
        "over car-owning households)",
        len(df_cars), df_cars["household_id"].nunique(),
        len(df_cars) / max(df_cars["household_id"].nunique(), 1),
    )

    # Attach the full KBA/HBEFA spec to every household car (F4 chain).
    # Task 3: consistency_v2=True returns a 3-tuple (df_spec, df_types, summary);
    # the legacy path (consistency_v2=False) returns the original 2-tuple.
    draw_settings = dict(
        size_map=size_map, model_brands=model_brands, consistency_v2=consistency_v2,
        kba_bev_only=context.config("fleet_kba_bev_only_enabled"),
        household_margins=bool(context.config("fleet_household_margins_enabled")),
        powertrain_first=bool(context.config("fleet_powertrain_first_enabled")),
        euro_by_registration_year=euro_by_registration_year,
        max_ratio_to_registered=max_ratio,
        keep_unassigned=bool(context.config("fleet_strict_engine_matching_enabled")),
        district_shares_after_place_factors=bool(context.config("fleet_district_shares_after_place_factors_enabled")),
        age_income_coupling=age_income_coupling,
        ev_income_tilt=ev_income_tilt,
        wohnmobile_age_tilt=wohnmobile_age_tilt,
        gemeinde_bev_composition_tilt=gemeinde_bev_composition_tilt,
        euro6_substage=euro6_substage)
    if draw_holder_first:
        df_spec, df_vehicle_types = holder_first.sample_per_holder(
            df_cars, fleet_data_path, random_seed, marques_of, holder_first_report, log_label="vehicles.household",
            population_label="residents", **draw_settings)
        report["holder_first"] = holder_first_report
    else:
        _fleet_result = fleet.sample_fleet(
            df_cars, fleet_data_path, random_seed=random_seed, report=report, population_label="residents", **draw_settings)
        if len(_fleet_result) == 3:
            df_spec, df_vehicle_types, _ = _fleet_result
        else:
            df_spec, df_vehicle_types = _fleet_result
    # The grid-tilt and wohnmobile-tilt inputs (grid_ev_share,
    # gemeinde_grid_mean, owner_age) were consumed during the powertrain draw
    # inside sample_fleet; they are NOT vehicle attributes. Drop them here so
    # they do not leak into df_vehicles / vehicles.csv (and do not receive
    # meaningless median fills on the routing default_car rows in
    # _add_default_cars_for_non_owners). ``errors="ignore"`` keeps this a
    # no-op when a given tilt was inactive (columns absent).
    df_spec = df_spec.drop(columns=["grid_ev_share", "gemeinde_grid_mean",
                                    "owner_age"], errors="ignore")

    # Only the actual stock passes through the survey models. Routing placeholders
    # are appended below, after all household and vehicle decisions.
    report["cars"] = len(df_spec)
    if draw_holder_first:
        report["holder"] = _compare_holders(df_spec, fleet_data_path)
    elif draw_holder:
        df_spec = holder.apply_holder(df_spec, fleet_data_path, random_seed)
        report["holder"] = df_spec.attrs["holder_summary"]
    if context.config("fleet_area_age_enabled") and consistency_v2:
        report["area_age"] = {}
        df_spec = age_assignment.apply_area_age(
            df_spec, fleet_data_path, random_seed, report=report["area_age"])
    if draw_parking and not match_cars:  # else after the exchange
        df_spec, report["home_parking"] = _draw_home_parking(context, df_spec, fleet_data_path, random_seed)
    if draw_holder or draw_parking:
        df_spec = df_spec.drop(columns=["car_slot", "ags8", "building_type_3class"], errors="ignore")

    # Additive HSN/TSN engine attributes (power/displacement/fuel + a
    # representative HSN/TSN), matched by brand + model family. Requires the
    # brand/model columns; skipped (with a logged note) when brands are off so
    # the matcher never keys on empty brand/model strings. The match-tier rates
    # are logged by attach_hsn_tsn (no-silent-fallback rule).
    placeholder_specs = None
    if hsn_tsn_attributes:
        if not model_brands:
            logger.info(
                "[vehicles.household] fleet_hsn_tsn_attributes=True but "
                "fleet_model_brands=False -> brand/model are empty, skipping the "
                "HSN/TSN attach (no engine attributes written).")
        else:
            # Couple keep_tier to whether the consistency-v2 provenance ran.
            # sample_fleet adds ``brand_source`` ONLY in the v2 path, so
            # ``brand_source in df_spec.columns`` is True iff consistency_v2 was
            # active.  The three provenance columns (brand_source,
            # powertrain_feasibility, hsn_tsn_match_tier) must travel together:
            # present on v2, absent on the OFF path so df_vehicles stays
            # byte-identical for existing columns when consistency_v2=False.
            keep_tier = "brand_source" in df_spec.columns
            strict = context.config("fleet_strict_engine_matching_enabled")
            targets = None
            variants = None
            lookup = None
            match_age = False
            catalogue = None
            evidence = None
            root = Path(fleet_data_path) / fleet_tables.KBA_SUBDIR
            # ADR-0295: the drive type no longer depends on the type catalogue, so the engine step needs the types and
            # names the catalogue lacks. The order before keeps the catalogue as scraped (byte-identical).
            additions = None
            if strict and consistency_v2 and context.config("fleet_powertrain_first_enabled"):
                additions = catalogue_additions.read(fleet_data_path, unassigned=max_ratio is not None)
                report["type_catalogue"] = additions.counts
            if context.config("fleet_power_conditioning_enabled"):
                use_variants = strict and context.config("fleet_variant_age_power_enabled")
                match_age = use_variants and context.config("fleet_model_age_matching_enabled")
                targets = power.PowerTargets.from_data_path(
                    fleet_data_path, regional=context.config("fleet_regional_power_enabled"),
                    separate_plug_in_power=strict, separate_hybrid_power=match_age)
                if use_variants:
                    table = variant_power.MODEL_TABLE if match_age else variant_power.TABLE
                    variants = replace(variant_power.VariantTargets.read(
                        root / table, model_age=match_age,
                        age_margins=match_age and context.config("fleet_power_age_margins_enabled")), max_ratio=max_ratio)
                if match_age:
                    codes = (vehicle_emissions.read(root / vehicle_emissions.TABLE)
                             if consistency_v2 and context.config("fleet_kba_emissions_enabled") else None)
                    if additions is not None and codes is not None:
                        additions, variants = additions.with_registrations(
                            codes, variants, vehicle_type_codes.read(root / vehicle_type_codes.TABLE))
                    lookup = hsn_tsn.HsnTsnLookup.from_data_path(
                        fleet_data_path, fuel_codes=variants.fuel_codes, emissions=codes, additions=additions)
                    if context.config("fleet_adac_catalogue_enabled"):
                        catalogue = adac.read(root / adac.TABLE, lookup._variants, variants.periods)
                        variants = replace(variants, adac_years=catalogue.years)
                    if codes is not None:
                        evidence = emission_evidence.Evidence(
                            codes, variants, substages=euro6_substage,
                            catalogue_fuels=lookup.original_fuels if euro_by_registration_year else None)
                    report["model_age"] = {}
                    df_spec = model_age.match_models(
                        df_spec, variants, lookup, random_seed, report=report["model_age"])
                    # The last step that exchanges series between cars.
                    df_spec = df_spec.drop(columns="marque_group", errors="ignore")
            if lookup is None and additions is not None:
                lookup = hsn_tsn.HsnTsnLookup.from_data_path(fleet_data_path, additions=additions)
            report["engines"] = {}
            df_spec = hsn_tsn.attach_hsn_tsn(
                df_spec, data_path=fleet_data_path, random_seed=random_seed, report=report["engines"],
                keep_tier=keep_tier or strict, power_targets=targets, strict_matching=strict,
                variant_targets=variants, lookup=lookup,
                supported_groups=evidence.groups if evidence is not None else None)
            if evidence is not None:
                # The completed regional draw supplies the age and power controls.
                matches = evidence.for_cars(df_spec)
                before = emission_evidence.labels(df_spec)
                cross_age = context.config("fleet_euro_cross_age_enabled")
                move_groups = [m.move_groups for m in matches] if cross_age else None
                report["euro_first_pass"] = {}
                df_spec, df_vehicle_types = emission_assignment.reconcile(
                    df_spec, [m.groups for m in matches], random_seed, size_map=size_map,
                    move_groups=move_groups, report=report, first_pass=report["euro_first_pass"])
                if cross_age and context.config("fleet_euro_variant_exchange_enabled"):
                    # Preserve the numeric routing defaults from the original catalogue draw.
                    placeholder_specs = df_spec[["engine_power_kw", "engine_power_ps", "displacement_ccm"]].copy()
                    report["variant_exchange"] = emission_variants.exchange(
                        df_spec, matches, evidence, lookup, random_seed)
                    if context.config("fleet_joint_age_power_euro_enabled"):
                        report["joint_age_power_euro"] = fleet_joint.assign(
                            df_spec, matches, evidence, lookup, random_seed)
                evidence.audit(df_spec, matches, before, lookup.original_fuels)
                del matches, before
                if context.config("fleet_hbefa_detail_enabled"):
                    hbefa_detail.attach(df_spec)
            if additions is not None:
                additions.label_displacements(df_spec)
            if strict:
                df_spec = power.attach_plug_in_power(
                    df_spec, root / power.PLUG_IN_POWER_FILE, distinguish_hybrids=match_age,
                    supplement=root / power.PLUG_IN_SUPPLEMENT if match_age else None,
                    adac=catalogue)
                if not keep_tier:
                    df_spec = df_spec.drop(columns="hsn_tsn_match_tier")
    df_spec = df_spec.drop(columns="marque_group", errors="ignore")  # still there without the matching of series and ages

    fleet_is_main = None
    if match_cars:
        # The last step on the cars themselves; parking and charging depend on the car that stands at the home afterwards.
        days = day_distance.person_days(context.stage(LOCATIONS_STAGE), context.stage(FINAL_TRIPS_STAGE),
                                        context.stage(REPORTED_TRIPS_STAGE), constants.ROUTED_DETOUR_FACTOR)
        df_spec, fleet_is_main, report["car_matching"] = _match_cars(
            df_spec, df_cars, df_persons, days, context.stage("synthesis.population.sampled"),
            fleet_data_path, random_seed, context.config("fleet_car_matching_rounds"))
        if draw_parking:
            df_spec, report["home_parking"] = _draw_home_parking(context, df_spec, fleet_data_path, random_seed)
        df_spec = df_spec.drop(columns=["car_slot", "building_type_3class"], errors="ignore")

    # The current vehicles writer consumes critair/technology/age/euro per
    # vehicle (synthesis.vehicles.vehicles + matsim.scenario.vehicles). The
    # differentiated writer is Task F6; until then, expose writer-compatible
    # columns derived from the spec so the household frame can be written and
    # concatenated with the passenger frame.
    df_vehicles = _attach_writer_columns(df_spec)

    # Restore eqasim-core per-person car coverage: non-owner members of car-owning
    # households (car_availability "some"/"all") get a routing default_car so any
    # in-loop car-driver choice is routable (see _add_default_cars_for_non_owners).
    df_vehicle_types, df_vehicles = _add_default_cars_for_non_owners(
        df_vehicle_types, df_vehicles, df_persons, placeholder_specs=placeholder_specs)
    if draw_holder_first:
        df_vehicles[OWNER_MAIN_CAR], report["holder_first"]["main_cars"] = _owner_main_car(df_vehicles, fleet_is_main)

    with (Path(context.path()) / "household_report.json").open("w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True, allow_nan=False)
        handle.write("\n")

    return df_vehicle_types, df_vehicles


def _legacy_default_fleet(df_persons: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Reproduce the legacy ``synthesis.vehicles.cars.default`` stage output.

    Returns the exact ``(df_vehicle_types, df_vehicles)`` of the upstream eqasim
    default fleet (one ``default_car`` per person, single ``default_car`` type with
    HBEFA "average" attributes, the four legacy per-vehicle attributes), so that
    ``fleet_model_enabled=False`` yields a byte-identical legacy vehicles file even
    while ``vehicles_method`` stays ``"household"``. Mirrors
    ``synthesis/vehicles/cars/default.py`` field-for-field.
    """
    df_vehicle_types = pd.DataFrame.from_records([{
        "type_id": "default_car", "nb_seats": 4, "length": 5.0, "width": 1.0,
        "pce": 1.0, "mode": "car", "hbefa_cat": "PASSENGER_CAR",
        "hbefa_tech": "average", "hbefa_size": "average", "hbefa_emission": "average",
    }])

    df_vehicles = df_persons[["person_id"]].copy()
    df_vehicles = df_vehicles.rename(columns={"person_id": "owner_id"})
    df_vehicles["mode"] = "car"
    df_vehicles["vehicle_id"] = df_vehicles["owner_id"].astype(str) + ":car"
    df_vehicles["type_id"] = "default_car"
    df_vehicles["critair"] = "Crit'air 1"
    df_vehicles["technology"] = "Gazole"
    df_vehicles["age"] = 0
    df_vehicles["euro"] = 6
    return df_vehicle_types, df_vehicles


def _add_default_cars_for_non_owners(df_vehicle_types, df_vehicles, df_persons, *, placeholder_specs=None):
    """Ensure EVERY person owns a ``car`` vehicle by giving non-owners a default_car.

    eqasim core (``RunInsertVehicles`` / ``synthesis.vehicles.cars.default``) gives every
    person a car vehicle; ``car_availability`` gates the in-loop mode CHOICE, not the
    vehicle's existence. The household fleet assigns a real car only to each household
    car's owner, so non-owner members (``car_availability`` "some"/"all") would own no car
    vehicle -- and MATSim aborts routing ("Could not retrieve vehicle id from person ...
    for mode: car") when the in-loop discrete mode choice assigns them car-driver. This
    restores eqasim-core coverage: each person without a fleet car gets a routing
    ``default_car`` (id "<person_id>:car"). The real HBEFA-typed fleet is untouched, so the
    fleet-composition KPIs (which read the HBEFA types) are unaffected; these default cars
    are exactly what the eqasim base ``synthesis.vehicles.cars.default`` stage emits per
    person. The fallback rate is logged (CLAUDE.md no-silent-fallback).
    """
    owner_ids = set(df_vehicles["owner_id"])
    non_owners = df_persons[~df_persons["person_id"].isin(owner_ids)]
    n_owners = len(owner_ids)
    n_default = len(non_owners)
    logger.info(
        "[vehicles.household] car-vehicle coverage: %d owner(s) with a real fleet car, "
        "%d non-owner(s) get a routing default_car (%.1f%% fleet / %.1f%% default).",
        n_owners, n_default,
        100.0 * n_owners / max(n_owners + n_default, 1),
        100.0 * n_default / max(n_owners + n_default, 1),
    )
    if n_default == 0:
        return df_vehicle_types, df_vehicles
    default_types, default_vehicles = _legacy_default_fleet(non_owners)
    # The routing default_cars carry only the legacy writer columns; the German-fleet
    # / engine columns (brand, model, powertrain, engine_power_kw, ...) would otherwise
    # be NaN after the concat. Fill every such column with an explicit, data-backed value
    # except optional peak power, which stays missing without a source. Legacy numeric engine
    # attributes use the typed-fleet MEDIAN (data-derived, not an invented constant);
    # categorical fleet columns are left EMPTY ("") -- the same "no fleet identity"
    # convention used when fleet_model_brands is off -- rather than a fabricated brand, so
    # these placeholder rows stay distinguishable (their ``type_id`` is ``default_car``)
    # without polluting the brand mix. On the legacy path (fleet_model_enabled=False) the
    # two frames already share columns, so ``extra_cols`` is empty and the concat stays
    # byte-identical.
    extra_cols = [c for c in df_vehicles.columns if c not in default_vehicles.columns]
    for col in extra_cols:
        series = df_vehicles[col]
        if placeholder_specs is not None and col in placeholder_specs:
            series = placeholder_specs[col]
        if col == "peak_power_kw":
            # Routing placeholders have no documented engine variant.
            default_vehicles[col] = np.nan
        elif pd.api.types.is_numeric_dtype(series):
            default_vehicles[col] = float(series.median()) if series.notna().any() else 0.0
        else:
            default_vehicles[col] = ""
    if extra_cols:
        logger.info(
            "[vehicles.household] filled %d placeholder column(s) on %d routing "
            "default_car(s) (numeric=typed-fleet median, categorical=empty): %s",
            len(extra_cols), n_default, ", ".join(sorted(extra_cols)),
        )
    df_vehicles = pd.concat([df_vehicles, default_vehicles], ignore_index=True)
    df_vehicle_types = pd.concat([df_vehicle_types, default_types], ignore_index=True)
    df_vehicle_types = df_vehicle_types.drop_duplicates(subset="type_id").reset_index(drop=True)
    return df_vehicle_types, df_vehicles


def _attach_writer_columns(df_spec: pd.DataFrame) -> pd.DataFrame:
    """Add legacy writer-compatible columns derived from the KBA spec.

    The legacy MATSim vehicles writer needs ``critair`` and ``technology`` per
    vehicle. ``technology`` is the powertrain label and ``critair`` is left empty
    (the German fleet is described by HBEFA attributes on the VehicleType, not by
    the French Crit'air scheme). ``age`` and ``euro`` already come from the spec.
    """
    df = df_spec.copy()
    df["technology"] = df["powertrain"]
    df["critair"] = ""
    df["euro"] = df["euro_class"]
    return df
