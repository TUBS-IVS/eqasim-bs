"""Tests for braunschweig.synthesis.shift_days.exchange and ...workplace_exchange_stage
(issue #709, ADR-0219 decision 10).

The pure tests build ``workers`` frames by hand: one row is one person and one workplace slot, coordinates in
metres, a detour factor of 1.0 so that a distance in kilometres is the straight line divided by 1000. The stage
tests build the inputs of the stage (the wrapped work assignment, homes, trips, places, the weights table and the
release files of the building file) in a temporary directory and call ``execute`` through a context whose
``config`` takes ONE argument, like synpp's.
"""
import hashlib
import json
import os
from types import SimpleNamespace

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import Point

from braunschweig import synpp_tokens
from braunschweig.calibration.commute_day_state_reference import (
    COMMUTE_CLASS_EDGES_KM,
    COMMUTE_CLASS_LABELS,
    classify_commute_distance,
)
from braunschweig.synthesis.commute_day import state
from braunschweig.synthesis.commute_day import state_stage
from braunschweig.synthesis.shift_days import exchange as E
from braunschweig.synthesis.shift_days import places as P
from braunschweig.synthesis.shift_days import site_floors as F
from braunschweig.synthesis.shift_days import workplace_exchange_stage as X
from braunschweig.synthesis.shift_days import workplace_places_stage as S

KW = dict(band_edges_km=(0, 10, 25, 50, 100, 200, float("inf")), far_threshold_km=200.0, detour_factor=1.0)
CRS = "EPSG:25832"


def _workers():
    # one origin zone, everybody 12 to 18 km from every workplace: one cell.
    # The late weight of the ordinary workplaces is 0 here so that the draw of the two shift places is certain.
    return pd.DataFrame({
        "person_id": ["l1", "l2", "o1", "o2", "o3", "x1"],
        "origin_zone": ["z"] * 6, "location_id": ["a", "b", "p1", "p2", "c", "ext"],
        "has_place": [True] * 5 + [False],
        "work_time_class": ["late", "late", "other", "other", "other", "late"],
        "weight_early": 1.0, "weight_evening": 1.0,
        "weight_late": [0.0, 0.0, 50.0, 50.0, 0.0, 1.0],
        "home_x": 0.0, "home_y": [0.0, 100.0, 200.0, 300.0, 400.0, 500.0],
        "work_x": [12000.0, 13000.0, 15000.0, 16000.0, 14000.0, 17000.0], "work_y": 0.0,
        "far_side": False})


def _rows(rows):
    """``workers`` from ``(person_id, zone, location_id, class, home_x, work_x, weight_late, weight_early,
    weight_evening)`` tuples; homes and workplaces on the x axis, every row has a place."""
    columns = ["person_id", "origin_zone", "location_id", "work_time_class", "home_x", "work_x",
               "weight_late", "weight_early", "weight_evening"]
    frame = pd.DataFrame(rows, columns=columns)
    frame["home_y"] = 0.0
    frame["work_y"] = 0.0
    frame["has_place"] = True
    frame["far_side"] = False
    return frame


def _paired(pairs):
    return set(pairs["person_id_a"]) | set(pairs["person_id_b"])


# --------------------------------------------------------------------------- exchange_pairs


def test_flexible_seeker_leaves_the_only_compatible_reservation_to_the_other_seeker():
    workers = _rows([
        ("l1", "z", "a", "late", 0, 16000, 0, 1, 1),
        ("l2", "z", "b", "late", 5000, 16000, 0, 1, 1),
        ("o1", "z", "p1", "other", 0, 18000, 1, 1, 1),
        ("o2", "z", "p2", "other", 0, 12000, 1, 1, 1),
    ])
    workers["site_id"] = ["", "", "plant", "plant"]
    cell = E.prepare_workers(workers, **KW).cell.unique().item()
    slots = pd.DataFrame([(cell, "late", "plant", 2)], columns=E.RESERVATION_COLUMNS)
    options = dict(KW, random_seed=1234, site_reservations=slots)
    before = E.exchange_pairs(workers, **options)
    assert before.attrs["reserved"].paired.item() == 1
    result = E.exchange_pairs(workers.iloc[::-1], optimize_reservations=True, **options)
    assert result.attrs["reserved"].paired.item() == 2
    assert list(zip(result.person_id_a, result.person_id_b)) == [("l1", "o2"), ("l2", "o1")]


@pytest.mark.parametrize("spare, reason", [(False, E.REASON_TOO_FEW_SLOTS), (True, E.REASON_PARTNER_TAKEN)])
def test_joint_shortage_uses_all_assigned_partners_including_later_rows(spare, reason):
    # l2 and l3 both need the reserved partner. The unmatched one precedes l4,
    # whose pair is already fixed by the joint solution. Only o4 can remain unused.
    rows = [
        ("l1", "z", "a", "late", 0, 16000, 0, 1, 1),
        ("l2", "z", "b", "late", 5000, 16000, 0, 1, 1),
        ("l3", "z", "c", "late", 5000, 16000, 0, 1, 1),
        ("l4", "z", "d", "late", 0, 16000, 0, 1, 1),
        ("o1", "z", "p1", "other", 0, 18000, 1, 1, 1),
        ("o2", "z", "p2", "other", 0, 12000, 1, 1, 1),
        ("o3", "z", "p3", "other", 0, 12000, 1, 1, 1),
    ]
    if spare:
        rows.append(("o4", "z", "p4", "other", 40000, 55000, 1, 1, 1))
    workers = _rows(rows)
    workers["site_id"] = np.where(workers.person_id == "o1", "plant", "")
    cell = E.prepare_workers(workers, **KW).cell.unique().item()
    slots = pd.DataFrame([(cell, "late", "plant", 1)], columns=E.RESERVATION_COLUMNS)
    pairs = E.exchange_pairs(workers, random_seed=1234, site_reservations=slots,
                             optimize_reservations=True, **KW)
    assert len(pairs) == 3 and pairs.attrs["reserved"].paired.item() == 1
    unmatched = pairs.attrs["no_partner"]
    assert unmatched.person_id.item() in ("l2", "l3")
    assert unmatched.n_fitting_partners.item() == 1
    assert unmatched.reason.item() == reason


def test_joint_assignment_prioritises_reservations_then_pairs_and_preserves_equivalent_draws():
    # Greedy would leave the second reservation empty and serve the unreserved slot instead.
    fit = np.array([[True, True, False], [True, False, True]])
    assert E._reservation_assignment(fit, 2).tolist() == [1, 0]
    assert E._reservation_assignment(fit, 1).tolist() == [0, 2]
    # Neither a padded edge nor a second person may take the single valid slot.
    assert E._reservation_assignment(np.array([[False], [True], [True]]), 1).tolist() == [-1, 0, -1]


def test_late_days_move_to_the_shift_places_of_the_cell():
    pairs = E.exchange_pairs(_workers(), random_seed=1234, **KW)
    assert set(pairs["person_id_a"]) == {"l1", "l2"} and set(pairs["person_id_b"]) == {"o1", "o2"}
    assert pairs["shift_class"].eq("late").all()


def test_external_and_synthetic_workplaces_take_no_part():
    pairs = E.exchange_pairs(_workers(), random_seed=1234, **KW)
    assert "x1" not in set(pairs["person_id_a"]) | set(pairs["person_id_b"])


def test_pairs_do_not_depend_on_the_row_order():
    a = E.exchange_pairs(_workers(), random_seed=1234, **KW)
    b = E.exchange_pairs(_workers().sample(frac=1.0, random_state=3), random_seed=1234, **KW)
    key = ["person_id_a", "person_id_b"]
    assert a.sort_values(key).reset_index(drop=True).equals(b.sort_values(key).reset_index(drop=True))


def test_the_band_is_the_class_of_the_commute_day_state():
    km = np.array([0.0, -1.0, np.nan, 0.5, 9.999, 10.0, 24.9, 25.0, 50.0, 99.9, 100.0, 199.99, 200.0, 350.0])
    bands = E.distance_band(km, COMMUTE_CLASS_EDGES_KM)
    labels = [None if b < 0 else COMMUTE_CLASS_LABELS[b] for b in bands]
    assert labels == [classify_commute_distance(value, topcode_km=None) for value in km]


def test_the_cell_is_zone_band_and_far_side():
    frame = pd.DataFrame({"origin_zone": ["z", "z", "z", "y"], "band": [1, 1, 2, 1],
                          "far_side": [False, True, False, False]})
    cells = E.cell_of(frame)
    assert cells.nunique() == 4
    assert cells.iloc[0] == E.cell_of(frame.iloc[[0]]).iloc[0]


def test_a_pair_that_would_change_the_distance_band_is_not_made():
    # l1 commutes 12 km; the only drawn partner o1 (15 km itself) sits at p1, 35 km from l1's home.
    workers = _rows([("l1", "z", "a", "late", 0.0, 12000.0, 0.0, 1.0, 1.0),
                     ("o1", "z", "p1", "other", 20000.0, 35000.0, 50.0, 1.0, 1.0)])
    pairs = E.exchange_pairs(workers, random_seed=1234, **KW)
    assert pairs.empty
    open_ = pairs.attrs["no_partner"]
    assert open_[["person_id", "shift_class", "n_fitting_partners"]].values.tolist() == [["l1", "late", 0]]
    assert open_["reason"].tolist() == [E.REASON_DISTANCE_RULES]


def test_nobody_takes_part_twice_across_classes():
    rows = [("l1", "z", "a", "late", 0.0, 12000.0, 0.0, 1.0, 1.0),
            ("l2", "z", "b", "late", 100.0, 12100.0, 0.0, 1.0, 1.0),
            ("e1", "z", "c", "early", 200.0, 12200.0, 1.0, 0.0, 1.0),
            ("e2", "z", "d", "early", 300.0, 12300.0, 1.0, 0.0, 1.0),
            ("v1", "z", "e", "evening", 400.0, 12400.0, 1.0, 1.0, 0.0)]
    rows += [("o%d" % i, "z", "p%d" % i, "other", 500.0 + 100 * i, 14000.0 + 100 * i, 50.0, 6.0, 50.0)
             for i in range(6)]
    for seed in range(20):
        pairs = E.exchange_pairs(_rows(rows), random_seed=seed, **KW)
        persons = list(pairs["person_id_a"]) + list(pairs["person_id_b"])
        assert len(persons) == len(set(persons)) and len(pairs) > 0
        stays = set(pairs.attrs["drawn_stays"]["person_id"])
        assert not stays & set(persons)


def test_a_weight_of_zero_is_never_drawn():
    # The override sets the late weight to zero: the shift places p1, p2 are never drawn for the late class.
    table = pd.DataFrame({"shift_class": ["early", "late", "evening"], "weight": [5.4, 50.0, 50.0]})
    weights = X.class_weights(table, {"late": 0})
    assert weights == {"early": 5.4, "late": 0.0, "evening": 50.0}
    places = pd.DataFrame({"location_id": ["a", "b", "p1", "p2", "c", "d"],
                           "is_shift_place": [False, False, True, True, False, False]})
    by_location = P.place_weights(places, weights).set_index("location_id")
    rows = [("l1", "z", "a", "late", 0.0, 12000.0), ("l2", "z", "b", "late", 100.0, 12100.0),
            ("o1", "z", "p1", "other", 200.0, 14000.0), ("o2", "z", "p2", "other", 300.0, 14100.0),
            ("o3", "z", "c", "other", 400.0, 13000.0), ("o4", "z", "d", "other", 500.0, 13100.0)]
    workers = _rows([row + (0.0, 0.0, 0.0) for row in rows])
    for column in ("weight_late", "weight_early", "weight_evening"):
        workers[column] = workers["location_id"].map(by_location[column]).to_numpy()
    for seed in range(20):
        pairs = E.exchange_pairs(workers, random_seed=seed, **KW)
        assert not {"o1", "o2"} & _paired(pairs)


def test_persons_without_a_partner_are_listed_with_their_class():
    workers = _rows([("l1", "z", "a", "late", 0.0, 12000.0, 0.0, 1.0, 1.0),
                     ("e1", "z", "b", "early", 100.0, 12100.0, 1.0, 0.0, 1.0)])
    pairs = E.exchange_pairs(workers, random_seed=1, **KW)
    open_ = pairs.attrs["no_partner"].sort_values("person_id")
    assert open_[["person_id", "shift_class"]].values.tolist() == [["e1", "early"], ["l1", "late"]]
    assert open_["n_fitting_partners"].tolist() == [0, 0]


def test_a_building_with_three_workers_supplies_three_slots():
    rows = [("l1", "z", "a", "late", 0.0, 12000.0, 0.0, 1.0, 1.0),
            ("l2", "z", "b", "late", 100.0, 12100.0, 0.0, 1.0, 1.0),
            ("l3", "z", "c", "late", 200.0, 12200.0, 0.0, 1.0, 1.0)]
    rows += [("o%d" % i, "z", "p1", "other", 300.0 + 100 * i, 15000.0, 50.0, 1.0, 1.0) for i in range(3)]
    pairs = E.exchange_pairs(_rows(rows), random_seed=1234, **KW)
    assert set(pairs["person_id_a"]) == {"l1", "l2", "l3"}
    assert set(pairs["person_id_b"]) == {"o0", "o1", "o2"}


def test_a_slot_that_served_an_evening_person_is_not_drawn_for_the_late_class():
    workers = _rows([("v1", "z", "a", "evening", 0.0, 12000.0, 0.0, 1.0, 0.0),
                     ("l1", "z", "b", "late", 100.0, 12100.0, 0.0, 1.0, 0.0),
                     ("o1", "z", "p1", "other", 200.0, 15000.0, 50.0, 1.0, 50.0),
                     ("o2", "z", "c", "other", 300.0, 13000.0, 0.0, 1.0, 0.0)])
    pairs = E.exchange_pairs(workers, random_seed=1234, **KW)
    assert pairs[["person_id_a", "person_id_b", "shift_class"]].values.tolist() == [["v1", "o1", "evening"]]
    open_ = pairs.attrs["no_partner"]
    assert open_[["person_id", "reason"]].values.tolist() == [["l1", E.REASON_TOO_FEW_SLOTS]]


def test_a_swap_that_crosses_the_far_threshold_of_the_commute_day_state_for_one_person_is_not_made():
    # Band 10-25 km for both commutes, but l1 would go from 18 km to 22 km across a far threshold of 20 km.
    workers = _rows([("l1", "z", "a", "late", 0.0, 18000.0, 0.0, 1.0, 1.0),
                     ("o1", "z", "p1", "other", 1000.0, 22000.0, 50.0, 1.0, 1.0)])
    kw = dict(KW, far_threshold_km=20.0)
    assert E.exchange_pairs(workers, random_seed=1234, **kw).empty
    assert len(E.exchange_pairs(workers, random_seed=1234, **KW)) == 1  # the same swap without that threshold


def test_a_slot_held_by_another_shift_class_is_not_drawn():
    workers = _rows([("l1", "z", "a", "late", 0.0, 12000.0, 0.0, 1.0, 1.0),
                     ("e1", "z", "p1", "early", 100.0, 15000.0, 50.0, 6.0, 50.0),
                     ("o1", "z", "p2", "other", 200.0, 15100.0, 50.0, 6.0, 50.0)])
    for seed in range(20):
        pairs = E.exchange_pairs(workers, random_seed=seed, **KW)
        assert pairs[["person_id_a", "person_id_b", "shift_class"]].values.tolist() == [["l1", "o1", "late"]]
        assert pairs.attrs["drawn_stays"]["person_id"].tolist() == ["e1"]


def test_the_three_reasons_for_no_partner_are_counted_apart():
    rows = [
        # zone z1: no slot with a positive late weight besides nothing -> too few slots
        ("l1", "z1", "a", "late", 0.0, 12000.0, 0.0, 1.0, 1.0),
        # zone z2: the drawn partner's place is 35 km from l2's home -> distance rules
        ("l2", "z2", "b", "late", 0.0, 12000.0, 0.0, 1.0, 1.0),
        ("o2", "z2", "p2", "other", 20000.0, 35000.0, 50.0, 1.0, 1.0),
        # zone z3: o3 fits l3 and l4, o4 fits nobody; l3 takes o3 first -> l4's partner was taken
        ("l3", "z3", "c", "late", 0.0, 12000.0, 0.0, 1.0, 1.0),
        ("l4", "z3", "d", "late", 100.0, 12500.0, 0.0, 1.0, 1.0),
        ("o3", "z3", "p3", "other", 200.0, 15000.0, 50.0, 1.0, 1.0),
        ("o4", "z3", "p4", "other", 40000.0, 55000.0, 50.0, 1.0, 1.0),
    ]
    pairs = E.exchange_pairs(_rows(rows), random_seed=1234, **KW)
    assert pairs[["person_id_a", "person_id_b"]].values.tolist() == [["l3", "o3"]]
    open_ = pairs.attrs["no_partner"].set_index("person_id")
    assert open_.loc["l1", "reason"] == E.REASON_TOO_FEW_SLOTS
    assert open_.loc["l2", "reason"] == E.REASON_DISTANCE_RULES
    assert open_.loc["l4", "reason"] == E.REASON_PARTNER_TAKEN and open_.loc["l4", "n_fitting_partners"] == 1
    counts = E.no_partner_counts(pairs.attrs["no_partner"])
    assert counts["late"] == {E.REASON_TOO_FEW_SLOTS: 1, E.REASON_DISTANCE_RULES: 1, E.REASON_PARTNER_TAKEN: 1}


def test_the_free_draw_share_is_the_weight_share_of_the_serviceable_shift_slots():
    workers = _workers()
    workers["is_shift_place"] = workers["location_id"].isin(["p1", "p2"])
    shares = E.expected_share_free_draw(workers, **KW)
    assert shares["late"] == pytest.approx(1.0)  # only the shift places carry a positive late weight
    workers["weight_late"] = 1.0
    assert E.expected_share_free_draw(workers, **KW)["late"] == pytest.approx(2.0 / 5.0)


# --------------------------------------------------------------------------- weights table


def _weights_text(release_id, changes_sha, rows=None):
    rows = rows or ["early,18,ok,5.4,fit", "late,18,ordinary_rate_not_positive,50.0,assumption_at_cap",
                    "evening,18,ordinary_rate_not_positive,50.0,late weight (ASSUMPTION)"]
    header = ("# Pilot fit of the weight of shift places per work-time class; owner's gate: part 4 starts only after "
              "the owner has confirmed the weights\n"
              "# Inputs: destination table d.csv (text sha256 %s); buildings release %s, building file "
              "workplace_potentials.gpkg (sha256 %s); building-to-municipality table building_changes.csv (text sha256 %s); "
              "place types shift_place_types.csv (text sha256 %s)\n" % ("0" * 64, release_id, "1" * 64, changes_sha,
                                                                        "2" * 64))
    return header + "shift_class,n_units,status,weight,source\n" + "\n".join(rows) + "\n"


#: Stands in for the GeoPackage of a release: the stage reads only its raw-byte digest, never its content.
GPKG_BYTES = b"GPKG of release 2025b, written 2026-11-20"


def _release(tmp_path, release_id="2025b", changes=b"building_id,ags\r\n1,03101000\r\n", header_release=None,
             header_sha=None, rows=None, with_release_json=True, gpkg=GPKG_BYTES):
    """The release directory ``rel`` (building file ``workplace_potentials.gpkg``, ``building_changes.csv`` and a
    ``release.json`` whose ``outputs`` entry names the raw-byte sha256 of the GeoPackage written here) and the
    weights table whose header names ``header_release`` / ``header_sha`` (default: the release's own)."""
    release_dir = tmp_path / "rel"
    release_dir.mkdir(exist_ok=True)
    (release_dir / "building_changes.csv").write_bytes(changes)
    (release_dir / "workplace_potentials.gpkg").write_bytes(gpkg)
    if with_release_json:
        outputs = {"workplace_potentials.gpkg": {"path": "workplace_potentials.gpkg",
                                                 "sha256": hashlib.sha256(gpkg).hexdigest(), "size_bytes": len(gpkg)}}
        (release_dir / "release.json").write_text(json.dumps({"release_id": release_id, "outputs": outputs}))
    sha = hashlib.sha256(changes.replace(b"\r\n", b"\n")).hexdigest()  # the text digest of the header
    weights = tmp_path / "weights.csv"
    weights.write_text(_weights_text(header_release or release_id, header_sha or sha, rows))
    return "rel/workplace_potentials.gpkg", weights


def test_the_weights_table_is_read_with_its_release(tmp_path):
    building, weights = _release(tmp_path)
    table, header = X.read_place_weights(str(weights))
    assert header["release_id"] == "2025b" and len(header["building_changes_sha256"]) == 64
    assert X.class_weights(table, None) == {"early": 5.4, "late": 50.0, "evening": 50.0}
    provenance = X.check_weights_belong_to_building_file(header, str(tmp_path / building))
    assert provenance["release_id"] == "2025b"


def test_weights_fitted_on_another_building_file_are_refused(tmp_path):
    building, weights = _release(tmp_path, header_sha="f" * 64)
    _, header = X.read_place_weights(str(weights))
    with pytest.raises(ValueError, match="building_changes.csv"):
        X.check_weights_belong_to_building_file(header, str(tmp_path / building))
    building, weights = _release(tmp_path, header_release="2025a")
    _, header = X.read_place_weights(str(weights))
    with pytest.raises(ValueError, match="2025a"):
        X.check_weights_belong_to_building_file(header, str(tmp_path / building))


def test_the_release_check_accepts_the_same_content_with_lf_and_with_crlf(tmp_path):
    # The release script writes building_changes.csv with the platform's line ending: a release regenerated on Linux
    # (LF) must belong to weights fitted on a Windows release (CRLF) with the same content, and the other way round.
    lf = b"building_id,ags\n1,03101000\n"
    for written in (lf.replace(b"\n", b"\r\n"), lf):
        building, weights = _release(tmp_path, header_sha=hashlib.sha256(lf).hexdigest())
        (tmp_path / "rel" / "building_changes.csv").write_bytes(written)
        _, header = X.read_place_weights(str(weights))
        provenance = X.check_weights_belong_to_building_file(header, str(tmp_path / building))
        assert provenance["building_changes_sha256"] == header["building_changes_sha256"]
    (tmp_path / "rel" / "building_changes.csv").write_bytes(b"building_id,ags\n1,03103000\n")  # other content
    with pytest.raises(ValueError, match="text sha256"):
        X.check_weights_belong_to_building_file(header, str(tmp_path / building))


def test_validate_refuses_weights_of_another_release_at_dag_time(tmp_path):
    building, weights = _release(tmp_path, header_sha="f" * 64)
    values = {X.KEY_ENABLED: True, "data_path": str(tmp_path), X.KEY_WEIGHTS_PATH: str(weights),
              "building_potentials_path": building, X.KEY_SITE_FLOORS_ENABLED: False}
    context = SimpleNamespace(config=lambda key: values[key])
    with pytest.raises(ValueError, match="building_changes.csv"):
        X.validate(context)
    building, weights = _release(tmp_path)  # the matching release passes and enters the token as its text digest
    values[X.KEY_WEIGHTS_PATH] = str(weights)
    token = X.validate(context)
    _, header = X.read_place_weights(str(weights))
    assert token["files"]["building_changes"] == header["building_changes_sha256"]


def test_a_building_file_of_another_release_beside_the_release_files_is_refused(tmp_path):
    # A 2025a GeoPackage copied beside 2025b's release.json and building_changes.csv: the release id and the text
    # digest of building_changes.csv agree with the weights, the building file does not belong to that release.
    building, weights = _release(tmp_path)
    _, header = X.read_place_weights(str(weights))
    assert X.check_weights_belong_to_building_file(header, str(tmp_path / building))["release_id"] == "2025b"
    (tmp_path / building).write_bytes(b"GPKG of release 2025a, written 2026-10-30")
    with pytest.raises(ValueError, match="workplace_potentials.gpkg has sha256"):
        X.check_weights_belong_to_building_file(header, str(tmp_path / building))
    values = {X.KEY_ENABLED: True, "data_path": str(tmp_path), X.KEY_WEIGHTS_PATH: str(weights),
              "building_potentials_path": building, X.KEY_SITE_FLOORS_ENABLED: False}
    with pytest.raises(ValueError, match="workplace_potentials.gpkg has sha256"):
        X.validate(SimpleNamespace(config=lambda key: values[key]))


def test_a_release_manifest_that_does_not_list_the_building_file_is_refused(tmp_path):
    building, weights = _release(tmp_path)
    _, header = X.read_place_weights(str(weights))
    (tmp_path / "rel" / "release.json").write_text(json.dumps({"release_id": "2025b", "outputs": {}}))
    with pytest.raises(ValueError, match="lists no sha256 of workplace_potentials.gpkg"):
        X.check_weights_belong_to_building_file(header, str(tmp_path / building))


@pytest.mark.parametrize("missing", ["release.json", "building_changes.csv"])
def test_validate_refuses_a_building_file_whose_release_is_incomplete(tmp_path, missing):
    # A populated but incomplete release directory stops the DAG build and names the missing file, instead of
    # failing in execute after PopulationSim and the assignment have run.
    building, weights = _release(tmp_path)
    values = {X.KEY_ENABLED: True, "data_path": str(tmp_path), X.KEY_WEIGHTS_PATH: str(weights),
              "building_potentials_path": building, X.KEY_SITE_FLOORS_ENABLED: False}
    context = SimpleNamespace(config=lambda key: values[key])
    assert X.validate(context)["files"]["building_changes"] is not None  # positive control: the complete release
    (tmp_path / "rel" / missing).unlink()
    with pytest.raises(ValueError, match="missing: %s$" % missing.replace(".", r"\.")):
        X.validate(context)


def test_validate_without_the_building_file_leaves_the_refusal_to_execute(tmp_path):
    # The DAG built without the data tree (no building file at all) stays possible; execute refuses the weights.
    building, weights = _release(tmp_path)
    for name in ("workplace_potentials.gpkg", "release.json", "building_changes.csv"):
        (tmp_path / "rel" / name).unlink()
    values = {X.KEY_ENABLED: True, "data_path": str(tmp_path), X.KEY_WEIGHTS_PATH: str(weights),
              "building_potentials_path": building, X.KEY_SITE_FLOORS_ENABLED: False}
    assert X.validate(SimpleNamespace(config=lambda key: values[key]))["files"]["building_changes"] is None


def test_a_building_file_without_a_release_refuses_the_weights(tmp_path):
    _, weights = _release(tmp_path)
    _, header = X.read_place_weights(str(weights))
    (tmp_path / "delivered").mkdir()
    with pytest.raises(ValueError, match="no complete release.*missing: release.json, building_changes.csv"):
        X.check_weights_belong_to_building_file(header, str(tmp_path / "delivered" / "08_redistribution.gpkg"))


def test_a_class_without_a_weight_raises_and_names_the_owners_gate(tmp_path):
    _, weights = _release(tmp_path, rows=["early,18,ok,5.4,fit", "late,18,no_evidence,,none"])
    table, _ = X.read_place_weights(str(weights))
    with pytest.raises(ValueError, match="owner's gate") as error:
        X.class_weights(table, None)
    assert "late" in str(error.value) and "evening" in str(error.value)


def test_an_override_of_an_unknown_class_or_a_negative_weight_raises():
    table = pd.DataFrame({"shift_class": ["early", "late", "evening"], "weight": [5.4, 50.0, 50.0]})
    with pytest.raises(ValueError, match="night"):
        X.class_weights(table, {"night": 3})
    with pytest.raises(ValueError, match="late"):
        X.class_weights(table, {"late": -1})


# --------------------------------------------------------------------------- stage


def _trips_of(person_id, work_class):
    """Two trips (to the own workplace and back) whose stay gives ``work_class``."""
    arrival, departure = {"late": (780, 1260), "early": (330, 840), "evening": (1260, None),
                          "other": (480, 1020)}[work_class]
    back = (departure if departure is not None else 1320) * 60.0
    return [dict(person_id=person_id, trip_index=0, departure_time=arrival * 60.0 - 1800, arrival_time=arrival * 60.0,
                 following_purpose="work", preceding_purpose="home", to_own_workplace=True,
                 is_synthetic_closure=False, followed_by_dropped_leg=False, time_imputed=False, wegkm=10.0),
            dict(person_id=person_id, trip_index=1, departure_time=back, arrival_time=back + 1800,
                 following_purpose="home", preceding_purpose="work", to_own_workplace=False,
                 is_synthetic_closure=work_class == "evening", followed_by_dropped_leg=False, time_imputed=False, wegkm=10.0)]


#: The division shares of the floor tests (made up for the fixture, not the committed Mikrozensus figures): shift 40 %,
#: night 15 % give the floor shares late = early = 0.175 and evening = 0.05 (``site_floors.floor_shares``).
SHARES_TEXT = ("# test fixture\nwz_division,label,survey_year,employees_thousand,share_shift_work_percent,"
               "share_night_work_percent\ntotal,all,2023,100,10.0,4.0\n29,cars,2023,10,40.0,15.0\n")


def _floor_tables(tmp_path, site_divisions=None, pinned=None, directory="floor_tables", site_counts=None):
    """The site table (``{site_id: division}``, default ``plant`` in division 29), the sector shares, the site shift
    shares (``{site_id: (persons in shift systems, of them with night work, denominator)}``, default none) and the
    pinned-sites table (default: the sites of both share tables) in ``tmp_path / directory``; returns their paths."""
    site_divisions = {"plant": "29"} if site_divisions is None else site_divisions
    site_counts = {} if site_counts is None else site_counts
    pinned = sorted(set(site_divisions) | set(site_counts)) if pinned is None else pinned
    tmp_path = tmp_path / directory
    tmp_path.mkdir(exist_ok=True)
    sectors = tmp_path / "site_sectors.csv"
    sectors.write_text("# test fixture\nsite_id,wz_division,sector_source\n"
                       + "".join("%s,%s,test\n" % item for item in sorted(site_divisions.items())))
    shares = tmp_path / "sector_shares.csv"
    shares.write_text(SHARES_TEXT)
    site_shares = tmp_path / "site_shift_shares.csv"
    site_shares.write_text(
        "# test fixture\nsite_id,persons_in_shift_systems,persons_in_night_shift_systems,denominator_persons,"
        "share_shift_work_percent,share_night_work_percent,reference_year_shift_systems,reference_year_denominator,"
        "source\n" + "".join("%s,%d,%d,%d,%.4f,%.4f,2020,2020,test\n"
                             % (site, shift, night, total, 100.0 * shift / total, 100.0 * night / total)
                             for site, (shift, night, total) in sorted(site_counts.items())))
    pinned_path = tmp_path / "pinned_sites.csv"
    pinned_path.write_text("site_id,ags,building_ids,status\n" + "".join("%s,03101000,b,apply\n" % site
                                                                          for site in pinned))
    return {X.KEY_SITE_SECTORS_PATH: str(sectors), X.KEY_SECTOR_SHARES_PATH: str(shares),
            X.KEY_SITE_SHIFT_SHARES_PATH: str(site_shares), X.KEY_SITES_PATH: str(pinned_path)}


def _world(tmp_path, persons, workplaces, *, config=None, site_of=None):
    """Stage inputs. ``persons``: ``(person_id, origin commune, home_x, home_y, location_id, class)``;
    ``workplaces``: ``{location_id: (x, y, is_shift_place, has_place, town)}``; ``site_of``: ``{location_id:
    site_id}`` (default: ``s1`` is the site ``plant``). The floor tables of :func:`_floor_tables` are written and the
    floors are on (the production default) unless ``config`` says otherwise."""
    building, weights = _release(tmp_path)
    site_of = {"s1": "plant"} if site_of is None else site_of
    frame = pd.DataFrame(persons, columns=["person_id", "commune_id", "home_x", "home_y", "location_id", "cls"])
    location = pd.DataFrame([(key,) + value for key, value in workplaces.items()],
                            columns=["location_id", "x", "y", "is_shift_place", "has_place", "town"])
    work = frame.merge(location, on="location_id", how="left")
    df_work = gpd.GeoDataFrame({"person_id": work["person_id"], "commune_id": work["town"],
                                "location_id": work["location_id"]},
                               geometry=[Point(x, y) for x, y in zip(work["x"], work["y"])], crs=CRS)
    df_work.index = pd.RangeIndex(100, 100 + len(df_work))  # the assignment's index is not a RangeIndex from 0
    df_education = pd.DataFrame({"person_id": ["pupil"]})
    homes = gpd.GeoDataFrame({"household_id": "h" + frame["person_id"], "commune_id": frame["commune_id"]},
                             geometry=[Point(x, y) for x, y in zip(frame["home_x"], frame["home_y"])], crs=CRS)
    candidate_persons = pd.DataFrame({"person_id": frame["person_id"], "household_id": "h" + frame["person_id"],
                                      "commune_id": frame["commune_id"], "has_work_trip": True,
                                      "has_education_trip": False})
    trips = pd.DataFrame([trip for pid, cls in zip(frame["person_id"], frame["cls"]) for trip in _trips_of(pid, cls)])
    places = pd.DataFrame({"location_id": location["location_id"], "has_place": location["has_place"],
                           "place_type": np.where(location["is_shift_place"], "production", "other"),
                           "is_shift_place": location["is_shift_place"], "town": location["town"],
                           "site_id": location["location_id"].map(site_of).fillna(P.NO_SITE).to_numpy()})
    commute = {"work": pd.DataFrame({"person_id": frame["person_id"], "commute_distance": 12000.0})}
    stages = {X.WRAPPED_STAGE: (df_work, df_education), X.PLACES_STAGE: places,
              "synthesis.population.trips": trips,
              "synthesis.population.spatial.primary.candidates": {"persons": candidate_persons},
              "synthesis.population.spatial.home.locations": homes,
              "synthesis.population.spatial.commute_distance": commute}
    values = {"data_path": str(tmp_path), "random_seed": 1234, "building_potentials_path": building,
              "taz_work_location_choice": False, "primary_location_far_class_rank": True,
              "primary_location_far_class_min_distance_m": 30000.0, "commute_day_far_threshold_km": 200.0,
              "cds_detour_factor": 1.0, X.KEY_ENABLED: True, X.KEY_WEIGHTS_PATH: str(weights),
              X.KEY_WEIGHT_OVERRIDE: None, X.KEY_SENSITIVITY_WEIGHTS: [1, 10], X.KEY_OPTIMIZE: False,
              # the fixtures of the flows, guards and states are not tuned to the limit; its own test sets it
              X.KEY_MAX_NO_PARTNER_SHARE: 1.0, X.KEY_MAX_UNCLASSIFIED_SHARE: 1.0,
              X.KEY_SITE_FLOORS_ENABLED: True, **_floor_tables(tmp_path, directory="default_floor_tables"),
              X.KEY_SITE_FLOORS_WARN_MIN_CLASS_READ_RATE: 0.5, X.KEY_SITE_FLOORS_WARN_SHORTFALL_RATE: 0.5,
              X.KEY_SITE_FLOORS_WARN_UNPAIRED_RATE: None, X.KEY_SITE_FLOORS_MAX_ITERATIONS: 1000}
    values.update(config or {})
    out_dir = tmp_path / "cache"
    out_dir.mkdir(exist_ok=True)

    def one_argument_config(key):  # synpp's ExecuteContext.config: a second argument must fail here too
        return values[key]

    context = SimpleNamespace(config=one_argument_config, stage=lambda name: stages[name], path=lambda: str(out_dir))
    return context, stages, out_dir


def _forty_persons():
    """Two origin zones of twenty persons each; shift places and ordinary places 3 to 20 km from the homes."""
    workplaces, persons = {}, []
    classes = ["late"] * 4 + ["early"] * 3 + ["evening"] + ["other"] * 12
    for zone_index, zone in enumerate(["03101000", "03103000"]):
        origin = 100000.0 * zone_index
        for i in range(6):
            workplaces["s%d_%d" % (zone_index, i)] = (origin + 4000.0 + 2500.0 * i, 3000.0, True, True, zone)
        for i in range(10):
            workplaces["o%d_%d" % (zone_index, i)] = (origin + 3000.0 + 1800.0 * i, -2000.0, False, True, zone)
        for i, cls in enumerate(classes):
            location = ("s%d_%d" % (zone_index, i % 6)) if cls == "other" and i % 2 == 0 \
                else "o%d_%d" % (zone_index, i % 10)
            location = "s1" if (zone_index, i) == (0, 19) else location  # the one worker of the named site
            persons.append(("p%d_%02d" % (zone_index, i), zone, origin + 300.0 * i, 200.0 * (i % 3), location, cls))
    workplaces["s1"] = (5000.0, 5000.0, True, True, "03101000")
    workplaces["ext"] = (400000.0, 0.0, False, False, "EXT03241001")
    persons.append(("p0_ext", "03101000", 0.0, 0.0, "ext", "late"))
    return persons, workplaces


def test_exchange_keeps_the_flows_between_zones_and_the_facility_loads(tmp_path):
    persons, workplaces = _forty_persons()
    context, stages, out_dir = _world(tmp_path, persons, workplaces)
    before, _ = stages[X.WRAPPED_STAGE]
    after, education = X.execute(context)
    report = json.loads((out_dir / X.REPORT_NAME).read_text())
    assert sum(report["by_class"][c]["pairs"] for c in ("late", "early", "evening")) > 0
    origin = dict(zip([p[0] for p in persons], [p[1] for p in persons]))
    flows = lambda frame: frame.assign(o=frame["person_id"].map(origin)).groupby(["o", "commune_id"]).size()
    assert flows(before).equals(flows(after))
    assert before["location_id"].value_counts().sort_index().equals(after["location_id"].value_counts().sort_index())
    assert after.index.equals(before.index) and after.crs == before.crs
    assert education is stages[X.WRAPPED_STAGE][1]
    for name in ("exchange_diagnostics.csv", "exchange_by_site.csv", "exchange_sensitivity.csv"):
        assert (out_dir / name).is_file()


def test_persons_outside_pairs_are_unchanged(tmp_path):
    persons, workplaces = _forty_persons()
    context, stages, out_dir = _world(tmp_path, persons, workplaces)
    before, _ = stages[X.WRAPPED_STAGE]
    after, _ = X.execute(context)
    moved = before["location_id"].to_numpy() != after["location_id"].to_numpy()
    assert moved.any()
    report = json.loads((out_dir / X.REPORT_NAME).read_text())
    n_pairs = sum(report["by_class"][c]["pairs"] for c in ("late", "early", "evening"))
    assert int(moved.sum()) <= 2 * n_pairs
    kept = ~moved
    assert before[kept].drop(columns="geometry").equals(after[kept].drop(columns="geometry"))
    assert before[kept].geometry.geom_equals(after[kept].geometry).all()
    # the geometry and the destination zone move with the location
    by_location = dict(zip(before["location_id"], zip(before.geometry.x, before["commune_id"])))
    assert all(by_location[loc] == (x, town) for loc, x, town in
               zip(after["location_id"], after.geometry.x, after["commune_id"]))


def test_commute_day_states_are_identical_with_the_exchange_on_and_off(tmp_path):
    # A far threshold of 12 km lies inside the fixture's distances (3 to 17 km), so the far branch of draw_states runs
    # and the exchange has to keep the side of it.
    far = {"commute_day_far_threshold_km": 12.0}
    persons, workplaces = _forty_persons()
    context_on, stages, _ = _world(tmp_path, persons, workplaces, config=far)
    work_on, _ = X.execute(context_on)
    context_off, _, _ = _world(tmp_path, persons, workplaces, config={X.KEY_ENABLED: False, **far})
    work_off, _ = X.execute(context_off)
    assert not work_on["location_id"].equals(work_off["location_id"])  # the exchange did move people
    homes = stages["synthesis.population.spatial.home.locations"]
    persons_frame = stages["synthesis.population.spatial.primary.candidates"]["persons"]
    donors = state.donor_distance_class_from_trips(stages["synthesis.population.trips"].assign(wegkm=3.0))
    table = pd.DataFrame({"distance_class": list(COMMUTE_CLASS_LABELS),
                          "share_at_workplace": [0.9, 0.2, 0.2, 0.2, 0.2, 0.2]})
    results = []
    for work in (work_on, work_off):
        assigned = state.assigned_distance_class(work, homes, persons_frame[["person_id", "household_id"]], 1.0)
        workers = assigned.merge(donors[["person_id", "donor_distance_class"]], on="person_id", how="left")
        frame, _ = state.draw_states(workers, table, np.random.RandomState(1234 + state.COMMUTE_DAY_SEED_OFFSET),
                                     far_threshold_km=12.0, absent_share_far=1.0, escort_persons=set())
        results.append(frame.merge(assigned[["person_id", "assigned_distance_class"]], on="person_id"))
    assert results[0]["redraw_eligible"].any()
    assert results[0]["reason"].eq("absent_far").any()  # the far branch ran
    assert results[0].equals(results[1])


def test_workers_without_a_stay_at_their_own_workplace_are_counted_as_other(tmp_path):
    persons, workplaces = _forty_persons()
    context, stages, out_dir = _world(tmp_path, persons, workplaces)
    trips = stages["synthesis.population.trips"]
    trips.loc[trips["person_id"].isin(["p0_08", "p1_08"]), "to_own_workplace"] = False  # business trips only
    X.execute(context)
    report = json.loads((out_dir / X.REPORT_NAME).read_text())
    assert report["unclassified"] == {"workers_with_place": 40, "without_stay_at_own_workplace": 2, "share": 0.05,
                                      "without_any_trip": 0, "without_trip_to_own_workplace": 2,
                                      "with_censored_stay": 0, "with_unreadable_time": 0, "limit": 1.0}
    unclassified = report["unclassified"]
    assert sum(unclassified[part] for part in ('without_any_trip', 'without_trip_to_own_workplace', 'with_censored_stay', 'with_unreadable_time')) == unclassified["without_stay_at_own_workplace"]


def test_a_worker_without_a_classified_stay_is_other_and_counted_by_cause(tmp_path):
    # The trip build dropped the closing leg of p0_08's stay (followed_by_dropped_leg): the stay is censored as in
    # the PopulationSim seed. p1_08's arrival time is unreadable. Both are `other`, each counted under its cause.
    persons, workplaces = _forty_persons()
    context, stages, out_dir = _world(tmp_path, persons, workplaces)
    trips = stages["synthesis.population.trips"]
    trips.loc[(trips["person_id"] == "p0_08") & trips["to_own_workplace"], "followed_by_dropped_leg"] = True
    trips.loc[(trips["person_id"] == "p1_08") & trips["to_own_workplace"], "arrival_time"] = np.nan
    X.execute(context)
    report = json.loads((out_dir / X.REPORT_NAME).read_text())
    assert report["unclassified"] == {"workers_with_place": 40, "without_stay_at_own_workplace": 2, "share": 0.05,
                                      "without_any_trip": 0, "without_trip_to_own_workplace": 0,
                                      "with_censored_stay": 1, "with_unreadable_time": 1, "limit": 1.0}
    unclassified = report["unclassified"]
    assert sum(unclassified[part] for part in ('without_any_trip', 'without_trip_to_own_workplace', 'with_censored_stay', 'with_unreadable_time')) == unclassified["without_stay_at_own_workplace"]


def test_a_broken_join_of_the_trip_table_raises(tmp_path):
    persons, workplaces = _forty_persons()
    context, stages, _ = _world(tmp_path, persons, workplaces, config={X.KEY_MAX_UNCLASSIFIED_SHARE: 0.5})
    trips = stages["synthesis.population.trips"]
    trips["person_id"] = "x" + trips["person_id"]  # another id convention: nobody joins
    with pytest.raises(ValueError, match=X.KEY_MAX_UNCLASSIFIED_SHARE) as error:
        X.execute(context)
    assert "40 of 40 workers with a place" in str(error.value)


def test_switch_off_returns_the_wrapped_output_unchanged(tmp_path):
    persons, workplaces = _forty_persons()
    context, stages, _ = _world(tmp_path, persons, workplaces, config={X.KEY_ENABLED: False})
    work, education = X.execute(context)
    assert work is stages[X.WRAPPED_STAGE][0] and education is stages[X.WRAPPED_STAGE][1]


def test_the_stage_raises_when_too_many_of_a_class_find_no_partner(tmp_path):
    # Four late persons at ordinary places, all commuting 12 to 12.5 km (one cell); four shift places 13 to 16 km from
    # the homes of l1 and l2, held by o1 to o4. l3 and l4 live 40 km to the west: every shift slot is out of their
    # band. The late weight of 1e6 makes the draw of the four shift slots practically certain. Half the late persons
    # are left without a partner.
    workplaces = {"a": (12000.0, 0.0, False, True, "z"), "b": (12500.0, 0.0, False, True, "z"),
                  "c": (-28000.0, 0.0, False, True, "z"), "d": (-27500.0, 0.0, False, True, "z")}
    workplaces.update({"p%d" % i: (12000.0 + 1000.0 * i, 0.0, True, True, "z") for i in range(1, 5)})
    persons = [("l1", "z", 0.0, 0.0, "a", "late"), ("l2", "z", 0.0, 100.0, "b", "late"),
               ("l3", "z", -40000.0, 0.0, "c", "late"), ("l4", "z", -40000.0, 100.0, "d", "late")]
    persons += [("o%d" % i, "z", 0.0, 100.0 + 100.0 * i, "p%d" % i, "other") for i in range(1, 5)]
    context, _, out_dir = _world(tmp_path, persons, workplaces,
                                 config={X.KEY_WEIGHT_OVERRIDE: {"late": 1e6}, X.KEY_MAX_NO_PARTNER_SHARE: 0.30})
    with pytest.raises(ValueError, match="late") as error:
        X.execute(context)
    assert "of class late with a place" in str(error.value)
    assert "'z|1|near': 2" in str(error.value)  # the cell list: zone z, band 10-25 km, near side, two open persons
    report = json.loads((out_dir / X.REPORT_NAME).read_text())  # written before the stage stops
    assert report["by_class"]["late"]["no_partner"] == 2 and report["by_class"]["late"]["pairs"] == 2
    assert report["by_class"]["late"]["no_partner_distance_rules"] == 2
    context, _, _ = _world(tmp_path, persons, workplaces,
                           config={X.KEY_WEIGHT_OVERRIDE: {"late": 1e6}, X.KEY_MAX_NO_PARTNER_SHARE: 0.6})
    X.execute(context)


def test_the_sensitivity_weights_change_no_workplace(tmp_path):
    persons, workplaces = _forty_persons()
    context, _, out_dir = _world(tmp_path, persons, workplaces)
    with_sensitivity, _ = X.execute(context)
    sensitivity = pd.read_csv(out_dir / "exchange_sensitivity.csv")
    assert set(sensitivity["scenario"]) == {"no_exchange", "weights_in_use", "late_evening_weight_1",
                                            "late_evening_weight_10"}
    context, _, _ = _world(tmp_path, persons, workplaces, config={X.KEY_SENSITIVITY_WEIGHTS: []})
    without, _ = X.execute(context)
    assert with_sensitivity.drop(columns="geometry").equals(without.drop(columns="geometry"))
    assert with_sensitivity.geometry.geom_equals(without.geometry).all()


def test_the_site_table_names_the_persons_before_and_after(tmp_path):
    persons, workplaces = _forty_persons()
    context, _, out_dir = _world(tmp_path, persons, workplaces)
    X.execute(context)
    by_site = pd.read_csv(out_dir / "exchange_by_site.csv")
    assert {"site", "town_place_type", "ends_at_ordinary_place"} <= set(by_site["grouping"])
    town = by_site[by_site["grouping"] == "town_place_type"]
    assert town["persons_before"].sum() == town["persons_after"].sum() == 40  # every person at a place, once
    site = by_site[by_site["grouping"] == "site"]
    assert set(site["site_id"]) <= {"plant"}
    diagnostics = pd.read_csv(out_dir / "exchange_diagnostics.csv")
    metrics = diagnostics.pivot_table(index=["section", "group"], columns="metric", values="value")
    late = metrics.loc[("class", "late")]
    assert late["at_shift_places_after"] > late["at_shift_places_before"]
    assert 0.0 < late["expected_share_free_draw"] <= 1.0
    out = metrics.loc["out_commuters"]
    assert (out["persons_before"] == out["persons_after"]).all() and out.loc["late", "persons_before"] == 1


def test_the_stage_declares_its_keys_with_one_default_each():
    declared, stages = {}, []

    def config(key, default=None):  # the configure() form: a key with its default
        declared[key] = default
        return default

    X.configure(SimpleNamespace(config=config, stage=lambda name, **kw: stages.append(name)))
    assert declared[X.KEY_ENABLED] is True and declared[X.KEY_WEIGHT_OVERRIDE] is None
    assert declared[X.KEY_MAX_NO_PARTNER_SHARE] == 0.30 and declared[X.KEY_SENSITIVITY_WEIGHTS] == [1, 10]
    assert declared[X.KEY_MAX_UNCLASSIFIED_SHARE] == 0.5
    assert declared[state_stage.KEY_FAR_THRESHOLD_KM] == state_stage.DEFAULT_FAR_THRESHOLD_KM
    assert declared[state_stage.KEY_DETOUR] == state_stage.DEFAULT_DETOUR_FACTOR
    assert declared["building_potentials_path"] == S.DEFAULT_BUILDING_POTENTIALS_PATH
    assert X.WRAPPED_STAGE in stages and X.PLACES_STAGE in stages
    assert declared[X.KEY_SITE_FLOORS_ENABLED] is True
    assert declared[X.KEY_SITE_SECTORS_PATH] == os.path.join("braunschweig", "svb", "shift_site_sectors.csv")
    assert declared[X.KEY_SECTOR_SHARES_PATH] == os.path.join("braunschweig", "svb",
                                                              "mikrozensus_shift_work_by_division.csv")
    assert declared[X.KEY_SITE_SHIFT_SHARES_PATH] == os.path.join("braunschweig", "svb", "shift_site_shift_shares.csv")
    # the pinned-sites table of the unknown-site check: the same key and default as the places stage
    assert X.KEY_SITES_PATH == S.KEY_SITES_PATH and declared[X.KEY_SITES_PATH] == S.DEFAULT_SITES_PATH
    assert [declared[key] for key in (X.KEY_SITE_FLOORS_WARN_MIN_CLASS_READ_RATE, X.KEY_SITE_FLOORS_WARN_SHORTFALL_RATE,
                                      X.KEY_SITE_FLOORS_WARN_UNPAIRED_RATE, X.KEY_SITE_FLOORS_MAX_ITERATIONS)] == \
        [0.5, 0.5, None, F.DEFAULT_MAX_ITERATIONS]
    assert F.DEFAULT_MAX_ITERATIONS == 1000


# --------------------------------------------------------------------------- floors of the shift sites (#709 part 2)


def _with_site(workers, site_of):
    """``workers`` with a ``site_id`` column from ``{location_id: site_id}`` (``places.NO_SITE`` elsewhere)."""
    return workers.assign(site_id=workers["location_id"].map(site_of).fillna(P.NO_SITE).to_numpy())


def _cell(workers):
    cells = E.prepare_workers(workers, **KW)["cell"].unique()
    assert len(cells) == 1
    return cells[0]


def _reservations(rows):
    return pd.DataFrame(rows, columns=["cell", "shift_class", "site_id", "reserved"])


def _plant_cell(n_late=3, n_site=5, n_ordinary=40):
    """One cell: ``n_late`` late persons at ordinary places of weight 0 for late, ``n_site`` slots of the site
    ``plant`` and ``n_ordinary`` ordinary slots, all held by class other with a late weight of 1. Homes 0 to 1 km
    from the origin, workplaces 12 to 20 km: every swap keeps the band 10-25 km."""
    rows = [("l%d" % i, "z", "a%d" % i, "late", 100.0 * i, 12000.0 + 10.0 * i, 0.0, 1.0, 1.0) for i in range(n_late)]
    rows += [("s%02d" % i, "z", "pl%d" % i, "other", 300.0 + 10.0 * i, 15000.0 + 10.0 * i, 1.0, 1.0, 1.0)
             for i in range(n_site)]
    rows += [("o%02d" % i, "z", "q%d" % i, "other", 500.0 + 10.0 * i, 13000.0 + 100.0 * i, 1.0, 1.0, 1.0)
             for i in range(n_ordinary)]
    return _with_site(_rows(rows), {"pl%d" % i: "plant" for i in range(n_site)})


def test_reserved_slots_are_drawn_first():
    workers = _plant_cell()
    reservations = _reservations([(_cell(workers), "late", "plant", 3)])
    at_site_without = []
    for seed in range(10):
        pairs = E.exchange_pairs(workers, random_seed=seed, site_reservations=reservations, **KW)
        after = E.final_locations(workers, pairs)
        assert set(after.loc[["l0", "l1", "l2"]]) <= {"pl%d" % i for i in range(5)}
        assert pairs.attrs["reserved"][["reserved", "drawn", "paired"]].values.tolist() == [[3, 3, 3]]
        free = E.final_locations(workers, E.exchange_pairs(workers, random_seed=seed, **KW))
        at_site_without.append(int(free.loc[["l0", "l1", "l2"]].str.startswith("pl").sum()))
    assert max(at_site_without) < 3  # positive control: the free draw does not put all three at the site


def test_reserved_slots_are_paired_before_other_drawn_slots():
    # l1 and l2 seek; the reservation of 1 draws the site slot s1, the free draw the ordinary slot o1 (the only other
    # candidate with a positive late weight). Both partners fit l1 only (l2 lives 40 km west: every new commute of
    # l2 leaves its band). In today's order o1 (person id before s1) would take l1 and leave the site slot empty.
    workers = _with_site(_rows([("l1", "z", "a", "late", 0.0, 12000.0, 0.0, 1.0, 1.0),
                                ("l2", "z", "b", "late", -40000.0, -28000.0, 0.0, 1.0, 1.0),
                                ("o1", "z", "q", "other", 100.0, 15000.0, 1.0, 1.0, 1.0),
                                ("s1", "z", "pl", "other", 200.0, 16000.0, 1.0, 1.0, 1.0)]), {"pl": "plant"})
    without = E.exchange_pairs(workers, random_seed=1234, **KW)
    assert without[["person_id_a", "person_id_b"]].values.tolist() == [["l1", "o1"]]  # today's order
    reservations = _reservations([(_cell(workers), "late", "plant", 1)])
    pairs = E.exchange_pairs(workers, random_seed=1234, site_reservations=reservations, **KW)
    assert pairs[["person_id_a", "person_id_b", "shift_class"]].values.tolist() == [["l1", "s1", "late"]]
    assert pairs.attrs["reserved"][["drawn", "paired"]].values.tolist() == [[1, 1]]
    assert pairs.attrs["no_partner"][["person_id", "reason"]].values.tolist() == [["l2", E.REASON_DISTANCE_RULES]]


def test_a_holder_already_at_the_site_keeps_a_reserved_slot():
    # h0 (late) already works at the site; l0 and l1 (late) work at ordinary places of late weight 0. The reservation
    # of 2 at the site takes h0's own slot first (no draw), then one of the site's other slots s00..s02. The remaining
    # 3 - 2 = 1 slot is drawn among the rest. h0 stays (no seeker, no partner); l0 takes the reserved slot (offered
    # first), l1 the slot of the remaining draw.
    rows = [("h0", "z", "ph", "late", 0.0, 15000.0, 1.0, 1.0, 1.0),
            ("l0", "z", "a0", "late", 100.0, 12000.0, 0.0, 1.0, 1.0),
            ("l1", "z", "a1", "late", 200.0, 12100.0, 0.0, 1.0, 1.0)]
    rows += [("s%02d" % i, "z", "pl%d" % i, "other", 300.0 + 10.0 * i, 15100.0 + 10.0 * i, 1.0, 1.0, 1.0)
             for i in range(3)]
    rows += [("o%02d" % i, "z", "q%d" % i, "other", 500.0 + 10.0 * i, 13000.0 + 100.0 * i, 1.0, 1.0, 1.0)
             for i in range(10)]
    site_of = {"ph": "plant", **{"pl%d" % i: "plant" for i in range(3)}}
    workers = _with_site(_rows(rows), site_of)
    reservations = _reservations([(_cell(workers), "late", "plant", 2)])
    site_partners = {"s00", "s01", "s02"}
    for seed in range(10):
        pairs = E.exchange_pairs(workers, random_seed=seed, site_reservations=reservations, **KW)
        assert pairs.attrs["drawn_stays"].values.tolist() == [["h0", "late"]]
        assert "h0" not in _paired(pairs)
        by_seeker = dict(zip(pairs["person_id_a"], pairs["person_id_b"]))
        assert set(by_seeker) == {"l0", "l1"} and by_seeker["l0"] in site_partners
        assert pairs.attrs["reserved"][["reserved", "drawn", "paired"]].values.tolist() == [[2, 2, 2]]
        cells = pairs.attrs["cells"].set_index("shift_class").loc["late"]
        # 2 reserved (h0 and one site slot) + 1 drawn for the remaining person; h0 stays, two pairs, nobody open
        assert cells[["persons", "drawn_slots", "stays", "pairs", "open"]].tolist() == [3, 3, 1, 2, 0]
    # A reservation of 1 with two holders at the site is cut to the first own slot (by person_id): h0 is reserved,
    # h1 only competes in the remaining draw.
    rows_two = [("h1", "z", "ph1", "late", 50.0, 15050.0, 1.0, 1.0, 1.0)] + rows
    workers_two = _with_site(_rows(rows_two), {"ph1": "plant", **site_of})
    one = _reservations([(_cell(workers_two), "late", "plant", 1)])
    for seed in range(10):
        pairs = E.exchange_pairs(workers_two, random_seed=seed, site_reservations=one, **KW)
        assert pairs.attrs["reserved"][["reserved", "drawn", "paired"]].values.tolist() == [[1, 1, 1]]
        assert "h0" in set(pairs.attrs["drawn_stays"]["person_id"]) and "h0" not in _paired(pairs)
        assert pairs.attrs["cells"].set_index("shift_class").loc["late", "drawn_slots"] == 4


def test_site_count_does_not_depend_on_the_exchange_seed():
    workers = _plant_cell(n_late=4, n_site=6, n_ordinary=20)
    reservations = _reservations([(_cell(workers), "late", "plant", 3)])
    pairs_by_seed = [E.exchange_pairs(workers, random_seed=seed, site_reservations=reservations, **KW)
                     for seed in range(8)]
    assert all(p.attrs["reserved"]["paired"].tolist() == [3] for p in pairs_by_seed)
    assert all(p.attrs["no_partner"].empty for p in pairs_by_seed)
    assert len({tuple(sorted(p["person_id_b"])) for p in pairs_by_seed}) > 1  # the seed still moves the free draw


def test_a_cell_without_reservation_keeps_todays_draw():
    first = _plant_cell(n_late=3, n_site=5, n_ordinary=10)
    second = first.assign(person_id="y" + first["person_id"], origin_zone="y")
    workers = pd.concat([first, second], ignore_index=True)
    reservations = _reservations([(_cell(first), "late", "plant", 2)])
    for seed in range(5):
        today = E.exchange_pairs(workers, random_seed=seed, **KW)
        with_floors = E.exchange_pairs(workers, random_seed=seed, site_reservations=reservations, **KW)
        in_y = lambda frame, column: frame[frame[column].str.startswith("y")].reset_index(drop=True)
        assert in_y(with_floors, "person_id_a").equals(in_y(today, "person_id_a"))
        assert in_y(with_floors.attrs["drawn_stays"], "person_id").equals(in_y(today.attrs["drawn_stays"], "person_id"))
        # None and an empty reservation table are today's run in every cell
        empty = E.exchange_pairs(workers, random_seed=seed, site_reservations=_reservations([]), **KW)
        assert empty.equals(today) and empty.attrs["cells"].equals(today.attrs["cells"])


def test_cell_supply_counts_holders_and_the_slots_at_sites():
    workers = _plant_cell(n_late=2, n_site=3, n_ordinary=4)
    workers.loc[workers["person_id"] == "l1", "location_id"] = "pl9"  # one late person works at the site
    workers = _with_site(workers.drop(columns="site_id"), {"pl0": "plant", "pl1": "plant", "pl2": "plant",
                                                            "pl9": "plant"})
    workers.loc[workers["person_id"] == "l1", "weight_late"] = 1.0
    workers.loc[workers["person_id"] == "s02", "weight_late"] = 0.0  # a zero late weight still serves early
    assert E.NO_SITE == P.NO_SITE  # the copy in the pure rules
    holders, own, other = E.cell_supply(workers, **KW)
    cell = _cell(workers)
    assert holders.values.tolist() == [[cell, "late", 2]]
    assert own.values.tolist() == [[cell, "late", "plant", 1]]
    assert other.values.tolist() == [[cell, "plant", 3]]


@pytest.mark.parametrize("floor, n_site", [(10, 30), (5, 20)], ids=["floors_10_of_30_slots", "floors_5_of_20_slots"])
def test_the_reserved_slots_of_every_class_are_drawn(floor, n_site):
    # One cell, twice `floor` persons of each shift class at ordinary places and `n_site` free slots of the site held
    # by class other, weights of the committed pilot fit at shift places (evening and late 50, early 5.4; 1 elsewhere).
    # The allocation gives every class its floor. The weighted draw of the persons beyond the floor of an earlier
    # class must not take the free site slots that a later class's reservation needs (early comes last): every
    # reserved slot is drawn and paired.
    weight = {"evening": 50.0, "late": 50.0, "early": 5.4}
    rows = []
    for c, name in enumerate(("evening", "late", "early")):
        rows += [("%s%02d" % (name[:2], i), "z", "%s_place%d" % (name, i), name, 100.0 * c + 10.0 * i,
                  12000.0 + 100.0 * c + 10.0 * i, 1.0, 1.0, 1.0) for i in range(2 * floor)]
    rows += [("s%02d" % i, "z", "pl%d" % i, "other", 400.0 + 10.0 * i, 15000.0 + 10.0 * i, weight["late"],
              weight["early"], weight["evening"]) for i in range(n_site)]
    rows += [("o%02d" % i, "z", "q%d" % i, "other", 700.0 + 10.0 * i, 13000.0 + 50.0 * i, 1.0, 1.0, 1.0)
             for i in range(60)]
    workers = _with_site(_rows(rows), {"pl%d" % i: "plant" for i in range(n_site)})
    floors = pd.DataFrame({"site_id": "plant", "shift_class": ["evening", "late", "early"], "floor_persons": floor})
    reservations = F.allocate_site_floors(*E.cell_supply(workers, **KW), floors)
    assert reservations.groupby("shift_class")["reserved"].sum().to_dict() == {"early": floor, "evening": floor,
                                                                               "late": floor}
    # the diagnostic counts what evening can choose from: its 2 * floor own slots, the site and the 60 ordinary
    # slots, without the 2 * floor site slots held back for late and early
    cells = E.exchange_pairs(workers, random_seed=0, site_reservations=reservations, **KW).attrs["cells"]
    assert cells.set_index("shift_class").loc["evening", "serviceable_positive_slots"] == n_site + 60
    for seed in range(20):
        result = E.exchange_pairs(workers, random_seed=seed, site_reservations=reservations, **KW).attrs["reserved"]
        assert (result["drawn"] == result["reserved"]).all() and (result["paired"] == result["reserved"]).all(), \
            (seed, result.to_dict("records"))


def _plant_world(tmp_path, *, config=None, site_divisions=None, pinned=None, site_counts=None, late_home_x=0.0):
    """One origin zone: four late persons at ordinary places, ten other persons at the site ``plant`` (shift places
    pl0..pl9) and ten at shift places outside any site (q0..q9); homes 0 to 1 km from the origin, workplaces 12 to
    20 km. With the shares of :data:`SHARES_TEXT` the base of 10 gives the floors late 2, early 2, evening 1.
    ``site_counts``: the site shift shares of :func:`_floor_tables`. ``late_home_x``: shifts the homes and the
    workplaces of the late persons together (their own commute stays 12 to 13 km)."""
    workplaces = {"a%d" % i: (late_home_x + 12000.0 + 300.0 * i, 0.0, False, True, "03101000") for i in range(4)}
    workplaces.update({"pl%d" % i: (15000.0 + 200.0 * i, 500.0, True, True, "03101000") for i in range(10)})
    workplaces.update({"q%d" % i: (13000.0 + 400.0 * i, -500.0, True, True, "03103000") for i in range(10)})
    persons = [("l%d" % i, "03101000", late_home_x + 100.0 * i, 0.0, "a%d" % i, "late") for i in range(4)]
    persons += [("s%d" % i, "03101000", 50.0 * i, 200.0, "pl%d" % i, "other") for i in range(10)]
    persons += [("q%d" % i, "03101000", 60.0 * i, 400.0, "q%d" % i, "other") for i in range(10)]
    tables = _floor_tables(tmp_path, site_divisions, pinned, site_counts=site_counts)
    return _world(tmp_path, persons, workplaces, config={**tables, **(config or {})},
                  site_of={"pl%d" % i: "plant" for i in range(10)})


def _golden(name):
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "shift_exchange_off_golden", name)


def _assert_table_equal(actual: pd.DataFrame, expected: pd.DataFrame):
    """Text and integer columns exactly; floats to 1e-12 relative (the last bit of a float may differ between the
    platform that wrote the golden and the one that reads it; any change of behaviour moves far more)."""
    pd.testing.assert_frame_equal(actual.reset_index(drop=True), expected.reset_index(drop=True), check_exact=False,
                                  rtol=1e-12, atol=0.0)


def _assert_json_equal(actual, expected, path="report"):
    if isinstance(expected, dict):
        assert isinstance(actual, dict) and set(actual) == set(expected), path
        for key in expected:
            _assert_json_equal(actual[key], expected[key], path + "." + key)
    elif isinstance(expected, list):
        assert isinstance(actual, list) and len(actual) == len(expected), path
        for index, (a, e) in enumerate(zip(actual, expected)):
            _assert_json_equal(a, e, "%s[%d]" % (path, index))
    elif isinstance(expected, float):
        assert actual == pytest.approx(expected, rel=1e-12, abs=0.0), path
    else:
        assert actual == expected and type(actual) is type(expected), path


def test_floors_off_is_byte_identical(tmp_path):
    # The golden was written by tests/fixtures/make_shift_exchange_off_golden.py at the commit before the floors
    # (committed on its own). The floor tables point at missing files: with the switch off the stage never reads them.
    from tests.fixtures.make_shift_exchange_off_golden import REPORT_FILES, work_table
    persons, workplaces = _forty_persons()
    missing = str(tmp_path / "missing.csv")
    context, _, out_dir = _world(tmp_path, persons, workplaces, config={
        X.KEY_SITE_FLOORS_ENABLED: False, X.KEY_SITE_SECTORS_PATH: missing, X.KEY_SECTOR_SHARES_PATH: missing,
        X.KEY_SITE_SHIFT_SHARES_PATH: missing, X.KEY_SITES_PATH: missing})
    work, _ = X.execute(context)
    read = lambda path: pd.read_csv(path, dtype={"commune_id": str, "group": str, "town": str})
    _assert_table_equal(work_table(work), read(_golden("work.csv")))
    for name in REPORT_FILES:
        if name.endswith(".json"):
            with open(_golden(name), encoding="utf-8") as handle:
                _assert_json_equal(json.loads((out_dir / name).read_text()), json.load(handle))
        else:
            _assert_table_equal(read(out_dir / name), read(_golden(name)))
    assert not (out_dir / X.SITE_FLOORS_NAME).exists()


def test_flows_and_loads_are_kept_with_floors(tmp_path):
    context, stages, out_dir = _plant_world(tmp_path)
    before, _ = stages[X.WRAPPED_STAGE]
    after, _ = X.execute(context)  # the stage's own guards (flows, loads, rows outside pairs, bands) pass
    origin = dict(zip(stages["synthesis.population.spatial.primary.candidates"]["persons"]["person_id"],
                      stages["synthesis.population.spatial.primary.candidates"]["persons"]["commune_id"]))
    flows = lambda frame: frame.assign(o=frame["person_id"].map(origin)).groupby(["o", "commune_id"]).size()
    assert flows(before).equals(flows(after))
    assert before["location_id"].value_counts().sort_index().equals(after["location_id"].value_counts().sort_index())
    late = after[after["person_id"].str.startswith("l")]
    assert late["location_id"].str.startswith("pl").sum() >= 2  # the late floor of the plant is reached


def test_floor_report_names_floor_reserved_and_shortfall(tmp_path):
    context, _, out_dir = _plant_world(tmp_path)
    X.execute(context)
    table = pd.read_csv(out_dir / X.SITE_FLOORS_NAME, dtype={"id": str, "wz_division": str})
    site = table[table["grouping"] == "site"].set_index("shift_class")
    assert set(site["id"]) == {"plant"}
    assert set(site["share_source"]) == {"division"} and set(site["wz_division"]) == {"29"}
    assert site.loc["late", ["floor_persons", "reserved", "drawn", "paired", "shortfall", "paired_shortfall",
                             "binding", "floor_cut"]].tolist() == [2, 2, 2, 2, 0, 0, "none", False]
    assert site.loc["late", "floor_share"] == pytest.approx(0.175) and site.loc["late", "base_persons"] == 10
    assert site.loc["late", "persons_before"] == 0 and site.loc["late", "persons_after"] >= 2
    # no early or evening person lives in the cell: the floor stays open and is named
    assert site.loc["early", ["floor_persons", "reserved", "shortfall", "paired_shortfall", "binding"]].tolist() == \
        [2, 0, 2, 2, "supply"]
    assert site.loc["evening", ["floor_persons", "shortfall"]].tolist() == [1, 1]
    town = table[table["grouping"] == "town"]
    late_town = town[town["shift_class"] == "late"]
    assert late_town["persons_before"].sum() == late_town["persons_after"].sum() == 4
    assert late_town["persons_without_floors"].sum() == 4
    report = json.loads((out_dir / X.REPORT_NAME).read_text())
    floors = report["site_floors"]
    assert set(floors["digests"]) == {"site_sectors_table", "sector_shares_table", "site_shift_shares_table"}
    assert all(len(value) == 64 for value in floors["digests"].values())
    assert floors["sites_without_workers"] == [] and floors["sensitivity_with_the_same_reservations"] is True
    # a weight of 0 for late: the stage reserves nothing for late
    context, _, out_dir = _plant_world(tmp_path, config={X.KEY_WEIGHT_OVERRIDE: {"late": 0}})
    X.execute(context)
    table = pd.read_csv(out_dir / X.SITE_FLOORS_NAME, dtype={"id": str})
    late = table[(table["grouping"] == "site") & (table["shift_class"] == "late")].iloc[0]
    assert (late["reserved"], late["binding"]) == (0, X.BINDING_CLASS_WEIGHT_ZERO)


@pytest.mark.parametrize("tables, named", [
    (dict(site_divisions={"plant": "29", "ghost": "29"}, pinned=["plant"]), "ghost"),  # unknown, site table
    (dict(site_counts={"ghost": (10, 5, 20)}, pinned=["plant"]), "ghost"),            # unknown, site shift shares
    (dict(site_counts={"plant": (10, 5, 20)}, pinned=["plant"]), "plant"),            # in both share tables
], ids=["site_table", "site_shift_shares", "both_tables"])
def test_unknown_floor_site_raises(tmp_path, tables, named):
    context, _, _ = _plant_world(tmp_path, **tables)
    with pytest.raises(ValueError, match=named):
        X.execute(context)


def test_reserved_slots_without_a_person_are_reported_and_warned(tmp_path, caplog):
    # The late persons live 40 km west of the plant (their own commute stays 12 to 13 km): every swap onto a reserved
    # slot leaves their band, so both reserved late slots end without a late person.
    # Unset, the threshold is a third of the configured no-partner limit (1.0 in the fixture); set explicitly, it
    # wins. 2 of 2 reserved late slots stay empty: 1.0 >= both thresholds, also the explicit 1.0 (>=, like the
    # stage's other warnings).
    cases = (({}, 1.0 / 3.0), ({X.KEY_SITE_FLOORS_WARN_UNPAIRED_RATE: 1.0}, 1.0))
    for config, expected_threshold in cases:
        caplog.clear()
        context, _, out_dir = _plant_world(tmp_path, late_home_x=-40000.0, config=config)
        with caplog.at_level("WARNING", logger=X.__name__):
            X.execute(context)
        table = pd.read_csv(out_dir / X.SITE_FLOORS_NAME, dtype={"id": str})
        late = table[(table["grouping"] == "site") & (table["shift_class"] == "late")].iloc[0]
        assert late[["reserved", "drawn", "paired", "shortfall", "paired_shortfall"]].tolist() == [2, 2, 0, 0, 2]
        thresholds = json.loads((out_dir / X.REPORT_NAME).read_text())["site_floors"]["thresholds"]
        assert thresholds["warn_unpaired_rate"] == pytest.approx(expected_threshold)
        assert any(X.KEY_SITE_FLOORS_WARN_UNPAIRED_RATE in record.getMessage() and "late" in record.getMessage()
                   for record in caplog.records)
    # the derived threshold follows the configured no-partner limit, not a fixed 0.10 (0.6 / 3 = 0.2); a stage run
    # with a limit below 1 would stop on the persons without a partner of this fixture, so the rule is read directly
    values = {X.KEY_SITE_FLOORS_WARN_MIN_CLASS_READ_RATE: 0.5, X.KEY_SITE_FLOORS_WARN_SHORTFALL_RATE: 0.5,
              X.KEY_SITE_FLOORS_WARN_UNPAIRED_RATE: None, X.KEY_SITE_FLOORS_MAX_ITERATIONS: 1000}
    assert X._floor_thresholds(SimpleNamespace(config=lambda key: values[key]), 0.6)["warn_unpaired_rate"] == \
        pytest.approx(0.2)


def test_a_site_with_own_shift_counts_takes_its_floor_from_them(tmp_path):
    # 10 of 20 persons in shift systems, 5 with night work: evening 0.25 / 3, late = early = 0.125 + 0.25 / 3; the base
    # of 10 gives the floors evening 1 (0.83 rounded) and late = early 2 (2.08 rounded).
    context, _, out_dir = _plant_world(tmp_path, site_divisions={}, site_counts={"plant": (10, 5, 20)})
    X.execute(context)
    table = pd.read_csv(out_dir / X.SITE_FLOORS_NAME, dtype={"id": str, "wz_division": str}, keep_default_na=False)
    site = table[table["grouping"] == "site"].set_index("shift_class")
    assert set(site["share_source"]) == {"site"} and set(site["wz_division"]) == {""}
    assert site["floor_share"].astype(float).to_dict() == pytest.approx(
        {"evening": 0.25 / 3, "late": 0.125 + 0.25 / 3, "early": 0.125 + 0.25 / 3})
    # whole numbers are written as such although the town rows leave the column empty
    assert site["floor_persons"].to_dict() == {"evening": "1", "late": "2", "early": "2"}


def test_validate_digests_the_three_floor_tables_only_with_the_floors_on(tmp_path):
    building, weights = _release(tmp_path)
    tables = _floor_tables(tmp_path, site_counts={"mill": (10, 5, 20)})
    values = {X.KEY_ENABLED: True, "data_path": str(tmp_path), X.KEY_WEIGHTS_PATH: str(weights),
              "building_potentials_path": building, X.KEY_SITE_FLOORS_ENABLED: True, **tables}
    context = SimpleNamespace(config=lambda key: values[key])
    files = X.validate(context)["files"]
    assert {name: files[name] for name in X.FLOOR_TABLE_NAMES} == {
        "site_sectors_table": synpp_tokens.text_file_sha256(tables[X.KEY_SITE_SECTORS_PATH]),
        "sector_shares_table": synpp_tokens.text_file_sha256(tables[X.KEY_SECTOR_SHARES_PATH]),
        "site_shift_shares_table": synpp_tokens.text_file_sha256(tables[X.KEY_SITE_SHIFT_SHARES_PATH])}
    # an unknown site of the site shift shares stops the DAG build
    _floor_tables(tmp_path, site_counts={"mill": (10, 5, 20)}, pinned=["plant"])
    with pytest.raises(ValueError, match="mill"):
        X.validate(context)
    values[X.KEY_SITE_FLOORS_ENABLED] = False
    assert not set(X.validate(context)["files"]) & set(X.FLOOR_TABLE_NAMES)


def test_the_stage_runs_when_a_floor_site_has_no_worker(tmp_path):
    context, _, out_dir = _plant_world(tmp_path, site_divisions={"plant": "29", "hospital": "29"})
    X.execute(context)
    report = json.loads((out_dir / X.REPORT_NAME).read_text())
    assert report["site_floors"]["sites_without_workers"] == ["hospital"]
    table = pd.read_csv(out_dir / X.SITE_FLOORS_NAME, dtype={"id": str})
    assert "hospital" not in set(table.loc[table["grouping"] == "site", "id"])
