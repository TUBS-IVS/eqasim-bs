"""Diary plan match + plan-source facts wiring into completed_donor (Task 3, issue #365).

Companion to test_completed_donor_stage.py's byte-identity gate: these tests exercise the
diary_plan_match.reassign_diaryless_plan_sources / diary_facts.attach_plan_source_facts
wiring itself -- a person whose plan source has no realisable MiD diary (anzwege1 == 803
"Person ohne Wegeerfassung" WITH mobil == 1) gets remapped to a matched weekday donor, and
every person carries the eight src_* plan-source fact columns regardless.

The last test in this file closes the loop to the PopulationSim seed (controller ruling
R18): the two 803 populations the match treats differently -- remapped (mobil == 1) and
KEPT (mobil != 1) -- must both survive mid.project_completed_seed's
forbid_no_diary_sources guard, which previously raised on every kept-immobile source and
would have aborted a production run.
"""
import logging

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import completed_donor as cd
from braunschweig.popsim import mid, sources
from braunschweig.popsim.kreis_attribute_control import REGISTRY
from tests.test_completed_donor_stage import _write_mid_attribute_fixture


def _make_one_person_diaryless(mid_dir):
    persons_path = mid_dir / "MiD2023_Personen.csv"
    p = pd.read_csv(persons_path)
    p.loc[p.index[0], "anzwege1"] = 803
    p.loc[p.index[0], "mobil"] = 1
    p.to_csv(persons_path, index=False)
    return int(p.loc[p.index[0], "H_ID"]), int(p.loc[p.index[0], "P_ID"])


def test_diary_match_remaps_803_source_and_reports(tmp_path):
    _write_mid_attribute_fixture(tmp_path)
    hid, pid = _make_one_person_diaryless(tmp_path)
    result = cd.build_completed_donor(tmp_path, random_seed=1, seed_day_filter=None, weekend_plan_match_on=True,
                                      diary_trace_path=tmp_path / "trace.parquet")
    row = result.persons[(result.persons["H_ID"] == hid) & (result.persons["P_ID"] == pid)].iloc[0]
    assert (row["source_H_ID"], row["source_P_ID"]) != (hid, pid)
    assert result.diary_report.counts_by_reason.get("nodiary_mobile", 0) >= 1
    assert (tmp_path / "trace.parquet").exists()
    assert {"src_n_direct_legs", "src_ends_at_home", "src_n_rbw_legs"} <= set(result.persons.columns)


def test_diary_match_off_is_byte_identical_in_sources(tmp_path):
    _write_mid_attribute_fixture(tmp_path)
    _make_one_person_diaryless(tmp_path)
    off = cd.build_completed_donor(tmp_path, random_seed=1, seed_day_filter=None, weekend_plan_match_on=True,
                                   diary_plan_match_on=False)
    ref = cd.build_completed_donor(tmp_path, random_seed=1, seed_day_filter=None, weekend_plan_match_on=True,
                                   diary_plan_match_on=False, exclude_holiday_plan_sources=False)
    pd.testing.assert_frame_equal(off.persons[["H_ID", "P_ID", "source_H_ID", "source_P_ID"]],
                                  ref.persons[["H_ID", "P_ID", "source_H_ID", "source_P_ID"]])
    assert off.diary_report is None


def test_diary_match_requires_mobility_columns(tmp_path):
    """Pins the completed_donor guard itself (not some downstream library KeyError):
    the match string is the config-key hint from completed_donor's own error message,
    not just the column name "mobil" (which could also come from inside
    diary_plan_match's own, differently-worded checks)."""
    _write_mid_attribute_fixture(tmp_path)
    p = pd.read_csv(tmp_path / "MiD2023_Personen.csv").drop(columns=["mobil", "mobil_diff", "feiertag"])
    p.to_csv(tmp_path / "MiD2023_Personen.csv", index=False)
    with pytest.raises(KeyError, match="diary_plan_match: false"):
        cd.build_completed_donor(tmp_path, random_seed=1, seed_day_filter=None, weekend_plan_match_on=True)


def _make_immobile_and_mobile_diaryless(mid_dir):
    """Turn two fixture donors into the two 803 populations of the design spec.

    The FIRST person becomes "not mobile, no diary" (anzwege1 803, mobil 0) and loses
    their Wege rows, which is what an immobile reporting day looks like: diary_plan_match
    KEEPS such a source (REASON_KEEP_IMMOBILE, "zero trips is the observed day"). The
    SECOND becomes "mobile, no diary" (anzwege1 803, mobil 1), which the match REMAPS.
    Returns both (H_ID, P_ID) keys.
    """
    persons_path = mid_dir / "MiD2023_Personen.csv"
    p = pd.read_csv(persons_path)
    p.loc[p.index[0], ["anzwege1", "mobil"]] = [803, 0]
    p.loc[p.index[1], ["anzwege1", "mobil"]] = [803, 1]
    p.to_csv(persons_path, index=False)
    immobile = (int(p.loc[p.index[0], "H_ID"]), int(p.loc[p.index[0], "P_ID"]))
    mobile = (int(p.loc[p.index[1], "H_ID"]), int(p.loc[p.index[1], "P_ID"]))

    wege_path = mid_dir / "MiD2023_Wege.csv"
    w = pd.read_csv(wege_path)
    w = w[~((w["H_ID"] == immobile[0]) & (w["P_ID"] == immobile[1]))]
    w.to_csv(wege_path, index=False)
    return immobile, mobile


def test_kept_immobile_803_source_survives_the_seed_guard_and_seeds_class_zero(tmp_path):
    """End-to-end (ruling R18): completed_donor -> project_completed_seed with the guard on.

    The kept-immobile source must NOT raise (the pre-fix guard raised on ANY surviving
    803, aborting popsim.stage on real data although diary_plan_match was working as
    designed) and must be seeded as class 0 -- its plan is empty, so the control must ask
    for zero trips rather than an age-band imputation. The remapped mobile-803 source must
    not raise either, and no longer carries a diary code at all.
    """
    _write_mid_attribute_fixture(tmp_path)
    immobile, mobile = _make_immobile_and_mobile_diaryless(tmp_path)
    result = cd.build_completed_donor(
        tmp_path, random_seed=1, seed_day_filter=None, weekend_plan_match_on=True,
    )
    persons = result.persons
    immobile_row = persons[(persons["H_ID"] == immobile[0]) & (persons["P_ID"] == immobile[1])].iloc[0]
    mobile_row = persons[(persons["H_ID"] == mobile[0]) & (persons["P_ID"] == mobile[1])].iloc[0]
    # The match keeps the immobile source and remaps the mobile one.
    assert (immobile_row["source_H_ID"], immobile_row["source_P_ID"]) == immobile
    assert (mobile_row["source_H_ID"], mobile_row["source_P_ID"]) != mobile

    columns = sources.get_source("mid").seed_columns()
    trip_class_entry = next(c for c in REGISTRY if c.name == "trip_class")
    _seed_hh, seed_persons = mid.project_completed_seed(
        result.households, persons, columns,
        kreis_control_entries=[trip_class_entry],
        kreis_seed_rng=np.random.RandomState(0),
        trip_class_counts_closure=True,
        forbid_no_diary_sources=True,
        drop_leading_arrive_home_leg=True,
    )
    seeded = seed_persons.set_index([columns.person_household_id, columns.person_id])["trip_class"]
    assert seeded.loc[immobile] == 0
    # The remapped person is seeded from the BORROWED donor's realised count, which is a
    # valid 0..50 diary count and no longer a 803/804 code -- the point of the remap.
    borrowed = persons.set_index(["H_ID", "P_ID"]).loc[
        (mobile_row["source_H_ID"], mobile_row["source_P_ID"]), "anzwege1"]
    assert int(borrowed) not in (803, 804)
    assert seeded.loc[mobile] in (0, 1, 2, 3)


def test_mobile_803_source_still_raises_when_the_match_did_not_run(tmp_path):
    """The guard must still fire when diary_plan_match is OFF but the caller arms it.

    That combination is exactly the flag-wiring defect the guard exists to catch.
    """
    _write_mid_attribute_fixture(tmp_path)
    _immobile, _mobile = _make_immobile_and_mobile_diaryless(tmp_path)
    result = cd.build_completed_donor(
        tmp_path, random_seed=1, seed_day_filter=None, weekend_plan_match_on=True,
        diary_plan_match_on=False,
    )
    columns = sources.get_source("mid").seed_columns()
    trip_class_entry = next(c for c in REGISTRY if c.name == "trip_class")
    with pytest.raises(ValueError, match="803"):
        mid.project_completed_seed(
            result.households, result.persons, columns,
            kreis_control_entries=[trip_class_entry],
            kreis_seed_rng=np.random.RandomState(0),
            trip_class_counts_closure=True,
            forbid_no_diary_sources=True,
        )


# ---------------------------------------------------------------------------
# Un-relaxable employment boundary -- Plan B Task 6, issue #368
# ---------------------------------------------------------------------------
def _make_employment_crossing_fixture(mid_dir):
    """Set up the one plan source whose remap can cross the employment boundary.

    Person (1,1) -- employed, male, 40, with a licence -- loses their diary (803 with
    mobil == 1) and must be remapped. Person (2,1), otherwise their perfect soft-key
    twin (male, 41, licence, PT sub), is turned into a Rentner (P_TAET 11): today's
    ladder drops ``employed`` before ``sex``/``age_band`` and therefore prefers that
    not-employed twin, while the remaining employed weekday donors (1,2) / (2,2) are
    female. Returns the (H_ID, P_ID) of the remapped person.
    """
    persons_path = mid_dir / "MiD2023_Personen.csv"
    p = pd.read_csv(persons_path)
    diaryless = (p["H_ID"] == 1) & (p["P_ID"] == 1)
    p.loc[diaryless, ["anzwege1", "mobil"]] = [803, 1]
    p.loc[(p["H_ID"] == 2) & (p["P_ID"] == 1), "P_TAET"] = 11
    p.to_csv(persons_path, index=False)
    return 1, 1


def _employed_lookup(persons):
    from braunschweig.popsim.attributes import EMPLOYED_TAET
    return persons.set_index(["H_ID", "P_ID"])["P_TAET"].isin(EMPLOYED_TAET)


def test_diary_match_keeps_the_employment_boundary_and_reports_the_crossing_rate(tmp_path, caplog):
    _write_mid_attribute_fixture(tmp_path)
    hid, pid = _make_employment_crossing_fixture(tmp_path)

    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.diary_plan_match"):
        hard = cd.build_completed_donor(tmp_path, random_seed=1, seed_day_filter=None,
                                        weekend_plan_match_on=True)
    soft = cd.build_completed_donor(tmp_path, random_seed=1, seed_day_filter=None,
                                    weekend_plan_match_on=True,
                                    diary_match_hard_employment=False)

    # ON (default): no remapped person may take a donor of the other employment class.
    assert hard.diary_report.n_crossed_employment_boundary == 0
    hard_row = hard.persons[(hard.persons["H_ID"] == hid) & (hard.persons["P_ID"] == pid)].iloc[0]
    employed = _employed_lookup(hard.persons)
    assert bool(employed.loc[(hard_row["source_H_ID"], hard_row["source_P_ID"])]) is True
    # OFF: the same build crosses the boundary at least once (here: the Rentner twin),
    # which is what makes the ON assertion above discriminating.
    assert soft.diary_report.n_crossed_employment_boundary >= 1
    soft_row = soft.persons[(soft.persons["H_ID"] == hid) & (soft.persons["P_ID"] == pid)].iloc[0]
    assert (soft_row["source_H_ID"], soft_row["source_P_ID"]) == (2, 1)
    # The counter is logged as a rate, not silently carried in the report only.
    assert any("employment boundary crossed by 0/" in record.getMessage()
               for record in caplog.records)


def _make_child_band_crossing_fixture(mid_dir):
    """Set up the one plan source whose remap can cross the fine child age band.

    Person (2,4) -- female, 8, primary-school age -- loses their diary (803 with
    mobil == 1) and must be remapped. Two weekday donors are made their perfect
    soft-key twins and differ ONLY in age: (1,2) is turned into a 7-year-old
    (fine band 6-9, the target's own) and (2,3) into a 10-year-old twin carrying a
    1000x heavier P_GEW (fine band 10-13). Under the coarse 6-13 band both are
    interchangeable and the weighted draw takes the 10-year-old; the fine bands
    leave only the 7-year-old. Returns the (H_ID, P_ID) of the remapped person.
    """
    persons_path = mid_dir / "MiD2023_Personen.csv"
    p = pd.read_csv(persons_path)
    twin_keys = {"HP_SEX": 2, "P_TAET": 5, "P_FSCHEIN": 2, "P_FKARTE": 3}
    diaryless = (p["H_ID"] == 2) & (p["P_ID"] == 4)
    p.loc[diaryless, ["anzwege1", "mobil"]] = [803, 1]
    primary = (p["H_ID"] == 1) & (p["P_ID"] == 2)
    secondary = (p["H_ID"] == 2) & (p["P_ID"] == 3)
    for mask, age, weight in ((primary, 7, 1.0), (secondary, 10, 1000.0)):
        for column, value in twin_keys.items():
            p.loc[mask, column] = value
        p.loc[mask, "HP_ALTER"] = age
        p.loc[mask, "P_GEW"] = weight
    p.to_csv(persons_path, index=False)
    return 2, 4


def test_diary_match_uses_the_fine_child_bands_by_default_and_reports_the_crossing_rate(tmp_path, caplog):
    _write_mid_attribute_fixture(tmp_path)
    hid, pid = _make_child_band_crossing_fixture(tmp_path)

    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.diary_plan_match"):
        fine = cd.build_completed_donor(tmp_path, random_seed=1, seed_day_filter=None,
                                        weekend_plan_match_on=True)
    coarse = cd.build_completed_donor(tmp_path, random_seed=1, seed_day_filter=None,
                                      weekend_plan_match_on=True,
                                      donor_match_fine_child_age_bands=False)

    # ON (the production default): the 8-year-old inherits the 7-year-old's diary.
    fine_row = fine.persons[(fine.persons["H_ID"] == hid) & (fine.persons["P_ID"] == pid)].iloc[0]
    assert (fine_row["source_H_ID"], fine_row["source_P_ID"]) == (1, 2)
    # The weekend match hands household 3's members the same weekday plan sources, so more
    # than one person can be sourced from the diary-less 8-year-old; the counts are
    # asserted relative to each other rather than pinned to that fixture detail.
    assert fine.diary_report.n_remapped_in_split_child_band >= 1
    assert fine.diary_report.n_crossed_fine_child_age_band == 0
    # OFF (today): the heavier 10-year-old wins inside the coarse 6-13 band, which is
    # what makes the ON assertion above discriminating.
    coarse_row = coarse.persons[(coarse.persons["H_ID"] == hid) & (coarse.persons["P_ID"] == pid)].iloc[0]
    assert (coarse_row["source_H_ID"], coarse_row["source_P_ID"]) == (2, 3)
    assert coarse.diary_report.n_crossed_fine_child_age_band >= 1
    # The two arms do NOT have the same number of remaps: the flag also refines the
    # WEEKEND match that runs before this one, so household 3's members are paired with
    # different weekday donors and a different number of them end up sourced from the
    # diary-less 8-year-old. Every remapped person in either arm is a 6-13-year-old here.
    assert (coarse.diary_report.n_remapped_in_split_child_band
            == coarse.diary_report.n_remapped)
    assert (fine.diary_report.n_remapped_in_split_child_band
            == fine.diary_report.n_remapped)
    # The rate is logged, not silently carried in the report only.
    assert any("fine child age band crossed by 0/" in record.getMessage()
               and "remapped 6-13-year-olds" in record.getMessage()
               for record in caplog.records)


def test_ordinary_compatibility_without_weekend_matching(tmp_path):
    _write_mid_attribute_fixture(tmp_path)
    hid, pid = _make_one_person_diaryless(tmp_path)
    persons_path = tmp_path / "MiD2023_Personen.csv"
    persons = pd.read_csv(persons_path)
    persons.loc[(persons["H_ID"] == 2) & persons["P_ID"].isin([1, 2]), "P_TAET"] = 8
    persons.to_csv(persons_path, index=False)
    wege_path = tmp_path / "MiD2023_Wege.csv"
    wege = pd.read_csv(wege_path).assign(pkw_fmf=2)
    wege.loc[(wege["H_ID"] == 1) & (wege["P_ID"] == 2) & (wege["W_ID"] == 1), "W_ZWECK"] = 3
    wege.to_csv(wege_path, index=False)

    trace_path = tmp_path / "diary.parquet"
    result = cd.build_completed_donor(
        tmp_path, random_seed=1234, seed_day_filter=None, weekend_plan_match_on=False,
        donor_match_education_role=True, diary_trace_path=trace_path,
    )
    trace = pd.read_parquet(trace_path).set_index(["H_ID", "P_ID"])
    row = trace.loc[(hid, pid)]
    assert row["reason"] == "nodiary_mobile"
    assert (row["plan_source_H_ID"], row["plan_source_P_ID"]) == (1, 2)
    assert row["compatibility_pool"] == "mobile"
    assert result.weekend_report is None


def test_diary_lineage_survives_projection_sampling_and_trip_repair(tmp_path):
    """Match the observed supplier, even when the intermediate resident fits."""
    from types import SimpleNamespace

    from synpp.pipeline import ConfigurationContext

    from braunschweig.popsim import assembly, batch, enriched_adapter, trips_stage
    from braunschweig.popsim.stage.config_keys import KEY_DONOR_MATCH_EDUCATION_ROLE
    from synthesis.output import prepare_trip_output_frame, select_person_output_columns
    from synthesis.population import sampled
    from tests.test_popsim_work_dir_guard import _make_batch, _sig

    _write_mid_attribute_fixture(tmp_path)
    immobile, mobile = _make_immobile_and_mobile_diaryless(tmp_path)
    hh_path = tmp_path / "MiD2023_Haushalte.csv"
    person_path = tmp_path / "MiD2023_Personen.csv"
    trip_path = tmp_path / "MiD2023_Wege.csv"
    households = pd.read_csv(hh_path)
    people = pd.read_csv(person_path)
    raw = pd.read_csv(trip_path)

    # Keep the earlier fixture's mirror, weekend and diary-less cases, while
    # reserving the male adult Stage B pool for the three late-repair households.
    adult = people["HP_ALTER"].ge(20)
    people.loc[adult, "HP_SEX"] = 2
    extra_households = [4, 5, 6, 7]
    single = households.iloc[[0] * len(extra_households)]
    single = single.assign(H_ID=extra_households, H_GR=1, hhgr_gr=1, RegioStaR7=77)
    pd.concat([households, single]).to_csv(hh_path, index=False)
    extra = people.loc[people["H_ID"].eq(2) & people["P_ID"].eq(1)].iloc[[0] * 4]
    extra = extra.assign(H_ID=extra_households, P_ID=1, HP_SEX=1, HP_ALTER=41,
                         P_TAET=[1, 1, 1, 10], anzwege1=[2, 2, 1, 2])
    people = pd.concat([people, extra], ignore_index=True).assign(P_VAUTO=1)
    people.to_csv(person_path, index=False)
    template = raw.loc[raw["H_ID"].eq(2) & raw["P_ID"].eq(1)]
    raw = pd.concat([
        raw,
        template.assign(H_ID=4, W_SZS=701, W_SZM=701, W_AZS=701, W_AZM=701, wegmin_imp1=701),
        template.assign(H_ID=5),
        template.iloc[[0]].assign(H_ID=6, W_ZWECK=11),
        template.assign(H_ID=7, W_ZWECK=[3, 8]),
    ], ignore_index=True).drop(columns="HP_ALTER")
    raw = raw.merge(people[["H_ID", "P_ID", "HP_ALTER", "P_TAET"]],
                    on=["H_ID", "P_ID"], validate="many_to_one").assign(pkw_fmf=2)
    raw.to_csv(trip_path, index=False)

    donor = cd.build_completed_donor(
        tmp_path, random_seed=1234, seed_day_filter=None, weekend_plan_match_on=True,
        donor_match_education_role=True, passenger_availability_enabled=True,
        trace_path=tmp_path / "weekend.parquet",
        diary_trace_path=tmp_path / "diary.parquet",
    )
    prepared = donor.persons.set_index(["H_ID", "P_ID"])
    mirrors = prepared.loc[1].loc[lambda rows: rows["attribute_source_H_ID"].ne(1)]
    assert len(mirrors) == 2
    assert (prepared.loc[mobile, "source_H_ID"], prepared.loc[mobile, "source_P_ID"]) != mobile
    assert (prepared.loc[immobile, "source_H_ID"], prepared.loc[immobile, "source_P_ID"]) == immobile
    weekend = pd.read_parquet(tmp_path / "weekend.parquet").set_index(["H_ID", "P_ID"])
    assert weekend.loc[(3, 1), "plan_source_H_ID"] == 2
    ordinary = pd.read_parquet(tmp_path / "diary.parquet").set_index(["H_ID", "P_ID"])
    assert ordinary.loc[mobile, "plan_source_H_ID"] == prepared.loc[mobile, "source_H_ID"]

    source = sources.get_source("mid")
    def project(people_to_project):
        return mid.project_completed_seed(
            donor.households, people_to_project, source.seed_columns(),
            kreis_control_entries=[entry for entry in REGISTRY
                                   if entry.name in {"trip_class", "education_18plus"}],
            kreis_seed_rng=np.random.RandomState(1234), trip_class_counts_closure=True,
            forbid_no_diary_sources=True, mid_dir=tmp_path,
        )

    seed_hh, seed_people = project(donor.persons)
    assert seed_people.set_index(["H_ID", "P_ID"]).loc[immobile, "trip_class"] == 0
    # Compare fitting inputs when only the selected source's education purpose
    # changes. The original participation column is projected from the Wege.
    changed_raw = raw.copy()
    changed_raw.loc[changed_raw["H_ID"].eq(6), "W_ZWECK"] = 4
    changed_raw.to_csv(trip_path, index=False)
    _, changed_seed = project(donor.persons)
    raw.to_csv(trip_path, index=False)
    assert seed_people["education_flag"].ne(changed_seed["education_flag"]).sum() == 1
    pd.testing.assert_frame_equal(seed_people.drop(columns="education_flag"),
                                  changed_seed.drop(columns="education_flag"))
    assert _sig(seed_households=seed_hh, seed_persons=seed_people) != _sig(
        seed_households=seed_hh, seed_persons=changed_seed,
    )
    seed_file = tmp_path / "seed_persons.csv"
    batch_folder = tmp_path / "batch_000"
    batch_folder.mkdir()
    seed_people.to_csv(seed_file, index=False)
    inputs = {"seed_persons": seed_file}
    assert batch.reconcile_batch_outputs(batch_folder, inputs) == batch.INPUTS_NEW
    _make_batch(tmp_path, batch_folder.name)
    assert batch.reconcile_batch_outputs(batch_folder, inputs) == batch.INPUTS_UNCHANGED
    assert (batch_folder / batch.COMPLETION_MARKER).is_file()
    changed_seed.to_csv(seed_file, index=False)
    assert batch.reconcile_batch_outputs(batch_folder, inputs) == batch.INPUTS_CHANGED
    assert not (batch_folder / batch.COMPLETION_MARKER).exists()

    # PopulationSim's realised household IDs are the common boundary between
    # fitting on the projected seed and expanding the full donor lineage.
    chosen = pd.DataFrame({
        "H_ID": [1, 2, 3, 4, 5, 6], "ZENSUS100m": "c1",
        "RegionalSchlussel_ARS": "031010000000", "RegioStaR7": [73, 73, 73, 77, 77, 71],
    })
    assert chosen["H_ID"].isin(seed_people["H_ID"]).all()
    # Inject a stale pre-repair diary reference while keeping the resident's
    # original attributes. Only the observed respondent can expose this case.
    lineage = donor.persons.copy()
    lineage.loc[lineage["H_ID"].eq(5), ["source_H_ID", "source_P_ID"]] = [7, 1]
    expanded, _ = assembly.build_persons(
        chosen, donor.households, lineage, rng=np.random.RandomState(1234),
        attribute_mapper=source.map_person_attributes,
    )
    sample_config = {"random_seed": 1234, "sampling_rate": 1.0}
    residents = sampled.execute(SimpleNamespace(
        stage=lambda alias: {"source": expanded.assign(weight=np.where(expanded["H_ID"].isin([5, 6]), 20, 1))}[alias],
        config=sample_config.__getitem__,
    ))
    resident_keys = residents.set_index(["H_ID", "P_ID"])
    target = resident_keys.loc[(4, 1), "person_id"].item()
    assert resident_keys.loc[(4, 1), "P_TAET"].item() == 1
    assert resident_keys.loc[(5, 1), "P_TAET"].eq(1).all()
    assert resident_keys.loc[(3, 1), "source_H_ID"].item() == 2
    assert resident_keys.loc[(1, mirrors.index[0]), "attribute_source_H_ID"].item() != 1

    def run_trips(enabled):
        config = ConfigurationContext({
            "random_seed": 1234, "data_path": str(tmp_path),
            "braunschweig.population.popsim.mid_dir": str(tmp_path),
            "braunschweig.population.popsim.keep_overnight_open_ends": False,
            "braunschweig.population.popsim.closure_dwell_model": "fixed_1h",
            KEY_DONOR_MATCH_EDUCATION_ROLE: enabled,
        })
        trips_stage.configure(config)
        return trips_stage.execute(SimpleNamespace(
            stage=lambda alias: {"persons": residents}[alias],
            config=config.required_config.__getitem__,
            set_info=lambda name, value: None,
        ))

    off, on = run_trips(False), run_trips(True)
    legacy_copy = off.loc[off["person_id"].eq(target)]
    assert len(legacy_copy) == 2
    tempting = legacy_copy["chain_donor_id"].iloc[0]
    assert legacy_copy["chain_donor_id"].eq(tempting).all()
    repaired = on.loc[on["person_id"].eq(target)]
    assert len(repaired) == 2
    eligible = repaired["chain_donor_id"].iloc[0]
    assert repaired["chain_donor_id"].eq(eligible).all()
    assert repaired["following_purpose"].tolist() == ["education", "home"]
    assert repaired["is_synthetic_closure"].tolist() == [False, True]
    held = on.loc[on["person_id"].eq(tempting)]
    assert held["chain_donor_id"].isna().all() and len(held) == 2
    assert not on["person_id"].eq(resident_keys.loc[immobile, "person_id"].item()).any()

    original = people.set_index(["H_ID", "P_ID"])
    for chain, expected_supplier, status in [(repaired, eligible, 1), (legacy_copy, tempting, 10)]:
        observed = chain.loc[~chain["is_synthetic_closure"]]
        legs = observed.merge(raw[["H_ID", "P_ID", "W_ID"]], on=["H_ID", "P_ID", "W_ID"],
                              validate="one_to_one")
        assert len(legs) == len(observed) > 0
        supplier = residents.set_index("person_id").loc[expected_supplier]
        pair = supplier["source_H_ID"], supplier["source_P_ID"]
        assert list(legs[["H_ID", "P_ID"]].drop_duplicates().itertuples(index=False, name=None)) == [pair]
        assert original.loc[pair, "P_TAET"] == status

    public_persons = enriched_adapter.execute(SimpleNamespace(stage=lambda alias: {"persons": residents}[alias]))
    pd.testing.assert_series_equal(public_persons["census_person_id"], residents["person_id"],
                                   check_names=False)
    assert public_persons["hts_id"].equals(residents["source_person_id"])
    private = {"H_ID", "P_ID", "W_ID", "source_H_ID", "source_P_ID",
               "attribute_source_H_ID", "attribute_source_P_ID", "diary_private_car_driver_leg"}
    assert "diary_private_car_driver_leg" not in on
    assert private.isdisjoint(prepare_trip_output_frame(on).columns)
    assert private.isdisjoint(select_person_output_columns(public_persons.columns, "is_urban_resident"))
