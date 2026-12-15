"""Paired #316 household-stage diagnostic with synthetic homes and local references."""

from __future__ import annotations

import argparse
import logging
import sys
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests"))

from test_run_fleet_stage import DATA, _stub, hh
from braunschweig.data.kba.fleet_tables import AGE_BAND_LABELS, KBA_SUBDIR
from braunschweig.data.kba.hsn_tsn import HSN_TSN_RELATIVE_PATH
from braunschweig.synthesis.vehicles.power import REGIONAL_POWER_FILE, _regional_rates
from braunschweig.synthesis.vehicles.variant_power import CUTS_KW, DRIVES
from scripts.build_fleet_variant_power import survey_cars
from scripts.build_mid_power import SOURCE_NAME


def run(enabled, copies, seed):
    """Repeat the real stage test scenario with distinct household and person IDs."""
    # ADR-0242 assesses engine choice at fixed models, before ADR-0243.
    with TemporaryDirectory() as output:
        ctx = _stub({"random_seed": seed, "fleet_variant_age_power_enabled": enabled,
                     "fleet_model_age_matching_enabled": False}, path=output)
        for key, rows in ctx._stages.items():
            if "household_id" not in rows:
                continue
            frame = rows.iloc[np.tile(np.arange(len(rows)), copies)].reset_index(drop=True)
            index = np.repeat(np.arange(copies), len(rows))
            frame["household_id"] += 4 * index
            if "person_id" in rows:
                frame["person_id"] += 1000 * index
            ctx._stages[key] = frame
        _, df = hh.execute(ctx)
    digest = sha256(df.to_csv(index=False).encode()).hexdigest()
    print(f"enabled={enabled} csv_sha256={digest}")
    return df.loc[df.type_id.ne("default_car")].copy()


def distribution(kw, weights=None):
    counts = np.bincount(np.searchsorted(CUTS_KW, kw, side="right"),
                         weights=weights, minlength=len(CUTS_KW) + 1)
    return counts / counts.sum()


def compare(before, after, national):
    changed = {"hsn", "tsn", "engine_power_kw", "engine_power_ps", "fuel_detail", "displacement_ccm",
               "power_source", "peak_power_kw", "peak_power_source", "engine_power_basis"}
    for frame in (before, after):
        assert frame.engine_power_basis.ne("").equals(frame.peak_power_kw.notna())
        assert frame.peak_power_source.ne("").equals(frame.peak_power_kw.notna())
    fixed = before.columns.difference(list(changed))
    pd.testing.assert_frame_equal(before[fixed], after[fixed])
    print(f"cars={len(before)} fixed_columns={len(fixed)} changed_keys="
          f"{((before.hsn != after.hsn) | (before.tsn != after.tsn)).sum()}")
    print(after.power_source.value_counts().to_string())
    rates = _regional_rates(DATA / KBA_SUBDIR / REGIONAL_POWER_FILE)
    rows = []
    for drive in DRIVES:
        ref = national.loc[national.powertrain.eq(drive)]
        for band in ("all", *AGE_BAND_LABELS):
            obs = ref if band == "all" else ref.loc[ref.age_band.eq(band)]
            mask = before.powertrain.eq(drive)
            if band != "all":
                mask &= before.age_band.eq(band)
            if obs.empty or not mask.any():
                continue
            target = distribution(obs.A_KW, obs.A_GEW)
            row = dict(drive=drive, band=band, n=mask.sum(),
                       b1_kw=np.average(obs.A_KW, weights=obs.A_GEW),
                       b1_high_pct=100 * target[2:].sum(),
                       regional_high_pct=100 * rates[drive][0] if band == "all" else np.nan)
            for label, frame in (("before", before), ("after", after)):
                kw = frame.loc[mask, "engine_power_kw"]
                row[f"{label}_kw"] = kw.mean()
                row[f"{label}_high_pct"] = 100 * kw.ge(100).mean()
                row[f"{label}_tv_pct"] = 50 * np.abs(distribution(kw) - target).sum()
            rows.append(row)
    report = pd.DataFrame(rows)
    print(report.round(3).to_string(index=False))
    cells = report.loc[report.band.ne("all")]
    for label in ("before", "after"):
        mae = np.average((cells[f"{label}_kw"] - cells.b1_kw).abs(), weights=cells.n)
        tv = np.average(cells[f"{label}_tv_pct"], weights=cells.n)
        print(f"{label} drive-age weighted mean absolute error={mae:.3f} kW, "
              f"five-class total variation={tv:.3f}%")
    catalogue = pd.read_csv(DATA / HSN_TSN_RELATIVE_PATH, dtype={"hsn": str, "tsn": str})
    names = catalogue.drop_duplicates(["hsn", "tsn"]).set_index(["hsn", "tsn"]).model
    for label, frame in (("before", before), ("after", after)):
        golf = frame.loc[frame.model.eq("VW GOLF")].join(names.rename("variant"), on=["hsn", "tsn"])
        generation = golf.variant.str.split().str[2]
        print(label, "VW Golf by catalogue generation")
        print(pd.crosstab(golf.age_band, generation).to_string())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mid-path", type=Path, required=True, help="B1 Autos file or CSV directory")
    parser.add_argument("--copies", type=int, default=2000)
    parser.add_argument("--seed", type=int, default=1234)
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING, format="%(message)s")
    for module in ("braunschweig.synthesis.vehicles.variant_power", "braunschweig.data.kba.hsn_tsn"):
        logging.getLogger(module).setLevel(logging.INFO)
    mid = args.mid_path / SOURCE_NAME if args.mid_path.is_dir() else args.mid_path
    compare(run(False, args.copies, args.seed), run(True, args.copies, args.seed), survey_cars(mid))


if __name__ == "__main__":
    main()
