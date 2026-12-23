"""Private cars per census household: builder functions and the committed table.

The builder reads three local files (census 2022, KBA FZ 27.5, restricted MiD 2023
household file). The functions are tested on small fixtures; the committed table is
checked against committed data and pinned values, so no raw file is needed here.
"""
import sys
from pathlib import Path

import openpyxl
import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from scripts.build_private_cars_per_household import (  # noqa: E402
    census_households, census_municipality_counts, district_private_cars,
    private_cars_per_household, state_private_cars, survey_cars_per_household)

KBA = REPO / "eqasim-data" / "data" / "braunschweig" / "kba" / "derived"
DISTRICTS = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]

CENSUS_HEADER = "1_variable_attribute_code;2_variable_attribute_code;3_variable_attribute_code;value"


def test_census_households_counts_published_total_rows_only(tmp_path):
    # Two municipalities of 03101 (one with an extra size row, one with an extra type
    # row, both partly suppressed) and one municipality of 03102 with "-" (none).
    path = tmp_path / "census.csv"
    path.write_text("\n".join([
        CENSUS_HEADER,
        "031010001001;;;10",
        "031010001001;PERSON03;;4",
        "031010001002;;;20",
        "031010001002;;HSH-MEHR;6",
        "031020002001;;;-",
    ]) + "\n", encoding="utf-8-sig")

    result = census_households(path)

    assert result.to_dict() == {"03101": 30, "03102": 0}


@pytest.mark.parametrize("weight_1,weight_2,weight_3,weight_99", [
    ("1", "5", "0.5", "100"),
    ("1", "5", "0,5", "100"),  # decimal comma, as the file description says
])
def test_survey_mean_is_weighted_and_drops_no_answer(tmp_path, weight_1, weight_2, weight_3, weight_99):
    path = tmp_path / "haushalte.csv"
    path.write_text("\n".join([
        "BLAND,H_ANZAUTO,H_HOCH",
        f'3,1,"{weight_1}"',
        f'3,3,"{weight_2}"',
        f'3,0,"{weight_3}"',
        f'3,99,"{weight_99}"',
        '1,3,"50"',  # other state
    ]) + "\n", encoding="latin-1")

    mean, households = survey_cars_per_household(path)

    assert mean == pytest.approx((1 * 1 + 3 * 5 + 0 * 0.5) / 6.5)
    assert households == 3


def test_private_cars_per_household_hand_numbers():
    private = pd.Series({"03101": 100.0, "03102": 50.0})
    # 03999 is a Lower Saxony district outside the table: it counts in the state total.
    # 04011 belongs to another state and must not.
    households = pd.Series({"03101": 50, "03102": 25, "03999": 25, "04011": 1000})

    table = private_cars_per_household(private, households, state_private=240.0, survey_mean=2.0)

    assert list(table.columns) == ["ars5", "private_cars", "households",
                                   "private_cars_per_household", "conversion_factor",
                                   "cars_per_household"]
    assert table.ars5.tolist() == ["03101", "03102", "03NDS"]
    assert table.private_cars.tolist() == [100.0, 50.0, 240.0]
    assert table.households.tolist() == [50, 25, 100]
    assert table.conversion_factor.tolist() == pytest.approx([1.2] * 3)  # 240 / 100 / 2
    assert table.private_cars_per_household.tolist() == pytest.approx([2.0, 2.0, 2.4])
    assert table.cars_per_household.tolist() == pytest.approx([2.0 / 1.2, 2.0 / 1.2, 2.0])


def test_district_without_households_raises():
    with pytest.raises(ValueError, match="03102"):
        private_cars_per_household(pd.Series({"03101": 1.0, "03102": 1.0}),
                                   pd.Series({"03101": 5}), state_private=10.0, survey_mean=1.0)


def test_municipality_count_per_district_must_equal_the_census(tmp_path):
    census = tmp_path / "census.csv"
    census.write_text("\n".join([
        CENSUS_HEADER,
        "031010001001;;;10",
        "031010001001;PERSON03;;4",  # size row: not a municipality of its own
        "031510001001;;;5",
        "031510002002;;;6",
    ]) + "\n", encoding="utf-8-sig")
    assert census_municipality_counts(census).to_dict() == {"03101": 1, "03151": 2}
    kba = tmp_path / "kba.csv"
    rows = ["kreis_ags5,private_total", "03101,100", "03151,50", "03151,60"]
    kba.write_text("\n".join(rows) + "\n", encoding="utf-8")
    counts = census_municipality_counts(census)
    assert district_private_cars(kba, counts).to_dict() == {"03101": 100.0, "03151": 110.0}
    # a municipality missing in the KBA edition lowers the sum of its district: raise, name both counts
    kba.write_text("\n".join(rows[:-1]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"03151 has 1 municipalities, the census has 2"):
        district_private_cars(kba, counts)


def test_district_without_private_total_raises(tmp_path):
    kba = tmp_path / "kba.csv"
    kba.write_text("kreis_ags5,private_total\n03101,100\n03101,\n", encoding="utf-8")
    with pytest.raises(ValueError, match="private_total"):
        district_private_cars(kba)


def _workbook(path: Path, rows: list) -> Path:
    """Sheet FZ 27.5 with eight header rows; columns B state, C holder, K total."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "FZ 27.5"
    for _ in range(8):
        sheet.append([None] * 11)
    for state, holder, total in rows:
        sheet.append([None, state, holder, *([None] * 7), total])
    book.save(path)
    return path


def test_state_private_cars_picks_the_private_row_of_the_state(tmp_path):
    path = _workbook(tmp_path / "fz27.xlsx", [
        ("Bayern", "Private Halter", 999),
        ("Niedersachsen", "Gewerbliche Halter", 111),  # commercial row of the state
        (None, "Private Halter", 42),                   # continues Niedersachsen
        ("Sachsen", "Private Halter", 777),
    ])
    assert state_private_cars(path) == 42


@pytest.mark.parametrize("rows", [
    [("Bayern", "Private Halter", 999)],                                           # no match
    [("Niedersachsen", "Gewerbliche Halter", 111)],                               # no private row
    [("Niedersachsen", "Private Halter", 5), (None, "Private Halter", 6)],        # two matches
    [("Niedersachsen", "Private Halter", None)],                                  # no total
])
def test_state_private_cars_raises_unless_exactly_one_positive_private_row(tmp_path, rows):
    with pytest.raises(ValueError, match="Niedersachsen"):
        state_private_cars(_workbook(tmp_path / "fz27.xlsx", rows))


@pytest.fixture(scope="module")
def committed():
    return pd.read_csv(KBA / "kba_private_cars_per_household.csv", comment="#", dtype={"ars5": str})


def test_committed_table_pins(committed):
    assert committed.ars5.tolist() == DISTRICTS + ["03NDS"]
    assert committed.households.tolist() == [
        136603, 50273, 63678, 77727, 67942, 43835, 61525, 56645, 3812694]
    assert committed.loc[committed.ars5 == "03NDS", "private_cars"].item() == 4475896
    assert committed.conversion_factor.tolist() == pytest.approx([0.979365] * 9, abs=1e-6)
    assert committed.cars_per_household.tolist() == pytest.approx(
        [0.8261, 1.0835, 0.9265, 1.4043, 1.1238, 1.2673, 1.3825, 1.3147, 1.1987], abs=1e-4)


def test_committed_private_cars_equal_municipality_sums(committed):
    municipalities = pd.read_csv(KBA / "kba_gemeinde_private_bev.csv", dtype={"kreis_ags5": str})
    sums = municipalities.groupby("kreis_ags5").private_total.sum()
    table = committed.set_index("ars5")
    assert table.loc[DISTRICTS, "private_cars"].tolist() == sums.loc[DISTRICTS].tolist()
    # The ratio columns follow from the three inputs of each row.
    ratio = table.private_cars / table.households
    assert table.private_cars_per_household.tolist() == pytest.approx(ratio.tolist(), abs=1e-6)
    assert table.cars_per_household.tolist() == pytest.approx(
        (table.private_cars_per_household / table.conversion_factor).tolist(), abs=1e-5)
