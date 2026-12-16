"""The OSM location stage reads every education site (ADR-0229 "Every education site is read", #748).

Synthetic tests run ``eqasim_common.data.osm.locations.execute`` on small municipalities with a fake
``pyrosm`` that mimics its keep-filter (a feature matches when ANY filter key has a listed value):
``get_buildings`` reads ways and relations and can raise like pyrosm does on a relation without
geometry; ``get_data_by_custom_criteria`` returns the ways only or the nodes only. Coordinates are
metres in EPSG:25832.

The data-gated tests read real OSM chunks: set ``EQASIM_OSM_CHUNK_DIR`` to the cache folder of
``eqasim_common.data.osm.chunked`` (the folder holding ``<commune_id>.osm.pbf``).
"""
import importlib
import json
import os
import sys
import types
import warnings
from pathlib import Path

import geopandas as gpd
import pytest
import shapely.geometry as geo

CRS = "EPSG:25832"
SWITCH = "education_osm_read_all_sites"

KINDERGARTEN_WAY = geo.box(0.0, 0.0, 20.0, 20.0)       # 400 m2
NODE_40M_EAST = geo.Point(60.0, 10.0)                 # 40 m from KINDERGARTEN_WAY
NODE_FAR = geo.Point(500.0, 500.0)


class _Context:
    """synpp context double: ``config`` takes the key alone in ``execute``."""

    def __init__(self, stages, config, path):
        self._stages = stages
        self._config = config
        self._path = path

    def stage(self, name, *args, **kwargs):
        return self._stages[name]

    def config(self, name, *args, **kwargs):
        return self._config[name]

    def path(self, name=None):
        return self._path

    def progress(self, iterable, total=None):
        return iterable


def _frame(rows):
    """rows: (geometry, building, amenity[, building:levels]) -> a pyrosm-like GeoDataFrame."""
    return gpd.GeoDataFrame({
        "id": range(1, len(rows) + 1),
        "building": [row[1] for row in rows],
        "amenity": [row[2] for row in rows],
        "building:levels": [row[3] if len(row) > 3 else None for row in rows],
    }, geometry=[row[0] for row in rows], crs=CRS)


def _matches(frame, custom_filter):
    keep = None
    for key, values in custom_filter.items():
        if key not in frame:
            continue
        hit = frame[key].isin([value for value in values if value is not True])
        if True in values:
            hit = hit | frame[key].notna()
        keep = hit if keep is None else keep | hit
    return frame[keep] if keep is not None else frame.iloc[0:0]


def _is_education_filter(custom_filter):
    buildings = custom_filter.get("building", [])
    return "kindergarten" in buildings and "hotel" not in buildings


class _Chunk:
    def __init__(self, ways=(), nodes=(), broken_relation=False, failing_read=None):
        self.ways = list(ways)
        self.nodes = list(nodes)
        self.broken_relation = broken_relation
        self.failing_read = failing_read  # "ways" or "nodes": that get_data_by_custom_criteria read raises


def _fake_pyrosm(chunks, calls):
    class _FakeOSM:
        def __init__(self, path):
            self.chunk = chunks[Path(path).name.split(".")[0]]

        def get_buildings(self, custom_filter):
            calls.append(("get_buildings", dict(custom_filter)))
            if not _is_education_filter(custom_filter):
                return None
            if self.chunk.broken_relation:
                # pyrosm prepare_relation_gdf: a relation without geometry -> frame without CRS
                raise AttributeError("'DataFrame' object has no attribute 'crs'")
            return _matches(_frame(self.chunk.ways), custom_filter) if self.chunk.ways else None

        def get_data_by_custom_criteria(self, custom_filter, keep_nodes=True, keep_ways=True,
                                        keep_relations=True, **kwargs):
            calls.append(("custom", dict(custom_filter), keep_nodes, keep_ways, keep_relations))
            if not _is_education_filter(custom_filter):
                return None
            if keep_nodes and not keep_ways and not keep_relations:
                rows, read = self.chunk.nodes, "nodes"
            elif keep_ways and not keep_nodes and not keep_relations:
                rows, read = self.chunk.ways, "ways"
            else:
                raise AssertionError("unexpected element selection")
            if self.chunk.failing_read == read:
                raise KeyError("tags")  # pyrosm raises KeyError/AttributeError on a failing read
            return _matches(_frame(rows), custom_filter) if rows else None

    return types.SimpleNamespace(OSM=_FakeOSM)


def _zones(n):
    return gpd.GeoDataFrame(
        {"commune_id": ["ABCD"[i] for i in range(n)], "iris_id": ["ABCD"[i] + "0" for i in range(n)]},
        geometry=[geo.box(-1000.0 + 3000.0 * i, -1000.0, 1000.0 + 3000.0 * i, 1000.0) for i in range(n)], crs=CRS)


def _run(monkeypatch, tmp_path, chunks, enabled=True, node_duplicate_distance_meters=50.0, childcare=False):
    calls = []
    monkeypatch.setitem(sys.modules, "pyrosm", _fake_pyrosm(chunks, calls))
    # setitem first so the undo also removes the module imported below when it was absent before
    monkeypatch.setitem(sys.modules, "eqasim_common.data.osm.locations", None)
    monkeypatch.delitem(sys.modules, "eqasim_common.data.osm.locations")
    module = importlib.import_module("eqasim_common.data.osm.locations")

    zones = _zones(len(chunks))
    tmp_path.mkdir(parents=True, exist_ok=True)
    context = _Context({"data.spatial.iris": zones, "eqasim_common.data.osm.chunked": list(chunks),
                        "data.spatial.municipalities": zones},
                       {SWITCH: enabled, "education_node_duplicate_distance_meters": node_duplicate_distance_meters,
                        "kita_service_areas": childcare},
                       str(tmp_path))
    result = module.execute(context)
    with open(os.path.join(str(tmp_path), "osm_locations_report.json"), encoding="utf-8") as handle:
        report = json.load(handle)
    return module, result, report, calls


def _education(result):
    return result[result["location_type"] == "education"]


def test_childcare_keeps_site_geometry_before_centroid_reduction(monkeypatch, tmp_path):
    chunks = {"A": _Chunk(ways=[(KINDERGARTEN_WAY, None, "kindergarten")])}
    _, off, _, _ = _run(monkeypatch, tmp_path / "off", chunks)
    _, on, _, _ = _run(monkeypatch, tmp_path / "on", chunks, childcare=True)
    assert "kita_shape" not in off
    assert _education(on).kita_shape.item() == KINDERGARTEN_WAY.wkb
    assert _education(on).geometry.item() == _education(off).geometry.item()


def _shift(geometry, dx):
    from shapely import affinity
    return affinity.translate(geometry, xoff=dx)


def test_chunk_with_broken_relation_is_retried_without_relations(monkeypatch, tmp_path):
    chunks = {"A": _Chunk(ways=[(KINDERGARTEN_WAY, None, "kindergarten")], broken_relation=True)}

    _, result, _, calls = _run(monkeypatch, tmp_path, chunks)

    education = _education(result)
    assert education["amenity"].tolist() == ["kindergarten"]
    assert education["area"].tolist() == [400.0]
    # the retry asked for ways only
    assert any(call[0] == "custom" and call[2:] == (False, True, False) for call in calls)


def test_retry_is_counted_and_logged_as_fallback(monkeypatch, tmp_path, capsys):
    chunks = {"A": _Chunk(ways=[(KINDERGARTEN_WAY, None, "kindergarten")], broken_relation=True),
              "B": _Chunk(ways=[(_shift(KINDERGARTEN_WAY, 3000.0), "school", None)])}

    _, result, report, _ = _run(monkeypatch, tmp_path, chunks)
    output = capsys.readouterr().out

    assert sorted(_education(result)["commune_id"]) == ["A", "B"]
    counts = report["by_location_type"]["education"]
    assert (counts["chunks_primary"], counts["chunks_retried"], counts["chunks_empty"]) == (1, 1, 0)
    # leisure/work chunks have no POI here: empty, never retried
    assert report["by_location_type"]["work"]["chunks_retried"] == 0
    assert report["by_location_type"]["work"]["chunks_empty"] == 2
    # 1 of 2 chunks with education POIs needed the fallback: above the warning rate
    warnings_lines = [line for line in output.splitlines() if "WARNING" in line and "education" in line]
    assert warnings_lines and "without relations" in warnings_lines[0]


def test_education_nodes_are_read(monkeypatch, tmp_path):
    chunks = {"A": _Chunk(nodes=[(NODE_FAR, None, "school"), (geo.Point(-300.0, 0.0), "kindergarten", None, "3")])}

    _, result, report, calls = _run(monkeypatch, tmp_path, chunks)

    education = _education(result).sort_values("floors")
    assert education.geometry.geom_type.tolist() == ["Point", "Point"]
    assert education["area"].tolist() == [0.0, 0.0]
    assert education["floors"].tolist() == [2, 3]  # default floors, building:levels
    assert report["education_nodes"]["read"] == 2
    assert report["education_nodes"]["dropped_as_duplicates"] == 0
    # a chunk with education nodes and no way or relation has POIs: it is not reported empty
    counts = report["by_location_type"]["education"]
    assert (counts["chunks_nodes_only"], counts["chunks_empty"]) == (1, 0)
    # nodes are read for the education filter only
    node_reads = [call[1] for call in calls if call[0] == "custom" and call[2]]
    assert len(node_reads) == 1 and _is_education_filter(node_reads[0])


@pytest.mark.parametrize("distance, kept_x, dropped", [
    (50.0, [10.0, 80.0], 1),  # the default: the 40 m node is a duplicate, the 60 m node is kept
    (70.0, [10.0], 2),        # education_node_duplicate_distance_meters reaches the rule: both are duplicates
])
def test_node_within_the_duplicate_distance_of_same_type_feature_is_a_duplicate(
        monkeypatch, tmp_path, distance, kept_x, dropped):
    chunks = {"A": _Chunk(ways=[(KINDERGARTEN_WAY, "kindergarten", None)],
                          nodes=[(NODE_40M_EAST, None, "kindergarten"),
                                 (geo.Point(80.0, 10.0), None, "kindergarten")])}  # 60 m away

    _, result, report, _ = _run(monkeypatch, tmp_path, chunks, node_duplicate_distance_meters=distance)

    education = _education(result)
    assert sorted(education.geometry.x) == kept_x  # the way's centroid (x 10) and the kept nodes
    assert report["education_nodes"] == {"read": 2, "dropped_as_duplicates": dropped, "kept": 2 - dropped}
    assert report["node_duplicate_distance_meters"] == distance


@pytest.mark.parametrize("failing_read, counter", [
    ("ways", "retry_errors"),               # the read without relations raises as well
    ("nodes", "education_node_read_errors"),
])
def test_read_errors_are_counted_and_warned_with_their_rate(monkeypatch, tmp_path, capsys, failing_read, counter):
    chunks = {"A": _Chunk(ways=[(KINDERGARTEN_WAY, None, "kindergarten")], nodes=[(NODE_FAR, None, "school")],
                          broken_relation=failing_read == "ways", failing_read=failing_read),
              "B": _Chunk(ways=[(_shift(KINDERGARTEN_WAY, 3000.0), "school", None)])}

    _, _, report, _ = _run(monkeypatch, tmp_path, chunks)
    output = capsys.readouterr().out

    errors = report["by_location_type"]["education"][counter] if counter == "retry_errors" else report[counter]
    assert errors == 1
    # 1 of the 2 education chunks hit the error: a WARNING with that rate
    warning_lines = [line for line in output.splitlines() if "WARNING" in line and "error" in line]
    assert len(warning_lines) == 1 and "50.0%" in warning_lines[0]


def test_node_near_other_type_feature_is_kept(monkeypatch, tmp_path):
    chunks = {"A": _Chunk(ways=[(KINDERGARTEN_WAY, "kindergarten", None)],
                          nodes=[(NODE_40M_EAST, None, "school")])}

    _, result, report, _ = _run(monkeypatch, tmp_path, chunks)

    assert len(_education(result)) == 2
    assert report["education_nodes"]["dropped_as_duplicates"] == 0


def test_childcare_counts_as_kindergarten(monkeypatch, tmp_path):
    from eqasim_common.locations import education

    site = geo.box(100.0, 100.0, 200.0, 200.0)       # childcare grounds, 10,000 m2
    building = geo.box(110.0, 110.0, 130.0, 130.0)   # its own kindergarten building, 400 m2
    chunks = {"A": _Chunk(ways=[(site, None, "childcare"), (building, "kindergarten", None),
                                (KINDERGARTEN_WAY, "yes", "childcare")])}
    _, result, report, _ = _run(monkeypatch, tmp_path / "osm", chunks)
    assert report["childcare_rows"] == 2

    out = tmp_path / "education"
    out.mkdir()
    context = _Context({"eqasim_common.data.osm.locations": result, "data.spatial.municipalities": _zones(1)},
                       {"education_sites_counted_once": True, SWITCH: True}, str(out))
    pool = education.execute(context)
    real = pool[~pool["fake"]]

    # the childcare grounds are a kindergarten site with an own building: dropped (ADR-0229 rule);
    # the building=yes childcare way is a kindergarten of its own (400 m2 x 2 floors)
    assert sorted(zip(real["education_type"].astype(str), real["weight"])) == [
        ("kindergarten", 800.0), ("kindergarten", 800.0)]


def test_node_is_never_a_site_or_own_building():
    from eqasim_common.data.osm import education_sites

    building = geo.box(0.0, 0.0, 20.0, 20.0)
    site = geo.box(-50.0, -50.0, 50.0, 50.0)
    frame = _frame([
        (site, None, "school"),                                       # school site ...
        (geo.Point(5.0, 5.0), "school", None),                        # ... with only a school NODE inside
        (building, "kindergarten", None),                             # kindergarten building ...
        (building.representative_point(), None, "kindergarten"),      # ... and a node on its very point
    ])

    flags = education_sites.flag_education_sites_with_buildings(frame)

    assert not flags.any()


def test_switch_off_reproduces_old_behaviour_without_counter_moves_or_warnings(monkeypatch, tmp_path, capsys):
    chunks = {"A": _Chunk(ways=[(KINDERGARTEN_WAY, None, "kindergarten")], broken_relation=True,
                          nodes=[(NODE_FAR, None, "school")]),
              "B": _Chunk(ways=[(_shift(KINDERGARTEN_WAY, 3000.0), "school", None),
                                (_shift(NODE_FAR.buffer(10.0), 3000.0), None, "childcare")],
                          nodes=[(_shift(NODE_FAR, 3000.0), None, "kindergarten")])}

    school_with_childcare = (_shift(geo.box(200.0, 0.0, 240.0, 40.0), 3000.0), "school", "childcare")  # 1,600 m2
    chunks["B"].ways.append(school_with_childcare)

    module, result, report, calls = _run(monkeypatch, tmp_path / "osm", chunks, enabled=False)
    output = capsys.readouterr().out

    # old behaviour: broken chunk A lost, no nodes, no childcare read -> only B's two school ways
    education = _education(result)
    assert education["commune_id"].tolist() == ["B", "B"] and education["building"].tolist() == ["school", "school"]
    assert sorted(education["area"]) == [400.0, 1600.0]
    assert [call for call in calls if call[0] == "custom"] == []
    assert [call[1] for call in calls if call[0] == "get_buildings"][:2] == [
        module.OSM_FILTERS[0]["filter"], module.OSM_FILTERS[0]["filter"]]
    assert "childcare" not in module.OSM_FILTERS[0]["filter"]["amenity"]
    # counters do not move
    assert report["enabled"] is False
    assert all(counts["chunks_retried"] == 0 for counts in report["by_location_type"].values())
    assert report["education_nodes"] == {"read": 0, "dropped_as_duplicates": 0, "kept": 0}
    assert report["childcare_rows"] == 0
    # no warning names the feature (the existing default-floors warning is not part of it)
    assert not [line for line in output.splitlines()
                if "WARNING" in line and any(word in line for word in ("relation", "node", "childcare"))]

    # education stage with both switches off: building=school + amenity=childcare stays a school
    from eqasim_common.locations import education as education_stage
    out = tmp_path / "education"
    out.mkdir()
    context = _Context({"eqasim_common.data.osm.locations": result, "data.spatial.municipalities": _zones(2)},
                       {"education_sites_counted_once": False, SWITCH: False}, str(out))
    pool = education_stage.execute(context)
    real = pool[~pool["fake"]]
    assert sorted(zip(real["education_type"].astype(str), real["weight"])) == [("school", 800.0), ("school", 3200.0)]


# --------------------------------------------------------------------------- #
# Data-gated: real municipality chunks
# --------------------------------------------------------------------------- #

_CHUNK_DIR = os.environ.get("EQASIM_OSM_CHUNK_DIR", "")


def _chunk_file(commune_id):
    return Path(_CHUNK_DIR) / ("%s.osm.pbf" % commune_id) if _CHUNK_DIR else None


def _needs_chunks(*commune_ids):
    missing = [c for c in commune_ids if _chunk_file(c) is None or not _chunk_file(c).exists()]
    return pytest.mark.skipif(bool(missing), reason="local-only OSM chunks absent: set EQASIM_OSM_CHUNK_DIR to the "
                              "eqasim_common.data.osm.chunked cache folder holding %s" % ", ".join(missing))


def _read_real_chunk(commune_id):
    import pyrosm
    from eqasim_common.data.osm import education_sites, locations

    education_filter = next(item for item in locations.OSM_FILTERS if item["location_type"] == "education")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        frame, chunk_report = locations.read_chunk_features(
            pyrosm.OSM(str(_chunk_file(commune_id))), education_filter, True, CRS)
    return frame, chunk_report, education_sites.education_types(frame)


LIEBENBURG, SCHLADEN_WERLA, HOHENHAMELN = "031530008008", "031580039039", "031570002002"


@_needs_chunks(LIEBENBURG, SCHLADEN_WERLA)
@pytest.mark.parametrize("commune_id", [LIEBENBURG, SCHLADEN_WERLA])
def test_liebenburg_and_schladen_werla_chunks_have_kindergartens(commune_id):
    frame, chunk_report, education_type = _read_real_chunk(commune_id)

    assert chunk_report["outcome"] == "retried"  # the relation read fails in both chunks
    assert not chunk_report["retry_error"] and not chunk_report["node_read_error"]
    assert (education_type == "kindergarten").sum() > 0


@_needs_chunks(HOHENHAMELN)
def test_hohenhameln_kindergarten_nodes_are_read():
    frame, chunk_report, education_type = _read_real_chunk(HOHENHAMELN)

    assert chunk_report["outcome"] == "primary"
    assert not chunk_report["node_read_error"]
    kindergarten_points = (education_type == "kindergarten") & (frame.geometry.geom_type == "Point")
    assert kindergarten_points.sum() > 0


@_needs_chunks(HOHENHAMELN)
@pytest.mark.parametrize("keep_nodes, keep_ways", [(False, True), (True, False)], ids=["ways_retry", "nodes"])
def test_no_match_on_the_retry_and_node_reads_is_not_an_error(keep_nodes, keep_ways):
    """Real pyrosm: the two reads behind the retry and node error counters return nothing on a no-match.

    Guards the premise of ``retry_error`` / ``node_read_error`` in ``read_chunk_features``: if
    ``get_data_by_custom_criteria`` raised on a plain no-match (as ``get_buildings`` can), every chunk
    without features of a type would be counted as a lost read and warned about in a normal run.
    """
    import pyrosm

    no_match = ["eqasim_test_value_that_no_feature_carries"]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        frame = pyrosm.OSM(str(_chunk_file(HOHENHAMELN))).get_data_by_custom_criteria(
            custom_filter={"building": no_match, "amenity": no_match},
            keep_nodes=keep_nodes, keep_ways=keep_ways, keep_relations=False)

    assert frame is None or len(frame) == 0
