"""Participation-universe Kreis controls (Plan B, issue #368): the age-range universe
mechanism (task 1) and the two seed columns built on it (task 2).

Covers the `max_age` field of `KreisAttributeControl` (Task 1's enabling mechanism for the
later education-by-age-range controls): the rendered seed expression gains an upper age
clause when `max_age` is set, and `controls_builder.person_total_by_kreis_age_range` derives
the matching per-Kreis person total from the single-year census age columns. The `max_age=None`
path must stay byte-identical to the pre-existing behaviour (no `max_age` field at all).

Task 2 covers the `work_by_employment` and `education_flag` SEED columns derived from the
plan source's legs (`mid.participation`), and their wiring into BOTH seed paths
(`load_mid_seed` / `project_completed_seed`, deliberate twins). The controls themselves,
their targets and the config toggles are later tasks.
"""
from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.popsim import control_spec as cs
from braunschweig.popsim import mid
from braunschweig.popsim.kreis_attribute_control import KreisAttributeControl
from braunschweig.popsim.stage.controls_builder import (
    age_universe_entries, person_total_by_kreis_age_range, person_total_by_kreis_min_age)


def _entry(min_age=None, max_age=None):
    return KreisAttributeControl(
        name="edu_test", seed_column="education_flag", level="person",
        categories=(("edu", "== 'edu'"), ("noedu", "== 'noedu'")),
        target_csv_relpath="x.csv", target_columns=("edu", "noedu"), tier="hard",
        min_age=min_age, max_age=max_age)


def test_max_age_renders_an_upper_age_clause_after_the_lower_one():
    exprs = [c.seed_expressions["mid"] for c in cs.attribute_kreis_controls([_entry(6, 17)])]
    assert exprs[0] == "(persons.education_flag == 'edu') & (persons.HP_ALTER >= 6) & (persons.HP_ALTER <= 17)"


def test_max_age_none_renders_byte_identical_to_before_the_field_existed():
    assert [c.seed_expressions["mid"] for c in cs.attribute_kreis_controls([_entry(14, None)])] == [
        "(persons.education_flag == 'edu') & (persons.HP_ALTER >= 14)",
        "(persons.education_flag == 'noedu') & (persons.HP_ALTER >= 14)"]
    assert cs.attribute_kreis_controls([_entry()])[0].seed_expressions["mid"] == "(persons.education_flag == 'edu')"


def _cells():
    cols = {f"{s}_AGE_{y}": [1.0, 2.0] for s in ("M", "F") for y in range(0, 101)}
    return pd.DataFrame(cols), pd.Series(["03101", "03102"])


def test_person_total_by_kreis_age_range_sums_only_the_band():
    cells, kreis = _cells()
    out = person_total_by_kreis_age_range(cells, kreis, 6, 17)
    assert out == {"03101": 2 * 12 * 1.0, "03102": 2 * 12 * 2.0}


def test_person_total_by_kreis_min_age_is_unchanged_by_the_delegation():
    cells, kreis = _cells()
    assert person_total_by_kreis_min_age(cells, kreis, 14) == person_total_by_kreis_age_range(cells, kreis, 14, 100)
    assert person_total_by_kreis_min_age(cells, kreis, 14)["03101"] == 2 * 87 * 1.0


def test_person_total_by_kreis_age_range_raises_without_any_band_column():
    cells, kreis = _cells()
    with pytest.raises(RuntimeError, match="age_range"):
        person_total_by_kreis_age_range(cells.drop(columns=[c for c in cells.columns if "_AGE_" in c]), kreis, 6, 17)


def test_person_total_by_kreis_min_age_error_names_itself_not_the_delegate():
    """person_total_by_kreis_min_age delegates to person_total_by_kreis_age_range and
    rewrites that helper's RuntimeError message to carry ITS OWN name (so a caller of the
    min_age entry point never sees an error naming a function it never called). This
    substitution is a plain string.replace on the delegate's message text: if that text is
    ever edited so the substring no longer matches, the replace silently becomes a no-op
    and the raised error would name the wrong function -- this test pins the substitution
    so such a drift fails loudly."""
    cells, kreis = _cells()
    with pytest.raises(RuntimeError, match="person_total_by_kreis_min_age") as excinfo:
        person_total_by_kreis_min_age(
            cells.drop(columns=[c for c in cells.columns if "_AGE_" in c]), kreis, 14)
    assert "person_total_by_kreis_age_range" not in str(excinfo.value)


# --------------------------------------------------------------------------- #
# Task 2: the work_by_employment / education_flag SEED columns
#
# The three measured defects the new derivation must NOT reproduce (spec Plan B, #368):
#   1. compute_has_purpose_trip counts rbW legs (W_RBW == 1) the trip builder DROPS
#      whenever exclude_rbw_legs is on, so a donor with only rbW work legs was seeded
#      "has work" and realised no work trip. The new derivation's rbW filter FOLLOWS the
#      trip build's flag instead (controller ruling R8): on when the build drops them,
#      OFF -- not running at all -- when the build keeps them.
#   2. it passes the 803/804 diary non-response codes through for later age-band
#      imputation, seeding deliberately immobile plan sources as mobile;
#   3. its education code set is static, while the realised plan additionally maps
#      W_ZWECK 13 to education when escort_passive_education is on.
# --------------------------------------------------------------------------- #

def _persons_wege():
    """Five persons; only 1/1 has a DIRECT work leg.

    2/1's only work leg is an rbW summary leg (W_RBW == 1), so it counts only when the
    trip build keeps rbW legs. 3/1 borrows 1/1's diary. 4/1 is the 803 case: its diary
    trip count is the "Person ohne Wegeerfassung" non-response code and it has NO Wege
    rows at all -- the seed must read that as exactly 0, never carry the code through and
    never impute it (defect 2).
    """
    persons = pd.DataFrame({
        "H_ID": [1, 1, 2, 3, 4], "P_ID": [1, 2, 1, 1, 1],
        "HP_ALTER": [40, 12, 70, 30, 50],
        "anzwege1": [2, 1, 2, 2, 803],
        "employment_status": ["vollzeit", "nicht_erwerbstaetig", "nicht_erwerbstaetig",
                              "in_ausbildung", "vollzeit"],
        "member_imputed": [False, False, False, False, False],
        "source_H_ID": [1, 1, 2, 1, 4], "source_P_ID": [1, 2, 1, 1, 1]})
    wege = pd.DataFrame({
        "H_ID": [1, 1, 1, 2, 2], "P_ID": [1, 1, 2, 1, 1], "W_ID": [1, 2, 1, 1, 2],
        "W_ZWECK": [1, 8, 3, 2, 8], "W_RBW": [0, 0, 0, 1, 1]})
    return persons, wege


def test_direct_purpose_leg_ignores_rbw_legs_and_never_passes_through_codes():
    from braunschweig.popsim.mid.participation import compute_has_direct_purpose_leg
    persons, wege = _persons_wege()
    flag = compute_has_direct_purpose_leg(persons, wege, {1, 2}, exclude_rbw_legs=True)
    # 2/1's rbW work legs do not count while the trip build drops them.
    assert flag.tolist() == [1, 0, 0, 0, 0]
    # Defect 2: the 803 source (4/1, no Wege rows) is EXACTLY 0 -- not 803, not NaN, and
    # not a value the caller could later age-band impute. The dtype must be integer, so a
    # NaN could not even be represented.
    assert flag.iloc[4] == 0
    assert flag.dtype.kind == "i"
    assert not flag.isin((803, 804)).any()
    assert not flag.isna().any()
    assert set(flag) <= {0, 1}


def test_direct_purpose_leg_follows_the_trip_builds_rbw_flag():
    """Controller ruling R8: with exclude_rbw_legs OFF the trip build KEEPS rbW legs, so
    the seed must count them -- otherwise the seed says "no work" about a plan that makes
    a work trip (arm 1 of the A/B ladder runs with the flag off)."""
    from braunschweig.popsim.mid.participation import compute_has_direct_purpose_leg
    persons, wege = _persons_wege()
    assert compute_has_direct_purpose_leg(
        persons, wege, {1, 2}, exclude_rbw_legs=False).tolist() == [1, 0, 1, 0, 0]
    # With the filter OFF the W_RBW column is never read, so it need not even be present.
    assert compute_has_direct_purpose_leg(
        persons, wege.drop(columns=["W_RBW"]), {1, 2},
        exclude_rbw_legs=False).tolist() == [1, 0, 1, 0, 0]
    # With the filter ON it IS required -- no silent fallback to "treat everything as direct".
    with pytest.raises(KeyError, match="W_RBW"):
        compute_has_direct_purpose_leg(
            persons, wege.drop(columns=["W_RBW"]), {1, 2}, exclude_rbw_legs=True)


def test_work_by_employment_labels_follow_employment_status_and_the_plan_source():
    from braunschweig.popsim.mid.participation import derive_work_by_employment_seed
    persons, wege = _persons_wege()
    out = derive_work_by_employment_seed(persons, wege, exclude_rbw_legs=True)
    assert out["work_by_employment"].tolist() == [
        "employed_work", "nonemployed_nowork", "nonemployed_nowork", "employed_work",
        "employed_nowork"]
    # 3/1 is in_ausbildung (employed by decision Q5) and borrows 1/1's direct work leg.
    # 4/1 (the 803 source, defect 2) must come out *_nowork -- the seed resolves a missing
    # diary to zero legs rather than imputing a mobile one.
    assert out["work_by_employment"].iloc[4] == "employed_nowork"


def test_work_by_employment_follows_the_trip_builds_rbw_flag():
    """Controller ruling R8, through the label: with the trip build keeping rbW legs,
    2/1's rbW work leg makes it nonemployed_WORK, not nonemployed_nowork."""
    from braunschweig.popsim.mid.participation import derive_work_by_employment_seed
    persons, wege = _persons_wege()
    out = derive_work_by_employment_seed(persons, wege, exclude_rbw_legs=False)
    assert out["work_by_employment"].tolist() == [
        "employed_work", "nonemployed_nowork", "nonemployed_work", "employed_work",
        "employed_nowork"]


def test_work_by_employment_requires_employment_status_first():
    """The guard must be the EXPLICIT one, not pandas' incidental KeyError: matching on
    'employment_status' alone passes even with the guard deleted, because
    persons["employment_status"].isin(...) raises KeyError('employment_status') by itself.
    Pinning guard-specific text pandas cannot produce keeps the test discriminating."""
    from braunschweig.popsim.mid.participation import derive_work_by_employment_seed
    persons, wege = _persons_wege()
    with pytest.raises(KeyError, match="map_employment_status") as excinfo:
        derive_work_by_employment_seed(
            persons.drop(columns=["employment_status"]), wege, exclude_rbw_legs=True)
    assert "seed_loading order" in str(excinfo.value)


def test_education_flag_counts_code_13_only_with_the_passive_escort_flag():
    from braunschweig.popsim.mid.participation import derive_education_flag_seed
    persons, wege = _persons_wege()
    wege13 = pd.concat([wege, pd.DataFrame(
        {"H_ID": [2], "P_ID": [1], "W_ID": [3], "W_ZWECK": [13], "W_RBW": [0]})])
    assert derive_education_flag_seed(
        persons, wege13, escort_passive_education=False, exclude_rbw_legs=True
    )["education_flag"].tolist() == ["noedu", "edu", "noedu", "noedu", "noedu"]
    assert derive_education_flag_seed(
        persons, wege13, escort_passive_education=True, exclude_rbw_legs=True
    )["education_flag"].tolist() == ["noedu", "edu", "edu", "noedu", "noedu"]


def test_map_flag_from_plan_source_raises_on_an_unresolved_source():
    from braunschweig.popsim.mid.participation import map_flag_from_plan_source
    persons, _ = _persons_wege()
    # Only 1/1 and 1/2 are in the donor frame; 2/1 and 4/1 are not.
    real_flag = pd.Series([1, 0], index=pd.MultiIndex.from_arrays([[1, 1], [1, 2]]))
    with pytest.raises(ValueError, match="absent from the donor frame"):
        map_flag_from_plan_source(
            persons, real_flag, household_id="H_ID", person_id="P_ID", name="work_by_employment")


def test_education_by_age_entry_names_are_derived_from_the_bounds():
    """Controller ruling R1: the education-by-age entry NAMES are derived from
    EDUCATION_AGE_BOUNDS, never re-listed, so a later task cannot register an entry name
    the bounds do not cover (or vice versa)."""
    from braunschweig.popsim.kreis_attribute_control import (
        EDUCATION_AGE_BOUNDS, EDUCATION_BY_AGE_ENTRY_NAMES, EDUCATION_FLAG_CATEGORIES,
        WORK_BY_EMPLOYMENT_CATEGORIES)
    assert EDUCATION_AGE_BOUNDS == {
        "education_0_5": (0, 5), "education_6_17": (6, 17), "education_18plus": (18, None)}
    assert EDUCATION_BY_AGE_ENTRY_NAMES == tuple(EDUCATION_AGE_BOUNDS)
    assert WORK_BY_EMPLOYMENT_CATEGORIES == (
        "employed_work", "employed_nowork", "nonemployed_work", "nonemployed_nowork")
    assert EDUCATION_FLAG_CATEGORIES == ("edu", "noedu")


def test_employed_classes_are_a_subset_of_the_employment_status_value_set():
    """Controller ruling R9: a typo in the hand-listed EMPLOYED_EMPLOYMENT_STATUS_CLASSES
    makes derive_work_by_employment_seed's isin() all-False and silently labels every
    person nonemployed_*, with a plausible-looking log line and no error. attributes.py
    raises at import time for exactly this; the pin here states the invariant where the
    seed's readers look for it."""
    from braunschweig.popsim import attributes
    assert set(attributes.EMPLOYED_EMPLOYMENT_STATUS_CLASSES) <= set(
        attributes.EMPLOYMENT_STATUS_CATEGORIES)


def test_map_flag_from_plan_source_logs_which_key_the_flag_came_from(caplog):
    """Controller ruling R10: the own-key branch must not be silent.

    It is the branch that can go wrong invisibly -- a donor frame built with mismatched
    id dtypes joins to nothing, every flag comes out 0, and NOTHING raises, because
    without source_* columns the own-key choice is itself legitimate. The log line is the
    only signal, so it is pinned here: the own-key branch says so and names the columns,
    and the plan-source branch must NOT claim to be own-key.
    """
    from braunschweig.popsim.mid.participation import map_flag_from_plan_source
    persons, _ = _persons_wege()
    own = persons.drop(columns=["source_H_ID", "source_P_ID"])
    real_flag = pd.Series(
        [1, 0, 0, 0, 0],
        index=pd.MultiIndex.from_arrays([[1, 1, 2, 3, 4], [1, 2, 1, 1, 1]]))

    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.mid.participation"):
        flag_own = map_flag_from_plan_source(
            own, real_flag, household_id="H_ID", person_id="P_ID", name="work_by_employment")
    assert flag_own.tolist() == [1, 0, 0, 0, 0]
    assert "work_by_employment seed: derived from each person's own key (H_ID, P_ID)" in caplog.text
    assert "no plan-source columns present" in caplog.text
    assert "5 persons" in caplog.text

    caplog.clear()
    with caplog.at_level(logging.INFO, logger="braunschweig.popsim.mid.participation"):
        map_flag_from_plan_source(
            persons, real_flag, household_id="H_ID", person_id="P_ID", name="education_flag")
    # The plan-source branch reports the SOURCE keys and never claims the own-key path.
    assert "education_flag seed: derived from the realised plan source" in caplog.text
    assert "own key" not in caplog.text


def test_employed_classes_invariant_survives_python_dash_o():
    """Controller ruling R10/item 2: the EMPLOYED-classes invariant is enforced by an
    explicit raise, not an ``assert`` -- ``assert`` statements are stripped under
    ``python -O``, which would silently remove the guard on exactly the interpreter a
    long production run is most likely to use. Pinned by reading the source, because a
    test cannot re-import the module under a different interpreter flag."""
    from pathlib import Path as _Path

    from braunschweig.popsim import attributes
    src = _Path(attributes.__file__).read_text(encoding="utf-8")
    assert "assert set(EMPLOYED_EMPLOYMENT_STATUS_CLASSES)" not in src
    assert "if not set(EMPLOYED_EMPLOYMENT_STATUS_CLASSES) <= set(EMPLOYMENT_STATUS_CATEGORIES):" in src
    assert "raise RuntimeError(" in src


# --------------------------------------------------------------------------- #
# Seed wiring: load_mid_seed / project_completed_seed (the two deliberate TWINS)
#
# Mirrors the sibling family's shape in tests/test_leisure_education_participation.py
# ("..._derives_all_three_participation_controls_when_active",
# "..._off_path_no_participation_control_touches_wege",
# "test_project_completed_seed_derives_leisure_and_education"), for the two universe
# columns. These entries are NOT in kreis_attribute_control.REGISTRY yet (a later task
# registers them with their targets), so they are constructed ad hoc here -- which also
# keeps the wiring proof independent of the registration.
#
# Every test below must FAIL if either twin loses a keyword or a derivation block, which
# is exactly what the suite could not see before: only one path was ever exercised.
# --------------------------------------------------------------------------- #

def _universe_entry(name, seed_column, categories, min_age=None, max_age=None):
    return KreisAttributeControl(
        name=name, seed_column=seed_column, level="person",
        categories=tuple((c, f"== '{c}'") for c in categories),
        target_csv_relpath="not_loaded_by_the_seed.csv", target_columns=tuple(categories),
        tier="hard", min_age=min_age, max_age=max_age)


def _universe_entries():
    """work_by_employment + one education band + the employment_status entry the first one
    DEPENDS on (attributes.map_employment_status only runs when that entry is active)."""
    from braunschweig.popsim.attributes import EMPLOYMENT_STATUS_CATEGORIES
    from braunschweig.popsim.kreis_attribute_control import (
        EDUCATION_FLAG_CATEGORIES, WORK_BY_EMPLOYMENT_CATEGORIES,
        WORK_BY_EMPLOYMENT_MIN_AGE_YEARS)
    return [
        _universe_entry("employment_status", "employment_status", EMPLOYMENT_STATUS_CATEGORIES,
                        min_age=WORK_BY_EMPLOYMENT_MIN_AGE_YEARS),
        _universe_entry("work_by_employment", "work_by_employment", WORK_BY_EMPLOYMENT_CATEGORIES,
                        min_age=WORK_BY_EMPLOYMENT_MIN_AGE_YEARS),
        _universe_entry("education_6_17", "education_flag", EDUCATION_FLAG_CATEGORIES,
                        min_age=6, max_age=17),
    ]


# p11: a DIRECT work leg (P_BKAT 1 -> vollzeit). p12: a passive-escort leg (W_ZWECK 13)
# and nothing else, aged 12 -> "edu" ONLY when escort_passive_education reaches the seed.
# p13: an rbW-only work leg (P_BKAT 7 -> nicht_erwerbstaetig).
_MINI_HOUSEHOLDS = (
    "H_ID;H_GEW;RegioStaR7;H_GR;H_MIETE;haustyp\n"
    "1;1.0;71;1;1;1\n2;1.0;71;1;1;1\n3;1.0;71;1;1;1\n")
_MINI_PERSONS = (
    "P_ID;H_ID;P_GEW;HP_ALTER;HP_SEX;kernwo;anzwege1;alter_gr1;P_BKAT\n"
    "11;1;1.0;40;1;1;1;5;1\n12;2;1.0;12;2;1;1;1;7\n13;3;1.0;50;1;1;1;5;7\n")
_MINI_WEGE = (
    "H_ID;P_ID;W_ID;W_ZWECK;hvm_imp;W_SZS;W_SZM;W_AZS;W_AZM;wegkm_imp;wegmin_imp1;W_RBW;W_SO1;HP_ALTER;W_FOLGETAG\n"
    "1;11;101;1;4;8;0;8;30;5.0;30;0;1;40;0\n"
    "2;12;102;13;1;9;0;9;20;2.0;20;0;1;40;0\n"
    "3;13;103;1;4;8;0;8;30;5.0;30;1;1;40;0\n")


def _write_mini_mid(tmp: Path, *, with_wege: bool = True):
    (tmp / "MiD2023_Haushalte.csv").write_text(_MINI_HOUSEHOLDS, encoding="utf-8")
    (tmp / "MiD2023_Personen.csv").write_text(_MINI_PERSONS, encoding="utf-8")
    if with_wege:
        (tmp / "MiD2023_Wege.csv").write_text(_MINI_WEGE, encoding="utf-8")


# The completed-donor twin of the same three donor persons. Its ids are STRINGS ("h1" /
# "p11"), because the projected path joins the Wege table onto in-memory frames: numeric
# ids in the CSV are read back as int64 and would not join to a string-typed frame (the
# join would then be empty and every flag silently 0 -- the sibling family's fixture is
# string-keyed for the same reason). The raw-MiD path above keeps numeric ids because
# load_mid_seed reads BOTH sides from the CSVs.
_DONOR_WEGE = (
    "H_ID;P_ID;W_ID;W_ZWECK;hvm_imp;W_SZS;W_SZM;W_AZS;W_AZM;wegkm_imp;wegmin_imp1;W_RBW;W_SO1;HP_ALTER;W_FOLGETAG\n"
    "h1;p11;101;1;4;8;0;8;30;5.0;30;0;1;40;0\n"
    "h2;p12;102;13;1;9;0;9;20;2.0;20;0;1;40;0\n"
    "h3;p13;103;1;4;8;0;8;30;5.0;30;1;1;40;0\n")


def _completed_donor_frames():
    from braunschweig.popsim import sources
    cols = sources.get_source("mid").seed_columns()
    households = pd.DataFrame({
        cols.household_id: ["h1", "h2", "h3"],
        cols.household_weight: [1.0, 1.0, 1.0],
        "H_GR": [1, 1, 1], "H_MIETE": [1, 1, 1], "haustyp": [1, 1, 1],
        "RegioStaR7": [71, 71, 71],
    })
    persons = pd.DataFrame({
        cols.person_household_id: ["h1", "h2", "h3"],
        cols.person_id: ["p11", "p12", "p13"],
        cols.person_weight: [1.0, 1.0, 1.0],
        cols.age: [40, 12, 50],
        cols.sex: [1, 2, 1],
        "anzwege1": [1, 1, 1], "alter_gr1": [5, 1, 5], "P_BKAT": [1, 7, 7],
    })
    return cols, households, persons


def _write_wege_only(tmp: Path) -> Path:
    """Write the donor-keyed Wege table into its OWN directory, so a test may exercise
    both seed paths without the two Wege files (numeric vs string ids) colliding.
    Returns the directory to pass as ``mid_dir``."""
    donor_dir = tmp / "donor"
    donor_dir.mkdir(exist_ok=True)
    (donor_dir / "MiD2023_Wege.csv").write_text(_DONOR_WEGE, encoding="utf-8")
    return donor_dir


def test_load_mid_seed_derives_both_universe_columns_when_active(tmp_path):
    from braunschweig.popsim.mid import load_mid_seed
    _write_mini_mid(tmp_path)
    _hh, pers, _rep = load_mid_seed(
        tmp_path, day_filter_values=(), kreis_control_entries=_universe_entries(),
        kreis_seed_rng=np.random.RandomState(0),
        escort_passive_education=False, exclude_rbw_legs=True)
    assert "work_by_employment" in pers.columns
    assert "education_flag" in pers.columns
    by_pid = {c: dict(zip(pers["P_ID"], pers[c]))
              for c in ("work_by_employment", "education_flag")}
    assert by_pid["work_by_employment"][11] == "employed_work"
    assert by_pid["work_by_employment"][12] == "nonemployed_nowork"
    # p13's only work leg is rbW, which the trip build drops here -> nowork.
    assert by_pid["work_by_employment"][13] == "nonemployed_nowork"
    # escort_passive_education OFF -> the W_ZWECK 13 leg is not education.
    assert set(by_pid["education_flag"].values()) == {"noedu"}


def test_project_completed_seed_derives_both_universe_columns_when_active(tmp_path):
    """The TWIN of the test above: whatever load_mid_seed derives,
    project_completed_seed must derive identically (same labels, same persons)."""
    donor_dir = _write_wege_only(tmp_path)
    cols, households, persons = _completed_donor_frames()
    _seed_hh, seed_p = mid.project_completed_seed(
        households, persons, cols, kreis_control_entries=_universe_entries(),
        kreis_seed_rng=np.random.RandomState(0), mid_dir=donor_dir,
        escort_passive_education=False, exclude_rbw_legs=True)
    assert "work_by_employment" in seed_p.columns
    assert "education_flag" in seed_p.columns
    by_pid = {c: dict(zip(seed_p[cols.person_id], seed_p[c]))
              for c in ("work_by_employment", "education_flag")}
    assert by_pid["work_by_employment"]["p11"] == "employed_work"
    assert by_pid["work_by_employment"]["p12"] == "nonemployed_nowork"
    assert by_pid["work_by_employment"]["p13"] == "nonemployed_nowork"
    assert set(by_pid["education_flag"].values()) == {"noedu"}


@pytest.mark.parametrize("escort_passive_education,expected", [(False, "noedu"), (True, "edu")])
def test_load_mid_seed_threads_escort_passive_education_into_the_seed(
        tmp_path, escort_passive_education, expected):
    """The flag must REACH the education_flag derivation: p12's only leg is the passive
    escort code 13, which is education exactly when the trip build maps it there."""
    from braunschweig.popsim.mid import load_mid_seed
    _write_mini_mid(tmp_path)
    _hh, pers, _rep = load_mid_seed(
        tmp_path, day_filter_values=(), kreis_control_entries=_universe_entries(),
        kreis_seed_rng=np.random.RandomState(0),
        escort_passive_education=escort_passive_education, exclude_rbw_legs=True)
    assert dict(zip(pers["P_ID"], pers["education_flag"]))[12] == expected


@pytest.mark.parametrize("escort_passive_education,expected", [(False, "noedu"), (True, "edu")])
def test_project_completed_seed_threads_escort_passive_education_into_the_seed(
        tmp_path, escort_passive_education, expected):
    """The TWIN of the test above (the two paths must not diverge on the flag)."""
    donor_dir = _write_wege_only(tmp_path)
    cols, households, persons = _completed_donor_frames()
    _seed_hh, seed_p = mid.project_completed_seed(
        households, persons, cols, kreis_control_entries=_universe_entries(),
        kreis_seed_rng=np.random.RandomState(0), mid_dir=donor_dir,
        escort_passive_education=escort_passive_education, exclude_rbw_legs=True)
    assert dict(zip(seed_p[cols.person_id], seed_p["education_flag"]))["p12"] == expected


@pytest.mark.parametrize("exclude_rbw_legs,expected", [
    (True, "nonemployed_nowork"), (False, "nonemployed_work")])
def test_both_seed_paths_thread_exclude_rbw_legs_into_the_seed(
        tmp_path, exclude_rbw_legs, expected):
    """Controller ruling R8 through both twins: p13's only work leg is rbW, so its label
    must follow the trip build's flag on EITHER path."""
    from braunschweig.popsim.mid import load_mid_seed
    _write_mini_mid(tmp_path)
    _hh, pers, _rep = load_mid_seed(
        tmp_path, day_filter_values=(), kreis_control_entries=_universe_entries(),
        kreis_seed_rng=np.random.RandomState(0),
        escort_passive_education=False, exclude_rbw_legs=exclude_rbw_legs)
    assert dict(zip(pers["P_ID"], pers["work_by_employment"]))[13] == expected

    donor_dir = _write_wege_only(tmp_path)
    cols, households, persons = _completed_donor_frames()
    _seed_hh, seed_p = mid.project_completed_seed(
        households, persons, cols, kreis_control_entries=_universe_entries(),
        kreis_seed_rng=np.random.RandomState(0), mid_dir=donor_dir,
        escort_passive_education=False, exclude_rbw_legs=exclude_rbw_legs)
    assert dict(zip(seed_p[cols.person_id], seed_p["work_by_employment"]))["p13"] == expected


def test_load_mid_seed_off_path_no_universe_control_touches_wege(tmp_path):
    """OFF byte-identity: with neither universe entry active, load_mid_seed must not touch
    MiD2023_Wege.csv at all -- proven by NOT writing that file."""
    from braunschweig.popsim.mid import load_mid_seed
    _write_mini_mid(tmp_path, with_wege=False)
    assert not (tmp_path / "MiD2023_Wege.csv").exists()
    _hh, pers_off, _rep = load_mid_seed(
        tmp_path, day_filter_values=(),
        kreis_control_entries=[_universe_entries()[0]],   # employment_status only
        kreis_seed_rng=np.random.RandomState(0))
    assert "work_by_employment" not in pers_off.columns
    assert "education_flag" not in pers_off.columns
    assert not (tmp_path / "MiD2023_Wege.csv").exists()


def test_project_completed_seed_off_path_needs_no_mid_dir(tmp_path):
    """The TWIN of the OFF-path test: with neither universe entry active, the projected
    path must not require mid_dir either (nothing reads the Wege table)."""
    cols, households, persons = _completed_donor_frames()
    _seed_hh, seed_p = mid.project_completed_seed(
        households, persons, cols, kreis_control_entries=[_universe_entries()[0]],
        kreis_seed_rng=np.random.RandomState(0))
    assert "work_by_employment" not in seed_p.columns
    assert "education_flag" not in seed_p.columns


def test_project_completed_seed_universe_control_requires_mid_dir():
    """No silent fallback: a universe entry active without mid_dir must fail fast, and the
    message must NAME the entries that demanded the Wege table."""
    cols, households, persons = _completed_donor_frames()
    with pytest.raises(ValueError, match="mid_dir is not set") as excinfo:
        mid.project_completed_seed(
            households, persons, cols, kreis_control_entries=_universe_entries(),
            kreis_seed_rng=np.random.RandomState(0))
    assert "work_by_employment" in str(excinfo.value)
    assert "education_6_17" in str(excinfo.value)


def test_education_flag_is_derived_once_for_every_active_age_band(tmp_path):
    """Every education-by-age entry reads the SAME education_flag column, so activating
    two bands must produce exactly one column, not two derivations that could disagree."""
    from braunschweig.popsim.kreis_attribute_control import EDUCATION_FLAG_CATEGORIES
    from braunschweig.popsim.mid import load_mid_seed
    _write_mini_mid(tmp_path)
    entries = _universe_entries() + [
        _universe_entry("education_0_5", "education_flag", EDUCATION_FLAG_CATEGORIES,
                        min_age=0, max_age=5)]
    _hh, pers, _rep = load_mid_seed(
        tmp_path, day_filter_values=(), kreis_control_entries=entries,
        kreis_seed_rng=np.random.RandomState(0),
        escort_passive_education=True, exclude_rbw_legs=True)
    assert list(pers.columns).count("education_flag") == 1
    assert set(pers["education_flag"]) <= set(EDUCATION_FLAG_CATEGORIES)


# --------------------------------------------------------------------------- #
# Task 3: registry entries, toggles, replacement rules (Plan B, issue #368,
# ADR-0109). The four target CSVs are committed (a prior task built and closed
# them), so these tests exercise the REAL registry entries and REAL config-toggle
# wiring end to end -- unlike the ad hoc entries used above for the seed-wiring
# proof, which deliberately stayed independent of the registration.
# --------------------------------------------------------------------------- #

def test_registry_carries_the_four_universe_entries_as_hard_person_controls():
    from braunschweig.popsim.kreis_attribute_control import (
        REGISTRY, EDUCATION_AGE_BOUNDS, WORK_BY_EMPLOYMENT_CATEGORIES)
    by = {c.name: c for c in REGISTRY}
    w = by["work_by_employment"]
    assert (w.level, w.tier, w.min_age, w.max_age, w.seed_column) == ("person", "hard", 14, None, "work_by_employment")
    assert [lbl for lbl, _ in w.categories] == list(WORK_BY_EMPLOYMENT_CATEGORIES)
    for name, (lo, hi) in EDUCATION_AGE_BOUNDS.items():
        e = by[name]
        assert (e.seed_column, e.tier, e.min_age, e.max_age) == ("education_flag", "hard", lo, hi)
        assert e.target_csv_relpath.endswith(f"target2026_{name}_by_kreis.csv")


def test_importance_group_is_kreis_hard_for_every_rendered_column():
    from braunschweig.popsim import control_spec as cs
    from braunschweig.popsim.kreis_attribute_control import REGISTRY, control_columns
    for c in REGISTRY:
        if c.name in ("work_by_employment", "education_0_5", "education_6_17", "education_18plus"):
            for col in control_columns(c):
                assert cs.importance_group_for_field(f"{col}_KREIS") == "kreis_hard", col


def test_toggles_registered_with_the_decided_defaults():
    from braunschweig.popsim.stage import config_keys as ck
    assert ck._KREIS_CONTROL_TOGGLE_KEY["work_by_employment"] == ck.KEY_WORK_BY_EMPLOYMENT_CONTROL
    assert all(ck._KREIS_CONTROL_TOGGLE_KEY[n] == ck.KEY_EDUCATION_BY_AGE_CONTROL
               for n in ("education_0_5", "education_6_17", "education_18plus"))
    assert ck._KREIS_CONTROL_DEFAULT["work_by_employment"] == "on" and ck._KREIS_CONTROL_DEFAULT["education_6_17"] == "on"
    assert ck._KREIS_CONTROL_DEFAULT["work_participation"] == "off" and ck._KREIS_CONTROL_DEFAULT["education_participation"] == "off"
    # The three education_by_age entries share ONE config toggle, so their DEFAULT values
    # must agree by construction (config_keys._EDUCATION_BY_AGE_DEFAULT) -- a real run only
    # ever resolves one value for all three. Pinned explicitly (not just relied on via the
    # shared constant) so a future edit that reintroduces three independent literals here
    # cannot silently make configure() (which reads the "education_6_17" entry) disagree
    # with a test double that resolves the shared key via a different one of the three names.
    assert (ck._KREIS_CONTROL_DEFAULT["education_0_5"]
            == ck._KREIS_CONTROL_DEFAULT["education_6_17"]
            == ck._KREIS_CONTROL_DEFAULT["education_18plus"])


class _Ctx:
    def __init__(self, overrides):
        from braunschweig.popsim.stage import config_keys as ck
        self._v = {ck._KREIS_CONTROL_TOGGLE_KEY[n]: d for n, d in ck._KREIS_CONTROL_DEFAULT.items()}
        # configure() declares the role split of the student education entry with its default too.
        self._v[ck.KEY_STUDENT_EDUCATION_ROLE_SPLIT] = ck.DEFAULT_STUDENT_EDUCATION_ROLE_SPLIT
        self._v.update(overrides)

    def config(self, key):
        return self._v[key]


def test_default_configuration_activates_the_new_and_drops_the_replaced_controls():
    from braunschweig.popsim.stage.source_resolution import active_kreis_entries
    names = {e.name for e in active_kreis_entries(_Ctx({}), "mid")}
    # education_18plus is itself replaced by the student education entries under the default
    # switches (A3, ADR-0211; pinned by test_student_education_entries_replace_education_18plus).
    assert {"work_by_employment", "education_0_5", "education_6_17",
            "employment_status"} <= names
    assert not ({"work_participation", "education_participation"} & names)


@pytest.mark.parametrize("overrides, keys", [
    ({"braunschweig.population.popsim.work_participation_kreis_control": "on"},
     ("braunschweig.population.popsim.work_by_employment_kreis_control",
      "braunschweig.population.popsim.work_participation_kreis_control")),
    ({"braunschweig.population.popsim.employment_status_kreis_control": "off"},
     ("braunschweig.population.popsim.work_by_employment_kreis_control",
      "braunschweig.population.popsim.employment_status_kreis_control")),
    ({"braunschweig.population.popsim.education_participation_kreis_control": "on"},
     ("braunschweig.population.popsim.education_by_age_kreis_control",
      "braunschweig.population.popsim.education_participation_kreis_control")),
])
def test_contradictory_toggles_raise_naming_both_keys(overrides, keys):
    """Each of the three raises must name BOTH the replacement's and the legacy/dependency
    key, fully qualified, so a user can grep their config for the exact string (fix round 1
    item 6) -- asserting a single ``match`` substring left the second key name unverified."""
    from braunschweig.popsim.stage.source_resolution import active_kreis_entries
    with pytest.raises(ValueError) as excinfo:
        active_kreis_entries(_Ctx(overrides), "mid")
    message = str(excinfo.value)
    for key in keys:
        assert key in message, f"{key!r} not found in raise message: {message!r}"


def test_legacy_configuration_is_unchanged(tmp_path):
    """New toggles off + old ones on = exactly today's active set (OFF path). The student
    entries (A3, ADR-0211) need the Plan B entries, so the legacy configuration has them off."""
    from braunschweig.popsim.stage.source_resolution import active_kreis_entries
    ctx = _Ctx({"braunschweig.population.popsim.work_by_employment_kreis_control": "off",
                "braunschweig.population.popsim.own_work_by_status_kreis_control": "off",
                "braunschweig.population.popsim.work_time_class_kreis_control": "off",
                "braunschweig.population.popsim.student_education_kreis_control": "off",
                "braunschweig.population.popsim.student_work_leg_kreis_control": "off",
                "braunschweig.population.popsim.student_season_ticket_kreis_control": "off",
                "braunschweig.population.popsim.education_by_age_kreis_control": "off",
                "braunschweig.population.popsim.work_participation_kreis_control": "on",
                "braunschweig.population.popsim.education_participation_kreis_control": "on"})
    assert [e.name for e in active_kreis_entries(ctx, "mid")] == [
        "economic_status", "number_of_cars", "number_of_bicycles", "has_ebike", "trip_class", "employment_status",
        "pt_ticket_group4", "work_participation", "leisure_participation", "education_participation", "escort_participation"]


# --------------------------------------------------------------------------- #
# Final fix wave, item 1: the PRODUCTION parquet load set must carry every active
# universe control's denominator columns.
#
# The tests above all run on `_cells()`, which hands the denominator helpers all 101
# single-year columns for both sexes. The production stage never loads that set: it
# resolves the parquet columns through `stage._resolve_cell_load_columns`, which (before
# this fix) requested single-year ages only INCIDENTALLY -- 10-19 for the fine teen bands
# and 16+ for the employment grid. `education_0_5` therefore had NO column of its band and
# `education_6_17` silently lost ages 6-9. The tests below drive that REAL resolution
# instead of a pre-populated fixture, so the same gap can never reopen unnoticed.
# --------------------------------------------------------------------------- #

# The production control configuration (configs/base_bs.yml): catalog source, MiD seed,
# all four tiers, employment grid / ownership grid / fine teen bands / income tilt ON.
_PRODUCTION_TIERS = ("tier0", "tier1", "tier2", "tier3")
_KEY_INCOME_TILT = "braunschweig.population.popsim.income_spatial_tilt"


def _write_prepared_cells_parquet(tmp_path, base_cols):
    """A parquet whose SCHEMA mirrors the production prepared-cells file for the columns
    this test is about: every catalog census-source column plus the single-year
    ``{M,F}_AGE_<year>`` columns for ages 0-100.

    The real file carries that full single-year range for both sexes (measured against its
    schema during the whole-branch review: 174/174 columns for the 14+ employment universe,
    166/166 for 18+). The defect was never a missing parquet column -- it was the load
    SELECTION -- so a schema-faithful synthetic file is what discriminates here.
    """
    from braunschweig.popsim.stage.controls_builder import SINGLE_YEAR_MAX_AGE
    columns = list(dict.fromkeys([
        "GITTER_ID_100m",
        *base_cols,
        *(f"{prefix}_AGE_{year}"
          for prefix in ("M", "F")
          for year in range(0, SINGLE_YEAR_MAX_AGE + 1)),
    ]))
    path = tmp_path / "prepared_cells.parquet"
    pd.DataFrame({name: [1.0, 2.0] for name in columns}).to_parquet(path, index=False)
    return path


def _resolve_production_load_columns(tmp_path):
    """Run the stage's OWN column resolution under the production configuration.

    Returns ``(load_cols, active_entries)``.
    """
    from braunschweig.popsim import stage

    ctx = _Ctx({_KEY_INCOME_TILT: True})
    active_entries = stage.active_kreis_entries(ctx, "mid")
    controls_df, base_cols = stage._build_control_frame(
        "catalog", None, "mid", _PRODUCTION_TIERS, True,
        tuple(entry.name for entry in active_entries), "uniform",
        fine_teen_age_bands=True, ownership_grid_on=True)
    assert not controls_df.empty
    cells_path = _write_prepared_cells_parquet(tmp_path, base_cols)
    load_cols = stage._resolve_cell_load_columns(
        ctx, "catalog", "mid", _PRODUCTION_TIERS, base_cols, True, cells_path,
        active_entries, fine_teen_age_bands=True, ownership_grid_on=True)
    return load_cols, active_entries


def test_production_load_columns_cover_every_active_universe_denominator(tmp_path):
    """Every active age-universe control's per-Kreis denominator is computable, and
    COMPLETE, from the columns the stage actually loads.

    Each cell column holds 1.0 in the first row and 2.0 in the second, so a per-Kreis total
    of ``2 * (upper - lower + 1)`` for the first Kreis proves that ALL of the band's
    ``{M,F}_AGE_<year>`` columns -- both sexes, every year -- reached the frame. A single
    missing year makes the assertion fail rather than silently shrinking the universe.
    """
    from braunschweig.popsim.stage import (
        person_total_by_kreis_age_range, person_total_by_kreis_min_age)

    load_cols, active_entries = _resolve_production_load_columns(tmp_path)
    # The production predicate itself ("which entries have an age universe, over which
    # years"), so this test cannot drift from what the load path actually derives; the
    # membership assertion below is what keeps an empty list from passing vacuously.
    universe_entries = age_universe_entries(active_entries)
    # Guard the guard: if the REGISTRY ever stops declaring age universes, an empty loop
    # below would pass while asserting nothing.
    assert {entry.name for entry, _, _ in universe_entries} >= {
        "employment_status", "work_by_employment", "education_0_5", "education_6_17",
        *_STUDENT_ENTRY_NAMES}

    cells = pd.DataFrame({name: [1.0, 2.0] for name in load_cols})
    kreis = pd.Series(["03101", "03102"])
    for entry, lower, upper in universe_entries:
        expected_columns = [f"{prefix}_AGE_{year}"
                            for prefix in ("M", "F")
                            for year in range(lower, upper + 1)]
        missing = [c for c in expected_columns if c not in load_cols]
        assert not missing, (
            f"{entry.name}: {len(missing)} of {len(expected_columns)} denominator columns "
            f"are not in the resolved parquet load set (e.g. {missing[:6]})")
        totals = person_total_by_kreis_age_range(cells, kreis, lower, upper)
        assert totals["03101"] == pytest.approx(2 * (upper - lower + 1))
        assert totals["03102"] == pytest.approx(4 * (upper - lower + 1))
        if entry.max_age is None:
            # The stage dispatches an entry without an upper bound to the min_age entry
            # point; it must agree with the range helper on the same universe.
            assert person_total_by_kreis_min_age(cells, kreis, entry.min_age) == totals


def test_age_range_denominator_raises_on_a_partially_covered_band():
    """The complete-coverage guard: a band that is only PARTLY present raises and names the
    missing years, instead of returning a plausible total over a shorter universe.

    This is the half of the fix that catches a future load-set regression -- ``education_6_17``
    was silently computed over ages 10-17 because SOME of its columns were present, which the
    old "no columns at all" guard could not see.
    """
    cells, kreis = _cells()
    partial = cells.drop(columns=[f"{prefix}_AGE_{year}"
                                  for prefix in ("M", "F") for year in range(6, 10)])
    with pytest.raises(RuntimeError) as excinfo:
        person_total_by_kreis_age_range(partial, kreis, 6, 17)
    message = str(excinfo.value)
    assert "6, 7, 8, 9" in message
    assert "8 of the 24" in message


# --- The per-Kreis denominator cache is keyed on the EFFECTIVE band (#368 minor T1-3) ---


def test_age_band_by_entry_name_reads_the_bands_off_age_universe_entries(monkeypatch):
    """The band map the stage keys its denominator cache on comes from
    ``age_universe_entries``, never from a second reading of the entries' raw fields.

    ``age_universe_entries`` is the single home of the "which entries have an age universe,
    and over which years" rule that ``universe_age_census_columns`` (the parquet load set)
    also reads. Deriving the denominator band a second time is exactly how the load set and
    the denominator drifted apart before this package's critical fix, so this test pins the
    map to that one predicate: a monkeypatched predicate must move the map with it.
    """
    from braunschweig.popsim.stage import controls_builder

    entry = _entry(6, 17)
    assert controls_builder.age_band_by_entry_name((entry,)) == {"edu_test": (6, 17)}

    # Shift the predicate's answer: a map that re-read entry.min_age / entry.max_age
    # itself would still report (6, 17) here.
    monkeypatch.setattr(controls_builder, "age_universe_entries",
                        lambda entries, **kwargs: ((entry, 3, 4),))
    assert controls_builder.age_band_by_entry_name((entry,)) == {"edu_test": (3, 4)}


def test_coinciding_universes_share_one_denominator_band():
    """Two entries describing the SAME universe must map to ONE band, so the stage computes
    that per-Kreis total once instead of once per entry.

    An omitted ``min_age`` means "from age 0" -- ``age_universe_entries`` normalises it --
    so an entry declaring ``(None, 5)`` and one declaring ``(0, 5)`` are the same universe.
    Keying the stage's denominator cache on the RAW ``(min_age, max_age)`` pair made those
    two DISTINCT keys and recomputed the identical single-year sum for the second entry;
    keying it on the band returned here cannot.
    """
    from dataclasses import replace

    from braunschweig.popsim.stage import controls_builder

    omitted = replace(_entry(None, 5), name="omitted_lower")
    explicit = replace(_entry(0, 5), name="explicit_lower")
    bands = controls_builder.age_band_by_entry_name((omitted, explicit))

    assert bands == {"omitted_lower": (0, 5), "explicit_lower": (0, 5)}
    # One distinct band -> one cache key -> one computation.
    assert len(set(bands.values())) == 1


def test_education_seed_labels_do_not_depend_on_the_category_tuple_order(monkeypatch):
    """Reordering ``EDUCATION_FLAG_CATEGORIES`` must not invert the seed.

    The tuple is a CATEGORY ORDER: it fixes which target CSV column belongs to which
    control category. The seed's two LABELS are a different fact, and taking them by
    positional unpack from that tuple silently coupled the two -- a display-driven reorder
    to ``("noedu", "edu")`` would have labelled every education participant ``noedu``,
    with the control targets still keyed the other way round. Named constants decouple
    them, so a reversed tuple leaves the seed's labels exactly where they were.
    """
    from braunschweig.popsim import kreis_attribute_control as kac
    from braunschweig.popsim.mid import participation

    persons, wege = _persons_wege()
    expected = ["noedu", "edu", "noedu", "noedu", "noedu"]
    assert derive_education_flag_seed_labels(persons, wege) == expected

    monkeypatch.setattr(kac, "EDUCATION_FLAG_CATEGORIES",
                        tuple(reversed(kac.EDUCATION_FLAG_CATEGORIES)))
    # raising=False: the seed module no longer binds the tuple at all, which is precisely
    # the decoupling under test -- but reverse it wherever it is still bound, so this test
    # would still discriminate if the import came back.
    monkeypatch.setattr(participation, "EDUCATION_FLAG_CATEGORIES",
                        tuple(reversed(kac.EDUCATION_FLAG_CATEGORIES)), raising=False)
    assert derive_education_flag_seed_labels(persons, wege) == expected


def derive_education_flag_seed_labels(persons, wege):
    from braunschweig.popsim.mid.participation import derive_education_flag_seed

    return derive_education_flag_seed(
        persons, wege, escort_passive_education=False, exclude_rbw_legs=True
    )["education_flag"].tolist()


def test_the_band_map_reproduces_the_previous_inline_formula_for_every_production_entry():
    """The band map must be VALUE-identical to the inline derivation it replaced.

    The stage used to derive each entry's denominator band at the call site as
    ``(min_age or 0, max_age or SINGLE_YEAR_MAX_AGE)``. Reading it from
    ``age_band_by_entry_name`` instead is a refactor, and the per-Kreis denominators it
    feeds go into the PopulationSim work-dir batch signature
    (``stage.batch_cache.compute_batch_config_signature`` hashes the kreis target table's
    CONTENT). A band that moved by even one year would therefore not just change a control
    target -- it would purge every completed batch of a warm work_dir. This pins the
    equivalence over the real REGISTRY rather than over a fixture.
    """
    from braunschweig.popsim.stage import active_kreis_entries
    from braunschweig.popsim.stage.controls_builder import (
        SINGLE_YEAR_MAX_AGE, age_band_by_entry_name)
    from tests.stage_context import KreisToggleContext

    # No overrides -> every toggle at its declared default (the production state).
    active = active_kreis_entries(KreisToggleContext(), "mid")
    bands = age_band_by_entry_name(active)
    expected = {
        control.name: (0 if control.min_age is None else int(control.min_age),
                       int(SINGLE_YEAR_MAX_AGE) if control.max_age is None
                       else int(control.max_age))
        for control in active
        if control.level == "person"
        and not (control.min_age is None and control.max_age is None)
    }
    assert bands == expected
    # Guard the guard: the production registry really does declare age universes, so the
    # comparison above is not two empty dicts.
    assert set(bands) >= {"employment_status", "work_by_employment",
                          "education_0_5", "education_6_17", *_STUDENT_ENTRY_NAMES}


def test_the_cells_parquet_footer_is_read_once_when_both_grids_are_on(tmp_path, monkeypatch):
    """The parquet FOOTER must be opened once, not once per grid.

    Both the employment grid and the ownership grid need the parquet's column names to
    decide what is available, and each opened the file itself -- so with both flags on
    (the production state) the footer of a multi-hundred-column file was parsed twice for
    one identical answer (issue #327). The schema is a property of the file, not of the
    grid asking.
    """
    import pyarrow.parquet as pq

    from braunschweig.popsim import stage
    from braunschweig.popsim.stage import controls_builder as cb

    ctx = _Ctx({_KEY_INCOME_TILT: True})
    active_entries = stage.active_kreis_entries(ctx, "mid")
    _controls_df, base_cols = stage._build_control_frame(
        "catalog", None, "mid", _PRODUCTION_TIERS, True,
        tuple(entry.name for entry in active_entries), "uniform",
        fine_teen_age_bands=True, ownership_grid_on=True)
    cells_path = _write_prepared_cells_parquet(tmp_path, base_cols)

    opened: list[str] = []
    real_parquet_file = pq.ParquetFile

    def _counting_parquet_file(path, *args, **kwargs):
        opened.append(str(path))
        return real_parquet_file(path, *args, **kwargs)

    monkeypatch.setattr(pq, "ParquetFile", _counting_parquet_file)
    load_cols = stage._resolve_cell_load_columns(
        ctx, "catalog", "mid", _PRODUCTION_TIERS, base_cols, True, cells_path,
        active_entries, fine_teen_age_bands=True, ownership_grid_on=True)

    assert opened == [str(cells_path)], opened
    # Guard the guard: the resolution really did run both grid branches, so "once" is not
    # "never" -- the ownership dwelling columns and the universe ages are both present.
    from braunschweig.popsim.ownership_grid import DWELLING_INPUT_COLUMNS
    assert any(c in load_cols for c in DWELLING_INPUT_COLUMNS)
    assert set(cb.universe_age_census_columns(active_entries)) <= set(load_cols)


# ---------------------------------------------------------------------------
# Issue #372 task 4: the education_flag seed must count exactly the code-13 legs the
# trip build realises as education under escort_passive_from_adult -- a child paired
# with a SHOPPING adult goes shopping, not to their own Kita.
# ---------------------------------------------------------------------------

def _passive_escort_persons_wege():
    """One household: a shopping adult and a 5-year-old whose ONLY leg is passive escort
    (W_ZWECK 13) departing in the same minute as the adult's shopping leg."""
    persons = pd.DataFrame({
        "H_ID": [1, 1], "P_ID": [1, 2], "HP_ALTER": [35, 5], "anzwege1": [1, 1],
        "member_imputed": [False, False],
        "source_H_ID": [1, 1], "source_P_ID": [1, 2]})
    wege = pd.DataFrame({
        "H_ID": [1, 1], "P_ID": [1, 2], "W_ID": [1, 1],
        "W_ZWECK": [4, 13], "W_RBW": [0, 0],
        "W_SZS": [8, 8], "W_SZM": [0, 0], "HP_ALTER": [35, 5]})
    return persons, wege


def test_education_flag_follows_the_paired_adults_purpose_under_escort_passive_from_adult():
    from braunschweig.popsim.mid.participation import derive_education_flag_seed
    persons, wege = _passive_escort_persons_wege()
    without_pairing = derive_education_flag_seed(
        persons, wege, escort_passive_education=True, exclude_rbw_legs=True)
    with_pairing = derive_education_flag_seed(
        persons, wege, escort_passive_education=True, exclude_rbw_legs=True,
        escort_passive_from_adult=True)
    assert without_pairing["education_flag"].tolist() == ["noedu", "edu"]
    assert with_pairing["education_flag"].tolist() == ["noedu", "noedu"]


def test_education_flag_keeps_an_unpaired_passive_leg_as_education():
    """An UNPAIRED code-13 leg keeps the escort_passive_education relabel, exactly as
    map_purpose does -- the seed must not silently drop it."""
    from braunschweig.popsim.mid.participation import derive_education_flag_seed
    persons, wege = _passive_escort_persons_wege()
    # Move the adult's leg five hours away: no candidate within the pairing window.
    wege.loc[wege["P_ID"] == 1, "W_SZS"] = 13
    out = derive_education_flag_seed(
        persons, wege, escort_passive_education=True, exclude_rbw_legs=True,
        escort_passive_from_adult=True)
    assert out["education_flag"].tolist() == ["noedu", "edu"]


def test_education_flag_pairing_uses_the_trip_builds_leg_universe():
    """Fix round 1, IMPORTANT 2 (controller ruling C-R12): the nearest adult leg in the raw
    table is an rbW summary leg the trip build DROPS, so the seed must pair with the runner-up
    (the adult's Kita drop-off) exactly as the plan does -- and read the child as 'edu'.

    With the raw (unfiltered) universe the rbW work leg would win on time and the child would be
    seeded 'noedu', i.e. the seed and the plan would describe different days."""
    from braunschweig.popsim.mid.participation import derive_education_flag_seed
    persons = pd.DataFrame({
        "H_ID": [1, 1], "P_ID": [1, 2], "HP_ALTER": [35, 5], "anzwege1": [2, 1],
        "member_imputed": [False, False],
        "source_H_ID": [1, 1], "source_P_ID": [1, 2]})
    wege = pd.DataFrame({
        "H_ID": [1, 1, 1], "P_ID": [1, 1, 2], "W_ID": [1, 2, 1],
        # The adult's rbW leg departs in the same minute as the child's passive leg; the real
        # Bringen/Holen leg (W_ZWECK 6) is five minutes later.
        "W_ZWECK": [1, 6, 13], "W_RBW": [1, 0, 0],
        "W_SZS": [8, 8, 8], "W_SZM": [0, 5, 0], "HP_ALTER": [35, 35, 5],
        "W_SO1": [1, 809, 1]})
    kept = derive_education_flag_seed(
        persons, wege, escort_passive_education=True, exclude_rbw_legs=True,
        escort_passive_from_adult=True)
    assert kept["education_flag"].tolist() == ["noedu", "edu"]
    # Control: on the RAW universe the rbW leg wins the pairing and the child loses education.
    raw = derive_education_flag_seed(
        persons, wege, escort_passive_education=True, exclude_rbw_legs=False,
        escort_passive_from_adult=True)
    assert raw["education_flag"].tolist() == ["noedu", "noedu"]


def _leading_arrive_home_persons_wege():
    """One household: the adult's FIRST leg is a leading arrive-home leg (W_ZWECK 8 with
    W_SO1 == 2, i.e. from before the observed diary window) departing in the same minute as
    the 5-year-old's passive escort leg; the adult's real Bringen/Holen leg is 5 minutes
    later. The trip build DROPS that leading leg, so the pairing must reach the second one."""
    persons = pd.DataFrame({
        "H_ID": [1, 1], "P_ID": [1, 2], "HP_ALTER": [35, 5], "anzwege1": [2, 1],
        "member_imputed": [False, False],
        "source_H_ID": [1, 1], "source_P_ID": [1, 2]})
    wege = pd.DataFrame({
        "H_ID": [1, 1, 1], "P_ID": [1, 1, 2], "W_ID": [1, 2, 1],
        "W_ZWECK": [8, 6, 13], "W_RBW": [0, 0, 0],
        "W_SZS": [8, 8, 8], "W_SZM": [0, 5, 0], "HP_ALTER": [35, 35, 5],
        "W_SO1": [2, 809, 1]})
    return persons, wege


@pytest.mark.parametrize("drop_leading_arrive_home_leg,expected", [
    (True, ["noedu", "edu"]), (False, ["noedu", "noedu"])])
def test_education_flag_pairing_follows_the_leading_arrive_home_drop(
        drop_leading_arrive_home_leg, expected):
    """Fix round 2 (ruling C-R12, second half): with the drop ON the leading arrive-home leg
    is gone and the child pairs with the adult's Bringen/Holen leg (-> edu); with it OFF that
    leg wins on time and gives the child 'home' (-> noedu). Either way the seed must agree
    with what the trip build realises."""
    from braunschweig.popsim.mid.participation import derive_education_flag_seed
    persons, wege = _leading_arrive_home_persons_wege()
    out = derive_education_flag_seed(
        persons, wege, escort_passive_education=True, exclude_rbw_legs=True,
        escort_passive_from_adult=True,
        drop_leading_arrive_home_leg=drop_leading_arrive_home_leg)
    assert out["education_flag"].tolist() == expected


# --------------------------------------------------------------------------- #
# Fix round 2 item 1(b): education_flag_drop_leading_arrive_home_leg must REACH
# derive_education_flag_seed from every layer that carries it.
# --------------------------------------------------------------------------- #

def _capture_education_flag_seed(monkeypatch):
    """Replace derive_education_flag_seed in seed_loading with a capturing pass-through."""
    from braunschweig.popsim.mid import seed_loading
    captured = {}
    real = seed_loading.derive_education_flag_seed

    def capturing(persons, wege, **kwargs):
        captured["drop_leading_arrive_home_leg"] = kwargs.get("drop_leading_arrive_home_leg")
        captured["escort_passive_from_adult"] = kwargs.get("escort_passive_from_adult")
        # Issue #373 cleanup wave, item 3: the two remaining purpose-package flags reached
        # this call site without a test asserting the VALUE arrives (only presence/absence
        # of escort_passive_from_adult was pinned above).
        captured["w_zweck_10_as_leisure"] = kwargs.get("w_zweck_10_as_leisure")
        captured["passive_pair_max_gap_minutes"] = kwargs.get("passive_pair_max_gap_minutes")
        captured["passive_pair_adult_min_age_years"] = kwargs.get(
            "passive_pair_adult_min_age_years")
        return real(persons, wege, **kwargs)

    monkeypatch.setattr(seed_loading, "derive_education_flag_seed", capturing)
    return captured


def test_load_mid_seed_forwards_the_education_flag_leading_drop(tmp_path, monkeypatch):
    from braunschweig.popsim.mid import load_mid_seed
    captured = _capture_education_flag_seed(monkeypatch)
    _write_mini_mid(tmp_path)
    load_mid_seed(
        tmp_path, day_filter_values=(), kreis_control_entries=_universe_entries(),
        kreis_seed_rng=np.random.RandomState(0),
        escort_passive_education=True, exclude_rbw_legs=True,
        escort_passive_from_adult=True,
        w_zweck_10_as_leisure=True, passive_pair_max_gap_minutes=22.0,
        passive_pair_adult_min_age_years=16,
        education_flag_drop_leading_arrive_home_leg=True)
    assert captured["escort_passive_from_adult"] is True
    assert captured["drop_leading_arrive_home_leg"] is True
    # Non-default values (module code default is False / DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES),
    # so a forwarding regression that silently falls back to the callee's own default would
    # be caught here, not just a KeyError on a missing kwarg.
    assert captured["w_zweck_10_as_leisure"] is True
    assert captured["passive_pair_max_gap_minutes"] == 22.0
    assert captured["passive_pair_adult_min_age_years"] == 16


def test_project_completed_seed_forwards_the_education_flag_leading_drop(tmp_path, monkeypatch):
    """The TWIN of the test above: the two seed paths must not diverge on this either."""
    captured = _capture_education_flag_seed(monkeypatch)
    donor_dir = _write_wege_only(tmp_path)
    cols, households, persons = _completed_donor_frames()
    mid.project_completed_seed(
        households, persons, cols, kreis_control_entries=_universe_entries(),
        kreis_seed_rng=np.random.RandomState(0), mid_dir=donor_dir,
        escort_passive_education=True, exclude_rbw_legs=True,
        escort_passive_from_adult=True,
        w_zweck_10_as_leisure=True, passive_pair_max_gap_minutes=22.0,
        passive_pair_adult_min_age_years=16,
        education_flag_drop_leading_arrive_home_leg=True)
    assert captured["escort_passive_from_adult"] is True
    assert captured["drop_leading_arrive_home_leg"] is True
    assert captured["w_zweck_10_as_leisure"] is True
    assert captured["passive_pair_max_gap_minutes"] == 22.0
    assert captured["passive_pair_adult_min_age_years"] == 16


class _SeedInfoContext:
    """The minimal ExecuteContext surface _build_populationsim_seed touches."""

    def __init__(self, staged=None):
        self._staged = staged or {}
        self.info = {}

    def stage(self, name):
        return self._staged[name]

    def set_info(self, key, value):
        self.info[key] = value


def test_build_populationsim_seed_forwards_the_leading_drop_to_both_mid_branches(monkeypatch):
    """The popsim stage reads ONE config key and must hand it to whichever seed loader runs:
    the education_flag pairing universe has to be the trip build's on both paths (ruling
    C-R12). Both loaders are replaced by capturing stubs, so this pins the CALL, not the
    seed."""
    from braunschweig.popsim import stage as popsim_stage

    captured = {}

    class _Report:
        completeness_rate = 1.0

    def capture_load_mid_seed(mid_dir, **kwargs):
        captured["load_mid_seed"] = kwargs.get("education_flag_drop_leading_arrive_home_leg")
        return pd.DataFrame(), pd.DataFrame(), _Report()

    def capture_project_completed_seed(households, persons, columns, **kwargs):
        captured["project_completed_seed"] = kwargs.get(
            "education_flag_drop_leading_arrive_home_leg")
        return pd.DataFrame(), pd.DataFrame()

    monkeypatch.setattr(popsim_stage.mid, "load_mid_seed", capture_load_mid_seed)
    monkeypatch.setattr(popsim_stage.mid, "project_completed_seed",
                        capture_project_completed_seed)

    class _Source:
        def seed_columns(self):
            from braunschweig.popsim import sources
            return sources.get_source("mid").seed_columns()

    class _Donor:
        # The stage resolves the household counts on the donor table, so the double
        # carries the raw count columns (empty: only the wiring is under test).
        households = pd.DataFrame(columns=["H_ANZAUTO", "anzpedrad", "H_ANZPED"], dtype=int)
        # The stage also resolves employment_status / pt_subscription_type on the donor persons
        # (ADR-0192), so the double carries the raw columns (empty: only the wiring is tested).
        persons = pd.DataFrame(columns=["P_BKAT", "P_FKARTE"], dtype=int)
        completeness_report = _Report()

        class completion_report:
            n_households_filled = 0
            n_persons_added = 0

    popsim_stage._build_populationsim_seed(
        _SeedInfoContext(), _Source(), "mid", "unused", False, (),
        set(), np.random.RandomState(0), None,
        drop_leading_arrive_home_leg=True, escort_passive_from_adult=True)
    popsim_stage._build_populationsim_seed(
        _SeedInfoContext({"completed_donor": _Donor()}), _Source(), "mid", "unused", True, (),
        set(), np.random.RandomState(0), None,
        drop_leading_arrive_home_leg=True, escort_passive_from_adult=True)

    assert captured["load_mid_seed"] is True
    assert captured["project_completed_seed"] is True


def test_build_populationsim_seed_forwards_the_purpose_correctness_flags_to_both_mid_branches(
        monkeypatch):
    """Issue #373 cleanup wave, item 3 (+ the issue #409 follow-up's age floor):
    escort_passive_from_adult, w_zweck_10_as_leisure,
    passive_pair_max_gap_minutes and passive_pair_adult_min_age_years
    reach BOTH mid.load_mid_seed and mid.project_completed_seed
    from _build_populationsim_seed, but no test asserted the VALUE arrives -- the sibling test
    above only pins education_flag_drop_leading_arrive_home_leg. Non-default values are used
    (module code defaults are False / False / DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES) so a
    forwarding regression that silently falls back to the callee's own default is caught, not
    just a missing kwarg."""
    from braunschweig.popsim import stage as popsim_stage

    captured = {}

    class _Report:
        completeness_rate = 1.0

    def capture_load_mid_seed(mid_dir, **kwargs):
        captured["load_mid_seed"] = {
            "escort_passive_from_adult": kwargs.get("escort_passive_from_adult"),
            "w_zweck_10_as_leisure": kwargs.get("w_zweck_10_as_leisure"),
            "passive_pair_max_gap_minutes": kwargs.get("passive_pair_max_gap_minutes"),
            "passive_pair_adult_min_age_years": kwargs.get(
                "passive_pair_adult_min_age_years"),
        }
        return pd.DataFrame(), pd.DataFrame(), _Report()

    def capture_project_completed_seed(households, persons, columns, **kwargs):
        captured["project_completed_seed"] = {
            "escort_passive_from_adult": kwargs.get("escort_passive_from_adult"),
            "w_zweck_10_as_leisure": kwargs.get("w_zweck_10_as_leisure"),
            "passive_pair_max_gap_minutes": kwargs.get("passive_pair_max_gap_minutes"),
            "passive_pair_adult_min_age_years": kwargs.get(
                "passive_pair_adult_min_age_years"),
        }
        return pd.DataFrame(), pd.DataFrame()

    monkeypatch.setattr(popsim_stage.mid, "load_mid_seed", capture_load_mid_seed)
    monkeypatch.setattr(popsim_stage.mid, "project_completed_seed",
                        capture_project_completed_seed)

    class _Source:
        def seed_columns(self):
            from braunschweig.popsim import sources
            return sources.get_source("mid").seed_columns()

    class _Donor:
        households = pd.DataFrame(columns=["H_ANZAUTO", "anzpedrad", "H_ANZPED"], dtype=int)
        # The stage also resolves employment_status / pt_subscription_type on the donor persons
        # (ADR-0192), so the double carries the raw columns (empty: only the wiring is tested).
        persons = pd.DataFrame(columns=["P_BKAT", "P_FKARTE"], dtype=int)
        completeness_report = _Report()

        class completion_report:
            n_households_filled = 0
            n_persons_added = 0

    popsim_stage._build_populationsim_seed(
        _SeedInfoContext(), _Source(), "mid", "unused", False, (),
        set(), np.random.RandomState(0), None,
        escort_passive_from_adult=True, w_zweck_10_as_leisure=True,
        passive_pair_max_gap_minutes=22.0, passive_pair_adult_min_age_years=16)
    popsim_stage._build_populationsim_seed(
        _SeedInfoContext({"completed_donor": _Donor()}), _Source(), "mid", "unused", True, (),
        set(), np.random.RandomState(0), None,
        escort_passive_from_adult=True, w_zweck_10_as_leisure=True,
        passive_pair_max_gap_minutes=22.0, passive_pair_adult_min_age_years=16)

    expected = {
        "escort_passive_from_adult": True,
        "w_zweck_10_as_leisure": True,
        "passive_pair_max_gap_minutes": 22.0,
        "passive_pair_adult_min_age_years": 16,
    }
    assert captured["load_mid_seed"] == expected
    assert captured["project_completed_seed"] == expected


class _StopAtSeedBuild(Exception):
    """Sentinel raised by the capturing _build_populationsim_seed stub below, so
    execute() never reaches the (real, expensive, unmocked) PopulationSim batching
    that follows the seed build."""


def test_execute_forwards_the_purpose_correctness_flags_to_build_populationsim_seed(
        monkeypatch, tmp_path):
    """Issue #373 cleanup wave fix round, IMPORTANT 3: the two tests above pin the PRIVATE
    _build_populationsim_seed function directly, which proves nothing about whether
    braunschweig.popsim.stage.execute() itself actually resolves the three config keys and
    forwards their VALUES into that call. This test drives the PUBLIC execute() entry point
    with a config stub carrying non-default values for the three flags.

    Every OTHER step execute() performs before the seed build (path/scope/RNG resolution,
    donor-source resolution, control-set/KREIS-control assembly, 100 m cell loading and
    grid-column injection) is monkeypatched to a trivial stand-in: none of those steps reads
    or forwards the flags under test, and reproducing their own real behaviour here would only
    duplicate tests/test_popsim_stage_*.py and tests/test_execute_context_config_contract.py
    without adding coverage of the forwarding path this test targets. The stub context is
    STRICT (raises on any key not explicitly stubbed), so an accidentally-unmocked step that
    tries to read a real config key fails loudly here rather than silently reading a wrong
    default. _build_populationsim_seed itself is replaced by a capturing stub that raises a
    private sentinel exception immediately after recording its kwargs, so execute() never
    reaches the real (and here entirely unmocked) PopulationSim batching that follows.
    """
    from braunschweig.popsim import stage as popsim_stage

    class _StrictExecuteContext:
        """synpp's real ExecuteContext.config() contract: single-arg, no default; an
        undeclared/unstubbed key must fail loudly, not silently return a placeholder."""

        def __init__(self, values):
            self._values = values

        def config(self, key):
            if key not in self._values:
                raise AssertionError(
                    f"unexpected context.config({key!r}) call -- either a step this test "
                    "meant to mock away was not mocked, or the stub is missing a key")
            return self._values[key]

        def path(self):
            # The stage writes its census_filtered_report.json here.
            return str(tmp_path)

        def set_info(self, key, value):
            pass

    values = {
        popsim_stage.KEY_MID_PASSENGER_AVAILABILITY: False,
        popsim_stage.KEY_TRIP_CLASS_SEED_COUNTS_CLOSURE: False,
        popsim_stage.KEY_DIARY_PLAN_MATCH: False,
        popsim_stage.KEY_DROP_LEADING_ARRIVE_HOME_LEG: False,
        "braunschweig.population.popsim.return_legs_to_previous_origin": False,
        "braunschweig.population.popsim.drop_inserted_home_copies": False,
        "braunschweig.population.popsim.infer_day_start_away": False,
        "braunschweig.population.popsim.infer_day_start_from_night_shift": False,
        "braunschweig.population.popsim.merge_home_stages": False,
        "braunschweig.population.popsim.merge_work_and_school_stages": False,
        "braunschweig.population.popsim.recode_way_home_reported_as_work_or_school": False,
        "braunschweig.population.popsim.drop_business_legs_between_work_stays": False,
        "braunschweig.population.popsim.insert_missing_outbound_legs": False,
        popsim_stage.KEY_KEEP_OVERNIGHT_OPEN_ENDS: False,
        popsim_stage.KEY_OVERNIGHT_OPEN_END_MAX_NO_ANSWER_SHARE: 0.20,
        popsim_stage.KEY_ESCORT_PASSIVE_EDUCATION: False,
        popsim_stage.KEY_EXCLUDE_RBW_LEGS: False,
        popsim_stage.KEY_SEED_RESOLVE_BINARY_SEX: True,
        popsim_stage.KEY_SEED_RESOLVE_TENURE_BUILDING_TYPE: True,
        popsim_stage.KEY_BUILDING_TYPE_TARGETS_TO_HOUSEHOLDS: True,
        popsim_stage.KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS: False,
        popsim_stage.KEY_TENURE_MIN_HOUSEHOLDS_OUTSIDE_DWELLINGS: 10.0,
        popsim_stage.KEY_SEED_CONTRACT_MODE: "warn",  # NON-default (default is "error")
        # The four flags under test -- all NON-DEFAULT (the pure function's own keyword
        # defaults are False / False / DEFAULT_PASSIVE_PAIR_MAX_GAP_MINUTES=15.0 /
        # DEFAULT_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS=18), so a
        # forwarding regression that silently falls back to the callee's default is caught
        # by a value mismatch below, not just a missing-kwarg KeyError.
        popsim_stage.KEY_W_ZWECK_10_AS_LEISURE: True,
        popsim_stage.KEY_ESCORT_PASSIVE_FROM_ADULT: True,
        popsim_stage.KEY_CONSISTENT_IMMOBILE_PARTICIPATION: True,  # issue #848
        popsim_stage.KEY_PASSIVE_PAIR_MAX_GAP_MINUTES: 22.0,
        popsim_stage.KEY_PASSIVE_PAIR_ADULT_MIN_AGE_YEARS: 16,
        # The #658 input-consistency keys, at their legacy values (execute reads all five).
        popsim_stage.KEY_SCHOOL_AGE: False,
        popsim_stage.KEY_KREIS_BATCH_APPORTIONMENT: "population",
        popsim_stage.KEY_KREIS_CONTROLS_FOLLOW_GRIDS: False,
        popsim_stage.KEY_EMPLOYMENT_LEVEL_SOURCE: "survey",
        popsim_stage.KEY_KREIS_FINE_TOLERANCE: 0.05,
        popsim_stage.KEY_KREIS_FINE_MIN_PERSONS: 1000,
        # The #657 tenure keys, at their legacy values (execute reads both).
        popsim_stage.KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS: False,
        popsim_stage.KEY_TENURE_MIN_HOUSEHOLDS_OUTSIDE_DWELLINGS: 10.0,
        # The #659 household-universe keys, at their legacy values (execute reads all three).
        popsim_stage.KEY_MOVE_PERSONS_OF_HOUSEHOLD_LESS_CELLS: False,
        popsim_stage.KEY_HOUSEHOLD_LESS_CELL_MAX_PERSONS: 20.0,
        popsim_stage.KEY_FAMILY_CONTROLS: "zensus_family5",
        popsim_stage.KEY_LONE_PARENT_FURTHER_ADULT_SHARE: 0.0,  # the code default (#927)
        popsim_stage.KEY_PRIVATE_HOUSEHOLDS_ONLY: False,  # the code default (#938)
        popsim_stage.KEY_BUILDING_TYPE_CONTROL: "own_dwelling",
        # The household swap after PopulationSim, off (execute reads it).
        popsim_stage.KEY_HOUSEHOLD_SWAP: False,
        popsim_stage.KEY_SEED_RESOLVE_VOCATIONAL_DEGREE: False,  # the code default (#927)
        # A2 of the student design (ADR-0211); off, so the stubbed grid step needs no level table.
        popsim_stage.KEY_STUDENT_EMPLOYMENT_CONCEPT: False,
        # The #709 seed-report bound on donors censored by imputed times (execute reads it).
        popsim_stage.KEY_WORK_TIME_CLASS_IMPUTED_TIME_CENSORED_WARN_SHARE: 0.05,
        # The trip build's stage-A mode, read for the work_time_class seed (NON-default, so forwarding shows).
        popsim_stage.KEY_TIME_IMPUTATION_MODE: "whole_chain",
        popsim_stage.KEY_MID_DAY_PLACEMENT: "clock_order",
    }
    context = _StrictExecuteContext(values)

    class _Source:
        name = "mid"

    monkeypatch.setattr(
        popsim_stage, "_read_stage_paths",
        lambda ctx: ("cells.csv", "mid_dir", "controls.csv", "settings.yaml",
                    "logging.yaml", "popsimprep", "uv"))
    monkeypatch.setattr(
        popsim_stage, "_read_batching_and_scope_config",
        lambda ctx: (10, 1, "work_dir", [], "mid", False, False))
    monkeypatch.setattr(
        popsim_stage, "_create_seeded_rngs",
        lambda ctx: (1, np.random.RandomState(1), np.random.RandomState(2),
                     np.random.RandomState(3)))
    monkeypatch.setattr(popsim_stage, "_resolve_source", lambda source_name: _Source())
    # The PopulationSim environment check needs a uv environment; it has its own tests
    # (tests/test_popsim_tool_version.py).
    values[popsim_stage.KEY_POPSIM_VERSION] = "0.10.0+bs.1"
    monkeypatch.setattr(
        popsim_stage.tool_version, "check_populationsim_environment",
        lambda *args, **kwargs: {})
    # The integerizer options are validated right after the environment check; their own
    # tests are in tests/test_popsim_settings_overrides.py.
    # The double hands out the real settings (the neutral ones: plain rounding, both run-time
    # options off), so the version guards of ``execute`` index real keys.
    neutral_settings = popsim_stage.folders.populationsim_overrides_from_config(
        keep_fractional_sample_weights=False, integerizer_draw="off", integerizer_timeout_s=60,
        integerizer_rounding="round", integerizer_penalty_floor=100.0,
        integerizer_penalty_cap=100000.0, integerizer_parent_total_factor=10.0,
        integerizer_conserve_penalty=100000.0, integerizer_controlled_method="search",
        integerizer_search_max_sweeps=200, integerizer_search_shortlist=24,
        store_positive_weight_rows_only=False, fast_paths=False)
    monkeypatch.setattr(
        popsim_stage, "_read_integerizer_settings", lambda ctx: (dict(neutral_settings), None))
    # Validated at stage start too (tests/test_popsim_stage_fork_wiring.py); null = warn only.
    values[popsim_stage.KEY_SOLVER_FALLBACK_ERROR_RATE] = None
    # The batch settings text is resolved early as a conflict check; no settings file here.
    monkeypatch.setattr(popsim_stage, "_batch_settings_yaml", lambda *args: "")
    monkeypatch.setattr(
        popsim_stage, "_read_control_config",
        lambda ctx, source_name: ((), (), "csv", False, False, (), set(), 30, None, "default", False))
    monkeypatch.setattr(
        popsim_stage, "_build_control_frame",
        lambda *args, **kwargs: (pd.DataFrame(), []))
    monkeypatch.setattr(
        popsim_stage, "_load_tier3_kreis_controls",
        lambda ctx, control_tiers, controls_source, source_name, kreise: (None, None, set()))
    monkeypatch.setattr(
        popsim_stage, "_resolve_cell_load_columns", lambda *args, **kwargs: [])
    monkeypatch.setattr(popsim_stage.mid, "load_control_cells", lambda *args, **kwargs: pd.DataFrame())
    monkeypatch.setattr(
        popsim_stage.mid, "filter_zgb_cells_with_report",
        lambda cells, kreise: (cells, {"cells_seen": 0, "cells_kept": 0, "cells_dropped": 0}))
    aggregated_kwargs = {}

    def capturing_add_aggregated_control_columns(cells, *args, **kwargs):
        aggregated_kwargs.update(kwargs)
        return cells, None

    monkeypatch.setattr(
        popsim_stage, "_add_aggregated_control_columns", capturing_add_aggregated_control_columns)
    monkeypatch.setattr(
        popsim_stage, "_inject_employment_grid_columns", lambda ctx, cells, *args, **kwargs: cells)
    monkeypatch.setattr(
        popsim_stage, "_inject_ownership_grid_columns", lambda ctx, cells, *args, **kwargs: cells)

    captured = {}

    def capturing_build_populationsim_seed(*args, **kwargs):
        captured["w_zweck_10_as_leisure"] = kwargs.get("w_zweck_10_as_leisure")
        captured["escort_passive_from_adult"] = kwargs.get("escort_passive_from_adult")
        captured["consistent_immobile_participation"] = kwargs.get("consistent_immobile_participation")
        captured["passive_pair_max_gap_minutes"] = kwargs.get("passive_pair_max_gap_minutes")
        captured["passive_pair_adult_min_age_years"] = kwargs.get(
            "passive_pair_adult_min_age_years")
        captured["resolve_binary_sex"] = kwargs.get("resolve_binary_sex")
        captured["seed_fill_rng"] = kwargs.get("seed_fill_rng")
        captured["resolve_tenure_building_type"] = kwargs.get("resolve_tenure_building_type")
        captured["time_imputation_mode"] = kwargs.get("time_imputation_mode")
        captured["mid_day_placement"] = kwargs.get("mid_day_placement")
        return pd.DataFrame(), pd.DataFrame(), pd.DataFrame(), pd.DataFrame()

    monkeypatch.setattr(popsim_stage, "_build_populationsim_seed", capturing_build_populationsim_seed)

    contract_kwargs = {}

    def capturing_check_seed_contract(*args, **kwargs):
        contract_kwargs.update(kwargs)
        raise _StopAtSeedBuild()

    monkeypatch.setattr(popsim_stage, "_check_seed_contract", capturing_check_seed_contract)
    monkeypatch.setattr(popsim_stage, "_read_total_hh_control", lambda path: "TOTAL_target")

    with pytest.raises(_StopAtSeedBuild):
        popsim_stage.execute(context)

    assert captured["w_zweck_10_as_leisure"] is True
    assert captured["escort_passive_from_adult"] is True
    assert captured["consistent_immobile_participation"] is True
    assert captured["passive_pair_max_gap_minutes"] == 22.0
    assert captured["passive_pair_adult_min_age_years"] == 16
    # The sex-resolution key and the dedicated fill stream (4th value of _create_seeded_rngs)
    # reach the seed build, so the complete_members wiring is live under execute().
    assert captured["resolve_binary_sex"] is True
    assert captured["resolve_tenure_building_type"] is True
    assert captured["time_imputation_mode"] == "whole_chain"
    assert captured["mid_day_placement"] == "clock_order"
    # The building-type targets key reaches the cell-target helper.
    assert aggregated_kwargs["building_type_targets_to_households"] is True
    assert isinstance(captured["seed_fill_rng"], np.random.RandomState)
    # The contract mode reaches the check (the call site after the seed build is live).
    assert contract_kwargs["mode"] == "warn"


def _with_threshold(answers, kwargs):
    answers.attrs["overnight_max_no_answer_share"] = kwargs["max_no_answer_share"]
    return answers


def _capture_seed_build(monkeypatch, popsim_stage, *, keep_overnight_open_ends, complete_members=True,
                        trip_class_counts_closure=True):
    """Run _build_populationsim_seed with doubles; return project_completed_seed's kwargs."""
    captured = {}

    class _Report:
        completeness_rate = 1.0

    def capture_project_completed_seed(households, persons, columns, **kwargs):
        captured.update(kwargs)
        return pd.DataFrame(), pd.DataFrame()

    monkeypatch.setattr(popsim_stage.mid, "project_completed_seed", capture_project_completed_seed)
    monkeypatch.setattr(popsim_stage.mid, "load_mid_seed",
                        lambda mid_dir, **kwargs: (pd.DataFrame(), pd.DataFrame(), _Report()))
    answers = pd.DataFrame({"H_ID": [1], "P_ID": [1], "P_STREISE": [2]})
    monkeypatch.setattr(popsim_stage.overnight_open_end, "load_overnight_answers",
                        lambda mid_dir, **kwargs: _with_threshold(answers, kwargs))

    class _Source:
        def seed_columns(self):
            from braunschweig.popsim import sources
            return sources.get_source("mid").seed_columns()

    class _Donor:
        households = pd.DataFrame(columns=["H_ANZAUTO", "anzpedrad", "H_ANZPED"], dtype=int)
        persons = pd.DataFrame(columns=["P_BKAT", "P_FKARTE"], dtype=int)
        completeness_report = _Report()

        class completion_report:
            n_households_filled = 0
            n_persons_added = 0

    popsim_stage._build_populationsim_seed(
        _SeedInfoContext({"completed_donor": _Donor()}), _Source(), "mid", "unused",
        complete_members, (), set(), np.random.RandomState(0), None,
        trip_class_counts_closure=trip_class_counts_closure,
        keep_overnight_open_ends=keep_overnight_open_ends)
    return captured


def test_build_populationsim_seed_passes_overnight_flags_only_when_the_key_is_on(monkeypatch):
    from braunschweig.popsim import stage as popsim_stage

    on = _capture_seed_build(monkeypatch, popsim_stage, keep_overnight_open_ends=True)
    assert isinstance(on["overnight_flags"], pd.Series) and bool(on["overnight_flags"].iloc[0])
    off = _capture_seed_build(monkeypatch, popsim_stage, keep_overnight_open_ends=False)
    assert off["overnight_flags"] is None


@pytest.mark.parametrize("complete_members, closure", [(False, True), (True, False)])
def test_build_populationsim_seed_warns_when_the_seed_ignores_the_overnight_flag(
        monkeypatch, caplog, complete_members, closure):
    from braunschweig.popsim import stage as popsim_stage

    with caplog.at_level("WARNING"):
        _capture_seed_build(monkeypatch, popsim_stage, keep_overnight_open_ends=True,
                            complete_members=complete_members, trip_class_counts_closure=closure)
    assert sum("keep_overnight_open_ends is ON" in r.getMessage() for r in caplog.records) == 1
    caplog.clear()
    with caplog.at_level("WARNING"):
        _capture_seed_build(monkeypatch, popsim_stage, keep_overnight_open_ends=True)
    assert not any("keep_overnight_open_ends is ON" in r.getMessage() for r in caplog.records)


# --------------------------------------------------------------------------- #
# A3a of the student design: the student status seed columns on BOTH seed paths
# --------------------------------------------------------------------------- #

# (person id, age, P_TAET, P_BKAT, P_FKARTE, W_ZWECK of the one leg or None). P_TAET 10 =
# student. P_FKARTE 3 = Deutschlandticket, 1 = single ticket, 6 = job/semester ticket, 8 =
# never. W_ZWECK 3 = education, 1 = a DIRECT work leg.
_STUDENT_FIXTURE = (
    (21, 22, 10, 7, 3, 3),     # student, education leg, flat rate, no work leg
    (22, 24, 10, 7, 1, 1),     # student, work leg, no flat rate
    (23, 40, 1, 1, 6, 1),      # employed, work leg
    (24, 35, 10, 7, 3, 3),     # older student with an education leg
    (25, 50, 2, 1, 6, 3),      # other adult with an education leg
    (26, 27, 1, 1, 8, None),   # employed, no leg at all
)
_STUDENT_ENTRY_NAMES = (
    "student_education_18_29", "student_education_30plus", "student_work_leg",
    "student_season_ticket")


def _student_entries(*, names=_STUDENT_ENTRY_NAMES, only_what_students_need=False):
    """The prerequisite entries plus the ad hoc student entries (not registered yet).

    ``only_what_students_need`` keeps just ``employment_status`` and ``pt_ticket_group4``
    (which have their own triggers) and drops ``work_by_employment`` and the education-by-age
    entries, so the student entries alone must trigger the Wege load and both flag derivations
    (``education_18plus`` is absent either way: the student entries replace it).
    """
    from braunschweig.popsim import attributes
    from braunschweig.popsim import kreis_attribute_control as kac
    categories = {
        kac.STUDENT_EDUCATION_18_29: kac.STUDENT_EDUCATION_18_29_CATEGORIES,
        kac.STUDENT_EDUCATION_30PLUS: kac.STUDENT_EDUCATION_30PLUS_CATEGORIES,
        kac.STUDENT_WORK_LEG: kac.STUDENT_WORK_LEG_CATEGORIES,
        kac.STUDENT_SEASON_TICKET: kac.STUDENT_SEASON_TICKET_CATEGORIES,
    }
    base = _universe_entries()[:1] if only_what_students_need else _universe_entries()
    entries = base + [
        _universe_entry("pt_ticket_group4", "pt_ticket_group4", attributes.PT_TICKET_GROUPS4)]
    for name in names:
        lo, hi = kac.STUDENT_AGE_BOUNDS[name]
        entries.append(_universe_entry(name, name, categories[name], min_age=lo, max_age=hi))
    return entries


def _write_student_mid(directory: Path, fixture=_STUDENT_FIXTURE, *, string_ids: bool) -> None:
    """The fixture as a raw MiD delivery (numeric ids) or as completed-donor Wege (string ids)."""
    hh_id = (lambda p: f"h{p}") if string_ids else str
    per_id = (lambda p: f"p{p}") if string_ids else str
    directory.mkdir(parents=True, exist_ok=True)
    if not string_ids:
        (directory / "MiD2023_Haushalte.csv").write_text(
            "H_ID;H_GEW;RegioStaR7;H_GR;H_MIETE;haustyp\n"
            + "".join(f"{p[0]};1.0;71;1;1;1\n" for p in fixture), encoding="utf-8")
        (directory / "MiD2023_Personen.csv").write_text(
            "P_ID;H_ID;P_GEW;HP_ALTER;HP_SEX;kernwo;anzwege1;alter_gr1;P_BKAT;P_TAET;P_FKARTE\n"
            + "".join(f"{p[0]};{p[0]};1.0;{p[1]};1;1;1;5;{p[3]};{p[2]};{p[4]}\n" for p in fixture),
            encoding="utf-8")
    (directory / "MiD2023_Wege.csv").write_text(
        "H_ID;P_ID;W_ID;W_ZWECK;hvm_imp;W_SZS;W_SZM;W_AZS;W_AZM;wegkm_imp;wegmin_imp1;W_RBW;W_SO1;HP_ALTER;W_FOLGETAG\n"
        + "".join(f"{hh_id(p[0])};{per_id(p[0])};{p[0]}01;{p[5]};4;8;0;8;30;5.0;30;0;1;{p[1]};0\n"
                  for p in fixture if p[5] is not None), encoding="utf-8")


def _student_seed_both_paths(tmp_path, fixture=_STUDENT_FIXTURE, entries=None):
    """(load_mid_seed persons, project_completed_seed persons) for the same fixture."""
    from braunschweig.popsim.mid import load_mid_seed
    entries = _student_entries() if entries is None else entries
    mid_dir = tmp_path / "raw"
    _write_student_mid(mid_dir, fixture, string_ids=False)
    _hh, via_load, _rep = load_mid_seed(
        mid_dir, day_filter_values=(), kreis_control_entries=entries,
        kreis_seed_rng=np.random.RandomState(0),
        escort_passive_education=False, exclude_rbw_legs=True)
    donor_dir = tmp_path / "donor"
    _write_student_mid(donor_dir, fixture, string_ids=True)
    cols, households, persons = _completed_donor_frames()
    households = pd.DataFrame({
        cols.household_id: [f"h{p[0]}" for p in fixture], cols.household_weight: 1.0,
        "H_GR": 1, "H_MIETE": 1, "haustyp": 1, "RegioStaR7": 71})
    persons = pd.DataFrame({
        cols.person_household_id: [f"h{p[0]}" for p in fixture],
        cols.person_id: [f"p{p[0]}" for p in fixture], cols.person_weight: 1.0,
        cols.age: [p[1] for p in fixture], cols.sex: 1, "anzwege1": 1, "alter_gr1": 5,
        "P_BKAT": [p[3] for p in fixture], "P_TAET": [p[2] for p in fixture],
        "P_FKARTE": [p[4] for p in fixture]})
    _hh, via_project = mid.project_completed_seed(
        households, persons, cols, kreis_control_entries=entries,
        kreis_seed_rng=np.random.RandomState(0), mid_dir=donor_dir,
        escort_passive_education=False, exclude_rbw_legs=True)
    return via_load, via_project


_EXPECTED_STUDENT_LABELS = {
    "student_education_18_29": ["student_edu", "student_noedu", "other_noedu",
                                "student_edu", "other_edu", "other_noedu"],
    "student_education_30plus": ["student", "student", "other_noedu",
                                 "student", "other_edu", "other_noedu"],
    # The labels follow the student status alone; the entry's age universe (18 to 29)
    # decides later whom they constrain, so the 35-year-old student is labelled too.
    "student_work_leg": ["student_nowork", "student_work", "not_student",
                         "student_nowork", "not_student", "not_student"],
    "student_season_ticket": ["student_flatrate", "student_no_flatrate", "not_student",
                              "student_flatrate", "not_student", "not_student"],
}


@pytest.mark.parametrize("only_what_students_need", [False, True])
def test_student_seed_labels_follow_status_flags_and_agree_on_both_seed_paths(
        tmp_path, only_what_students_need):
    """Each label set is one seed column; the two seed paths derive it identically.

    With ``only_what_students_need`` the configuration holds no ``work_by_employment`` and no
    education-by-age entry (``education_18plus`` is replaced): the student entries themselves
    must trigger the Wege load and the ``education_flag`` / ``work_by_employment`` derivations.
    """
    via_load, via_project = _student_seed_both_paths(
        tmp_path, entries=_student_entries(only_what_students_need=only_what_students_need))
    for persons in (via_load, via_project):
        for column, labels in _EXPECTED_STUDENT_LABELS.items():
            assert persons[column].tolist() == labels, column
    # The student columns are one block of the seed, and nothing else differs between paths.
    pd.testing.assert_frame_equal(
        via_load[list(_EXPECTED_STUDENT_LABELS)].reset_index(drop=True),
        via_project[list(_EXPECTED_STUDENT_LABELS)].reset_index(drop=True))


@pytest.mark.parametrize("names", [
    _STUDENT_ENTRY_NAMES,
    ("student_education_18_29", "student_education_30plus"),   # education entries only
])
def test_an_adult_student_with_an_employed_status_is_an_error(tmp_path, names):
    """A student aged 18 or older with employment status vollzeit (P_BKAT 1) is employed, for
    ANY active student entry (A2 relies on it too), not only the work entry."""
    fixture = ((21, 22, 10, 1, 3, 3), (23, 40, 1, 1, 6, 1))
    with pytest.raises(ValueError, match=r"1 student.*employment_status.*vollzeit.*p?21"):
        _student_seed_both_paths(tmp_path, fixture, entries=_student_entries(names=names))


def test_a_student_under_18_with_an_employed_status_is_no_error(caplog):
    """The check covers the universes of the entries (18 or older); a minor is only logged."""
    from braunschweig.popsim.mid.participation import derive_student_status_seed_columns
    persons = pd.DataFrame({
        "P_TAET": [10, 1], "HP_ALTER": [17, 40], "employment_status": ["teilzeit", "vollzeit"],
        "education_flag": ["noedu", "noedu"]})
    with caplog.at_level(logging.INFO):
        out = derive_student_status_seed_columns(
            persons, active_entry_names={"student_education_18_29"})
    assert out["student_education_18_29"].tolist() == ["student_noedu", "other_noedu"]
    assert "1 student(s) under 18" in caplog.text


def test_student_seed_columns_are_absent_when_no_student_entry_is_active(tmp_path):
    """OFF path: no student entry -> no student column, every other column as before."""
    plain = [e for e in _student_entries() if not e.name.startswith("student_")]
    with_students = _student_seed_both_paths(tmp_path / "on")
    without = _student_seed_both_paths(tmp_path / "off", entries=plain)
    for persons_off, persons_on in zip(without, with_students):
        assert not [c for c in persons_off.columns if c.startswith("student_")]
        pd.testing.assert_frame_equal(
            persons_off.reset_index(drop=True),
            persons_on.drop(columns=list(_STUDENT_ENTRY_NAMES)).reset_index(drop=True))


def _role_split_entries():
    """``_student_entries()`` with the 18-to-29 entry replaced by its role variant (ADR-0228)."""
    from braunschweig.popsim import kreis_attribute_control as kac
    return [kac.STUDENT_EDUCATION_18_29_ROLE_ENTRY if entry.name == kac.STUDENT_EDUCATION_18_29 else entry
            for entry in _student_entries()]


# (person id, age, P_TAET, P_BKAT, P_FKARTE, W_ZWECK): apprentices (8), pupils (9), an employed
# person (1) and a student (10), each with or without an education leg (W_ZWECK 3).
_ROLE_FIXTURE = (
    (31, 20, 8, 7, 8, 3), (32, 21, 8, 7, 8, 1), (33, 19, 9, 7, 8, 3), (34, 23, 9, 7, 8, None),
    (35, 25, 1, 7, 8, 3), (36, 22, 10, 7, 3, 3))


def test_seed_labels_by_role_and_education_day(tmp_path):
    """The role follows the person's own P_TAET (8 apprentice, 9 pupil, every other non-student
    other, 99 and missing included), the _edu / _noedu suffix the education day; students and the
    30+ column are labelled as without roles. Both seed paths take the role split from the entries;
    with the registered entry (switch off) apprentices and pupils stay other_* as before."""
    from braunschweig.popsim.mid.participation import derive_student_status_seed_columns
    names = {"student_education_18_29", "student_education_30plus"}
    persons = pd.DataFrame({
        "P_TAET": [8, 8, 9, 9, 1, 1, 99, 99, np.nan, np.nan, 10, 10], "HP_ALTER": 22,
        "employment_status": "nicht_erwerbstaetig", "education_flag": ["edu", "noedu"] * 6})
    with_roles = derive_student_status_seed_columns(persons, active_entry_names=names, role_split=True)
    without = derive_student_status_seed_columns(persons, active_entry_names=names)
    assert with_roles["student_education_18_29"].tolist() == [
        "apprentice_edu", "apprentice_noedu", "pupil_edu", "pupil_noedu", "other_edu", "other_noedu",
        "other_edu", "other_noedu", "other_edu", "other_noedu", "student_edu", "student_noedu"]
    assert without["student_education_18_29"].tolist() == [
        "other_edu", "other_noedu"] * 5 + ["student_edu", "student_noedu"]
    assert with_roles["student_education_30plus"].tolist() == without["student_education_30plus"].tolist()

    on = _student_seed_both_paths(tmp_path / "on", _ROLE_FIXTURE, entries=_role_split_entries())
    off = _student_seed_both_paths(tmp_path / "off", _ROLE_FIXTURE)
    for persons_on, persons_off in zip(on, off):
        assert persons_on["student_education_18_29"].tolist() == [
            "apprentice_edu", "apprentice_noedu", "pupil_edu", "pupil_noedu", "other_edu", "student_edu"]
        assert persons_off["student_education_18_29"].tolist() == [
            "other_edu", "other_noedu", "other_edu", "other_noedu", "other_edu", "student_edu"]
        pd.testing.assert_frame_equal(persons_on.drop(columns="student_education_18_29"),
                                      persons_off.drop(columns="student_education_18_29"))


def test_student_seed_without_its_source_column_names_it():
    from braunschweig.popsim.mid.participation import derive_student_status_seed_columns
    persons = pd.DataFrame({"P_TAET": [10, 1], "HP_ALTER": [22, 40],
                            "education_flag": ["edu", "noedu"]})
    with pytest.raises(KeyError, match="work_by_employment"):
        derive_student_status_seed_columns(
            persons, active_entry_names={"student_work_leg"})


# --------------------------------------------------------------------------- #
# A3c of the student design (ADR-0211): the four student entries in the active set
# --------------------------------------------------------------------------- #

_P = "braunschweig.population.popsim."


def test_student_education_entries_replace_education_18plus():
    """Default switches: the two hard student entries replace education_18plus by name; the
    other two bands of the education-by-age family and the two soft entries stay."""
    from braunschweig.popsim.stage.source_resolution import active_kreis_entries
    names = {e.name for e in active_kreis_entries(_Ctx({}), "mid")}
    assert "education_18plus" not in names
    assert {"education_0_5", "education_6_17", *_STUDENT_ENTRY_NAMES} <= names


@pytest.mark.parametrize("overrides, keys", [
    # the education-by-age family off: the hard entries would leave the ages 0 to 17 unsteered
    ({_P + "education_by_age_kreis_control": "off"},
     (_P + "student_education_kreis_control", _P + "education_by_age_kreis_control")),
    # the legacy all-ages education entry on (family off, so the Plan B guard does not fire first)
    ({_P + "education_participation_kreis_control": "on", _P + "education_by_age_kreis_control": "off"},
     (_P + "student_education_kreis_control", _P + "education_participation_kreis_control")),
    # the work entry reads the work flag of work_by_employment
    ({_P + "work_by_employment_kreis_control": "off"},
     (_P + "student_work_leg_kreis_control", _P + "work_by_employment_kreis_control")),
    # the ticket entry reads the flat-rate groups of pt_ticket_group4
    ({_P + "pt_ticket_never_group": "off"},
     (_P + "student_season_ticket_kreis_control", _P + "pt_ticket_never_group")),
    # every student seed derivation checks the student against the employment_status column
    ({_P + "employment_status_kreis_control": "off", _P + "work_by_employment_kreis_control": "off"},
     (_P + "student_education_kreis_control", _P + "employment_status_kreis_control")),
])
def test_student_entry_refusals(overrides, keys):
    from braunschweig.popsim.stage.source_resolution import active_kreis_entries
    with pytest.raises(ValueError) as excinfo:
        active_kreis_entries(_Ctx(overrides), "mid")
    for key in keys:
        assert key in str(excinfo.value), (key, str(excinfo.value))


@pytest.mark.parametrize("apportionment, refused", [("population", True), ("universe", False)])
def test_student_entries_refuse_the_population_split(apportionment, refused):
    """Under the population split a batch part would get the Kreis-average share of the
    students (the fault of spec section 2): refused before the cell load, naming both keys."""
    from braunschweig.popsim import stage
    settings = stage.KreisConsistencySettings(apportionment, True, "zensus", 0.05, 1000)
    call = lambda: settings.require_run_support(  # noqa: E731
        has_kreis_table=True, employment_grid_on=True,
        student_entry_names=("student_work_leg",))
    if not refused:
        call()
        return
    with pytest.raises(ValueError) as excinfo:
        call()
    for key in (stage.KEY_KREIS_BATCH_APPORTIONMENT, stage.KEY_STUDENT_WORK_LEG_CONTROL):
        assert key in str(excinfo.value)


_REGION = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")


def test_student_home_area_default_is_the_srv_home_areas():
    """The config default is typed once in config_keys; the SrV tables are built by area from
    srv_student_reference.HOME_AREAS. Both must be the same partition, or the stage would give
    a Kreis the season-ticket share of the other area."""
    from braunschweig.calibration.srv_student_reference import HOME_AREAS
    from braunschweig.popsim import student_targets as ST
    from braunschweig.popsim.stage import config_keys as ck
    default = ck.DEFAULT_STUDENT_HOME_AREA_KREISE
    assert {area: tuple(kreise) for area, kreise in default.items()} == HOME_AREAS
    area_of = ST.area_of_kreis_from_home_areas(default, _REGION)
    assert area_of == {**{k: "surrounding" for k in _REGION}, "03101": "braunschweig", "03103": None}
    # A one-Kreis run (configs/overlays/test.yml) keeps the default areas of the study region.
    assert ST.area_of_kreis_from_home_areas(default, _REGION, ["03101"]) == {"03101": "braunschweig"}


@pytest.mark.parametrize("home_areas, run, message", [
    ({"braunschweig": ["03101"], "surrounding": ["03101", "03102"]}, None, "more than one"),
    ({"braunschweig": ["03101", "03103"], "surrounding": ["03102"]}, None, "03103"),
    ({"braunschweig": ["03101"], "surrounding": ["03102", "09162"]}, None, "09162"),
    ({"braunschweig": ["03101"], "surrounding": ["03102"]}, None, "no home area"),
    ({"braunschweig": "03101"}, None, "list"),
    # a run Kreis outside the study region has no student level and no area
    ({"braunschweig": ["03101"], "surrounding": ["03102", "03151"]}, ["03101", "09162"], "09162"),
])
def test_student_home_areas_are_refused_when_not_a_partition_of_the_surveyed_region(
        home_areas, run, message):
    from braunschweig.popsim import student_targets as ST
    from braunschweig.popsim.stage import config_keys as ck
    with pytest.raises(ValueError, match=message) as excinfo:
        ST.area_of_kreis_from_home_areas(home_areas, ("03101", "03102", "03103", "03151"), run)
    assert ck.KEY_STUDENT_HOME_AREA_KREISE in str(excinfo.value)
