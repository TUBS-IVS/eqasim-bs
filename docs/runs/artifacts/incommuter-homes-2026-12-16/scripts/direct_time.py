#!/usr/bin/env python3
"""How far the departure over the drawn gate is from the direct way, for external drivers with a real home.

The stage times these drivers home - gate - workplace; the simulation routes them from home to workplace without the gate
(ADR-0217). Compares the free-flow network time over the drawn gate with the direct free-flow time, both on the pre-cut
car network with the stage's own snap rule, split by whether the home point lies inside the cordon (region plus the
network buffer, config cordon_network_buffer_fraction). Minutes, free flow, no access gaps, no hourly surcharge.

    python direct_time.py --overlay RUN.yml --inputs-view VIEW --arm on=VIEW_ON --arm off=VIEW_OFF --out DIR
"""
import argparse
import logging
import os
import pickle
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import shapely

sys.path.insert(0, os.getcwd())
sys.path.append(str(Path(__file__).resolve().parent))
from fit_gate_slope import km  # noqa: E402


def snapped_nodes(lookup, x, y, max_distance_m):
    """Node of each point: the nearer end of its nearest snap link, as ``GateTimeLookup`` takes it; -1 without a link."""
    links, _ = lookup._nearest_links(x, y, max_distance_m, snap=True)
    nodes = np.full(len(x), -1)
    found = np.flatnonzero(links != None)  # noqa: E711
    rows = lookup.links.iloc[[lookup._row_by_link[link] for link in links[found]]]
    ends = np.column_stack([rows.from_pos.to_numpy(), rows.to_pos.to_numpy()])
    distance = np.hypot(lookup.node_xy[ends, 0] - x[found, None], lookup.node_xy[ends, 1] - y[found, None])
    nodes[found] = ends[np.arange(len(found)), distance.argmin(axis=1)]
    return nodes


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--overlay", required=True)
    parser.add_argument("--inputs-view", required=True)
    parser.add_argument("--arm", action="append", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    from braunschweig.data.cordon.network_times import times_from
    from braunschweig.data.spatial.cordon import build_cordon_polygon, buffer_m_from_fraction
    from braunschweig.synpp_fork import registry
    from braunschweig.synthesis import incommuters
    from synpp.pipeline import ExecuteContext

    settings = registry.load_settings("configs/base_bs.yml", args.overlay)
    settings["config"]["braunschweig.incommuters.home_by_workplace_distance_enabled"] = True
    stage, = [s for s in registry.build_registry_from_settings(settings).values()
              if str(s["descriptor"]) == "braunschweig.synthesis.incommuters"]
    context = ExecuteContext(stage["config"], stage["required_stages"], stage["aliases"], args.inputs_view,
                             stage["dependencies"], args.out, {}, logging.getLogger("direct_time"), {}, {})
    lookup = incommuters._gate_time_lookup(context, context.stage("braunschweig.synthesis.cordon_gates")["gates"])[0]
    region = context.stage("data.spatial.municipalities")
    cordon = build_cordon_polygon(region, buffer_m_from_fraction(region, float(context.config("cordon_network_buffer_fraction"))))
    rows = []
    for item in args.arm:
        arm, view = item.split("=", 1)
        with open(Path(view) / "result.p", "rb") as handle:
            p = pickle.load(handle)["gate_times"]
        p = p[p.home_x.notna()].reset_index(drop=True)
        hx, hy, wx, wy = (p[c].to_numpy(dtype=float) for c in ("home_x", "home_y", "work_x", "work_y"))
        car = p.final_entry_mode.eq("car").to_numpy()
        inside = shapely.contains_xy(cordon, hx, hy)
        start = snapped_nodes(lookup, hx, hy, lookup.max_home_snap_distance_m)
        end = snapped_nodes(lookup, wx, wy, lookup.max_snap_distance_m)
        direct = np.full(len(p), np.nan)
        for node in np.unique(start[start >= 0]):
            at = (start == node) & (end >= 0)
            direct[at] = times_from(lookup.graph, [node])[end[at]]
        over_gate = p.time_s.to_numpy(dtype=float) + p.outside_time_s.to_numpy(dtype=float)
        early = (over_gate - direct) / 60.0
        valid = car & np.isfinite(early)
        for name, part in (("all", np.ones(len(p), bool)), ("home inside the cordon", inside), ("home outside the cordon", ~inside)):
            m = valid & part
            rows.append({"arm": arm, "drivers": name, "n_drivers": int((car & part).sum()), "n_timed": int(m.sum()),
                         "share_of_drivers": (car & part).sum() / car.sum(), "mean_direct_minutes": direct[m].mean() / 60,
                         "mean_minutes_over_gate": over_gate[m].mean() / 60, "mean_minutes_too_early": early[m].mean(),
                         "median_minutes_too_early": np.median(early[m]), "p90_minutes_too_early": np.quantile(early[m], 0.9),
                         "share_over_10_min_too_early": (early[m] > 10).mean(), "share_over_30_min_too_early": (early[m] > 30).mean()})
        g = p[car & p.gate_id.eq("gate_0027").to_numpy()]
        print(arm, "gate_0027 drivers", len(g), "of them home inside the cordon", int(inside[g.index].sum()))
    table = pd.DataFrame(rows).round(4)
    table.to_csv(Path(args.out) / "direct_time.csv", index=False)
    pd.set_option("display.width", 250)
    print(table.T.to_string())


if __name__ == "__main__":
    main()
