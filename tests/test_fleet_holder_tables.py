"""The drive type and Euro class margins per district by holder of the car (#910): the private cars in their own two
tables, the company cars as household table minus private table (``load_kreis_fuel``/``load_kreis_euro`` with
``holder``), and the size mix per holder from MiD 2023 (``mid2023_segment_by_holder.csv``,
``load_segment_powertrain`` with ``holder``).

The pinned percentages and counts are own calculations from the committed tables. They guard the accounting; they
validate nothing.
"""
from __future__ import annotations

import json
import logging
import os
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba import fleet_tables as ft
from scripts import build_household_fleet_margins as builder
from scripts import build_mid_segment_by_holder as size_builder

DATA_PATH = str(Path(__file__).resolve().parents[1] / "eqasim-data" / "data")
DERIVED = Path(DATA_PATH) / ft.KBA_SUBDIR
BUILDER = "scripts/build_household_fleet_margins.py"

DRIVE_TYPES = ["petrol", "diesel", "gas", "bev", "phev", "hybrid", "other"]
EURO_CLASSES = ["euro1", "euro2", "euro3", "euro4", "euro5", "euro6", "other"]
EURO6_STAGES = ["euro6ab", "euro6dtemp", "euro6d"]
#: Loader, key, the count columns that add up to ``total``, and all count columns.
KINDS = {"fuel": (ft.load_kreis_fuel, ["kreis_ags5"], DRIVE_TYPES, DRIVE_TYPES),
         "euro": (ft.load_kreis_euro, ["kreis_ags5", "teil"], EURO_CLASSES, [*EURO_CLASSES, *EURO6_STAGES])}
#: The districts outside the region without own private figures.
REGISTERED = ["03241001", "03357", "05334002", "07211", "07235", "10041100"]
REGION = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]


@pytest.fixture(scope="module")
def tables():
    """(kind, holder) -> table by its key; holder ``None`` is the household table."""
    return {(kind, holder): load(DATA_PATH, household=True, holder=holder).set_index(key)
            for kind, (load, key, _, _) in KINDS.items() for holder in (None, *ft.HOLDER_MARGINS)}


@pytest.mark.parametrize("kind", list(KINDS))
def test_private_and_company_cars_add_up_to_the_household_table(tables, kind):
    _, _, summed, counts = KINDS[kind]
    household, private, company = (tables[kind, holder] for holder in (None, "private", "company"))
    source = tables["fuel", "private"]["source"]
    assert sorted(source.index[source == "registered"]) == REGISTERED
    registered = household.index.get_level_values("kreis_ags5").isin(REGISTERED)
    assert private.index.equals(household.index) and company.index.equals(household.index)

    np.testing.assert_allclose((private + company)[~registered][counts], household[~registered][counts], atol=1e-6)
    np.testing.assert_allclose(private[registered][counts], household[registered][counts], atol=1e-6)
    pd.testing.assert_frame_equal(company[registered], household[registered])
    assert (company["source"] == household["source"]).all()

    assert (company[counts] >= 0).all(axis=None) and (company["total"] > 0).all()
    np.testing.assert_allclose(company[~registered]["total"], company[~registered][summed].sum(axis=1), rtol=1e-12)
    np.testing.assert_allclose(company[~registered][[f"{column}_share" for column in summed]],
                               company[~registered][summed].div(company[~registered]["total"], axis=0), atol=1e-12)


def test_drive_types_of_private_and_company_cars_in_the_region(tables):
    private, company = (tables["fuel", holder].loc[REGION] for holder in ft.HOLDER_MARGINS)

    def percent(table, drive_type):
        return 100 * table[drive_type] / table["total"]

    np.testing.assert_allclose(percent(private, "bev"),
                               [2.394, 1.646, 3.122, 3.452, 2.066, 2.693, 3.208, 3.033], atol=0.001)
    np.testing.assert_allclose(private["total"],
                               [110515, 53347, 57779, 106898, 74780, 54407, 83301, 72933], atol=1)
    np.testing.assert_allclose(percent(company, "bev"),
                               [8.98, 6.09, 12.55, 11.14, 7.47, 9.33, 11.10, 10.70], atol=0.01)
    np.testing.assert_allclose(percent(company, "phev"),
                               [12.73, 10.29, 9.51, 12.30, 14.66, 11.56, 13.47, 13.47], atol=0.01)
    np.testing.assert_allclose(percent(company, "diesel"),
                               [51.83, 58.59, 50.16, 56.51, 52.80, 56.46, 52.20, 51.77], atol=0.01)
    np.testing.assert_allclose(company["total"], [8503, 4158, 5630, 9557, 5967, 4528, 6945, 5963], atol=1)


def test_both_holders_have_the_same_euro_mix_within_a_fuel_group():
    # On the builder's tables before their rounding to three decimals, which alone moves a share by more than 1e-9.
    inputs = builder.read_inputs(Path(DATA_PATH) / "braunschweig")
    private_cars = builder.private_fuel(inputs.kreis_fuel, inputs.kreis_holder, inputs.state_holder_fuel)
    household_cars = builder.household_fuel(inputs.kreis_fuel, inputs.kreis_holder, inputs.state_holder_fuel,
                                            builder.company_shares(inputs.srv_holder, inputs.mid_holder))
    corrected = builder.corrected_euro(inputs.kreis_fuel, inputs.kreis_euro, inputs.state_fuel_euro)
    household, private = (
        builder.household_euro(inputs.kreis_euro, corrected, cars).set_index(["teil", "kreis_ags5"])
        [[*EURO_CLASSES, *EURO6_STAGES]].drop(index=REGISTERED, level="kreis_ags5")
        for cars in (household_cars, private_cars))

    for group in ("petrol", "diesel"):
        # The fuel groups of the table: diesel, and petrol as all minus diesel.
        holders = [table.loc["diesel"] if group == "diesel" else table.loc["all"] - table.loc["diesel"]
                   for table in (private, household - private)]
        mixes = [counts[EURO_CLASSES + EURO6_STAGES].div(counts[EURO_CLASSES].sum(axis=1), axis=0)
                 for counts in holders]
        np.testing.assert_allclose(mixes[0], mixes[1], atol=1e-9, err_msg=group)


@pytest.mark.parametrize("load", [ft.load_kreis_fuel, ft.load_kreis_euro])
def test_a_holder_needs_the_household_tables(load):
    with pytest.raises(ValueError, match="household=True"):
        load(DATA_PATH, holder="private")
    with pytest.raises(ValueError, match="commercial"):
        load(DATA_PATH, household=True, holder="commercial")


@pytest.mark.parametrize("kind, holder", [(kind, holder) for kind in KINDS for holder in ("private", "company")])
def test_a_missing_private_table_raises_and_names_the_builder(tmp_path, kind, holder):
    derived = tmp_path / ft.KBA_SUBDIR
    derived.mkdir(parents=True)
    for name in ft.HOUSEHOLD_MARGIN_TABLES:
        shutil.copy(DERIVED / name, derived)
    with pytest.raises(FileNotFoundError) as error:
        KINDS[kind][0](str(tmp_path), household=True, holder=holder)
    assert "_private.csv" in str(error.value) and BUILDER in str(error.value)


@pytest.mark.parametrize("kind, name, column", [
    ("fuel", ft.PRIVATE_FUEL_TABLE, "bev"),
    ("euro", ft.PRIVATE_EURO_TABLE, "euro4"),
])
def test_more_private_than_household_cars_raise_and_name_district_and_column(tmp_path, kind, name, column):
    derived = tmp_path / ft.KBA_SUBDIR
    derived.mkdir(parents=True)
    for source in (*ft.HOUSEHOLD_MARGIN_TABLES, ft.PRIVATE_FUEL_TABLE, ft.PRIVATE_EURO_TABLE):
        shutil.copy(DERIVED / source, derived)
    table = pd.read_csv(derived / name, dtype=str)
    table.loc[table["kreis_ags5"] == "03102", column] = "999999.000"
    table.to_csv(derived / name, index=False)
    with pytest.raises(ValueError, match=f"03102.*{column}"):
        KINDS[kind][0](str(tmp_path), household=True, holder="company")


SIZE_BUILDER = "scripts/build_mid_segment_by_holder.py"
MID_SEGMENTS = [label for label in ft.SEGMENT_LABELS if label not in ("wohnmobile", "sonstige")]
#: The restricted MiD 2023 raw files; ``EQASIM_MID_SMOKE_DIR`` points to them outside the registry folder.
MID_DIR = Path(os.environ.get("EQASIM_MID_SMOKE_DIR") or Path(DATA_PATH) / "braunschweig" / "popsim" / "mid2023_raw")
MISSING_MID = [name for name in ("MiD2023_Autos.csv", "MiD2023_Haushalte.csv") if not (MID_DIR / name).is_file()]


def _cars(holder, segment, households, weight=1.0, cars_each=1):
    ids = [f"{holder}-{segment}-{number}" for number in range(households)]
    return pd.DataFrame({"hh": np.repeat(ids, cars_each), "weight": weight, "holder": holder, "segment": segment})


def test_size_shares_and_ratios_per_holder_need_supported_households():
    cars = pd.concat([
        _cars("private", "minis", 30, cars_each=2), _cars("private", "suv", 30), _cars("private", "kompaktklasse", 30),
        _cars("company", "suv", 40, weight=2.0),
        # 31 households, but one weight dominates, so fewer than 30 effective ones.
        _cars("company", "kompaktklasse", 30), _cars("company", "kompaktklasse", 1, weight=20.0).assign(hh="heavy"),
        _cars("company", "minis", 5), _cars("other", "minis", 25),
        _cars("private", None, 1, weight=1000.0),
    ], ignore_index=True)

    table = size_builder.segment_by_holder(cars).set_index(["holder", "segment"])

    assert sorted(table.index) == sorted((holder, segment) for holder in ft.HOLDER_MARGINS for segment in MID_SEGMENTS)
    private = table.loc["private"].loc[["minis", "suv", "kompaktklasse"]]
    np.testing.assert_allclose(private["share"], [60 / 120, 30 / 120, 30 / 120])
    np.testing.assert_allclose(private["ratio_to_all"], [0.5 * 280 / 90, 0.25 * 280 / 110, 0.25 * 280 / 80])
    assert private["n_cars"].tolist() == [60, 30, 30] and private["n_households"].tolist() == [30, 30, 30]
    assert private["supported"].all()
    assert table.loc[("company", "suv"), "ratio_to_all"] == pytest.approx((80 / 135) / (110 / 280))
    thin = table.loc[("company", "kompaktklasse")]
    assert not thin["supported"] and thin["ratio_to_all"] == 1 and thin["share"] == pytest.approx(50 / 135)
    # A cell of fewer than 30 households publishes no figure of the survey.
    for segment in ("minis", "utilities"):
        cell = table.loc[("company", segment)]
        assert not cell["supported"] and cell["ratio_to_all"] == 1
        assert cell[["n_cars", "n_households", "n_eff_households", "sum_w", "share"]].isna().all()


def test_the_committed_sizes_of_private_and_company_cars():
    table = ft.load_segment_by_holder(DATA_PATH)
    unsupported = table[~table["supported"]]
    # Fewer than 30 effective households (24.2 and 17.0): ratio 1, although each cell has more than 30 households.
    assert len(table) == 24
    assert sorted(zip(unsupported["holder"], unsupported["segment"])) == [("company", "gelaendewagen"),
                                                                          ("company", "mini_vans")]
    assert (unsupported["ratio_to_all"] == 1).all()
    private, company = (table[table["holder"] == holder].set_index("segment") for holder in ("private", "company"))
    among_all = private["share"] / private["ratio_to_all"]
    np.testing.assert_allclose(0.914 * private["share"] + 0.086 * company["share"].reindex(private.index),
                               among_all, atol=0.002)


def test_a_holder_reweights_the_segment_shares_of_the_sampler(caplog):
    registered = ft.load_segment_powertrain(DATA_PATH).set_index("segment")
    with caplog.at_level(logging.INFO, logger=ft.__name__):
        company = ft.load_segment_powertrain(DATA_PATH, holder="company").set_index("segment")

    assert company["segment_share"].sum() == pytest.approx(1.0)
    factor = company["segment_share"] / registered["segment_share"]
    ratios = ft.load_segment_by_holder(DATA_PATH).set_index(["holder", "segment"])["ratio_to_all"]
    # A segment without a size ratio only takes part in the renormalisation.
    assert factor["suv"] / factor["wohnmobile"] == pytest.approx(ratios["company", "suv"])
    for segment in ("sonstige", "gelaendewagen", "mini_vans"):
        assert factor[segment] == pytest.approx(factor["wohnmobile"]), segment
    pd.testing.assert_frame_equal(company.drop(columns="segment_share"), registered.drop(columns="segment_share"))
    # Primary against fallback: 10 of the 14 segments of the sampler have a ratio from MiD, 4 keep ratio 1.
    assert "10/14" in caplog.text and "fallback ratio 1 for 4 " in caplog.text
    assert all(segment in caplog.text for segment in ("gelaendewagen", "mini_vans", "wohnmobile", "sonstige"))


def test_a_missing_size_table_raises_and_names_the_builder(tmp_path):
    derived = tmp_path / ft.KBA_SUBDIR
    derived.mkdir(parents=True)
    shutil.copy(DERIVED / "kba_segment_powertrain.csv", derived)
    with pytest.raises(FileNotFoundError, match=SIZE_BUILDER):
        ft.load_segment_powertrain(str(tmp_path), holder="private")
    with pytest.raises(ValueError, match="commercial"):
        ft.load_segment_powertrain(str(tmp_path), holder="commercial")


@pytest.mark.skipif(bool(MISSING_MID), reason=f"needs the MiD 2023 raw survey, missing: {MISSING_MID}")
def test_the_builder_on_mid_gives_the_committed_sizes(tmp_path):
    path = size_builder.build(MID_DIR, tmp_path)

    header = json.loads(path.read_text(encoding="utf-8").splitlines()[0].removeprefix("# "))
    assert (header["cars_with_holder"], header["cars_without_segment"]) == (94217, 360)
    table = pd.read_csv(path, comment="#")
    ratios = table.pivot(index="segment", columns="holder", values="ratio_to_all")
    pinned = pd.DataFrame({
        "company": [1.0, 1.09, 0.29, 0.76, 1.0, 0.45, 1.67, 2.26, 1.92, 0.84, 1.95, 1.28],
        "private": [0.97, 0.99, 1.07, 1.02, 1.07, 1.05, 0.94, 0.88, 0.91, 1.02, 0.91, 0.97],
    }, index=["gelaendewagen", "grossraum_vans", "kleinwagen", "kompaktklasse", "mini_vans", "minis", "mittelklasse",
              "obere_mittelklasse", "oberklasse", "sportwagen", "suv", "utilities"])
    np.testing.assert_allclose(ratios.loc[pinned.index, ["company", "private"]], pinned, atol=0.01)
    pd.testing.assert_frame_equal(table, ft.load_segment_by_holder(DATA_PATH), check_dtype=False)
