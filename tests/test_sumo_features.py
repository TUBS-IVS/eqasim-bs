import csv
import gzip

import pytest

from braunschweig.matsim.scenario import sumo_roads


def test_nan_curvature_uses_only_proven_acos_roundoff(tmp_path):
    # SUMO edge -1025634382#0. The second angle has a cosine of 1.0000000000000002.
    shape = ("95495.50,220331.11 95494.05,220332.72 95483.00,220346.72 95471.95,220360.72 "
             "95421.98,220430.30 95419.88,220434.86 95418.99,220439.57 95419.02,220443.89 "
             "95419.64,220448.43")
    net = tmp_path / "sumo.net.xml"
    net.write_text(f'<net><edge id="A" shape="{shape}"/><edge id="B"/></net>')
    roads = {key: sumo_roads._Road(key, "car", 1, 1200, 15, 15, False) for key in ("A", "B")}
    source, target = tmp_path / "native.csv.gz", tmp_path / "model.csv.gz"
    rows = ("linkId,num_lanes,speed,junction_inc_lanes,change_speed,change_num_lanes,length,curvature\n"
            "A,1,15,1,0,0,142.2,NaN\nB,1,15,1,0,0,80,4.50\n")
    with gzip.open(source, "wt", encoding="utf-8", newline="") as stream:
        stream.write(rows)
    assert sumo_roads._write_features(source, target, roads, {}, repair_curvature=False) == {}
    assert gzip.decompress(target.read_bytes()) == rows.encode()
    assert sumo_roads._write_features(source, target, roads, {}) == {"curvature": 1}
    with gzip.open(target, "rt", encoding="utf-8") as stream:
        first, second = csv.DictReader(stream)
    # Independent sum of atan2 angles is 55.3147747 gon over 142.2 m.
    assert float(first["curvature"]) == pytest.approx(388.9927895, abs=1e-5)
    assert second["curvature"] == "4.50"
    assert gzip.decompress(source.read_bytes()) == rows.encode()
    for bad in ("0,0 1,0 1,1", "0,0 0,0 1,1", "", "1,2 NaN,3 4,5"):
        net.write_text(f'<net><edge id="A" shape="{bad}"/><edge id="B"/></net>')
        with pytest.raises(ValueError, match="curvature.*A"):
            sumo_roads._write_features(source, target, roads, {})


def test_closed_roads_are_removed_from_movement_and_conflict_features(tmp_path):
    # SUMO numbers requests in incLanes order, then by connection within each lane.
    # The XML connection records below deliberately start with edge A instead of B.
    (tmp_path / "sumo.net.xml").write_text('''<net>
        <edge id="A" type="highway.secondary"/>
        <edge id="B" type="highway.residential"/>
        <edge id="X" type="highway.primary_link"/>
        <junction id="J" incLanes="B_0 A_0 A_1 X_0">
            <request index="0" response="001100" foes="101100"/>
            <request index="1" response="100001" foes="110101"/>
            <request index="2" response="000000" foes="000000"/>
            <request index="3" response="010001" foes="100101"/>
            <request index="4" response="111111" foes="111111"/>
            <request index="5" response="000000" foes="000000"/>
        </junction>
        <connection from="A" fromLane="0" to="straight" dir="s"/>
        <connection from="A" fromLane="0" to="closed" dir="l"/>
        <connection from="A" fromLane="1" to="straight" dir="s"/>
        <connection from="A" fromLane="1" to="reverse" dir="t"/>
        <connection from="B" fromLane="0" to="right" dir="R"/>
        <connection from="X" fromLane="0" to="right" dir="r"/>
    </net>''', encoding="utf-8")
    roads = {
        key: sumo_roads._Road(node, modes, lanes, 1200, speed, speed, False)
        for key, node, modes, lanes, speed in (
            ("A", "J", "car", 2, 15), ("B", "J", "car", 1, 10), ("X", "J", "", 1, 20),
            ("straight", "end-s", "car", 1, 11), ("closed", "end-c", "", 3, 25),
            ("reverse", "end-t", "car", 1, 20), ("right", "end-r", "car", 1, 10),
        )
    }
    source = tmp_path / "native.csv.gz"
    output = tmp_path / "model.csv.gz"
    baseline = dict(num_lanes=1, speed=15, junction_inc_lanes=4, change_speed=10, change_num_lanes=1,
                    num_to_links=2, num_conns=4, num_left=1, num_right=1, num_straight=2,
                    dir_l=1, dir_r=1, dir_s=1, dir_multiple_s=1, dir_exclusive=0, num_foes=5, num_response=3,
                    priority_lower=0, priority_equal=1, priority_higher=0, is_merging_into="primary_link",
                    has_merging_link=1, length=118.1, curvature=4.5)
    with gzip.open(source, "wt", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, ["linkId", *baseline])
        writer.writeheader()
        for key in roads:
            writer.writerow(dict(linkId=key, **baseline))

    changes = sumo_roads._write_features(source, output, roads, {"straight": 12})
    with gzip.open(output, "rt", encoding="utf-8", newline="") as stream:
        rows = {row["linkId"]: row for row in csv.DictReader(stream)}
    assert rows.keys() == roads.keys() - {"X", "closed"}
    assert rows["A"] == {key: str(value) for key, value in dict(
        baseline, linkId="A", num_lanes=2, junction_inc_lanes=3, change_speed=-3, change_num_lanes=-1,
        num_to_links=1, num_conns=3, num_left=0, num_right=0, dir_l=0, dir_r=0, num_foes=2, num_response=2,
        priority_equal=0, priority_higher=1, is_merging_into="", has_merging_link=0).items()}
    # B retained its own right turn and lost conflicts with two other movements.
    assert [int(rows["B"][field]) for field in ("num_to_links", "num_conns", "num_right", "dir_exclusive",
                                               "num_foes", "num_response", "priority_lower")] == [1, 1, 1, 1, 1, 1, 1]
    assert rows["B"]["is_merging_into"] == "secondary"
    assert changes["num_to_links"] == changes["num_foes"] == 2

    # Incomplete indices cannot be turned into zero conflicts for a real matrix.
    net = tmp_path / "sumo.net.xml"
    net.write_text(net.read_text(encoding="utf-8").replace('incLanes="B_0 A_0 A_1 X_0"', 'incLanes="A_0 B_0"'),
                   encoding="utf-8")
    with pytest.raises(ValueError, match="SUMO junction 'J'.*request"):
        sumo_roads._write_features(source, output, roads, {})
