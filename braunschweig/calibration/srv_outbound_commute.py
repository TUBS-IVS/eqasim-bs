"""SrV 2023 share of commuters whose workplace lies outside the study region (issue #357, #245).

A measured survey aggregate, not a validation of the model. It is the survey side of the comparison of
the share of commuters who leave the region; the register and the model are read elsewhere.

Definitions
-----------
* Universe: the persons that :func:`braunschweig.calibration.srv_distance_targets.select_person_observations`
  selects for the work purpose, one observation per person with the weight of the selected trip: the first
  home->work trip, else the first work->home trip, among the trips that pass the length rule of the
  selection. Two selections (:data:`SELECTIONS`), see the next section.
* Home Kreis: the first five digits of the household AGS. Home municipality: the household AGS itself.
* A person works OUTSIDE the region when the Kreis of the destination municipality (first five digits of
  ``dest_ags8``) is none of the eight Kreise :data:`~braunschweig.calibration.srv_distance_targets.ZGB_KREISE`.
  Wolfsburg is one of the eight, so a destination in Wolfsburg is inside.
* A person LEAVES THE MUNICIPALITY when the destination municipality differs from the home municipality
  of the household (not from the start AGS of the trip). Everyone who works outside the region leaves
  the municipality.
* Two denominators (:data:`DENOMINATORS`): ``all_commuters`` (every person with a known destination) and
  ``leaving_municipality`` (those of them who leave their municipality). The numerator is the same.

The two selections and the length limit of the survey
-----------------------------------------------------
``gis_valid`` is the selection of the distance targets: a trip needs a VALIDATED routed length
(``GIS_LAENGE_GUELTIG > 0``). The survey validates no routed length above 100 km
(:data:`SURVEY_GIS_LIMIT_KM`): it sets ``GIS_LAENGE_GUELTIG`` to -7 on every trip above that length, and on the
trips it did not route at all. So ``gis_valid`` holds, in effect, only the persons whose selected trip is
shorter than 100 km, and the cap of 300 km of the distance targets excludes nobody in it. Commuters who work
far away, among them many who work outside the region, are missing from it: ``gis_valid`` is biased LOW for
the share outside the region. :func:`survey_length_limit` and :func:`beyond_limit_summary` count the trips and
persons concerned on a delivery.

``any_length`` ignores the length, because only the destination matters here: no trip is dropped for its
length and the cap does not apply. ``distance_km`` carries the ``GIS_LAENGE`` recorded for the selected trip
where it is positive (NaN otherwise), whether or not the survey validated it, so it is not a validated
distance. This selection covers every commuter with a work trip, so it is the one to read when the share of
all commuters is wanted, for instance against the register.

The two selections differ in more than the length. A person can be represented by another trip under
``any_length`` than under ``gis_valid``: the first home->work trip is taken whatever its length, not the first
with a validated one, so the destination can differ too (and can be unknown under the one and known under
the other). The header of the committed table states the counts.

Persons without a destination municipality
------------------------------------------
Such a person cannot be classed as outside or inside, nor as leaving the municipality or not. A trip without a
municipality code counts as unknown even when the survey records a foreign country as its destination: such
a person is not counted as outside (the header of the committed table states how many there are). ASSUMPTION: the
destination is missing at random. So the person is left out of the numerator AND the denominator of both
shares (``share_outside``), and is counted in ``n_destination_unknown``, which is the same number in both
denominators. ``n_persons`` counts the persons the share rests on, i.e. those with a known destination (and,
for ``leaving_municipality``, who leave the municipality); ``n_persons + n_destination_unknown`` is the
number of persons selected for ``all_commuters`` and, for ``leaving_municipality``, the persons that would
have to be counted if the unknown destinations all left the municipality.

The upper value ``share_outside_if_unknown_outside`` bounds the assumption: it counts every person with an
unknown destination as working outside the region. Outside the region implies leaving the municipality, so
under that reading these persons also belong to the denominator ``leaving_municipality``. Both denominators
therefore gain the weight ``u`` of the unknown persons in numerator and denominator, ``(o + u) / (d + u)``.
A run on persons that is mostly unknown raises (``max_unknown_share``) instead of reporting a share.

Intervals and rows
------------------
``ci95_low`` and ``ci95_high`` are the 2.5 and 97.5 percentiles of a household bootstrap: within each home
Kreis, the households that have at least one selected commuter (not all households of the survey) are drawn
with replacement (the persons of a household travel with it, as the households are the clusters of the
survey), and the share is recomputed from the resample, with the number of replicates and the seed of the
call. A household without a person in the denominator stays in the draw (domain estimation: the size of the
denominator is random too). The region row is computed from the same resamples of the seven Kreise. The
interval is conditional on the sampled municipalities (``n_municipalities``), so the true uncertainty is
larger. Small cells are never hidden or smoothed: every row carries its number of persons.

Wolfsburg (03103) is not surveyed. It stays in the table as one row per denominator with
``source = not_surveyed``, no share, no interval and 0 persons, so it cannot be read as an observed 0 %.
The region row (``level_geo = zgb``) holds only the surveyed Kreise.

Weights: the module takes whatever weight the observations carry. The two weightings
(:data:`WEIGHTINGS`) are made by the extractor from two trip frames, one of them with the school factor of
``braunschweig.calibration.srv_weight_options``. This module has no synpp dependency.
"""
from __future__ import annotations

import logging
import os

import numpy as np
import pandas as pd

from braunschweig.calibration.srv_distance_targets import (
    DEFAULT_MAX_DISTANCE_KM, PURPOSE_WORK, WOLFSBURG_KREIS, ZGB_KREISE, _ags8, select_person_observations)

logger = logging.getLogger(__name__)
_LOG_TAG = "[srv_outbound_commute]"

SELECTIONS = ("gis_valid", "any_length")
WEIGHTINGS = ("plain", "school_corrected")
DENOMINATORS = ("all_commuters", "leaving_municipality")
SURVEYED_KREISE = tuple(k for k in ZGB_KREISE if k != WOLFSBURG_KREIS)
SOURCE_SURVEYED = "srv"
SOURCE_NOT_SURVEYED = "not_surveyed"
LEVEL_KREIS = "kreis"
LEVEL_REGION = "zgb"        # the level name of the region row in the other SrV target tables
REGION_CODE = "zgb"

DEFAULT_N_BOOTSTRAP = 2000
DEFAULT_SEED = 0
# Share of the persons with an unknown destination above which the read counts as broken. The builder only
# catches a mostly unreadable field (a tiny synthetic frame may have 20 % unknown); the extractor passes a
# stricter bound for the real data.
DEFAULT_MAX_UNKNOWN_SHARE = 0.5
CI_PERCENTILES = (2.5, 97.5)       # percent: the 95 % interval

# The longest routed length the survey validates (GIS_LAENGE_GUELTIG > 0), in km. A fact about the delivery,
# counted by `survey_length_limit` so that a delivery that breaks it shows in the header of the table.
SURVEY_GIS_LIMIT_KM = 100.0

OUTBOUND_TABLE = "srv2023_outbound_commute_share_by_kreis.csv"
COLUMNS = ["selection", "weighting", "denominator", "level_geo", "code", "source", "n_persons", "n_households",
           "n_municipalities", "n_outside", "n_destination_unknown", "n_effective_kish", "share_outside",
           "ci95_low", "ci95_high", "share_outside_if_unknown_outside"]

# `any_length` passes every trip to the selection as if its routed length were valid, with the recorded length
# where one is recorded and this placeholder where none is. The placeholder is never read as a distance: the
# observations of this selection carry NaN in `distance_km` for it.
_NEUTRAL_GIS_LENGTH_KM = 0.0
# Keys of the selection log that the neutral length would report as 0: the GIS-invalid counts and the cap counts.
_LENGTH_LOG_KEYS = ("n_excluded_gis_invalid", "n_persons_dropped_gis_invalid", "n_pool_over_cap",
                    "n_excluded_over_cap")
_OUTSIDE, _KNOWN, _LEAVING = range(3)   # columns of the household aggregates
_DENOMINATOR_COLUMN = {"all_commuters": _KNOWN, "leaving_municipality": _LEAVING}


def select_work_observations(trips, persons, households, selection, max_distance_km=DEFAULT_MAX_DISTANCE_KM):
    """One work observation per person (``select_person_observations`` for the work purpose).

    ``selection`` is ``gis_valid`` (the selection of the distance targets: a trip needs a VALIDATED routed
    length, ``GIS_LAENGE_GUELTIG > 0``, and an over-cap length excludes the person) or ``any_length`` (every
    trip passes whatever its length, so a person whose routed lengths are all invalid is kept). The survey
    validates no routed length above 100 km (:data:`SURVEY_GIS_LIMIT_KM`), so ``gis_valid`` drops every
    person whose selected trip is longer, and is biased low for the share working outside the region; the cap
    ``max_distance_km`` excludes nobody there. Under ``any_length`` the cap does not apply, and
    ``distance_km`` is the ``GIS_LAENGE`` recorded for the selected trip where positive, NaN otherwise,
    validated or not. A person can be represented by another trip under ``any_length`` than under
    ``gis_valid`` (the first home->work trip whatever its length). Returns ``(observations, log)``: the
    observation frame of ``select_person_observations`` and its exclusion log plus the key ``selection``.
    Under ``any_length`` the keys that count GIS-invalid trips and persons and those that count the cap are
    removed from the log, because the neutral length would report them as 0.
    """
    if selection not in SELECTIONS:
        raise ValueError(f"Unknown selection {selection!r}; expected one of {SELECTIONS}")
    if selection == "any_length":
        recorded = pd.to_numeric(trips["GIS_LAENGE"], errors="coerce")
        trips = trips.assign(GIS_LAENGE=recorded.where(recorded > 0, _NEUTRAL_GIS_LENGTH_KM), GIS_LAENGE_GUELTIG=1)
        max_distance_km = float("inf")
    obs, log = select_person_observations(trips, persons, households, (PURPOSE_WORK,),
                                          max_distance_km=max_distance_km)
    if selection == "any_length":
        obs = obs.assign(distance_km=obs["distance_km"].where(obs["distance_km"] > 0))
        log = {key: value for key, value in log.items() if key not in _LENGTH_LOG_KEYS}
    return obs, {"selection": selection, **log}


def survey_length_limit(trips, limit_km=SURVEY_GIS_LIMIT_KM):
    """Counts that back the statement that the survey validates no routed length above ``limit_km``.

    Over all trips of the raw frame: ``n_trips_beyond_limit`` (``GIS_LAENGE`` above the limit),
    ``n_valid_beyond_limit`` (of them with ``GIS_LAENGE_GUELTIG > 0``; 0 if the statement holds),
    ``n_flagged_minus_7_beyond_limit`` (of them with the flag -7) and ``longest_valid_km`` (the longest
    validated length, NaN if there is none).
    """
    length = pd.to_numeric(trips["GIS_LAENGE"], errors="coerce")
    flag = pd.to_numeric(trips["GIS_LAENGE_GUELTIG"], errors="coerce")
    beyond = length > limit_km
    return {"n_trips_beyond_limit": int(beyond.sum()), "n_valid_beyond_limit": int((beyond & (flag > 0)).sum()),
            "n_flagged_minus_7_beyond_limit": int((beyond & (flag == -7)).sum()),
            "longest_valid_km": float(length[flag > 0].max()) if (flag > 0).any() else float("nan")}


def beyond_limit_summary(obs_any_length, obs_gis_valid, limit_km=SURVEY_GIS_LIMIT_KM):
    """The persons that ``any_length`` holds and ``gis_valid`` lacks, and those beyond the survey's length limit.

    Both frames come from :func:`select_work_observations` (one weighting). ``n_added_by_any_length``:
    persons only in ``any_length``; ``n_added_with_recorded_length`` of them have a positive recorded routed
    length that the survey flagged invalid. ``n_beyond_limit``: persons of ``any_length`` whose selected
    trip has a recorded length above ``limit_km``; of them ``n_beyond_limit_outside`` work outside the region,
    ``n_beyond_limit_unknown`` have an unknown destination and ``n_beyond_limit_not_in_gis_valid`` are
    absent from ``gis_valid``.
    """
    pairs = ["hhnr", "pnr"]
    in_gis_valid = pd.MultiIndex.from_frame(obs_gis_valid[pairs])
    added = ~pd.MultiIndex.from_frame(obs_any_length[pairs]).isin(in_gis_valid)
    beyond = (obs_any_length["distance_km"] > limit_km).to_numpy()
    destination = obs_any_length["dest_ags8"].astype(object)
    unknown = destination.isna().to_numpy()
    outside = _outside_region(destination).to_numpy() & ~unknown
    return {"n_added_by_any_length": int(added.sum()),
            "n_added_with_recorded_length": int((added & obs_any_length["distance_km"].notna().to_numpy()).sum()),
            "n_beyond_limit": int(beyond.sum()), "n_beyond_limit_outside": int((beyond & outside).sum()),
            "n_beyond_limit_unknown": int((beyond & unknown).sum()),
            "n_beyond_limit_not_in_gis_valid": int((beyond & added).sum())}


def _outside_region(destination):
    """True where the destination municipality (8-digit AGS string) lies in none of the eight Kreise.

    A missing destination gives True too (its Kreis is in none of the eight): callers mask it with the known flag.
    """
    return ~destination.astype(object).str[:5].isin(ZGB_KREISE)


def check_surveyed_kreise(obs, label):
    """Raise unless the observations cover exactly the seven surveyed Kreise (Wolfsburg is not surveyed)."""
    found = set(obs["kreis"])
    missing, unexpected = sorted(set(SURVEYED_KREISE) - found), sorted(found - set(SURVEYED_KREISE))
    if missing or unexpected:
        raise ValueError(f"{label}: expected exactly the surveyed Kreise {list(SURVEYED_KREISE)}; "
                         f"missing {missing}, unexpected {unexpected}")


def _classify(obs, household_ags, label):
    """Per person: weight, outside / known / leaving flags and the home municipality (sorted by Kreis, household)."""
    required = ("hhnr", "kreis", "weight", "dest_ags8")
    absent = [column for column in required if column not in obs.columns]
    if absent:
        raise ValueError(f"{label}: observations lack the columns {absent}")
    if obs.empty:
        raise ValueError(f"{label}: no work observations")
    if not household_ags.index.is_unique:
        raise ValueError(f"{label}: household_ags has duplicated household numbers")
    unexpected = sorted(set(obs["kreis"]) - set(SURVEYED_KREISE))
    if unexpected:
        raise ValueError(f"{label}: home Kreise {unexpected} are not surveyed Kreise {list(SURVEYED_KREISE)} "
                         f"(Wolfsburg {WOLFSBURG_KREIS} is not surveyed, a household there is a data error)")
    weight = pd.to_numeric(obs["weight"], errors="coerce").to_numpy(dtype=float)
    if not np.isfinite(weight).all() or (weight < 0).any():
        raise ValueError(f"{label}: weights must be finite and >= 0")
    n_without_household = int((~obs["hhnr"].isin(household_ags.index)).sum())
    if n_without_household:
        raise ValueError(f"{label}: {n_without_household} persons belong to a household that has no AGS in "
                         "household_ags")
    home = _ags8(pd.Series(household_ags.reindex(obs["hhnr"].to_numpy()).to_numpy()))
    if home.isna().any():
        raise ValueError(f"{label}: {int(home.isna().sum())} households have a missing or invalid AGS")
    destination = obs["dest_ags8"].astype(object).reset_index(drop=True)
    known = destination.notna()
    if not destination[known].astype(str).str.fullmatch(r"\d{8}").all():
        raise ValueError(f"{label}: dest_ags8 must hold 8-digit AGS strings or missing values")
    outside = known & _outside_region(destination)
    leaving = known & (destination != home)
    people = pd.DataFrame({"kreis": obs["kreis"].to_numpy(), "hhnr": obs["hhnr"].to_numpy(), "home": home.to_numpy(),
                           "weight": weight, "known": known.to_numpy(), "outside": outside.to_numpy(),
                           "leaving": leaving.to_numpy()})
    return people.sort_values(["kreis", "hhnr"], kind="stable").reset_index(drop=True)


def _household_aggregates(people):
    """Per home Kreis the matrix (households x [outside, known, leaving]) of weight sums; the bootstrap clusters."""
    sums = pd.DataFrame({"kreis": people["kreis"], "hhnr": people["hhnr"],
                         "outside": people["weight"] * people["outside"],
                         "known": people["weight"] * people["known"],
                         "leaving": people["weight"] * people["leaving"]})
    per_household = sums.groupby(["kreis", "hhnr"], sort=True)[["outside", "known", "leaving"]].sum()
    return {kreis: block.to_numpy() for kreis, block in per_household.groupby(level="kreis")}


def _bootstrap_sums(aggregates, n_bootstrap, seed):
    """Per Kreis the replicate sums (n_bootstrap x 3) of households drawn with replacement within the Kreis.

    The generator of a Kreis depends on the seed and the Kreis code only, so the draws of a Kreis do not
    depend on the other Kreise, on the order of the observation sets, or on how many persons a household has.
    """
    sums = {}
    for kreis, block in aggregates.items():
        rng = np.random.default_rng([seed, int(kreis)])
        drawn = rng.integers(0, len(block), size=(n_bootstrap, len(block)))
        sums[kreis] = np.stack([block[:, column][drawn].sum(axis=1) for column in range(block.shape[1])], axis=1)
    return sums


def _ratio(numerator, denominator):
    """Elementwise numerator / denominator, NaN where the denominator is not positive."""
    numerator, denominator = np.asarray(numerator, dtype=float), np.asarray(denominator, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(denominator > 0, numerator / denominator, np.nan)


def _interval(replicates, label):
    """2.5 and 97.5 percentiles of the replicate shares; empty (NaN) if any replicate has no denominator."""
    n_invalid = int(np.isnan(replicates).sum())
    if n_invalid:
        logger.warning("%s %s: %d/%d bootstrap replicates (%.1f%%) have no persons in the denominator, "
                       "interval left empty", _LOG_TAG, label, n_invalid, len(replicates),
                       100.0 * n_invalid / len(replicates))
        return float("nan"), float("nan")
    low, high = np.percentile(replicates, CI_PERCENTILES)
    return float(low), float(high)


def _share_row(selection, weighting, denominator, level_geo, code, scope, replicate_sums):
    """One surveyed row: the shares of the persons in ``scope`` and the interval from ``replicate_sums``."""
    column = _DENOMINATOR_COLUMN[denominator]
    in_denominator = scope[scope["known"] if denominator == "all_commuters" else scope["leaving"]]
    weights = in_denominator["weight"].to_numpy()
    numerator = float(scope.loc[scope["outside"], "weight"].sum())
    unknown_weight = float(scope.loc[~scope["known"], "weight"].sum())
    total = float(weights.sum())
    squares = float((weights ** 2).sum())
    low, high = _interval(_ratio(replicate_sums[:, _OUTSIDE], replicate_sums[:, column]),
                          f"{selection}/{weighting}/{denominator}/{code}")
    return {"selection": selection, "weighting": weighting, "denominator": denominator, "level_geo": level_geo,
            "code": code, "source": SOURCE_SURVEYED, "n_persons": int(len(in_denominator)),
            "n_households": int(in_denominator["hhnr"].nunique()),
            "n_municipalities": int(in_denominator["home"].nunique()),
            "n_outside": int(scope["outside"].sum()), "n_destination_unknown": int((~scope["known"]).sum()),
            "n_effective_kish": total ** 2 / squares if squares > 0 else float("nan"),
            "share_outside": float(_ratio(numerator, total)),
            "ci95_low": low, "ci95_high": high,
            "share_outside_if_unknown_outside": float(_ratio(numerator + unknown_weight, total + unknown_weight))}


def _not_surveyed_row(selection, weighting, denominator, code):
    """The Wolfsburg row: no persons, and no share that could be read as an observed 0 %."""
    row = {column: None for column in COLUMNS}
    row.update(selection=selection, weighting=weighting, denominator=denominator, level_geo=LEVEL_KREIS, code=code,
               source=SOURCE_NOT_SURVEYED, n_persons=0, n_households=0, n_municipalities=0)
    return row


def build_outbound_table(observations, household_ags, n_bootstrap=DEFAULT_N_BOOTSTRAP, seed=DEFAULT_SEED,
                         max_unknown_share=DEFAULT_MAX_UNKNOWN_SHARE):
    """Share of commuters working outside the region, per home Kreis and for the region.

    ``observations`` maps ``(selection, weighting)`` to the observation frame of
    :func:`select_work_observations` of that selection and weighting; its columns ``hhnr``, ``kreis``,
    ``weight`` and ``dest_ags8`` are read. ``household_ags`` is indexed by the household number and holds the
    household AGS (the home municipality). Returns one row per key, denominator, surveyed Kreis, Wolfsburg
    (not surveyed) and the region of the surveyed Kreise; the columns are :data:`COLUMNS`, the module
    docstring defines them. ``table.attrs["diagnostics"]`` holds, per ``"<selection>/<weighting>"``, the
    persons selected, the persons with an unknown destination and their share.

    Raises ``ValueError`` for an unknown selection or weighting, a home Kreis that is not surveyed, a
    household without AGS, a non-8-digit destination code, or more than ``max_unknown_share`` of the persons
    of a key with an unknown destination (a destination field that is mostly unreadable is a broken read).
    """
    if n_bootstrap < 1:
        raise ValueError(f"n_bootstrap must be >= 1 (got {n_bootstrap})")
    if seed < 0:
        raise ValueError(f"seed must be >= 0 (got {seed})")
    if not 0.0 <= max_unknown_share <= 1.0:
        raise ValueError(f"max_unknown_share must be within [0, 1] (got {max_unknown_share})")
    for selection, weighting in observations:
        if selection not in SELECTIONS:
            raise ValueError(f"Unknown selection {selection!r}; expected one of {SELECTIONS}")
        if weighting not in WEIGHTINGS:
            raise ValueError(f"Unknown weighting {weighting!r}; expected one of {WEIGHTINGS}")
    if not observations:
        raise ValueError("no observation sets given")

    rows, diagnostics = [], {}
    for selection in SELECTIONS:
        for weighting in WEIGHTINGS:
            if (selection, weighting) not in observations:
                continue
            label = f"{selection}/{weighting}"
            people = _classify(observations[(selection, weighting)], household_ags, label)
            n_unknown = int((~people["known"]).sum())
            share_unknown = n_unknown / len(people)
            diagnostics[label] = {"n_persons_selected": int(len(people)), "n_destination_unknown": n_unknown,
                                  "share_destination_unknown": share_unknown}
            logger.info("%s %s: destination known (primary) %d/%d persons (%.2f%%), unknown (left out of both "
                        "sides of the share, counted) %d (%.2f%%); outside the region %d, leaving the "
                        "municipality %d", _LOG_TAG, label, len(people) - n_unknown, len(people),
                        100.0 * (1.0 - share_unknown), n_unknown, 100.0 * share_unknown,
                        int(people["outside"].sum()), int(people["leaving"].sum()))
            if share_unknown > max_unknown_share:
                raise ValueError(f"{label}: {n_unknown} of {len(people)} persons ({100.0 * share_unknown:.1f}%) "
                                 f"have an unknown destination municipality, above the limit of "
                                 f"{100.0 * max_unknown_share:.1f}%; the destination field is probably misread")
            no_persons = sorted(set(SURVEYED_KREISE) - set(people["kreis"]))
            if no_persons:
                logger.warning("%s %s: surveyed Kreise without a work observation: %s", _LOG_TAG, label, no_persons)

            aggregates = _household_aggregates(people)
            draws = _bootstrap_sums(aggregates, n_bootstrap, seed)
            empty = np.zeros((n_bootstrap, 3))
            for denominator in DENOMINATORS:
                for kreis in ZGB_KREISE:
                    if kreis == WOLFSBURG_KREIS:
                        rows.append(_not_surveyed_row(selection, weighting, denominator, kreis))
                        continue
                    rows.append(_share_row(selection, weighting, denominator, LEVEL_KREIS, kreis,
                                           people[people["kreis"] == kreis], draws.get(kreis, empty)))
                region_sums = sum(draws.values())
                rows.append(_share_row(selection, weighting, denominator, LEVEL_REGION, REGION_CODE, people,
                                       region_sums))
    table = pd.DataFrame(rows, columns=COLUMNS)
    table = table.astype({"n_outside": "Int64", "n_destination_unknown": "Int64"})
    table.attrs["diagnostics"] = diagnostics
    logger.info("%s table: %d rows from %d observation sets, %d bootstrap replicates, seed %d", _LOG_TAG, len(table),
                len(diagnostics), n_bootstrap, seed)
    return table


def load_outbound_shares(srv_dir):
    """Read the committed table back (``code`` stays a string, so ``03101`` keeps its leading zero)."""
    path = os.path.join(str(srv_dir), OUTBOUND_TABLE)
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"Committed SrV table missing: {path}. Regenerate with "
            "scripts/extract_srv_outbound_commute_share.py (needs the local-only SrV raw data).")
    return pd.read_csv(path, comment="#", dtype={"code": str})
