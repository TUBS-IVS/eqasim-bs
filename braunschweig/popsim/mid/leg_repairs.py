"""Repair two readings of the MiD 2023 Wege table that invented home-to-home trips (issue #375).

Applied inside ``mid.donor.load_mid_wege``, so the trip build, the PopulationSim seed, the donor
match, the distance layers and the subtype estimates all read the SAME diary. The evidence and the
rejected alternatives are in ADR-0279.

1. ``return_legs_to_previous_origin``: ``W_ZWECK`` 9 ("Rueckweg vom vorherigen Weg") leads back to
   the place the previous leg STARTED from. ``trips.PURPOSE_BY_W_ZWECK`` maps it to "home", which is
   right only when that place was home. When it was not, the code is replaced by the code of the leg
   that had reached the place (work -> business -> 9 becomes work -> business -> work), so every rule
   keyed on ``W_ZWECK`` (purpose, own workplace, stay at work) treats the leg as a return there.
2. ``drop_inserted_home_copies``: for paper questionnaires (``MODE`` 3) infas inserts return-home
   legs. Some were inserted although the person was already home. A leg is dropped only when it is
   an exact copy: reported purpose home (8), person already home, and the same length
   (``wegkm_imp``) and main mode (``hvm_imp``) as the leg that brought the person home. Other double
   home legs stay. A few of the dropped legs can be coincidences: the same pattern exists, far more
   rarely, in the online diaries, where nothing was inserted (rates in the run manifest ADR-0279 links).

Leaf module: pandas / numpy and the rbW rule of ``trips`` only.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from braunschweig.popsim.trips import rbw_leg_mask

logger = logging.getLogger(__name__)

HOME_CODE = 8              # W_ZWECK "nach Hause"
RETURN_CODE = 9            # W_ZWECK "Rueckweg vom vorherigen Weg"
STARTED_ELSEWHERE = 2      # W_SO1: the first leg of the day did not start at home
PAPER_MODE = 3             # MODE: PAPI, the only mode with inserted return-home legs
#: Column on the loaded table: legs dropped from this person's diary (constant per person). The
#: reported trip count ``anzwege1`` still contains them, so the trip_class seed subtracts it.
DROPPED_COPIES_COLUMN = "n_dropped_home_copies"
#: Warn when more than this share of the return legs has no recorded origin (they stay "home").
#: ASSUMPTION: about twice the share measured on the MiD 2023 B1 delivery; only gates a log level.
UNKNOWN_ORIGIN_WARN_SHARE = 0.25


def _diary_order(wege: pd.DataFrame) -> pd.DataFrame:
    """The movement legs (no rbW summary records) in diary order, indexed by row position."""
    legs = pd.DataFrame({
        "household": wege["H_ID"].to_numpy(), "person": wege["P_ID"].to_numpy(),
        "leg": wege["W_ID"].to_numpy(), "code": wege["W_ZWECK"].to_numpy()})
    legs = legs[~rbw_leg_mask(wege).to_numpy()]
    return legs.sort_values(["household", "person", "leg"], kind="stable")


def _return_to_previous_origin(wege: pd.DataFrame) -> pd.DataFrame:
    """Replace ``W_ZWECK`` 9 by the code of the place it leads back to, where that is not home."""
    legs = _diary_order(wege)
    legs["start"] = wege["W_SO1"].to_numpy()[legs.index]
    has_return = legs["code"].eq(RETURN_CODE).groupby([legs["household"], legs["person"]]).transform("any")
    legs = legs[has_return]
    is_first = ~legs.duplicated(["household", "person"])
    n_home = n_unknown = 0
    positions, codes = [], []
    # A per-day stack of the places reached since home: an outbound leg adds its place, a return leg
    # removes the place it leaves, home empties the stack.
    places: list = []
    base_known = True
    for position, code, first, start in zip(legs.index, legs["code"], is_first, legs["start"]):
        if first:
            places, base_known = [], start != STARTED_ELSEWHERE
        if code == HOME_CODE:
            places, base_known = [], True
        elif code != RETURN_CODE:
            places.append(code)
        else:
            if places:
                places.pop()
            if places:
                positions.append(position)
                codes.append(places[-1])
            elif base_known or first:
                # `first`: the day started away and this leg arrives home (trips.leading_arrive_home_leg_index).
                n_home += 1
                base_known = True
            else:
                n_unknown += 1
    total = len(positions) + n_home + n_unknown
    log = logger.warning if n_unknown > UNKNOWN_ORIGIN_WARN_SHARE * total else logger.info
    log("[popsim.mid] return legs (W_ZWECK 9): %d; %d (%.1f%%) lead back to a recorded place other than home and "
        "take its purpose, %d (%.1f%%) lead home, %d (%.1f%%) have no recorded origin (day started elsewhere) "
        "and stay home", total, len(positions), 100.0 * len(positions) / max(total, 1), n_home,
        100.0 * n_home / max(total, 1), n_unknown, 100.0 * n_unknown / max(total, 1))
    values = wege["W_ZWECK"].to_numpy(copy=True)
    values[positions] = codes
    return wege.assign(W_ZWECK=values)


def _drop_inserted_home_copies(wege: pd.DataFrame) -> pd.DataFrame:
    """Drop the exact copies of a return-home leg from the paper diaries (module docstring)."""
    if "MODE" not in wege.columns:
        raise ValueError(
            "[popsim.mid] drop_inserted_home_copies needs the MiD Wege column 'MODE' (survey mode) to tell the "
            "paper diaries; the delivery lacks it. Set "
            "braunschweig.population.popsim.drop_inserted_home_copies: false to run without it.")
    legs = _diary_order(wege)
    for column in ("MODE", "wegkm_imp", "hvm_imp"):
        legs[column] = pd.to_numeric(wege[column]).to_numpy()[legs.index]
    # After _return_to_previous_origin a remaining code 9 leads home, exactly like code 8.
    previous = legs.groupby(["household", "person"], sort=False)[["code", "wegkm_imp", "hvm_imp"]].shift(1)
    paper = legs["MODE"].eq(PAPER_MODE)
    home_again = legs["code"].eq(HOME_CODE) & previous["code"].isin([HOME_CODE, RETURN_CODE])
    copy = (paper & home_again & legs["wegkm_imp"].eq(previous["wegkm_imp"])
            & legs["hvm_imp"].eq(previous["hvm_imp"]))
    n_paper, n_again, n_copy = int(paper.sum()), int((paper & home_again).sum()), int(copy.sum())
    log = logger.warning if n_copy == 0 else logger.info
    log("[popsim.mid] inserted return-home copies: %d of %d paper legs dropped (%.2f%%); %d of the %d paper legs "
        "that arrive home while already home are no exact copy and stay", n_copy, n_paper,
        100.0 * n_copy / max(n_paper, 1), n_again - n_copy, n_again)
    keep = np.ones(len(wege), dtype=bool)
    keep[legs.index[copy]] = False
    dropped = pd.Series(~keep, index=wege.index).groupby([wege["H_ID"], wege["P_ID"]]).transform("sum").astype(int)
    return wege.assign(**{DROPPED_COPIES_COLUMN: dropped})[keep]


def repair_reported_legs(wege: pd.DataFrame, *, return_legs_to_previous_origin: bool = False,
                         drop_inserted_home_copies: bool = False) -> pd.DataFrame:
    """Return ``wege`` with the switched-on repairs applied; the input is never mutated.

    Both off returns the input object itself. The return legs are resolved FIRST: whether a person
    is already home, which the copy rule asks, depends on where a preceding return leg led.
    """
    if return_legs_to_previous_origin:
        wege = _return_to_previous_origin(wege)
    if drop_inserted_home_copies:
        wege = _drop_inserted_home_copies(wege)
    return wege
