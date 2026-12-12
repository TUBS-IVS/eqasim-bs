"""Reproduce the December 2026 network screens from archived MATSim reductions.

The big-endian hourly arrays and turn/occupancy traces come from RoadTimes,
NetTurns and StorageTrace. Keep the entry/exit denominators, positive-only
rounded excess, and nominal storage and capacity conventions of the archive.
"""

import argparse
import gzip
import json
import os
import subprocess
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd


HOURS = 31
SOURCE_ID = ["way", "a", "b"]
SOURCE_LABELS = {"way": "osm_way_id", "a": "start_osm_node_id", "b": "end_osm_node_id"}
CASE_LINKS = {
    "turn_consecutive_hours": {"slow": "slow_successor", "free": "comparison_successor"},
    "excess_occupancy": {},
    "capacity_screen": {"up": "upstream_link", "clear": "low_delay_successor"},
}


def adjacent(mask):
    """Keep true hours with a true neighbor in the same row."""
    return mask & (
        np.pad(mask[..., :-1], [(0, 0)] * (mask.ndim - 1) + [(1, 0)])
        | np.pad(mask[..., 1:], [(0, 0)] * (mask.ndim - 1) + [(0, 1)])
    )


def select_candidates(links, entries, exits, excess):
    """Select ordered slow/free movement pairs and near-capacity link-hours."""
    ids = links.index.to_numpy()
    starts, ends, capacity = (links[name].to_numpy() for name in ("a", "b", "cap"))
    outgoing, incoming = defaultdict(list), defaultdict(list)
    for i, (start, end) in enumerate(zip(starts, ends)):
        outgoing[start].append(i)
        incoming[end].append(i)

    delayed = (entries >= 30) & (excess >= 30 * entries) & (exits >= 30)
    candidates = []
    for i in np.flatnonzero(delayed.any(axis=1)):
        successors = [j for j in outgoing[ends[i]] if ends[j] != starts[i]]
        for slow in successors:
            for free in successors:
                if slow == free:
                    continue
                valid = (delayed[i] & (entries[slow] >= 20) & (entries[free] >= 20)
                         & (excess[slow] >= 30 * entries[slow])
                         & (excess[free] <= 15 * entries[free]))
                candidates.extend(
                    (ids[i], ids[slow], ids[free], hour) for hour in np.flatnonzero(valid)
                )

    saturated = []
    near = adjacent((exits >= 0.9 * capacity[:, None]) & (exits >= 60))
    for i in np.flatnonzero(near.any(axis=1)):
        successors = [j for j in outgoing[ends[i]] if ends[j] != starts[i]]
        predecessors = [j for j in incoming[starts[i]] if starts[j] != ends[i]]
        for hour in np.flatnonzero(near[i]):
            upstream = [j for j in predecessors if entries[j, hour] >= 30
                        and excess[j, hour] >= 30 * entries[j, hour]]
            clear = [j for j in successors if entries[j, hour] >= 30
                     and excess[j, hour] <= 15 * entries[j, hour]
                     and exits[j, hour] <= 0.8 * capacity[j]]
            if upstream and clear:
                u = max(upstream, key=lambda j: excess[j, hour])
                k = max(clear, key=lambda j: exits[j, hour])
                saturated.append((
                    ids[i], hour, ids[u], ids[k], len(successors),
                    round(exits[i, hour] / capacity[i], 3), exits[i, hour],
                    round(excess[u, hour] / entries[u, hour], 1),
                    round(excess[k, hour] / entries[k, hour], 1),
                ))
    return (
        pd.DataFrame(candidates, columns=["source", "slow", "free", "hour"]),
        pd.DataFrame(saturated, columns=[
            "source", "hour", "up", "clear", "n_forward", "v_c", "exits",
            "up_delay_s", "clear_delay_s",
        ]),
    )


def movement_hours(candidates, turns, links, entries, exits, excess):
    """Apply the archived gap tests to each ordered pair in each hour."""
    totals = turns[turns.target == 0].drop(columns="target").rename(columns={
        "turns": "source_departures", "gap10": "source_gaps", "gap_seconds": "source_seconds",
    })
    rows = candidates.merge(totals, on=["source", "hour"], how="left", validate="many_to_one")
    total_columns = ["source_departures", "source_gaps", "source_seconds"]
    rows[total_columns] = rows[total_columns].fillna(0).astype(int)
    for role in ("slow", "free"):
        counts = ["turns", "gap10", "gap_seconds"]
        names = {name: f"{role}_{name}" for name in counts}
        moves = turns[turns.target != 0].rename(columns={"target": role, **names})
        rows = rows.merge(moves, on=["source", role, "hour"], how="left", validate="many_to_one")
        # A sparse movement trace has no row when zero turns were counted.
        rows[list(names.values())] = rows[list(names.values())].fillna(0).astype(int)
    rows["long_gap_share"] = rows.slow_gap10 / rows.source_gaps.clip(lower=1)
    rows["slow_gap_rate"] = rows.slow_gap10 / rows.slow_turns.clip(lower=1)
    rows["free_gap_rate"] = rows.free_gap10 / rows.free_turns.clip(lower=1)
    rows["meets_turn_test"] = (
        (rows.slow_turns >= 30) & (rows.free_turns >= 30) & (rows.slow_gap10 >= 20)
        & (rows.long_gap_share >= 0.8) & (rows.slow_gap_rate >= 0.3)
        & (rows.free_gap_rate <= 0.1)
    )
    hour = rows.hour.to_numpy(dtype=int)
    for role in ("source", "slow", "free"):
        idx = links.index.get_indexer(rows[role])
        rows[f"{role}_exits"] = exits[idx, hour]
        rows[f"{role}_mean_delay_s"] = (excess[idx, hour] / entries[idx, hour].clip(1)).round(1)
    idx = links.index.get_indexer(rows.source)
    rows["source_delay_vehicle_h"] = (excess[idx, hour] / 3600).round(2)
    return rows


def repeated_movements(rows):
    """Use the archive's tie-breaking order for representative branches."""
    pairs = []
    for (source, slow, free), group in rows[rows.meets_turn_test].groupby(
        ["source", "slow", "free"]
    ):
        hours = np.sort(group.hour.unique())
        streak = max(map(len, np.split(hours, np.flatnonzero(np.diff(hours) != 1) + 1)))
        peak = group.sort_values(
            ["source_delay_vehicle_h", "slow_gap10"], ascending=False
        ).iloc[0].to_dict()
        peak.update(consecutive_hours=streak, qualified_hours=len(hours),
                    pair_delay_vehicle_h=group.source_delay_vehicle_h.sum())
        pairs.append(peak)
    if not pairs:
        return rows.iloc[:0].assign(consecutive_hours=0, qualified_hours=0).set_index("source")
    return (pd.DataFrame(pairs).sort_values(
        ["consecutive_hours", "qualified_hours", "pair_delay_vehicle_h", "slow", "free"]
    ).drop_duplicates("source", keep="last").set_index("source"))


def storage_hours(links, exits, occupied):
    reference = (links.m * links.lanes / 7.5).to_numpy()
    mask = ((links.m.to_numpy()[:, None] >= 100) & (exits >= 30)
            & (occupied > 3 * 3600 * reference[:, None]))
    i, hour = np.where(adjacent(mask))
    rows = pd.DataFrame({
        "source": links.index.to_numpy()[i], "hour": hour, "exits": exits[i, hour],
        "mean_vehicles": occupied[i, hour] / 3600, "ref_storage": reference[i],
    })
    rows["storage_ratio"] = rows.mean_vehicles / rows.ref_storage
    return rows


def check_storage_origin(rows, origins, occupied, links):
    keys = pd.MultiIndex.from_frame(rows[["source", "hour"]])
    total = origins.groupby(["source", "hour"]).vehicle_seconds.sum().reindex(keys, fill_value=0)
    i = links.index.get_indexer(rows.source)
    np.testing.assert_array_equal(total.to_numpy(), occupied[i, rows.hour])
    through = origins[origins.trip_start == 0].set_index(["source", "hour"]).vehicle_seconds
    rows["through_storage_multiple"] = (
        through.reindex(keys, fill_value=0).to_numpy() / 3600 / rows.ref_storage
    )


def read_links(path):
    ids = pd.read_csv(path / "links.tsv", sep="\t", header=None, usecols=[0])[0]
    links = pd.read_csv(path / "link_reference.csv.gz",
                        dtype={name: str for name in SOURCE_ID}).set_index("id")
    if not ids.is_unique or not links.index.is_unique or set(ids) != set(links.index):
        raise ValueError("links.tsv and link_reference.csv.gz must list the same unique links")
    if (ids <= 0).any() or (ids >= 1_500_000).any():
        raise ValueError("The archived readers require numeric road IDs in [1, 1500000)")
    links = links.loc[ids]
    fields = links[["m", "cap", "lanes"]].to_numpy()
    if not np.isfinite(fields).all() or (fields <= 0).any():
        raise ValueError("Road length, capacity and lanes must be positive and finite")
    return links


def directed_links(baseline, treatment):
    """Match only unchanged, unique, ordered OSM segments across runs."""
    def index(frame):
        links = defaultdict(list)
        for link, *key in frame[SOURCE_ID].itertuples(index=True, name=None):
            if all(pd.notna(part) for part in key):
                links[tuple(key)].append(link)
        return links

    before, after = index(baseline), index(treatment)
    matches = {}
    uncertainty = {}
    for link, *key in baseline[SOURCE_ID].itertuples(index=True, name=None):
        key = tuple(key)
        if key not in before:
            uncertainty[link] = "unresolved_osm"
        elif len(before[key]) > 1 or len(after.get(key, ())) > 1:
            uncertainty[link] = "ambiguous"
        elif key not in after:
            uncertainty[link] = "unmatched"
        else:
            matches[link] = after[key][0]
    return matches, uncertainty


def archived_cases(register, baseline, treatment):
    cases = pd.read_csv(register, dtype={"osm_way": str})
    if not cases.run_link.is_unique:
        raise ValueError("The archived register repeats a directed link")
    linked_way = baseline.loc[cases.run_link, "way"].to_numpy()
    if not (linked_way == cases.osm_way.to_numpy()).all():
        raise ValueError("Archived register and baseline network disagree on OSM ways")
    matches, uncertainty = directed_links(baseline, treatment)
    rows = []
    for case in cases.itertuples(index=False):
        source = case.run_link
        references = {"source": source, **{
            role: int(getattr(case, column)) for role, column in CASE_LINKS[case.screen].items()
        }}
        issue = [f"{uncertainty[link]}_{role}" for role, link in references.items()
                 if link in uncertainty]
        for link in references.values():
            if link not in baseline.index:
                raise ValueError(f"Register link {link} is absent from the baseline network")
        identity = {
            f"{role}_{SOURCE_LABELS[field]}": baseline.at[link, field]
            for role, link in references.items() for field in SOURCE_ID
        }
        rows.append({
            "screen": case.screen, "source_before": source, "hour": case.example_hour_it57,
            "match_status": ";".join(issue) if issue else "matched", **identity,
            **{f"{role}_before": link for role, link in references.items()},
            **{f"{role}_after": matches.get(link) for role, link in references.items()},
        })
    return pd.DataFrame(rows)


def screen_hours(turns, storage, capacity):
    qualifying = turns[turns.meets_turn_test].copy()
    # Keep all repeatedly qualifying pairs, including those outside the representative pair.
    by_hour = set(qualifying[["source", "slow", "free", "hour"]].itertuples(index=False, name=None))
    repeated = [(src, slow, free, hour) for src, slow, free, hour in by_hour
                if (src, slow, free, hour - 1) in by_hour or (src, slow, free, hour + 1) in by_hour]
    return {
        "turn_consecutive_hours": pd.DataFrame(repeated, columns=["source", "slow", "free", "hour"]),
        "excess_occupancy": storage,
        "capacity_screen": capacity,
    }


def hour_metrics(links, arrays, link, hour):
    if pd.isna(link):
        return {}
    row = links.loc[link]
    i = links.index.get_loc(link)
    entries, exits, excess, occupancy = (a[i, hour] for a in arrays)
    return {
        "free_flow_s": row.m / row.speed,
        "completed_entries": entries,
        "exits": exits,
        "positive_excess_s_per_entry": excess / entries if entries else np.nan,
        "mean_vehicles": occupancy / 3600,
        "storage_multiple": occupancy / 3600 / (row.m * row.lanes / 7.5),
        "exits_over_nominal_capacity": exits / row.cap,
    }


def case_findings(cases, before_links, before_arrays, before_turns, before_storage,
                  links, arrays, comparison_turns, storage, screened):
    rows = []
    for case in cases.to_dict("records"):
        screen, hour = case["screen"], case["hour"]
        roles = ["source", *CASE_LINKS[screen]]
        for side, metadata, data in [("before", before_links, before_arrays), ("after", links, arrays)]:
            for role in roles:
                values = hour_metrics(metadata, data, case[f"{role}_{side}"], hour)
                case.update({f"{side}_{role}_{key}": val for key, val in values.items()})

        def exact_hour(frame, side):
            mask = frame.hour == hour
            for role in roles:
                mask &= frame[role] == case[f"{role}_{side}"]
            return frame.loc[mask]

        if screen == "turn_consecutive_hours":
            for side, frame in [("before", before_turns), ("after", comparison_turns)]:
                match = exact_hour(frame, side)
                if not match.empty:
                    for col in ("source_departures", "source_gaps", "slow_turns",
                                "slow_gap10", "free_turns", "free_gap10"):
                        case[f"{side}_{col}"] = match.iloc[0][col]
        elif screen == "excess_occupancy":
            for side, frame in [("before", before_storage), ("after", storage)]:
                match = exact_hour(frame, side)
                if not match.empty:
                    case[f"{side}_through_storage_multiple"] = match.iloc[0].through_storage_multiple

        if case["match_status"] != "matched":
            disposition = "review_directed_match"
        elif not exact_hour(screened[screen], "after").empty:
            disposition = "still_qualifies_at_same_hour"
        elif case["source_after"] in set(screened[screen].source):
            disposition = "qualifies_with_different_hour_or_movement"
        else:
            disposition = "no_longer_qualifies"
        case["disposition"] = disposition
        rows.append(case)
    return pd.DataFrame(rows)


def new_screen_findings(baseline, before, treatment, after):
    matches, uncertainty = directed_links(treatment, baseline)
    rows = []
    for screen, hours in after.items():
        old_ids = set(before[screen].source)
        for link in sorted(set(hours.source)):
            previous = matches.get(link)
            if previous not in old_ids:
                rows.append({
                    "screen": screen, "source_after": link, "source_before": previous,
                    "match_status": uncertainty.get(link, "matched"),
                    **{label: treatment.at[link, field] for field, label in SOURCE_LABELS.items()},
                })
    return pd.DataFrame(rows, columns=["screen", "source_after", "source_before", "match_status",
                                       *SOURCE_LABELS.values()])


def pt_continuity(schedule, endpoints):
    result = dict(routes=0, routes_with_discontinuities=0, routes_with_missing_links=0,
                  routes_without_links=0)
    with gzip.open(schedule, "rb") as stream:
        for _, element in ET.iterparse(stream, events=("end",)):
            if element.tag != "transitRoute":
                continue
            links = [endpoints.get(link.attrib["refId"]) for link in element.findall("route/link")]
            result["routes"] += 1
            result["routes_without_links"] += not links
            result["routes_with_missing_links"] += any(link is None for link in links)
            result["routes_with_discontinuities"] += any(
                left is not None and right is not None and left[1] != right[0]
                for left, right in zip(links, links[1:])
            )
            element.clear()
    return result


def network_metadata(network, output, schedule=None):
    """Read the exported network in link order with the archived road filter."""
    endpoints = {}
    roads = []
    with gzip.open(network, "rb") as stream:
        for event, element in ET.iterparse(stream, events=("start", "end")):
            if event == "start" and element.tag == "links":
                if element.get("capperiod", "01:00:00") != "01:00:00":
                    raise ValueError("The archived capacity screen requires an hourly capacity period")
            elif event == "end" and element.tag == "link":
                link = element.attrib
                attributes = {item.attrib["name"]: item.text
                              for item in element.findall("attributes/attribute")}
                if link["id"] in endpoints:
                    raise ValueError(f"Duplicate network link {link['id']}")
                endpoints[link["id"]] = (link["from"], link["to"])
                if "car" in link.get("modes", "").split(",") and attributes.get("osm:way:highway"):
                    roads.append((link["id"], link["from"], link["to"], link["length"],
                                  link["freespeed"], link["capacity"], link["permlanes"],
                                  attributes.get("osm:way:id"), attributes["osm:way:highway"]))
                element.clear()
            elif event == "end" and element.tag == "node":
                element.clear()
    roads = pd.DataFrame(roads, columns=["id", "a", "b", "m", "speed", "cap", "lanes", "way", "road"])
    if roads.empty or not roads.id.str.fullmatch(r"[1-9][0-9]*").all():
        raise ValueError("No compatible road inventory for the archived numeric-ID readers")
    roads.to_csv(output / "link_reference.csv.gz", index=False)
    roads[["id", "m", "speed"]].to_csv(output / "links.tsv", sep="\t", header=False, index=False)
    return pt_continuity(schedule, endpoints) if schedule else None


def read_array(directory, name, size):
    with gzip.open(directory / f"{name}.i32.gz", "rb") as stream:
        data = np.frombuffer(stream.read(), dtype=">i4").astype(np.int32).reshape(size, HOURS)
    if (data < 0).any():
        raise ValueError(f"{name} contains negative readings")
    return data


def read_arrays(directory, links):
    return [read_array(directory, name, len(links)) for name in
            ("completed_by_entry", "exits", "excess_seconds", "occupancy_seconds")]


def run_screens(link_directory, output, reductions, events, readers, java, javac,
                network=None, schedule=None, baseline=None, register=None):
    output.mkdir()
    pt_report = None
    if network:
        link_directory = output
        pt_report = network_metadata(network, output, schedule)
    links = read_links(link_directory)
    original_cases = None
    tracked_candidates = pd.DataFrame(columns=["source", "slow", "free", "hour"], dtype=int)
    if baseline:
        before_links = read_links(baseline)
        original_cases = archived_cases(register, before_links, links)
        tracked = original_cases[(original_cases.match_status == "matched")
                                 & (original_cases.screen == "turn_consecutive_hours")]
        tracked_candidates = tracked[["source_after", "slow_after", "free_after", "hour"]].copy()
        tracked_candidates.columns = ["source", "slow", "free", "hour"]
        tracked_candidates = tracked_candidates.astype(int)

    def run_reader(name, *args):
        with (output / f"{name}.log").open("w") as log:
            subprocess.run(
                [java, "-Xmx1500m", "-XX:ActiveProcessorCount=2", "-cp",
                 os.fspath(output), name, *map(os.fspath, args)],
                cwd=output, stdout=log, stderr=subprocess.STDOUT, check=True,
            )

    if events:
        sources = [readers / f"{name}.java" for name in ("RoadTimes", "NetTurns", "StorageTrace")]
        subprocess.run([javac, "-d", str(output), *map(str, sources)], check=True)
        if output != link_directory:
            (output / "links.tsv").write_bytes((link_directory / "links.tsv").read_bytes())
        run_reader("RoadTimes", output, "events", events)
        reductions = output

    arrays = entries, exits, excess, occupied = read_arrays(reductions, links)
    candidates, capacity = select_candidates(links, entries, exits, excess)
    storage = storage_hours(links, exits, occupied)
    occupancy_trace = storage[["source", "hour"]]
    if original_cases is not None and events:
        tracked_storage = original_cases[(original_cases.screen == "excess_occupancy")
                                         & original_cases.source_after.notna()]
        extra_storage = tracked_storage[["source_after", "hour"]].rename(
            columns={"source_after": "source"}
        ).astype(int)
        occupancy_trace = pd.concat([occupancy_trace, extra_storage]).drop_duplicates()
    watched_sources = set(candidates.source) | set(tracked_candidates.source)
    if events:
        downstream = links.index[links.a.isin(links.loc[list(watched_sources), "b"])]
        watch = "".join(f"{link} {int(link in watched_sources)}\n"
                        for link in sorted(watched_sources | set(downstream)))
        (output / "watch.txt").write_text(watch, encoding="ascii")
        run_reader("NetTurns", events)
        if not occupancy_trace.empty:
            occupancy_trace.to_csv(output / "storage.csv", index=False)
            run_reader("StorageTrace", events)
    elif baseline:
        watch = pd.read_csv(reductions / "watch.txt", sep=" ", header=None, names=["link", "source"])
        if not watched_sources.issubset(set(watch.loc[watch.source == 1, "link"])):
            raise ValueError("Existing turn traces omit comparison approaches. Rerun from events.")
    trace = pd.read_csv(reductions / "turns.csv")
    turns = movement_hours(candidates, trace, links, entries, exits, excess)
    if not occupancy_trace.empty:
        i = links.index.get_indexer(occupancy_trace.source)
        occupancy_trace = occupancy_trace.assign(
            ref_storage=(links.m * links.lanes / 7.5).to_numpy()[i]
        )
        origin = pd.read_csv(reductions / "storage_origin.csv")
        # A tracked link-hour with no vehicle presence legitimately has no trace row.
        check_storage_origin(occupancy_trace, origin, occupied, links)
    else:
        occupancy_trace = occupancy_trace.assign(through_storage_multiple=pd.Series(dtype=float))
    storage.to_csv(output / "storage.csv", index=False)
    storage = storage.merge(
        occupancy_trace[["source", "hour", "through_storage_multiple"]], on=["source", "hour"],
        how="left", validate="one_to_one",
    )

    repeated = repeated_movements(turns)
    turns.to_csv(output / "split_hours.csv", index=False)
    repeated.to_csv(output / "splits.csv")
    storage.to_csv(output / "storage_checked.csv", index=False)
    capacity.to_csv(output / "capacity.csv", index=False)
    summary = {
        "directed_road_links": len(links),
        "completed_road_link_traversals": int(entries.sum()),
        "turn_consecutive_hours": int((repeated.consecutive_hours >= 2).sum()),
        "turn_qualifying_movement_hours": int(turns.meets_turn_test.sum()),
        "excess_occupancy": int(storage.source.nunique()),
        "excess_occupancy_link_hours": len(storage),
        "capacity_screen": int(capacity.source.nunique()),
        "capacity_link_hours": len(capacity),
        "road_links_without_osm_way": int(links.way.isna().sum()),
    }
    if pt_report is not None:
        summary["pt_continuity"] = pt_report
    pd.DataFrame({
        "hour": np.arange(HOURS),
        "completed_entries": entries.sum(axis=0),
        "exits": exits.sum(axis=0),
        "free_flow_vehicle_hours": (entries.T @ (links.m / links.speed).to_numpy()) / 3600,
        "positive_excess_vehicle_hours": excess.sum(axis=0) / 3600,
    }).to_csv(output / "regional_hours.csv", index=False)
    if original_cases is not None:
        before_turns = pd.read_csv(baseline / "split_hours.csv")
        before_storage = pd.read_csv(baseline / "storage_checked.csv")
        before_capacity = pd.read_csv(baseline / "capacity.csv")
        before = screen_hours(before_turns, before_storage, before_capacity)
        after = screen_hours(turns, storage, capacity)
        comparison_turns = movement_hours(tracked_candidates, trace, links, entries, exits, excess)
        findings = case_findings(
            original_cases, before_links, read_arrays(baseline, before_links),
            before_turns, before_storage, links, arrays, comparison_turns, occupancy_trace, after,
        )
        findings.to_csv(output / "archived_findings.csv", index=False)
        new = new_screen_findings(before_links, before, links, after)
        matched = new.match_status == "matched"
        new[matched].to_csv(output / "new_findings.csv", index=False)
        new[~matched].to_csv(output / "unmatched_treatment_findings.csv", index=False)
        summary["dispositions"] = findings.disposition.value_counts().to_dict()
        summary["new_region_hotspots"] = new.loc[matched, "screen"].value_counts().to_dict()
        summary["treatment_hotspots_without_match"] = (
            new.loc[~matched, "match_status"].value_counts().to_dict()
        )
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    link_source = parser.add_mutually_exclusive_group(required=True)
    link_source.add_argument("--links", type=Path,
                             help="Directory with ordered links.tsv and link_reference.csv.gz")
    link_source.add_argument("--network", type=Path, help="Exported MATSim network XML.gz")
    parser.add_argument("--schedule", type=Path, help="Exported transit schedule XML.gz")
    parser.add_argument("--output", type=Path, required=True, help="New results directory")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--reductions", type=Path, help="Existing iteration-specific reader output")
    mode.add_argument("--events", type=Path, help="Iteration-specific MATSim events XML.gz")
    parser.add_argument("--readers", type=Path, help="Directory with the three archived Java sources")
    parser.add_argument("--baseline", type=Path,
                        help="Directory with baseline links, reductions and screen output")
    parser.add_argument("--register", type=Path, help="The archived findings register")
    parser.add_argument("--java", default="java")
    parser.add_argument("--javac", default="javac")
    args = parser.parse_args()
    if args.events and not args.readers:
        parser.error("--events requires --readers")
    if args.schedule and not args.network:
        parser.error("--schedule requires --network")
    if args.network and not args.events:
        parser.error("--network requires --events to keep the reader order consistent")
    if bool(args.baseline) != bool(args.register):
        parser.error("--baseline and --register must be supplied together")
    run_screens(args.links.resolve() if args.links else None, args.output.resolve(), args.reductions,
                args.events.resolve() if args.events else None, args.readers, args.java, args.javac,
                args.network, args.schedule, args.baseline, args.register)


if __name__ == "__main__":
    main()
