"""Car free speed cap of the road network at build time (ADR-0218).

Defects these tests catch: a cap that also slows rail links, a rewrite that changes bytes outside the capped
``freespeed`` values (attribute order, DOCTYPE, line endings, link attributes), wrong counts in the stage report,
a silent pass over a ``<link `` line the rewrite cannot read, and an OFF switch that still rewrites the network.
"""
from __future__ import annotations

import gzip
import json
import os

import pytest

import matsim.scenario.supply.osm as osm_stage
from braunschweig.matsim.scenario.network_speed_cap import cap_car_freespeed

# 200 km/h, 100 km/h and the 130 km/h cap in m/s as pt2matsim / MATSim write them (Java Double.toString).
_V200 = "55.55555555555556"
_V100 = "27.77777777777778"
_V130 = "36.11111111111111"

_NETWORK_TEMPLATE = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<!DOCTYPE network SYSTEM "http://www.matsim.org/files/dtd/network_v2.dtd">\n'
    '\n'
    '<network>\n'
    '\n'
    '<!-- ====================================================================== -->\n'
    '\n'
    '\t<nodes>\n'
    '\t\t<node id="a" x="0.0" y="0.0" >\n'
    '\t\t</node>\n'
    '\t\t<node id="b" x="2000.0" y="0.0" >\n'
    '\t\t</node>\n'
    '\t</nodes>\n'
    '\n'
    '\t<links capperiod="01:00:00" effectivecellsize="7.5" effectivelanewidth="3.75">\n'
    '\t\t<link id="fast_car" from="a" to="b" length="2000.0" freespeed="{fast_car}" capacity="4000.0"'
    ' permlanes="2.0" oneway="1" modes="car,car_passenger" >\n'
    '\t\t\t<attributes>\n'
    '\t\t\t\t<attribute name="osm:way:highway" class="java.lang.String">motorway</attribute>\n'
    '\t\t\t</attributes>\n'
    '\t\t</link>\n'
    '\t\t<link id="slow_car" from="b" to="a" length="500.0" freespeed="' + _V100 + '" capacity="1000.0"'
    ' permlanes="1.0" oneway="1" modes="car" >\n'
    '\t\t</link>\n'
    '\t\t<link id="rail" from="a" to="b" length="2000.0" freespeed="' + _V200 + '" capacity="9999.0"'
    ' permlanes="1.0" oneway="1" modes="rail,pt" >\n'
    '\t\t</link>\n'
    '\t</links>\n'
    '\n'
    '<!-- ====================================================================== -->\n'
    '\n'
    '</network>\n'
)


def _write_gz(path, text):
    with gzip.open(path, "wb") as handle:
        handle.write(text.encode("utf-8"))


def _read_gz(path):
    with gzip.open(path, "rb") as handle:
        return handle.read().decode("utf-8")


def test_caps_only_fast_car_links_and_keeps_every_other_byte(tmp_path):
    source = tmp_path / "in.xml.gz"
    target = tmp_path / "out.xml.gz"
    _write_gz(source, _NETWORK_TEMPLATE.format(fast_car=_V200))

    counts = cap_car_freespeed(str(source), str(target), 130.0)

    assert _read_gz(target) == _NETWORK_TEMPLATE.format(fast_car=_V130)
    assert counts["car_links_seen"] == 2
    assert counts["car_links_capped"] == 1
    assert counts["capped_length_km"] == pytest.approx(2.0)
    assert counts["max_freespeed_before_kmh"] == pytest.approx(200.0)
    assert counts["max_freespeed_after_kmh"] == pytest.approx(130.0)
    # Deterministic gzip: the same input gives the same bytes (mtime 0, no file name in the header).
    again = tmp_path / "again.xml.gz"
    cap_car_freespeed(str(source), str(again), 130.0)
    assert target.read_bytes() == again.read_bytes()


@pytest.mark.parametrize("bad_cap", [0.0, -130.0])
def test_a_cap_that_is_not_positive_raises(tmp_path, bad_cap):
    source = tmp_path / "in.xml.gz"
    _write_gz(source, _NETWORK_TEMPLATE.format(fast_car=_V200))
    with pytest.raises(ValueError, match="max_freespeed_kmh"):
        cap_car_freespeed(str(source), str(tmp_path / "out.xml.gz"), bad_cap)


def test_an_unparseable_link_line_raises(tmp_path):
    source = tmp_path / "in.xml.gz"
    broken = _NETWORK_TEMPLATE.format(fast_car=_V200).replace(' freespeed="' + _V100 + '"', "")
    _write_gz(source, broken)
    with pytest.raises(ValueError, match="slow_car"):
        cap_car_freespeed(str(source), str(tmp_path / "out.xml.gz"), 130.0)


class _OsmStageContext:
    """synpp ExecuteContext stand-in: ``config(key)`` takes no default, as the real execute-time contract."""

    def __init__(self, path, cap_kmh):
        self._path = str(path)
        self._values = {
            "car_max_freespeed_kmh": cap_kmh,
            "export_detailed_network": False,
            "osm_road_enrichment": False,
            "road_network_builder": "pt2matsim",
        }

    def config(self, key):
        return self._values[key]

    def path(self, name=None):
        return self._path if name is None else os.path.join(self._path, "upstream")

    def stage(self, name):
        assert name == "data.spatial.iris"
        return type("Iris", (), {"crs": "EPSG:25832"})()


@pytest.fixture
def stub_pt2matsim(monkeypatch):
    """Replace the Java calls: the config template step writes a minimal template, the converter the fixture network."""
    pt2matsim_output = gzip.compress(_NETWORK_TEMPLATE.format(fast_car=_V200).encode("utf-8"), mtime=123)

    def run(context, command, arguments):
        if command.endswith("CreateDefaultOsmConfig"):
            with open(os.path.join(context.path(), arguments[0]), "w") as handle:
                handle.write('<module name="OsmConverter">\n'
                             '<param name="outputNetworkFile" value="null" />\n</module>\n')
            return
        assert command.endswith("Osm2MultimodalNetwork")
        with open(os.path.join(context.path(), arguments[0])) as handle:
            config = handle.read()
        output_name = config.split('<param name="outputNetworkFile" value="')[1].split('"')[0]
        with open(os.path.join(context.path(), output_name), "wb") as handle:
            handle.write(pt2matsim_output)

    monkeypatch.setattr(osm_stage.pt2matsim, "run", run)
    return pt2matsim_output


def test_stage_off_leaves_the_pt2matsim_network_unchanged(tmp_path, stub_pt2matsim):
    assert osm_stage.execute(_OsmStageContext(tmp_path, None)) == "network.xml.gz"
    assert (tmp_path / "network.xml.gz").read_bytes() == stub_pt2matsim
    assert sorted(p.name for p in tmp_path.glob("*.xml.gz")) == ["network.xml.gz"]


def test_stage_default_caps_and_writes_the_report(tmp_path, stub_pt2matsim):
    assert osm_stage.execute(_OsmStageContext(tmp_path, 130.0)) == "network.xml.gz"
    assert _read_gz(tmp_path / "network.xml.gz") == _NETWORK_TEMPLATE.format(fast_car=_V130)
    # The intermediate pt2matsim file is gone after a successful cap.
    assert sorted(p.name for p in tmp_path.glob("*.xml.gz")) == ["network.xml.gz"]
    report = json.loads((tmp_path / "supply_osm_report.json").read_text())
    assert report["road_network_builder"] == "pt2matsim"
    assert report["car_max_freespeed_kmh"] == 130.0
    assert report["car_links_seen"] == 2
    assert report["car_links_capped"] == 1
    assert report["capped_length_km"] == pytest.approx(2.0)
    assert report["max_freespeed_before_kmh"] == pytest.approx(200.0)
    assert report["max_freespeed_after_kmh"] == pytest.approx(130.0)


def test_stage_legacy_cap_preserves_network_bytes(tmp_path, stub_pt2matsim):
    legacy_input = tmp_path / "legacy_input.xml.gz"
    legacy_output = tmp_path / "legacy_output.xml.gz"
    legacy_input.write_bytes(stub_pt2matsim)
    cap_car_freespeed(legacy_input, legacy_output, 130.0)

    assert osm_stage.execute(_OsmStageContext(tmp_path, 130.0)) == "network.xml.gz"
    assert (tmp_path / "network.xml.gz").read_bytes() == legacy_output.read_bytes()
    assert not (tmp_path / "supply_osm_links.jsonl.gz").exists()
