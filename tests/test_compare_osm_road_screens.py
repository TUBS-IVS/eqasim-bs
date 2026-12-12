import gzip

import numpy as np
import pandas as pd

from scripts.compare_osm_road_screens import (
    archived_cases,
    directed_links,
    movement_hours,
    network_metadata,
    read_links,
    repeated_movements,
    select_candidates,
    storage_hours,
)


def test_screens_keep_the_archive_denominators_and_require_adjacent_hours():
    links = pd.DataFrame(
        {"a": [1, 2, 3, 3], "b": [2, 3, 4, 5], "m": [100] * 4,
         "lanes": [1] * 4, "cap": [100] * 4},
        index=[1, 2, 3, 4],
    )
    entries = np.full((4, 31), 30)
    exits = np.full_like(entries, 30)
    excess = np.zeros_like(entries)
    occupied = np.zeros_like(entries)
    hours = [7, 8, 10]
    excess[0:3, hours] = 900
    exits[1, hours] = 90
    occupied[1, hours] = 144001
    turns = pd.DataFrame(
        [(2, target, hour, count, gaps, 0)
         for hour in hours
         for target, count, gaps in [(0, 60, 25), (3, 30, 20), (4, 30, 3)]],
        columns=["source", "target", "hour", "turns", "gap10", "gap_seconds"],
    )
    pairs, capacity = select_candidates(links, entries, exits, excess)
    movements = movement_hours(pairs, turns, links, entries, exits, excess)
    assert movements.loc[movements.meets_turn_test, "hour"].tolist() == hours
    assert repeated_movements(movements).loc[2, "consecutive_hours"] == 2
    assert capacity.loc[capacity.source == 2, "hour"].tolist() == [7, 8]
    assert storage_hours(links, exits, occupied)["hour"].tolist() == [7, 8]


def test_directed_match_uses_way_and_ordered_nodes_instead_of_link_id(tmp_path):
    baseline = pd.DataFrame(
        {"way": ["93", "93", "94", "95", None], "a": ["1", "2", "2", "3", "1"],
         "b": ["2", "1", "3", "4", "2"]}, index=[10, 11, 12, 13, 14],
    )
    after = pd.DataFrame(
        {"way": ["93", "93", "94", "94", "95"], "a": ["1", "2", "2", "2", "4"],
         "b": ["2", "1", "3", "3", "3"]}, index=[11, 10, 12, 13, 14],
    )
    matches, uncertainty = directed_links(baseline, after)
    assert matches == {10: 11, 11: 10}
    assert uncertainty == {12: "ambiguous", 13: "unmatched", 14: "unresolved_osm"}


def test_archive_road_selection_and_pt_continuity(tmp_path):
    network = tmp_path / "network.xml.gz"
    schedule = tmp_path / "schedule.xml.gz"
    with gzip.open(network, "wt", encoding="utf-8") as file:
        file.write("""<network><links capperiod="01:00:00">
            <link id="1" from="11" to="12" length="12" freespeed="3"
                  capacity="600" permlanes="1" modes="car,bus">
                <attributes>
                    <attribute name="osm:way:highway">residential</attribute>
                    <attribute name="osm:way:id">99</attribute>
                </attributes>
            </link>
            <link id="pt_2" from="12" to="13" modes="bus"/>
        </links></network>""")
    with gzip.open(schedule, "wt", encoding="utf-8") as file:
        file.write("""<transitSchedule><transitLine id="L">
            <transitRoute id="good">
                <route><link refId="1"/><link refId="pt_2"/></route>
            </transitRoute>
            <transitRoute id="bad">
                <route><link refId="pt_2"/><link refId="1"/><link refId="absent"/></route>
            </transitRoute>
        </transitLine></transitSchedule>""")
    report = network_metadata(network, tmp_path, schedule)
    roads = read_links(tmp_path)
    assert roads.index.tolist() == [1]
    assert roads.loc[1, ["way", "a", "b"]].tolist() == ["99", "11", "12"]
    assert report == {"routes": 2, "routes_with_discontinuities": 1,
                      "routes_with_missing_links": 1, "routes_without_links": 0}


def test_missing_comparison_branch_cannot_clear_an_archived_hotspot(tmp_path):
    baseline = pd.DataFrame(
        {"way": ["100", "200", "300"], "a": ["1", "2", "2"], "b": ["2", "3", "4"]},
        index=[1, 2, 3],
    )
    after = baseline.iloc[:2].set_axis([10, 11])
    register = tmp_path / "register.csv"
    register.write_text(
        "screen,run_link,osm_way,example_hour_it57,slow_successor,comparison_successor\n"
        "turn_consecutive_hours,1,100,8,2,3\n",
        encoding="utf-8",
    )
    cases = archived_cases(register, baseline, after)
    assert cases.loc[0, "source_after"] == 10
    assert cases.loc[0, "match_status"] == "unmatched_free"
