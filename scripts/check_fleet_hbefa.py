"""Check candidate names against the original hot report or exact keys in four MATSim tables."""

import argparse
import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from braunschweig.emissions import hbefa51, hbefa_tables, table_keys
from braunschweig.emissions.vehicle_types import HbefaKeys
from braunschweig.synthesis.vehicles.hbefa import HBEFA_SIZE_CLASSES, HBEFA_VEHICLE_CATEGORY


def table_errors(paths, keys):
    """Require direct hits, even when the Java legacy rewrite could supply a default."""
    hbefa_tables.inspect_hbefa_tables(paths)
    index = table_keys.read_table_keys(paths)
    table_keys.check_table_keys(index)
    errors = []
    for family in ("warm", "cold"):
        detailed = family + "_detailed"
        rows = index[detailed]["lookups"]
        if not any(k[2] == "average" for k in rows) or not any(k[3] == "average" for k in rows):
            errors.append(f"{detailed} needs average in both SizeClasse and EmConcept for MATSim")
        patterns = table_keys.COLD_PATTERNS
        if family == "warm":
            patterns = sorted({k[4:] for kind in ("warm_average", detailed)
                               for k in index[kind]["lookups"] if k[0] == HBEFA_VEHICLE_CATEGORY})
            if not patterns:
                errors.append("No passenger-car traffic situations")
        for tech, concept in sorted(keys):
            for size in HBEFA_SIZE_CLASSES:
                vehicle = HbefaKeys(HBEFA_VEHICLE_CATEGORY, tech, size, concept)
                for pattern in patterns:
                    level = table_keys.lookup_level(
                        index, family, vehicle, pattern, "tryDetailedThenTechnologyAverageThenAverageTable")
                    if level != "detailed":
                        errors.append(f"{family} {tech} / {size} / {concept} at {pattern} needs {level}")
                        break
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Original conversion report before adding the candidate keys")
    for kind in hbefa_tables.TABLE_KINDS:
        parser.add_argument("--" + kind.replace("_", "-"), type=Path)
    args = parser.parse_args(argv)
    paths = {kind: getattr(args, kind) for kind in hbefa_tables.TABLE_KINDS if getattr(args, kind)}
    if not paths and not args.report:
        parser.error("Supply --report or all four MATSim tables")
    active = {(e.contrib_technology, e.fleet_concept): set(e.hbefa51_subsegments)
              for e in hbefa51.load_crosswalk() if e.hbefa51_subsegments}
    proposed = {}
    with Path(hbefa51.__file__).with_name("hbefa51_fleet_candidates.csv").open(encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            key = row["contrib_technology"], row["fleet_concept"]
            if key in proposed or key in active:
                parser.error(f"Repeated key {key}")
            proposed[key] = set(row["hbefa51_subsegments"].split("|"))
    try:
        if args.report:
            report = json.loads(args.report.read_text(encoding="utf-8-sig"))
            unused = report.get("passenger_car_subsegments_in_no_fleet_key") if isinstance(report, dict) else None
            if not isinstance(unused, list) or not all(isinstance(s, str) for s in unused):
                parser.error("Expected a list of unused passenger-car subsegment names")
            expected = set().union(*proposed.values()) - set().union(*active.values())
            if set(unused) != expected:
                parser.error(f"Missing in original report {sorted(expected - set(unused))}, "
                             f"missing in proposal {sorted(set(unused) - expected)}")
            print(f"Matched {len(expected)} original subsegment names. No factor coverage inferred.")
        if paths:
            keys = active.keys() | proposed.keys()
            errors = table_errors(paths, keys)
            if errors:
                parser.error(f"{len(errors)} table or key failures. First examples\n" + "\n".join(errors[:8]))
            print(f"Exact warm and cold keys for {len(keys)} groups across all sizes in supplied situations.")
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print("Key check only. Verify weights, values, PHEV 6d-TEMP and Java loading separately.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
