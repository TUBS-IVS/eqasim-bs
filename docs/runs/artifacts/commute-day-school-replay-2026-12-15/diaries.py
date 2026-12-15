"""Audit initial diary composition in the two trusted #709 snapshots, before trip building."""

import json
import sys
from pathlib import Path

import pandas as pd

from braunschweig.analysis.synthesis.home_office_archive import (
    ANSWERS, KEY, POPSIM, _check_sources, _read_mid, resolve_stage_hash, sha256,
)
from braunschweig.analysis.synthesis.home_office_report import _counts, _day_items

# Recorded in popsim-school-age-100pct-2026-12-15. These also guard against mixing arms.
INPUTS = {
    "off": ("aa01b5713ac69017f6f4d8d703c36c2c2712aa40d62854ae7b3692f1010fd43e",
            "ba81783976015e0de3d11c089510555b4a5f64d9391965761ba3b71a5e5410f2"),
    "on": ("e42c434eb69827d7a66247b8626eb31cf86bb7f90f5cd39462bcfb9bbb57b361",
           "8cb76aee9a97f2df9a6868bb9f0528ccae37c1c55fdeaf1b150e182be2f4d81d"),
}
RAW = "fcb458bf720a0686aa63a5a00e36f489e23b42b6c4b02a7210636da58dc4a0cb"
DONOR = "b6e40f879343eaaa352b28a2770f1ee19922906f6608da1cdccc0667267ba2e3"


def read_arm(root, arm):
    cache = root / arm / "cache"
    tree = root / arm / "eqasim-bs"
    meta = json.loads((cache / "pipeline.json").read_text())
    key = resolve_stage_hash(meta, "braunschweig.popsim.stage", None)
    donor = resolve_stage_hash(meta, "braunschweig.popsim.completed_donor", None)
    cfg = meta[key]["config"]
    if (cfg["random_seed"] != 1234 or cfg.get(POPSIM + "school_age_kreis_control", False) is not (arm == "on")
            or meta[donor]["output_hash"]["pickle"] != DONOR):
        raise ValueError(f"{arm} does not match the paired design")
    stage = cache / (key + ".p")
    raw = tree / cfg["data_path"] / "braunschweig/popsim/mid2023_raw/MiD2023_Personen.csv"
    lookup = tree / cfg[POPSIM + "work_dir"] / "pseudonym_map.csv"
    if (sha256(stage), sha256(lookup)) != INPUTS[arm] or sha256(raw) != RAW:
        raise ValueError(f"Unexpected {arm} population, pseudonym map or survey")
    pop = pd.read_pickle(stage)
    employees = pop.loc[pop.employed].rename(columns={"source_person_id": "hts_id"})
    if len(employees) != 528659 or not employees.person_id.is_unique:
        raise ValueError("Unexpected employment base")
    persons = _read_mid(raw, KEY + ANSWERS + ["bildung1", "MODE"])
    mapping = pd.read_csv(lookup, usecols=["source_person_id", *KEY])
    _check_sources(employees, persons, mapping)
    idx = pd.MultiIndex.from_frame(employees[["source_H_ID", "source_P_ID"]])
    answers = persons.set_index(KEY, drop=False, verify_integrity=True).reindex(idx).reset_index(drop=True)
    if answers.H_ID.isna().any():
        raise ValueError("Unresolved initial diary")
    answers["qualified"] = (employees.age.between(20, 69) & employees.bildung1.eq(4)).to_numpy()
    answers["completed"] = (employees.age.between(20, 69) & employees.bildung1.isin([2, 3, 4])).to_numpy()
    return answers


def compare(root):
    rows = []
    for arm in INPUTS:
        frame = read_arm(root, arm)
        items = _day_items(frame.add_prefix("original_"), "original")
        for period, group in (("mon_fri", frame.kernwo.isin([1, 2, 3])), ("tue_thu", frame.kernwo.eq(2))):
            masks = {
                "employed": group, "completed_20_69": frame.completed, "qualified_20_69": frame.qualified,
                "paper": frame.MODE.eq(3), "valid_work": items["valid_work"], "worked": items["worked"],
                "valid_place": items["valid_location"], "any_home": items["any_home"],
                "home_only": items["home_only"], "mixed": items["mixed"], "usual": items["usual_workplace"],
            }
            cells = {key: group & mask for key, mask in masks.items()}
            pairs = [("qualified_20_69", "completed_20_69"), ("worked", "valid_work"), ("valid_place", "worked"),
                     ("any_home", "valid_place"), ("usual", "valid_place"), ("mixed", "any_home")]
            counts = _counts(group, cells, frame.H_ID, [(cells[k], cells[base]) for k, base in pairs])
            if counts["employed"] is None:
                raise ValueError("Withhold comparison because of a protected cell")
            rows.append({"arm": arm, "period": period, **counts})
    result = pd.DataFrame(rows)
    # The reference should reproduce the initial source reported by the December 11 audit.
    fields = ["employed", "valid_work", "worked", "valid_place", "any_home", "mixed"]
    if result.loc[0, fields].tolist() != [528659, 328308, 267416, 134399, 21005, 3496]:
        raise ValueError("Reference arm does not reproduce the archived weekday comparison")
    return result


if __name__ == "__main__":
    print(compare(Path(sys.argv[1])).to_csv(index=False), end="")
