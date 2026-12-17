import gzip
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import MagicMock
from xml import sax
from xml.etree import ElementTree as ET

import pytest

from braunschweig.matsim.scenario import sumo_import


_SUMO = """<net>
  <edge id="-11#2" from="cluster_3_4" to="2">
    <lane id="-11#2_0" allow="bus"><param key="origId" value="11"/></lane>
    <param key="origFrom" value="3"/>
  </edge>
  <junction id="cluster_3_4"><param key="origId" value="3 4"/></junction>
</net>
"""
_NATIVE = """<network>
  <attributes><attribute name="coordinateReferenceSystem">EPSG:25832</attribute></attributes>
  <links><link id="-11#2" from="cluster_3_4" to="2" modes=""/></links>
</network>
"""


@pytest.fixture
def conversion(tmp_path, monkeypatch):
    osm_path = tmp_path / "source roads.osm.gz"
    osm_path.touch()
    types = (tmp_path / "base type.xml", tmp_path / "urban type.xml")
    for path in types:
        path.touch()
    output_dir = tmp_path / "network files"
    options = dict(
        osm_path=osm_path, output_dir=output_dir, binary=str(tmp_path / "SUMO tools" / "netconvert"),
        type_files=tuple(map(str, types)), classpath="classpath-as-string", crs="EPSG:25832",
        fast_cleaner=False,
    )
    context = object()

    def netconvert(cmd, *, cwd, stdout, stderr):
        assert stderr == subprocess.STDOUT
        assert cwd == output_dir
        assert cmd[0] == options["binary"]
        assert cmd[cmd.index("--type-files") + 1] == ",".join(options["type_files"])
        assert cmd[cmd.index("--osm-files") + 1] == str(osm_path)
        assert cmd[cmd.index("--geometry.remove") + 1] == "false"
        assert "bus" in cmd[cmd.index("--keep-edges.by-vclass") + 1].split(",")
        for flag in "--remove-edges.isolated", "--dismiss-vclasses", "--ignore-errors":
            assert flag not in cmd
        Path(cmd[cmd.index("--output-file") + 1]).write_text(_SUMO, encoding="utf-8")
        Path(cmd[cmd.index("--junctions.join-output") + 1]).write_text(
            '<nodes><join nodes="3 4"/></nodes>', encoding="utf-8",
        )
        stdout.write(b"Warning: Ignoring restriction relation '30'.\n")
        process = MagicMock()
        process.__enter__.return_value.wait.return_value = 0
        return process

    def run_java(ctx, entry_point, *, arguments, class_path, cwd, stdout):
        assert ctx is context
        assert entry_point == str(sumo_import.CONVERTER_SOURCE)
        assert class_path == options["classpath"]
        assert cwd == output_dir
        source, conversion_source, network, features, geometry, crs = arguments
        assert crs == "EPSG:25832"
        assert conversion_source == source
        assert source.read_text(encoding="utf-8") == _SUMO
        with gzip.open(network, "wt", encoding="utf-8") as stream:
            stream.write(_NATIVE)
        with gzip.open(features, "wt", encoding="utf-8") as stream:
            stream.write("linkId,num_lanes\n-11#2,1\n")
        geometry.write_text('LinkId,Geometry\n-11#2,"(1,2),(3,4)"\n', encoding="utf-8")
        stdout.write(b"SUMO_IMPORT_CLEANER 1 1\n")

    monkeypatch.setattr(sumo_import.subprocess, "Popen", netconvert)
    monkeypatch.setattr(sumo_import.java, "run", run_java)
    return context, options, run_java


def test_convert_preserves_native_rows_and_reports_source_files(conversion):
    context, options, _ = conversion
    result = sumo_import.convert(context, **options)
    json.dumps(result)
    files = {key: options["output_dir"] / name for key, name in result["files"].items()}
    for path in files.values():
        assert path.is_file()
    assert files["sumo_network"].name == "sumo.net.xml"
    assert files["sumo_network"].read_text(encoding="utf-8") == _SUMO
    assert files["native_network"].name == "sumo-native.xml.gz"
    with gzip.open(files["native_network"], "rt", encoding="utf-8") as stream:
        assert stream.read() == _NATIVE
    assert files["features"].name == "sumo-native-ft.csv.gz"
    assert files["link_geometries"].name == "sumo-native-linkGeometries.csv"
    counts = result["counts"]
    assert counts["sumo_edges"] == counts["matsim_links"] == counts["features_rows"] == 1
    assert counts["link_geometries_rows"] == counts["joined_junctions"] == 1
    assert counts["sumo_edges_with_original_endpoints"] == counts["matsim_cleaner_removed_links"] == 1
    assert counts["netconvert_warnings"] == counts["netconvert_restriction_warnings"] == 1


def test_parallel_pt_failure_stops_netconvert_before_publishing(conversion, monkeypatch):
    context, options, _ = conversion
    process = MagicMock()
    process.__enter__.return_value = process
    launch = MagicMock(return_value=process)
    monkeypatch.setattr(sumo_import.subprocess, "Popen", launch)

    def failed_pt():
        launch.assert_called_once()
        process.wait.assert_not_called()
        raise RuntimeError("pt2matsim failed")

    with pytest.raises(RuntimeError, match="pt2matsim failed"):
        sumo_import.convert(context, **options, run_pt=failed_pt)
    process.kill.assert_called_once()
    assert not (options["output_dir"] / "sumo.net.xml").exists()


def test_fast_cleaner_matches_installed_matsim_on_directed_components(tmp_path):
    """Compare every remaining link, mode and node, including ties and one-way bridges."""
    cp = os.environ.get("SUMO_MATSIM_CLASSPATH")
    if not cp:
        pytest.skip("Set SUMO_MATSIM_CLASSPATH to the converter's MATSim classpath")
    probe = Path(__file__).parent / "fixtures" / "sumo_comparison" / "CompareCleaners.java"
    java = os.environ.get("JAVA_HOME")
    executable = str(Path(java) / "bin/java") if java else "java"
    subprocess.run([executable, "-cp", cp, "-m", "jdk.compiler/com.sun.tools.javac.Main",
                    "-proc:none", "-d", str(tmp_path), "-cp", cp,
                    str(sumo_import.CLEANER_SOURCE), str(probe)], check=True)

    def run(fast):
        prefix = str(tmp_path)
        paths = (prefix, cp) if fast else (cp, prefix)
        output = subprocess.check_output(
            [executable, "-Xmx512m", "-cp", os.pathsep.join(paths), "CompareCleaners", str(fast)],
            text=True, errors="replace")
        return [s for s in output.splitlines() if s.startswith("RESULT ")]

    expected = run(False)
    assert expected and run(True) == expected


@pytest.mark.parametrize(
    ("defect", "message"),
    [
        ("wrong_directions", "same directed endpoints"),
        ("duplicate_features", "duplicate link ID"),
        ("missing_geometry", "1 missing"),
    ],
)
def test_inconsistent_retry_keeps_previous_outputs(conversion, monkeypatch, defect, message):
    context, options, run_java = conversion
    good = sumo_import.convert(context, **options)
    paths = [options["output_dir"] / good["files"][key]
             for key in ("sumo_network", "native_network", "features", "link_geometries")]
    previous_bytes = [path.read_bytes() for path in paths]

    def inconsistent_java(*args, arguments, **kwargs):
        run_java(*args, arguments=arguments, **kwargs)
        _, _, network, features, geometry, _ = arguments
        if defect == "wrong_directions":
            with gzip.open(network, "wt", encoding="utf-8") as stream:
                stream.write(_NATIVE.replace('to="2"', 'to="3"'))
        elif defect == "duplicate_features":
            with gzip.open(features, "at", encoding="utf-8") as stream:
                stream.write("-11#2,1\n")
        else:
            geometry.write_text("LinkId,Geometry\n", encoding="utf-8")

    monkeypatch.setattr(sumo_import.java, "run", inconsistent_java)
    with pytest.raises(ValueError, match=message):
        sumo_import.convert(context, **options)
    assert [path.read_bytes() for path in paths] == previous_bytes


def test_netconvert_failure_stops_before_java(conversion, monkeypatch):
    context, options, _ = conversion

    def failed_netconvert(cmd, *, stdout, **kwargs):
        stdout.write(b"Error: invalid OSM input\n")
        process = MagicMock()
        process.__enter__.return_value.wait.return_value = 1
        return process

    def unexpected_java(*args, **kwargs):
        pytest.fail("The JVM must not run after netconvert fails")

    monkeypatch.setattr(sumo_import.subprocess, "Popen", failed_netconvert)
    monkeypatch.setattr(sumo_import.java, "run", unexpected_java)
    with pytest.raises(RuntimeError, match="netconvert exited with code 1"):
        sumo_import.convert(context, **options)
    assert "invalid OSM input" in (options["output_dir"] / "sumo-netconvert.log").read_text(encoding="utf-8")


@pytest.mark.parametrize(("kind", "alias"), [
    ("highway.busway", "highway.unclassified"),
    ("railway.tram", "highway.unclassified"),
    ("highway.pedestrian", "highway.service"),
    ("highway.footway", "highway.service"),
])
def test_capacity_alias_preserves_permissions_and_raw_type(tmp_path, kind, alias):
    source = tmp_path / "sumo.net.xml"
    source.write_text(
        f'<net><type id="{kind}" allow="bus" speed="27.78"/>'
        '<type id="highway.unclassified" speed="13.89"/>'
        f'<edge id="205" from="103" to="921" type="{kind}">'
        '<lane id="205_0" allow="bus"><param key="origId" value="205"/></lane></edge></net>',
        encoding="utf-8",
    )
    _, fallback_types, counts = sumo_import._read_sumo_edges(source)
    assert counts["matsim_capacity_class_fallbacks"] == {kind: 1}
    aliased = tmp_path / "sumo-for-matsim.net.xml"
    with aliased.open("wb") as stream:
        sax.parse(str(source), sumo_import._CapacityTypeAliases(stream, fallback_types))
    net = ET.parse(aliased)
    busway = net.find("edge[@id='205']")
    type_id = busway.get("type")
    assert type_id.startswith(alias + "|")
    assert net.find(f"type[@id='{type_id}']").get("speed") == "27.78"
    assert net.find("type[@id='highway.unclassified']").get("speed") == "13.89"
    assert busway.find("lane").get("allow") == "bus"
    assert busway.find("lane/param[@key='origId']").get("value") == "205"
    assert ET.parse(source).find("edge[@id='205']").get("type") == kind
