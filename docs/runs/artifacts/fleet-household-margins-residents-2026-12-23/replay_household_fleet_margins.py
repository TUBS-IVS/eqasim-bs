"""Measure the household fleet before and after the household margins (#869, ADR-0290).

Two parts, no local path inside:

``arm``     Replay the whole household vehicle stage (``household.execute``) of one code state on an
            archived inventory of household cars. The inventory replaces
            ``household.build_household_car_frame``; every later step (holder, area age, vehicle type
            matching, engine, power, dated Euro matching) runs as in production. One process per arm,
            with the code of that state first in ``sys.path``. Writes the finished cars, the vehicle
            types and ``household_report.json`` for part two.
``survey``  Drive type shares per district from the SrV 2023 household file (aggregates only).
``tables``  Build every aggregate table from the saved arms, without a new draw.

Arms: ``main`` (code of origin/main, which does not know the switch), ``off`` and ``on`` (the branch,
``fleet_household_margins_enabled`` false and true).

Switched off in every arm because the inventory lacks the input: the motorhome age tilt (owner age),
the 5 km electric grid (home coordinates) and home parking and charging (housing type).

The inventory holds restricted records. Nothing written by ``arm`` leaves the local scratch folder;
only the output of ``survey`` and ``tables`` (aggregates) is meant to be committed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import platform
import re
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

LOG = logging.getLogger("household_margins_replay")

#: Arm -> the fleet switches it sets. ``main`` runs the code of origin/main, which knows neither of them.
ARMS = {
    "main": {},
    "off": {"fleet_household_margins_enabled": False, "fleet_powertrain_first_enabled": False},
    "on": {"fleet_household_margins_enabled": True, "fleet_powertrain_first_enabled": False},
    "first": {"fleet_household_margins_enabled": True, "fleet_powertrain_first_enabled": True},
}
INVENTORY_COLUMNS = ["household_id", "owner_id", "economic_status", "kreis_ags5", "gemeinde", "raumtyp",
                     "vehicle_id"]
DISTRICTS = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]
SRV_DISTRICTS = [code for code in DISTRICTS if code != "03103"]  # Wolfsburg is not surveyed
DRIVE_TYPES = ["petrol", "diesel", "hybrid", "phev", "bev", "other"]  # survey classes; other = gas + other
SURVEY_CLASS = {"petrol": "petrol", "diesel": "diesel", "hybrid": "hybrid", "phev": "phev", "bev": "bev",
                "gas": "other", "other": "other"}

# Unincorporated areas have no row in kba_gemeinde_ev.csv. Their codes come from the municipal parking
# zone table of the model data. None is a sampled SrV municipality, so they take the MiD path of the
# holder step, as in production. Any other label without a code raises.
UNINCORPORATED_AGS8 = {
    ("03151", "GIEBEL, GEMFR. GEBIET"): "03151501",
    ("03153", "HARZ (LANDKREIS GOSLAR), GEMFR. GEBIET"): "03153504",
    ("03154", "HELMSTEDT, GEMFR. GEBIET"): "03154502",
    ("03154", "K\u00d6NIGSLUTTER, GEMFR. GEBIET"): "03154503",
    ("03154", "MARIENTAL, GEMFR. GEBIET"): "03154504",
}

# The reference of the private battery-electric share is read from kba/derived/kba_kreis_holder.csv
# (private_bev / private_bev_base per district). The tolerance is in percentage points.
PRIVATE_BEV_TOLERANCE_POINTS = 0.5

# Smaller municipalities have too few battery-electric cars for a comparison of shares.
MIN_MUNICIPALITY_CARS = 1000

# MiD 2023 regional tabulation Grossraum Braunschweig, version 2, table A3 (type of propulsion), rounded
# published shares in % (hybrid, plug-in, battery-electric, other as the table names them) and cases.
# Checked against the PDF page (see the run manifest).
MID_A3 = {
    "03101": (65, 27, 1, 2, 4, 1, 1267), "03102": (63, 30, 0, 2, 5, 0, 1117),
    "03103": (65, 29, 2, 1, 2, 0, 677), "03151": (57, 34, 1, 1, 6, 0, 1155),
    "03153": (61, 32, 2, 1, 3, 1, 1311), "03154": (65, 25, 2, 2, 5, 0, 989),
    "03157": (60, 32, 1, 3, 3, 1, 1072), "03158": (61, 31, 1, 2, 3, 0, 762),
}


# --------------------------------------------------------------------------------------------------
# helpers shared by the parts
# --------------------------------------------------------------------------------------------------
def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def activate_code(code_dir: Path) -> Path:
    """Put one code state first in ``sys.path`` and prove that ``braunschweig`` comes from it."""
    code_dir = Path(code_dir).resolve()
    if not (code_dir / "braunschweig").is_dir():
        raise FileNotFoundError(f"{code_dir} holds no braunschweig package")
    sys.path.insert(0, str(code_dir))
    import braunschweig

    where = Path(braunschweig.__file__).resolve()
    if code_dir not in where.parents:
        raise RuntimeError(f"braunschweig was imported from {where}, not from {code_dir}")
    return code_dir


def git_sha(code_dir: Path) -> str:
    out = subprocess.run(["git", "-C", str(code_dir), "rev-parse", "HEAD"], capture_output=True, text=True,
                         check=True)
    return out.stdout.strip()


class ExportContext:
    """Supply the stage with its upstream results and configure-time defaults (as the earlier replays)."""

    def __init__(self, config, stages):
        self.values = dict(config)
        self.stages = stages

    def config(self, key, default=...):
        if default is not ...:
            self.values.setdefault(key, default)
        return self.values[key]

    def stage(self, name):
        return self.stages.get(name)

    def path(self):
        return self.values["output_path"]


# --------------------------------------------------------------------------------------------------
# part 1: one arm
# --------------------------------------------------------------------------------------------------
def read_inventory(path: Path, gemeinde_table: Path, normalise, household_modulus: int) -> pd.DataFrame:
    """The archived cars in archived order with the columns of ``build_household_car_frame``."""
    cars = pd.read_parquet(path, columns=INVENTORY_COLUMNS)
    if cars.vehicle_id.isna().any() or not cars.vehicle_id.is_unique:
        raise ValueError("Archived vehicle ids are missing or not unique")
    if cars.household_id.isna().any() or cars.household_id.mod(1).ne(0).any():
        raise ValueError("Archived household ids are not integral")
    # Stored as float; the holder draw hashes the id, so restore the integer type of production.
    cars["household_id"] = cars.household_id.astype("int64")
    cars["owner_id"] = cars.owner_id.astype("int64")
    rebuilt = cars.owner_id.astype(str) + ":car:" + cars.groupby("owner_id").cumcount().astype(str)
    if not rebuilt.equals(cars.vehicle_id):
        raise ValueError("The vehicle ids rebuilt from owner and position differ from the archived ones")
    ags = pd.read_csv(gemeinde_table, dtype=str, keep_default_na=False)
    ags = ags.assign(key=ags.gemeinde.map(normalise))
    if ags.duplicated(["kreis_ags5", "key"]).any():
        raise ValueError("kba_gemeinde_ev.csv has duplicate municipalities")
    labels = cars[["kreis_ags5", "gemeinde"]].drop_duplicates()
    labels["key"] = labels.gemeinde.map(normalise)
    labels = labels.merge(ags[["kreis_ags5", "key", "ags8"]], on=["kreis_ags5", "key"], how="left")
    own = pd.Series([UNINCORPORATED_AGS8.get((k, g)) for k, g in zip(labels.kreis_ags5, labels.gemeinde)],
                    index=labels.index)
    labels["ags8_source"] = np.where(labels.ags8.notna(), "kba_gemeinde_ev", np.where(own.notna(), "unincorporated", ""))
    labels["ags8"] = labels.ags8.fillna(own)
    if labels.ags8.isna().any():
        raise ValueError("No municipality code for: " + ", ".join(
            f"{k} {g}" for k, g in zip(labels.kreis_ags5[labels.ags8.isna()], labels.gemeinde[labels.ags8.isna()])))
    cars = cars.merge(labels[["kreis_ags5", "gemeinde", "ags8"]], on=["kreis_ags5", "gemeinde"], how="left",
                      validate="many_to_one")
    LOG.info("[inventory] %d cars, %d households; municipality codes: %d labels from kba_gemeinde_ev, "
             "%d unincorporated labels (%d cars)", len(cars), cars.household_id.nunique(),
             int((labels.ags8_source == "kba_gemeinde_ev").sum()), int((labels.ags8_source == "unincorporated").sum()),
             int(cars.merge(labels.loc[labels.ags8_source == "unincorporated", ["kreis_ags5", "gemeinde"]],
                            on=["kreis_ags5", "gemeinde"]).shape[0]))
    if household_modulus > 1:
        keep = cars.household_id.mod(household_modulus).eq(0)
        LOG.warning("[inventory] SMALL TEST: only households with id mod %d == 0 (%d of %d cars)",
                    household_modulus, int(keep.sum()), len(cars))
        cars = cars.loc[keep].reset_index(drop=True)
    return cars


def run_arm(args) -> None:
    code_dir = activate_code(args.code_dir)
    from braunschweig.config_compose import compose
    from braunschweig.synthesis.vehicles.cars import household
    from braunschweig.synthesis.vehicles.fleet_sampling_de import normalize_gemeinde_name

    out = args.output
    if out.exists() and any(out.iterdir()):
        raise ValueError(f"{out} is not empty; choose a new --output")
    out.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    config = compose(str(code_dir / "configs/base_bs.yml"),
                     str(code_dir / "configs/overlays/test_100pct.yml"))["config"]
    config.update(data_path=str(args.data_path), output_path=str(out), random_seed=args.seed)
    config.update(fleet_wohnmobile_age_tilt=False, fleet_electric_calibration="kreis_mix_gemeinde_bev_tilt",
                  fleet_home_parking_charging_enabled=False)
    known = sorted(set(ARMS["first"]) & set(config))
    if args.arm == "main" and known:
        raise ValueError(f"The code of origin/main must not know {known}")
    config.update(ARMS[args.arm])
    cars = read_inventory(args.inventory, args.data_path / "braunschweig/kba/derived/kba_gemeinde_ev.csv",
                          normalize_gemeinde_name, args.household_modulus)
    persons = pd.DataFrame({"person_id": cars.owner_id.drop_duplicates().to_numpy()})
    frame = cars.drop(columns="vehicle_id")  # execute builds vehicle_id and car_slot itself
    archived_ids = cars.vehicle_id.reset_index(drop=True)
    # Replace the frame builder of the code state: the later steps stay untouched.
    household.build_household_car_frame = lambda *a, include_ags=False, **k: frame.copy()
    context = ExportContext(config, {"synthesis.population.enriched": persons,
                                     "synthesis.population.spatial.home.zones": None,
                                     "braunschweig.data.bbsr.regiostar": None})
    household.configure(context)
    household.validate(context)
    LOG.info("[arm %s] code %s, seed %d, switches %s", args.arm, git_sha(code_dir), args.seed,
             ARMS[args.arm] or "unknown to this code")
    begin = time.perf_counter()
    types, vehicles = household.execute(context)
    elapsed = time.perf_counter() - begin
    if vehicles.type_id.eq("default_car").any() or len(vehicles) != len(cars):
        raise ValueError("Expected exactly the archived cars and no routing default cars")
    if not vehicles.vehicle_id.reset_index(drop=True).equals(archived_ids):
        raise ValueError("The vehicle ids of the stage differ from the archived ones")
    vehicles.to_pickle(out / "cars.pkl")
    types.to_pickle(out / "types.pkl")
    peak = None
    try:
        import psutil

        peak = int(psutil.Process().memory_info().peak_wset)
    except (ImportError, AttributeError) as error:
        LOG.warning("[arm %s] peak memory not available: %s", args.arm, error)
    meta = dict(arm=args.arm, code_commit=git_sha(code_dir), seed=args.seed, cars=len(vehicles),
                households=int(vehicles.household_id.nunique()), household_modulus=args.household_modulus,
                household_execute_seconds=round(elapsed, 3), process_seconds=round(time.perf_counter() - started, 3),
                peak_working_set_bytes=peak, inventory_sha256=sha256_of(args.inventory),
                python=platform.python_version(), pandas=pd.__version__, numpy=np.__version__,
                **{switch: context.values.get(switch) for switch in ARMS["first"]},
                overrides=dict(fleet_wohnmobile_age_tilt=False,
                               fleet_electric_calibration="kreis_mix_gemeinde_bev_tilt",
                               fleet_home_parking_charging_enabled=False))
    (out / "arm_meta.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    LOG.info("[arm %s] done: %d cars, household.execute %.1f s", args.arm, len(vehicles), elapsed)


# --------------------------------------------------------------------------------------------------
# part 2a: survey table
# --------------------------------------------------------------------------------------------------
def pct(value, digits=2):
    return np.round(100.0 * value, digits)


def build_survey_table(args) -> None:
    """SrV 2023 drive type shares per district from the restricted file; print aggregates only."""
    activate_code(args.code_dir)
    from scripts.build_mid_holder import srv_cars

    names = ["HHNR", "AGS", "ST_CODE", "REGIOSTAR7", "GEWICHT_HH_ZENSUS", "V_ANZ_PKW", "V_ANZ_PKW_EANTRIEB",
             "E_ANZ_PKW_DIENST", "E_ANZ_PKW_PRIV"]
    names += [f"{v}{s}" for v in ("V_PKWART", "V_ZUL", "V_ANTRIEB") for s in (1, 2, 3)]
    households = pd.read_csv(args.srv_households, usecols=names, encoding="cp1252", sep=";", decimal=",",
                             dtype={"AGS": str})
    cars, audit = srv_cars(households)
    kreis = households.set_index("HHNR", verify_integrity=True).AGS.str.zfill(8).str[:5].rename("kreis_ags5")
    cars = cars.join(kreis, on="hh", validate="many_to_one")
    cars = cars.loc[cars.powertrain.notna() & cars.kreis_ags5.isin(SRV_DISTRICTS)].copy()
    cars["drive"] = cars.powertrain.map(SURVEY_CLASS)
    if cars.drive.isna().any():
        raise ValueError("Unknown SrV drive type")
    weights = cars.pivot_table(index="kreis_ags5", columns="drive", values="weight", aggfunc="sum",
                               fill_value=0.0).reindex(columns=DRIVE_TYPES, fill_value=0.0)
    shares = weights.div(weights.sum(axis=1), axis=0)
    counts = cars.groupby("kreis_ags5").size()
    rows = []
    for code in DISTRICTS:
        mid = MID_A3[code]
        rows.append(dict(kreis_ags5=code, survey="MiD2023", n_cars=mid[6],
                         **{f"{d}_pct": float(v) for d, v in zip(DRIVE_TYPES, mid[:6])}))
        if code in shares.index:
            rows.append(dict(kreis_ags5=code, survey="SrV2023", n_cars=int(counts[code]),
                             **{f"{d}_pct": float(pct(shares.loc[code, d])) for d in DRIVE_TYPES}))
    table = pd.DataFrame(rows)
    header = [
        "# Drive type shares of household cars per district from two surveys; consistency check, not a validation",
        "# (both surveys enter the company shares and the numbers of cars of the household margins).",
        "# MiD2023: regional tabulation Grossraum Braunschweig, version 2, table A3 (type of propulsion), PDF page 281,",
        "#   published shares rounded to whole percent, other = gas + other propulsion, n_cars = unweighted cases;",
        f"#   file SHA-256 {sha256_of(args.mid_pdf)}",
        "# SrV2023: household file aggregated by this script (scripts/build_mid_holder.py::srv_cars), registered cars with",
        "#   a known drive type, weighted by GEWICHT_HH_ZENSUS, other = gas + other, n_cars = unweighted cars;",
        f"#   file SHA-256 {sha256_of(args.srv_households)}; Wolfsburg (03103) is not surveyed.",
    ]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(header) + "\n")
        table.to_csv(handle, index=False, lineterminator="\n")
    LOG.info("[survey] SrV audit: %s", {k: int(v) if not isinstance(v, float) else round(v, 4)
                                         for k, v in audit.items()})
    print(table.to_string(index=False))


# --------------------------------------------------------------------------------------------------
# part 2b: tables from the saved arms
# --------------------------------------------------------------------------------------------------
def load_arm(folder: Path, log_file: Path) -> dict:
    return dict(cars=pd.read_pickle(folder / "cars.pkl"), types=pd.read_pickle(folder / "types.pkl"),
                report=(folder / "household_report.json").read_text(encoding="utf-8"),
                meta=json.loads((folder / "arm_meta.json").read_text(encoding="utf-8")),
                log=log_file.read_text(encoding="utf-8", errors="replace"))


def differing_rows(left: pd.Series, right: pd.Series) -> int:
    same = (left == right) | (left.isna() & right.isna())
    return int((~same).sum())


def compare_frames(left: pd.DataFrame, right: pd.DataFrame) -> dict:
    """Exact comparison of two frames: columns, dtypes, row order and every value."""
    result = dict(rows_equal=len(left) == len(right), columns_equal=list(left.columns) == list(right.columns),
                  equals=bool(left.equals(right)), differing_columns={})
    if result["rows_equal"] and result["columns_equal"]:
        for column in left.columns:
            n = differing_rows(left[column], right[column])
            if n or left[column].dtype != right[column].dtype:
                result["differing_columns"][column] = dict(
                    rows=n, dtypes=[str(left[column].dtype), str(right[column].dtype)])
    else:
        result["differing_columns"] = dict(
            only_left=sorted(set(left.columns) - set(right.columns)),
            only_right=sorted(set(right.columns) - set(left.columns)))
    return result


def off_equals_main(arms: dict) -> dict:
    main, off = arms["main"], arms["off"]
    cars = compare_frames(main["cars"], off["cars"])
    types = compare_frames(main["types"], off["types"])
    report = main["report"] == off["report"]
    return dict(cars=cars, types=types, household_report_identical=report,
                passed=bool(cars["equals"] and types["equals"] and report),
                cars_rows=len(main["cars"]), car_columns=len(main["cars"].columns),
                type_rows=len(main["types"]))


def register_private_bev_percent(data_path: Path) -> dict:
    """Private battery-electric share of the registered cars per district in %, from the committed table."""
    table = pd.read_csv(data_path / "braunschweig/kba/derived/kba_kreis_holder.csv", dtype={"kreis_ags5": str})
    table = table.set_index("kreis_ags5")
    missing = [code for code in DISTRICTS if code not in table.index]
    if missing:
        raise ValueError(f"kba_kreis_holder.csv has no row for {missing}")
    share = 100.0 * table.loc[DISTRICTS, "private_bev"] / table.loc[DISTRICTS, "private_bev_base"]
    if not np.isfinite(share.to_numpy(dtype=float)).all():
        raise ValueError("Non-finite private battery-electric share in kba_kreis_holder.csv: " + str(share.to_dict()))
    LOG.info("[register] electric_source per district: %s", table.loc[DISTRICTS, "electric_source"].to_dict())
    return {code: float(value) for code, value in share.items()}


def private_bev_share(arms: dict, register: dict) -> pd.DataFrame:
    rows = []
    for name, arm in arms.items():
        cars = arm["cars"]
        for code in DISTRICTS:
            district = cars[cars.kreis_ags5 == code]
            private = district[district.holder_type == "private"]
            bev = int((private.powertrain == "bev").sum())
            share = 100.0 * bev / len(private)
            reference = register[code]
            rows.append(dict(arm=name, kreis_ags5=code, cars=len(district), private_cars=len(private),
                             private_bev_cars=bev, private_bev_share_pct=round(share, 3),
                             register_private_bev_share_pct=round(reference, 3),
                             difference_points=round(share - reference, 3),
                             within_tolerance=abs(share - reference) <= PRIVATE_BEV_TOLERANCE_POINTS))
    return pd.DataFrame(rows)


def with_region(cars: pd.DataFrame):
    """Yield ``(scope, frame)`` for every district and the whole region."""
    for code in DISTRICTS:
        yield code, cars[cars.kreis_ags5 == code]
    yield "region", cars


def read_survey_table(path: Path) -> pd.DataFrame:
    return pd.read_csv(path, comment="#", dtype={"kreis_ags5": str})


def drive_type_tables(before: pd.DataFrame, after: pd.DataFrame, survey: pd.DataFrame):
    before = before.assign(drive=before.powertrain.map(SURVEY_CLASS))
    after = after.assign(drive=after.powertrain.map(SURVEY_CLASS))
    rows = []
    for scope, frame in with_region(before):
        other = dict(with_region(after))[scope]
        for drive in DRIVE_TYPES:
            row = dict(scope=scope, drive_type=drive, cars_before=int((frame.drive == drive).sum()),
                       cars_after=int((other.drive == drive).sum()), cars_total=len(frame),
                       share_before_pct=pct((frame.drive == drive).mean()),
                       share_after_pct=pct((other.drive == drive).mean()))
            for name in ("MiD2023", "SrV2023"):
                match = survey[(survey.kreis_ags5 == scope) & (survey.survey == name)]
                row[f"{name}_pct"] = float(match[f"{drive}_pct"].iloc[0]) if len(match) else np.nan
            rows.append(row)
    table = pd.DataFrame(rows)
    mad = []
    districts = table[table.scope != "region"]
    for name in ("MiD2023", "SrV2023"):
        for drive in DRIVE_TYPES:
            part = districts[(districts.drive_type == drive) & districts[f"{name}_pct"].notna()]
            mad.append(dict(survey=name, drive_type=drive, districts=len(part),
                            mean_abs_diff_before_points=round(float((part.share_before_pct - part[f"{name}_pct"]).abs().mean()), 3),
                            mean_abs_diff_after_points=round(float((part.share_after_pct - part[f"{name}_pct"]).abs().mean()), 3)))
    return table, pd.DataFrame(mad)


def euro_tables(before: pd.DataFrame, after: pd.DataFrame):
    rows = []
    for scope, frame in with_region(before):
        other = dict(with_region(after))[scope]
        a = frame.groupby(["powertrain", "euro_class"]).size().rename("cars_before")
        b = other.groupby(["powertrain", "euro_class"]).size().rename("cars_after")
        both = pd.concat([a, b], axis=1).fillna(0).astype(int).reset_index()
        for column in ("before", "after"):
            both[f"share_{column}_pct"] = pct(both[f"cars_{column}"] / both.groupby("powertrain")[f"cars_{column}"].transform("sum"))
        rows.append(both.assign(scope=scope))
    euro = pd.concat(rows, ignore_index=True)
    euro = euro[["scope", "powertrain", "euro_class", "cars_before", "cars_after", "share_before_pct", "share_after_pct"]]
    a = before.groupby(["hbefa_tech", "hbefa_emission"]).size().rename("cars_before")
    b = after.groupby(["hbefa_tech", "hbefa_emission"]).size().rename("cars_after")
    emission = pd.concat([a, b], axis=1).fillna(0).astype(int)
    emission["difference"] = emission.cars_after - emission.cars_before
    return euro, emission.reset_index()


def electric_level_table(arms: dict, models: dict, tables: dict, normalise, crosswalk) -> tuple[pd.DataFrame, dict, dict]:
    """Share in the table of the arm, share drawn, and the mean municipal factor over the arm's cars.

    The third result holds per arm the cars and the shares the model asks for by district, segment and municipality.
    """
    rows, uncovered, asked = [], {}, {}
    for name in ("off", "on"):
        cars, model = arms[name]["cars"], models[name]
        groups = cars.groupby(["kreis_ags5", "segment", "gemeinde"], dropna=False).size().rename("n").reset_index()
        for power in ("bev", "phev"):
            idx = model.powertrains.index(power)
            with_m, without_m = [], []
            for kreis, segment, gemeinde in zip(groups.kreis_ags5, groups.segment, groups.gemeinde):
                with_m.append(model.powertrain_probabilities(segment, kreis, gemeinde)[idx])
                without_m.append(model.powertrain_probabilities(segment, kreis, None)[idx])
            groups[f"with_{power}"], groups[f"without_{power}"] = with_m, without_m
        asked[name] = groups
        keys = groups.gemeinde.map(normalise)
        keys = pd.Series([f"{k}/{crosswalk(k, g)}" for k, g in zip(groups.kreis_ags5, keys)], index=groups.index)
        for power in ("bev", "phev"):
            missing = set(model.municipal_factor_coverage[power].missing)
            uncovered[f"{name}_{power}"] = dict(
                municipalities_without_factor=len(missing),
                cars_in_them=int(groups.n[keys.isin(missing)].sum()))
        for scope in DISTRICTS:
            part = groups[groups.kreis_ags5 == scope]
            district = cars[cars.kreis_ags5 == scope]
            for power in ("bev", "phev"):
                share_table = float(tables[name].loc[tables[name].kreis_ags5 == scope, f"{power}_share"].iloc[0])
                drawn = float((district.powertrain == power).mean())
                with_p = float(np.average(part[f"with_{power}"], weights=part.n))
                without_p = float(np.average(part[f"without_{power}"], weights=part.n))
                rows.append(dict(
                    arm=name, kreis_ags5=scope, powertrain=power, cars=len(district),
                    table_share_pct=pct(share_table, 3), drawn_share_pct=pct(drawn, 3),
                    difference_points=round(100 * (drawn - share_table), 3),
                    binomial_se_points=round(100 * math.sqrt(share_table * (1 - share_table) / len(district)), 3),
                    expected_with_municipality_pct=pct(with_p, 3), expected_without_municipality_pct=pct(without_p, 3),
                    mean_municipal_factor=round(with_p / without_p, 4)))
    return pd.DataFrame(rows), uncovered, asked


def national_electric_only_shares(segment_model: pd.DataFrame, model_fuel: pd.DataFrame,
                                  segment_powertrain: pd.DataFrame) -> tuple[float, float]:
    """Electric-only model series in the national stock (all holders): share of all cars, share of the
    battery-electric cars. Weight of a series = share of its segment times its share within the segment."""
    series = segment_model.merge(model_fuel[["segment", "model", "bev_share"]], on=["segment", "model"], how="left",
                                 validate="one_to_one")
    series = series.merge(segment_powertrain[["segment", "segment_share"]], on="segment", how="left",
                          validate="many_to_one")
    if series[["share", "bev_share", "segment_share"]].isna().any().any():
        raise ValueError("A model series has no share, no battery-electric share or no segment share")
    weight = series.share * series.segment_share
    electric_only = float(weight[series.bev_share == 1.0].sum())
    return electric_only / float(weight.sum()), electric_only / float((weight * series.bev_share).sum())


def electric_only_table(arms: dict, electric_only_series: set) -> pd.DataFrame:
    """Battery-electric cars per arm and district, split into electric-only model series and all others."""
    rows = []
    for name, arm in arms.items():
        for scope, frame in with_region(arm["cars"]):
            bev = frame.powertrain == "bev"
            fixed = frame.model.isin(electric_only_series)
            if (fixed & ~bev).any():
                raise ValueError(f"Arm {name}, {scope}: a car of an electric-only series has another drive type")
            rows.append(dict(arm=name, scope=scope, cars=len(frame), bev_cars=int(bev.sum()),
                             bev_cars_electric_only_series=int(fixed.sum()),
                             bev_cars_other_series=int((bev & ~fixed).sum()),
                             electric_only_share_of_bev_cars_pct=pct(fixed.sum() / bev.sum()),
                             electric_only_share_of_all_cars_pct=pct(fixed.mean())))
    return pd.DataFrame(rows)


def municipal_bev_table(arms: dict, asked: dict) -> tuple[pd.DataFrame, dict]:
    """Battery-electric share asked for by the drive type model and share drawn, per municipality.

    Only districts with several municipalities, and municipalities with ``MIN_MUNICIPALITY_CARS`` or more cars.
    The second result is the slope of drawn on asked per arm and district (least squares, weighted with the cars).
    """
    tables, slopes = [], {}
    for name, groups in asked.items():
        part = groups.assign(asked=groups.with_bev * groups.n)
        table = part.groupby(["kreis_ags5", "gemeinde"])[["n", "asked"]].sum()
        table["asked"] /= table.n
        cars = arms[name]["cars"]
        table["drawn"] = (cars.powertrain == "bev").groupby([cars.kreis_ags5, cars.gemeinde]).mean()
        table = table[table.groupby("kreis_ags5").n.transform("size") > 1]
        table = table[table.n >= MIN_MUNICIPALITY_CARS].reset_index()
        slopes[name] = {}
        for kreis, rows in table.groupby("kreis_ags5"):
            x, y = (rows[c] - np.average(rows[c], weights=rows.n) for c in ("asked", "drawn"))
            slopes[name][kreis] = round(float((rows.n * x * y).sum() / (rows.n * x * x).sum()), 3)
        tables.append(pd.DataFrame(dict(
            arm=name, kreis_ags5=table.kreis_ags5, gemeinde=table.gemeinde, cars=table.n,
            asked_bev_share_pct=pct(table.asked, 3), drawn_bev_share_pct=pct(table.drawn, 3))))
    return pd.concat(tables, ignore_index=True), slopes


def company_table(cars: pd.DataFrame, assumed: dict) -> pd.DataFrame:
    rows = []
    for scope, frame in with_region(cars):
        survey = "mid" if scope == "03103" else ("srv" if scope in SRV_DISTRICTS else "mixed")
        for drive in ["all", "petrol", "diesel", "gas", "bev", "phev", "hybrid", "other"]:
            part = frame if drive == "all" else frame[frame.powertrain == drive]
            if scope == "region":
                assumed_share = np.nan
            elif drive == "all":
                counts = frame.powertrain.value_counts()
                assumed_share = float((counts * assumed[survey].reindex(counts.index)).sum() / counts.sum())
            else:
                assumed_share = float(assumed[survey][drive])
            rows.append(dict(
                scope=scope, drive_type=drive, cars=len(part),
                company_cars=int((part.holder_type == "company").sum()),
                other_holder_cars=int((part.holder_type == "other").sum()),
                company_share_pct=pct((part.holder_type == "company").mean(), 2) if len(part) else np.nan,
                non_private_share_pct=pct((part.holder_type != "private").mean(), 2) if len(part) else np.nan,
                assumed_company_share_pct=pct(assumed_share, 2) if np.isfinite(assumed_share) else np.nan,
                assumed_from=survey if scope != "region" else ""))
    table = pd.DataFrame(rows)
    bev_company = table[table.drive_type == "bev"].set_index("scope").company_cars
    all_company = table[table.drive_type == "all"].set_index("scope").company_cars
    table["bev_share_of_company_cars_pct"] = np.where(
        table.drive_type == "bev", pct(table.scope.map(bev_company) / table.scope.map(all_company), 2), np.nan)
    return table


LOG_PATTERNS = {
    "rake_target_unreachable_under": r"UNREACHABLE \(under target\)",
    "rake_target_unreachable_over": r"UNREACHABLE \(over target\)",
    "bev_target_below_fixed_model_share": r"BEV target [0-9.]+ is below fixed model share",
}


def log_counts(log: str) -> dict:
    counts = {key: len(re.findall(pattern, log)) for key, pattern in LOG_PATTERNS.items()}
    counts["salzgitter_bev_target_below_fixed_model_share"] = len(
        re.findall(r"Kreis 03102 BEV target [0-9.]+ is below fixed model share", log))
    lines = [line for line in log.splitlines() if "margins of drive type and Euro class" in line]
    counts["margins_line"] = re.sub(r"^.*?\] ", "", lines[0]) if lines else "no such line in this log"
    return counts


def build_tables(args) -> None:
    activate_code(args.code_dir)
    from braunschweig.data.kba import fleet_tables
    from braunschweig.synthesis.vehicles import fleet_sampling_de as fleet
    from scripts.build_household_fleet_margins import company_shares

    arms = {name: load_arm(args.arms_dir / name, args.arms_dir / f"{name}.log") for name in ARMS}
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    survey = read_survey_table(args.survey_table)
    summary = dict(arms={n: a["meta"] for n, a in arms.items()})

    summary["off_equals_main"] = c3 = off_equals_main(arms)
    c5 = private_bev_share(arms, register_private_bev_percent(args.data_path))
    c5.to_csv(out / "private_bev_share_by_kreis.csv", index=False, lineterminator="\n")
    on_rows = c5[c5.arm == "on"]
    summary["private_bev_share_on"] = dict(passed=bool(on_rows.within_tolerance.all()),
                                max_abs_difference_points=float(on_rows.difference_points.abs().max()))

    before, after = arms["main"]["cars"], arms["on"]["cars"]
    drive, mad = drive_type_tables(before, after, survey)
    drive.to_csv(out / "drive_type_by_kreis.csv", index=False, lineterminator="\n")
    mad.to_csv(out / "drive_type_survey_mean_abs_difference.csv", index=False, lineterminator="\n")
    euro, emission = euro_tables(before, after)
    euro.to_csv(out / "euro_class_by_fuel_group.csv", index=False, lineterminator="\n")
    emission.to_csv(out / "emission_class_cars_region.csv", index=False, lineterminator="\n")

    data_path = args.data_path
    segments = fleet.SegmentModel.from_data_path(str(data_path)).segments
    models = {name: fleet.PowertrainModel.from_data_path(str(data_path), segments, household_margins=on)
              for name, on in (("off", False), ("on", True))}
    fuel = {name: fleet_tables.load_kreis_fuel(str(data_path), household=on).assign(
        kreis_ags5=lambda d: d.kreis_ags5.astype(str)) for name, on in (("off", False), ("on", True))}
    electric, uncovered, asked = electric_level_table(arms, models, fuel, fleet.normalize_gemeinde_name,
                                                      fleet.apply_gebietsstand_crosswalk)
    electric.to_csv(out / "electric_level_by_kreis.csv", index=False, lineterminator="\n")

    model_fuel = fleet_tables.load_model_fuel(str(data_path))
    electric_only = electric_only_table(arms, set(model_fuel.model[model_fuel.bev_share == 1.0]))
    electric_only.to_csv(out / "electric_only_series_by_kreis.csv", index=False, lineterminator="\n")
    municipal, slopes = municipal_bev_table(arms, asked)
    municipal.to_csv(out / "bev_share_by_gemeinde.csv", index=False, lineterminator="\n")
    of_cars, of_bev = national_electric_only_shares(fleet_tables.load_segment_model(str(data_path)), model_fuel,
                                                    fleet_tables.load_segment_powertrain(str(data_path)))
    # Three cities have a second row with an eight-digit code inside their district.
    districts = {name: table[table.kreis_ags5.str.len() == 5] for name, table in fuel.items()}

    derived = data_path / "braunschweig/kba/derived"
    assumed = company_shares(json.loads((derived / "srv2023_holder.json").read_text(encoding="utf-8")),
                             pd.read_csv(derived / "mid2023_holder.csv", comment="#"))
    company = company_table(after, assumed)
    company.to_csv(out / "company_holder_by_kreis.csv", index=False, lineterminator="\n")

    summary["warnings_per_arm"] = {n: log_counts(a["log"]) for n, a in arms.items()}
    summary["cars_without_municipal_electric_factor"] = uncovered
    summary["drive_type_survey_mean_abs_difference"] = mad.to_dict("records")
    summary["salzgitter_private_bev"] = c5[c5.kreis_ags5 == "03102"].to_dict("records")
    summary["electric_only_series"] = dict(
        national_share_of_cars_pct=pct(of_cars, 3), national_share_of_bev_cars_pct=pct(of_bev, 2),
        districts=len(districts["on"]),
        districts_below_national_share={
            table: int((districts[name].bev / districts[name].total < of_cars).sum())
            for table, name in (("household", "on"), ("registered", "off"))},
        region_districts_below_national_share={
            table: [k for k, share in zip(districts[name].kreis_ags5, districts[name].bev / districts[name].total)
                    if k in DISTRICTS and share < of_cars]
            for table, name in (("household", "on"), ("registered", "off"))})
    summary["municipal_bev_share"] = dict(
        municipalities=int((municipal.arm == "on").sum()), min_cars=MIN_MUNICIPALITY_CARS,
        slope_drawn_on_asked=slopes)
    summary["electric_level_overall"] = {
        f"{name}_{power}": dict(
            drawn_pct=pct(float((arms[name]["cars"].powertrain == power).mean()), 3),
            table_weighted_pct=pct(float((electric[(electric.arm == name) & (electric.powertrain == power)]
                                          .eval("table_share_pct * cars").sum()
                                          / electric[(electric.arm == name) & (electric.powertrain == power)].cars.sum())) / 100, 3))
        for name in ("off", "on") for power in ("bev", "phev")}
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=float) + "\n", encoding="utf-8")
    LOG.info("[tables] off equals main: %s; private battery-electric share of arm on within tolerance: %s",
             c3["passed"], summary["private_bev_share_on"]["passed"])


def register_table_commands(sub):
    survey = sub.add_parser("survey", help="build the survey table from the restricted SrV file")
    survey.add_argument("--code-dir", type=Path, required=True, help="Repository root (for scripts.build_mid_holder)")
    survey.add_argument("--srv-households", type=Path, required=True, help="SrV2023_Haushalte.csv")
    survey.add_argument("--mid-pdf", type=Path, required=True, help="MiD 2023 regional tabulation PDF (hashed only)")
    survey.add_argument("--output", type=Path, required=True)
    survey.set_defaults(run=build_survey_table)
    tables = sub.add_parser("tables", help="build all tables from the saved arms (no new draw)")
    tables.add_argument("--code-dir", type=Path, required=True, help="Repository root of the branch")
    tables.add_argument("--arms-dir", type=Path, required=True, help="Folder with main/, off/, on/ and <arm>.log")
    tables.add_argument("--survey-table", type=Path, required=True)
    tables.add_argument("--data-path", type=Path, required=True)
    tables.add_argument("--output-dir", type=Path, required=True)
    tables.set_defaults(run=build_tables)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    arm = sub.add_parser("arm", help="replay the household stage of one code state")
    arm.add_argument("--arm", choices=ARMS, required=True)
    arm.add_argument("--code-dir", type=Path, required=True, help="Repository root of the code state")
    arm.add_argument("--inventory", type=Path, required=True, help="Archived household cars (Parquet)")
    arm.add_argument("--data-path", type=Path, required=True, help="Model data folder (eqasim-data/data)")
    arm.add_argument("--output", type=Path, required=True, help="New local folder for the arm (restricted)")
    arm.add_argument("--seed", type=int, default=1234)
    arm.add_argument("--household-modulus", type=int, default=1,
                     help="Small test: keep only households with id divisible by this number")
    arm.set_defaults(run=run_arm)
    register_table_commands(sub)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    args.run(args)


if __name__ == "__main__":
    main()
