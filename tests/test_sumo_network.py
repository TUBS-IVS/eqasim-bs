"""Exercise the data handoff between the two converters without a regional run."""

import csv
import gzip

import pytest

from braunschweig.matsim.scenario import sumo_network


def test_detailed_export_retains_native_shapes_and_namespaces_pt_links(tmp_path):
    """The PT converter reuses numeric IDs that can also occur in SUMO."""
    network = tmp_path / "combined.xml.gz"
    native = tmp_path / "sumo-native-linkGeometries.csv"
    detailed = tmp_path / "detailed_network.csv"
    with gzip.open(network, "wt", encoding="utf-8") as stream:
        stream.write('<network><links><link id="1"/><link id="supplement_1"/></links></network>')
    native.write_text('LinkId,Geometry\n1,"(1.0,2.0),(2.0,3.0),(4.5,6.0)"\n-2,"(1,2),(3,4)"\n',
                      encoding="utf-8")
    detailed.write_text('LinkId,Geometry\n1,"LINESTRING(4 5,6 7)"\n2,"LINESTRING(4 5,6 7)"\n',
                        encoding="utf-8")
    sumo_network.write_geometry(network, native, detailed)
    with detailed.open(encoding="utf-8", newline="") as stream:
        assert list(csv.reader(stream)) == [
            ["LinkId", "Geometry"],
            ["1", "LINESTRING(1.0 2.0,2.0 3.0,4.5 6.0)"],
            ["supplement_1", "LINESTRING(4 5,6 7)"],
        ]


def test_native_geometry_gaps_fail_instead_of_using_an_unrelated_road(tmp_path):
    network = tmp_path / "combined.xml.gz"
    native = tmp_path / "sumo-native-linkGeometries.csv"
    detailed = tmp_path / "detailed_network.csv"
    with gzip.open(network, "wt", encoding="utf-8") as stream:
        stream.write('<network><links><link id="7"/></links></network>')
    native.write_text("LinkId,Geometry\n", encoding="utf-8")
    detailed.write_text('LinkId,Geometry\n7,"LINESTRING(4 5,6 7)"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="missing.*7"):
        sumo_network.write_geometry(network, native, detailed)
