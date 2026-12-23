"""Measure what sharing out the pooled commuter flows of the BA register changes, per district (ADR-0287).

Runs the real reader (``braunschweig.data.census.pendler``) with the switch off and on, and the model functions that
size the people working in their own district (``_synthesise_intra_kreis``) and the destinations outside the region
(threshold ``braunschweig.external_work_min_flow``). No population, no gravity run, no MATSim.

Outputs (``--out-dir``):

* ``flows_by_kreis.csv``: persons per home district and arm: stated by the BA, passed on, working in the own district,
  working outside the region, and of these without a destination because of the threshold; in-commuters likewise.
* ``method_comparison.csv``: hold-out comparison of three ways to share out. The published flows of 10 to
  ``upper`` persons are treated as if the register had pooled them, shared out again, and compared with their
  published values. This tests the method on flows one size class ABOVE the pooled ones, not on the pooled ones.

Usage::

    python scripts/measure_pendler_pooled_flows.py --data-path <eqasim-data/data> --out-dir <dir> --generated-on <date>

The two BA exports are local-only; their hashes stand in the header of the outputs.
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys
import tempfile

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from braunschweig import synpp_tokens  # noqa: E402
from braunschweig.data.census import employment, pendler, pendler_pooled  # noqa: E402
from braunschweig.gravity.kreis_calibration import _synthesise_intra_kreis  # noqa: E402

REGION = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")
PATHS = {"braunschweig.pendler_ein_path": "braunschweig/statistik_pendler_2026042493412.csv",
         "braunschweig.pendler_aus_path": "braunschweig/statistik_pendler_2026042493430.csv",
         "braunschweig.employment_path": "braunschweig/13111-06-02-4.xlsx"}
#: (name, switch, smallest outflow of an external district): before, reader alone, both changes.
ARMS = (("before", False, 50), ("reader_only", True, 50), ("after", True, 1))
HOLD_OUT_UPPER_PERSONS = (20, 40, 90)


class _Context:
    """The few context calls of the stages used here."""

    def __init__(self, data_path, directory, share_out):
        self.values = {"data_path": str(data_path), "braunschweig.political_prefix": list(REGION),
                       pendler.KEY_SHARE_OUT_POOLED_FLOWS: share_out, **PATHS}
        self.directory = directory

    def config(self, key):
        return self.values[key]

    def path(self):
        return self.directory

    def stage(self, name):
        return pd.DataFrame({"departement_id": REGION})


def flows_by_kreis(data_path):
    rows = []
    with tempfile.TemporaryDirectory() as directory:
        employed = employment.execute(_Context(data_path, directory, True))
        by_switch = {on: pendler.execute(_Context(data_path, directory, on)) for on in (False, True)}
        raw_out = pendler._read_raw(os.path.join(data_path, PATHS["braunschweig.pendler_aus_path"]), "aus")
        raw_in = pendler._read_raw(os.path.join(data_path, PATHS["braunschweig.pendler_ein_path"]), "ein")
    stated_out = pendler_pooled.stated_totals(raw_out.rename(columns={"dest_name": "other_name"}), "orig_ars", "dest_ars")
    stated_in = pendler_pooled.stated_totals(raw_in.rename(columns={"orig_name": "other_name"}), "dest_ars", "orig_ars")
    residents = employed.groupby("departement_id")["weight"].sum()
    for arm, switch, min_flow in ARMS:
        flows = by_switch[switch]
        region = flows[flows["orig_ars"].isin(REGION) | flows["dest_ars"].isin(REGION)]
        own = _synthesise_intra_kreis(region, employed, list(REGION))
        own = own[own["orig_ars"] == own["dest_ars"]].set_index("orig_ars")["flow"]
        outside = region[region["orig_ars"].isin(REGION) & ~region["dest_ars"].isin(REGION)]
        size = outside.groupby("dest_ars")["flow"].sum()
        dropped = outside[outside["dest_ars"].isin(size[size < min_flow].index)]
        for kreis in REGION:
            rows.append({
                "arm": arm, "kreis": kreis, "employed_residents": int(residents[kreis]),
                "out_commuters_stated": int(stated_out.at[kreis, "stated"]),
                "out_commuters_passed_on": int(region.loc[region["orig_ars"] == kreis, "flow"].sum()),
                "working_in_own_kreis": int(own[kreis]),
                "working_outside_region": int(outside.loc[outside["orig_ars"] == kreis, "flow"].sum()),
                "outside_without_destination": int(dropped.loc[dropped["orig_ars"] == kreis, "flow"].sum()),
                "in_commuters_stated": int(stated_in.at[kreis, "stated"]),
                "in_commuters_passed_on": int(region.loc[region["dest_ars"] == kreis, "flow"].sum()),
                "in_commuters_from_outside": int(region.loc[(region["dest_ars"] == kreis)
                                                            & ~region["orig_ars"].isin(REGION), "flow"].sum())})
    table = pd.DataFrame(rows)
    total = table.groupby("arm", sort=False, as_index=False).sum(numeric_only=True).assign(kreis="region")
    return pd.concat([table, total], ignore_index=True)[table.columns], raw_out, raw_in


def method_comparison(raw_out, raw_in):
    raw = raw_out.rename(columns={"dest_name": "other_name"})
    named = raw[raw["orig_ars"].str.fullmatch(r"\d{5}", na=False) & raw["dest_ars"].str.fullmatch(r"\d{5}", na=False)]
    pairs = named[["orig_ars", "dest_ars"]].assign(
        persons=named["total"].str.replace(".", "", regex=False).astype(float))
    region_of = pendler_pooled.region_lookup(raw, "orig_ars", "dest_ars", sorted(set(pairs["orig_ars"])))
    pairs["orig_region"] = pairs["orig_ars"].map(region_of)
    pairs["dest_region"] = pairs["dest_ars"].map(region_of)
    size = pendler_pooled.stated_totals(raw_in.rename(columns={"orig_name": "other_name"}), "dest_ars", "orig_ars")["stated"]
    rows = []
    for upper in HOLD_OUT_UPPER_PERSONS:
        cells = pairs[pairs["persons"] <= upper]
        # A pool of one or two pairs leaves nothing or little to decide.
        cells = cells[cells.groupby(["orig_ars", "dest_region"])["persons"].transform("size") >= 3].reset_index(drop=True)
        home = cells.groupby(["orig_ars", "dest_region"])
        work = cells.groupby(["dest_ars", "orig_region"])
        cells = cells.assign(by_home=home["persons"].transform("sum"), by_work=work["persons"].transform("sum"))
        weight = cells["dest_ars"].map(size)
        estimates = {
            "equal": cells["by_home"] / home["persons"].transform("size"),
            "by_size_of_work_district": cells["by_home"] * weight / weight.groupby(home.ngroup()).transform("sum"),
            "ipf_both_exports": pd.Series(pendler_pooled.fit_pairs(
                cells, home.ngroup().to_numpy(), work.ngroup().to_numpy(), cap=upper + 5)[0]),
        }
        for scope, selected in (("germany", np.ones(len(cells), dtype=bool)),
                                ("region_homes", cells["orig_ars"].isin(REGION).to_numpy())):
            for method, estimate in estimates.items():
                error = (estimate - cells["persons"])[selected]
                rows.append({"upper_persons": upper, "scope": scope, "method": method, "n_pairs": int(selected.sum()),
                             "mean_absolute_error_persons": round(float(error.abs().mean()), 2),
                             "correlation": round(float(np.corrcoef(estimate[selected], cells["persons"][selected])[0, 1]), 2),
                             "share_above_upper_plus_5": round(float((estimate[selected] > upper + 5.001).mean()), 3)})
    return pd.DataFrame(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-path", required=True, type=Path)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--generated-on", required=True, help="YYYY-MM-DD, written into the header")
    args = parser.parse_args()
    table, raw_out, raw_in = flows_by_kreis(args.data_path)
    comparison = method_comparison(raw_out, raw_in)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    header = ["# Script: scripts/measure_pendler_pooled_flows.py", f"# Date: {args.generated_on}",
              "# Own calculations from data of the Statistik der Bundesagentur fuer Arbeit "
              "(https://statistik.arbeitsagentur.de) and Destatis table 13111-06-02-4. Not a validation."]
    header += [f"# Input (local-only) {Path(p).name}: sha256 {synpp_tokens.file_sha256(args.data_path / p)}"
               for p in PATHS.values()]
    for name, frame in (("flows_by_kreis.csv", table), ("method_comparison.csv", comparison)):
        text = "\n".join(header) + "\n" + frame.to_csv(index=False, lineterminator="\n")
        (args.out_dir / name).write_text(text, encoding="utf-8", newline="\n")
    print(table.to_string(index=False))
    print(comparison.to_string(index=False))


if __name__ == "__main__":
    main()
