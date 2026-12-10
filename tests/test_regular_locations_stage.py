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


def _mid_file(directory: Path) -> Path:
    """MiD persons table: donors (10, 1..4); (10, 2) reports no fixed workplace (996), the others a distance."""
    mid = pd.DataFrame({"H_ID": [10, 10, 10, 10], "P_ID": [1, 2, 3, 4], "P_TAET": [1, 1, 1, 1],
                        "P_GEW": [1.0, 1.0, 1.0, 1.0], "P_ARB_ENTF": [12, 996, 25, 30],
                        "P_ARB_VM2_G": [0, 1, 0, 0]})
    directory.mkdir(parents=True, exist_ok=True)
    mid.to_csv(directory / "MiD2023_Personen.csv", index=False)
    return directory


def _frames(*, incommuter_ids=(100,), incommuter_locations=("w_bs_2",), alias_location_1="w_bs_1",
            households=(1, 1, 2, 2), od=None, places_missing=(), wob_employees=(10.0, 10.0)):
    """Residents 1 (own-workplace day at the alias location), 2 (donor without a fixed workplace), 3 (business
    visit at the VW plant only) and 5 (employed, no work trip); in-commuters at their modelled workplace."""
    persons = pd.DataFrame({
        "person_id": [1, 2, 3, 5], "household_id": list(households), "employed": [True, True, True, True],
        "P_TAET": [1.0, 1.0, 1.0, 1.0], "H_ID": [10, 10, 10, 10], "P_ID": [1, 2, 3, 4],
    })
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


def _run(tmp_path, *, config=None, **frame_options):
    settings = {"random_seed": 1234, "cordon_enabled": True,
                STAGE.KEY_MID: str(_mid_file(tmp_path / "mid")), **(config or {})}
    recorder = _ConfigureRecorder(settings)
    STAGE.configure(recorder)
    out = tmp_path / "stage"
    out.mkdir(exist_ok=True)
    return STAGE.execute(_ExecuteContext(recorder, _frames(**frame_options), out)), out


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
    with caplog.at_level(logging.WARNING):
        result, _ = _run(tmp_path, places_missing=("w_wob_1",))
    rows = _rows(result["register"])
    assert pd.isna(rows.loc[3, "work_day_site_id"])
    assert result["diagnostics"]["site_lookup_unavailable"]["day_locations"] == 1
    assert any("site lookup unavailable" in record.getMessage() for record in caplog.records)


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
    for name in ("roles", "fixed_workplace", "work_allocation", "output", "stage"):
        assert f"braunschweig.synthesis.regular_locations.{name}" in token["modules"]

    none = _ConfigureRecorder({"random_seed": 1, STAGE.KEY_FIXED_WORKPLACE_SOURCE: "none"})
    STAGE.configure(none)
    assert STAGE.KEY_MID not in none.config_keys
    assert STAGE.validate(_ExecuteContext(none, {}, tmp_path))["mid_persons_file"] is None


# --------------------------------------------------------------------------- the production DAG


def test_register_is_a_sink_in_the_production_dag():
    # About a minute: synpp resolves the whole production graph (configure of every stage, no execution).
    pytest.importorskip("synpp", reason="DAG extraction needs synpp (eqasim env)")
    from braunschweig.documentation import dag

    graph = dag.extract(str(REPO), "configs/base_bs.yml", "configs/overlays/test_100pct.yml")
    register = "braunschweig.synthesis.regular_locations.stage"
    assert register in graph["nodes"]
    assert [target for source, target in graph["edges"] if source == register] == ["synthesis.output"]
    parents = {}
    for source, target in graph["edges"]:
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
