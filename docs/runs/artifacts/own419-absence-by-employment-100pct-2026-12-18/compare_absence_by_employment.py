"""#419: compare test state F with F plus the employment cells of the day absence (same persons, seed 1234).

Run from RUN/eqasim-bs of the new run after its completion marker. Reads F's archived run and the new run
read-only; writes only aggregates that pass the household support rules of the home-office reports
(braunschweig.analysis.synthesis.home_office_report._counts) to ../../comparison.json.
"""
import json
import runpy
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HOME = Path.home()
OUT_DIR = HOME / "own419_absence_by_employment_20261218"
F_ROOT = HOME / "own419_e_absence_20261217" / "variant-e-absence"
G_ROOT = OUT_DIR / "run"
assert Path.cwd() == G_ROOT / "eqasim-bs", Path.cwd()
sys.path.insert(0, str(Path.cwd()))

from braunschweig.analysis.synthesis import home_office_archive as archive  # noqa: E402
from braunschweig.analysis.synthesis import home_office_own_work as work  # noqa: E402
from braunschweig.analysis.synthesis.home_office_report import _counts  # noqa: E402

# G's cache is a physical copy of F's plus the 8 recomputed stages, so those stages hold two entries.
# Read G's own entry (the one F's pipeline.json lacks); every other stage has exactly one entry.
F_KEYS = set(json.loads((F_ROOT / "cache" / "pipeline.json").read_text()))
G_NEW = set(json.loads((G_ROOT / "cache" / "pipeline.json").read_text())) - F_KEYS
assert len(G_NEW) == 8, sorted(G_NEW)
_resolve_original = archive.resolve_stage_hash


def _resolve(meta, name, explicit):
    if explicit is None:
        candidates = [k for k in meta if k == name or k.startswith(name + "__")]
        if len(candidates) > 1:
            new = [k for k in candidates if k in G_NEW]
            assert len(new) == 1, (name, candidates)
            explicit = new[0]
    return _resolve_original(meta, name, explicit)


archive.resolve_stage_hash = _resolve
checks = runpy.run_path("docs/runs/artifacts/own-work-four-status-100pct-2026-12-16/compare.py")
extra = runpy.run_path(str(HOME / "own419_e_20261217" / "inputs" / "audit_variant_e.py"))
REFERENCE = HOME / "own419_weekday_20261216" / "srv-v3.json"
assert archive.sha256(REFERENCE) == "a0631b994ee295b755b55479344e5072806e94583e29d749b1b6de31ea42f8fd"
MUNICIPALITIES = checks["read_json"](REFERENCE)["municipalities"]
ABS = "braunschweig.synthesis.day_absence.absence_stage"
WORK = "braunschweig.synthesis.shift_days.workplace_exchange_stage"
TRIPS = archive.COMMUTE + "trips_day_stage"
STATE = archive.COMMUTE + "state_stage"
GROUPS = ("full_time", "part_time", "marginal", "apprentice")
STAGES = {"assigned_diary": "before", "after_both_absence_rules": "after_far", "finished_day": "completed"}


def completed(root):
    log = Path(checks["read_json"](root / "run.json")["launches"][-1]["log"])
    lines = log.read_text(errors="replace").splitlines()
    assert lines and " exit=0 " in lines[-1], f"{root}: no completion marker"


def load(root, name):
    meta = checks["pipeline"](root)
    return archive._load_stage(root / "cache", archive.resolve_stage_hash(meta, name, None), meta)


def people(root):
    data = archive.read_archive(root, resident_stages=True, own_work_by_status=True)
    frame = extra["examine_days"](data, MUNICIPALITIES)
    return frame


def release(base, cells, supports, gaps=()):
    """Counts of ``cells`` inside ``base`` if every support household rule passes, else None."""
    cells = {k: base & v for k, v in cells.items()}
    gaps = [(base & a, base & b) for a, b in gaps]
    for households in supports:
        if None in _counts(base, cells, households, gaps).values():
            return None
    return {k: int(v.sum()) for k, v in cells.items()} | {"n": int(base.sum())}


def compared(base, a, b, supports):
    """F and G counts (released together with their difference), then gains and losses if they pass too."""
    head = release(base, {"F": a, "G": b}, supports, [(a, b), (b, a)])
    if head is None:
        return None
    detail = release(base, {"gained": ~a & b, "lost": a & ~b}, supports, [(a, b), (b, a)])
    return head | (detail or {"gained": None, "lost": None})


def stage_rows(base, df, arm, supports):
    """Persons, own-workplace visits, business trips only and absent persons at the three stages.

    Each outcome is released with its stage-to-stage differences; a family that fails is withheld (None)."""
    result = {"n": int(base.sum())}
    for outcome in ("own", "business_only", "absent"):
        labels = [x for x in STAGES if not (outcome == "absent" and x == "assigned_diary")]
        cells = {x: df[f"{arm}_{STAGES[x]}"].eq(outcome) for x in labels}
        gaps = [(cells[x], cells[y]) for x in labels for y in labels if x != y]
        counts = release(base, cells, supports, gaps)
        for x in labels:
            result[f"{x}:{outcome}"] = None if counts is None else counts[x]
    return result


def main():
    completed(F_ROOT)
    completed(G_ROOT)
    out = {}

    # Acceptance 1: mechanics of the draw.
    fa, ga = load(F_ROOT, ABS), load(G_ROOT, ABS)
    fd, gd = fa["diagnostics"], ga["diagnostics"]
    out["mechanics"] = {
        "guard_hits": [fd["n_cell_guard_hits"], gd["n_cell_guard_hits"]],
        "unreachable_cells": [fd["n_cells_unreachable"], gd["n_cells_unreachable"]],
        "overshoot_cells": [fd["n_cells_overshoot"], gd["n_cells_overshoot"]],
        "general_absent": [fd["n_absent_total"], gd["n_absent_total"]],
        "absent_incl_far": [fd["joint"]["combined"], gd["joint"]["combined"]],
        "persons": [fd["n_persons"], gd["n_persons"]],
        "employment_fallback": gd["employment_cells"],
        "cells_g": {c: {"n": v["n"], "reference_pct": round(100 * v["reference_rate"], 3),
                        "realised_incl_far_pct": round(100 * v.get("combined_rate", v["realised_rate"]), 3),
                        "guarded": v["n"] >= 1000}
                    for c, v in gd["by_cell"].items()},
    }
    assert set(fa["far_ids"]) == set(ga["far_ids"]), "far commuters differ"

    # Per-person frames of both runs (same persons).
    pf, pg = people(F_ROOT), people(G_ROOT)
    assert pf.index.equals(pg.index) and len(pf) == 1129451
    assert pf.before.equals(pg.before), "the assigned diary must not depend on the absence draw"
    df = pf[["home_ags", "original_kernwo", "age", "employment_status", "status", "legacy", "household_id",
             *work.SUPPORTS]].copy()
    for arm, frame in (("F", pf), ("G", pg)):
        for name in ("before", "after_far", "completed"):
            df[f"{arm}_{name}"] = frame[name]
        df[f"{arm}_effective"] = frame["effective_household"]
    supports = [df[c] for c in ("household_id", "original_household", "chain_household", "attribute_household",
                                "F_effective", "G_effective")]
    legacy = df.legacy
    out["legacy_n"] = int(legacy.sum())

    # Acceptance 2 and 3 on the old comparison group, full-time and part-time.
    for status in ("full_time", "part_time"):
        base = legacy & df.status.eq(status)
        for kind, label in (("absent", "absent"), ("own", "own_workplace")):
            a, b = df.F_completed.eq(kind), df.G_completed.eq(kind)
            out[f"legacy_{status}_{label}"] = compared(base, a, b, supports)
    a, b = df.F_completed.eq("own"), df.G_completed.eq("own")
    out["legacy_all_own_workplace"] = compared(legacy, a, b, supports)

    # Four groups (14+ status definition), finished day, and the stage table (addition 2).
    wide = (df.home_ags.isin(MUNICIPALITIES) & df.original_kernwo.eq(2) & df.age.ge(work.participation.MIN_AGE_WORK)
            & df.employment_status.isin(work.STATUSES))
    out["four_groups_n"] = int(wide.sum())
    stage_table = {}
    for status in ("employed", *GROUPS):
        base = wide if status == "employed" else wide & df.status.eq(status)
        a, b = df.F_completed.eq("own"), df.G_completed.eq("own")
        out[f"four_{status}_own_workplace"] = compared(base, a, b, supports)
        if status == "employed":
            continue
        stage_table[status] = {arm: stage_rows(base, df, arm, supports) for arm in ("F", "G")}
    out["stage_table"] = stage_table

    # Acceptance 4: guards as in F's quality check.
    guards = {}
    for arm, root, absence in (("F", F_ROOT, fa), ("G", G_ROOT, ga)):
        frame = absence["absence"]
        away = frame.day_absence_state.ne("present") | frame.person_id.isin(set(absence["far_ids"]))
        households = away.groupby(frame.household_id).transform("all")
        state = load(root, STATE)["diagnostics"]
        ledger = pd.DataFrame(state["home_office_by_distance"])
        trips = checks["stage"](checks["pipeline"](root), TRIPS)["info"]["commute_day_trips_diagnostics"]["diagnostics"]
        guards[arm] = {
            "cluster_share": round(float((households & away).sum() / away.sum()), 4),
            "ledger_rows": int(len(ledger)),
            "ledger_targets_met": bool(ledger.target.eq(ledger.matched_home + ledger.inherited_home).all()),
            "replacements_ledger_equals_trips": bool(int(ledger.matched_home.sum()) == trips["n_persons_replaced"]),
            "replacements": int(trips["n_persons_replaced"]),
            "home_unmatched": int(trips["n_home_unmatched"]),
            "children_with_absent_escort": int(trips["n_children_with_absent_escorter"]),
            "protected_shift_home_after": int(state["protected_shift_home_after"]),
            "home_diaries_introducing_shift_at_shift_site": int(state["home_diaries_introducing_shift_at_shift_site"]),
        }
    fw, gw = load(F_ROOT, WORK)[0], load(G_ROOT, WORK)[0]
    fi, gi = (w.set_index("person_id", verify_integrity=True).sort_index() for w in (fw, gw))
    guards["workplaces_identical"] = bool(fi.index.equals(gi.index)
                                          and fi[["location_id", "commune_id"]].equals(gi[["location_id", "commune_id"]])
                                          and fi.geometry.to_wkb().equals(gi.geometry.to_wkb()))
    guards["workplaces_checked"] = int(len(gi))
    out["guards"] = guards
    (OUT_DIR / "comparison.json").write_text(json.dumps(out, indent=2, allow_nan=False, default=int))
    print("comparison written", flush=True)


if __name__ == "__main__":
    main()
