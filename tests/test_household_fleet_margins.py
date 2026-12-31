"""Drive type and Euro class margins of household cars (scripts/build_household_fleet_margins.py).

The percentages and counts pinned here are own calculations from the committed KBA and survey
tables, made before the builder existed. They guard the accounting; they validate nothing.
"""

import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba.fleet_tables import ZGB_KREISE_AGS5
from scripts import build_household_fleet_margins as builder

DATA = Path(__file__).resolve().parents[1] / "eqasim-data/data/braunschweig"
DERIVED = DATA / "kba/derived"

DRIVE_TYPES = ["petrol", "diesel", "gas", "bev", "phev", "hybrid", "other"]
EURO_CLASSES = ["euro1", "euro2", "euro3", "euro4", "euro5", "euro6", "other"]
EURO6_STAGES = ["euro6ab", "euro6dtemp", "euro6d"]
#: The disjoint Euro classes, in the order of the pins below.
DISJOINT_CLASSES = ["euro1", "euro2", "euro3", "euro4", "euro5", *EURO6_STAGES, "other"]


def _read(folder, name):
    return pd.read_csv(folder / name, dtype={"kreis_ags5": str}, keep_default_na=False)


@pytest.fixture(scope="module")
def fuel():
    return _read(DERIVED, "kba_kreis_fuel_household.csv").set_index("kreis_ags5")


@pytest.fixture(scope="module")
def euro():
    """Household cars per Euro class, by district and by group (petrol = all - diesel)."""
    table = _read(DERIVED, "kba_kreis_euro_household.csv").set_index(["teil", "kreis_ags5"])
    return {"diesel": table.loc["diesel", DISJOINT_CLASSES],
            "petrol": table.loc["all", DISJOINT_CLASSES] - table.loc["diesel", DISJOINT_CLASSES],
            "source": table["source"]}


@pytest.fixture(scope="module")
def inputs():
    return builder.read_inputs(DATA)


# --------------------------------------------------------------------------- #
# Input checks
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name, edit, message", [
    ("kba_state_fuel_euro.csv",
     lambda table: table[(table["state_ags2"] != "03") | (table["fuel"] != "petrol")], "'03', 'petrol'"),
    ("kba_state_holder_fuel.csv",
     lambda table: table[(table["state_ags2"] != "03") | (table["holder"] != "private")], "'03', 'private'"),
    ("kba_kreis_holder.csv",
     lambda table: table.assign(private_bev=table["private_bev"].mask(table["kreis_ags5"] == "03102")),
     "private_bev.*03102"),
], ids=["missing_fuel_row", "missing_holder_row", "hidden_count"])
def test_incomplete_inputs_raise_and_name_file_and_gap(tmp_path, name, edit, message):
    folder = tmp_path / "kba/derived"
    folder.mkdir(parents=True)
    for source in ("kba_kreis_fuel.csv", "kba_kreis_euro.csv", "kba_kreis_holder.csv", "kba_state_holder_fuel.csv",
                   "kba_state_fuel_euro.csv", "srv2023_holder.json", "mid2023_holder.csv"):
        shutil.copy(DERIVED / source, folder / source)
    edit(pd.read_csv(folder / name, dtype=str)).to_csv(folder / name, index=False)
    with pytest.raises(ValueError, match=f"{name}.*{message}"):
        builder.read_inputs(tmp_path)


# --------------------------------------------------------------------------- #
# The split of a district's registered cars into private and commercial cars
# --------------------------------------------------------------------------- #
def test_split_by_holder_meets_both_margins_and_keeps_the_odds_ratio():
    registered = np.array([60.0, 40.0])
    private = builder.split_by_holder(registered, 70.0, np.array([[3.0, 1.0], [1.0, 1.0]]), {})
    commercial = registered - private
    assert private.sum() == pytest.approx(70.0, rel=1e-9)
    assert (private > 0).all() and (commercial > 0).all()
    assert (private[0] / commercial[0]) / (private[1] / commercial[1]) == pytest.approx(3.0, rel=1e-6)


def test_split_by_holder_returns_known_cells_exactly_and_leaves_empty_drive_types_empty():
    registered = np.array([60.0, 40.0, 0.0, 20.0])
    seed = np.array([[3.0, 1.0], [1.0, 1.0], [5.0, 1.0], [1.0, 2.0]])
    private = builder.split_by_holder(registered, 80.0, seed, {3: 7.1})
    assert private[3] == 7.1
    assert private[2] == 0.0
    assert private.sum() == pytest.approx(80.0, rel=1e-9)
    # The known cell leaves the other two with their own odds ratio.
    odds = private[:2] / (registered[:2] - private[:2])
    assert odds[0] / odds[1] == pytest.approx(3.0, rel=1e-6)


@pytest.mark.parametrize("private_total, seed, fixed", [
    (101.0, [[3.0, 1.0], [1.0, 1.0]], {}),            # more private than registered cars
    (70.0, [[3.0, 1.0], [1.0, 1.0]], {1: 41.0}),      # known cell above its drive type
    (70.0, [[3.0, 1.0], [1.0, 1.0]], {1: 5.0}),       # 65 private cars left for 60 registered
    (70.0, [[1.0, 0.0], [1.0, 0.0]], {}),             # the seed has no commercial car at all
    (70.0, [[0.0, 0.0], [1.0, 1.0]], {}),             # a drive type with cars, but no seed
])
def test_split_by_holder_raises_when_the_margins_cannot_hold(private_total, seed, fixed):
    with pytest.raises(ValueError):
        builder.split_by_holder(np.array([60.0, 40.0]), private_total, np.array(seed), fixed)


# --------------------------------------------------------------------------- #
# Drive type table
# --------------------------------------------------------------------------- #
def test_company_shares_take_a_missing_drive_type_from_the_other_survey(inputs):
    shares = builder.company_shares(inputs.srv_holder, inputs.mid_holder)
    assert set(shares) == {"srv", "mid"}
    assert list(shares["srv"].index) == DRIVE_TYPES and list(shares["mid"].index) == DRIVE_TYPES
    # Figures of the two committed holder files. MiD counts every car that is not private.
    assert shares["srv"]["bev"] == pytest.approx(0.2239228, abs=1e-7)
    assert shares["mid"]["bev"] == pytest.approx(1 - 0.7185622, abs=1e-7)
    assert shares["srv"]["other"] == shares["mid"]["other"] == pytest.approx(1 - 0.8913486, abs=1e-7)
    assert shares["mid"]["gas"] == shares["srv"]["gas"] == pytest.approx(0.0461445, abs=1e-7)


@pytest.mark.parametrize("district, household_cars, percent", [
    ("03101", 119018, [62.941, 28.191, 0.823, 2.865, 1.742, 3.422]),
    ("03102", 57505, [60.552, 32.257, 0.993, 1.967, 1.426, 2.796]),
    ("03103", 63409, [58.811, 31.771, 0.838, 3.959, 1.677, 2.927]),
    ("03151", 116455, [55.558, 35.309, 0.686, 4.083, 1.935, 2.413]),
    ("03153", 80747, [61.338, 29.708, 0.781, 2.465, 2.075, 3.612]),
    ("03154", 58935, [58.865, 33.033, 0.827, 3.203, 1.702, 2.358]),
    ("03157", 90246, [60.101, 30.584, 0.997, 3.815, 1.986, 2.494]),
    ("03158", 78896, [60.757, 29.794, 0.916, 3.613, 1.950, 2.951]),
])
def test_drive_type_mix_of_the_region(fuel, district, household_cars, percent):
    row = fuel.loc[district]
    assert row["total"] == pytest.approx(household_cars, abs=1)
    order = ["petrol", "diesel", "gas", "bev", "phev", "hybrid"]
    np.testing.assert_allclose(100 * row[order].astype(float) / row["total"], percent, atol=0.01)


@pytest.mark.parametrize("district, bev_percent", [("03241", 3.278), ("02000", 2.777)])
def test_districts_outside_the_region_use_the_national_company_share(fuel, district, bev_percent):
    assert 100 * fuel.loc[district, "bev_share"] == pytest.approx(bev_percent, abs=0.01)


def test_every_district_is_labelled_with_the_source_of_its_drive_types(fuel):
    assert fuel["source"].value_counts().to_dict() == {
        "published_electric": 379, "ipf": 17, "registered": 6, "postcode_and_pooled_split": 1}
    assert fuel.loc["03103", "source"] == "postcode_and_pooled_split"
    fallback = fuel[fuel["source"] == "registered"]
    assert sorted(fallback.index) == ["03241001", "03357", "05334002", "07211", "07235", "10041100"]
    registered = _read(DERIVED, "kba_kreis_fuel.csv").set_index("kreis_ags5").loc[fallback.index]
    pd.testing.assert_frame_equal(fallback[registered.columns], registered, check_exact=False,
                                  rtol=0, atol=1e-10)


def test_private_cars_inside_the_table_equal_the_published_register(fuel, inputs):
    """Taking the company share off again gives the register's private cars in all 397 districts.

    Catches a mixed-up survey, a lost district total and a wrong row order without pins.
    """
    shares = builder.company_shares(inputs.srv_holder, inputs.mid_holder)
    surveyed = fuel.index.isin(set(ZGB_KREISE_AGS5) - {"03103"})
    private = fuel[DRIVE_TYPES] * np.where(surveyed[:, None], 1 - shares["srv"], 1 - shares["mid"])
    register = inputs.kreis_holder.set_index("kreis_ags5")
    private = private[fuel["source"] != "registered"]
    register = register.loc[private.index]
    assert len(private) == 397
    np.testing.assert_allclose(private.sum(axis=1), register["private_total"], rtol=1e-6)
    published = fuel.loc[private.index, "source"].isin(["published_electric", "postcode_and_pooled_split"])
    for drive in ("bev", "phev"):
        np.testing.assert_allclose(
            private.loc[published, drive] / register.loc[published, "private_total"],
            register.loc[published, f"private_{drive}"] / register.loc[published, f"private_{drive}_base"],
            rtol=1e-4)


@pytest.mark.parametrize("district, changed, message", [
    ("03102", {"private_bev": 5000.0}, "District 03102"),    # above the city's registered electric cars
    ("03103", {"private_phev": 9000.0}, "03103 phev"),       # Wolfsburg's published figures count too
    # 113,500 private of 112,476 registered cars, inside the 2 % check of the usable total.
    ("03151", {"private_total": 113500.0, "commercial_total": 0.0}, "District 03151"),
    # The pooled mix on 123,000 private cars exceeds the registered diesel cars by thousands.
    ("03103", {"private_total": 123000.0, "commercial_total": 0.0, "private_bev_base": 123000.0,
               "private_phev_base": 123000.0}, "District 03103.*pooled"),
    # A district of the region must not fall back to its registered cars: 54,407 private of 57,636
    # registered cars and no commercial ones, then a district without a row in the holder table.
    ("03154", {"commercial_total": 0.0}, "03154.*registered total"),
    ("03102", None, r"03102.*kba_kreis_holder\.csv"),
    # Hannover city never has a holder row; it is one of only nine districts here, above 5 %.
    ("03241001", None, "1 of 9 districts"),
])
def test_unusable_private_figures_raise_and_name_the_district(inputs, district, changed, message):
    tested = inputs.kreis_fuel[inputs.kreis_fuel["kreis_ags5"].isin({*ZGB_KREISE_AGS5, district})]
    holder = inputs.kreis_holder.copy()
    if changed is None:
        holder = holder[holder["kreis_ags5"] != district]
    else:
        holder.loc[holder["kreis_ags5"] == district, list(changed)] = list(changed.values())
    with pytest.raises(ValueError, match=message):
        builder.household_fuel(tested, holder, inputs.state_holder_fuel,
                               builder.company_shares(inputs.srv_holder, inputs.mid_holder))


# --------------------------------------------------------------------------- #
# Euro class table
# --------------------------------------------------------------------------- #
POOLED_PETROL = [0.967, 4.286, 3.121, 23.449, 20.489, 20.631, 11.031, 13.426, 2.601]
POOLED_DIESEL = [0.336, 2.627, 6.380, 11.529, 31.147, 27.018, 9.961, 9.945, 1.056]


@pytest.mark.parametrize("group, district, percent", [
    ("petrol", "03101", POOLED_PETROL),
    ("petrol", "03103", POOLED_PETROL),
    ("petrol", "03102", [1.056, 4.108, 3.631, 27.200, 20.103, 19.758, 10.064, 11.899, 2.180]),
    ("petrol", "03154", [1.148, 4.402, 2.782, 21.743, 20.178, 20.706, 11.845, 14.574, 2.624]),
    ("diesel", "03101", POOLED_DIESEL),
    ("diesel", "03103", POOLED_DIESEL),
    ("diesel", "03158", [0.397, 2.674, 6.301, 10.772, 32.217, 27.506, 9.805, 9.155, 1.173]),
])
def test_euro_class_mix_of_the_region(euro, group, district, percent):
    row = euro[group].loc[district]
    np.testing.assert_allclose(100 * row / row.sum(), percent, atol=0.01)


def test_only_the_two_company_fleet_cities_take_the_pooled_classes(euro):
    for teil in ("all", "diesel"):
        source = euro["source"].loc[teil]
        pooled = source[source == "pooled_six_districts"]
        assert sorted(pooled.index) == ["03101", "03103"]
        assert set(source.drop(pooled.index)) == {"own_district"}


def test_corrected_classes_of_lower_saxony_close_against_the_state_table(inputs):
    """Within 0.1 points per class: neither electric cars nor Euro 6e are booked wrongly."""
    corrected = builder.corrected_euro(inputs.kreis_fuel, inputs.kreis_euro, inputs.state_fuel_euro)
    districts = corrected.index.get_level_values("kreis_ags5")
    # Hannover city is a second row inside Region Hannover, so eight-digit codes stay out.
    lower_saxony = corrected[districts.str.startswith("03") & (districts.str.len() == 5)]
    state = inputs.state_fuel_euro
    state = state[state["state_ags2"] == "03"].set_index("fuel")
    for group, fuels in {"petrol": ["petrol", "gas", "other"], "diesel": ["diesel"]}.items():
        published = state.loc[fuels].sum(numeric_only=True)
        published["euro6ab"] = published["euro6"] - published[["euro6dtemp", "euro6d", "euro6e"]].sum()
        published["euro6d"] += published["euro6e"]
        summed = lower_saxony.xs(group, level="group")[DISJOINT_CLASSES].sum()
        assert summed.sum() == pytest.approx(published["total"], rel=1e-3)
        np.testing.assert_allclose(100 * summed / summed.sum(),
                                   100 * published[DISJOINT_CLASSES].astype(float) / published["total"],
                                   atol=0.1)


def test_corrected_classes_never_go_below_zero(caplog):
    """One invented district in which both floors and the cap of the Euro 6e move act.

    Its 40 hybrids take 20 cars out of Euro 5, 8 out of 6a to 6c, 4 out of 6d-temp and 8 out of 6d.
    Petrol group: Euro 5 is 30 - 15 - 20 = -5, so 0. 6d is 36 - 8 - 8 = 20 and wants 20 * 15/10 = 30
    Euro 6e cars, but 6a to 6c holds only 35 - 12 - 8 = 15. Diesel: 8 * 5/10 = 4 cars move, and the
    51 cars with a class exceed the 50 registered ones.
    """
    fuel = pd.DataFrame([dict(kreis_ags5="99001", petrol=80.0, diesel=50.0, gas=15.0, bev=5.0, phev=10.0,
                              hybrid=30.0, other=5.0)])
    none = dict(euro1=0.0, euro2=0.0, euro3=0.0)
    district = pd.DataFrame([
        dict(none, kreis_ags5="99001", teil="all", euro4=50.0, euro5=30.0, euro6ab=35.0, euro6dtemp=20.0, euro6d=36.0),
        dict(none, kreis_ags5="99001", teil="diesel", euro4=10.0, euro5=15.0, euro6ab=12.0, euro6dtemp=6.0,
             euro6d=8.0)])
    empty = dict(none, state_ags2="99", euro4=0.0, euro5=0.0, euro6=0.0, euro6dtemp=0.0, euro6d=0.0, euro6e=0.0,
                 total=100.0)
    state = pd.DataFrame([
        dict(empty, fuel="petrol", euro6d=8.0, euro6e=10.0), dict(empty, fuel="gas", euro6d=2.0, euro6e=5.0),
        dict(empty, fuel="other"), dict(empty, fuel="diesel", euro6d=10.0, euro6e=5.0),
        dict(empty, fuel="hybrid_total", euro5=50.0, euro6=50.0, euro6dtemp=10.0, euro6d=20.0, euro6e=5.0)])
    corrected = builder.corrected_euro(fuel, district, state)[DISJOINT_CLASSES]
    assert corrected.loc[("99001", "petrol")].tolist() == pytest.approx([0, 0, 0, 40, 0, 0, 10, 35, 15])
    assert corrected.loc[("99001", "diesel")].tolist() == pytest.approx([0, 0, 0, 10, 15, 8, 6, 12, 0])
    # Each floor reports itself; neither adds cars silently.
    assert [record.levelname for record in caplog.records].count("WARNING") == 2


def test_at_most_three_percent_of_the_petrol_group_have_no_euro_class(euro):
    region = euro["petrol"].loc[list(ZGB_KREISE_AGS5)]
    assert (region["other"] / region.sum(axis=1)).max() <= 0.03


# --------------------------------------------------------------------------- #
# Both files
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("name, key, classes", [
    ("kba_kreis_fuel", ["kreis_ags5"], DRIVE_TYPES),
    ("kba_kreis_euro", ["kreis_ags5", "teil"], EURO_CLASSES),
])
def test_tables_have_the_schema_of_their_registered_counterpart(name, key, classes):
    registered = _read(DERIVED, f"{name}.csv")
    household = _read(DERIVED, f"{name}_household.csv")
    assert list(household.columns) == [*registered.columns, "source"]
    text = [*key, "kreis_name", "stichtag"]
    pd.testing.assert_frame_equal(household[text], registered[text])
    numbers = household.drop(columns=[*text, "source"]).astype(float)
    assert np.isfinite(numbers).all(axis=None) and (numbers >= 0).all(axis=None)
    np.testing.assert_allclose(numbers[classes].sum(axis=1), numbers["total"], atol=0.005)
    shares = numbers[[f"{label}_share" for label in classes]]
    np.testing.assert_allclose(shares.sum(axis=1), 1, atol=1e-8)
    np.testing.assert_allclose(shares, numbers[classes].div(numbers["total"], axis=0), atol=1e-6)


def test_euro_table_covers_exactly_the_combustion_cars_of_the_drive_type_table(fuel):
    table = _read(DERIVED, "kba_kreis_euro_household.csv")
    np.testing.assert_allclose(table[EURO6_STAGES].sum(axis=1), table["euro6"], atol=0.005)
    totals = table.pivot(index="kreis_ags5", columns="teil", values="total").loc[fuel.index]
    np.testing.assert_allclose(totals["diesel"], fuel["diesel"], atol=0.005)
    np.testing.assert_allclose(totals["all"], fuel[["petrol", "diesel", "gas", "other"]].sum(axis=1), atol=0.01)


def test_a_rebuild_reproduces_the_committed_tables(tmp_path, caplog):
    assert builder.main(["--data", str(DATA), "--out-dir", str(tmp_path)]) == 0
    # The pooled estimate gives Wolfsburg more private than registered cars in two cells; it stays
    # in the table, but never silently.
    warnings = [record.getMessage() for record in caplog.records if record.levelname == "WARNING"]
    assert len([text for text in warnings if "03103 gas" in text and "03103 other" in text]) == 1
    # The two reasons to keep the registered cars are reported apart.
    no_holder_row, unusable_total = ["03241001", "05334002", "07235", "10041100"], ["03357", "07211"]
    for districts, others in ((no_holder_row, unusable_total), (unusable_total, no_holder_row)):
        assert len([text for text in warnings if all(code in text for code in districts)
                    and not any(code in text for code in others)]) == 1
    for name in ("kba_kreis_fuel_household.csv", "kba_kreis_euro_household.csv",
                 "kba_kreis_fuel_private.csv", "kba_kreis_euro_private.csv"):
        rebuilt, committed = _read(tmp_path, name), _read(DERIVED, name)
        assert list(rebuilt.columns) == list(committed.columns)
        text = [column for column in ("kreis_ags5", "kreis_name", "stichtag", "teil", "source")
                if column in committed]
        pd.testing.assert_frame_equal(rebuilt[text], committed[text])
        # Relative tolerance because the tests also run on other platforms.
        np.testing.assert_allclose(rebuilt.drop(columns=text).astype(float),
                                   committed.drop(columns=text).astype(float), rtol=1e-6)
