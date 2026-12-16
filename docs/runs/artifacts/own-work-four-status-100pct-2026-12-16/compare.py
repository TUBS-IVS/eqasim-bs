"""Compare trusted resident archives from the measured eqasim-bs checkout.

Usage: python -B - OLD_ROOT NEW_RUN REFERENCE REPORT < compare.py
Use '-' for NEW_RUN to verify and measure A/B before the C launch.
Keep REPORT on the trusted host. Stage caches and solve inputs stay read-only.
"""

import argparse
import csv
from functools import lru_cache
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np
import pandas as pd
import yaml

if __name__ == "__main__":
    sys.path.insert(0, str(Path.cwd()))

from braunschweig.analysis.population_validation.control_acceptance import meets_target
from braunschweig.analysis.synthesis import home_office_archive as archive
from braunschweig.analysis.synthesis.home_office_own_work import CORE, DAY, LEGACY, PRE, STATUS_14PLUS, WEIGHTS
from braunschweig.calibration.srv_distance_targets import ZGB_KREISE
from braunschweig.popsim.kreis_attribute_control import _largest_remainder
from scripts import audit_home_office as audit
from scripts.extract_commute_day_diagnostics import ExtractionError
from scripts.isolated_run import EXECUTING


CONTROL = "own_work_by_status"
FIELDS = tuple(f"{CONTROL}_{label}_KREIS" for label in (
    "full_time_own", "part_time_own", "marginal_own", "apprentice_own", "other"))
SIGNATURES = (set(), set(FIELDS[:2] + FIELDS[-1:]), set(FIELDS))
N_BATCHES = 60
N_PARTS = 173
N_SHARED_FIT_CELLS = 536
N_HARD_FIT_CELLS = 320
WORK_DIR = Path("eqasim-data/popsim_work_allfeat_opt")
SEED = "data/seed_persons.csv"
SPEC = "configs/controls.csv"
HOUSEHOLDS = "data/seed_households.csv"
HASH_INPUTS = (SEED, HOUSEHOLDS, SPEC, "configs/settings.yaml", "data/geo_cross_walk.csv",
               *(f"data/control_totals_{g}.csv" for g in ("ZENSUS100m", "ZENSUS1km", "STAAT", "WELT")))
PARTS = "data/control_totals_KREIS.csv"
TARGET = Path("eqasim-data/data/braunschweig/targets/target2026_own_work_by_status_by_kreis.csv")
PORTAL = "braunschweig.synthesis.portal_trips.trips_final"
INITIAL = (archive.POPSIM_STAGE, "braunschweig.popsim.trips_stage", "braunschweig.synthesis.locations.home_cell")
NETWORK = "matsim.scenario.supply.processed"
# Introduced between the pinned historical solve and combined replay, downstream of PopulationSim.
REPLAY_ADDITIONS = {"commute_day_home_habits_warn_share", "commute_day_home_habits_outside_warn_share",
                    "kita_estimated_limits", "kita_day_slope_factor"}
SOLVE_REV = "0ef7cf6942c15ffba82143c9753200f747d577fd"
DAY_REV = "82fa43f4e73fe6e89f972989ec7f3124e5acdbec"
JAVA_REV = "c158eb0cfcfe78aa7c567f9f7210c30e89a4acee"
LEGACY_REFERENCE_HASH = "a9972c507b5c6765ead81359902eb8dfbcfb768a2f5cfb04ac19b58b80688c61"
HISTORICAL = {"A": {"employed": (137280, 225819), "part_time": (32210, 51156)},
              "B": {"employed": (138691, 226147), "part_time": (34401, 51532)}}
DAY_REFERENCE = "employment_status_14plus_day"
STATUSES = ("employed", "full_time", "part_time", "marginal", "apprentice")
OUTCOME_KEYS = ["population", "stage", "status", "weight_variant"]
OUTCOME_FIELDS = ["denominator", "own", "own_share", "model_state"]
REFERENCE_FIELDS = ["reference_denominator", "own_reference_share", "reference_state"]


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def own_fields(columns):
    return {field for field in columns if field.startswith(f"{CONTROL}_")}


def same_frame(a, b, message):
    require(a.equals(b), message)


def pipeline(root):
    return read_json(root / "cache/pipeline.json")


def stage(meta, name):
    return meta[archive.resolve_stage_hash(meta, name, None)]


def work_dir(root):
    return root / "eqasim-bs" / stage(pipeline(root), INITIAL[0])["config"][archive.POPSIM + "work_dir"]


def seed_digests(path, expected, arm):
    digest = hashlib.sha256()
    labels = {field.removeprefix(f"{CONTROL}_").removesuffix("_KREIS") for field in expected}
    # Hash one collapsed label per CSV row in the same order as the common seed values.
    assignments = hashlib.sha256()
    collapsed = {label: ("other" if label in {"marginal_own", "apprentice_own"} else label).encode("ascii") + b"\n"
                 for label in labels}
    with path.open(encoding="utf-8", newline="") as stream:
        rows = csv.reader(stream, strict=True)
        header = next(rows, [])
        require(len(header) == len(set(header)) and {"H_ID", "P_ID"}.issubset(header)
                and (CONTROL in header) == bool(expected), f"Arm {arm}: unexpected person seed columns")
        own = header.index(CONTROL) if expected else None
        width = len(header)
        if own is not None:
            header.pop(own)
        digest.update((json.dumps(header) + "\n").encode("utf-8"))
        for row in rows:
            require(len(row) == width, f"Arm {arm}: malformed person seed row {rows.line_num}")
            if own is not None:
                label = row.pop(own)
                require(label in collapsed, f"Arm {arm}: unexpected seed label at row {rows.line_num}")
                assignments.update(collapsed[label])
            digest.update((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8"))
    return digest.hexdigest(), assignments.hexdigest()


def read_solve(quality, arm):
    root = quality.parent
    work = work_dir(root) if (root / "cache/pipeline.json").exists() else root / "eqasim-bs" / WORK_DIR
    batches = sorted(p for p in work.glob("batch_*") if p.is_dir())
    require([b.name for b in batches] == [f"batch_{i:03d}" for i in range(N_BATCHES)],
            f"Arm {arm}: expected {N_BATCHES} ordered solve batches")
    hashes = pd.read_csv(quality / "inputs.csv", dtype=str)
    require(set(hashes) == set(HASH_INPUTS) and len(hashes) == N_BATCHES
            and hashes.apply(lambda col: col.str.fullmatch(r"[a-f0-9]{64}").fillna(False).all()).all(),
            f"Arm {arm}: incomplete input digests")
    require(hashes[[SEED, HOUSEHOLDS, SPEC]].nunique().eq(1).all(),
            f"Arm {arm}: batch 000 no longer represents every seed and control definition")
    for name in (SEED, HOUSEHOLDS):
        require(archive.sha256(batches[0] / name) == hashes[name].iloc[0],
                f"Arm {arm}: retained batch 000 {name} differs from its audit digest")

    controls = pd.read_csv(quality / "controls.csv")
    expected = SIGNATURES["ABC".index(arm)]
    label = {"A": "zero", "B": "three", "C": "five"}[arm]
    require(controls.control_field.is_unique and own_fields(controls.control_field) == expected,
            f"Arm {arm}: expected the exact {label}-field own-workplace signature")
    kreis_fields = controls.loc[controls.geography.eq("KREIS"), "control_field"].tolist()
    parts = []
    for batch, digest in zip(batches, hashes[SPEC]):
        require(archive.sha256(batch / SPEC) == digest, f"Arm {arm}: {batch.name} control definitions changed")
        actual = pd.read_csv(batch / SPEC, comment="#")
        same_frame(controls, actual, f"Arm {arm}: {batch.name} control definitions differ from quality evidence")
        values = pd.read_csv(batch / PARTS, dtype={"KREIS": str}, float_precision="round_trip")
        require(own_fields(values) == expected and set(kreis_fields).issubset(values),
                f"Arm {arm}: {batch.name} lacks the expected {label}-field targets")
        require(values.KREIS.is_unique, f"Arm {arm}: duplicate district within {batch.name}")
        parts.append(values[["KREIS", *kreis_fields]])
    parts = pd.concat(parts, keys=[batch.name for batch in batches])
    audited = pd.read_csv(quality / "parts_targets.csv", dtype={"KREIS": str}, float_precision="round_trip")
    # audit.py first parsed the solve CSV with pandas' default float parser, then wrote it again.
    try:
        pd.testing.assert_frame_equal(parts.reset_index(drop=True), audited, rtol=0, atol=1e-8)
    except AssertionError as error:
        raise ValueError(f"Arm {arm}: actual solve targets differ from the audited parts") from error
    require(len(parts) == N_PARTS and set(parts.KREIS) == set(ZGB_KREISE)
            and np.isfinite(parts[kreis_fields]).all().all(), f"Arm {arm}: incomplete district targets")
    seed, assignments = seed_digests(batches[0] / SEED, expected, arm)
    return hashes, controls, parts, seed, assignments


def verify_arms(a, b, c=None):
    """Verify the protected quality directories against the actual solve files."""
    baseline = read_solve(a, "A")
    previous = read_solve(b, "B")
    hashes, controls, parts, seed, _ = baseline
    runs = [("B", previous)]
    current = read_solve(c, "C") if c is not None else None
    if current is not None:
        runs.append(("C", current))
    for arm, (new_hashes, new_controls, new_parts, new_seed, _) in runs:
        same_frame(hashes.drop(columns=[SEED, SPEC]), new_hashes[hashes.columns].drop(columns=[SEED, SPEC]),
                   f"Arm {arm}: shared household, geography, settings or grid inputs differ")
        same_frame(controls, new_controls.loc[~new_controls.control_field.isin(own_fields(new_controls.control_field))]
                   .reset_index(drop=True), f"Arm {arm}: shared control definitions differ")
        same_frame(parts, new_parts.drop(columns=sorted(own_fields(new_parts))),
                   f"Arm {arm}: shared district-part targets differ")
        require(seed == new_seed, f"Arm {arm}: shared person seed values differ")
    if current is not None:
        require(previous[-1] == current[-1], "B/C: existing own-workplace seed assignments changed")
        verify_partition(b, c, previous[2], current[2])


def verify_partition(b, c, old_parts, new_parts):
    old_fields = [*FIELDS[:2], FIELDS[-1]]
    new_fields = list(FIELDS)
    sources = []
    for folder, fields in ((b, old_fields), (c, new_fields)):
        labels = [field.removeprefix(f"{CONTROL}_").removesuffix("_KREIS") for field in fields]
        table = pd.read_csv(folder.parent / "eqasim-bs" / TARGET, comment="#", dtype={"ars5": str})
        shares = table.set_index("ars5", verify_integrity=True).loc[list(ZGB_KREISE), labels]
        require(np.isfinite(shares).all().all() and shares.ge(0).all().all()
                and np.allclose(shares.sum(axis=1), 1, rtol=0, atol=3e-10), "Invalid source own-workplace shares")
        sources.append(shares.set_axis(fields, axis=1))
    old_source, new_source = sources
    require(np.allclose(old_source[list(FIELDS[:2])], new_source[list(FIELDS[:2])], rtol=0, atol=1e-10),
            "B/C: full-time or part-time source target changed before rounding")
    require(np.allclose(old_source[FIELDS[-1]], new_source[list(FIELDS[2:])].sum(axis=1), rtol=0, atol=3e-10),
            "B/C: old source residual differs from marginal + apprentice + new residual before rounding")

    old_total = old_parts[old_fields].sum(axis=1)
    new_total = new_parts[new_fields].sum(axis=1)
    district = old_parts.KREIS
    counts = old_total.groupby(district).sum()
    require(np.allclose(old_total, new_total, rtol=0, atol=1e-8)
            and counts.gt(0).all() and np.allclose(counts, counts.round(), atol=1e-8, rtol=0),
            "B/C: rounded population partition including its residual changed")
    part_share = old_total / district.map(counts)

    def rounded_parts(source):
        rounded = {kreis: _largest_remainder(shares / shares.sum(), round(counts[kreis]))
                   for kreis, shares in zip(source.index, source.to_numpy())}
        return np.stack(district.map(rounded)) * part_share.to_numpy()[:, None]

    old_rounded, new_rounded = rounded_parts(old_source), rounded_parts(new_source)
    # Both treatments follow the same broad-work reconciliation per part. Infer its
    # multiplier from B's first cell and verify the rest of B and all own cells of C.
    require((old_rounded[:, 0][part_share.gt(0)] > 0).all(), "B/C: no full-time anchor for rounding verification")
    scale = np.divide(old_parts[FIELDS[0]].to_numpy(), old_rounded[:, 0], out=np.zeros(len(district)),
                      where=old_rounded[:, 0] > 0)
    require(np.allclose(old_parts[old_fields[:-1]], old_rounded[:, :-1] * scale[:, None], rtol=0, atol=1e-8)
            and np.allclose(new_parts[new_fields[:-1]], new_rounded[:, :-1] * scale[:, None], rtol=0, atol=1e-8),
            "B/C: target differences exceed the reproduced largest-remainder rounding and broad-work reconciliation")


# check_run_pair resolves complete entries using the imported registry. Run each pair with its ON checkout.
PAIR_CHECK = """
from pathlib import Path
import sys
from braunschweig.analysis.population_validation import control_acceptance as ca
from scripts import evaluate_work_time_class_runs as ev

args = [Path(arg) for arg in sys.argv[1:]]
off, on = [ca.read_solve_kreis_targets(work) for work in args[:2]]
configured = []
for path in args[2:]:
    cfg = ev._ConfigView(ev.read_popsim_config(ev.DEFAULT_CONFIG), ev.read_popsim_config(path))
    configured.append([entry.name for entry in ev.active_kreis_entries(cfg, 'mid')])
result = ca.check_run_pair(off, on, configured_off=configured[0], configured_on=configured[1],
                           control='own_work_by_status')
if not result.passed.all():
    raise SystemExit(result.reason.tolist())
"""


def verify_pair(baseline, treatment):
    subprocess.run([sys.executable, "-B", "-c", PAIR_CHECK, str(work_dir(baseline)), str(work_dir(treatment)),
                    str(baseline / "run.yml"), str(treatment / "run.yml")],
                   cwd=treatment / "eqasim-bs", check=True)


def verify_run(root, flag, targets, revision=None, *, fresh_solve=False):
    record = read_json(root / "run.json")
    repositories = record["setup"]["repositories"]
    checkout = root / "eqasim-bs"
    run_yml = root / "run.yml"
    overlay = yaml.safe_load(run_yml.read_text(encoding="utf-8"))
    actual_revision = repositories["eqasim-bs"]["commit"]
    require(record["run_name"] == root.name and repositories["eqasim-java-bs"]["commit"] == JAVA_REV
            and (revision is None or actual_revision == revision), f"{root.name}: unexpected archived revision")
    checkout_revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=checkout, text=True).strip()
    require(actual_revision == checkout_revision, f"{root.name}: checkout revision differs from the run record")
    require(overlay.pop("run") == targets, f"{root.name}: unexpected run targets")
    base = yaml.safe_load((checkout / "configs/base_bs.yml").read_text(encoding="utf-8"))
    config = {**base["config"], **overlay.pop("config")}
    require(config.get("random_seed") == 1234 and config.get("sampling_rate") == 1
            and config.pop(archive.OWN_WORK_CONTROL) == flag, f"{root.name}: expected seed 1234, 100%, {flag}")
    config.pop("synpp_expected_stale_stages", None)
    launch = record["launches"][-1]
    require(archive.sha256(run_yml) == launch["run_yml_sha256"], f"{root.name}: overlay differs from launch")
    log = root / "logs" / Path(launch["log"]).name
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    require(bool(lines) and " exit=0 " in lines[-1], f"{root.name}: expected successful completion")
    if fresh_solve:
        require(any(match and match[1] == INITIAL[0] for match in map(EXECUTING.search, lines)),
                f"{root.name}: the C launch did not execute PopulationSim")
    meta = pipeline(root)
    started = stage(meta, INITIAL[0])["config"]
    require(started.get(archive.OWN_WORK_CONTROL) == flag and started.get("random_seed") == 1234,
            f"{root.name}: archived PopulationSim stage differs from the run settings")
    return config, meta


def verify_lineage(solves, days):
    settings, day_metadata, networks = {}, {}, {}
    for arm, root in days.items():
        flag = "off" if arm == "A" else "on"
        day_config, day_meta = verify_run(root, flag, [PORTAL], DAY_REV if arm != "C" else None,
                                         fresh_solve=arm == "C")
        if arm == "C":
            require(Path.cwd().resolve() == (root / "eqasim-bs").resolve(),
                    "Run the comparison from C's measured eqasim-bs checkout")
        else:
            solve = solves[arm]
            targets = [PORTAL] if arm == "A" else [INITIAL[2], INITIAL[1]]
            solve_config, solve_meta = verify_run(solve, flag, targets, SOLVE_REV)
            replay_only = day_config.keys() - solve_config.keys()
            require(replay_only <= REPLAY_ADDITIONS and solve_config == {k: v for k, v in day_config.items()
                                                                       if k not in replay_only},
                    f"Arm {arm}: solve/replay settings differ")
            for name in INITIAL:
                require(stage(solve_meta, name)["output_hash"] == stage(day_meta, name)["output_hash"],
                        f"Arm {arm}: replay did not use the initial {name}")
            replays = [work_dir(run) / "pseudonym_map.csv" for run in (solve, root)]
            require(archive.sha256(replays[0]) == archive.sha256(replays[1]),
                    f"Arm {arm}: replay pseudonym map differs from its solve")
        final_key = archive.resolve_stage_hash(day_meta, PORTAL, None)
        require((root / "cache" / f"{final_key}.p").is_file(), f"Arm {arm}: missing resident portal-trip output")
        settings[arm], day_metadata[arm] = day_config, day_meta
        networks[arm] = stage(day_meta, NETWORK)["output_hash"]
    require(all(config == settings["A"] for config in settings.values()), "Shared resolved settings differ")
    require(all(net == networks["A"] for net in networks.values()), "Shared transport supply differs")
    return day_metadata


def verify_reference(path, old_root):
    package = read_json(path)
    require(package.get("own_work_disclosure_version") == 3, "Rebuild the SrV reference using the v3 audit")
    audit.checked_reference(package, audit.FACTORS)
    rows = audit.checked_own_work_reference(package, require_available=True)
    legacy = old_root / "srv2.json"
    require(archive.sha256(legacy) == LEGACY_REFERENCE_HASH, "The archived SrV v2 reference checksum changed")
    previous = read_json(legacy)
    require(all(package[key] == previous[key] for key in ("input_sha256", "factor_sha256_lf", "municipalities"))
            and len(set(package["municipalities"])) == 44, "SrV inputs, education factors or municipality coverage changed")
    keys = ["population", "status", "weight_variant"]
    indexed = rows.set_index(keys, verify_integrity=True)
    historical = pd.DataFrame(previous[CONTROL]).set_index(keys, verify_integrity=True)
    legacy_primary = [(LEGACY, status, weight) for status in STATUSES[:3] for weight in WEIGHTS
                      if indexed.at[(LEGACY, status, weight), "reference_state"] == "available"]
    fields = ["n_persons", "own_share"]
    require(np.allclose(indexed.loc[legacy_primary, fields], historical.loc[legacy_primary, fields], rtol=0, atol=1e-12),
            "Historical #809 SrV denominator or own-workplace share changed")
    return indexed


def fit_checks(solves):
    """Use the prior fit() checks without exporting district control values."""
    checks = {}
    hard_failures = []
    for arm, root in solves.items():
        fit = pd.read_csv(root / "quality/control_fit.csv", dtype={"ars5": str})
        active = fit.loc[fit.active.eq(True)].set_index(["ars5", "control", "category"], verify_integrity=True)
        own = active.index.get_level_values("control") == CONTROL
        expected = {(kreis, CONTROL, field.removeprefix(f"{CONTROL}_").removesuffix("_KREIS"))
                    for kreis in ZGB_KREISE for field in SIGNATURES["ABC".index(arm)]}
        require(set(active.index[own]) == expected and set(active.index.get_level_values("ars5")) == set(ZGB_KREISE)
                and active.meets_target.isin([True, False]).all() and active.realised_share.notna().all(),
                f"Arm {arm}: incomplete control fit for the actual solve")
        shared = active.loc[~own, ["tier", "meets_target"]].sort_index()
        hard = active.loc[~own & active.tier.eq("hard")]
        require(len(shared) == N_SHARED_FIT_CELLS and len(hard) == N_HARD_FIT_CELLS,
                f"Arm {arm}: expected {N_SHARED_FIT_CELLS} shared and {N_HARD_FIT_CELLS} hard controls, "
                f"found {len(shared)} shared and {len(hard)} hard")
        hard_misses = sum(not (row.meets_target and meets_target(row.realised_share, row.target_share))
                          for row in hard.itertuples(index=False))
        if hard_misses:
            hard_failures.append(f"Arm {arm}: {hard_misses} of {N_HARD_FIT_CELLS} hard controls failed")
        if arm == "A":
            baseline = shared
        require(shared.tier.equals(baseline.tier), f"Arm {arm}: shared fit checks changed")
        lost = baseline.meets_target & ~shared.meets_target
        gained = ~baseline.meets_target & shared.meets_target
        checks[arm] = {"shared_cells": len(shared), "new_shared_misses_vs_A": int(lost.sum()),
                       "new_hard_misses_vs_A": int((lost & shared.tier.eq("hard")).sum()),
                       "new_shared_passes_vs_A": int(gained.sum()), "own_cells": int(own.sum()),
                       "own_cells_meeting_target": int(active.loc[own, "meets_target"].sum())}
    require(not hard_failures, "Decision blocked by hard-control misses. " + ". ".join(hard_failures))
    return checks


@lru_cache(maxsize=None)
def file_hash(path):
    return archive.sha256(path)


def audit_inputs(root, meta):
    checkout = root / "eqasim-bs"
    mid = checkout / stage(meta, archive.COMMUTE + "home_office_donors_stage")["config"][archive.POPSIM + "mid_dir"]
    data = checkout / stage(meta, INITIAL[0])["config"]["data_path"]
    files = [mid / "MiD2023_Personen.csv", mid / "MiD2023_Wege.csv", data / "germany" / archive.spatial.VG250_ZIP.name,
             work_dir(root) / "pseudonym_map.csv", root / "cache/pipeline.json"]
    return {path.name: file_hash(path.resolve()) for path in files}


def checked_audit(arm, root, meta, reference, report, inputs):
    flag = "off" if arm == "A" else "on"
    names = [f"{name}.csv" for name in (*audit.OUTPUTS, CONTROL)] + ["provenance.json"]
    out = report / arm
    stamp = out / "reuse.json"
    modules = sorted((audit.ROOT / "braunschweig/analysis/synthesis").glob("home_office_*.py"))
    sources = [Path(audit.__file__), *modules, audit.MID, audit.FACTORS]
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    signature = {"revision": revision, "reference": file_hash(reference), "inputs": inputs,
                 "sources": {p.name: file_hash(p.resolve()) for p in sources}}
    if stamp.is_file() and all((out / name).is_file() for name in names):
        cached = read_json(stamp)
        existing = {name: archive.sha256(out / name) for name in names}
        if cached == {"signature": signature, "outputs": existing}:
            provenance = read_json(out / "provenance.json")
            for entry in provenance["stages"].values():
                key = entry["key"]
                pickle = root / "cache" / f"{key}.p"
                require(archive.sha256(pickle) == meta[key]["output_hash"]["pickle"],
                        f"Arm {arm}: cache checksum disagrees with pipeline.json")
            print(f"Arm {arm}: reusing verified protected report", flush=True)
            return out
    with TemporaryDirectory(dir=report, prefix=f".{arm}-") as scratch:
        subprocess.run([sys.executable, "-B", str(Path(audit.__file__)), "--resident-stages", "--own-work-by-status",
                        "--run-root", str(root), "--srv-reference", str(reference), "--output", scratch], check=True)
        new = Path(scratch) / root.name
        provenance = read_json(new / "provenance.json")
        require(provenance["input_sha256"] == inputs and provenance["own_work_control"] == flag
                and provenance["seed"] == 1234 and provenance["shift_home_targets"],
                f"Arm {arm}: inconsistent audit provenance or shift protection")
        state = archive.resolve_stage_hash(meta, archive.COMMUTE + "state_stage", None)
        diagnostics = archive._load_stage(root / "cache", state, meta)["diagnostics"]
        targets = pd.DataFrame(diagnostics["home_office_by_distance"]).query('cohort == "mid_comparable"')
        checks = provenance["checks"]
        require(len(targets) == 5 and set(targets.distance_class) == {"lt10", "10_25", "25_50", "50_100", "100_200"}
                and targets.target.eq(targets.final_home).all()
                and diagnostics["n_home_not_replaceable"] == diagnostics["matching"]["n_not_replaceable"] == 0
                and checks["protected_present_reassigned"] is not None
                and checks["protected_present_reassigned"] == checks["protected_own_arrival"],
                f"Arm {arm}: protected day outcomes or home-office distance targets failed")
        outputs = {name: archive.sha256(new / name) for name in names}
        out.mkdir(exist_ok=True)
        for name in names:
            (new / name).replace(out / name)
        stamp.write_text(json.dumps({"signature": signature, "outputs": outputs}, indent=2) + "\n", encoding="utf-8")
    return out


def matched_rows(folder, arm, reference):
    rows = pd.read_csv(folder / f"{CONTROL}.csv")
    matched = rows.loc[rows.scope.eq(CORE) & rows.status.isin(STATUSES) & rows.weight_variant.isin(WEIGHTS)
                       & ((rows.population.eq(STATUS_14PLUS) & rows.stage.isin([PRE, DAY]))
                          | (rows.population.eq(LEGACY) & rows.stage.eq(DAY)))].copy()
    expected = {(STATUS_14PLUS, when, status, weight) for when in (PRE, DAY) for status in STATUSES for weight in WEIGHTS}
    require(expected.issubset(matched.set_index(OUTCOME_KEYS, verify_integrity=True).index),
            f"Arm {arm}: missing matched model rows")
    reference_population = matched.population.mask(matched.population.eq(STATUS_14PLUS) & matched.stage.eq(DAY),
                                                   DAY_REFERENCE)
    keys = pd.MultiIndex.from_arrays([reference_population, matched.status, matched.weight_variant])
    joined = reference.reindex(keys)
    states = joined.reference_state.fillna("unavailable").to_numpy()
    states[matched.population.eq(LEGACY) & matched.status.eq("apprentice")] = "not_applicable"
    require(np.array_equal(matched.reference_state, states)
            and np.allclose(matched[["reference_denominator", "own_reference_share"]],
                            joined[["n_persons", "own_share"]], rtol=0, atol=1e-12, equal_nan=True),
            f"Arm {arm}: report does not use the matched v3 reference by stage, status and weight")
    if arm in HISTORICAL:
        for status, (own, total) in HISTORICAL[arm].items():
            old = matched.loc[matched.population.eq(LEGACY) & matched.status.eq(status)]
            require(len(old) == len(WEIGHTS) and old.own.eq(own).all() and old.denominator.eq(total).all(),
                    f"Arm {arm}: historical #809 {status} completed-day count did not reproduce")
    return matched


def compare_outcomes(arms):
    """Measure differences solely from the audit's supported regional cells."""
    base = arms["A"].set_index(OUTCOME_KEYS, verify_integrity=True)
    table = base[REFERENCE_FIELDS].copy()
    for arm, rows in arms.items():
        data = rows.set_index(OUTCOME_KEYS, verify_integrity=True)
        require(set(data.index) == set(base.index), f"Arm {arm}: published row keys changed")
        same_frame(table[REFERENCE_FIELDS], data.loc[table.index, REFERENCE_FIELDS], f"Arm {arm}: inconsistent SrV rows")
        safe = data[OUTCOME_FIELDS].copy()
        safe.loc[safe.model_state.ne("available"), OUTCOME_FIELDS[:3]] = np.nan
        table = table.join(safe.add_prefix(f"{arm}_"))
        ref = table.own_reference_share.where(table.reference_state.eq("available"))
        table[f"{arm}_gap_pp"] = 100 * (table[f"{arm}_own_share"] - ref)
    for new, old in (("B", "A"), ("C", "A"), ("C", "B")):
        if new in arms:
            table[f"{new}_minus_{old}_pp"] = 100 * (table[f"{new}_own_share"] - table[f"{old}_own_share"])
            table[f"{new}_minus_{old}_abs_gap_pp"] = table[f"{new}_gap_pp"].abs() - table[f"{old}_gap_pp"].abs()
    return table.reset_index()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old_root", type=Path)
    parser.add_argument("new_run", help="C run directory, or '-' for protected A/B reports only")
    parser.add_argument("reference", type=Path)
    parser.add_argument("report", type=Path)
    args = parser.parse_args(argv)
    old, reference, report = (path.resolve() for path in (args.old_root, args.reference, args.report))
    solves = {"A": old / "pair/off", "B": old / "pair/on"}
    days = {"A": old / "combined/off", "B": old / "combined/on"}
    if args.new_run != "-":
        days["C"] = solves["C"] = Path(args.new_run).resolve()
    try:
        require(not report.is_relative_to(old) and all(not report.is_relative_to(root) for root in days.values()),
                "REPORT must be separate from the run directories")
        reference_rows = verify_reference(reference, old)
        meta = verify_lineage(solves, days)
        verify_arms(*(root / "quality" for root in solves.values()))
        for treatment in list(solves.values())[1:]:
            verify_pair(solves["A"], treatment)
        fit = fit_checks(solves)
        inputs = {arm: audit_inputs(root, meta[arm]) for arm, root in days.items()}
        common = set(inputs["A"]) - {"pseudonym_map.csv", "pipeline.json"}
        require(all({key: hashes[key] for key in common} == {key: inputs["A"][key] for key in common}
                    for hashes in inputs.values()), "Shared MiD or spatial inputs differ")
        report.mkdir(exist_ok=True, parents=True, mode=0o700)
        arms = {arm: matched_rows(checked_audit(arm, root, meta[arm], reference, report, inputs[arm]), arm, reference_rows)
                for arm, root in days.items()}
        result = compare_outcomes(arms)
        suffix = "abc" if "C" in arms else "ab"
        result.to_csv(report / f"matched-{suffix}.csv", index=False)
        (report / f"solve-checks-{suffix}.json").write_text(json.dumps(fit, indent=2) + "\n", encoding="utf-8")
        final = result.loc[result.population.eq(STATUS_14PLUS) & result.stage.eq(DAY)]
        complete = final[[f"{arm}_gap_pp" for arm in arms]].notna().all().all()
        print("Matched completed-day evidence:", "all cells available" if complete else "withheld or unavailable cells")
    except (OSError, ValueError, KeyError, csv.Error, ExtractionError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Comparison failed: {error}\n")


if __name__ == "__main__":
    main()
