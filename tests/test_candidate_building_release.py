"""Check release binding and facility IDs when a footprint sorts first."""
import hashlib
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import geopandas as gpd
import pytest
from shapely.geometry import box

from braunschweig.data import building_potentials as B
from braunschweig.matsim.scenario.facilities import secondary_facility_frame
from braunschweig.synthesis.locations.secondary_chainsolvers.candidates import build_secondary_candidates
from braunschweig.synthesis.shift_days import workplace_exchange_stage as X
from tests.test_year_end_2025_release import _checkouts


def _synpp_config(values):
    """A ``context.config`` stub that behaves like synpp: a key without a value in ``values`` returns the
    default the caller passes (``None`` without one), so a key added to a stage later cannot break the stub."""
    def config(name, *args, **kwargs):
        if name in values:
            return values[name]
        return args[0] if args else None
    return config


def test_candidate_release_loads_with_matching_shift_weights(tmp_path):
    def make_release(name, ids, daily):
        release = tmp_path / name
        release.mkdir()
        offsets = {"A": 0, "B": 20, "C": 40}
        geom = [box(600000 + offset, 5800000, 600010 + offset, 5800010)
                for offset in (offsets[key] for key in ids)]
        fields = {key: 0.0 for key in B.SOURCE_TO_POTENTIAL}
        fields["assigned_Retail_Daily"] = daily
        fields["value_errands"] = [float(key == "B") for key in ids]
        path = release / "workplace_potentials.gpkg"
        gpd.GeoDataFrame(
            dict(fields, building_id=ids, zone_no=1, bosserhof_class="Retail", label_en="Shop",
                 value_assumed=0, floor_area_m2=100.0, storeys=1.0),
            geometry=geom, crs=B.CRS_METRIC,
        ).to_file(path, layer="buildings", index=False)
        changes = "building_id,ags\n" + "".join(f"{key},03101000\n" for key in ids)
        (release / "building_changes.csv").write_bytes(changes.encode())
        (release / "release.json").write_text(json.dumps({
            "release_id": name,
            "outputs": {path.name: {"sha256": hashlib.sha256(path.read_bytes()).hexdigest()}},
        }), encoding="utf-8")
        weights = release / "weights.csv"
        digest = hashlib.sha256(changes.encode()).hexdigest()
        weights.write_text(
            f"# buildings release {name}, building_changes.csv (text sha256 {digest})\n"
            "shift_class,weight\nearly,5\nlate,50\nevening,50\n", encoding="utf-8",
        )
        return path, weights

    baseline, stale_weights = make_release("baseline", ["C", "B"], [0.0, 5.0])
    candidate, weights = make_release("candidate", ["C", "A", "B"], [7.0, 3.0, 5.0])
    zones = gpd.GeoDataFrame({"commune_id": ["03101000"]},
                             geometry=[box(599900, 5799900, 600100, 5800100)], crs=B.CRS_METRIC)

    def context(building_file, weights_file):
        config = {"data_path": str(tmp_path), "building_potentials_path": str(building_file),
                  X.KEY_ENABLED: True, X.KEY_WEIGHTS_PATH: str(weights_file),
                  X.KEY_SITE_FLOORS_ENABLED: False}  # the floor tables are not part of this fixture
        return SimpleNamespace(config=_synpp_config(config), stage=lambda _: zones)

    with pytest.raises(ValueError, match="candidate.*baseline"):
        X.validate(context(candidate, stale_weights))
    assert X.validate(context(candidate, weights))["files"]["building_changes"]
    old = B.execute(context(baseline, stale_weights))
    new = B.execute(context(candidate, weights))
    assert dict(zip(old.source_building_id, old.building_id)) == {"B": 0, "C": 1}
    assert dict(zip(new.source_building_id, new.building_id)) == {"A": 0, "B": 1, "C": 2}

    old_pools = build_secondary_candidates(old)
    new_pools = build_secondary_candidates(new)
    assert old_pools.set_index("location_id").pot_shop_daily.to_dict() == {"sec_b_0": 5.0}
    assert new_pools.set_index("location_id").pot_shop_daily.to_dict() == {
        "sec_b_0": 3.0, "sec_b_1": 5.0, "sec_b_2": 7.0,
    }
    old_facilities = secondary_facility_frame(old_pools).set_index("location_id")
    new_facilities = secondary_facility_frame(new_pools).set_index("location_id")
    assert old_facilities.loc["sec_b_0", "geometry"] == new_facilities.loc["sec_b_1", "geometry"]
    assert new_facilities.loc["sec_b_0", "geometry"] != old_facilities.loc["sec_b_0", "geometry"]


RELEASES = "eqasim-data/data/braunschweig/buildings/releases"


def _release_root(release_id):
    """The release folder in the first checkout that holds it (EQASIM_BS_BUILDINGS_CHECKOUT, this checkout,
    the main checkout of the repository), else a skip with the reason."""
    for root in _checkouts():
        folder = Path(root) / RELEASES / release_id
        if folder.is_dir():
            return folder
    pytest.skip(f"release {release_id} not found; set EQASIM_BS_BUILDINGS_CHECKOUT to a checkout root that "
                f"holds {RELEASES}/{release_id}")


def test_release_2025c_loads_with_matching_shift_weights(caplog):
    """The model loader reads release 2025c, its shift weights bind to the building file, and the twelve
    regional sums (2025c against 2025b) are logged."""
    new, old = _release_root("2025c"), _release_root("2025b")
    building_file = new / "workplace" / "workplace_potentials.gpkg"
    config = {"data_path": str(new), "building_potentials_path": "workplace/workplace_potentials.gpkg",
              X.KEY_ENABLED: True, X.KEY_WEIGHTS_PATH: "shift-fit/shift_place_weights.csv",
              X.KEY_SITE_FLOORS_ENABLED: False}  # the release folder holds no floor tables
    # Binding fails when the weights were fitted on another building file or the release lacks its companions.
    token = X.validate(SimpleNamespace(config=_synpp_config(config)))
    assert token["files"]["building_changes"]
    _, header = X.read_place_weights(str(new / config[X.KEY_WEIGHTS_PATH]))
    with pytest.raises(ValueError):
        X.check_weights_belong_to_building_file(header, str(old / "workplace_potentials.gpkg"))

    loaded = B.load_potentials(str(building_file))
    baseline = B.load_potentials(str(old / "workplace_potentials.gpkg"))
    sums = loaded[B.POTENTIAL_COLUMNS].sum()
    before = baseline[B.POTENTIAL_COLUMNS].sum()
    with caplog.at_level(logging.INFO):
        for column in B.POTENTIAL_COLUMNS:
            logging.getLogger(__name__).info("regional sum %s: 2025b %.2f, 2025c %.2f", column, before[column],
                                             sums[column])
    assert len(caplog.records) >= len(B.POTENTIAL_COLUMNS)
    assert (sums > 0).all()
    # The work weights keep the 2025 municipal totals (the retail rule changes retail, not work).
    assert sums["potential_work"] == pytest.approx(before["potential_work"], rel=1e-9)
    assert sums["potential_retail_daily"] < before["potential_retail_daily"]
