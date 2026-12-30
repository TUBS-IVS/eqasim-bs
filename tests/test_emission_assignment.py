"""Reconcile technical evidence with the realised household fleet (#316)."""

import importlib
import json
import logging

import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.vehicles import hbefa
from braunschweig.synthesis.vehicles.emission_assignment import reconcile


def _cars(*groups, drive="petrol"):
    rows = []
    for i, group in enumerate(groups):
        detailed = group in ("euro6ab", "euro6dtemp", "euro6d")
        vt = hbefa.vehicle_type_for(drive, group, "kompaktklasse", size_map={"kompaktklasse": "large"})
        rows.append(dict(
            vt.as_record(), vehicle_id=f"car_{i}", engine_power_kw=80 + i, segment="kompaktklasse",
            economic_status="medium", kreis_ags5="03101", powertrain=drive, age_band="5_to_9", age=7,
            euro_class="euro6" if detailed else group,
            euro6_substage=group if detailed else "not_applicable",
        ))
    return pd.DataFrame(rows, index=range(10, 10 + len(rows)))


def _dated_types(types, max_ratio=None):
    """Lookup and evidence for ``series -> [(tsn, kW, year, KBA emission code, cars in Germany)]`` of petrol cars."""
    from braunschweig.data.kba.hsn_tsn import VariantPool
    from braunschweig.synthesis.vehicles import emission_evidence, variant_power

    pools, periods, codes = {}, {}, {}
    for model, records in types.items():
        kw = np.array([r[1] for r in records], dtype=float)
        pools[model] = VariantPool(kw, np.rint(kw * 1.36), kw * 17, "Benzin", np.repeat("0001", len(kw)),
                                   np.array([r[0] for r in records]))
        for tsn, power, year, code, cars in records:
            periods["0001", tsn, power] = variant_power.Period(cars, year, year, "engine")
            codes["0001", tsn, power] = {"0001": (code,)}

    class Lookup:
        def _strict_pool(self, brand, model, drive, fuels, segment):
            return pools[model], "exact"

    targets = variant_power.VariantTargets(periods, {}, max_ratio=max_ratio)
    return Lookup(), emission_evidence.Evidence(codes, targets, substages=True)


@pytest.mark.parametrize("step", ["emission_variants", "fleet_joint"])
@pytest.mark.parametrize("max_ratio, tsn", [(None, "RAR"), (5.0, "COM")])
def test_with_a_limit_an_exchange_does_not_lead_to_a_rare_type(step, max_ratio, tsn):
    # The Euro 5 car has a Euro 6 type. The only Euro 5 type of its series has one car in 100.
    module = importlib.import_module(f"braunschweig.synthesis.vehicles.{step}")
    lookup, view = _dated_types({"A": [("COM", 80, 2014, "36W0", 990), ("RAR", 80, 2012, "35J0", 10)]}, max_ratio)
    cars = _cars("euro5").assign(
        household_id=1, brand="VW", model="A", hsn="0001", tsn="COM", fuel_detail="Benzin", hsn_tsn_match_tier="exact",
        power_source="mid_drive_age_engine", engine_power_kw=80., engine_power_ps=109., displacement_ccm=1360.,
        age_band="10_to_14", age=12)
    report = getattr(module, {"emission_variants": "exchange", "fleet_joint": "assign"}[step])(
        cars, view.for_cars(cars), view, lookup, 1234)
    assert cars.tsn.tolist() == [tsn]
    assert (report["conflicts_before"], report["conflicts_after"]) == (1, int(tsn == "COM"))


def _two_families(max_ratio=None, cars_of_2013=1):
    """A cannot take Euro 5. Its 2013 key cannot receive 6ab either. Only moving both to another age and power class helps."""
    cars = _cars("euro5", "euro6ab").assign(
        household_id=[1, 2], brand="VW", model=["A", "B"], raumtyp=72, holder_type="private",
        hsn="0001", tsn=["AAA", "BBB"], fuel_detail="Benzin", hsn_tsn_match_tier="exact",
        power_source="mid_drive_age_engine", engine_power_kw=[80., 101.], engine_power_ps=[109., 137.],
        displacement_ccm=[1400., 1800.], age_band=["10_to_14", "5_to_9"], age=[12, 7])
    return cars, *_dated_types({"A": [("AAA", 80, 2013, "36W0", cars_of_2013), ("AAB", 110, 2017, "36ZA", 1)],
                                "B": [("BBB", 101, 2016, "36ZA", 1), ("BBC", 75, 2012, "35J0", 1)]}, max_ratio)


@pytest.mark.parametrize("max_ratio, cars_of_2013, conflicts", [(None, 9, 0), (5.0, 1, 0), (5.0, 9, 2)])
def test_with_a_limit_a_series_does_not_gather_at_an_age_that_few_of_its_registered_cars_have(
        max_ratio, cars_of_2013, conflicts):
    # All four cars of series A would have to become cars of 2015 to 2019, three in one stock and one in another. In the last
    # case one in ten registered cars of the series is of these years, so only 5 x 10 % x 4 = 2 cars may.
    from braunschweig.synthesis.vehicles import fleet_joint

    pair, lookup, view = _two_families(max_ratio, cars_of_2013)
    cars = pd.concat([pair] * 4, ignore_index=True).assign(
        vehicle_id=[f"car_{i}" for i in range(8)], household_id=range(8), economic_status=["low"] * 6 + ["high"] * 2)
    report = fleet_joint.assign(cars, view.for_cars(cars), view, lookup, 1234)
    assert (report["conflicts_before"], report["conflicts_after"]) == (4, conflicts)
    assert (cars.model.eq("A") & cars.age_band.eq("5_to_9")).sum() == 4 - conflicts


def test_with_a_limit_no_district_has_the_first_choice():
    # The last case above in two districts: two cars may move, and each district has two that want to.
    from braunschweig.synthesis.vehicles import fleet_joint

    pair, lookup, view = _two_families(5.0, 9)
    cars = pd.concat([pair] * 4, ignore_index=True).assign(
        vehicle_id=[f"car_{i}" for i in range(8)], household_id=range(8), kreis_ags5=["03101"] * 4 + ["03102"] * 4)
    moved = set()
    for seed in range(12):
        result, reversed_result = cars.copy(), cars.iloc[::-1].copy()
        for part in (result, reversed_result):
            fleet_joint.assign(part, view.for_cars(part), view, lookup, seed)
        pd.testing.assert_frame_equal(result, reversed_result.iloc[::-1])
        moved.add(tuple((result.model.eq("A") & result.age_band.eq("5_to_9")).groupby(cars.kreis_ags5).sum()))
    assert moved == {(2, 0), (0, 2)}


def test_joint_age_fit_needs_two_families_and_conserves_survey_cells():
    from braunschweig.synthesis.vehicles import emission_evidence, fleet_joint

    cars, lookup, view = _two_families()
    separate = cars.assign(holder_type=["private", "company"])
    original = separate.copy()
    fleet_joint.assign(separate, view.for_cars(separate), view, lookup, 1234)
    pd.testing.assert_frame_equal(separate, original)
    matches = view.for_cars(cars)
    report = fleet_joint.assign(cars, matches, view, lookup, 1234)
    assert (report["conflicts_before"], report["conflicts_after"]) == (1, 0)
    assert cars.age.tolist() == [7, 12]
    assert cars.age_band.tolist() == ["5_to_9", "10_to_14"]
    assert cars.engine_power_kw.tolist() == [110, 75]
    assert cars.tsn.tolist() == ["AAB", "BBC"]
    assert matches == view.for_cars(cars)
    assert emission_evidence.labels(cars).tolist() == ["euro6ab", "euro5"]
    assert cars.type_id.tolist() == original.type_id.tolist()[::-1]


def test_missing_substage_uses_headline_without_erasing_known_conflicts(caplog):
    cars = _cars("euro6", "euro6ab")
    with caplog.at_level(logging.INFO):
        result, _ = reconcile(cars, [("euro6d",), ("euro6d",)], 1234)
    assert "supported=1 " in caplog.text and "unresolved=1 " in caplog.text
    pd.testing.assert_frame_equal(cars, result)


def test_headlines_stay_in_age_band_but_substages_can_cross_bands(caplog):
    cars = _cars("euro5", "euro6ab", "euro6d", "euro6dtemp", "euro6d")
    cars.loc[[12, 14], ["age_band", "age"]] = ["under_5", 2]
    original = cars.copy()
    allowed = (("euro6d",), ("euro5",), ("euro6dtemp",), ("euro6ab",), ())
    with caplog.at_level(logging.INFO):
        result, types = reconcile(cars, allowed, 1234)

    pd.testing.assert_frame_equal(cars, original)
    packet = ["euro_class", "euro6_substage", "type_id", "hbefa_cat", "hbefa_tech", "hbefa_size", "hbefa_emission"]
    pd.testing.assert_frame_equal(result.drop(columns=packet), cars.drop(columns=packet))
    pd.testing.assert_frame_equal(result[packet], cars.iloc[[2, 0, 3, 1, 4]][packet].set_axis(cars.index))
    assert result.hbefa_emission.tolist() == [
        "PC petrol Euro-6d", "PC petrol Euro-5", "PC petrol Euro-6d-temp", "PC petrol Euro-6ab", "PC petrol Euro-6d"]
    assert types.type_id.is_unique and set(types.type_id) == set(result.type_id)
    assert set(types["mode"]) == {"car"}
    pd.testing.assert_frame_equal(types.set_index("type_id").loc[result.type_id].reset_index(),
                                  result[types.columns].reset_index(drop=True))
    assert "frozen=1" in caplog.text and "unresolved=0" in caplog.text


def test_cross_age_exchange_preserves_vehicles_and_stock():
    cars = _cars("euro5", "euro6ab").set_axis([10, 42])
    cars.loc[10, ["age_band", "age"]] = ["10_to_14", 12]
    allowed = [("euro6ab",), ("euro5",)]
    report = {}
    before, types_before = reconcile(cars, allowed, 1234)
    off, types_off = reconcile(cars, allowed, 1234, move_groups=None, report=report)
    assert before.to_csv().encode() == off.to_csv().encode()
    assert types_before.to_csv().encode() == types_off.to_csv().encode()
    assert report == {}
    pd.testing.assert_frame_equal(before, cars)

    after, types = reconcile(cars, allowed, 1234, move_groups=allowed, report=report)
    assert after.euro_class.tolist() == ["euro6", "euro5"]
    assert after.euro6_substage.tolist() == ["euro6ab", "not_applicable"]
    assert after.type_id.tolist() == cars.type_id.tolist()[::-1]
    pd.testing.assert_frame_equal(types.sort_values("type_id", ignore_index=True),
                                  types_before.sort_values("type_id", ignore_index=True))
    fixed = ["vehicle_id", "age_band", "age", "engine_power_kw"]
    pd.testing.assert_frame_equal(after[fixed], cars[fixed])
    assert json.loads(json.dumps(report)) == {
        "cars": 2, "covered": 2, "credited": 0, "credited_only": 0,
        "conflicts_before": 2, "conflicts_after": 0, "blocked": 0, "moved": 2,
        "frozen_generic_euro6": 0,
        "changes": [
            {"age_band": "10_to_14", "powertrain": "petrol", "from_group": "euro5",
             "to_group": "euro6ab", "cars": 1},
            {"age_band": "5_to_9", "powertrain": "petrol", "from_group": "euro6ab",
             "to_group": "euro5", "cars": 1},
        ],
    }


def test_cross_age_reuses_first_pass_donors_and_scores_only_the_extra_exchange():
    cars = _cars("euro5", "euro4", "euro6ab", drive="diesel")
    cars.loc[12, ["age_band", "age"]] = ["10_to_14", 12]
    allowed = (("euro4", "euro6ab"), ("euro5",), ("euro4",))
    before, _ = reconcile(cars, allowed, 1234)
    assert before.euro_class.tolist() == ["euro4", "euro5", "euro6"]
    report = {}
    after, _ = reconcile(cars, allowed, 1234, move_groups=allowed, report=report)
    assert after.type_id.tolist() == cars.type_id.iloc[[2, 0, 1]].tolist()
    assert report["conflicts_before"] == 1 and report["conflicts_after"] == 0
    assert report["credited"] == 2 and report["moved"] == 2
    assert {row["from_group"] for row in report["changes"]} == {"euro4", "euro6ab"}
    assert all(row["powertrain"] == "diesel" for row in report["changes"])


def test_cross_age_reconsiders_rolled_back_stock_without_invalidating_a_donor():
    cars = _cars("euro5", "euro6ab", "euro4")
    cars.loc[12, ["age_band", "age"]] = ["10_to_14", 12]
    # The first swap would hand 6ab to the supported Euro 5 car, which requires 6d.
    allowed = (("euro5", "euro6d"), ("euro4", "euro5"), ("euro6ab",))
    before, _ = reconcile(cars, allowed, 1234)
    pd.testing.assert_frame_equal(before, cars)
    after, _ = reconcile(cars, allowed, 1234, move_groups=allowed)
    assert after.type_id.tolist() == cars.type_id.iloc[[0, 2, 1]].tolist()


def test_cross_age_keeps_blocked_conflicts_and_credits_unchanged_supported_labels():
    cars = _cars("euro5", "euro6ab", "euro3", "euro4", "euro5")
    cars.loc[10, ["age_band", "age"]] = ["10_to_14", 12]
    allowed = (("euro6ab",), ("euro5",), ("euro3", "euro4"), ("euro3", "euro4"), ())
    # The blocked Euro 5 cannot donate. Swapping Euro 3 and 4 would just satisfy
    # the stricter dates without improving either car's existing B29 support.
    moves = ((), ("euro5",), ("euro4",), ("euro3",), ())
    report = {}
    after, _ = reconcile(cars, allowed, 1234, move_groups=moves, report=report)
    pd.testing.assert_frame_equal(after, cars)
    assert report["cars"] == 5 and report["covered"] == 4
    assert report["credited"] == report["credited_only"] == 2
    assert report["conflicts_before"] == report["conflicts_after"] == 2
    assert report["blocked"] == 1 and report["moved"] == 0 and not report["changes"]


def test_cross_age_freezes_generic_euro6_in_a_detailed_inventory():
    cars = _cars("euro5", "euro6", "euro6d")
    cars.loc[10, ["age_band", "age"]] = ["10_to_14", 12]
    cars.loc[12, "kreis_ags5"] = "03102"
    allowed = (("euro6",), ("euro5",), ("euro6d",))
    report = {}
    after, _ = reconcile(cars, allowed, 1234, move_groups=allowed, report=report)
    pd.testing.assert_frame_equal(after, cars)
    assert report["frozen_generic_euro6"] == 1
    assert report["covered"] == 3 and report["conflicts_after"] == 2


def test_cross_age_tie_moves_one_donor_independently_of_row_order():
    cars = _cars("euro5", "euro6ab", "euro6ab")
    cars.loc[10, ["age_band", "age"]] = ["10_to_14", 12]
    allowed = [("euro6ab",), ("euro5", "euro6ab"), ("euro5", "euro6ab")]
    after, _ = reconcile(cars, allowed, 1234, move_groups=allowed)
    assert after.euro6_substage.iloc[0] == "euro6ab"
    assert after.type_id.ne(cars.type_id).sum() == 2
    shuffled, _ = reconcile(cars.iloc[::-1], allowed[::-1], 1234, move_groups=allowed[::-1])
    pd.testing.assert_frame_equal(after.set_index("vehicle_id"), shuffled.set_index("vehicle_id").sort_index())


def test_reject_new_substage_conflict_without_undoing_another_district(caplog):
    cars = _cars("euro5", "euro6ab", "euro5", "euro6d")
    cars.loc[[12, 13], "kreis_ags5"] = "03102"
    # In the first district, the only Euro 6 donor would invalidate a supported Euro 5.
    allowed = (("euro5", "euro6d"), ("euro5",), ("euro5", "euro6d"), ("euro5",))
    with caplog.at_level(logging.INFO):
        result, _ = reconcile(cars, allowed, 1234)
    pd.testing.assert_frame_equal(result.iloc[:2], cars.iloc[:2])
    assert result.euro_class.tolist() == ["euro5", "euro6", "euro6", "euro5"]
    assert "unresolved=1" in caplog.text


def test_isolated_or_frozen_donors_cannot_fix_the_wrong_stock_or_band():
    cars = _cars("euro3", *["euro4"] * 6)
    cars.loc[11, "kreis_ags5"] = "03102"
    cars.loc[12, "economic_status"] = "high"
    cars.loc[13, "segment"] = "suv"
    cars.loc[14, ["age_band", "age"]] = ["10_to_14", 12]
    cars.loc[15, "powertrain"] = "diesel"
    allowed = (("euro4",),) + (("euro3",),) * 5 + ((),)
    result, _ = reconcile(cars, allowed, 1234)
    assert result.euro_class.equals(cars.euro_class)
    assert result.loc[15, "hbefa_emission"] == "PC diesel Euro-4"
    moves = list(allowed)
    moves[4] = ()  # The only same-stock donor with evidence has no admissible year.
    after, _ = reconcile(cars, allowed, 1234, move_groups=moves)
    pd.testing.assert_frame_equal(after, result)


@pytest.mark.parametrize("drive", ["hybrid", "phev"])
def test_hybrids_exchange_only_headlines_and_keep_one_type(drive):
    cars = _cars("euro5", "euro6", "euro5", "euro6", drive=drive)
    allowed = (("euro6dtemp",), ("euro5",), ("euro6",), ("euro5",))
    result, types = reconcile(cars, allowed, 1234, size_map={"kompaktklasse": "small"})
    assert result.euro_class.tolist() == ["euro6", "euro5", "euro6", "euro5"]
    assert result.euro6_substage.eq("not_applicable").all()
    assert types.hbefa_size.tolist() == ["small"]
    assert result.type_id.eq(types.type_id.iloc[0]).all()


@pytest.mark.parametrize("drive", ["hybrid", "phev", "gas"])
def test_cross_age_excludes_nonconventional_drives(drive):
    cars = _cars("euro5", "euro6", drive=drive)
    cars.loc[10, ["age_band", "age"]] = ["10_to_14", 12]
    allowed = (("euro6",), ("euro5",))
    report = {}
    after, _ = reconcile(cars, allowed, 1234, move_groups=allowed, report=report)
    pd.testing.assert_frame_equal(after, cars)
    assert report["cars"] == 2 and report["covered"] == report["conflicts_before"] == 0


@pytest.mark.parametrize("with_column", [False, True])
def test_headline_only_diesel_keeps_the_input_schema(with_column):
    cars = _cars("euro5", "euro6", drive="diesel")
    if not with_column:
        cars = cars.drop(columns="euro6_substage")
    result, _ = reconcile(cars, (("euro6",), ("euro5",)), 1234)
    assert result.columns.equals(cars.columns)
    assert result.euro_class.tolist() == ["euro6", "euro5"]
    assert result.hbefa_emission.tolist() == ["PC diesel Euro-6", "PC diesel Euro-5"]
    if with_column:
        assert result.euro6_substage.eq("not_applicable").all()
    cars.loc[10, ["age_band", "age"]] = ["10_to_14", 12]
    allowed = (("euro6",), ("euro5",))
    after, _ = reconcile(cars, allowed, 1234, move_groups=allowed)
    assert after.columns.equals(cars.columns)
    assert after.type_id.tolist() == result.type_id.tolist()


def test_no_gratuitous_headline_swap_when_the_only_conflict_would_remain():
    cars = _cars("euro5", "euro6ab")
    result, _ = reconcile(cars, (("euro6d",), ("euro5", "euro6ab")), 1234)
    pd.testing.assert_frame_equal(result, cars)


def test_only_one_of_several_equivalent_donors_moves_independently_of_row_order():
    cars = _cars("euro3", "euro4", "euro4", "euro4", "euro5")
    allowed = (("euro4",),) + (("euro3", "euro4", "euro5"),) * 3 + (("euro3", "euro5"),)
    result, _ = reconcile(cars, allowed, 1234)
    assert result.euro_class.iloc[0] == "euro4"
    assert result.euro_class.ne(cars.euro_class).sum() == 2
    reversed_result, _ = reconcile(cars.iloc[::-1], allowed[::-1], 1234)
    pd.testing.assert_frame_equal(result, reversed_result.iloc[::-1])


def test_classes_before_euro_3_are_exchanged_as_well():
    # Types without a code have these classes since ADR-0299: the older car gets the older class.
    cars = _cars("euro2", "other", "euro1")
    result, _ = reconcile(cars, [("other",), ("euro1", "euro2"), ("euro1",)], 1234)
    assert result.euro_class.tolist() == ["other", "euro2", "euro1"]


def test_invalid_evidence_or_packets_are_rejected_even_without_any_exchange():
    cars = _cars("euro5")
    for allowed in [(), (("euro6c",),)]:
        with pytest.raises(ValueError, match="group|allowed"):
            reconcile(cars, allowed, 1234)
    for invalid in [cars.assign(euro6_substage="euro6ab"), cars.assign(age=27),
                    cars.assign(powertrain="bev"), cars.assign(euro_class="electric"),
                    _cars("euro6d", drive="hybrid")]:
        with pytest.raises(ValueError):
            reconcile(invalid, ((),), 1234)


def test_cross_age_requires_aligned_subsets_of_explicit_evidence_even_without_conflicts():
    cars = _cars("euro6ab")
    for moves in [[], ["euro6ab"], [("euro6",)], [("euro6d",)]]:
        with pytest.raises(ValueError, match="group|allowed"):
            reconcile(cars, [("euro6ab",)], 1234, move_groups=moves)
    with pytest.raises(ValueError, match="group|allowed"):
        reconcile(cars.iloc[:0], [], 1234, move_groups=[()])


def test_cross_age_report_includes_zero_counts_for_an_empty_inventory():
    cars = _cars("euro5")
    report = {}
    reconcile(cars, [("euro5",)], 1234, move_groups=[()], report=report)
    assert report["covered"] == report["credited_only"] == 1
    assert report["blocked"] == 0
    empty = {}
    result, types = reconcile(cars.iloc[:0], [], 1234, move_groups=[], report=empty)
    assert result.empty and types.empty
    assert empty.keys() == report.keys()
    assert empty.pop("changes") == [] and set(empty.values()) == {0}
