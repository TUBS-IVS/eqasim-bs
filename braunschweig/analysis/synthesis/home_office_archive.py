"""Read trusted, completed regional synpp runs for the offline #419 audit.

Only aggregate diagnostics leave the process. Cache checksums detect accidental
mixing of snapshots. They cannot establish trust in an unknown pickle.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re

import geopandas as gpd
import numpy as np
import pandas as pd

from braunschweig.analysis import spatial
from braunschweig.analysis.synthesis.home_office_report import _counts
from braunschweig.calibration import commute_day_state_reference as reference
from braunschweig.popsim.attributes import APPRENTICE_TAET
from braunschweig.popsim.mid.csv_format import detect_csv_separator
from braunschweig.popsim.trips import rbw_leg_mask, require_own_workplace_marker
from scripts.extract_commute_day_diagnostics import resolve_stage_hash

POPSIM = "braunschweig.population.popsim."
POPSIM_STAGE = "braunschweig.popsim.stage"
OWN_WORK_CONTROL = POPSIM + "own_work_by_status_kreis_control"
COMMUTE = "braunschweig.synthesis.commute_day."
PERSON_FIELDS = ["person_id", "household_id", "age", "employed", "hts_id"]
KEY = ["H_ID", "P_ID"]
ANSWERS = ["P_STARB1", "starb2", "kernwo", "ST_WOTAG", "M_HOFF",
           *["P_STARB2_" + letter for letter in "ABCDEF"]]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def srv_variant(path: Path) -> str:
    """Identify the recorded weight independently of the numerical result."""
    if not path.is_file():
        return "unavailable"
    header = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines()
                       if line.startswith("#"))
    if "school factor" in header or "# Factors:" in header or "ADR-0253" in header:
        documented = "school factor" in header and re.search(r"SHA256 \(LF\) [0-9a-f]{64}", header)
        return "school_corrected" if documented else "unknown"
    if "# Weight: GEWICHT_P_ZENSUS (" in header:
        return "plain"
    return "unknown"


def trip_flags(trips: pd.DataFrame, residents: pd.Series) -> pd.DataFrame:
    """Project one physical trip frame, keeping residents without trips."""
    own = require_own_workplace_marker(trips, where="home office audit")
    physical = ~trips["is_synthetic_closure"]
    if "portal_leg" in trips:
        physical &= ~trips["portal_leg"]
    broad = trips["following_purpose"].eq("work")
    starts_at_work = trips["trip_index"].eq(0) & trips["preceding_purpose"].eq("work")
    flags = pd.DataFrame({"person_id": residents.to_numpy()})
    for name, mask in {
        "own_arrival": physical & broad & own,
        "education_arrival": physical & trips["following_purpose"].eq("education"),
        "business_trip": physical & broad & ~own,
        "work_in_progress": starts_at_work,
        "broad_work_arrival": broad,
        "any_travel": physical,
    }.items():
        flags[name] = flags.person_id.isin(trips.loc[mask, "person_id"])
    return flags


def executed_states(people, states, diagnostics):
    """Apply the exact absence precedence of plan_replacement before reading donors."""
    current = people.set_index("person_id", verify_integrity=True)
    state = states.set_index("person_id", verify_integrity=True)
    if state.commute_day_state.isna().any() or not state.index.isin(current.index).all():
        raise ValueError("Invalid commute state population")
    supplied = current.commute_day_state.astype(object).fillna("")
    calculated = state.commute_day_state.reindex(current.index).astype(object).fillna("")
    if not calculated.eq(supplied).all():
        raise ValueError("Cached commute decisions disagree with the person export")
    present = current.day_absence_state.reindex(state.index).eq("present")
    home = state.commute_day_state.eq("home") & present
    replaced = home & state.donor_id.notna()
    for name, count in (("n_persons_replaced", replaced.sum()),
                        ("n_home_unmatched", (home & ~replaced).sum())):
        if count != diagnostics[name]:
            raise ValueError(f"{name} disagrees with executed replacements")
    return state[["commute_day_state"]].assign(donor_id=state.donor_id.where(replaced)).reset_index()


def _read_mid(path, columns):
    return pd.read_csv(path, encoding="latin1", sep=detect_csv_separator(path), usecols=columns)


def _homes(homes, path):
    """Match the historical VG250 within-join against the run's own geometry."""
    muni = gpd.read_file(f"zip://{path}!{spatial.VG250_INNER}", layer="vg250_gem")
    muni["kreis"] = muni["ARS"].astype(str).str[:5]
    districts = (muni.loc[muni.kreis.isin(spatial.ZGB8), ["kreis", "geometry"]]
                 .dissolve(by="kreis", as_index=False).to_crs(homes.crs))
    joined = gpd.sjoin(homes[["household_id", "geometry"]], districts, how="left", predicate="within")
    # Household locations already carry the model's 12-digit ARS. The AGS
    # removes the four-digit association of municipalities, retaining leading zeros.
    ars = homes.set_index("household_id", verify_integrity=True).commune_id.astype("string")
    if not ars.str.fullmatch(r"[0-9]{12}", na=False).all():
        raise ValueError("Expected 12-digit municipality ARS on home locations")
    return joined.set_index("household_id", verify_integrity=True).kreis, ars.str[:5] + ars.str[-3:]


def _check_sources(residents, answers, mapping):
    """The education source can differ from the diary source even before replacement."""
    lookup = mapping.set_index("source_person_id", verify_integrity=True)
    for field in KEY:
        if not residents.hts_id.map(lookup[field]).eq(residents["source_" + field]).all():
            raise ValueError("Diary source disagrees with this run's pseudonym map")
    degrees = answers.set_index(KEY, verify_integrity=True).bildung1
    attribute_key = pd.MultiIndex.from_frame(residents[["attribute_source_" + f for f in KEY]])
    original = degrees.reindex(attribute_key)
    if not np.array_equal(original.to_numpy(), residents.bildung1.to_numpy(), equal_nan=True):
        raise ValueError("Selected qualifications disagree with attribute donors")


def _raw_flags(folder, answers, *, include_rbw_seed=False):
    legs = _read_mid(folder / "MiD2023_Wege.csv", KEY + ["W_ZWECK", "W_RBW"])
    direct = legs.loc[~rbw_leg_mask(legs) & legs.W_ZWECK.isin([1, 2])]
    indexed = pd.MultiIndex.from_frame(answers[KEY])
    for code, field in ((1, "raw_own"), (2, "raw_business")):
        answers[field] = indexed.isin(pd.MultiIndex.from_frame(direct.loc[direct.W_ZWECK.eq(code), KEY]))
        if include_rbw_seed:
            answers["seed_" + field] = indexed.isin(
                pd.MultiIndex.from_frame(legs.loc[legs.W_ZWECK.eq(code), KEY]))


def chain_sources(trips, residents):
    """Match stage-B chain replacements through synthetic donor IDs, never through trip order."""
    lookup = residents.set_index("person_id", verify_integrity=True).hts_id
    # Synthetic returns have no raw survey source, even on a repaired chain.
    real = ~trips["is_synthetic_closure"]
    links = trips.loc[real, ["person_id", "chain_donor_id", "source_person_id"]].drop_duplicates()
    if links.person_id.duplicated().any():
        raise ValueError("Multiple diary sources within one built chain")
    owner = links.chain_donor_id.fillna(links.person_id)
    if not owner.map(lookup).eq(links.source_person_id).all():
        raise ValueError("Built chain does not match the recorded donor")
    by_person = links.set_index("person_id").source_person_id
    return residents.person_id.map(by_person).fillna(residents.hts_id).astype(residents.hts_id.dtype)


def _breakdown(base, values, households):
    """Withhold the entire partition if a category or its remainder is protected."""
    cells = {str(key): base & values.eq(key) for key in values[base].unique()}
    counts = _counts(base, cells, households)
    return None if None in counts.values() else counts


def _compare_source_trips(people, source, before, day, final, effective_households):
    """Trace a work leg missing from initial assignment without guessing why it disappeared."""
    original = source.set_index("source_person_id", verify_integrity=True)
    observed = original.reindex(people.hts_id)
    observed.index = people.index
    households = observed.H_ID
    all_people = pd.Series(True, index=people.index)
    blank = people.commute_day_state.isna() & people.day_absence_state.eq("present")
    direct = blank & (observed.raw_own | observed.raw_business)
    usual = direct & observed.P_STARB1.eq(1) & observed.starb2.eq(2)
    # First divergence is observable, the underlying reason may still be unknown.
    repaired = people.chain_source_id.ne(people.hts_id)
    reason = np.select(
        [before.broad_work_arrival | before.work_in_progress, repaired, ~before.any_travel, before.any_travel],
        ["candidate_conflict", "chain_repair", "no_built_trip", "built_without_work"],
        default="unresolved")
    checks = _counts(all_people, {"employed": all_people}, effective_households)
    checks.update(_counts(all_people, {"resolved_home": people.kreis.notna()}, effective_households))
    missing = people.commute_day_state.isna()
    checks.update(_counts(all_people, {"assigned": ~missing, "blank": missing}, effective_households))
    checks.update(_counts(missing, {"present_blank": blank}, effective_households))
    checks.update(_counts(all_people, {
        "repaired_diaries": repaired, "repaired_among_present_blanks": repaired & blank,
    }, households, [(repaired, blank), (blank, repaired)]))
    checks.update(_counts(blank, {"blank_source_work_or_business": direct}, households))
    checks.update(usual_among_discrepancies=None, own_among_usual_discrepancies=None, first_divergence=None)
    if checks["blank_source_work_or_business"] is not None:
        checks.update(_counts(direct, {"usual_among_discrepancies": usual}, households))
        if checks["usual_among_discrepancies"] is not None:
            checks.update(_counts(usual, {"own_among_usual_discrepancies": usual & observed.raw_own}, households))
        checks["first_divergence"] = _breakdown(direct, pd.Series(reason, index=people.index), households)
    codes = {str(code): blank & observed.P_STARB1.eq(code) for code in (202, 206, 407, 9)}
    unknown = _counts(blank, codes, households)
    checks["unknown_work_answer_codes"] = None if None in unknown.values() else unknown

    checks.update(_counts(all_people, {
        "own_arrival_before_day": before.own_arrival,
        "own_arrival_after_day": day.own_arrival,
        "own_arrival_after_portal": final.own_arrival,
        "own_arrival_changed_by_portal": day.own_arrival ^ final.own_arrival,
    }, effective_households, [(before.own_arrival, day.own_arrival), (day.own_arrival, before.own_arrival),
                              (final.own_arrival, day.own_arrival), (day.own_arrival, final.own_arrival)]))
    return checks


def _load_stage(cache, key, meta):
    path = cache / (key + ".p")
    if sha256(path) != meta[key]["output_hash"]["pickle"]:
        raise ValueError(f"{key} cache checksum disagrees with pipeline.json")
    return pd.read_pickle(path)


def resident_projection(attrs, absence, states):
    """Use complete resident stages when the run intentionally ends before the person export."""
    residents = attrs[PERSON_FIELDS].copy()
    ids = residents.person_id
    if not ids.is_unique or ids.isna().any():
        raise ValueError("Invalid resident identities")
    days = absence.set_index("person_id", verify_integrity=True).day_absence_state
    decisions = states.set_index("person_id", verify_integrity=True).commute_day_state
    residents["day_absence_state"] = ids.map(days)
    if len(days) != len(ids) or residents.day_absence_state.isna().any():
        raise ValueError("Expected one absence record per resident")
    if not decisions.index.isin(ids).all() or decisions.isna().any():
        raise ValueError("Invalid resident commute decisions")
    residents["commute_day_state"] = ids.map(decisions)
    return residents


def shift_visits(states, residents, source, trips, diagnostics):
    """Check the final physical journey for each present worker moved back on site."""
    fixed = states.loc[states.reason.eq("onsite_shift")]
    present = residents.day_absence_state.eq("present")
    selected = present & residents.person_id.isin(fixed.person_id)
    if (selected.sum() != diagnostics["protected_shift_home_before"]
            or not fixed.commute_day_state.eq("at_workplace").all()):
        raise ValueError("Inconsistent protected shift reassignments")
    ids = residents.loc[selected, "person_id"]
    flags = trip_flags(trips.loc[trips.person_id.isin(ids)], ids)
    arrived = residents.person_id.isin(flags.loc[flags.own_arrival, "person_id"])
    donors = residents["chain_source_id"] if "chain_source_id" in residents else residents.hts_id
    households = donors.map(source.set_index("source_person_id", verify_integrity=True).H_ID)
    counts = _counts(present, {"protected_present_reassigned": selected}, households)
    counts.update(_counts(selected, {"protected_own_arrival": arrived}, households))
    return counts


def verify_shift_protection(diagnostics):
    """Require the two independent checks recorded by the enabled shift-aware allocator."""
    checks = {}
    for key in ("protected_shift_home_after", "home_diaries_introducing_shift_at_shift_site"):
        if diagnostics.get(key) != 0:
            raise ValueError(f"Missing or failed shift check {key}")
        checks[key] = 0
    return checks


def archived_own_work_control(run_root: Path):
    """Read the flag recorded by this archive's PopulationSim stage."""
    meta = json.loads((run_root / "cache" / "pipeline.json").read_text(encoding="utf-8"))
    key = resolve_stage_hash(meta, POPSIM_STAGE, None)
    return meta[key]["config"].get(OWN_WORK_CONTROL)


def apprentice_role(attrs, answers):
    """Use the recipient's P_TAET, as in the 18–29 education role control."""
    status = answers.set_index(KEY, verify_integrity=True).P_TAET
    attribute_key = pd.MultiIndex.from_frame(attrs[["attribute_source_" + f for f in KEY]])
    if not attribute_key.isin(status.index).all():
        raise ValueError("Unresolved attribute donor for education role")
    return status.reindex(attribute_key).eq(APPRENTICE_TAET).to_numpy()


def own_work_people(attrs, residents, districts, municipalities, source, states, replacements):
    """Keep recipients and their original, repaired and executed diary sources distinct."""
    columns = ["person_id", "employment_status", "attribute_source_H_ID", "source_H_ID", "source_P_ID"]
    if "apprentice_role" in attrs:
        columns.append("apprentice_role")
    people = residents.merge(attrs[columns], on="person_id", how="left", validate="1:1", indicator=True)
    if len(people) != len(attrs) or not people.pop("_merge").eq("both").all():
        raise ValueError("Own-workplace audit residents disagree with the enriched adapter")
    diaries = source.set_index("source_person_id", verify_integrity=True)
    for field in KEY:
        if not people["source_" + field].eq(people.hts_id.map(diaries[field])).all():
            raise ValueError("Own-workplace reporting days disagree with the archive diary source")
    people["home_ags"] = people.household_id.map(municipalities)
    people["kreis"] = people.household_id.map(districts)
    people["original_household"] = people.source_H_ID
    people["attribute_household"] = people.attribute_source_H_ID
    people["chain_household"] = people.chain_source_id.map(diaries.H_ID)
    donor = people.person_id.map(states.set_index("person_id", verify_integrity=True).donor_id)
    substitute = donor.map(replacements.set_index("HP_ID", verify_integrity=True).H_ID)
    if (donor.notna() & substitute.isna()).any():
        raise ValueError("Own-workplace replacement has no source household")
    absent = people.day_absence_state.ne("present") | people.commute_day_state.eq("absent")
    people["effective_household"] = substitute.fillna(
        people.chain_household.where(~absent, people.original_household))
    for name, field in (("original_kernwo", "kernwo"), ("original_weekday", "ST_WOTAG"),
                        ("seed_own_arrival", "raw_own"), ("seed_business_trip", "raw_business")):
        people[name] = people.hts_id.map(diaries["seed_" + field] if "seed_" + field in diaries else diaries[field])
    required = ["employment_status", "home_ags", "attribute_household", "chain_household",
                "seed_own_arrival", "seed_business_trip"]
    if people[required].isna().any().any():
        raise ValueError("Incomplete status, household linkage or seed flags for own-workplace audit")
    return people


def read_archive(run_root: Path, *, resident_stages=False, own_work_by_status=False) -> dict:
    """Load one trusted 100% run, projecting each large trip stage before reading the next."""
    cache = run_root / "cache"
    checkout = run_root / "eqasim-bs"
    meta = json.loads((cache / "pipeline.json").read_text(encoding="utf-8"))
    run = json.loads((run_root / "run.json").read_text(encoding="utf-8"))
    if run["run_name"] != run_root.name:
        raise ValueError("Selected run differs from run.json")
    stages = {}

    def stage(name):
        key = resolve_stage_hash(meta, name, None)
        stages[name] = {"key": key, "digest": meta[key]["output_hash"]["digest"]}
        return key

    def load(name):
        return _load_stage(cache, stage(name), meta)

    pop = meta[stage(POPSIM_STAGE)]["config"]
    output = None if resident_stages else meta[stage(COMMUTE + "output_day")]["config"]
    pool_stage = COMMUTE + "home_office_donors_stage"
    raw = checkout / meta[stage(pool_stage)]["config"][POPSIM + "mid_dir"]
    mapping_path = checkout / pop[POPSIM + "work_dir"] / "pseudonym_map.csv"
    data = checkout / pop["data_path"]
    prefix = None if resident_stages else checkout / output["output_path"] / output["output_prefix"]
    exported = Path(str(prefix) + "persons.csv") if prefix is not None else None
    if any(".." in path.parts or not path.is_relative_to(checkout)
           for path in (exported, raw, mapping_path, data) if path is not None):
        raise ValueError("Archive inputs must use the selected run checkout")
    attrs = load("braunschweig.popsim.enriched_adapter")
    absence = load("braunschweig.synthesis.day_absence.absence_stage")["absence"]
    state_stage = load(COMMUTE + "state_stage")
    if resident_stages:
        residents = resident_projection(attrs, absence, state_stage["states"])
    else:
        residents = pd.read_csv(exported, sep=";", low_memory=False,
                                usecols=[*PERSON_FIELDS, "commute_day_state", "day_absence_state"])
    candidates = load("synthesis.population.spatial.primary.candidates")["persons"]
    assigned = residents.person_id.isin(candidates.loc[candidates.has_work_trip, "person_id"])
    if not assigned.equals(residents.commute_day_state.notna()):
        raise ValueError("Primary work-trip candidates disagree with the resident commute field")
    people = residents.loc[residents.employed].reset_index(drop=True)
    absence = absence.loc[absence.person_id.isin(people.person_id), ["person_id", "day_absence_state"]]
    stats = meta[stage(COMMUTE + "trips_day_stage")]["info"]["commute_day_trips_diagnostics"]["diagnostics"]
    states = executed_states(residents, state_stage["states"], stats)

    people_path = raw / "MiD2023_Personen.csv"
    fields = KEY + ANSWERS + ["bildung1", "HP_ID", "P_ARB_ENTF", "arbwo", "MODE"]
    if own_work_by_status:
        fields.append("P_TAET")
    answers = _read_mid(people_path, fields)
    mapping = pd.read_csv(mapping_path, usecols=["source_person_id", *KEY])
    cols = ["person_id", "hts_id", "age", "household_id", "bildung1", "attribute_source_H_ID",
            "attribute_source_P_ID", "source_H_ID", "source_P_ID"]
    if own_work_by_status:
        own_attrs = attrs[["person_id", "employment_status", "attribute_source_H_ID", "source_H_ID", "source_P_ID"]]
        own_attrs = own_attrs.assign(apprentice_role=apprentice_role(attrs, answers))
    attrs = attrs.loc[attrs.employed, cols]
    _check_sources(attrs, answers, mapping)
    people = people.merge(attrs[cols[:5]], on=cols[:4], validate="1:1", how="inner")
    if len(people) != len(attrs) or len(people) != len(absence):
        raise ValueError("Person export, selected population and absence records disagree")
    homes = load("braunschweig.synthesis.locations.home_cell")
    vg = data / "germany" / spatial.VG250_ZIP.name
    districts, municipalities = _homes(homes, vg)
    people["kreis"] = people.household_id.map(districts)
    people["home_ags"] = people.household_id.map(municipalities)
    before_name = "braunschweig.popsim.trips_stage"
    before_key = stage(before_name) if own_work_by_status else None
    if own_work_by_status:
        exclude_rbw_seed = meta[before_key]["config"][POPSIM + "exclude_rbw_legs"]
    _raw_flags(raw, answers, include_rbw_seed=own_work_by_status and not exclude_rbw_seed)
    source = mapping.merge(answers, on=KEY, how="left", validate="1:1")
    if source.HP_ID.isna().any():
        raise ValueError("Unresolved original diary in population map")
    people["original_MODE"] = people.hts_id.map(source.set_index("source_person_id").MODE)
    donors = load(pool_stage)[0][["donor_id", *KEY, "is_immobile"]]
    replacements = donors.merge(answers, on=KEY, how="left", validate="1:1")
    if not replacements.HP_ID.eq(replacements.donor_id).all():
        raise ValueError("Unresolved replacement diary in donor pool")
    used = states.donor_id.dropna()
    immobile = used.map(replacements.set_index("HP_ID", verify_integrity=True).is_immobile)
    if immobile.isna().any() or immobile.sum() != stats["n_donors_immobile"]:
        raise ValueError("Executed donor identities or zero-trip counts disagree with the trip stage")

    trips = load("braunschweig.popsim.trips_stage")
    residents["chain_source_id"] = chain_sources(trips, residents)
    people["chain_source_id"] = people.person_id.map(residents.set_index("person_id").chain_source_id)
    ids = residents.person_id if own_work_by_status else people.person_id
    before = trip_flags(trips, ids)
    del trips
    state_cfg = meta[stages[COMMUTE + "state_stage"]["key"]]["config"]
    shift_targets = state_cfg.get("commute_day_shift_home_targets_enabled", False)
    day_trips = load(COMMUTE + "trips_day_stage")
    day = trip_flags(day_trips, ids)
    shift_checks = {}
    if shift_targets:
        diagnostics = state_stage["diagnostics"]
        shift_checks = verify_shift_protection(diagnostics)
        shift_checks.update(shift_visits(state_stage["states"], residents, source, day_trips, diagnostics))
    del day_trips
    visits = trip_flags(load("braunschweig.synthesis.portal_trips.trips_final"), ids)
    own_work = {}
    if own_work_by_status:
        own_work["own_work"] = dict(
            people=own_work_people(own_attrs, residents, districts, municipalities, source, states, replacements),
            before=before, day=day, final=visits,
        )
        before, day, visits = (flags.loc[flags.person_id.isin(people.person_id)].reset_index(drop=True)
                               for flags in (before, day, visits))
    # Apply the same source precedence as the audit for disclosure checks.
    # Absences retain the original donor for household support.
    by_source = source.set_index("source_person_id").H_ID
    by_donor = replacements.set_index("HP_ID").H_ID
    donor = states.set_index("person_id").donor_id
    absent = people.day_absence_state.ne("present") | people.commute_day_state.eq("absent")
    household = people.chain_source_id.where(~absent, people.hts_id).map(by_source)
    replacement_household = people.person_id.map(donor).map(by_donor)
    household = replacement_household.fillna(household)
    checks = _compare_source_trips(people, source, before, day, visits, household)
    checks.update(shift_checks)
    regular = Path(str(prefix) + "regular_locations.parquet") if prefix is not None else None
    checks["regular_locations_available"] = regular is not None and regular.is_file()
    if checks["regular_locations_available"]:
        roles = pd.read_parquet(regular, columns=["person_id", "work_resolution", "work_fixed"])
        present = people.day_absence_state.eq("present") & people.commute_day_state.isna()
        resolution = people.person_id.map(roles.set_index("person_id", verify_integrity=True).work_resolution)
        checks["regular_resolution"] = _breakdown(
            present, resolution.astype("string").fillna("unavailable"), household)
    universe = reference._mid_universe(source)
    known = universe.loc[reference._person_state(universe).ne("missing") & universe.distance_class.notna()]
    bins = known.set_index("source_person_id").distance_class
    people["distance_bin"] = people.hts_id.map(bins)
    people["mechanism_eligible"] = people.distance_bin.notna()
    people["replacement_executed"] = people.person_id.isin(states.loc[states.donor_id.notna(), "person_id"])
    # #792 uses the assigned day distance wherever a workplace exists. Only the
    # comparison cohort pools the >200 km tail into the last measured class.
    assigned = state_stage["states"].set_index("person_id").assigned_distance_class
    has_assignment = people.commute_day_state.notna()
    people.loc[has_assignment, "distance_bin"] = people.loc[has_assignment, "person_id"].map(assigned)
    all_people = pd.Series(True, index=people.index)
    checks.update(_counts(all_people, {"strict_source": people.mechanism_eligible}, people.hts_id.map(by_source)))
    checks.update(_counts(has_assignment, {"replaced_employed": people.replacement_executed}, household))
    # Totals across all residents must also protect the non-employed remainder.
    assigned_household = states.person_id.map(residents.set_index("person_id").hts_id).map(by_source)
    assigned_household = states.donor_id.map(by_donor).fillna(assigned_household)
    all_states = pd.Series(True, index=states.index)
    employed = states.person_id.isin(people.person_id)
    replaced = states.donor_id.notna()
    checks.update(_counts(all_states, {"all_resident_states": all_states}, assigned_household,
                          [(employed, all_states)]))
    checks.update(_counts(all_states, {"replaced_all_residents": replaced}, assigned_household,
                          [(employed, replaced)]))
    immobile_mask = immobile.astype(bool).reindex(states.index, fill_value=False)
    checks.update(_counts(replaced, {"immobile_replacements": immobile_mask}, assigned_household))
    srv = data / "braunschweig" / "srv" / "srv2023_work_participation_by_kreis.csv"
    files = [mapping_path, people_path, raw / "MiD2023_Wege.csv", vg, cache / "pipeline.json"]
    if exported is not None:
        files.append(exported)
    provenance = {
        "run": run_root.name, "revision": run["setup"]["repositories"]["eqasim-bs"]["commit"],
        "resident_source": "stage_cache" if resident_stages else "persons_export",
        "shift_home_targets": shift_targets,
        "seed": pop["random_seed"], "school_age_control": pop.get(POPSIM + "school_age_kreis_control", "absent"),
        "stages": stages, "input_sha256": {file.name: sha256(file) for file in files},
        "archived_srv_weight": srv_variant(srv), "checks": checks,
    }
    if own_work_by_status:
        provenance["own_work_seed_excludes_rbw"] = exclude_rbw_seed
        provenance["own_work_control"] = pop.get(OWN_WORK_CONTROL)
    return dict(people=people, states=states.loc[states.person_id.isin(people.person_id)], absence=absence, original=source,
                replacements=replacements, visits=day, final_visits=visits, provenance=provenance, **own_work)
