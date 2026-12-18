"""Behaviour of the VerBindungen external-destination switch (#419, braunschweig.locations.synthesis.external_destinations).

Covers the primary path (VerBindungen draw with the donor-distance rank), the fallback (production Gemeinde kept)
and its counts, the employee split of ``weights``, and the stage wiring of ``initial_primary`` (report file, OFF
path) and ``replacement_education_gravity``.
"""

import json

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point, box

from braunschweig.locations.synthesis import external_destinations as ED
from braunschweig.locations.synthesis import initial_primary
from braunschweig.locations.synthesis import replacement_education_gravity

CRS = 25832
# Two external Gemeinden in Kreis 03241 (near, far) and one in Kreis 03252 without any VerBindungen flow.
TOWNS = {"EXT03241001": Point(50_000, 0), "EXT03241002": Point(150_000, 0), "EXT03252001": Point(0, 80_000)}


def _places(employees=(100.0, 100.0, 50.0)):
    return gpd.GeoDataFrame({"commune_id": list(TOWNS), "location_id": [f"loc_{c}" for c in TOWNS],
                             "employees": list(employees)}, geometry=list(TOWNS.values()), crs=CRS)


def _fixture():
    """Shuffled workers with ids that do not match their row order.

    Group A: 300 workers in commune 031010000000 (one cell, C1) to Kreis 03241, two per household, one without a
    donor distance. Group B: 200 workers in the split commune 031580000000 whose homes lie in cell C3 (point
    lookup) to Kreis 03241 with other shares. Fallback: 40 to Kreis 03252 (no flow) and 5 homes in no cell.
    """
    rng = np.random.default_rng(3)
    a, b, other, unknown = 300, 200, 40, 5
    n = a + b + other + unknown
    person = rng.permutation(np.arange(1000, 1000 + n))           # ids unrelated to positions
    group = np.array(["A"] * a + ["B"] * b + ["other"] * other + ["unknown"] * unknown)
    household = np.where(group == "A", np.arange(n) // 2, np.arange(n) + 10_000)
    commune = {"A": "031010000000", "B": "031580000000", "other": "031010000000", "unknown": "039990000000"}
    home_point = {"A": Point(0, 0), "B": Point(5000, 0), "other": Point(0, 0), "unknown": Point(0, 0)}
    district = {"A": "EXT03241001", "B": "EXT03241001", "other": "EXT03252001", "unknown": "EXT03241001"}
    homes = gpd.GeoDataFrame({"household_id": np.unique(household)}, crs=CRS, geometry=[
        home_point[group[np.flatnonzero(household == h)[0]]] for h in np.unique(household)])
    homes["commune_id"] = [commune[group[np.flatnonzero(household == h)[0]]] for h in homes.household_id]
    persons = pd.DataFrame({"person_id": person, "household_id": household})
    towns = [district[g] for g in group]
    work = gpd.GeoDataFrame({"person_id": person, "commune_id": towns, "location_id": [f"loc_{c}" for c in towns]},
                            geometry=[TOWNS[c] for c in towns], crs=CRS)
    # Donor distance rises with the position inside each group; position 7 of group A has none.
    donor = pd.Series(np.arange(n, dtype=float) * 1000.0 + 10_000.0, index=person)
    donor.iloc[7] = np.nan
    order = rng.permutation(n)                                      # shuffle the rows of every input
    work, persons = work.iloc[order].reset_index(drop=True), persons.iloc[order].reset_index(drop=True)
    homes = homes.sample(frac=1.0, random_state=4).reset_index(drop=True)
    cells = gpd.GeoDataFrame({"cell_id": ["C1", "C2", "C3"]}, crs=CRS, geometry=[
        box(-1000, -1000, 1000, 1000), box(2000, -1000, 4000, 1000), box(4000, -1000, 6000, 1000)])
    cell_commune = pd.DataFrame({"commune_id": ["031010000000", "031580000000", "031580000000"],
                                 "cell_id": ["C1", "C2", "C3"]})
    probabilities = pd.DataFrame({"origin": ["C1", "C1", "C3", "C3"], "district": ["03241"] * 4,
                                  "commune_id": ["EXT03241001", "EXT03241002"] * 2,
                                  "probability": [0.25, 0.75, 0.6, 0.4]})
    ids = {g: set(person[group == g]) for g in ("A", "B", "other", "unknown")}
    return work, persons, homes, cells, cell_commune, probabilities, donor, ids


def test_rank_puts_a_missing_donor_distance_at_the_group_median():
    pick = ED.rank_by_donor_distance(drawn_distance_m=[1.0, 2.0, 3.0], donor_distance_m=[np.nan, 1.0, 9.0])
    assert [[1.0, 2.0, 3.0][i] for i in pick] == [2.0, 1.0, 3.0]


def test_assign_draws_covered_workers_from_verbindungen_and_ranks_them_by_donor_distance():
    work, persons, homes, cells, cell_commune, probabilities, donor, ids = _fixture()
    result, counts = ED.assign(work, persons, homes, cells, cell_commune, _places(), probabilities, donor,
                               seed=1234, detour=1.0, far_threshold_km=120.0)
    result = result.set_index("person_id")
    for name, far_share in (("A", 0.75), ("B", 0.4)):
        rows = result.loc[sorted(ids[name])]
        far = rows.commune_id.eq("EXT03241002")
        assert far.mean() == pytest.approx(far_share, abs=0.08)                 # primary path: the group's shares
        wanted = donor.loc[rows.index].fillna(donor.loc[rows.index].median())
        assert wanted[far].min() >= wanted[~far].max()                          # longest donor distances go far
        assert rows.commune_id.str[3:8].eq("03241").all()                       # Kreis kept
        assert (rows.location_id == "loc_" + rows.commune_id).all()
        assert rows.geometry.geom_equals(gpd.GeoSeries([TOWNS[c] for c in rows.commune_id],
                                                       index=rows.index, crs=CRS)).all()
    fallback = sorted(ids["other"] | ids["unknown"])
    pd.testing.assert_frame_equal(result.loc[fallback], work.set_index("person_id").loc[fallback])
    moved = int(result.commune_id.ne(work.set_index("person_id").commune_id.loc[result.index]).sum())
    assert counts["external"] == 545 and counts["covered"] == 500 and counts["fallback"] == 45
    assert counts["missing_home_cell"] == 5 and counts["missing_donor_distance_ranked_at_median"] == 1
    assert counts["fallback_share"] == pytest.approx(45 / 545)
    assert counts["changed"] == moved and counts["over_100"] == moved and counts["under_100"] == 0
    assert counts["far_threshold_km"] == 120.0 and counts["over_far"] == moved and counts["under_far"] == 0


def test_assign_is_reproducible_for_a_seed_and_leaves_internal_workers_alone():
    work, persons, homes, cells, cell_commune, probabilities, donor, _ = _fixture()
    internal = gpd.GeoDataFrame({"person_id": [1], "commune_id": ["031010000000"], "location_id": ["inner"]},
                                geometry=[Point(10, 10)], crs=CRS)
    work = pd.concat([work, internal], ignore_index=True)
    persons = pd.concat([persons, pd.DataFrame({"person_id": [1], "household_id": [0]})], ignore_index=True)
    first, _ = ED.assign(work, persons, homes, cells, cell_commune, _places(), probabilities, donor, 7, 1.0, 200.0)
    second, _ = ED.assign(work, persons, homes, cells, cell_commune, _places(), probabilities, donor, 7, 1.0, 200.0)
    pd.testing.assert_frame_equal(first, second)
    pd.testing.assert_frame_equal(first.iloc[[-1]], work.iloc[[-1]])


def test_assign_rejects_probabilities_that_leave_the_kreis():
    work, persons, homes, cells, cell_commune, probabilities, donor, _ = _fixture()
    probabilities.loc[1, "district"] = "03252"
    with pytest.raises(ValueError, match="outside its Kreis"):
        ED.assign(work, persons, homes, cells, cell_commune, _places(), probabilities, donor, 1, 1.0, 200.0)


def test_weights_split_a_cell_by_employees_and_skip_gemeinden_without_employees():
    cells = pd.DataFrame({"zell_id": ["D1", "D2"], "ags_0": ["03241001,03241002", "03252001"]})
    relations = pd.DataFrame({"wo_zell_id": ["C1", "C1"], "ao_zell_id": ["D1", "D2"], "gesamtpendler": [100, 40]})
    result, counts = ED.weights(cells, relations, _places(employees=(300.0, 100.0, 0.0)))
    assert set(result.district) == {"03241"}                                  # D2's only Gemeinde has no employees
    shares = result.set_index("commune_id").probability
    assert shares["EXT03241001"] == pytest.approx(0.75) and shares["EXT03241002"] == pytest.approx(0.25)
    assert counts == {"commuter_mass_leaving": 140.0, "commuter_mass_mapped": 100.0,
                      "gemeinden_without_employees": 1}


class _Context:
    """Minimal synpp execute context for initial_primary (stage outputs, config, path, info)."""

    def __init__(self, config, path):
        self._config, self._path, self.info = config, path, {}

    def config(self, name, *args, **kwargs):
        return self._config[name]

    def path(self):
        return self._path

    def set_info(self, name, value):
        self.info[name] = value


def test_initial_primary_off_path_returns_the_base_assignment_and_reports_nothing(tmp_path, monkeypatch):
    work, education = object(), object()
    monkeypatch.setattr(initial_primary.base, "execute", lambda context: (work, education))
    context = _Context({initial_primary.EXTERNAL: False, initial_primary.JOINT: False}, str(tmp_path))
    result = initial_primary.execute(context)
    assert result == {"locations": (work, education)}
    report = json.loads((tmp_path / initial_primary.REPORT_NAME).read_text(encoding="utf-8"))
    assert report == {"external_workplaces_by_home": None}


def test_initial_primary_on_path_writes_the_counts_to_its_report(tmp_path, monkeypatch):
    counts = {"external": 3, "covered": 2, "fallback": 1}
    monkeypatch.setattr(initial_primary.base, "execute", lambda context: ("work", "education"))
    monkeypatch.setattr(initial_primary, "external_workplaces", lambda context, work: ("redrawn", counts))
    context = _Context({initial_primary.EXTERNAL: True, initial_primary.JOINT: False}, str(tmp_path))
    assert initial_primary.execute(context)["locations"] == ("redrawn", "education")
    report = json.loads((tmp_path / initial_primary.REPORT_NAME).read_text(encoding="utf-8"))
    assert report == {"external_workplaces_by_home": counts} and context.info["external_workplaces_by_home"] == counts


class _Recorder:
    def __init__(self, config):
        self._config, self.stages, self.keys = config, [], {}

    def config(self, name, default=None):
        self.keys[name] = default
        return self._config.get(name, default)

    def stage(self, name, *args, **kwargs):
        self.stages.append(name)


@pytest.mark.parametrize("external", [False, True])
def test_replacement_stage_routes_through_initial_primary_only_with_a_switch(external):
    recorder = _Recorder({initial_primary.EXTERNAL: external})
    replacement_education_gravity.configure(recorder)
    assert ("braunschweig.locations.synthesis.initial_primary" in recorder.stages) is external
    assert initial_primary.EXTERNAL in recorder.keys and initial_primary.JOINT in recorder.keys


def test_initial_primary_declares_the_verbindungen_inputs_only_when_switched_on(monkeypatch):
    monkeypatch.setattr(initial_primary.base, "configure", lambda context: None)
    off, on = _Recorder({}), _Recorder({initial_primary.EXTERNAL: True, "taz_work_location_choice": False})
    initial_primary.configure(off)
    initial_primary.configure(on)
    assert "braunschweig.data.verbindungen.zones" not in off.stages
    assert "braunschweig.data.verbindungen.zones" in on.stages and on.keys[initial_primary.VB_PATH] == "verbindungen"
    with pytest.raises(ValueError, match="Gemeinde destinations"):
        initial_primary.configure(_Recorder({initial_primary.EXTERNAL: True, "taz_work_location_choice": True}))
