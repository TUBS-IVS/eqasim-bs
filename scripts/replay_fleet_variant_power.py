"""Replay the household fleet on a local PopulationSim export for issue #316.

The output contains restricted vehicle records. Keep it in the local data tree.
Use the paired output for aggregate diagnostics, never for public redistribution.
"""

from __future__ import annotations

import argparse
import gc
import json
import logging
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.config_compose import compose
from braunschweig.data.bbsr import regiostar
from braunschweig.data.kba import fleet_tables, hsn_tsn
from braunschweig.synthesis.vehicles import power
from braunschweig.synthesis.vehicles.age_income import MIN_CELL_WEIGHT
from braunschweig.synthesis.vehicles.cars import household
from braunschweig.synthesis.vehicles.variant_power import CUTS_KW, DRIVES
from scripts.build_mid_age_by_segment_status import SURVEY_YEAR, _AGE_BINS, _BAUJ_MAX, _BAUJ_MIN
from scripts.build_mid_power import MIN_HOUSEHOLDS, SOURCE_NAME, _read_cars

LOG = logging.getLogger("resident_replay")


class ExportContext:
    """Supply the stage with exported upstream results and configure-time defaults."""

    def __init__(self, config, stages):
        self.values = config.copy()
        self.stages = stages

    def config(self, key, default=...):
        if default is not ...:
            self.values.setdefault(key, default)
        return self.values[key]

    def stage(self, name):
        return self.stages[name]


def check_counts(homes, cars):
    expected = homes.set_index("household_id", verify_integrity=True).number_of_cars
    actual = cars.groupby("household_id").size()
    if cars.household_id.isna().any() or expected.sub(actual, fill_value=0).ne(0).any():
        raise ValueError("Household car counts disagree with the population export")


def home_codes(homes, cars):
    """Recover the original municipality from its district and archived fleet label.

    The validation export spatially rejoins home points. Border points can
    therefore differ from the municipality used to draw the original fleet.
    Require an unambiguous majority and a one-to-one mapping in each district.
    """
    check_counts(homes, cars)
    keys = ["kreis_ags5", "gemeinde"]
    labels = cars[["household_id", *keys]].drop_duplicates().set_index("household_id", verify_integrity=True)
    observed = labels.join(homes.set_index("household_id").commune_id)
    votes = observed.groupby(keys).commune_id.value_counts(normalize=True)
    winners = votes[votes > 0.5].reset_index(name="share")
    codes = winners.set_index(keys, verify_integrity=True).commune_id
    matched = labels.join(codes, on=keys).commune_id
    if (matched.isna().any() or not codes.is_unique
            or not matched.str[:5].astype(int).eq(labels.kreis_ags5).all()):
        raise ValueError("Cannot identify the exported home municipalities unambiguously")
    restored = homes.household_id.map(matched).fillna(homes.commune_id)
    LOG.info("Home municipalities=%d, restored=%d car-owning households, missing without cars=%d",
             len(codes), int((homes.household_id.isin(labels.index) & restored.ne(homes.commune_id)).sum()),
             restored.isna().sum())
    return restored


def resident_cars(frame, homes):
    cars = frame.loc[frame.type_id.ne("default_car")].copy()
    check_counts(homes, cars)
    if not cars.vehicle_id.is_unique:
        raise ValueError("Duplicate resident vehicle IDs")
    return cars


def population(export, config, reference):
    directory = export / "analysis" / "population_validation"
    homes = pd.read_csv(directory / "level_households.csv", dtype={"commune_id": str},
                        usecols=["household_id", "commune_id", "number_of_cars"])
    archived = pd.read_csv(directory / "level_vehicles.csv", keep_default_na=False,
                           usecols=["household_id", "kreis_ags5", "gemeinde"])
    homes["commune_id"] = home_codes(homes, archived)
    del archived
    people = pd.read_csv(directory / "level_persons.csv", usecols=[
        "household_id", "person_id", "age", "has_driving_license", "economic_status",
    ]).rename(columns={"has_driving_license": "has_license"})
    if (not people.person_id.is_unique or not people.has_license.isin([True, False]).all()
            or set(people.household_id) != set(homes.household_id)):
        raise ValueError("Incomplete or inconsistent exported person records")
    people["number_of_cars"] = people.household_id.map(homes.set_index("household_id").number_of_cars)
    home_file, = export.glob("*_homes.gpkg")
    places = gpd.read_file(home_file, engine="pyogrio")
    if (places.crs.to_epsg() != 25832 or not places.household_id.is_unique
            or set(places.household_id) != set(homes.household_id) or places.geometry.isna().any()):
        raise ValueError("Missing or invalid home locations")
    places["commune_id"] = places.household_id.map(homes.set_index("household_id").commune_id)
    geo = ExportContext(config, {})
    geo.values.update({"data_path": config["geo_root"], "regiostar.path": str(reference)})
    regiostar.configure(geo)
    rs = regiostar.execute(geo)
    if not homes.loc[homes.number_of_cars.gt(0), "commune_id"].isin(rs.commune_id).all():
        raise ValueError("No current RegioStaR code for at least one car-owning home")
    LOG.info("Population: %d people, %d households, %d resident cars", len(people), len(homes),
             homes.number_of_cars.sum())
    stages = {"synthesis.population.enriched": people, "synthesis.population.sampled": people,
              "synthesis.population.spatial.home.zones": homes,
              "synthesis.population.spatial.home.locations": places,
              "braunschweig.data.bbsr.regiostar": rs}
    return ExportContext(config, stages), homes


def replay(args):
    if args.baseline is not None:
        if args.baseline.resolve() in {(args.output / name).resolve() for name in ("on.parquet", "off.parquet")}:
            raise ValueError("Choose a separate output directory to preserve the baseline")
        if not args.baseline.is_file():
            raise FileNotFoundError(args.baseline)
    config = compose(str(REPO / "configs/base_bs.yml"),
                     str(REPO / "configs/overlays/test_100pct.yml"))["config"]
    config.update(data_path=str(args.data_path), geo_root=str(args.geo_root))
    # Without a saved baseline, reproduce the older paired engine-only diagnostic.
    if args.baseline is None:
        config["fleet_model_age_matching_enabled"] = False
    config["fleet_adac_catalogue_enabled"] = not args.no_adac
    config["fleet_kba_emissions_enabled"] = not args.no_kba_emissions
    if args.no_power_age_margins:
        config["fleet_power_age_margins_enabled"] = False
    meta_file, = args.export.glob("*_meta.json")
    metadata = json.loads(meta_file.read_text(encoding="utf-8"))
    LOG.info("Population export: %s", metadata)
    if metadata["sampling_rate"] != 1 or config["random_seed"] != metadata["random_seed"]:
        raise ValueError("Expected complete population at the configured seed")
    context, homes = population(args.export, config, args.regiostar.resolve())
    household.configure(context)
    if not all(context.config(key) for key in (
            "fleet_model_enabled", "fleet_hsn_tsn_attributes", "fleet_strict_engine_matching_enabled",
            "fleet_power_conditioning_enabled", "fleet_variant_age_power_enabled")):
        raise ValueError("Production configuration does not enable strict age-conditioned matching")
    household.validate(context)
    _, frame = household.execute(context)
    cars = resident_cars(frame, homes)
    LOG.info("Excluded %d default cars, retained %d typed cars", len(frame) - len(cars), len(cars))
    del frame, context, homes
    gc.collect()
    # Routing cars can upcast integer keys. Restore the original IDs before
    # deriving the same per-vehicle seeds that the live household stage used.
    cars["household_id"] = cars.household_id.astype("int64")
    keys = ["household_id", "vehicle_id", "segment", "brand", "model", "powertrain", "age_band"]
    cols = ["engine_power_kw", "peak_power_kw", "power_source", "hsn", "tsn"]
    cols += ["economic_status", "euro_class", "type_id", "hbefa_emission", "fuel_detail",
             "engine_power_basis", "peak_power_source"]
    cols += [key for key in cars if key.startswith("kba_") or key in
             ("euro6_substage", "euro_before_kba", "catalogue_fuel", "hbefa_proxy")]
    args.output.mkdir(parents=True, exist_ok=True)
    on = cars[keys + ["kreis_ags5", "hsn_tsn_match_tier", *cols]].reset_index(drop=True)
    on.to_parquet(args.output / "on.parquet", index=False)
    del cars
    gc.collect()
    if args.baseline is not None:
        before = pd.read_parquet(args.baseline)
        validate_model_pair(before, on)
        before.to_parquet(args.output / "off.parquet", index=False)
        LOG.info("Paired %d vehicles with %s. Changed %d models and %d type codes.", len(on),
                 args.baseline, ((on.brand != before.brand) | (on.model != before.model)).sum(),
                 ((on.hsn != before.hsn) | (on.tsn != before.tsn)).sum())
        return
    # Hold the production draw fixed. Only replay the engine assignment that
    # preceded ADR-0242, retaining the existing regional weak-match correction.
    before = hsn_tsn.attach_hsn_tsn(
        on[keys], data_path=str(args.data_path), random_seed=config["random_seed"],
        strict_matching=True, power_targets=power.PowerTargets.from_data_path(
            args.data_path, regional=config["fleet_regional_power_enabled"], separate_plug_in_power=True))
    before = power.attach_plug_in_power(before, args.data_path / fleet_tables.KBA_SUBDIR / power.PLUG_IN_POWER_FILE)
    pd.testing.assert_frame_equal(before[keys + ["hsn_tsn_match_tier"]], on[keys + ["hsn_tsn_match_tier"]])
    before[["vehicle_id", "engine_power_kw", "peak_power_kw", "power_source", "hsn", "tsn"]].to_parquet(
        args.output / "off.parquet", index=False)
    LOG.info("Paired %d vehicles. Changed %d HSN/TSN codes.", len(on),
             ((on.hsn != before.hsn) | (on.tsn != before.tsn)).sum())


def validate_model_pair(before, after):
    """Require the same vehicles and the same model stock in every allocation cell."""
    fixed = ["vehicle_id", "household_id", "kreis_ags5", "segment", "powertrain", "age_band"]
    pd.testing.assert_frame_equal(before[fixed], after[fixed])
    keys = ["kreis_ags5", "segment", "powertrain", "brand", "model"]
    pd.testing.assert_series_equal(before.groupby(keys, dropna=False).size(),
                                   after.groupby(keys, dropna=False).size())
    # Older ADR-0243–0245 replays did not export the Euro packet.
    if "euro_class" in before:
        stock = ["kreis_ags5", "segment", "powertrain", "economic_status"]
        for categories in (["age_band", "euro_class"], ["euro6_substage"]):
            if categories[0] in before:
                keys = stock + categories
                pd.testing.assert_series_equal(before.groupby(keys, dropna=False).size(),
                                               after.groupby(keys, dropna=False).size())


def _distribution(kw, weights=None):
    classes = np.searchsorted(CUTS_KW, kw, side="right")
    counts = np.bincount(classes, weights=weights, minlength=len(CUTS_KW) + 1)
    return counts / counts.sum()


def compare_cells(paired, survey):
    """Compare by drive and age. Keep plug-in catalogue power separate from peak examples."""
    rows = []
    for drive, stock in paired.groupby("powertrain"):
        observed = survey.loc[survey.powertrain.eq(drive)]
        for band in ("all", *fleet_tables.AGE_BAND_LABELS):
            fleet = stock if band == "all" else stock.loc[stock.age_band.eq(band)]
            if fleet.empty:
                continue
            ref = observed if band == "all" else observed.loc[observed.age_band.eq(band)]
            row = dict(powertrain=drive, age_band=band, n=len(fleet))
            for name, group in (("de", ref), ("ni", ref.loc[ref.BLAND.eq(3)])):
                hh_weights = group.groupby("H_ID").A_GEW.sum()
                total = hh_weights.sum()
                if (len(hh_weights) < MIN_HOUSEHOLDS or total < MIN_CELL_WEIGHT
                        or total ** 2 / hh_weights.pow(2).sum() < MIN_HOUSEHOLDS):
                    row[f"{name}_kw"] = np.nan
                    row[f"{name}_high_pct"] = np.nan
                    row[f"{name}_households"] = np.nan
                    continue
                row[f"{name}_kw"] = np.average(group.A_KW, weights=group.A_GEW)
                row[f"{name}_high_pct"] = 100 * np.average(group.A_KW.ge(100), weights=group.A_GEW)
                row[f"{name}_households"] = len(hh_weights)
            for arm in ("before", "after"):
                kw = fleet[f"{arm}_kw"]
                row[f"{arm}_kw"] = kw.mean()
                row[f"{arm}_high_pct"] = 100 * kw.ge(100).mean()
                if drive in DRIVES and np.isfinite(row["de_kw"]):
                    diff = _distribution(kw) - _distribution(ref.A_KW, ref.A_GEW)
                    row[f"{arm}_tv_pct"] = 50 * np.abs(diff).sum()
                if drive in power.ELECTRIFIED_BASIS:
                    peak = fleet[f"{arm}_peak_kw"].dropna()
                    row[f"{arm}_peak_n"] = len(peak)
                    row[f"{arm}_peak_kw"] = peak.mean()
            rows.append(row)
    return pd.DataFrame(rows)


def report(output, mid):
    on = pd.read_parquet(output / "on.parquet")
    off = pd.read_parquet(output / "off.parquet")
    if not on.vehicle_id.is_unique or not on.vehicle_id.equals(off.vehicle_id):
        raise ValueError("Unpaired household vehicles")
    for name, cars in (("before", off), ("after", on)):
        if not (cars.engine_power_kw.gt(0) & np.isfinite(cars.engine_power_kw)).all():
            raise ValueError(f"{name}: invalid catalogue kW")
        on[f"{name}_kw"] = cars.engine_power_kw
        on[f"{name}_peak_kw"] = cars.peak_power_kw
    source = mid / SOURCE_NAME if mid.is_dir() else mid
    survey, _ = _read_cars(source)
    fields = pd.read_csv(source, usecols=["BLAND", "A_BAUJ"]).loc[survey.index]
    survey["BLAND"] = fields.BLAND
    year = fields.A_BAUJ.where(fields.A_BAUJ.between(_BAUJ_MIN, _BAUJ_MAX))
    survey["age_band"] = pd.cut(SURVEY_YEAR - year, bins=_AGE_BINS, right=False,
                                labels=fleet_tables.AGE_BAND_LABELS)
    survey = survey.dropna(subset=["age_band"])
    for area, fleet in (("zgb", on), ("braunschweig", on.loc[on.kreis_ags5.eq("03101")])):
        if fleet.empty:
            raise ValueError(f"No household cars for {area}")
        table = compare_cells(fleet, survey)
        table.to_csv(output / f"{area}.csv", index=False, float_format="%.6f")
        cells = table.loc[table.powertrain.isin(DRIVES) & table.age_band.ne("all")]
        for arm in ("before", "after"):
            error = (cells[f"{arm}_kw"] - cells.de_kw).abs()
            LOG.info("%s %s: %d petrol/diesel cars, age/drive MAE %.3f kW, TV %.3f%%", area, arm,
                     cells.n.sum(), np.average(error, weights=cells.n),
                     np.average(cells[f"{arm}_tv_pct"], weights=cells.n))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path)
    parser.add_argument("--data-path", type=Path, default=REPO / "eqasim-data/data")
    parser.add_argument("--geo-root", type=Path, help="Data root containing germany/VG250")
    parser.add_argument("--regiostar", type=Path, help="RegioStaR 2024 workbook")
    parser.add_argument("--output", type=Path, required=True, help="Local-only paired vehicle tables")
    parser.add_argument("--mid-path", type=Path, required=True, help="MiD B1 Autos CSV or directory")
    parser.add_argument("--report-only", action="store_true", help="Reuse a completed paired replay")
    parser.add_argument("--baseline", type=Path, help="Prior on.parquet for the model-age comparison. "
                        "Omit to reproduce the original ADR-0242 engine-only comparison.")
    parser.add_argument("--no-adac", action="store_true", help="Disable the ADAC input (ADR-0244).")
    parser.add_argument("--no-kba-emissions", action="store_true",
                        help="Reproduce the pre-B29 inventory with Euro labels and type IDs.")
    parser.add_argument("--no-power-age-margins", action="store_true",
                        help="Reproduce ADR-0244, or ADR-0243 with --no-adac.")
    args = parser.parse_args()
    if not args.report_only:
        if not (args.export and args.geo_root and args.regiostar):
            parser.error("Replay requires --export, --geo-root and --regiostar")
        replay(args)
    report(args.output, args.mid_path)
