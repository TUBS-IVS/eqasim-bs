"""Inputs of the byte-identity check of the ``whole_chain`` time-imputation mode (issue #709, PR #722 review).

``wege()`` and ``persons()`` build a small MiD diary set with fully timed donors (the stage-A pools), mixed diaries
(readable and coded legs) and fully coded rbW-style diaries; ``trip_times(build)`` runs the validated trip build on
them and returns the columns the comparison reads. ``tests/fixtures/time_imputation_whole_chain_base_8a13c796.csv``
holds what base commit 8a13c796 (before the keep-readable rule) produced with this module and ``RANDOM_SEED``:
the ``whole_chain`` mode must reproduce it byte-identically. Regenerate it only from that commit (copy this module
into a worktree of 8a13c796 and run ``python tests/time_imputation_mode_fixture.py <out.csv>`` there).
"""
from __future__ import annotations

import sys

import pandas as pd

RANDOM_SEED = 1234
CODED = (701, 701, 701, 701)
NO_ANSWER = (99, 99, 99, 99)

#: (H_ID, [(W_ZWECK, (W_SZS, W_SZM, W_AZS, W_AZM), wegmin_imp1), ...]) in diary order.
DIARIES = [
    (1, [(1, (7, 0, 7, 30), 30.0), (8, (16, 0, 16, 30), 30.0)]),
    (2, [(1, (9, 0, 9, 20), 20.0), (4, (17, 0, 17, 15), 15.0), (8, (18, 0, 18, 20), 20.0)]),
    (3, [(1, (6, 0, 6, 40), 40.0), (8, (14, 30, 15, 0), 30.0)]),
    # Mixed diaries (sorted before the fully coded ones).
    (4, [(1, (5, 30, 6, 0), 30.0), (8, (14, 0, 14, 30), 30.0), (4, NO_ANSWER, 15.0), (8, (18, 0, 18, 30), 30.0)]),
    (5, [(1, (7, 30, 8, 0), 30.0), (4, (17, 0, 99, 99), 25.0), (8, (19, 0, 19, 20), 20.0)]),
    # The return home at 00:30 is flagged as arriving on the next day (W_FOLGETAG 1, NEXT_DAY below).
    (6, [(1, (20, 0, 20, 30), 30.0), (4, NO_ANSWER, 10.0), (8, (0, 30, 0, 50), 20.0)]),
    # Fully coded (rbW-style) diaries.
    (7, [(1, CODED, 25.0), (8, CODED, 25.0)]),
    (8, [(1, CODED, 45.0), (4, CODED, 10.0), (8, CODED, 35.0)]),
]


#: W_FOLGETAG per (H_ID, W_ID) where it is not 0: 1 = arrival on the next day; 701 on the coded rbW-style legs.
NEXT_DAY = {(6, 3): 1, **{(h_id, w_id): 701 for h_id in (7, 8) for w_id in (1, 2, 3)}}


def wege() -> pd.DataFrame:
    rows = [(h_id, w_id, purpose, times, wegmin)
            for h_id, legs in DIARIES for w_id, (purpose, times, wegmin) in enumerate(legs, start=1)]
    return pd.DataFrame({
        "H_ID": [r[0] for r in rows], "P_ID": 1, "W_ID": [r[1] for r in rows], "W_ZWECK": [r[2] for r in rows],
        "W_SZS": [r[3][0] for r in rows], "W_SZM": [r[3][1] for r in rows],
        "W_AZS": [r[3][2] for r in rows], "W_AZM": [r[3][3] for r in rows],
        "hvm_imp": 4, "wegkm_imp": 5.0, "wegmin_imp1": [r[4] for r in rows],
        "W_FOLGETAG": [NEXT_DAY.get((r[0], r[1]), 0) for r in rows]})


def persons() -> pd.DataFrame:
    h_ids = [h_id for h_id, _legs in DIARIES]
    return pd.DataFrame({"person_id": [f"p{h_id}" for h_id in h_ids], "H_ID": h_ids, "P_ID": 1})


COLUMNS = ["person_id", "W_ID", "departure_time", "arrival_time", "preceding_purpose", "following_purpose"]


def trip_times(build_validated_trip_table, **kwargs) -> pd.DataFrame:
    """The validated trip build of the fixture (resample on, ``RANDOM_SEED``), sorted, the compared columns."""
    table, _report = build_validated_trip_table(persons(), wege(), resample=True, random_seed=RANDOM_SEED, **kwargs)
    return table[COLUMNS].sort_values(["person_id", "departure_time"], kind="stable").reset_index(drop=True)


if __name__ == "__main__":
    from braunschweig.popsim.trips import build_validated_trip_table
    trip_times(build_validated_trip_table).to_csv(sys.argv[1], index=False, lineterminator="\n")
