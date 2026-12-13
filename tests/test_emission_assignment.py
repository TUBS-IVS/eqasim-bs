"""Reconcile technical evidence with the realised household fleet (#316)."""

import logging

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


@pytest.mark.parametrize("drive", ["hybrid", "phev"])
def test_hybrids_exchange_only_headlines_and_keep_one_type(drive):
    cars = _cars("euro5", "euro6", "euro5", "euro6", drive=drive)
    allowed = (("euro6dtemp",), ("euro5",), ("euro6",), ("euro5",))
    result, types = reconcile(cars, allowed, 1234, size_map={"kompaktklasse": "small"})
    assert result.euro_class.tolist() == ["euro6", "euro5", "euro6", "euro5"]
    assert result.euro6_substage.eq("not_applicable").all()
    assert types.hbefa_size.tolist() == ["small"]
    assert result.type_id.eq(types.type_id.iloc[0]).all()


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
