"""Implied speeds of the motorised legs of repaired mixed chains under both mixed-chain rules (issue #818).

Diagnostic for the review of PR 823: builds the plans of the archived 100 % run twice with the committed replay's
inputs (no solve), once per rule of ``secondary_chain_repair_mixed_chains``, records every leg of every chain the
repair looks at (mode, donor travel time, first draw, final desired length, chain type, mode class, outcome), and
compares the SAME cohort in both arms. Implied speed = desired straight-line length x ROUTED_DETOUR_FACTOR over the
donor's travel time (as the repair report computes it). No speed target is assumed: quantiles only.

    PYTHONPATH=<tree> python speed_tails.py --replay <replay.py> --tree <tree> --cache <cache> --trips <trips.pkl> --out <dir>
"""
import argparse
import importlib.util
import os
import sys

import numpy as np
import pandas as pd

KEY = "secondary_chain_repair_mixed_chains"
ARM = "redraw_then_longest_leg"
MOTORISED = ("car", "car_passenger", "pt")
QUANTILES = (0.5, 0.9, 0.99, 0.999)
TRAVEL_TIME_BANDS_S = ((0.0, 0.0, "zero"), (0.0, 300.0, "under_5_min"), (300.0, 900.0, "5_to_15_min"),
                       (900.0, np.inf, "15_min_plus"))


def load_replay(path):
    spec = importlib.util.spec_from_file_location("replay_818", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _OutcomeProxy:
    """Passes every call to the stage's report and remembers the last chain's classification."""

    def __init__(self, report):
        self._report = report
        self.chain_type = self.mode_class = self.outcome = None

    def add_chain(self, chain_type, mode_class, outcome, *args, **kwargs):
        self.chain_type, self.mode_class, self.outcome = chain_type, mode_class, outcome
        return self._report.add_chain(chain_type, mode_class, outcome, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._report, name)


def record_legs(args, rule):
    replay = load_replay(args.replay)
    from braunschweig.constants import ROUTED_DETOUR_FACTOR
    from braunschweig.synthesis.locations.secondary_chainsolvers import plans

    original_config = replay.run_config

    def run_config(cache, tree):
        run_cfg, changes = original_config(cache, tree)
        run_cfg["config"][KEY] = rule
        return run_cfg, changes

    replay.run_config = run_config
    original = plans._repaired_distances
    rows = []

    def recording(problem, legs, distance_purposes, first_draw_m, gap_m, distributions, leisure_correction_factor,
                  settings, report, limits_m):
        proxy = _OutcomeProxy(report)
        final_m = original(problem, legs, distance_purposes, first_draw_m, gap_m, distributions,
                           leisure_correction_factor, settings, proxy, limits_m)
        for index, (leg, first_m, distance_m) in enumerate(zip(legs, first_draw_m, final_m)):
            rows.append((problem["person_id"], problem["activity_index"], index, leg["mode"], float(leg["travel_time"]),
                         float(first_m), float(distance_m), proxy.chain_type, proxy.mode_class, proxy.outcome))
        return final_m

    plans._repaired_distances = recording
    namespace = argparse.Namespace(command="arm", arm=ARM, tree=args.tree, cache=args.cache, trips=args.trips,
                                   workers=1, out=os.path.join(args.out, "build_" + rule))
    os.makedirs(namespace.out, exist_ok=True)
    replay.build_inputs(namespace)
    plans._repaired_distances = original
    frame = pd.DataFrame(rows, columns=["person_id", "activity_index", "leg", "mode", "travel_time_s", "first_m",
                                        "desired_m", "chain_type", "mode_class", "outcome"])
    rated = frame["travel_time_s"] > 0.0
    for column, length in (("first_speed_kmh", "first_m"), ("desired_speed_kmh", "desired_m")):
        frame[column] = np.where(rated, frame[length] * ROUTED_DETOUR_FACTOR / frame["travel_time_s"].where(rated, 1.0)
                                 * 3.6, np.nan)
    return frame


def band_of(seconds):
    labels = np.full(len(seconds), "", dtype=object)
    for low, high, label in TRAVEL_TIME_BANDS_S:
        mask = (seconds == 0.0) if label == "zero" else ((seconds > low) & (seconds <= high))
        labels[mask] = label
    return labels


def describe(values):
    values = values[np.isfinite(values)]
    out = {"n_rated": int(len(values))}
    for q in QUANTILES:
        out["p%g" % (q * 100)] = float(np.quantile(values, q)) if len(values) else np.nan
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("--replay", "--tree", "--cache", "--trips", "--out"):
        parser.add_argument(name, required=True)
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)
    arms = {rule: record_legs(args, rule) for rule in ("all_legs", "motorised_legs")}
    key = ["person_id", "activity_index", "leg"]
    a, m = (arms[rule].set_index(key) for rule in ("all_legs", "motorised_legs"))
    if not a.index.equals(m.index) or not (a["first_m"].to_numpy() == m["first_m"].to_numpy()).all():
        raise RuntimeError("the two builds hold different legs or first draws")
    legs = a[["mode", "travel_time_s", "first_m", "first_speed_kmh", "chain_type", "mode_class"]].copy()
    legs["outcome_all_legs"], legs["outcome_motorised_legs"] = a["outcome"], m["outcome"]
    legs["desired_m_all_legs"], legs["desired_m_motorised_legs"] = a["desired_m"], m["desired_m"]
    legs["speed_all_legs"], legs["speed_motorised_legs"] = a["desired_speed_kmh"], m["desired_speed_kmh"]
    legs["travel_time_band"] = band_of(legs["travel_time_s"].to_numpy())
    cohort = legs.loc[(legs["mode_class"] == "mixed") & (legs["outcome_all_legs"] != "feasible")
                      & legs["mode"].isin(MOTORISED)]
    rows = []

    def add(stratum, value, part):
        for arm, column in (("first_draw", "first_speed_kmh"), ("all_legs", "speed_all_legs"),
                            ("motorised_legs", "speed_motorised_legs")):
            rows.append(dict(stratum=stratum, value=value, arm=arm, n_legs=len(part),
                             n_zero_travel_time=int((part["travel_time_s"] == 0.0).sum()),
                             mean_km=float(part[{"first_draw": "first_m", "all_legs": "desired_m_all_legs",
                                                 "motorised_legs": "desired_m_motorised_legs"}[arm]].mean() / 1e3),
                             **describe(part[column].to_numpy(dtype=float))))

    for mode in MOTORISED + ("all",):
        part = cohort if mode == "all" else cohort.loc[cohort["mode"] == mode]
        add("mode", mode, part)
        for outcome in ("redraw", "longest_leg", "clamped"):
            add("mode_x_outcome_motorised_legs", "%s|%s" % (mode, outcome),
                part.loc[part["outcome_motorised_legs"] == outcome])
        for band in ("under_5_min", "5_to_15_min", "15_min_plus"):
            add("mode_x_travel_time", "%s|%s" % (mode, band), part.loc[part["travel_time_band"] == band])
    table = pd.DataFrame(rows)
    table.round(4).to_csv(os.path.join(args.out, "speed_tails_mixed_motorised_cohort.csv"), index=False)

    # Inherited or transferred: legs above the control's own p99 under the rule.
    threshold = float(np.nanquantile(cohort["speed_all_legs"], 0.99))
    above = cohort.loc[cohort["speed_motorised_legs"] > threshold]
    summary = pd.DataFrame([dict(
        threshold_kmh_control_p99=threshold, n_cohort=len(cohort),
        n_above_under_control=int((cohort["speed_all_legs"] > threshold).sum()),
        n_above_under_rule=len(above),
        of_these_first_draw_already_above=int((above["first_speed_kmh"] > threshold).sum()),
        of_these_unchanged_from_first_draw=int((above["desired_m_motorised_legs"] == above["first_m"]).sum()),
        of_these_clamped=int((above["outcome_motorised_legs"] == "clamped").sum()),
        of_these_travel_time_under_5_min=int((above["travel_time_band"] == "under_5_min").sum()))])
    summary.to_csv(os.path.join(args.out, "speed_tails_above_control_p99.csv"), index=False)
    with pd.option_context("display.width", 250, "display.max_rows", 300):
        print(table.loc[table["stratum"] == "mode"].round(2).to_string(index=False))
        print(summary.T.to_string())
    return 0


if __name__ == "__main__":
    sys.exit(main())
