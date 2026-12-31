"""Measure the household fleet before and after three changes of the draw (#869).

The household margins (ADR-0290), the drive type before the model series (ADR-0291), and the Euro classes by registration year
with the cars near the registered proportions (ADR-0299, ADR-0300). Each comparison has its own run manifest:
``fleet-household-margins-residents-2026-12-23``, ``fleet-powertrain-first-residents-2026-12-23`` and
``fleet-registered-proportions-residents-2026-12-26``.
The parts, no local path inside:

``arm``     Replay the whole household vehicle stage (``household.execute``) of one code state on an
            archived inventory of household cars. The inventory replaces
            ``household.build_household_car_frame``; every later step (holder, area age, vehicle type
            matching, engine, power, dated Euro matching) runs as in production. One process per arm,
            with the code of that state first in ``sys.path``. Writes the finished cars, the vehicle
            types and ``household_report.json`` for part two.
``survey``  Drive type shares per district from the SrV 2023 household file (aggregates only).
``tables``  Build every aggregate table of one comparison from the saved arms, without a new draw.
``districts``  Battery-electric share of in-commuter cars in all German districts, for both orders of the draw.
``catalogue``  Registered cars per model series and drive type against the cars behind the vehicle types that the engine
            step finds for them, for the type catalogue as scraped and with the names and types of ADR-0295.
``type-displacements``  Displacement of the most similar vehicle type against the published one (ADR-0295).
``proportions``  Every aggregate table of the third comparison from the saved arms: ages, Euro classes, rare vehicle types and
            the arms with another limit.
``euro-years``  Checks of the years of the Euro classes (ADR-0299) on the KBA tables, without a fleet.

Arms: see ``ARMS``. ``on_again`` is the folder of arm ``on`` replayed with the code that knows the second switch,
``first_again`` that of arm ``first`` replayed with the code that knows the other two.

Switched off in every arm because the inventory lacks the input: the motorhome age tilt (owner age),
the 5 km electric grid (home coordinates) and home parking and charging (housing type).

The inventory holds restricted records. Nothing written by ``arm`` leaves the local scratch folder;
only the output of the other parts (aggregates) is meant to be committed.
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
from dataclasses import replace
from pathlib import Path

import numpy as np
import pandas as pd

LOG = logging.getLogger("household_margins_replay")

SWITCHES = ("fleet_household_margins_enabled", "fleet_powertrain_first_enabled", "fleet_euro_by_registration_year_enabled",
            "fleet_registered_proportions_enabled")
#: Arm -> the fleet switches it sets. ``main`` runs the code of origin/main, which knows none of them.
ARMS = {
    "main": {},
    "off": dict(zip(SWITCHES, (False, False, False, False))),
    "on": dict(zip(SWITCHES, (True, False, False, False))),
    "first": dict(zip(SWITCHES, (True, True, False, False))),
    "registered": dict(zip(SWITCHES, (True, True, True, True))),
}
MAX_RATIO = "fleet_registered_proportions_max_ratio"
# ``registered`` with another limit than the default. No share comes near the last one.
ARMS.update({f"limit_{ratio}": {**ARMS["registered"], MAX_RATIO: ratio} for ratio in (3, 10, 1000)})
#: Comparison -> the two folders that must hold the same cars, the arms in the tables, the states before and after.
COMPARISONS = {
    "margins": dict(same=("main", "off"), shown=("main", "off", "on"), before="main", after="on"),
    "order": dict(same=("on", "on_again"), shown=("on", "first"), before="on", after="first"),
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

# Classes of districts by the battery-electric share of their household table, in %. The electric-only model series have
# 2.0 % of the national stock.
DISTRICT_CLASSES = [0.0, 1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 100.0]

# First years of the vehicle types on which the displacement of a similar type is tested. The types without a published
# displacement are of 2024 and 2025, apart from a few.
TESTED_FIRST_YEARS = range(2010, 2025)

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
    known = sorted(set(SWITCHES) & set(config))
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
                **{key: context.values.get(key) for key in (*SWITCHES, MAX_RATIO)},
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


def same_fleet(left: dict, right: dict) -> dict:
    """Compare the fleet of the code before (``left``) with the one of later code, whose report file can have more sections."""
    cars = compare_frames(left["cars"], right["cars"])
    types = compare_frames(left["types"], right["types"])
    before, after = (json.loads(fleet["report"]) for fleet in (left, right))
    differing = sorted(name for name in before if name not in after or before[name] != after[name])
    report = dict(sections_equal=not differing, differing_sections=differing, later_sections=sorted(after.keys() - before.keys()))
    return dict(cars=cars, types=types, household_report=report,
                passed=bool(cars["equals"] and types["equals"] and report["sections_equal"]),
                cars_rows=len(left["cars"]), car_columns=len(left["cars"].columns),
                type_rows=len(left["types"]))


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
            of_drive_type = both.groupby("powertrain")[f"cars_{column}"].transform("sum")
            both[f"share_{column}_pct"] = pct(both[f"cars_{column}"] / of_drive_type)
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
    for name, model in models.items():
        cars = arms[name]["cars"]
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


def expected_municipal_bev(cars: pd.DataFrame, data_path: Path) -> pd.Series:
    """Battery-electric share expected per district and municipality with the drive type first: the draw without its noise.

    It differs from the share asked for because the income factor is neutral for a district, not for a municipality.
    """
    from braunschweig.synthesis.vehicles import fleet_sampling_de as fleet
    from braunschweig.synthesis.vehicles.model_given_powertrain import ModelGivenPowertrain

    sampler = fleet.FleetSampler.from_data_path(str(data_path), household_margins=True)
    series = ModelGivenPowertrain.from_data_path(str(data_path))
    segments, index = sampler.segment_model.segments, {name: i for i, name in enumerate(fleet.POWERTRAINS)}
    groups = cars.groupby(["kreis_ags5", "gemeinde", "economic_status", "segment"]).size().rename("n").reset_index()
    expected = []
    for kreis, rows in groups.groupby("kreis_ags5"):
        homes = {home: i for i, home in enumerate(dict.fromkeys(zip(rows.gemeinde, rows.economic_status)))}
        shares, asked = fleet._shares_by_home_and_segment(
            [(kreis, gemeinde, None, None, status) for gemeinde, status in homes], segments, sampler.powertrain_model,
            sampler.ev_income_tilt, series)
        cells = [homes[home] for home in zip(rows.gemeinde, rows.economic_status)], [segments.index(s) for s in rows.segment]
        target = dict(zip(index, np.average(asked[cells], axis=0, weights=rows.n)))
        factors, _ = fleet._powertrain_rake_factors(shares[cells], target, index, kreis=kreis, weights=rows.n.to_numpy())
        given = shares[cells] * factors
        expected.append(rows.assign(bev=rows.n * given[:, index["bev"]] / given.sum(axis=1)))
    sums = pd.concat(expected).groupby(["kreis_ags5", "gemeinde"])[["n", "bev"]].sum()
    return sums.bev / sums.n


def level_table(arms: dict, models: dict) -> pd.DataFrame:
    """Share the places ask for and share drawn, of EVERY drive type, per district and in the region.

    Asked for is the mean over the cars of the shares of their municipality in their segment, without the income factor,
    which the rake takes back for the district as a whole.
    """
    rows = []
    for name, model in models.items():
        cars = arms[name]["cars"]
        keys = ["segment", "kreis_ags5", "gemeinde"]
        groups = cars.groupby(keys, dropna=False).size().rename("n").reset_index()
        asked = np.array([model.powertrain_probabilities(*place) for place in groups[keys].itertuples(index=False)])
        for scope, district in with_region(cars):
            part = groups.index if scope == "region" else groups.index[groups.kreis_ags5 == scope]
            shares = np.average(asked[part], axis=0, weights=groups.n[part])
            for powertrain, share in zip(model.powertrains, shares):
                gap, error = (district.powertrain == powertrain).mean() - share, math.sqrt(share * (1 - share) / len(district))
                rows.append(dict(arm=name, scope=scope, drive_type=powertrain, cars=len(district), asked_share_pct=pct(share, 3),
                                 drawn_share_pct=pct(share + gap, 3), difference_points=round(100 * gap, 3),
                                 difference_in_standard_errors=round(gap / error, 1) if error else 0.0))
    return pd.DataFrame(rows)


def segment_table(before: pd.DataFrame, after: pd.DataFrame, asked: pd.DataFrame, series: pd.DataFrame) -> pd.DataFrame:
    """Diesel share of the petrol and diesel cars and battery-electric share, per segment.

    ``series`` is the national stock (cars and drive type shares per model series), ``asked`` the shares the drive type
    model asks for in the districts and municipalities of the cars ``after``.
    """
    def drawn(cars):
        counts = pd.crosstab(cars.segment, cars.powertrain)
        return counts.diesel / (counts.diesel + counts.petrol), counts.bev / counts.sum(axis=1)

    stock = series[["petrol_share", "diesel_share"]].mul(series["count"], axis=0).groupby(series.segment).sum()
    (diesel_before, bev_before), (diesel_after, bev_after) = drawn(before), drawn(after)
    asked_bev = (asked.with_bev * asked.n).groupby(asked.segment).sum() / asked.n.groupby(asked.segment).sum()
    return pd.DataFrame(dict(
        cars_after=after.groupby("segment").size(),
        diesel_of_petrol_and_diesel_stock_pct=pct(stock.diesel_share / stock.sum(axis=1)),
        diesel_of_petrol_and_diesel_before_pct=pct(diesel_before), diesel_of_petrol_and_diesel_after_pct=pct(diesel_after),
        asked_bev_share_pct=pct(asked_bev), bev_share_before_pct=pct(bev_before), bev_share_after_pct=pct(bev_after),
    )).rename_axis("segment").reset_index()


def status_table(before: pd.DataFrame, after: pd.DataFrame, survey: pd.DataFrame) -> pd.DataFrame:
    """Battery-electric and plug-in share per economic status of the household: MiD 2023 (Germany), before, after."""
    rows = []
    for power in ("bev", "phev"):
        germany = survey[survey.powertrain == power].set_index("status").share
        for status in ["very_low", "low", "medium", "high", "very_high", "all"]:
            old, new = (cars if status == "all" else cars[cars.economic_status == status] for cars in (before, after))
            rows.append(dict(powertrain=power, economic_status=status, cars=len(new), mid2023_germany_pct=pct(germany[status]),
                             share_before_pct=pct((old.powertrain == power).mean()),
                             share_after_pct=pct((new.powertrain == power).mean())))
    return pd.DataFrame(rows)


def registered_types(data_path: Path):
    """The emission codes, the additions to the type catalogue and the registered types with their years, as in the stage."""
    from braunschweig.data.kba import catalogue_additions, fleet_tables, vehicle_emissions, vehicle_type_codes
    from braunschweig.synthesis.vehicles.variant_power import MODEL_TABLE, VariantTargets

    derived = data_path / fleet_tables.KBA_SUBDIR
    emissions = vehicle_emissions.read(derived / vehicle_emissions.TABLE)
    return emissions, *catalogue_additions.read(str(data_path)).with_registrations(
        emissions, VariantTargets.read(derived / MODEL_TABLE, model_age=True),
        vehicle_type_codes.read(derived / vehicle_type_codes.TABLE))


def dated_catalogue(data_path: Path):
    """The type catalogue and the registered types with the years of ADR-0295: those of the KBA and of the ADAC catalogue."""
    from braunschweig.data.kba import fleet_tables, hsn_tsn
    from braunschweig.synthesis.vehicles import adac

    emissions, additions, targets = registered_types(data_path)
    lookup = hsn_tsn.HsnTsnLookup.from_data_path(
        str(data_path), fuel_codes=targets.fuel_codes, emissions=emissions, additions=additions)
    return lookup, replace(targets, adac_years=adac.read(
        data_path / fleet_tables.KBA_SUBDIR / adac.TABLE, lookup._variants, targets.periods).years)


def types_on_sale(targets) -> tuple[pd.DataFrame, np.ndarray]:
    """Was a vehicle type (hsn, tsn, kW) registered as a new car in the years of an age band (columns)? And its cars in Germany."""
    from braunschweig.data.kba import fleet_tables

    on_sale = pd.DataFrame([targets.cars_by_age(key) > 0 for key in targets.periods],
                           index=pd.MultiIndex.from_tuples(targets.periods), columns=list(fleet_tables.AGE_BAND_LABELS))
    return on_sale, np.array([period.stock for period in targets.periods.values()])


def ages_of_series(data_path: Path, lookup, targets) -> pd.DataFrame:
    """Share of the age bands (columns) in the registered cars of each model series, segment and drive type with dated types."""
    from braunschweig.data.kba import fleet_tables
    from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
    from braunschweig.data.kba.hsn_tsn import canonical_brand
    from braunschweig.synthesis.vehicles.model_given_powertrain import ModelGivenPowertrain

    ages = {}
    for segment, drive, model, _ in ModelGivenPowertrain.from_data_path(str(data_path)).registered():
        fuels = [fuel for fuel, powertrain in FUEL_STRING_TO_POWERTRAIN.items() if powertrain == drive]
        if fuels:
            pool, tier = lookup._strict_pool(canonical_brand(model.split(" ", 1)[0]), model, drive, fuels, segment)
            ages[model, segment, drive] = targets.registered_ages(pool) if tier == "exact" else 0
    table = pd.DataFrame({key: cars for key, cars in ages.items() if np.any(cars)}, index=list(fleet_tables.AGE_BAND_LABELS)).T
    return table.div(table.sum(axis=1), axis=0)


def engine_table(before: pd.DataFrame, after: pd.DataFrame, on_sale: pd.DataFrame, registered: np.ndarray) -> pd.DataFrame:
    """Engines of all cars and of the groups that the type catalogue as scraped knows little about, before and after.

    ``type_of_another_entry``: the vehicle type is not one of the KBA entry of the car (match tier other than ``exact``) but of
    its marque, its segment or any car. ``type_not_on_sale``: no new car of the type was registered when the car was new, by
    ``types_on_sale``. ``type_of_unknown_year``: the car has a type without a year, or none. ``beyond_german_stock``: the cars of
    a type in the group beyond all its registered cars in Germany, summed over the types with a year.
    ``displacement_of_a_similar_type``: neither a list nor a public page gives the displacement of the type.
    The group of the cars without a segment (ADR-0300) is left out if neither fleet has one.
    """
    bands = {band: column for column, band in enumerate(on_sale.columns)}
    rows = []
    groups = ["all cars", "gas cars", "collective entries", "motorhomes"]
    if after.segment.eq("sonstige").any():
        groups.append("cars without a segment")
    for name in groups:
        for fleet, cars in (("before", before), ("after", after)):
            motorhomes, no_segment = cars.segment.eq("wohnmobile"), cars.segment.eq("sonstige")
            cars = cars[{"all cars": cars.segment.notna(), "gas cars": cars.powertrain.eq("gas"), "motorhomes": motorhomes,
                         "collective entries": cars.model.str.endswith("SONSTIGE") & ~motorhomes & ~no_segment,
                         "cars without a segment": no_segment}[name]]
            place = on_sale.index.get_indexer(pd.MultiIndex.from_arrays([cars.hsn, cars.tsn, cars.engine_power_kw.astype(int)]))
            sold = on_sale.to_numpy()[place, cars.age_band.map(bands)]
            of_type = np.bincount(place[place >= 0], minlength=len(on_sale))
            rows.append(dict(
                group=name, fleet=fleet, cars=len(cars), type_of_another_entry=int(cars.hsn_tsn_match_tier.ne("exact").sum()),
                type_not_on_sale=int((~sold[place >= 0]).sum()), type_of_unknown_year=int((place < 0).sum()),
                beyond_german_stock=int(np.maximum(of_type - registered, 0).sum()),
                unknown_displacement=int(cars.displacement_ccm.isna().sum()),
                displacement_of_a_similar_type=(
                    int(cars.displacement_source.eq("similar_type").sum()) if "displacement_source" in cars else 0),
                mean_power_kw=round(float(cars.engine_power_kw.mean()), 1) if len(cars) else None))
    return pd.DataFrame(rows)


def gas_table(before: pd.DataFrame, after: pd.DataFrame, marque_gas: pd.Series, marques_of) -> pd.DataFrame:
    """Gas cars per marque, before and after, against the registered ones of Germany, scaled to the gas cars after."""
    drawn = [marques_of(cars.model[cars.powertrain.eq("gas")], marque_gas.index).value_counts() for cars in (before, after)]
    germany = marque_gas.drop("SONSTIGE")
    table = pd.DataFrame(dict(registered_in_germany=germany, scaled_to_the_region=germany / germany.sum() * drawn[1].sum(),
                              gas_cars_before=drawn[0], gas_cars_after=drawn[1])).fillna(0).round().astype(int)
    return table[table.iloc[:, 1:].any(axis=1)].sort_values("registered_in_germany", ascending=False).rename_axis(
        "marque").reset_index()


def build_district_table(args) -> None:
    """In-commuter cars of synthetic owners in every German district, drawn in both orders, by class of the district.

    ``build_incommuter_fleet`` is the function of the in-commuter stage. The owners are spread evenly over the economic
    status, so the income gradient leaves the share of a district alone.
    """
    activate_code(args.code_dir)
    from braunschweig.data.kba import fleet_tables
    from braunschweig.synthesis.incommuters import build_incommuter_fleet

    table = fleet_tables.load_kreis_fuel(str(args.data_path), household=True).assign(
        kreis_ags5=lambda d: d.kreis_ags5.astype(str), asked=lambda d: d.bev / d.total)
    table = table[table.kreis_ags5.str.len() == 5].set_index("kreis_ags5")
    districts = np.repeat(table.index.to_numpy(), args.cars_per_district)
    number = len(districts)
    for column, first in (("before", False), ("after", True)):
        _types, cars = build_incommuter_fleet(
            np.arange(number), np.full(number, "car"), districts, np.resize(list(fleet_tables.STATUS_LABELS), number),
            np.full(number, 45.0), str(args.data_path), np.random.default_rng(args.seed), household_margins=True,
            powertrain_first=first)
        table[column] = (cars.powertrain == "bev").groupby(districts).mean()
    share_class = pd.cut(100 * table.asked, DISTRICT_CLASSES, right=False)
    rows = table.groupby(share_class, observed=True)[["asked", "before", "after"]].mean().apply(pct, digits=3)
    rows.insert(0, "districts", table.groupby(share_class, observed=True).size())
    rows.insert(1, "cars", rows.districts * args.cars_per_district)
    rows.columns = ["districts", "cars", "table_bev_share_pct", "drawn_before_pct", "drawn_after_pct"]
    rows.index = [f"{c.left:g} to {c.right:g}" for c in rows.index]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rows.rename_axis("table_bev_share_class_pct").to_csv(args.output, lineterminator="\n")
    LOG.info("[districts] mean absolute difference of a district, before %.3f and after %.3f points; binomial noise of "
             "%d cars at 3 %%: %.3f points", *(100 * (table[c] - table.asked).abs().mean() for c in ("before", "after")),
             args.cars_per_district, 100 * math.sqrt(2 / math.pi * 0.03 * 0.97 / args.cars_per_district))
    print(rows.to_string())


def build_catalogue_table(args) -> None:
    """Registered cars of a model series and drive type, and the cars behind the vehicle types found for them.

    ``segment`` is empty for the cars of a series in all segments but motorhomes. Motorhomes and the collective entries of a
    segment ("SONSTIGE") only show the types that no other cars have. Where these have fewer cars than registered, the model
    gives the rest of the motorhomes the types of similar ones (ADR-0295). An empty cell: no such type has this drive type. A
    zero: the types have no known stock. Only the rows that the additions change and the rows still without a type.
    """
    activate_code(args.code_dir)
    from braunschweig.data.kba import fleet_tables, hsn_tsn
    from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN

    data_path = str(args.data_path)
    emissions, additions, targets = registered_types(args.data_path)
    series = fleet_tables.load_segment_model(data_path).merge(
        fleet_tables.load_model_fuel(data_path), on=["segment", "model"], validate="one_to_one")
    series = series[series.segment.ne("sonstige")]  # cars without a segment have no series (ADR-0300)
    collective, motorhomes = series.model.str.endswith("SONSTIGE"), series.segment.eq("wohnmobile")
    group = pd.Series("series", series.index).mask(collective, "collective entries").mask(motorhomes, "motorhomes")
    only_motorhomes = set(series.model[motorhomes & ~collective]) - set(series.model[~motorhomes])
    drives = ["petrol", "diesel", "hybrid", "phev", "bev"]
    cars = series[[f"{drive}_share" for drive in drives]].mul(series["count"], axis=0).set_axis(drives, axis=1)
    table = cars.groupby([group.rename("group"), series.segment.where(collective | motorhomes, ""), series.model]).sum()
    table = table.rename_axis(columns="drive_type").stack().rename("registered_cars").reset_index()
    table = table[table.registered_cars.gt(0)].reset_index(drop=True)
    types = additions.vehicle_types
    own_types = (types.hsn + "/" + types.tsn).groupby([types.segment, types.model]).agg(set)

    def behind(lookup, segment, model, drive):
        keys = set()
        for name in (drive, "gas") if drive == "petrol" else (drive,):  # the KBA counts gas cars as petrol
            fuels = [fuel for fuel, value in FUEL_STRING_TO_POWERTRAIN.items() if value == name]
            pool, tier = lookup._strict_pool(hsn_tsn.canonical_brand(model.split(" ", 1)[0]), model, name, fuels, segment or None)
            if tier == "exact":
                keys.update(zip(pool.hsn, pool.tsn, pool.power_kw))  # gas cars also have the types of petrol cars
        if segment and model not in only_motorhomes:
            keys = {key for key in keys if "/".join(key[:2]) in own_types.get((segment, model), ())}
        return sum(targets.periods[key].stock for key in keys.intersection(targets.periods)) if keys else np.nan

    for column, chosen in (("cars_of_types_as_scraped", None), ("cars_of_types_with_additions", additions)):
        lookup = hsn_tsn.HsnTsnLookup.from_data_path(
            data_path, fuel_codes=targets.fuel_codes, emissions=emissions, additions=chosen)
        table[column] = [behind(lookup, *key) for key in zip(table.segment, table.model, table.drive_type)]
        for name, part in table.groupby("group"):
            known = part[column].notna()
            large = part[known & part.registered_cars.ge(1_000)]
            close = (large[column] / large.registered_cars).between(0.9, 1.1)
            LOG.info("[catalogue] %s, %s: %d of %d cars have no type of their entry and drive type. Of the %d cars in combinations "
                     "with a type and 1000 or more cars, %.1f %% have types with 0.9 to 1.1 times as many cars. All types: "
                     "%d cars.",
                     column, name, round(part.registered_cars[~known].sum()), round(part.registered_cars.sum()),
                     large.registered_cars.sum(), 100 * large.registered_cars[close].sum() / max(1, large.registered_cars.sum()),
                     round(part[column].sum()))
    changed = table.cars_of_types_as_scraped.fillna(-1) != table.cars_of_types_with_additions.fillna(-1)
    rows = table[changed | table.cars_of_types_with_additions.isna()].drop(columns="group")
    rows = rows[rows.registered_cars.ge(0.5)].round().astype({name: "Int64" for name in rows.columns[3:]})
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rows.to_csv(args.output, index=False, lineterminator="\n")


def build_type_displacement_table(args) -> None:
    """Displacement of the most similar type against the published one, by first year of the types (ADR-0295).

    The types without a published displacement are younger than the list. So the types of a year are tested as if nothing were
    published about them, and only the types of earlier years can be similar to them. The group ``looked up by hand`` tests the
    rule on the types that the list lacks and a public page describes. Shares in % of the registered cars.
    """
    activate_code(args.code_dir)
    from braunschweig.data.kba import hsn_tsn

    emissions, additions, targets = registered_types(args.data_path)
    lookup = hsn_tsn.HsnTsnLookup.from_data_path(
        str(args.data_path), fuel_codes=targets.fuel_codes, emissions=emissions, additions=additions)
    rated = additions.with_rated_types(lookup._variants)
    by_series, _ = additions.rows_by_series(rated)
    types = additions.with_displacements(rated, by_series)
    keys = list(zip(types.hsn, types.tsn, types.power_kw))
    periods = [targets.periods.get(key) for key in keys]
    year = pd.Series([period.start if period else np.nan for period in periods])
    cars = pd.Series([period.stock if period else np.nan for period in periods])
    source = pd.Series([additions.displacement_sources.get(key) for key in keys])
    published = types.displacement_ccm.gt(0) & source.ne("similar_type")
    tested = published & types.index.isin(np.concatenate(list(by_series.values()))) & year.isin(TESTED_FIRST_YEARS)
    motorhome = additions.vehicle_types[additions.vehicle_types.segment.eq("wohnmobile")]
    group = pd.Series((types.hsn + "/" + types.tsn).isin(motorhome.hsn + "/" + motorhome.tsn)).map(
        {True: "motorhomes", False: "other cars"})

    def compared(estimated: pd.DataFrame, rows: pd.Series, groups, first_year) -> pd.DataFrame:
        found = estimated.displacement_ccm[rows]
        error = (found / types.displacement_ccm[rows] - 1).abs()
        shares = pd.DataFrame(dict(without_a_similar_type_pct=found.isna(), **{
            f"within_{percent}_pct": error.le(percent / 100) for percent in (1, 5, 15)})).mul(cars[rows], axis=0)
        return shares.assign(group=groups, first_year=first_year, types=1, cars=cars[rows])

    parts = []
    for first_year in TESTED_FIRST_YEARS:
        rows = tested & year.eq(first_year)
        parts.append(compared(replace(additions, type_codes={}, displacements_by_hand={}).with_displacements(types.assign(
            displacement_ccm=types.displacement_ccm.where(published & year.lt(first_year)),
            registered_cars=cars.where(rows)), by_series), rows, group[rows], first_year))
    results = pd.concat(parts)
    by_hand = compared(replace(additions, displacements_by_hand={}).with_displacements(rated, by_series),
                       source.eq("looked_up") & rated.registered_cars.notna(), "looked up by hand", "all")
    by_year = results.groupby(["group", "first_year"]).sum()
    all_years = pd.concat([results.assign(first_year="all"), by_hand]).groupby(["group", "first_year"]).sum()
    shares = [name for name in results if name.endswith("_pct")]
    table = pd.concat([by_year, all_years])
    table[shares] = (100 * table[shares].div(table.cars, axis=0)).round(1)
    table["cars"] = table.cars.astype(int)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    table[["types", "cars", *shares]].to_csv(args.output, lineterminator="\n")
    print(table.to_string())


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
    from scripts.build_kba_model_gas_hydrogen import marques_of

    same, shown, name_before, name_after = COMPARISONS[args.comparison].values()
    arms = {name: load_arm(args.arms_dir / name, args.arms_dir / f"{name}.log") for name in dict.fromkeys(same + shown)}
    out = args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    survey = read_survey_table(args.survey_table)
    summary = dict(arms={n: a["meta"] for n, a in arms.items()})

    summary[f"{same[1]}_equals_{same[0]}"] = c3 = same_fleet(arms[same[0]], arms[same[1]])
    arms = {name: arms[name] for name in shown}
    c5 = private_bev_share(arms, register_private_bev_percent(args.data_path))
    c5.to_csv(out / "private_bev_share_by_kreis.csv", index=False, lineterminator="\n")
    rows_after = c5[c5.arm == name_after]
    summary[f"private_bev_share_{name_after}"] = c5_after = dict(
        passed=bool(rows_after.within_tolerance.all()),
        max_abs_difference_points=float(rows_after.difference_points.abs().max()))

    before, after = arms[name_before]["cars"], arms[name_after]["cars"]
    drive, mad = drive_type_tables(before, after, survey)
    drive.to_csv(out / "drive_type_by_kreis.csv", index=False, lineterminator="\n")
    mad.to_csv(out / "drive_type_survey_mean_abs_difference.csv", index=False, lineterminator="\n")
    euro, emission = euro_tables(before, after)
    euro.to_csv(out / "euro_class_by_fuel_group.csv", index=False, lineterminator="\n")
    emission.to_csv(out / "emission_class_cars_region.csv", index=False, lineterminator="\n")

    data_path = args.data_path
    segments = fleet.SegmentModel.from_data_path(str(data_path)).segments
    margins = {name: ARMS[name]["fleet_household_margins_enabled"] for name in shown if ARMS[name]}
    models = {name: fleet.PowertrainModel.from_data_path(str(data_path), segments, household_margins=household)
              for name, household in margins.items()}
    fuel = {name: fleet_tables.load_kreis_fuel(str(data_path), household=household).assign(
        kreis_ags5=lambda d: d.kreis_ags5.astype(str)) for name, household in margins.items()}
    electric, uncovered, asked = electric_level_table(arms, models, fuel, fleet.normalize_gemeinde_name,
                                                      fleet.apply_gebietsstand_crosswalk)
    electric.to_csv(out / "electric_level_by_kreis.csv", index=False, lineterminator="\n")

    model_fuel = fleet_tables.load_model_fuel(str(data_path))
    electric_only = electric_only_table(arms, set(model_fuel.model[model_fuel.bev_share == 1.0]))
    electric_only.to_csv(out / "electric_only_series_by_kreis.csv", index=False, lineterminator="\n")
    municipal, slopes = municipal_bev_table(arms, asked)
    municipal.to_csv(out / "bev_share_by_gemeinde.csv", index=False, lineterminator="\n")
    segment_model = fleet_tables.load_segment_model(str(data_path))
    of_cars, of_bev = national_electric_only_shares(segment_model, model_fuel,
                                                    fleet_tables.load_segment_powertrain(str(data_path)))
    # Three cities have a second row with an eight-digit code inside their district.
    drawn_from = {"household" if household else "registered": fuel[name] for name, household in margins.items()}
    districts = {name: drawn_from[name][drawn_from[name].kreis_ags5.str.len() == 5]
                 for name in ("household", "registered") if name in drawn_from}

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
        districts=len(districts["household"]),
        districts_below_national_share={
            name: int((table.bev / table.total < of_cars).sum()) for name, table in districts.items()},
        region_districts_below_national_share={
            name: [k for k, share in zip(table.kreis_ags5, table.bev / table.total) if k in DISTRICTS and share < of_cars]
            for name, table in districts.items()})
    summary["municipal_bev_share"] = dict(
        municipalities=int((municipal.arm == name_after).sum()), min_cars=MIN_MUNICIPALITY_CARS,
        slope_drawn_on_asked=slopes)
    if args.comparison == "order":
        share, rows_after = municipal.asked_bev_share_pct / 100, municipal.arm == name_after
        missed = (municipal.drawn_bev_share_pct - municipal.asked_bev_share_pct).abs()
        noise = 100 * np.sqrt(2 / math.pi * share * (1 - share) / municipal.cars)  # mean absolute error of one draw
        expected = expected_municipal_bev(after, data_path)
        municipal["expected_bev_share_pct"] = [
            pct(expected[kreis, gemeinde], 3) if arm == name_after else None
            for arm, kreis, gemeinde in zip(municipal.arm, municipal.kreis_ags5, municipal.gemeinde)]
        municipal.to_csv(out / "bev_share_by_gemeinde.csv", index=False, lineterminator="\n")
        shift = (municipal.expected_bev_share_pct.astype(float) - municipal.asked_bev_share_pct)[rows_after].abs()
        for key, points in (("mean_abs_difference_points", missed), ("mean_abs_noise_of_one_draw_points", noise)):
            summary["municipal_bev_share"][key] = {
                name: round(float(np.average(points[rows.index], weights=rows.cars)), 3)
                for name, rows in municipal.groupby("arm", sort=False)}
        summary["municipal_bev_share"][f"expected_minus_asked_points_{name_after}"] = dict(
            mean_abs=round(float(np.average(shift, weights=municipal.cars[rows_after])), 3), largest=round(float(shift.max()), 3))
        level_table(arms, models).to_csv(out / "drive_type_level.csv", index=False, lineterminator="\n")
        series = segment_model.merge(model_fuel, on=["segment", "model"], validate="one_to_one")
        segment_table(before, after, asked[name_after], series).to_csv(
            out / "drive_type_by_segment.csv", index=False, lineterminator="\n")
        status_table(before, after, fleet_tables.load_mid_antrieb_by_status(str(data_path))).to_csv(
            out / "bev_share_by_economic_status.csv", index=False, lineterminator="\n")
        engine_table(before, after, *types_on_sale(dated_catalogue(data_path)[1])).to_csv(
            out / "engine_types_by_group.csv", index=False, lineterminator="\n")
        gas_table(before, after, fleet_tables.load_brand_powertrain(str(data_path)).set_index("brand").gas, marques_of).to_csv(
            out / "gas_cars_by_marque.csv", index=False, lineterminator="\n")
        reports = {name: json.loads(arm["report"]) for name, arm in arms.items()}
        summary["later_steps"] = {name: dict(
            engine_match_tiers=report["engines"]["tiers"], model_age_conflicts=report["model_age"]["conflicts"],
            conflicts_after_joint_step=report["joint_age_power_euro"]["conflicts_after"]) for name, report in reports.items()}
    summary["electric_level_overall"] = {
        f"{name}_{power}": dict(drawn_pct=pct(float((arms[name]["cars"].powertrain == power).mean()), 3),
                                table_weighted_pct=pct(float(np.average(rows.table_share_pct, weights=rows.cars)) / 100, 3))
        for name in margins for power in ("bev", "phev")
        for rows in [electric[(electric.arm == name) & (electric.powertrain == power)]]}
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=float) + "\n", encoding="utf-8")
    LOG.info("[tables] %s equals %s: %s; private battery-electric share of arm %s within tolerance: %s",
             same[1], same[0], c3["passed"], name_after, c5_after["passed"])


# --------------------------------------------------------------------------------------------------
# the Euro classes by registration year and the cars near the registered proportions
# --------------------------------------------------------------------------------------------------
def distance(left: np.ndarray, right: np.ndarray) -> float:
    """Percent of the cars that would have to change their class to turn one distribution into the other."""
    return 50 * float(np.abs(left / left.sum() - right / right.sum()).sum())


def rare_type_row(name: str, arm: dict, survey, evidence, on_sale: pd.DataFrame, registered: np.ndarray,
                  ages: pd.DataFrame) -> dict:
    """How close one fleet is to the registered cars of the vehicle types and to the power classes of the survey.

    ``*_beyond_german_stock``: types with more cars in the region than registered in Germany, and the cars above that number.
    ``*_above_5_times`` and ``*_above_10_times``: the same against 5 and 10 times the expected cars plus 5 cars, which keeps
    single cars of a rare type out. The expected cars are the registered ones times the share of the region in the cars of all
    types with a year. ``cars_of_an_age_above_5_times``: the same for the ages of a model series. Its expected cars of an age are
    its cars in the region times the registered share of this age (``ages_of_series``). ``euro_conflicts``: petrol and diesel
    cars with a Euro class that their vehicle type cannot have, by the rule of ADR-0299 in every arm. The report of arm
    ``first`` counts fewer, because its code knows nothing about types without a published emission code.
    ``survey_distance_*``: ``distance`` between the power classes of the fleet and those of MiD 2023, mean over the cars.
    """
    from braunschweig.synthesis.vehicles.emission_evidence import labels
    from braunschweig.synthesis.vehicles.variant_power import CUTS_KW, DRIVES, supports

    cars = arm["cars"]
    exact = cars[cars.hsn_tsn_match_tier.eq("exact")]
    place = on_sale.index.get_indexer(
        pd.MultiIndex.from_arrays([exact.hsn, exact.tsn, exact.engine_power_kw.astype(int)]))
    dated = place >= 0
    of_type = np.bincount(place[dated], minlength=len(on_sale))
    expected = registered / registered.sum() * dated.sum()  # this order: the product overflows the integers of Windows
    row = dict(arm=name, max_ratio=arm["meta"].get(MAX_RATIO) if arm["meta"].get(SWITCHES[3]) else None)
    for label, top in (("beyond_german_stock", registered), ("above_10_times", 10 * expected + 5),
                       ("above_5_times", 5 * expected + 5)):
        excess = np.maximum(of_type - top, 0)
        row.update({f"types_{label}": int((excess > 0).sum()), f"cars_{label}": int(round(excess.sum()))})
    series = cars.groupby(["model", "segment", "powertrain", "age_band"], observed=True).size().unstack(fill_value=0)
    series = series.reindex(columns=ages.columns, fill_value=0).loc[lambda table: table.index.isin(ages.index)]
    top = 5 * ages.loc[series.index].mul(series.sum(axis=1), axis=0) + 5
    row["cars_of_an_age_above_5_times"] = int(round(np.maximum(series.to_numpy() - top.to_numpy(), 0).sum()))
    bands = {band: column for column, band in enumerate(on_sale.columns)}
    row["cars_type_not_on_sale"] = int((~on_sale.to_numpy()[place[dated], exact.age_band[dated].map(bands)]).sum())
    engines = cars[cars.powertrain.isin(DRIVES)]
    kinds = engines.assign(euro=labels(engines)).groupby(
        ["hsn", "tsn", "engine_power_kw", "age_band", "hsn_tsn_match_tier", "powertrain", "fuel_detail", "euro"],
        observed=True, dropna=False).size().reset_index(name="cars")
    conflict = [
        bool(match.groups) and not supports(match.groups, euro)
        for match, euro in zip(evidence.for_cars(kinds), kinds.euro)
    ]
    row["euro_conflicts"] = int(kinds.cars[conflict].sum())
    row["euro_conflicts_30_plus"] = int(kinds.cars[conflict & kinds.age_band.eq("30_plus")].sum())
    classes = np.searchsorted(CUTS_KW, engines.engine_power_kw, side="right")
    for label, keys in (("by_age", ["powertrain", "age_band"]), ("by_segment_and_age", ["segment", "powertrain", "age_band"])):
        surveyed = survey.age_margins if label == "by_age" else survey.shares
        total = weight = 0.0
        for key, rows in engines.groupby(keys, observed=True).indices.items():
            target = surveyed.get(key, surveyed.get((*key[:-1], "all")))
            if target is not None:
                total += len(rows) * distance(np.bincount(classes[rows], minlength=len(CUTS_KW) + 1), np.asarray(target))
                weight += len(rows)
        row[f"survey_distance_{label}_pct"] = round(total / weight, 2)
    for drive in DRIVES:
        power = engines.engine_power_kw[engines.powertrain == drive]
        row.update({f"mean_power_{drive}_kw": round(float(power.mean()), 2),
                    f"share_from_100_kw_{drive}_pct": pct((power >= 100).mean())})
    return row


def drive_type_level_table(before: pd.DataFrame, after: pd.DataFrame, fuel: pd.DataFrame) -> pd.DataFrame:
    """Cars per district and drive type before and after, against the shares of the table that the draw aims at."""
    asked, rows = fuel.set_index("kreis_ags5"), []
    later = dict(with_region(after))
    asked.loc["region"] = asked.loc[DISTRICTS].mul(after.kreis_ags5.value_counts() / len(after), axis=0).sum()
    for scope, cars in with_region(before):
        for drive in asked.columns:
            share = float(asked.at[scope, drive])
            row = dict(scope=scope, powertrain=drive, cars_total=len(cars), table_pct=pct(share, 3))
            for state, fleet in (("before", cars), ("after", later[scope])):
                n = int(fleet.powertrain.eq(drive).sum())
                row.update({f"cars_{state}": n, f"{state}_pct": pct(n / len(fleet), 3)})
            row["standard_error_points"] = pct(math.sqrt(share * (1 - share) / len(cars)), 3)
            rows.append(row)
    return pd.DataFrame(rows)


def build_proportion_tables(args) -> None:
    activate_code(args.code_dir)
    from braunschweig.data.kba import fleet_tables, vehicle_emissions
    from braunschweig.synthesis.vehicles import emission_evidence, euro_phase_in
    from braunschweig.synthesis.vehicles.fleet_sampling_de import _age_given_powertrain
    from braunschweig.synthesis.vehicles.registered_proportions import registered_cars
    from braunschweig.synthesis.vehicles.variant_power import MODEL_TABLE, VariantTargets, registration_window

    data_path, out = args.data_path, args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    limits = [name for name in ARMS if name.startswith("limit_")]
    arms = {name: load_arm(args.arms_dir / name, args.arms_dir / f"{name}.log")
            for name in ("first", "first_again", "registered", *limits)}
    before, after = arms["first"]["cars"], arms["registered"]["cars"]
    summary = dict(arms={name: arm["meta"] for name, arm in arms.items()},
                   first_again_equals_first=same_fleet(arms["first"], arms["first_again"]),
                   changed_columns={column: differing_rows(before[column], after[column]) for column in before.columns},
                   reports={name: json.loads(arms[name]["report"]) for name in ("first", "registered")})

    lookup, targets = dated_catalogue(data_path)
    (on_sale, registered), of_series = types_on_sale(targets), ages_of_series(data_path, lookup, targets)
    evidence = emission_evidence.Evidence(vehicle_emissions.read(data_path / fleet_tables.KBA_SUBDIR / vehicle_emissions.TABLE),
                                          targets, substages=True, catalogue_fuels=lookup.original_fuels)
    survey = VariantTargets.read(data_path / fleet_tables.KBA_SUBDIR / MODEL_TABLE, model_age=True, age_margins=True)
    rows = [rare_type_row(name, arms[name], survey, evidence, on_sale, registered, of_series)
            for name in ("first", "registered", *limits)]
    pd.DataFrame(rows).to_csv(out / "rare_vehicle_types.csv", index=False, lineterminator="\n")
    engine_table(before, after, on_sale, registered).to_csv(out / "engine_types_by_group.csv", index=False, lineterminator="\n")
    euro, emission = euro_tables(before, after)
    euro.to_csv(out / "euro_class_by_fuel_group.csv", index=False, lineterminator="\n")
    emission.to_csv(out / "emission_class_cars_region.csv", index=False, lineterminator="\n")
    private = private_bev_share({name: arms[name] for name in ("first", "registered")}, register_private_bev_percent(data_path))
    private.to_csv(out / "private_bev_share_by_kreis.csv", index=False, lineterminator="\n")
    summary["private_bev_share_registered"] = dict(
        passed=bool(private.within_tolerance[private.arm.eq("registered")].all()),
        max_abs_difference_points=float(private.difference_points[private.arm.eq("registered")].abs().max()))
    fuel = fleet_tables.load_kreis_fuel(str(data_path), household=True)
    shares = fuel[[f"{drive}_share" for drive in ("petrol", "diesel", "gas", "bev", "phev", "hybrid", "other")]]
    shares = shares.rename(columns=lambda name: name.replace("_share", "")).assign(kreis_ags5=fuel.kreis_ags5.astype(str))
    drive_type_level_table(before, after, shares).to_csv(out / "drive_type_by_kreis.csv", index=False, lineterminator="\n")

    bands, ages = list(fleet_tables.AGE_BAND_LABELS), _age_given_powertrain(str(data_path))
    of_germany = registered_cars(str(data_path), ages)
    rows = []
    for keys in (["powertrain"], ["powertrain", "segment"]):
        drawn = [fleet.groupby([*keys, "age_band"]).size().unstack(fill_value=0).reindex(columns=bands, fill_value=0)
                 for fleet in (before, after)]
        for key in drawn[1].index:
            drive, segment = (key, "all") if len(keys) == 1 else key
            reference = ages.get(drive) if segment == "all" else of_germany.get((segment, drive))
            if reference is None or drive in ("hydrogen", "other"):
                continue
            counts = [table.loc[key].to_numpy() if key in table.index else np.zeros(len(bands)) for table in drawn]
            shares = [n / n.sum() if n.any() else np.full(len(bands), np.nan) for n in counts]  # empty: no such car before
            rows += [dict(powertrain=drive, segment=segment, age_band=band, cars_before=int(counts[0].sum()),
                          cars_after=int(counts[1].sum()), germany_pct=pct(reference[i] / reference.sum()),
                          before_pct=pct(shares[0][i]), after_pct=pct(shares[1][i])) for i, band in enumerate(bands)]
    pd.DataFrame(rows).to_csv(out / "age_by_segment.csv", index=False, lineterminator="\n")

    counts = []
    for column, fleet in (("cars_before", before), ("cars_after", after)):
        fleet = fleet[fleet.powertrain.isin(["petrol", "diesel", "gas"])]
        label = emission_evidence.labels(fleet).rename("euro_class")
        counts.append(fleet.groupby(["powertrain", "age_band", label]).size().rename(column))
    table = pd.concat(counts, axis=1).fillna(0).astype(int).reset_index()
    years = {band: set(euro_phase_in.classes_of_years(range(max(first, 1980), last + 1)))
             for band in bands for first, last in [registration_window(band)]}
    table["class_of_these_years"] = [label in years[band] for band, label in zip(table.age_band, table.euro_class)]
    order = {label: i for i, label in enumerate([*bands, *euro_phase_in.CLASSES])}
    table = table.sort_values(["powertrain", "age_band", "euro_class"], key=lambda column: column.replace(order))
    table.to_csv(out / "euro_class_by_age.csv", index=False, lineterminator="\n")
    (out / "summary.json").write_text(json.dumps(summary, indent=2, default=float) + "\n", encoding="utf-8")
    same = summary["first_again_equals_first"]
    LOG.info("[proportions] first_again equals first: cars %s, vehicle types %s, report sections that differ: %s",
             same["cars"]["equals"], same["types"]["equals"], same["household_report"]["differing_sections"])


def build_euro_year_tables(args) -> None:
    """The two checks of the years of the Euro classes: against the emission codes of the KBA and against its counts."""
    from scipy.optimize import linprog

    activate_code(args.code_dir)
    from braunschweig.data.kba import fleet_tables, vehicle_emissions
    from braunschweig.synthesis.vehicles import emission_evidence, euro_phase_in
    from braunschweig.synthesis.vehicles import fleet_sampling_de as fleet
    from braunschweig.synthesis.vehicles.variant_power import registration_window

    data_path, out = args.data_path, args.output_dir
    out.mkdir(parents=True, exist_ok=True)
    emissions, _, targets = registered_types(data_path)
    classes = list(euro_phase_in.CLASSES)
    lowest, highest = {}, {}
    for key, fuels in emissions.items():
        period = targets.periods.get(key)
        if period is None or len(fuels) != 1 or (period.source != "engine" and period.end - period.start > 4):
            continue
        fuel, codes = next(iter(fuels.items()))
        if fuel not in ("0001", "0002"):  # petrol, diesel
            continue
        known = [code for code in set(codes) - emission_evidence.FUTURE
                 if code in vehicle_emissions.STAGES and code in emission_evidence.DOCUMENTED]
        years = range(period.start, min(period.end, fleet.REGISTER_YEAR) + 1)
        for year in years:
            possible = sorted(classes.index(emission_evidence.POOLED.get(stage, stage)) for code in known
                              for stage, last in [vehicle_emissions.STAGES[code]]
                              if emission_evidence.DOCUMENTED[code] <= year and (last is None or year <= last))
            if possible:
                for table, place in ((lowest, possible[0]), (highest, possible[-1])):
                    table.setdefault(year, np.zeros(len(classes)))[place] += period.stock / len(years)
    rows = []
    for year in sorted(lowest):
        shares = euro_phase_in.shares_of_year(year)
        for place in range(classes.index("euro3"), len(classes)):
            low, high = (table[year][place:].sum() / table[year].sum() for table in (lowest, highest))
            if 0 < shares[place:].sum() < 1 or 0 < high and low < 1:
                rows.append(dict(registration_year=year, class_or_newer=classes[place],
                                 registered_cars=int(round(lowest[year].sum())), codes_lowest_pct=pct(low),
                                 codes_highest_pct=pct(high), assumed_pct=pct(shares[place:].sum())))
    pd.DataFrame(rows).to_csv(out / "euro_phase_in_check.csv", index=False, lineterminator="\n")

    names = [euro_phase_in.classes_of_years(range(max(first, 1980), last + 1))
             for first, last in map(registration_window, fleet_tables.AGE_BAND_LABELS)]
    possible = np.array([[any(name.startswith(label) for name in of_band) for label in fleet_tables.EURO_CLASS_LABELS]
                         for of_band in names])
    sums = np.vstack((np.kron(np.eye(len(possible)), np.ones(possible.shape[1])),
                      np.tile(np.eye(possible.shape[1]), len(possible))))
    rows = []
    for margins in ("household", "registered"):
        joints = fleet.FleetSampler.from_data_path(
            str(data_path), household_margins=margins == "household", euro_by_registration_year=True).age_euro_joint_kreis
        for drive in ("petrol", "diesel", "gas", "hybrid", "phev", "other"):
            tables = [joints[key] for key in joints if key[1] == drive]
            # The least share that the ages and the classes of the KBA leave outside, and the share in the fitted table.
            least = np.array([linprog((~possible).ravel().astype(float), A_eq=sums, b_eq=sums @ table.ravel(), method="highs").fun
                              for table in tables])
            fitted = np.array([table[~possible].sum() for table in tables])
            rows.append(dict(counts=margins, powertrain=drive, districts=len(tables),
                             districts_that_need_cars_outside=int((least > 1e-6).sum()),
                             least_share_median_pct=pct(np.median(least)), least_share_largest_pct=pct(least.max()),
                             fitted_share_median_pct=pct(np.median(fitted)), fitted_share_largest_pct=pct(fitted.max())))
    pd.DataFrame(rows).to_csv(out / "euro_outside_registration_years.csv", index=False, lineterminator="\n")


def register_table_commands(sub):
    survey = sub.add_parser("survey", help="build the survey table from the restricted SrV file")
    survey.add_argument("--code-dir", type=Path, required=True, help="Repository root (for scripts.build_mid_holder)")
    survey.add_argument("--srv-households", type=Path, required=True, help="SrV2023_Haushalte.csv")
    survey.add_argument("--mid-pdf", type=Path, required=True, help="MiD 2023 regional tabulation PDF (hashed only)")
    survey.add_argument("--output", type=Path, required=True)
    survey.set_defaults(run=build_survey_table)
    tables = sub.add_parser("tables", help="build all tables from the saved arms (no new draw)")
    tables.add_argument("--comparison", choices=COMPARISONS, required=True)
    tables.add_argument("--code-dir", type=Path, required=True, help="Repository root of the branch")
    tables.add_argument("--arms-dir", type=Path, required=True, help="Folder with one folder and one <arm>.log per arm")
    tables.add_argument("--survey-table", type=Path, required=True)
    tables.add_argument("--data-path", type=Path, required=True)
    tables.add_argument("--output-dir", type=Path, required=True)
    tables.set_defaults(run=build_tables)
    districts = sub.add_parser("districts", help="in-commuter cars in all German districts, both orders of the draw")
    districts.add_argument("--code-dir", type=Path, required=True, help="Repository root of the branch")
    districts.add_argument("--data-path", type=Path, required=True)
    districts.add_argument("--cars-per-district", type=int, default=500)
    districts.add_argument("--seed", type=int, default=1234)
    districts.add_argument("--output", type=Path, required=True)
    districts.set_defaults(run=build_district_table)
    catalogue = sub.add_parser("catalogue", help="registered cars against the cars behind the vehicle types found for them")
    catalogue.add_argument("--code-dir", type=Path, required=True, help="Repository root of the branch")
    catalogue.add_argument("--data-path", type=Path, required=True)
    catalogue.add_argument("--output", type=Path, required=True)
    catalogue.set_defaults(run=build_catalogue_table)
    displacements = sub.add_parser("type-displacements", help="displacement of a similar type against the published one")
    displacements.add_argument("--code-dir", type=Path, required=True, help="Repository root of the branch")
    displacements.add_argument("--data-path", type=Path, required=True)
    displacements.add_argument("--output", type=Path, required=True)
    displacements.set_defaults(run=build_type_displacement_table)
    proportions = sub.add_parser("proportions", help="tables of the cars near the registered proportions, from the saved arms")
    proportions.add_argument("--arms-dir", type=Path, required=True, help="Folder with one folder and one <arm>.log per arm")
    proportions.set_defaults(run=build_proportion_tables)
    euro_years = sub.add_parser("euro-years", help="check the years of the Euro classes on the KBA tables")
    euro_years.set_defaults(run=build_euro_year_tables)
    for command in (proportions, euro_years):
        command.add_argument("--code-dir", type=Path, required=True, help="Repository root of the branch")
        command.add_argument("--data-path", type=Path, required=True)
        command.add_argument("--output-dir", type=Path, required=True)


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
