from pathlib import Path

import numpy as np
import pytest

from braunschweig.data.census.population import DEFAULT_DESTATIS_POPULATION_PATH
from braunschweig.popsim import income_kreis_control as kic
from braunschweig.data.mid.income_by_size import INCOME_BRACKET_CATEGORIES


def test_bracket_expected_eur_shape_and_values():
    e_b = kic.bracket_expected_eur()
    assert e_b.shape == (len(INCOME_BRACKET_CATEGORIES),)
    # under_500 floored at INCOME_MIN_EUR=100 -> (100+500)/2 = 300
    assert e_b[0] == pytest.approx(300.0)
    # 2000_3000 -> (2000+3000)/2 = 2500 (look up by name, robust to bracket reorder)
    assert e_b[INCOME_BRACKET_CATEGORIES.index("2000_3000")] == pytest.approx(2500.0)
    # open top: exponential fallback -> 7000*(1+0.4) = 9800
    e_exp = kic.bracket_expected_eur(open_top_pareto=False)
    assert e_exp[-1] == pytest.approx(9800.0)
    # open top: Pareto (default) -> truncated-Pareto mean on [7000, 18000], alpha=3
    assert e_b[-1] == pytest.approx(9469.0, abs=2.0)
    # strictly increasing
    assert np.all(np.diff(e_b) > 0)


def test_build_class_midpoint_eur_matches_attributes():
    table = kic.build_class_midpoint_eur()
    assert table["under_500"] == pytest.approx(250.0)
    assert table["over_7000"] == pytest.approx(8000.0)
    assert table["5000_5600"] == pytest.approx(5300.0)


def test_income_class_from_eur_is_monotone():
    table = kic.build_class_midpoint_eur()
    labels = kic.income_class_from_eur(np.array([100.0, 5400.0, 9000.0]), table)
    assert labels[0] == "under_500"
    assert labels[1] == "5000_5600"
    assert labels[2] == "over_7000"


def test_build_kreis_income_targets_mean_one_and_hhsize_correction():
    import pandas as pd
    inkar = pd.DataFrame({"ars5": ["03102", "03103"], "scale": [0.882, 1.091]})
    # UNEQUAL hh_count so the normalization is genuinely household-count-WEIGHTED
    # (equal weights would let an unweighted mean pass and hide the weighting bug).
    stats = pd.DataFrame({
        "ars5": ["03102", "03103"],
        "hh_count": [100.0, 300.0],
        "mean_size": [1.8, 2.1],
    })
    rf = kic.build_kreis_income_targets(inkar, stats, ["03102", "03103"], hhsize_correct=True)
    # household-count-WEIGHTED mean of rf == 1.0 (by construction)
    weighted = (rf["03102"] * 100.0 + rf["03103"] * 300.0) / 400.0
    assert weighted == pytest.approx(1.0)
    # the UNweighted mean is NOT 1.0 -> proves the weighting is actually applied
    assert (rf["03102"] + rf["03103"]) / 2 != pytest.approx(1.0)
    # Wolfsburg richer per-EW AND larger HH -> rf > Salzgitter
    assert rf["03103"] > rf["03102"]


def test_build_kreis_income_targets_degenerate_scale_falls_back_to_one():
    import pandas as pd
    inkar = pd.DataFrame({"ars5": ["03102", "03103"], "scale": [-1.0, -1.0]})
    stats = pd.DataFrame({"ars5": ["03102", "03103"], "hh_count": [100.0, 100.0],
                          "mean_size": [1.8, 2.1]})
    rf = kic.build_kreis_income_targets(inkar, stats, ["03102", "03103"])
    assert rf["03102"] == pytest.approx(1.0)
    assert rf["03103"] == pytest.approx(1.0)


def test_build_kreis_income_targets_single_kreis_is_noop():
    import pandas as pd
    inkar = pd.DataFrame({"ars5": ["03101"], "scale": [1.003]})
    stats = pd.DataFrame({"ars5": ["03101"], "hh_count": [100.0], "mean_size": [2.0]})
    rf = kic.build_kreis_income_targets(inkar, stats, ["03101"])
    assert rf["03101"] == pytest.approx(1.0)


def test_build_kreis_income_targets_hhsize_off_uses_per_ew():
    import pandas as pd
    inkar = pd.DataFrame({"ars5": ["03102", "03103"], "scale": [0.882, 1.091]})
    stats = pd.DataFrame({"ars5": ["03102", "03103"], "hh_count": [100.0, 100.0],
                          "mean_size": [1.8, 2.1]})
    rf = kic.build_kreis_income_targets(inkar, stats, ["03102", "03103"], hhsize_correct=False)
    # per-EW only: rf proportional to scale, mean-1
    assert rf["03103"] / rf["03102"] == pytest.approx(1.091 / 0.882)


# --- Fallback transparency of the per-Kreis target lookups (CLAUDE.md "no silent
# fallbacks"). build_kreis_income_targets keys three lookups by Kreis: the INKAR scale,
# the mean household size and the household count. A Kreis missing from one of them is
# filled with 1.0; these tests pin that the PRIMARY path is logged as such and that every
# fill is counted, named and warned, while the returned factors stay unchanged.


def _two_kreis_stats():
    import pandas as pd
    return pd.DataFrame({"ars5": ["03102", "03103"], "hh_count": [100.0, 300.0],
                         "mean_size": [1.8, 2.1]})


def _warnings_of(caplog):
    import logging
    return [r for r in caplog.records
            if r.name == kic.logger.name and r.levelno >= logging.WARNING]


def test_build_kreis_income_targets_logs_full_primary_coverage(caplog):
    import logging
    import pandas as pd
    caplog.set_level(logging.INFO, logger=kic.logger.name)
    inkar = pd.DataFrame({"ars5": ["03102", "03103"], "scale": [0.882, 1.091]})
    kic.build_kreis_income_targets(inkar, _two_kreis_stats(), ["03102", "03103"])
    infos = [r.getMessage() for r in caplog.records
             if r.name == kic.logger.name and r.levelno == logging.INFO]
    assert any("INKAR scale primary 2/2" in m and "fallback 0" in m for m in infos), infos
    assert _warnings_of(caplog) == []


def test_build_kreis_income_targets_missing_inkar_kreis_warns_with_rate_and_name(caplog):
    import logging
    import pandas as pd
    caplog.set_level(logging.INFO, logger=kic.logger.name)
    inkar = pd.DataFrame({"ars5": ["03102"], "scale": [0.882]})
    rf = kic.build_kreis_income_targets(inkar, _two_kreis_stats(), ["03102", "03103"])
    messages = [r.getMessage() for r in _warnings_of(caplog)]
    assert len(messages) == 1, messages
    assert "INKAR scale" in messages[0]
    assert "primary 1/2 (50.0%)" in messages[0]
    assert "fallback 1 (50.0%)" in messages[0]
    assert "03103" in messages[0]
    # Behaviour is unchanged: the missing Kreis still enters with scale 1.0.
    raw = {"03102": 0.882 * 1.8, "03103": 1.0 * 2.1}
    wmean = (raw["03102"] * 100.0 + raw["03103"] * 300.0) / 400.0
    assert rf["03102"] == pytest.approx(raw["03102"] / wmean)
    assert rf["03103"] == pytest.approx(raw["03103"] / wmean)


def test_build_kreis_income_targets_all_kreise_missing_says_relativity_not_applied(caplog):
    import logging
    import pandas as pd
    caplog.set_level(logging.INFO, logger=kic.logger.name)
    # Key-format mismatch (leading zero lost): every lookup misses.
    inkar = pd.DataFrame({"ars5": ["3102", "3103"], "scale": [0.882, 1.091]})
    kic.build_kreis_income_targets(inkar, _two_kreis_stats(), ["03102", "03103"])
    messages = [r.getMessage() for r in _warnings_of(caplog)]
    assert len(messages) == 1, messages
    assert "fallback 2 (100.0%)" in messages[0]
    assert "INKAR between-Kreis relativity is NOT applied" in messages[0]


def test_build_kreis_income_targets_missing_kreis_stats_warn_per_lookup(caplog):
    import logging
    import pandas as pd
    caplog.set_level(logging.INFO, logger=kic.logger.name)
    inkar = pd.DataFrame({"ars5": ["03102", "03103"], "scale": [0.882, 1.091]})
    stats = pd.DataFrame({"ars5": ["03102"], "hh_count": [100.0], "mean_size": [1.8]})
    kic.build_kreis_income_targets(inkar, stats, ["03102", "03103"], hhsize_correct=True)
    messages = [r.getMessage() for r in _warnings_of(caplog)]
    assert any("mean household size" in m and "03103" in m for m in messages), messages
    assert any("household count" in m and "03103" in m for m in messages), messages
    assert not any("INKAR scale" in m for m in messages), messages


def test_build_kreis_income_targets_unused_mean_size_is_not_reported(caplog):
    import logging
    import pandas as pd
    caplog.set_level(logging.INFO, logger=kic.logger.name)
    inkar = pd.DataFrame({"ars5": ["03102", "03103"], "scale": [0.882, 1.091]})
    stats = pd.DataFrame({"ars5": ["03102"], "hh_count": [100.0], "mean_size": [1.8]})
    kic.build_kreis_income_targets(inkar, stats, ["03102", "03103"], hhsize_correct=False)
    messages = [r.getMessage() for r in _warnings_of(caplog)]
    # Without the household-size correction the mean size is not read, so only the
    # household-count fill (it still weights the normalisation) is reported.
    assert any("household count" in m and "03103" in m for m in messages), messages
    assert not any("mean household size" in m for m in messages), messages


_REPO = Path(__file__).resolve().parents[1]
_DATA = _REPO / "eqasim-data" / "data"
_INKAR_FILE = _DATA / "braunschweig" / "E_Haushaltseinkommen.xls"
_POPULATION_FILE = _DATA / DEFAULT_DESTATIS_POPULATION_PATH
_needs_inkar_household_income = pytest.mark.skipif(
    not (_INKAR_FILE.is_file() and _POPULATION_FILE.is_file()),
    reason="requires local INKAR household income and DESTATIS 12411-0018 population",
)


@_needs_inkar_household_income
def test_build_kreis_income_targets_production_keys_take_the_primary_path(caplog):
    """Primary-path check on the REAL key producers of both sides of the join.

    The placement path builds its scope from the cell ARS with derive_geo_kreis_from_ars;
    the INKAR stage reader builds the lookup keys from the INKAR Kennziffer. For every
    Kreis of the canonical config both must meet, including an ARS that lost its leading
    zero in an integer column. A key-format drift on either side would turn this into a
    100 % fallback that the returned factors alone would not reveal.
    """
    import logging
    import pandas as pd
    import yaml
    from braunschweig.data.inkar.household_income import _load
    from braunschweig.popsim.stage.cell_attributes import derive_geo_kreis_from_ars

    base = yaml.safe_load((_REPO / "configs" / "base_bs.yml").read_text(encoding="utf-8"))
    kreise = [str(k) for k in base["config"]["braunschweig.political_prefix"]]
    assert len(kreise) == 8, kreise
    inkar, _year, _de_mean = _load(str(_INKAR_FILE), "latest", str(_POPULATION_FILE))
    # Alternate string and integer cell ARS so both spellings are exercised.
    cell_ars = pd.Series([k + "0001001" if i % 2 else int(k + "0001001")
                          for i, k in enumerate(kreise)], dtype=object)
    scope = sorted(derive_geo_kreis_from_ars(cell_ars).unique())
    stats = pd.DataFrame({"ars5": kreise, "hh_count": [100.0] * len(kreise),
                          "mean_size": [2.0] * len(kreise)})
    caplog.set_level(logging.INFO, logger=kic.logger.name)
    kic.build_kreis_income_targets(inkar, stats, scope)
    assert scope == sorted(kreise)
    assert _warnings_of(caplog) == []
    infos = [r.getMessage() for r in caplog.records
             if r.name == kic.logger.name and r.levelno == logging.INFO]
    assert any("INKAR scale primary 8/8 (100.0%), fallback 0 (0.0%)" in m for m in infos), infos


def _toy_income_tables():
    # 10-bracket toy NDS-only tables (raumtyp tables empty -> NDS base used).
    import pandas as pd
    from braunschweig.data.mid.income_by_size import INCOME_BRACKET_CATEGORIES
    brackets = list(INCOME_BRACKET_CATEGORIES)
    def size_rows(size, weights):
        return [{"region": "niedersachsen", "hh_size": size, "income_bracket": b,
                 "share_pct": w, "base_weighted": 100.0} for b, w in zip(brackets, weights)]
    def status_rows(status, weights):
        return [{"region": "niedersachsen", "status": status, "income_bracket": b,
                 "share_pct": w, "base_weighted": 100.0} for b, w in zip(brackets, weights)]
    low = [40, 25, 15, 8, 6, 3, 1, 1, 1, 0]
    high = [2, 3, 5, 8, 15, 22, 20, 12, 7, 6]
    size_bl = pd.DataFrame(size_rows("1", low) + size_rows("2", high))
    status_bl = pd.DataFrame(status_rows("very_low", low) + status_rows("very_high", high))
    empty_size = pd.DataFrame(columns=["region", "hh_size", "income_bracket", "share_pct", "base_weighted"])
    empty_status = pd.DataFrame(columns=["region", "status", "income_bracket", "share_pct", "base_weighted"])
    return {"size_bl": size_bl, "size_rt": empty_size,
            "status_bl": status_bl, "status_rt": empty_status}


def test_household_base_pmf_matrix_combined_rows_sum_to_one():
    import pandas as pd
    tables = _toy_income_tables()
    hh = pd.DataFrame({
        "household_id": [1, 2],
        "household_size": ["1", "2"],
        "economic_status": ["very_low", "very_high"],
        "RegioStaR7": [73, 73],
    })
    mat, diag = kic.household_base_pmf_matrix(hh, tables, method="combined")
    assert mat.shape == (2, 10)
    assert np.allclose(mat.sum(axis=1), 1.0)
    # very_low+size1 household leans low; very_high+size2 leans high
    assert mat[0, :3].sum() > mat[0, 7:].sum()
    assert mat[1, 7:].sum() > mat[1, :3].sum()
    assert diag["fallback_rate"] == 0.0


def test_household_base_pmf_matrix_size_only_method():
    import pandas as pd
    tables = _toy_income_tables()
    hh = pd.DataFrame({
        "household_id": [1],
        "household_size": ["1"],
        "economic_status": ["very_high"],  # ignored in size_only
        "RegioStaR7": [73],
    })
    mat, diag = kic.household_base_pmf_matrix(hh, tables, method="size_only")
    assert np.allclose(mat.sum(axis=1), 1.0)
    # size_only uses the size-1 (low) distribution regardless of status
    assert mat[0, :3].sum() > mat[0, 7:].sum()


def test_household_base_pmf_matrix_missing_size_falls_back_uniform():
    import pandas as pd
    tables = _toy_income_tables()
    hh = pd.DataFrame({
        "household_id": [1],
        "household_size": ["4"],  # absent from toy size table -> uniform fallback
        "economic_status": ["very_low"],
        "RegioStaR7": [73],
    })
    mat, diag = kic.household_base_pmf_matrix(hh, tables, method="combined")
    assert np.allclose(mat.sum(axis=1), 1.0)
    assert np.allclose(mat[0], 1.0 / 10)
    assert diag["fallback_rate"] == 1.0


def test_household_base_pmf_fallback_rate_is_per_household_not_per_cell():
    # Many households share ONE missing cell -> the rate must reflect the household
    # share (here 100%), not the unique-cell count (which caching would make ~tiny).
    import pandas as pd
    tables = _toy_income_tables()
    hh = pd.DataFrame({
        "household_id": list(range(10)),
        "household_size": ["4"] * 10,  # all share the same missing size cell
        "economic_status": ["very_low"] * 10,
        "RegioStaR7": [73] * 10,
    })
    mat, diag = kic.household_base_pmf_matrix(hh, tables, method="combined")
    assert diag["fallback_count"] == 10  # per household, not 1 (per unique cell)
    assert diag["fallback_rate"] == 1.0


def test_solve_kreis_lambda_recovers_target_mean():
    e_b = kic.bracket_expected_eur()
    rng = np.random.RandomState(0)
    pmf = rng.dirichlet(np.ones(10), size=200)  # 200 households
    base = float((kic.tilt_pmf_rows(pmf, e_b, 0.0) * e_b[None, :]).sum(axis=1).mean())
    target = base * 1.08  # ask for +8%
    lam, clamped = kic.solve_kreis_lambda(pmf, e_b, target)
    realized = float((kic.tilt_pmf_rows(pmf, e_b, lam) * e_b[None, :]).sum(axis=1).mean())
    assert not clamped
    assert realized == pytest.approx(target, rel=1e-4)


def test_solve_kreis_lambda_lower_target_gives_negative_lambda():
    e_b = kic.bracket_expected_eur()
    rng = np.random.RandomState(1)
    pmf = rng.dirichlet(np.ones(10), size=200)
    base = float((kic.tilt_pmf_rows(pmf, e_b, 0.0) * e_b[None, :]).sum(axis=1).mean())
    lam, _ = kic.solve_kreis_lambda(pmf, e_b, base * 0.9)
    assert lam < 0


def test_solve_kreis_lambda_unreachable_target_clamps():
    e_b = kic.bracket_expected_eur()
    pmf = np.tile(np.eye(10)[0], (5, 1))  # all mass on lowest bracket
    lam, clamped = kic.solve_kreis_lambda(pmf, e_b, e_b.max() * 2)  # impossible
    assert clamped


def test_tilt_pmf_rows_preserves_rows_sum_to_one():
    e_b = kic.bracket_expected_eur()
    pmf = np.random.RandomState(2).dirichlet(np.ones(10), size=10)
    tilted = kic.tilt_pmf_rows(pmf, e_b, 0.0005)
    assert np.allclose(tilted.sum(axis=1), 1.0)


def test_tilt_pmf_rows_lambda_zero_is_identity():
    e_b = kic.bracket_expected_eur()
    pmf = np.random.RandomState(3).dirichlet(np.ones(10), size=10)
    tilted = kic.tilt_pmf_rows(pmf, e_b, 0.0)
    assert np.allclose(tilted, pmf)


def test_draw_brackets_inverse_cdf_deterministic():
    pmf = np.tile(np.eye(10)[3], (4, 1))  # all mass -> bracket index 3
    idx = kic.draw_brackets(pmf, np.array([0.1, 0.5, 0.9, 0.999]))
    assert (idx == 3).all()


def test_draw_income_within_bracket_bounds():
    rng = np.random.RandomState(0)
    # closed bracket 2000_3000 (index 4) and open top (index 9) and under_500 (index 0)
    idx = np.array([4, 9, 0])
    eur = kic.draw_income_within_bracket(idx, rng)
    assert 2000.0 <= eur[0] < 3000.0
    assert eur[1] >= 7000.0 and eur[1] <= kic.INCOME_OPEN_TOP_MAX_EUR
    assert eur[2] >= kic.INCOME_MIN_EUR  # under_500 floored at 100


def test_draw_brackets_respects_distribution():
    rng = np.random.RandomState(1)
    pmf = np.tile(np.array([0.5, 0, 0, 0, 0, 0, 0, 0, 0, 0.5]), (2000, 1))
    idx = kic.draw_brackets(pmf, rng.random_sample(2000))
    frac_low = (idx == 0).mean()
    assert 0.45 < frac_low < 0.55  # ~50/50 between bracket 0 and 9
    assert set(np.unique(idx)).issubset({0, 9})


def _persons_two_kreise(n_per=400):
    import pandas as pd
    rng = np.random.RandomState(7)
    rows = []
    hid = 0
    for kreis, status_mix in [("03102", 0.7), ("03103", 0.3)]:  # SZ poorer status mix
        for _ in range(n_per):
            hid += 1
            status = "very_low" if rng.random() < status_mix else "very_high"
            size = "1" if status == "very_low" else "2"
            rows.append({"household_id": hid, "departement_id": kreis,
                         "household_size": size, "economic_status": status,
                         "RegioStaR7": 73, "household_income_eur": 2500.0,
                         "household_income": "2000_2600", "high_income": False})
    return pd.DataFrame(rows)


def test_apply_off_path_is_byte_identical():
    import pandas as pd
    df = _persons_two_kreise()
    out, diag = kic.apply_kreis_income_control(
        df, inkar_df=pd.DataFrame(), kreis_stats_df=pd.DataFrame(),
        income_tables={}, enabled=False, random_seed=1234)
    pd.testing.assert_frame_equal(out, df, check_exact=True)
    assert diag == {}


def test_apply_on_path_reshapes_and_hits_targets():
    import pandas as pd
    df = _persons_two_kreise()
    tables = _toy_income_tables()
    inkar = pd.DataFrame({"ars5": ["03102", "03103"], "scale": [0.882, 1.091]})
    stats = pd.DataFrame({"ars5": ["03102", "03103"], "hh_count": [400.0, 400.0],
                          "mean_size": [1.8, 2.1]})
    out, diag = kic.apply_kreis_income_control(
        df, inkar_df=inkar, kreis_stats_df=stats, income_tables=tables,
        enabled=True, method="combined", random_seed=1234)
    sz = out.loc[out.departement_id == "03102", "household_income_eur"].mean()
    wob = out.loc[out.departement_id == "03103", "household_income_eur"].mean()
    # Salzgitter mean below Wolfsburg (between-Kreis relativity imposed)
    assert sz < wob
    # economic_status untouched
    pd.testing.assert_series_equal(out["economic_status"], df["economic_status"])
    # label + high_income re-derived from EUR (consistent with the value)
    assert (out["high_income"] == (out["household_income_eur"] >= 5000.0)).all()
    # per-Kreis realized mean tracks the target factor
    assert diag["kreis_realized_mean"]["03102"] < diag["kreis_realized_mean"]["03103"]
    assert "03102" in diag["kreis_lambda"]


def test_apply_on_path_income_is_per_household_consistent():
    import pandas as pd
    # All persons in a household must share the same drawn household_income_eur.
    rows = [
        {"household_id": 1, "departement_id": "03102", "household_size": "2",
         "economic_status": "very_low", "RegioStaR7": 73,
         "household_income_eur": 2500.0, "household_income": "2000_2600", "high_income": False},
        {"household_id": 1, "departement_id": "03102", "household_size": "2",
         "economic_status": "very_low", "RegioStaR7": 73,
         "household_income_eur": 2500.0, "household_income": "2000_2600", "high_income": False},
        {"household_id": 2, "departement_id": "03103", "household_size": "1",
         "economic_status": "very_high", "RegioStaR7": 73,
         "household_income_eur": 2500.0, "household_income": "2000_2600", "high_income": False},
    ]
    df = pd.DataFrame(rows)
    tables = _toy_income_tables()
    inkar = pd.DataFrame({"ars5": ["03102", "03103"], "scale": [0.882, 1.091]})
    stats = pd.DataFrame({"ars5": ["03102", "03103"], "hh_count": [1.0, 1.0],
                          "mean_size": [2.0, 1.0]})
    out, _ = kic.apply_kreis_income_control(
        df, inkar_df=inkar, kreis_stats_df=stats, income_tables=tables,
        enabled=True, random_seed=1234)
    hh1 = out.loc[out.household_id == 1, "household_income_eur"].unique()
    assert len(hh1) == 1  # both persons in HH 1 share one income


def test_truncated_pareto_mean_matches_analytic():
    # alpha=3 on [7000, 18000] -> ~9469
    m = kic._truncated_pareto_mean(7000.0, 18000.0, 3.0)
    assert m == pytest.approx(9469.0, abs=2.0)


def test_draw_open_top_pareto_consistency_with_e_b():
    # The realized open-top draw mean must match e_b[open] (calibration support point).
    rng = np.random.RandomState(0)
    idx = np.full(20000, len(kic.bracket_expected_eur()) - 1)  # all open-top
    draws = kic.draw_income_within_bracket(idx, rng, open_top_pareto=True, pareto_alpha=3.0)
    assert draws.min() >= 7000.0 and draws.max() <= kic.INCOME_OPEN_TOP_MAX_EUR
    e_b = kic.bracket_expected_eur(open_top_pareto=True, pareto_alpha=3.0)
    assert draws.mean() == pytest.approx(e_b[-1], rel=0.03)


def test_draw_open_top_exponential_fallback_still_works():
    rng = np.random.RandomState(1)
    idx = np.array([9, 9, 9])  # open-top index
    draws = kic.draw_income_within_bracket(idx, rng, open_top_pareto=False)
    assert (draws >= 7000.0).all() and (draws <= kic.INCOME_OPEN_TOP_MAX_EUR).all()


def test_add_per_capita_income():
    import pandas as pd
    df = pd.DataFrame({
        "household_id": [1, 1, 2],
        "household_income_eur": [3000.0, 3000.0, 5000.0],
        "household_size": [2, 2, 1],
    })
    out = kic.add_per_capita_income(df)
    pc = out["household_income_per_capita_eur"].to_numpy()
    assert pc[0] == 1500.0 and pc[1] == 1500.0  # 3000 / 2
    assert pc[2] == 5000.0                        # 5000 / 1
    # per-household column untouched
    assert (out["household_income_eur"] == df["household_income_eur"]).all()


def test_add_per_capita_income_handles_nan_and_zero_size():
    import numpy as np
    import pandas as pd
    df = pd.DataFrame({
        "household_income_eur": [np.nan, 4000.0],
        "household_size": [2, 0],  # zero size floored to 1
    })
    out = kic.add_per_capita_income(df)
    pc = out["household_income_per_capita_eur"].to_numpy()
    assert np.isnan(pc[0])   # NaN income -> NaN per-capita
    assert pc[1] == 4000.0   # size 0 floored to 1


def test_apply_on_path_logs_pmf_rate_as_primary(caplog):
    import logging

    import pandas as pd
    df = _persons_two_kreise()
    inkar = pd.DataFrame({"ars5": ["03102", "03103"], "scale": [0.882, 1.091]})
    stats = pd.DataFrame({"ars5": ["03102", "03103"], "hh_count": [400.0, 400.0],
                          "mean_size": [1.8, 2.1]})
    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.income_kreis_control"):
        _out, diag = kic.apply_kreis_income_control(
            df, inkar_df=inkar, kreis_stats_df=stats, income_tables=_toy_income_tables(),
            enabled=True, method="combined", random_seed=1234)
    assert diag["pmf_fallback_rate"] == 0.0
    lines = [r for r in caplog.records
             if r.getMessage().startswith("[income_kreis_control.pmf] primary ")]
    assert len(lines) == 1 and lines[0].levelno == logging.INFO


def test_household_base_pmf_matrix_reports_only_its_own_income_table_cells(caplog):
    """The popsim path reports the MiD income-table tallies itself: a count left by
    an earlier caller (here a missing-raumtyp lookup) must not leak into its line."""
    import logging

    import pandas as pd

    from braunschweig.data.mid import income_by_size as ibs
    from braunschweig.data.mid import income_by_status as ibst

    tables = _toy_income_tables()
    # Raumtyp rows for the households' region (RegioStaR7 73) so the build takes the
    # tilted PRIMARY path instead of the untilted NDS base.
    region = ibs.RS7_TO_RAUMTYP_KEY[73]
    for key, col, cats in (("size_rt", "hh_size", ("1", "2")),
                           ("status_rt", "status", ("very_low", "very_high"))):
        bl = tables[key.replace("_rt", "_bl")]
        rt = bl[bl[col].isin(cats)].copy()
        rt["region"] = region
        tables[key] = rt.reset_index(drop=True)
    ibs.income_bracket_probabilities(tables["size_bl"], tables["size_rt"], "1", None)
    ibst.income_bracket_probabilities_by_status(
        tables["status_bl"], tables["status_rt"], "very_low", None)
    hh = pd.DataFrame({
        "household_id": [1, 2],
        "household_size": ["1", "2"],
        "economic_status": ["very_low", "very_high"],
        "RegioStaR7": [73, 73],
    })
    with caplog.at_level(logging.INFO, logger="braunschweig.data.mid"):
        kic.household_base_pmf_matrix(hh, tables, method="combined")
    size_lines = [r.getMessage() for r in caplog.records
                  if r.getMessage().startswith("income_by_size: primary")]
    status_lines = [r.getMessage() for r in caplog.records
                    if r.getMessage().startswith("income_by_status: primary")]
    assert len(size_lines) == 1 and len(status_lines) == 1
    # Both resets drop the seeded counts; the lines cover only this build.
    assert "raumtyp_missing" not in size_lines[0]
    assert "raumtyp_missing" not in status_lines[0]
    # Two unique (size, status, raumtyp) cells, both on the tilted primary path.
    assert size_lines[0].startswith("income_by_size: primary 2/2 (100.0%)")
    assert status_lines[0].startswith("income_by_status: primary ")
    assert "(100.0%)" in status_lines[0].split(",")[0]
    levels = {r.levelno for r in caplog.records
              if r.getMessage().startswith(("income_by_size: primary",
                                            "income_by_status: primary"))}
    assert levels == {logging.INFO}
