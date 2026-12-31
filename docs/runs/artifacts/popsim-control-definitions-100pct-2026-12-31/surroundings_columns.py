"""Tenure and building-type columns of the two control sets (issue 927); names from braunschweig.popsim.building_type_targets.

"own_dwelling" controls owners and renters once per cell and three building types. "surroundings" controls owners and renters
within two kinds of surroundings (four columns) and the households by surroundings (two columns). Imported by evaluate_arms.py,
check_targets.py and the rehearsal; run from an eqasim-bs checkout.
"""
import numpy as np

from braunschweig.popsim import control_spec
from braunschweig.popsim.building_type_targets import SURROUNDINGS_ONE_TWO_FAMILY, SURROUNDINGS_OTHER, TENURE_BY_SURROUNDINGS

FOUR_TENURE = {name: plain for name, (plain, _) in TENURE_BY_SURROUNDINGS.items()}  # column within the surroundings -> owner or renter column
PLAIN_TENURE = tuple(dict.fromkeys(FOUR_TENURE.values()))
OWN_BUILDING = tuple(name for name, *_ in control_spec._TIER2_BUILDING_TYPE_ENTRIES)
SURROUNDINGS_BUILDING = (SURROUNDINGS_ONE_TWO_FAMILY, SURROUNDINGS_OTHER)
BUILDING = (*OWN_BUILDING, *SURROUNDINGS_BUILDING)
assert len(FOUR_TENURE) == 4 and len(PLAIN_TENURE) == 2 and len(OWN_BUILDING) == 3
ATOL = 1e-6  # households; the exact targets are sums of floats


def _sums(frame):
    return {plain: frame[[n for n, p in FOUR_TENURE.items() if p == plain]].sum(axis=1) for plain in PLAIN_TENURE}


def fold_tenure(frame):
    """Counts or rounded targets of the CONTROLS of one arm: four tenure columns become owner and renter. Two stay as they are."""
    four, plain = [n for n in FOUR_TENURE if n in frame], [n for n in PLAIN_TENURE if n in frame]
    if not four:
        assert len(plain) == 2, f"tenure controls {plain}, expected {PLAIN_TENURE}"
        return frame
    assert len(four) == 4 and not plain, f"mixed tenure controls: {four + plain}"
    return frame.drop(columns=four).assign(**_sums(frame))


def fold_exact(frame):
    """Exact targets of one arm. They always hold the owner and renter counts (after the owner limit); the four columns must add up to them."""
    four = [n for n in FOUR_TENURE if n in frame]
    assert all(n in frame for n in PLAIN_TENURE), "the exact targets hold no owner and renter counts"
    if not four:
        return frame
    assert len(four) == 4, four
    for plain, total in _sums(frame).items():
        gap = np.abs(total - frame[plain].fillna(0)).max()
        assert gap <= ATOL, f"the two columns of {plain} miss the owner or renter count of a cell by up to {gap}"
    return frame.drop(columns=four)
