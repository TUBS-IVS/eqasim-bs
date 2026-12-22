"""Per-leg subtype / location-type deciders (shop, leisure, other, escort).

Each ``_build_*_decider`` returns ``None`` when its feature flag is OFF (the
byte-identical OFF path) or a closure drawing from its own dedicated seeded
RNG stream (``random_seed + <offset>``), so enabling one flag never perturbs
another decider's draws. MiD-based probability tables are loaded lazily
inside the builders so configs with all flags OFF never require the
local-only MiD delivery.

Extracted verbatim from the stage module (``__init__``); see the package
docstring for the stage-level context.
"""

from __future__ import annotations

from typing import Any, Dict

import numpy as np

from .activity_types import ESCORT_CATEGORY_TO_ACTIVITY
from .inverse_cdf import _inverse_cdf_choice


# ---------------------------------------------------------------------------
# Tier 2: daily / non-daily shop subtype decider
# ---------------------------------------------------------------------------

# Deterministic offset added to random_seed for the subtype-imputation RNG, so
# the subtype draws use a SEPARATE stream from the distance-sampling RNG
# (``random``) and therefore never perturb the distance draws -> the OFF path
# stays byte-identical.
SHOP_SUBTYPE_SEED_OFFSET = 90211

# Task 4 (issue #127): one further dedicated offset per NEW subtype decider,
# each one more than the last, so leisure and other each draw from their own
# separate RNG stream -- distinct from SHOP_SUBTYPE_SEED_OFFSET, from
# ``random`` (distance sampling), and from each other. None of the three
# subtype streams can perturb another, so any subset of {shop, leisure, other}
# splits being ON/OFF leaves the others' draws (and the distance RNG / OFF
# path) unchanged.
LEISURE_SUBTYPE_SEED_OFFSET = 90212  # SHOP_SUBTYPE_SEED_OFFSET + 1
OTHER_SUBTYPE_SEED_OFFSET = 90213    # SHOP_SUBTYPE_SEED_OFFSET + 2

# Issue #201: the escort location-type decider gets its own dedicated stream
# too, one more than the last subtype offset, so it cannot perturb the shop /
# leisure / other subtype draws, the distance RNG, or the OFF path.
ESCORT_LOCATION_SEED_OFFSET = 90214  # SHOP_SUBTYPE_SEED_OFFSET + 3


def _load_mid_wege(mid_dir: str, **leg_repairs):
    """Load the full MiD Wege table (``braunschweig.popsim.mid.donor.load_mid_wege``).

    The default ``mid_wege_loader`` of the three subtype builders below. The donor module is
    resolved at call time, so a test's monkeypatch of ``donor.load_mid_wege`` still applies.
    """
    from braunschweig.popsim.mid import donor as mid_donor
    return mid_donor.load_mid_wege(mid_dir, **leg_repairs)


def _shared_mid_wege_loader(leg_repairs):
    """A ``mid_wege_loader`` that loads the MiD Wege table at most once per ``mid_dir``.

    ``leg_repairs`` is ``config_keys.mid_leg_repair_options(context)``, so the subtype and loop
    estimates read the diary the trip build reads (issue #375). It has no default: an omitted
    argument would silently mean the delivery as is.

    The stage passes ONE such loader to the shop, leisure and other subtype builders, so a
    run with all three splits ON reads the CSV once instead of three times (audit 2026-11
    package H, finding P5a-F7). Loading stays lazy: a run whose builders need no MiD frame
    (all OFF, or a pinned shop share) reads nothing. Every builder hands the same frame
    object on, so they must not mutate it: each one derives a new frame before touching
    columns (``trips.restrict_to_weekday_diary_legs`` filters by mask, ``trips.map_mode``
    copies, ``DataFrame.assign`` returns a new frame), and the estimators only see those
    derived frames. ``tests/test_secondary_chainsolvers_subtypes.py`` pins that the shared
    frame is unchanged after all three builds.
    """
    frames: Dict[str, Any] = {}

    def load(mid_dir: str):
        if mid_dir not in frames:
            frames[mid_dir] = _load_mid_wege(mid_dir, **leg_repairs)
        return frames[mid_dir]

    return load


class _CountedDecider:
    """A per-leg subtype decider that counts its legs and its marginal fallbacks.

    Wraps ``decide(mode, travel_time_s) -> (outcome, used_marginal)`` and is itself called
    as ``(mode, travel_time_s) -> outcome``, the contract the leg loop and its test doubles
    use. ``used_marginal`` is True when the leg's (mode, tt_band) cell has no estimate of its
    own and the marginal stood in (CLAUDE.md fallback transparency, audit B1); the stage
    logs ``n_marginal_fallback / n_legs``. Counting draws no random number.
    """

    def __init__(self, decide):
        self._decide = decide
        self.n_legs = 0
        self.n_marginal_fallback = 0
        #: Per loop mode, the leisure legs the estimate left out (``purpose_subtype.drop_loop_legs``
        #: counts) when the leisure decider was estimated without the loop legs (issue #679);
        #: None for every other decider and with the switch off. The stage writes it to the
        #: ``loops`` block of its report.
        self.loop_legs_left_out = None

    def __call__(self, mode: str, travel_time_s: float) -> str:
        outcome, used_marginal = self._decide(mode, travel_time_s)
        self.n_legs += 1
        if used_marginal:
            self.n_marginal_fallback += 1
        return outcome


def _build_shop_subtype_decider(context, random_seed: int,
                                mid_wege_loader=_load_mid_wege):
    """Build the per-leg shop daily/non-daily decider, or return None when OFF.

    Returns a callable ``(mode: str, travel_time_s: float) -> "shop_daily" |
    "shop_non_daily"`` (Tier 2) when ``secondary_shop_daily_split`` is ON, else
    ``None`` (the byte-identical OFF path). The conditional daily probability
    ``P(daily | mode, travel-time band)`` is estimated from the MiD 2023 Wege
    survey (labelled CATI/CAWI shop legs only) via
    ``braunschweig.popsim.shop_subtype.estimate_daily_probability``; per leg the
    subtype is drawn ``~ Bernoulli(P(daily | covariates))`` with a dedicated
    seeded RNG. ``secondary_shop_daily_share`` (a float in [0, 1]) overrides the
    MiD-estimated table with a flat marginal share (used to pin the share); when
    None the MiD conditional table is used. The labelled fraction is logged (no
    silent fallback).

    Estimation universe (issue #373, ADR-0116): when
    ``secondary_mid_weekday_legs_only`` is ON, the MiD Wege frame is first reduced
    to the WEEKDAY DIARY universe (``trips.restrict_to_weekday_diary_legs``: the
    seed's own day filter, no rbW summary records), because the leg this decider
    labels belongs to a synthetic WEEKDAY. Applied only in the estimation branch --
    the pinned-share branch loads no MiD frame at all. This is the SAME flag
    ``braunschweig.popsim.distance_distributions`` reads for the shop_daily /
    shop_non_daily distance layers, and both must resolve the same value or a leg
    labelled here would draw its distance from a pool built on another universe.
    """
    if not context.config("secondary_shop_daily_split"):
        return None

    from braunschweig.popsim.shop_subtype import (
        SHOP_DAILY_W_ZWD,
        SHOP_NONDAILY_W_ZWD,
        estimate_daily_probability,
        impute_subtype,
        tt_band,
    )
    from braunschweig.popsim.stage.config_keys import KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY
    from braunschweig.popsim.trips import (
        map_mode, mid_travel_time_seconds, restrict_to_weekday_diary_legs)

    pinned_share = context.config("secondary_shop_daily_share")
    min_obs = int(context.config("secondary_distance_min_obs"))

    if pinned_share is not None:
        # Flat marginal share: no covariate conditioning. ASSUMPTION-free in the
        # sense that the caller explicitly pinned it via config.
        marginal = float(pinned_share)
        prob: Dict[Any, float] = {("__marginal__", -1): marginal}
        print(
            "[braunschweig.secondary_chainsolvers] shop daily subtype: using "
            f"pinned flat daily share {marginal:.3f} "
            "(secondary_shop_daily_share set; MiD estimation skipped, "
            "labelled-fraction diagnostic N/A)."
        )
    else:
        # Estimate the conditional P(daily | mode, tt_band) from MiD Wege.
        mid_dir = context.config("braunschweig.population.popsim.mid_dir")
        mid_wege = mid_wege_loader(mid_dir)
        # The WEEKDAY DIARY estimation universe (issue #373, ADR-0116); one-argument
        # execute-context read of the key declared in configure(). Applied BEFORE map_mode /
        # the time derivation / the estimation, so every downstream count is on that universe.
        if bool(context.config(KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY)):
            mid_wege = restrict_to_weekday_diary_legs(
                mid_wege, log_tag="[braunschweig.secondary_chainsolvers] shop subtype")
        # estimate_daily_probability needs columns: W_ZWECK, mode, travel_time,
        # W_ZWD, W_GEW. map_mode derives "mode" from hvm_imp; travel_time is
        # arrival - departure in seconds (the same derivation the distance
        # distributions stage uses).
        mid_wege = map_mode(mid_wege)
        # Coded clock times take their duration from wegmin_imp1, exactly as in the
        # distance stage (audit B1); a leg left without one is dropped by the estimator.
        mid_wege = mid_wege.assign(travel_time=mid_travel_time_seconds(
            mid_wege, log_tag="[braunschweig.secondary_chainsolvers] shop subtype"))

        n_shop = int((mid_wege["W_ZWECK"] == 4).sum())
        labelled_mask = (
            (mid_wege["W_ZWECK"] == 4)
            & mid_wege["W_ZWD"].isin(SHOP_DAILY_W_ZWD | SHOP_NONDAILY_W_ZWD)
        )
        n_labelled = int(labelled_mask.sum())
        prob = estimate_daily_probability(mid_wege, min_obs=min_obs)
        marginal = float(prob[("__marginal__", -1)])
        n_cells = sum(1 for k in prob if k != ("__marginal__", -1))
        print(
            "[braunschweig.secondary_chainsolvers] shop daily subtype: MiD "
            f"labelled shop legs {n_labelled:,}/{n_shop:,} "
            f"({100.0 * n_labelled / n_shop if n_shop else 0.0:.1f}%); "
            f"marginal daily share {marginal:.3f}; "
            f"{n_cells} (mode, tt_band) cells >= min_obs={min_obs} "
            "(thinner cells use the marginal)."
        )

    rng = np.random.RandomState(int(random_seed) + SHOP_SUBTYPE_SEED_OFFSET)

    def decide(mode: str, travel_time_s: float):
        # impute_subtype is vectorised; call it on a 1-element batch so the
        # estimation/imputation logic is shared (no duplicated probability
        # lookup). The dedicated rng keeps this independent of the distance RNG.
        is_daily = impute_subtype([mode], [travel_time_s], prob, marginal, rng)[0]
        # A pinned flat share is the intended table, not a fallback.
        used_marginal = pinned_share is None and (mode, tt_band(travel_time_s)) not in prob
        return ("shop_daily" if is_daily else "shop_non_daily"), used_marginal

    return _CountedDecider(decide)


# ---------------------------------------------------------------------------
# Task 4 (issue #127): leisure / other subtype imputation deciders
# ---------------------------------------------------------------------------

def _build_leisure_subtype_decider(context, random_seed: int,
                                   mid_wege_loader=_load_mid_wege):
    """Build the per-leg leisure subtype decider, or return None when OFF.

    Sibling to ``_build_shop_subtype_decider``. Returns a callable
    ``(mode: str, travel_time_s: float) -> str``, one of
    ``LEISURE_SUBTYPE_ACTIVITIES`` (the ``group_names`` of the leisure spec the
    two flags below select -- the four ``purpose_subtype.LEISURE_GROUPS`` keys,
    plus ``leisure_unspecified`` when ``leisure_unspecified_subtype`` is ON),
    when ``secondary_leisure_subtype_split`` is ON, else ``None`` (the
    byte-identical OFF path). ``P(group | mode, tt_band)`` is estimated from
    the MiD 2023 Wege survey via
    ``braunschweig.popsim.purpose_subtype.estimate_group_probabilities`` (Task
    2, issue #127); that call logs the labelled-leg share and the (mode,
    tt_band) cell coverage ONCE, here, at decider-build time. Per leg the
    decider draws exactly one uniform sample from a dedicated seeded RNG
    (``LEISURE_SUBTYPE_SEED_OFFSET``, NOT ``random``) and resolves it via
    ``_inverse_cdf_choice`` -- see that helper's docstring for why the per-leg
    draw is done inline rather than via a per-leg call to ``impute_groups``.

    Codeplan no-detail sentinels (issue #242 Task 5, ADR-0113): when the
    ``purpose_subtype_codeplan_sentinels`` config flag is ON, estimation uses
    ``purpose_subtype.LEISURE_SPEC_CODEPLAN`` (via ``leisure_spec``) instead of
    ``LEISURE_SPEC``, so W_ZWD 799 ("Freizeit k.A.", a NO-DETAIL code) is
    excluded from the ``leisure_activity`` group and treated as an unlabelled
    sentinel leg. This is the SAME flag
    ``braunschweig.popsim.distance_distributions.run`` reads for the leisure
    subtype distance layer -- both must resolve the same value or a leg
    labelled ``leisure_activity`` here would draw its distance from a donor
    pool that still includes the excluded 799 legs.

    The fifth leisure subtype (issue #373, ADR-0115): when the
    ``leisure_unspecified_subtype`` config flag is ON, estimation uses a spec
    whose leisure universe additionally covers the RAW W_ZWECK-10 legs
    ("anderer Zweck") as their own group ``leisure_unspecified``, instead of
    leaving them outside the estimation entirely. Those legs are leisure only
    under ``w_zweck_10_as_leisure`` and carry no leisure W_ZWD detail code, so
    without this group no W_ZWD grouping can describe them and the decider
    would impute one of the four named groups onto them. This is again the
    SAME flag ``braunschweig.popsim.distance_distributions.run`` reads for the
    matching distance layer, and both stages' ``configure()`` refuse the
    ``leisure_unspecified_subtype`` / ``w_zweck_10_as_leisure`` contradiction.

    Coverage guard (issue #373 final review, ruling R14): before estimating,
    ``purpose_subtype.code_coverage_guard`` is applied to the prepared frame,
    so a W_ZWD code observed on a leg of the spec's W_ZWECK universe that the
    spec maps to neither a group nor a sentinel RAISES here instead of being
    dropped into the unlabelled share. ``_build_other_subtype_decider`` is
    unchanged in this respect (pre-existing since issue #127).

    Estimation universe (issue #373, ADR-0116): when
    ``secondary_mid_weekday_legs_only`` is ON, the MiD Wege frame is first reduced
    to the WEEKDAY DIARY universe (``trips.restrict_to_weekday_diary_legs``: the
    seed's own day filter, no rbW summary records), because the leg this decider
    labels belongs to a synthetic WEEKDAY -- weekend leisure carries more
    excursions and visits, so the all-day mix over-states them (ADR-0115 "Two
    universes"). Again the SAME flag
    ``braunschweig.popsim.distance_distributions`` reads for the leisure subtype
    distance layers, and both must resolve the same value.

    Loop-free estimate (issue #679, ADR-0207): when
    ``secondary_leisure_estimates_without_loops`` is ON, the loop legs
    (``purpose_subtype.drop_loop_legs``: W_ZWD 710/711 on foot or by bicycle, no
    out-and-back stroll from home) are
    left out after the coverage guard and before the estimation, because the
    secondary location stage takes them out of the chain. Again the SAME flag
    ``braunschweig.popsim.distance_distributions`` reads for the leisure subtype
    distance layers.
    """
    if not context.config("secondary_leisure_subtype_split"):
        return None

    from braunschweig.popsim.distance_distributions import _build_preceding_purpose
    from braunschweig.popsim.purpose_subtype import (
        code_coverage_guard,
        drop_loop_legs,
        estimate_group_probabilities,
        leisure_spec,
        mark_diary_returns,
        tt_band,
    )
    from braunschweig.popsim.stage.config_keys import (
        KEY_LEISURE_UNSPECIFIED_SUBTYPE, KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS,
        KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS, KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY,
    )
    from braunschweig.popsim.trips import (
        map_mode, map_purpose, mid_travel_time_seconds, restrict_to_weekday_diary_legs)

    min_obs = int(context.config("secondary_distance_min_obs"))
    # Execute-context config() takes the key alone (declared in configure()
    # with default True; the key name is IMPORTED, not retyped, because
    # distance_distributions declares the identical key -- see the docstring
    # note above and config_keys.KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS).
    codeplan_sentinels = bool(context.config(KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS))
    # Same one-argument execute-context form and same imported-key rule for the
    # fifth leisure group (issue #373, ADR-0115).
    unspecified_subtype = bool(context.config(KEY_LEISURE_UNSPECIFIED_SUBTYPE))
    mid_dir = context.config("braunschweig.population.popsim.mid_dir")
    mid_wege = mid_wege_loader(mid_dir)
    # The WEEKDAY DIARY estimation universe (issue #373, ADR-0116); same one-argument
    # execute-context form and same imported-key rule as the two flags above. Applied BEFORE
    # map_mode / the time derivation / the coverage guard / the estimation, so the labelled
    # share and the cell coverage this builder logs describe the universe it estimated on.
    if bool(context.config(KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY)):
        mid_wege = restrict_to_weekday_diary_legs(
            mid_wege, log_tag="[braunschweig.secondary_chainsolvers] leisure subtype")
    # estimate_group_probabilities needs W_ZWECK, mode, travel_time, W_GEW,
    # W_ZWD. map_mode derives "mode" from hvm_imp; travel_time is arrival -
    # departure in seconds (the same derivation as the shop decider / the
    # distance distributions stage).
    mid_wege = map_mode(mid_wege)
    # Coded clock times take their duration from wegmin_imp1, exactly as in the
    # distance stage (audit B1); a leg left without one is dropped by the estimator.
    mid_wege = mid_wege.assign(travel_time=mid_travel_time_seconds(
        mid_wege, log_tag="[braunschweig.secondary_chainsolvers] leisure subtype"))

    spec = leisure_spec(codeplan_sentinels, unspecified_subtype)
    # Coverage guard BEFORE the estimation (issue #373 final review M-4, ruling R14), on the
    # very frame the estimation reads: a W_ZWD code that is neither a group member nor a
    # declared sentinel of `spec` would otherwise be dropped into the unlabelled share, so the
    # estimated mix would rest on fewer legs than the delivery has and the only trace would be a
    # lower labelled share in the log line below. Cheap: one pass over the leisure legs of the
    # frame that is already in memory. ASYMMETRY, deliberate: _build_other_subtype_decider does
    # NOT guard its specs (pre-existing since issue #127); widening the guard there is a
    # separate change and is out of this scope (stated in ADR-0115).
    code_coverage_guard(mid_wege, spec)

    # Loop-free estimate (issue #679, ADR-0207; one-argument execute-context read of the key
    # declared in configure()): with the loop placement on, the strolls and dog walks on foot or
    # by bicycle leave the chain, so P(group | mode, tt_band) is estimated on the leisure legs the
    # model still places. Filtered AFTER the coverage guard, which therefore still sees 710/711
    # (and the spec keeps them as leisure_local codes, so a car stroll stays labelled). Only the
    # spec's own W_ZWECK legs are handed to the filter, so its per-mode counts describe leisure
    # legs; the estimate reads no other rows. A (mode, tt_band) cell that loses legs below
    # min_obs, or disappears, falls to the marginal and is counted by the estimate's thin-cell
    # log and by _CountedDecider's fallback count.
    without_loops = bool(context.config(KEY_SECONDARY_LEISURE_ESTIMATES_WITHOUT_LOOPS))
    loop_legs_left_out = None
    if without_loops:
        # An out-and-back stroll (from home, the next diary leg goes home) is no loop and stays.
        # Its marks are read on the whole (weekday) diary before the purpose filter below, with
        # the chain derivation of loops.estimate_loop_probabilities: map_purpose with its
        # defaults (only "home", trips.HOME_W_ZWECK, matters here) and _build_preceding_purpose.
        mid_wege = mid_wege.assign(following_purpose=map_purpose(mid_wege)["purpose"])
        mid_wege = mark_diary_returns(
            mid_wege.assign(preceding_purpose=_build_preceding_purpose(mid_wege)))
        mid_wege, loop_legs_left_out = drop_loop_legs(
            mid_wege[mid_wege["W_ZWECK"].isin(spec.zweck_values)],
            log_tag="[braunschweig.secondary_chainsolvers] leisure subtype:")

    cell_probs, marginal = estimate_group_probabilities(mid_wege, spec, min_obs=min_obs)
    group_names = sorted(marginal)
    print(
        "[braunschweig.secondary_chainsolvers] leisure subtype: marginal shares "
        + ", ".join(f"{name}={marginal[name]:.3f}" for name in group_names)
        + f" (codeplan no-detail sentinels: {'on' if codeplan_sentinels else 'off'}"
        + f", unspecified subtype: {'on' if unspecified_subtype else 'off'}"
        + (", loop legs left out)" if without_loops else ")")
    )

    rng = np.random.RandomState(int(random_seed) + LEISURE_SUBTYPE_SEED_OFFSET)

    def decide(mode: str, travel_time_s: float):
        cell = cell_probs.get((mode, tt_band(travel_time_s)))
        probs = marginal if cell is None else cell
        return _inverse_cdf_choice(probs, group_names, rng.random_sample()), cell is None

    counted = _CountedDecider(decide)
    counted.loop_legs_left_out = loop_legs_left_out
    return counted


def _build_other_subtype_decider(context, random_seed: int,
                                 mid_wege_loader=_load_mid_wege):
    """Build the per-leg "other" errand/escort/rest subtype decider, or None
    when OFF.

    Sibling to ``_build_shop_subtype_decider`` / ``_build_leisure_subtype_decider``.
    Returns a callable ``(mode: str, travel_time_s: float) -> str``, one of
    ``OTHER_SUBTYPE_ACTIVITIES`` (``"other_errand_short"``/``"other_errand_long"``/
    ``"other_escort"``) or ``"other_rest"``, when ``secondary_other_subtype_split``
    is ON, else ``None`` (the byte-identical OFF path).

    The MiD "other" umbrella (following_purpose == "other", i.e. raw W_ZWECK in
    {5, 6, 10}) is split in TWO composed stages, mirroring how the
    distance-distribution layer treats it (Task 3, issue #127 --
    ``braunschweig.popsim.distance_distributions``):

    1. A coarse, ALWAYS-labelled 3-way split {errand, escort, rest} estimated
       directly from the raw W_ZWECK code via a local
       ``purpose_subtype.SubtypeSpec`` with ``group_col="W_ZWECK"``: escort =
       W_ZWECK in ``purpose_subtype.OTHER_ESCORT_ZWECK`` ({6}); errand =
       W_ZWECK in ``purpose_subtype.OTHER_ERRAND_ZWECK`` ({5}); rest = the
       remaining "other" W_ZWECK codes. "rest" is derived from
       ``braunschweig.popsim.trips.PURPOSE_BY_W_ZWECK`` -- the single source of
       truth for which raw W_ZWECK codes map to the eqasim "other" purpose --
       rather than hardcoded, so it can never silently drift from that
       mapping. No W_ZWD is needed for this split, so it is never thinned by a
       missing detail code (escort legs in particular carry no W_ZWD at all).
    2. Within errand (W_ZWECK == 5) legs only, the existing W_ZWD-based
       short/long split (``purpose_subtype.OTHER_ERRAND_SPEC``, Task 2), with
       its own marginal fallback for unlabelled-W_ZWD errand legs.

    Both stages are estimated conditionally on (mode, tt_band); each logs its
    own labelled-leg share and cell coverage ONCE, here, at decider-build time.
    Per leg the two stages are composed into ONE 4-outcome probability vector
    -- P(escort), P(rest), P(errand) * P(short | errand), P(errand) * P(long |
    errand) -- and exactly one uniform draw from a dedicated seeded RNG
    (``OTHER_SUBTYPE_SEED_OFFSET``, NOT ``random``) selects the outcome via
    ``_inverse_cdf_choice``, so every "other" leg -- errand, escort, or rest --
    consumes the same single draw per leg as the shop/leisure deciders.

    When ``escort_purpose`` is ON (issue #201) escort is realised as its own
    plan-level purpose upstream (see ``_build_escort_location_decider``), so no
    leg with ``following_purpose == "other"`` can carry a raw W_ZWECK in
    ``OTHER_ESCORT_ZWECK`` any more. Stage 1 then collapses to a 2-way
    {errand, rest} split estimated only on the remaining "other" W_ZWECK codes,
    and the outcome vocabulary drops ``"other_escort"`` accordingly. With
    ``escort_purpose`` OFF this is value-identical to the previous 3-way split
    (same ``group_names`` tuple, same probability composition, same single
    draw).

    Codeplan no-detail sentinels (issue #242 Task 5, ADR-0113): Stage 2 uses
    ``purpose_subtype.OTHER_ERRAND_SPEC_CODEPLAN`` (via ``other_errand_spec``)
    instead of ``OTHER_ERRAND_SPEC`` when ``purpose_subtype_codeplan_sentinels``
    is ON, so W_ZWD 699 ("Erledigung k.A.", a NO-DETAIL code) is excluded from
    the ``other_errand_long`` group and treated as an unlabelled sentinel leg.
    Stage 1 is unaffected (it splits on the raw W_ZWECK code, not W_ZWD). This
    is the SAME flag ``braunschweig.popsim.distance_distributions.run`` reads
    for the other-errand subtype distance layer -- both must resolve the same
    value or a leg labelled ``other_errand_long`` here would draw its distance
    from a donor pool that still includes the excluded 699 legs.

    Estimation universe (issue #373, ADR-0116): when
    ``secondary_mid_weekday_legs_only`` is ON, the MiD Wege frame is first reduced
    to the WEEKDAY DIARY universe (``trips.restrict_to_weekday_diary_legs``: the
    seed's own day filter, no rbW summary records), because the leg this decider
    labels belongs to a synthetic WEEKDAY. Both composed stages estimate on that
    one frame, and it is the SAME flag
    ``braunschweig.popsim.distance_distributions`` reads for the matching
    distance layers.
    """
    if not context.config("secondary_other_subtype_split"):
        return None

    escort_purpose_on = bool(context.config("escort_purpose"))  # one-arg: execute-context read; key declared in configure()

    from braunschweig.popsim.purpose_subtype import (
        OTHER_ERRAND_ZWECK,
        OTHER_ESCORT_ZWECK,
        SubtypeSpec,
        estimate_group_probabilities,
        other_errand_spec,
        tt_band,
    )
    from braunschweig.popsim.stage.config_keys import (
        KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS, KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS,
        KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY,
    )
    from braunschweig.popsim.trips import (
        PURPOSE_BY_W_ZWECK, W_ZWECK_NO_ANSWER_CODE, map_mode, mid_travel_time_seconds,
        restrict_to_weekday_diary_legs)

    exclude_no_answer_purpose = bool(context.config(KEY_EXCLUDE_NO_ANSWER_PURPOSE_LEGS))

    # Same flag/default as _build_leisure_subtype_decider and
    # distance_distributions -- the key name is IMPORTED, not retyped (see the
    # docstring note above and config_keys.KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS).
    codeplan_sentinels = bool(context.config(KEY_PURPOSE_SUBTYPE_CODEPLAN_SENTINELS))

    min_obs = int(context.config("secondary_distance_min_obs"))
    mid_dir = context.config("braunschweig.population.popsim.mid_dir")
    mid_wege = mid_wege_loader(mid_dir)
    # The WEEKDAY DIARY estimation universe (issue #373, ADR-0116); one-argument
    # execute-context read of the key declared in configure(). Applied BEFORE map_mode / the
    # time derivation, so BOTH composed estimation stages below (the coarse W_ZWECK split and
    # the W_ZWD errand short/long split) read the same weekday frame.
    if bool(context.config(KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY)):
        mid_wege = restrict_to_weekday_diary_legs(
            mid_wege, log_tag="[braunschweig.secondary_chainsolvers] other subtype")
    mid_wege = map_mode(mid_wege)
    # Coded clock times take their duration from wegmin_imp1, exactly as in the
    # distance stage (audit B1); a leg left without one is dropped by the estimator.
    mid_wege = mid_wege.assign(travel_time=mid_travel_time_seconds(
        mid_wege, log_tag="[braunschweig.secondary_chainsolvers] other subtype"))

    # Stage 1: coarse errand/(escort/)rest split, labelled directly by the raw
    # W_ZWECK code (never thinned by a missing W_ZWD).
    other_zweck = frozenset(
        code for code, purpose in PURPOSE_BY_W_ZWECK.items() if purpose == "other"
    )
    if escort_purpose_on:
        # Issue #201: with escort as a dedicated plan-level purpose no escort
        # leg reaches following_purpose == "other" any more, so the coarse
        # split estimates only {errand, rest} on the remaining "other" codes.
        other_zweck = other_zweck - OTHER_ESCORT_ZWECK
        coarse_groups = {"errand": OTHER_ERRAND_ZWECK,
                         "rest": other_zweck - OTHER_ERRAND_ZWECK}
    else:
        coarse_groups = {"errand": OTHER_ERRAND_ZWECK,
                         "escort": OTHER_ESCORT_ZWECK,
                         "rest": other_zweck - OTHER_ERRAND_ZWECK - OTHER_ESCORT_ZWECK}
    # exclude_no_answer_purpose_legs (ADR-0117): W_ZWECK 99 "keine Angabe" maps to the eqasim
    # purpose "other", so without this it sits inside the "rest" GROUP and is estimated as if the
    # respondent had answered "some other purpose" -- 2.80 % of everything the model calls "other"
    # (2026-09 delivery, ad hoc). Moving it into the spec's SENTINELS takes it out of numerator
    # AND denominator, exactly as the W_ZWD no-detail codes are handled one level down, so
    # errand/escort/rest renormalise over the legs whose purpose is known. It must leave the
    # "rest" group in the same breath: SubtypeSpec refuses a code that is both grouped and a
    # sentinel.
    coarse_sentinels = frozenset()
    if exclude_no_answer_purpose and W_ZWECK_NO_ANSWER_CODE in other_zweck:
        coarse_sentinels = frozenset({W_ZWECK_NO_ANSWER_CODE})
        coarse_groups = {name: codes - coarse_sentinels for name, codes in coarse_groups.items()}
    coarse_spec = SubtypeSpec(
        purpose_label="other_coarse",
        zweck_values=other_zweck,
        groups=coarse_groups,
        sentinels=coarse_sentinels,
        group_col="W_ZWECK",
    )
    coarse_cell_probs, coarse_marginal = estimate_group_probabilities(
        mid_wege, coarse_spec, min_obs=min_obs)

    # Stage 2: within errand legs, the existing W_ZWD-based short/long split.
    errand_cell_probs, errand_marginal = estimate_group_probabilities(
        mid_wege, other_errand_spec(codeplan_sentinels), min_obs=min_obs)

    # Issue #201: "escort" is only a coarse_marginal key when escort_purpose is
    # OFF (Stage 1 above only builds that group in the 3-way OFF-path spec) --
    # include it in the summary line only when present, rather than a KeyError
    # or a fabricated 0.000 entry for a group that was never estimated.
    escort_share = coarse_marginal.get("escort")
    escort_summary = f"escort={escort_share:.3f}, " if escort_share is not None else ""
    print(
        "[braunschweig.secondary_chainsolvers] other subtype: coarse marginal shares "
        f"{escort_summary}errand={coarse_marginal['errand']:.3f}, "
        f"rest={coarse_marginal['rest']:.3f}; errand marginal shares "
        f"other_errand_short={errand_marginal['other_errand_short']:.3f}, "
        f"other_errand_long={errand_marginal['other_errand_long']:.3f} "
        f"(codeplan no-detail sentinels: {'on' if codeplan_sentinels else 'off'})"
    )

    outcome_names = ["other_errand_short", "other_errand_long", "other_rest"]
    if not escort_purpose_on:
        outcome_names.append("other_escort")
    group_names = tuple(sorted(outcome_names))
    rng = np.random.RandomState(int(random_seed) + OTHER_SUBTYPE_SEED_OFFSET)

    def decide(mode: str, travel_time_s: float):
        band = tt_band(travel_time_s)
        # A leg counts as a marginal fallback when EITHER composed stage lacks its cell.
        used_marginal = ((mode, band) not in coarse_cell_probs
                         or (mode, band) not in errand_cell_probs)
        coarse = coarse_cell_probs.get((mode, band), coarse_marginal)
        errand = errand_cell_probs.get((mode, band), errand_marginal)
        p_errand = coarse.get("errand", 0.0)
        probs = {
            "other_rest": coarse.get("rest", 0.0),
            "other_errand_short": p_errand * errand.get("other_errand_short", 0.0),
            "other_errand_long": p_errand * errand.get("other_errand_long", 0.0),
        }
        if not escort_purpose_on:
            probs["other_escort"] = coarse.get("escort", 0.0)
        return _inverse_cdf_choice(probs, group_names, rng.random_sample()), used_marginal

    return _CountedDecider(decide)


def _build_escort_location_decider(context, random_seed: int):
    """Build the per-leg escort location-TYPE decider, or None when OFF.

    Issue #201: every plan-level "escort" leg draws ONE location category
    (education by school type / other / leisure / residential / shop) from the
    configured weight vector -- no covariate conditioning; the weights are the
    SrV-2023-BS+RGB observed destination-type shares
    (scripts/derive_escort_location_weights.py). Returns a callable
    ``() -> str`` yielding one of ESCORT_LOCATION_ACTIVITIES, consuming exactly
    one uniform draw per call from a dedicated seeded RNG
    (ESCORT_LOCATION_SEED_OFFSET), so the distance RNG and the three subtype
    decider streams stay untouched (OFF path byte-identical).
    """
    if not context.config("escort_purpose"):
        return None

    # Execute-context config() takes the key alone (declared defaults live in
    # configure() of the stage module); see
    # tests/test_execute_context_config_contract.py for the two-argument
    # crash this avoids.
    activities = list(context.config("escort_locations_activities"))
    weights = [float(w) for w in context.config("escort_locations_weights")]

    if len(activities) != len(weights):
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] escort_locations_activities and "
            f"escort_locations_weights must have the same length, got "
            f"{len(activities)} and {len(weights)}."
        )
    if len(set(activities)) != len(activities):
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] escort_locations_activities "
            f"contains duplicate escort location categories: {activities}."
        )
    unknown = sorted(set(activities) - set(ESCORT_CATEGORY_TO_ACTIVITY))
    if unknown:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] unknown escort location "
            f"category(ies) {unknown}; allowed: {sorted(ESCORT_CATEGORY_TO_ACTIVITY)}."
        )
    if any(w < 0.0 for w in weights) or sum(weights) <= 0.0:
        raise ValueError(
            "[braunschweig.secondary_chainsolvers] escort_locations_weights must be "
            "non-negative with a positive sum."
        )

    total = float(sum(weights))
    probs = {
        ESCORT_CATEGORY_TO_ACTIVITY[category]: weight / total
        for category, weight in zip(activities, weights)
    }
    group_names = tuple(ESCORT_CATEGORY_TO_ACTIVITY[c] for c in activities)
    print(
        "[braunschweig.secondary_chainsolvers] escort location draw: "
        + ", ".join(f"{c}={w / total:.3f}" for c, w in zip(activities, weights))
        + " (SrV 2023 BS+RGB derived defaults; see "
          "srv2023_escort_destination_types.csv)"
    )

    rng = np.random.RandomState(int(random_seed) + ESCORT_LOCATION_SEED_OFFSET)

    def decide() -> str:
        return _inverse_cdf_choice(probs, group_names, rng.random_sample())

    return decide
