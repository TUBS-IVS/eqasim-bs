import numpy as np
import pandas as pd
import geopandas as gpd
from shapely.geometry import Point
from braunschweig.data.schools.kita_facilities import lsn_unit, build_kita_facilities


def test_lsn_unit_from_ars():
    assert lsn_unit("031510009009") == "151009"
    assert lsn_unit("031515401004") == "151401"
    assert lsn_unit("031010000000") == "101000"   # kreisfrei -> 6-digit form


def _kitas():
    return pd.DataFrame({
        "lsn_code": ["101", "151009"],   # kreisfrei BS (3-digit) + Gifhorn Stadt (6-digit)
        "name": ["BS", "Gifhorn Stadt"],
        "einrichtungen": [211.0, 30.0],
        "plaetze": [13112.0, 2240.0],
    })


def _osm_kg():
    return gpd.GeoDataFrame({
        "commune_id": ["031010000000", "031010000000", "031510009009"],
        "weight": [300.0, 100.0, 50.0],
        "geometry": [Point(605000, 5790000), Point(606000, 5790000),
                     Point(610000, 5860000)],
    }, crs="EPSG:25832")


def test_kreisfrei_fallback_and_area_distribution():
    gdf = build_kita_facilities(_kitas(), _osm_kg())
    assert list(gdf.columns) == ["location_id", "capacity", "geometry"]
    assert gdf.crs.to_string() == "EPSG:25832"
    bs = gdf[gdf.geometry.y == 5790000].sort_values("capacity", ascending=False)
    assert abs(bs.iloc[0]["capacity"] - 13112 * 0.75) < 1.0
    assert abs(bs.iloc[1]["capacity"] - 13112 * 0.25) < 1.0
    gf = gdf[gdf.geometry.y == 5860000]
    assert abs(gf.iloc[0]["capacity"] - 2240.0) < 1.0


def test_capacities_sum_to_total_plaetze():
    gdf = build_kita_facilities(_kitas(), _osm_kg())
    assert abs(gdf["capacity"].sum() - (13112 + 2240)) < 1.0


# --------------------------------------------------------------------------- #
# Site supplements (#748, Task 6b): units whose OSM sites are missing or fewer
# than their establishments. Unit "153008" is a six-digit LSN unit, its ARS
# commune id is "031530008008".
# --------------------------------------------------------------------------- #

import os
from pathlib import Path

import pytest

UNIT = "153008"
UNIT_COMMUNE = "031530008008"
X0, Y0 = 595000.0, 5763000.0


def _unit_register(places=300.0, other=True):
    codes, rows = [UNIT], [places]
    if other:
        codes.append("101")
        rows.append(1000.0)
    return pd.DataFrame({"lsn_code": codes, "name": codes, "plaetze": rows})


def _bs_site():
    """One OSM site of the other unit "101", so only UNIT is under test."""
    return gpd.GeoDataFrame({"commune_id": ["031010000000"], "weight": [1.0]},
                            geometry=[Point(605000, 5790000)], crs="EPSG:25832")


def _osm(offsets_and_weights):
    """OSM sites of UNIT at (dx, dy) metres from (X0, Y0), plus the site of unit 101."""
    rows = [(Point(X0 + dx, Y0 + dy), w) for (dx, dy), w in offsets_and_weights]
    own = gpd.GeoDataFrame({"commune_id": [UNIT_COMMUNE] * len(rows),
                            "weight": [w for _, w in rows]},
                           geometry=[g for g, _ in rows], crs="EPSG:25832")
    return pd.concat([own, _bs_site()], ignore_index=True)


def _supplements(*rows):
    """rows: (name, dx, dy, places or None) in metres from (X0, Y0)."""
    return pd.DataFrame({
        "lsn_code": [UNIT] * len(rows),
        "establishment": [r[0] for r in rows],
        "x_25832": [X0 + r[1] for r in rows],
        "y_25832": [Y0 + r[2] for r in rows],
        "places": [np.nan if r[3] is None else float(r[3]) for r in rows],
    })


def _capacity_at(gdf, dx, dy):
    near = gdf[(gdf.geometry.x - (X0 + dx)).abs().lt(1e-6)
               & (gdf.geometry.y - (Y0 + dy)).abs().lt(1e-6)]
    assert len(near) == 1, "expected exactly one point at (%s, %s)" % (dx, dy)
    return float(near["capacity"].iloc[0])


def test_supplement_places_are_used_as_given():
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, 80))
    gdf = build_kita_facilities(_unit_register(300.0, other=False),
                                _osm([((9000, 0), 1.0)]), supplements=sup)
    assert _capacity_at(gdf, 0, 0) == 100.0
    assert _capacity_at(gdf, 2000, 0) == 80.0
    assert gdf["capacity"].sum() == pytest.approx(300.0)


def test_unit_remainder_goes_to_its_osm_sites():
    # published 100 + 80, register 300: the 120 left go to the two unmatched sites 1:3
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, 80))
    gdf = build_kita_facilities(_unit_register(300.0, other=False),
                                _osm([((9000, 0), 1.0), ((9000, 3000), 3.0)]),
                                supplements=sup)
    assert _capacity_at(gdf, 9000, 0) == pytest.approx(30.0)
    assert _capacity_at(gdf, 9000, 3000) == pytest.approx(90.0)
    assert gdf["capacity"].sum() == pytest.approx(300.0)


def test_unit_without_osm_site_splits_its_rest_equally_over_supplements():
    # ASSUMPTION route: no OSM site, two establishments without places share the rest
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, None), ("C", 4000, 0, None))
    gdf = build_kita_facilities(_unit_register(300.0, other=False), pd.DataFrame(
        {"commune_id": [], "weight": []}).pipe(
            lambda d: gpd.GeoDataFrame(d, geometry=[], crs="EPSG:25832")),
        supplements=sup)
    assert _capacity_at(gdf, 0, 0) == 100.0
    assert _capacity_at(gdf, 2000, 0) == pytest.approx(100.0)
    assert _capacity_at(gdf, 4000, 0) == pytest.approx(100.0)


def test_remainder_goes_proportionally_when_every_supplement_has_places():
    # ASSUMPTION route: register 300 vs published 100 + 50, no OSM site
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, 50))
    empty = gpd.GeoDataFrame({"commune_id": [], "weight": []}, geometry=[], crs="EPSG:25832")
    gdf = build_kita_facilities(_unit_register(300.0, other=False), empty, supplements=sup)
    assert _capacity_at(gdf, 0, 0) == pytest.approx(200.0)
    assert _capacity_at(gdf, 2000, 0) == pytest.approx(100.0)


def test_unit_with_places_and_no_site_raises():
    # unit 101 has register places but neither an OSM site nor a supplement
    osm = gpd.GeoDataFrame({"commune_id": [UNIT_COMMUNE], "weight": [1.0]},
                           geometry=[Point(X0, Y0)], crs="EPSG:25832")
    with pytest.raises(ValueError, match="101"):
        build_kita_facilities(_unit_register(300.0), osm)


def test_supplements_exceeding_the_register_raise():
    sup = _supplements(("A", 0, 0, 200), ("B", 2000, 0, 150))
    with pytest.raises(ValueError, match=UNIT):
        build_kita_facilities(_unit_register(300.0), _osm([((9000, 0), 1.0)]),
                              supplements=sup)


def test_osm_site_within_100m_is_absorbed_not_doubled():
    # 60 m from A: the same establishment (no name needed); 140 m: another site
    sup = _supplements(("A", 0, 0, 100))
    osm = _osm([((60, 0), 5.0), ((140, 0), 1.0)])
    gdf = build_kita_facilities(_unit_register(300.0), osm, supplements=sup)
    unit_points = gdf[gdf.geometry.x < 600000]
    assert len(unit_points) == 2            # A and the 140 m site, not three
    assert _capacity_at(gdf, 0, 0) == 100.0
    assert _capacity_at(gdf, 140, 0) == pytest.approx(200.0)   # the whole rest


def test_supplemented_units_and_places_are_logged(capsys):
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, 80))
    build_kita_facilities(_unit_register(300.0), _osm([((9000, 0), 1.0)]), supplements=sup)
    out = capsys.readouterr().out
    # both units have an OSM site (UNIT's at 9 km from its establishments); one unit is
    # supplemented, with its two establishments' published places
    assert "[kita] units with OSM sites 2/2, supplemented 1 (180 places)" in out


def test_no_or_empty_supplements_reproduce_the_unsupplemented_output():
    kitas, osm = _kitas(), _osm_kg()
    plain = build_kita_facilities(kitas, osm)
    explicit_none = build_kita_facilities(kitas, osm, supplements=None)
    empty = build_kita_facilities(kitas, osm, supplements=_supplements().iloc[0:0])
    for other in (explicit_none, empty):
        pd.testing.assert_frame_equal(pd.DataFrame(plain.drop(columns="geometry")),
                                      pd.DataFrame(other.drop(columns="geometry")))
        assert plain.geometry.geom_equals_exact(other.geometry, 0.0).all()


# --- data-gated: the real register against a real education stage output ---

_REGISTER = os.environ.get("EQASIM_KITA_REGISTER_CSV", "")
_EDUCATION = os.environ.get("EQASIM_EDUCATION_STAGE_PARQUET", "")
_SUPPLEMENTS = (Path(__file__).resolve().parents[1] / "eqasim-data" / "data" / "braunschweig"
                / "schools" / "kita_site_supplements.csv")


@pytest.mark.skipif(not (_REGISTER and _EDUCATION and Path(_REGISTER).exists()
                         and Path(_EDUCATION).exists()),
                    reason="local-only data absent: set EQASIM_KITA_REGISTER_CSV (nds_kitas_zgb.csv) "
                           "and EQASIM_EDUCATION_STAGE_PARQUET (education stage output)")
def test_every_unit_places_its_register_total(capsys):
    from shapely import from_wkb
    from braunschweig.data.schools.kita_facilities import lsn_unit

    register = pd.read_csv(_REGISTER, dtype={"lsn_code": str})
    edu = pd.read_parquet(_EDUCATION)
    edu = edu[edu["education_type"] == "kindergarten"].copy()
    edu["commune_id"] = edu["commune_id"].astype(str)
    osm = gpd.GeoDataFrame(edu[["commune_id", "weight"]],
                           geometry=[from_wkb(g) for g in edu["geometry"]], crs="EPSG:25832")
    supplements = pd.read_csv(_SUPPLEMENTS, dtype={"lsn_code": str})

    gdf = build_kita_facilities(register, osm, supplements=supplements)
    assert gdf["capacity"].sum() == pytest.approx(float(register["plaetze"].sum()), abs=1e-6)

    # per unit: the unit alone places its register total on at least one point
    codes = set(register["lsn_code"])
    osm_unit = osm["commune_id"].map(
        lambda c: lsn_unit(c) if lsn_unit(c) in codes else c[2:5])
    for code, places in zip(register["lsn_code"], register["plaetze"]):
        one = build_kita_facilities(
            register[register["lsn_code"] == code], osm[osm_unit == code],
            supplements=supplements[supplements["lsn_code"] == code])
        assert len(one) >= 1, code
        assert one["capacity"].sum() == pytest.approx(float(places), abs=1e-6), code
