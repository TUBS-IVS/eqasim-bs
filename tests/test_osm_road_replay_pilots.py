def test_entry_hour_delay_clock_hour_occupancy_and_gap_before_movement():
    from scripts.osm_road_replay_pilots import summarize

    events = [
        ("vehicle enters traffic", 3570, "a", "x"),
        ("left link", 3580, "a", "x"), ("entered link", 3580, "b", "x"),
        ("entered link", 3585, "a", "y"),
        ("left link", 3605, "a", "y"), ("entered link", 3605, "c", "y"),
        ("vehicle leaves traffic", 3610, "b", "x"),
    ]
    attrs = [dict(type=kind, time=str(time), link=link, vehicle=vehicle) for kind, time, link, vehicle in events]
    sites = {"a": (10, 2), "b": (1, 1), "c": (1, 1)}
    hours, turns = summarize(attrs, sites, {"a"}, 3620)
    assert hours["a", 0]["completed_entries"] == 2
    assert hours["a", 0]["elapsed_s"] == 30
    assert hours["a", 0]["occupancy_s"] == 25
    assert hours["a", 0]["through_occupancy_s"] == 15
    assert hours["a", 1]["exits"] == 1
    assert hours["c", 1]["occupancy_s"] == 15  # still on c at QSim end
    assert turns["a", "c", 1] == {"turns": 1, "long_gaps": 1}


def test_peak_is_invariant_to_same_second_handover_order():
    from scripts.osm_road_replay_pilots import summarize

    events = [dict(type=kind, time=time, vehicle=vehicle, link="b") for kind, time, vehicle in [
        ("entered link", "0", "first"), ("entered link", "12", "second"),
        ("left link", "12", "first"), ("left link", "23", "second"),
    ]]
    hours, _ = summarize(events, {"b"}, set(), 30)
    assert hours["b", 0]["peak_vehicles"] == 1
