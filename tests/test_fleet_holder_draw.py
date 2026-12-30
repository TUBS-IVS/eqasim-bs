"""The draw of the fleet with the tables of one holder of household cars (#910): drive types and Euro classes per district and
the size shares of the private or of the company cars.

The expected values come from the committed tables. A company car table is the household table minus the private one.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.synthesis.vehicles import fleet_sampling_de as fs
from tests.fleet_frames import make_fleet_cars

REPO = Path(__file__).resolve().parents[1]
DATA_PATH = str(REPO / "eqasim-data" / "data")
DERIVED = Path(DATA_PATH) / ft.KBA_SUBDIR
DRIVE_TYPES = ["petrol", "diesel", "gas", "bev", "phev", "hybrid", "other"]
EURO_CLASSES = ["euro1", "euro2", "euro3", "euro4", "euro5", "euro6", "other"]
EURO6_PARTS = ["euro6ab", "euro6dtemp", "euro6d"]
CITIES = ("03101", "03102", "03103")  # Braunschweig, Salzgitter, Wolfsburg
#: The settings of the production runs that the sampler is built with, and those of the draw only.
BUILT_WITH = {"household_margins": True, "euro_by_registration_year": True}
DRAWN_WITH = {"powertrain_first": True, "max_ratio_to_registered": 5.0}


def _table(name, derived=DERIVED):
    return pd.read_csv(derived / name, comment="#", dtype={"kreis_ags5": str})


def _of_holder(holder, kind, index, columns, derived=DERIVED):
    private = _table(f"kba_kreis_{kind}_private.csv", derived).set_index(index)[columns]
    if holder == "private":
        return private
    return _table(f"kba_kreis_{kind}_household.csv", derived).set_index(index)[columns] - private


@pytest.fixture(scope="module")
def draws():
    """One sampler and one draw of 6,000 cars in each of the three cities per holder, and the tables that were opened.

    Takes some seconds. The size is that of the check of the plug-in share below, and only a real draw shows what is read.
    """
    opened, open_file = set(), open

    def spy(file, *args, **kwargs):
        opened.add(Path(str(file)).name)
        return open_file(file, *args, **kwargs)

    out = {}
    cars = make_fleet_cars(6000, kreise=CITIES)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("builtins.open", spy)
        for holder in ft.HOLDER_MARGINS:
            sampler = fs.FleetSampler.from_data_path(DATA_PATH, **BUILT_WITH, holder=holder)
            spec, _, summary = fs.sample_fleet(
                cars, DATA_PATH, random_seed=11, sampler=sampler, **BUILT_WITH, **DRAWN_WITH, holder=holder)
            out[holder] = (sampler, spec, summary)
    return out, opened & {path.name for path in DERIVED.iterdir()}


@pytest.mark.parametrize("holder", ["private", "company"])
def test_drive_type_margins_equal_the_cars_of_the_holder(draws, holder):
    model = draws[0][holder][0].powertrain_model
    # The size shares of the holder must be the row target of the rake, or its columns do not add up to the table.
    segment_share = ft.load_segment_powertrain(DATA_PATH, holder=holder).set_index("segment").segment_share
    counts = _of_holder(holder, "fuel", "kreis_ags5", DRIVE_TYPES)
    for kreis in ft.ZGB_KREISE_AGS5:
        margin = pd.Series(segment_share.reindex(model.segments).to_numpy() @ model.kreis_segment_powertrain[kreis],
                           model.powertrains)
        assert np.allclose(margin[DRIVE_TYPES], counts.loc[kreis] / counts.loc[kreis].sum(), atol=1e-6), kreis


def test_a_company_draw_realises_the_electric_shares_and_sizes_of_company_cars(draws):
    _, company, summary = draws[0]["company"]
    _, private, _ = draws[0]["private"]
    assert not summary["any_flagged"]
    counts = _of_holder("company", "fuel", "kreis_ags5", DRIVE_TYPES)
    realised = pd.crosstab(company.kreis_ags5, company.powertrain, normalize="index")
    for kreis in CITIES:
        target = counts.loc[kreis] / counts.loc[kreis].sum()
        for drive_type in ("bev", "phev"):
            # If the size shares of the holder reach only the segment model and not the rake of the drive types,
            # company cars get too many plug-in hybrids: about 5 points in the trial of this draw, 3 to 4 points with
            # these cars. With 6,000 cars per district the standard error is below 0.5 points, so the bound detects that.
            assert abs(realised.loc[kreis, drive_type] - target[drive_type]) < 0.025, (kreis, drive_type)
    assert company.segment.eq("suv").mean() > 1.5 * private.segment.eq("suv").mean()


def test_cars_without_a_segment_move_to_the_sizes_of_the_holder(draws):
    sampler = draws[0]["company"][0]
    car = make_fleet_cars(1, kreise=CITIES[:1]).assign(economic_status="medium", raumtyp=72)
    # Without the ages of the registered cars, no car keeps the segment "sonstige".
    _, _, summary = fs.sample_fleet(car, DATA_PATH, random_seed=1, sampler=sampler, **BUILT_WITH, powertrain_first=True,
                                    wohnmobile_age_tilt=False, holder="company")
    expected = pd.Series(summary["dimensions"]["segment"]["expected"])
    before = pd.Series(sampler.segment_model.segment_probabilities("medium", 72), sampler.segment_model.segments)
    moved = (expected - before).drop("sonstige")
    share = ft.load_segment_powertrain(DATA_PATH, holder="company").set_index("segment").segment_share
    assert moved["suv"] / moved["kleinwagen"] == pytest.approx(share["suv"] / share["kleinwagen"])


@pytest.mark.parametrize("holder", ["private", "company"])
def test_euro_classes_come_from_the_cars_of_the_holder(tmp_path, holder):
    """The committed tables have the same Euro mix per fuel group for both holders, so this test changes one row."""
    derived = tmp_path / ft.KBA_SUBDIR
    shutil.copytree(DERIVED, derived, ignore=lambda _, names: [
        name for name in names if not name.startswith(("kba_kreis_", "kba_fuel_euro"))])
    private = _table(ft.PRIVATE_EURO_TABLE)
    diesel = private.kreis_ags5.eq("03103") & private.teil.eq("diesel")
    private.loc[diesel, ["euro5", "euro6d"]] *= 0.5
    private.to_csv(derived / ft.PRIVATE_EURO_TABLE, index=False)

    cars = _of_holder(holder, "euro", ["kreis_ags5", "teil"], EURO_CLASSES + EURO6_PARTS, derived).loc[("03103", "diesel")]
    classes = fs._euro_given_kreis_powertrain(str(tmp_path), household_margins=True, holder=holder)["03103", "diesel"]
    assert classes == pytest.approx((cars[EURO_CLASSES] / cars[EURO_CLASSES].sum()).to_numpy(), abs=1e-6)
    parts = fs.Euro6SubstageModel.from_data_path(str(tmp_path), household_margins=True, holder=holder)
    expected = cars[parts.substages] / cars[parts.substages].sum()
    assert parts.pmf_for("03103", "diesel") == pytest.approx(expected.to_numpy(), abs=1e-6)


def test_the_token_names_every_table_a_draw_per_holder_reads(draws):
    declared = ft.draw_paths(DATA_PATH, household_margins=True, powertrain_first=True, registered_ages=True, holder_first=True)
    assert draws[1] == set(declared)


def test_a_holder_needs_household_margins_a_known_name_and_its_own_sampler(draws):
    sampler, cars = draws[0]["company"][0], make_fleet_cars(1)
    for settings, message in (({"holder": "company"}, "needs household"),
                              ({"holder": "leasing", "household_margins": True}, "Unknown holder 'leasing'")):
        with pytest.raises(ValueError, match=message):
            fs.sample_fleet(cars, DATA_PATH, random_seed=1, **settings)
    for holder in (None, "private"):
        with pytest.raises(ValueError, match=f"holder={holder!r}.*holder='company'"):
            fs.sample_fleet(cars, DATA_PATH, random_seed=1, sampler=sampler, **BUILT_WITH, holder=holder)
