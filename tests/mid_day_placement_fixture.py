"""Inputs of the byte-identity check of the ``clock_order`` MiD day placement (issue #709 cleanup, PR #722).

``wege()`` and ``persons()`` build a small MiD diary set whose days the two placements read differently or alike:
fully reported diaries (consistent, a night shift with the morning return flagged on the next day, a trip that ends
five minutes before the previous one starts, a same-day departure/arrival swap, a flagged 23:55 leg) next to stage-A pool donors and a mixed diary with an unreadable leg. ``trip_times(build)`` runs the
validated trip build on them and returns the columns the comparison reads.
``tests/fixtures/mid_day_placement_clock_order_base_d5a71328.csv`` holds what commit d5a71328 (the trip build before
the next-day-flag placement: the clock-order midnight repair of ``data.hts.hts.fix_trip_times`` for every diary,
stage A in ``keep_readable``) produced with this module and ``RANDOM_SEED``: the ``clock_order`` placement must
reproduce it byte-identically. Regenerate it only from that commit (copy this module into a worktree of d5a71328 and
run ``python tests/mid_day_placement_fixture.py <out.csv>`` there).
"""
from __future__ import annotations

import sys

import pandas as pd

RANDOM_SEED = 4321
NO_ANSWER = (99, 99, 99, 99)

#: (H_ID, [(W_ZWECK, (W_SZS, W_SZM, W_AZS, W_AZM), W_FOLGETAG, wegmin_imp1), ...]) in diary order.
DIARIES = [
    # Stage-A pool donors, consistent on both readings.
    (1, [(1, (7, 0, 7, 30), 0, 30.0), (8, (16, 0, 16, 30), 0, 30.0)]),
    (2, [(1, (8, 0, 8, 20), 0, 20.0), (4, (17, 0, 17, 15), 0, 15.0), (8, (18, 0, 18, 20), 0, 20.0)]),
    # Night shift (ADR-0219): evening arrival at work, the morning return flagged on the next day.
    (3, [(1, (21, 30, 22, 0), 0, 30.0), (8, (5, 30, 5, 50), 1, 20.0)]),
    # The second trip ends five minutes before the first one starts, both flagged on the same day.
    (4, [(1, (5, 0, 5, 30), 0, 30.0), (8, (4, 50, 4, 55), 0, 5.0)]),
    # Departure and arrival swapped within the same day, no conflict with the neighbours.
    (5, [(1, (7, 0, 7, 30), 0, 30.0), (4, (12, 30, 12, 0), 0, 30.0), (8, (17, 0, 17, 30), 0, 30.0)]),
    # A flagged leg whose clocks follow the previous leg's: the flag puts it on the next day.
    (6, [(4, (22, 0, 22, 30), 0, 30.0), (8, (23, 55, 23, 55), 1, 20.0)]),
    # A genuine overnight return after midnight, flagged.
    (7, [(4, (22, 0, 22, 30), 0, 30.0), (8, (0, 40, 1, 0), 1, 20.0)]),
    # A fully reported chain on the same day. (Its first flag was missing when the frozen output was made; d5a71328
    # never read the flag of a fully reported chain, so 0 gives the same frozen rows, and a missing flag now raises.)
    (8, [(1, (6, 0, 6, 40), 0, 40.0), (8, (14, 30, 15, 0), 0, 30.0)]),
    # A mixed diary (one unreadable leg): stage A.
    (9, [(1, (7, 30, 8, 0), 0, 30.0), (4, NO_ANSWER, 0, 15.0), (8, (19, 0, 19, 20), 0, 20.0)]),
]


def wege() -> pd.DataFrame:
    rows = [(h_id, w_id, *leg) for h_id, legs in DIARIES for w_id, leg in enumerate(legs, start=1)]
    return pd.DataFrame({
        "H_ID": [r[0] for r in rows], "P_ID": 1, "W_ID": [r[1] for r in rows], "W_ZWECK": [r[2] for r in rows],
        "W_SZS": [r[3][0] for r in rows], "W_SZM": [r[3][1] for r in rows],
        "W_AZS": [r[3][2] for r in rows], "W_AZM": [r[3][3] for r in rows],
        "W_FOLGETAG": [float(r[4]) for r in rows],
        "wegmin_imp1": [r[5] for r in rows], "hvm_imp": 4, "wegkm_imp": 5.0})


def persons() -> pd.DataFrame:
    h_ids = [h_id for h_id, _legs in DIARIES]
    return pd.DataFrame({"person_id": [f"p{h_id}" for h_id in h_ids], "H_ID": h_ids, "P_ID": 1})


COLUMNS = ["person_id", "W_ID", "departure_time", "arrival_time", "preceding_purpose", "following_purpose",
           "time_imputed"]


def trip_times(build_validated_trip_table, **kwargs) -> pd.DataFrame:
    """The validated trip build of the fixture (resample on, ``RANDOM_SEED``), sorted, the compared columns."""
    table, _report = build_validated_trip_table(persons(), wege(), resample=True, random_seed=RANDOM_SEED, **kwargs)
    return table[COLUMNS].sort_values(["person_id", "departure_time"], kind="stable").reset_index(drop=True)


if __name__ == "__main__":
    from braunschweig.popsim.trips import build_validated_trip_table
    trip_times(build_validated_trip_table).to_csv(sys.argv[1], index=False, lineterminator="\n")
