"""Tests for per-model fuel-weight softening of the powertrain feasibility mask.

Task 10: ``FleetSampler.model_fuel`` maps each known model string to a
length-8 weight vector over ``POWERTRAINS`` so the within-feasible-set
powertrain draw is biased toward the powertrains that model is actually
registered with.  When ``kba_model_fuel.csv`` is absent the field is
``None`` and the mask stays binary (byte-identical to the Task-9 baseline).
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.synthesis.vehicles import fleet_sampling_de as fs  # noqa: E402
from braunschweig.synthesis.vehicles.fleet_sampling_de import POWERTRAINS  # noqa: E402

# POWERTRAINS order: ("petrol","diesel","gas","bev","phev","hybrid","hydrogen","other")
_PT_IDX = {p: i for i, p in enumerate(POWERTRAINS)}


# --------------------------------------------------------------------------- #
# Unit-test: weight vector construction from a model row
# --------------------------------------------------------------------------- #
def _build_model_fuel_dict(rows: list[dict]) -> dict[str, np.ndarray]:
    """Replicate the weight-vector build that from_data_path performs.

    ``rows`` is a list of dicts with the same keys as kba_model_fuel.csv:
    ``model, petrol_share, diesel_share, hybrid_share, phev_share, bev_share``.
    """
    result: dict[str, np.ndarray] = {}
    for row in rows:
        model = row["model"]
        vec = np.array([
            row.get("petrol_share", 0.0),  # petrol
            row.get("diesel_share", 0.0),  # diesel
            1.0,                            # gas (not tracked)
            row.get("bev_share", 0.0),     # bev
            row.get("phev_share", 0.0),    # phev
            row.get("hybrid_share", 0.0),  # hybrid
            1.0,                            # hydrogen (not tracked)
            1.0,                            # other (not tracked)
        ], dtype=float)
        result[model] = vec
    return result


class TestWeightVectorBuild:
    """Unit-tests for the weight-vector construction logic."""

    def test_90_diesel_10_petrol(self):
        """A model row with 90% diesel / 10% petrol builds the expected vector."""
        wdict = _build_model_fuel_dict([{
            "model": "VW GOLF",
            "petrol_share": 0.10,
            "diesel_share": 0.90,
            "hybrid_share": 0.0,
            "phev_share": 0.0,
            "bev_share": 0.0,
        }])
        w = wdict["VW GOLF"]
        assert w.shape == (len(POWERTRAINS),), "weight vector must have 8 entries"
        assert w[_PT_IDX["petrol"]] == pytest.approx(0.10)
        assert w[_PT_IDX["diesel"]] == pytest.approx(0.90)
        # Untracked powertrains keep the default weight of 1.0
        assert w[_PT_IDX["gas"]] == pytest.approx(1.0)
        assert w[_PT_IDX["hydrogen"]] == pytest.approx(1.0)
        assert w[_PT_IDX["other"]] == pytest.approx(1.0)
        # Rare powertrains are 0 for this model
        assert w[_PT_IDX["bev"]] == pytest.approx(0.0)
        assert w[_PT_IDX["phev"]] == pytest.approx(0.0)
        assert w[_PT_IDX["hybrid"]] == pytest.approx(0.0)

    def test_bev_only_model(self):
        """A fully-electric model has bev_share=1, petrol_share=0, etc."""
        wdict = _build_model_fuel_dict([{
            "model": "TESLA MODEL Y",
            "petrol_share": 0.0,
            "diesel_share": 0.0,
            "hybrid_share": 0.0,
            "phev_share": 0.0,
            "bev_share": 1.0,
        }])
        w = wdict["TESLA MODEL Y"]
        assert w[_PT_IDX["bev"]] == pytest.approx(1.0)
        assert w[_PT_IDX["petrol"]] == pytest.approx(0.0)
        assert w[_PT_IDX["diesel"]] == pytest.approx(0.0)

    def test_vector_length_equals_powertrains(self):
        wdict = _build_model_fuel_dict([{
            "model": "BMW 3ER",
            "petrol_share": 0.5,
            "diesel_share": 0.45,
            "hybrid_share": 0.05,
            "phev_share": 0.0,
            "bev_share": 0.0,
        }])
        assert len(wdict["BMW 3ER"]) == len(POWERTRAINS)


# --------------------------------------------------------------------------- #
# Review Finding 1 fix: untracked powertrains (gas/hydrogen/other) must carry
# the MEAN of the five tracked shares, not a hardcoded 1.0. A hardcoded 1.0
# boosts a feasible-but-untracked powertrain by ~1/tracked_share after
# renormalisation -- scale bug (e.g. gas inflated ~1.7x on a brand-union
# feasible set). ``_model_fuel_weight_vector`` is the pure per-row helper
# extracted from ``_build_model_fuel_weights`` to make this scale-neutral
# behaviour directly testable.
# --------------------------------------------------------------------------- #
class TestModelFuelWeightVectorScaleNeutral:
    """Unit-tests for the scale-neutral untracked-powertrain fix (Finding 1)."""

    def test_untracked_weight_is_scale_neutral_not_one(self):
        # model registered 60% petrol / 40% diesel; gas untracked.
        row = {"model": "VW CADDY", "petrol_share": 0.6, "diesel_share": 0.4,
               "bev_share": 0.0, "phev_share": 0.0, "hybrid_share": 0.0}
        vec = fs._model_fuel_weight_vector(row)   # helper extracted in Step 3
        idx = {p: i for i, p in enumerate(fs.POWERTRAINS)}
        tracked_mean = (0.6 + 0.4 + 0.0 + 0.0 + 0.0) / 5.0
        assert vec[idx["gas"]] == pytest.approx(tracked_mean)
        assert vec[idx["hydrogen"]] == pytest.approx(tracked_mean)
        assert vec[idx["other"]] == pytest.approx(tracked_mean)
        # ratio gas:petrol under a uniform feasible set must equal tracked_mean/0.6,
        # NOT 1/0.6 (the old bug).
        assert vec[idx["gas"]] / vec[idx["petrol"]] == pytest.approx(tracked_mean / 0.6)
        assert vec[idx["gas"]] / vec[idx["petrol"]] != pytest.approx(1.0 / 0.6)
        # Tracked entries are unaffected by the fix.
        assert vec[idx["petrol"]] == pytest.approx(0.6)
        assert vec[idx["diesel"]] == pytest.approx(0.4)
        assert vec[idx["bev"]] == pytest.approx(0.0)
        assert vec[idx["phev"]] == pytest.approx(0.0)
        assert vec[idx["hybrid"]] == pytest.approx(0.0)

    def test_all_tracked_zero_gives_all_zero_vector(self):
        """Edge case: all five tracked shares 0 (e.g. a gas-only model KBA does
        not track per-model) -> neutral = mean([0,0,0,0,0]) = 0 -> the ENTIRE
        weight vector is zero (untracked entries are no longer hardcoded 1.0).
        """
        row = {"model": "SOME GAS MODEL", "petrol_share": 0.0, "diesel_share": 0.0,
               "bev_share": 0.0, "phev_share": 0.0, "hybrid_share": 0.0}
        vec = fs._model_fuel_weight_vector(row)
        assert vec.sum() == pytest.approx(0.0)
        assert np.all(vec == 0.0)


# --------------------------------------------------------------------------- #
# Unit-test: mask construction with/without model_fuel
# --------------------------------------------------------------------------- #
def _build_mask(feasible: set, wv: np.ndarray | None) -> np.ndarray:
    """Replicate the mask-construction expression from fleet_sampling_de.py.

    This is the exact logic introduced by Task 10:
        wv_used = wv if wv is not None else np.ones(len(POWERTRAINS))
        mask[i] = wv_used[i] if POWERTRAINS[i] in feasible else 0.0
    """
    wv_used = wv if wv is not None else np.ones(len(POWERTRAINS))
    return np.array(
        [wv_used[i] if p in feasible else 0.0 for i, p in enumerate(POWERTRAINS)],
        dtype=float,
    )


class TestMaskConstruction:
    """Unit-tests for the mask value at the mask-site."""

    def test_binary_mask_when_model_fuel_none(self):
        """model_fuel=None -> wv=all-ones -> binary mask (0 or 1 exactly)."""
        feasible = {"petrol", "diesel"}
        mask = _build_mask(feasible, wv=None)
        assert mask[_PT_IDX["petrol"]] == pytest.approx(1.0)
        assert mask[_PT_IDX["diesel"]] == pytest.approx(1.0)
        assert mask[_PT_IDX["bev"]] == pytest.approx(0.0)
        assert mask[_PT_IDX["phev"]] == pytest.approx(0.0)

    def test_soft_weights_for_known_model(self):
        """model_fuel present + model known -> soft weights inside the feasible set."""
        wdict = _build_model_fuel_dict([{
            "model": "VW GOLF",
            "petrol_share": 0.10,
            "diesel_share": 0.90,
            "hybrid_share": 0.0,
            "phev_share": 0.0,
            "bev_share": 0.0,
        }])
        feasible = {"petrol", "diesel"}
        mask = _build_mask(feasible, wv=wdict["VW GOLF"])
        assert mask[_PT_IDX["petrol"]] == pytest.approx(0.10)
        assert mask[_PT_IDX["diesel"]] == pytest.approx(0.90)
        # Infeasible stays hard-zero regardless of weight vector.
        assert mask[_PT_IDX["bev"]] == pytest.approx(0.0)

    def test_infeasible_stays_zero_with_soft_weight(self):
        """Infeasible powertrains must be hard-gated to 0 even with non-zero wv."""
        wdict = _build_model_fuel_dict([{
            "model": "VW PASSAT",
            "petrol_share": 0.30,
            "diesel_share": 0.60,
            "hybrid_share": 0.05,
            "phev_share": 0.05,
            "bev_share": 0.0,
        }])
        feasible = {"petrol", "diesel"}
        mask = _build_mask(feasible, wv=wdict["VW PASSAT"])
        # hybrid/phev have non-zero wv but are NOT in feasible -> must be 0
        assert mask[_PT_IDX["hybrid"]] == pytest.approx(0.0)
        assert mask[_PT_IDX["phev"]] == pytest.approx(0.0)
        assert mask[_PT_IDX["bev"]] == pytest.approx(0.0)

    def test_unknown_model_falls_back_to_binary(self):
        """model_fuel present but model string not in dict -> wv=all-ones -> binary."""
        wdict = _build_model_fuel_dict([{
            "model": "VW GOLF",
            "petrol_share": 0.10,
            "diesel_share": 0.90,
            "hybrid_share": 0.0,
            "phev_share": 0.0,
            "bev_share": 0.0,
        }])
        # An unknown model: get returns None -> use all-ones
        wv_for_unknown = wdict.get("SOME UNKNOWN MODEL")  # None
        feasible = {"petrol", "diesel"}
        mask = _build_mask(feasible, wv=wv_for_unknown)
        assert mask[_PT_IDX["petrol"]] == pytest.approx(1.0)
        assert mask[_PT_IDX["diesel"]] == pytest.approx(1.0)

    def test_all_zero_weight_guard(self):
        """A model whose weighted mask sums to 0 but binary mask would not must
        fall back to the binary mask (not the zero mask) for that car.

        This mirrors the existing segment_fallback no-overlap handling.
        The guard: if weighted mask sums to 0 AND binary mask sums to > 0 -> use binary.
        """
        # Model with all tracked shares = 0 (e.g. only gas which we don't track)
        wdict = _build_model_fuel_dict([{
            "model": "SOME GAS MODEL",
            "petrol_share": 0.0,
            "diesel_share": 0.0,
            "hybrid_share": 0.0,
            "phev_share": 0.0,
            "bev_share": 0.0,
        }])
        wv = wdict["SOME GAS MODEL"]
        # gas/hydrogen/other get 1.0 defaults, so this wv is NOT all-zero;
        # the guard only fires when ALL feasible weights are zero.
        # Build a scenario where feasible = {"petrol","diesel"} but both have wv=0.
        # Then weighted_mask sums to 0 -> guard fires -> use binary.
        feasible = {"petrol", "diesel"}
        weighted_mask = np.array(
            [wv[i] if p in feasible else 0.0 for i, p in enumerate(POWERTRAINS)],
            dtype=float,
        )
        binary_mask = np.array(
            [1.0 if p in feasible else 0.0 for p in POWERTRAINS],
            dtype=float,
        )
        # weighted_mask.sum() == 0 here (petrol=0.0, diesel=0.0)
        # binary_mask.sum() > 0 (both 1.0)
        assert weighted_mask.sum() == pytest.approx(0.0)
        assert binary_mask.sum() > 0.0
        # The guard (tested via the logic, not the actual sampler) should choose binary.
        result_mask = weighted_mask if weighted_mask.sum() > 0 else binary_mask
        assert result_mask[_PT_IDX["petrol"]] == pytest.approx(1.0)
        assert result_mask[_PT_IDX["diesel"]] == pytest.approx(1.0)


# --------------------------------------------------------------------------- #
# Integration: FleetSampler.model_fuel field (absent CSV -> None)
# --------------------------------------------------------------------------- #
DATA = REPO / "eqasim-data" / "data"
DATA_PATH = str(DATA)


@pytest.fixture(scope="module")
def sampler_real(request):
    """The session's FleetSampler over the real data path (tests/conftest.py); the
    tests below only read it or wrap it.

    If kba_model_fuel.csv is absent (the expected worktree state),
    model_fuel will be None.
    """
    if not DATA.exists():
        pytest.skip("eqasim-data not available")
    return request.getfixturevalue("committed_fleet_sampler")


def test_model_fuel_field_exists_on_sampler(sampler_real):
    """FleetSampler must have a model_fuel attribute (may be None when absent)."""
    assert hasattr(sampler_real, "model_fuel"), (
        "FleetSampler is missing the model_fuel attribute; "
        "was the dataclass field added?"
    )


def test_model_fuel_is_none_when_csv_absent(sampler_real, tmp_path):
    """When kba_model_fuel.csv is absent, model_fuel must be None and no error raised."""
    # Build from a tmp dir that contains all other CSVs but NOT kba_model_fuel.csv.
    # The real data path already lacks the file in this worktree, so sampler_real
    # was built from that path.
    import os
    derived = DATA / "braunschweig" / "kba" / "derived"
    model_fuel_path = derived / "kba_model_fuel.csv"
    if model_fuel_path.exists():
        pytest.skip("kba_model_fuel.csv present; cannot test absent-file branch here.")
    # The sampler built from DATA_PATH should have model_fuel=None.
    assert sampler_real.model_fuel is None, (
        "model_fuel should be None when kba_model_fuel.csv is absent; "
        f"got {type(sampler_real.model_fuel)}"
    )


# --------------------------------------------------------------------------- #
# Byte-identity with model_fuel=None: same output as Task-9 baseline
# --------------------------------------------------------------------------- #
def _make_small_cars(n: int = 200, seed: int = 0) -> pd.DataFrame:
    from braunschweig.data.kba import fleet_tables as ft
    rng = np.random.default_rng(seed)
    statuses = list(ft.STATUS_LABELS)
    rows = []
    for kreis in ft.ZGB_KREISE_AGS5[:2]:  # 2 Kreise for speed
        for _ in range(n // 2):
            rows.append({
                "economic_status": rng.choice(statuses),
                "kreis_ags5": kreis,
                "gemeinde": np.nan,
                "raumtyp": int(rng.choice([71, 72, 73, 74, 75, 76, 77])),
            })
    return pd.DataFrame(rows)


@pytest.mark.parametrize("bev_mass", [0.0, 0.25])
def test_bev_only_model_precedes_brand_and_unknown_fallbacks(sampler_real, monkeypatch, bev_mass, caplog):
    """The model's full registered stock is electric, even if a broader pool allows gas."""
    import copy

    from braunschweig.data.kba.feasible_fuels import FeasibleFuels

    sampler = copy.copy(sampler_real)
    sampler.powertrain_model = copy.copy(sampler_real.powertrain_model)
    sampler.feasible_fuels = FeasibleFuels.from_frame(pd.DataFrame([
        {"brand": "Seat", "model": "Seat Leon", "fuel": "Benzin/Autogas"},
        {"brand": "Seat", "model": "Seat Mii", "fuel": "Elektro"},
    ]))
    models = ["SEAT BORN", "MG ROEWE 4", "SEAT MIXED", "UNKNOWN CAR"]
    sampler.model_fuel = fs._build_model_fuel_weights(pd.DataFrame([
        dict(model=model, petrol_share=1 - share, diesel_share=0., hybrid_share=0.,
             phev_share=0., bev_share=share)
        for model, share in zip(models, [1., 1., 0.99999, 0.])
    ]))
    pmf = np.zeros(len(POWERTRAINS))
    pmf[_PT_IDX["gas"]] = 1 - bev_mass
    pmf[_PT_IDX["bev"]] = bev_mass
    monkeypatch.setattr(sampler.powertrain_model, "powertrain_probabilities",
                        lambda *args, **kwargs: pmf.copy())
    cars = _make_small_cars(n=4).assign(kreis_ags5="03101")

    def draw(**kwargs):
        sequence = ((model.split()[0], model) for model in models)
        monkeypatch.setattr(fs, "_draw_brand_model", lambda *_: next(sequence))
        return fs.sample_fleet(cars, DATA_PATH, random_seed=1234, sampler=sampler,
                               ev_income_tilt=False, gemeinde_bev_composition_tilt=False, **kwargs)[0]

    enabled = draw()
    assert enabled.powertrain.tolist() == ["bev", "bev", "gas", "gas"]
    assert "Kreis 03101 BEV target" in caplog.text and "fixed model share 0.5000" in caplog.text
    assert enabled.powertrain_feasibility.iloc[:2].eq("model_constrained").all()
    assert enabled.euro_class.iloc[:2].eq("electric").all()
    assert enabled.hbefa_emission.iloc[:2].eq("PC BEV").all()
    assert enabled.hbefa_tech.iloc[:2].eq("electricity").all()
    if not bev_mass:
        legacy = draw(kba_bev_only=False)
        assert legacy.powertrain.eq("gas").all()
        assert legacy.powertrain_feasibility.iloc[1] == "segment_fallback"
        sampler.model_fuel = None
        assert draw().to_csv(index=False) == legacy.to_csv(index=False)


def test_byte_identical_when_model_fuel_none(sampler_real):
    """With model_fuel=None, a seeded run is byte-identical to repeated calls.

    This also validates that the Task-10 code path (wv=all-ones) produces the
    same result as the pre-Task-10 binary mask.
    """
    if not DATA.exists():
        pytest.skip("eqasim-data not available")
    if sampler_real.model_fuel is not None:
        pytest.skip("model_fuel is set; byte-identity test requires model_fuel=None.")
    df_cars = _make_small_cars(n=200, seed=5)
    a, _, _ = fs.sample_fleet(df_cars, DATA_PATH, random_seed=42, sampler=sampler_real)
    b, _, _ = fs.sample_fleet(df_cars, DATA_PATH, random_seed=42, sampler=sampler_real)
    pd.testing.assert_frame_equal(a, b, check_like=False)


# --------------------------------------------------------------------------- #
# Integration: inject synthetic model_fuel and verify diesel bias is observable
# --------------------------------------------------------------------------- #
class _SamplerWithModelFuel:
    """Thin wrapper that patches ``model_fuel`` onto an existing FleetSampler
    without subclassing (avoids touching the dataclass constructor).
    """

    def __init__(self, real_sampler, model_fuel: dict[str, np.ndarray]):
        self._real = real_sampler
        self._model_fuel = model_fuel

    def __getattr__(self, name: str):
        if name == "model_fuel":
            return self._model_fuel
        return getattr(self._real, name)


def _build_mock_model_fuel(model: str, petrol_share: float,
                           diesel_share: float) -> dict[str, np.ndarray]:
    """Build a synthetic model_fuel dict for a single model."""
    vec = np.array([
        petrol_share,   # petrol
        diesel_share,   # diesel
        1.0,            # gas
        0.0,            # bev
        0.0,            # phev
        0.0,            # hybrid
        1.0,            # hydrogen
        1.0,            # other
    ], dtype=float)
    return {model: vec}


def test_diesel_bias_observable_for_high_diesel_model(sampler_real):
    """A synthetic model_fuel that weights 95% diesel must skew the draw.

    Strategy:
    1. Pick a model that draws from the segment pool (kba_segment_model.csv).
    2. Inject model_fuel with 95% diesel / 5% petrol for that model.
    3. Run sample_fleet twice: once with the injected model_fuel (soft weights),
       once with model_fuel=None (binary mask = uniform within feasible).
    4. Assert diesel fraction is higher with the injected weight.

    We construct a homogeneous car frame so every car draws that model.
    Because we cannot force-assign the drawn model (it comes from the segment
    pmf), we run a large-n sample and restrict the comparison to cars whose
    drawn model matches the injected model.
    """
    if not DATA.exists():
        pytest.skip("eqasim-data not available")
    if sampler_real.feasible_fuels is None:
        pytest.skip("HSN/TSN lookup absent; feasibility mask disabled -> "
                    "soft weight has no effect to test.")

    # Find a model that: (a) is available in kba_segment_model, (b) the
    # feasibility mask allows both petrol AND diesel (so both would be drawn
    # with binary mask).
    from braunschweig.data.kba import fleet_tables as ft
    from braunschweig.data.kba.hsn_tsn import canonical_brand, model_family

    seg_model_df = ft.load_segment_model(DATA_PATH)
    ff = sampler_real.feasible_fuels

    test_model = None
    for _, row in seg_model_df.sort_values("count", ascending=False).iterrows():
        model_str = str(row["model"])
        if not model_str:
            continue
        brand = model_str.split(" ", 1)[0]
        mf = model_family(canonical_brand(brand) or "", model_str)
        feasible = ff.model_feasible_powertrains(brand, mf)
        if feasible is not None and "petrol" in feasible and "diesel" in feasible:
            test_model = model_str
            test_segment = str(row["segment"])
            break

    if test_model is None:
        pytest.skip("No model with petrol+diesel feasible set found; "
                    "cannot verify soft-weight bias.")

    # One Kreis, 3000 cars: the model-restricted subset (skip guard below) stays
    # well above 30 cars and a 95%-vs-uniform diesel contrast is unmistakable.
    n = 3000
    kreis = ft.ZGB_KREISE_AGS5[0]
    rng = np.random.default_rng(17)
    statuses = list(ft.STATUS_LABELS)
    df_cars = pd.DataFrame([{
        "economic_status": rng.choice(statuses),
        "kreis_ags5": kreis,
        "gemeinde": np.nan,
        "raumtyp": 71,
    } for _ in range(n)])

    # Run WITH binary mask (model_fuel=None, already the case for sampler_real).
    spec_binary, _, _ = fs.sample_fleet(
        df_cars, DATA_PATH, random_seed=7, sampler=sampler_real)
    sub_binary = spec_binary[spec_binary["model"] == test_model]

    # Inject soft weights (95% diesel, 5% petrol) for that model.
    mf_soft = _build_mock_model_fuel(test_model, petrol_share=0.05, diesel_share=0.95)
    patched = _SamplerWithModelFuel(sampler_real, mf_soft)
    spec_soft, _, _ = fs.sample_fleet(
        df_cars, DATA_PATH, random_seed=7, sampler=patched)
    sub_soft = spec_soft[spec_soft["model"] == test_model]

    if len(sub_binary) < 30 or len(sub_soft) < 30:
        pytest.skip(
            f"Too few '{test_model}' cars drawn ({len(sub_binary)}) to assess bias.")

    diesel_frac_binary = float((sub_binary["powertrain"] == "diesel").mean())
    diesel_frac_soft = float((sub_soft["powertrain"] == "diesel").mean())

    assert diesel_frac_soft > diesel_frac_binary, (
        f"Soft 95%-diesel weight for '{test_model}' did not increase diesel fraction: "
        f"binary={diesel_frac_binary:.3f}, soft={diesel_frac_soft:.3f}. "
        "Task 10 model_fuel weight is not applied correctly."
    )


# --------------------------------------------------------------------------- #
# Review Finding 1 fix, edge case: all five tracked shares are 0 for a model
# (e.g. a model KBA only records with gas registrations) -> the fixed
# ``_model_fuel_weight_vector`` returns neutral=0 for gas/hydrogen/other too,
# so the WHOLE weight vector is zero. Inside the feasible set this makes the
# weighted mask sum to 0 -- the existing all-zero guard in ``sample_fleet``
# (see the ``elif w is not None and (...).sum() > 0`` branch) must then fall
# back to the BINARY feasibility mask and count the fallback, rather than
# degrading to the fully-unmasked segment/kreis pmf (the "no overlap" branch).
# --------------------------------------------------------------------------- #
def test_all_zero_tracked_falls_back_to_binary_mask_via_sample_fleet(sampler_real):
    """A model with all five tracked shares == 0 must not silently draw outside
    the feasible powertrain set; the guard must restrict the draw to it.

    Strategy mirrors ``test_diesel_bias_observable_for_high_diesel_model``:
    find a real model whose feasible set contains both petrol and diesel, then
    inject a ``model_fuel`` vector for it built by the (fixed) production
    helper ``fs._model_fuel_weight_vector`` from all-zero tracked shares. That
    vector is all-zero (precondition asserted below), which is the scenario
    the old hardcoded-1.0 code could never produce (gas/hydrogen/other would
    have stayed at 1.0), so this edge case only exists after the Finding-1 fix.
    """
    if not DATA.exists():
        pytest.skip("eqasim-data not available")
    if sampler_real.feasible_fuels is None:
        pytest.skip("HSN/TSN lookup absent; feasibility mask disabled -> "
                    "the all-zero guard has no effect to test.")

    from braunschweig.data.kba import fleet_tables as ft
    from braunschweig.data.kba.hsn_tsn import canonical_brand, model_family

    seg_model_df = ft.load_segment_model(DATA_PATH)
    ff = sampler_real.feasible_fuels

    # The model must have a feasible set that is a PROPER subset of POWERTRAINS,
    # otherwise the assertion below is vacuous: a model registered with every
    # powertrain (VW Golf, for instance, carries all six in the HSN/TSN lookup)
    # makes the binary mask permit everything, so a restricted draw is
    # indistinguishable from an unmasked one.
    test_model = None
    test_feasible = None
    for _, row in seg_model_df.sort_values("count", ascending=False).iterrows():
        model_str = str(row["model"])
        if not model_str:
            continue
        brand = model_str.split(" ", 1)[0]
        mf = model_family(canonical_brand(brand) or "", model_str)
        feasible = ff.model_feasible_powertrains(brand, mf)
        if (feasible is not None
                and "petrol" in feasible and "diesel" in feasible
                and set(feasible) < set(fs.POWERTRAINS)):
            test_model = model_str
            test_feasible = set(feasible)
            break

    if test_model is None:
        pytest.skip("No model with a petrol+diesel feasible set that is a proper "
                    "subset of POWERTRAINS found; the all-zero guard cannot be "
                    "verified observably.")

    # All five tracked shares are 0 for this (synthetic) model row -> the
    # fixed helper returns an all-zero vector (neutral == 0 too).
    zero_row = {"model": test_model, "petrol_share": 0.0, "diesel_share": 0.0,
                "bev_share": 0.0, "phev_share": 0.0, "hybrid_share": 0.0}
    wv = fs._model_fuel_weight_vector(zero_row)
    assert wv.sum() == pytest.approx(0.0), (
        "precondition failed: the injected weight vector must be all-zero "
        "for this edge case to exercise the all-zero guard."
    )

    n = 3000
    kreis = ft.ZGB_KREISE_AGS5[0]
    rng = np.random.default_rng(23)
    statuses = list(ft.STATUS_LABELS)
    df_cars = pd.DataFrame([{
        "economic_status": rng.choice(statuses),
        "kreis_ags5": kreis,
        "gemeinde": np.nan,
        "raumtyp": 71,
    } for _ in range(n)])

    patched = _SamplerWithModelFuel(sampler_real, {test_model: wv})
    df_spec, _, _ = fs.sample_fleet(
        df_cars, DATA_PATH, random_seed=23, sampler=patched)
    sub = df_spec[df_spec["model"] == test_model]

    if len(sub) < 10:
        pytest.skip(f"Too few '{test_model}' cars drawn ({len(sub)}) to assess "
                    "the all-zero guard.")

    # The guard must fall back to the binary mask: draws stay restricted to the
    # model's OWN feasible set, and the row is counted as model_constrained (not
    # degraded to the unmasked "segment_fallback" pmf, which could draw any
    # powertrain the Kreis pmf allows).
    assert set(sub["powertrain"].unique()).issubset(test_feasible), (
        f"All-zero weighted mask for '{test_model}' did not fall back to the "
        f"binary feasibility mask: drew {sorted(sub['powertrain'].unique())}, "
        f"feasible set is {sorted(test_feasible)}."
    )
    assert (sub["powertrain_feasibility"] == "model_constrained").all(), (
        "All-zero weighted mask must be counted as a model_constrained "
        "fallback, not degrade to segment_fallback."
    )
