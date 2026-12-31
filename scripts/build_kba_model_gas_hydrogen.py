#!/usr/bin/env python3
"""Gas and hydrogen cars per model series, from the KBA counts by vehicle type, marque and segment (ADR-0291).

The KBA publishes petrol, diesel, hybrid and electric cars per model series, but counts gas and hydrogen cars as petrol cars
of the series. ``kba_model_gas_hydrogen.csv`` splits them off again:

* **Built for gas.** The vehicle types with a gas code (KBA SV 2.2.1) and their registered cars (KBA FZ 6.1) show which
  series left the factory with gas, such as the Dacia Sandero or the VW Caddy.
* **Converted later.** A converted car keeps the type code of a petrol car. ASSUMPTION: the gas cars of a marque that no type
  explains are spread over its series like the other petrol cars.
* Raking then meets the gas cars per segment (KBA FZ 27.10) and, up to one common factor, per marque (KBA FZ 27.11). The
  factor is the share of the marques' gas cars outside motorhomes and the segment "sonstige", whose marques are unknown.
* ASSUMPTION: motorhomes and the collective entries without a marque have the gas share of the petrol cars of their segment.
* Hydrogen cars belong to series too small for an own row, so each segment has them in its collective entry.

Usage (writes to ``kba/derived``, overwriting the committed table; run ``build_kba_vehicle_types.py`` before)::

    python scripts/build_kba_model_gas_hydrogen.py

Needs the workbook FZ 6 of 1 January 2026 in ``kba/raw`` and the local type data ``hsn_tsn_lookup.csv``,
``fleet_model_age.json``, ``fleet_emissions.json`` and ``fleet_type_codes.json`` (docs/registry/data).
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba import catalogue_additions, fleet_tables as ft, hsn_tsn, vehicle_emissions, vehicle_type_codes
from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.synthesis.vehicles.model_given_powertrain import SEGMENT_OF_THE_SHARES
from braunschweig.synthesis.vehicles.variant_power import MODEL_TABLE, VariantTargets
from scripts.build_fleet_variant_power import stock_counts

LOG = logging.getLogger("build_kba_model_gas_hydrogen")

#: KBA FZ 6 "Bestand an Kraftfahrzeugen nach Herstellern und Typen", 1 January 2026, below ``braunschweig/kba``.
WORKBOOK = Path("raw") / "kba_fz6_typen_bestand_20260101.xlsx"
ATTRIBUTION = "Kraftfahrt-Bundesamt, Flensburg (dl-de/by-2-0), own calculation"

#: The KBA renamed this marque between the marque table of 2025 and the series table of 2026.
RENAMED_MARQUES = {"KGM": "SSANGYONG"}

RAKING_ROUNDS = 1000
#: Largest gap in cars that the raking may leave at a marque.
RAKING_TOLERANCE = 0.01


def marques_of(models: pd.Series, marques) -> pd.Series:
    """Marque of every KBA model series in the spelling of ``marques``, missing for the entries without one."""
    longest_first = sorted(set(marques) - {"SONSTIGE"}, key=len, reverse=True)

    def marque(model):
        first, _, rest = model.partition(" ")
        name = f"{RENAMED_MARQUES.get(first, first)} {rest}"
        return next((m for m in longest_first if name.startswith(m + " ")), None)

    found = models.map(marque)
    unknown = models[found.isna() & models.ne(ft.COLLECTIVE_ENTRY)]
    if len(unknown):
        raise ValueError(f"No marque of kba_brand_powertrain.csv for the series {sorted(set(unknown))}")
    return found


def gas_cars(series: pd.DataFrame, marque_gas: pd.Series, segment_gas: pd.Series) -> np.ndarray:
    """Gas cars per row of ``series``, with the columns ``segment``, ``marque`` (missing: unknown), ``petrol`` (cars counted
    as petrol, gas included) and ``built_for_gas``. ``marque_gas`` and ``segment_gas`` are the gas cars counted by the KBA."""
    petrol, built = (series[name].to_numpy(dtype=float) for name in ("petrol", "built_for_gas"))
    segment, marque = series.segment.to_numpy(), series.marque.fillna("").to_numpy()

    def total(values, keys):
        return pd.Series(values).groupby(keys).transform("sum").to_numpy()

    def ratio(a, b):
        return np.divide(a, b, out=np.zeros(len(series)), where=b > 0)

    by_segment = segment_gas.reindex(segment).to_numpy(dtype=float)
    gas = by_segment * ratio(petrol, total(petrol, segment))
    raked = (marque != "") & ~np.isin(segment, ("wohnmobile", "sonstige"))
    by_segment = np.where(raked, by_segment - total(np.where(raked, 0.0, gas), segment), 0.0)
    left = by_segment[raked][~pd.Series(segment[raked]).duplicated().to_numpy()].sum()
    by_marque = np.where(raked, marque_gas.reindex(marque).to_numpy(dtype=float), 0.0)
    by_marque *= left / by_marque[raked][~pd.Series(marque[raked]).duplicated().to_numpy()].sum()

    built = np.where(raked, np.minimum(built, petrol), 0.0)
    rest, all_built = np.where(raked, petrol, 0.0) - built, total(built, marque)
    seed = built * np.minimum(1.0, ratio(by_marque, all_built))
    seed += np.clip(by_marque - all_built, 0.0, None) * ratio(rest, total(rest, marque))
    for _ in range(RAKING_ROUNDS):
        seed *= ratio(by_marque, total(seed, marque))
        seed *= ratio(by_segment, total(seed, segment))
        gap = np.abs(total(seed, marque) - by_marque)[raked].max()
        if gap <= RAKING_TOLERANCE:
            break
    else:
        raise ValueError(f"The gas cars per marque and segment do not fit together: {gap:.1f} cars off at a marque")
    gas[raked] = seed[raked]
    if (gas > petrol).any():
        raise ValueError(f"More gas cars than cars counted as petrol: {series.model[gas > petrol].tolist()}")
    LOG.info("[gas] %.0f gas cars of the marques, %.1f%% of all they have, in series with a marque; %.0f built for gas",
             left, 100 * left / marque_gas.drop("SONSTIGE", errors="ignore").sum(), built.sum())
    return gas


def dated_catalogue(data_path: str, vehicle_types: Optional[pd.DataFrame] = None):
    """The type catalogue, the registered types with their years and the emission codes, as in the engine step of the model.
    ``vehicle_types``: see :func:`~braunschweig.data.kba.catalogue_additions.read`."""
    folder = Path(data_path) / ft.KBA_SUBDIR
    emissions = vehicle_emissions.read(folder / vehicle_emissions.TABLE)
    additions, targets = catalogue_additions.read(data_path, vehicle_types=vehicle_types).with_registrations(
        emissions, VariantTargets.read(folder / MODEL_TABLE, model_age=True),
        vehicle_type_codes.read(folder / vehicle_type_codes.TABLE))
    lookup = hsn_tsn.HsnTsnLookup.from_data_path(data_path, fuel_codes=targets.fuel_codes, emissions=emissions, additions=additions)
    return lookup, targets, emissions


def types_of_series(lookup, model: str, powertrain: str, segment: Optional[str] = None) -> Optional[hsn_tsn.VariantPool]:
    """The types that the engine step gives the cars of a KBA entry with this drive type, ``None`` without one of its own."""
    fuels = [fuel for fuel, name in FUEL_STRING_TO_POWERTRAIN.items() if name == powertrain]
    if not fuels:
        return None
    pool, tier = lookup._strict_pool(hsn_tsn.canonical_brand(model.split(" ", 1)[0]), model, powertrain, fuels, segment)
    return pool if tier == "exact" else None


def cars_built_for_gas(models, data_path: str, stock: dict) -> pd.Series:
    """Registered cars of the vehicle types built for gas, per model series. A type of several series counts in equal parts."""
    lookup, _, emissions = dated_catalogue(data_path)
    types = {}
    for model in models:
        pool = types_of_series(lookup, model, "gas")
        if pool is not None:
            types[model] = {key[:2] for key in zip(pool.hsn, pool.tsn, pool.power_kw)
                            if not set(catalogue_additions.GAS_CODES).isdisjoint(emissions.get(key, ()))}
    owners = pd.Series([code for codes in types.values() for code in codes], dtype=object).value_counts()
    return pd.Series({model: sum(stock.get(code, 0) / owners[code] for code in codes) for model, codes in types.items()})


def gas_and_hydrogen(data_path: str, stock: dict) -> pd.DataFrame:
    """``segment, model, gas, hydrogen`` for every row of the national stock of model series."""
    series = ft.load_segment_model(data_path)[["segment", "model", "count"]].merge(
        ft.load_model_fuel(data_path)[["segment", "model", "petrol_share"]], on=["segment", "model"], validate="one_to_one")
    table = series[["segment", "model"]].copy()
    marque_gas = ft.load_brand_powertrain(data_path).set_index("brand").gas
    segments = ft.load_segment_powertrain(data_path).set_index("segment")
    series["segment"] = series.model.map(SEGMENT_OF_THE_SHARES).fillna(series.segment)
    series["petrol"] = series["count"] * series.petrol_share
    series["marque"] = marques_of(series.model, marque_gas.index)
    built = cars_built_for_gas(dict.fromkeys(series.model), data_path, stock)
    # A series in several segments: the types built for gas follow its petrol cars.
    series["built_for_gas"] = series.model.map(built).fillna(0.0) * (
        series.petrol / series.groupby("model").petrol.transform("sum").replace(0.0, 1.0))
    table["gas"] = gas_cars(series, marque_gas, segments.gas)
    table["hydrogen"] = series.segment.map(segments.hydrogen).where(series.model.eq(ft.COLLECTIVE_ENTRY), 0.0)
    return table


def write(table: pd.DataFrame, path: Path, description: str, script: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as file:
        file.write(f"# {description}\n# Source: {ATTRIBUTION}. Built by {script}.\n")
        table.to_csv(file, index=False, float_format="%.1f", lineterminator="\n")
    LOG.info("wrote %s (%d rows)", path, len(table))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-path", type=Path, default=REPO / "eqasim-data" / "data")
    parser.add_argument("--workbook", type=Path, default=None,
                        help=f"KBA FZ 6 (default: <data-path>/braunschweig/kba/{WORKBOOK.as_posix()})")
    parser.add_argument("--out-dir", type=Path, default=None, help="default: <data-path>/braunschweig/kba/derived")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    derived = args.data_path / ft.KBA_SUBDIR
    stock = stock_counts(args.workbook or derived.parent / WORKBOOK)
    out_dir = args.out_dir or derived
    write(gas_and_hydrogen(str(args.data_path), stock), out_dir / ft.MODEL_GAS_HYDROGEN_TABLE,
          "Gas and hydrogen cars per KBA model series, which the KBA counts as petrol cars of the series. Gas and hydrogen: "
          "stock of 1 January 2025; series: 1 January 2026. Estimate, not a KBA count.",
          "scripts/build_kba_model_gas_hydrogen.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
