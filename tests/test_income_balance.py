"""Behaviour of the post-merge, whole-household income calibration."""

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
        {"H_ID": np.repeat([2, 4], [1000, 9000]), "KREIS": int(code), "ars5": code, "RegioStaR7": 72}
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
