import math
import numpy as np, pandas as pd, geopandas as gpd
from shapely.geometry import Point, box
from braunschweig.synthesis.locations import home_cell
from braunschweig.popsim.cells import parse_inspire_id


def _geo(rows):  # rows: (building_id, area, north3035, east3035)
    pts = [Point(e + 50, n + 50) for (_, _, n, e) in rows]
    g = gpd.GeoDataFrame(
        {"building_id": [r[0] for r in rows], "weight": [r[1] for r in rows],
         "area_m2": [r[1] for r in rows], "commune_id": ["031010000000"] * len(rows)},
        geometry=pts, crs="EPSG:3035").to_crs("EPSG:25832")
    return g


def test_typed_places_efh_hh_in_efh_building():
    # cell A: one small (EFH, id 0) + one large (MFH, id 1) building
    buildings = _geo([(0, 80.0, 2689100, 4337000), (1, 1000.0, 2689100, 4337000)])
    cells = pd.DataFrame([{
        "ZENSUS100m": "CRS3035RES100mN2689100E4337000",
        "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "MFH_3bis6Wohnungen_Geb_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "FreiEFH_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "MFH_3bis6Wohnungen_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "BewohntWhg_Leerstand_100m_Gitter": 2.0,
        "90bis99_Flaeche_der_Wohnung_10m2_Intervalle_100m_Gitter": 2.0,
    }])
    households = pd.DataFrame({
        "household_id": ["h_efh", "h_mfh"], "commune_id": ["031010000000"] * 2,
        "ZENSUS100m": ["CRS3035RES100mN2689100E4337000"] * 2,
        "building_type_3class": ["ein_zweifamilienhaus", "mehrfamilienhaus"],
        "household_size": [4, 1],
    })
    out, rep = home_cell.assign_homes_typed(households, buildings, cells, random_seed=1)
    by = out.set_index("household_id")["home_location_id"]
    assert by["h_efh"] == 0 and by["h_mfh"] == 1
    assert rep.in_cell_rate == 1.0
    assert list(out.columns) == ["household_id", "commune_id", "home_location_id", "geometry"]
    assert out.crs.to_epsg() == 25832


def test_typed_intersection_join_rescues_boundary_cell():
    """A footprint straddling the A/B cell boundary (centroid in A) must serve
    cell B too when the buildings frame carries a ``footprint`` polygon column.
    Without the fix, B would be a zero-building orphan cell.

    Setup
    -----
    - Cell A: CRS3035RES100mN2689100E4337000  (SW corner N=2689100, E=4337000)
    - Cell B: CRS3035RES100mN2689100E4337100  (SW corner N=2689100, E=4337100)
      (same northing strip, adjacent eastward — share the vertical E=4337100 edge)
    - One building: a 120 m wide footprint box, centroid at E=4337060 (inside A),
      but the east side reaches E=4337120 — 20 m into cell B.
    - Households: one in A, one in B.
    - Expected: both placed (B not orphaned), home in B lies inside B's square.
    """
    # --- cell ids ---
    _CELL_A = "CRS3035RES100mN2689100E4337000"
    _CELL_B = "CRS3035RES100mN2689100E4337100"

    # --- one straddling building footprint (EPSG:3035) ---
    # Box: E 4337000 .. 4337120, N 2689110 .. 2689160
    # centroid E=4337060 → inside cell A (E4337000..4337100)
    # east edge at E=4337120 → 20 m inside cell B (E4337100..4337200)
    footprint_3035 = box(4337000, 2689110, 4337120, 2689160)  # (minx,miny,maxx,maxy)
    centroid_3035 = footprint_3035.centroid  # x=4337060, y=2689135 → cell A

    # Reproject centroid to 25832 to build the building GeoDataFrame
    cent_gs = gpd.GeoSeries([centroid_3035], crs="EPSG:3035").to_crs("EPSG:25832")
    cent_25832 = cent_gs.iloc[0]

    # Reproject footprint polygon to 25832
    fp_gs = gpd.GeoSeries([footprint_3035], crs="EPSG:3035").to_crs("EPSG:25832")
    fp_25832 = fp_gs.iloc[0]

    buildings = gpd.GeoDataFrame(
        {
            "building_id": [0],
            "weight": [200.0],
            "area_m2": [200.0],
            "commune_id": ["031010000000"],
            "footprint": [fp_25832],   # <-- the new column enabling intersection join
        },
        geometry=[cent_25832],
        crs="EPSG:25832",
    )

    # --- minimal cells signals for both cells ---
    cells = pd.DataFrame([
        {
            "ZENSUS100m": _CELL_A,
            "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
            "MFH_3bis6Wohnungen_Geb_Gebaeudetyp_Groesse_100m_Gitter": 0.0,
            "FreiEFH_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
            "MFH_3bis6Wohnungen_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 0.0,
            "BewohntWhg_Leerstand_100m_Gitter": 1.0,
            "90bis99_Flaeche_der_Wohnung_10m2_Intervalle_100m_Gitter": 1.0,
        },
        {
            "ZENSUS100m": _CELL_B,
            "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
            "MFH_3bis6Wohnungen_Geb_Gebaeudetyp_Groesse_100m_Gitter": 0.0,
            "FreiEFH_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
            "MFH_3bis6Wohnungen_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 0.0,
            "BewohntWhg_Leerstand_100m_Gitter": 1.0,
            "90bis99_Flaeche_der_Wohnung_10m2_Intervalle_100m_Gitter": 1.0,
        },
    ])

    # --- one household in each cell ---
    households = pd.DataFrame({
        "household_id": ["hh_A", "hh_B"],
        "commune_id": ["031010000000", "031010000000"],
        "ZENSUS100m": [_CELL_A, _CELL_B],
        "building_type_3class": ["ein_zweifamilienhaus", "ein_zweifamilienhaus"],
        "household_size": [2, 2],
    })

    out, rep = home_cell.assign_homes_typed(households, buildings, cells, random_seed=7)

    # --- assert B is not orphaned ---
    # rep.n_zero_building_cells should be 0 (both cells served by the footprint)
    assert rep.n_zero_building_cells == 0, (
        f"Cell B was a zero-building orphan (n_zero={rep.n_zero_building_cells}). "
        "The intersection join must include B because the footprint straddles the boundary."
    )

    by_hh = out.set_index("household_id")

    # hh_B must have a real building_id (not NA)
    bid_B = by_hh.loc["hh_B", "home_location_id"]
    assert not pd.isna(bid_B), (
        "hh_B got no building_id (NA) — it was treated as a zero-building cell. "
        "The footprint intersection join must serve cell B."
    )

    # hh_B's home geometry must lie inside cell B's 100 m square (EPSG:3035)
    _, n_B, e_B = parse_inspire_id(_CELL_B)
    home_B_3035 = out[out["household_id"] == "hh_B"].to_crs("EPSG:3035").geometry.iloc[0]
    assert e_B <= home_B_3035.x <= e_B + 100, (
        f"hh_B home x={home_B_3035.x:.2f} outside cell B east range [{e_B}, {e_B+100}]"
    )
    assert n_B <= home_B_3035.y <= n_B + 100, (
        f"hh_B home y={home_B_3035.y:.2f} outside cell B north range [{n_B}, {n_B+100}]"
    )

    # hh_A's home must lie inside cell A
    _, n_A, e_A = parse_inspire_id(_CELL_A)
    home_A_3035 = out[out["household_id"] == "hh_A"].to_crs("EPSG:3035").geometry.iloc[0]
    assert e_A <= home_A_3035.x <= e_A + 100, (
        f"hh_A home x={home_A_3035.x:.2f} outside cell A east range [{e_A}, {e_A+100}]"
    )
    assert n_A <= home_A_3035.y <= n_A + 100, (
        f"hh_A home y={home_A_3035.y:.2f} outside cell A north range [{n_A}, {n_A+100}]"
    )


def test_typed_reports_and_still_defaults_unknown_btype():
    """A household with a NaN/unmapped building_type_3class (e.g. MiD haustyp=95
    "sonstige Angabe") must still default to efh_zfh (unchanged behaviour), but the
    default must now be counted in TypedHomeReport (CLAUDE.md, no silent fallback)."""
    buildings = _geo([(0, 80.0, 2689100, 4337000), (1, 1000.0, 2689100, 4337000)])
    cells = pd.DataFrame([{
        "ZENSUS100m": "CRS3035RES100mN2689100E4337000",
        "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "MFH_3bis6Wohnungen_Geb_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "FreiEFH_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "MFH_3bis6Wohnungen_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "BewohntWhg_Leerstand_100m_Gitter": 2.0,
        "90bis99_Flaeche_der_Wohnung_10m2_Intervalle_100m_Gitter": 2.0,
    }])
    households = pd.DataFrame({
        "household_id": ["h_efh", "h_unknown"], "commune_id": ["031010000000"] * 2,
        "ZENSUS100m": ["CRS3035RES100mN2689100E4337000"] * 2,
        # h_unknown carries a value not present in _BTYPE_MAP (e.g. haustyp=95).
        "building_type_3class": ["ein_zweifamilienhaus", None],
        "household_size": [4, 1],
    })
    out, rep = home_cell.assign_homes_typed(households, buildings, cells, random_seed=1)
    # Placement still succeeds (default applied, household not dropped).
    assert set(out["household_id"]) == {"h_efh", "h_unknown"}
    # The default is now counted, not silent.
    assert rep.n_btype_defaulted == 1
    assert rep.btype_default_rate == 0.5


def test_typed_uses_height_for_capacity():
    import numpy as np, pandas as pd, geopandas as gpd
    from shapely.geometry import Point
    from braunschweig.synthesis.locations import home_cell
    # one cell, two MFH-typed footprints same area; one tall (height) one flat
    rows = [(0, 200.0, 30.0, 2689100, 4337000), (1, 200.0, float("nan"), 2689100, 4337000)]
    pts = [Point(e + 50, n + 50) for (_, _, _, n, e) in rows]
    b = gpd.GeoDataFrame({"building_id": [r[0] for r in rows], "weight": [r[1] for r in rows],
                          "area_m2": [r[1] for r in rows], "height_m": [r[2] for r in rows],
                          "commune_id": ["031010000000"] * 2},
                         geometry=pts, crs="EPSG:3035").to_crs("EPSG:25832")
    cells = pd.DataFrame([{"ZENSUS100m": "CRS3035RES100mN2689100E4337000",
        "MFH_3bis6Wohnungen_Geb_Gebaeudetyp_Groesse_100m_Gitter": 2.0,
        "MFH_3bis6Wohnungen_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 10.0,
        "BewohntWhg_Leerstand_100m_Gitter": 10.0,
        "90bis99_Flaeche_der_Wohnung_10m2_Intervalle_100m_Gitter": 10.0}])
    hh = pd.DataFrame({"household_id": [f"h{i}" for i in range(10)], "commune_id": ["031010000000"] * 10,
                       "ZENSUS100m": ["CRS3035RES100mN2689100E4337000"] * 10,
                       "building_type_3class": ["mehrfamilienhaus"] * 10, "household_size": [2] * 10})
    out, _ = home_cell.assign_homes_typed(hh, b, cells, random_seed=1)
    # the tall building (id 0) hosts MORE households than the flat one (id 1)
    vc = out["home_location_id"].value_counts()
    assert vc.get(0, 0) > vc.get(1, 0)


# --- repository audit B4: F1 / F2 / F6 ---------------------------------------------------------

_CELL = "CRS3035RES100mN2689100E4337000"


def _cell_row(**over):
    row = {"ZENSUS100m": _CELL,
           "BewohntWhg_Leerstand_100m_Gitter": 4.0,
           "90bis99_Flaeche_der_Wohnung_10m2_Intervalle_100m_Gitter": 4.0}
    row.update(over)
    return pd.DataFrame([row])


def _hh(n, cell=_CELL, btype="mehrfamilienhaus"):
    return pd.DataFrame({
        "household_id": [f"h{i}" for i in range(n)], "commune_id": ["031010000000"] * n,
        "ZENSUS100m": [cell] * n, "building_type_3class": [btype] * n,
        "household_size": [2] * n})


def test_f1_census_mfh_dwellings_without_mfh_footprint_keeps_all_slots():
    """Census: 4 MFH dwellings, building count only EFH -> both footprints type efh_zfh.

    The 4 occupied dwellings must all become slots (n_overcapacity == 0); they used to
    vanish because the MFH share of the slot total had no footprint."""
    buildings = _geo([(0, 80.0, 2689100, 4337000), (1, 120.0, 2689100, 4337000)])
    cells = _cell_row(**{
        "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter": 2.0,
        "MFH_3bis6Wohnungen_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 4.0})
    for batch in (True, False):
        out, rep = home_cell.assign_homes_typed(
            _hh(4), buildings, cells, random_seed=1, batch_coordinates=batch)
        assert rep.n_overcapacity == 0, batch
        assert out["home_location_id"].notna().all()
        assert out["home_location_id"].nunique() == 2     # spread, not one building
        assert rep.n_slot_reapportioned_hh == 4


def test_f2_fallback_counters_are_reported():
    buildings = _geo([(0, 80.0, 2689100, 4337000), (1, 120.0, 2689100, 4337000)])
    # (b) + (c): census row present but all building and dwelling counts zero
    out, rep = home_cell.assign_homes_typed(
        _hh(4), buildings, _cell_row(), random_seed=1)
    assert rep.n_geb_counts_zero_hh == 4 and rep.geb_counts_zero_rate == 1.0
    assert rep.n_whg_counts_zero_hh == 4 and rep.whg_counts_zero_rate == 1.0
    assert rep.n_signal_missing_hh == 0
    # (a): cell absent from the signal table
    other = _cell_row()
    other["ZENSUS100m"] = "CRS3035RES100mN2689100E4337100"
    out, rep = home_cell.assign_homes_typed(_hh(3), buildings, other, random_seed=1)
    assert rep.n_signal_missing_hh == 3 and rep.signal_missing_rate == 1.0
    # primary path: full census signal -> no fallback counted
    full = _cell_row(**{
        "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter": 2.0,
        "FreiEFH_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 4.0})
    out, rep = home_cell.assign_homes_typed(
        _hh(4, btype="ein_zweifamilienhaus"), buildings, full, random_seed=1)
    assert (rep.n_signal_missing_hh, rep.n_geb_counts_zero_hh,
            rep.n_whg_counts_zero_hh, rep.n_slot_reapportioned_hh) == (0, 0, 0, 0)


def test_households_in_cells_with_missing_building_types_are_reported(caplog):
    import logging
    from geopandas.testing import assert_geodataframe_equal
    east = [4337000, 4337100, 4337200, 4337300]
    buildings = _geo([(i, 80.0 + i, 2689100, e) for i, e in enumerate(east)])
    adj = "Insgesamt_Gebaeude_Geb_Gebaeudetyp_Groesse_100m_Gitter_adj"
    published = "Insgesamt_Gebaeude_Geb_Gebaeudetyp_Groesse_100m_Gitter"
    efh = "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter"
    mfh = "MFH_3bis6Wohnungen_Geb_Gebaeudetyp_Groesse_100m_Gitter"
    cells = pd.DataFrame([
        # total 3, no types: missing
        {adj: 3.0, published: 3.0},
        # total 5, two typed buildings: incomplete
        {adj: 5.0, published: 5.0, efh: 1.0, mfh: 1.0},
        # total 2, two typed buildings: complete
        {adj: 2.0, published: 2.0, efh: 1.0, mfh: 1.0},
        # published 4, adjusted 3 (the adjusted column counts), types sum 3: complete
        {adj: 3.0, published: 4.0, efh: 2.0, mfh: 1.0},
    ])
    cells["ZENSUS100m"] = [f"CRS3035RES100mN2689100E{e}" for e in east]
    cells["BewohntWhg_Leerstand_100m_Gitter"] = 4.0
    cells["90bis99_Flaeche_der_Wohnung_10m2_Intervalle_100m_Gitter"] = 4.0
    households = pd.concat(
        [_hh(n, cell=f"CRS3035RES100mN2689100E{e}").assign(
            household_id=lambda d, k=k: d["household_id"] + f"_{k}")
         for k, (n, e) in enumerate(zip([1, 2, 3, 1], east))],
        ignore_index=True)

    def gap_lines():
        return [r for r in caplog.records if "census building-type gaps" in r.getMessage()]

    with caplog.at_level(logging.INFO, logger=home_cell.logger.name):
        homes, report = home_cell.assign_homes_typed(households, buildings, cells, random_seed=1)
    (counted,) = gap_lines()
    caplog.clear()
    without_totals = cells.drop(columns=[adj, published])
    with caplog.at_level(logging.INFO, logger=home_cell.logger.name):
        homes_without, report_without = home_cell.assign_homes_typed(
            households, buildings, without_totals, random_seed=1)
    (not_counted,) = gap_lines()

    assert report.n_geb_types_missing_hh == 1
    assert report.n_geb_types_incomplete_hh == 2
    assert_geodataframe_equal(homes, homes_without)   # the counters change no home
    assert report_without.n_geb_types_missing_hh == 0
    assert report_without.n_geb_types_incomplete_hh == 0
    # 3 of 7 households are in a cell with a gap, far above the warn rate: a warning
    assert (report.n_geb_types_missing_hh + report.n_geb_types_incomplete_hh) / len(households) \
        > home_cell.FALLBACK_WARN_RATE
    assert counted.levelno == logging.WARNING
    # a file without a total says so instead of reporting zero gaps
    assert "not counted (no building-total column in the cell file)" in not_counted.getMessage()
    assert not_counted.levelno == logging.INFO


def test_home_signal_loader_keeps_building_totals_and_loads_files_without_them(tmp_path):
    adj = "Insgesamt_Gebaeude_Geb_Gebaeudetyp_Groesse_100m_Gitter_adj"
    published = "Insgesamt_Gebaeude_Geb_Gebaeudetyp_Groesse_100m_Gitter"
    efh = "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter"
    with_totals = pd.DataFrame({
        "ZENSUS100m": ["a", "b"], efh: [1.0, 2.0], adj: [3.0, 4.0], published: [3.0, 5.0],
        "BewohntWhg_Leerstand_100m_Gitter": [1.0, 1.0]})
    path_with = tmp_path / "with_totals.parquet"
    with_totals.to_parquet(path_with)
    path_without = tmp_path / "without_totals.parquet"
    with_totals.drop(columns=[adj, published]).to_parquet(path_without)

    loaded = home_cell.load_home_signal_cells(path_with, ["a", "b"])
    assert {adj, published, efh} <= set(loaded.columns)
    loaded_without = home_cell.load_home_signal_cells(path_without, ["a", "b"])
    assert efh in loaded_without.columns
    assert not {adj, published} & set(loaded_without.columns)


def test_missing_mfh_keeps_original_slots_when_evidence_is_insufficient():
    # Five slots leave room for both buildings even after recovery.
    # Each row removes one piece of evidence for the volume leader.
    buildings = _geo([(0, 90., 2689100, 4337000), (1, 150., 2689100, 4337000)])
    buildings["height_m"] = [12., 12.]
    for weight, height, area, town in [
        (2.99, 12., 150., "031010000000"),  # below even one 3-6 dwelling block
        (4., 9., 150., "031010000000"),     # volume leader has only three floors
        (4., 12., 94., "031010000000"),     # four 95 m2 dwellings do not fit
        (4., 12., 150., "031020000000"),    # municipality boundary
    ]:
        buildings.loc[1, ["height_m", "area_m2", "commune_id"]] = [height, area, town]
        cells = _cell_row(**{
            "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter": 2.,
            "FreiEFH_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 1.,
            "MFH_3bis6Wohnungen_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": weight})
        _, report = home_cell.assign_homes_typed(
            _hh(5), buildings, cells, random_seed=1234, mfh_candidates={0, 1})
        assert report.n_recovered_mfh == 0
        assert report.reapportioned_weight == weight
        assert report.type_match_rate == report.n_overcapacity == 0


def test_f2_high_fallback_rate_warns(caplog):
    import logging
    buildings = _geo([(0, 80.0, 2689100, 4337000)])
    with caplog.at_level(logging.WARNING, logger=home_cell.logger.name):
        home_cell.assign_homes_typed(_hh(4), buildings, _cell_row(), random_seed=1)
    assert any("fallback" in r.getMessage() and r.levelno == logging.WARNING
               for r in caplog.records)
    assert 0 < home_cell.FALLBACK_WARN_RATE < 1


def test_f6_nan_cell_households_raise_instead_of_vanishing():
    import pytest
    buildings = _geo([(0, 80.0, 2689100, 4337000)])
    hh = _hh(3)
    hh.loc[1, "ZENSUS100m"] = np.nan
    with pytest.raises(ValueError, match="h1"):
        home_cell.assign_homes_typed(hh, buildings, _cell_row(), random_seed=1)


def test_the_own_building_type_replaces_the_surroundings_for_the_placement():
    """#927: a household of one/two-family surroundings whose own building is an apartment building takes an
    apartment slot. Without the own column, or with one that repeats the surroundings, nothing changes."""
    cell = "CRS3035RES100mN2689100E4337000"
    buildings = _geo([(0, 80.0, 2689100, 4337000), (1, 1000.0, 2689100, 4337000)])
    cells = pd.DataFrame([{
        "ZENSUS100m": cell,
        "FreiEFH_Geb_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "MFH_3bis6Wohnungen_Geb_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "FreiEFH_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "MFH_3bis6Wohnungen_Wohnung_Gebaeudetyp_Groesse_100m_Gitter": 1.0,
        "BewohntWhg_Leerstand_100m_Gitter": 2.0,
        "90bis99_Flaeche_der_Wohnung_10m2_Intervalle_100m_Gitter": 2.0,
    }])
    households = pd.DataFrame({
        "household_id": ["a", "b"], "commune_id": ["031010000000"] * 2, "ZENSUS100m": [cell] * 2,
        "building_type_3class": ["ein_zweifamilienhaus", "mehrfamilienhaus"], "household_size": [4, 1]})

    def place(frame):
        return home_cell.assign_homes_typed(
            frame, buildings, cells, random_seed=1, type_col=home_cell.household_type_column(frame))[0]

    before = home_cell.assign_homes_typed(households, buildings, cells, random_seed=1)[0]
    assert before.set_index("household_id").home_location_id.to_dict() == {"a": 0, "b": 1}
    pd.testing.assert_frame_equal(place(households), before)
    pd.testing.assert_frame_equal(
        place(households.assign(own_building_type=households.building_type_3class)), before)
    swapped = place(households.assign(own_building_type=["mehrfamilienhaus", "ein_zweifamilienhaus"]))
    assert swapped.set_index("household_id").home_location_id.to_dict() == {"a": 1, "b": 0}
