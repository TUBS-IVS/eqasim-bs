import csv
import io

import pytest


def test_stuck_notifications_count_vehicle_transfers_at_the_receiving_link():
    from scripts.osm_road_replay_events import measure

    events = [
        dict(type="actend", time="0", person="d", actType="home"),
        dict(type="actend", time="0", person="e", actType="work"),
        dict(type="vehicle enters traffic", time="0", person="d", vehicle="v", link="a"),
        dict(type="PersonEntersVehicle", time="0", person="p", vehicle="v"),
        dict(type="actstart", time="12", person="e", actType="pt interaction"),
        dict(type="actend", time="13", person="e", actType="pt interaction"),
        dict(type="stuckAndContinue", time="14", person="p", link="a"),
        dict(type="stuckAndContinue", time="14", person="d", link="a"),
        dict(type="left link", time="14", vehicle="v", link="a"),
        dict(type="entered link", time="14", vehicle="v", link="b"),
        dict(type="left link", time="33", vehicle="v", link="b"),
        dict(type="entered link", time="33", vehicle="v", link="c"),
        dict(type="stuckAndAbort", time="55", person="d", link="c"),
        dict(type="actstart", time="60", person="e", link="x", actType="home"),
    ]
    output = io.StringIO()
    result = measure(events, output)
    assert result["forced_transfers"] == 1
    assert result["ordinary_link_entries"] == 1
    assert result["aborted_person_events"] == 1
    assert result["person_arrivals"] == 0
    assert result["completed_trips"] == 1
    assert result["unfinished_trips"] == 1
    output.seek(0)
    assert list(csv.DictReader(output)) == [
        dict(time_s="14", vehicle="v", from_link="a", to_link="b")
    ]
    with pytest.raises(ValueError, match="transfer"):
        measure(events[:9], io.StringIO())
