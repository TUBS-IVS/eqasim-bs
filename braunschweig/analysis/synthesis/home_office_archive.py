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
from braunschweig.calibration import commute_day_state_reference as reference
from braunschweig.popsim.mid.csv_format import detect_csv_separator
from braunschweig.popsim.trips import rbw_leg_mask, require_own_workplace_marker
from scripts.extract_commute_day_diagnostics import resolve_stage_hash

POPSIM = "braunschweig.population.popsim."
COMMUTE = "braunschweig.synthesis.commute_day."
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


def _raw_flags(folder, answers):
    legs = _read_mid(folder / "MiD2023_Wege.csv", KEY + ["W_ZWECK", "W_RBW"])
    direct = legs.loc[~rbw_leg_mask(legs) & legs.W_ZWECK.isin([1, 2])]
    indexed = pd.MultiIndex.from_frame(answers[KEY])
    for code, field in ((1, "raw_own"), (2, "raw_business")):
        answers[field] = indexed.isin(pd.MultiIndex.from_frame(direct.loc[direct.W_ZWECK.eq(code), KEY]))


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


def _compare_source_trips(people, source, before, day, final):
    """Trace a work leg missing from initial assignment without guessing why it disappeared."""
    original = source.set_index("source_person_id", verify_integrity=True)
    observed = original.reindex(people.hts_id)
    observed.index = people.index
    blank = people.commute_day_state.isna() & people.day_absence_state.eq("present")
    direct = blank & (observed.raw_own | observed.raw_business)
    usual = direct & observed.P_STARB1.eq(1) & observed.starb2.eq(2)
    # First divergence is observable, the underlying reason may still be unknown.
    repaired = people.chain_source_id.ne(people.hts_id)
    reason = np.select(
        [before.broad_work_arrival | before.work_in_progress, repaired, ~before.any_travel, before.any_travel],
        ["candidate_conflict", "chain_repair", "no_built_trip", "built_without_work"],
        default="unresolved")
    counts = pd.Series(reason, index=people.index)[direct].value_counts()
    return {
        "present_blank": int(blank.sum()),
        "repaired_diaries": int(repaired.sum()),
        "repaired_among_present_blanks": int((blank & repaired).sum()),
        "blank_source_work_or_business": int(direct.sum()),
        "usual_among_discrepancies": int(usual.sum()),
        "own_among_usual_discrepancies": int((usual & observed.raw_own).sum()),
        "first_divergence": {key: int(count) for key, count in counts.items()},
        "unknown_work_answer_codes": {
            str(code): int((blank & observed.P_STARB1.eq(code)).sum()) for code in (202, 206, 407, 9)},
        "own_arrival_before_day": int(before.own_arrival.sum()),
        "own_arrival_after_day": int(day.own_arrival.sum()),
        "own_arrival_after_portal": int(final.own_arrival.sum()),
        "own_arrival_changed_by_portal": int((day.own_arrival != final.own_arrival).sum()),
    }


def _load_stage(cache, key, meta):
    path = cache / (key + ".p")
    if sha256(path) != meta[key]["output_hash"]["pickle"]:
        raise ValueError(f"{key} cache checksum disagrees with pipeline.json")
    return pd.read_pickle(path)


def read_archive(run_root: Path) -> dict:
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

    pop = meta[stage("braunschweig.popsim.stage")]["config"]
    output = meta[stage(COMMUTE + "output_day")]["config"]
    pool_stage = COMMUTE + "home_office_donors_stage"
    raw = checkout / meta[stage(pool_stage)]["config"][POPSIM + "mid_dir"]
    mapping_path = checkout / pop[POPSIM + "work_dir"] / "pseudonym_map.csv"
    data = checkout / pop["data_path"]
    prefix = checkout / output["output_path"] / output["output_prefix"]
    exported = Path(str(prefix) + "persons.csv")
    if any(".." in path.parts or not path.is_relative_to(checkout)
           for path in (exported, raw, mapping_path, data)):
        raise ValueError("Archive inputs must use the selected run checkout")
    people = pd.read_csv(exported, sep=";", low_memory=False,
                         usecols=["person_id", "household_id", "age", "employed", "hts_id",
                                  "commute_day_state", "day_absence_state"])
    candidates = load("synthesis.population.spatial.primary.candidates")["persons"]
    assigned = people.person_id.isin(candidates.loc[candidates.has_work_trip, "person_id"])
    if not assigned.equals(people.commute_day_state.notna()):
        raise ValueError("Primary work-trip candidates disagree with the exported commute field")
    residents = people
    people = residents.loc[residents.employed].reset_index(drop=True)
    absence = load("braunschweig.synthesis.day_absence.absence_stage")["absence"]
    absence = absence.loc[absence.person_id.isin(people.person_id), ["person_id", "day_absence_state"]]
    state_stage = load(COMMUTE + "state_stage")
    stats = meta[stage(COMMUTE + "trips_day_stage")]["info"]["commute_day_trips_diagnostics"]["diagnostics"]
    states = executed_states(residents, state_stage["states"], stats)

    people_path = raw / "MiD2023_Personen.csv"
    answers = _read_mid(people_path, KEY + ANSWERS + ["bildung1", "HP_ID", "P_ARB_ENTF", "arbwo"])
    mapping = pd.read_csv(mapping_path, usecols=["source_person_id", *KEY])
    attrs = load("braunschweig.popsim.enriched_adapter")
    cols = ["person_id", "hts_id", "age", "household_id", "bildung1", "attribute_source_H_ID",
            "attribute_source_P_ID", "source_H_ID", "source_P_ID"]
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
    _raw_flags(raw, answers)
    source = mapping.merge(answers, on=KEY, how="left", validate="1:1")
    if source.HP_ID.isna().any():
        raise ValueError("Unresolved original diary in population map")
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
    before = trip_flags(trips, people.person_id)
    del trips
    day = trip_flags(load(COMMUTE + "trips_day_stage"), people.person_id)
    visits = trip_flags(load("braunschweig.synthesis.portal_trips.trips_final"), people.person_id)
    checks = _compare_source_trips(people, source, before, day, visits)
    regular = Path(str(prefix) + "regular_locations.parquet")
    checks["regular_locations_available"] = regular.is_file()
    if regular.is_file():
        roles = pd.read_parquet(regular, columns=["person_id", "work_resolution", "work_fixed"])
        present = people.day_absence_state.eq("present") & people.commute_day_state.isna()
        residual = roles.loc[roles.person_id.isin(people.loc[present, "person_id"])]
        checks["regular_resolution"] = {str(k): int(n) for k, n in
                                        residual.work_resolution.value_counts(dropna=False).items()}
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
    checks.update(employed=len(people), all_resident_states=len(states), assigned=int(people.commute_day_state.notna().sum()), blank=int(people.commute_day_state.isna().sum()),
                  resolved_home=int(people.kreis.notna().sum()), replaced_all_residents=len(used), replaced_employed=int(people.replacement_executed.sum()),
                  immobile_replacements=int(immobile.sum()), strict_source=int(people.mechanism_eligible.sum()))
    srv = data / "braunschweig" / "srv" / "srv2023_work_participation_by_kreis.csv"
    files = [mapping_path, people_path, raw / "MiD2023_Wege.csv", vg, exported, cache / "pipeline.json"]
    provenance = {
        "run": run_root.name, "revision": run["setup"]["repositories"]["eqasim-bs"]["commit"],
        "seed": pop["random_seed"], "school_age_control": pop.get(POPSIM + "school_age_kreis_control", "absent"),
        "stages": stages, "input_sha256": {file.name: sha256(file) for file in files},
        "archived_srv_weight": srv_variant(srv), "checks": checks,
    }
    return dict(people=people, states=states.loc[states.person_id.isin(people.person_id)], absence=absence, original=source,
                replacements=replacements, visits=day, final_visits=visits, provenance=provenance)
