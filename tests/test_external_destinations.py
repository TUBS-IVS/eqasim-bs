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


def _fixture(n_cell=400, n_other=50, n_unknown_home=5):
    """Workers in home cell C1 to Kreis 03241 (covered), to Kreis 03252 (no flow), and homes outside any cell."""
    n = n_cell + n_other + n_unknown_home
    person = np.arange(n)
    district = ["EXT03241001"] * n_cell + ["EXT03252001"] * n_other + ["EXT03241001"] * n_unknown_home
    commune = ["031010000000"] * (n_cell + n_other) + ["039990000000"] * n_unknown_home
    homes = gpd.GeoDataFrame({"household_id": person, "commune_id": commune},
                             geometry=[Point(0, 0)] * n, crs=CRS)
    persons = pd.DataFrame({"person_id": person, "household_id": person})
    work = gpd.GeoDataFrame({"person_id": person, "commune_id": district,
                             "location_id": [f"loc_{c}" for c in district]},
                            geometry=[TOWNS[c] for c in district], crs=CRS)
    cells = gpd.GeoDataFrame({"cell_id": ["C1"]}, geometry=[box(-1000, -1000, 1000, 1000)], crs=CRS)
    cell_commune = pd.DataFrame({"commune_id": ["031010000000"], "cell_id": ["C1"]})
    probabilities = pd.DataFrame({"origin": ["C1", "C1"], "district": ["03241", "03241"],
                                  "commune_id": ["EXT03241001", "EXT03241002"], "probability": [0.25, 0.75]})
    donor = pd.Series(np.linspace(10_000.0, 300_000.0, n), index=person)
    return work, persons, homes, cells, cell_commune, probabilities, donor


def test_rank_puts_a_missing_donor_distance_at_the_group_median():
    pick = ED.rank_by_donor_distance(drawn_distance_m=[1.0, 2.0, 3.0], donor_distance_m=[np.nan, 1.0, 9.0])
    assert [[1.0, 2.0, 3.0][i] for i in pick] == [2.0, 1.0, 3.0]


def test_assign_draws_covered_workers_from_verbindungen_and_ranks_them_by_donor_distance():
    work, persons, homes, cells, cell_commune, probabilities, donor = _fixture()
    result, counts = ED.assign(work, persons, homes, cells, cell_commune, _places(), probabilities, donor,
                               seed=1234, detour=1.0)
    covered = result.iloc[:400]
    share_far = covered.commune_id.eq("EXT03241002").mean()
    assert share_far == pytest.approx(0.75, abs=0.06)                        # primary path: the VerBindungen shares
    far = covered.commune_id.eq("EXT03241002").to_numpy()
    assert far[-int(far.sum()):].all() and not far[:-int(far.sum())].any()  # longest donor distances get the far town
    assert covered.commune_id.str[3:8].eq("03241").all()                     # Kreis kept
    moved = covered.commune_id.ne("EXT03241001")
    assert (covered.location_id[moved] == "loc_EXT03241002").all()
    assert covered.geometry[moved].geom_equals(TOWNS["EXT03241002"]).all()
    pd.testing.assert_frame_equal(result.iloc[400:], work.iloc[400:])         # fallback: production Gemeinde kept
    assert counts["external"] == 455 and counts["covered"] == 400 and counts["fallback"] == 55
    assert counts["missing_home_cell"] == 5 and counts["missing_donor_distance"] == 0
    assert counts["fallback_share"] == pytest.approx(55 / 455)
    assert counts["changed"] == int(moved.sum())
    assert counts["over_100"] == int(moved.sum()) and counts["under_100"] == 0


def test_assign_is_reproducible_for_a_seed_and_leaves_internal_workers_alone():
    work, persons, homes, cells, cell_commune, probabilities, donor = _fixture()
    internal = gpd.GeoDataFrame({"person_id": [999], "commune_id": ["031010000000"], "location_id": ["inner"]},
                                geometry=[Point(10, 10)], crs=CRS)
    work = pd.concat([work, internal], ignore_index=True)
    persons = pd.concat([persons, pd.DataFrame({"person_id": [999], "household_id": [0]})], ignore_index=True)
    first, _ = ED.assign(work, persons, homes, cells, cell_commune, _places(), probabilities, donor, 7, 1.0)
    second, _ = ED.assign(work, persons, homes, cells, cell_commune, _places(), probabilities, donor, 7, 1.0)
    pd.testing.assert_frame_equal(first, second)
    pd.testing.assert_frame_equal(first.iloc[[-1]], work.iloc[[-1]])


def test_assign_rejects_probabilities_that_leave_the_kreis():
    work, persons, homes, cells, cell_commune, probabilities, donor = _fixture()
    probabilities.loc[1, "district"] = "03252"
    with pytest.raises(ValueError, match="outside its Kreis"):
        ED.assign(work, persons, homes, cells, cell_commune, _places(), probabilities, donor, 1, 1.0)


def test_weights_split_a_cell_by_employees_and_skip_gemeinden_without_employees():
    cells = pd.DataFrame({"zell_id": ["D1", "D2"], "ags_0": ["03241001,03241002", "03252001"]})
    relations = pd.DataFrame({"wo_zell_id": ["C1", "C1"], "ao_zell_id": ["D1", "D2"], "gesamtpendler": [100, 40]})
    result = ED.weights(cells, relations, _places(employees=(300.0, 100.0, 0.0)))
    assert set(result.district) == {"03241"}                                  # D2's only Gemeinde has no employees
    shares = result.set_index("commune_id").probability
    assert shares["EXT03241001"] == pytest.approx(0.75) and shares["EXT03241002"] == pytest.approx(0.25)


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
