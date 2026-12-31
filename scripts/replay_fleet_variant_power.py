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
from time import perf_counter

import geopandas as gpd
import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.config_compose import compose
from braunschweig.data.bbsr import regiostar
from braunschweig.data.kba import fleet_tables, hsn_tsn, vehicle_emissions
from braunschweig.synthesis.vehicles import age_assignment, emission_assignment, emission_evidence, power
from braunschweig.synthesis.vehicles.age_income import MIN_CELL_WEIGHT
from braunschweig.synthesis.vehicles.cars import household
from braunschweig.synthesis.vehicles.fleet_sampling_de import AGE_BAND_MIDPOINT_YEARS, EURO_INTRODUCTION_YEAR
from braunschweig.synthesis.vehicles.variant_power import CUTS_KW, DRIVES, registration_window, supports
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

    def path(self):
        return self.values["output_path"]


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
    joint = args.compare_joint_fleet is not None
    euro = args.compare_euro or args.compare_euro_variants or joint
    if euro and (args.baseline is None or args.no_kba_emissions):
        raise ValueError("Euro comparison requires --baseline and B29 emission matching")
    if euro and args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
        raise ValueError("Euro comparison requires a new or empty --output directory")
    config = compose(str(REPO / "configs/base_bs.yml"),
                     str(REPO / "configs/overlays/test_100pct.yml"))["config"]
    config.update(data_path=str(args.data_path), geo_root=str(args.geo_root), output_path=str(args.output))
    # Without a saved baseline, reproduce the older paired engine-only diagnostic.
    if args.baseline is None:
        config["fleet_model_age_matching_enabled"] = False
    config["fleet_adac_catalogue_enabled"] = not args.no_adac
    config["fleet_kba_emissions_enabled"] = not args.no_kba_emissions
    config["fleet_euro_cross_age_enabled"] = euro and not args.no_cross_age_euro
    config["fleet_euro_variant_exchange_enabled"] = joint or (args.compare_euro_variants and not args.no_euro_variant_exchange)
    config["fleet_joint_age_power_euro_enabled"] = args.compare_joint_fleet == "on"
    # Historical B29 baselines predate the optional HBEFA handoff columns and the fleet switches of ADR-0290 (margins of
    # household cars), ADR-0291 (drive type first), ADR-0299 (Euro classes by registration year), ADR-0300 (ages, power
    # classes and types near the registered cars), ADR-0303 (holder of a car drawn before the car, marques at listed
    # sites), ADR-0304 (district shares after the place factors, no grid factor in the cities of company fleets) and the
    # exchange of finished cars (#929).
    for switch in ("fleet_hbefa_detail_enabled", "fleet_household_margins_enabled", "fleet_powertrain_first_enabled",
                   "fleet_euro_by_registration_year_enabled", "fleet_registered_proportions_enabled",
                   "fleet_holder_first_enabled", "fleet_site_marques_enabled", "fleet_car_matching_enabled",
                   "fleet_district_shares_after_place_factors_enabled",
                   "fleet_grid_tilt_skips_company_fleet_cities_enabled"):
        config[switch] = False
    if args.no_power_age_margins:
        config["fleet_power_age_margins_enabled"] = False
    meta_file, = args.export.glob("*_meta.json")
    metadata = json.loads(meta_file.read_text(encoding="utf-8"))
    LOG.info("Population export: %s", metadata)
    if metadata["sampling_rate"] != 1 or config["random_seed"] != metadata["random_seed"]:
        raise ValueError("Expected complete population at the configured seed")
    args.output.mkdir(parents=True, exist_ok=True)
    context, homes = population(args.export, config, args.regiostar.resolve())
    household.configure(context)
    if not all(context.config(key) for key in (
            "fleet_model_enabled", "fleet_hsn_tsn_attributes", "fleet_strict_engine_matching_enabled",
            "fleet_power_conditioning_enabled", "fleet_variant_age_power_enabled")):
        raise ValueError("Production configuration does not enable strict age-conditioned matching")
    if euro and not all(context.config(key) for key in (
            "fleet_model_brands", "fleet_model_age_matching_enabled", "fleet_consistency_v2",
            "fleet_kba_emissions_enabled")):
        raise ValueError("Euro comparison requires active B29 matching")
    household.validate(context)
    start = perf_counter()
    types, frame = household.execute(context)
    if euro:
        LOG.info("household.execute elapsed %.3f s", perf_counter() - start)
        frame.to_pickle(args.output / "full.pkl")
        types.to_pickle(args.output / "types.pkl")
    cars = resident_cars(frame, homes)
    LOG.info("Excluded %d default cars, retained %d typed cars", len(frame) - len(cars), len(cars))
    del frame, types, context, homes
    gc.collect()
    if euro:
        before = pd.read_parquet(args.baseline)
        summary = validate_euro_pair(before, cars, variants=args.compare_euro_variants, joint=joint)
        if joint:
            LOG.info("Joint age, kW and key changes: %d / %d / %d",
                     summary["age_changes"], summary["power_changes"], summary["key_changes"])
            if args.compare_joint_fleet == "off" and any(
                    summary[k] for k in ("key_changes", "age_changes", "power_changes", "moved")):
                raise ValueError("Joint assignment OFF differs from the ADR-0248 baseline")
        if args.compare_euro_variants:
            LOG.info("HSN/TSN key changes: %d", summary["key_changes"])
            if args.no_euro_variant_exchange and (summary["key_changes"] or summary["moved"]):
                raise ValueError("Variant exchange OFF differs from the ADR-0247 baseline")
        # The existing power report reads both Parquets in the same row order.
        if not pd.Index(before.vehicle_id).equals(pd.Index(cars.vehicle_id)):
            before = before.set_index("vehicle_id", drop=False).loc[cars.vehicle_id]
        before.to_parquet(args.output / "off.parquet", index=False)
        cars.to_parquet(args.output / "on.parquet", index=False)
        (args.output / "euro_comparison.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        LOG.info("B29 petrol/diesel: %d covered, conflicts %d -> %d, moved %d, improved %d, "
                 "regressed %d, unresolved %d. See euro_comparison.json for periods and age changes.",
                 summary["covered"], summary["conflicts_before"], summary["conflicts_after"],
                 summary["moved"], summary["improvements"], summary["regressions"], summary["unresolved"])
        return
    # Routing cars can upcast integer keys. Restore the original IDs before
    # deriving the same per-vehicle seeds that the live household stage used.
    cars["household_id"] = cars.household_id.astype("int64")
    keys = ["household_id", "vehicle_id", "segment", "brand", "model", "powertrain", "age_band"]
    cols = ["engine_power_kw", "peak_power_kw", "power_source", "hsn", "tsn"]
    cols += ["economic_status", "euro_class", "type_id", "hbefa_emission", "fuel_detail",
             "engine_power_basis", "peak_power_source"]
    cols += [key for key in cars if key.startswith("kba_") or key in
             ("euro6_substage", "euro_before_kba", "catalogue_fuel", "hbefa_proxy")]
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


# The shorter engine-only Parquets cannot establish that all resident attributes were fixed.
EURO_CHANGES = {"euro_class", "euro6_substage", "euro", "type_id", "hbefa_emission",
                "kba_emission_code", "kba_emission_status"}
VARIANT_CHANGES = {"hsn", "tsn", "engine_power_ps", "displacement_ccm", "catalogue_fuel",
                   "power_source", "kba_fuel_source", "kba_period_source",
                   "kba_emission_stages", "kba_emission_groups"}
RESIDENT_COLUMNS = EURO_CHANGES | VARIANT_CHANGES | {
    *age_assignment.STOCK, *age_assignment.TYPE, "vehicle_id", "household_id", "owner_id",
    "gemeinde", "raumtyp", "mode", "age_band", "age", "brand", "model", "brand_source",
    "powertrain_feasibility", "holder_type", "holder_source_level", "home_parking_type",
    "home_charging_access", "main_charging_location", "engine_power_kw", "fuel_detail",
    "hsn_tsn_match_tier", "euro_before_kba", "kba_fuel_code", "hbefa_proxy", "peak_power_kw",
    "peak_power_source", "engine_power_basis", "technology", "critair",
}


def _euro_residents(cars):
    missing = RESIDENT_COLUMNS.difference(cars.columns)
    if missing or not cars.columns.is_unique:
        raise ValueError(f"Expected unique, complete B29 resident columns, missing {sorted(missing)}")
    if (cars.empty or not cars.vehicle_id.is_unique or cars.vehicle_id.isna().any()
            or cars.vehicle_id.eq("").any() or cars.type_id.eq("default_car").any()):
        raise ValueError("Expected unique resident vehicle IDs without routing defaults")
    required = [*age_assignment.STOCK, *EURO_CHANGES, "owner_id", "household_id", "engine_power_kw",
                "age_band", "age", "hsn_tsn_match_tier", "kba_period_source", "kba_emission_groups",
                "kba_emission_stages", "euro_before_kba"]
    if (cars[required].isna().any().any() or not pd.api.types.is_numeric_dtype(cars.household_id)
            or cars.household_id.mod(1).ne(0).any()):
        raise ValueError("Incomplete B29 records or non-integral household IDs")
    indexed = cars.copy(deep=False)
    indexed.index = cars.vehicle_id
    indexed["household_id"] = cars.household_id.astype("int64").to_numpy()
    return indexed


def _euro_groups(cars):
    """Check each distinct B29 mapping at the detailed or headline-only resolution."""
    groups = {}
    known = {stage for stage, _ in vehicle_emissions.STAGES.values()}
    fields = ["kba_emission_stages", "kba_emission_groups"]
    for raw, value in cars[fields].drop_duplicates().itertuples(index=False, name=None):
        if not isinstance(raw, str) or not isinstance(value, str):
            raise ValueError("Expected pipe-separated B29 stages and groups")
        stages = raw.split("|") if raw else []
        detailed = {emission_evidence.POOLED.get(s, s) for s in stages}
        headlines = {"euro6" if s.startswith("euro6") else s for s in stages}
        parsed = tuple(value.split("|")) if value else ()
        if not set(stages) <= known or parsed not in (tuple(sorted(detailed)), tuple(sorted(headlines))):
            raise ValueError(f"Invalid effective B29 groups {value!r} for stages {raw!r}")
        groups[value] = parsed
    return groups


def _euro_conflicts(cars, labels):
    """Score this arm's dated B29 evidence independently of the exported status."""
    groups = _euro_groups(cars)
    exact = cars.hsn_tsn_match_tier.eq("exact") & cars.kba_period_source.ne("")
    if (cars.kba_emission_groups.ne("") & ~exact).any():
        raise ValueError("Expected reviewed groups for exact, dated B29 evidence")
    supported = pd.Series(np.fromiter(
        (supports(groups[value], label) for value, label in zip(cars.kba_emission_groups, labels)),
        dtype=bool, count=len(cars)), index=cars.index)
    conflicts = cars.kba_emission_groups.ne("") & ~supported
    status = cars.kba_emission_status
    unique = status.eq("unique_code")
    multiple = cars.kba_emission_groups.isin([key for key, values in groups.items() if len(values) > 1])
    if (not conflicts.equals(status.eq("conflict"))
            or not supported.equals(status.isin(["unique_code", "single_group", "multiple_groups"]))
            or not status.eq("multiple_groups").equals(supported & multiple)
            or not unique.equals(cars.kba_emission_code.ne(""))):
        raise ValueError("B29 status or code disagrees with effective Euro support")
    # Several codes may share a raw stage. A reported singleton must explain the
    # entire raw stage field before pooling (6c/6e) or collapsing hybrid labels.
    raw_stage = {code: stage for code, (stage, _) in vehicle_emissions.STAGES.items()
                 if code not in emission_evidence.FUTURE}
    expected = cars.loc[unique, "kba_emission_code"].map(raw_stage)
    if not expected.eq(cars.loc[unique, "kba_emission_stages"]).all():
        raise ValueError("Unique B29 code disagrees with the recorded raw emission stage")
    return conflicts


def _check_variant_years(cars, labels, changed):
    """Check possible code years for moves. The replay lacks key-specific offering years."""
    fields = ["age_band", "euro_class", "kba_emission_stages", "kba_emission_code"]
    moves = cars.loc[changed, fields].assign(label=labels[changed])
    for band, headline, raw, code, label in moves.drop_duplicates().itertuples(index=False, name=None):
        lower, upper = registration_window(band)
        lower = max(lower, EURO_INTRODUCTION_YEAR[headline] - 1)
        stages = raw.split("|")
        # Without a unique code, only reported raw stages may support the label.
        candidates = (code,) if code else emission_evidence.DOCUMENTED
        for candidate in candidates:
            stage, cutoff = vehicle_emissions.STAGES[candidate]
            group = emission_evidence.POOLED.get(stage, stage)
            if stage not in stages or not supports((group,), label):
                continue
            first = max(lower, emission_evidence.DOCUMENTED[candidate])
            if first <= upper and (cutoff is None or first <= cutoff):
                break
        else:
            raise ValueError(f"No common registration year for {band}, {label}, {code or raw}")


def _variant_keys(before, after, covered, *, joint):
    """Check fields tied to the engine key and the age at which it was selected."""
    for cars in (before, after):
        if cars.hsn.isna().any() or cars.tsn.isna().any() or cars.hsn.eq("").any() or cars.tsn.eq("").any():
            raise ValueError("Incomplete HSN/TSN key")
    keys = before.hsn.ne(after.hsn) | before.tsn.ne(after.tsn) | before.engine_power_kw.ne(after.engine_power_kw)
    changed = keys | before.age_band.ne(after.age_band)
    for column in VARIANT_CHANGES - {"hsn", "tsn"}:
        retained = ~keys if column in {"engine_power_ps", "displacement_ccm", "catalogue_fuel",
                                      "kba_fuel_source"} else ~changed
        if not before.loc[retained, column].equals(after.loc[retained, column]):
            raise ValueError(f"Changed {column} without a key change")
    fields = [*VARIANT_CHANGES, "fuel_detail", "kba_fuel_code"]
    # ADAC years inside the assignment interval affect only the power date.
    suffixes = {"assignment": ("_assignment", "_adac"), "assignment+adac": ("_adac",),
                "adac": ("_adac",), "engine": ("_engine",), "generation": ("_generation",)}
    for cars in (before, after):
        rows = cars.loc[changed, fields]
        if rows.isna().any().any() or rows.eq("").any().any():
            raise ValueError("Incomplete B29 variant record")
        if not np.isfinite(rows[["engine_power_ps", "displacement_ccm"]]).all().all():
            raise ValueError("Non-finite catalogue PS or displacement")
        dates = cars.loc[covered, ["kba_period_source", "power_source"]].drop_duplicates()
        for period, power_source in dates.itertuples(index=False, name=None):
            if not isinstance(power_source, str) or not power_source.endswith(suffixes.get(period, ())):
                raise ValueError(f"Inconsistent B29 period {period} and power source {power_source}")
    source = before.loc[changed, "kba_period_source"]
    target = after.loc[changed, "kba_period_source"]
    if not (source.eq(target) | source.eq("assignment")).all():
        raise ValueError("Invalid B29 period source change")
    for old, new in zip(before.loc[changed, "power_source"], after.loc[changed, "power_source"]):
        if joint:
            if not new.startswith("joint_class_") or (old.endswith("_adac") and not new.endswith("_adac")):
                raise ValueError("Invalid joint power source or lost ADAC evidence")
            continue
        if old != new:
            prefix, _, suffix = old.rpartition("_")
            if not prefix or prefix != new.rpartition("_")[0] or suffix != "assignment":
                raise ValueError("Only the assignment date suffix may change in a power source")
    return keys


def _check_joint_margins(before, after):
    def counts(cars):
        if not (cars.engine_power_kw.gt(0) & np.isfinite(cars.engine_power_kw)).all():
            raise ValueError("Invalid joint engine power")
        if not cars.age.eq(cars.age_band.map(AGE_BAND_MIDPOINT_YEARS)).all():
            raise ValueError("Age does not match the assigned band")
        power_class = np.searchsorted(CUTS_KW, cars.engine_power_kw, side="right")
        return cars.groupby([*age_assignment.STOCK, "raumtyp", "holder_type", "age_band", power_class],
                            observed=True, dropna=False).size()

    if not counts(before).equals(counts(after)):
        raise ValueError("Joint assignment changed age and power class counts within a survey cell")


def validate_euro_pair(before: pd.DataFrame, after: pd.DataFrame, *, variants=False, joint=False) -> dict:
    """Compare supported labels and optionally keys, grouped by baseline period source."""
    before, after = _euro_residents(before), _euro_residents(after)
    if set(before) != set(after) or len(before) != len(after) or not after.index.isin(before.index).all():
        raise ValueError("Different B29 resident columns or vehicle IDs")
    if not before.index.equals(after.index):
        before = before.loc[after.index]
    variants = variants or joint
    allowed = EURO_CHANGES | VARIANT_CHANGES if variants else EURO_CHANGES
    if joint:
        _check_joint_margins(before, after)
        allowed = allowed | {"age", "age_band", "engine_power_kw"}
    for column in before.columns.difference(allowed):
        if not before[column].equals(after[column]):
            raise ValueError(f"Changed fixed resident field: {column}")

    packet = [*age_assignment.STOCK, "euro_class", "euro6_substage", "type_id"]
    for cars in (before, after):
        if not cars.euro_class.isin(emission_assignment.HEADLINES).all() or not cars.euro.equals(cars.euro_class):
            raise ValueError("Invalid Euro headline or inconsistent writer label")
        age_assignment._check_packets(cars)
    if not before.groupby(packet, observed=True).size().equals(after.groupby(packet, observed=True).size()):
        raise ValueError("Changed Euro labels or HBEFA type counts within stock")

    evidence = before.kba_emission_groups.ne("")
    if not evidence.equals(after.kba_emission_groups.ne("")):
        raise ValueError("Changed B29 coverage")

    conventional = before.powertrain.isin(DRIVES)
    covered = conventional & evidence
    old, new = emission_evidence.labels(before), emission_evidence.labels(after)
    moved = old.ne(new)
    key_changes = _variant_keys(before, after, covered, joint=joint) if variants else False
    changed = moved | key_changes | before.age_band.ne(after.age_band)
    frozen = ~covered
    if before.euro6_substage.isin(fleet_tables.EURO6_SUBSTAGE_LABELS).any():
        frozen |= old.eq("euro6")
    if (changed & frozen).any():
        raise ValueError("Changed a frozen Euro assignment")
    for column in ("kba_emission_status", "kba_emission_code"):
        if (before[column].ne(after[column]) & ~changed).any():
            raise ValueError(f"Changed {column} without a key or label change")
    previous = _euro_conflicts(before, old) & covered
    final = _euro_conflicts(after, new) & covered
    if (changed & final).any():
        raise ValueError("Changed a vehicle to an unsupported key and Euro label combination")
    if variants:
        _check_variant_years(after, new, changed)

    counts = pd.DataFrame(dict(covered=covered, conflicts_before=previous, conflicts_after=final,
                               improvements=previous & ~final, regressions=~previous & final,
                               unresolved=previous & final, moved=moved))
    if variants:
        counts["key_changes"] = key_changes
    if joint:
        counts["age_changes"] = before.age_band.ne(after.age_band)
        counts["power_changes"] = before.engine_power_kw.ne(after.engine_power_kw)
    sources = counts.loc[covered].groupby(before.kba_period_source).sum()
    cells = [*age_assignment.STOCK, "age_band", "euro_class"]
    delta = after.groupby(cells, observed=True).size().sub(
        before.groupby(cells, observed=True).size(), fill_value=0).astype(int)
    return dict(residents=len(before), conventional=int(conventional.sum()), **counts.sum().to_dict(),
                by_period_source=sources.to_dict("index"),
                age_euro_delta=delta[delta.ne(0)].reset_index(name="delta").to_dict("records"))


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
            original = (stock.loc[stock.before_age_band.eq(band)]
                        if band != "all" and "before_age_band" in stock else fleet)
            if len(original) != len(fleet):
                raise ValueError("Power comparison requires unchanged age counts")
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
            for arm, sample in (("before", original), ("after", fleet)):
                kw = sample[f"{arm}_kw"]
                row[f"{arm}_kw"] = kw.mean()
                row[f"{arm}_high_pct"] = 100 * kw.ge(100).mean()
                if drive in DRIVES and np.isfinite(row["de_kw"]):
                    diff = _distribution(kw) - _distribution(ref.A_KW, ref.A_GEW)
                    row[f"{arm}_tv_pct"] = 50 * np.abs(diff).sum()
                if drive in power.ELECTRIFIED_BASIS:
                    peak = sample[f"{arm}_peak_kw"].dropna()
                    row[f"{arm}_peak_n"] = len(peak)
                    row[f"{arm}_peak_kw"] = peak.mean()
            rows.append(row)
    return pd.DataFrame(rows)


def report(output, mid):
    on = pd.read_parquet(output / "on.parquet")
    off = pd.read_parquet(output / "off.parquet")
    if not on.vehicle_id.is_unique or not on.vehicle_id.equals(off.vehicle_id):
        raise ValueError("Unpaired household vehicles")
    on["before_age_band"] = off.age_band.to_numpy()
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


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", type=Path)
    parser.add_argument("--data-path", type=Path, default=REPO / "eqasim-data/data")
    parser.add_argument("--geo-root", type=Path, help="Data root containing germany/VG250")
    parser.add_argument("--regiostar", type=Path, help="RegioStaR 2024 workbook")
    parser.add_argument("--output", type=Path, required=True, help="Local-only paired vehicle tables")
    parser.add_argument("--mid-path", type=Path, required=True, help="MiD B1 Autos CSV or directory")
    parser.add_argument("--baseline", type=Path, help="Prior resident Parquet for the model-age or Euro comparison. "
                        "Omit to reproduce the original ADR-0242 engine-only comparison.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--report-only", action="store_true", help="Reuse a completed paired replay")
    mode.add_argument("--compare-euro", action="store_true",
                      help="Compare full B29 residents with --baseline in a new or empty output directory.")
    mode.add_argument("--compare-euro-variants", action="store_true",
                      help="Compare full B29 residents with an ADR-0247 --baseline at fixed kW.")
    mode.add_argument("--compare-joint-fleet", choices=("on", "off"),
                      help="Compare the joint age, power and Euro fit with an ADR-0248 --baseline.")
    parser.add_argument("--no-euro-variant-exchange", action="store_true",
                        help="Reproduce ADR-0247 for the --compare-euro-variants OFF run.")
    parser.add_argument("--no-cross-age-euro", action="store_true",
                        help="Keep the original B29 exchange for the --compare-euro reference run.")
    parser.add_argument("--no-adac", action="store_true", help="Disable the ADAC input (ADR-0244).")
    parser.add_argument("--no-kba-emissions", action="store_true",
                        help="Reproduce the pre-B29 inventory with Euro labels and type IDs.")
    parser.add_argument("--no-power-age-margins", action="store_true",
                        help="Reproduce ADR-0244, or ADR-0243 with --no-adac.")
    args = parser.parse_args(argv)
    if args.compare_joint_fleet and args.no_cross_age_euro:
        parser.error("--compare-joint-fleet requires cross-age Euro exchange")
    if args.compare_euro_variants and args.no_cross_age_euro:
        parser.error("--compare-euro-variants requires cross-age Euro exchange")
    if args.no_euro_variant_exchange and not args.compare_euro_variants:
        parser.error("--no-euro-variant-exchange requires --compare-euro-variants")
    if not args.report_only:
        if not (args.export and args.geo_root and args.regiostar):
            parser.error("Replay requires --export, --geo-root and --regiostar")
        replay(args)
    report(args.output, args.mid_path)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    main()
