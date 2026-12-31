"""The register stage of regular work locations (issue #203): assembly, fail-fast rules, token, sink in the DAG.

The stage runs through its real ``configure`` / ``execute`` on hand-built frames with a stub synpp context that
refuses any stage or config key ``configure`` did not declare (the ExecuteContext contract). The allocation and role
rules have their own tests (``tests/test_regular_work_allocation.py``, ``tests/test_regular_work_roles.py``,
``tests/test_regular_fixed_workplace.py``); here the contract is the wiring: which frame feeds which rule, the
register rows per residence group, the bound, the report and the cache token.
"""
from __future__ import annotations

import hashlib
import json
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.synthesis.commute_day import output_day as OUTPUT  # noqa: E402
from braunschweig.synthesis.regular_locations import output as REGISTER  # noqa: E402
from braunschweig.synthesis.regular_locations import stage as STAGE  # noqa: E402

BS, WOB = "03101000", "03103000"
SITE = "vw_wolfsburg_stammwerk"


# --------------------------------------------------------------------------- stub context


class _ConfigureRecorder:
    """synpp ConfigurationContext: ``config(name, default)`` declares and returns the effective value."""

    def __init__(self, config):
        self._config = config
        self.stages = []
        self.config_keys = {}

    def stage(self, name, *args, **kwargs):
        self.stages.append(name)

    def config(self, name, *args, **kwargs):
        if name not in self.config_keys:
            self.config_keys[name] = args[0] if args else kwargs.get("default")
        return self._config.get(name, self.config_keys[name])


class _ExecuteContext:
    """synpp ExecuteContext: ``stage(name)``, one-argument ``config(name)`` and ``path()``, declared names only."""

    def __init__(self, recorder, stages, path):
        self._recorder = recorder
        self._stages = stages
        self._path = str(path)

    def stage(self, name, *args, **kwargs):
        assert name in self._recorder.stages, f"stage {name!r} was not declared in configure()"
        return self._stages[name]

    def config(self, name, *args, **kwargs):
        assert not args and not kwargs, "ExecuteContext.config takes the key alone"
        assert name in self._recorder.config_keys, f"config {name!r} was not declared in configure()"
        return self._recorder.config(name)

    def path(self):
        return self._path


# --------------------------------------------------------------------------- frames


_MID_COLUMNS = ["H_ID", "P_ID", "P_TAET", "P_GEW", "P_ARB_ENTF", "P_ARB_VM2_G"]


def _mid_file(directory: Path, rows=None, legs=()) -> Path:
    """MiD persons and trip tables: donors (10, 1..4); (10, 2) reports no fixed workplace (996), the others a
    distance; every donor reports a weekday (kernwo 2). ``legs``: (H_ID, P_ID, W_ZWECK) rows of the trip table."""
    rows = rows if rows is not None else [(10, 1, 1, 1.0, 12, 0), (10, 2, 1, 1.0, 996, 1), (10, 3, 1, 1.0, 25, 0),
                                          (10, 4, 1, 1.0, 30, 0)]
    with_kernwo = bool(rows) and len(rows[0]) == len(_MID_COLUMNS) + 1
    mid = pd.DataFrame(rows, columns=_MID_COLUMNS + (["kernwo"] if with_kernwo else []))
    if not with_kernwo:
        mid["kernwo"] = 2
    directory.mkdir(parents=True, exist_ok=True)
    mid.to_csv(directory / "MiD2023_Personen.csv", index=False)
    pd.DataFrame(list(legs), columns=["H_ID", "P_ID", "W_ZWECK"]).to_csv(directory / "MiD2023_Wege.csv", sep=";",
                                                                          index=False)
    return directory


def _frames(*, incommuter_ids=(100,), incommuter_locations=("w_bs_2",), alias_location_1="w_bs_1",
            households=(1, 1, 2, 2), od=None, places_missing=(), wob_employees=(10.0, 10.0),
            employed=(True, True, True, True), taet=(1.0, 1.0, 1.0, 1.0), extra_resident=None):
    """Residents 1 (own-workplace day at the alias location), 2 (donor without a fixed workplace), 3 (business
    visit at the VW plant only) and 5 (employed, no work trip); in-commuters at their modelled workplace.
    ``extra_resident``: ``(employed, P_TAET)`` of a resident 6 in household 2 without trips (MiD donor (10, 5))."""
    persons = pd.DataFrame({
        "person_id": [1, 2, 3, 5], "household_id": list(households), "employed": list(employed),
        "P_TAET": list(taet), "H_ID": [10, 10, 10, 10], "P_ID": [1, 2, 3, 4],
    })
    if extra_resident is not None:
        persons.loc[len(persons)] = {"person_id": 6, "household_id": 2, "employed": extra_resident[0],
                                     "P_TAET": extra_resident[1], "H_ID": 10, "P_ID": 5}
    trips = pd.DataFrame({
        "person_id": [1, 1, 3, 3], "preceding_purpose": ["home", "work", "home", "work"],
        "following_purpose": ["work", "home", "work", "home"], "to_own_workplace": [True, False, False, False],
    })
    # The alias frame's commune_id is the DESTINATION municipality of the location.
    df_work = pd.DataFrame({"person_id": [1, 3], "commune_id": [BS if alias_location_1.startswith("w_bs") else WOB, WOB],
                            "location_id": [alias_location_1, "w_wob_1"]})
    homes = pd.DataFrame({"household_id": [1, 2], "departement_id": ["03101", "03101"], "commune_id": [BS, BS],
                          "iris_id": [BS, BS]})
    od_work = od if od is not None else pd.DataFrame(
        {"origin_id": [BS, BS, WOB], "destination_id": [BS, WOB, WOB], "weight": [0.5, 0.5, 1.0]})
    workplaces = pd.DataFrame({
        "location_id": ["w_bs_1", "w_bs_2", "w_wob_1", "w_wob_2"], "commune_id": [BS, BS, WOB, WOB],
        "employees": [10.0, 10.0, *wob_employees], "building_id": pd.array([1, 2, 3, 4], dtype="Int64"),
        "fake": [False, False, False, False], "iris_id": [BS, BS, WOB, WOB],
    })
    places = pd.DataFrame({"location_id": ["w_bs_1", "w_bs_2", "w_wob_1", "w_wob_2"],
                           "site_id": ["", "", SITE, SITE]})
    places = places[~places["location_id"].isin(places_missing)]
    incommuters = {
        "persons": pd.DataFrame({"person_id": list(incommuter_ids), "work_location_id": list(incommuter_locations)}),
        "validation": pd.DataFrame({"ars5": [3154] * len(incommuter_ids)}),  # int: the leading zero is lost
    }
    states = pd.DataFrame({"person_id": [1, 3, 5], "commute_day_state": ["at_workplace", "at_workplace", "home"]})
    absence = pd.DataFrame({"person_id": [1, 2, 3, 5], "day_absence_state": ["present"] * 4})
    return {
        STAGE.ENRICHED_STAGE: persons, STAGE.TRIPS_STAGE: trips,
        STAGE.PRIMARY_LOCATIONS_STAGE: (df_work, pd.DataFrame()), STAGE.HOME_ZONES_STAGE: homes,
        STAGE.OD_STAGE: (od_work, pd.DataFrame()), STAGE.WORK_LOCATIONS_STAGE: workplaces,
        STAGE.PLACES_STAGE: places, STAGE.INCOMMUTERS_STAGE: incommuters,
        STAGE.STATE_STAGE: {"states": states}, STAGE.ABSENCE_STAGE: {"absence": absence},
    }


def _run(tmp_path, *, config=None, mid_rows=None, mid_legs=(), mutate=None, **frame_options):
    """Run configure + execute; ``mutate(frames)`` may edit the stage inputs in place before execute."""
    settings = {"random_seed": 1234, "cordon_enabled": True,
                STAGE.KEY_MID: str(_mid_file(tmp_path / "mid", mid_rows, mid_legs)), **(config or {})}
    recorder = _ConfigureRecorder(settings)
    STAGE.configure(recorder)
    out = tmp_path / "stage"
    out.mkdir(exist_ok=True)
    frames = _frames(**frame_options)
    if mutate is not None:
        mutate(frames)
    return STAGE.execute(_ExecuteContext(recorder, frames, out)), out


def _rows(register):
    return register.set_index("person_id")


# --------------------------------------------------------------------------- assembly


def test_register_has_one_row_per_resident_and_incommuter(tmp_path):
    result, out = _run(tmp_path)
    register = result["register"]
    assert list(register["person_id"]) == [1, 2, 3, 5, 100]
    rows = _rows(register)
    assert list(rows["residence_group"]) == ["resident"] * 4 + ["incommuter"]
    assert list(rows["work_assignment_source"]) == [
        "fixed_day_location", "none", "supplementary_gravity", "supplementary_gravity", "incommuter"]
    # The MiD answer reached the register: donor (10, 2) reported "no fixed workplace" -> no site, no draw.
    assert rows.loc[2, "work_resolution"] == "no_fixed_workplace"
    assert rows.loc[2, "fixed_workplace_evidence"] == "reported"
    assert pd.isna(rows.loc[2, "work_regular_location_id"])
    # The business visitor keeps the visit as day location (and its site) but is drawn like person 5.
    assert rows.loc[3, "work_day_trip"] == "business_only" and rows.loc[3, "work_day_site_id"] == SITE
    for person in (3, 5):
        assert rows.loc[person, "work_regular_location_id"] in {"w_bs_1", "w_bs_2", "w_wob_1", "w_wob_2"}
        assert rows.loc[person, "work_resolution"] == "building"
    # In-commuters: taken over as modelled, origin Kreis with its leading zero, state not observed.
    assert rows.loc[100, "work_regular_location_id"] == rows.loc[100, "work_day_location_id"] == "w_bs_2"
    assert rows.loc[100, "home_district"] == "03154" and rows.loc[100, "fixed_workplace_state"] == "not_observed"
    assert rows.loc[100, "work_role_source"] == REGISTER.INCOMMUTER_ROLE_SOURCE == "incommuter"
    assert rows.loc[1, "home_district"] == "03101" and rows.loc[1, "commute_day_state"] == "at_workplace"
    assert rows.loc[1, "work_regular_zone_id"] == BS
    # The report holds the counts per residence group.
    report = json.loads((out / STAGE.REPORT_NAME).read_text(encoding="utf-8"))
    assert report["counts"]["resident"]["work_assignment_source"] == {
        "fixed_day_location": 1, "none": 1, "supplementary_gravity": 2}
    assert report["counts"]["incommuter"]["rows"] == 1
    assert report["residents_with_regular_location_due"] == 3


def test_an_id_in_both_groups_raises(tmp_path):
    with pytest.raises(ValueError, match="both residents and in-commuters"):
        _run(tmp_path, incommuter_ids=(2,))


def test_fixed_rows_keep_the_final_alias_location(tmp_path):
    # The final assignment (after the workplace exchange) put person 1 at the VW plant: the register follows it.
    result, _ = _run(tmp_path, alias_location_1="w_wob_2", od=pd.DataFrame(
        {"origin_id": [BS, BS, WOB], "destination_id": [BS, WOB, WOB], "weight": [0.5, 0.5, 1.0]}))
    rows = _rows(result["register"])
    assert rows.loc[1, "work_regular_location_id"] == "w_wob_2"
    assert rows.loc[1, "work_site_id"] == SITE and rows.loc[1, "work_regular_zone_id"] == WOB


def test_location_without_place_row_leaves_site_null_and_warns(tmp_path, caplog):
    with caplog.at_level(logging.WARNING, logger=STAGE.logger.name):
        result, _ = _run(tmp_path, places_missing=("w_wob_1",))
    rows = _rows(result["register"])
    assert pd.isna(rows.loc[3, "work_day_site_id"])
    # Counted per residence group, never pooled: the resident business visitor's day location w_wob_1 has no places
    # row; residents look up 3 regular (1, 3, 5) and 2 day locations (1, 3), the in-commuter one of each (w_bs_2).
    lookup = result["diagnostics"]["site_lookup_unavailable"]
    assert lookup["resident"]["day_locations"] == 1 and lookup["resident"]["looked_up"] == 5
    assert lookup["incommuter"] == {"regular_locations": 0, "day_locations": 0, "looked_up": 2}
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) >= 1


def test_fixed_workplace_source_none_marks_not_observed(tmp_path):
    result, _ = _run(tmp_path, config={STAGE.KEY_FIXED_WORKPLACE_SOURCE: "none"})
    rows = _rows(result["register"])
    residents = rows[rows["residence_group"] == "resident"]
    assert set(residents["fixed_workplace_state"]) == {"not_observed"}
    assert residents["fixed_workplace_evidence"].isna().all()
    # Without the MiD answer person 2 is no longer excluded: it is drawn like every other role holder.
    assert rows.loc[2, "work_assignment_source"] == "supplementary_gravity"


def test_incommuters_count_as_present_in_the_building_residual(tmp_path):
    # Every resident works in WOB (the only OD destination); w_wob_1 carries 3/4 of the weight. Person 1 (fixed) and
    # nine in-commuters already sit there: T = 10 + 3, target 9.75 at w_wob_1 below the 10 present, so the three
    # drawn residents (2, 3, 5) all go to w_wob_2. Without the in-commuters (T = 4, residual 2 : 1) all three land
    # at w_wob_2 with a probability of only (1/3)^3.
    result, _ = _run(tmp_path, config={STAGE.KEY_FIXED_WORKPLACE_SOURCE: "none"},
                     incommuter_ids=tuple(range(100, 109)), incommuter_locations=("w_wob_1",) * 9,
                     alias_location_1="w_wob_1", wob_employees=(30.0, 10.0),
                     od=pd.DataFrame({"origin_id": [BS], "destination_id": [WOB], "weight": [1.0]}))
    rows = _rows(result["register"])
    assert set(rows.loc[[2, 3, 5], "work_regular_location_id"]) == {"w_wob_2"}


def test_unresolved_above_the_bound_raises(tmp_path):
    # Household 3 has no home zone: person 5 is unresolved (1 of 3 residents due), far above 1 %.
    with pytest.raises(ValueError, match="nothing is written"):
        _run(tmp_path, households=(1, 1, 2, 3))
    assert not (tmp_path / "stage" / STAGE.REPORT_NAME).exists()


#: Weight of the one answering weekday donor without a fixed workplace: the overall share w / (4 + w) is ~2.5e-10, so
#: a resident drawn with it gets "fixed" except with that probability, and the counts below are certain.
_TINY_WEIGHT = 1e-9
_ROLE_HOLDER_MID = [  # (H_ID, P_ID, P_TAET, P_GEW, P_ARB_ENTF, P_ARB_VM2_G, kernwo)
    (10, 1, 1, 1.0, 1110, 110, 2),  # resident 1 (own-workplace trip): not asked -> cell P_TAET 1 x own day (0.0)
    (10, 2, 1, _TINY_WEIGHT, 996, 1, 2),  # resident 2: reported no fixed workplace
    (10, 3, 2, 1.0, 1110, 110, 2),  # resident 3 (P_TAET 2, business visit only): not asked -> cell 2 x other day
    (10, 4, 11, 1.0, 4404, 404, 2),  # resident 5 (P_TAET 11, no role): not asked -> overall share, discarded
    (10, 5, 3, 1.0, 1110, 110, 2),  # resident 6 (P_TAET 3, no answering donor): not asked -> overall share
    (30, 1, 1, 1.0, 4, 0, 3), (30, 2, 1, 1.0, 6, 0, 1),  # P_TAET 1 with an own-workplace leg: both fixed
    (20, 1, 2, 1.0, 5, 0, 2),  # P_TAET 2 without an own-workplace leg: both fixed, the second ticks "no fixed
    (20, 2, 2, 1.0, 8, 1, 2),  # workplace" in the mode item (the one disagreement)
    (40, 1, 2, 1.0, 996, 1, 6),  # a Saturday reporter: left out of every share (counted, cell 2 x other day: 1/3)
]
_ROLE_HOLDER_LEGS = [(30, 1, 1), (30, 1, 7), (30, 2, 1), (20, 1, 2)]  # (H_ID, P_ID, W_ZWECK)


def test_report_and_sidecar_count_the_fixed_workplace_state_of_role_holders(tmp_path):
    result, out = _run(tmp_path, mid_rows=_ROLE_HOLDER_MID, mid_legs=_ROLE_HOLDER_LEGS,
                       config={STAGE.KEY_MIN_GROUP_RESPONDENTS: 2},
                       employed=(True, True, True, False), taet=(1.0, 1.0, 2.0, 11.0), extra_resident=(True, 3.0))
    report = json.loads((out / STAGE.REPORT_NAME).read_text(encoding="utf-8"))
    sidecar_path = tmp_path / "sidecar"
    sidecar_path.mkdir()
    REGISTER.write_register(result["register"], result["diagnostics"], str(sidecar_path), "")
    sidecar = json.loads((sidecar_path / "regular_locations.json").read_text(encoding="utf-8"))
    overall = _TINY_WEIGHT / (4 + _TINY_WEIGHT)
    code_1 = _TINY_WEIGHT / (2 + _TINY_WEIGHT)
    for block in (report["fixed_workplace"], sidecar["diagnostics"]["fixed_workplace"]):
        # Role holders 1, 2, 3, 6; resident 5 (no role, imputed with the overall share) is not counted. Resident 1
        # takes its own-day cell because its model day holds the own-workplace trip.
        counts = {k: v for k, v in block.items() if k not in ("cells", "shares", "overall_share")}
        assert counts == {
            "source": "mid", "role_holders": 4, "reported_fixed": 0, "reported_no_fixed_workplace": 1,
            "imputed_fixed": 3, "imputed_no_fixed_workplace": 0, "imputed_with_group_and_day_share": 2,
            "imputed_with_group_share": 0, "imputed_with_overall_share": 1, "employed_code_imputed": 3,
            "employed_code_imputed_with_group_share": 0, "employed_code_imputed_with_overall_share": 1,
            "min_group_respondents": 2, "answering_donors": 6, "answering_employed_weekday_donors": 5,
            "mode_item_disagreements": 1,
        }
        assert block["overall_share"] == pytest.approx(overall)
        cells = {(row["P_TAET"], row["own_workplace_day"]): row for row in block["cells"]}
        assert len(cells) == 12
        assert cells[(1, True)] == {"P_TAET": 1, "own_workplace_day": True, "respondents": 2, "share": 0.0,
                                    "share_source": "group_and_day"}
        assert cells[(1, False)]["respondents"] == 1 and cells[(1, False)]["share_source"] == "group"
        assert cells[(1, False)]["share"] == pytest.approx(code_1)
        assert cells[(2, False)] == {"P_TAET": 2, "own_workplace_day": False, "respondents": 2, "share": 0.0,
                                     "share_source": "group_and_day"}
        assert cells[(2, True)] == {"P_TAET": 2, "own_workplace_day": True, "respondents": 0, "share": 0.0,
                                    "share_source": "group"}
        for code in (3, 4, 6, 8):
            for own_day in (False, True):
                assert cells[(code, own_day)]["share_source"] == "overall"
                assert cells[(code, own_day)]["share"] == pytest.approx(overall)
        shares = {row["P_TAET"]: row for row in block["shares"]}
        assert sorted(shares) == [1, 2, 3, 4, 6, 8]
        assert shares[1]["respondents"] == 3 and shares[1]["share"] == pytest.approx(code_1)
        assert shares[2] == {"P_TAET": 2, "respondents": 2, "share": 0.0, "share_source": "group"}
        assert all(shares[code]["share_source"] == "all_employed_fallback" for code in (3, 4, 6, 8))
    # The allocation: fixed resident 1 sits on the OD cell BS -> BS; no cell holds more fixed persons than expected.
    for balance in (report["balance"], sidecar["diagnostics"]["balance"]):
        assert (balance["fixed_on_od"], balance["fixed_off_od"]) == (1, 0)
        assert (balance["overfilled_cells"], balance["fixed_above_expectation"]) == (0, 0.0)


def test_fixed_workplace_block_without_the_mid(tmp_path):
    result, _ = _run(tmp_path, config={STAGE.KEY_FIXED_WORKPLACE_SOURCE: "none"})
    assert result["diagnostics"]["fixed_workplace"] == {"source": "none", "role_holders": 4, "not_observed": 4}


def _duplicate(stage, part, key, column, value):
    """``mutate`` hook: append a copy of the first row of a stage frame, ``column`` set to ``value`` (None: as is)."""
    def mutate(frames):
        container = frames[stage]
        frame = container[part] if part is not None else container
        extra = frame.iloc[[0]].copy()
        if value is not None:
            extra[column] = value
        frame = pd.concat([frame, extra], ignore_index=True)
        if part is not None:
            container[part] = frame
        else:
            frames[stage] = frame
    return mutate


_DUPLICATED_INPUTS = [
    # (stage, part of its output, key, value column, conflicting value, diagnostics key, name in the error)
    (STAGE.STATE_STAGE, "states", "person_id", "commute_day_state", "home", "commute_day_states", "commute-day states"),
    (STAGE.ABSENCE_STAGE, "absence", "person_id", "day_absence_state", "absent", "day_absence_states",
     "day-absence states"),
    (STAGE.HOME_ZONES_STAGE, None, "household_id", "commune_id", WOB, "home_zones", "home zones"),
]


@pytest.mark.parametrize("stage, part, key, column, conflict, counted, name", _DUPLICATED_INPUTS)
def test_identical_duplicate_input_rows_are_dropped_and_counted(tmp_path, stage, part, key, column, conflict,
                                                                 counted, name):
    result, out = _run(tmp_path, mutate=_duplicate(stage, part, key, column, None))
    assert result["diagnostics"]["identical_duplicates_dropped"][counted] == 1
    report = json.loads((out / STAGE.REPORT_NAME).read_text(encoding="utf-8"))
    assert report["identical_duplicates_dropped"][counted] == 1
    assert list(result["register"]["person_id"]) == [1, 2, 3, 5, 100]


@pytest.mark.parametrize("stage, part, key, column, conflict, counted, name", _DUPLICATED_INPUTS)
def test_conflicting_duplicate_input_rows_raise(tmp_path, stage, part, key, column, conflict, counted, name):
    with pytest.raises(ValueError, match=f"{name}.* 1 {key}"):
        _run(tmp_path, mutate=_duplicate(stage, part, key, column, conflict))


def test_taz_path_reads_the_home_taz_and_the_day_work_taz(tmp_path):
    # Two TAZ in Braunschweig (T1, T2) and one in Wolfsburg (T3). Household 1 lies inside T1 (point in polygon);
    # household 2 lies in no TAZ and takes the nearest TAZ of its Kreis, T2. The OD sends T2 only to T2, so residents
    # 3 and 5 (household 2) are drawn to w_bs_2; resident 1 stays at its day location w_bs_1, whose zone is read from
    # the alias column work_taz_id (T1). With commune_id read instead, resident 1 would sit off every OD cell and the
    # allocation would raise.
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point, box

    taz = gpd.GeoDataFrame({"taz_id": ["T1", "T2", "T3"], "commune_id": [BS, BS, WOB],
                            "kreis": ["03101", "03101", "03103"]},
                           geometry=[box(0, 0, 10, 10), box(10, 0, 20, 10), box(100, 0, 110, 10)], crs="EPSG:25832")
    home_points = gpd.GeoDataFrame({"household_id": [1, 2]}, geometry=[Point(5, 5), Point(25, 5)], crs="EPSG:25832")

    def mutate(frames):
        df_work, df_education = frames[STAGE.PRIMARY_LOCATIONS_STAGE]
        df_work = df_work.assign(work_taz_id=["T1", "T3"])
        frames[STAGE.PRIMARY_LOCATIONS_STAGE] = (df_work, df_education)
        frames[STAGE.WORK_LOCATIONS_STAGE] = frames[STAGE.WORK_LOCATIONS_STAGE].assign(taz_id=["T1", "T2", "T3", "T3"])
        frames[STAGE.HOME_LOCATIONS_STAGE] = home_points
        frames[STAGE.TAZ_STAGE] = taz

    od = pd.DataFrame({"origin_id": ["T1", "T1", "T2"], "destination_id": ["T1", "T3", "T2"],
                       "weight": [0.5, 0.5, 1.0]})
    result, _ = _run(tmp_path, config={"taz_work_location_choice": True}, od=od, mutate=mutate)
    rows = _rows(result["register"])
    assert (rows.loc[1, "work_regular_location_id"], rows.loc[1, "work_regular_zone_id"]) == ("w_bs_1", "T1")
    for person in (3, 5):
        assert (rows.loc[person, "work_regular_location_id"], rows.loc[person, "work_regular_zone_id"]) == (
            "w_bs_2", "T2")
    diagnostics = result["diagnostics"]
    assert (diagnostics["home_taz_primary"], diagnostics["home_taz_fallback"]) == (1, 1)
    assert (diagnostics["balance"]["fixed_on_od"], diagnostics["balance"]["fixed_off_od"]) == (1, 0)


@pytest.mark.parametrize("value, expected", [
    ("03101000", "03101"), (3101000, "03101"), (3154, "03154"), ("031540000000", "03154"),
    ("03154", "03154"), (None, None),
])
def test_district_code_keeps_its_leading_zero(value, expected):
    code = STAGE.district_codes([value]).iloc[0]
    assert (pd.isna(code) and expected is None) or code == expected


def test_district_code_rejects_a_non_code():
    with pytest.raises(ValueError, match="no digit code"):
        STAGE.district_codes(["EXT03154"])


# --------------------------------------------------------------------------- configuration and token


def test_building_potentials_off_raises_naming_the_switch():
    with pytest.raises(ValueError) as error:
        STAGE.configure(_ConfigureRecorder({"random_seed": 1, "work_building_potentials": False}))
    assert "work_building_potentials" in str(error.value) and STAGE.KEY_ENABLED in str(error.value)


def test_unknown_fixed_workplace_source_raises():
    with pytest.raises(ValueError, match="fixed_workplace_source"):
        STAGE.configure(_ConfigureRecorder({"random_seed": 1, STAGE.KEY_FIXED_WORKPLACE_SOURCE: "census"}))


def test_keys_and_stage_names_match_the_synthesis_output():
    recorder = _ConfigureRecorder({"random_seed": 1})
    STAGE.configure(recorder)
    assert STAGE.KEY_ENABLED == OUTPUT.KEY_REGULAR_LOCATIONS_ENABLED
    assert STAGE.DEFAULT_ENABLED == OUTPUT.DEFAULT_REGULAR_LOCATIONS_ENABLED
    assert (STAGE.STATE_STAGE, STAGE.ABSENCE_STAGE) == (OUTPUT.STATE_STAGE, OUTPUT.ABSENCE_STAGE)
    assert recorder.config_keys[STAGE.KEY_COMMUTE_DAY_STATE_ENABLED] is OUTPUT.DEFAULT_ENABLED
    assert recorder.config_keys[STAGE.KEY_DAY_ABSENCE_ENABLED] is OUTPUT.DEFAULT_DAY_ABSENCE_ENABLED
    # The stage works from its declared defaults alone.
    assert recorder.config_keys[STAGE.KEY_FIXED_WORKPLACE_SOURCE] == "mid"
    assert recorder.config_keys[STAGE.KEY_MAX_UNRESOLVED_SHARE] == 0.01
    assert recorder.config_keys[STAGE.KEY_MIN_GROUP_RESPONDENTS] == 30


def test_validate_hashes_the_helpers_and_the_mid_person_file(tmp_path):
    mid_dir = _mid_file(tmp_path / "mid")
    recorder = _ConfigureRecorder({"random_seed": 1, STAGE.KEY_MID: str(mid_dir)})
    STAGE.configure(recorder)
    token = STAGE.validate(_ExecuteContext(recorder, {}, tmp_path))
    expected = hashlib.sha256((mid_dir / "MiD2023_Personen.csv").read_bytes()).hexdigest()
    assert token["mid_persons_file"] == expected
    assert token["mid_trips_file"] == hashlib.sha256((mid_dir / "MiD2023_Wege.csv").read_bytes()).hexdigest()
    for name in ("roles", "fixed_workplace", "work_allocation", "output", "stage"):
        assert f"braunschweig.synthesis.regular_locations.{name}" in token["modules"]

    none = _ConfigureRecorder({"random_seed": 1, STAGE.KEY_FIXED_WORKPLACE_SOURCE: "none"})
    STAGE.configure(none)
    assert STAGE.KEY_MID not in none.config_keys
    token = STAGE.validate(_ExecuteContext(none, {}, tmp_path))
    assert token["mid_persons_file"] is None and token["mid_trips_file"] is None


# --------------------------------------------------------------------------- the production DAG


def test_register_reaches_the_simulation_only_through_the_vehicle_stage(production_stage_graph):
    # The vehicle stage reads the workplaces to draw the holder of a car (fleet_holder_first_enabled, #910). The register
    # must not change the day of a person: without that edge it stays a sink.
    # The production graph (configure of every stage, no execution) is built once per session in
    # tests/conftest.py and shared with the other tests that need the production registry.
    graph = production_stage_graph
    register = "braunschweig.synthesis.regular_locations.stage"
    assert register in graph["nodes"]
    vehicles = "braunschweig.synthesis.vehicles.cars.household"
    assert sorted(target for source, target in graph["edges"] if source == register) == [vehicles, "synthesis.output"]
    parents = {}
    for source, target in graph["edges"]:
        if (source, target) != (register, vehicles):
            parents.setdefault(target, set()).add(source)
    population = "matsim.scenario.population"
    assert population in graph["nodes"]
    ancestors, frontier = set(), [population]
    while frontier:
        for parent in parents.get(frontier.pop(), ()):
            if parent not in ancestors:
                ancestors.add(parent)
                frontier.append(parent)
    assert register not in ancestors


def test_legacy_day_without_routed_levels_preserves_work_only_register(tmp_path):
    result, _ = _run(tmp_path, config={"education_gravity_enabled": True, STAGE.flows.KEY_FLOWS_ENABLED: False})
    assert "education_reports" not in result and tuple(result["register"].columns) == REGISTER.REGISTER_COLUMNS


def test_register_uses_day_allocation_defaults():
    day = _ConfigureRecorder({})
    STAGE.gravity.configure(day)
    register = _ConfigureRecorder({"education_gravity_enabled": True})
    STAGE.configure(register)
    for key in ("education_gravity_slope_by_level", "education_gravity_max_radius_km_by_level",
                "education_gravity_slope_by_level_rs7", "education_bbs_share", "education_bbs_share_by_age",
                "education_bbs_share_by_age_path", "data_path", STAGE.gravity.KEY_OD_TABLE_PATH,
                STAGE.gravity.KEY_FIT_TOLERANCE, STAGE.gravity.KEY_FIT_MAX_ITERATIONS):
        assert register.config_keys[key] == day.config_keys[key], key


def test_education_token_tracks_external_tables(tmp_path):
    settings = {STAGE.KEY_FIXED_WORKPLACE_SOURCE: "none", "education_gravity_enabled": True,
                "data_path": str(tmp_path), STAGE.gravity.KEY_OD_TABLE_PATH: "stock.csv",
                "education_bbs_share_by_age_path": "age.csv"}
    recorder = _ConfigureRecorder(settings)
    STAGE.configure(recorder)
    ctx = _ExecuteContext(recorder, {}, tmp_path)
    stock = tmp_path / "stock.csv"
    stock.write_text("first", encoding="utf-8")
    initial = STAGE.validate(ctx)
    assert initial["bbs_shares"] is None
    stock.write_text("second", encoding="utf-8")
    (tmp_path / "age.csv").write_text("share", encoding="utf-8")
    changed = STAGE.validate(ctx)
    assert changed["university_stock"] != initial["university_stock"] and changed["bbs_shares"]
    for module in ("education_roles", "school_allocation", "university_allocation"):
        assert f"braunschweig.synthesis.regular_locations.{module}" in changed["modules"]


@pytest.fixture
def education_export():
    import gzip

    import geopandas as gpd
    from matsim.scenario import population
    from tests.test_commute_day_consumers import _writer_context, _writer_frames
    from tests.test_population_writer_portal_gate import _Context

    def export(directory, enabled, flows_enabled=True, course_visits=None):
        directory.mkdir(exist_ok=True)
        frames = _frames()
        day = _writer_frames()
        persons = day[OUTPUT.ENRICHED_STAGE].assign(
            P_TAET=[1, 9, 8], hts_household_id=[10, 10, 20], household_income_eur=2600.)
        trips = day[OUTPUT.DAY_TRIPS_STAGE].assign(mode="walk", to_own_workplace=[True, False, False, False])
        trips = trips.replace({"preceding_purpose": {"shop": "education"}, "following_purpose": {"shop": "education"}})
        assignment_trips = trips.copy()
        day[OUTPUT.DAY_ACTIVITIES_STAGE] = day[OUTPUT.DAY_ACTIVITIES_STAGE].replace({"purpose": {"shop": "education"}})
        locations = day["synthesis.population.spatial.locations"].copy()
        locations["location_id"] = -1
        locations.loc[locations.person_id.eq(1) & locations.activity_index.eq(1), "location_id"] = "w_bs_1"
        locations.loc[locations.person_id.eq(3) & locations.activity_index.eq(1), "location_id"] = "school"
        day_school = locations.loc[locations.location_id.eq("school"), ["person_id", "geometry", "location_id"]]
        # In the course cases the primary assignment survives both kinds of finished day.
        routed_level = "grundschule"
        if course_visits is not None:
            from synthesis.population import activities

            routed_level = "adult_education"
            persons.loc[persons.person_id.eq(3), ["age", "P_TAET"]] = [42, 1]
            absence = frames[STAGE.ABSENCE_STAGE]["absence"].copy()
            if course_visits == 0:
                absence.loc[absence.person_id.eq(3), "day_absence_state"] = "absent_household"
                trips = trips.loc[trips.person_id.ne(3)].copy()
                locations = locations.loc[locations.person_id.ne(3) | locations.activity_index.eq(0)]
            else:
                # The second course follows the first one before the return home.
                middle = trips.loc[trips.person_id.eq(3) & trips.is_last_trip].assign(
                    following_purpose="education", is_last_trip=False, departure_time=36000., arrival_time=36600.)
                trips.loc[trips.person_id.eq(3) & trips.is_last_trip, "trip_index"] = 2
                trips = pd.concat([trips, middle], ignore_index=True).sort_values(["person_id", "trip_index"])
                second = locations.loc[locations.person_id.eq(3) & locations.activity_index.eq(1)].assign(activity_index=2)
                locations.loc[locations.person_id.eq(3) & locations.activity_index.eq(2), "activity_index"] = 3
                locations = pd.concat([locations, second])
            day[OUTPUT.ABSENCE_STAGE] = frames[STAGE.ABSENCE_STAGE] = {"absence": absence}
            activity_inputs = _ConfigureRecorder({})
            activities.configure(activity_inputs)
            stages = {OUTPUT.ENRICHED_STAGE: persons, OUTPUT.TRIPS_STAGE: trips.copy()}
            day[OUTPUT.DAY_ACTIVITIES_STAGE] = activities.execute(_ExecuteContext(activity_inputs, stages, directory))
        day["synthesis.population.spatial.locations"] = locations
        day.update({OUTPUT.ENRICHED_STAGE: persons, OUTPUT.DAY_TRIPS_STAGE: trips})
        frames.update({STAGE.ENRICHED_STAGE: persons, STAGE.TRIPS_STAGE: assignment_trips,
                       STAGE.HOME_LOCATIONS_STAGE: day[OUTPUT.HOME_LOCATIONS_STAGE]})
        work, education = day[OUTPUT.PRIMARY_LOCATIONS_STAGE]
        work = work.assign(location_id="w_bs_1")
        education = day_school.assign(commune_id=BS, routed_level=routed_level, destination_id=None)
        day[OUTPUT.PRIMARY_LOCATIONS_STAGE] = frames[STAGE.PRIMARY_LOCATIONS_STAGE] = (work, education)
        points = day[OUTPUT.HOME_LOCATIONS_STAGE].geometry.iloc[:1]
        school = gpd.GeoDataFrame({"school_id": ["school"], "level": ["grundschule"], "capacity": [10]},
                                  geometry=points, crs=points.crs)
        frames.update({STAGE.SCHOOLS: school, STAGE.KITA: school.rename(columns={"school_id": "location_id"}).iloc[:0],
                       STAGE.REGIOSTAR: pd.DataFrame({"commune_id": [WOB], "regiostar7": [71]}),
                       STAGE.UNIVERSITIES: school.rename(columns={"school_id": "location_id"}).assign(
                           destination_id="campus", scope="local"),
                       STAGE.STUDENTS: {"persons": pd.DataFrame({"person_id": [200], "orig_ars5": ["03154"],
                                                               "destination_id": ["campus"],
                                                               "education_building_id": ["uni"]}),
                                        "activities": pd.DataFrame({"person_id": [200], "activity_index": [1],
                                                                    "purpose": ["education"]}),
                                        "locations": pd.DataFrame({"person_id": [200], "activity_index": [1],
                                                                   "location_id": ["ic_200"]})}})
        settings = {"random_seed": 1234, "cordon_enabled": True, "education_gravity_enabled": True,
                    "data_path": str(REPO / "eqasim-data/data"), STAGE.KEY_EDUCATION: enabled,
                    STAGE.flows.KEY_FLOWS_ENABLED: flows_enabled,
                    "education_gravity_slope_by_level_rs7": {"grundschule": {71: -0.3}},
                    STAGE.KEY_FIXED_WORKPLACE_SOURCE: "none"}
        recorder = _ConfigureRecorder(settings)
        STAGE.configure(recorder)
        assert (STAGE.SCHOOLS in recorder.stages) == (enabled and flows_enabled)
        result = STAGE.execute(_ExecuteContext(recorder, frames, directory))
        output = _writer_context(directory, True, {**day, OUTPUT.REGULAR_LOCATIONS_STAGE: result})
        OUTPUT.execute(output)

        class PopulationContext(_Context):
            def config(self, key):
                return False

            def path(self):
                return str(directory)

            def stage(self, name):
                return raw[name]

        raw = {**day, "synthesis.population.activities": day[OUTPUT.DAY_ACTIVITIES_STAGE],
               "synthesis.population.trips": trips}
        population.execute(PopulationContext(False))
        with gzip.open(directory / "population.xml.gz", "rb") as handle:
            xml = handle.read()
        register = pd.read_parquet(next(directory.glob("*regular_locations.parquet"))).set_index("person_id")
        return register, xml

    return export


def test_education_switch_through_register_output_and_population_xml(tmp_path, education_export):
    off_dir, on_dir = tmp_path / "off", tmp_path / "on"
    off, off_xml = education_export(off_dir, False)
    on, on_xml = education_export(on_dir, True)
    with (on_dir / STAGE.REPORT_NAME).open(encoding="utf-8") as handle:
        education = json.load(handle)["education_allocation"]
    assert education["home_regiostar_missing"] == 1
    assert education["schools"]["grundschule"]["scalar_slope_fallback"] == 1
    assert education["schools"]["grundschule"]["supplements"] == 1
    assert education["university"]["unresolved"] == 0
    assert b"<plan" in off_xml and b"w_bs_1" in off_xml and b"school" in off_xml and on_xml == off_xml
    assert "education_role" not in off and on.loc[2, "education_regular_location_id"] == "school"
    assert on.loc[3, "education_assignment_source"] == "retained" and on.loc[3, "education_day_level_conflict"]
    assert pd.isna(on.loc[2, "education_day_location_id"])
    assert on.loc[200, "education_regular_location_id"] == "uni" and 200 not in off.index
    pd.testing.assert_frame_equal(off, on.loc[off.index, off.columns], check_dtype=False)
    for path in (off_dir / "analysis/regular_locations").glob("work*.csv"):
        previous = path.read_bytes()
        current = (on_dir / path.relative_to(off_dir)).read_bytes()
        assert b"# Register schema version 1;" in previous
        assert b"# Persons in the register:" in previous
        assert current == previous.replace(b"# Register schema version 1;", b"# Register schema version 2;").replace(
            b"# Persons in the register:", b"# Persons in the work population:")
    reports = on_dir / "analysis/regular_locations"
    assert pd.read_csv(reports / "education_adult_course_visits.csv", comment="#").empty
    coverage = pd.read_csv(reports / "education_coverage.csv", comment="#").set_index("residence_group")
    assert coverage.loc["resident", ["eligible", "supplemented", "retained"]].tolist() == [2, 1, 1]
    assert coverage.loc["incommuter", "modelled_incommuter"] == 1
    sites = pd.read_csv(reports / "education_university_by_site.csv", comment="#").set_index("destination_id")
    assert sites.loc["campus", "modelled_incommuter"] == 1

    # Each schema-1 re-export must reproduce the clean work-only register at the same path.
    foreign = reports / "education_notes.csv"
    foreign.write_bytes(b"analyst notes")
    for enabled, flows_enabled in ((False, True), (True, False)):
        if enabled:
            education_export(on_dir, True)
        assert {p.name for p in reports.glob("education_*.csv")} == {*REGISTER.EDUCATION_REPORT_FILES, foreign.name}
        education_export(on_dir, enabled, flows_enabled)
        assert foreign.read_bytes() == b"analyst notes"
        assert {p.name for p in reports.iterdir()} == {*REGISTER.REPORT_FILES, foreign.name}
        for path in [*off_dir.glob("*regular_locations*"), *(off_dir / "analysis/regular_locations").iterdir()]:
            assert (on_dir / path.relative_to(off_dir)).read_bytes() == path.read_bytes()


@pytest.mark.parametrize("visits", [0, 2])
def test_adult_course_visits_follow_exported_activities(tmp_path, education_export, visits):
    register, _ = education_export(tmp_path, True, course_visits=visits)
    assert register.loc[3, "education_day_level"] == "adult_education"
    assert pd.isna(register.loc[3, "education_regular_location_id"])
    assert register.loc[3, "day_absence_state"] == ("present" if visits else "absent_household")
    exported_day = pd.read_csv(next(tmp_path.glob("*activities.csv")), sep=";")
    assert len(exported_day.query("person_id == 3 and purpose == 'education'")) == visits
    report_path = tmp_path / "analysis/regular_locations/education_adult_course_visits.csv"
    header = report_path.read_text(encoding="utf-8").split("residence_group,home_district,visits")[0]
    assert all(term in header for term in ("residents", "adult_education", OUTPUT.DAY_ACTIVITIES_STAGE,
                                           "one visit per education activity"))
    report = pd.read_csv(report_path, comment="#", dtype={"home_district": str})
    assert report.visits.sum() == visits
    if visits:
        assert report.to_dict("records") == [{"residence_group": "resident", "home_district": "03101", "visits": 2}]
