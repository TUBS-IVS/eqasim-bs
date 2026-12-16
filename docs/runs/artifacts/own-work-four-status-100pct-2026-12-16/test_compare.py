"""Synthetic evidence with the same layout as the retained solve archives."""

import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest


spec = importlib.util.spec_from_file_location("four_status_compare", Path(__file__).with_name("compare.py"))
compare = importlib.util.module_from_spec(spec)
spec.loader.exec_module(compare)

CONTROL = "own_work_by_status"
SHIFT = "work_time_class_late_KREIS"
THREE = ("full_time_own", "part_time_own", "other")
FIVE = ("full_time_own", "part_time_own", "marginal_own", "apprentice_own", "other")


@pytest.fixture
def solves(tmp_path, monkeypatch):
    monkeypatch.setattr(compare, "N_BATCHES", 2)
    monkeypatch.setattr(compare, "N_PARTS", 2)
    monkeypatch.setattr(compare, "ZGB_KREISE", ("03101",))
    quality_dirs = []
    # Exact counts before rounding are B: 40.55/20.58/138.87 and C splits the
    # last count into 6.21/2.21/130.45. Largest remainder moves one full-time
    # district target from B to C, or 0.5 in each of the two parts.
    for arm, labels, own in (("a", (), ()), ("b", THREE, (20.0, 10.5, 69.5)),
                             ("c", FIVE, (20.5, 10.5, 3.0, 1.0, 65.0))):
        root = tmp_path / arm
        work = root / "eqasim-bs" / compare.WORK_DIR
        quality = root / "quality"
        quality.mkdir(parents=True)
        fields = [f"{CONTROL}_{label}_KREIS" for label in labels]
        controls = pd.DataFrame({"control_field": [SHIFT, *fields], "geography": "KREIS"})
        targets = pd.DataFrame([["03101", 24.7, *own]], columns=["KREIS", SHIFT, *fields])
        inputs = []
        people = pd.DataFrame({"H_ID": [1], "P_ID": [1], "HP_ALTER": [42]})
        if labels:
            people[CONTROL] = "other"
            source = root / "eqasim-bs" / compare.TARGET
            source.parent.mkdir(parents=True)
            counts = {"b": [40.55, 20.58, 138.87], "c": [40.55, 20.58, 6.21, 2.21, 130.45]}
            shares = [count / 200 for count in counts[arm]]
            pd.DataFrame([["03101", *shares]], columns=["ars5", *labels]).to_csv(source, index=False)
        for i in range(2):
            batch = work / f"batch_{i:03d}"
            (batch / "data").mkdir(parents=True)
            (batch / "configs").mkdir()
            for name in compare.HASH_INPUTS:
                (batch / name).write_text(f"synthetic {name}\n", encoding="utf-8")
            controls.to_csv(batch / "configs/controls.csv", index=False)
            people.to_csv(batch / "data/seed_persons.csv", index=False)
            targets.to_csv(batch / "data/control_totals_KREIS.csv", index=False)
            inputs.append({name: compare.archive.sha256(batch / name) for name in compare.HASH_INPUTS})
            if i and arm != "c":
                (batch / "data/seed_households.csv").unlink()
                (batch / "data/seed_persons.csv").unlink()
        controls.to_csv(quality / "controls.csv", index=False)
        pd.concat([targets, targets]).to_csv(quality / "parts_targets.csv", index=False)
        pd.DataFrame(inputs).to_csv(quality / "inputs.csv", index=False)
        quality_dirs.append(quality)
    return quality_dirs


def test_actual_field_signatures_and_stale_on_draw(solves):
    a, b, c = solves
    counts = tuple(len(compare.own_fields(pd.read_csv(folder / "controls.csv").control_field))
                   for folder in solves)
    assert counts == (0, 3, 5)
    compare.verify_arms(a, b, c)
    with pytest.raises(ValueError, match="five"):
        compare.verify_arms(a, b, b)


def test_rejects_changed_common_shift_target_even_if_district_sum_matches(solves):
    a, b, c = solves
    p = c / "parts_targets.csv"
    parts = pd.read_csv(p, dtype={"KREIS": str})
    parts[SHIFT] += [1, -1]
    parts.to_csv(p, index=False)
    for i, row in parts.iterrows():
        batch = c.parent / "eqasim-bs" / compare.WORK_DIR / f"batch_{i:03d}"
        row.to_frame().T.to_csv(batch / "data/control_totals_KREIS.csv", index=False)
    with pytest.raises(ValueError, match="shared"):
        compare.verify_arms(a, b, c)


def test_rejects_changed_residual(solves):
    a, b, c = solves
    field = f"{CONTROL}_other_KREIS"
    p = c / "parts_targets.csv"
    parts = pd.read_csv(p, dtype={"KREIS": str})
    parts[field] += 1
    parts.to_csv(p, index=False)
    for i, row in parts.iterrows():
        batch = c.parent / "eqasim-bs" / compare.WORK_DIR / f"batch_{i:03d}"
        row.to_frame().T.to_csv(batch / "data/control_totals_KREIS.csv", index=False)
    with pytest.raises(ValueError, match="residual"):
        compare.verify_arms(a, b, c)


def test_comparison_keeps_suppression_and_marks_missing_adoption_evidence():
    rows = pd.DataFrame({"population": [compare.STATUS_14PLUS, compare.STATUS_14PLUS],
                         "stage": [compare.DAY, compare.DAY], "status": ["part_time", "apprentice"],
                         "weight_variant": ["plain", "plain"], "denominator": [100.0, np.nan],
                         "own": [55.0, np.nan], "own_share": [0.55, np.nan],
                         "reference_denominator": [200, 80], "own_reference_share": [0.5, 0.6],
                         "model_state": ["available", "suppressed"], "reference_state": "available"})
    c = rows.copy()
    c.loc[0, ["own", "own_share"]] = [52, 0.52]
    result = compare.compare_outcomes({"A": rows, "B": rows, "C": c}).set_index("status")
    assert result.loc["part_time", "C_minus_A_pp"] == pytest.approx(-3)
    assert result.loc["part_time", "C_minus_B_abs_gap_pp"] == pytest.approx(-3)
    assert result.loc["apprentice", ["C_minus_A_pp", "C_minus_B_abs_gap_pp"]].isna().all()


def test_v3_join_keeps_pre_day_suppressed_and_uses_matched_day_reference(tmp_path):
    refs = []
    models = []
    for population, stage in ((compare.STATUS_14PLUS, compare.PRE), (compare.STATUS_14PLUS, compare.DAY),
                              (compare.LEGACY, compare.DAY)):
        for status in compare.STATUSES:
            for weight in compare.WEIGHTS:
                reference_base = population
                count, share, state = 100, 0.6, "available"
                if population == compare.STATUS_14PLUS and stage == compare.DAY:
                    reference_base, count, share = compare.DAY_REFERENCE, 120, 0.5
                if stage == compare.PRE and status == "apprentice":
                    count, share, state = np.nan, np.nan, "suppressed"
                if population == compare.LEGACY and status == "apprentice":
                    count, share, state = np.nan, np.nan, "not_applicable"
                else:
                    refs.append((reference_base, status, weight, count, share, state))
                models.append((population, stage, status, weight, compare.CORE, count, share, state))
    ref = pd.DataFrame(refs, columns=["population", "status", "weight_variant", "n_persons", "own_share",
                                     "reference_state"]).set_index(["population", "status", "weight_variant"])
    result = pd.DataFrame(models, columns=[*compare.OUTCOME_KEYS, "scope", *compare.REFERENCE_FIELDS])
    file = tmp_path / f"{CONTROL}.csv"
    result.to_csv(file, index=False)
    compare.matched_rows(tmp_path, "C", ref)

    old_denominator = result.population.eq(compare.STATUS_14PLUS) & result.stage.eq(compare.DAY)
    result.loc[old_denominator, "reference_denominator"] = 100
    result.to_csv(file, index=False)
    with pytest.raises(ValueError, match="matched v3 reference"):
        compare.matched_rows(tmp_path, "C", ref)
