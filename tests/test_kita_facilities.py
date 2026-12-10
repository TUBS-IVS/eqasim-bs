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
import re
from pathlib import Path

import pytest

UNIT = "153008"
UNIT_COMMUNE = "031530008008"
X0, Y0 = 595000.0, 5763000.0


def _unit_register(places=300.0, other=True, establishments=3):
    codes, rows, counts = [UNIT], [places], [float(establishments)]
    if other:
        codes.append("101")
        rows.append(1000.0)
        counts.append(5.0)
    return pd.DataFrame({"lsn_code": codes, "name": codes, "einrichtungen": counts,
                         "plaetze": rows})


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


def _no_osm():
    return gpd.GeoDataFrame({"commune_id": [], "weight": []}, geometry=[], crs="EPSG:25832")


def test_supplement_places_are_used_as_given():
    # A and B publish their places; C is the only row without places and takes the rest
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, 80), ("C", 4000, 0, None))
    gdf = build_kita_facilities(_unit_register(300.0, other=False), _no_osm(),
                                supplements=sup)
    assert _capacity_at(gdf, 0, 0) == 100.0
    assert _capacity_at(gdf, 2000, 0) == 80.0
    assert _capacity_at(gdf, 4000, 0) == pytest.approx(120.0)


def test_unsupplemented_unit_keeps_its_osm_distribution():
    # unit 101 has no supplement rows: its places go to its OSM sites by weight, 1:3,
    # whatever a supplemented unit does
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, 80), ("C", 4000, 0, None))
    osm = pd.concat([_osm([]), gpd.GeoDataFrame(
        {"commune_id": ["031010000000"], "weight": [3.0]},
        geometry=[Point(606000, 5790000)], crs="EPSG:25832")], ignore_index=True)
    gdf = build_kita_facilities(_unit_register(300.0), osm, supplements=sup)
    bs = gdf[gdf.geometry.y == 5790000].sort_values("capacity")
    assert list(bs["capacity"]) == pytest.approx([250.0, 750.0])


def test_unmatched_osm_sites_in_a_supplemented_unit_get_no_places(capsys):
    # the researched list is complete: an OSM site 500 m from every row is a duplicate,
    # an outdated feature or childminding, and gets nothing
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, None))
    gdf = build_kita_facilities(_unit_register(300.0, establishments=2),
                                _osm([((500, 0), 5.0)]), supplements=sup)
    unit_points = gdf[gdf.geometry.x < 600000]
    assert len(unit_points) == 2
    assert unit_points["capacity"].sum() == pytest.approx(300.0)
    # every OSM site of the supplemented unit is dropped: above FALLBACK_WARN_FRACTION, so a WARNING
    dropped_lines = [line for line in capsys.readouterr().out.splitlines()
                     if "dropped 1 unmatched OSM sites in supplemented units" in line]
    assert len(dropped_lines) == 1 and "WARNING" in dropped_lines[0]


def test_unit_without_osm_site_splits_its_rest_equally_over_supplements():
    # ASSUMPTION route: two establishments without places share the rest equally
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, None), ("C", 4000, 0, None))
    gdf = build_kita_facilities(_unit_register(300.0, other=False), _no_osm(),
                                supplements=sup)
    assert _capacity_at(gdf, 0, 0) == 100.0
    assert _capacity_at(gdf, 2000, 0) == pytest.approx(100.0)
    assert _capacity_at(gdf, 4000, 0) == pytest.approx(100.0)


def test_remainder_goes_proportionally_when_every_supplement_has_places():
    # ASSUMPTION route: register 300 vs published 100 + 50
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, 50))
    gdf = build_kita_facilities(_unit_register(300.0, other=False, establishments=2),
                                _no_osm(), supplements=sup)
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
        build_kita_facilities(_unit_register(300.0, establishments=2), _no_osm(),
                              supplements=sup)


def test_supplement_count_must_equal_the_register_count():
    # the researched list is the unit's complete list: 2 rows against 3 establishments
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, None))
    with pytest.raises(ValueError, match=UNIT):
        build_kita_facilities(_unit_register(300.0, establishments=3), _no_osm(),
                              supplements=sup)


def test_osm_site_within_100m_is_absorbed_not_doubled(capsys):
    # 60 m from A: the same establishment (no name needed), so no second point; the
    # 140 m site matches no row and is dropped (complete list). The output is the same
    # either way; the distance only sorts the removed OSM sites into the two log counts.
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, None))
    osm = _osm([((60, 0), 5.0), ((140, 0), 1.0)])
    gdf = build_kita_facilities(_unit_register(300.0, establishments=2), osm, supplements=sup)
    unit_points = gdf[gdf.geometry.x < 600000]
    assert len(unit_points) == 2
    assert _capacity_at(gdf, 0, 0) == 100.0
    assert _capacity_at(gdf, 2000, 0) == pytest.approx(200.0)
    counts = re.search(r"absorbed into an establishment \(within 100 m\) (\d+); dropped (\d+) unmatched",
                       capsys.readouterr().out)
    assert counts and counts.groups() == ("1", "1")


def test_supplemented_units_and_places_are_logged(capsys):
    sup = _supplements(("A", 0, 0, 100), ("B", 2000, 0, 80))
    build_kita_facilities(_unit_register(300.0, establishments=2), _osm([((9000, 0), 1.0)]),
                          supplements=sup)
    out = capsys.readouterr().out
    # both units have an OSM site; one unit is supplemented and places its whole total
    # on its two establishments (300 = 100 + 80 + the proportional rest)
    assert "[kita] units with OSM sites 2/2, supplemented 1 (300 places)" in out
    # the OSM-weight placement line counts the unsupplemented unit 101 only
    osm_line = next(line for line in out.splitlines() if line.startswith("[kita_facilities]"))
    assert re.search(r"(\d+)/(\d+)", osm_line).groups() == ("1", "1")


def _municipalities():
    """Commune polygons: UNIT's commune is a 10 km square around (X0, Y0); unit 101 lies elsewhere."""
    return gpd.GeoDataFrame(
        {"commune_id": [UNIT_COMMUNE, "031010000000"]},
        geometry=[Point(X0, Y0).buffer(5000.0, cap_style=3), Point(605000, 5790000).buffer(5000.0, cap_style=3)],
        crs="EPSG:25832")


def test_supplement_outside_its_unit_raises():
    register = _unit_register(300.0, establishments=2)
    inside = _supplements(("A", 0, 0, 100), ("B", 2000, 0, None))
    build_kita_facilities(register, _bs_site(), supplements=inside, municipalities=_municipalities())

    # B 20 km east lies outside every commune of its unit (a typo or a swapped coordinate)
    outside = _supplements(("A", 0, 0, 100), ("B", 20000, 0, None))
    with pytest.raises(ValueError, match="B"):
        build_kita_facilities(register, _bs_site(), supplements=outside, municipalities=_municipalities())


# Bounding box of the eight ZGB Kreise (VG250 vg250_krs, EPSG:25832), rounded outward to the km.
_ZGB_EXTENT_25832 = (567000.0, 5722000.0, 643000.0, 5855000.0)


def test_committed_supplement_table_is_well_formed():
    from braunschweig.data.schools.kita_facilities import SUPPLEMENT_COLUMNS

    supplements = pd.read_csv(_SUPPLEMENTS, dtype={"lsn_code": str})
    sources = pd.read_csv(_SUPPLEMENTS.with_name("kita_site_supplements_sources.csv"))

    required = set(SUPPLEMENT_COLUMNS) | {"places_basis", "source_id", "observed_on"}
    assert required <= set(supplements.columns)
    assert set(supplements["source_id"]) <= set(sources["source_id"])
    minx, miny, maxx, maxy = _ZGB_EXTENT_25832
    assert supplements["x_25832"].between(minx, maxx).all() and supplements["y_25832"].between(miny, maxy).all()
    assert (supplements["places"].dropna() >= 0).all()
    # one row per establishment; the stage checks these counts against the register's einrichtungen
    assert supplements.groupby("lsn_code").size().to_dict() == {"153008": 6, "157002": 7, "158039": 6}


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
