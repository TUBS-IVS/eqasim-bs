"""CI-sized control smoke (issue #282).

The per-run control-fit check used to be ad hoc: a control defect surfaced only in a full
synthesis, hours in, on the server. These tests exercise the reusable checks in
``braunschweig.analysis.population_validation.control_fit_smoke`` against the ACTIVE
production catalog, so the class of defect that a real run would expose late is caught here
instead. They deliberately do NOT run PopulationSim (it lives in a separate uv project and
is invoked as a subprocess), so what is verified is the CONTROL SPECIFICATION, not the
balancer's numerical result -- the region-scoped smoke config covers that half.

Concretely these checks would have caught, during this session:
  * a Kreis control whose category predicates do not partition the seed universe (a person
    counted twice, or not at all, silently shrinks the control total);
  * a control whose census_source column is neither in the cell parquet nor produced by the
    aggregation map (PopulationSim raises "<field> not in index" only at run time);
  * a target table that does not sum to 1 per Kreis, or misses a Kreis entirely.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from braunschweig.analysis.population_validation import control_fit_smoke as cfs
from braunschweig.popsim import control_spec as cs
from braunschweig.popsim import kreis_attribute_control as kac

DATA_PATH = "eqasim-data/data"
ZGB_KREISE = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")


def _seed_persons() -> pd.DataFrame:
    """A tiny synthetic MiD-shaped seed carrying every column the person controls read.

    Values span the valid code ranges AND the imputed/coverage codes, because a partition
    that holds only for the clean codes is the bug this catches.
    """
    return pd.DataFrame({
        "HP_ALTER": [5, 13, 16, 18, 25, 45, 67, 81],
        "HP_SEX": [1, 2, 1, 2, 1, 2, 1, 2],
        "P_GEW": [1.0] * 8,
        "pt_ticket_group": ["not_flatrate", "not_flatrate", "deutschlandticket",
                            "other_flatrate", "deutschlandticket", "other_flatrate",
                            "not_flatrate", "not_flatrate"],
        # The four-group refinement (issue #329) collapses onto the three-group column
        # above: never_pt + occasional_ticket == not_flatrate, row by row.
        "pt_ticket_group4": ["never_pt", "occasional_ticket", "deutschlandticket",
                             "other_flatrate", "deutschlandticket", "other_flatrate",
                             "never_pt", "occasional_ticket"],
        "employment_status": ["nicht_erwerbstaetig", "nicht_erwerbstaetig", "in_ausbildung",
                              "in_ausbildung", "vollzeit", "teilzeit", "geringfuegig",
                              "sonstiges"],
        # trip_class is the CLASS INDEX 0..3 ({0, 1_2, 3_4, 5plus}), not a trip count --
        # a value of 4 makes the partition check fail, correctly.
        "trip_class": [0, 1, 2, 3, 0, 1, 2, 3],
        "work_participation": [0, 0, 0, 1, 1, 1, 0, 0],
        "leisure_participation": [1, 1, 0, 0, 1, 0, 1, 1],
        "education_participation": [1, 1, 1, 0, 0, 0, 0, 0],
        "escort_participation": [0, 1, 0, 1, 0, 0, 1, 0],
        # work_by_employment / education_flag (Plan B, issue #368): the two
        # participation-UNIVERSE seed columns the work_by_employment and the three
        # education_by_age REGISTRY entries read. Values are set for every row (including
        # rows outside a given entry's age universe, where they are simply never
        # evaluated) so the fixture reaches all four new entries, not just the
        # pre-existing ones -- otherwise check_category_partition would silently SKIP
        # them (missing seed column) and the vacuous-pass guard below would never notice.
        # NOT cross-checked against the "employment_status" column above (e.g. row 4 is
        # "vollzeit" -- employed -- yet carries "nonemployed_work" here): these values only
        # need to span WORK_BY_EMPLOYMENT_CATEGORIES for the partition check, so the
        # label/status pairing is deliberately ARBITRARY and must NOT be reused by a future
        # test that asserts anything about work_by_employment's actual semantics.
        "work_by_employment": ["nonemployed_nowork", "nonemployed_nowork", "employed_work",
                                "employed_nowork", "nonemployed_work", "nonemployed_nowork",
                                "employed_work", "employed_nowork"],
        "education_flag": ["edu", "noedu", "edu", "noedu", "edu", "noedu", "edu", "noedu"],
        # The four student seed columns (A3, ADR-0211), one label per person like the seed
        # derivation writes; the rows aged 18 and 25 are the students. Only the categories'
        # partition is checked here, not the derivation (tests/test_participation_universe_controls.py).
        "student_education_18_29": ["other_edu", "other_noedu", "other_edu", "student_edu",
                                    "student_noedu", "other_noedu", "other_noedu", "other_noedu"],
        "student_education_30plus": ["other_edu", "other_noedu", "other_edu", "student",
                                     "student", "other_edu", "other_noedu", "other_noedu"],
        "student_work_leg": ["not_student", "not_student", "not_student", "student_work",
                             "student_nowork", "not_student", "not_student", "not_student"],
        "student_season_ticket": ["not_student", "not_student", "not_student", "student_flatrate",
                                  "student_no_flatrate", "not_student", "not_student", "not_student"],
        "own_work_by_status": ["other", "other", "apprentice_own", "other", "full_time_own",
                               "part_time_own", "marginal_core_own", "other"],
        # The work-time class (issue #709): one valid label per person, every category used.
        "work_time_class": ["other", "other", "early", "late", "evening", "other", "other", "other"],
    })


def _seed_households() -> pd.DataFrame:
    """Household-level seed. The column names are the DERIVED seed columns the registry
    entries read (``number_of_cars``, ``number_of_bicycles``), not the raw MiD codes
    (``anzauto`` / ``anzpedrad``) -- getting that wrong makes the check skip the entry, which
    the vacuous-pass guard in the test above catches."""
    return pd.DataFrame({
        "H_GEW": [1.0] * 5,
        "oek_status": [1, 2, 3, 4, 5],
        "number_of_cars": [0, 1, 2, 3, 4],
        "number_of_bicycles": [0, 1, 2, 3, 4],
        "has_ebike": [0, 1, 0, 1, 0],
    })


def test_every_kreis_control_partitions_the_seed_universe():
    """Each Kreis control's categories must be mutually exclusive AND exhaustive.

    The rendered category expressions are evaluated on the synthetic seed; every row inside
    the control's universe must match exactly one category. A row matching two categories
    double-counts, a row matching none silently drops out of a control total that is
    supposed to partition the per-Kreis total.
    """
    report = cfs.check_category_partition(
        kac.REGISTRY, persons=_seed_persons(), households=_seed_households())
    assert report.failures == [], report.failures
    # Guard against a vacuous pass: the synthetic seed must actually reach every entry.
    assert report.n_controls_checked == len(kac.REGISTRY)


def test_partition_check_detects_a_gap():
    """The check must FAIL on a control whose categories leave a code uncovered -- otherwise
    it proves nothing about the ones that pass."""
    broken = kac.KreisAttributeControl(
        name="broken_gap", seed_column="trip_class", level="person",
        categories=(("a", "== 0"), ("b", "== 1")),  # class indices 2 and 3 uncovered
        target_csv_relpath="unused.csv", target_columns=("a", "b"), tier="soft")
    report = cfs.check_category_partition(
        [broken], persons=_seed_persons(), households=_seed_households())
    assert any("uncovered" in f for f in report.failures), report.failures


def test_partition_check_detects_an_overlap():
    """And it must FAIL on overlapping categories (a person counted twice)."""
    broken = kac.KreisAttributeControl(
        name="broken_overlap", seed_column="HP_ALTER", level="person",
        categories=(("young", "< 30"), ("adult", "< 70"), ("rest", ">= 70")),
        target_csv_relpath="unused.csv", target_columns=("young", "adult", "rest"),
        tier="soft")
    report = cfs.check_category_partition(
        [broken], persons=_seed_persons(), households=_seed_households())
    assert any("overlap" in f for f in report.failures), report.failures


def test_every_active_control_source_column_is_obtainable():
    """No control may reference a census column that neither exists in the cell parquet nor
    is produced by the aggregation map. PopulationSim reports that only at run time."""
    catalog = cs.controls_for_seed(cs.full_catalog(("tier0", "tier1", "tier2")), "mid")
    grid = [c for c in catalog if c.geography in (cs.GEO_100M, cs.GEO_1KM)]
    available = cfs.cell_parquet_columns(DATA_PATH)
    if available is None:
        pytest.skip("prepared cell parquet not present (local-only data)")
    report = cfs.check_census_sources_available(
        grid, available_columns=available,
        aggregation_map=cs.build_aggregation_map(grid))
    assert report.failures == [], report.failures
    assert report.n_controls_checked == len(grid)


def test_census_sources_available_with_both_grids_on():
    """The ACTIVE production catalog runs both grids; their census sources are injected
    per cell by the stage, and the ownership grid's dwelling INPUT columns must exist
    in the parquet (a cleaned-name mismatch here is exactly the silent-zero-control
    class of defect this smoke exists to catch).

    KNOWN LIMIT of the injected half: ``injected_cell_columns()`` derives the injected
    names from the same constants the controls are rendered from, so for that column class
    the check is structurally circular -- it proves the two agree, not that the stage
    really produces them at run time. That is the pre-existing employment-grid pattern, and
    the RUNTIME names are covered by the stage tests instead (the OWN_* / EMPLOYED_* columns
    are asserted on real frames in tests/test_ownership_grid.py and the stage suite). The
    non-circular half is the dwelling INPUT assertion above and the parquet-availability
    check for every non-injected source (issue #327).
    """
    from braunschweig.popsim import ownership_grid as og

    catalog = cs.controls_for_seed(
        cs.full_catalog(("tier0", "tier1", "tier2"), include_employment_grid=True,
                        include_ownership_grid=True), "mid")
    grid = [c for c in catalog if c.geography in (cs.GEO_100M, cs.GEO_1KM)]
    available = cfs.cell_parquet_columns(DATA_PATH)
    if available is None:
        pytest.skip("prepared cell parquet not present (local-only data)")
    missing_inputs = set(og.DWELLING_INPUT_COLUMNS) - set(available)
    assert missing_inputs == set(), (
        f"ownership-grid dwelling input columns absent from the cell parquet: {missing_inputs}")
    report = cfs.check_census_sources_available(
        grid, available_columns=available,
        aggregation_map=cs.build_aggregation_map(grid),
        injected_columns=cfs.injected_cell_columns())
    assert report.failures == [], report.failures
    # Without this, an empty report would satisfy "no failures" vacuously -- the sibling
    # test above carries the same assertion and this one had lost it (issue #327).
    assert report.n_controls_checked == len(grid)
    # ...and the grid really is the BOTH-grids catalog, not the smaller single-grid one.
    grid_names = {c.name for c in grid}
    assert set(og.OWNERSHIP_COLUMNS) <= grid_names
    assert any(n.startswith("EMPLOYED_") for n in grid_names)


def test_every_kreis_target_loads_and_partitions_every_kreis():
    """Every registered Kreis control's committed target must load, cover all 8 Kreise and
    sum to 1 per row -- a missing Kreis is a fail-fast at run time, a non-normalised row
    silently biases the counts."""
    report = cfs.check_kreis_targets(kac.REGISTRY, DATA_PATH, expected_ars5=ZGB_KREISE)
    assert report.failures == [], report.failures
    # The student entries (A3, ADR-0211) have no share table: skipped by name, never failed.
    assert report.n_controls_checked == len(kac.REGISTRY) - len(kac.STUDENT_ENTRY_NAMES)
    assert sorted(s.split(":")[0] for s in report.skipped) == sorted(kac.STUDENT_ENTRY_NAMES)


def test_control_fit_reports_per_category_deviation():
    """The fit utility itself: realised vs target shares per category, in pp."""
    realised = pd.DataFrame({"category": ["a", "b"], "count": [30.0, 70.0]})
    target = pd.DataFrame({"category": ["a", "b"], "target_share": [0.25, 0.75]})
    fit = cfs.control_fit(realised, target)
    assert np.isclose(fit.loc[fit["category"] == "a", "delta_pp"].iloc[0], 5.0)
    assert np.isclose(fit.loc[fit["category"] == "b", "delta_pp"].iloc[0], -5.0)
    assert np.isclose(fit["abs_delta_pp"].max(), 5.0)


def test_check_category_partition_narrows_the_universe_by_max_age():
    """An age-RANGE universe (min_age AND max_age set, Plan B #368): persons outside the
    band are legitimately uncovered by every category, not a partition gap.

    The age-40 row deliberately carries a seed value ("other") that matches NEITHER
    category predicate: with only the min_age (>=6) narrowing it would be inside the
    universe and reported as an uncovered gap (hits == 0), so this test actually
    discriminates whether the max_age (<=17) narrowing runs -- unlike a fixture where
    every row matches some category regardless of the universe, which would pass
    whether or not max_age narrowing is applied at all.
    """
    from braunschweig.analysis.population_validation import control_fit_smoke as smoke
    from braunschweig.popsim.kreis_attribute_control import KreisAttributeControl
    ctl = KreisAttributeControl(
        name="edu_band", seed_column="education_flag", level="person",
        categories=(("edu", "== 'edu'"), ("noedu", "== 'noedu'")),
        target_csv_relpath="x.csv", target_columns=("edu", "noedu"), tier="hard", min_age=6, max_age=17)
    persons = pd.DataFrame({"HP_ALTER": [3, 10, 40], "education_flag": ["edu", "noedu", "other"]})
    report = smoke.check_category_partition([ctl], persons=persons, households=pd.DataFrame())
    assert report.failures == []          # the 3- and 40-year-olds are outside the universe, not gaps
    assert report.n_controls_checked == 1
