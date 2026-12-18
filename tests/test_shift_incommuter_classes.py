"""Early and late days for commuters from outside (issue #709, ADR-0219 decision 14).

The resident shares per town and place type, the joint whole-number allocation of the classes per destination
district, the donor pools by what the plan will carry, and the wiring into the in-commuter stage (switch on and
off, fixture level).
"""
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from braunschweig.calibration.work_time_classes import classify_stay
from braunschweig.synthesis import incommuters
from braunschweig.synthesis.shift_days import incommuter_classes as ic
from braunschweig.synthesis.shift_days import places
from braunschweig.synthesis.shift_days import site_floors
from braunschweig.synthesis.shift_days import resident_class_shares_stage as shares_stage
from tests.incommuter_donor_fixture import with_donor_household

H = 3600.0
DISTRICT = "03101"
REPO = Path(__file__).resolve().parents[1]


# -- helpers --------------------------------------------------------------------------------------------------


def _shares(rows):
    """A shares frame from ``(town, place_type, share_early, share_late)`` rows (cell rows, no region rows)."""
    frame = pd.DataFrame(rows, columns=["town", "place_type", "share_early", "share_late"])
    frame.insert(2, "n_residents", 100)
    return frame


def _agents(cells, district=DISTRICT, start=0):
    """Agents from ``(town, place_type, n)``; ids consecutive from ``start``."""
    rows, agent_id = [], start
    for town, place_type, n in cells:
        for _ in range(n):
            rows.append((agent_id, district, town, place_type))
            agent_id += 1
    return pd.DataFrame(rows, columns=["agent_id", "district", "town", "place_type"])


def _site_agents(cells, district=DISTRICT):
    """Agents from ``(town, place_type, site_id, n)``; ids consecutive from 0."""
    rows, agent_id = [], 0
    for town, place_type, site_id, n in cells:
        for _ in range(n):
            rows.append((agent_id, district, town, place_type, site_id))
            agent_id += 1
    return pd.DataFrame(rows, columns=["agent_id", "district", "town", "place_type", "site_id"])


def _floors(rows):
    """Floor shares from ``(site_id, early, late)``; the night class is listed too and never used."""
    return pd.DataFrame([(site, cls, share) for site, early, late in rows
                         for cls, share in (("evening", 0.05), ("late", late), ("early", early))],
                        columns=["site_id", "shift_class", "floor_share"])


def _twenty_towns():
    cells, rows = [], []
    for i in range(20):
        town = "T%02d" % i
        cells += [(town, "care", 1), (town, "other", 9)]
        rows += [(town, "care", 0.20, 0.10), (town, "other", 0.05, 0.10)]
    return _agents(cells), _shares(rows)


def _counts(classes):
    return classes.value_counts().reindex(list(ic.INCOMMUTER_CLASSES), fill_value=0).to_dict()


# -- resident shares ------------------------------------------------------------------------------------------


def test_a_pair_is_pulled_towards_its_place_type_in_the_region():
    residents = pd.DataFrame({
        "town": ["A"] * 10 + ["B"] * 40, "place_type": "care",
        "work_time_class": ["late"] * 5 + ["other"] * 5 + ["other"] * 40})
    shares = ic.resident_class_shares(residents, prior_strength=50.0)
    region = shares[(shares["town"] == ic.REGION_TOWN) & (shares["place_type"] == "care")].iloc[0]
    assert region["share_late"] == pytest.approx(0.10)
    pair = shares[(shares["town"] == "A") & (shares["place_type"] == "care")].iloc[0]
    assert pair["n_residents"] == 10
    assert pair["share_late"] == pytest.approx(10.0 / 60.0)
    assert pair["share_late"] == pytest.approx(0.1667, abs=1e-4)
    assert pair["share_early"] == 0.0


def test_a_pair_without_residents_takes_the_region_row_and_is_counted():
    residents = pd.DataFrame({"town": ["A"] * 4, "place_type": "care",
                              "work_time_class": ["early", "other", "other", "other"]})
    shares = ic.resident_class_shares(residents, prior_strength=50.0)
    counts = ic.expected_class_counts(_agents([("Z", "care", 2)]), shares)
    assert counts["prior"].tolist() == ["region_fallback"]
    assert counts["share_early"].iloc[0] == pytest.approx(0.25)
    assert counts["expected_early"].iloc[0] == pytest.approx(0.5)
    assert counts.attrs["n_region_fallback"] == 2


def test_a_place_type_without_residents_in_the_region_gives_other_and_is_counted():
    residents = pd.DataFrame({"town": ["A"], "place_type": "care", "work_time_class": ["early"]})
    shares = ic.resident_class_shares(residents, prior_strength=50.0)
    assert set(shares["place_type"]) == {"care"}       # no region row for logistics
    agents = _agents([("A", "logistics", 3)])
    counts = ic.expected_class_counts(agents, shares)
    assert counts["prior"].tolist() == ["no_prior"]
    assert counts.attrs["n_no_prior"] == 3
    classes = ic.allocate_incommuter_classes(agents, shares, random_seed=1)
    assert (classes == "other").all()


def test_an_agent_without_a_place_is_other():
    shares = _shares([("A", "care", 1.0, 0.0)])
    agents = _agents([("A", "care", 1), ("A", None, 2)])
    counts = ic.expected_class_counts(agents, shares)
    assert counts.attrs["n_no_place"] == 2
    classes = ic.allocate_incommuter_classes(agents, shares, random_seed=3)
    assert classes.loc[0] == "early"
    assert (classes.loc[[1, 2]] == "other").all()


# -- joint allocation -----------------------------------------------------------------------------------------


def test_the_twenty_town_example_gets_its_thirteen_early_days():
    agents, shares = _twenty_towns()
    shuffled = agents.sample(frac=1.0, random_state=11).reset_index(drop=True)
    for seed in range(20):
        for frame in (agents, shuffled):
            counts = _counts(ic.allocate_incommuter_classes(frame, shares, random_seed=seed))
            assert counts["early"] == 13 and counts["late"] == 20, (seed, counts)


def test_one_agent_with_two_halves_gets_one_shift_not_two():
    shares = _shares([("A", "split", 0.5, 0.5)])
    agents = _agents([("A", "split", 1), ("A", None, 199)])
    seen = set()
    for seed in range(40):
        classes = ic.allocate_incommuter_classes(agents, shares, random_seed=seed)
        counts = _counts(classes)
        assert counts["early"] + counts["late"] == 1
        assert classes.loc[0] in ("early", "late")
        seen.add(classes.loc[0])
    assert seen == {"early", "late"}


def test_two_cells_where_only_one_table_exists_get_that_table():
    shares = _shares([("A", "p1", 0.6, 0.4), ("A", "p2", 0.0, 0.6)])
    agents = _agents([("A", "p1", 1), ("A", "p2", 1)])
    for seed in range(50):
        classes = ic.allocate_incommuter_classes(agents, shares, random_seed=seed)
        assert classes.loc[0] == "early" and classes.loc[1] == "late", seed


def test_three_one_person_cells_keep_their_zeros():
    # early (0.6, 0, 0.4), late (0.4, 0.6, 0), so other (0, 0.4, 0.6): each class total is exactly 1 and only two
    # tables exist. The first cell is early in table A (cost (e1 + e2 + e3) / 0.6) and late in table B (cost
    # (e4 + e5 + e6) / 0.4): P(A) = P(Beta(3, 3) < 0.6) = 0.6826. Why 200 seeds (about 8 s, 40 ms per allocation): the
    # binomial sd is 3.3 pp, so the range 55-80 % stays 4 sd away from the exact value; 100 seeds would leave 2.7 sd.
    shares = _shares([("A", "p1", 0.6, 0.4), ("A", "p2", 0.0, 0.6), ("A", "p3", 0.4, 0.0)])
    agents = _agents([("A", "p1", 1), ("A", "p2", 1), ("A", "p3", 1)])
    zero = {0: "other", 1: "early", 2: "late"}
    n_first_early = 0
    for seed in range(200):
        classes = ic.allocate_incommuter_classes(agents, shares, random_seed=seed)
        for agent, forbidden in zero.items():
            assert classes.loc[agent] != forbidden
        assert sorted(classes) == ["early", "late", "other"]
        n_first_early += classes.loc[0] == "early"
    assert 0.55 <= n_first_early / 200 <= 0.80, n_first_early


def test_ten_equal_cells_share_a_rounded_total_evenly():
    """Ten one-person cells at early 0.26: the district total is fixed at round(2.6) = 3 in every seed, so by
    symmetry each cell is early in 3 / 10 = 0.30 of the seeds, not in 0.26: with whole totals the expectation of a
    cell cannot hold on average (the brief's 'what is not promised').

    Why 400 seeds (about 15 s): the range 22-38 % is checked for EACH of the ten cells; at 400 seeds the binomial sd of
    one cell is 2.3 pp, so 8 pp is 3.5 sd per cell; 200 seeds would leave 2.5 sd and a one-in-ten chance that a
    correct rule misses for one of the ten cells."""
    shares = _shares([("A", "p%d" % i, 0.26, 0.0) for i in range(10)])
    agents = _agents([("A", "p%d" % i, 1) for i in range(10)])
    early = np.zeros(10)
    for seed in range(400):
        classes = ic.allocate_incommuter_classes(agents, shares, random_seed=seed)
        assert _counts(classes)["early"] == 3
        early += (classes.sort_index() == "early").to_numpy()
    assert ((early / 400 >= 0.22) & (early / 400 <= 0.38)).all(), early / 400


def test_small_cells_get_shift_days():
    # Why 100 seeds (about 6 s): the care workers' count of early days per seed has an sd of about 1.5, so the mean of
    # 100 seeds has an sd of about 0.15 and the range 2.5-5.5 lies more than 7 sd from the rule's mean (about 3.7).
    agents, shares = _twenty_towns()
    care = agents.loc[agents["place_type"] == "care", "agent_id"]
    held = [(ic.allocate_incommuter_classes(agents, shares, random_seed=seed).loc[care] == "early").sum()
            for seed in range(100)]
    assert 2.5 <= np.mean(held) <= 5.5, np.mean(held)


def test_every_cell_is_within_one_of_each_expectation_and_adds_up_to_its_agents():
    rng = np.random.default_rng(5)
    rows, cells = [], []
    for i in range(30):
        early = float(rng.uniform(0, 0.5))
        late = float(rng.uniform(0, 1 - early))
        rows.append(("T%d" % (i % 7), "p%d" % i, early, late))
        cells.append(("T%d" % (i % 7), "p%d" % i, int(rng.integers(1, 12))))
    shares, agents = _shares(rows), _agents(cells)
    counts = ic.expected_class_counts(agents, shares)
    for seed in range(10):
        classes = ic.allocate_incommuter_classes(agents, shares, random_seed=seed)
        table = agents.assign(cls=agents["agent_id"].map(classes)).groupby(["town", "place_type"])["cls"]
        for (town, place_type), values in table:
            row = counts[(counts["town"] == town) & (counts["place_type"] == place_type)].iloc[0]
            got = values.value_counts()
            assert sum(got.get(c, 0) for c in ic.INCOMMUTER_CLASSES) == row["n_agents"]
            for cls in ic.INCOMMUTER_CLASSES:
                assert abs(got.get(cls, 0) - row["expected_" + cls]) < 1.0 + 1e-9
        totals = _counts(classes)
        for cls in ic.INCOMMUTER_CLASSES:
            assert abs(totals[cls] - counts["expected_" + cls].sum()) < 1.0 + 1e-9


def test_a_cell_with_share_zero_gets_none_and_a_cell_with_share_one_gets_all():
    shares = _shares([("A", "none", 0.0, 0.0), ("A", "all_early", 1.0, 0.0), ("A", "all_late", 0.0, 1.0)])
    agents = _agents([("A", "none", 4), ("A", "all_early", 3), ("A", "all_late", 5)])
    for seed in range(5):
        classes = ic.allocate_incommuter_classes(agents, shares, random_seed=seed)
        assert (classes.loc[0:3] == "other").all()
        assert (classes.loc[4:6] == "early").all()
        assert (classes.loc[7:11] == "late").all()


def test_the_allocation_ignores_the_row_order():
    agents, shares = _twenty_towns()
    for seed in (0, 7):
        base = ic.allocate_incommuter_classes(agents, shares, random_seed=seed).sort_index()
        shuffled = agents.sample(frac=1.0, random_state=seed + 1)
        again = ic.allocate_incommuter_classes(shuffled, shares.sample(frac=1.0, random_state=2),
                                               random_seed=seed).sort_index()
        pd.testing.assert_series_equal(base, again)


def test_evening_is_never_allocated():
    agents, shares = _twenty_towns()
    for seed in range(10):
        classes = ic.allocate_incommuter_classes(agents, shares, random_seed=seed)
        assert set(classes) <= set(ic.INCOMMUTER_CLASSES)
        assert "evening" not in set(classes)


def test_evening_share_enters_the_whole_number_table():
    # The residents' evening share is pooled like early and late: care in T1 has 2 evening days among 4 residents,
    # T2 none among 6; region 2/10; k = 10 gives T1 (4 x 0.5 + 10 x 0.2) / 14 and T2 (10 x 0.2) / 16.
    residents = pd.DataFrame({"town": ["T1"] * 4 + ["T2"] * 6, "place_type": "care",
                              "work_time_class": ["evening", "evening", "early", "other"] + ["other"] * 6})
    pooled = ic.resident_class_shares(residents, prior_strength=10.0).set_index(["town", "place_type"])
    assert pooled.loc[(ic.REGION_TOWN, "care"), "share_evening"] == pytest.approx(0.2)
    assert pooled.loc[("T1", "care"), "share_evening"] == pytest.approx(4.0 / 14.0)
    assert pooled.loc[("T2", "care"), "share_evening"] == pytest.approx(2.0 / 16.0)
    # Ten agents at the floor site S1 (night floor 0.4 above the residents' 0.2) and ten at no site: every
    # expectation is whole, so the four-column table is fixed: S1 4 evening, 3 early, 1 late, 2 other; the other
    # cell 2, 3, 1, 4.
    shares = _shares([("T1", "care", 0.3, 0.1)]).assign(share_evening=0.2)
    agents = _site_agents([("T1", "care", "S1", 10), ("T1", "care", "", 10)])
    floors = pd.DataFrame([("S1", "evening", 0.4), ("S1", "late", 0.0), ("S1", "early", 0.0)],
                          columns=["site_id", "shift_class", "floor_share"])
    classes = ic.allocate_incommuter_classes(agents, shares, random_seed=3, site_floor_shares=floors, night=True)
    at_site = agents["site_id"].to_numpy() == "S1"
    assert classes[at_site].value_counts().to_dict() == {"evening": 4, "early": 3, "other": 2, "late": 1}
    assert classes[~at_site].value_counts().to_dict() == {"other": 4, "early": 3, "evening": 2, "late": 1}
    report = classes.attrs["district_report"].set_index("class")
    assert list(report.index) == ["evening", "early", "late", "other"]
    assert report.loc["evening", "expected"] == pytest.approx(6.0) and report.loc["evening", "allocated"] == 6
    assert classes.attrs["site_floor"]["evening"] == {"cells_raised": 1, "cells_at_floor_sites": 1,
                                                      "agents_raised": 10, "agents_at_floor_sites": 10}
    # The four shares of a cell may not sum above 1 (as for early and late alone).
    with pytest.raises(ValueError, match="summing above 1"):
        ic.allocate_incommuter_classes(agents, shares.assign(share_evening=0.7), random_seed=3,
                                       site_floor_shares=floors, night=True)


def test_districts_are_allocated_apart_with_their_own_totals():
    agents, shares = _twenty_towns()
    other = _agents([("T00", "care", 10)], district="03103", start=1000)
    classes = ic.allocate_incommuter_classes(pd.concat([agents, other]), shares, random_seed=4)
    assert _counts(classes.loc[agents["agent_id"]])["early"] == 13
    assert _counts(classes.loc[other["agent_id"]]) == {"early": 2, "late": 1, "other": 7}
    report = classes.attrs["district_report"]
    assert set(report["district"]) == {DISTRICT, "03103"}


# -- the floor share of a shift site ----------------------------------------------------------------------------


def _floor_cells():
    """Four cells at three floor sites and without a site (35 agents); the region row of ``care`` is (0.10, 0.30)."""
    agents = _site_agents([("A", "care", "S1", 7), ("B", "care", "S2", 7), ("Z", "care", "S3", 7),
                           ("Z", "care", "", 4), ("D", "care", "", 10)])
    shares = pd.concat([_shares([("A", "care", 0.50, 0.50), ("B", "care", 0.05, 0.05), ("D", "care", 0.05, 0.05)]),
                        pd.DataFrame([(ic.REGION_TOWN, "care", 300, 0.10, 0.30)], columns=ic.SHARE_COLUMNS)],
                       ignore_index=True)
    # S9 is listed but no place of this run carries it
    return agents, shares, _floors([("S1", 0.20, 0.20), ("S2", 0.20, 0.20), ("S3", 0.20, 0.20), ("S9", 0.20, 0.20)])


def test_floor_share_is_a_minimum_for_agents_at_a_floor_site():
    agents, shares, floors = _floor_cells()
    cells = ic.expected_class_counts(agents, shares, site_floor_shares=floors)
    by_cell = cells.set_index(["town", "site_id"])
    # A: the residents' shares (0.5, 0.5) are above the floor and stay; B: below it, raised to 0.2; Z at S3: no
    # resident row, the region row (0.10, 0.30) applies and is counted, the floor lifts early only; the cells of Z
    # without a site and of D keep today's rule (their shares are not lifted).
    assert by_cell["expected_early"].to_dict() == pytest.approx({
        ("A", "S1"): 3.5, ("B", "S2"): 1.4, ("Z", "S3"): 1.4, ("Z", ""): 0.4, ("D", ""): 0.5})
    assert by_cell["expected_late"].to_dict() == pytest.approx({
        ("A", "S1"): 3.5, ("B", "S2"): 1.4, ("Z", "S3"): 2.1, ("Z", ""): 1.2, ("D", ""): 0.5})
    assert by_cell["expected_other"].to_dict() == pytest.approx({
        ("A", "S1"): 0.0, ("B", "S2"): 4.2, ("Z", "S3"): 3.5, ("Z", ""): 2.4, ("D", ""): 9.0})
    assert by_cell.loc[("B", "S2"), ["residents_expected_early", "residents_expected_late"]].tolist() == \
        pytest.approx([0.35, 0.35])
    assert by_cell["prior"].to_dict() == {("A", "S1"): "cell", ("B", "S2"): "cell", ("Z", "S3"): "region_fallback",
                                          ("Z", ""): "region_fallback", ("D", ""): "cell"}
    assert cells.attrs["n_region_fallback"] == 11
    assert cells.attrs["site_floor"] == {
        "early": {"cells_raised": 2, "cells_at_floor_sites": 3, "agents_raised": 14, "agents_at_floor_sites": 21},
        "late": {"cells_raised": 1, "cells_at_floor_sites": 3, "agents_raised": 7, "agents_at_floor_sites": 21}}
    assert cells.attrs["site_floor_coverage"] == {
        "n_agents": 35, "agents_at_floor_sites": 21, "listed_sites": 4, "listed_sites_with_agent": 3,
        "sites_without_agent": ["S9"]}
    for seed in range(10):
        classes = ic.allocate_incommuter_classes(agents, shares, random_seed=seed, site_floor_shares=floors)
        assert classes.attrs["site_floor"] == cells.attrs["site_floor"]
        assert classes.attrs["site_floor_coverage"] == cells.attrs["site_floor_coverage"]
        assert "site_floor" not in classes.attrs["counts"] and "site_floor_coverage" not in classes.attrs["counts"]
        report = classes.attrs["district_report"].set_index("class")
        allocated = report["allocated"]
        # whole numbers per district: the sum of the expectations (7.2, 8.7, 19.1) rounded down or up, all agents placed
        assert allocated["early"] in (7, 8) and allocated["late"] in (8, 9) and allocated.sum() == len(agents)
        assert _counts(classes) == allocated.to_dict()
        table = classes.attrs["cells"]
        for cls in ic.INCOMMUTER_CLASSES:
            assert (table[f"allocated_{cls}"] - table[f"expected_{cls}"]).abs().max() < 1.0
        assert (table[[f"allocated_{c}" for c in ic.INCOMMUTER_CLASSES]].sum(axis=1) == table["n_agents"]).all()
        # B at S2 and Z at S3 hold at least their floor of one person (0.2 x 7 = 1.4 rounded down)
        shift_at_floor = table[table["site_id"].isin(["S2", "S3"])]
        assert (shift_at_floor["allocated_early"] >= 1).all() and (shift_at_floor["allocated_late"] >= 1).all()


def test_without_floor_shares_the_expectation_is_todays():
    agents, shares, _floors_unused = _floor_cells()
    plain = agents.drop(columns="site_id")
    today = ic.expected_class_counts(plain, shares)
    assert list(today.columns) == ["district", "town", "place_type", "prior", "n_agents", "share_early", "share_late",
                                   "expected_early", "expected_late", "expected_other"]
    with_column = ic.expected_class_counts(agents, shares)       # a site column is ignored without floor shares
    pd.testing.assert_frame_equal(with_column, today)
    assert with_column.attrs == today.attrs and "site_floor" not in today.attrs
    one = ic.allocate_incommuter_classes(agents, shares, random_seed=4)
    two = ic.allocate_incommuter_classes(plain, shares, random_seed=4)
    pd.testing.assert_series_equal(one, two)


def test_shares_above_one_raise():
    agents = _site_agents([("A", "care", "S1", 5)])
    shares = _shares([("A", "care", 0.70, 0.30)])
    # the error names the cell (district, town, place type, site) and both shares
    with pytest.raises(ValueError, match=r"summing above 1.*A.*care.*S1.*early 0\.9000.*late 0\.3000"):
        ic.expected_class_counts(agents, shares, site_floor_shares=_floors([("S1", 0.90, 0.30)]))
    # the same cell without a floor above the residents' share is fine (0.7 + 0.3 = 1)
    assert ic.expected_class_counts(agents, shares, site_floor_shares=_floors([("S1", 0.20, 0.20)])
                                    )["expected_other"].iloc[0] == pytest.approx(0.0)


def test_a_floor_table_that_matches_no_agent_warns_and_names_the_sites(caplog):
    agents = _site_agents([("A", "care", "S1", 5)])
    shares = _shares([("A", "care", 0.10, 0.10)])
    with caplog.at_level("INFO"):
        cells = ic.expected_class_counts(agents, shares, site_floor_shares=_floors([("S8", 0.2, 0.2), ("S9", 0.2, 0.2)]))
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1 and "none of the 2 listed floor sites has an agent" in warnings[0]
    assert cells.attrs["site_floor_coverage"] == {
        "n_agents": 5, "agents_at_floor_sites": 0, "listed_sites": 2, "listed_sites_with_agent": 0,
        "sites_without_agent": ["S8", "S9"]}
    assert cells["expected_early"].iloc[0] == pytest.approx(0.5)       # nothing is raised
    # a table that matches at least one agent does not warn; the denominators are in the log
    caplog.clear()
    with caplog.at_level("INFO"):
        ic.expected_class_counts(agents, shares, site_floor_shares=_floors([("S1", 0.2, 0.2), ("S9", 0.2, 0.2)]))
    assert not [r for r in caplog.records if r.levelname == "WARNING"]
    assert any("raised in 1 of 1 (100.0%) cells" in r.getMessage() and "5 of 5 (100.0%) agents of all" in r.getMessage()
               and "1 of 2 (50.0%) listed sites" in r.getMessage() for r in caplog.records)


def test_the_site_marker_of_the_pure_rules_is_the_one_of_the_places():
    assert ic.NO_SITE == places.NO_SITE


def test_floor_shares_need_the_site_of_every_agent():
    agents, shares, floors = _floor_cells()
    with pytest.raises(KeyError, match="site_id"):
        ic.expected_class_counts(agents.drop(columns="site_id"), shares, site_floor_shares=floors)
    with pytest.raises(ValueError, match="site_id"):
        ic.expected_class_counts(agents.assign(site_id=[None] + [""] * (len(agents) - 1)), shares,
                                 site_floor_shares=floors)


# -- donor pools ----------------------------------------------------------------------------------------------


def _trip(person, trip_id, before, after, dep_h, arr_h, own=None, so1=1):
    # W_SO1: the MiD start situation the trip build carries on every leg (1 = the day starts at home); only the
    # donor's first leg is read.
    return dict(person_id=person, trip_id=trip_id, preceding_purpose=before, following_purpose=after,
                departure_time=dep_h * H, arrival_time=arr_h * H,
                to_own_workplace=(after == "work") if own is None else own, W_SO1=so1,
                followed_by_dropped_leg=False, time_imputed=False)


def _day(person, *legs, start=0):
    return [_trip(person, start + i, *leg) for i, leg in enumerate(legs)]


def _twelve_donors():
    """Thirteen donors: early, late, other, two short stays (contracted and ordinary), a business-only day, an early
    stay entered from shopping, a late stay at a second visit, a synthetic closure and a night duty that ends the
    diary."""
    trips = []
    trips += _day(1, ("home", "work", 5 + 20 / 60, 5 + 50 / 60), ("work", "home", 14, 14.5))         # early
    trips += _day(2, ("home", "work", 13.5, 14), ("work", "home", 22, 22.5), start=10)               # late
    trips += _day(3, ("home", "work", 7, 8), ("work", "home", 17, 18), start=20)                     # other
    trips += _day(4, ("home", "work", 5.5, 6), ("work", "home", 8, 8.5), ("home", "work", 12.5, 13),
                  ("work", "home", 14, 14.5), start=30)                                             # contracted
    trips += _day(5, ("home", "work", 7.5, 8), ("work", "home", 10, 10.5), ("home", "work", 12.5, 13),
                  ("work", "home", 14, 14.5), start=40)                                             # other 8-14
    trips += [_trip(6, 50, "home", "work", 9, 10, own=False), _trip(6, 51, "work", "home", 15, 16)]  # business
    trips += _day(7, ("home", "shop", 5, 5.3), ("shop", "work", 5.5, 6), ("work", "home", 14, 14.5),
                  start=60)                                                                         # not from home
    trips += _day(8, ("home", "work", 7.5, 8), ("work", "home", 10, 10.5), ("home", "work", 13.5, 14),
                  ("work", "home", 22, 22.5), start=70)                                             # late, 2nd stay
    trips += _day(9, ("home", "work", 6.5, 7), ("work", "home", 16, 16.5), start=80)                 # other
    trips += _day(10, ("home", "work", 4.5, 5), ("work", "home", 13, 13.3), ("home", "work", 14, 14.5),
                  ("work", "home", 22, 22.5), start=90)                                             # early + late
    trips += _day(11, ("home", "work", 13, 13.5), ("work", "shop", 22, 22.2), ("shop", "home", 22.3, 22.6),
                  start=100)                                                                        # late not home
    trips += _day(12, ("home", "work", 5.5, 6), ("work", "home", 14, 14.5), start=110)               # closure
    trips += _day(13, ("home", "work", 20.5, 21), start=120)                                        # night duty
    frame = pd.DataFrame(trips)
    frame["is_synthetic_closure"] = frame["trip_id"] == 111
    donors = with_donor_household(pd.DataFrame({"person_id": range(1, 14), "employed": True}))
    return donors, frame


def test_every_admitted_donor_emits_times_of_its_own_pool():
    donors, trips = _twelve_donors()
    pools = ic.donor_pools(donors, trips, "person_id")
    admitted = pools[pools["pool"] != ic.NOT_REPRESENTABLE]
    assert len(admitted) >= 6
    for row in admitted.itertuples():
        assert classify_stay(row.plan_arrive_work_s / 60.0, row.plan_depart_work_s / 60.0) == row.pool
    expected = {1: "early", 2: "late", 3: "other", 5: "other", 8: "late", 9: "other", 10: "late"}
    assert pools.set_index("person_id").loc[list(expected), "pool"].to_dict() == expected
    reasons = pools.set_index("person_id")["reason"]
    assert reasons.loc[6] == "no_own_workplace_stay"
    assert reasons.loc[7] == reasons.loc[11] == "shift_stay_not_from_home_to_home"
    assert reasons.loc[12] == reasons.loc[13] == "unclosed_stay"
    assert pools.attrs["not_representable"] == {"contracted_stays": 1, "shift_stay_not_from_home_to_home": 2,
                                                 "no_own_workplace_stay": 1, "unclosed_stay": 2,
                                                 "evening_stay_closed_after_midnight": 0, "untimed_leg_after_arrival": 0,
                                                 "unordered_commute_times": 0, "trip_order_disagrees": 0,
                                                 "first_leg_not_from_home": 0, "first_leg_start_unknown": 0,
                                                 "unreadable_work_times": 0}


def test_evening_donor_pool_holds_the_night_donors_entered_from_home():
    # 13: open evening stay entered from home (arrival 21:00, the diary ends at work); 14: evening stay entered from
    # home and closed by a readable return at 06:00 the next day; 15: open evening stay entered from a shop; 16: an
    # early stay 06:00 to 14:00 left for a shop, then an open evening stay entered from home: the early stay decides.
    trips = pd.DataFrame(_night_donor_trips() + [
        dict(leg, is_synthetic_closure=False) for leg in _day(16, ("home", "work", 5.5, 6), ("work", "shop", 14, 14.2),
                                                              ("shop", "home", 14.5, 15), ("home", "work", 20.5, 21),
                                                              start=150)])
    donors = with_donor_household(pd.DataFrame({"person_id": range(1, 17), "employed": True}))
    on = ic.donor_pools(donors, trips, "person_id", night=True).set_index("person_id")
    assert on.loc[13, "pool"] == on.loc[14, "pool"] == "evening"
    assert on.loc[13, "plan_arrive_work_s"] == 21 * H and np.isnan(on.loc[13, "plan_depart_work_s"])
    assert (on.loc[14, "plan_arrive_work_s"], on.loc[14, "plan_depart_work_s"]) == (22 * H, 30 * H)
    assert (on.loc[15, "pool"], on.loc[15, "reason"]) == (ic.NOT_REPRESENTABLE, "unclosed_stay")
    assert (on.loc[16, "pool"], on.loc[16, "reason"]) == (ic.NOT_REPRESENTABLE, "shift_stay_not_from_home_to_home")
    # the early stay closed only by a synthetic return (12) is no evening stay: it stays out
    assert (on.loc[12, "pool"], on.loc[12, "reason"]) == (ic.NOT_REPRESENTABLE, "unclosed_stay")
    pools_on = ic.donor_pools(donors, trips, "person_id", night=True).attrs
    assert pools_on["pools"] == {"evening": 2, "early": 1, "late": 3, "other": 3}
    assert pools_on["not_representable"]["unclosed_stay"] == 2
    assert pools_on["not_representable"]["evening_stay_closed_after_midnight"] == 0
    # With the switch off nothing changes: both night donors are left out under their reasons, no evening pool.
    off = ic.donor_pools(donors, trips, "person_id")
    assert off.attrs["pools"] == {"early": 1, "late": 3, "other": 3}
    reasons = off.set_index("person_id")["reason"]
    assert (reasons.loc[13], reasons.loc[14], reasons.loc[15]) == (
        "unclosed_stay", "evening_stay_closed_after_midnight", "unclosed_stay")


def test_two_short_stays_are_not_representable():
    donors, trips = _twelve_donors()
    pools = ic.donor_pools(donors, trips, "person_id").set_index("person_id")
    assert pools.loc[4, "pool"] == ic.NOT_REPRESENTABLE and pools.loc[4, "reason"] == "contracted_stays"
    assert pools.loc[5, "pool"] == "other"
    assert (pools.loc[5, "plan_arrive_work_s"], pools.loc[5, "plan_depart_work_s"]) == (8 * H, 14 * H)


def test_a_single_early_stay_from_home_to_home_is_an_early_donor_with_its_own_times():
    donors, trips = _twelve_donors()
    row = ic.donor_pools(donors, trips, "person_id").set_index("person_id").loc[1]
    assert row["pool"] == "early"
    assert row["plan_arrive_work_s"] == pytest.approx((5 + 50 / 60) * H)
    assert row["plan_depart_work_s"] == 14 * H
    assert (row["plan_depart_home_s"], row["plan_arrive_home_s"]) == (pytest.approx((5 + 20 / 60) * H), 14.5 * H)


def test_a_business_only_day_is_in_no_pool():
    donors, trips = _twelve_donors()
    stays = ic.donor_work_stays(trips, "person_id")
    assert 6 not in set(stays["person"])
    row = ic.donor_pools(donors, trips, "person_id").set_index("person_id").loc[6]
    assert (row["pool"], row["reason"]) == (ic.NOT_REPRESENTABLE, "no_own_workplace_stay")


def test_a_shift_stay_closed_only_by_a_synthetic_return_is_not_representable():
    donors, trips = _twelve_donors()
    stays = ic.donor_work_stays(trips, "person_id").set_index("person")
    assert np.isnan(stays.loc[12, "departure_s"]) and not stays.loc[12, "left_for_home"]
    row = ic.donor_pools(donors, trips, "person_id").set_index("person_id").loc[12]
    assert (row["pool"], row["reason"]) == (ic.NOT_REPRESENTABLE, "unclosed_stay")


def test_a_night_duty_that_ends_the_diary_is_in_no_pool():
    # Arrival at 21:00 and no later trip: the commute times would return the outbound trip twice (arrival 21:00,
    # departure 20:30, class other), a reversed night duty in the ordinary pool.
    donors, trips = _twelve_donors()
    row = ic.donor_pools(donors, trips, "person_id").set_index("person_id").loc[13]
    assert (row["pool"], row["reason"]) == (ic.NOT_REPRESENTABLE, "unclosed_stay")
    assert np.isnan(row["plan_arrive_work_s"])


@pytest.mark.parametrize("legs,reason", [
    # A business visit (purpose work, not the own workplace) before the own workplace: the last way work -> home
    # (09:00) lies before the first way home -> work (arrival 11:00).
    ([("home", "shop", 7, 7.5, False), ("shop", "work", 8, 8.5, False), ("work", "home", 9, 9.5, False),
      ("home", "work", 10, 11, True), ("work", "shop", 15, 15.2, False), ("shop", "home", 16, 16.3, False)],
     "unordered_commute_times"),
    # A diary that starts at work: its first trip is the way work -> home at 07:00.
    ([("work", "home", 7, 7.5, False), ("home", "work", 10, 11, True), ("work", "shop", 15, 15.2, False),
      ("shop", "home", 16, 16.3, False)], "unordered_commute_times"),
    # The commute trips differ between the two orders: the last way work -> home in diary order departs at 14:00,
    # the last one by departure at 17:00, so the stays and the commute times would come from different trips.
    ([("home", "work", 7, 8, True), ("work", "home", 17, 17.5, False), ("home", "work", 12, 12.5, False),
      ("work", "home", 14, 14.5, False)], "trip_order_disagrees"),
    # The arrival at work is followed directly by a summary leg of regular business trips (MiD code 701: no
    # departure time): the stay has no end to classify. Not a night duty, so not counted as an unclosed stay.
    ([("home", "work", 7, 8, True), ("work", "work", np.nan, np.nan, False), ("work", "home", 16, 16.5, False)],
     "untimed_leg_after_arrival"),
    # A night shift from 20:30 closed by the way home at 00:40 the next day: an evening day (work_time_classes),
    # which commuters from outside never get (ADR-0219 decision 14). Without its own reason the donor would count as
    # contracted stays, or, under the earlier class rule, as an ordinary day with a night shift's times.
    ([("home", "work", 20, 20.5, True), ("work", "home", 24 + 40 / 60, 25, False)],
     "evening_stay_closed_after_midnight"),
    # The same stay followed by a second stay at the own workplace (back at 02:00, home at 06:00): as in the person
    # rule only the LAST stay decides, so it is no evening stay closed after midnight; the commute times (arrival
    # 20:30, departure 06:00 the next day) look like a shift, so the donor stays out as contracted stays.
    ([("home", "work", 20, 20.5, True), ("work", "shop", 24 + 40 / 60, 25, False), ("shop", "work", 25.5, 26, True),
      ("work", "home", 30, 30.5, False)], "contracted_stays"),
])
def test_a_donor_whose_commute_times_are_no_day_is_in_no_pool(legs, reason):
    trips = pd.DataFrame([_trip(21, i, before, after, dep, arr, own=own)
                          for i, (before, after, dep, arr, own) in enumerate(legs)])
    donors = with_donor_household(pd.DataFrame({"person_id": [21], "employed": True}))
    row = ic.donor_pools(donors, trips, "person_id").iloc[0]
    assert (row["pool"], row["reason"]) == (ic.NOT_REPRESENTABLE, reason)


@pytest.mark.parametrize("legs", [
    # A summary leg of regular business trips (MiD rbW: no departure time) in the middle of an ordinary day.
    [("home", "work", 7, 8, True), ("work", "home", 16, 16.5, False), ("home", "other", np.nan, np.nan, False),
     ("other", "home", 18, 18.3, False)],
    # A shopping trip entered after the way home but departing before it: an unrelated disorder.
    [("home", "work", 7, 8, True), ("work", "home", 16, 16.5, False), ("home", "shop", 12, 12.5, False),
     ("shop", "home", 13, 13.3, False)],
])
def test_a_disorder_outside_the_commute_trips_keeps_the_donor_in_the_ordinary_pool(legs):
    # Only the trips the commute times come from must agree between diary and departure order; a missing or
    # out-of-order departure elsewhere must not exclude the donor (it would drop workers with business trips).
    trips = pd.DataFrame([_trip(22, i, before, after, dep, arr, own=own)
                          for i, (before, after, dep, arr, own) in enumerate(legs)])
    donors = with_donor_household(pd.DataFrame({"person_id": [22], "employed": True}))
    row = ic.donor_pools(donors, trips, "person_id").iloc[0]
    assert (row["pool"], row["reason"]) == ("other", "")
    assert (row["plan_depart_home_s"], row["plan_arrive_work_s"]) == (7 * H, 8 * H)
    assert (row["plan_depart_work_s"], row["plan_arrive_home_s"]) == (16 * H, 16.5 * H)


_EARLY_FIRST_LEG = [("home", "work", 5.5, 6), ("work", "home", 14, 14.5)]
_ORDINARY_FIRST_LEG = [("home", "work", 7, 8), ("work", "home", 16, 16.5)]


@pytest.mark.parametrize("so1,legs,expected", [
    # An early stay 06:00 -> 14:00 entered by the first leg of the diary.
    (1, _EARLY_FIRST_LEG, ("early", "")),
    (2, _EARLY_FIRST_LEG, (ic.NOT_REPRESENTABLE, "first_leg_not_from_home")),
    # MiD codeplan W_SO1: 9 keine Angabe, 701 bei rbW nicht erhoben; a missing value is unknown too.
    (9, _EARLY_FIRST_LEG, (ic.NOT_REPRESENTABLE, "first_leg_start_unknown")),
    (np.nan, _EARLY_FIRST_LEG, (ic.NOT_REPRESENTABLE, "first_leg_start_unknown")),
    # An ordinary day 08:00 -> 16:00: the commute times' home departure is that same first leg.
    (1, _ORDINARY_FIRST_LEG, ("other", "")),
    (2, _ORDINARY_FIRST_LEG, (ic.NOT_REPRESENTABLE, "first_leg_not_from_home")),
    (701, _ORDINARY_FIRST_LEG, (ic.NOT_REPRESENTABLE, "first_leg_start_unknown")),
])
def test_a_first_leg_that_did_not_start_at_home_gives_no_commute_from_home(so1, legs, expected):
    # The trip build writes preceding_purpose "home" on every first leg; only W_SO1 tells whether the day really
    # started at home (1), elsewhere (2) or is not recorded (any other code). W_SO1 = 1 is the positive control with
    # the same times.
    trips = pd.DataFrame([_trip(23, i, *leg, so1=so1) for i, leg in enumerate(legs)])
    assert trips.loc[0, "preceding_purpose"] == "home"
    donors = with_donor_household(pd.DataFrame({"person_id": [23], "employed": True}))
    pools = ic.donor_pools(donors, trips, "person_id")
    row = pools.iloc[0]
    assert (row["pool"], row["reason"]) == expected
    if expected[1]:
        assert pools.attrs["not_representable"][expected[1]] == 1
        assert sum(pools.attrs["not_representable"].values()) == 1
        assert np.isnan(row["plan_depart_home_s"])


def test_a_later_stay_keeps_its_preceding_destination_when_the_day_started_elsewhere():
    # W_SO1 = 2 on the first leg (to a shop) does not touch the second leg, which really leaves home.
    legs = [("shop", "home", 5, 5.2), ("home", "work", 5.5, 6), ("work", "home", 14, 14.5)]
    trips = pd.DataFrame([_trip(24, i, *leg, so1=2) for i, leg in enumerate(legs)])
    donors = with_donor_household(pd.DataFrame({"person_id": [24], "employed": True}))
    row = ic.donor_pools(donors, trips, "person_id").iloc[0]
    assert (row["pool"], row["reason"]) == ("early", "")


@pytest.mark.parametrize("marker", ["followed_by_dropped_leg", "time_imputed"])
@pytest.mark.parametrize("damage", ["set_on_a_work_leg", "missing_column"])
def test_donor_trips_with_a_dropped_successor_or_an_imputed_time_raise(marker, damage):
    # The donor stays are built by their own rule, which reads neither marker; the donors' trip build
    # (mid_donor) drops no leg and imputes no time, so a marker set there would be silently ignored.
    trips = pd.DataFrame(_day(27, ("home", "work", 5.5, 6), ("work", "home", 14, 14.5)))
    if damage == "missing_column":
        trips = trips.drop(columns=marker)
    else:
        trips.loc[trips["to_own_workplace"], marker] = True
    donors = with_donor_household(pd.DataFrame({"person_id": [27], "employed": True}))
    with pytest.raises((KeyError, ValueError), match=marker):
        ic.donor_pools(donors, trips, "person_id")


def test_the_donor_trip_build_leaves_both_markers_false_so_the_donor_pools_run():
    """The premise of _require_no_dropped_successor_nor_imputed_time on the production path: the donors' trip
    build (braunschweig.data.hts.mid_donor, build_trip_table without drop rules and time imputation) keeps an rbW
    leg and leaves a coded time (MiD 99) missing, and writes both markers complete and False, so donor_pools runs.
    The defect: a build default that drops rbW legs or imputes times would set a marker and stop the stage."""
    from braunschweig.data.hts import mid_donor   # noqa: PLC0415
    households = pd.DataFrame({"H_ID": [1, 2]})
    persons = pd.DataFrame({"H_ID": [1, 2], "P_ID": [1, 1], "P_TAET": [1, 1], "alter_gr1": [5, 5],
                            "RegioStaR7": [71, 71], "HP_ALTER": [45, 40], "HP_SEX": [1, 2]})
    # 1/1: work 05:30-06:00, an rbW business leg 09:00-09:30, home 14:00-14:30. 2/1: work 07:30-08:00, home
    # leaving 16:00 with the arrival coded 99 (keine Angabe).
    wege = pd.DataFrame({
        "H_ID": [1, 1, 1, 2, 2], "P_ID": 1, "W_ID": [1, 2, 3, 1, 2], "W_ZWECK": [1, 2, 8, 1, 8],
        "W_RBW": [0, 1, 0, 0, 0], "W_SO1": 1, "W_SZS": [5, 9, 14, 7, 16], "W_SZM": [30, 0, 0, 30, 0],
        "W_AZS": [6, 9, 14, 8, 99], "W_AZM": [0, 30, 30, 0, 99], "W_FOLGETAG": [0, 701, 0, 0, 0],
        "hvm_imp": 4, "wegkm": 5.0, "wegkm_imp": 5.0, "wegmin_imp1": 30.0})
    _, donor_persons, trips = mid_donor.build_mid_donor_frames(households, persons, wege, np.random.RandomState(0))
    by_person = trips.groupby("person_id")
    assert by_person.size().to_dict() == {"1_1": 3, "2_1": 2}         # the rbW leg is kept
    assert trips.loc[trips["person_id"] == "2_1", "arrival_time"].isna().sum() == 1   # the 99 is not imputed
    for marker in ("followed_by_dropped_leg", "time_imputed"):
        assert trips[marker].dtype == bool and not trips[marker].any()
    donors = with_donor_household(donor_persons[["person_id", "employed"]])
    pools = ic.donor_pools(donors, trips, "person_id")
    assert pools["person_id"].tolist() == ["1_1", "2_1"]


def test_donor_trips_without_the_start_situation_raise():
    trips = pd.DataFrame(_day(25, ("home", "work", 7, 8), ("work", "home", 16, 16.5))).drop(columns="W_SO1")
    donors = with_donor_household(pd.DataFrame({"person_id": [25], "employed": True}))
    with pytest.raises(KeyError, match="W_SO1"):
        ic.donor_pools(donors, trips, "person_id")


def _unreadable_arrival_day(person, start=0):
    """05:30 departure, no arrival at the own workplace, 14:00 work departure: classify_stay calls it other only
    because a time is missing. (A missing work departure is the untimed leg, tested above.)"""
    return _day(person, ("home", "work", 5.5, np.nan), ("work", "home", 14, 14.5), start=start)


def test_an_ordinary_donor_without_both_work_times_is_in_no_pool():
    trips = pd.DataFrame(_unreadable_arrival_day(26))
    donors = with_donor_household(pd.DataFrame({"person_id": [26], "employed": True}))
    pools = ic.donor_pools(donors, trips, "person_id")
    assert (pools.iloc[0]["pool"], pools.iloc[0]["reason"]) == (ic.NOT_REPRESENTABLE, "unreadable_work_times")
    assert pools.attrs["not_representable"]["unreadable_work_times"] == 1


def test_an_admitted_donor_with_a_departure_before_its_arrival_raises():
    # The final invariant behind the pool rules; the rules leave no such donor, so it is reached directly.
    pools = pd.DataFrame({"person_id": [1, 2], "pool": ["other", ic.NOT_REPRESENTABLE],
                          "plan_arrive_work_s": [11 * H, 11 * H], "plan_depart_work_s": [9 * H, 9 * H]})
    with pytest.raises(RuntimeError, match="not after their work arrival"):
        ic._check_admitted_times(pools, "person_id")
    ic._check_admitted_times(pools.assign(pool=ic.NOT_REPRESENTABLE), "person_id")


def test_the_fallback_rates_warn_above_the_share_and_raise_without_any_prior(caplog):
    counts = {"n_agents": 10, "n_region_fallback": 3, "n_no_prior": 0, "n_no_place": 1}
    with caplog.at_level("INFO"):
        rates = ic.check_fallback_rates(counts, {"contracted_stays": 1}, 20, warn_share=0.25)
    assert rates["n_region_fallback"] == 0.3 and rates["n_no_place"] == 0.1
    assert rates["donors_not_representable"] == 0.05 and rates["above_warn_share"] == ["n_region_fallback"]
    assert any(r.levelname == "WARNING" for r in caplog.records)
    with pytest.raises(ValueError, match="nobody can get a shift day"):
        ic.check_fallback_rates({"n_agents": 4, "n_no_prior": 1, "n_no_place": 3}, {}, 5, warn_share=0.25)


def test_a_shift_at_a_later_stay_is_matched_on_the_persons_commute_length():
    from braunschweig.data.hts.mid_donor import _first_home_leg_km   # noqa: PLC0415
    donors, trips = _twelve_donors()
    trips["wegkm_imp"] = np.where(trips["trip_id"] == 70, 12.0, 30.0)
    # The commute length mid_donor gives the donor: its first way from home to work (the morning stay), also when
    # the late shift that decides the pool is the second stay.
    assert _first_home_leg_km(trips, "work").loc[8] == 12.0
    donors["commute_distance_km"] = donors["person_id"].map(_first_home_leg_km(trips, "work"))
    pools = ic.donor_pools(donors, trips, "person_id").set_index("person_id")
    assert pools.loc[8, "pool"] == "late"
    assert (pools.loc[8, "plan_arrive_work_s"], pools.loc[8, "plan_depart_work_s"]) == (14 * H, 22 * H)
    assert pools.loc[8, "commute_distance_km"] == 12.0


# -- the in-commuter stage ------------------------------------------------------------------------------------


def _stage_inputs(trips_rows, share_early, share_late, donor_ids):
    from tests.test_incommuter_assembly import _inputs   # noqa: PLC0415
    gates, assignment, flows, work, _persons, _trips = _inputs()
    persons = with_donor_household(pd.DataFrame({"person_id": donor_ids, "employed": True}))
    places = pd.DataFrame({"location_id": ["work_1"], "has_place": [True], "place_type": ["care"],
                           "is_shift_place": [True], "town": ["03101000"], "site_id": [""]})
    shares = _shares([("03101000", "care", share_early, share_late)])
    return gates, assignment, flows, work, persons, pd.DataFrame(trips_rows), places, shares


def _frames(inputs, **kwargs):
    gates, assignment, flows, work, persons, trips, places, shares = inputs
    options = dict(shift_days_enabled=True, resident_class_shares=shares, workplace_places=places,
                   class_random_seed=9)
    options.update(kwargs)
    return incommuters.build_incommuter_frames(
        flows, {"03101"}, 0.01, gates, assignment, work, {">=10": {"car": 1.0}}, persons, trips, "person_id",
        100, 40, np.random.default_rng(7), band_edges=(10,), **options)


def _mixed_donor_trips():
    _donors, trips = _twelve_donors()
    return trips.to_dict("records")


#: The committed SrV table of the morning departures from the own workplace (data record
#: srv2023_morning_departure_from_workplace), read by the night days of the commuters from outside.
MORNING_REFERENCE = REPO / "eqasim-data" / "data" / "braunschweig" / "srv" / "srv2023_morning_departure_from_workplace.csv"


def _night_donor_trips():
    """The donors of ``_twelve_donors`` (13: an open evening stay entered from home) plus 14, an evening stay entered
    from home and closed by a readable return after midnight (06:00 the next day), and 15, an open evening stay
    entered from a shop."""
    trips = _mixed_donor_trips()
    for leg in (_day(14, ("home", "work", 21.5, 22), ("work", "home", 30, 30.5), start=130)
                + _day(15, ("home", "shop", 19, 19.5), ("shop", "work", 20.5, 21), start=140)):
        trips.append(dict(leg, is_synthetic_closure=False))
    return trips


def _night_cases(pt_probe=None, **extra):
    """The two fixtures of the night days (issue #709), shares 0.3 early, 0.1 late and 0.2 evening at work_1 (care):
    ``floors``, 10 driving agents at the floor site S1 (floor 0.6 early, 0.2 late, 0.05 evening); ``pt``, 20 agents
    by car or pt from one station, with the mode balancer and a timetable check that serves the agents with an odd
    person id only (switches to car and promotions), or ``pt_probe``. ``extra`` goes to both calls."""
    from braunschweig.synthesis.incommuter_pt_connections import PtCheck   # noqa: PLC0415
    from tests.test_incommuters import _pt_entry_stops_new_schema   # noqa: PLC0415
    inputs = list(_stage_inputs(_night_donor_trips(), 0.3, 0.1, list(range(1, 16))))
    inputs[7] = inputs[7].assign(share_evening=0.2)
    floor_inputs = list(inputs)
    floor_inputs[6] = floor_inputs[6].assign(site_id="S1")

    def probe(tasks):
        identifiers = tasks["identifier"].astype(str)
        person = identifiers.str.split(":").str[0].astype(int)
        return pd.Series((person % 2 == 1).to_numpy(), index=identifiers.to_numpy())

    gates, assignment, flows, work, persons, trips, places, shares = inputs
    return {
        "floors": _frames(tuple(floor_inputs), site_floor_shares=_floors([("S1", 0.6, 0.2)]), **extra),
        "pt": incommuters.build_incommuter_frames(
            flows, {"03101"}, 0.02, gates, assignment, work, {">=10": {"pt": 0.5, "car": 0.5}}, persons, trips,
            "person_id", 100, 40, np.random.default_rng(11), band_edges=(10,),
            pt_entry_stops=_pt_entry_stops_new_schema(), mode_balance=True,
            pt_check=PtCheck(probe=probe if pt_probe is None else pt_probe, bound_s=29 * H), time_bound_s=29 * H,
            shift_days_enabled=True,
            resident_class_shares=shares, workplace_places=places, class_random_seed=9, **extra),
    }


def test_an_early_agent_gets_an_early_donor():
    inputs = _stage_inputs(_mixed_donor_trips(), 1.0, 0.0, list(range(1, 13)))
    frames = _frames(inputs)
    assert set(frames["persons"]["hts_id"]) <= {1}
    report = frames["shift_classes"]
    row = [r for r in report["by_district_and_class"] if r["class"] == "early"][0]
    assert row["allocated"] == row["emitted"] == row["final"] == len(frames["persons"]) == 10
    assert row["expected"] == pytest.approx(10.0)


def test_the_class_stays_when_the_day_is_drawn_again():
    # Two early donors: donor 1 is home at 14:30, donor 12 at 15:00 (a closed early stay here); the bound 14:45
    # re-draws donor 12, and the new donor comes from the early pool again.
    trips = _day(1, ("home", "work", 5 + 20 / 60, 5 + 50 / 60), ("work", "home", 14, 14.5))
    trips += _day(12, ("home", "work", 5.5, 6), ("work", "home", 14, 15), start=10)
    trips += _day(3, ("home", "work", 7, 8), ("work", "home", 13, 14), start=20)
    for trip in trips:
        trip["is_synthetic_closure"] = False
    inputs = _stage_inputs(trips, 1.0, 0.0, [1, 12, 3])
    frames = _frames(inputs, time_bound_s=14.75 * H)
    assert frames["day_bound"]["n_redrawn"] > 0
    assert set(frames["persons"]["hts_id"]) <= {1, 12}
    assert set(frames["persons"]["hts_id"]) == {1}


def test_final_classes_are_counted_on_the_finished_plan():
    # One late donor, 12:40 to 20:40, home at 21:40; the bound 20:30 moves the whole day 70 minutes earlier, so the
    # work arrival leaves the late window: the final plan is an ordinary day.
    trips = _day(2, ("home", "work", 12 + 10 / 60, 12 + 40 / 60), ("work", "home", 20 + 40 / 60, 21 + 40 / 60))
    inputs = _stage_inputs(trips, 0.0, 1.0, [2])
    frames = _frames(inputs, time_bound_s=20.5 * H)
    report = frames["shift_classes"]
    late = [r for r in report["by_district_and_class"] if r["class"] == "late"][0]
    assert late["allocated"] == late["emitted"] == 10
    assert late["final"] == 0
    assert report["transitions"] == {DISTRICT: {"late->other": 10}}


def test_an_empty_class_pool_raises_and_names_the_class():
    trips = _day(3, ("home", "work", 7, 8), ("work", "home", 17, 18))
    inputs = _stage_inputs(trips, 1.0, 0.0, [3])
    with pytest.raises(ValueError, match="early"):
        _frames(inputs)


def test_an_unreadable_donor_is_never_counted_as_an_ordinary_emission():
    # Before the fix the unreadable donor 30 entered the ordinary pool, counted as an emitted ordinary day, and the
    # imputation then gave it an 08:00 arrival. Now every ordinary emission comes from donor 3, before imputation.
    trips = _day(3, ("home", "work", 7, 8), ("work", "home", 17, 18)) + _unreadable_arrival_day(30, start=10)
    frames = _frames(_stage_inputs(trips, 0.0, 0.0, [3, 30]))
    assert set(frames["persons"]["hts_id"]) == {3}
    report = frames["shift_classes"]
    other = [r for r in report["by_district_and_class"] if r["class"] == "other"][0]
    assert other["allocated"] == other["emitted"] == 10
    assert report["donor_pools"]["other"] == 1
    assert report["donors_not_representable"]["unreadable_work_times"] == 1


@pytest.mark.parametrize("flows", [
    # An empty inbound selection: the only flow ends outside the region.
    pd.DataFrame([("03241", "09162", 1000)], columns=["orig_ars", "dest_ars", "flow"]),
    # A positive flow rounded to zero agents at the sampling rate 0.01 (10 x 0.01 = 0.1).
    pd.DataFrame([("03241", "03101", 10)], columns=["orig_ars", "dest_ars", "flow"]),
])
@pytest.mark.parametrize("enabled", [True, False])
def test_a_run_without_in_commuters_keeps_the_enabled_schema_and_report(flows, enabled):
    inputs = list(_stage_inputs(_mixed_donor_trips(), 0.3, 0.1, list(range(1, 14))))
    inputs[2] = flows
    frames = _frames(inputs, shift_days_enabled=enabled)
    persons = frames["persons"]
    assert len(persons) == 0
    if not enabled:
        assert "work_location_id" not in persons and "shift_classes" not in frames
        return
    assert persons["work_location_id"].dtype == object
    assert persons[["person_id", "work_location_id"]].empty
    report = frames["shift_classes"]
    assert report["by_district_and_class"] == [] and report["transitions"] == {}
    assert report["counts"] == {"n_agents": 0, "n_cell": 0, "n_region_fallback": 0, "n_no_prior": 0,
                                "n_no_place": 0}
    assert report["donor_pools"] == {"early": 0, "late": 0, "other": 0}
    assert set(report["donors_not_representable"]) == set(ic.REASONS)
    assert not any(report["donors_not_representable"].values())
    assert report["district_basis"] == "realised_workplace_district"
    assert report["agents_by_requested_and_realised_district"] == []


def test_a_workplace_fallback_is_reported_by_the_realised_district_in_both_reports(tmp_path):
    # The flow asks for 03102, which has no workplace: every agent works at work_1 in 03101 (the supported fallback
    # of the workplace draw). The classes are allocated and reported for 03101, where the town and the prior come
    # from; the requested district stays in the table of requested against realised districts.
    from tests.test_incommuters import _gt_frames, _gt_lookup   # noqa: PLC0415
    trips = pd.DataFrame(_day(1, ("home", "work", 5.5, 6), ("work", "home", 14, 14.5))
                         + _day(3, ("home", "work", 7, 8), ("work", "home", 17, 18), start=10))
    persons = with_donor_household(pd.DataFrame({"person_id": [1, 3], "employed": True, "age": 42,
                                                 "sex": "female"}))
    places = pd.DataFrame({"location_id": ["work_1"], "has_place": [True], "place_type": ["care"],
                           "is_shift_place": [True], "town": ["03101000"], "site_id": [""]})
    flows = pd.DataFrame([("03241", "03102", 200)], columns=["orig_ars", "dest_ars", "flow"])
    frames = _gt_frames({">=10": {"car": 1.0}}, flows=flows, gate_time_lookup=_gt_lookup(tmp_path),
                        hts_persons=persons, hts_trips=trips, shift_days_enabled=True,
                        resident_class_shares=_shares([("03101000", "care", 1.0, 0.0)]), workplace_places=places,
                        class_random_seed=9)
    n = len(frames["persons"])
    assert n == 10
    pairs = frames["gate_times"]
    assert set(pairs["requested_district"]) == {"03102"} and set(pairs["realised_district"]) == {"03101"}
    assert frames["gate_time"]["district_basis"] == "realised_workplace_district"
    assert frames["gate_time"]["n_realised_differs_from_requested"] == n
    shift = frames["shift_classes"]
    assert shift["district_basis"] == "realised_workplace_district"
    assert {r["district"] for r in shift["by_district_and_class"]} == {"03101"}
    early = [r for r in shift["by_district_and_class"] if r["class"] == "early"][0]
    assert early["allocated"] == early["emitted"] == n
    assert set(shift["by_district"]) == {"03101"}
    assert shift["agents_by_requested_and_realised_district"] == [
        {"requested_district": "03102", "realised_district": "03101", "n_agents": n}]


def test_the_persons_frame_keeps_the_workplace_id():
    inputs = list(_stage_inputs(_mixed_donor_trips(), 0.0, 0.0, list(range(1, 13))))
    inputs[3] = gpd.GeoDataFrame(
        {"location_id": ["work_1", "work_2"], "commune_id": ["03101000", "03101000"], "employees": [50, 50]},
        geometry=[Point(606000, 5805000), Point(609000, 5807000)], crs="EPSG:25832")
    gates, assignment, flows, work, persons, trips, _places, _shares_frame = inputs
    frames = incommuters.build_incommuter_frames(
        flows, {"03101"}, 0.01, gates, assignment, work, {">=10": {"car": 1.0}}, persons, trips, "person_id",
        100, 40, np.random.default_rng(7), band_edges=(10,))
    persons_frame = frames["persons"]
    assert "work_location_id" in persons_frame and set(persons_frame["work_location_id"]) == {"work_1", "work_2"}
    work_xy = work.set_index("location_id").geometry
    locations = frames["locations"]
    at_work = locations[locations["activity_index"] == 1].set_index("person_id")
    for person, location in zip(persons_frame["person_id"], persons_frame["work_location_id"]):
        assert at_work.loc[person].geometry.equals(work_xy[location])
    assert at_work["location_id"].str.startswith("ic_work_").all()   # the facility keeps its own id


def test_switch_off_leaves_every_existing_column_identical():
    # Against the base commit (every frame but work_location_id): tests/test_incommuters.py,
    # test_the_straight_line_model_leaves_every_existing_column_identical. Here: the explicit switch-off is the
    # default call.
    inputs = _stage_inputs(_mixed_donor_trips(), 1.0, 0.0, list(range(1, 13)))
    off = _frames(inputs, shift_days_enabled=False)
    gates, assignment, flows, work, persons, trips, _places, _s = inputs
    default = incommuters.build_incommuter_frames(
        flows, {"03101"}, 0.01, gates, assignment, work, {">=10": {"car": 1.0}}, persons, trips, "person_id",
        100, 40, np.random.default_rng(7), band_edges=(10,))
    for key in ("persons", "trips", "activities"):
        pd.testing.assert_frame_equal(off[key], default[key])


# Digest per frame (``tests.test_incommuters._frames_digest``: CSV text with LF line ends and floats to 6 decimals,
# report dicts as sorted JSON) of ``_frames`` on ``_floor_site_inputs`` without floor shares, taken by loading
# braunschweig/synthesis/incommuters.py, shift_days/incommuter_classes.py and shift_days/site_floors.py of origin/main
# (e9773180) before the floor shares existed. The switch off must give exactly these frames.
DIGESTS_WITHOUT_FLOOR_SHARES = {
    "activities": "878b916def639d98", "day_bound": "8d1e1cc18fc70907", "donor_draw": "49e1ce9962f4cdd2",
    "households": "d577e1644c516b3a", "locations": "aeccbe3bea4fc55c", "mode_target": "62efd0314e7dfa73",
    "od_target": "96b2e3e13cb05a93", "persons": "0bb00c460c8887ec", "shift_classes": "b0f9087eef68c1db",
    "trips": "e428906e10a03468", "validation": "293aaf5b4e6626c7", "vehicle_types": "766c6a31ce62a1fc",
    "vehicles": "19e4ffdd7398affe"}


def _floor_site_inputs():
    inputs = list(_stage_inputs(_mixed_donor_trips(), 0.3, 0.1, list(range(1, 13))))
    inputs[6] = inputs[6].assign(site_id="S1")
    return tuple(inputs)


def test_site_floor_switch_off_gives_todays_frames():
    from tests.test_incommuters import _frames_digest   # noqa: PLC0415
    frames = _frames(_floor_site_inputs())
    assert not {"floor_sites", "site_floor_raise", "site_floor_coverage"} & set(frames["shift_classes"])
    assert _frames_digest(frames) == DIGESTS_WITHOUT_FLOOR_SHARES


def test_night_switch_off_gives_todays_frames():
    # The digests were taken on commit 64f4d2be, before the night days existed
    # (tests/fixtures/make_incommuter_night_off_digests.py); the shares frame carries share_evening, the donors carry
    # night stays, the floor table a night floor: with the switch off none of them may change a frame.
    from tests.test_incommuters import _frames_digest   # noqa: PLC0415
    frozen = json.loads((REPO / "tests" / "fixtures" / "incommuter_night_switch_off_digests.json").read_text())
    for name, frames in _night_cases(night_days_enabled=False).items():
        assert "day_kind" not in frames["validation"] and "night_days" not in frames["shift_classes"], name
        assert _frames_digest(frames) == frozen["cases"][name], name


def test_floor_shares_lift_the_class_of_commuters_at_a_floor_site_and_the_report_names_the_site():
    # S1: the residents' mix (0.3 early, 0.1 late) is below a floor of 0.6 and 0.2 for the 10 agents.
    frames = _frames(_floor_site_inputs(), site_floor_shares=_floors([("S1", 0.6, 0.2)]))
    report = frames["shift_classes"]
    rows = {row["class"]: row for row in report["floor_sites"]}
    assert set(rows) == {"early", "late", "other"} and {row["site_id"] for row in report["floor_sites"]} == {"S1"}
    assert {c: rows[c]["n_agents"] for c in rows} == {"early": 10, "late": 10, "other": 10}
    assert rows["early"]["expected_residents_mix"] == pytest.approx(3.0)
    assert rows["early"]["expected_with_floor"] == pytest.approx(6.0)
    assert rows["late"]["expected_residents_mix"] == pytest.approx(1.0)
    assert rows["late"]["expected_with_floor"] == pytest.approx(2.0)
    assert rows["other"]["expected_with_floor"] == pytest.approx(2.0)
    for cls in rows:
        assert rows[cls]["allocated"] == rows[cls]["final"] == round(rows[cls]["expected_with_floor"])
    assert report["site_floor_coverage"] == {"n_agents": 10, "agents_at_floor_sites": 10, "listed_sites": 1,
                                             "listed_sites_with_agent": 1, "sites_without_agent": []}
    assert report["site_floor_raise"]["early"] == {"cells_raised": 1, "cells_at_floor_sites": 1, "agents_raised": 10,
                                                   "agents_at_floor_sites": 10}
    district = {r["class"]: r for r in report["by_district_and_class"]}
    assert district["early"]["expected"] == pytest.approx(6.0) and district["early"]["allocated"] == 6


def test_an_empty_run_with_floor_shares_lists_every_site_without_an_agent():
    flows = pd.DataFrame([("03241", "09162", 1000)], columns=["orig_ars", "dest_ars", "flow"])
    inputs = list(_floor_site_inputs())
    inputs[2] = flows
    report = _frames(tuple(inputs), site_floor_shares=_floors([("S2", 0.2, 0.2), ("S1", 0.6, 0.2)]))["shift_classes"]
    assert report["floor_sites"] == []
    assert report["site_floor_coverage"] == {"n_agents": 0, "agents_at_floor_sites": 0, "listed_sites": 2,
                                             "listed_sites_with_agent": 0, "sites_without_agent": ["S1", "S2"]}
    assert set(report["site_floor_raise"]) == {"early", "late"}


# -- the two stages, fixture level (controller ruling R3: no cached population here) ------------------------


class _Context:
    """synpp-like context: configure-time reads take a default, execute-time reads take ONE argument."""

    def __init__(self, cfg, stages, path):
        self.cfg, self.stages, self.requested, self._path = dict(cfg), stages, [], path

    def config(self, key, *default, **_options):
        if key not in self.cfg:
            if not default:
                raise KeyError(key)
            self.cfg[key] = default[0]
        return self.cfg[key]

    def stage(self, name, **_options):
        self.requested.append(name)
        return self.stages.get(name)

    def path(self, *_args):
        return str(self._path)

    def execute_view(self):
        view = _Context(self.cfg, self.stages, self._path)

        def config(key, *args, **_options):
            if args:
                raise TypeError("ExecuteContext.config takes the key alone")
            return self.cfg[key]

        view.config = config
        return view


def _resident_trips():
    rows = []
    # residents 0..9 at work_1 (care): 0..2 early, 3 late, the rest ordinary; resident 10 works without a place.
    for person in range(11):
        if person < 3:
            times = (5.5, 6, 14, 14.5)
        elif person == 3:
            times = (13.5, 14, 22, 22.5)
        else:
            times = (7, 8, 16, 17)
        rows.append(dict(person_id=person, trip_index=0, departure_time=times[0] * H, arrival_time=times[1] * H,
                         to_own_workplace=True, is_synthetic_closure=False, is_morning_return=False,
                         followed_by_dropped_leg=False, time_imputed=False))
        rows.append(dict(person_id=person, trip_index=1, departure_time=times[2] * H, arrival_time=times[3] * H,
                         to_own_workplace=False, is_synthetic_closure=False, is_morning_return=False,
                         followed_by_dropped_leg=False, time_imputed=False))
    trips = pd.DataFrame(rows)
    work = pd.DataFrame({"person_id": range(11), "location_id": ["work_1"] * 10 + ["ext_1"]})
    places = pd.DataFrame({"location_id": ["work_1", "ext_1"], "has_place": [True, False],
                           "place_type": ["care", "other"], "is_shift_place": [True, False],
                           "town": ["03101000", "EXT1"], "site_id": ["", ""]})
    return trips, work, places


def _resident_trips_with_unclassified_stays():
    """``_resident_trips`` plus two residents at work_1 whose stay gives no class: 11's closing leg was dropped by the
    trip build (censored), 12's arrival time is unreadable. Both count as ``other`` residents."""
    trips, work, places = _resident_trips()
    extra = trips[trips["person_id"].isin([4])].copy()
    censored, untimed = extra.assign(person_id=11), extra.assign(person_id=12)
    censored.loc[censored["to_own_workplace"], "followed_by_dropped_leg"] = True
    untimed.loc[untimed["to_own_workplace"], "arrival_time"] = np.nan
    trips = pd.concat([trips, censored, untimed], ignore_index=True)
    work = pd.concat([work, pd.DataFrame({"person_id": [11, 12], "location_id": ["work_1"] * 2})], ignore_index=True)
    return trips, work, places


def test_the_resident_share_stage_counts_the_residents_and_writes_its_report(tmp_path, caplog):
    trips, work, places = _resident_trips_with_unclassified_stays()
    stages = {shares_stage.TRIPS_STAGE: trips, shares_stage.WORKPLACES_STAGE: (work, None),
              shares_stage.PLACES_STAGE: places}
    ctx = _Context({"sampling_rate": 0.5}, stages, tmp_path)
    shares_stage.configure(ctx)
    assert set(ctx.requested) == {shares_stage.TRIPS_STAGE, shares_stage.WORKPLACES_STAGE, shares_stage.PLACES_STAGE}
    assert ctx.cfg[ic.KEY_SHARE_PRIOR_STRENGTH] == 50.0
    with caplog.at_level("INFO"):
        shares = shares_stage.execute(ctx.execute_view())
    # k counts sampled residents: below a sampling rate of 1 the stage says so.
    assert any(r.levelname == "WARNING" and "sampling rate" in r.getMessage() for r in caplog.records)
    region = shares[shares["town"] == ic.REGION_TOWN].set_index("place_type")
    # 3 early and 1 late among 12 residents at work_1: the censored and the untimed resident are `other`.
    assert region.loc["care", "n_residents"] == 12
    assert region.loc["care", "share_early"] == pytest.approx(3 / 12)
    assert region.loc["care", "share_late"] == pytest.approx(1 / 12)
    report = json.loads((tmp_path / shares_stage.REPORT_NAME).read_text(encoding="utf-8"))
    assert report["residents_by_place_type"] == {"care": 12} and report["sampling_rate"] == 0.5
    assert report["region_shares"]["care"]["share_evening"] == 0.0 and (shares["share_evening"] == 0.0).all()
    assert report["residents_without_place"] == 1
    assert report["residents_at_work_without_classified_stay"] == {"censored_stay": 1, "unreadable_time": 1}
    assert report["pairs"] == 1 and report["pairs_below_prior_strength"] == 1
    assert report["place_types_without_residents"] == ["logistics", "other", "production"]


def test_the_resident_share_stage_refuses_a_cause_count_that_disagrees_with_the_classifier(monkeypatch):
    trips, work, places = _resident_trips_with_unclassified_stays()
    monkeypatch.setattr(shares_stage._wtc, "unclassified_stay_causes",
                        lambda trips, classes, **_: pd.Series(dtype=object))
    with pytest.raises(ValueError, match="2 resident\\(s\\) at work without a class but 0 cause"):
        shares_stage.residents_at_work(trips, work, places)


def _incommuter_context(tmp_path, enabled, floors=False, site_id="", night=False):
    from tests.test_incommuter_assembly import _inputs   # noqa: PLC0415
    gates, assignment, flows, work, _persons, _trips = _inputs()
    # with the night days the donors of _night_donor_trips (13 and 14 are night donors), else those of _twelve_donors
    donor_trips = pd.DataFrame(_night_donor_trips() if night else _mixed_donor_trips())
    persons = with_donor_household(pd.DataFrame({"person_id": list(range(1, 16 if night else 13)), "employed": True}))
    places = pd.DataFrame({"location_id": ["work_1"], "has_place": [True], "place_type": ["care"],
                           "is_shift_place": [True], "town": ["03101000"], "site_id": [site_id]})
    stages = {
        "hts": (None, persons, donor_trips),
        "synthesis.population.enriched": pd.DataFrame({"person_id": [0], "household_id": [0]}),
        "braunschweig.synthesis.cordon_gates": {"gates": gates, "assignment": assignment},
        "braunschweig.data.census.pendler": flows, "braunschweig.locations.work": work,
        "braunschweig.data.cordon_pt_gates": None,
        "braunschweig.data.cordon_gemeinden": gpd.GeoDataFrame(
            {"ars5": ["03241"], "ewz": [1000.0]}, geometry=[Point(604000, 5841000)], crs="EPSG:25832"),
        "braunschweig.data.inkar.household_income": None,
        incommuters.RESIDENT_SHARES_STAGE: _shares([("03101000", "care", 0.3, 0.1)]).assign(share_evening=0.2),
        incommuters.WORKPLACE_PLACES_STAGE: places,
    }
    ctx = _Context({
        "cordon_enabled": True, "random_seed": 1234, "sampling_rate": 0.01,
        # the committed tables of the floor shares and the morning departures; "unused" where no table is read
        "data_path": str(REPO / "eqasim-data" / "data") if floors or night else "unused",
        ic.KEY_SITE_FLOOR_SHARES_ENABLED: floors, ic.KEY_NIGHT_DAYS_ENABLED: night,
        "braunschweig.political_prefix": ["03101"], "cordon_incommuter_real_origin": False,
        incommuters.KEY_HOME_CHOICE_ENABLED: False,      # needs the real homes
        "cordon_incommuter_mode_balance": False, "cordon_incommuter_mode_reference_by_bundesland": False,
        incommuters._pt_connections.KEY_ENABLED: False,
        incommuters.KEY_GATE_TIME_MODEL: incommuters.GATE_TIME_MODEL_STRAIGHT_LINE,
        ic.KEY_ENABLED: enabled}, stages, tmp_path)
    incommuters.configure(ctx)
    return ctx


@pytest.mark.parametrize("enabled", [True, False])
def test_the_incommuter_stage_runs_with_the_switch_on_and_off(monkeypatch, tmp_path, enabled):
    monkeypatch.setattr("braunschweig.data.cordon.network.verify_clip_signature", lambda *args: None)
    monkeypatch.setattr("braunschweig.data.mikrozensus.reference.load_commute_mode_by_distance",
                        lambda path: {"20-50": {"car": 1.0}})
    ctx = _incommuter_context(tmp_path, enabled)
    requested = {incommuters.RESIDENT_SHARES_STAGE, incommuters.WORKPLACE_PLACES_STAGE} & set(ctx.requested)
    assert bool(requested) is enabled
    if enabled:
        assert ctx.cfg[ic.KEY_SHIFT_DONOR_MIN_EFFECTIVE_POOL] == 100.0
    frames = incommuters.execute(ctx.execute_view())
    assert len(frames["persons"]) == 10 and "work_location_id" in frames["persons"]
    report = json.loads((tmp_path / incommuters.REPORT_FILE).read_text(encoding="utf-8"))
    assert ("shift_classes" in report) is enabled
    if enabled:
        shift = report["shift_classes"]
        rows = {r["class"]: r for r in shift["by_district_and_class"]}
        assert sum(r["allocated"] for r in rows.values()) == 10
        assert rows["early"]["expected"] == pytest.approx(3.0) and rows["early"]["allocated"] == 3
        assert all(r["allocated"] == r["emitted"] for r in rows.values())
        assert shift["donors_not_representable"] == {"contracted_stays": 1, "shift_stay_not_from_home_to_home": 2,
                                                     "no_own_workplace_stay": 1, "unclosed_stay": 1,
                                                     "evening_stay_closed_after_midnight": 0,
                                                     "untimed_leg_after_arrival": 0,
                                                     "unordered_commute_times": 0, "trip_order_disagrees": 0,
                                                     "first_leg_not_from_home": 0, "first_leg_start_unknown": 0,
                                                     "unreadable_work_times": 0}
        assert shift["fallback_rates"]["donors_not_representable"] == pytest.approx(5 / 12)
        assert shift["fallback_rates"]["n_region_fallback"] == 0.0
        assert set(shift["donor_draw_by_class"]) == {"early", "late", "other"}
        assert shift["counts"]["n_region_fallback"] == 0 and shift["counts"]["n_no_place"] == 0


def test_the_incommuter_stage_runs_the_night_days_on_the_residents_keys(monkeypatch, tmp_path):
    # The night days read the residents' keys of the morning return with their defaults, the committed SrV table, and
    # digest it into the stage token only while they are on (residents' evening share 0.2 of 10 agents: 2 night days).
    from braunschweig.synthesis.shift_days import night_return   # noqa: PLC0415
    ctx = _incommuter_context(tmp_path, True, night=True)
    assert (ctx.cfg[night_return.KEY_MIN_HOME_STAY_S], ctx.cfg[night_return.KEY_MAX_UNPLACED_SHARE],
            ctx.cfg[night_return.KEY_REFERENCE_PATH]) == (300.0, 0.10, night_return.DEFAULT_REFERENCE_PATH)
    assert incommuters.validate(ctx)["files"]["morning_departure_reference"]
    assert "morning_departure_reference" not in incommuters.validate(_incommuter_context(tmp_path, True))["files"]
    frames = _run_stage(monkeypatch, ctx)
    assert (frames["validation"]["day_kind"] == "night").sum() == 2
    report = json.loads((tmp_path / incommuters.REPORT_FILE).read_text(encoding="utf-8"))["shift_classes"]
    assert report["night_days"]["n_night_agents"] == 2 and report["night_days"]["n_no_departure_fits"] == 0
    assert report["donor_pools"]["evening"] == 2 and report["donors_not_representable"]["unclosed_stay"] == 2


def test_night_days_without_the_classes_are_reported_as_not_applying(monkeypatch, tmp_path, caplog):
    # The night switch on (default) and the classes off: no night day, and the log says why instead of ignoring it.
    with caplog.at_level("WARNING"):
        frames = _run_stage(monkeypatch, _incommuter_context(tmp_path, False, night=True))
    assert "day_kind" not in frames["validation"] and "shift_classes" not in frames
    assert any(ic.KEY_NIGHT_DAYS_ENABLED in r.getMessage() and ic.KEY_ENABLED in r.getMessage()
               for r in caplog.records if r.levelname == "WARNING")


def _committed_site_floor_shares():
    svb = REPO / "eqasim-data" / "data" / "braunschweig" / "svb"
    return site_floors.site_floor_shares(
        site_floors.read_site_sectors(str(svb / "shift_site_sectors.csv")),
        site_floors.read_sector_shares(str(svb / "mikrozensus_shift_work_by_division.csv")),
        site_floors.read_site_shift_shares(str(svb / "shift_site_shift_shares.csv")))


def _run_stage(monkeypatch, ctx):
    monkeypatch.setattr("braunschweig.data.cordon.network.verify_clip_signature", lambda *args: None)
    monkeypatch.setattr("braunschweig.data.mikrozensus.reference.load_commute_mode_by_distance",
                        lambda path: {"20-50": {"car": 1.0}})
    return incommuters.execute(ctx.execute_view())


def test_the_stage_gives_commuters_at_a_committed_floor_site_their_floor_share(monkeypatch, tmp_path):
    table = _committed_site_floor_shares()
    site = table["site_id"].iloc[0]
    floor = table[table["site_id"] == site].set_index("shift_class")["floor_share"]
    ctx = _incommuter_context(tmp_path, True, floors=True, site_id=site)
    # the keys of the three tables are declared with the defaults of the floors of the residents (one owner)
    for key, default in ((site_floors.KEY_SITE_SECTORS_PATH, site_floors.DEFAULT_SITE_SECTORS_PATH),
                         (site_floors.KEY_SECTOR_SHARES_PATH, site_floors.DEFAULT_SECTOR_SHARES_PATH),
                         (site_floors.KEY_SITE_SHIFT_SHARES_PATH, site_floors.DEFAULT_SITE_SHIFT_SHARES_PATH)):
        assert ctx.cfg[key] == default
    _run_stage(monkeypatch, ctx)
    report = json.loads((tmp_path / incommuters.REPORT_FILE).read_text(encoding="utf-8"))["shift_classes"]
    rows = {row["class"]: row for row in report["floor_sites"]}
    assert {row["site_id"] for row in report["floor_sites"]} == {site}
    # residents' mix 0.3 early and 0.1 late (fixture), 10 agents: the higher share of the two
    assert rows["early"]["expected_residents_mix"] == pytest.approx(3.0)
    assert rows["early"]["expected_with_floor"] == pytest.approx(10 * max(0.3, floor["early"]))
    assert rows["late"]["expected_with_floor"] == pytest.approx(10 * max(0.1, floor["late"]))
    assert report["site_floor_raise"]["late"]["cells_at_floor_sites"] == 1


def test_the_stage_token_digests_the_floor_tables_only_while_the_floor_shares_are_on(tmp_path):
    names = {"site_sectors_table", "sector_shares_table", "site_shift_shares_table"}
    on = incommuters.validate(_incommuter_context(tmp_path, True, floors=True))["files"]
    assert names <= set(on) and all(on[name] for name in names)
    for switch_off in (_incommuter_context(tmp_path, True, floors=False), _incommuter_context(tmp_path, False)):
        assert not names & set(incommuters.validate(switch_off)["files"])
