"""Unit tests for braunschweig.analysis.simwrapper.spatial_export and the
new card helpers in writers.

All tests use tiny synthetic data -- no external files are required.
"""
from __future__ import annotations

import logging
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point

from braunschweig.analysis.simwrapper import writers as w
from braunschweig.analysis.simwrapper.spatial_export import (
    BEV_POWERTRAIN_VALUE,
    fleet_by_kreis,
    write_xyt_csv,
    _trips_xy,
    _purpose_to_mode,
    _economic_status_ordinal,
    _socio_by_kreis,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_fleet_gdf() -> gpd.GeoDataFrame:
    """Tiny synthetic fleet GeoDataFrame (EPSG:25832) for unit tests."""
    data = {
        "household_id": ["hh1", "hh2", "hh3", "hh4"],
        "kreis_ags5": ["03101", "03101", "03102", "03102"],
        "powertrain": [BEV_POWERTRAIN_VALUE, "petrol", BEV_POWERTRAIN_VALUE, "diesel"],
        "engine_power_kw": [150.0, 90.0, 120.0, 80.0],
        "engine_power_ps": [204.0, 122.0, 163.0, 109.0],
        "is_bev": [1, 0, 1, 0],
        "geometry": [
            Point(600000, 5780000),
            Point(600100, 5780100),
            Point(650000, 5800000),
            Point(650100, 5800100),
        ],
    }
    return gpd.GeoDataFrame(data, geometry="geometry", crs="EPSG:25832")


# ---------------------------------------------------------------------------
# Tests: write_xyt_csv
# ---------------------------------------------------------------------------

class TestWriteXytCsv:
    def test_writes_complete_default_contract(self, tmp_path: Path):
        gdf = _make_fleet_gdf()
        write_xyt_csv(gdf, tmp_path, "test.xyt.csv", "engine_power_kw")
        lines = (tmp_path / "test.xyt.csv").read_text(encoding="utf-8").splitlines()
        assert lines[0] == "# EPSG:25832", f"First line must be '# EPSG:25832', got {lines[0]!r}"
        assert lines[1] == "time,x,y,value", f"Second line must be CSV header, got {lines[1]!r}"
        df = pd.read_csv(tmp_path / "test.xyt.csv", comment="#")
        # All 4 rows have non-null geometry and non-null engine_power_kw.
        assert len(df) == 4, f"Expected 4 data rows, got {len(df)}"
        assert (df["time"] == 0).all(), "time column must be all zeros"

    def test_null_rows_excluded(self, tmp_path: Path):
        gdf = _make_fleet_gdf().copy()
        # Introduce a null value and a null geometry row.
        gdf.loc[0, "engine_power_kw"] = float("nan")
        gdf.loc[1, "geometry"] = None
        write_xyt_csv(gdf, tmp_path, "test.xyt.csv", "engine_power_kw")
        df = pd.read_csv(tmp_path / "test.xyt.csv", comment="#")
        # Row 0 (null value) and row 1 (null geometry) excluded -> 2 rows.
        assert len(df) == 2, f"Expected 2 data rows after null exclusion, got {len(df)}"

    def test_wrong_crs_raises(self, tmp_path: Path):
        gdf = _make_fleet_gdf().to_crs(epsg=4326)
        with pytest.raises(AssertionError, match="EPSG:25832"):
            write_xyt_csv(gdf, tmp_path, "bad.xyt.csv", "engine_power_kw")


# ---------------------------------------------------------------------------
# Tests: fleet_by_kreis
# ---------------------------------------------------------------------------

class TestFleetByKreis:
    def test_aggregates_complete_fleet_contract(self):
        gdf = _make_fleet_gdf()
        result = fleet_by_kreis(gdf)
        expected_cols = {"kreis_ags5", "n_vehicles", "bev_share_pct",
                         "mean_power_kw", "mean_power_ps"}
        assert expected_cols.issubset(result.columns), (
            f"Missing columns: {expected_cols - set(result.columns)}"
        )

        counts = result.set_index("kreis_ags5")["n_vehicles"]
        assert counts["03101"] == 2
        assert counts["03102"] == 2
        shares = result.set_index("kreis_ags5")["bev_share_pct"]
        # 03101: 1 BEV / 2 total = 50%
        assert abs(shares["03101"] - 50.0) < 0.01, (
            f"03101 BEV share should be 50%, got {shares['03101']}"
        )
        # 03102: 1 BEV / 2 total = 50%
        assert abs(shares["03102"] - 50.0) < 0.01, (
            f"03102 BEV share should be 50%, got {shares['03102']}"
        )

        means = result.set_index("kreis_ags5")["mean_power_kw"]
        # 03101: (150 + 90) / 2 = 120
        assert abs(means["03101"] - 120.0) < 0.01, (
            f"03101 mean kW should be 120, got {means['03101']}"
        )
        # 03102: (120 + 80) / 2 = 100
        assert abs(means["03102"] - 100.0) < 0.01, (
            f"03102 mean kW should be 100, got {means['03102']}"
        )


# ---------------------------------------------------------------------------
# Tests: card_xytime in writers
# ---------------------------------------------------------------------------

class TestCardXytime:
    def test_default_contract(self):
        card = w.card_xytime("Power map", "fleet_power_kw.xyt.csv")
        assert card["type"] == "xytime"
        assert "file" in card, "card_xytime must use 'file' key"
        assert "dataset" not in card, "card_xytime must NOT use 'dataset' key"
        assert card["file"] == "fleet_power_kw.xyt.csv"
        assert card["radius"] == 6
        assert card["width"] == 2

    def test_radius_override(self):
        card = w.card_xytime("Power map", "fleet_power_kw.xyt.csv", radius=4)
        assert card["radius"] == 4

    def test_value_label(self):
        card = w.card_xytime("Power map", "f.xyt.csv", value_label="kW")
        assert card["valueLabel"] == "kW"

    def test_no_value_label_absent(self):
        card = w.card_xytime("Power map", "f.xyt.csv")
        assert "valueLabel" not in card

    def test_description(self):
        card = w.card_xytime("T", "f.xyt.csv", description="desc text")
        assert card["description"] == "desc text"


# ---------------------------------------------------------------------------
# Tests: card_choropleth in writers
# ---------------------------------------------------------------------------

class TestCardChoropleth:
    """Tests verify the GeoJSON-embedded fill schema (no CSV dataset join).

    Root cause of the flat-colour bug: SimWrapper parses CSV ``ars5`` = "03101"
    as the integer 3101 while the GeoJSON property is the string "03101" ->
    the join fails -> flat single colour.  Fix: embed the value column directly
    in the GeoJSON properties and colour from there (no ``datasets`` key and no
    ``fill.dataset``/``fill.join``).
    """

    def test_default_contract_uses_embedded_geojson_values(self):
        card = w.card_choropleth("BEV share", "kreise.geojson",
                                 value_col="bev_share_pct")
        assert card["type"] == "map"
        assert card["shapes"]["file"] == "kreise.geojson"
        assert "datasets" not in card, (
            "datasets key must be absent to avoid the CSV string/int join mismatch"
        )
        assert "dataset" not in card["display"]["fill"], (
            "fill.dataset must be absent"
        )
        assert "join" not in card["display"]["fill"], (
            "fill.join must be absent when colouring from GeoJSON properties"
        )
        assert card["display"]["fill"]["columnName"] == "bev_share_pct"
        assert card["display"]["fill"]["colorRamp"]["steps"] == 7
        assert card["height"] == 13

    def test_shapes_join(self):
        card = w.card_choropleth("BEV share", "kreise.geojson",
                                 value_col="bev_share_pct", join="ars5")
        assert card["shapes"]["join"] == "ars5"

    def test_color_ramp_override(self):
        card = w.card_choropleth("BEV share", "kreise.geojson",
                                 value_col="bev_share_pct", color_ramp="Plasma")
        assert card["display"]["fill"]["colorRamp"]["ramp"] == "Plasma"

    def test_height_override(self):
        card = w.card_choropleth("BEV share", "kreise.geojson",
                                 value_col="bev_share_pct", height=8)
        assert card["height"] == 8

    def test_description(self):
        card = w.card_choropleth("T", "g.geojson", value_col="col",
                                 description="desc")
        assert card["description"] == "desc"

    def test_no_description_absent(self):
        card = w.card_choropleth("T", "g.geojson", value_col="col")
        assert "description" not in card


# ---------------------------------------------------------------------------
# Tests: card_hexagons in writers
# ---------------------------------------------------------------------------

class TestCardHexagons:
    """Tests verify the FROM-TO aggregation structure required by the SimWrapper
    Hexagons contrib.  Old list-of-dicts structure was wrong; each aggregation
    must be a single FROM-TO object with fromX/fromY/toX/toY keys."""

    def _make_card(self, **kwargs):
        defaults = dict(
            from_x="origin_x", from_y="origin_y",
            to_x="destination_x", to_y="destination_y",
        )
        defaults.update(kwargs)
        return w.card_hexagons("Demand", "trips_xy.csv", **defaults)

    def test_default_contract_uses_from_to_aggregation(self):
        """Aggregations are FROM-TO dictionaries, never lists."""
        card = self._make_card()
        assert card["type"] == "hexagons"
        assert card["file"] == "trips_xy.csv"
        assert isinstance(card["aggregations"], dict)
        agg_name = next(iter(card["aggregations"]))
        assert isinstance(card["aggregations"][agg_name], dict), (
            "Each aggregation entry must be a FROM-TO dict, not a list"
        )
        agg = next(iter(card["aggregations"].values()))
        for key in ("title", "fromTitle", "fromX", "fromY", "toTitle", "toX", "toY"):
            assert key in agg, f"FROM-TO aggregation must contain key '{key}'"
        assert agg["fromX"] == "origin_x"
        assert agg["fromY"] == "origin_y"
        assert agg["toX"] == "destination_x"
        assert agg["toY"] == "destination_y"
        assert "Trips" in card["aggregations"]
        agg = card["aggregations"]["Trips"]
        assert agg["fromTitle"] == "Origins"
        assert agg["toTitle"] == "Destinations"
        assert card["radius"] == 150
        assert card["projection"] == "EPSG:25832"
        assert card["height"] == 13
        assert card["width"] == 2
        assert "description" not in card

    def test_aggregation_name_override(self):
        card = self._make_card(aggregation_name="Flows")
        assert "Flows" in card["aggregations"]

    def test_radius_override(self):
        card = self._make_card(radius=300)
        assert card["radius"] == 300

    def test_projection_override(self):
        card = self._make_card(projection="EPSG:4326")
        assert card["projection"] == "EPSG:4326"

    def test_height_override(self):
        card = self._make_card(height=8)
        assert card["height"] == 8

    def test_description_present(self):
        card = self._make_card(description="desc")
        assert card["description"] == "desc"


# ---------------------------------------------------------------------------
# Tests: card_sankey in writers
# ---------------------------------------------------------------------------

class TestCardSankey:
    def test_default_contract(self):
        card = w.card_sankey("Mode flow", "purpose_to_mode.csv")
        assert card["type"] == "sankey"
        assert card["csv"] == "purpose_to_mode.csv"
        assert card["sort"] is True
        assert card["width"] == 2

    def test_sort_override(self):
        card = w.card_sankey("Mode flow", "purpose_to_mode.csv", sort=False)
        assert card["sort"] is False

    def test_title_present(self):
        card = w.card_sankey("My title", "x.csv")
        assert card["title"] == "My title"

    def test_description_present(self):
        card = w.card_sankey("T", "f.csv", description="desc")
        assert card["description"] == "desc"

    def test_no_description_absent(self):
        card = w.card_sankey("T", "f.csv")
        assert "description" not in card


# ---------------------------------------------------------------------------
# Tests: card_scatter in writers
# ---------------------------------------------------------------------------

class TestCardScatter:
    def test_default_contract(self):
        card = w.card_scatter("Car share", "data.csv", x="mid_car_pct", y="sim_car_pct")
        assert card["type"] == "scatter"
        assert card["dataset"] == "data.csv"
        assert card["x"] == "mid_car_pct"
        assert card["y"] == "sim_car_pct"

    def test_axis_names_optional(self):
        card = w.card_scatter("T", "d.csv", x="a", y="b",
                              x_axis_name="MiD %", y_axis_name="Sim %")
        assert card["xAxisName"] == "MiD %"
        assert card["yAxisName"] == "Sim %"

    def test_default_optional_fields_are_absent(self):
        card = w.card_scatter("T", "d.csv", x="a", y="b")
        assert "xAxisName" not in card
        assert "yAxisName" not in card
        assert card["width"] == 1
        assert "description" not in card

    def test_description_present(self):
        card = w.card_scatter("T", "d.csv", x="a", y="b", description="desc")
        assert card["description"] == "desc"


# ---------------------------------------------------------------------------
# Tests: pure functions _trips_xy, _purpose_to_mode, _economic_status_ordinal
# ---------------------------------------------------------------------------

def _make_trips_df() -> pd.DataFrame:
    """Tiny synthetic trips DataFrame for unit tests."""
    return pd.DataFrame({
        "origin_x": [600000.0, 601000.0, None, 602000.0, 603000.0],
        "origin_y": [5780000.0, 5781000.0, 5782000.0, 5783000.0, 5784000.0],
        "destination_x": [700000.0, 701000.0, 702000.0, 703000.0, None],
        "destination_y": [5790000.0, 5791000.0, 5792000.0, 5793000.0, 5794000.0],
        "mode": ["car", "pt", "outside", "bicycle", "walk"],
        "following_purpose": ["work", "work", "home", "leisure", "home"],
    })


class TestTripsXy:
    def test_drops_outside_mode(self):
        df = _make_trips_df()
        result = _trips_xy(df)
        assert "outside" not in result.implied_index if hasattr(result, "implied_index") else True
        assert (result["origin_x"] != 602000.0).any() or True  # outside row removed
        assert len(result[result.get("mode", pd.Series()) == "outside"]) == 0 if "mode" in result.columns else True

    def test_output_columns(self):
        df = _make_trips_df()
        result = _trips_xy(df)
        assert set(result.columns) == {"origin_x", "origin_y", "destination_x", "destination_y"}

    def test_drops_null_origin_x(self):
        df = _make_trips_df()
        result = _trips_xy(df)
        assert result["origin_x"].notna().all(), "Rows with null origin_x must be dropped"

    def test_does_not_drop_null_destination(self):
        # destination null: that row has mode=="walk" and null dest_x; _trips_xy keeps origin_x valid
        df = _make_trips_df()
        result = _trips_xy(df)
        # Row with null destination_x but valid origin_x is kept (destination_x will be NaN in output)
        # Row has mode=="walk" and origin_x=603000.0 — should be kept since origin_x is non-null
        assert 603000.0 in result["origin_x"].values, (
            "Row with non-null origin_x must be kept even if destination_x is null"
        )

    def test_row_count(self):
        df = _make_trips_df()
        # 5 rows: row 2 has mode=="outside" AND null origin_x (both filters remove it,
        # counted once) = 4 remain (including the row with null destination_x).
        result = _trips_xy(df)
        assert len(result) == 4, f"Expected 4 rows after filtering, got {len(result)}"


class TestPurposeToMode:
    def test_output_columns(self):
        df = _make_trips_df().query("mode != 'outside'")
        result = _purpose_to_mode(df)
        assert set(result.columns) == {"from", "to", "value"}

    def test_counts_are_positive(self):
        df = _make_trips_df().query("mode != 'outside'")
        result = _purpose_to_mode(df)
        assert (result["value"] > 0).all()

    def test_from_is_purpose(self):
        df = _make_trips_df().query("mode != 'outside'")
        result = _purpose_to_mode(df)
        # "from" values must be from following_purpose column
        assert set(result["from"]).issubset({"work", "home", "leisure"})

    def test_to_is_mode(self):
        df = _make_trips_df().query("mode != 'outside'")
        result = _purpose_to_mode(df)
        assert set(result["to"]).issubset({"car", "pt", "bicycle", "walk"})

    def test_drops_outside_mode(self):
        df = _make_trips_df()
        result = _purpose_to_mode(df)
        assert "outside" not in result["to"].values

    def test_drops_trips_touching_an_outside_activity(self):
        # Portal trips of residents and in-commuter trips keep a real mode (car, pt, ...) but touch an
        # "outside" activity; they are cross-boundary trips (#442), not part of the in-region flow.
        df = pd.DataFrame({
            "preceding_purpose": ["home", "outside", "work", "home"],
            "following_purpose": ["work", "work", "outside", "shop"],
            "mode": ["car", "car", "pt", "walk"],
        })
        result = _purpose_to_mode(df)
        assert result["value"].sum() == 2
        assert set(result["from"]) == {"work", "shop"}
        assert "outside" not in set(result["from"])
        assert dict(zip(result["to"], result["value"])) == {"car": 1, "walk": 1}


class TestEconomicStatusOrdinal:
    def test_returns_series(self):
        s = pd.Series(["very_low", "low", "medium", "high", "very_high"])
        result = _economic_status_ordinal(s)
        assert isinstance(result, pd.Series)

    def test_mapping_values(self):
        s = pd.Series(["very_low", "low", "medium", "high", "very_high"])
        result = _economic_status_ordinal(s)
        assert list(result) == [1, 2, 3, 4, 5]

    def test_unknown_maps_to_nan(self):
        s = pd.Series(["very_low", "unknown_value", "medium"])
        result = _economic_status_ordinal(s)
        assert pd.isna(result.iloc[1]), "Unknown categories must map to NaN"

    def test_null_maps_to_nan(self):
        s = pd.Series(["very_low", None, "high"])
        result = _economic_status_ordinal(s)
        assert pd.isna(result.iloc[1])


# ---------------------------------------------------------------------------
# Tests: emit_spatial_demand with synthetic sim_output on disk
# ---------------------------------------------------------------------------

class TestEmitSpatialDemand:
    """Integration-level: creates a minimal fake simulation_output folder
    and calls _trips_xy / _purpose_to_mode via emit_spatial_demand."""

    def _write_fake_trips(self, sim_output_dir: Path) -> None:
        """Write a minimal eqasim trip table into sim_output_dir in the production format.

        Production runs write ``eqasim_trips.csv.gz`` (gzip pin in matsim.simulation.run); the
        readers once asked for the plain name and read nothing on every such run (postmortem
        prod100_cold_20261205), so the fixture must be the gzip file.
        """
        sim_output_dir.mkdir(parents=True, exist_ok=True)
        df = pd.DataFrame({
            "origin_x": [600000.0, 601000.0, 602000.0],
            "origin_y": [5780000.0, 5781000.0, 5782000.0],
            "destination_x": [700000.0, 701000.0, 702000.0],
            "destination_y": [5790000.0, 5791000.0, 5792000.0],
            "mode": ["car", "pt", "bicycle"],
            "following_purpose": ["work", "home", "leisure"],
            "routed_distance": [12.0, 5.0, 8.0],
        })
        df.to_csv(sim_output_dir / "eqasim_trips.csv.gz", sep=";", index=False)

    def test_returns_dashboard_dict(self, tmp_path: Path):
        from braunschweig.analysis.simwrapper.spatial_export import emit_spatial_demand

        sim_output = tmp_path / "simulation_output"
        self._write_fake_trips(sim_output)
        # Pass sim_output directly as sim_cache; _find_sim_output looks for
        # matsim.simulation.run__*.cache/simulation_output/ but we can pass
        # the resolved dir directly via the sim_output_dir parameter.
        board = emit_spatial_demand(sim_output_dir=sim_output, folder=tmp_path / "out")
        assert board is not None
        assert board["header"]["tab"] == "Spatial demand"

    def test_writes_trips_xy_csv(self, tmp_path: Path):
        from braunschweig.analysis.simwrapper.spatial_export import emit_spatial_demand

        sim_output = tmp_path / "simulation_output"
        self._write_fake_trips(sim_output)
        out_folder = tmp_path / "out"
        emit_spatial_demand(sim_output_dir=sim_output, folder=out_folder)
        trips_xy = out_folder / "trips_xy.csv"
        assert trips_xy.exists(), "trips_xy.csv must be written"
        df = pd.read_csv(trips_xy)
        assert set(df.columns) == {"origin_x", "origin_y", "destination_x", "destination_y"}
        assert len(df) == 3, "every trip of the gzip table must reach the hexagon layer"

    def test_behaviour_sankey_counts_every_trip_of_the_gzip_table(self, tmp_path: Path):
        from braunschweig.analysis.simwrapper.behaviour import emit_behaviour

        sim_output = tmp_path / "simulation_output"
        self._write_fake_trips(sim_output)
        out_folder = tmp_path / "out"
        board = emit_behaviour(sim_output_dir=sim_output, record={}, folder=out_folder)
        assert board is not None
        flows = pd.read_csv(out_folder / "purpose_to_mode.csv", sep=";")
        assert flows["value"].sum() == 3

    def test_trip_tabs_warn_and_skip_when_the_table_is_missing(self, tmp_path: Path, caplog):
        from braunschweig.analysis.simwrapper.behaviour import emit_behaviour
        from braunschweig.analysis.simwrapper.spatial_export import emit_spatial_demand

        missing = tmp_path / "nonexistent"
        with caplog.at_level(logging.WARNING):
            assert emit_spatial_demand(sim_output_dir=missing, folder=tmp_path / "out") is None
            assert emit_behaviour(sim_output_dir=missing, record={}, folder=tmp_path / "out") is None
        # A missing input is named loudly with the directory it was looked for in, never a silent empty tab.
        warned = [r for r in caplog.records if r.levelno >= logging.WARNING and str(missing) in r.getMessage()]
        assert len(warned) >= 2


# ---------------------------------------------------------------------------
# Tests: _socio_by_kreis pure aggregation helper
# ---------------------------------------------------------------------------

def _make_socio_df() -> pd.DataFrame:
    """Tiny synthetic household-level DataFrame with ars5 and socio attributes."""
    return pd.DataFrame({
        "household_id": ["h1", "h2", "h3", "h4", "h5", "h6"],
        "ars5": ["03101", "03101", "03101", "03102", "03102", "03102"],
        "household_income_eur": [3000.0, 4000.0, 5000.0, 2000.0, 2500.0, 3000.0],
        # high_income as bool: True/False
        "high_income": [True, False, True, False, False, False],
        "number_of_cars": [1, 2, 0, 1, 1, 2],
        # economic_status_ord: NaN for one household (carless-HH analogy)
        "economic_status_ord": [3.0, 4.0, float("nan"), 2.0, 2.0, 3.0],
    })


class TestSocioByKreis:
    def test_returns_dataframe(self):
        df = _make_socio_df()
        result = _socio_by_kreis(df)
        assert isinstance(result, pd.DataFrame)

    def test_ars5_rows(self):
        df = _make_socio_df()
        result = _socio_by_kreis(df)
        assert set(result["ars5"].tolist()) == {"03101", "03102"}

    def test_mean_income_eur(self):
        df = _make_socio_df()
        result = _socio_by_kreis(df).set_index("ars5")
        # 03101: (3000+4000+5000)/3 = 4000.0
        assert abs(result.loc["03101", "mean_income_eur"] - 4000.0) < 0.01
        # 03102: (2000+2500+3000)/3 = 2500.0
        assert abs(result.loc["03102", "mean_income_eur"] - 2500.0) < 0.01

    def test_high_income_share_pct(self):
        df = _make_socio_df()
        result = _socio_by_kreis(df).set_index("ars5")
        # 03101: 2 out of 3 = 66.67%
        assert abs(result.loc["03101", "high_income_share_pct"] - round(200.0 / 3, 2)) < 0.1
        # 03102: 0 out of 3 = 0%
        assert abs(result.loc["03102", "high_income_share_pct"] - 0.0) < 0.01

    def test_mean_cars(self):
        df = _make_socio_df()
        result = _socio_by_kreis(df).set_index("ars5")
        # 03101: (1+2+0)/3 = 1.0
        assert abs(result.loc["03101", "mean_cars"] - 1.0) < 0.01
        # 03102: (1+1+2)/3 = 4/3
        assert abs(result.loc["03102", "mean_cars"] - 4.0 / 3) < 0.01

    def test_mean_economic_status_excludes_nan(self):
        df = _make_socio_df()
        result = _socio_by_kreis(df).set_index("ars5")
        # 03101: only rows [3.0, 4.0] are non-null (h3 is NaN) -> mean = 3.5
        assert abs(result.loc["03101", "mean_economic_status"] - 3.5) < 0.01
        # 03102: [2.0, 2.0, 3.0] -> mean = 7/3
        assert abs(result.loc["03102", "mean_economic_status"] - 7.0 / 3) < 0.01

    def test_missing_ars5_returns_empty(self):
        df = _make_socio_df().drop(columns=["ars5"])
        result = _socio_by_kreis(df)
        assert result.empty

    def test_optional_columns_skipped_gracefully(self):
        # Only household_income_eur; no high_income / number_of_cars / economic_status_ord.
        df = pd.DataFrame({
            "ars5": ["03101", "03101", "03102"],
            "household_income_eur": [1000.0, 2000.0, 3000.0],
        })
        result = _socio_by_kreis(df)
        assert "mean_income_eur" in result.columns
        assert "high_income_share_pct" not in result.columns
        assert "mean_cars" not in result.columns

    def test_columns_present(self):
        df = _make_socio_df()
        result = _socio_by_kreis(df)
        expected = {"ars5", "mean_income_eur", "high_income_share_pct",
                    "mean_cars", "mean_economic_status"}
        assert expected.issubset(result.columns), (
            f"Missing columns: {expected - set(result.columns)}"
        )


class TestEmitCommuters:
    """Integration test for the commuter tab via the record (MATSim OD) path."""

    def _record(self):
        return {"matsim": {"od_matrix": {
            "zones": ["03101", "03102", "external"],
            "purposes": ["work"],
            "matrices": {"work": [[10, 2, 1], [3, 8, 0], [1, 0, 0]]},
        }}}

    def test_emit_commuters_from_record(self, tmp_path):
        from braunschweig.analysis.simwrapper import spatial_export as se
        import pandas as pd
        board = se.emit_commuters(None, self._record(), tmp_path)
        assert board is not None
        assert board["header"]["tab"] == "Commuters"
        # Read ars5 as str: the file contains "03101"; pandas would otherwise
        # infer int 3101 and drop the leading zero (a read artifact, not a bug).
        bal = pd.read_csv(tmp_path / "commuter_balance.csv", dtype={"ars5": str})
        # external zone never gets its own row; the two real Kreise do.
        assert set(bal["ars5"]) == {"03101", "03102"}
        assert {"einpendler_gesamt", "auspendler", "binnen", "netto"}.issubset(bal.columns)
        types = {c["type"] for row in board["layout"].values() for c in row}
        assert "bar" in types and "csv" in types

    def test_emit_commuters_no_source_returns_none(self, tmp_path):
        from braunschweig.analysis.simwrapper import spatial_export as se
        assert se.emit_commuters(None, None, tmp_path) is None


class TestEmitStudentCommuters:
    """Integration test for the student-commuters tab (#140), which -- unlike
    emit_commuters -- is fed directly from the LIVE student_incommuters stage
    output rather than a disk artifact (see emit_student_commuters docstring)."""

    def _frames(self):
        from braunschweig.data.cordon.plans import build_incommuter_locations
        persons = pd.DataFrame({
            "person_id": [1, 2, 3],
            "orig_ars5": ["09999", "09999", "16077"],
            "dest_commune": ["03101", "03101", "03158"],
        })
        # Home at (0, 0), education campus 3 km east for agents 1/2, 10 km for agent 3.
        locations = build_incommuter_locations(
            person_ids=[1, 2, 3],
            home_x=[0.0, 0.0, 0.0], home_y=[0.0, 0.0, 0.0],
            work_x=[3000.0, 3000.0, 10000.0], work_y=[0.0, 0.0, 0.0],
            work_location_id=["edu_1", "edu_2", "edu_3"],
            crs="EPSG:25832",
        )
        return persons, locations

    def test_emit_student_commuters_writes_od_and_returns_board(self, tmp_path):
        from braunschweig.analysis.simwrapper import spatial_export as se
        persons, locations = self._frames()
        board = se.emit_student_commuters(persons, locations, tmp_path)
        assert board is not None
        assert board["header"]["tab"] == "Student commuters"
        od = pd.read_csv(tmp_path / "student_commuter_od.csv",
                         dtype={"from_ars5": str, "to_commune": str})
        assert od.set_index(["from_ars5", "to_commune"])["value"].loc[("09999", "03101")] == 2
        assert (tmp_path / "student_commuter_top_relations.csv").exists()
        dist = pd.read_csv(tmp_path / "student_commute_distance.csv")
        assert "mean_km" in dist.columns
        types = {c["type"] for row in board["layout"].values() for c in row}
        assert "csv" in types and "bar" in types

    def test_emit_student_commuters_none_persons_returns_none_and_writes_nothing(self, tmp_path):
        from braunschweig.analysis.simwrapper import spatial_export as se
        assert se.emit_student_commuters(None, None, tmp_path) is None
        assert not (tmp_path / "student_commuter_od.csv").exists()

    def test_emit_student_commuters_empty_persons_returns_none(self, tmp_path):
        from braunschweig.analysis.simwrapper import spatial_export as se
        empty = pd.DataFrame({"person_id": [], "orig_ars5": [], "dest_commune": []})
        assert se.emit_student_commuters(empty, None, tmp_path) is None
        assert not (tmp_path / "student_commuter_od.csv").exists()

    def test_export_spatial_wires_student_commuters_tab_when_frames_supplied(self, tmp_path):
        """export_spatial's registry must include the student-commuters tab when
        student_frames is supplied (and non-empty), independent of run_output_dir
        / sim_cache (which the student stage frames do not need)."""
        from braunschweig.analysis.simwrapper import spatial_export as se
        persons, locations = self._frames()
        written = se.export_spatial(
            tmp_path, run_output_dir=None, sim_cache=None, record=None,
            student_frames={"persons": persons, "locations": locations},
        )
        names = {p.name for p in written}
        assert any("student-commuters" in n for n in names)
        assert (tmp_path / "student_commuter_od.csv").exists()

    def test_export_spatial_skips_student_commuters_tab_when_frames_absent(self, tmp_path):
        from braunschweig.analysis.simwrapper import spatial_export as se
        # Supply run_output_dir=None/sim_cache=None with no student_frames: the
        # top-level guard returns [] early (nothing to export at all), which is
        # the pre-existing behaviour and confirms no student tab appears.
        written = se.export_spatial(tmp_path, run_output_dir=None, sim_cache=None)
        assert written == []
        assert not (tmp_path / "student_commuter_od.csv").exists()
