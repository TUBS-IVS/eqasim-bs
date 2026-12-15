"""Task 4 wiring tests: generic KREIS-attribute-control catalog assembly + the
economic_status target swap.

Pure catalog/loader checks (no PopulationSim run, no MiD microdata): they confirm that
- the generic ``attribute_kreis_controls`` factory renders the count-style predicates,
- the full catalog / ``build_controls_df`` include the active KREIS controls only when
  requested (OFF byte-identical),
- and the ``economic_status`` registry entry now sources its per-Kreis target from the
  committed blended table ``target2026_economic_status_by_kreis.csv`` (not the old H4 CSV).

The committed blended target is read to recompute the expected count table, proving the
swap took effect (the shares differ from the old H4 percentages).
"""
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

import pytest  # noqa: E402

from braunschweig.popsim import control_spec as cs  # noqa: E402
from braunschweig.popsim.kreis_attribute_control import (  # noqa: E402
    REGISTRY,
    control_columns,
    load_kreis_target,
    attribute_kreis_count_table,
)


def _default_active_kreis_entry_names() -> set:
    """The REGISTRY entry names ACTIVE under the declared default config (all toggles on).

    The per-toggle tests below assert "switching this entry off drops EXACTLY this entry",
    which is the behaviour under test; they derive the expected remainder from the registry
    instead of re-listing it, so adding a control (e.g. pt_ticket_group, issue #321) does not
    require touching every one of them. The full default-on list stays pinned explicitly,
    in order, by test_active_kreis_entries_all_default_on_for_mid below, so a silently
    vanishing entry is still caught (the one pin; the per-control files no longer copy it).

    ``pt_ticket_group`` is excluded because it is not merely registered but SUBSTITUTED:
    with ``pt_ticket_never_group`` on (the default, issue #329) the four-group
    ``pt_ticket_group4`` entry replaces it -- see
    ``source_resolution.active_kreis_entries``.

    ``work_participation`` / ``education_participation`` are excluded because they flip to
    "off" by DEFAULT (Plan B, issue #368, ADR-0109): ``work_by_employment`` /
    ``education_by_age`` (education_0_5 / education_6_17 / education_18plus) replace them
    and are themselves included (their own toggles default "on").

    ``education_18plus`` is excluded because the two student education entries replace it
    under the default switches (A3 of the student design, ADR-0211); the four student entries
    are included.
    """
    from braunschweig.popsim import kreis_attribute_control as kac
    return {c.name for c in kac.REGISTRY} - {
        "pt_ticket_group", "work_participation", "education_participation", "education_18plus",
    }


def _entry(name):
    return next(c for c in REGISTRY if c.name == name)


# --- Step 1: generic factory renders the count-style predicates ---


def test_attribute_controls_render_range_predicate_for_cars():
    controls = cs.attribute_kreis_controls([_entry("number_of_cars")])
    exprs = {c.name: c.expression_for("mid") for c in controls}
    assert exprs["number_of_cars_3plus"] == "(households.number_of_cars >= 3)"
    assert exprs["number_of_cars_0"] == "(households.number_of_cars == 0)"
    # ENTD cannot express donor columns -> dropped
    assert all(c.expression_for("entd") is None for c in controls)


def test_attribute_controls_render_person_predicate_for_trip_class():
    # trip_class is the first PERSON-level entry: its control expressions must reference
    # the PERSONS seed table (persons.trip_class == k) for the four int-coded classes.
    controls = cs.attribute_kreis_controls([_entry("trip_class")])
    exprs = {c.name: c.expression_for("mid") for c in controls}
    assert exprs["trip_class_0"] == "(persons.trip_class == 0)"
    assert exprs["trip_class_1_2"] == "(persons.trip_class == 1)"
    assert exprs["trip_class_3_4"] == "(persons.trip_class == 2)"
    assert exprs["trip_class_5plus"] == "(persons.trip_class == 3)"
    # The controls sit on the persons seed table + KREIS geography.
    assert all(c.seed_table == "persons" for c in controls)
    assert all(c.geography == "KREIS" for c in controls)
    # ENTD cannot express the MiD donor diary column -> dropped.
    assert all(c.expression_for("entd") is None for c in controls)


def test_off_path_builds_no_kreis_controls():
    # all toggles off -> catalog has no economic_status_* / number_of_cars_* controls
    controls = cs.full_catalog(("tier0",), include_status_kreis=False)
    names = {c.name for c in controls}
    assert not any(
        n.startswith("economic_status_") or n.startswith("number_of_cars_") for n in names
    )


# --- Step 1: economic_status target swap ---


def test_economic_status_entry_now_points_at_blended_target():
    econ = _entry("economic_status")
    assert econ.target_csv_relpath == "braunschweig/targets/target2026_economic_status_by_kreis.csv"


# --- Additional wiring assertions ---


def test_full_catalog_renders_all_active_kreis_control_names():
    # kreis_control_names is the generalised knob; passing cars + bikes renders both.
    controls = cs.full_catalog(
        ("tier0",), kreis_control_names=("number_of_cars", "number_of_bicycles")
    )
    names = {c.name for c in controls}
    assert set(control_columns(_entry("number_of_cars"))) <= names
    assert set(control_columns(_entry("number_of_bicycles"))) <= names
    # economic_status was NOT requested -> absent.
    assert not any(n.startswith("economic_status_") for n in names)


def test_full_catalog_status_kreis_alias_maps_to_economic_status():
    # include_status_kreis is kept as a backward-compat alias for ("economic_status",).
    by_alias = cs.full_catalog(("tier0",), include_status_kreis=True)
    by_name = cs.full_catalog(("tier0",), kreis_control_names=("economic_status",))
    assert [c.name for c in by_alias] == [c.name for c in by_name]
    econ_cols = set(control_columns(_entry("economic_status")))
    assert econ_cols <= {c.name for c in by_alias}


def test_build_controls_df_off_path_has_no_kreis_controls():
    # OFF byte-identical: no kreis_control_names, status_kreis False -> no KREIS controls
    # in the rendered controls.csv frame.
    from braunschweig.popsim.stage import build_controls_df

    off = build_controls_df(controls_source="catalog", seed="mid", tiers=("tier0",))
    fields = set(off["control_field"])
    assert not any(
        f.startswith("economic_status_") or f.startswith("number_of_cars_")
        or f.startswith("number_of_bicycles_") or f.startswith("has_ebike_")
        or f.startswith("trip_class_")
        for f in fields
    )


@pytest.mark.parametrize("control, seed_table", [
    pytest.param("number_of_cars", "households", id="number_of_cars_households"),
    # The person-level trip_class entry renders four KREIS controls on the persons table.
    pytest.param("trip_class", "persons", id="trip_class_persons"),
])
def test_build_controls_df_renders_the_requested_kreis_controls(control, seed_table):
    from braunschweig.popsim.stage import build_controls_df

    on = build_controls_df(
        controls_source="catalog", seed="mid", tiers=("tier0",),
        kreis_control_names=(control,),
    )
    fields = set(on["control_field"])
    expected = {f"{c}_KREIS" for c in control_columns(_entry(control))}
    assert expected <= fields
    rows = on[on["control_field"].isin(expected)]
    assert (rows["geography"] == "KREIS").all()
    assert (rows["seed_table"] == seed_table).all()


def test_build_controls_df_status_kreis_alias_still_renders_economic_status():
    # The status_kreis=True alias must keep working byte-identically (existing callers).
    from braunschweig.popsim.stage import build_controls_df

    by_alias = build_controls_df(
        controls_source="catalog", seed="mid", tiers=("tier0",), status_kreis=True
    )
    by_name = build_controls_df(
        controls_source="catalog", seed="mid", tiers=("tier0",),
        kreis_control_names=("economic_status",),
    )
    assert list(by_alias["control_field"]) == list(by_name["control_field"])
    expected = {f"{c}_KREIS" for c in control_columns(_entry("economic_status"))}
    assert expected <= set(by_alias["control_field"])


def test_build_controls_df_kreis_control_rejected_for_csv_source(tmp_path):
    # The hand-edited CSV source cannot express KREIS attribute controls -> fail-fast.
    from braunschweig.popsim.stage import build_controls_df

    csv = tmp_path / "controls.csv"
    csv.write_text("target;geography;seed_table;importance;control_field;expression\n")
    with pytest.raises(ValueError):
        build_controls_df(
            controls_source="csv", controls_path=str(csv), seed="mid",
            kreis_control_names=("number_of_cars",),
        )


# --- active_kreis_entries toggle resolution ---


# The shared KREIS-toggle synpp context stand-in. Aliased to the historical local name
# so this module's call sites stay unchanged; the class itself, and the reason the seven
# copies were merged, live in tests/stage_context.py.
from tests.stage_context import KreisToggleContext as _FakeContext  # noqa: E402


def test_active_kreis_entries_all_default_on_for_mid():
    from braunschweig.popsim import stage

    # Empty config -> every REGISTERED entry resolves its declared default (project rule:
    # new features default on), leaving the ACTIVE entries in REGISTRY order after the
    # pt_ticket substitution and the two Plan B replacements below. has_ebike's source
    # column (H_ANZPED) was server-verified 2026-07-08; trip_class (first person-level
    # entry) is the 2026-07-08 follow-on; employment_status (second person-level entry,
    # 14+ universe) is feature #172 task 4; pt_ticket_group (issue #321) appears here as
    # its four-group refinement pt_ticket_group4, which REPLACES it while
    # pt_ticket_never_group is on (the default, issue #329); leisure_participation /
    # escort_participation (feature #224) stay active (no replacement). work_participation
    # and education_participation are registered but default OFF (Plan B, issue #368,
    # ADR-0109): work_by_employment and the three education_by_age entries (education_0_5 /
    # education_6_17 / education_18plus) REPLACE them and default ON instead -- see
    # tests/test_participation_universe_controls.py for the contradiction guards. The four
    # student entries (A3 of the student design, ADR-0211) default ON, and the two education
    # ones replace education_18plus.
    active = stage.active_kreis_entries(_FakeContext({}), "mid")
    assert [c.name for c in active] == [
        "economic_status", "number_of_cars", "number_of_bicycles", "has_ebike", "trip_class",
        "employment_status", "pt_ticket_group4", "leisure_participation", "escort_participation",
        "work_by_employment", "education_0_5", "education_6_17", "student_education_18_29",
        "student_education_30plus", "student_work_leg", "student_season_ticket", "work_time_class",
        "own_work_by_status",
    ]


def test_active_kreis_entries_empty_for_non_mid_source():
    from braunschweig.popsim import stage

    # KREIS attribute controls are MiD-only (no ENTD pendant) -> empty for any other source.
    assert stage.active_kreis_entries(_FakeContext({}), "entd") == []



def test_active_kreis_entries_all_off_is_empty():
    from braunschweig.popsim import stage

    off = {
        stage.KEY_STATUS_KREIS_CONTROL: "off",
        stage.KEY_CARS_KREIS_CONTROL: "off",
        stage.KEY_BIKES_KREIS_CONTROL: "off",
        stage.KEY_EBIKE_KREIS_CONTROL: "off",
        stage.KEY_TRIPS_KREIS_CONTROL: "off",
        stage.KEY_EMPLOYMENT_STATUS_KREIS_CONTROL: "off",
        stage.KEY_PT_TICKET_KREIS_CONTROL: "off",
        # The four-group refinement must be off too: "on" with the base control off is a
        # config error (fail-fast), not an empty control set (issue #329).
        stage.KEY_PT_TICKET_NEVER_GROUP: "off",
        stage.KEY_WORK_PARTICIPATION_CONTROL: "off",
        stage.KEY_LEISURE_PARTICIPATION_CONTROL: "off",
        stage.KEY_EDUCATION_PARTICIPATION_CONTROL: "off",
        stage.KEY_ESCORT_PARTICIPATION_CONTROL: "off",
        # The two Plan B replacements (issue #368, ADR-0109) default "on", so they must be
        # turned off explicitly too, or their contradiction guards would fire instead of
        # this test reaching an empty set.
        stage.KEY_WORK_BY_EMPLOYMENT_CONTROL: "off",
        stage.KEY_EDUCATION_BY_AGE_CONTROL: "off",
        # The student entries (A3, ADR-0211) default "on" and need the entries above.
        stage.KEY_STUDENT_EDUCATION_CONTROL: "off",
        stage.KEY_STUDENT_WORK_LEG_CONTROL: "off",
        stage.KEY_STUDENT_SEASON_TICKET_CONTROL: "off",
        # The work-time class (issue #709, ADR-0219) defaults "on".
        stage.KEY_WORK_TIME_CLASS_CONTROL: "off",
        stage.KEY_OWN_WORK_BY_STATUS_CONTROL: "off",
    }
    assert stage.active_kreis_entries(_FakeContext(off), "mid") == []


def test_active_kreis_entries_individual_toggle():
    from braunschweig.popsim import stage

    # Turning off only number_of_cars keeps every other entry active (all default "on";
    # see test_active_kreis_entries_has_ebike_can_be_turned_off).
    active = stage.active_kreis_entries(
        _FakeContext({stage.KEY_CARS_KREIS_CONTROL: "off"}), "mid"
    )
    names = [c.name for c in active]
    assert "number_of_cars" not in names
    assert set(names) == _default_active_kreis_entry_names() - {"number_of_cars"}


def test_active_kreis_entries_has_ebike_can_be_turned_off():
    from braunschweig.popsim import stage

    # An explicit "off" always wins over the (now "on") per-entry default.
    active = stage.active_kreis_entries(
        _FakeContext({stage.KEY_EBIKE_KREIS_CONTROL: "off"}), "mid"
    )
    names = {c.name for c in active}
    assert "has_ebike" not in names


def test_active_kreis_entries_trip_class_can_be_turned_off():
    from braunschweig.popsim import stage

    # An explicit "off" for the person-level trip_class entry drops only that entry.
    active = stage.active_kreis_entries(
        _FakeContext({stage.KEY_TRIPS_KREIS_CONTROL: "off"}), "mid"
    )
    names = {c.name for c in active}
    assert "trip_class" not in names
    assert names == _default_active_kreis_entry_names() - {"trip_class"}


def test_active_kreis_entries_employment_status_can_be_turned_off():
    from braunschweig.popsim import stage

    # An explicit "off" for the second person-level entry (employment_status, feature
    # #172 task 4) drops only that entry. work_by_employment must be turned off here too:
    # it defaults "on" (Plan B, issue #368, ADR-0109) and REQUIRES employment_status
    # active (its seed derivation reads the employment_status column) -- otherwise
    # active_kreis_entries raises instead of reaching this test's assertions. The student
    # entries need employment_status as well (A3, ADR-0211); with them off, education_18plus
    # is no longer replaced.
    active = stage.active_kreis_entries(
        _FakeContext({stage.KEY_EMPLOYMENT_STATUS_KREIS_CONTROL: "off",
                      stage.KEY_WORK_BY_EMPLOYMENT_CONTROL: "off",
                      stage.KEY_OWN_WORK_BY_STATUS_CONTROL: "off",
                      stage.KEY_STUDENT_EDUCATION_CONTROL: "off",
                      stage.KEY_STUDENT_WORK_LEG_CONTROL: "off",
                      stage.KEY_STUDENT_SEASON_TICKET_CONTROL: "off"}), "mid"
    )
    names = {c.name for c in active}
    assert "employment_status" not in names
    assert names == (_default_active_kreis_entry_names() - {
        "employment_status", "work_by_employment", "own_work_by_status", "student_education_18_29",
        "student_education_30plus", "student_work_leg", "student_season_ticket"}) | {"education_18plus"}


def test_active_kreis_entries_work_by_employment_can_be_turned_off():
    from braunschweig.popsim import stage

    # An explicit "off" for the work_by_employment replacement (Plan B, issue #368,
    # ADR-0109) drops only that entry; its dependency employment_status and every other
    # default-active entry are unaffected.
    # The student work-leg and own-workplace controls both depend on it.
    active = stage.active_kreis_entries(
        _FakeContext({stage.KEY_WORK_BY_EMPLOYMENT_CONTROL: "off",
                      stage.KEY_OWN_WORK_BY_STATUS_CONTROL: "off",
                      stage.KEY_STUDENT_WORK_LEG_CONTROL: "off"}), "mid"
    )
    names = {c.name for c in active}
    assert "work_by_employment" not in names
    assert names == _default_active_kreis_entry_names() - {
        "work_by_employment", "student_work_leg", "own_work_by_status"}


def test_active_kreis_entries_work_participation_can_be_turned_on():
    from braunschweig.popsim import stage

    # The legacy ON path (Plan B, issue #368, ADR-0109): work_participation_kreis_control
    # now defaults "off" (its replacement work_by_employment defaults "on" instead -- see
    # _default_active_kreis_entry_names), so a bare "off" override on this toggle is a
    # no-op and no longer discriminates. Explicitly turning it back ON -- together with
    # its replacement off, or this hits active_kreis_entries' contradiction guard --
    # activates it and nothing else changes.
    active = stage.active_kreis_entries(
        _FakeContext({stage.KEY_WORK_PARTICIPATION_CONTROL: "on",
                      stage.KEY_WORK_BY_EMPLOYMENT_CONTROL: "off",
                      stage.KEY_OWN_WORK_BY_STATUS_CONTROL: "off",
                      stage.KEY_STUDENT_WORK_LEG_CONTROL: "off"}), "mid"
    )
    names = {c.name for c in active}
    assert "work_participation" in names
    assert names == (_default_active_kreis_entry_names() - {
        "work_by_employment", "student_work_leg", "own_work_by_status"}) | {"work_participation"}


def test_active_kreis_entries_leisure_participation_can_be_turned_off():
    from braunschweig.popsim import stage

    # An explicit "off" for the fourth person-level entry (leisure_participation,
    # feature #224 task 5) drops only that entry. Unlike work_participation /
    # education_participation, leisure_participation has no Plan B replacement and still
    # defaults "on", so this "off" override still discriminates.
    active = stage.active_kreis_entries(
        _FakeContext({stage.KEY_LEISURE_PARTICIPATION_CONTROL: "off"}), "mid"
    )
    names = {c.name for c in active}
    assert "leisure_participation" not in names
    assert names == _default_active_kreis_entry_names() - {"leisure_participation"}


def test_active_kreis_entries_education_by_age_can_be_turned_off():
    from braunschweig.popsim import stage

    # An explicit "off" for the shared education_by_age toggle (Plan B, issue #368,
    # ADR-0109) drops all three age-range entries at once -- they share ONE toggle; every
    # other default-active entry is unaffected.
    # The student education entries replace only the 18-plus band of that family, so they go
    # off with it (A3, ADR-0211).
    active = stage.active_kreis_entries(
        _FakeContext({stage.KEY_EDUCATION_BY_AGE_CONTROL: "off",
                      stage.KEY_STUDENT_EDUCATION_CONTROL: "off"}), "mid"
    )
    names = {c.name for c in active}
    assert not ({"education_0_5", "education_6_17", "education_18plus"} & names)
    assert names == _default_active_kreis_entry_names() - {
        "education_0_5", "education_6_17", "student_education_18_29", "student_education_30plus"}


def test_active_kreis_entries_education_participation_can_be_turned_on():
    from braunschweig.popsim import stage

    # The legacy ON path (Plan B, issue #368, ADR-0109): education_participation_kreis_control
    # now defaults "off" (its replacement education_by_age defaults "on" instead), so a
    # bare "off" override on this toggle is a no-op and no longer discriminates.
    # Explicitly turning it back ON -- together with the shared replacement toggle off --
    # activates it and drops all three age-range entries.
    active = stage.active_kreis_entries(
        _FakeContext({stage.KEY_EDUCATION_PARTICIPATION_CONTROL: "on",
                      stage.KEY_EDUCATION_BY_AGE_CONTROL: "off",
                      stage.KEY_STUDENT_EDUCATION_CONTROL: "off"}), "mid"
    )
    names = {c.name for c in active}
    assert "education_participation" in names
    assert names == (_default_active_kreis_entry_names() - {
        "education_0_5", "education_6_17", "student_education_18_29",
        "student_education_30plus"}) | {"education_participation"}


# --- issue #329: the four-group PT control REPLACES the three-group one ---


def test_pt_ticket_group4_replaces_three_group_entry():
    from braunschweig.popsim import stage

    # All toggles "on" (the declared defaults) -> pt_ticket_group4 active, the three-group
    # pt_ticket_group NOT: both steer the SAME marginal at different resolutions, so
    # running them together would double-constrain the flatrate mass.
    names = [e.name for e in stage.active_kreis_entries(_FakeContext({}), "mid")]
    assert "pt_ticket_group4" in names
    assert "pt_ticket_group" not in names


def test_pt_ticket_group4_requires_base_control():
    from braunschweig.popsim import stage

    # never_group "on" + base pt_ticket_kreis_control "off" -> hard error (fail-fast): the
    # four-group control REFINES the three-group one; silently activating it while the base
    # control is off would hide a config contradiction.
    ctx = _FakeContext({stage.KEY_PT_TICKET_KREIS_CONTROL: "off"})
    with pytest.raises(ValueError, match="pt_ticket_never_group"):
        stage.active_kreis_entries(ctx, "mid")


def test_pt_ticket_never_group_off_restores_three_groups():
    from braunschweig.popsim import stage

    # "off" restores exactly the pre-#329 behaviour: the three-group entry, no group4.
    # The student season-ticket entry reads the four groups, so it goes off with them (A3).
    ctx = _FakeContext({stage.KEY_PT_TICKET_NEVER_GROUP: "off",
                        stage.KEY_STUDENT_SEASON_TICKET_CONTROL: "off"})
    names = [e.name for e in stage.active_kreis_entries(ctx, "mid")]
    assert "pt_ticket_group" in names
    assert "pt_ticket_group4" not in names


# --- OFF byte-identical: controls.csv unchanged from the pre-task default ---


def test_off_controls_csv_byte_identical_to_pre_task_default():
    # Pre-task default (no kreis controls) == status_kreis=False == no kreis_control_names.
    from braunschweig.popsim.stage import build_controls_df

    a = build_controls_df(controls_source="catalog", seed="mid", tiers=("tier0", "tier1"))
    b = build_controls_df(
        controls_source="catalog", seed="mid", tiers=("tier0", "tier1"), status_kreis=False
    )
    c = build_controls_df(
        controls_source="catalog", seed="mid", tiers=("tier0", "tier1"), kreis_control_names=()
    )
    assert a.to_csv(index=False) == b.to_csv(index=False) == c.to_csv(index=False)


# --- Pin-recompute: the switched economic_status count table matches the BLENDED shares ---

_DATA_PATH = REPO / "eqasim-data" / "data"
_BLENDED_CSV = _DATA_PATH / "braunschweig" / "targets" / "target2026_economic_status_by_kreis.csv"


@pytest.mark.skipif(not _BLENDED_CSV.exists(), reason="committed blended target CSV not present")
def test_economic_status_count_table_uses_blended_not_h4_shares():
    econ = _entry("economic_status")
    # The committed blended target stores shares rounded to 4 decimals (a row can sum to
    # 0.9999 / 1.0001), so load it with the same 1e-3 tolerance the stage uses; the default
    # 1e-6 would reject the committed rounding (see stage.py _kac_share_tol).
    target = load_kreis_target(_DATA_PATH, econ, expected_ars5=("03101",), share_tolerance=1e-3)
    # A clean 10000-household total on Braunschweig (03101) so the exact fractions render
    # to integer counts without rounding ambiguity.
    tbl = attribute_kreis_count_table(econ, target, {"03101": 10000}, prior_n=0.0)
    cols = list(control_columns(econ))
    row = tbl[tbl["ARS_kreis"] == "03101"][cols].to_numpy().ravel().tolist()
    # BLENDED 03101 shares (target2026_economic_status_by_kreis.csv):
    #   very_low=0.1213 low=0.1129 medium=0.2943 high=0.3198 very_high=0.1517  (sum = 1.0)
    # x 10000 households -> the expected integer partition below. These numbers are the
    # committed blended target, NOT the old MiD H4 percentages (0.10/0.08/0.30/0.36/0.16).
    assert row == [1213, 1129, 2943, 3198, 1517]
    # sanity: NOT the old H4 partition (would be 1000/800/3000/3600/1600).
    assert row != [1000, 800, 3000, 3600, 1600]
    assert sum(row) == 10000
