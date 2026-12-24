"""Tables of scripts/build_kba_vehicle_types.py: what the KBA counts by vehicle type, for the draw of series and engines.

The KBA counts gas cars as petrol cars of their series. Spread like petrol cars, a third of the gas cars of the region got the
wrong marque: a fifth of the registered Dacia, twice as many Volvo.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis.vehicles.model_given_powertrain import SEGMENT_OF_THE_SHARES
from scripts import build_kba_vehicle_types as builder

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")


def test_gas_cars_meet_the_counts_per_segment_and_marque():
    series = pd.DataFrame([
        ("suv", "DACIA DUSTER", "DACIA", 900, 90), ("suv", "DACIA BIGSTER", "DACIA", 100, 30), ("suv", "BMW X1", "BMW", 900, 0),
        ("suv", "SONSTIGE SONSTIGE", None, 100, 0), ("kleinwagen", "DACIA SANDERO", "DACIA", 1000, 0),
        ("kleinwagen", "BMW 1ER", "BMW", 1000, 0), ("wohnmobile", "VW TYP 2", "VW", 30, 0),
        ("wohnmobile", "SONSTIGE SONSTIGE", None, 10, 0),
    ], columns=["segment", "model", "marque", "petrol", "built_for_gas"])
    gas = builder.gas_cars(series, pd.Series({"DACIA": 190, "BMW": 50, "VW": 9, "SONSTIGE": 20}),
                           pd.Series({"suv": 200, "kleinwagen": 40, "wohnmobile": 4}))
    # Entries without a marque and motorhomes have the average share of their segment.
    assert gas[[3, 6, 7]] == pytest.approx([10, 3, 1])
    assert pd.Series(gas).groupby(series.segment).sum().to_dict() == pytest.approx({"suv": 200, "kleinwagen": 40, "wohnmobile": 4})
    dacia, bmw = gas[[0, 1, 4]].sum(), gas[[2, 5]].sum()
    assert dacia / bmw == pytest.approx(190 / 50, rel=1e-3)
    # Dacia has 190 * 230 / 240 = 182.1 of the 230 cars left, 120 of them built for gas. The other 62.1 are converted cars and
    # follow the 810, 70 and 1000 other petrol cars.
    assert gas[0] / gas[1] == pytest.approx((90 + 62.083 * 810 / 1880) / (30 + 62.083 * 70 / 1880), rel=1e-3)


def test_a_series_whose_marque_the_kba_renames_stops_the_build():
    marques = ["DACIA", "SSANGYONG", "MG ROVER", "MG ROEWE", "SONSTIGE"]
    models = pd.Series(["KGM TIVOLI", "MG ROEWE 4", "SONSTIGE SONSTIGE"])
    assert builder.marques_of(models, marques).fillna("").tolist() == ["SSANGYONG", "MG ROEWE", ""]
    with pytest.raises(ValueError, match="DATSUN GO"):
        builder.marques_of(pd.Series(["DACIA LOGAN", "DATSUN GO"]), marques)


def test_the_committed_gas_cars_equal_the_counts_of_the_kba():
    table = ft.load_model_gas_hydrogen(DATA_PATH)
    table["segment"] = table.model.map(SEGMENT_OF_THE_SHARES).fillna(table.segment)
    counted = ft.load_segment_powertrain(DATA_PATH).set_index("segment")[["gas", "hydrogen"]]
    assert np.allclose(table.groupby("segment")[["gas", "hydrogen"]].sum().reindex(counted.index), counted, atol=1.0)
    marque_gas = ft.load_brand_powertrain(DATA_PATH).set_index("brand").gas
    known = table[~table.segment.isin(["wohnmobile", "sonstige"])]
    drawn = known.gas.groupby(builder.marques_of(known.model, marque_gas.index)).sum()
    # 2 % of the gas cars of the marques are motorhomes or in the segment "sonstige", for every marque alike.
    share = (drawn / marque_gas.reindex(drawn.index))[marque_gas.reindex(drawn.index) >= 100]
    assert len(share) > 25 and share.between(0.975, 0.982).all()
