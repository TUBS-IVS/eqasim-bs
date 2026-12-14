"""The synpp stage that loads the committed adult learning venue table (#746, ADR-0227)."""

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import Point, box

from braunschweig.data.schools import adult_learning_venues as V

TABLE_PATH = "braunschweig/adult_education/adult_education_venues.csv"


def _row(site_id, audience, x, y, low="5", mid="10", high="20"):
    row = {c: "" for c in V.VENUE_COLUMNS}
    row.update(site_id=site_id, location_id=V.venue_location_id(site_id), venue_name="v " + site_id,
               venue_type="language", audience=audience, venue_evidence="documented", x_25832=str(x),
               y_25832=str(y), weight_low=low, choice_weight=mid, weight_high=high, source_keys="k1")
    return row


def _write_table(data_path, rows):
    path = data_path / TABLE_PATH
    path.parent.mkdir(parents=True)
    body = pd.DataFrame(rows, columns=list(V.VENUE_COLUMNS)).to_csv(index=False, lineterminator="\n")
    path.write_bytes(("# header line of the committed table\n" + body).encode("utf-8"))   # LF, on every platform
    return path


def _municipalities():
    """Two municipalities side by side: [0, 10000) and [10000, 20000) metres east, 10 km tall."""
    return gpd.GeoDataFrame(
        {"commune_id": ["031010000000", "031530000001"]},
        geometry=[box(0, 0, 10000, 10000), box(10000, 0, 20000, 10000)], crs="EPSG:25832")


class _Context:
    """A synpp context double: ``config`` takes ONE argument as in a real execute() call."""

    def __init__(self, data_path, municipalities, audiences=("general", "professional"), weight="choice_weight"):
        self._config = {"data_path": str(data_path), "education_adult_venues_path": TABLE_PATH,
                        "education_adult_venue_audiences": list(audiences),
                        "education_adult_venue_weight": weight}
        self._municipalities = municipalities

    def config(self, name):
        return self._config[name]

    def stage(self, name):
        assert name == "data.spatial.municipalities"
        return self._municipalities


@pytest.fixture
def table_dir(tmp_path):
    _write_table(tmp_path, [
        _row("a", "general", 2000, 2000, "1", "2", "3"),
        _row("b", "professional", 12000, 3000, "10", "20", "30"),
        _row("c", "restricted", 3000, 3000),
    ])
    return tmp_path


def test_stage_keeps_the_configured_audiences_and_weight(table_dir, caplog):
    caplog.set_level("INFO")
    out = V.execute(_Context(table_dir, _municipalities()))
    assert list(out.columns) == ["location_id", "commune_id", "capacity", "audience", "venue_type",
                                 "venue_evidence", "geometry"]
    assert out.crs.to_epsg() == 25832
    assert dict(zip(out["location_id"], out["capacity"])) == {"adult_a": 2.0, "adult_b": 20.0}   # restricted dropped
    assert out["capacity"].dtype == float
    high = V.execute(_Context(table_dir, _municipalities(), weight="weight_high"))
    assert dict(zip(high["location_id"], high["capacity"])) == {"adult_a": 3.0, "adult_b": 30.0}
    assert (out.geometry.x.tolist(), out.geometry.y.tolist()) == ([2000.0, 12000.0], [2000.0, 3000.0])
    assert "[adult venues] kept 2/3 venues" in caplog.text                   # kept and dropped are observable


def test_unknown_audience_or_weight_column_raises(table_dir):
    with pytest.raises(ValueError, match="audience.*teaching"):
        V.execute(_Context(table_dir, _municipalities(), audiences=("general", "teaching")))
    with pytest.raises(ValueError, match="weight.*choice_weigth"):
        V.execute(_Context(table_dir, _municipalities(), weight="choice_weigth"))


def test_commune_id_from_the_municipality_layer(table_dir):
    out = V.execute(_Context(table_dir, _municipalities())).set_index("location_id")
    assert out.loc["adult_a", "commune_id"] == "031010000000"
    assert out.loc["adult_b", "commune_id"] == "031530000001"


def test_venue_outside_every_municipality_raises(tmp_path):
    _write_table(tmp_path, [_row("inside", "general", 2000, 2000), _row("lost_one", "general", 90000, 2000),
                            _row("lost_two", "professional", 2000, 90000)])
    with pytest.raises(ValueError, match="lost_one, lost_two"):
        V.execute(_Context(tmp_path, _municipalities()))


def test_validate_token_follows_the_file_content(table_dir):
    context = _Context(table_dir, _municipalities())
    first = V.validate(context)
    assert first == V.validate(context)
    path = table_dir / TABLE_PATH
    path.write_bytes(path.read_bytes().replace(b",2,3", b",2,4"))        # one weight changed, same size
    changed = V.validate(context)
    assert changed != first
    assert changed["helpers"] == first["helpers"]
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))         # checkout line endings do not matter
    assert V.validate(context) == changed
