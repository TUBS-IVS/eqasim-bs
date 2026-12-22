"""Behaviour of the post-merge, whole-household income calibration."""

import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import income_balance, income_selection


def test_rare_district_margin_can_be_repaired_when_all_sampled_switches_miss_it():
    # Helmstedt: one employed person was missing and no sampled move added one.
    # The second grid profile cannot contribute, even with its higher weight.
    hard = np.array([[0, 3.0], [1, 3.0], [0, 3.0]])
    proposal = np.array([0, 2])
    changes = income_selection._cover_missing_switches(
        hard,
        np.array([1.0, 0.0]),
        np.array([0, 0, 1]),
        np.array([0, 1]),
        np.array([0, 2]),
        np.array([0.99, 0.01, 1.0]),
        proposal.copy(),
        proposal,
    )
    np.testing.assert_array_equal(proposal, [1, 2])
    np.testing.assert_array_equal(changes, [[1, 0], [0, 0]])


def test_shares_respect_low_status_capacity_and_conserve_households():
    # 10 of 100 households requested under EUR 1500, only seven possible.
    # Preserve the top group and split the missing three across the middle.
    np.testing.assert_array_equal(
        income_balance.band_counts(np.array([0.1, 0.2, 0.3, 0.25, 0.15]), 100, 7),
        [7, 21, 31, 26, 15],
    )


def test_reference_mixes_settlement_types_by_local_households_not_by_survey_size():
    households = pd.DataFrame(
        {
            "H_ID": range(6),
            "RegioStaR7": [73] * 3 + [74] * 3,
            "H_GEW": [10, 20, 70, 7, 2, 1],
        }
    )
    fine = np.array([5800.0, 6300.0, 6800.0])
    donors = pd.DataFrame({"y": np.tile(fine, 2)})
    _, reference = income_balance._reference(
        Path(__file__).resolve().parents[1] / "eqasim-data/data",
        households,
        donors,
        "03157",
        pd.Series([73, 74, 74, 74]),
        fine,
    )
    np.testing.assert_allclose(reference, [0.55, 0.20, 0.25])


@pytest.mark.parametrize(
    ("code", "source", "top"), [("03101", "srv_kreis", 1563), ("03103", "srv_region_total", 1484)]
)
def test_balances_fine_mix_with_same_type_donors_and_protects_border(code, source, top):
    # Deliberately skew the reference towards the middle upper bracket.
    # An out-of-type observation with a huge weight must not drive the fit.
    incomes = [300, 700, 1200, 1750, 2300, 2800, 3300, 3800, 4300, 5300, 5800, 6300, 6800, 5800]
    households = pd.DataFrame(
        {
            "H_ID": np.arange(len(incomes)),
            "H_GR": 1,
            "oek_status": [1] * 3 + [2] * 11,
            "RegioStaR7": [72] * 13 + [77],
            "H_GEW": [1] * 10 + [1, 7, 2, 100000],
        }
    )
    people = households[["H_ID"]]
    spec = pd.DataFrame(
        [
            ("ZENSUS100m", "persons", "people", "persons.H_ID >= 0"),
            ("KREIS", "households", "economic_status_1", "households.oek_status == 1"),
        ],
        columns=["geography", "seed_table", "control_field", "expression"],
    )
    slots = pd.DataFrame(
        {"H_ID": np.repeat([2, 4], [1000, 9000]), "KREIS": int(code), "ars5": code, "RegioStaR7": 72,
         "ZENSUS100m": np.arange(10000) // 25}
    )
    slots.loc[0, "KREIS"] = 3151
    slots.index = slots.index[::-1]
    expected = pd.Series(incomes, index=households.H_ID, dtype=float)
    inputs = dict(
        slots=slots,
        households=households,
        people=people,
        controls=spec,
        expected=expected,
        targets={code: 3400.0},
        seed=1234,
        data_path=Path(__file__).resolve().parents[1] / "eqasim-data/data",
    )
    selected, report = income_balance.balance(**inputs)
    result = report[code]
    assert selected.index.equals(slots.index)
    assert selected.iloc[0] == 2  # frozen at the solve border
    assert result["source"] == source
    assert result["fine_reference"] == [0.1, 0.7, 0.2]
    if code == "03101":
        assert result["fine_after"][0] < result["fine_before"][0]
    assert result["distinct"] >= result["min_donors"]
    assert result["max_copies"] <= result["max_copies_allowed"]
    eur = expected.loc[selected]
    assert (eur < 1500).sum() == 1000
    assert (eur >= 5600).sum() == top
    assert abs(eur.mean() - 3400) <= 0.008

    # If the income is unreachable even before the class adjustment, the
    # solver must not change status counts or quietly restore the old IDs.
    if code == "03103":
        with pytest.raises(ValueError, match="03103"):
            income_balance.balance(**{**inputs, "targets": {code: 9999.0}})


def test_rare_employment_margin_survives_large_income_variance(monkeypatch):
    # A converged first pass can leave a tiny nonzero weight on an excluded
    # employment category. Its variance is small compared with district income.
    rows = np.array([0, 0, 1, 1])
    slots = np.array([100_000, 1])
    hard = np.array([[0, 1.0], [0, 3.0], [0, 2.0], [1, 2.0]])
    totals = np.array([0.0, 200_002.0])
    fit = SimpleNamespace(x=np.array([-12.0, 0.0]), message="converged")
    monkeypatch.setattr(income_selection, "minimize", lambda *args, **kwargs: fit)

    weights = income_selection._entropy_weights(rows, slots, hard, totals, None, None)

    np.testing.assert_allclose(hard.T @ weights, totals, atol=2e-6, rtol=0)
    np.testing.assert_allclose(np.bincount(rows, weights), slots, atol=2e-6, rtol=0)


def test_joint_repair_keeps_a_matched_control_when_the_sampled_offer_breaks_it():
    # Seed 27 selects (0, 0) and (1, 0). The sole sampled improvement is
    # (0, 0) -> (1, 1), which would break the first control. (0, 1) works.
    hard = np.array([[0.0, 0.0, 1.0], [0, 1, 1], [1, 0, 1], [1, 1, 1]])
    totals = np.array([1.0, 1.0, 2.0])

    chosen = income_selection.select(
        np.zeros(4, dtype=int), np.array([2]), hard, totals, seed=27, tolerance=np.zeros(3)
    )

    np.testing.assert_array_equal(hard[chosen].sum(axis=0), totals)


def test_joint_repair_rejects_fractional_solution_when_no_integer_assignment_exists():
    # A half of each donor would match one person. Neither whole donor does.
    with pytest.raises(ValueError, match="Cannot round household counts"):
        income_selection.select(
            np.array([0, 0]), np.array([1]), np.array([[0.0, 1.0], [2.0, 1.0]]),
            np.array([1.0, 1.0]), seed=27, tolerance=np.zeros(2),
        )


def test_profile_shuffle_breaks_id_blocks_without_changing_copies():
    def choose(seed):
        return income_selection.select(
            np.zeros(10, int), np.array([1000]), np.ones((10, 1)), np.array([1000.]),
            seed=seed, tolerance=np.zeros(1))
    ids = choose(21)
    assert np.mean(ids[1:] == ids[:-1]) < 0.16
    assert len(set(ids[:500])) == len(set(ids[500:])) == 10
    np.testing.assert_array_equal(np.bincount(ids), [100] * 10)
    np.testing.assert_array_equal(ids, choose(21))
    assert not np.array_equal(ids, choose(22))


@pytest.mark.parametrize("variable", [True, False])
def test_survey_weights_are_priors_in_both_paths(variable):
    y = np.array([1., 1., 2.]) if variable else np.array([1., 1.])
    ids = income_selection.select(
        np.zeros(len(y), int), np.array([1100 if variable else 1000]), y[:, None],
        np.array([1200. if variable else 1000.]), prior=np.array([9., 1., 1.])[:len(y)],
        seed=7, tolerance=np.zeros(1))
    np.testing.assert_array_equal(np.bincount(ids)[:2], [900, 100])


def test_limited_feasible_solution_is_visible(monkeypatch, caplog):
    def limited(*args, **kwargs):
        assert kwargs["options"]["node_limit"] == 35 and "time_limit" not in kwargs["options"]
        return SimpleNamespace(x=np.array([1.]), status=1, message="limit", mip_gap=0.25)
    monkeypatch.setattr(income_selection, "milp", limited)
    changes = np.array([[1., 0.]])
    indices = income_selection._repair(changes, changes[0], np.zeros(2), node_limit=35)
    np.testing.assert_array_equal(indices, [0])
    assert "status=1" in caplog.text and "0.25" in caplog.text


def test_diversity_guard_replaces_repeats_without_losing_margins():
    donors = pd.DataFrame({"grid": [1, 1, 1, 1], "size_h": 2, "y": 1200., "prior": 1.})
    district = pd.DataFrame({"school": [1, 0, 0, 1]})
    ids = pd.Series([0, 0, 1, 1])
    out = income_selection.spread_copies(ids, ids.iloc[:0], donors, district, minimum=4, cap=1, seed=3)
    assert sorted(out) == [0, 1, 2, 3]
    assert district.loc[out].school.sum() == district.loc[ids].school.sum()


@pytest.mark.parametrize(("missing", "above"), [(0, 1), (3, 0), (2, 3)])
def test_diversity_guard_changes_only_the_households_the_limits_need(missing, above):
    # Donors 0 to 19 fill 1050 slots with 5 to 100 copies, donor 0 most often. Donors 20 to 79
    # are free. The survey weight rises with the donor ID. All donors are exchangeable.
    donors = pd.DataFrame({"grid": 1, "size_h": 2, "y": 1200., "prior": np.arange(1, 81)})
    district = pd.DataFrame({"school": np.ones(80, int)})
    ids = pd.Series(np.repeat(np.arange(20), np.r_[100, np.arange(5, 100, 5)]))
    out = income_selection.spread_copies(
        ids, ids.iloc[:0], donors, district, minimum=20 + missing, cap=100 - above, seed=3)
    changed = out != ids
    assert changed.sum() == max(missing, above)
    # The most copied donor gives way to the heaviest free donors.
    assert set(ids[changed]) == {0}
    assert set(out[changed]) == set(range(80 - max(missing, above), 80))


@pytest.mark.parametrize("cause", ["solver limit", "no compensating donor"])
def test_diversity_shortfall_keeps_the_verified_assignment(cause, monkeypatch, caplog):
    # The surplus copy of donor 0 can only move to donor 2, which costs a school place.
    # Only the replacement of donor 1 by donor 3 in the other grid profile returns it.
    donors = pd.DataFrame({"grid": [1, 2, 1, 2], "size_h": 2, "y": 1200., "prior": 1.})
    district = pd.DataFrame({"school": [1, 0, 0, 1]})
    ids = pd.Series([0, 0, 0, 1, 1])

    def spread():
        return income_selection.spread_copies(ids, ids.iloc[:0], donors, district, minimum=2, cap=2, seed=3)

    assert sorted(spread()) == [0, 0, 1, 2, 3]
    if cause == "solver limit":
        stopped = SimpleNamespace(x=None, status=1, message="Iteration limit reached", mip_gap=None)
        monkeypatch.setattr(income_selection, "milp", lambda *args, **kwargs: stopped)
    else:
        district.loc[3, "school"] = 0
    pd.testing.assert_series_equal(spread(), ids)
    assert any("1 copies above the limit of 2" in r.message for r in caplog.records if r.levelname == "WARNING")


def _survey_inputs(tmp_path, srv_low_count=150):
    """One grid profile per household size (1 and 4) and 4000 slots, 500 of very low status.

    80 % of the weight of the very-low-status donors of size 1 lies below EUR 1500,
    20 % for size 4: 200 and 300 slots give 0.8 * 200 + 0.2 * 300 = 220 households.
    Each donor has a twin from another settlement type with a ninth of its weight.
    """
    rows = [(size, 1, y, w) for size, low in ((1, 0.8), (4, 0.2))
            for y, w in ((700, low / 2), (1200, low / 2), (1750, (1 - low) / 2), (2300, (1 - low) / 2))]
    rows += [(size, 2, y, 1.) for size in (1, 4)
             for y in (1750, 2300, 2800, 3300, 3800, 4300, 5300, 5800, 6300, 6800, 9000)]
    hh = pd.DataFrame(rows, columns=["H_GR", "oek_status", "y", "H_GEW"])
    hh = pd.concat([hh.assign(RegioStaR7=72, H_GEW=hh.H_GEW * 0.9), hh.assign(RegioStaR7=73, H_GEW=hh.H_GEW * 0.1)],
                   ignore_index=True).rename_axis("H_ID").reset_index()
    hh["number_of_cars"] = (hh.y > 3000).astype(int)
    controls = pd.DataFrame(
        [("ZENSUS100m", "households", f"size_{n}", f"households.H_GR == {n}") for n in (1, 4)]
        + [("KREIS", "households", "economic_status_1", "households.oek_status == 1"),
           ("KREIS", "households", "number_of_cars_1", "households.number_of_cars == 1")],
        columns=["geography", "seed_table", "control_field", "expression"])
    ids = []
    for (size, status), pool in hh.groupby(["H_GR", "oek_status"]):
        low = {1: 200, 4: 300}[size]
        # L2 ignores the settlement type: both twins are equally frequent.
        weight = pool.groupby("y").H_GEW.transform("sum")
        ids.append(np.random.RandomState(5).choice(
            pool.H_ID, low if status == 1 else 2000 - low, p=weight / weight.sum()))
    ids = np.concatenate(ids)
    expected = hh.set_index("H_ID").y.astype(float)
    shares = np.bincount(np.searchsorted([1500, 2600, 3600, 5600], expected.loc[ids], side="right")) / 4000
    shares[1:] *= (1 - srv_low_count / 4000) / shares[1:].sum()
    shares[0] = srv_low_count / 4000
    table = tmp_path / income_balance.SRV_TABLE
    table.parent.mkdir(parents=True)
    pd.DataFrame([["kreis", "03151", *shares]], columns=["level", "code", *income_balance.BANDS]).to_csv(
        table, index=False)
    slots = pd.DataFrame({"H_ID": ids, "KREIS": 3151, "ars5": "03151", "RegioStaR7": 72,
                          "ZENSUS100m": np.arange(4000) // 20})
    return dict(slots=slots, households=hh.drop(columns="y"), controls=controls, expected=expected,
                people=hh.loc[hh.index.repeat(hh.H_GR), ["H_ID"]], seed=1234, data_path=tmp_path,
                targets={"03151": expected.loc[ids].mean()})


@pytest.mark.parametrize(("srv_low_count", "households"), [(150, 150), (499, 220), (500, 220), (501, 220)])
def test_low_income_count_follows_the_size_based_cap_on_both_sides_of_the_status_limit(
        tmp_path, srv_low_count, households):
    # 500 places of very low status are the structural maximum below EUR 1500.
    inputs = _survey_inputs(tmp_path, srv_low_count)
    selected, report = income_balance.balance(**inputs)
    report = report["03151"]
    assert report["under_1500_structural_max"] == 500
    assert (inputs["expected"].loc[selected] < 1500).sum() == report["band_counts"][0] == households


def test_survey_weights_reach_the_selection_and_show_in_an_uncontrolled_attribute(tmp_path):
    inputs = _survey_inputs(tmp_path)
    selected, report = income_balance.balance(**inputs)
    types = inputs["households"].set_index("H_ID").RegioStaR7
    share = types.loc[selected].eq(72).mean()
    assert types.loc[inputs["slots"].H_ID].eq(72).mean() == pytest.approx(0.5, abs=0.03)
    assert share == pytest.approx(0.9, abs=0.02)
    before, after = (report["03151"][key]["attributes"] for key in ("l2", "balanced"))
    assert not after["RegioStaR7"]["controlled"]
    assert after["RegioStaR7"]["shares"] == pytest.approx({"72": share, "73": 1 - share})
    # A fitted control stays where it was and says so.
    assert before["number_of_cars"] == after["number_of_cars"]
    assert after["number_of_cars"]["controlled"]


def test_unrepaired_diversity_is_reported_per_district(tmp_path, monkeypatch, caplog):
    # Stand in for a repair without a solution: donors 30 to 59 give way to their twins,
    # which keeps every margin but leaves too few donors with too many copies.
    monkeypatch.setattr(income_selection, "spread_copies", lambda ids, *args, **kwargs: ids % 30)
    selected, report = income_balance.balance(**_survey_inputs(tmp_path))
    report = report["03151"]
    copies = selected.value_counts()
    assert report["missing_donors"] == report["min_donors"] - len(copies) > 0
    assert report["copies_above_limit"] == (copies - report["max_copies_allowed"]).clip(lower=0).sum() > 0
    assert any("0/1 districts" in r.getMessage() for r in caplog.records if r.levelname == "WARNING")


def test_stage_preserves_raw_grid_and_person_controls_and_large_low_status_households():
    from braunschweig.popsim import stage
    from braunschweig.popsim.control_groups import evaluate_expression

    # Include the 4000-4500 bracket so the rounded mean can also move
    # in EUR 50 increments while the 3600-4000 guard is pinned.
    incomes = [300, 700, 1200, 1750, 2300, 2800, 3300, 3800, 4250, 5300, 5800, 6300, 6800]
    hh = pd.DataFrame({"H_ID": np.arange(52), "H_GR": np.repeat([1, 1, 4, 4], 13),
                       "oek_status": ([1] * 4 + [2] * 9) * 4,
                       "RegioStaR7": 72, "H_GEW": [1, 1, 4, 6] * 13,
                       "car": np.repeat([1, 0, 1, 0], 13)})
    pp = hh.loc[hh.index.repeat(hh.H_GR), ["H_ID", "car"]].reset_index(drop=True)
    pp["student"] = (pp.H_ID // 13 >= 2).astype(int)
    controls = pd.DataFrame([
        ("ZENSUS100m", "persons", "students", "persons.student == 1"),
        ("ZENSUS100m", "households", "cars", "households.car == 1"),
        ("ZENSUS1km", "persons", "passengers", "persons.car == 0"),
        ("ZENSUS1km", "households", "large", "households.H_GR == 4"),
        ("KREIS", "persons", "district_people", "persons.H_ID >= 0"),
        ("KREIS", "households", "economic_status_1", "households.oek_status == 1"),
    ], columns=["geography", "seed_table", "control_field", "expression"])
    old = pd.DataFrame({"H_ID": np.concatenate([13 * j + np.repeat([2, 3, 5], [100, 100, 2300])
                                                 for j in range(4)]),
                        "KREIS": 3101, "RegioStaR7": 72, "ZENSUS100m": np.arange(10000) // 25,
                        "ZENSUS1km": np.arange(10000) // 250})
    code = "03101"
    config = {stage.KEY_INCOME_BALANCE: True, stage.KEY_INCOME_BAND_STRENGTH: 4.,
              stage.KEY_INCOME_WOLFSBURG_STRENGTH: 16., stage.KEY_INCOME_MEAN_TOLERANCE: 0.008,
              stage.KEY_INCOME_NODE_LIMIT: 20000, stage.KEY_INCOME_LP_ITERATIONS: 100000,
              "data_path": Path(__file__).resolve().parents[1] / "eqasim-data/data"}
    ctx = SimpleNamespace(config=config.__getitem__, set_info=lambda *args: None)
    diag = {"kreis_target_mean": {code: 3400.}, "kreis_realized_after": {code: 2700.}}
    expected = pd.Series(incomes * 4, index=hh.H_ID, dtype=float)
    out, info = stage._balance_placement(ctx, old, pd.Series(code, index=old.index), diag,
                                        hh, pp, controls, expected, 1234, False)
    assert info["kreis_realized_l2"] == diag["kreis_realized_after"]
    report = info["income_balance"][code]
    assert report["distinct_l2"] == old.H_ID.nunique()
    assert report["max_copies_l2"] == old.H_ID.value_counts().max()
    placed = hh.loc[out.H_ID]
    low = placed.H_GR.eq(4) & placed.oek_status.eq(1)
    assert 0 < (expected.loc[placed.index[low]] < 1500).mean() < 1
    assert hh.loc[out.H_ID].H_GR.tolist() == hh.loc[old.H_ID].H_GR.tolist()
    for row in controls.itertuples():
        def recount(frame):
            merged = frame.merge(pp if row.seed_table == "persons" else hh, on="H_ID")
            return pd.Series(evaluate_expression(row.expression, merged)).groupby(merged[row.geography]).sum()
        pd.testing.assert_series_equal(recount(old), recount(out))


def test_preflight_validates_home_types_and_srv_coverage(tmp_path):
    cells = pd.DataFrame({"RegioStaR7": [72], "ZENSUS100m": ["a"]})
    with pytest.raises(ValueError, match="RegioStaR7"):
        income_balance.validate_inputs(cells.drop(columns="RegioStaR7"), ["03101"], tmp_path)
    with pytest.raises(ValueError, match="SrV"):
        income_balance.validate_inputs(cells, ["99999"], Path(__file__).resolve().parents[1] / "eqasim-data/data")
    with pytest.raises(ValueError, match="ZENSUS100m"):
        income_balance.validate_inputs(cells.drop(columns="ZENSUS100m"), ["03101"], tmp_path)
    inputs = _survey_inputs(tmp_path)
    with pytest.raises(ValueError, match="ZENSUS100m"):
        income_balance.balance(**{**inputs, "slots": inputs["slots"].drop(columns="ZENSUS100m")})


def test_profile_swaps_remove_avoidable_repeats_and_respect_fixed_neighbours():
    # The first and fourth slots each repeat a donor already frozen in the cell.
    current = pd.DataFrame({"row": [0, 0, 0, 0, 1, 1], "ZENSUS100m": list("AABBCD")})
    frozen = pd.DataFrame({"H_ID": [1, 3], "ZENSUS100m": ["A", "B"]})
    ids = np.array([1, 2, 4, 3, 5, 5])
    result = income_balance._separate_neighbours(ids.copy(), current, frozen, seed=121)
    assert sorted(result[:4]) == [1, 2, 3, 4]
    assert 1 not in result[:2] and 3 not in result[2:4]
    np.testing.assert_array_equal(result[4:], [5, 5])


def test_dominant_donor_does_not_make_the_neighbour_search_quadratic(caplog):
    # 9000 of 10000 slots hold donor 0, ten slots per cell: most repeats are unavoidable.
    # Trying every slot for every repeat took 40 s, the bounded search well under one.
    ids = np.random.RandomState(1).permutation(np.r_[np.zeros(9000, int), np.arange(1, 1001)])
    current = pd.DataFrame({"row": 0, "ZENSUS100m": np.arange(10000) // 10})
    frozen = pd.DataFrame({"H_ID": [], "ZENSUS100m": []})
    begin = time.process_time()
    with caplog.at_level("INFO"):
        result = income_balance._separate_neighbours(ids.copy(), current, frozen, seed=121)
    assert time.process_time() - begin < 10
    np.testing.assert_array_equal(np.sort(result), np.sort(ids))
    remaining = current.assign(H_ID=result).duplicated(["ZENSUS100m", "H_ID"]).sum()
    assert remaining >= 8000
    assert any(f"{remaining} remaining" in r.getMessage() for r in caplog.records)
