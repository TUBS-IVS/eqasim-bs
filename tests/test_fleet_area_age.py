"""Area-age increments and conservation of the realised household fleet (#316b)."""
from collections import Counter
import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.emissions.vehicle_types import resolve_vehicle_type
from braunschweig.synthesis.vehicles import hbefa
from braunschweig.synthesis.vehicles.age_assignment import apply_area_age, fit_age_counts
from braunschweig.synthesis.vehicles.cars.household import _attach_writer_columns
from scripts.build_mid_age_by_area_holder import build
from tests.test_vehicle_writer_de import MATSIM_NS, _engine_attributes, _write_and_parse

DATA = Path(__file__).resolve().parents[1] / "eqasim-data/data"


def test_builder_uses_survey_year_and_matched_response_universes(tmp_path):
    # Seven age bands, same number of observations. Opposite 9:1 gradients
    # are entirely in A_GEW. The third area did not get the holder module.
    rows = []
    for area, holder, weights in [(71, 2, [9, 1]), (72, 1, [1, 9]), (73, 101, [8, 2])]:
        for age, weight in zip([0, 5, 10, 15, 20, 25, 50], weights + [1] * 5):
            for i in range(40):
                rows.append([len(rows) // 2, i % 2 + 1, 2024, 2024 - age, weight, 3, 3, area, 1, holder])
    for year, built in [(2023, 2024), (2024, 9999), (2023, 1899)]:
        rows.append([len(rows), 1, year, built, 800, 3, 3, 71, 1, 2])
    raw = pd.DataFrame(rows, columns="H_ID A_ID ST_JAHR A_BAUJ A_GEW seg_kba oek_status "
                                    "RegioStaR7 A_ANTRIEB A_HALTER".split())
    path = tmp_path / "MiD2023_Autos.csv"
    raw.to_csv(path, index=False)
    table = build(tmp_path)
    geo = table[(table.level == "area") & (table.raumtyp == "71")].iloc[0]
    assert geo.selected and geo.n_cars == 280 and geo.n_households == 140
    assert geo.n_eff_households == pytest.approx(geo.n_eff_cars / 2)
    assert geo.base_weighted == 600
    assert geo.under_5 == pytest.approx(1.5)
    assert geo["5_to_9"] == pytest.approx(0.25)
    assert geo["30_plus"] == pytest.approx(1)
    assert table.loc[table.level == "holder", "n_cars"].sum() == 560
    company = table.query("level == 'holder' and holder_type == 'company'").iloc[0]
    assert company.selected and company.under_5 == pytest.approx(1.8)
    raw.iloc[-1] = raw.iloc[0]
    raw.to_csv(path, index=False)
    with pytest.raises(ValueError, match="H_ID"):
        build(path)

    # A supported geographic increment also works independently of the holder module.
    directory = tmp_path / ft.KBA_SUBDIR
    directory.mkdir(parents=True)
    table.to_csv(directory / "mid2023_age_by_area_holder.csv", index=False)
    cars = _cars().drop(columns="holder_type")
    result = apply_area_age(cars, tmp_path, 1234)
    assert (result.loc[result.raumtyp == 71, "age"] == 2).sum() == 18


def _cars():
    cars = []
    for i in range(41):
        # The singleton belongs to another Kreis. Start the rest with the
        # opposite gradient, keeping all three Euro 6 substages and generic 6.
        young = i >= 20
        concept = ("euro6d", "euro6") if young else ("euro6ab", "euro6dtemp")
        substage = concept[i % 2]
        vt = hbefa.vehicle_type_for("petrol", substage, "kompaktklasse")
        cars.append(dict(
            vt.as_record(), household_id=i, vehicle_id=f"{i}:car:0", brand="VW", model=f"model_{i}",
            segment="kompaktklasse", economic_status="medium", powertrain="petrol",
            kreis_ags5="03101" if i == 40 else "03151", raumtyp=72 if young else 71,
            holder_type="private" if young else "company", age=2 if young else 7,
            age_band="under_5" if young else "5_to_9", euro_class="euro6",
            euro6_substage=substage if substage != "euro6" else "not_applicable",
        ))
    return pd.DataFrame(cars, index=np.arange(100, 141))


def test_committed_assignment_preserves_whole_packets_and_archived_engine_concepts(tmp_path, caplog):
    cars = _cars()
    before = cars.copy()
    with caplog.at_level(logging.INFO):
        result = apply_area_age(cars, DATA, 1234)
    pd.testing.assert_frame_equal(cars, before)
    pd.testing.assert_frame_equal(result.iloc[-1:], cars.iloc[-1:])
    pd.testing.assert_frame_equal(result, apply_area_age(cars.iloc[::-1], DATA, 1234).iloc[::-1])
    packet = ["age", "age_band", "euro_class", "euro6_substage", "type_id",
              "hbefa_cat", "hbefa_size", "hbefa_tech", "hbefa_emission"]
    pd.testing.assert_frame_equal(result.drop(columns=packet), cars.drop(columns=packet))
    assert Counter(map(tuple, result[packet].values)) == Counter(map(tuple, cars[packet].values))
    assert (result.loc[result.holder_type == "company", "age"] == 2).sum() in (14, 15)
    assert "holder=41" in caplog.text and "singleton=1" in caplog.text

    types = cars.drop_duplicates("type_id")
    _, root = _write_and_parse(tmp_path, types, _attach_writer_columns(result))
    archive = {t.get("id"): _engine_attributes(t) for t in root.iter(f"{MATSIM_NS}vehicleType")}
    mapping = {v.get("id"): v.get("type") for v in root.iter(f"{MATSIM_NS}vehicle")}
    for row in result.itertuples():
        euro = row.euro_class if row.euro6_substage == "not_applicable" else row.euro6_substage
        vt = hbefa.vehicle_type_for(row.powertrain, euro, row.segment)
        assert mapping[row.vehicle_id] == vt.type_id
        attrs = archive[vt.type_id]
        assert attrs["HbefaEmissionsConcept"] == vt.hbefa_emission
        assert resolve_vehicle_type(vt.type_id, attrs).keys.emissions_concept == vt.hbefa_emission


def test_rejected_area_and_absent_holder_do_not_shuffle():
    cars = _cars().drop(columns="holder_type")
    pd.testing.assert_frame_equal(apply_area_age(cars, DATA, 1234), cars)
    with pytest.raises(FileNotFoundError, match="mid2023_age_by_area_holder"):
        apply_area_age(cars, "missing_data_path", 1234)


def test_invalid_stock_or_misordered_aggregate_cannot_silently_change_the_fit(tmp_path):
    cars = _cars()
    directory = tmp_path / ft.KBA_SUBDIR
    directory.mkdir(parents=True)
    path = directory / "mid2023_age_by_area_holder.csv"
    table = pd.read_csv(DATA / path.relative_to(tmp_path), comment="#")
    table[table.columns[::-1]].to_csv(path, index=False)
    pd.testing.assert_frame_equal(apply_area_age(cars, tmp_path, 1234),
                                  apply_area_age(cars, DATA, 1234))
    with pytest.raises(ValueError, match="stock"):
        apply_area_age(cars.assign(economic_status="misspelled"), tmp_path, 1234)
    with pytest.raises(ValueError, match="HBEFA"):
        apply_area_age(cars.assign(euro6_substage="not_applicable"), tmp_path, 1234)
    table.loc[table.selected, "under_5"] = 0
    table.to_csv(path, index=False)
    with pytest.raises(ValueError, match="contrast"):
        apply_area_age(cars, tmp_path, 1234)


def test_weighted_fit_refuses_empty_infeasible_and_unconverged_support():

    rng = np.random.default_rng(42)
    for seed in [np.zeros((2, 2)), np.eye(2), np.array([[1., 1.], [0., 1.]])]:
        with pytest.raises(ValueError, match="age"):
            rows = np.array([2, 2]) if seed[0, 1] else np.array([3, 1])
            fit_age_counts(seed, rows, np.array([2, 2]), rng)
