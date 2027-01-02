"""Pin tests for the committed SrV trip-class tables (persons by number of
trips on the mittlerer Werktag, without the business trips between two stays at work, ADR-0316). The table
tests read ONLY the committed CSVs."""
from pathlib import Path

import pandas as pd
import pytest

from scripts.extract_srv_trip_classes_kreis import leave_out_business_between_work

SRV = (Path(__file__).resolve().parents[1] / "eqasim-data" / "data"
       / "braunschweig" / "srv")
CLS = ["trips_0", "trips_1_2", "trips_3_4", "trips_5plus"]
SRV_KREISE = {"03101", "03102", "03151", "03153", "03154", "03157", "03158"}


@pytest.fixture(scope="module")
def by_kreis() -> pd.DataFrame:
    return pd.read_csv(SRV / "srv2023_trip_classes_by_kreis.csv",
                       comment="#", dtype={"code": str})


@pytest.fixture(scope="module")
def by_age() -> pd.DataFrame:
    return pd.read_csv(SRV / "srv2023_trip_classes_by_age.csv", comment="#")


def test_kreis_structure(by_kreis):
    kreis = by_kreis[by_kreis["level"] == "kreis"]
    assert set(kreis["code"]) == SRV_KREISE
    assert ((by_kreis[CLS].sum(axis=1) - 1.0).abs() < 0.005).all()
    assert by_kreis["share_trips_invalid"].between(0, 0.2).all()


def test_kreis_pins(by_kreis):
    k = by_kreis[by_kreis["level"] == "kreis"].set_index("code")
    # Braunschweig: most high-mobility persons; Salzgitter: most immobile.
    assert k.loc["03101", "trips_0"] == pytest.approx(0.0997, abs=0.0005)
    assert k.loc["03101", "trips_5plus"] == pytest.approx(0.2418, abs=0.0005)
    assert k.loc["03102", "trips_0"] == pytest.approx(0.1199, abs=0.0005)
    t = by_kreis[by_kreis["level"] == "total"].iloc[0]
    assert t["trips_1_2"] == pytest.approx(0.3429, abs=0.0005)


def test_age_structure_and_pins(by_age):
    assert by_age["age_lo"].tolist() == [0, 18, 30, 50, 65, 75]
    assert ((by_age[CLS].sum(axis=1) - 1.0).abs() < 0.005).all()
    a = by_age.set_index("age_lo")
    # mobility falls sharply in old age; children rarely have 5+ trips.
    assert a.loc[75, "trips_0"] == pytest.approx(0.2397, abs=0.0005)
    assert a.loc[0, "trips_5plus"] == pytest.approx(0.1191, abs=0.0002)
    assert int(a.loc[0, "n_unweighted"]) == 3070


def test_business_trips_between_two_stays_at_work_do_not_count():
    persons = pd.DataFrame({"HHNR": [1, 1, 2, 3], "PNR": [1, 2, 1, 1], "trips": [5, 2, 3, -7]})
    trips = pd.DataFrame(
        # person 1/1: home-work-customer-customer-work-home; 1/2 and 2/1 business trips from and to home; 3/1 no count
        [(1, 1, 19, 1), (1, 1, 1, 2), (1, 1, 2, 2), (1, 1, 2, 1), (1, 1, 1, 19), (1, 2, 19, 2), (1, 2, 2, 19),
         (2, 1, 19, 1), (2, 1, 1, 1), (2, 1, 1, 19), (3, 1, 1, 2)], columns=["HHNR", "PNR", "E_START_ZWECK", "V_ZWECK"])
    assert leave_out_business_between_work(persons, trips)["trips"].tolist() == [2, 2, 3, -7]
    with pytest.raises(ValueError, match="same day"):
        leave_out_business_between_work(persons.assign(trips=[3, 2, 3, -7]), trips)
