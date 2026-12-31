# tests/test_integerizer_quality.py
from braunschweig.analysis.integerizer_quality import cell_geometry as cg


def test_parse_cell_origin_handles_both_id_forms():
    assert cg.parse_cell_origin("CRS3035RES100mN3266700E4352500") == (4352500, 3266700)
    assert cg.parse_cell_origin("ZENSUS100m_CRS3035RES100mN3266700E4352500") == (4352500, 3266700)


def test_cells_geodataframe_builds_100m_squares_and_reprojects():
    gdf = cg.cells_geodataframe(["CRS3035RES100mN3266700E4352500"], target_epsg=3035)
    assert list(gdf.columns) == ["zensus100m", "geometry"]
    assert gdf.crs.to_epsg() == 3035
    # a 100m x 100m square -> area 10_000 m^2 in the metric native CRS
    assert abs(gdf.geometry.iloc[0].area - 10_000.0) < 1e-6
    minx, miny, maxx, maxy = gdf.geometry.iloc[0].bounds
    assert (minx, miny, maxx, maxy) == (4352500, 3266700, 4352600, 3266800)


def test_cells_geodataframe_reprojects_to_25832():
    gdf = cg.cells_geodataframe(["CRS3035RES100mN3266700E4352500"], target_epsg=25832)
    assert gdf.crs.to_epsg() == 25832


# ---------------------------------------------------------------------------
# Task 2: zone_feasibility
# ---------------------------------------------------------------------------
import os
from braunschweig.analysis.integerizer_quality import zone_feasibility as zf


def _write_log(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def test_classify_zones_marks_infeasible_as_smart_rounded(tmp_path):
    log = (
        "INFO - sequential_integerizing zone_id CRS3035RES100mN1E1 zone_name ZENSUS100m_CRS3035RES100mN1E1\n"
        "DEBUG - Integerizer status for backstopped ZENSUS1km_X_ZENSUS100m_CRS3035RES100mN1E1\n"
        "INFO - sequential_integerizing zone_id CRS3035RES100mN2E2 zone_name ZENSUS100m_CRS3035RES100mN2E2\n"
        "ERROR - populationsim.integerizing.wrappers - Integerizer failed for "
        "ZENSUS1km_X_ZENSUS100m_CRS3035RES100mN2E2 status INFEASIBLE. Returning smart-rounded original weights\n"
        "DEBUG - ZENSUS1km CRS3035RES1000mN0E0 converged False iter 1000\n"
    )
    _write_log(str(tmp_path / "batch_000" / "output" / "populationsim.log"), log)
    df = zf.classify_zones(str(tmp_path))
    by_id = dict(zip(df["zensus100m"], df["status"]))
    assert by_id["CRS3035RES100mN1E1"] == "optimal"
    assert by_id["CRS3035RES100mN2E2"] == "smart_rounded"
    assert df["batch"].unique().tolist() == ["batch_000"]


# ---------------------------------------------------------------------------
# Task 3: cell_error  — uses REAL CatalogControl objects (not a fake _Ctrl class)
# ---------------------------------------------------------------------------
import pandas as pd
import pytest
from braunschweig.analysis.integerizer_quality import cell_error as ce
from braunschweig.popsim import control_spec


# ---- HOUSEHOLD control with a real table-prefixed expression ----

def _make_household_control():
    """Real CatalogControl with the table-prefixed expression format used in production."""
    return control_spec.CatalogControl(
        name="has_car",
        geography="ZENSUS100m",
        seed_table=control_spec.SEED_TABLE_HOUSEHOLDS,
        importance=1,
        census_source=("x",),
        seed_expressions={"mid": "(households.H_ANZAUTO >= 1)"},
    )


def _make_person_control():
    """Real CatalogControl with a person-table-prefixed expression."""
    return control_spec.CatalogControl(
        name="adult_30plus",
        geography="ZENSUS100m",
        seed_table=control_spec.SEED_TABLE_PERSONS,
        importance=1,
        census_source=("y",),
        seed_expressions={"mid": "(persons.HP_ALTER >= 30)"},
    )


def _make_no_expr_control():
    """Real CatalogControl whose mid expression is None -> should increment n_skipped."""
    return control_spec.CatalogControl(
        name="no_mid",
        geography="ZENSUS100m",
        seed_table=control_spec.SEED_TABLE_HOUSEHOLDS,
        importance=1,
        census_source=("z",),
        seed_expressions={"mid": None},
    )


def test_realised_counts_household_control_groups_by_cell():
    """Real CatalogControl with prefixed expression must evaluate correctly per cell."""
    syn_hh = pd.DataFrame({
        "household_id": [1, 2, 3],
        "ZENSUS100m": ["cellA", "cellA", "cellB"],
        "H_ID": [10, 11, 12],
    })
    donor_hh = pd.DataFrame({"H_ID": [10, 11, 12], "H_ANZAUTO": [0, 2, 1]})
    donor_p = pd.DataFrame({"H_ID": [], "HP_ALTER": []})
    result, n_resolved, n_skipped, _resolved = ce.realised_counts(
        syn_hh, donor_hh, donor_p, [_make_household_control()])
    assert n_resolved == 1
    assert n_skipped == 0
    by = {r.zensus100m: r.realised for r in result[result.control == "has_car_ZENSUS100m"].itertuples()}
    assert by["cellA"] == 1   # only H_ID 11 (2 cars >= 1)
    assert by["cellB"] == 1   # H_ID 12 (1 car >= 1)


def test_realised_control_key_matches_target_convention(tmp_path):
    """REGRESSION (root cause of the -100%-everywhere bug): realised_counts must key
    each control the SAME way _load_targets does -- the geography-suffixed control field
    ``{name}_{geography}`` that control_totals_ZENSUS100m.csv carries. Otherwise the
    target<-realised merge in cell_error_table never matches and realised is filled 0."""
    syn_hh = pd.DataFrame({
        "household_id": [1, 2], "ZENSUS100m": ["cellA", "cellB"], "H_ID": [10, 12],
    })
    donor_hh = pd.DataFrame({"H_ID": [10, 12], "H_ANZAUTO": [2, 1]})
    donor_p = pd.DataFrame({"H_ID": [], "HP_ALTER": []})
    realised, _, _, _ = ce.realised_counts(syn_hh, donor_hh, donor_p, [_make_household_control()])
    # Target exactly as produced from a real control_totals_ZENSUS100m.csv (suffixed column).
    ct = tmp_path / "control_totals_ZENSUS100m.csv"
    ct.write_text("ZENSUS100m,has_car_ZENSUS100m\ncellA,1\ncellB,1\n", encoding="utf-8")
    target = ce._load_targets(ct)
    common = set(realised["control"]) & set(target["control"])
    assert common, (
        "realised control keys %s do not align with target keys %s"
        % (sorted(set(realised["control"])), sorted(set(target["control"])))
    )


def test_realised_counts_hh_type_control_uses_hh_type5_column():
    """HH-type (Typ_priv_HH_Familie) controls evaluate against the derived
    ``households.hh_type5`` column. cell_error_table attaches hh_type5 to the donor
    (via seed.derive_hh_type5); given that column, realised_counts must count these
    controls -- previously they were skipped (column absent) -> fabricated -100%."""
    syn_hh = pd.DataFrame({
        "household_id": [1, 2, 3], "ZENSUS100m": ["cellA", "cellA", "cellB"],
        "H_ID": [10, 11, 12],
    })
    donor_hh = pd.DataFrame({
        "H_ID": [10, 11, 12],
        "hh_type5": ["paar_ohne_kind", "alleinerziehend", "paar_ohne_kind"],
    })
    donor_p = pd.DataFrame({"H_ID": [], "HP_ALTER": []})
    ctrl = control_spec.CatalogControl(
        name="Paare_ohneKind_Typ_priv_HH_Familie_100m_Gitter", geography="ZENSUS100m",
        seed_table=control_spec.SEED_TABLE_HOUSEHOLDS, importance=1, census_source=("x",),
        seed_expressions={"mid": "(households.hh_type5 == 'paar_ohne_kind')"},
    )
    result, n_resolved, n_skipped, _resolved = ce.realised_counts(syn_hh, donor_hh, donor_p, [ctrl])
    assert n_resolved == 1 and n_skipped == 0
    key = "Paare_ohneKind_Typ_priv_HH_Familie_100m_Gitter_ZENSUS100m"
    by = {r.zensus100m: r.realised for r in result[result.control == key].itertuples()}
    assert by["cellA"] == 1   # H_ID 10 paar_ohne_kind (11 is alleinerziehend, excluded)
    assert by["cellB"] == 1   # H_ID 12 paar_ohne_kind


def test_realised_counts_person_control_joins_one_to_many():
    """Person control must join donor_persons one-to-many via H_ID and count per cell."""
    syn_hh = pd.DataFrame({
        "ZENSUS100m": ["cellA", "cellB"],
        "H_ID": [10, 11],
    })
    # H_ID 10 has 2 persons; H_ID 11 has 1 person
    donor_p = pd.DataFrame({
        "H_ID":     [10, 10, 11],
        "HP_ALTER": [35, 25, 40],
    })
    donor_hh = pd.DataFrame({"H_ID": [10, 11]})
    result, n_resolved, n_skipped, _resolved = ce.realised_counts(
        syn_hh, donor_hh, donor_p, [_make_person_control()])
    assert n_resolved == 1
    assert n_skipped == 0
    by = {r.zensus100m: r.realised for r in result[result.control == "adult_30plus_ZENSUS100m"].itertuples()}
    assert by["cellA"] == 1   # HP_ALTER 35 >= 30; 25 < 30
    assert by["cellB"] == 1   # HP_ALTER 40 >= 30


def test_realised_counts_household_donor_dedup_guards_against_fanout():
    """Duplicate H_ID rows in donor_households must NOT fan out the realised count.

    H_ID 11 appears twice in donor_households (simulating a data defect). Without
    the dedup guard the left-merge doubles the row and the realised count for cellA
    would be 2 instead of 1. The guard must emit a warning and use the unique set,
    keeping the count correct.
    """
    syn_hh = pd.DataFrame({
        "household_id": [1, 2, 3],
        "ZENSUS100m": ["cellA", "cellA", "cellB"],
        "H_ID": [10, 11, 12],
    })
    # H_ID 11 is duplicated with identical H_ANZAUTO — simulates a fan-out source
    donor_hh = pd.DataFrame({"H_ID": [10, 11, 11, 12], "H_ANZAUTO": [0, 2, 2, 1]})
    donor_p = pd.DataFrame({"H_ID": [], "HP_ALTER": []})
    result, n_resolved, n_skipped, _resolved = ce.realised_counts(
        syn_hh, donor_hh, donor_p, [_make_household_control()])
    by = {r.zensus100m: r.realised for r in result[result.control == "has_car_ZENSUS100m"].itertuples()}
    # cellA: only H_ID 11 qualifies (2 cars); duplicate must not inflate to 2
    assert by["cellA"] == 1, f"expected 1 but got {by.get('cellA')} -- duplicate H_ID fan-out not guarded"
    assert by["cellB"] == 1  # H_ID 12 (1 car) -- unaffected


def test_realised_counts_none_expr_increments_skipped():
    """A control whose expression_for('mid') is None must increment n_skipped, not n_resolved."""
    syn_hh = pd.DataFrame({"ZENSUS100m": ["cellA"], "H_ID": [10]})
    donor_hh = pd.DataFrame({"H_ID": [10], "H_ANZAUTO": [1]})
    donor_p = pd.DataFrame({"H_ID": [], "HP_ALTER": []})
    _, n_resolved, n_skipped, resolved = ce.realised_counts(
        syn_hh, donor_hh, donor_p, [_make_no_expr_control()])
    assert n_resolved == 0
    assert n_skipped == 1
    assert resolved == set()


# ---------------------------------------------------------------------------
# Task 4: report
# ---------------------------------------------------------------------------
from braunschweig.analysis.integerizer_quality import report as rep


def test_build_outputs_splits_error_by_status():
    error_long = pd.DataFrame({
        "zensus100m": ["A", "A", "B", "B"],
        "control": ["c1", "c1", "c1", "c1"],
        "realised": [10, 0, 8, 0],
        "target":   [10, 0, 10, 0],
        "abs_error": [0, 0, 2, 0],
        "batch": ["batch_000"] * 4,
        "KREIS": ["03101", "03101", "03158", "03158"],
    })
    zones = pd.DataFrame({
        "zensus100m": ["A", "B"], "status": ["optimal", "smart_rounded"],
        "converged_false": [False, False], "batch": ["batch_000", "batch_000"],
    })
    out = rep.build_outputs(error_long, zones)
    ebc = out["error_by_control"].set_index(["control", "status"])
    assert ebc.loc[("c1", "optimal"), "mean_abs_error"] == 0.0
    assert ebc.loc[("c1", "smart_rounded"), "mean_abs_error"] == 1.0  # (2+0)/2
    cs = out["cell_summary"].set_index("zensus100m")
    assert cs.loc["B", "total_abs_error"] == 2
    assert bool(cs.loc["B", "is_smart_rounded"]) is True
    # error_by_kreis must be a real per-Kreis aggregation (not the batch table)
    ekk = out["error_by_kreis"]
    assert "kreis" in ekk.columns or ekk.index.name == "kreis" or "KREIS" in str(ekk.columns)
    # Both Kreise must appear
    kreis_values = set(ekk["kreis"]) if "kreis" in ekk.columns else set(ekk.index)
    assert "03101" in kreis_values
    assert "03158" in kreis_values


# ---------------------------------------------------------------------------
# Simultaneous controlled rounding (the production mode; postmortem prod100_cold_20261205: its logs carry
# no sequential zone line, so every zone status was "unknown" and the summary NaN)
# ---------------------------------------------------------------------------

_SIMUL = ("INFO - populationsim.integerizing.simul_integerizer - [simul controlled] {geo}: method search, "
          "status {status}, x 10, swaps 0, sweeps 1, converged 1, distance 0 -> 0, flow 5 of 5, "
          "zone shortfall {zone}, row shortfall {row}, hh_outside_lp 0, hh_excess 0\n")


@pytest.mark.parametrize(("with_shortfall", "kreis_status"),
                         [(True, "FEASIBLE"), (False, "FEASIBLE"), (False, "NOT_SOLVED")])
def test_simultaneous_roundings_give_each_100m_zone_its_parent_outcome(tmp_path, with_shortfall, kreis_status):
    log = (_SIMUL.format(geo="STAAT_1", status="FEASIBLE", zone=0, row=0)
           # A KREIS round-up reaches no zone status; the summary must state it, not hide it in "exact".
           # Nor does a KREIS call that was not solved: its zero shortfall is no all-clear.
           + _SIMUL.format(geo="KREIS_3101", status=kreis_status, zone=4 if with_shortfall else 0, row=0)
           + _SIMUL.format(geo="ZENSUS1km_CRS3035RES1000mN1000E1000", status="OPTIMAL", zone=0, row=0)
           + _SIMUL.format(geo="ZENSUS1km_CRS3035RES1000mN2000E2000", status="FEASIBLE",
                           zone=3 if with_shortfall else 0, row=1 if with_shortfall else 0)
           + _SIMUL.format(geo="ZENSUS1km_CRS3035RES1000mN3000E3000", status="FEASIBLE", zone=0, row=0)
           # The WARNING that repeats a shortfall is no second rounding call.
           + "WARNING - populationsim.integerizing.simul_integerizer - [simul controlled] "
             "ZENSUS1km_CRS3035RES1000mN2000E2000: zone shortfall 3 (round-ups smart_round adds outside "
             "the search); row shortfall 1 (parent weight not placed)\n")
    _write_log(str(tmp_path / "batch_000" / "output" / "populationsim.log"), log)
    assert zf.classify_zones(str(tmp_path)).empty  # no sequential line: the old path saw nothing
    roundings = zf.classify_simultaneous_roundings(str(tmp_path))
    assert len(roundings) == 5
    cells = ["CRS3035RES100mN1100E1200", "CRS3035RES100mN2500E2300",
             "CRS3035RES100mN3100E3900", "CRS3035RES100mN9100E9100"]
    error_long = pd.DataFrame({"zensus100m": cells, "control": ["c1"] * 4, "realised": [5, 2, 4, 1],
                               "target": [5, 5, 5, 1], "abs_error": [0, 3, 1, 0], "batch": ["batch_000"] * 4})
    out = rep.build_outputs(error_long, zf.classify_zones(str(tmp_path)), roundings=roundings)
    statuses = dict(out["error_by_control"][["status", "n_cells"]].itertuples(index=False))
    middle = "smart_rounded" if with_shortfall else "feasible"
    assert set(statuses) == {"optimal", middle, "feasible", "not_logged"} and sum(statuses.values()) == 4
    stratum = out["feasibility_by_batch"].set_index(["level", "status"])
    assert stratum.loc[("ZENSUS1km", "FEASIBLE"), "n_roundings"] == 2
    assert stratum.loc[("ZENSUS1km", "FEASIBLE"), "zone_shortfall"] == (3 if with_shortfall else 0)
    upper = out["upper_level_shortfalls"].set_index("level")
    assert upper.loc["KREIS", ["n_roundings", "zone_shortfall", "row_shortfall"]].tolist() == [
        1, 4 if with_shortfall else 0, 0]
    assert upper.loc["STAAT", ["n_roundings", "zone_shortfall", "row_shortfall"]].tolist() == [1, 0, 0]
    kreis_solved = kreis_status == "FEASIBLE"
    assert upper["n_unsolved"].to_dict() == {"KREIS": 0 if kreis_solved else 1, "STAAT": 0}
    assert "ZENSUS1km" not in upper.index
    rep.write_report(out, tmp_path)
    summary = (tmp_path / "integerizer_quality" / "summary.md").read_text(encoding="utf-8")
    assert "nan" not in summary
    # The KREIS total is a stated number in both cases (zero included); only a shortfall there makes
    # the summary say that the gap understates the smart-rounding error.
    assert f"KREIS 1 roundings, zone shortfall {4 if with_shortfall else 0}" in summary
    assert ("understates" in summary) is with_shortfall
    # The status of each higher-level call is stated, and the all-clear needs both: no shortfall and
    # no call outside OPTIMAL / FEASIBLE (a failed KREIS call with shortfall 0 once got the all-clear).
    assert f"status {kreis_status} 1" in summary
    assert ("no higher-level round-up is left out" in summary) is (kreis_solved and not with_shortfall)
    assert ("1 rounding(s) ended with a status other than OPTIMAL / FEASIBLE" in summary) is (not kreis_solved)
    if with_shortfall:
        # smart_rounded mean 3, exactly rounded (optimal 0, feasible 1) mean 0.5
        assert "(smart_rounded minus exactly_rounded): 2.500" in summary
    else:
        assert "unavailable (no smart_rounded zones" in summary


def test_a_log_with_both_formats_keeps_the_sequential_status_and_fills_the_rest_from_the_parent(tmp_path):
    """A simultaneous call that does not succeed is integerized sequentially, so one log holds both
    formats. The sequential lines must not switch the report back to "all other zones unknown", and a
    status word other than OPTIMAL / FEASIBLE is never counted as exactly rounded: neither a parent's
    nor that of a sequential zone whose integerizer failed with another status than INFEASIBLE (the
    fork writes the same "Integerizer failed" line, e.g. for NOT_SOLVED at the time limit)."""
    failed_zone, sequential_zone = "CRS3035RES100mN4100E4100", "CRS3035RES100mN4200E4200"
    timed_out_zone = "CRS3035RES100mN4300E4300"
    log = (_SIMUL.format(geo="ZENSUS1km_CRS3035RES1000mN1000E1000", status="OPTIMAL", zone=0, row=0)
           + _SIMUL.format(geo="ZENSUS1km_CRS3035RES1000mN4000E4000", status="INFEASIBLE", zone=0, row=0)
           + _SIMUL.format(geo="ZENSUS1km_CRS3035RES1000mN5000E5000", status="NOT_SOLVED", zone=0, row=0)
           + f"INFO - sequential_integerizing zone_id {failed_zone}\n"
           + f"INFO - sequential_integerizing zone_id {sequential_zone}\n"
           + f"INFO - sequential_integerizing zone_id {timed_out_zone}\n"
           + f"ERROR - Integerizer failed for ZENSUS1km_X_ZENSUS100m_{failed_zone} status INFEASIBLE\n"
           + "ERROR - populationsim.integerizing.wrappers - Integerizer failed for "
             f"ZENSUS1km_X_ZENSUS100m_{timed_out_zone} status NOT_SOLVED. "
             "Returning smart-rounded original weights\n")
    _write_log(str(tmp_path / "batch_000" / "output" / "populationsim.log"), log)
    cells = ["CRS3035RES100mN1100E1200", failed_zone, sequential_zone, "CRS3035RES100mN5100E5100",
             timed_out_zone]
    error_long = pd.DataFrame({"zensus100m": cells, "control": ["c1"] * 5, "realised": [5, 2, 4, 1, 3],
                               "target": [5, 5, 4, 1, 1], "abs_error": [0, 3, 0, 0, 2],
                               "batch": ["batch_000"] * 5})
    out = rep.build_outputs(error_long, zf.classify_zones(str(tmp_path)),
                            roundings=zf.classify_simultaneous_roundings(str(tmp_path)))
    status_of = out["error_by_control"].set_index("status")["n_cells"].to_dict()
    # parent OPTIMAL -> optimal; the three sequential zones keep their own status (not the parent's
    # INFEASIBLE), the INFEASIBLE and the NOT_SOLVED failure both smart_rounded; the zone of the
    # NOT_SOLVED parent without a sequential line is unsolved; none unknown.
    assert status_of == {"optimal": 2, "smart_rounded": 2, "unsolved": 1}
    stratum = out["feasibility_by_batch"]
    sequential_rows = stratum[stratum["level"] == rep.SEQUENTIAL_LEVEL]
    assert sequential_rows["n_roundings"].sum() == 3 and sequential_rows["zone_shortfall"].isna().all()
    rep.write_report(out, tmp_path)
    summary = (tmp_path / "integerizer_quality" / "summary.md").read_text(encoding="utf-8")
    assert "upper bound" in summary and "nan" not in summary


def _write_batch(folder, seed_households, seed_persons, donors, targets):
    """A finished batch with one cell ``c1``: the seed it was balanced on, the drawn donors, the 100 m targets."""
    (folder / "output").mkdir(parents=True)
    (folder / "data").mkdir()
    seed_households.to_csv(folder / "data" / "seed_households.csv", index=False)
    seed_persons.to_csv(folder / "data" / "seed_persons.csv", index=False)
    pd.DataFrame({"ZENSUS100m": "c1", "H_ID": donors}).to_csv(
        folder / "output" / "synthetic_households.csv", index=False)
    pd.DataFrame({"ZENSUS100m": ["c1"], **{field: [value] for field, value in targets.items()}}).to_csv(
        folder / "data" / "control_totals_ZENSUS100m.csv", index=False)


_SEED_PERSONS = pd.DataFrame({"H_ID": [1, 2], "HP_ALTER": [40, 40], "HP_SEX": [1, 2]})
_TIER2 = dict(tiers=("tier2",), employment_grid=False)


def test_cell_error_table_counts_the_surroundings_controls_only_with_the_runs_mode(tmp_path):
    """A "surroundings" run is scored on its two building and four tenure controls, never without them (#927).

    Defect caught: the table built the own-dwelling catalog, so the six new targets dropped out with a warning.
    """
    from braunschweig.popsim.building_type_targets import SURROUNDINGS_COLUMNS

    fields = [f"{name}_ZENSUS100m" for name in SURROUNDINGS_COLUMNS]
    _write_batch(tmp_path / "batch_000", pd.DataFrame({"H_ID": [1, 2], "haustyp": [1, 3], "H_MIETE": [2, 1]}),
                 _SEED_PERSONS, [1, 2], dict.fromkeys(fields, 1))

    table = ce.cell_error_table(tmp_path, building_type_control="surroundings", **_TIER2)

    realised = table.set_index("control")["realised"].to_dict()
    assert set(realised) == set(fields)
    assert realised["building_type_surroundings_one_two_family_ZENSUS100m"] == 1
    assert realised["EigentuemerHH_Tenure_surroundings_one_two_family_ZENSUS100m"] == 1
    assert realised["MieterHH_Tenure_surroundings_other_ZENSUS100m"] == 1
    with pytest.raises(ValueError, match="building_type_control"):
        ce.cell_error_table(tmp_path, building_type_control="own_dwelling", **_TIER2)


def test_cell_error_table_counts_donors_whose_tenure_and_building_type_were_completed(tmp_path):
    """The households are counted by the attributes PopulationSim balanced on, not by the survey answers.

    Defect caught: the table rebuilt the donors from the survey files without the completion of the stage, so a
    household whose donor gave no tenure or building type counted in none of these controls.
    """
    from braunschweig.popsim.building_type_targets import SURROUNDINGS_COLUMNS

    seed = pd.DataFrame({"H_ID": [1, 2], "haustyp": [1, 3], "H_MIETE": [2, 1],
                         "haustyp_raw": [95, 3], "H_MIETE_raw": [2, 9]})
    fields = [f"{name}_ZENSUS100m" for name in SURROUNDINGS_COLUMNS]
    _write_batch(tmp_path / "batch_000", seed, _SEED_PERSONS, [1, 2, 2], dict.fromkeys(fields, 1))

    realised = ce.cell_error_table(tmp_path, building_type_control="surroundings", **_TIER2).set_index("control")[
        "realised"]

    building = [field for field in fields if field.startswith("building_type")]
    tenure = [field for field in fields if "Tenure" in field]
    assert len(building) == 2 and len(tenure) == 4
    assert realised[building].sum() == realised[tenure].sum() == 3


def test_cell_error_table_reads_the_seed_of_each_batch(tmp_path):
    """Two batches with different seeds: the same donor id is an owner in the first and a renter in the second."""
    targets = {"EigentuemerHH_Tenure_100m_Gitter_ZENSUS100m": 1, "MieterHH_Tenure_100m_Gitter_ZENSUS100m": 1}
    for number, tenure in enumerate((2, 1)):
        _write_batch(tmp_path / f"batch_{number:03d}", pd.DataFrame({"H_ID": [1], "haustyp": [1], "H_MIETE": [tenure]}),
                     _SEED_PERSONS, [1], targets)
    table = ce.cell_error_table(tmp_path, building_type_control="own_dwelling", **_TIER2)
    realised = table.set_index(["batch", "control"])["realised"]
    owner, renter = targets
    assert realised[("batch_000", owner)] == 1 and realised[("batch_000", renter)] == 0
    assert realised[("batch_001", owner)] == 0 and realised[("batch_001", renter)] == 1


def test_cell_error_table_raises_on_a_donor_or_seed_that_is_missing(tmp_path):
    seed = pd.DataFrame({"H_ID": [1], "haustyp": [1], "H_MIETE": [2]})
    _write_batch(tmp_path / "batch_000", seed, _SEED_PERSONS, [1, 7],
                 {"EigentuemerHH_Tenure_100m_Gitter_ZENSUS100m": 1})
    with pytest.raises(ValueError, match="batch_000.*not in the seed"):
        ce.cell_error_table(tmp_path, building_type_control="own_dwelling", **_TIER2)
    (tmp_path / "batch_000" / "data" / "seed_persons.csv").unlink()
    with pytest.raises(FileNotFoundError, match="seed_persons.csv"):
        ce.cell_error_table(tmp_path, building_type_control="own_dwelling", **_TIER2)
