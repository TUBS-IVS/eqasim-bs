"""Estimate which household cars are company cars from SrV 2023 (#910).

A weighted logit on the cars: ``logit q = intercept + status + group + home district``. The cars are those of
``srv_cars`` (the first three of a household, holder known, registered), the weight is ``GEWICHT_HH_ZENSUS`` and the
household is the cluster of every standard error, fold and bootstrap draw. The workplace group of a household follows
``GROUP_ORDER``: a trip of the survey day to the own workplace, by town, then employment.

The holdout compares nested rules. It shares the criterion of ADR-0250: a term is ``supported`` if the upper bound of the
95 % interval of the change of the Brier score, from paired bootstrap draws of households, lies below 0. It differs in
the split and the draws: 10 repetitions of 5 folds by household and 1,000 draws here, one holdout of a fifth of the
households and 500 draws there.

SrV 2023 is restricted: the file holds aggregates only. A margin with fewer than ``MIN_EFFECTIVE_HH`` (30) effective
households, or fewer than ``MIN_OUTCOME_HH`` (5) households with a company car or with a private car, raises. A count of
1 to 29 in the audit is withheld (``null``), and the totals that would give it are left out (``REVEALING_COUNTS``).
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.analysis.synthesis.home_office_own_work import SRV_STATUSES
from braunschweig.data.kba.fleet_tables import KBA_SUBDIR, ZGB_KREISE_AGS5
from braunschweig.synthesis.vehicles.holder import MIN_EFFECTIVE_HH
from scripts.build_mid_antrieb_by_status import OEK_STATUS_MAP
from scripts.build_mid_holder import MIN_OUTCOME_HH, SEED, _json, _source, srv_cars

RELEASE = "SrV 2023 Braunschweig + RGB SciUse v4"
DATA = REPO / "eqasim-data/data"
RULE_FILE = "srv2023_company_car_rule.json"

#: ``V_ERW``: 8 in training, 9 full time, 10 between 18 and 34 hours, 11 below 18 hours a week.
EMPLOYED_CODES = tuple(sorted(SRV_STATUSES))
#: ``V_ZWECK``: the own workplace. 2 is another place of business and does not count.
OWN_WORKPLACE_PURPOSE = 1
#: The destination district (first five digits of ``V_ZIEL_AGS``) of the three towns with a group of their own.
TOWNS = {"03103": "wob", "03101": "bs", "03102": "sz"}
#: A household takes the first group that applies.
GROUP_ORDER = ("wob", "bs", "sz", "other", "no_trip", "none")
#: The survey covers the region without Wolfsburg.
HOME_DISTRICTS = tuple(district for district in ZGB_KREISE_AGS5 if district != "03103")
#: ``E_OEK_STATUS`` -7 (not computable) keeps its cars in the fit, with a term of its own.
UNKNOWN_STATUS = "unknown"
STATUS_LABELS = {**OEK_STATUS_MAP, -7: UNKNOWN_STATUS}

#: The categories of every margin, which are also the categories a term must have.
MARGINS = {"group": GROUP_ORDER, "home_district": HOME_DISTRICTS, "status": tuple(STATUS_LABELS.values())}
#: The category with log odds 0. The home districts are centred after the fit.
REFERENCE = {"status": "medium", "group": "none", "employed": False, "home_district": HOME_DISTRICTS[0]}
#: Nested rules: each is compared with the one before, the first with one common share.
RULES = {"status": ("status",), "employed": ("status", "employed"), "group": ("status", "group"),
         "home_district": ("status", "group", "home_district")}
REPETITIONS, FOLDS, DRAWS = 10, 5, 1000
#: Counts of ``srv_cars`` that give the withheld number of deregistered cars, by subtraction or as a rate.
REVEALING_COUNTS = ("reported", "detailed", "excluded_rate")
LOG = logging.getLogger("build_srv_company_car_rule")


def read_survey(srv_path: Path, more_trip_columns=()) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """The columns the rule needs of the household, person and trip file, and ``more_trip_columns`` of the last."""
    options = dict(encoding="cp1252", sep=";", decimal=",")
    slots = [f"{name}{slot}" for name in ("V_PKWART", "V_ZUL", "V_ANTRIEB") for slot in (1, 2, 3)]
    households = pd.read_csv(srv_path / "SrV2023_Haushalte.csv", dtype={"AGS": str}, **options, usecols=[
        "HHNR", "AGS", "ST_CODE", "REGIOSTAR7", "GEWICHT_HH_ZENSUS", "E_OEK_STATUS", "V_ANZ_PKW",
        "V_ANZ_PKW_EANTRIEB", "E_ANZ_PKW_DIENST", "E_ANZ_PKW_PRIV", *slots])
    persons = pd.read_csv(srv_path / "SrV2023_Personen.csv", usecols=["HHNR", "PNR", "V_ERW"], **options)
    trips = pd.read_csv(srv_path / "SrV2023_Wege.csv", dtype={"V_ZIEL_AGS": str}, **options,
                        usecols=["HHNR", "PNR", "V_ZWECK", "V_ZIEL_AGS", *more_trip_columns])
    return households, persons, trips


def _own_workplace_trips(trips: pd.DataFrame) -> pd.DataFrame:
    """Household, group and whether the town is known, per trip to the own workplace."""
    work = trips.loc[trips["V_ZWECK"] == OWN_WORKPLACE_PURPOSE]
    ags = work["V_ZIEL_AGS"].astype("string").str.strip()
    known = ags.str.fullmatch(r"\d{7,8}").fillna(False).astype(bool)
    town = ags.str.zfill(8).str.slice(stop=5).map(TOWNS)
    return pd.DataFrame({"HHNR": work["HHNR"], "group": town.where(known).fillna("other").astype(str), "known": known})


def workplace_groups(household_ids: pd.Series, persons: pd.DataFrame, trips: pd.DataFrame) -> pd.Series:
    """The workplace group per household number, the first of ``GROUP_ORDER`` that applies.

    A trip whose town the survey does not know counts as ``other``, the share is logged.
    """
    ids = pd.Index(household_ids, name="HHNR")
    if ids.has_duplicates or not persons["HHNR"].isin(ids).all() or not trips["HHNR"].isin(ids).all():
        raise ValueError("SrV: duplicate households, or persons or trips without a household")
    work = _own_workplace_trips(trips)
    LOG.info("trips to the own workplace with a known town: %d/%d (%.1f%%), without and counted as 'other': %d (%.1f%%)",
             work["known"].sum(), len(work), 100 * work["known"].mean(), (~work["known"]).sum(),
             100 * (1 - work["known"].mean()))
    members = {"no_trip": persons.loc[persons["V_ERW"].isin(EMPLOYED_CODES), "HHNR"], "none": ids,
               **{name: work.loc[work["group"] == name, "HHNR"] for name in ("wob", "bs", "sz", "other")}}
    groups = pd.Series("none", index=ids, name="group", dtype=object)
    # From the last to the first, so that the first group that applies is the one that stays.
    for name in reversed(GROUP_ORDER):
        groups[ids.isin(members[name])] = name
    return groups


def _publishable(counts: dict) -> dict:
    """Withhold (``None``) every count of 1 to 29 and leave out the counts that would give it."""
    return {name: None if 0 < value < MIN_EFFECTIVE_HH else value
            for name, value in counts.items() if name not in REVEALING_COUNTS}


def rule_cars(households: pd.DataFrame, persons: pd.DataFrame, trips: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """The cars of the rule, one row each: ``hh``, ``weight``, ``company``, ``status``, ``group``, ``home_district``."""
    status = households["E_OEK_STATUS"].map(STATUS_LABELS)
    if status.isna().any():
        raise ValueError(f"Unexpected E_OEK_STATUS codes {sorted(set(households['E_OEK_STATUS'][status.isna()]))}")
    home = households["AGS"].astype("string").str.zfill(8).str.slice(stop=5).astype(str)
    if set(home) != set(HOME_DISTRICTS):
        raise ValueError(f"SrV home districts {sorted(set(home))}, expected {sorted(HOME_DISTRICTS)}")
    attributes = pd.DataFrame({"HHNR": households["HHNR"], "status": status, "home_district": home}).set_index("HHNR")
    attributes["group"] = workplace_groups(households["HHNR"], persons, trips)

    active, counts = srv_cars(households)
    cars = active[["hh", "weight"]].assign(company=active["holder"].eq("company").astype(int))
    cars = cars.join(attributes, on="hh", validate="many_to_one").reset_index(drop=True)
    cars["employed"] = cars["group"] != "none"
    LOG.info("cars of the rule %d of %d (%.2f%%) in %d households", len(cars), counts["detailed"],
             100 * len(cars) / counts["detailed"], cars["hh"].nunique())

    work = _own_workplace_trips(trips)
    audit = {"srv_cars": _publishable(counts), "own_workplace_trips": _publishable(
        {"trips": len(work), "trips_without_town": (~work["known"]).sum(),
         "households_with_a_trip_without_town": work.loc[~work["known"], "HHNR"].nunique()})}
    return cars, audit


def _design(cars: pd.DataFrame, keys, reference=REFERENCE) -> tuple[np.ndarray, list]:
    """Intercept and one 0/1 column per category except the reference, with the (key, category) of every column."""
    names, columns = [("intercept", None)], [np.ones(len(cars))]
    for key in keys:
        for category in sorted(set(cars[key]) - {reference[key]}):
            names.append((key, category))
            columns.append(cars[key].eq(category).to_numpy(dtype=float))
    return np.column_stack(columns), names


def _fit(design: np.ndarray, names: list, company: np.ndarray, weight: np.ndarray, offset=0.0) -> np.ndarray:
    """Weighted maximum likelihood of the logit by Newton steps, without a penalty. ``offset`` is added to the log odds."""
    weight = weight / weight.mean()
    for outcome, label in ((company, "company"), (1 - company, "private")):
        empty = (weight * outcome) @ design <= 0
        if empty.any():
            raise ValueError(f"No {label} car, so no finite log odds, for {names[int(np.argmax(empty))]}")
    beta = np.zeros(design.shape[1])
    for _ in range(50):
        q = expit(design @ beta + offset)
        information = (design * (weight * q * (1 - q))[:, None]).T @ design
        step = np.linalg.solve(information, design.T @ (weight * (company - q)))
        beta += step
        if np.abs(step).max() < 1e-10:
            return beta
    raise ValueError(f"The logit on {sorted({key for key, _ in names})} did not converge")


def fit_terms(cars: pd.DataFrame, keys, offset=0.0) -> dict:
    """Log odds of a company car: ``intercept`` and, per key, one value per category (``REFERENCE`` is 0).

    ``offset``: known log odds per car, which stay as they are.
    """
    design, names = _design(cars, keys)
    beta = _fit(design, names, cars["company"].to_numpy(dtype=float), cars["weight"].to_numpy(dtype=float), offset)
    terms = {"intercept": float(beta[0]), **{key: {REFERENCE[key]: 0.0} for key in keys}}
    for (key, category), value in zip(names[1:], beta[1:]):
        terms[key][category] = float(value)
    return terms


def centre_home_district(terms: dict, cars: pd.DataFrame) -> dict:
    """Shift the home districts so that their mean over the weighted cars is 0, and the intercept by that mean."""
    mean = float(np.average(cars["home_district"].map(terms["home_district"]), weights=cars["weight"]))
    return {**terms, "intercept": terms["intercept"] + mean,
            "home_district": {district: value - mean for district, value in terms["home_district"].items()}}


def company_share(cars: pd.DataFrame, cell: str) -> dict:
    """Weighted share of company cars with its standard error and support, households as clusters.

    The standard error is the linearised one of a ratio: the residuals of a household's cars are summed before they
    are squared. ``n_eff_hh`` is Kish's effective number of households.
    """
    by_household = pd.DataFrame({"weight": cars["weight"], "company": cars["weight"] * cars["company"]}
                                ).groupby(cars["hh"]).sum()
    total = by_household["weight"].sum()
    effective = total ** 2 / by_household["weight"].pow(2).sum() if len(by_household) else 0.0
    if effective < MIN_EFFECTIVE_HH:
        raise ValueError(f"{cell}: {effective:.1f} effective households, fewer than {MIN_EFFECTIVE_HH}")
    outcome_households = min(cars.loc[cars["company"] == value, "hh"].nunique() for value in (0, 1))
    if outcome_households < MIN_OUTCOME_HH:
        raise ValueError(f"{cell}: fewer than {MIN_OUTCOME_HH} households with a company car or with a private car")
    share = by_household["company"].sum() / total
    residual = by_household["company"] - share * by_household["weight"]
    return {"share": round(float(share), 6), "se": round(float(np.sqrt(residual.pow(2).sum()) / total), 6),
            "n_cars": len(cars), "n_hh": len(by_household), "n_eff_hh": round(float(effective), 1)}


def margins(cars: pd.DataFrame) -> dict:
    """The observed share of company cars per workplace group, home district and status.

    A home district also has its share of the weighted cars, the weight its term is centred with.
    """
    result = {key: [{key: category, **company_share(cars[cars[key] == category], f"{key} {category}")}
                    for category in categories] for key, categories in MARGINS.items()}
    car_weight = cars.groupby("home_district")["weight"].sum() / cars["weight"].sum()
    for row in result["home_district"]:
        row["car_weight_share"] = round(float(car_weight[row["home_district"]]), 6)
    return result


def holdout(cars: pd.DataFrame, rules=RULES, reference=REFERENCE) -> dict:
    """The change of the weighted Brier score each term of the nested ``rules`` brings out of sample.

    The folds are drawn by household, the same ones for every rule; the interval comes from paired bootstrap draws of
    households. Negative is better.
    """
    # Sorted households, so that folds and draws do not depend on the order of the rows.
    ids, household = np.unique(cars["hh"].to_numpy(), return_inverse=True)
    company, weight = cars["company"].to_numpy(dtype=float), cars["weight"].to_numpy(dtype=float)
    designs = {name: _design(cars, keys, reference) for name, keys in {"common_share": (), **rules}.items()}
    loss = {name: np.zeros(len(cars)) for name in designs}
    rng = np.random.default_rng(SEED)
    for _ in range(REPETITIONS):
        fold = rng.integers(FOLDS, size=len(ids))[household]
        for name, (design, names) in designs.items():
            for number in range(FOLDS):
                test = fold == number
                beta = _fit(design[~test], names, company[~test], weight[~test])
                loss[name][test] += (expit(design[test] @ beta) - company[test]) ** 2 / REPETITIONS

    household_weight = np.bincount(household, weight)
    result = {}
    for against, name in zip(designs, rules):
        delta = np.bincount(household, weight * (loss[name] - loss[against]))
        samples = (rng.integers(len(ids), size=len(ids)) for _ in range(DRAWS))
        changes = [delta[sample].sum() / household_weight[sample].sum() for sample in samples]
        lower, upper = np.percentile(changes, [2.5, 97.5])
        result[name] = {"against": against, "brier_change": round(float(delta.sum() / household_weight.sum()), 8),
                        "ci95": [round(float(lower), 8), round(float(upper), 8)], "supported": bool(upper < 0)}
    return result


def build(srv_path: Path, out_dir: Path) -> Path:
    """Read the SrV files of ``srv_path`` and write the rule into ``out_dir``."""
    sha256 = {name: _source(srv_path / name, RELEASE)
              for name in ("SrV2023_Haushalte.csv", "SrV2023_Personen.csv", "SrV2023_Wege.csv")}
    cars, counts = rule_cars(*read_survey(srv_path))
    level, support = company_share(cars, "all cars"), margins(cars)
    terms = centre_home_district(fit_terms(cars, RULES["home_district"]), cars)
    terms = {key: round(value, 6) if key == "intercept" else {name: round(value[name], 6) for name in MARGINS[key]}
             for key, value in terms.items()}
    unknown = next(row for row in support["status"] if row["status"] == UNKNOWN_STATUS)
    rule = {
        "definition": {"employed_codes": EMPLOYED_CODES, "own_workplace_purpose": OWN_WORKPLACE_PURPOSE,
                       "towns": TOWNS, "group_order": GROUP_ORDER},
        "terms": terms,
        "level_target": level,
        "margins": support,
        "holdout": holdout(cars),
        "audit": {"release": RELEASE, "script": "scripts/build_srv_company_car_rule.py", "sha256": sha256,
                  "weight": "GEWICHT_HH_ZENSUS", "seed": SEED, **counts,
                  "unknown_status": {"n_cars": unknown["n_cars"], "n_hh": unknown["n_hh"],
                                     "log_odds": terms["status"].pop(UNKNOWN_STATUS)}},
    }
    LOG.info("rule %s", _json({key: rule[key] for key in ("terms", "level_target", "margins", "holdout")}))
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / RULE_FILE
    path.write_text(_json(rule, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--srv-path", type=Path, default=DATA / "braunschweig/srv/srv2023_raw",
                        help="folder of the SrV 2023 household, person and trip files")
    parser.add_argument("--out-dir", type=Path, default=DATA / KBA_SUBDIR)
    args = parser.parse_args()
    LOG.info("wrote %s", build(args.srv_path, args.out_dir))
