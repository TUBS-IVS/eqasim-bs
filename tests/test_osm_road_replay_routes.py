import gzip


def test_selected_route_audit_reports_prohibited_missing_and_disconnected_links(tmp_path):
    from scripts.audit_osm_road_replay_routes import audit

    network = tmp_path / "network.xml.gz"
    plans = tmp_path / "plans.xml.gz"
    with gzip.open(network, "wt") as stream:
        stream.write('<network><links><link id="a" from="0" to="1" modes="car,truck"/>'
                     '<link id="b" from="1" to="2" modes="car"/>'
                     '<link id="c" from="2" to="3" modes="car,truck"/></links></network>')
    legs = "".join(f'<leg mode="{mode}"><route type="links" start_link="a" end_link="{end}">'
                   f'{sequence}</route></leg>' for mode, end, sequence in [
                       ("car", "a", "a"), ("truck", "b", "a b"), ("car", "x", "a x"), ("car", "c", "a c")])
    with gzip.open(plans, "wt") as stream:
        stream.write(f'<population><person id="p"><plan selected="no"/><plan selected="yes">{legs}'
                     '</plan></person></population>')
    result = audit(network, plans)
    assert result["persons"] == 1
    assert result["network_legs"] == 4
    assert result["incompatible_legs"] == 3
    assert result["defects"] == {"mode_forbidden": 1, "missing_link": 1, "disconnected": 1}

    lanes = tmp_path / "lanes.xml"
    lanes.write_text('<laneDefinitions xmlns="urn:matsim"><lanesToLinkAssignment linkIdRef="a">'
                     '<lane id="free"><leadsTo><toLink refId="c"/></leadsTo></lane>'
                     '</lanesToLinkAssignment></laneDefinitions>')
    alternate = tmp_path / "archived.xml"
    alternate.write_text('<network><links><link id="a" from="0" to="1"><attributes>'
                         '<attribute name="osm:way:id">different-way</attribute></attributes></link>'
                         '<link id="b" from="1" to="2"/><link id="c" from="2" to="3"/></links></network>')
    schedule = tmp_path / "schedule.xml"
    schedule.write_text('<transitSchedule><transitStops><stopFacility id="s" linkRefId="a"/></transitStops>'
                        '<transitLine id="line"><transitRoute id="r"><route><link refId="a"/><link refId="b"/>'
                        '</route></transitRoute></transitLine></transitSchedule>')
    result = audit(network, plans, lanes, archived_network=alternate, schedule=schedule)
    assert result["defects"]["changed_directed_link"] == 4
    assert result["defects"]["lane_turn_forbidden"] == 1
    assert result["incompatible_transit_routes"] == [["line", "r"]]
    assert result["incompatible_stop_links"] == 1
