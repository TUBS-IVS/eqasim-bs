"""Restricted usual-use ranking, from synthetic MiD records to sampled residents."""

import logging

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import assembly, completed_donor, enriched_adapter, stage
from braunschweig.popsim.driver_preference import ranked_pairs
from braunschweig.popsim.sources.mid import MidSource
from synthesis.population import sampled


class _Context:
    def __init__(self, path, **options):
        self.options = {
            stage.KEY_MID: path, "random_seed": 1234, "sampling_rate": 1.0,
            stage.KEY_WEEKEND_PLAN_MATCH: False, stage.KEY_DIARY_PLAN_MATCH: False,
            "mid_passenger_availability": False, **options,
        }

    def config(self, key, default=None, volatile=False):
        return self.options.setdefault(key, default)

    def set_info(self, key, value):
        pass

    def stage(self, name):
        assert name == "source"
        return self.source


@pytest.fixture
def mid_dir(tmp_path):
    (tmp_path / "MiD2023_Haushalte.csv").write_text(
        "H_ID,oek_status,hheink_gr1,H_ANZAUTO,H_ANZRAD,anzpedrad,H_ANZPED,"
        "RegioStaR7,hhgr_gr,H_GR,H_GEW,H_MIETE,haustyp\n"
        "91,3,4,1,2,2,0,72,3,3,1.0,1,1\n", encoding="utf-8")
    (tmp_path / "MiD2023_Personen.csv").write_text(
        "H_ID,P_ID,HP_ALTER,HP_SEX,P_TAET,P_FSCHEIN,P_FKARTE,P_BKAT,"
        "alter_gr1,anzwege1,P_GEW,kernwo,P_FS_PKW,P_NUTZ_AUTO,PROXY_01,P_VAUTO\n"
        "91,11,45,1,1,1,3,1,5,1,1.0,2,1,3,1,1\n"
        "91,12,39,2,1,1,3,1,5,0,1.0,2,1,2,2,3\n"
        "91,13,10,2,9,403,8,7,2,0,1.0,2,403,1,2,402\n", encoding="utf-8")
    (tmp_path / "MiD2023_Wege.csv").write_text(
        "H_ID,P_ID,W_ID,W_ZWECK,hvm_imp,W_SZS,W_SZM,W_AZS,W_AZM,wegkm_imp,"
        "wegmin_imp1,W_RBW,W_SO1,HP_ALTER,W_FOLGETAG\n"
        "91,11,1,8,3,7,0,7,20,5.0,20,0,1,45,0\n", encoding="utf-8")
    return tmp_path


def _sample(context, households, persons):
    clones = pd.DataFrame({
        "ZENSUS100m": ["A", "B"], "ZENSUS1km": ["KA", "KB"],
        "H_ID": [91, 91], "RegionalSchlussel_ARS": ["031010000000"] * 2,
    })
    context.source, _ = assembly.build_persons(
        clones, households, persons, rng=np.random.RandomState(1234),
        passenger_availability_enabled=context.options["mid_passenger_availability"],
        passenger_rng=np.random.RandomState(42))
    return sampled.execute(context)


def test_original_frequency_survives_diary_swap_and_cloning_only_in_sample(mid_dir, caplog):
    context = _Context(mid_dir)
    completed_donor.configure(context)
    assert context.options["household_driver_preference_enabled"] is False
    legacy = completed_donor.execute(context)
    off = _sample(context, legacy.households, legacy.persons)
    context.options["household_driver_preference_enabled"] = True
    donor = completed_donor.execute(context)
    residents = _sample(context, donor.households, donor.persons)
    assert "P_VAUTO" not in residents and "P_NUTZ_AUTO" not in residents
    assert residents["attribute_source_P_ID"].tolist() == [11, 12, 13] * 2
    enriched = enriched_adapter.run(residents)
    assert enriched.to_csv(index=False) == enriched_adapter.run(off).to_csv(index=False)

    # Before sampling the string IDs still embed the survey keys.
    assert ranked_pairs(context.source, enriched_adapter.run(context.source)) == {}
    assert ranked_pairs(off, enriched) == {}
    assert ranked_pairs(residents, enriched) == {0: (1, 0), 1: (4, 3)}
    residents.loc[:1, "source_P_ID"] = [12, 11]
    with caplog.at_level(logging.INFO):
        assert ranked_pairs(residents.iloc[::-1], enriched) == {0: (1, 0), 1: (4, 3)}
    assert any("substituted" in r.msg and r.args == (1,) for r in caplog.records)


def test_passenger_path_keeps_its_own_keys_and_attributes(mid_dir):
    context = _Context(mid_dir, mid_passenger_availability=True)
    completed_donor.configure(context)
    donor = completed_donor.execute(context)
    off = _sample(context, donor.households, donor.persons)
    context.options["household_driver_preference_enabled"] = True
    donor = completed_donor.execute(context)
    both = _sample(context, donor.households, donor.persons)
    assert ranked_pairs(both, enriched_adapter.run(both)) == {0: (1, 0), 1: (4, 3)}
    pd.testing.assert_frame_equal(enriched_adapter.run(both), enriched_adapter.run(off))


def test_unverifiable_rosters_and_changed_eligibility_stay_neutral(mid_dir):
    context = _Context(mid_dir, household_driver_preference_enabled=True)
    households, persons = stage._load_donor_tables(
        context, MidSource(), "mid", mid_dir, False, None, None,
        driver_preference_enabled=True)
    residents = _sample(context, households, persons)
    enriched = enriched_adapter.run(residents)
    assert ranked_pairs(residents, enriched) == {0: (1, 0), 1: (4, 3)}
    for frame, changes in [
        (residents, {"attribute_source_H_ID": 92, "attribute_source_P_ID": 12,
                     "member_imputed": True, "H_ID": 92}),
        (enriched, {"age": 17, "has_license": pd.NA, "car_availability": "none",
                    "number_of_cars": 2, "household_id": 88}),
    ]:
        for column, value in changes.items():
            left, right = residents.copy(), enriched.copy()
            changed = left if frame is residents else right
            if column == "member_imputed":
                changed[column] = False
            changed.loc[0, column] = value
            assert ranked_pairs(left, right) == {1: (4, 3)}, column
    assert ranked_pairs(residents, enriched.iloc[1:]) == {1: (4, 3)}
    missing = residents.drop(columns="attribute_source_P_ID")
    assert ranked_pairs(missing, enriched_adapter.run(missing)) == {}


def test_only_distinct_known_bands_of_two_confirmed_drivers_in_one_car_households(mid_dir, caplog):
    people_path = mid_dir / "MiD2023_Personen.csv"
    hh_path = mid_dir / "MiD2023_Haushalte.csv"
    people, household = pd.read_csv(people_path), pd.read_csv(hh_path)
    # One row per cloned source household. Keep sampled stock and licence fixed
    # below so imputed/changed values cannot mask absent original evidence.
    cases = [(1, 2), (2, 1), (3, 5), (4, 5), (3, 3), (9, 1), (1, None),
             (1, 2), (1, 2), (1, 2), (1, 2)]
    households = pd.concat([household.assign(H_ID=i) for i in range(1, len(cases) + 1)])
    persons = pd.concat([people.assign(H_ID=i, P_NUTZ_AUTO=[a, b, 1])
                         for i, (a, b) in enumerate(cases, 1)])
    persons.loc[persons.H_ID.eq(8) & persons.P_ID.eq(11), "P_FS_PKW"] = 9
    households.loc[households.H_ID.eq(9), "H_ANZAUTO"] = 2
    households.loc[households.H_ID.eq(10), "H_GR"] = 4
    persons.loc[persons.H_ID.eq(11) & persons.P_ID.eq(13), ["P_FS_PKW", "HP_ALTER"]] = [1, 22]
    households.to_csv(hh_path, index=False)
    persons.to_csv(people_path, index=False)
    _, residents, _ = MidSource().load_donor(mid_dir, include_driver_preference=True)
    residents = residents.assign(household_id=residents.H_ID + 100, person_id=residents.index,
                                 number_of_cars=1, age=residents.HP_ALTER,
                                 has_license=residents.HP_ALTER.ge(18), car_availability="some")
    with caplog.at_level(logging.INFO):
        assert ranked_pairs(residents, residents) == {101: (0, 1), 102: (4, 3), 103: (6, 7)}
    assert any(r.args[-1] == {"ranked": 3, "missing_response": 2, "tie": 2,
                              "eligibility": 2, "stock_or_size": 2}
               for r in caplog.records if r.name == ranked_pairs.__module__)
