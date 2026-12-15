import csv
import gzip

import pytest

from braunschweig.matsim.scenario import sumo_roads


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
