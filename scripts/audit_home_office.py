"""Audit trusted completed resident archives without modifying a simulation.

Use --prepare-srv with --srv-raw to prepare the regional reference where the
survey is licensed. On the archive host use --srv-reference or --srv-raw.
Add --own-work-by-status to preparation and to the audit for status comparisons
before and after the day rules and the legacy #809 sample. Audit one archive or supply an OFF/ON pair in
that order with distinct output directory names.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(ROOT))

from braunschweig.analysis.synthesis.home_office_archive import archived_own_work_control, read_archive, sha256
from braunschweig.analysis.synthesis.home_office_audit import classify_days, resolve_sources
from braunschweig.analysis.synthesis.home_office_references import read_mid_reference, read_srv_reference
from scripts.extract_commute_day_diagnostics import ExtractionError

DATA = ROOT / "eqasim-data/data/braunschweig"
MID = DATA / "mid/mid2023_regional_home_office.csv"
FACTORS = DATA / "srv/srv2023_school_weight_factors.csv"
OUTPUTS = ("coverage", "survey_comparison", "conflicts", "behaviour")
OWN_WORK_DISCLOSURE_VERSION = 3
SRV_SOURCES = {"persons", "trips", "households", "school_weight_factors"}
FIELDS = ["weight_variant", "geography", "age_band", "school_class", "measure", "n_persons",
          "n_households", "kish_persons", "weighted_base", "share"]


def _factor_digest(path):
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def regional_reference(srv, factors):
    """Keep only the regional estimates used by this comparison, never respondent rows."""
    keep = (srv.geography.eq("zgb") & srv.n_households.ge(10)
            & (srv.school_class.isin(["with", "without"])
               | (srv.school_class.eq("all") & srv.age_band.eq("all"))))
    frame = srv.loc[keep, FIELDS]
    package = {"factor_sha256_lf": _factor_digest(factors), "input_sha256": srv.attrs["input_sha256"],
               "municipalities": srv.attrs["covered_municipalities"], "rows": frame.to_dict("records")}
    if "own_work_by_status" in srv.attrs:
        own = srv.attrs["own_work_by_status"].astype(object)
        package["own_work_by_status"] = own.where(own.notna(), None).to_dict("records")
        package["own_work_disclosure_version"] = OWN_WORK_DISCLOSURE_VERSION
        for field in ("unknown_codes", "apprentice_education"):
            if field in own.attrs:
                package[field] = own.attrs[field]
    return package


def checked_reference(package, factors):
    if package["factor_sha256_lf"] != _factor_digest(factors):
        raise ValueError("The SrV factor file changed. Rebuild the regional reference.")
    hashes = package["input_sha256"]
    if not hashes or not set(hashes).issubset(SRV_SOURCES) or any(
            not re.fullmatch(r"[a-f0-9]{64}", digest) for digest in hashes.values()):
        raise ValueError("Expected SrV source hashes as provenance")
    if not package["municipalities"] or any(
            not re.fullmatch(r"[0-9]{8}", ags) for ags in package["municipalities"]):
        raise ValueError("Invalid SrV municipality coverage")
    frame = pd.DataFrame(package["rows"])
    if set(frame.columns) != set(FIELDS) or not frame.geography.eq("zgb").all():
        raise ValueError("Expected regional SrV aggregates only")
    sample = frame.groupby(["age_band", "school_class"])[["n_persons", "n_households"]]
    if sample.nunique().ne(1).any().any() or (frame.n_persons < frame.n_households).any():
        raise ValueError("SrV estimates must have the same respondent and household counts")
    groups = frame.groupby(["weight_variant", "age_band", "school_class"])
    expected = {"full_home", "own_trip", "neither"}
    if (frame.duplicated(FIELDS[:5]).any() or not frame.share.between(0, 1).all()
            or not frame.n_households.ge(10).all()
            or not groups.measure.apply(lambda x: set(x) == expected).all()
            or not groups.share.sum().sub(1).abs().lt(1e-8).all()):
        raise ValueError("Invalid SrV reporting-day partition")
    variants = frame.groupby(["age_band", "school_class", "measure"]).weight_variant
    if not variants.apply(lambda x: set(x) == {"plain", "school_corrected"}).all():
        raise ValueError("Require both SrV weight variants on the same groups")
    return frame


def checked_own_work_reference(package, *, require_available=False):
    from braunschweig.analysis.synthesis.home_office_own_work import (
        LEGACY, POOLED_PRE_DAY_STATUSES, REFERENCE_FIELDS, STATUSES, STATUS_14PLUS, STATUS_14PLUS_DAY, WEIGHTS,
    )

    if package.get("own_work_disclosure_version") != OWN_WORK_DISCLOSURE_VERSION:
        raise ValueError("Rebuild the SrV reference with --prepare-srv --own-work-by-status")
    if set(package.get("input_sha256", {})) != SRV_SOURCES:
        raise ValueError("Incomplete SrV source provenance. Rebuild the protected reference.")
    data = pd.DataFrame(package.get("own_work_by_status"))
    keys = ["population", "status", "weight_variant"]
    if (set(data.columns) != set(REFERENCE_FIELDS) or data.duplicated(keys).any()
            or not data.population.isin([STATUS_14PLUS, STATUS_14PLUS_DAY, LEGACY]).all()
            or not data.status.isin(["employed", *STATUSES.values(), "other_employed"]).all()
            or (data.population.eq(LEGACY) & data.status.eq("apprentice")).any()):
        raise ValueError("Invalid SrV own-workplace aggregate schema")
    for column in ("n_persons", "own_share", "business_only_share"):
        data[column] = pd.to_numeric(data[column], errors="raise")
    available = data.reference_state.eq("available")
    suppressed = data.reference_state.eq("suppressed")
    empty = data.reference_state.eq("zero_sample")
    pooled = data.population.eq(STATUS_14PLUS) & data.status.isin(POOLED_PRE_DAY_STATUSES)
    if not suppressed[pooled].all():
        raise ValueError("Individual pre-day rates in the SrV pool must be suppressed. Rebuild the reference.")
    samples = data.n_persons
    if (not (available | suppressed | empty).all() or not data.own_share[available].between(0, 1).all()
            or not data.business_only_share.dropna().between(0, 1).all()
            or ((data.own_share + data.business_only_share).dropna() > 1 + 1e-12).any()
            or data.loc[~available, ["own_share", "business_only_share"]].notna().any().any()
            or not (samples[available].ge(10) & samples[available].mod(1).eq(0)).all()
            or samples[suppressed].notna().any()
            or not (samples[empty].ge(0) & samples[empty].mod(1).eq(0)).all()):
        raise ValueError("Invalid SrV own-workplace rates or sample support")
    groups = data.groupby(keys[:2])
    if (not groups.weight_variant.apply(lambda values: set(values) == set(WEIGHTS)).all()
            or groups.n_persons.nunique(dropna=False).gt(1).any()
            or groups.reference_state.nunique().gt(1).any()):
        raise ValueError("SrV own-workplace weight variants must use the same sample")
    expected = {(pop, status) for pop in (STATUS_14PLUS, STATUS_14PLUS_DAY, LEGACY)
                for status in ("employed", *STATUSES.values()) if (pop, status) != (LEGACY, "apprentice")}
    # Each key has both weights and a common state. The two pooled pre-day
    # details remain suppressed. Historical #809 details may also be protected.
    primary = {(STATUS_14PLUS, name) for name in ("employed", "full_time", "part_time")}
    primary.update((STATUS_14PLUS_DAY, name) for name in ("employed", *STATUSES.values()))
    if not expected.issubset(groups.groups) or (
            require_available and not primary.issubset(data.loc[available, keys[:2]].itertuples(index=False, name=None))):
        raise ValueError("Require complete primary SrV groups under both weights. Rebuild the protected reference.")
    counts = data.loc[data.population.eq(STATUS_14PLUS_DAY)].pivot(
        index="weight_variant", columns="status", values="n_persons")
    # Suppressed counts are unknown. Only complete partitions can be summed.
    complete = counts.dropna(subset=["employed", *STATUSES.values()])
    if complete[list(STATUSES.values())].sum(axis=1).ne(complete.employed).any():
        raise ValueError("The four SrV day denominators must sum to the employed total. Rebuild the reference.")
    return data


def write_report(folder: Path, tables, provenance):
    names = [*OUTPUTS]
    if "own_work_by_status" in tables:
        names.append("own_work_by_status")
    if set(tables) != set(names):
        raise ValueError("Incomplete home-office audit")
    for frame in tables.values():
        if any(re.search(r"(^|_)(id|hhnr|pnr)$", key, re.I) for key in frame.columns if key != "table_id"):
            raise ValueError("Report contains an identifier")
    metadata = json.dumps(provenance, indent=2, allow_nan=False, sort_keys=True)
    folder.mkdir(exist_ok=True, parents=True)
    for name in names:
        tables[name].to_csv(folder / f"{name}.csv", index=False)
    (folder / "provenance.json").write_text(metadata + "\n", encoding="utf-8")


def audit_run(run_root, output, references, package, *, resident_stages=False, own_work_by_status=False):
    from braunschweig.analysis.synthesis.home_office_report import summarise_days

    print(f"{run_root.name}: reading trusted archive", flush=True)
    data = read_archive(run_root, resident_stages=resident_stages, own_work_by_status=own_work_by_status)
    own_work = data.pop("own_work", None)
    provenance = data.pop("provenance")
    visits = data.pop("visits")
    final = data.pop("final_visits")
    sources = resolve_sources(**data)
    del data
    # Compare complete journeys with reported work trips. Portal substitution
    # represents a modelling boundary, not a disappearance of the workplace visit.
    days = classify_days(sources, visits)
    del sources
    days["in_area_own_arrival"] = days.person_id.map(final.set_index("person_id").own_arrival)
    travelled = days.person_id.map(visits.set_index("person_id").any_travel)
    days["travel_on_full_home_day"] = days.srv_class.eq("full_home") & travelled
    if package is not None:
        coverage = set(package["municipalities"])
        days["srv_municipality"] = days.home_ags.isin(coverage)
        provenance.update(srv_input_sha256=package["input_sha256"], srv_factor_sha256_lf=package["factor_sha256_lf"],
                          n_survey_municipalities=len(coverage),
                          n_matched_municipalities=len(coverage.intersection(days.home_ags)))
    else:
        provenance["srv_reference"] = "unavailable"
    modules = sorted((ROOT / "braunschweig/analysis/synthesis").glob("home_office_*.py"))
    provenance["audit_sha256"] = {p.name: sha256(p) for p in [Path(__file__), *modules]}
    provenance.update(mid_sha256=sha256(MID), geography="Residence, represented SrV municipalities and district proxy",
                      calendar="MiD Mon-Fri and Tue-Thu, SrV original Tue-Thu",
                      survey_journeys="Complete day before portal substitution. In-area visits shown separately.",
                      decision="measurement_only")
    print(f"{run_root.name}: aggregating {len(days)} employed residents", flush=True)
    tables = summarise_days(days, references)
    if own_work_by_status:
        from braunschweig.analysis.synthesis.home_office_own_work import (
            CORE, DAY, STATUS_14PLUS, model_apprentice_education, summarise_own_work,
        )

        own_reference = references["own_work"]
        provenance["own_work_by_status"] = {
            "disclosure_version": OWN_WORK_DISCLOSURE_VERSION,
            "reference": "paired_survey_weights",
            "primary_weight": "school_corrected", "sensitivity_weight": "plain",
            "seed_diary": "Original plan-source trips using the run's regular business trip exclusion",
            "after_general_absence": "Pre-day flags cleared for general absences",
            "after_long_distance_absence": "General absences plus the commute state absent",
            "diary_change": "Observed arrivals on complete trips_day_stage journeys",
            "portal": "Observed arrivals in trips_final excluding artificial portal and closure legs",
        }
        tables["own_work_by_status"] = summarise_own_work(
            **own_work, municipalities=package["municipalities"], references=own_reference)
        rows = tables["own_work_by_status"]
        apprentice = rows.loc[rows.scope.eq(CORE) & rows.population.eq(STATUS_14PLUS)
                              & rows.stage.eq(DAY) & rows.status.eq("apprentice")]
        provenance["own_work_by_status"]["apprentice_education"] = model_apprentice_education(
            own_work["people"], own_work["day"], package["municipalities"],
            release_classes=apprentice.model_state.eq("available").all())
    write_report(output, tables, provenance)
    print(f"{run_root.name}: wrote {len(tables)} aggregate tables", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run-root", action="append", type=Path, help="Trusted run directory containing cache/")
    parser.add_argument("--output", type=Path, required=True)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--srv-raw", type=Path)
    inputs.add_argument("--srv-reference", type=Path)
    parser.add_argument("--resident-stages", action="store_true",
                        help="Use complete resident stages for a replay ending at trips_final, without persons.csv")
    parser.add_argument("--own-work-by-status", action="store_true",
                        help="Measure work arrivals on fixed resident cohorts by employment status")
    parser.add_argument("--prepare-srv", action="store_true", help="Write only the regional reference JSON")
    args = parser.parse_args(argv)
    if args.prepare_srv and (not args.srv_raw or args.run_root or args.resident_stages):
        parser.error("--prepare-srv requires --srv-raw and no --run-root")
    if not args.prepare_srv and not args.run_root:
        parser.error("Provide at least one --run-root")
    if args.own_work_by_status and not (args.srv_raw or args.srv_reference):
        parser.error("--own-work-by-status requires --srv-raw or --srv-reference for municipality coverage")
    paths = [path.resolve() for path in (args.run_root or [])]
    outputs = [args.output / path.name for path in paths]
    own_pair = args.own_work_by_status and len(paths) > 1
    if own_pair:
        if len(paths) != 2 or outputs[0].resolve() == outputs[1].resolve():
            parser.error("--own-work-by-status requires two archives with distinct output names for a pair")
        try:
            states = [archived_own_work_control(path) for path in paths]
        except (OSError, ValueError, KeyError, ExtractionError) as error:
            parser.error(f"Cannot verify the archived own-workplace control: {error}")
        if states != ["off", "on"]:
            parser.error("--own-work-by-status requires archived PopulationSim flags in OFF, ON order")
    package = None
    if args.srv_raw:
        package = regional_reference(
            read_srv_reference(args.srv_raw, FACTORS, own_work_by_status=args.own_work_by_status), FACTORS)
    elif args.srv_reference:
        package = json.loads(args.srv_reference.read_text(encoding="utf-8"))
    srv = checked_reference(package, FACTORS) if package is not None else pd.DataFrame()
    if args.prepare_srv:
        if args.own_work_by_status:
            checked_own_work_reference(package)
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(json.dumps(package, allow_nan=False) + "\n", encoding="utf-8")
        return
    references = {"mid": read_mid_reference(MID), "srv": srv}
    if args.own_work_by_status:
        try:
            references["own_work"] = checked_own_work_reference(package, require_available=True)
        except ValueError as error:
            parser.error(str(error))
    for path, output in zip(paths, outputs):
        audit_run(path, output, references, package,
                  resident_stages=args.resident_stages, own_work_by_status=args.own_work_by_status)


if __name__ == "__main__":
    main()
