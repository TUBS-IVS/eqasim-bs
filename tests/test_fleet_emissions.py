"""KBA evidence on final, dated household variants."""

import pandas as pd
import pytest

from braunschweig.synthesis.vehicles.variant_power import Period, VariantTargets

KEY = ("0603", "CJB", 110)
TOURAN = ("36AG", "36DG", "36AP", "36EA", "36EB")


def evidence(codes=TOURAN, *, fuel="0001", period=Period(56, 2019, 2024, "engine"),
             years=(), substages=True, catalogue_fuel=None):
    """Evidence on one type; ``catalogue_fuel`` switches on the classes by registration year (ADR-0298)."""
    from braunschweig.synthesis.vehicles.emission_evidence import Evidence

    targets = VariantTargets({KEY: period}, {}, adac_years={KEY: set(years)})
    return Evidence({KEY: {fuel: codes}} if codes is not None else {}, targets, substages=substages,
                    catalogue_fuels=catalogue_fuel and {KEY: catalogue_fuel})


def test_touran_uses_registration_limits_without_guessing_a_precise_code():
    view = evidence()
    assert set(view.groups(KEY, "under_5")) == {"euro6dtemp", "euro6d"}
    match = view.match(KEY, "under_5")
    assert set(match.codes) == {"36DG", "36AP", "36EA"}
    assert match.code_for("euro6d") == ""
    assert match.code_for("euro6dtemp") == ""
    assert "euro6e" in match.stages
    assert view.groups(KEY, "10_to_14") == ()
    assert view.groups(("0603", "CJB", 150), "under_5") == ()
    headline = evidence(substages=False).match(KEY, "under_5")
    assert headline.groups == headline.move_groups == ("euro6",)


@pytest.mark.parametrize("year, expected", [(2013, ()), (2014, ("euro6ab",))])
def test_move_groups_require_one_common_year(year, expected):
    view = evidence(("36W0",), period=Period(1, year, year, "engine"))
    match = view.match(KEY, "10_to_14")
    assert match.groups == ("euro6ab",)
    assert match.move_groups == expected
    assert match.status("euro5") == "conflict"
    assert match.code_for("euro6ab") == "36W0"


@pytest.mark.parametrize("year, band, expected", [
    (2009, "15_to_19", ()),
    (2014, "10_to_14", ("euro5",)),
])
def test_move_groups_apply_the_model_floor_to_euro5(year, band, expected):
    view = evidence(("35J0",), period=Period(1, year, year, "engine"))
    match = view.match(KEY, band)
    assert match.groups == ("euro5",)
    assert match.move_groups == expected


def test_by_registration_year_a_code_needs_no_floor():
    # The first Euro 5 cars are from 2008; the floor of the test above belongs to the former table of ages and classes.
    match = evidence(("35J0",), period=Period(1, 2009, 2009, "engine"), catalogue_fuel="Benzin").match(KEY, "15_to_19")
    assert match.groups == match.move_groups == ("euro5",)


@pytest.mark.parametrize("codes", [(), None])  # no code in the KBA list; not in the list at all
@pytest.mark.parametrize("start, end, band, expected", [
    (2009, 2012, "15_to_19", {"euro4", "euro5"}),  # the year 2009
    (2009, 2012, "10_to_14", {"euro4", "euro5", "euro6ab"}),  # 2010 to 2012: the last Euro 4, the first Euro 6
    (1990, 1993, "30_plus", {"euro1", "other"}),
    (2009, 2012, "5_to_9", set()),  # not built in these years
])
def test_by_registration_year_a_type_without_a_code_has_the_classes_of_its_years(codes, start, end, band, expected):
    view = evidence(codes, period=Period(1, start, end, "engine"), catalogue_fuel="Benzin")
    match = view.match(KEY, band)
    assert set(match.groups) == set(match.move_groups) == expected
    assert match.reason == match.status("euro4") == "no_code"
    # Never for a match of the brand only, for another drive type or without the switch.
    assert view.groups(KEY, None) == ()
    if codes is None:
        assert evidence(codes, period=Period(1, start, end, "engine"), catalogue_fuel="Elektro").groups(KEY, band) == ()
    assert evidence(codes, period=Period(1, start, end, "engine")).groups(KEY, band) == ()


def test_by_registration_year_the_audit_still_shows_that_the_kba_names_nothing():
    view = evidence(None, period=Period(1, 2012, 2012, "engine"), substages=False, catalogue_fuel="Benzin")
    cars = pd.DataFrame([dict(hsn=KEY[0], tsn=KEY[1], engine_power_kw=KEY[2], euro_class="euro6", age_band="10_to_14",
                              hsn_tsn_match_tier="exact", powertrain="petrol", fuel_detail="Benzin")])
    matches = view.for_cars(cars)
    assert matches[0].groups == ("euro5", "euro6")
    view.audit(cars, matches, cars.euro_class, {})
    assert cars[["kba_emission_status", "kba_emission_groups", "kba_fuel_code", "kba_period_source"]].iloc[0].tolist() == [
        "no_code", "", "", "engine"]


def test_move_groups_check_the_cutoff_for_each_code():
    view = evidence(("35J0", "36Q0"), period=Period(1, 2013, 2014, "engine"))
    match = view.match(KEY, "10_to_14")
    # 36Q0 is supported in 2013, but expires before the Euro 6 model floor in 2014.
    assert match.codes == ("35J0", "36Q0")
    assert match.groups == ("euro5", "euro6ab")
    assert match.move_groups == ("euro5",)
    assert match.code_for("euro5") == ""


def test_later_versions_do_not_describe_earlier_cars_or_fill_an_offering_gap():
    view = evidence(("36W0", "36EA"), period=Period(1, 2014, 2014, "engine"))
    assert view.match(KEY, "10_to_14").codes == ("36W0",)
    view = evidence(("36DG",), period=Period(1, 2015, 2016, "assignment"), years=(2019,))
    assert view.match(KEY, "5_to_9").codes == ("36DG",)
    view = evidence(("36ZA",), period=Period(1, 2010, 2011, "assignment"), years=(2013, 2015))
    assert view.groups(KEY, "10_to_14") == ()


def test_headline_support_when_the_sampler_has_no_substage_for_this_car():
    match = evidence().match(KEY, "under_5")
    assert match.status("euro6") == "multiple_groups"
    assert match.status("euro6ab") == "conflict"
    assert evidence(("36AP",)).match(KEY, "under_5").code_for("euro6") == "36AP"


def test_adac_can_add_a_new_code_in_a_band_with_assignment_support():
    view = evidence(("36DG", "36EA"), period=Period(1, 2020, 2021, "assignment"), years=(2024,))
    match = view.match(KEY, "under_5")
    assert match.period == "assignment+adac"
    assert set(match.codes) == {"36DG", "36EA"}
    assert match.move_groups == ("euro6d", "euro6dtemp")


def test_supplement_only_extends_an_assignment_proxy_and_preserves_gaps():
    for source in ("assignment", "engine", "generation"):
        view = evidence(("36DG",), period=Period(1, 2017, 2018, source), years=(2020, 2022))
        expected = ("euro6dtemp",) if source == "assignment" else ()
        match = view.match(KEY, "under_5")
        assert match.groups == match.move_groups == expected
    view = evidence(("36DG",), period=Period(1, 2017, 2018, "assignment"), years=(2022,))
    match = view.match(KEY, "under_5")
    assert match.groups == match.move_groups == ()

    period = Period(1, 2013, 2013, "assignment")
    gap = evidence(("36W0",), period=period, years=(2015,)).match(KEY, "10_to_14")
    listed = evidence(("36W0",), period=period, years=(2014, 2015)).match(KEY, "10_to_14")
    assert gap.groups == listed.groups == ("euro6ab",)
    assert gap.move_groups == ()
    assert listed.move_groups == ("euro6ab",)


@pytest.mark.parametrize("codes, reason", [
    ((), "no_code"),
    (("36EB", "36EC"), "future_only"),
    (("36AG",), "expired"),
    (("36EA", "36XX"), "incomplete_map"),
])
def test_unresolved_codes_do_not_force_a_label(codes, reason):
    match = evidence(codes).match(KEY, "under_5")
    assert not match.groups and match.reason == reason
    assert match.move_groups == ()
    assert match.code_for("euro6d") == ""


def test_audit_freezes_weak_keys_and_counts_diesel_plug_in_proxy():
    view = evidence(("36AP",), fuel="0026")
    cars = pd.DataFrame({
        "vehicle_id": ["a", "b", "c"], "hsn": "0603", "tsn": "CJB", "engine_power_kw": 110,
        "peak_power_kw": 180, "powertrain": "phev", "age_band": "under_5",
        "fuel_detail": "Diesel/Elektro Plug-in",
        "hsn_tsn_match_tier": ["exact", "brand", "exact"], "euro_class": ["euro6", "euro6", "euro5"],
    })
    matches = view.for_cars(cars)
    assert [m.groups for m in matches] == [("euro6",), (), ("euro6",)]
    view.audit(cars, matches, cars.euro_class, {KEY: "Benzin"})
    assert cars.kba_emission_code.tolist() == ["36AP", "", ""]
    assert cars.kba_emission_status.tolist() == ["unique_code", "weak", "conflict"]
    assert cars.hbefa_proxy.iloc[0] == "diesel_phev_as_petrol_phev"
    assert cars.catalogue_fuel.tolist() == ["Benzin"] * 3
    assert cars.peak_power_kw.eq(180).all()


def test_single_group_is_distinct_from_single_code_and_6c_is_preserved():
    view = evidence(("36ZA", "36AA"), period=Period(10, 2017, 2018, "engine"))
    match = view.match(KEY, "5_to_9")
    assert match.groups == ("euro6ab",)
    assert match.move_groups == ("euro6ab",)
    assert match.stages == ("euro6c",)
    assert match.code_for("euro6ab") == ""


def test_unclassified_drive_never_inherits_a_representative_engine_group():
    view = evidence()
    cars = pd.DataFrame([dict(hsn="0603", tsn="CJB", engine_power_kw=110,
                              age_band="under_5", hsn_tsn_match_tier="exact", powertrain="other",
                              fuel_detail="Benzin")])
    assert view.for_cars(cars)[0].reason == "unknown_drive"
    with pytest.raises(ValueError, match="fuel"):
        view.for_cars(cars.assign(powertrain="diesel"))


def test_catalogue_only_diesel_phev_is_still_disclosed_as_a_proxy():
    view = evidence()
    cars = pd.DataFrame([dict(hsn="9999", tsn="XXX", engine_power_kw=110, euro_class="euro6",
                              age_band="under_5", hsn_tsn_match_tier="exact", powertrain="phev",
                              fuel_detail="Diesel/Elektro Plug-in")])
    view.audit(cars, view.for_cars(cars), cars.euro_class, {})
    assert cars.hbefa_proxy.item() == "diesel_phev_as_petrol_phev"
