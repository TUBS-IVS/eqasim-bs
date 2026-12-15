"""Audit trusted completed resident archives without modifying a simulation.

Use --prepare-srv with --srv-raw to prepare the regional reference where the
survey is licensed. On the archive host use --srv-reference or --srv-raw.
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

from braunschweig.analysis.synthesis.home_office_archive import read_archive, sha256
from braunschweig.analysis.synthesis.home_office_audit import classify_days, resolve_sources
from braunschweig.analysis.synthesis.home_office_references import read_mid_reference, read_srv_reference

DATA = ROOT / "eqasim-data/data/braunschweig"
MID = DATA / "mid/mid2023_regional_home_office.csv"
FACTORS = DATA / "srv/srv2023_school_weight_factors.csv"
OUTPUTS = ("coverage", "survey_comparison", "conflicts", "behaviour")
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
    return {"factor_sha256_lf": _factor_digest(factors), "input_sha256": srv.attrs["input_sha256"],
            "municipalities": srv.attrs["covered_municipalities"], "rows": frame.to_dict("records")}


def checked_reference(package, factors):
    if package["factor_sha256_lf"] != _factor_digest(factors):
        raise ValueError("The SrV factor file changed. Rebuild the regional reference.")
    hashes = package["input_sha256"]
    if not hashes or not set(hashes).issubset({"persons", "trips", "households", "school_weight_factors"}) or any(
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


def write_report(folder: Path, tables, provenance):
    if set(tables) != set(OUTPUTS):
        raise ValueError("Incomplete home-office audit")
    for frame in tables.values():
        if any(re.search(r"(^|_)(id|hhnr|pnr)$", key, re.I) for key in frame.columns if key != "table_id"):
            raise ValueError("Report contains an identifier")
    metadata = json.dumps(provenance, indent=2, allow_nan=False, sort_keys=True)
    folder.mkdir(exist_ok=True, parents=True)
    for name in OUTPUTS:
        tables[name].to_csv(folder / f"{name}.csv", index=False)
    (folder / "provenance.json").write_text(metadata + "\n", encoding="utf-8")


def audit_run(run_root, output, references, package, *, resident_stages=False):
    from braunschweig.analysis.synthesis.home_office_report import summarise_days

    print(f"{run_root.name}: reading trusted archive", flush=True)
    data = read_archive(run_root, resident_stages=resident_stages)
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
    parser.add_argument("--prepare-srv", action="store_true", help="Write only the regional reference JSON")
    args = parser.parse_args(argv)
    if args.prepare_srv and (not args.srv_raw or args.run_root or args.resident_stages):
        parser.error("--prepare-srv requires --srv-raw and no --run-root")
    if not args.prepare_srv and not args.run_root:
        parser.error("Provide at least one --run-root")
    package = None
    if args.srv_raw:
        package = regional_reference(read_srv_reference(args.srv_raw, FACTORS), FACTORS)
    elif args.srv_reference:
        package = json.loads(args.srv_reference.read_text(encoding="utf-8"))
    srv = checked_reference(package, FACTORS) if package is not None else pd.DataFrame()
    if args.prepare_srv:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(json.dumps(package, allow_nan=False) + "\n", encoding="utf-8")
        return
    references = {"mid": read_mid_reference(MID), "srv": srv}
    for path in args.run_root:
        audit_run(path.resolve(), args.output / path.resolve().name, references, package,
                  resident_stages=args.resident_stages)


if __name__ == "__main__":
    main()
