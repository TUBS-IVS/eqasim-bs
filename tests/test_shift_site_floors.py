"""Tests for braunschweig.synthesis.shift_days.site_floors: the shift-work floor at documented sites (issue #709).

The allocation cases are computed by hand under the rule of ``allocate_site_floors``; unless a test says otherwise
every slot is a slot whose occupant has the class ``other`` and one class (``late``) is used. A cell is a plain
string here (in the stage it is the exchange's cell key).
"""
import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.calibration.work_time_classes import SHIFT_CLASSES
from braunschweig.synthesis.shift_days import site_floors as F

REPO = Path(__file__).resolve().parents[1]
SVB = REPO / "eqasim-data" / "data" / "braunschweig" / "svb"

HOLDER_COLUMNS = ["cell", "shift_class", "persons"]
OWN_COLUMNS = ["cell", "shift_class", "site_id", "slots"]
OTHER_COLUMNS = ["cell", "site_id", "slots"]
FLOOR_COLUMNS = ["site_id", "shift_class", "floor_persons"]
SITE_COLUMNS = ["site_id", "shift_class", "floor_persons", "slots", "reserved", "shortfall", "binding",
                "balanced_fill", "floor_cut"]


def _frames(holders, other, floors, own=()):
    return (pd.DataFrame(list(holders), columns=HOLDER_COLUMNS), pd.DataFrame(list(own), columns=OWN_COLUMNS),
            pd.DataFrame(list(other), columns=OTHER_COLUMNS), pd.DataFrame(list(floors), columns=FLOOR_COLUMNS))


def _allocate(holders, other, floors, own=(), **kwargs):
    return F.allocate_site_floors(*_frames(holders, other, floors, own), **kwargs)


def _reserved(result):
    assert list(result.columns) == ["cell", "shift_class", "site_id", "reserved"]
    return {(row.cell, row.shift_class, row.site_id): int(row.reserved) for row in result.itertuples(index=False)}


def _site(result, site_id, shift_class="late"):
    sites = result.attrs["sites"]
    assert list(sites.columns) == SITE_COLUMNS
    row = sites[(sites["site_id"] == site_id) & (sites["shift_class"] == shift_class)]
    assert len(row) == 1
    values = row.iloc[0].to_dict()
    values.pop("balanced_fill")  # fractional; asserted where a test needs it
    values["floor_cut"] = bool(values["floor_cut"])
    return {key: (int(value) if key in ("floor_persons", "slots", "reserved", "shortfall") else value)
            for key, value in values.items()}


def _site_row(site_id, floor_persons, slots, reserved, binding, shift_class="late", floor_cut=False):
    return {"site_id": site_id, "shift_class": shift_class, "floor_persons": floor_persons, "slots": slots,
            "reserved": reserved, "shortfall": floor_persons - reserved, "binding": binding, "floor_cut": floor_cut}


def test_floor_shares_by_hand():
    # WZ 29 in 2023: shift 27.6 %, night 7.4 %. evening = 0.074 / 3; late = early = (0.276 - 0.074) / 2 + 0.074 / 3.
    shares = F.floor_shares(27.6, 7.4)
    assert sorted(shares) == sorted(SHIFT_CLASSES)
    assert shares["evening"] == pytest.approx(0.024667, abs=1e-6)
    assert shares["late"] == pytest.approx(0.125667, abs=1e-6)
    assert shares["early"] == pytest.approx(0.125667, abs=1e-6)
    with pytest.raises(ValueError):
        F.floor_shares(7.4, 27.6)
    # a site where every worker is in a shift system with night work (site table): a third in each class
    assert F.floor_shares(100.0, 100.0) == pytest.approx({"evening": 1 / 3, "late": 1 / 3, "early": 1 / 3})


def _workers(spec):
    rows = []
    for site_id, has_place, class_from_trips, count in spec:
        rows += [(site_id, has_place, class_from_trips)] * count
    return pd.DataFrame(rows, columns=["site_id", "has_place", "class_from_trips"])


SECTOR_SHARES = pd.DataFrame({"wz_division": ["total", "29", "86"], "label": ["all", "cars", "health"],
                              "survey_year": [2023, 2023, 2023], "employees_thousand": [39321, 1074, 2924],
                              "share_shift_work_percent": [13.2, 27.6, 23.6],
                              "share_night_work_percent": [4.6, 7.4, 6.3]})


def test_floor_persons_count_workers_with_a_read_class():
    workers = _workers([
        ("plant", True, True, 20),
        ("plant", True, False, 3),     # no class read from the trip table: not in the base
        ("plant", False, True, 2),     # outside the exchange (no place or no home): not in the base
        ("clinic", True, True, 30),
        ("", True, True, 5),           # at no site
        ("unlisted_site", True, True, 4),
    ])
    sectors = pd.DataFrame({"site_id": ["plant", "clinic", "small_clinic"], "wz_division": ["29", "86", "86"],
                            "sector_source": ["a", "b", "c"]})
    floors = F.site_floors(workers, sectors, SECTOR_SHARES)

    assert list(floors.columns) == ["site_id", "shift_class", "wz_division", "floor_share", "base_persons",
                                    "floor_persons", "share_source"]
    assert set(floors["share_source"]) == {"division"}  # no site table given: every site from its division
    got = {(row.site_id, row.shift_class): (row.wz_division, row.floor_share, int(row.base_persons),
                                            int(row.floor_persons)) for row in floors.itertuples(index=False)}
    # plant: 20 x 0.024667 = 0.49 -> 0; 20 x 0.125667 = 2.51 -> 3 (rounded half up, not truncated).
    # clinic (shift 23.6 %, night 6.3 %): evening 0.021 x 30 = 0.63 -> 1; late/early 0.1075 x 30 = 3.225 -> 3.
    expected = {("plant", "evening"): ("29", 0.074 / 3, 20, 0), ("plant", "late"): ("29", 0.101 + 0.074 / 3, 20, 3),
                ("plant", "early"): ("29", 0.101 + 0.074 / 3, 20, 3),
                ("clinic", "evening"): ("86", 0.021, 30, 1), ("clinic", "late"): ("86", 0.1075, 30, 3),
                ("clinic", "early"): ("86", 0.1075, 30, 3)}
    assert set(got) == set(expected)
    for key, (division, share, base, floor_persons) in expected.items():
        assert got[key][0] == division and got[key][2:] == (base, floor_persons), key
        assert got[key][1] == pytest.approx(share, abs=1e-12), key
    assert floors.attrs["sites_without_workers"] == 1


def test_site_floors_rejects_a_division_without_shares():
    workers = _workers([("plant", True, True, 10)])
    sectors = pd.DataFrame({"site_id": ["plant"], "wz_division": ["10"], "sector_source": ["a"]})
    with pytest.raises(ValueError, match="10"):
        F.site_floors(workers, sectors, SECTOR_SHARES)


SITE_SHIFT_COLUMNS = ["site_id", "persons_in_shift_systems", "persons_in_night_shift_systems", "denominator_persons",
                      "share_shift_work_percent", "share_night_work_percent", "reference_year_shift_systems",
                      "reference_year_denominator", "source"]


def _site_shift_shares(rows):
    return pd.DataFrame([row + (2020, 2020, "test") for row in rows], columns=SITE_SHIFT_COLUMNS)


def test_site_shares_take_precedence_for_the_sites_they_list():
    workers = _workers([("plant", True, True, 20), ("mill", True, True, 60), ("mill", True, False, 5)])
    sectors = pd.DataFrame({"site_id": ["plant"], "wz_division": ["29"], "sector_source": ["a"]})
    # 1898 of 6002 in shift systems, 1799 of them with night work
    shift_shares = _site_shift_shares([("mill", 1898, 1799, 6002, 31.6228, 29.9733)])
    floors = F.site_floors(workers, sectors, SECTOR_SHARES, site_shift_shares=shift_shares)
    mill = floors[floors["site_id"] == "mill"].set_index("shift_class")
    assert set(mill["share_source"]) == {"site"} and set(mill["wz_division"]) == {""}
    # evening 0.299733 / 3 = 0.099911 -> 60 x 0.099911 = 5.99 -> 6; late = early = 0.0082475 + 0.099911 = 0.108159
    # -> 6.49 -> 6
    assert mill.loc["evening", "floor_share"] == pytest.approx(0.299733 / 3, abs=1e-12)
    assert mill.loc["late", "floor_share"] == pytest.approx((0.316228 - 0.299733) / 2 + 0.299733 / 3, abs=1e-12)
    assert mill["base_persons"].tolist() == [60, 60, 60]
    assert mill["floor_persons"].to_dict() == {"evening": 6, "late": 6, "early": 6}
    # the division site is the same as without the site table
    without = F.site_floors(workers, sectors, SECTOR_SHARES)
    pd.testing.assert_frame_equal(floors[floors["site_id"] == "plant"].reset_index(drop=True), without)


def test_a_site_in_both_share_tables_raises():
    workers = _workers([("plant", True, True, 20)])
    sectors = pd.DataFrame({"site_id": ["plant"], "wz_division": ["29"], "sector_source": ["a"]})
    shift_shares = _site_shift_shares([("plant", 10, 5, 20, 50.0, 25.0)])
    with pytest.raises(ValueError, match="plant"):
        F.site_floors(workers, sectors, SECTOR_SHARES, site_shift_shares=shift_shares)


def test_site_floor_shares_are_the_shares_of_site_floors_for_every_listed_site():
    sectors = pd.DataFrame({"site_id": ["plant", "unused_site"], "wz_division": ["29", "86"],
                            "sector_source": ["a", "b"]})
    shift_shares = _site_shift_shares([("mill", 1898, 1799, 6002, 31.6228, 29.9733)])
    shares = F.site_floor_shares(sectors, SECTOR_SHARES, shift_shares)
    assert list(shares.columns) == ["site_id", "shift_class", "floor_share"]
    # sorted by site and the order of SHIFT_CLASSES; a site without workers in any run is listed as well
    assert shares["site_id"].tolist() == ["mill"] * 3 + ["plant"] * 3 + ["unused_site"] * 3
    assert shares["shift_class"].tolist() == list(SHIFT_CLASSES) * 3
    # the floors of a run take exactly these shares (one rule, one owner)
    workers = _workers([("plant", True, True, 20), ("mill", True, True, 60)])
    floors = F.site_floors(workers, sectors, SECTOR_SHARES, site_shift_shares=shift_shares)
    pd.testing.assert_frame_equal(
        shares[shares["site_id"].isin(["mill", "plant"])].reset_index(drop=True),
        floors[["site_id", "shift_class", "floor_share"]].reset_index(drop=True))
    with pytest.raises(ValueError, match="plant"):
        F.site_floor_shares(sectors, SECTOR_SHARES, _site_shift_shares([("plant", 10, 5, 20, 50.0, 25.0)]))


@pytest.mark.parametrize("column", ["has_place", "class_from_trips"])
def test_site_floors_requires_boolean_flags(column):
    # 0/1 or text flags would pass astype(bool) silently ("False" reads as True)
    workers = _workers([("plant", True, True, 10)])
    workers[column] = workers[column].astype(int)
    sectors = pd.DataFrame({"site_id": ["plant"], "wz_division": ["29"], "sector_source": ["a"]})
    with pytest.raises(ValueError, match=column):
        F.site_floors(workers, sectors, SECTOR_SHARES)


@pytest.mark.parametrize("min_rate, n_warnings", [(0.5, 1), (0.25, 0)])
def test_low_share_of_read_classes_at_a_site_warns(min_rate, n_warnings, caplog):
    # 3 of the 10 placed workers at the plant carry a class read from the trip table (30 %); the clinic 10 of 10.
    caplog.set_level(logging.INFO, logger=F.logger.name)
    workers = _workers([("plant", True, True, 3), ("plant", True, False, 7), ("clinic", True, True, 10)])
    sectors = pd.DataFrame({"site_id": ["plant", "clinic"], "wz_division": ["29", "86"], "sector_source": ["a", "b"]})
    F.site_floors(workers, sectors, SECTOR_SHARES, warn_min_class_read_rate=min_rate)
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warnings) == n_warnings
    assert all("plant" in message and "clinic" not in message for message in warnings)


def test_enough_persons_spread_the_floor_by_slots():
    # x = (7.5, 2.5); cumulative rounding over the sorted cells: floor(7.5) = 7, floor(10) - 7 = 3.
    result = _allocate(holders=[("k1", "late", 20), ("k2", "late", 20)],
                       other=[("k1", "A", 30), ("k2", "A", 10)], floors=[("A", "late", 10)])
    assert _reserved(result) == {("k1", "late", "A"): 7, ("k2", "late", "A"): 3}
    assert _site(result, "A") == _site_row("A", 10, 40, 10, "none")


def test_short_cell_gives_all_and_the_other_cell_gives_more():
    # k1 gives its 2 persons; the factor of the site rises until k2 gives 8 (lam = 3.2, ask k2 = 3.2 x 2.5).
    result = _allocate(holders=[("k1", "late", 2), ("k2", "late", 20)],
                       other=[("k1", "A", 30), ("k2", "A", 10)], floors=[("A", "late", 10)])
    assert _reserved(result) == {("k1", "late", "A"): 2, ("k2", "late", "A"): 8}
    assert _site(result, "A") == _site_row("A", 10, 40, 10, "none")


def test_short_cell_is_shared_in_proportion():
    # asks 6 and 2 against 4 persons: g = 0.5; neither factor can rise (the asks already equal the slots).
    result = _allocate(holders=[("k", "late", 4)], other=[("k", "A", 6), ("k", "B", 2)],
                       floors=[("A", "late", 6), ("B", "late", 2)])
    assert _reserved(result) == {("k", "late", "A"): 3, ("k", "late", "B"): 1}
    assert _site(result, "A") == _site_row("A", 6, 6, 3, "supply")
    assert _site(result, "B") == _site_row("B", 2, 2, 1, "supply")


@pytest.mark.parametrize("persons, reserved, binding", [(100, 12, "slots"), (3, 3, "supply")],
                         ids=["slots_reached", "cut_floor_not_reached"])
def test_floor_above_the_slots_is_cut_and_named(persons, reserved, binding):
    # floor 50 against 12 slots: cut to 12. With 3 persons the cut floor is not reached either: the binding says
    # supply and floor_cut keeps the cut visible beside it.
    result = _allocate(holders=[("k", "late", persons)], other=[("k", "A", 12)], floors=[("A", "late", 50)])
    assert _reserved(result) == {("k", "late", "A"): reserved}
    assert _site(result, "A") == _site_row("A", 50, 12, reserved, binding, floor_cut=True)


def test_a_spare_person_goes_to_a_site_below_its_floor():
    # 4 persons, asks 5 and 2: x = (20/7, 8/7) rounds to (2, 1) and leaves one person. The refill gives that person
    # to A (sites in sorted order; A has a slot left); B then finds no spare person.
    result = _allocate(holders=[("k", "late", 4)], other=[("k", "A", 5), ("k", "B", 2)],
                       floors=[("A", "late", 5), ("B", "late", 2)])
    assert _reserved(result) == {("k", "late", "A"): 3, ("k", "late", "B"): 1}
    assert _site(result, "A") == _site_row("A", 5, 5, 3, "supply")
    assert _site(result, "B") == _site_row("B", 2, 2, 1, "supply")


def test_supply_shortfall_is_named():
    # 3 persons in all, each cell gives everyone; the factor stops at slots / floor = 4.
    result = _allocate(holders=[("k1", "late", 1), ("k2", "late", 2)],
                       other=[("k1", "A", 30), ("k2", "A", 10)], floors=[("A", "late", 10)])
    assert _reserved(result) == {("k1", "late", "A"): 1, ("k2", "late", "A"): 2}
    assert _site(result, "A") == _site_row("A", 10, 40, 3, "supply")


@pytest.mark.parametrize("holders", [[("k1", "late", 0)], []], ids=["zero_persons_row", "no_holder_row"])
def test_site_without_slots_and_cell_without_persons(holders, caplog):
    caplog.set_level(logging.INFO, logger=F.logger.name)
    result = _allocate(holders=holders, other=[("k1", "B", 8)], floors=[("A", "late", 5), ("B", "late", 5)])
    assert _reserved(result) == {}
    assert _site(result, "A") == _site_row("A", 5, 0, 0, "slots", floor_cut=True)
    assert _site(result, "B") == _site_row("B", 5, 8, 0, "supply")
    # no error; one warning, because the class has a floor and nothing is reserved for it (whatever the threshold)
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warnings) == 1 and "late" in warnings[0]


@pytest.mark.parametrize("warn_shortfall_rate, n_warnings", [(0.5, 1), (0.8, 0)])
def test_high_shortfall_warns(warn_shortfall_rate, n_warnings, caplog):
    # 3 persons for a floor of 10: shortfall 7/10 = 70 %
    caplog.set_level(logging.INFO, logger=F.logger.name)
    result = _allocate(holders=[("k", "late", 3)], other=[("k", "A", 40)], floors=[("A", "late", 10)],
                       warn_shortfall_rate=warn_shortfall_rate)
    assert _site(result, "A") == _site_row("A", 10, 40, 3, "supply")
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warnings) == n_warnings and all("late" in message for message in warnings)


def test_large_floor_is_reached_after_many_iterations():
    # A plant-sized floor with a short cell: k1 gives its 4800 persons, the factor rises towards 1.6 at the rate
    # 4800 / 6000 per iteration until k2 gives 1200. A stop on a relative factor change of 1e-9 left the fill about
    # 5e-6 below 6000, which the rounding turned into 5999.
    result = _allocate(holders=[("k1", "late", 4800), ("k2", "late", 10000)],
                       other=[("k1", "A", 21000), ("k2", "A", 3000)], floors=[("A", "late", 6000)])
    assert _reserved(result) == {("k1", "late", "A"): 4800, ("k2", "late", "A"): 1200}
    assert _site(result, "A") == _site_row("A", 6000, 24000, 6000, "none")
    assert result.attrs["converged"]["late"]


@pytest.mark.parametrize("short_persons, short_slots, other_slots, expected", [
    (5800, 23500, 500, (5800, 200)),    # converges at the rate 5800 / 6000 = 0.967 under the factor update
    (5950, 23900, 100, (5950, 50)),     # rate 0.992
], ids=["rate_0.967", "rate_0.992"])
def test_slow_balancing_settles_without_the_iteration_cap(short_persons, short_slots, other_slots, expected, caplog):
    # A short cell holds most of the floor: the update lam * F / fill closes the gap by only (1 - rate) per pass and
    # did not settle in 200 passes. The factor of each site is now solved for directly.
    caplog.set_level(logging.INFO, logger=F.logger.name)
    result = _allocate(holders=[("k1", "late", short_persons), ("k2", "late", 10000)],
                       other=[("k1", "A", short_slots), ("k2", "A", other_slots)], floors=[("A", "late", 6000)])
    assert _reserved(result) == {("k1", "late", "A"): expected[0], ("k2", "late", "A"): expected[1]}
    assert result.attrs["converged"]["late"]
    assert [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING] == []


def test_an_unsettled_gap_is_refilled_to_the_cut_floor():
    # Reviewer case: k1 gives its 9900 persons, k2 must give 100 of its 500. With the balancing stopped after one
    # pass the fill is 9950.25; the refill takes the rest from k2, which has persons and slots left.
    result = _allocate(holders=[("k1", "late", 9900), ("k2", "late", 500)],
                       other=[("k1", "A", 99000), ("k2", "A", 500)], floors=[("A", "late", 10000)],
                       max_iterations=1, warn_shortfall_rate=1.0)
    assert _reserved(result) == {("k1", "late", "A"): 9900, ("k2", "late", "A"): 100}
    assert _site(result, "A") == _site_row("A", 10000, 99500, 10000, "none")
    # and with the default limit the balancing itself settles there
    result = _allocate(holders=[("k1", "late", 9900), ("k2", "late", 500)],
                       other=[("k1", "A", 99000), ("k2", "A", 500)], floors=[("A", "late", 10000)])
    assert _reserved(result) == {("k1", "late", "A"): 9900, ("k2", "late", "A"): 100}
    assert result.attrs["converged"]["late"]


def test_an_other_slot_is_reserved_for_one_class_only():
    # evening first: 2 of the 3 free slots; late then finds 1 left (its floor of 2 is cut to 1).
    result = _allocate(holders=[("k", "evening", 2), ("k", "late", 5)], other=[("k", "A", 3)],
                       floors=[("A", "evening", 2), ("A", "late", 2)])
    assert _reserved(result) == {("k", "evening", "A"): 2, ("k", "late", "A"): 1}
    assert _site(result, "A", "evening") == _site_row("A", 2, 3, 2, "none", "evening")
    assert _site(result, "A", "late") == _site_row("A", 2, 1, 1, "slots", "late", floor_cut=True)


def test_reserved_slots_use_the_class_own_slots_first():
    # late reserves 2 of its 2 own slots plus 1 free slot: the free slot stays free for early.
    result = _allocate(holders=[("k", "late", 5), ("k", "early", 1)], other=[("k", "A", 1)],
                       own=[("k", "late", "A", 2)], floors=[("A", "late", 2), ("A", "early", 1)])
    assert _reserved(result) == {("k", "late", "A"): 2, ("k", "early", "A"): 1}
    assert _site(result, "A", "late") == _site_row("A", 2, 3, 2, "none", "late")
    assert _site(result, "A", "early") == _site_row("A", 1, 1, 1, "none", "early")


def test_cell_limit_takes_back_the_largest_rounding_gain_and_refills_it():
    # x = 0.5 in every cell and site; the per-site rounding gives both sites their unit in k2, which has one
    # person: the gain 1 - 0.5 ties, so the smaller site id (A) gives it back. The refill then gives A its rounded
    # total of 1 again from k1, the only cell with a spare person and a spare slot of A.
    result = _allocate(holders=[("k1", "late", 1), ("k2", "late", 1)],
                       other=[("k1", "A", 1), ("k1", "B", 1), ("k2", "A", 1), ("k2", "B", 1)],
                       floors=[("A", "late", 1), ("B", "late", 1)])
    assert _reserved(result) == {("k1", "late", "A"): 1, ("k2", "late", "B"): 1}
    assert _site(result, "A") == _site_row("A", 1, 2, 1, "none")
    assert _site(result, "B") == _site_row("B", 1, 2, 1, "none")
    assert result.attrs["taken_back_by_cell_limit"] == {"evening": 0, "late": 1, "early": 0}
    assert result.attrs["refilled_after_cell_limit"] == {"evening": 0, "late": 1, "early": 0}


def test_unit_without_a_spare_person_and_slot_is_not_refilled():
    # Balanced by hand (lam_B = lam_C = 4/3): x(k1) = (0, 2/3, 1/3), x(k2) = (2/3, 4/3, 0), x(k3) = (1/3, 0, 2/3)
    # for (A, B, C). Rounded per site: A 1 in k3, B 2 in k2, C 1 in k3. k3 has one person; A has the larger gain
    # (1 - 1/3) and gives its unit back. k1 has the only spare person but no slot of A: A stays at 0, a real
    # shortfall of persons.
    result = _allocate(holders=[("k1", "late", 1), ("k2", "late", 2), ("k3", "late", 1)],
                       other=[("k1", "B", 2), ("k1", "C", 2), ("k2", "A", 2), ("k2", "B", 2), ("k3", "A", 1),
                              ("k3", "C", 2)],
                       floors=[("A", "late", 1), ("B", "late", 2), ("C", "late", 1)])
    assert _reserved(result) == {("k2", "late", "B"): 2, ("k3", "late", "C"): 1}
    assert _site(result, "A") == _site_row("A", 1, 3, 0, "supply")
    assert _site(result, "B") == _site_row("B", 2, 4, 2, "none")
    assert _site(result, "C") == _site_row("C", 1, 4, 1, "none")
    assert result.attrs["taken_back_by_cell_limit"]["late"] == 1
    assert result.attrs["refilled_after_cell_limit"]["late"] == 0


def test_iteration_cap_warns_once_and_keeps_the_limits(caplog):
    caplog.set_level(logging.INFO, logger=F.logger.name)
    result = _allocate(holders=[("k1", "late", 2), ("k2", "late", 20)],
                       other=[("k1", "A", 30), ("k2", "A", 10)], floors=[("A", "late", 10)], max_iterations=1,
                       warn_shortfall_rate=1.0)  # the shortfall of 6/10 would warn on its own
    warnings = [record for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warnings) == 1
    # one pass at lam = 1: x = (2, 2.5) rounds to (2, 2); the refill brings the site to its floor from k2, which has
    # 18 persons and 8 slots left
    assert _reserved(result) == {("k1", "late", "A"): 2, ("k2", "late", "A"): 8}
    assert not result.attrs["converged"]["late"]


def _random_instance(seed=20261210):
    rng = np.random.default_rng(seed)
    cells = ["c%03d" % i for i in range(200)]
    sites = ["s1", "s2", "s3", "s4"]  # s4 has no slot anywhere
    holders, own, other = [], [], []
    for cell in cells:
        for name in SHIFT_CLASSES:
            persons = 0 if rng.random() < 0.25 else int(rng.integers(1, 6))
            if persons == 0 and rng.random() < 0.5:
                continue  # a cell without persons of the class, sometimes without a row at all
            holders.append((cell, name, persons))
        for site in sites[:3]:
            if rng.random() < 0.5:
                other.append((cell, site, int(rng.integers(1, 5))))
            for name in SHIFT_CLASSES:
                if rng.random() < 0.2:
                    own.append((cell, name, site, int(rng.integers(1, 3))))
    floors = [(site, name, int(rng.integers(0, 150))) for site in sites for name in SHIFT_CLASSES]
    return _frames(holders, other, floors, own)


def test_allocation_keeps_every_limit():
    holders, own, other, floors = _random_instance()
    result = F.allocate_site_floors(holders, own, other, floors)
    assert pd.api.types.is_integer_dtype(result["reserved"]) and (result["reserved"] > 0).all()

    per_site = result.groupby(["site_id", "shift_class"])["reserved"].sum()
    floor_of = floors.set_index(["site_id", "shift_class"])["floor_persons"]
    assert (per_site <= floor_of.reindex(per_site.index)).all()

    per_cell = result.groupby(["cell", "shift_class"])["reserved"].sum()
    persons_of = holders.set_index(["cell", "shift_class"])["persons"]
    assert (per_cell <= persons_of.reindex(per_cell.index, fill_value=0)).all()

    # A class takes its own slots first; whatever it reserves beyond them uses free slots, each for one class.
    merged = result.merge(own, on=["cell", "shift_class", "site_id"], how="left")
    merged["beyond_own"] = (merged["reserved"] - merged["slots"].fillna(0)).clip(lower=0)
    beyond_own = merged.groupby(["cell", "site_id"])["beyond_own"].sum()
    free_of = other.set_index(["cell", "site_id"])["slots"]
    assert (beyond_own <= free_of.reindex(beyond_own.index, fill_value=0)).all()

    sites = result.attrs["sites"]
    assert list(sites.columns) == SITE_COLUMNS and len(sites) == len(floors)
    joined = sites.set_index(["site_id", "shift_class"])
    assert (joined["reserved"] == per_site.reindex(joined.index, fill_value=0)).all()
    assert (sites["shortfall"] == sites["floor_persons"] - sites["reserved"]).all()
    assert set(sites["binding"]) <= {"none", "supply", "slots"}
    assert (sites.loc[sites["binding"] == "none", "reserved"]
            == sites.loc[sites["binding"] == "none", "floor_persons"]).all()
    assert (sites.loc[sites["binding"] == "slots", "reserved"]
            == sites.loc[sites["binding"] == "slots", "slots"]).all()
    assert (sites.loc[sites["site_id"] == "s4", ["slots", "reserved"]] == 0).all().all()
    cut_floor = np.minimum(sites["floor_persons"], sites["slots"])
    assert (sites["balanced_fill"] <= cut_floor + 1e-9).all()
    # Strict, so that the limits above are not met by reserving little: every site and class with a positive cut
    # floor min(floor_persons, slots) whose balanced fill reached it (balanced_fill >= cut floor - 1e-6) ends with
    # reserved == floor(balanced_fill + 1e-6), i.e. its cut floor. In this seeded instance the cell limit takes units
    # back in every class, so the refill is exercised; 8 of the 9 pairs at the sites with slots qualify.
    reached = (cut_floor > 0) & (sites["balanced_fill"] >= cut_floor - 1e-6)
    assert reached.sum() >= 8
    assert (sites.loc[reached, "reserved"] == np.floor(sites.loc[reached, "balanced_fill"] + 1e-6)).all()
    assert all(result.attrs["taken_back_by_cell_limit"][name] > 0 for name in SHIFT_CLASSES)
    assert (sites["floor_cut"] == (sites["floor_persons"] > sites["slots"])).all()
    assert result["cell"].nunique() >= 50

    # A site below its cut floor has no cell left with both a person of the class and a slot of the site for the
    # class: the refill stops only there. The free slots left for a class are the other slots less what the earlier
    # classes (order of SHIFT_CLASSES) reserved beyond their own slots.
    reserved_of = result.set_index(["cell", "shift_class", "site_id"])["reserved"].to_dict()
    own_of = own.set_index(["cell", "shift_class", "site_id"])["slots"].to_dict()
    persons_of = holders.set_index(["cell", "shift_class"])["persons"].to_dict()
    free_left = other.set_index(["cell", "site_id"])["slots"].to_dict()
    cells = sorted(set(own["cell"]) | set(other["cell"]))
    below = sites[sites["reserved"] < cut_floor]
    assert len(below) >= 1  # positive control: this instance has a site below its cut floor
    for name in SHIFT_CLASSES:
        taken = {cell: sum(value for (c, n, _), value in reserved_of.items() if c == cell and n == name)
                 for cell in cells}
        for site in below.loc[below["shift_class"] == name, "site_id"]:
            for cell in cells:
                slots_left = (own_of.get((cell, name, site), 0) + free_left.get((cell, site), 0)
                              - reserved_of.get((cell, name, site), 0))
                assert not (persons_of.get((cell, name), 0) > taken[cell] and slots_left > 0), (name, site, cell)
        for cell, site in list(free_left):
            beyond_own = reserved_of.get((cell, name, site), 0) - own_of.get((cell, name, site), 0)
            free_left[(cell, site)] -= max(0, beyond_own)


def test_allocation_does_not_depend_on_row_order():
    frames = _random_instance()
    first = F.allocate_site_floors(*frames)
    shuffled = [frame.sample(frac=1.0, random_state=11) for frame in frames]
    second = F.allocate_site_floors(*shuffled)
    pd.testing.assert_frame_equal(first.reset_index(drop=True), second.reset_index(drop=True))
    pd.testing.assert_frame_equal(first.attrs["sites"], second.attrs["sites"])


@pytest.mark.parametrize("change", ["duplicate_holder", "negative_slots", "unknown_class", "fractional_persons"])
def test_allocation_rejects_broken_input(change):
    holders, own, other, floors = _frames(holders=[("k", "late", 4)], other=[("k", "A", 6)],
                                          floors=[("A", "late", 2)])
    if change == "duplicate_holder":
        holders = pd.concat([holders, holders], ignore_index=True)
    elif change == "negative_slots":
        other.loc[0, "slots"] = -1
    elif change == "unknown_class":
        floors.loc[0, "shift_class"] = "night"
    else:
        holders.loc[0, "persons"] = 2.5
    with pytest.raises(ValueError):
        F.allocate_site_floors(holders, own, other, floors)


SHARES_HEADER = ("wz_division,label,survey_year,employees_thousand,share_shift_work_percent,"
                 "share_night_work_percent")
SECTORS_HEADER = "site_id,wz_division,sector_source"
SITE_SHARES_HEADER = ",".join(SITE_SHIFT_COLUMNS)


@pytest.mark.parametrize("lines", [
    ["# source", SITE_SHARES_HEADER.replace(",source", ""), "mill,1898,1799,6002,31.6228,29.9733,2020,2025"],
    [SITE_SHARES_HEADER, "mill,10,5,20,50.0,25.0,2020,2020,a", "mill,10,5,20,50.0,25.0,2020,2020,b"],
    [SITE_SHARES_HEADER, "mill,10,12,20,50.0,60.0,2020,2020,a"],     # night persons above shift persons
    [SITE_SHARES_HEADER, "mill,30,5,20,150.0,25.0,2020,2020,a"],     # shift persons above the denominator
    [SITE_SHARES_HEADER, "mill,10.5,5,20,52.5,25.0,2020,2020,a"],    # not a whole number of persons
    [SITE_SHARES_HEADER, "mill,10,5,20,50.1,25.0,2020,2020,a"],      # share not 100 x persons / denominator
    [SITE_SHARES_HEADER, "mill,0,0,20,0.0,0.0,2020,2020,a"],         # share outside (0, 100]
    [SITE_SHARES_HEADER, "mill,10,5,0,50.0,25.0,2020,2020,a"],       # no denominator
], ids=["missing_column", "duplicate", "night_above_shift_persons", "shift_above_denominator", "fractional",
        "share_not_from_persons", "share_zero", "denominator_zero"])
def test_read_site_shift_shares_rejects_a_broken_table(tmp_path, lines):
    path = tmp_path / "broken_site_shares.csv"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ValueError) as error:
        F.read_site_shift_shares(str(path))
    assert path.name in str(error.value)


@pytest.mark.parametrize("reader, lines", [
    ("shares", ["# source", "wz_division,label,survey_year,employees_thousand,share_shift_work_percent",
                "29,cars,2023,1074,27.6"]),
    ("shares", [SHARES_HEADER, "29,cars,2023,1074,27.6,7.4", "29,cars again,2023,1074,27.6,7.4"]),
    ("shares", [SHARES_HEADER, "29,cars,2023,1074,0,0"]),
    ("shares", [SHARES_HEADER, "29,cars,2023,1074,100,7.4"]),
    ("shares", [SHARES_HEADER, "29,cars,2023,1074,7.4,27.6"]),
    ("sectors", ["site_id,sector_source", "plant,a"]),
    ("sectors", [SECTORS_HEADER, "plant,29,a", "plant,86,b"]),
    ("sectors", [SECTORS_HEADER, "plant,,a"]),
], ids=["shares_missing_column", "shares_duplicate", "shares_zero", "shares_hundred", "night_above_shift",
        "sectors_missing_column", "sectors_duplicate", "sectors_missing_division"])
def test_readers_reject_a_broken_table(tmp_path, reader, lines):
    path = tmp_path / ("broken_%s.csv" % reader)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    read = F.read_sector_shares if reader == "shares" else F.read_site_sectors
    with pytest.raises(ValueError) as error:
        read(str(path))
    assert path.name in str(error.value)


def test_readers_accept_the_committed_tables():
    shares = F.read_sector_shares(str(SVB / "mikrozensus_shift_work_by_division.csv"))
    sectors = F.read_site_sectors(str(SVB / "shift_site_sectors.csv"))
    assert list(shares.columns) == SHARES_HEADER.split(",")
    assert list(sectors.columns) == SECTORS_HEADER.split(",")
    # the division is the join key and must be read as text on both sides ("total" is a row of the shares)
    assert len(sectors) > 0 and set(sectors["wz_division"]) <= set(shares["wz_division"])
    site_shares = F.read_site_shift_shares(str(SVB / "shift_site_shift_shares.csv"))
    assert list(site_shares.columns) == SITE_SHIFT_COLUMNS and len(site_shares) > 0
