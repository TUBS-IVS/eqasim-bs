#!/usr/bin/env python3
"""Ages of the registered cars per segment and drive type, from the years of the vehicle types (ADR-0299).

The KBA publishes the ages of all cars per drive type (FZ 27.7), but not per segment. ``kba_segment_age.csv`` counts them from
the vehicle types: every type of a model series has its registered cars and the years in which it was on sale. The cars of a
type are spread evenly over these years, as in the engine step of the household fleet. Types without a known year are
missing, most of them older than 30 years; :func:`braunschweig.synthesis.vehicles.registered_proportions.registered_cars`
therefore scales the table to the KBA counts per segment and per age.

Usage (writes to ``kba/derived``, overwriting the committed table; run the other ``build_kba_*`` and ``build_fleet_*`` scripts
before)::

    python scripts/build_kba_segment_age.py

Needs the local type data ``hsn_tsn_lookup.csv``, ``fleet_model_age.json``, ``fleet_emissions.json``,
``fleet_type_codes.json`` and ``adac_catalogue.json`` (docs/registry/data).
"""
from __future__ import annotations

import argparse
import logging
import sys
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba import catalogue_additions, fleet_tables as ft, hsn_tsn, vehicle_emissions, vehicle_type_codes
from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.synthesis.vehicles import adac
from braunschweig.synthesis.vehicles.model_given_powertrain import ModelGivenPowertrain
from braunschweig.synthesis.vehicles.variant_power import MODEL_TABLE, VariantTargets
from scripts.build_kba_model_gas_hydrogen import write

LOG = logging.getLogger("build_kba_segment_age")


def segment_ages(data_path: str) -> pd.DataFrame:
    """``segment, powertrain, age_band, cars`` for every segment and drive type with a dated vehicle type."""
    folder = Path(data_path) / ft.KBA_SUBDIR
    emissions = vehicle_emissions.read(folder / vehicle_emissions.TABLE)
    additions, targets = catalogue_additions.read(data_path).with_registrations(
        emissions, VariantTargets.read(folder / MODEL_TABLE, model_age=True),
        vehicle_type_codes.read(folder / vehicle_type_codes.TABLE))
    lookup = hsn_tsn.HsnTsnLookup.from_data_path(data_path, fuel_codes=targets.fuel_codes, emissions=emissions, additions=additions)
    targets = replace(targets, adac_years=adac.read(folder / adac.TABLE, lookup._variants, targets.periods).years)

    fuels = defaultdict(list)
    for fuel, powertrain in FUEL_STRING_TO_POWERTRAIN.items():
        fuels[powertrain].append(fuel)
    counted, dated = defaultdict(lambda: np.zeros(len(ft.AGE_BAND_LABELS))), defaultdict(float)
    for segment, powertrain, model, cars in ModelGivenPowertrain.from_data_path(data_path).registered():
        if powertrain not in fuels:
            continue
        pool, tier = lookup._strict_pool(
            hsn_tsn.canonical_brand(model.split(" ", 1)[0]), model, powertrain, fuels[powertrain], segment)
        ages = targets.registered_ages(pool) if tier == "exact" else 0.0
        counted[segment, powertrain] += ages
        dated[powertrain, bool(np.any(ages))] += cars
    for powertrain in sorted(fuels):
        with_types, without = dated[powertrain, True], dated[powertrain, False]
        if with_types + without:
            LOG.info("%s: series with dated types hold %.0f cars of Germany, the others %.0f (%.1f%%)", powertrain, with_types,
                     without, 100 * without / (with_types + without))
    return pd.DataFrame([(segment, powertrain, band, cars) for (segment, powertrain), ages in sorted(counted.items())
                         if ages.sum() > 0 for band, cars in zip(ft.AGE_BAND_LABELS, ages)],
                        columns=["segment", "powertrain", "age_band", "cars"])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-path", type=Path, default=REPO / "eqasim-data" / "data")
    parser.add_argument("--out-dir", type=Path, default=None, help="default: <data-path>/braunschweig/kba/derived")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    write(segment_ages(str(args.data_path)), (args.out_dir or args.data_path / ft.KBA_SUBDIR) / ft.SEGMENT_AGE_TABLE,
          "Cars per segment, drive type and age band on 1 January 2025, by the years in which their vehicle types were on sale. "
          "Types without a known year are missing: use the proportions, not the level. Estimate, not a KBA count.",
          "scripts/build_kba_segment_age.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
