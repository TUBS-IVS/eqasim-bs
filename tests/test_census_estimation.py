"""Annual preparation is opt-in. Test the files the existing stage actually reads."""

import json

import numpy as np
import pandas as pd
import pytest
import yaml

from braunschweig.data.census import estimation as annual
from braunschweig.popsim import mid, minor_child_targets as children
from braunschweig.popsim.stage.config_keys import KEY_WORK_DIR


def test_private_grid_keeps_private_teen_bands_and_does_not_change_default_run(tmp_path):
    ids = ["CRS3035RES100mN3238000E4355000", "CRS3035RES100mN3238100E4355000"]
    parent = "CRS3035RES1000mN3238000E4355000"
    town = "031010000000"
    fields = {annual.CELL: ids, annual.ARS: town, annual.PARENT: parent, "year": 2025,
              "has_reference_2022": [True, False], "RegioStaR7": [72, 72],
              "POP_TOTAL_100m_adj": [3., 1.], "private_estimate": [2., 1.],
              "outside_estimate": [1., 0.], "M_AGE_15_17_agg": [2., 0.]}
    fields.update({f"private_{sex}_AGE_{age}": 0. for sex in "MF" for age in range(101)})
    fields["private_M_AGE_16"] = [1., 0.]
    fields["private_F_AGE_40"] = [1., 1.]
    squares = pd.DataFrame({name: [0.] for name in children.SQUARE_COLUMNS})
    squares[annual.PARENT] = parent
    squares[children.LONE_PARENT_SOURCES[0]] = 1.
    units = pd.DataFrame(dict(ars=[town], parent=[parent], households=[2.]), index=["pool"])
    units = units.assign(hh_2=1., hh_3=0., hh_4=0., hh_5=0., hh_6plus=0.,
                         size_6plus_members=0., private_estimate=3., adults=2.)
    keys = pd.DataFrame(dict(cell_id=ids, control_id="pool", parent=parent, ars=town,
                             resolution="1km_within_ars"))
    tables = {"cells_100m": pd.DataFrame(fields), "cells_1km": squares, "control_keys": keys,
              "household_controls": units,
              "with_minors_soft": pd.DataFrame(dict(with_minors_by_size=[1.]), index=units.index)}
    checks = {}
    for name, table in tables.items():
        path = tmp_path / (name + ".parquet")
        table.to_parquet(path)
        checks[path.name] = annual.digest(path)
    manifest = dict(method="district_calibration", year=2025, reference_date="2025-12-31",
                    conflicts=dict(unresolved_cells=0, unassigned_ars=[]), outputs_sha256=checks,
                    family_warnings=0, population=dict(private_estimate=3, outside_estimate=1, households=2))
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    base = {"config": {annual.KEY_METHOD: "popsim_mid", annual.KEY_KREISE: ["03101"],
                       annual.KEY_FAMILY_CONTROLS: "minor_child_1km", KEY_WORK_DIR: "original"}}
    output = tmp_path / "annual"
    reference = tmp_path / "census.parquet"
    columns = set(annual.HOME_SIGNAL_COLUMNS)
    historical = pd.DataFrame({key: [1.] for key in columns})
    historical[annual.CELL] = ids[:1]
    historical.to_parquet(reference, index=False)
    report = annual.prepare(tmp_path, output, 2025, base, reference)
    assert report["cells_without_reference"] == 1
    assert set(report["missing_optional_income_columns"]) == set(annual.tilt_extra_load_columns(True, []))
    restored = pd.read_parquet(output / "private_100m.parquet")
    assert restored[annual.HOME_SIGNAL_COLUMNS[-1]].notna().tolist() == [True, False]
    assert report["pooled_cells"] == 2 and report["with_minors"] == 1
    assert base["config"][KEY_WORK_DIR] == "original" and annual.KEY_CELLS_100M not in base["config"]
    config = yaml.safe_load((output / "run.yml").read_text())["config"]
    assert not config["cache_share_enabled"] and config[KEY_WORK_DIR] != "original"
    cells = mid.load_control_cells(config[annual.KEY_CELLS_100M], ["M_AGE_15_17_agg"])
    np.testing.assert_array_equal(cells.POP_TOTAL_100m_adj, [2, 1])
    np.testing.assert_array_equal(cells.M_AGE_15_17_agg, [1, 0])
    assert pd.read_parquet(config[annual.KEY_CELLS_1KM])[children.FAMILY_TABLE_HOUSEHOLDS].sum() == 2
    with pytest.raises(ValueError, match="December"):
        annual.verify(tmp_path, 2024)
    tables["cells_100m"].loc[1, "RegioStaR7"] = np.nan
    path = tmp_path / "cells_100m.parquet"
    tables["cells_100m"].to_parquet(path)
    checks[path.name] = annual.digest(path)
    (tmp_path / "manifest.json").write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match="RegioStaR7"):
        annual.prepare(tmp_path, tmp_path / "bad", 2025, base, reference)
    assert not (tmp_path / "bad").exists()
    (tmp_path / "control_keys.parquet").write_bytes(b"corrupt")
    with pytest.raises(ValueError, match="checksum"):
        annual.verify(tmp_path, 2025)


def test_missing_required_home_signal_still_stops_the_import(tmp_path):
    reference = tmp_path / "census.parquet"
    pd.DataFrame({annual.CELL: ["A"]}).to_parquet(reference)
    with pytest.raises(ValueError, match="Incomplete 100 m reference"):
        annual.add_reference(pd.DataFrame(), pd.DataFrame(), reference)


def test_absent_family_split_is_reported_without_repeating_a_pool():
    squares = pd.DataFrame({name: [0., 0.] for name in children.SQUARE_COLUMNS})
    squares[annual.PARENT] = ["A", "B"]
    squares[children.COUPLE_SOURCES[0]] = [2., 0.]
    units = pd.DataFrame(dict(parent=["A", "A", "B"], households=[4., 1., 2.]))
    units = units.assign(hh_2=0., hh_3=[1., 0., 1.], hh_4=0., hh_5=0., hh_6plus=0.,
                         size_6plus_members=0., private_estimate=[6.,1.,4.], adults=[5.,1.,3.])
    soft = pd.DataFrame(dict(with_minors_by_size=[1., 0., 1.]))
    result, report = annual.family_grid(squares, units, soft)
    assert result[children.COUPLE_SOURCES[0]].tolist() == [1., 1.]
    assert report == dict(regional_split_squares=1, regional_split_households=1.,
                          regional_within_type={kind: dict(squares=0, households=0.)
                                                for kind in ("one_adult", "multi_adult")},
                          with_minors=2., bounded_squares=0)
    with pytest.raises(ValueError, match="Misaligned"):
        annual.family_grid(squares, units, soft.iloc[::-1])


def test_family_split_never_asks_a_two_person_household_for_two_adults_and_a_child():
    units = pd.DataFrame(dict(hh_2=[2.,0.], hh_3=[1.,1.], hh_4=0., hh_5=0., hh_6plus=0.,
                              size_6plus_members=0., private_estimate=[7.,3.], adults=[4.,1.]))
    low, high = annual.multi_bounds(units, pd.Series([3., 1.]))
    np.testing.assert_array_equal(low, [1.,0.])
    np.testing.assert_array_equal(high, [1.,0.])


def test_partial_family_fallback_is_distinct_from_an_empty_square():
    squares = pd.DataFrame({name: [0., 0.] for name in children.SQUARE_COLUMNS})
    squares[annual.PARENT] = ["A", "B"]
    squares[children.COUPLE_SOURCES[0]] = [1., 0.]
    squares[children.LONE_PARENT_SOURCES[0]] = [0., 1.]
    units = pd.DataFrame(dict(parent=["A", "B"], households=1., hh_2=[1., 0.], hh_3=[0., 1.],
                              hh_4=0., hh_5=0., hh_6plus=0., size_6plus_members=0.,
                              private_estimate=[2., 3.], adults=[1., 2.]))
    soft = pd.DataFrame(dict(with_minors_by_size=[1., 1.]))
    _, report = annual.family_grid(squares, units, soft)
    assert report["regional_split_squares"] == 0
    for kind in ("one_adult", "multi_adult"):
        assert report["regional_within_type"][kind] == dict(squares=1, households=1.)
