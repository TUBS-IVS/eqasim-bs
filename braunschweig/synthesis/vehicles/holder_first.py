"""Which household cars are company cars and who owns them, decided before the car is drawn (#910).

``work_classes`` reads the workplace group of a household from the register of regular locations, ``draw_holders`` draws
the holder of every car slot from the rule of ``scripts/build_srv_company_car_rule.py``, ``assign_company_car_owners``
gives the company cars to the workers of the household, ``marque_groups`` finds the ones of listed work sites, and
``sample_per_holder`` draws the cars of each holder. ``draw_commuter_holders`` is the draw for commuters from outside the
region, whose rule has a term for the length of the commute (#917). All are functions on frames. Every fallback is counted
in the returned report and logged.

Every draw takes one number per household and car slot from ``holder.holder_digest``, with a label of its own, so it
depends neither on the order of the rows nor on another draw.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass
from itertools import accumulate
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.special import expit, logit

from braunschweig.data.kba import fleet_tables
from braunschweig.data.kba.fleet_tables import KBA_SUBDIR, STATUS_LABELS
from braunschweig.popsim.fallback_rates import log_fallback_rate
from braunschweig.synthesis.vehicles import fleet_sampling_de as fleet
from braunschweig.synthesis.vehicles.holder import HOLDER_FILES, HOLDERS, fit_binary_share, holder_digest

LOG = logging.getLogger(__name__)

RULE_FILE = "srv2023_company_car_rule.json"
COMMUTE_TERMS_FILE = "mid2023_company_car_commute_terms.json"
#: Labels of the hash numbers. One label for two draws would tie them: a company car has a low holder number.
HOLDER_LABEL, OWNER_LABEL, MARQUE_LABEL = "fleet_holder_first", "fleet_holder_first_owner", "fleet_holder_first_marque"
#: The licence age of ``cars.household.ADULT_AGE``, which cannot be imported here: that stage imports this module.
ADULT_AGE = 18
#: ``work_day_trip`` of the register (``regular_locations.roles.DAY_TRIP_KINDS``).
OWN_WORKPLACE = "own_workplace"
DAY_TRIP_KINDS = (OWN_WORKPLACE, "business_only", "none")
#: Prefix of the municipality code of a workplace outside the region (``braunschweig.data.external_workplaces``).
EXTERNAL_PREFIX = "EXT"
#: ASSUMPTION: a review trigger. Homes in Wolfsburg, which the survey does not cover, have about 9 % of the region's
#: private cars (``kba_kreis_fuel_private.csv``), and about 7 % of the survey's company cars are in households without a worker.
FALLBACK_WARN_SHARE = 0.2

_SUPPORT = {"share", "se", "n_cars", "n_hh", "n_eff_hh"}
_FIELDS = {
    "definition": {"employed_codes", "own_workplace_purpose", "towns", "group_order"},
    "terms": {"intercept", "status", "group", "home_district"},
    "level_target": _SUPPORT,
    "margins": {"group", "home_district", "status"},
}
_COMMUTE_FIELDS = {"length_from_km", "terms", "standard_errors", "margins", "holdout", "shape", "sensitivity", "region",
                   "audit"}


@dataclass(frozen=True)
class CompanyCarRule:
    """``logit q = intercept + status + group + home_district`` of a household car being a company car.

    ``level_target`` is the survey's share of company cars. ``towns`` maps a district to its workplace group,
    ``group_order`` is the order in which a household takes a group. ``margins`` holds the survey shares per ``group``,
    ``home_district`` and ``status`` as rows with ``share`` and ``se``. All shares are among private and company cars.
    """

    intercept: float
    status: dict
    group: dict
    home_district: dict
    level_target: float
    towns: dict
    group_order: tuple
    margins: dict


@dataclass(frozen=True)
class CommuteTerms:
    """What the length of the commute adds to the log odds of a company car.

    ``from_km`` maps a length class to its lower limit in km, which belongs to the class, in ascending order from 0.
    ``log_odds`` has the same names; the first class is the reference with 0.
    """

    from_km: dict
    log_odds: dict


# ------------------------------------------------------------------------------------------------ the rule files


def _read_json(data_path, file: str, builder: str) -> dict:
    path = Path(data_path) / KBA_SUBDIR / file
    if not path.is_file():
        raise FileNotFoundError(f"{path} is missing; {builder} writes it")
    return json.loads(path.read_text(encoding="utf-8"))


def _require_fields(found, expected, where: str, file: str = RULE_FILE) -> None:
    unknown, missing = (sorted(names, key=str) for names in (set(found) - set(expected), set(expected) - set(found)))
    if unknown or missing:
        raise ValueError(f"{file}: {where} has the unknown field(s) {unknown} and lacks {missing}")


def _number_in(value, where: str, low: float = -np.inf, high: float = np.inf, file: str = RULE_FILE) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not low < value < high:
        raise ValueError(f"{file}: {where} is {value!r}, expected a number between {low} and {high}")
    return float(value)


def read_rule(data_path) -> CompanyCarRule:
    """Read the rule below ``data_path``. Raises ``ValueError`` for an unknown, missing or unusable field."""
    raw = _read_json(data_path, RULE_FILE, "scripts/build_srv_company_car_rule.py")
    _require_fields(raw, {*_FIELDS, "holdout", "audit"}, "the file")
    for block, fields in _FIELDS.items():
        _require_fields(raw[block], fields, block)

    definition, terms, margins = raw["definition"], raw["terms"], raw["margins"]
    order, towns = tuple(definition["group_order"]), definition["towns"]
    if len(set(order)) != len(order) or order[-2:] != ("no_trip", "none") or not {*towns.values(), "other"} < set(order):
        raise ValueError(f"{RULE_FILE}: group_order {order} needs every town, 'other' and, at the end, 'no_trip' and 'none'")
    for key, categories in (("status", STATUS_LABELS), ("group", order),
                            ("home_district", [row.get("home_district") for row in margins["home_district"]])):
        _require_fields(terms[key], categories, f"terms.{key}")
        for name, value in terms[key].items():
            _number_in(value, f"terms.{key}.{name}")
    _require_fields([row.get("group") for row in margins["group"]], order, "margins.group")
    for key, rows in margins.items():
        for row in rows:
            _require_fields(row, {key, *_SUPPORT, *(["car_weight_share"] if key == "home_district" else [])}, f"margins.{key}")
            _number_in(row["share"], f"margins.{key}.{row[key]}.share", 0, 1)
            _number_in(row["se"], f"margins.{key}.{row[key]}.se", 0)
    return CompanyCarRule(
        intercept=_number_in(terms["intercept"], "terms.intercept"), status=terms["status"], group=terms["group"],
        home_district=terms["home_district"], level_target=_number_in(raw["level_target"]["share"], "level_target.share", 0, 1),
        towns=towns, group_order=order, margins=margins)


def read_commute_terms(data_path) -> CommuteTerms:
    """Read the terms of the length below ``data_path``. Raises ``ValueError`` for an unknown, missing or unusable field."""
    raw = _read_json(data_path, COMMUTE_TERMS_FILE, "scripts/build_mid_commute_company_car_terms.py")
    _require_fields(raw, _COMMUTE_FIELDS, "the file", COMMUTE_TERMS_FILE)
    _require_fields(raw["terms"], {"intercept", "status", "length"}, "terms", COMMUTE_TERMS_FILE)
    from_km, log_odds = raw["length_from_km"], raw["terms"]["length"]
    _require_fields(log_odds, from_km, "terms.length", COMMUTE_TERMS_FILE)
    limits, terms = ([_number_in(values[name], f"{where}.{name}", file=COMMUTE_TERMS_FILE) for name in from_km]
                     for where, values in (("length_from_km", from_km), ("terms.length", log_odds)))
    if not limits or limits[0] != 0 or any(low >= high for low, high in zip(limits, limits[1:])):
        raise ValueError(f"{COMMUTE_TERMS_FILE}: the limits of length_from_km must start at 0 and ascend, found {from_km}")
    if terms[0] != 0:
        raise ValueError(f"{COMMUTE_TERMS_FILE}: the first class {next(iter(from_km))!r} is the reference and needs the log "
                         f"odds 0, found {terms[0]}")
    return CommuteTerms(from_km=dict(zip(from_km, limits)), log_odds=dict(zip(from_km, terms)))


# ------------------------------------------------------------------------------------------------ workplace groups


def _require_unique(frame: pd.DataFrame, keys: list, what: str) -> None:
    if frame[keys].isna().any().any() or frame.duplicated(keys).any():
        raise ValueError(f"[fleet_holder_first] missing or duplicate {' and '.join(keys)} in {what}")


def _district(zones: pd.Series) -> pd.Series:
    """The district of a municipality code, null for a null.

    Unlike ``regular_locations.stage.district_codes`` this takes a workplace outside the region (``EXT`` and the 8-digit
    code). It raises for anything but the code of a district (5 digits) or municipality (8 or 12, a lost leading zero is
    put back): the id of a traffic zone does not start with the district.
    """
    digits = zones.astype("string").str.removeprefix(EXTERNAL_PREFIX)
    lost_zero = digits.str.fullmatch(r"\d{4}|\d{7}|\d{11}").fillna(False).astype(bool)
    usable = lost_zero | digits.str.fullmatch(r"\d{5}|\d{8}|\d{12}").fillna(False).astype(bool)
    bad = zones[zones.notna() & ~usable]
    if len(bad):
        raise ValueError(f"[fleet_holder_first] work_regular_zone_id is no municipality code for {len(bad)} person(s), e.g. "
                         f"{sorted(bad.unique())[:3]}; the workplace group needs taz_work_location_choice off")
    return digits.where(~lost_zero, "0" + digits).str.slice(stop=5)


def work_classes(persons: pd.DataFrame, register: pd.DataFrame, rule: CompanyCarRule) -> tuple[pd.Series, pd.Series, dict]:
    """Class per ``person_id``, workplace group per ``household_id`` and the counts of both.

    ``persons``: ``person_id``, ``household_id``, ``employed``. ``register``: ``person_id``, ``residence_group``,
    ``work_day_trip``, ``work_regular_zone_id``; only its residents count. A person with a trip to the own workplace has
    the class of the town, whether ``employed`` or not, ``other`` without a known zone (counted). An employed person
    without such a trip is ``no_trip``, everybody else has a missing class. The household takes the first of
    ``rule.group_order`` among its members, ``none`` if nobody has a class. Raises for a person who is no resident of the
    register.
    """
    _require_unique(persons, ["person_id"], "the persons")
    if persons["household_id"].isna().any():
        raise ValueError("[fleet_holder_first] persons without a household_id")
    if not pd.api.types.is_bool_dtype(persons["employed"]) or persons["employed"].isna().any():
        raise ValueError("[fleet_holder_first] employed must be true or false for every person")
    residents = register.loc[register["residence_group"].eq("resident").fillna(False).to_numpy(dtype=bool)]
    _require_unique(residents, ["person_id"], "the residents of the register")
    position = pd.Index(residents["person_id"]).get_indexer(persons["person_id"])
    if (position < 0).any():
        raise ValueError(f"[fleet_holder_first] {(position < 0).sum()} of {len(persons)} person(s) are not a resident of the "
                         f"register, e.g. {persons['person_id'][position < 0].head(3).tolist()}")
    n_residents = len(residents)
    residents = residents.iloc[position].reset_index(drop=True)
    unknown = set(residents["work_day_trip"].unique()) - set(DAY_TRIP_KINDS)
    if unknown:
        raise ValueError(f"[fleet_holder_first] work_day_trip of the register is {unknown}, expected {DAY_TRIP_KINDS}")

    own_trip = residents["work_day_trip"].eq(OWN_WORKPLACE).to_numpy(dtype=bool)
    employed = persons["employed"].to_numpy(dtype=bool)
    district = _district(residents["work_regular_zone_id"].where(own_trip))
    town = district.map(rule.towns).astype(object)
    classes = town.where(town.notna(), "other").where(own_trip, None)
    classes = classes.mask(~own_trip & employed, "no_trip")
    person_class = pd.Series(classes.to_numpy(dtype=object), index=pd.Index(persons["person_id"], name="person_id"),
                             name="work_class")

    rank = {name: number for number, name in enumerate(rule.group_order)}
    first = classes.map(rank).fillna(rank["none"]).astype(int).groupby(persons["household_id"].to_numpy()).min()
    group = pd.Series(np.array(rule.group_order, dtype=object)[first.to_numpy()],
                      index=first.index.rename("household_id"), name="work_group")

    without_zone = int(district.isna()[own_trip].sum())
    log_fallback_rate(LOG, "fleet_holder_first.work_town", without_zone, own_trip.sum(),
                      what="persons with a trip to the own workplace but no known zone, counted as 'other'")
    by_class, by_group = classes.fillna("none").value_counts(), group.value_counts()
    counts = {
        "persons": len(persons), "register_residents_not_among_the_persons": n_residents - len(persons),
        "own_workplace_trips": int(own_trip.sum()), "own_workplace_trips_without_zone": without_zone,
        "own_workplace_trips_of_persons_not_employed": int((own_trip & ~employed).sum()),
        "persons_by_class": {name: int(by_class.get(name, 0)) for name in rule.group_order},
        "households_by_group": {name: int(by_group.get(name, 0)) for name in rule.group_order}}
    LOG.info("[fleet_holder_first] workplace groups: %s", counts)
    return person_class, group, counts


# ------------------------------------------------------------------------------------------------ holder


def _number(random_seed, label: str, household, slot) -> float:
    """A number in [0, 1) that belongs to the label, the household and the slot."""
    return (int.from_bytes(holder_digest(random_seed, label, household, slot)[:8], "big") >> 11) / 2**53


def _numbers(random_seed, label: str, cars: pd.DataFrame) -> np.ndarray:
    return np.fromiter((_number(random_seed, label, household, slot)
                        for household, slot in zip(cars["household_id"], cars["car_slot"])), float, count=len(cars))


def _term(values: pd.Series, term: dict, name: str) -> np.ndarray:
    result = values.map(term)
    if result.isna().any():
        raise ValueError(f"[fleet_holder_first] {name}: no term in {RULE_FILE} for {result.isna().sum()} car(s), values "
                         f"{values[result.isna()].drop_duplicates().tolist()[:3]}")
    return result.to_numpy(dtype=float)


def _mean(values: np.ndarray):
    return float(values.mean()) if len(values) else None


def _company_shares(cars: np.ndarray, q: np.ndarray, sampled: np.ndarray) -> tuple:
    """The number of the selected cars and their expected and sampled company share, ``None`` without such a car."""
    return int(cars.sum()), _mean(q[cars]), _mean((sampled == "company")[cars & (sampled != "other")])


def _by_category(labels: np.ndarray, categories, q: np.ndarray, sampled: np.ndarray, covered: np.ndarray, survey: list,
                 key: str) -> dict:
    """Per category the cars, the expected and sampled company share (all cars and covered ones) and the survey's."""
    observed = {row[key]: row for row in survey}
    result = {}
    for name in categories:
        row = {}
        for suffix, cars in (("", labels == name), ("_covered", (labels == name) & covered)):
            (row["covered_cars" if suffix else "cars"], row[f"expected_share{suffix}"],
             row[f"sampled_share{suffix}"]) = _company_shares(cars, q, sampled)
        row["survey_share"], row["survey_se"] = (observed[name][field] if name in observed else None for field in ("share", "se"))
        result[name] = row
    return result


def _sample_holders(cars: pd.DataFrame, q: np.ndarray, other_share: float, random_seed: int) -> tuple[np.ndarray, dict]:
    """The holder per car, ``other`` first, then ``company`` with ``(1 - other_share) * q``, and the numbers per holder."""
    if not 0 <= other_share < 1:
        raise ValueError(f"[fleet_holder_first] other_share {other_share} is outside [0, 1)")
    number = _numbers(random_seed, HOLDER_LABEL, cars)
    sampled = np.where(number < other_share, "other",
                       np.where(number < other_share + (1 - other_share) * q, "company", "private"))
    company = (1 - other_share) * float(q.sum())
    expected = dict(private=len(cars) * (1 - other_share) - company, company=company, other=len(cars) * other_share)
    return sampled, {"expected": expected, "sampled": {name: int((sampled == name).sum()) for name in HOLDERS}}


def draw_holders(cars: pd.DataFrame, group: pd.Series, rule: CompanyCarRule, covered, other_share: float,
                 random_seed: int) -> tuple[pd.DataFrame, dict]:
    """Draw ``holder_type`` for every car slot; returns a copy with it and ``holder_source_level``, and the report.

    ``cars``: ``household_id``, ``car_slot``, ``economic_status``, ``kreis_ags5``. ``group``: workplace group per
    ``household_id``. ``covered``: per car, in the order of ``cars``, whether the home municipality is in the coverage of
    ``srv2023_holder.json``. ``q`` is the probability of a company car among private and company cars. One shift of the
    log odds brings its mean over the covered cars to ``rule.level_target`` and applies to every car. ``other`` is drawn
    first with ``other_share`` for every car, then ``company`` with ``(1 - other_share) * q``.

    ASSUMPTION: a home district the survey does not cover has the term 0, the mean of the surveyed ones. Such cars have
    the source level ``srv_rule_mean_district`` and are counted. ASSUMPTION: a municipality the survey does not cover has
    the term of its district. ASSUMPTION: ``other_share`` is one national value.

    The number of a slot depends on nothing else, but the shift depends on all covered cars. A further covered household
    can therefore change the holder of a car whose number lies between its old and new probability, on average of fewer
    cars than were added. A further household outside the coverage changes none.

    All shares of the report are among private and company cars, as in the survey. The survey compares with the
    ``_covered`` ones. An empty selection has the share ``None``.
    """
    _require_unique(cars, ["household_id", "car_slot"], "the household car slots")
    if isinstance(covered, pd.Series) and not covered.index.equals(cars.index):
        raise ValueError("[fleet_holder_first] covered has another index than the cars")
    covered = np.asarray(covered)
    if covered.shape != (len(cars),) or covered.dtype != bool or not covered.any():
        raise ValueError("[fleet_holder_first] covered needs true or false per car and at least one covered car: "
                         "the level of the company cars is fitted on them")
    district = cars["kreis_ags5"].astype(str)
    if not district.str.fullmatch(r"\d{5}").all():
        raise ValueError("[fleet_holder_first] kreis_ags5 must be the 5-digit code of the home district")

    groups = cars["household_id"].map(group)
    home = district.map(rule.home_district).to_numpy(dtype=float)
    with_home_term = np.isfinite(home)
    if (covered & ~with_home_term).any():
        raise ValueError("[fleet_holder_first] covered cars in home districts without a term: "
                         f"{sorted(set(district[covered & ~with_home_term]))}; the coverage does not belong to these cars")
    log_odds = (rule.intercept + _term(cars["economic_status"], rule.status, "economic_status")
                + _term(groups, rule.group, "group") + np.where(with_home_term, home, 0.0))
    # Fitted on the distinct values and their cars, so that the order of the rows cannot move the shift by a rounding.
    values, cell = np.unique(log_odds, return_inverse=True)
    covered_cars = np.bincount(cell[covered], minlength=len(values))
    fitted = covered_cars > 0
    adjusted = fit_binary_share(expit(values[fitted]), covered_cars[fitted], rule.level_target)
    shift = float(np.median(logit(adjusted) - values[fitted]))
    q = expit(values + shift)[cell]

    sampled, holders = _sample_holders(cars, q, other_share, random_seed)
    out = cars.copy()
    out["holder_type"] = sampled
    out["holder_source_level"] = np.where(with_home_term, "srv_rule", "srv_rule_mean_district")

    without = district[~with_home_term].value_counts().sort_index()
    log_fallback_rate(LOG, "fleet_holder_first.home_district", without.sum(), len(cars), threshold=FALLBACK_WARN_SHARE,
                      what=f"cars at homes in {list(without.index)}, which the survey does not cover, home term 0")
    report = {
        "level": {"target": rule.level_target, "shift": shift, "expected_share_covered": _mean(q[covered]),
                  "sampled_share_covered": _mean((sampled == "company")[covered & (sampled != "other")]),
                  "covered_cars": int(covered.sum())},
        "holders": holders,
        "home_term": {"cars": len(cars), "cars_without_district": int(without.sum()),
                      "by_district": {name: int(count) for name, count in without.items()}},
        "by_group": _by_category(groups.to_numpy(), rule.group_order, q, sampled, covered, rule.margins["group"], "group"),
        "by_home_district": _by_category(
            district.to_numpy(), sorted({*rule.home_district, *district.unique()}), q, sampled, covered,
            rule.margins["home_district"], "home_district"),
    }
    LOG.info("[fleet_holder_first] %d cars, holders %s, level %s", len(cars), report["holders"], report["level"])
    return out, report


def draw_commuter_holders(cars: pd.DataFrame, rule: CompanyCarRule, terms: CommuteTerms, other_share: float,
                          random_seed: int) -> tuple[pd.DataFrame, dict]:
    """Draw ``holder_type`` for the cars of commuters from outside the region; returns a copy with it and
    ``holder_source_level``, and the report.

    ``cars``: ``household_id``, ``car_slot``, ``economic_status``, ``work_district`` (5-digit code of the district of the
    workplace) and ``commute_km`` (routed, one way). The probability of a company car among private and company cars is
    ``logit q = rule.intercept + rule.status + rule.group[town] + terms.log_odds[length class]``, with the town of
    ``rule.towns`` or ``other``. ``other`` cars are drawn first with ``other_share``, as in :func:`draw_holders`.

    No survey covers these commuters. ASSUMPTION: the rule of the residents (SrV 2023) holds for them, and the term of a far
    way to work from the national survey (MiD 2023) adds to it; ``scripts/build_mid_commute_company_car_terms.py`` names the
    evidence. ASSUMPTION: the home has the term 0, the mean of the surveyed districts, because it lies outside the survey.
    The level is the intercept of the rule: it is not fitted at run time as for residents, because there is no share to fit
    it to. Every commuter counts as one with a trip to the own workplace, also one whom the reporting day keeps at home
    later.

    One number per car from the seed, ``household_id`` and ``car_slot``, so the holder depends neither on the order of the
    rows nor on other cars. The shares of the report, per workplace group and per length class, are among private and
    company cars, ``None`` for an empty cell. Raises ``ValueError`` for a commute that is no finite positive number.
    """
    _require_unique(cars, ["household_id", "car_slot"], "the cars of the commuters")
    commute_km = pd.to_numeric(cars["commute_km"], errors="coerce").to_numpy(dtype=float)
    unusable = ~(np.isfinite(commute_km) & (commute_km > 0))
    if unusable.any():
        raise ValueError(f"[fleet_holder_first] {unusable.sum()} of {len(cars)} car(s) of commuters have no usable "
                         f"commute_km, e.g. {cars['commute_km'][unusable].head(3).tolist()}, expected a length above 0")
    district = cars["work_district"].astype(str)
    if not district.str.fullmatch(r"\d{5}").all():
        raise ValueError("[fleet_holder_first] work_district must be the 5-digit code of the district of the workplace")

    town = district.map(rule.towns).fillna("other")
    names = np.array(list(terms.from_km), dtype=object)
    length = names[np.searchsorted(list(terms.from_km.values()), commute_km, side="right") - 1]
    q = expit(rule.intercept + _term(cars["economic_status"], rule.status, "economic_status")
              + _term(town, rule.group, "group") + np.array([terms.log_odds[name] for name in length], dtype=float))
    sampled, holders = _sample_holders(cars, q, other_share, random_seed)
    out = cars.copy()
    out["holder_type"] = sampled
    out["holder_source_level"] = "srv_rule_commute_length"

    def by(labels, categories):
        return {name: dict(zip(("cars", "expected_share", "sampled_share"), _company_shares(labels == name, q, sampled)))
                for name in categories}

    # A household without a trip or without work does not occur here, so its groups are left out.
    groups = [name for name in rule.group_order if name == "other" or name in rule.towns.values()]
    report = {"holders": holders, "by_group": by(town.to_numpy(), groups), "by_length": by(length, names)}
    LOG.info("[fleet_holder_first] %d cars of commuters from outside the region: %s", len(cars), report)
    return out, report


# ------------------------------------------------------------------------------------------------ owners


def _household_owners(slots, today, adults, weight_of, random_seed, household):
    """Owner per slot, the source of every company car, for one household with a company car.

    ``slots``: ``(car_slot, is_company)`` in slot order; ``today``: the owner of each today; ``adults``: the licensed
    adults in today's order; ``weight_of``: the weight of each employed one.
    """
    owners, sources = list(today), []
    without = list(adults)
    workers = [person for person in adults if person in weight_of]
    any_worker = bool(workers)
    for place, (slot, is_company) in enumerate(slots):
        if not is_company:
            continue
        if workers:
            limits = list(accumulate(weight_of[person] for person in workers))
            number = _number(random_seed, OWNER_LABEL, household, slot)
            owner = workers.pop(min(bisect_right(limits, number * limits[-1]), len(workers) - 1))
            sources.append("to_employed_licensed")
        else:
            # Today's owner, unless that would give a second company car while another adult has none.
            free = without or adults
            owner = today[place] if today[place] in free or not free else free[0]
            sources.append("fallback_more_cars_than_candidates" if any_worker else "fallback_no_candidate")
        owners[place] = owner
        if owner in without:
            without.remove(owner)
    takers = without or adults
    if takers:
        others = [place for place, (_, is_company) in enumerate(slots) if not is_company]
        for turn, place in enumerate(others):
            owners[place] = takers[turn % len(takers)]
    return owners, sources


def assign_company_car_owners(cars: pd.DataFrame, persons: pd.DataFrame, person_class: pd.Series, rule: CompanyCarRule,
                              random_seed: int) -> tuple[pd.DataFrame, dict]:
    """Give the company cars to the workers of the household; returns a copy with new owners, and the counts.

    ``cars``: ``household_id``, ``car_slot``, ``holder_type`` and today's ``owner_id`` and ``owner_age``, both rewritten.
    ``persons``: ``person_id``, ``household_id``, ``age``, ``has_license``, ``employed``. ``person_class`` comes from
    :func:`work_classes`. Vehicle ids name the owner, so they are assigned afterwards. A household without a company car
    does not change.

    1. Company cars go, in slot order, to the licensed adults who are employed, one each, with the odds
       ``exp(rule.group[class])``. ASSUMPTION: the survey does not say which member has the car.
    2. A company car without such a person left keeps today's owner, or goes to the first licensed adult without a
       company car if that owner has one already (counted).
    3. The other cars go round the licensed adults without a company car, in the order of today (oldest first, then
       ``person_id``), or round all of them if everyone has one.

    A household without a licensed adult keeps its owners.
    """
    _require_unique(cars, ["household_id", "car_slot"], "the household car slots")
    _require_unique(persons, ["person_id"], "the persons")
    is_company = cars["holder_type"].eq("company").to_numpy(dtype=bool)
    households = pd.Index(cars["household_id"][is_company].unique())
    unknown = households[~households.isin(persons["household_id"])]
    if len(unknown):
        raise ValueError(f"[fleet_holder_first] {len(unknown)} household(s) with a company car have no persons, e.g. "
                         f"{unknown[:3].tolist()}")

    # The licensed adults and their order as in ``cars.household._assign_owners``.
    able = (persons["has_license"].fillna(False) & (persons["age"] >= ADULT_AGE)).fillna(False).to_numpy(dtype=bool)
    adults = persons.loc[able & persons["household_id"].isin(households).to_numpy()].sort_values(
        ["household_id", "age", "person_id"], ascending=[True, False, True])
    workers = adults.loc[adults["employed"].fillna(False).to_numpy(dtype=bool), "person_id"]
    odds = workers.map(person_class).map(rule.group)
    if odds.isna().any():
        raise ValueError(f"[fleet_holder_first] {odds.isna().sum()} employed person(s) have no workplace class, e.g. "
                         f"{workers[odds.isna()].head(3).tolist()}")
    weight_of = dict(zip(workers, np.exp(odds.to_numpy(dtype=float))))
    adults_of = adults.groupby("household_id", sort=False)["person_id"].agg(list).to_dict()

    affected = np.flatnonzero(cars["household_id"].isin(households).to_numpy())
    rows = cars[["household_id", "car_slot", "owner_id"]].iloc[affected].assign(row=affected, company=is_company[affected])
    if not rows["owner_id"].isin(persons["person_id"]).all():
        raise ValueError("[fleet_holder_first] today's owner of a car is not among the persons; the frames do not belong together")
    rows = rows.sort_values(["household_id", "car_slot"])
    counts = dict.fromkeys(("to_employed_licensed", "fallback_no_candidate", "fallback_more_cars_than_candidates"), 0)
    owners = []
    starts = np.flatnonzero(~rows["household_id"].duplicated().to_numpy())
    slots, today = list(zip(rows["car_slot"], rows["company"])), rows["owner_id"].tolist()
    for household, start, stop in zip(rows["household_id"].iloc[starts], starts, [*starts[1:], len(rows)]):
        new, sources = _household_owners(slots[start:stop], today[start:stop], adults_of.get(household, []), weight_of,
                                         random_seed, household)
        owners += new
        for source in sources:
            counts[source] += 1

    out = cars.copy()
    if len(rows):
        rows["new"] = owners
        changed = rows[rows["new"] != rows["owner_id"]]
        owner_id, owner_age = out["owner_id"].to_numpy(copy=True), out["owner_age"].to_numpy(copy=True)
        owner_id[changed["row"]] = changed["new"]
        owner_age[changed["row"]] = changed["new"].map(adults.set_index("person_id")["age"]).astype(float)
        out["owner_id"], out["owner_age"] = owner_id, owner_age

    cars_of_owner = out["owner_id"].map(out["owner_id"].value_counts())
    report = {"company_cars": int(is_company.sum()), **counts,
              "company_cars_of_owners_with_a_further_car": int((is_company & cars_of_owner.gt(1).to_numpy()).sum())}
    log_fallback_rate(LOG, "fleet_holder_first.owners", is_company.sum() - counts["to_employed_licensed"], is_company.sum(),
                      threshold=FALLBACK_WARN_SHARE, what=f"company cars without a licensed worker left in the household: {report}")
    return out, report


# ------------------------------------------------------------------------------------------------ marques


def marque_groups(cars: pd.DataFrame, register: pd.DataFrame, site_marques: dict, share: float,
                  random_seed: int) -> tuple[pd.Series, dict, dict]:
    """The marques a company car is drawn from, by the regular work site of its owner.

    ``cars``: ``household_id``, ``car_slot``, ``holder_type`` and the final ``owner_id``. ``register``: ``person_id`` and
    ``work_site_id``. ``site_marques`` comes from ``fleet_tables.load_site_marques``. Returns ``marque_group`` per car,
    ``None`` for all but the share ``share`` of the company cars of owners at a listed site, the mapping of its values to
    marques for ``marques_of`` of ``sample_fleet``, and the counts. The value names the marques and not the site, so that
    sites with the same marques are one pool of ``model_age.match_models``.

    ASSUMPTION: no survey knows the employer and the marque of a car, ``share`` included.
    """
    if not 0 < share <= 1:
        raise ValueError(f"[fleet_holder_first] the share of the listed marques is {share}, expected a value in (0, 1]")
    _require_unique(register, ["person_id"], "the register")
    _require_unique(cars, ["household_id", "car_slot"], "the household car slots")
    # The row of a car in ``cars``, whatever the index of the frame.
    company = cars.assign(row=np.arange(len(cars))).loc[cars["holder_type"].eq("company").to_numpy(dtype=bool)]
    position = pd.Index(register["person_id"]).get_indexer(company["owner_id"])
    if (position < 0).any():
        raise ValueError(f"[fleet_holder_first] {(position < 0).sum()} owner(s) of a company car are not in the register, e.g. "
                         f"{company['owner_id'][position < 0].head(3).tolist()}")
    site = register["work_site_id"].astype(object).iloc[position]
    listed = site.isin(site_marques.keys()).to_numpy(dtype=bool)
    key_of = {name: "|".join(marques) for name, marques in site_marques.items()}
    at_site = company.loc[listed].assign(site=site.to_numpy()[listed])
    at_site = at_site.loc[_numbers(random_seed, MARQUE_LABEL, at_site) < share]

    group = np.full(len(cars), None, dtype=object)
    group[at_site["row"]] = at_site["site"].map(key_of)
    by_site = at_site["site"].value_counts()
    report = {"company_cars": len(company), "company_cars_at_a_listed_site": int(listed.sum()),
              "company_cars_with_a_group": len(at_site),
              "by_site": {name: int(by_site.get(name, 0)) for name in site_marques}}
    LOG.info("[fleet_holder_first] company cars of owners at a site with listed marques: %s", report)
    marques_of = {key: tuple(site_marques[name]) for name, key in key_of.items()}
    return pd.Series(group, index=cars.index, name="marque_group"), marques_of, report


# ------------------------------------------------------------------------------------------------ cars


def sample_per_holder(df_cars, data_path, random_seed, marques_of, report, *, log_label, population_label, **settings):
    """One draw of the sampler per holder with a margin of its own; returns the cars in the order of ``df_cars`` and types.

    ASSUMPTION: ``other`` cars (neither private nor company) are drawn from the tables of private cars, because no table
    has them apart. ``report`` receives the counts of both draws, the segments and districts without own figures of the
    holder, and the tables that were read. ``log_label`` names the caller in the log and ``population_label`` the owners of
    the cars, ``settings`` go to ``sample_fleet``.

    The private draw is seeded with ``random_seed``, the company draw with the first 8 bytes of
    ``holder.holder_digest(random_seed, "company_draw")``, so that the two draws do not share their random numbers.
    """
    company = df_cars["holder_type"].eq("company")
    draws = {"private": (df_cars[~company], random_seed, None),
             "company": (df_cars[company],
                         int.from_bytes(holder_digest(random_seed, "company_draw")[:8], "big"), marques_of)}
    segments = fleet_tables.load_segment_powertrain(data_path)["segment"]
    sizes = fleet_tables.load_segment_by_holder(data_path)
    private_fuel = fleet_tables.load_kreis_fuel(data_path, household=True, holder="private")
    registered = private_fuel.loc[private_fuel["source"].eq(fleet_tables.SOURCE_REGISTERED), "kreis_ags5"]
    specs, types, counts = [], [], {}
    for name, (cars, seed, marques) in draws.items():
        counts[name] = {"cars": len(cars)}
        if cars.empty:
            LOG.warning("[%s] no car for the draw of the holder %s", log_label, name)
            continue
        spec, vehicle_types, _ = fleet.sample_fleet(
            cars, data_path, random_seed=seed, holder=name, marques_of=marques, report=counts[name],
            population_label=f"{population_label}, {name}", **settings)
        without_ratio = sorted(set(segments) - set(sizes.loc[sizes["holder"].eq(name) & sizes["supported"], "segment"]))
        counts[name]["segments_without_a_size_ratio"] = {
            "segments": without_ratio, "cars": int(spec["segment"].isin(without_ratio).sum())}
        counts[name]["cars_in_districts_without_private_figures"] = int(cars["kreis_ags5"].isin(registered).sum())
        for count, n_fallback, what in (
                ("segments_without_a_size_ratio", counts[name]["segments_without_a_size_ratio"]["cars"],
                 f"cars in segments without a size ratio of the holder ({', '.join(without_ratio)})"),
                ("cars_in_districts_without_private_figures", counts[name]["cars_in_districts_without_private_figures"],
                 "cars in districts without own private figures, which have the mix of all their cars")):
            log_fallback_rate(LOG, f"{log_label}.{name}.{count}", n_fallback, len(cars), what=what,
                              threshold=FALLBACK_WARN_SHARE)
        specs.append(spec)
        types.append(vehicle_types)
    report["draws"] = counts
    report["tables"] = [RULE_FILE, *HOLDER_FILES, *fleet_tables.HOUSEHOLD_MARGIN_TABLES,
                        *fleet_tables.PRIVATE_MARGIN_TABLES, fleet_tables.SEGMENT_BY_HOLDER_TABLE,
                        *([fleet_tables.SITE_MARQUES_TABLE] if marques_of is not None else [])]
    df_spec = pd.concat(specs).loc[df_cars.index]
    # The holder stands behind the columns of the draw, as after holder.apply_holder.
    last = ["holder_type", "holder_source_level"]
    df_spec = df_spec[[*df_spec.columns.difference(last, sort=False), *last]]
    return df_spec, pd.concat(types).drop_duplicates("type_id").reset_index(drop=True)
