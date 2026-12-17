import csv
import gzip
import hashlib
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest

from braunschweig.matsim.scenario import sumo_params


def _inputs(tmp_path):
    network = tmp_path / "native.xml.gz"
    features = tmp_path / "native-ft.csv.gz"
    with gzip.open(network, "wt", encoding="utf-8") as target:
        target.write('''<network><nodes><node id="a" x="0.0" y="0.0"/>
<node id="b" x="100.0" y="0.0"/></nodes><links capperiod="01:00:00">
<link id="home" from="a" to="b" length="100.0" capacity="1500.0" freespeed="7.5" permlanes="1.0" modes="car,bus">
<attributes><attribute name="allowed_speed" class="java.lang.Double">8.33</attribute>
<attribute name="type" class="java.lang.String">highway.residential</attribute>
<attribute name="origid" class="java.lang.String">345</attribute></attributes></link>
<link id="bus-only" from="b" to="a" length="100.0" capacity="450.0" freespeed="5.0" permlanes="1.0" modes="bus"/>
</links></network>''')
    with gzip.open(features, "wt", encoding="utf-8", newline="") as target:
        writer = csv.writer(target)
        writer.writerow(("linkId", "highway_type", "junction_type", "speed", "num_lanes", "length", "curvature",
                         "is_merging_into", "is_primary_or_higher", "is_secondary_or_higher", "junction_inc_lanes",
                         "num_to_links", "num_conns", "num_response", "num_foes", "num_left", "num_right",
                         "num_straight", "change_speed", "change_num_lanes", "priority_lower", "priority_equal",
                         "priority_higher", "is_link", "is_motorway"))
        writer.writerow(("home", "residential", "priority", 8.33, 1, 100, 0, "", 0, 0, 1, 0, 0, 0, 0,
                         0, 0, 0, 0, 0, 0, 1, 0, 0, 0))
    return SimpleNamespace(network_path=network, features_path=features,
                           output_path=tmp_path / "output.xml.gz", classpath="matsim.jar")


def _read(path):
    with gzip.open(path, "rb") as source:
        return ET.parse(source)


def test_native_is_a_byte_identical_copy(tmp_path):
    inputs = _inputs(tmp_path)
    original = inputs.network_path.read_bytes()
    result = sumo_params.apply(None, **vars(inputs), params="native", hbs=False)
    assert inputs.output_path.read_bytes() == inputs.network_path.read_bytes() == original
    assert result["passes"] == {}
    assert result["network_input_sha256"] == hashlib.sha256(original).hexdigest()
    assert str(tmp_path) not in str(result)


def _model(output_capacity=800, *, warning=None, omit_speed_marker=False):
    def run(context, entry_point, arguments, *, class_path, cwd, stdout, vm_arguments):
        options = dict(zip(arguments[arguments.index("--network")::2],
                           arguments[arguments.index("--network") + 1::2]))
        assert entry_point == sumo_params.APPLY_NETWORK_PARAMS_CLASS
        assert class_path == "matsim.jar"
        tree = _read(Path(options["--network"]))
        [link] = tree.findall("./links/link")
        assert link.get("id") == "home"
        is_hbs = options["--model"] == sumo_params.HBS_MODEL_CLASS
        if is_hbs:
            assert "--decrease-only" in arguments
            assert options["--road-types"] == "residential,living_street"
            assert options["--capacity-bounds"] == "0.3"
            assert arguments[0] == "capacity"
            link.set("capacity", str(output_capacity))
        else:
            assert options["--model"] == sumo_params.BERLIN_MODEL_CLASS
            assert arguments[:2] == ["freespeed", "capacity"]
            link.set("freespeed", "5.5")
            link.set("capacity", "1000")
            if not omit_speed_marker:
                ET.SubElement(link.find("attributes"), "attribute", name="speed_factor").text = "5.5"
            stdout.write(b"WARN ApplyNetworkParams: Increasing capacity per lane on home (residential, priority) "
                         b"from 700.0 to 1000.0\n")
        if warning:
            stdout.write(warning.encode() + b"\n")
        stdout.write(f"WARN ApplyNetworkParams: Observed {int(not is_hbs)} warnings out of 1 links\n".encode())
        with gzip.open(options["--output"], "wb") as target:
            tree.write(target, encoding="utf-8")
    return run


@pytest.mark.parametrize("params", ["berlin", "native"])
def test_hbs_is_separate_and_only_changes_residential_road_capacity(tmp_path, monkeypatch, params):
    inputs = _inputs(tmp_path)
    original = inputs.network_path.read_bytes()
    monkeypatch.setattr(sumo_params.java, "run", _model())
    result = sumo_params.apply(None, **vars(inputs), params=params, hbs=True)
    assert inputs.network_path.read_bytes() == original
    home, bus = _read(inputs.output_path).findall("./links/link")
    assert float(home.get("capacity")) == 800
    assert float(home.get("freespeed")) == (5.5 if params == "berlin" else 7.5)
    assert home.get("modes") == "car,bus"
    assert home.find("attributes/attribute[@name='origid']").text == "345"
    assert bus.attrib == _read(inputs.network_path).find("./links/link[@id='bus-only']").attrib
    assert result["passes"]["hbs"]["capacity_decreased_links"] == 1
    if params == "berlin":
        assert result["passes"]["berlin"]["bound_warnings"]["capacity_lower"] == 1


@pytest.mark.parametrize(("params", "fake", "message"), [
    ("native", {"output_capacity": 1501}, "increased capacity"),
    ("berlin", {"omit_speed_marker": True}, "speed_factor"),
    ("berlin", {"warning": "WARN ApplyNetworkParams: Error processing link home"}, "Error processing link"),
])
def test_rejects_successful_java_exit_with_bad_model_result(tmp_path, monkeypatch, params, fake, message):
    inputs = _inputs(tmp_path)
    inputs.output_path.write_bytes(b"previous result")
    monkeypatch.setattr(sumo_params.java, "run", _model(**fake))
    with pytest.raises(ValueError, match=message):
        sumo_params.apply(None, **vars(inputs), params=params, hbs=True)
    assert inputs.output_path.read_bytes() == b"previous result"


def test_unsupported_berlin_junction_is_reported_and_can_still_take_hbs(tmp_path, monkeypatch, caplog):
    inputs = _inputs(tmp_path)
    with gzip.open(inputs.features_path, "rt", encoding="utf-8") as source:
        features = source.read()
    with gzip.open(inputs.features_path, "wt", encoding="utf-8") as target:
        target.write(features.replace(",priority,", ",dead_end,"))
    monkeypatch.setattr(sumo_params.java, "run", _model())
    report = sumo_params.apply(None, **vars(inputs), params="berlin", hbs=True)
    assert report["applicability"]["berlin_unsupported_junctions"] == {"dead_end": 1}
    assert report["applicability"]["berlin_unsupported_share"] == 1.0
    assert "dead_end" in caplog.text
    assert report["passes"]["berlin"]["eligible_links"] == 0
    assert report["passes"]["hbs"]["capacity_decreased_links"] == 1


def test_lane_mismatch_is_rejected_before_java(tmp_path):
    inputs = _inputs(tmp_path)
    tree = _read(inputs.network_path)
    tree.find("./links/link").set("permlanes", "2.0")
    with gzip.open(inputs.network_path, "wb") as target:
        tree.write(target, encoding="utf-8")
    with pytest.raises(ValueError, match="home.*num_lanes.*permlanes"):
        sumo_params.apply(None, **vars(inputs), params="berlin", hbs=False)
    assert not inputs.output_path.exists()


@pytest.mark.parametrize(("junction", "field", "invalid"), [
    ("priority", "priority_higher", None),
    ("right_before_left", "length", ""),
    ("traffic_light", "is_motorway", "NaN"),
    ("traffic_light", "num_foes", "Infinity"),
    ("priority", "change_speed", "1_0"),
])
def test_berlin_rejects_bad_predictor_input_before_java(tmp_path, monkeypatch, junction, field, invalid):
    inputs = _inputs(tmp_path)
    with gzip.open(inputs.features_path, "rt", encoding="utf-8", newline="") as source:
        [row] = csv.DictReader(source)
    row["junction_type"] = junction
    if invalid is None:
        del row[field]
    else:
        row[field] = invalid
    with gzip.open(inputs.features_path, "wt", encoding="utf-8", newline="") as target:
        writer = csv.DictWriter(target, row.keys())
        writer.writeheader()
        writer.writerow(row)

    def unexpected_java(*args, **kwargs):
        pytest.fail("Invalid Berlin input reached Java")

    monkeypatch.setattr(sumo_params.java, "run", unexpected_java)
    with pytest.raises(ValueError, match=rf"Link 'home' has invalid {field}:"):
        sumo_params.apply(None, **vars(inputs), params="berlin", hbs=False)
    assert not inputs.output_path.exists()
