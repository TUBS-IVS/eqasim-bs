"""synpp stage: secondary distance distributions from MiD 2023 Wege survey (bug D3).

Aliased to synthesis.population.spatial.secondary.distance_distributions in the
popsim_mid workflow. Builds the IDENTICAL output structure as the default ENTD-based
stage (synthesis/population/spatial/secondary/distance_distributions.py) but uses
the German MiD 2023 Wege survey instead of the French ENTD, so secondary activities
in popsim_mid are placed at German empirical distances rather than French ones.

Output structure (consumed by synthesis/population/spatial/secondary/components.py
CustomDistanceSampler, indexed as distributions[mode]["bounds"] and
distributions[mode]["distributions"][bound_index]["cdf"/"values"/"weights"]):

    {
        mode: {
            "bounds": np.ndarray,        # quantile travel_time bin upper-bounds;
                                         # last element is np.inf
            "distributions": [           # one per travel_time bin
                {
                    "cdf":     np.ndarray,  # cumulative weight, ending at 1.0
                    "values":  np.ndarray,  # euclidean_distance in metres, sorted
                    "weights": np.ndarray,  # W_GEW trip weight per observation
                },
                ...
            ],
        },
        ...
    }

The calculate_bounds helper is imported directly from the default stage so that the
quantile-binning logic is identical (not re-implemented).

MiD distance derivation:
    euclidean_distance_m = wegkm_imp [km] * 1000 / DETOUR_FACTOR

where DETOUR_FACTOR = 1.3 (the same ENTD detour factor used throughout this project:
braunschweig/popsim/trips_stage.py, synthesis/population/trips.py, and the MiD
school-distance calibration). This converts the MiD imputed routed trip length to a
straight-line distance in metres, consistent with the units expected by the RDA solver.

Travel time derivation:
    travel_time_s = arrival_time_s - departure_time_s

where arrival_time and departure_time are seconds since midnight built from the MiD
time columns W_AZS/W_AZM and W_SZS/W_SZM via braunschweig.popsim.trips.mid_time_seconds.

Coded-time rescue (issue #160): W_SZS/W_SZM/W_AZS/W_AZM carry the MiD design codes 99
("keine Angabe", ~1% of Wege) and 701 ("bei regelmaessigen beruflichen Wegen nicht
erhoben" -- rbW summary records of REGULAR COMMUTERS, ~10%), which are NOT missing at
random. mid_time_seconds NaNs travel_time for these rows; when this happens, the trip's
travel_time is instead reconstructed from wegmin_imp1 (MiD's own imputed per-trip
duration in minutes -- the same primary source braunschweig.popsim.time_imputation
trusts for the trips.py consumer). Only rows where wegmin_imp1 is ITSELF coded/missing
are dropped. The observed/imputed/dropped rate is logged explicitly (see run()).

Trip weight:
    W_GEW  -- MiD Wege-Gewicht (Fallzahl-normalised expansion weight; mean ~1.0).
    Source: MiD 2023 Handbuch, Kap. 6.1-6.2 (Tab. weight reference table).
    W_GEW = person weight x Hebefaktor (covers mobile non-reporters + excess trips).
    This is the direct analog of person_weight in the ENTD stage.

Trip selection filter (identical to the default stage):
    Trips where BOTH preceding_purpose AND following_purpose are primary activities
    (home, work, education) are excluded. Trips between a primary and a secondary
    location (or two different secondary locations) are included. This matches the
    filter in synthesis/population/spatial/secondary/distance_distributions.py
    :: execute (``primary_activities``) exactly.

Activity purposes:
    purpose (following_purpose) is mapped from MiD W_ZWECK via
    braunschweig.popsim.trips.map_purpose. preceding_purpose is derived by
    the diary-starts-at-home convention (first trip departs from home; each
    subsequent trip's preceding = previous following), matching the same
    convention in braunschweig.popsim.trips.build_trip_table.
"""

from __future__ import annotations

import copy
import logging

import numpy as np
import pandas as pd

from braunschweig import synpp_tokens
# Import the helper directly from the default stage so that the binning logic
# is identical. This is the only function we need from it (no CDF helpers are
# separately defined there; the CDF is computed inline via cumsum).
from synthesis.population.spatial.secondary.distance_distributions import (
    calculate_bounds,
)
# Module OBJECT of the same default-stage import above (in addition to the named
# `calculate_bounds` import): needed so validate()'s _HELPER_MODULES tuple can hash its
# source. Checked for an import cycle: this module has no first-party imports at all
# (only numpy/pandas), so binding it here is safe.
from synthesis.population.spatial.secondary import (
    distance_distributions as _default_distance_distributions,
)

# Module OBJECTS (in addition to the named imports below): needed so validate()'s
# _HELPER_MODULES tuple can hash their source via inspect.getsource. escort_pairing is
# imported here even though this file never calls it directly -- trips.map_purpose does,
# under escort_passive_from_adult -- for exactly the reason trips_stage.py hashes it (see
# the _HELPER_MODULES comment below).
from braunschweig import constants as _constants
from braunschweig.popsim import diary_facts as _diary_facts
from braunschweig.popsim import escort_pairing as _escort_pairing
from braunschweig.popsim import time_imputation as _time_imputation
# The implied speed reference every layer carries (issue #818); shared with the secondary location
# stage's count, which reads it. A leaf module (numpy, pandas, braunschweig.constants only).
from braunschweig.popsim import speed_fit as _speed_fit
from braunschweig.popsim import trips as _trips
from braunschweig.popsim.trips import (
    DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS, DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
    map_mode, map_purpose)

# The key and its default are owned by the popsim stage package; declaring them as bare
# string literals here let the same fact live in two files (issue #368 review).
from braunschweig.popsim.stage.config_keys import (
    DEFAULT_ESCORT_PASSIVE_EDUCATION,
    DEFAULT_SECONDARY_DISTANCE_REGION_FACTOR_MIN_LEGS,
    DEFAULT_SECONDARY_DISTANCE_REGION_FACTOR_MODES,
    KEY_ESCORT_PASSIVE_EDUCATION,
    KEY_SECONDARY_DISTANCE_CLASS_REFINEMENT,
)

logger = logging.getLogger(__name__)

# Straight-line detour factor: routed_km / straight-line_km.
# Canonical project-wide constant (braunschweig.constants); local alias kept
# for the existing references.
from braunschweig.constants import ROUTED_DETOUR_FACTOR as DETOUR_FACTOR

# synpp's get_stage_hash hashes only THIS file's own source (inspect.getsource of this
# module); every helper whose code shapes this stage's OUTPUT must therefore be folded
# into validate()'s token below, or an edit to it silently reuses the stale cached
# distance distributions on a partial rerun -- the config VALUE the stage declares is
# hashed, but the RULE CODE inside a helper module is not. This stage had NO token at all
# until issue #373 task 1 (see tests/test_synpp_helper_hash_invariant.py, which carried an
# ALLOWED_VIOLATIONS debt entry for it), the same class of gap
# braunschweig.popsim.trips_stage.py closed for the trip build itself after the
# 2026-08-19 cache-invalidation hazard (docs/runs/smoke-control-fit-03101-v2-2026-08-19.yml).
#
# trips carries map_mode/map_purpose, which this stage's ENTIRE output (mode + purpose
# vocabulary, for both the legacy and the by_purpose layer) is built from. time_imputation
# defines WEGMIN_CODE_THRESHOLD, the validity bound the coded-clock-time rescue
# (trips.mid_travel_time_seconds, Step 3 below) uses to decide whether wegmin_imp1 can rescue a trip's travel_time. escort_pairing
# decides WHICH adult leg a passive escort leg (W_ZWECK 13) is paired with under
# escort_passive_from_adult, and therefore which purpose -- and so which distance layer --
# that leg's distance value lands in; this module never calls it directly, trips.map_purpose
# does, exactly as for trips_stage.py. constants owns ROUTED_DETOUR_FACTOR, which scales
# EVERY distance value this stage produces (Step 4 below); the default-stage
# distance_distributions module owns calculate_bounds, the quantile-binning logic this
# stage reuses verbatim (Step 6). Both are OUT-OF-PACKAGE (not under braunschweig.popsim),
# so the own-package-sibling coverage gate (tests/test_synpp_helper_hash_invariant.py)
# does not require them, but they shape the output just as directly as the own-package
# helpers above and are checked for import cycles (neither has any first-party import).
_HELPER_MODULES = (
    _trips,
    _diary_facts,
    _time_imputation,
    _escort_pairing,
    _constants,
    _default_distance_distributions,
    _speed_fit,
)
# Imported LAZILY inside run()/configure()/execute() (to avoid an unconditional import cost
# when the shop/leisure/other subtype splits are off, and -- for config_keys -- a heavy
# top-level import of the popsim stage package), so they are hashed by dotted module name via
# importlib rather than as a bound module object, mirroring trips_stage.py's own deferred
# tuple. mid.load_mid_wege is this stage's only data source; mid.donor is named SEPARATELY
# from the mid package because mid/__init__.py only RE-EXPORTS load_mid_wege
# (`from .donor import load_mid_wege`) -- inspect.getsource of the package object hashes
# only __init__.py's own text (the import statement), never donor.py's function body where
# load_mid_wege is actually defined, mirroring the identical mid.donor entry
# braunschweig.popsim.completed_donor.py already carries for the same transitive reason.
# purpose_subtype/shop_subtype define the W_ZWD subtype groupings the leisure/shop/other
# subtype splits are built from; config_keys is the shared home of the four purpose-package
# config keys this stage declares. seed owns the model's WEEKDAY DEFINITION (ADR-0116):
# trips.WEEKDAY_DIARY_KERNWO READS seed.MID_SEED_COLUMNS.day_filter_values, so under
# secondary_mid_weekday_legs_only every layer this stage builds depends on that constant --
# and hashing trips' own source cannot see a change on the other side of that import, the
# same one-edge-further-out reason the chainsolver stage hashes trips itself.
_DEFERRED_HELPER_MODULE_NAMES = (
    # Weekend diary matching reuses the RegioStaR-2 mapping.
    "braunschweig.data.bbsr.regiostar",
    "braunschweig.popsim.stratum",
    # plan_validation and trips read the MiD day placement (issue #709 cleanup, ADR-0220).
    "braunschweig.popsim.mid_day_placement",
    # time_imputation reads the MiD next-day rule (mid_next_day_offsets) from work_time_classes (issue #709).
    "braunschweig.calibration.business_trips",
    "braunschweig.calibration.work_time_classes",
    "braunschweig.popsim.mid.donor",
    "braunschweig.popsim.mid.leg_repairs",
    "braunschweig.popsim.purpose_subtype",
    "braunschweig.popsim.seed",
    "braunschweig.popsim.shop_subtype",
    "braunschweig.popsim.stage.config_keys",
    "braunschweig.synthesis.portal_trips.config_keys",
    # The rest of this stage's import closure: modules its helpers import, whose code this
    # stage runs without importing it itself (tests/test_audit_synpp_helper_hash.py, ADR-0136).
    "braunschweig.data.mid.reference_tables",
    "braunschweig.data.mid.status_by_hhtype",
    "braunschweig.popsim.attributes",
    "braunschweig.popsim.chain_matching",
    "braunschweig.popsim.closure_dwell",
    "braunschweig.popsim.day_type",
    "braunschweig.popsim.member_completion",
    "braunschweig.popsim.mid.csv_format",
    "braunschweig.popsim.missing",
    "braunschweig.popsim.passenger_availability",
    "braunschweig.popsim.plan_validation",
    "braunschweig.popsim.sampling",
    "braunschweig.popsim.weekend_plan_match",
    "braunschweig.population.methods",
    "braunschweig.population.socioprofessional_class",
    "braunschweig.resources",
    "data.hts.entd.cleaned",
    "data.hts.hts",
    "synthesis.population.matched",
)


def validate(context):
    """synpp validation token: structured token over the helper modules above.

    Same mechanism and boundary semantics as ``braunschweig.popsim.stage.validate()``
    (the single canonical statement) and ``braunschweig.popsim.trips_stage.validate()``
    (which closes the identical own-package-sibling gap for the trip build); kept minimal
    here because this stage's helper surface is small. A deferred module that fails to
    import raises rather than being skipped -- dropping it would keep the stale cache
    alive exactly when the code is broken.

    Returns the structured token of ``braunschweig.synpp_tokens.source_token``: one semantic
    digest per helper module (docstrings, comments and formatting do not change it).
    """
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")

# Primary activity types — trips where BOTH ends are primary are excluded.
# Matches the default stage exactly (synthesis/population/spatial/secondary/
# distance_distributions.py :: execute, ``primary_activities``).
PRIMARY_ACTIVITIES = frozenset(["home", "work", "education"])

# Bin size: number of travel-time observations per quantile bin.
# Must match the default stage (synthesis/population/spatial/secondary/
# distance_distributions.py :: execute, ``bin_size = 200``).
BIN_SIZE = 200

# MiD columns required to build the distributions.
REQUIRED_COLUMNS = ("H_ID", "P_ID", "W_ID", "W_ZWECK", "hvm_imp",
                    "wegkm_imp", "W_SZS", "W_SZM", "W_AZS", "W_AZM", "W_GEW")

# Warn threshold of the coded-clock-time drop rate; owned by the shared helper
# trips.mid_travel_time_seconds (Step 3), re-exported under its former name here.
CODED_TIME_DROP_WARN_RATE = _trips.CODED_TIME_DROP_WARN_RATE

# Optional columns kept when present:
# - W_ZWD (Wegezweck-Detail): needed by the shop daily/non-daily split (Task 5) and by
#   the leisure/other subtype splits below (Task 3, issue #127).
# - W_ZWECK (raw MiD purpose code): dropped by default because map_purpose() already
#   derives "purpose"/"following_purpose" from it and nothing downstream of Step 5
#   needed the raw code -- until the other_subtype_split below, which must distinguish
#   "other_errand" (W_ZWECK=5) from "other_escort" (W_ZWECK=6) even though BOTH map to
#   the same following_purpose == "other" (issue #127, Task 3).
_OPTIONAL_COLUMNS = ("W_ZWD", "W_ZWECK")

#: MiD column with the RegioStaR-7 type (71-77) of the household's home municipality.
REGION_TYPE_COLUMN = "RegioStaR7"


def _build_preceding_purpose(wege: pd.DataFrame) -> pd.Series:
    """Derive preceding_purpose from following_purpose per (H_ID, P_ID) chain.

    Mirrors build_trip_table's diary-starts-at-home convention: the first trip
    of each person departs from home; each subsequent trip departs from the
    destination of the previous trip.

    Parameters
    ----------
    wege:
        DataFrame with ``H_ID``, ``P_ID``, ``W_ID`` (trip sequence), and
        ``following_purpose`` (eqasim activity at the trip destination).

    Returns
    -------
    pd.Series
        ``preceding_purpose`` aligned to the wege index.
    """
    # Sort within (H_ID, P_ID) by W_ID to get the diary order.
    sorted_idx = wege.sort_values(["H_ID", "P_ID", "W_ID"]).index
    sorted_wege = wege.loc[sorted_idx]

    preceding = (
        sorted_wege
        .groupby(["H_ID", "P_ID"])["following_purpose"]
        .shift(1)
    )
    # First trip of each person departs from home.
    is_first = sorted_wege.groupby(["H_ID", "P_ID"]).cumcount() == 0
    preceding.loc[is_first] = "home"

    # Re-align to the original index order.
    return preceding.reindex(wege.index)


def _build_mode_distributions(df: pd.DataFrame) -> dict:
    """Per-mode quantile travel-time bins + W_GEW-weighted euclidean-distance CDFs.

    This is the exact legacy Step-6 logic, factored out so it can be applied to
    the whole frame (by_purpose=False) or to a per-purpose sub-frame
    (by_purpose=True).

    Parameters
    ----------
    df:
        Already-prepared DataFrame with columns: ``mode``, ``travel_time``,
        ``distance``, ``weight`` (= W_GEW), ``preceding_purpose``,
        ``following_purpose``. Primary-only trips must already be filtered out.

    Returns
    -------
    dict
        ``{mode: {"bounds": np.ndarray, "distributions": [{"cdf", "values",
        "weights"}, ...]}}`` — the exact structure consumed by
        CustomDistanceSampler.
    """
    distributions = {}

    for mode in df["mode"].unique():
        mode_df = df[df["mode"] == mode]

        bounds = calculate_bounds(mode_df["travel_time"].values, BIN_SIZE)
        distributions[mode] = dict(bounds=np.array(bounds), distributions=[])

        for lower_bound, upper_bound in zip([-np.inf] + bounds[:-1], bounds):
            bin_df = mode_df[
                (mode_df["travel_time"] > lower_bound) &
                (mode_df["travel_time"] <= upper_bound)
            ]

            values = bin_df["distance"].values
            weights = bin_df["weight"].values

            sorter = np.argsort(values)
            values = values[sorter]
            weights = weights[sorter]

            cdf = np.cumsum(weights)
            # Guard against empty bins: empty bins raise IndexError on cdf[-1],
            # zero-weight bins raise ZeroDivisionError. This guard handles both.
            cdf = cdf / cdf[-1] if len(cdf) and cdf[-1] > 0 else cdf

            distributions[mode]["distributions"].append(
                dict(cdf=cdf, values=values, weights=weights)
            )

    logger.info(
        "[popsim.distance_distributions] built distributions for %d modes: %s",
        len(distributions),
        sorted(distributions.keys()),
    )

    return distributions


def _build_leisure_unspecified_layer(df: pd.DataFrame, layer_legs: dict | None = None) -> dict | None:
    """Per-mode distributions of the W_ZWECK-10 leisure legs, or None when empty.

    The fifth leisure subtype (issue #373, ADR-0115). Unlike the four W_ZWD
    groups this one is defined by the RAW MiD purpose code -- W_ZWECK 10
    ("anderer Zweck", ``purpose_subtype.LEISURE_UNSPECIFIED_ZWECK``) legs become
    leisure through ``w_zweck_10_as_leisure`` but never carry a leisure W_ZWD
    detail code, so no W_ZWD grouping can reach them.

    Parameters
    ----------
    df:
        The already-prepared, primary-only-filtered frame of Step 5 (columns
        ``mode``, ``travel_time``, ``distance``, ``weight``,
        ``following_purpose``, plus the raw ``W_ZWECK``).
    layer_legs:
        Optional dict of ``run()``: when the layer is built, the legs it is built
        from are stored in it under the layer name (the class refinement of
        issue #818 needs them). Not changed when the layer is not built.

    Returns
    -------
    dict or None
        ``{mode: {"bounds", "distributions"}}`` for the W_ZWECK-10 leisure
        legs, or None when there are none (the caller then adds no layer).

    Raises
    ------
    ValueError
        When ``W_ZWECK`` is absent: the column DEFINES the group, so the layer
        cannot be built and must not be skipped silently. Defensive -- W_ZWECK
        is in REQUIRED_COLUMNS and is kept through Step 5 via _OPTIONAL_COLUMNS.

    Side effects
    ------------
    Logs the share of the leisure universe this group takes (INFO), and warns
    when the group is empty -- the fold being off is the expected cause, and a
    silently missing layer would send every code-10 leg to the aggregate
    fallback without any trace (CLAUDE.md "Fallback transparency").
    """
    if "W_ZWECK" not in df.columns:
        raise ValueError(
            "[popsim.distance_distributions] leisure_unspecified_subtype=True needs the "
            "raw W_ZWECK column on the Wege frame (it defines the group), but it is absent; "
            "the layer cannot be built and must not be skipped silently."
        )

    from braunschweig.popsim.purpose_subtype import (LEISURE_UNSPECIFIED_GROUP,
                                                     LEISURE_UNSPECIFIED_ZWECK)

    leisure_df = df[df["following_purpose"] == "leisure"]
    unspecified_df = leisure_df[leisure_df["W_ZWECK"].isin(LEISURE_UNSPECIFIED_ZWECK)]
    # An empty leisure universe has no rate, so say that instead of printing
    # "nan%" -- a NaN in a rate line reads as a broken computation and hides the
    # real finding (there were no leisure legs to split at all).
    rate_text = (
        f"({100.0 * len(unspecified_df) / len(leisure_df):.1f}%)" if len(leisure_df)
        else "(no leisure legs)"
    )
    logger.info(
        "[popsim.distance_distributions] leisure subtype %s: %d/%d leisure legs %s",
        LEISURE_UNSPECIFIED_GROUP, len(unspecified_df), len(leisure_df), rate_text,
    )
    if not len(unspecified_df):
        logger.warning(
            "[popsim.distance_distributions] leisure subtype %s: 0 legs -- is "
            "w_zweck_10_as_leisure on? The layer is not built.", LEISURE_UNSPECIFIED_GROUP)
        return None
    if layer_legs is not None:
        layer_legs[LEISURE_UNSPECIFIED_GROUP] = unspecified_df
    return _build_mode_distributions(unspecified_df)


def _require_loop_modes_kept(group_name: str, mode_counts: dict) -> None:
    """Raise when a loop mode's layer of ``group_name`` had legs with the loops and has none without.

    Issue #679: without its loop legs such a layer cannot be estimated, and the sampler would
    otherwise quietly use the aggregate ``leisure`` layer for those legs (which still holds the
    loops). ``mode_counts`` is the group's entry of the stage report:
    ``{mode: {"legs_with_loops": n, "legs_without_loops": n}}``. Logs, per loop mode, the legs of
    the group with and without the loops.
    """
    from braunschweig.popsim.purpose_subtype import LOOP_MODES

    emptied = []
    for mode in sorted(LOOP_MODES):
        if mode not in mode_counts:
            continue
        n_with = mode_counts[mode]["legs_with_loops"]
        n_without = mode_counts[mode]["legs_without_loops"]
        logger.info(
            "[popsim.distance_distributions] leisure subtype %s [%s]: %d of %d legs (%.1f%%) are "
            "no loop and build the layer", group_name, mode, n_without, n_with,
            100.0 * n_without / n_with)
        if not n_without:
            emptied.append(mode)
    if emptied:
        raise ValueError(
            f"[popsim.distance_distributions] leisure subtype {group_name}: every leg of mode(s) "
            f"{emptied} is a loop leg, so the layer cannot be estimated without the loops "
            "(secondary_leisure_estimates_without_loops). Turn the switch off or check the W_ZWD "
            "and mode columns of the MiD table.")


def _metres_against_pooled(legs: pd.DataFrame, pooled_legs: pd.DataFrame, bounds: np.ndarray) -> pd.DataFrame:
    """Each leg of ``legs`` with its weighted metres and the metres the pooled layer gives it in its band.

    ``bounds`` are the pooled layer's travel-time classes (upper bounds in s, the last inf); a leg's
    band is ``np.searchsorted(bounds, travel_time)``, the class the sampler picks for it
    (``distance_sampling._leg_layer`` counts the bounds below the travel time). ``pooled_legs`` are
    the legs the pooled layer was built from. Returns one row per leg of ``legs``, in their order:
    ``band``, ``weight``, ``metres`` (weight x distance) and ``pooled_metres`` (weight x the
    W_GEW-weighted mean distance of ``pooled_legs`` in that band; NaN where it has no leg there).

    The ratio of the two sums over a group of legs is their distance level relative to the pooled
    layer with the travel times held fixed: the region factors (ADR-0260) and the class factors of
    the class refinement (issue #818) are both that ratio.
    """
    def weighted_by_band(frame):
        band = np.searchsorted(bounds, frame["travel_time"].to_numpy())
        return pd.DataFrame({"band": band, "weight": frame["weight"].to_numpy(),
                             "metres": (frame["weight"] * frame["distance"]).to_numpy()})

    pooled = weighted_by_band(pooled_legs).groupby("band").sum()
    rows = weighted_by_band(legs)
    rows["pooled_metres"] = rows["weight"] * rows["band"].map(pooled["metres"] / pooled["weight"])
    return rows


def _purpose_of_layer(layer_name: str, purposes) -> str:
    """The purpose a distance layer belongs to: the purpose of that name, or the one it starts with plus ``_``.

    ``shop_daily`` belongs to ``shop``, ``other_escort`` to ``other``, ``leisure`` to itself.
    ``purposes`` are the ``following_purpose`` values of the prepared legs, tried in their order.
    Raises ``ValueError`` for a layer that belongs to none of them.
    """
    for purpose in purposes:
        if layer_name == purpose or layer_name.startswith(purpose + "_"):
            return purpose
    raise ValueError(
        f"[popsim.distance_distributions] the distance layer {layer_name!r} belongs to none of the purposes "
        f"{sorted(purposes)} (its name is no purpose and starts with no purpose plus '_').")


def _region_factors_by_layer(df: pd.DataFrame, layers: dict, *, modes, min_legs: int) -> tuple:
    """Distance level of each home region type relative to the pooled layer (ADR-0260).

    The factor of a (purpose, mode, RegioStaR-7) cell is the W_GEW-weighted distance of its legs
    divided by the distance the pooled layer gives the same legs in their own travel-time bands
    (``_metres_against_pooled``), so a region whose legs merely last longer gets no factor.
    ``layers`` holds the purpose layers built from ``df``. Returns ``(factors, counts)``:
    ``factors[purpose][mode]`` maps the region type to its factor, for ``modes`` and cells of at
    least ``min_legs`` legs only; ``counts[purpose][mode]`` gives every cell's legs and factor
    (None = pooled layer kept).
    """
    factors, counts = {}, {}
    absent_modes = sorted(set(modes) - set(df["mode"].unique()))
    if absent_modes:
        raise ValueError(
            f"[popsim.distance_distributions] secondary_distance_region_factor_modes lists {absent_modes}, but no MiD "
            f"leg has such a mode (present: {sorted(df['mode'].unique())}).")
    scaled = df[df["mode"].isin(modes)]
    known = scaled[scaled[REGION_TYPE_COLUMN].notna()]
    logger.info("[popsim.distance_distributions] MiD legs without a home region type: %d/%d (%.2f%%)",
                len(scaled) - len(known), len(scaled), 100.0 * (1.0 - len(known) / len(scaled)))
    for (purpose, mode), legs in known.groupby(["following_purpose", "mode"]):
        everyone = df[(df["following_purpose"] == purpose) & (df["mode"] == mode)]
        cell = _metres_against_pooled(legs, everyone, layers[purpose][mode]["bounds"])
        cell["region_type"] = legs[REGION_TYPE_COLUMN].to_numpy().astype(int)
        sums = cell.groupby("region_type").agg(
            legs=("weight", "size"), metres=("metres", "sum"), pooled_metres=("pooled_metres", "sum"))
        usable = (sums["legs"] >= min_legs) & (sums["metres"] > 0) & (sums["pooled_metres"] > 0)
        ratio = (sums["metres"] / sums["pooled_metres"]).where(usable)
        factors.setdefault(purpose, {})[mode] = {int(r): float(f) for r, f in ratio.dropna().items()}
        counts.setdefault(purpose, {})[mode] = {
            str(r): {"legs": int(sums.at[r, "legs"]), "factor": float(f) if pd.notna(f) else None}
            for r, f in ratio.items()}
    return factors, counts


def _attach_region_factors(out: dict, df: pd.DataFrame, *, modes, min_legs: int,
                           max_distance_m: float | None) -> dict:
    """Store the region factors in every layer of ``out``; return the cell counts for the report.

    A subtype layer (``shop_daily``, ``leisure_visit``, ...) takes the factors of its purpose: its
    own region cells are too small to estimate. ``max_distance_m`` goes with them, because scaling
    up must not carry a distance beyond the bound of the pools (Step 4b).
    """
    purposes = list(df["following_purpose"].unique())
    factors, counts = _region_factors_by_layer(df, out, modes=modes, min_legs=min_legs)
    for layer_name, layer in out.items():
        purpose = _purpose_of_layer(layer_name, purposes)
        for mode, by_region in factors.get(purpose, {}).items():
            if mode in layer:
                layer[mode]["region_factors"] = dict(by_region)
                if max_distance_m is not None:
                    layer[mode]["max_distance_m"] = float(max_distance_m)
    cells = [cell for by_mode in counts.values() for regions in by_mode.values() for cell in regions.values()]
    estimated = sum(cell["factor"] is not None for cell in cells)
    if not estimated:
        raise ValueError(
            f"[popsim.distance_distributions] no (purpose, mode, region type) cell of modes {sorted(modes)} "
            f"has {min_legs} MiD legs, so no region factor can be estimated. Check {REGION_TYPE_COLUMN} and "
            "the minimum, or switch secondary_distance_region_factors off.")
    logger.info(
        "[popsim.distance_distributions] region factors for modes %s: %d/%d cells estimated (%.1f%%), "
        "%d below %d legs keep the pooled layer", sorted(modes), estimated, len(cells),
        100.0 * estimated / len(cells), len(cells) - estimated, min_legs)
    return counts


#: Counts of one mode's own classes in the class refinement (issue #818): every class is either
#: ``refined`` (cut into ``sub_classes`` pieces) or kept for exactly one reason.
CLASS_REFINEMENT_COUNT_KEYS = ("classes", "refined", "kept_no_inner_bound", "kept_empty_parent_band",
                               "kept_no_factor", "sub_classes")


def _empty_distance_bound() -> dict:
    """The distance-bound counts of one mode before any refined piece (issue #818, see ``_refine_mode_classes``)."""
    return {"bounded_values": 0, "refined_values": 0, "bounded_weight": 0.0, "refined_weight": 0.0,
            "bounded_weight_share": None, "class_mean_shortfall": {}}


def _refine_mode_classes(own: dict, parent: dict, own_legs: pd.DataFrame, parent_legs: pd.DataFrame,
                         max_distance_m: float | None = None) -> tuple:
    """One mode of a subtype layer in the travel-time classes of its purpose layer (issue #818).

    ``own`` and ``parent`` are the mode entries (``bounds``, ``distributions``) of a subtype layer and
    of its purpose layer; ``own_legs`` and ``parent_legs`` are the legs of this mode each was built
    from (``travel_time`` s, ``distance`` m, ``weight``). A leg belongs to the class
    ``np.searchsorted(bounds, travel_time)``, the class the sampler picks.

    An own class ``(lo, hi]`` that holds a purpose bound strictly inside is cut at those bounds and
    at ``hi``. The piece ending at ``b`` draws from the purpose band that holds ``b``
    (``np.searchsorted(parent bounds, b)``): that band's ``values`` times the class factor, its
    ``weights`` and ``cdf`` copied. The class factor is the ratio of ``_metres_against_pooled`` over
    the own legs of the class: their weighted metres over the metres the purpose bands give them.
    A leg of the class falls in the piece whose purpose band holds it, so the own legs of every class
    keep their mean distance (the MiD level of each own class), while the shape inside the class is
    the purpose layer's, scaled.

    ``max_distance_m`` (straight-line metres) is the bound ``run()`` drops every MiD leg beyond
    (Step 4b, eqasim-bs#442), so no layer holds a value above it. A scaled value obeys the rule the
    sampler applies to every scaled draw (``distance_sampling._desired_distance_m``):
    ``min(value x factor, max(value, max_distance_m))`` -- scaling lengthens a value at most up to the
    bound and never cuts a value that lies above it already. Where the bound bites, the own legs of
    the class draw less than their mean distance: the mean is then kept exactly only for the classes
    without a bounded value, and the relative shortfall of every other class is reported. ``None``
    applies no bound (the plain product).

    A class stays as it is (its arrays copied) when no purpose bound lies strictly inside it, when a
    purpose band one of its pieces needs has no leg with a weight, or when its factor is not a
    finite number above 0; each case is counted (``CLASS_REFINEMENT_COUNT_KEYS``).

    Returns ``(entry, counts)``: a new mode entry with new arrays (``own`` is not changed; every key
    other than ``bounds`` and ``distributions`` is carried over as a copy) and the counts. With a
    bound, ``counts["distance_bound"]`` adds, over the refined pieces: ``bounded_values`` and
    ``refined_values`` (cell values), ``bounded_weight`` and ``refined_weight`` (their weights),
    ``bounded_weight_share`` (None without a refined piece) and ``class_mean_shortfall`` (own class
    index as text -> ``1 - mean draw of its own legs / their mean distance``, for the classes with a
    bounded value only).
    """
    own_bounds = np.asarray(own["bounds"], dtype=float)
    parent_bounds = np.asarray(parent["bounds"], dtype=float)
    if not (own_bounds[-1] == np.inf and parent_bounds[-1] == np.inf):
        raise ValueError(
            "[popsim.distance_distributions] class refinement needs travel-time classes that end at inf "
            f"(calculate_bounds), got own {own_bounds.tolist()} and purpose {parent_bounds.tolist()}.")
    if max_distance_m is not None and not max_distance_m > 0.0:
        raise ValueError(
            f"[popsim.distance_distributions] class refinement: max_distance_m must be > 0 m, got {max_distance_m!r}.")

    def band_has_weight(band):
        cell = parent["distributions"][band]
        return len(cell["values"]) > 0 and float(np.sum(cell["weights"])) > 0.0

    counts = dict.fromkeys(CLASS_REFINEMENT_COUNT_KEYS, 0)
    bound_counts = None if max_distance_m is None else _empty_distance_bound()
    own_class_of_leg = np.searchsorted(own_bounds, own_legs["travel_time"].to_numpy())
    bounds, cells = [], []
    lower = -np.inf
    for k, (upper, cell) in enumerate(zip(own_bounds, own["distributions"])):
        counts["classes"] += 1
        ends = [*parent_bounds[(parent_bounds > lower) & (parent_bounds < upper)], upper]
        bands = [int(np.searchsorted(parent_bounds, end)) for end in ends]
        factor = None
        if len(ends) == 1:
            reason = "kept_no_inner_bound"
        elif not all(band_has_weight(band) for band in bands):
            reason = "kept_empty_parent_band"
        else:
            rows = _metres_against_pooled(own_legs[own_class_of_leg == k], parent_legs, parent_bounds)
            # skipna=False: a leg in a band without pooled legs must void the factor, not drop out of it.
            metres = float(rows["metres"].sum(skipna=False))
            pooled_metres = float(rows["pooled_metres"].sum(skipna=False))
            factor = metres / pooled_metres if pooled_metres > 0.0 else np.nan
            reason = None if np.isfinite(factor) and factor > 0.0 else "kept_no_factor"
        lower = upper
        if reason is not None:
            counts[reason] += 1
            bounds.append(upper)
            cells.append({key: np.array(value, copy=True) for key, value in cell.items()})
            continue
        counts["refined"] += 1
        counts["sub_classes"] += len(ends)
        piece_mean_m, class_bounded = {}, False
        for end, band in zip(ends, bands):
            source = parent["distributions"][band]
            values = source["values"] * factor
            if bound_counts is not None:
                ceiling = np.maximum(source["values"], max_distance_m)
                bounded = values > ceiling
                values = np.minimum(values, ceiling)
                weights = source["weights"]
                bound_counts["bounded_values"] += int(np.count_nonzero(bounded))
                bound_counts["refined_values"] += int(len(values))
                bound_counts["bounded_weight"] += float(np.sum(weights[bounded]))
                bound_counts["refined_weight"] += float(np.sum(weights))
                class_bounded = class_bounded or bool(bounded.any())
                piece_mean_m[band] = float(np.sum(values * weights) / np.sum(weights))
            bounds.append(end)
            cells.append({"cdf": source["cdf"].copy(), "values": values, "weights": source["weights"].copy()})
        if class_bounded:
            # The own legs of the class draw the mean of the piece their purpose band ends in.
            drawn_metres = float((rows["weight"] * rows["band"].map(piece_mean_m)).sum(skipna=False))
            bound_counts["class_mean_shortfall"][str(k)] = 1.0 - drawn_metres / metres

    if bound_counts is not None:
        bound_counts["bounded_weight_share"] = (bound_counts["bounded_weight"] / bound_counts["refined_weight"]
                                                if bound_counts["refined_weight"] > 0.0 else None)
        counts["distance_bound"] = bound_counts
    entry = {key: copy.deepcopy(value) for key, value in own.items() if key not in ("bounds", "distributions")}
    entry["bounds"] = np.asarray(bounds, dtype=float)
    entry["distributions"] = cells
    return entry, counts


def _refine_subtype_layers(out: dict, layer_legs: dict, df: pd.DataFrame,
                           max_distance_m: float | None = None) -> tuple:
    """Every subtype layer of ``out`` in the travel-time classes of its purpose layer (issue #818).

    ``out`` maps a layer name to ``{mode: entry}``; ``layer_legs`` maps a subtype layer to the legs it
    was built from; ``df`` is the prepared frame the purpose layers were built from (its
    ``following_purpose`` values name them). A layer is refined mode by mode
    (``_refine_mode_classes``, every mode under the same ``max_distance_m``, with or without region
    factors) when it has a legs frame and its purpose (``_purpose_of_layer``) is another layer. A
    mode the purpose layer lacks keeps its classes, counted as ``kept_mode_missing_in_purpose``.
    ``out`` is not changed.

    Returns ``(layers, counts)``: a new dict, in the key order of ``out``, with the refined layers
    and every other layer as it was; ``counts`` holds the totals of ``CLASS_REFINEMENT_COUNT_KEYS``
    and ``kept_mode_missing_in_purpose`` (classes), ``by_layer`` (the same counts per layer and
    mode) and ``untouched_layers`` (layer -> ``"purpose_layer"`` or ``"no_legs_frame"``). With a
    bound, every mode carries its ``distance_bound`` counts and ``counts["distance_bound"]`` sums
    them: ``max_distance_m``, ``bounded_values``, ``refined_values``, ``bounded_weight``,
    ``refined_weight``, ``bounded_weight_share``, ``layer_modes_bounded`` and
    ``max_class_mean_shortfall`` (None when no class is bounded).
    """
    purposes = list(df["following_purpose"].unique())
    count_keys = CLASS_REFINEMENT_COUNT_KEYS + ("kept_mode_missing_in_purpose",)
    layers = dict(out)
    by_layer, untouched = {}, {}
    for layer_name in sorted(out):
        purpose = _purpose_of_layer(layer_name, purposes)
        if purpose == layer_name:
            untouched[layer_name] = "purpose_layer"
            continue
        if layer_name not in layer_legs:
            untouched[layer_name] = "no_legs_frame"
            continue
        if purpose not in out:
            raise ValueError(
                f"[popsim.distance_distributions] class refinement: the subtype layer {layer_name!r} has no "
                f"purpose layer {purpose!r} (layers: {sorted(out)}).")
        legs = layer_legs[layer_name]
        parent_layer = out[purpose]
        refined_layer, by_mode = {}, {}
        for mode, entry in out[layer_name].items():
            if mode not in parent_layer:
                refined_layer[mode] = entry
                n_classes = len(entry["bounds"])
                by_mode[mode] = {**dict.fromkeys(CLASS_REFINEMENT_COUNT_KEYS, 0), "classes": n_classes,
                                 "kept_mode_missing_in_purpose": n_classes}
                if max_distance_m is not None:
                    by_mode[mode]["distance_bound"] = _empty_distance_bound()
                continue
            refined_layer[mode], mode_counts = _refine_mode_classes(
                entry, parent_layer[mode], legs[legs["mode"] == mode],
                df[(df["following_purpose"] == purpose) & (df["mode"] == mode)], max_distance_m=max_distance_m)
            by_mode[mode] = {**mode_counts, "kept_mode_missing_in_purpose": 0}
        layers[layer_name] = refined_layer
        by_layer[layer_name] = by_mode
    totals = {key: sum(cell[key] for modes in by_layer.values() for cell in modes.values()) for key in count_keys}
    result = {**totals, "by_layer": by_layer, "untouched_layers": untouched}
    if max_distance_m is not None:
        blocks = [cell["distance_bound"] for modes in by_layer.values() for cell in modes.values()]
        bounded_weight = sum(block["bounded_weight"] for block in blocks)
        refined_weight = sum(block["refined_weight"] for block in blocks)
        shortfalls = [value for block in blocks for value in block["class_mean_shortfall"].values()]
        result["distance_bound"] = {
            "max_distance_m": float(max_distance_m),
            "bounded_values": sum(block["bounded_values"] for block in blocks),
            "refined_values": sum(block["refined_values"] for block in blocks),
            "bounded_weight": bounded_weight, "refined_weight": refined_weight,
            "bounded_weight_share": bounded_weight / refined_weight if refined_weight > 0.0 else None,
            "layer_modes_bounded": sum(block["bounded_values"] > 0 for block in blocks),
            "max_class_mean_shortfall": max(shortfalls) if shortfalls else None}
    return layers, result


def _log_class_refinement(counts: dict) -> None:
    """Log the refined share of the subtype classes and every reason a class kept its bounds (issue #818).

    WARNING when no class was cut, when a class was kept for an empty purpose band, a missing factor or a
    mode the purpose layer lacks (each means legs of a subtype are missing in its purpose layer), and when a
    subtype layer had no legs frame (a subtype built without passing its legs to the refinement).
    """
    classes, refined = counts["classes"], counts["refined"]
    logger.info(
        "[popsim.distance_distributions] class refinement: %d/%d subtype classes (%.1f%%) cut at the bounds of "
        "their purpose layer into %d classes; kept: %d without a purpose bound inside, %d with a purpose band "
        "without legs, %d without a finite positive factor, %d of a mode the purpose layer lacks",
        refined, classes, 100.0 * refined / classes if classes else 0.0, counts["sub_classes"],
        counts["kept_no_inner_bound"], counts["kept_empty_parent_band"], counts["kept_no_factor"],
        counts["kept_mode_missing_in_purpose"])
    if not refined:
        logger.warning(
            "[popsim.distance_distributions] %s is on, but none of the %d subtype classes was cut: every subtype "
            "layer keeps its own classes (see the kept counts above for the reasons).",
            KEY_SECONDARY_DISTANCE_CLASS_REFINEMENT, classes)
    if (counts["kept_empty_parent_band"] or counts["kept_no_factor"]
            or counts["kept_mode_missing_in_purpose"]):
        logger.warning(
            "[popsim.distance_distributions] class refinement: %d class(es) with a purpose band without legs, %d "
            "without a finite positive factor and %d of a mode the purpose layer lacks kept their own bounds; "
            "each means legs of a subtype are missing in its purpose layer.",
            counts["kept_empty_parent_band"], counts["kept_no_factor"], counts["kept_mode_missing_in_purpose"])
    without_legs = sorted(name for name, reason in counts["untouched_layers"].items() if reason == "no_legs_frame")
    if without_legs:
        logger.warning(
            "[popsim.distance_distributions] class refinement: subtype layer(s) %s have no legs frame and keep "
            "their own classes.", without_legs)


def _log_class_refinement_distance_bound(bound: dict) -> None:
    """Log how often the distance bound capped a scaled value of the refined pieces (issue #818), as a rate.

    ``bound`` is ``counts["distance_bound"]`` of ``_refine_subtype_layers``.
    """
    share = bound["bounded_weight_share"]
    shortfall = bound["max_class_mean_shortfall"]
    logger.info(
        "[popsim.distance_distributions] class refinement bounded at %.0f m: %d of %d refined cell values "
        "(%s of the refined weight) in %d layer-mode(s); largest shortfall of an own class mean: %s",
        bound["max_distance_m"], bound["bounded_values"], bound["refined_values"],
        "n/a" if share is None else f"{100.0 * share:.2f} %", bound["layer_modes_bounded"],
        "none" if shortfall is None else f"{100.0 * shortfall:.2f} %")


def _implied_speed_reference(df: pd.DataFrame) -> dict:
    """Weighted 95 % / 99 % implied speed per mode and travel-time band of the prepared legs (issue #818).

    ``df`` is the prepared, filtered frame every layer is built from (Step 6). The rule lives in
    ``braunschweig.popsim.speed_fit``, next to the count the secondary location stage takes against
    it, so both use one band definition and one speed formula. Logs, per mode, the 99 % speed of every
    band and the bands without one (fewer rated legs than ``SPEED_FIT_MIN_REFERENCE_LEGS``).
    """
    reference = _speed_fit.speed_reference(df)
    for mode, entry in reference.items():
        bands = "; ".join(
            f"{_speed_fit.band_label(band)}: {'n/a' if p99 is None else f'{p99:.1f}'} ({n:,} legs)"
            for band, (p99, n) in enumerate(zip(entry["p99_kmh"], entry["n_legs"])))
        missing = sum(p99 is None for p99 in entry["p99_kmh"])
        logger.info(
            "[popsim.distance_distributions] implied speed reference [%s], 99 %% speed km/h by travel-time band: "
            "%s; %d of %d bands below %d rated legs have none", mode, bands, missing, len(entry["p99_kmh"]),
            _speed_fit.SPEED_FIT_MIN_REFERENCE_LEGS)
    return reference


def _attach_implied_speed_reference(layers_by_name: dict, reference: dict) -> None:
    """Give every mode entry of every layer its mode's reference (a copy) under ``implied_speed_reference``.

    ``layers_by_name`` maps a layer name to ``{mode: entry}``; the mode-keyed legacy result is passed as
    one layer. Only a key is added: ``bounds`` and ``distributions`` are not touched.
    """
    for modes in layers_by_name.values():
        for mode, entry in modes.items():
            entry[_speed_fit.SPEED_FIT_REFERENCE_KEY] = copy.deepcopy(reference[mode])


def _drop_trips_beyond_distance(df: pd.DataFrame, max_distance_m: float) -> pd.DataFrame:
    """Drop trips whose ``distance`` (straight-line metres) exceeds ``max_distance_m``.

    Logs the dropped rate per mode (denominator: that mode's trips before the filter) and a
    total, and RAISES ``ValueError`` naming every mode that loses ALL its trips and the bound --
    the sampler would find no distribution for it and fail late with a misleading KeyError.
    Trips with a missing distance are kept here; Step 5b removes them and counts them.
    """
    if not max_distance_m > 0.0:
        raise ValueError(
            f"[popsim.distance_distributions] max_distance_m must be > 0 m, got {max_distance_m!r}.")
    beyond = df["distance"] > max_distance_m
    kept = df[~beyond].copy()
    for mode, n_mode in df["mode"].value_counts().sort_index().items():
        n_dropped = int((beyond & (df["mode"] == mode)).sum())
        logger.info(
            "[popsim.distance_distributions] trips beyond %.0f m dropped: %d/%d (%.2f%%) [%s]",
            max_distance_m, n_dropped, n_mode, 100.0 * n_dropped / n_mode, mode)
    n_before = len(df)
    logger.info(
        "[popsim.distance_distributions] trips beyond %.0f m dropped in total: %d/%d (%.2f%%) "
        "(eqasim-bs#442)", max_distance_m, int(beyond.sum()), n_before,
        100.0 * int(beyond.sum()) / n_before if n_before else 0.0)
    lost_modes = sorted(set(df["mode"].unique()) - set(kept["mode"].unique()))
    if lost_modes:
        raise ValueError(
            f"[popsim.distance_distributions] no trip left within {max_distance_m:.0f} m for "
            f"mode(s) {lost_modes}: the secondary sampler would find no distance distribution for "
            "them and fail late. Raise max_distance_m or check the MiD distances of these modes.")
    return kept


def run(mid_wege: pd.DataFrame, *, by_purpose: bool = False,
        shop_daily_split: bool = False,
        leisure_subtype_split: bool = False,
        other_subtype_split: bool = False,
        escort_purpose: bool = False,
        explicit_round_trip_purposes: bool = True,
        escort_passive_education: bool = False,
        w_zweck_10_as_leisure: bool = False,
        escort_passive_from_adult: bool = False,
        passive_pair_max_gap_minutes: float = DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
        passive_pair_adult_min_age_years: int = DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
        exclude_rbw_legs: bool = False,
        drop_leading_arrive_home_leg: bool = False,
        codeplan_sentinels: bool = False,
        leisure_unspecified_subtype: bool = False,
        weekday_legs_only: bool = False,
        exclude_no_answer_purpose: bool = False,
        max_distance_m: float | None = None,
        leisure_estimates_without_loops: bool = False,
        region_factors: bool = False,
        region_factor_modes=DEFAULT_SECONDARY_DISTANCE_REGION_FACTOR_MODES,
        region_factor_min_legs: int = DEFAULT_SECONDARY_DISTANCE_REGION_FACTOR_MIN_LEGS,
        class_refinement: bool = False,
        report: dict | None = None) -> dict:
    """Build secondary distance distributions from the MiD 2023 Wege survey.

    This is the pure computational core, factored out of execute() so that
    tests can call it directly without a synpp context.

    Parameters
    ----------
    mid_wege:
        MiD 2023 Wege DataFrame with at least the columns in REQUIRED_COLUMNS.
        All rows are used; caller is responsible for any pre-filtering (e.g.
        restricting to a specific Bundesland). The weight column W_GEW is the
        MiD Wege-Gewicht (Fallzahl-normalised expansion weight).
    by_purpose:
        When False (default), returns the legacy ``{mode: ...}`` structure —
        byte-identical to the pre-refactor output.
        When True, returns ``{purpose: {mode: ...}}`` where purpose is the
        eqasim secondary purpose (``shop``/``leisure``/``other``/``work``/
        ``education``) from ``map_purpose``.
    shop_daily_split:
        When True (and ``by_purpose=True`` and ``W_ZWD`` is present in the
        input frame), adds ``shop_daily`` and ``shop_non_daily`` keys to the
        purpose layer built from the MiD W_ZWD detail codes (501 = daily;
        502/503/504/505 = non-daily). The aggregate ``shop`` key is kept as a
        fallback. If ``W_ZWD`` is absent, a warning is logged and the split is
        skipped silently (no KeyError). Pass False (default) to preserve the
        current behaviour.
    leisure_subtype_split:
        When True (and ``by_purpose=True`` and ``W_ZWD`` is present), adds one key per
        ``purpose_subtype.LEISURE_GROUPS`` entry (``leisure_local``, ``leisure_visit``,
        ``leisure_activity``, ``leisure_excursion``) built from the following_purpose
        == "leisure" legs, grouped by their W_ZWD detail code. The aggregate
        ``leisure`` key is kept as a fallback. If ``W_ZWD`` is absent, a warning is
        logged and the split is skipped silently (mirrors ``shop_daily_split``).
    other_subtype_split:
        When True (and ``by_purpose=True``), adds ``other_escort`` (following_purpose
        == "other" legs with the raw W_ZWECK code in ``purpose_subtype.
        OTHER_ESCORT_ZWECK``; needs only W_ZWECK, not W_ZWD) and, when ``W_ZWD`` is
        also present, ``other_errand_short``/``other_errand_long`` (following_purpose
        == "other" legs with W_ZWECK in ``purpose_subtype.OTHER_ERRAND_ZWECK`` grouped
        by ``purpose_subtype.OTHER_ERRAND_GROUPS``). The aggregate ``other`` key is
        kept as a fallback (it also serves an ``other_rest`` group). If W_ZWD is
        absent, only the errand short/long split is skipped (with a warning);
        ``other_escort`` is still built since it does not depend on W_ZWD.
    escort_purpose:
        When True (issue #201), maps W_ZWECK {6, 13} legs to the dedicated
        "escort" purpose so the purpose layer gains an "escort" key; requires
        by_purpose for a dedicated layer, harmless otherwise.
    escort_passive_education:
        When True (issue #256), the passive escort leg (W_ZWECK 13) maps to
        "education" instead of "escort" (forwarded to ``map_purpose``), so the
        "escort" layer holds only the active W_ZWECK-6 legs. Requires
        ``escort_purpose=True`` (enforced by ``map_purpose``); requires
        by_purpose for a dedicated layer, harmless otherwise. Default False
        keeps the OFF path byte-identical.
    w_zweck_10_as_leisure:
        When True (issue #373, ADR-0111), maps W_ZWECK 10 ("anderer Zweck") to
        the ``"leisure"`` purpose instead of ``"other"`` (forwarded to
        ``map_purpose``), following MiD's own hwzweck1 fold. Default False
        keeps the OFF path byte-identical.
    escort_passive_from_adult:
        When True (issue #372, ADR-0112), a PAIRED passive escort leg (W_ZWECK
        13) takes the purpose derived from the accompanying adult's W_ZWECK
        (forwarded to ``map_purpose``), so those legs land in the distance
        layer of the purpose the plan actually gives them instead of all in
        ``education``. Requires ``escort_purpose=True`` and the MiD Wege
        columns the pairing needs (``H_ID``/``P_ID``/``W_ID``/``W_SZS``/
        ``W_SZM``/``HP_ALTER``; ``load_mid_wege`` loads all of them). Default
        False keeps the OFF path byte-identical.
    passive_pair_max_gap_minutes:
        Maximum |departure-time gap| in MINUTES for that pairing; inert unless
        ``escort_passive_from_adult`` is True.
    passive_pair_adult_min_age_years:
        Minimum age in YEARS (MiD ``HP_ALTER``) for a household member's leg
        to count as a candidate escorting adult in that pairing (forwarded to
        ``map_purpose``); unit years, valid range > 0. Inert unless
        ``escort_passive_from_adult`` is True.
    exclude_rbw_legs:
    drop_leading_arrive_home_leg:
        Issue #373 task 2 (ruling C-R20/C-R21). Restrict the passive-escort
        pairing's CANDIDATE UNIVERSE (both the passive legs it may pair and
        the adult legs it may pair them with) to
        ``trips.legs_kept_by_the_trip_build(mid_wege, exclude_rbw_legs=...,
        drop_leading_arrive_home_leg=...)``, forwarded to ``map_purpose`` as
        ``pairing_candidate_mask``. The trip build itself already drops these
        legs BEFORE it pairs (they never reach ``map_purpose`` there), so its
        pairing naturally agrees with these flags; this stage keeps every leg
        for its OWN distance pool (which is UNAFFECTED by these two flags --
        they only narrow which legs the PAIRING considers; ``weekday_legs_only``
        is the one keyword that DOES narrow the pool, in Step 0a, and because it
        runs first it also removes those legs from the pairing universe below
        regardless of these two flags), so without this
        it could pair a passive leg to a leg the plan never realises (an
        excluded rbW summary leg or a dropped leading arrive-home leg),
        landing the leg's distance under a purpose the plan does not give it.
        Both default False (matching every other flag's code default in this
        function; the byte-identical direct-call behaviour, with the pairing
        considering every leg); ``configure()``/``execute()`` read the SAME
        shared ``KEY_EXCLUDE_RBW_LEGS`` / ``KEY_DROP_LEADING_ARRIVE_HOME_LEG``
        constants ``braunschweig.popsim.trips_stage`` declares, whose
        production default (``configs/base_bs.yml``) is True for both, so a
        full pipeline run resolves the SAME value the trip build uses. Inert
        unless ``escort_passive_from_adult`` is also True.
    codeplan_sentinels:
        When True (issue #242 Task 5, ADR-0113), the leisure_subtype_split /
        other_subtype_split donor pools above are built from
        ``purpose_subtype.leisure_spec(True)`` / ``other_errand_spec(True))``
        instead of the raw ``LEISURE_GROUPS`` / ``OTHER_ERRAND_GROUPS``
        constants, so W_ZWD 799 ("Freizeit k.A.") and 699 ("Erledigung k.A.")
        -- NO-DETAIL codeplan codes -- are excluded from the
        "leisure_activity" / "other_errand_long" donor pool the SAME way
        ``braunschweig.synthesis.locations.secondary_chainsolvers``'s
        deciders exclude them from ESTIMATION. Both consumers read the SAME
        ``purpose_subtype_codeplan_sentinels`` config key and must resolve the
        same value, or a leg the decider labels "leisure_activity" /
        "other_errand_long" would draw its distance from a donor pool that
        still includes the excluded legs. Default False keeps this function's
        OFF path byte-identical to before issue #242 Task 5; inert unless
        ``leisure_subtype_split`` or ``other_subtype_split`` is also True.
    leisure_unspecified_subtype:
        When True (issue #373, ADR-0115), adds the FIFTH leisure subtype layer
        ``leisure_unspecified``: the legs whose RAW MiD purpose code is in
        ``purpose_subtype.LEISURE_UNSPECIFIED_ZWECK`` (W_ZWECK 10, "anderer
        Zweck"). Those legs are leisure only under ``w_zweck_10_as_leisure``
        and never carry a leisure W_ZWD detail code, so the four W_ZWD group
        layers above cannot reach them and they would otherwise land in the
        aggregate "leisure" fallback layer alone. The group is therefore
        defined by W_ZWECK, not by W_ZWD -- it is built whether or not the
        W_ZWD column is present (mirroring ``other_escort``). Requires
        ``leisure_subtype_split`` (the subtype layers only exist there) and,
        to be non-empty, ``w_zweck_10_as_leisure``; ``configure()`` refuses
        that latter contradiction before any stage runs, but only while
        ``secondary_leisure_subtype_split`` is on -- with the split off this
        flag is inert and its value cannot contradict anything. An empty group
        is logged as a WARNING rather than skipped silently. Default False
        keeps this function's OFF path byte-identical.
    weekday_legs_only:
        When True (issue #373, ADR-0116), EVERY layer this function builds is
        estimated on the WEEKDAY DIARY universe -- the legs of
        ``trips.weekday_diary_leg_mask``: the reporting day is in the
        PopulationSim seed's own day filter (``trips.WEEKDAY_DIARY_KERNWO``) and
        the leg is not an rbW summary record. The synthetic population IS a
        weekday and the committed MiD reference tables measure that same
        universe, so without this the layers describe a mixture of weekdays and
        weekends (ADR-0115 "Two universes"). Applied in Step 0a, BEFORE the
        pairing mask of Step 0b and before the purpose mapping, so the aggregate,
        the per-purpose and every subtype layer share ONE universe. Requires the
        MiD Wege columns ``kernwo`` and ``W_RBW``; they are deliberately NOT in
        ``REQUIRED_COLUMNS`` (they are needed only under this flag), and the
        helper raises naming the missing column. Default False keeps this
        function's OFF path byte-identical; ``configure()`` / ``execute()`` read
        the shared ``KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY`` constant (production
        default True), which
        ``braunschweig.synthesis.locations.secondary_chainsolvers`` declares too
        so the deciders' ESTIMATION universe and these layers' donor universe
        cannot diverge.

    max_distance_m:
        Drop trips whose straight-line distance exceeds this many metres BEFORE any
        distribution is built (eqasim-bs#442: the sampler must not reach beyond the
        supplied area; None keeps every trip and the output byte-identical). Unit:
        metres, valid range > 0. The dropped share is logged per mode; a mode left
        without any trip raises ``ValueError`` naming the mode(s) and the bound.
    leisure_estimates_without_loops:
        When True (issue #679, ADR-0207), the leisure subtype layers of Step 8 are built
        without the loop legs (``purpose_subtype.drop_loop_legs``: a stroll or dog walk,
        W_ZWD 710/711, on foot or by bicycle, that is no out-and-back stroll from home), because
        the secondary location stage takes those legs out of the chain under
        ``secondary_loop_zero_displacement``; a car leg with 710/711 and an out-and-back stroll
        stay. The two marks of the out-and-back rule (``purpose_subtype.mark_diary_returns``)
        are read on the whole diary right after Step 2. Only the layer of the group holding
        the loop codes (``leisure_local``) changes; the aggregate ``leisure`` layer, the
        ``leisure_unspecified`` layer and every other purpose keep every leg. A loop mode
        whose layer of that group had legs with the loops and has none without them raises
        ``ValueError`` (the layer cannot be estimated; no fallback to the with-loops layer).
        Inert unless ``leisure_subtype_split`` is True and ``W_ZWD`` is present. Default
        False keeps the output byte-identical; ``configure()`` refuses True without
        ``secondary_leisure_subtype_split`` and ``secondary_loop_zero_displacement``.
    region_factors:
        When True (ADR-0260), each mode of a purpose or subtype layer additionally carries
        ``region_factors`` (RegioStaR-7 type of the home -> factor on the drawn distance, see
        ``_region_factors_by_layer``) and, when ``max_distance_m`` is given, that bound. The
        layers themselves are unchanged. Requires ``by_purpose`` and the MiD column
        ``RegioStaR7``. Default False keeps the output byte-identical.
    region_factor_modes, region_factor_min_legs:
        The scaled modes and the minimum number of MiD legs (> 0) of a cell; inert unless
        ``region_factors`` is True.
    class_refinement:
        When True (issue #818), every subtype layer (``shop_daily``, ``shop_non_daily``, the
        leisure groups, ``leisure_unspecified``, ``other_escort``, the errand groups) takes the
        finer travel-time classes of its purpose layer, class by class, and keeps the mean
        distance of every own class for its own legs through one factor per class
        (``_refine_mode_classes``; Step 9b). A scaled value is bounded by ``max_distance_m``
        the way the sampler bounds a scaled draw (lengthened at most up to it, never cut
        below its own value), so a class with a bounded value keeps slightly less than its
        mean; the counts and every class's shortfall go to the report. The purpose layers,
        the legacy layer and the escort layer are not refined; a class that cannot be refined
        keeps its bounds and is counted with its reason. Runs before the region factors, so a
        refined layer carries its purpose's factors as before. Requires ``by_purpose``.
        Default False keeps the output byte-identical.
    report:
        Optional dict this call fills, always, with ``implied_speed_reference`` (issue #818: per
        mode, the weighted 95 % and 99 % implied speed and the rated legs of each travel-time band,
        ``braunschweig.popsim.speed_fit.speed_reference``; the same dict every layer's mode entry
        carries under that key), with ``class_refinement`` (the counts of
        ``_refine_subtype_layers``) when the classes are refined, with ``region_factors`` (legs
        and factor per cell) when they are estimated, and with the counts of the loop-free
        layers, the content of
        the stage report ``distance_distributions_report.json`` (written by ``execute()``):
        ``leisure_subtype_legs_left_out`` (per loop mode, the leisure legs before the filter,
        left out and kept; ``purpose_subtype.drop_loop_legs``) and
        ``leisure_subtype_layer_legs`` (per leisure group and mode, ``legs_with_loops`` and
        ``legs_without_loops``). Filled only when the leisure subtype layers are built without
        the loops; otherwise left unchanged.

    Returns
    -------
    dict
        When ``by_purpose=False``: ``{mode: {"bounds", "distributions"}}`` —
        the EXACT structure consumed by CustomDistanceSampler (see module
        docstring).
        When ``by_purpose=True``: ``{purpose: {mode: {"bounds",
        "distributions"}}}`` — one inner dict per purpose present in the
        filtered frame.
        In both, every mode entry also carries ``implied_speed_reference`` (issue #818), which
        the samplers do not read.
    """
    # Guard against invalid flag combination: shop_daily_split only takes
    # effect inside the by_purpose branch, so using it without by_purpose
    # silently loses the shop distance split.
    if shop_daily_split and not by_purpose:
        raise ValueError(
            "secondary_shop_daily_split=True requires secondary_distance_by_purpose=True "
            "(the shop daily/non-daily distance layers live inside the per-purpose layer)."
        )
    if leisure_subtype_split and not by_purpose:
        raise ValueError(
            "secondary_leisure_subtype_split=True requires secondary_distance_by_purpose=True "
            "(the leisure subtype distance layers live inside the per-purpose layer)."
        )
    if other_subtype_split and not by_purpose:
        raise ValueError(
            "secondary_other_subtype_split=True requires secondary_distance_by_purpose=True "
            "(the other subtype distance layers live inside the per-purpose layer)."
        )

    if region_factors:
        if not by_purpose:
            raise ValueError(
                "[popsim.distance_distributions] region_factors=True requires by_purpose=True "
                "(the factors belong to the per-purpose layers).")
        if not region_factor_min_legs > 0:
            raise ValueError(
                f"[popsim.distance_distributions] region_factor_min_legs must be > 0, got {region_factor_min_legs!r}.")
        if REGION_TYPE_COLUMN not in mid_wege.columns:
            raise ValueError(
                f"[popsim.distance_distributions] region_factors=True needs the MiD column {REGION_TYPE_COLUMN}.")
    if class_refinement and not by_purpose:
        raise ValueError(
            "[popsim.distance_distributions] class_refinement=True requires by_purpose=True "
            "(the subtype layers and the purpose layers whose classes they take exist only there).")

    missing = [c for c in REQUIRED_COLUMNS if c not in mid_wege.columns]
    if missing:
        raise ValueError(
            f"[popsim.distance_distributions] MiD Wege frame is missing "
            f"required columns: {missing}. "
            f"Available columns: {list(mid_wege.columns[:20])} ..."
        )

    df = mid_wege.copy()

    # --- Step 0a: the weekday diary universe (issue #373, ADR-0116). ----------
    # Every layer this stage builds describes ONE synthetic weekday, so the donor legs are
    # the seed's weekday diaries without rbW summary records -- the SAME universe the
    # committed MiD reference tables measure (scripts/extract_mid_w_zwd_groups.py, whose
    # filter calls the very same helper). Applied BEFORE the pairing mask of Step 0b and
    # before the purpose mapping of Step 1, so the aggregate, the per-purpose and every
    # subtype layer are built from one universe rather than a half-filtered mixture. The
    # helper logs the kept rate with both drop reasons and raises on an empty result or a
    # missing kernwo/W_RBW column (those two are required ONLY on this path, which is why
    # they are not in REQUIRED_COLUMNS).
    #
    # Filtering HERE, before the chain is re-derived, has a second effect that is intended
    # rather than tolerated (ADR-0116 Consequences, controller ruling W5): Step 2 derives
    # preceding_purpose per (H_ID, P_ID) chain from the legs still in the frame, and Step 5
    # then excludes the trips whose BOTH ends are primary activities -- so a chain that
    # contained a dropped leg (a weekend leg, or an rbW summary record sitting inside an
    # otherwise kept diary) has its preceding purposes re-derived without it, and the set of
    # primary-both trips excluded can change with it. Under exclude_rbw_legs=true
    # (production) the trip build drops those very rbW records from the plans, so
    # re-deriving the chain without them moves this donor pool CLOSER to the plan's own leg
    # universe. Do not move this block after Step 2 without meeting that reasoning.
    if weekday_legs_only:
        df = _trips.restrict_to_weekday_diary_legs(
            df, log_tag="[popsim.distance_distributions]")

    # --- Step 0b: restrict the passive-escort pairing's candidate universe -----
    # (issue #373 task 2, ruling C-R20/C-R21). Built BEFORE map_purpose (which does
    # the actual pairing) and BEFORE the primary/secondary filter below, from the
    # SAME helper the trip build's own leg-drop step uses -- see the run() docstring's
    # exclude_rbw_legs/drop_leading_arrive_home_leg entry for the full rationale. A
    # mask is only constructed when at least one flag is True, so the default
    # (both False) leaves pairing_candidate_mask at None and map_purpose takes its
    # byte-identical OFF path (no mask ever built or passed).
    pairing_candidate_mask = None
    if exclude_rbw_legs or drop_leading_arrive_home_leg:
        kept = _trips.legs_kept_by_the_trip_build(
            df, exclude_rbw_legs=exclude_rbw_legs,
            drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        )
        pairing_candidate_mask = pd.Series(df.index.isin(kept.index), index=df.index)
        n_total_legs = len(df)
        n_candidate_legs = int(pairing_candidate_mask.sum())
        logger.info(
            "[popsim.distance_distributions] pairing_candidate_mask "
            "(exclude_rbw_legs=%s, drop_leading_arrive_home_leg=%s): %d/%d legs "
            "(%.1f%%) form the passive-escort pairing's candidate universe; the "
            "DISTANCE POOL itself is unaffected by this mask -- every leg still "
            "contributes its distance under whichever purpose it resolves to.",
            exclude_rbw_legs, drop_leading_arrive_home_leg,
            n_candidate_legs, n_total_legs,
            100.0 * n_candidate_legs / n_total_legs if n_total_legs else 0.0,
        )

    # --- Step 1: map mode and purpose from MiD codes. ----------------------
    df = map_mode(map_purpose(
        df, escort_purpose=escort_purpose,
        escort_passive_education=escort_passive_education,
        explicit_round_trip_purposes=explicit_round_trip_purposes,
        w_zweck_10_as_leisure=w_zweck_10_as_leisure,
        escort_passive_from_adult=escort_passive_from_adult,
        passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
        passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
        pairing_candidate_mask=pairing_candidate_mask,
    ))
    # following_purpose = destination activity.
    df["following_purpose"] = df["purpose"]

    # --- Step 2: derive preceding_purpose (diary-starts-at-home). ----------
    df["preceding_purpose"] = _build_preceding_purpose(df)
    # Loop-free subtype layers (issue #679): an out-and-back stroll (from home, the next diary leg
    # goes home) is no loop and stays in the layers. Its two marks are read HERE, on the whole
    # diary before Step 3 to Step 5 drop any leg: the next leg of a stroll is usually the way home,
    # which is no leisure leg. Only under the switch, so the OFF path keeps its columns.
    mark_returns = leisure_subtype_split and leisure_estimates_without_loops
    if mark_returns:
        from braunschweig.popsim.purpose_subtype import mark_diary_returns
        df = mark_diary_returns(df)

    # --- Step 3: travel_time in seconds, coded clock times rescued (issue #160). ---
    # The clock-time duration, the midnight repair and the wegmin_imp1 rescue of the coded
    # clock times (MiD design codes 99/701, NOT missing at random: rbW summary records of
    # regular commuters) live in ONE helper shared with the secondary-location subtype
    # deciders, so both estimate on the same durations (audit B1). Rows that keep NaN are
    # dropped by the clamp below; the helper logs the observed/imputed/dropped rate.
    df["travel_time"] = _trips.mid_travel_time_seconds(
        df, log_tag="[popsim.distance_distributions]", log=logger)

    # Clamp to positive (zero-duration trips are kept; negative after repair
    # cannot occur but guard against data errors). Rows still NaN here are the
    # unrescued coded-time rows counted/logged as "dropped" above.
    df = df[df["travel_time"] >= 0].copy()

    # --- Step 4: compute euclidean_distance in metres from wegkm_imp. ------
    # wegkm_imp is the MiD imputed routed trip length in kilometres.
    # Dividing by DETOUR_FACTOR gives the straight-line distance in km; x1000 -> m.
    # The guard rejects MiD design codes (>= 9994) and missing/non-positive lengths BEFORE the
    # conversion: unguarded, a refused answer would enter every layer below as a 7,688 km
    # straight-line leg, and a NaN would sit inside the cumulative distribution with its weight
    # attached (ADR-0117). It cannot fire on the 2026-09 delivery, which carries none.
    df["distance"] = _diary_facts.validate_trip_length_km(
        df["wegkm_imp"], log_tag="[popsim.distance_distributions]") * 1000.0 / DETOUR_FACTOR

    # --- Step 4b: bound the pools by the portal threshold (eqasim-bs#442). ------
    # The secondary-location sampler draws a distance from these CDFs and then looks for a
    # location at that distance; a donor trip beyond the routable threshold would send the
    # draw outside the supplied area. Dropped here, BEFORE any layer is built, so the
    # aggregate, per-purpose and every subtype layer share one bounded universe. The chain
    # was derived in Step 2, so removing a leg changes no other leg's preceding_purpose.
    if max_distance_m is not None:
        df = _drop_trips_beyond_distance(df, float(max_distance_m))

    # --- Step 5: select columns needed and filter primary-only trips. ------
    # Keep W_ZWD when present: needed by Task 5 (shop daily split) and
    # by the byte-identical test which replicates this selection exactly.
    keep_cols = ["mode", "travel_time", "distance", "W_GEW",
                 "preceding_purpose", "following_purpose"]
    for opt_col in _OPTIONAL_COLUMNS:
        if opt_col in df.columns:
            keep_cols.append(opt_col)
    if mark_returns:
        keep_cols.extend(["starts_at_home", "way_home_follows"])
    if region_factors:
        keep_cols.append(REGION_TYPE_COLUMN)
    df = df[keep_cols].rename(columns={"W_GEW": "weight"})

    # Replicate the default stage filter exactly (see PRIMARY_ACTIVITIES):
    # exclude trips where BOTH ends are primary activities.
    is_primary_both = (
        df["preceding_purpose"].isin(PRIMARY_ACTIVITIES) &
        df["following_purpose"].isin(PRIMARY_ACTIVITIES)
    )
    n_before = len(df)
    df = df[~is_primary_both]
    n_after = len(df)
    n_excluded = n_before - n_after

    logger.info(
        "[popsim.distance_distributions] total trips: %d; "
        "primary-only excluded: %d (%.1f%%); secondary included: %d",
        n_before, n_excluded,
        100.0 * n_excluded / n_before if n_before > 0 else 0.0,
        n_after,
    )

    # --- Step 5b: drop legs that cannot inform a distance pool (ADR-0117). ---
    # Two separate reasons, counted separately because they mean different things:
    #   * NO-ANSWER PURPOSE (flag-gated): the respondent did not say why they travelled
    #     (W_ZWECK 99). The leg is a real trip and the trip build still gives it the "other"
    #     purpose, but it must not shape what "other" trips LOOK like -- otherwise 2.8 % of the
    #     "other" pool is legs whose purpose is unknown, and every share estimated on it is
    #     diluted by a non-answer. Excluding them here renormalises the pools over legs whose
    #     purpose is actually known.
    #   * MISSING DISTANCE (always): a leg without a usable length cannot contribute a length.
    #     validate_trip_length_km already RAISED on the impossible values (design codes,
    #     non-positive); what can still be NaN here is a structurally unsurveyed leg, and such a
    #     leg must not sit inside a cumulative distribution with its weight attached.
    # Both run AFTER the chain has been derived (Step 2) and after the primary-both filter
    # (Step 5), so neither changes any other leg's preceding_purpose.
    n_before_pool = len(df)
    if exclude_no_answer_purpose:
        if "W_ZWECK" not in df.columns:
            raise ValueError(
                "[popsim.distance_distributions] exclude_no_answer_purpose=True needs the raw "
                "W_ZWECK column (it names the no-answer legs), but it is absent from the frame; "
                "the exclusion cannot be applied and must not be skipped silently.")
        is_no_answer = pd.to_numeric(df["W_ZWECK"], errors="coerce") == _trips.W_ZWECK_NO_ANSWER_CODE
        n_no_answer = int(is_no_answer.sum())
        logger.info(
            "[popsim.distance_distributions] no-answer purpose (W_ZWECK %d) legs excluded from "
            "every donor pool: %d/%d legs (%.2f%%)", _trips.W_ZWECK_NO_ANSWER_CODE, n_no_answer,
            n_before_pool, 100.0 * n_no_answer / n_before_pool if n_before_pool else float("nan"))
        df = df[~is_no_answer]
    n_missing_distance = int(df["distance"].isna().sum())
    if n_missing_distance:
        logger.info(
            "[popsim.distance_distributions] legs without a usable length excluded from every "
            "donor pool: %d/%d (%.2f%%)", n_missing_distance, len(df),
            100.0 * n_missing_distance / len(df) if len(df) else float("nan"))
        df = df[df["distance"].notna()]
    if len(df) == 0:
        raise ValueError(
            "[popsim.distance_distributions] no leg survives the donor-pool filters "
            f"({n_before_pool} before); the distance distributions would be empty.")

    # --- Step 5c: the implied speed reference (issue #818). --------------------
    # From the same prepared legs every layer below is built from, once, so every layer of a mode
    # carries the same reference. Always computed: it adds a key to each mode entry and changes
    # nothing the sampler reads.
    speed_reference = _implied_speed_reference(df)
    if report is not None:
        report["implied_speed_reference"] = speed_reference

    # --- Step 6: build per-mode (or per-purpose × mode) distributions. ------
    if not by_purpose:
        # Legacy path: build over the whole filtered frame.
        # _build_mode_distributions replicates the exact Step-6 logic that was
        # inlined here before the refactor; by_purpose=False is byte-identical
        # in bounds, values, weights and cdf (only the reference key is added).
        legacy = _build_mode_distributions(df)
        _attach_implied_speed_reference({"": legacy}, speed_reference)
        return legacy

    # Purpose layer: split by following_purpose, then build per-mode within each.
    out = {}
    # The legs each subtype layer below is built from, by layer name: the class refinement
    # (Step 9b) weighs a subtype's own legs against its purpose layer. References only.
    layer_legs = {}
    for purpose in df["following_purpose"].unique():
        pdf = df[df["following_purpose"] == purpose]
        if len(pdf) == 0:
            continue
        out[purpose] = _build_mode_distributions(pdf)

    logger.info(
        "[popsim.distance_distributions] purpose-layer built for purposes: %s",
        sorted(out.keys()),
    )

    # --- Step 7: shop daily / non-daily sub-distributions (Task 5). ----------
    # When both flags are set and W_ZWD survived the column selection, build
    # separate distributions for daily (501) and non-daily (502-505) shop legs.
    # The aggregate "shop" key is KEPT so downstream callers without the split
    # can still use it as a fallback.
    if shop_daily_split:
        if "W_ZWD" not in df.columns:
            logger.warning(
                "[popsim.distance_distributions] shop_daily_split=True but "
                "W_ZWD column is absent from the Wege frame; skipping the "
                "daily/non-daily split."
            )
        else:
            from braunschweig.popsim.shop_subtype import (
                SHOP_DAILY_W_ZWD,
                SHOP_NONDAILY_W_ZWD,
            )
            shop_df = df[df["following_purpose"] == "shop"]
            daily_df = shop_df[shop_df["W_ZWD"].isin(SHOP_DAILY_W_ZWD)]
            nondaily_df = shop_df[shop_df["W_ZWD"].isin(SHOP_NONDAILY_W_ZWD)]
            if len(daily_df):
                out["shop_daily"] = _build_mode_distributions(daily_df)
                layer_legs["shop_daily"] = daily_df
            if len(nondaily_df):
                out["shop_non_daily"] = _build_mode_distributions(nondaily_df)
                layer_legs["shop_non_daily"] = nondaily_df
            logger.info(
                "[popsim.distance_distributions] shop split: "
                "daily=%d legs, non_daily=%d legs",
                len(daily_df),
                len(nondaily_df),
            )

    # --- Step 8: leisure subtype sub-distributions (Task 3, issue #127). -----
    # Splits following_purpose == "leisure" legs by their W_ZWD detail code into
    # the groups defined in purpose_subtype.leisure_spec(codeplan_sentinels)
    # (local/visit/activity/excursion; see codeplan_sentinels above for the
    # 799 "Freizeit k.A." sentinel treatment). The aggregate "leisure" key is
    # KEPT so downstream callers without the split can still use it as a
    # fallback (mirrors the shop split above).
    if leisure_subtype_split:
        if "W_ZWD" not in df.columns:
            logger.warning(
                "[popsim.distance_distributions] leisure_subtype_split=True but "
                "W_ZWD column is absent from the Wege frame; skipping the "
                "leisure subtype split."
            )
        else:
            from braunschweig.popsim.purpose_subtype import leisure_spec

            # leisure_spec(codeplan_sentinels) selects LEISURE_SPEC_CODEPLAN
            # (799 "Freizeit k.A." excluded as a NO-DETAIL sentinel) or the
            # unchanged LEISURE_SPEC by identity -- see the codeplan_sentinels
            # docstring parameter above.
            leisure_groups = leisure_spec(codeplan_sentinels).groups
            leisure_df = df[df["following_purpose"] == "leisure"]
            # Loop-free subtype layers (issue #679): the strolls and dog walks on foot or by
            # bicycle leave the chain under secondary_loop_zero_displacement, so the legs the
            # model still places draw from layers without them. Only these subtype layers are
            # built from the reduced frame; the aggregate "leisure" layer above and Step 8b keep
            # every leg.
            subtype_df = leisure_df
            if leisure_estimates_without_loops:
                from braunschweig.popsim.purpose_subtype import LOOP_CODES, drop_loop_legs
                subtype_df, left_out = drop_loop_legs(
                    leisure_df, log_tag="[popsim.distance_distributions] leisure subtype layers:")
                layer_counts = {}
            for group_name, codes in leisure_groups.items():
                group_df = subtype_df[subtype_df["W_ZWD"].isin(codes)]
                logger.info(
                    "[popsim.distance_distributions] leisure subtype %s: %d legs",
                    group_name, len(group_df),
                )
                if leisure_estimates_without_loops:
                    with_loops = leisure_df[leisure_df["W_ZWD"].isin(codes)]
                    layer_counts[group_name] = {
                        mode: {"legs_with_loops": int((with_loops["mode"] == mode).sum()),
                               "legs_without_loops": int((group_df["mode"] == mode).sum())}
                        for mode in sorted(with_loops["mode"].unique())}
                    # Only a group holding loop codes can lose legs to the filter.
                    if set(codes) & LOOP_CODES:
                        _require_loop_modes_kept(group_name, layer_counts[group_name])
                if len(group_df):
                    out[group_name] = _build_mode_distributions(group_df)
                    layer_legs[group_name] = group_df
            if leisure_estimates_without_loops and report is not None:
                report["leisure_subtype_legs_left_out"] = left_out
                report["leisure_subtype_layer_legs"] = layer_counts

        # --- Step 8b: the fifth leisure subtype (issue #373, ADR-0115). ------
        # Deliberately OUTSIDE the W_ZWD branch above: this group is defined by
        # the RAW W_ZWECK code, not by a detail code, so -- exactly like
        # "other_escort" in Step 9 -- it is still built when W_ZWD is absent.
        # It differs from Step 9 in the other direction: Step 9 warns and SKIPS
        # when W_ZWECK is absent, because its split is one optional refinement of
        # a layer ("other") that exists either way, whereas here the flag being
        # on IS the request for this layer and there is no W_ZWD path that could
        # still produce it -- so a missing W_ZWECK RAISES rather than silently
        # leaving every code-10 leg on the aggregate fallback.
        if leisure_unspecified_subtype:
            from braunschweig.popsim.purpose_subtype import LEISURE_UNSPECIFIED_GROUP

            unspecified_distributions = _build_leisure_unspecified_layer(df, layer_legs=layer_legs)
            if unspecified_distributions is not None:
                out[LEISURE_UNSPECIFIED_GROUP] = unspecified_distributions

    # --- Step 9: other subtype sub-distributions (Task 3, issue #127). -------
    # other_escort only needs the raw W_ZWECK code (Bringen/Holen has no W_ZWD
    # detail); other_errand_short/long additionally need W_ZWD. The aggregate
    # "other" key is KEPT as a fallback (it also serves an other_rest group).
    if other_subtype_split:
        if "W_ZWECK" not in df.columns:
            logger.warning(
                "[popsim.distance_distributions] other_subtype_split=True but "
                "W_ZWECK column is absent from the Wege frame; skipping the "
                "other subtype split entirely (other_escort also needs it)."
            )
        else:
            from braunschweig.popsim.purpose_subtype import (
                OTHER_ERRAND_ZWECK,
                OTHER_ESCORT_ZWECK,
                other_errand_spec,
            )

            other_df = df[df["following_purpose"] == "other"]

            if escort_purpose and len(other_df[other_df["W_ZWECK"].isin(OTHER_ESCORT_ZWECK)]) == 0:
                logger.info(
                    "[popsim.distance_distributions] escort_purpose ON: no W_ZWECK-6 "
                    "legs remain under following_purpose == 'other'; the internal "
                    "'other_escort' subtype layer is expectedly empty and skipped."
                )

            escort_df = other_df[other_df["W_ZWECK"].isin(OTHER_ESCORT_ZWECK)]
            logger.info(
                "[popsim.distance_distributions] other subtype other_escort: %d legs",
                len(escort_df),
            )
            if len(escort_df):
                out["other_escort"] = _build_mode_distributions(escort_df)
                layer_legs["other_escort"] = escort_df

            if "W_ZWD" not in df.columns:
                logger.warning(
                    "[popsim.distance_distributions] other_subtype_split=True but "
                    "W_ZWD column is absent from the Wege frame; skipping the "
                    "other_errand_short/long split (other_escort was still built "
                    "since it does not depend on W_ZWD)."
                )
            else:
                # other_errand_spec(codeplan_sentinels) selects
                # OTHER_ERRAND_SPEC_CODEPLAN (699 "Erledigung k.A." excluded as
                # a NO-DETAIL sentinel) or the unchanged OTHER_ERRAND_SPEC by
                # identity -- see the codeplan_sentinels docstring parameter.
                other_errand_groups = other_errand_spec(codeplan_sentinels).groups
                errand_df = other_df[other_df["W_ZWECK"].isin(OTHER_ERRAND_ZWECK)]
                for group_name, codes in other_errand_groups.items():
                    group_df = errand_df[errand_df["W_ZWD"].isin(codes)]
                    logger.info(
                        "[popsim.distance_distributions] other subtype %s: %d legs",
                        group_name, len(group_df),
                    )
                    if len(group_df):
                        out[group_name] = _build_mode_distributions(group_df)
                        layer_legs[group_name] = group_df

    # --- Step 9b: subtype layers in the classes of their purpose layer (issue #818). ---
    # A small subtype layer has few, wide travel-time classes (200 legs each); its purpose layer,
    # built from the same legs and more, is finer. Each own class is cut at the purpose bounds
    # inside it and keeps its MiD level through one factor (_refine_mode_classes). BEFORE Step
    # 10: the region factors are estimated on the purpose layers, which are never refined, and
    # then attached to every layer, so a refined subtype carries its purpose's factors and
    # max_distance_m exactly as an unrefined one does.
    # The scaled values obey the distance bound of Step 4b, the way the sampler bounds every scaled
    # draw, so a refined layer holds no value the bound dropped from the survey.
    if class_refinement:
        out, refinement_counts = _refine_subtype_layers(
            out, layer_legs, df, max_distance_m=None if max_distance_m is None else float(max_distance_m))
        _log_class_refinement(refinement_counts)
        if "distance_bound" in refinement_counts:
            _log_class_refinement_distance_bound(refinement_counts["distance_bound"])
        if report is not None:
            report["class_refinement"] = refinement_counts

    # --- Step 10: distance level by home region type (ADR-0260). ---------------
    if region_factors:
        counts = _attach_region_factors(out, df, modes=tuple(region_factor_modes),
                                        min_legs=int(region_factor_min_legs), max_distance_m=max_distance_m)
        if report is not None:
            report["region_factors"] = counts

    # Step 5c's reference, into every purpose and subtype layer.
    _attach_implied_speed_reference(out, speed_reference)
    return out


def configure(context):
    """Declare stage dependencies: MiD Wege path + random_seed + purpose/shop flags."""
    from braunschweig.popsim.stage.config_keys import (
        DEFAULT_DROP_LEADING_ARRIVE_HOME_LEG, DEFAULT_ESCORT_PASSIVE_FROM_ADULT,
        DEFAULT_EXCLUDE_RBW_LEGS, DEFAULT_LEISURE_UNSPECIFIED_SUBTYPE,
        DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
        DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES,
        DEFAULT_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS,
        DEFAULT_EXCLUDE_NO_ANSWER_PURPOSE_LEGS,
        DEFAULT_SECONDARY_MID_WEEKDAY_LEGS_ONLY, DEFAULT_W_ZWECK_10_AS_LEISURE,
        DEFAULT_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS,
        DEFAULT_SECONDARY_LOOP_ZERO_DISPLACEMENT,
        KEY_DROP_LEADING_ARRIVE_HOME_LEG, KEY_ESCORT_PASSIVE_FROM_ADULT,
        KEY_EXCLUDE_RBW_LEGS, KEY_LEISURE_UNSPECIFIED_SUBTYPE,
        KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS, KEY_PASSIVE_PAIR_MAX_GAP_MINUTES,
        KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS,
        KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS,
        KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS, KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT,
        KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY, KEY_W_ZWECK_10_AS_LEISURE,
        DEFAULT_SECONDARY_DISTANCE_REGION_FACTORS, KEY_SECONDARY_DISTANCE_REGION_FACTOR_MIN_LEGS,
        KEY_SECONDARY_DISTANCE_REGION_FACTOR_MODES, KEY_SECONDARY_DISTANCE_REGION_FACTORS,
        DEFAULT_SECONDARY_DISTANCE_CLASS_REFINEMENT,
        configure_mid_leg_repairs, require_loop_free_estimate_prerequisites, require_positive,
    )
    context.config("braunschweig.population.popsim.mid_dir")
    # random_seed is not consumed here (the default stage also does not use one)
    # but we declare it for consistent config validation across popsim stages.
    context.config("random_seed")
    context.config("secondary_distance_by_purpose", False)
    # Distance level by home region type (ADR-0260), inert without the purpose layers.
    context.config(KEY_SECONDARY_DISTANCE_REGION_FACTORS, DEFAULT_SECONDARY_DISTANCE_REGION_FACTORS)
    context.config(KEY_SECONDARY_DISTANCE_REGION_FACTOR_MODES,
                   list(DEFAULT_SECONDARY_DISTANCE_REGION_FACTOR_MODES))
    require_positive(
        KEY_SECONDARY_DISTANCE_REGION_FACTOR_MIN_LEGS,
        context.config(KEY_SECONDARY_DISTANCE_REGION_FACTOR_MIN_LEGS,
                       DEFAULT_SECONDARY_DISTANCE_REGION_FACTOR_MIN_LEGS))
    # Subtype layers in the travel-time classes of their purpose layer (issue #818, ADR-0268): the
    # layer builder raises without the purpose layers. The code default stays off; production sets it
    # on in configs/base_bs.yml.
    context.config(KEY_SECONDARY_DISTANCE_CLASS_REFINEMENT, DEFAULT_SECONDARY_DISTANCE_CLASS_REFINEMENT)
    context.config("secondary_shop_daily_split", False)
    # Captured because the leisure_unspecified_subtype guard below is scoped to it
    # (the fifth subtype only exists inside the leisure subtype layers).
    leisure_subtype_split = context.config("secondary_leisure_subtype_split", False)
    context.config("secondary_other_subtype_split", False)
    # No-detail ("keine Angabe") W_ZWD codeplan sentinel treatment (issue #242
    # Task 5, ADR-0113). Key/default declared ONCE in config_keys (see that
    # module's comment on KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS) and imported
    # here rather than retyped, because
    # braunschweig.synthesis.locations.secondary_chainsolvers ALSO declares
    # this exact key -- both stages must resolve the SAME value (the
    # leisure_activity / other_errand_long donor pool built here must exclude
    # exactly the legs the chainsolver deciders' estimation excludes, or a leg
    # placed under one label draws its distance from a donor pool built for a
    # different label). Declared UNCONDITIONALLY (like the two split flags
    # above) so an all-flags-off config never needs it; inert unless
    # leisure_subtype_split or other_subtype_split is also True. The
    # production value is also set in configs/base_bs.yml (issue #242 Task 7).
    context.config(KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS, DEFAULT_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS)
    # The fifth leisure subtype (issue #373, ADR-0115). Same shared-key reasoning
    # as the codeplan sentinels above: this stage builds the leisure_unspecified
    # DISTANCE layer while
    # braunschweig.synthesis.locations.secondary_chainsolvers estimates the
    # decider that labels legs with it, so both must resolve the SAME value or a
    # leg labelled leisure_unspecified would find no layer built for it (and fall
    # back to the aggregate "leisure" pool), or a layer would be built that no leg
    # ever draws from. Declared UNCONDITIONALLY (like the split flags above);
    # inert unless leisure_subtype_split is also True.
    leisure_unspecified_subtype = context.config(
        KEY_LEISURE_UNSPECIFIED_SUBTYPE, DEFAULT_LEISURE_UNSPECIFIED_SUBTYPE)
    context.config("escort_purpose", False)
    # Issue #241 / ADR-0091: the same W_ZWECK 14/15/16 mapping as the trip build, so the
    # distance layers follow the A/B switch (audit B6). A literal, not an import: this stage
    # does not hash the defining module (tests/test_trip_flag_declaration_parity.py pins it).
    context.config("explicit_round_trip_purposes", True)
    context.config(KEY_ESCORT_PASSIVE_EDUCATION, DEFAULT_ESCORT_PASSIVE_EDUCATION)
    # W_ZWECK 10 "anderer Zweck" -> leisure (issue #373, ADR-0111): a SHARED
    # key/default constant, like the plan-structure flags elsewhere -- the
    # distance layers must count the same W_ZWECK codes as leisure that the
    # trip build does, or a "leisure" distance distribution is built from a
    # different set of legs than the plan actually realises.
    w_zweck_10_as_leisure = context.config(
        KEY_W_ZWECK_10_AS_LEISURE, DEFAULT_W_ZWECK_10_AS_LEISURE)
    # Configure-time contradiction guard (issue #373, ADR-0115), same shape as the
    # C-R22 guard in braunschweig.popsim.trips_stage.configure: fail the whole DAG
    # before any stage executes rather than after hours of upstream compute. With
    # the fold off, no W_ZWECK-10 leg reaches following_purpose "leisure", so the
    # leisure_unspecified class would be estimated by the chainsolver decider but
    # never have a donor pool here -- a silently empty layer, exactly what the
    # fallback-transparency rule forbids.
    #
    # SCOPED to secondary_leisure_subtype_split (ruling R8): without the split
    # there are no leisure subtype layers at all, so leisure_unspecified_subtype
    # is inert and its value cannot contradict anything -- config_keys states the
    # same ("effective only with secondary_leisure_subtype_split on"). Raising
    # unscoped would abort every split-off configuration that legitimately sets
    # w_zweck_10_as_leisure false (the popsim_open fixtures do), for a flag that
    # does nothing there.
    if (bool(leisure_subtype_split) and bool(leisure_unspecified_subtype)
            and not bool(w_zweck_10_as_leisure)):
        raise ValueError(
            f"[popsim.distance_distributions] {KEY_LEISURE_UNSPECIFIED_SUBTYPE}: true requires "
            f"{KEY_W_ZWECK_10_AS_LEISURE}: true when secondary_leisure_subtype_split is on -- "
            "with the fold off no W_ZWECK-10 leg is leisure, so the leisure_unspecified class "
            f"would be estimated but never realised. Set both or disable "
            f"{KEY_LEISURE_UNSPECIFIED_SUBTYPE}."
        )
    # Loop-free leisure subtype layers (issue #679, ADR-0207): shared key/default constants, since
    # the secondary location stage's leisure decider must leave out the same loop legs. Declared
    # unconditionally; the loop placement switch is declared only when this one is on, because only
    # the guard reads it here (this stage's output does not depend on it otherwise).
    if context.config(KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS,
                      DEFAULT_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS):
        require_loop_free_estimate_prerequisites(
            leisure_subtype_split=bool(leisure_subtype_split),
            loop_zero_displacement=bool(context.config(
                KEY_SECONDARY_LOOP_ZERO_DISPLACEMENT, DEFAULT_SECONDARY_LOOP_ZERO_DISPLACEMENT)),
            stage_tag="[popsim.distance_distributions]")
    # Passive escort leg -> the accompanying adult's purpose (issue #372, ADR-0112),
    # declared with the SHARED key/default constants for the same reason: a passive leg
    # the trip build sends to "shop" must contribute to the SHOP distance distribution,
    # not to the education one, or the sampler draws its distance from the wrong layer.
    # Declared default False; the production true is added to configs/base_bs.yml by task 7
    # (see config_keys for the one statement of both defaults).
    context.config(KEY_ESCORT_PASSIVE_FROM_ADULT, DEFAULT_ESCORT_PASSIVE_FROM_ADULT)
    # require_positive (issue #409 range-guard follow-up): both pairing parameters are
    # documented "valid range > 0"; validating the resolved value at DAG-build time turns a
    # bad YAML into a synpp failure within seconds instead of a value silently reaching
    # braunschweig.popsim.escort_pairing.pair_passive_legs unchecked.
    require_positive(
        KEY_PASSIVE_PAIR_MAX_GAP_MINUTES,
        context.config(KEY_PASSIVE_PAIR_MAX_GAP_MINUTES, DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES),
    )
    # ... and the pairing's adult-age floor (issue #409 follow-up), the SAME shared
    # key/default constants the trip build declares: a leg the plan pairs (and sends to
    # "shop") must contribute to the shop layer here too, which it only does if both
    # stages pair against the same candidate adults. Unit: years; default 18 = production.
    require_positive(
        KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
        context.config(KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS,
                       DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS),
    )
    # Passive-escort pairing candidate universe (issue #373 task 2, ruling C-R20/C-R21):
    # the SAME shared key/default constants braunschweig.popsim.trips_stage declares, so
    # this stage's pairing agrees with the trip build's about which legs even exist to be
    # paired (see run()'s exclude_rbw_legs/drop_leading_arrive_home_leg docstring entry).
    # Declaring them here does NOT change this stage's own leg-drop behaviour -- the
    # distance pool still includes every leg regardless of these two flags' value.
    context.config(KEY_EXCLUDE_RBW_LEGS, DEFAULT_EXCLUDE_RBW_LEGS)
    context.config(KEY_DROP_LEADING_ARRIVE_HOME_LEG, DEFAULT_DROP_LEADING_ARRIVE_HOME_LEG)
    configure_mid_leg_repairs(context)
    # The WEEKDAY DIARY estimation universe (issue #373, ADR-0116). Same shared-key reasoning
    # as the codeplan sentinels and the fifth leisure subtype above:
    # braunschweig.synthesis.locations.secondary_chainsolvers declares this identical key for
    # its three MiD-based subtype deciders, and the two must resolve the SAME value -- the
    # decider labels a leg and this stage builds that label's donor pool, so a disagreement
    # would pair a label estimated on one leg universe with distances drawn from another.
    # Declared UNCONDITIONALLY (like the split flags above) so an all-flags-off config never
    # needs it; it applies to every layer this stage builds, including the aggregate one.
    context.config(KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY,
                   DEFAULT_SECONDARY_MID_WEEKDAY_LEGS_ONLY)
    # exclude_no_answer_purpose_legs (ADR-0117), shared with the same stage for the same
    # reason: a leg whose MAIN purpose is the MiD no-answer code must not shape what the
    # purposes it is NOT an answer about look like. Declared unconditionally, since it
    # applies to every layer this stage builds, the aggregate one included.
    context.config(KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS,
                   DEFAULT_EXCLUDE_NO_ANSWER_PURPOSE_LEGS)
    # Portal-trip guard rail 1 (eqasim-bs#442): bound the distance CDFs by the portal threshold
    # so the secondary sampler never draws a distance beyond the supplied area. Shared key and
    # default constants (config_keys is the one home); inert when the feature is disabled.
    from braunschweig.synthesis.portal_trips.config_keys import (
        DEFAULT_ENABLED as PORTAL_DEFAULT_ENABLED, DEFAULT_MAX_ROUTABLE_DISTANCE_M,
        KEY_ENABLED as PORTAL_KEY_ENABLED, KEY_MAX_ROUTABLE_DISTANCE_M)
    context.config(PORTAL_KEY_ENABLED, PORTAL_DEFAULT_ENABLED)
    context.config(KEY_MAX_ROUTABLE_DISTANCE_M, DEFAULT_MAX_ROUTABLE_DISTANCE_M)


def execute(context):
    """Load MiD Wege and build secondary distance distributions.

    Returns the same structure as the default
    synthesis.population.spatial.secondary.distance_distributions stage so that
    synthesis.population.spatial.secondary.locations (and CustomDistanceSampler)
    can consume it without modification.
    """
    from braunschweig.popsim.mid import donor as mid_donor
    from braunschweig.popsim.stage.config_keys import (
        mid_leg_repair_options,
        KEY_DROP_LEADING_ARRIVE_HOME_LEG, KEY_ESCORT_PASSIVE_FROM_ADULT,
        KEY_EXCLUDE_RBW_LEGS, KEY_LEISURE_UNSPECIFIED_SUBTYPE,
        KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS, KEY_PASSIVE_PAIR_MAX_GAP_MINUTES,
        KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS,
        KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS, KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS,
        KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY, KEY_W_ZWECK_10_AS_LEISURE,
        KEY_SECONDARY_DISTANCE_REGION_FACTOR_MIN_LEGS, KEY_SECONDARY_DISTANCE_REGION_FACTOR_MODES,
        KEY_SECONDARY_DISTANCE_REGION_FACTORS,
    )
    from braunschweig.synthesis.portal_trips.config_keys import (
        KEY_ENABLED as PORTAL_KEY_ENABLED, KEY_MAX_ROUTABLE_DISTANCE_M)

    mid_dir = context.config("braunschweig.population.popsim.mid_dir")
    by_purpose = context.config("secondary_distance_by_purpose")
    shop_daily_split = context.config("secondary_shop_daily_split")
    leisure_subtype_split = context.config("secondary_leisure_subtype_split")
    other_subtype_split = context.config("secondary_other_subtype_split")
    codeplan_sentinels = bool(context.config(KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS))
    leisure_unspecified_subtype = bool(context.config(KEY_LEISURE_UNSPECIFIED_SUBTYPE))
    escort_purpose = context.config("escort_purpose")
    explicit_round_trip_purposes = bool(context.config("explicit_round_trip_purposes"))
    escort_passive_education = context.config(KEY_ESCORT_PASSIVE_EDUCATION)
    w_zweck_10_as_leisure = bool(context.config(KEY_W_ZWECK_10_AS_LEISURE))
    escort_passive_from_adult = bool(context.config(KEY_ESCORT_PASSIVE_FROM_ADULT))
    passive_pair_max_gap_minutes = float(context.config(KEY_PASSIVE_PAIR_MAX_GAP_MINUTES))
    passive_pair_adult_min_age_years = int(
        context.config(KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS))
    exclude_rbw_legs = bool(context.config(KEY_EXCLUDE_RBW_LEGS))
    drop_leading_arrive_home_leg = bool(context.config(KEY_DROP_LEADING_ARRIVE_HOME_LEG))
    # One-argument execute-context read (the key and its default are declared in configure()).
    weekday_legs_only = bool(context.config(KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY))
    exclude_no_answer_purpose = bool(context.config(KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS))
    # Straight-line metres; None (feature disabled) keeps every donor trip.
    max_distance_m = (float(context.config(KEY_MAX_ROUTABLE_DISTANCE_M))
                      if context.config(PORTAL_KEY_ENABLED) else None)
    # Loop-free leisure subtype layers (issue #679); declared in configure().
    leisure_estimates_without_loops = bool(
        context.config(KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS))
    region_factors = bool(by_purpose and context.config(KEY_SECONDARY_DISTANCE_REGION_FACTORS))
    # Declared in configure(). Passed through as configured, not masked by by_purpose like the region
    # factors: a requested refinement without the purpose layers makes run() raise instead of being
    # dropped silently (CLAUDE.md "Fallback transparency").
    class_refinement = bool(context.config(KEY_SECONDARY_DISTANCE_CLASS_REFINEMENT))
    region_options = {}
    if region_factors:
        region_options = {
            "region_factors": True,
            "region_factor_modes": tuple(context.config(KEY_SECONDARY_DISTANCE_REGION_FACTOR_MODES)),
            "region_factor_min_legs": int(context.config(KEY_SECONDARY_DISTANCE_REGION_FACTOR_MIN_LEGS))}

    logger.info(
        "[popsim.distance_distributions] loading MiD Wege from %s", mid_dir
    )
    mid_wege = mid_donor.load_mid_wege(mid_dir, **mid_leg_repair_options(context))
    logger.info(
        "[popsim.distance_distributions] loaded %d MiD trips", len(mid_wege)
    )
    # Stage report (coding standards "Validation and quality control"): the implied speed reference
    # (always, issue #818), the legs the loop-free leisure subtype layers left out and the region
    # factor cells. The switch value is recorded while one of the two switches is on.
    report = {}
    if leisure_estimates_without_loops or region_factors:
        report[KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS] = leisure_estimates_without_loops
    distributions = run(
        mid_wege,
        by_purpose=by_purpose,
        shop_daily_split=shop_daily_split,
        leisure_subtype_split=leisure_subtype_split,
        other_subtype_split=other_subtype_split,
        escort_purpose=escort_purpose,
        escort_passive_education=escort_passive_education,
        explicit_round_trip_purposes=explicit_round_trip_purposes,
        w_zweck_10_as_leisure=w_zweck_10_as_leisure,
        escort_passive_from_adult=escort_passive_from_adult,
        passive_pair_max_gap_minutes=passive_pair_max_gap_minutes,
        passive_pair_adult_min_age_years=passive_pair_adult_min_age_years,
        exclude_rbw_legs=exclude_rbw_legs,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg,
        codeplan_sentinels=codeplan_sentinels,
        leisure_unspecified_subtype=leisure_unspecified_subtype,
        weekday_legs_only=weekday_legs_only,
        exclude_no_answer_purpose=exclude_no_answer_purpose,
        max_distance_m=max_distance_m,
        leisure_estimates_without_loops=leisure_estimates_without_loops,
        class_refinement=class_refinement,
        report=report,
        **region_options,
    )
    # No content, no file (a run() stand-in that fills nothing writes none).
    if report:
        _write_report(context.path(), report)
    return distributions


#: File name of the stage report, in the stage folder (``context.path()``).
REPORT_FILE = "distance_distributions_report.json"


def _write_report(stage_path, report: dict) -> None:
    """Write ``report`` (the dict ``run()`` filled) as :data:`REPORT_FILE` into ``stage_path``."""
    import json
    import os

    path = os.path.join(stage_path, REPORT_FILE)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
    logger.info("[popsim.distance_distributions] wrote %s", path)
