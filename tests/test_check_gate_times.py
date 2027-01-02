"""Check of the in-commuter gate times against the simulation's network (ADR-0217)."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.cordon import network_times as T
from scripts import check_gate_times_against_final_network as C


def _pairs(n, *, gate="g1", time_s=600.0, reason=T.OK, mode="car", entry_kind="gate", district="03101"):
    return pd.DataFrame({
        "person_id": np.arange(n), "gate_id": gate, "entry_link_id": "ab", "start_rule": T.ENTRY_END,
        "entry_kind": entry_kind, "requested_district": district, "realised_district": district,
        "work_x": 2000.0, "work_y": 0.0, "snap_link_id": "bc", "final_entry_mode": mode,
        "time_s": time_s if reason == T.OK else np.nan, "reason": reason})


def test_the_check_counts_lost_routes_and_differences_per_gate():
    # the same time, one minute more, five minutes more, no route
    pairs = _pairs(4)
    table, verdict = C.compare_gate_times(pairs, np.array([600.0, 660.0, 900.0, np.nan]),
                                          np.array([T.OK, T.OK, T.OK, T.UNREACHABLE], dtype=object))
    row = table.set_index("gate_id").loc["g1"]
    assert (row["n_driving_with_time"], row["n_same"], row["n_remapped"], row["n_lost"], row["n_gained"]) == (
        4, 3, 0, 1, 0)
    assert row["median_abs_diff_min"] == 1.0
    assert verdict["share_lost"] == 0.25 and verdict["share_within"] == 0.5
    assert verdict["passed"] is False and verdict["failing_gates"] == ["g1"]


def test_the_check_passes_inside_the_tolerance():
    pairs = _pairs(40)
    final = np.full(40, 600.0) + np.linspace(-90.0, 90.0, 40)
    _table, verdict = C.compare_gate_times(pairs, final, np.full(40, T.OK, dtype=object))
    assert verdict["passed"] is True and verdict["failing_gates"] == []


def test_gained_routes_do_not_count_against_the_lost_share():
    pairs = pd.concat([_pairs(1), _pairs(1, reason=T.SNAP_TOO_FAR)], ignore_index=True)
    table, verdict = C.compare_gate_times(pairs, np.array([600.0, 700.0]),
                                          np.array([T.OK, T.OK], dtype=object))
    assert verdict["n_driving_with_time"] == 1 and verdict["share_lost"] == 0.0 and verdict["passed"] is True
    assert table.set_index("gate_id").loc["g1", "n_gained"] == 1


def test_no_driving_agent_gives_no_verdict():
    _table, verdict = C.compare_gate_times(_pairs(3, mode="pt"), np.full(3, 600.0), np.full(3, T.OK, dtype=object))
    assert verdict["n_driving_with_time"] == 0 and verdict["passed"] is None
    assert "no verdict" in C.summary_markdown(verdict, _table)


FINAL_NETWORK = """<?xml version="1.0" encoding="UTF-8"?>
<network>
 <nodes>
  <node id="a" x="0" y="0"/><node id="b" x="1000" y="0"/><node id="c" x="2000" y="0"/>
  <node id="d" x="1000" y="1000"/>
 </nodes>
 <links>
  <link id="ab" from="a" to="b" length="1000" freespeed="10" capacity="1000" permlanes="1" modes="car"/>
  <link id="bd" from="b" to="d" length="1000" freespeed="20" capacity="1000" permlanes="1" modes="car"/>
  <link id="dc" from="d" to="c" length="1500" freespeed="25" capacity="1000" permlanes="1" modes="car"/>
 </links>
</network>"""


def test_a_missing_link_on_the_final_network_is_remapped_not_lost(tmp_path):
    # Upstream the workplace at c snapped to the link bc (50 s from b); the cut network lost bc, so the workplace
    # snaps to dc and the route runs b -> d -> c (50 s + 60 s).
    network = tmp_path / "network.xml"
    network.write_text(FINAL_NETWORK, encoding="utf-8")
    pairs = _pairs(1, time_s=50.0).assign(gate_x=1000.0, gate_y=0.0)
    pairs.to_csv(tmp_path / "pairs.csv", index=False)
    # The snap rule comes from the stage's report, never from a default of the script.
    report = tmp_path / "incommuters_report.json"
    report.write_text(json.dumps({"gate_time": {"model": "straight_line_speed"}}), encoding="utf-8")
    args = ["--pairs", str(tmp_path / "pairs.csv"), "--final-network", str(network), "--report", str(report),
            "--out-dir", str(tmp_path / "out")]
    with pytest.raises(ValueError, match="max_snap_distance_m"):
        C.main(args)
    report.write_text(json.dumps({"gate_time": {"max_snap_distance_m": 500.0,
                                                "snap_excluded_highway_parts": list(T.EXCLUDED_SNAP_HIGHWAY_PARTS)}}),
                      encoding="utf-8")
    C.main(args)
    table = pd.read_csv(tmp_path / "out" / "gate_time_check.csv")
    assert (table.loc[0, "n_same"], table.loc[0, "n_remapped"], table.loc[0, "n_lost"]) == (0, 1, 0)
    assert table.loc[0, "median_abs_diff_min"] == 1.0
    details = pd.read_csv(tmp_path / "out" / "gate_time_check_pairs.csv")
    assert details.loc[0, "outcome"] == "remapped"
    assert (details.loc[0, "snap_link_id"], details.loc[0, "final_snap_link_id"]) == ("bc", "dc")
    summary = (tmp_path / "out" / "gate_time_check_summary.md").read_text(encoding="utf-8")
    assert str(tmp_path) not in summary                        # no absolute local path in what the script writes
    assert "outside part (real home -> gate) is not checked" in summary
    assert "link comparison was not run" in summary and "work_link_agrees" not in details.columns


def test_the_crossing_penalty_comes_from_the_report_of_the_stage(tmp_path):
    # The stage timed bc with the penalty, because a second link ends at c. The same network gives the same time.
    text = FINAL_NETWORK.replace("</links>", ' <link id="bc" from="b" to="c" length="1000" freespeed="20" capacity="1000" '
                                 'permlanes="1" modes="car"/>\n </links>')
    (tmp_path / "network.xml").write_text(text, encoding="utf-8")
    _pairs(1, time_s=54.2).assign(gate_x=1000.0, gate_y=0.0).to_csv(tmp_path / "pairs.csv", index=False)
    rule = {"max_snap_distance_m": 500.0, "snap_excluded_highway_parts": list(T.EXCLUDED_SNAP_HIGHWAY_PARTS)}
    for report, difference_min in (({**rule, "crossing_penalty_s": 4.2}, 0.0), (rule, 4.2 / 60.0)):
        (tmp_path / "report.json").write_text(json.dumps({"gate_time": report}), encoding="utf-8")
        C.main(["--pairs", str(tmp_path / "pairs.csv"), "--final-network", str(tmp_path / "network.xml"),
                "--report", str(tmp_path / "report.json"), "--out-dir", str(tmp_path / "out")])
        table = pd.read_csv(tmp_path / "out" / "gate_time_check.csv")
        assert table.loc[0, "median_abs_diff_min"] == pytest.approx(difference_min, abs=1e-9)


# The prepared scenario's work link of each person: the facility placer (eqasim FacilityPlacement) puts a workplace on
# the car link with the nearest MIDPOINT, which can differ from the segment snap of the stage.
PREPARED_POPULATION = """<?xml version="1.0" encoding="UTF-8"?>
<population>
 <person id="0"><plan selected="yes">
  <activity type="home" link="ab" x="0" y="0" end_time="07:00:00"/><leg mode="car"/>
  <activity type="work" link="{link0}" facility="ic_work_0" x="2000" y="0" end_time="16:00:00"/><leg mode="car"/>
  <activity type="home" link="ab" x="0" y="0"/>
 </plan></person>
 <person id="1"><plan selected="yes">
  <activity type="home" link="ab" x="0" y="0" end_time="07:00:00"/><leg mode="car"/>
  <activity type="work" link="bc" facility="ic_work_1" x="2000" y="0" end_time="16:00:00"/>
 </plan></person>
 <person id="3"><plan selected="yes"><activity type="home" link="ab" x="0" y="0"/></plan></person>
 <person id="4"><plan selected="yes">
  <activity type="home" link="ab" x="0" y="0" end_time="07:00:00"/><leg mode="car"/>
  <activity type="work" facility="ic_work_4" x="2000" y="0" end_time="16:00:00"/>
 </plan></person>
 <person id="99"><plan selected="yes"><activity type="home" link="ab" x="0" y="0"/></plan></person>
</population>"""
WRONG_POPULATION = """<?xml version="1.0" encoding="UTF-8"?>
<population>
 <person id="99"><plan selected="yes"><activity type="home" link="ab" x="0" y="0"/></plan></person>
</population>"""


def _check_inputs(tmp_path, n, time_s):
    """The final network with the link bc (b -> c, 50 s), ``n`` stored pairs of ``time_s`` to c and the report."""
    network = tmp_path / "network.xml"
    network.write_text(FINAL_NETWORK.replace(
        '<link id="dc"', '<link id="bc" from="b" to="c" length="1000" freespeed="20" capacity="1000" permlanes="1" '
                         'modes="car"/>\n  <link id="dc"'), encoding="utf-8")
    _pairs(n, time_s=time_s).assign(gate_x=1000.0, gate_y=0.0).to_csv(tmp_path / "pairs.csv", index=False)
    report = tmp_path / "incommuters_report.json"
    report.write_text(json.dumps({"gate_time": {"max_snap_distance_m": 500.0,
                                                "snap_excluded_highway_parts": list(T.EXCLUDED_SNAP_HIGHWAY_PARTS)}}),
                      encoding="utf-8")
    return network, report


@pytest.mark.parametrize("stored_time_s,status", [(900.0, 1), (50.0, 0)])
def test_the_cli_exits_nonzero_on_a_failed_verdict_and_still_writes_its_files(tmp_path, stored_time_s, status):
    # stored 900 s, 50 s on the final network: a confirmed tolerance breach must stop a job running the check
    network, report = _check_inputs(tmp_path, 1, stored_time_s)
    out = tmp_path / "out"
    assert C.main(["--pairs", str(tmp_path / "pairs.csv"), "--final-network", str(network), "--report", str(report),
                   "--out-dir", str(out)]) == status
    summary = (out / "gate_time_check_summary.md").read_text(encoding="utf-8")
    assert f"**verdict: {'failed' if status else 'passed'}**" in summary
    assert len(pd.read_csv(out / "gate_time_check_pairs.csv")) == 1 and (out / "gate_time_check.csv").exists()


def _run_with_population(tmp_path, n, text):
    import gzip  # noqa: PLC0415
    network, report = _check_inputs(tmp_path, n, 50.0)
    population = tmp_path / "population.xml.gz"
    with gzip.open(population, "wt", encoding="utf-8") as handle:
        handle.write(text)
    out = tmp_path / "out"
    C.main(["--pairs", str(tmp_path / "pairs.csv"), "--final-network", str(network), "--report", str(report),
            "--population", str(population), "--out-dir", str(out)])
    return pd.read_csv(out / "gate_time_check_pairs.csv"), (out / "gate_time_check_summary.md").read_text(
        encoding="utf-8")


def test_the_work_link_of_the_prepared_scenario_is_compared_apart_from_the_time_verdict(tmp_path, caplog):
    # person 0's workplace was placed on dc, person 1's on bc (as snapped); person 2 is not in the population, person
    # 3 has no work activity, person 4's work activity has no link: the three misses are counted apart and warned
    with caplog.at_level("WARNING"):
        details, summary = _run_with_population(tmp_path, 5, PREPARED_POPULATION.format(link0="dc"))
    assert details["outcome"].tolist() == ["same"] * 5                  # the time verdict does not see the work link
    assert details["prepared_work_link_id"].fillna("").tolist() == ["dc", "bc", "", "", ""]
    assert details["work_link_agrees"].tolist()[:2] == [False, True] and details["work_link_agrees"][2:].isna().all()
    assert details["work_link_missing"].fillna("").tolist() == [
        "", "", "not_in_population", "no_work_activity", "no_work_link"]
    assert "**verdict: passed**" in summary
    assert ("work link agrees for 1 of 2 in-commuters with a snapped link found in the prepared population (0.5000); "
            "not in the population 1, no work activity 1, work activity without a link 1") in summary
    assert "| 0 | g1 | bc | dc |" in summary                              # the disagreement, listed in its own table
    assert [r.levelname for r in caplog.records if "no work link in the population" in r.getMessage()] == ["WARNING"]


def test_a_population_file_without_any_work_link_of_the_pairs_is_flagged(tmp_path, caplog):
    # a wrong file: none of the pairs can be compared, which must not pass as a share of nan in an info line
    with caplog.at_level("WARNING"):
        details, summary = _run_with_population(tmp_path, 2, WRONG_POPULATION)
    assert details["work_link_missing"].tolist() == ["not_in_population"] * 2
    assert "**No work link was compared**" in summary and "not in the population 2" in summary
    assert any(r.levelname == "WARNING" and "no work link was compared" in r.getMessage() for r in caplog.records)
