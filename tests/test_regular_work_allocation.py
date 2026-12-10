"""Tests for braunschweig.synthesis.regular_locations.work_allocation (issue #203).

The frames are built by hand: one cohort row is one employed resident with a fixed workplace, ``fixed`` when the
model day holds a trip to their own workplace (``destination_id`` = zone of that day location), ``supplement``
otherwise. Zones are plain strings; the work-location zone column is ``commune_id``. Expected values are computed
by hand from the rules of the module docstring (``E_od = N_o * w_od / sum_o(w)``, residual ``max(E - F, 0)``).
"""
import logging

import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.regular_locations import work_allocation as W

ZONE = "commune_id"
SEED = 1234


def _cohort(rows):
    return pd.DataFrame(rows, columns=["person_id", "origin_id", "status", "destination_id"])


def _od(rows):
    return pd.DataFrame(rows, columns=["origin_id", "destination_id", "weight"])


def _workplaces(rows):
    """Rows ``(location_id, zone, employees, building_id or None, fake)``."""
    frame = pd.DataFrame(rows, columns=["location_id", ZONE, "employees", "building_id", "fake"])
    frame["building_id"] = pd.array(frame["building_id"].tolist(), dtype="Int64")
    frame["fake"] = frame["fake"].astype(bool)
    return frame


def _occupied(rows=()):
    return pd.DataFrame(list(rows), columns=["location_id", "persons"])


TWO_BUILDINGS = _workplaces([("wA", "A", 1.0, 1, False), ("wB", "B", 1.0, 2, False)])


def _run(cohort, od, workplaces=TWO_BUILDINGS, occupied=None, seed=SEED, zone_key=ZONE):
    return W.allocate_regular_work(cohort, od, workplaces, _occupied() if occupied is None else occupied,
                                   zone_key=zone_key, random_seed=seed)


def _messages(caplog, level=logging.INFO):
    return " ".join(r.getMessage() for r in caplog.records if r.name == W.__name__ and r.levelno == level)


def _cell(balance, origin, destination):
    """The one balance row of ``(origin, destination)``; ``None`` matches a null key."""
    o = balance["origin_id"].isna() if origin is None else balance["origin_id"] == origin
    d = balance["destination_id"].isna() if destination is None else balance["destination_id"] == destination
    rows = balance[o & d]
    assert len(rows) == 1, rows
    return rows.iloc[0]


def _canonical(frame, keys):
    return frame.sort_values(keys, na_position="last", kind="mergesort").reset_index(drop=True)


def test_supplement_fills_the_residual_cell():
    # N = 3, weights 2 : 1 -> E = (2, 1); the fixed persons fill A, so the residual is B only.
    cohort = _cohort([("f1", "o1", "fixed", "A"), ("f2", "o1", "fixed", "A"), ("s1", "o1", "supplement", None)])
    assignments, balance = _run(cohort, _od([("o1", "A", 2.0), ("o1", "B", 1.0)]))

    assert assignments["person_id"].tolist() == ["s1"]
    row = assignments.iloc[0]
    assert (row["location_id"], row["destination_id"], row["resolution"]) == ("wB", "B", "building")
    assert pd.isna(row["unresolved_reason"])

    a, b = _cell(balance, "o1", "A"), _cell(balance, "o1", "B")
    assert (a["expected"], a["fixed"], a["added"]) == pytest.approx((2.0, 2, 0))
    assert (b["expected"], b["fixed"], b["added"]) == pytest.approx((1.0, 0, 1))
    assert a["signed_difference"] == pytest.approx(0.0) and b["signed_difference"] == pytest.approx(0.0)
    assert not a["overfilled"] and not b["overfilled"]
    assert len(balance) == 2  # no unresolved row


def test_whole_cohort_sets_the_expectation():
    # One fixed + two supplement persons: N_o = 3, not the 2 persons who are drawn.
    cohort = _cohort([("f1", "o1", "fixed", "A"), ("s1", "o1", "supplement", None),
                      ("s2", "o1", "supplement", None)])
    _, balance = _run(cohort, _od([("o1", "A", 1.0), ("o1", "B", 1.0)]))
    assert _cell(balance, "o1", "A")["expected"] == pytest.approx(1.5)
    assert _cell(balance, "o1", "B")["expected"] == pytest.approx(1.5)

    # The public expectation: unnormalised and float32 weights, an OD origin outside the cohort is dropped.
    od = _od([("o1", "A", 2.0), ("o1", "B", 1.0), ("o2", "A", 0.1), ("o2", "B", 0.3), ("o9", "A", 1.0)])
    od["weight"] = od["weight"].astype(np.float32)
    expected = W.expected_destination_counts(pd.Series({"o1": 3, "o2": 4}), od)
    assert list(expected.columns) == ["origin_id", "destination_id", "expected"]
    got = {(o, d): e for o, d, e in expected.itertuples(index=False)}
    assert got == pytest.approx({("o1", "A"): 2.0, ("o1", "B"): 1.0, ("o2", "A"): 1.0, ("o2", "B"): 3.0})
    assert expected["expected"].dtype == np.float64


def test_business_visits_are_not_fixed_members():
    # s1 visits a site in A on the model day (business only): a supplement person, so A holds ONE fixed member.
    cohort = _cohort([("f1", "o1", "fixed", "A"), ("s1", "o1", "supplement", "A")])
    assignments, balance = _run(cohort, _od([("o1", "A", 1.0), ("o1", "B", 1.0)]))
    assert _cell(balance, "o1", "A")["fixed"] == 1
    assert assignments.set_index("person_id").loc["s1", "destination_id"] == "B"
    assert _cell(balance, "o1", "B")["signed_difference"] == pytest.approx(0.0)


def test_overfilled_cell_stays_visible():
    # N = 4, E = (2, 2); three fixed persons at A stay there, the supplement person goes to B.
    cohort = _cohort([("f1", "o1", "fixed", "A"), ("f2", "o1", "fixed", "A"), ("f3", "o1", "fixed", "A"),
                      ("s1", "o1", "supplement", None)])
    assignments, balance = _run(cohort, _od([("o1", "A", 1.0), ("o1", "B", 1.0)]))

    assert assignments["person_id"].tolist() == ["s1"]  # no fixed person is returned, so none moves
    assert assignments.iloc[0]["destination_id"] == "B"
    a, b = _cell(balance, "o1", "A"), _cell(balance, "o1", "B")
    assert (a["expected"], a["fixed"], a["added"], a["signed_difference"]) == pytest.approx((2.0, 3, 0, 1.0))
    assert a["overfilled"]
    assert (b["expected"], b["fixed"], b["added"], b["signed_difference"]) == pytest.approx((2.0, 0, 1, -1.0))
    assert not b["overfilled"]


@pytest.mark.parametrize("od", [_od([("o1", "A", 1.0)]), _od([("o1", "A", 1.0), ("o2", "A", 0.0)])],
                         ids=["no OD row", "all weights zero"])
def test_origin_without_od_support_is_unresolved(od):
    # f1a and f1b sit on an OD cell, so the one fixed member off the OD cells (f2) stays below the raise share.
    cohort = _cohort([("s1", "o1", "supplement", None), ("s2", "o2", "supplement", None),
                      ("f2", "o2", "fixed", "A"), ("f1a", "o1", "fixed", "A"), ("f1b", "o1", "fixed", "A")])
    assignments, balance = _run(cohort, od)

    s2 = assignments.set_index("person_id").loc["s2"]
    assert s2["unresolved_reason"] == "no_od_support"
    assert pd.isna(s2["location_id"]) and pd.isna(s2["destination_id"]) and pd.isna(s2["resolution"])
    assert assignments.set_index("person_id").loc["s1", "location_id"] == "wA"

    # The fixed member of the unsupported origin stays where the day put them, visible as an overfill.
    fixed = _cell(balance, "o2", "A")
    assert (fixed["expected"], fixed["fixed"], fixed["added"]) == pytest.approx((0.0, 1, 0))
    assert fixed["overfilled"]
    unresolved = _cell(balance, "o2", None)
    assert (unresolved["unresolved"], unresolved["unresolved_reason"]) == (1, "no_od_support")


def test_person_without_home_zone_is_unresolved(caplog):
    # f9 is a fixed person without a home zone: kept at A under a null origin, warned about, and NOT counted as an
    # overfilled cell (no OD cell of any origin is above its expectation here).
    cohort = _cohort([("s1", "o1", "supplement", None), ("f1", "o1", "fixed", "A"), ("s9", None, "supplement", None),
                      ("f9", None, "fixed", "A")])
    with caplog.at_level(logging.INFO, logger=W.__name__):
        assignments, balance = _run(cohort, _od([("o1", "A", 1.0)]))

    s9 = assignments.set_index("person_id").loc["s9"]
    assert s9["unresolved_reason"] == "no_home_zone" and pd.isna(s9["location_id"])
    assert assignments.set_index("person_id").loc["s1", "location_id"] == "wA"
    row = _cell(balance, None, None)
    assert (row["unresolved"], row["unresolved_reason"]) == (1, "no_home_zone")
    assert _cell(balance, None, "A")["fixed"] == 1
    assert "1 fixed person(s) have no home zone" in _messages(caplog, logging.WARNING)
    assert "overfilled cells 0 (fixed above expectation by 0.0 persons" in _messages(caplog)


@pytest.mark.parametrize("workplaces", [
    TWO_BUILDINGS,
    _workplaces([("wA", "A", 1.0, 1, False), ("wC", "C", 0.0, 3, False)]),
], ids=["no workplace in the zone", "workplaces without employees"])
def test_destination_without_candidate_is_unresolved(workplaces):
    cohort = _cohort([("s1", "o1", "supplement", None)])
    assignments, balance = _run(cohort, _od([("o1", "C", 1.0)]), workplaces)

    row = assignments.iloc[0]
    assert row["unresolved_reason"] == "no_candidate_in_destination"
    assert row["destination_id"] == "C" and pd.isna(row["location_id"]) and pd.isna(row["resolution"])
    cell = _cell(balance, "o1", "C")
    assert (cell["expected"], cell["fixed"], cell["added"], cell["signed_difference"]) == pytest.approx((1, 0, 0, -1))
    unresolved = _cell(balance, "o1", None)
    assert (unresolved["unresolved"], unresolved["unresolved_reason"]) == (1, "no_candidate_in_destination")


def test_buildings_fill_towards_their_weight():
    # Equal weights, four persons already at the first building: T = 8, targets (4, 4) -> all four added at the second.
    cohort = _cohort([("s%d" % i, "o1", "supplement", None) for i in range(4)])
    workplaces = _workplaces([("w1", "A", 1.0, 1, False), ("w2", "A", 1.0, 2, False)])
    assignments, _ = _run(cohort, _od([("o1", "A", 1.0)]), workplaces, _occupied([("w1", 4)]))
    assert assignments["location_id"].tolist() == ["w2"] * 4


@pytest.mark.parametrize("zone_key", ["commune_id", "taz_id"])
def test_resolution_levels(zone_key):
    # An external workplace is recognised by its commune_id (as braunschweig.synthesis.shift_days.places does), not
    # by the zone column: in the TAZ case the zone of the external workplace ("T9") does not start with EXT.
    cohort = _cohort([("s1", "o1", "supplement", None), ("s2", "o2", "supplement", None),
                      ("s3", "o3", "supplement", None)])
    external_zone = "EXT03101" if zone_key == "commune_id" else "T9"
    od = _od([("o1", "A", 1.0), ("o2", "M", 1.0), ("o3", external_zone, 1.0)])
    workplaces = _workplaces([("wA", "A", 3.0, 7, False), ("wM", "M", 1.0, None, True),
                              ("wE", "EXT03101", 500.0, None, False)])
    if zone_key == "taz_id":
        workplaces[zone_key] = ["A", "M", external_zone]
        workplaces[ZONE] = ["03101001", "03101002", "EXT03101"]
    assignments, _ = _run(cohort, od, workplaces, zone_key=zone_key)
    assert assignments.set_index("person_id")["resolution"].to_dict() == {
        "s1": "building", "s2": "municipality", "s3": "district"}

    # A workplace with no building that is neither a synthetic centroid nor external has no defined resolution.
    extra = _workplaces([("wX", "A", 1.0, None, False)])
    if zone_key == "taz_id":
        extra[zone_key] = ["A"]
        extra[ZONE] = ["03101001"]
    broken = pd.concat([workplaces, extra], ignore_index=True)
    with pytest.raises(ValueError, match="wX"):
        _run(cohort, od, broken, zone_key=zone_key)
    # The external check needs commune_id even when the zones are TAZ.
    with pytest.raises(ValueError, match="commune_id"):
        _run(cohort, od, workplaces.drop(columns=ZONE), zone_key=zone_key)


def test_draw_follows_the_residual_weights():
    # Equal OD weights, N = 15,000 -> E = (7,500, 7,500); 5,000 fixed at A leave residuals 2,500 : 7,500 = 1 : 3 for
    # the 10,000 supplement persons (raw weights would give 0.5). Share at B ~ Binomial(10,000, 0.75) / 10,000:
    # standard error sqrt(0.75 * 0.25 / 10,000) = 0.0043, so [0.73, 0.77] is +-4.6 standard errors and a correct
    # draw misses it with probability about 4e-6.
    cohort = _cohort([("f%05d" % i, "o1", "fixed", "A") for i in range(5000)]
                     + [("s%05d" % i, "o1", "supplement", None) for i in range(10000)])
    assignments, _ = _run(cohort, _od([("o1", "A", 1.0), ("o1", "B", 1.0)]))
    assert len(assignments) == 10000
    share_b = float((assignments["destination_id"] == "B").mean())
    assert 0.73 <= share_b <= 0.77


def _scenario():
    """Three origins (one without OD rows), persons without a home zone, a destination without candidates, a
    fixed member on an OD cell that does not exist, buildings with persons already present and an external zone."""
    rows = []
    def add(prefix, n, origin, status, destination=None):
        rows.extend((prefix + "%03d" % i, origin, status, destination) for i in range(n))
    add("a", 20, "o1", "fixed", "A")
    add("b", 10, "o1", "fixed", "B")
    add("c", 60, "o1", "supplement")
    add("d", 5, "o2", "fixed", "A")
    add("e", 3, "o2", "fixed", "Z")  # no OD row o2 -> Z: counted, never moved
    add("g", 40, "o2", "supplement")
    add("h", 2, "o3", "fixed", "A")
    add("i", 5, "o3", "supplement")
    add("j", 1, None, "fixed", "A")
    add("k", 3, None, "supplement")
    cohort = _cohort(rows)
    od = _od([("o1", "A", 3.0), ("o1", "B", 2.0), ("o1", "C", 1.0),
              ("o2", "A", 1.0), ("o2", "EXT1", 1.0), ("o2", "B", 1.0)])
    workplaces = _workplaces([("wA1", "A", 2.0, 1, False), ("wA2", "A", 1.0, 2, False),
                              ("wB1", "B", 1.0, 3, False), ("wB2", "B", 1.0, None, True),
                              ("wE", "EXT1", 5.0, None, False)])
    occupied = _occupied([("wA1", 10), ("wA2", 60), ("wB1", 3)])
    return cohort, od, workplaces, occupied


def test_balance_counts_add_up(caplog):
    cohort, od, workplaces, occupied = _scenario()
    with caplog.at_level(logging.INFO, logger=W.__name__):
        assignments, balance = _run(cohort, od, workplaces, occupied)

    supplement = cohort[cohort["status"] == "supplement"]
    assert sorted(assignments["person_id"]) == sorted(supplement["person_id"])
    origin_of = cohort.set_index("person_id")["origin_id"]

    # Per origin (and for the persons without a home zone): fixed + added + unresolved = N_o.
    n_o = cohort["origin_id"].fillna("<none>").value_counts().sort_index()
    per_origin = balance.assign(origin_id=balance["origin_id"].fillna("<none>")).groupby("origin_id")[
        ["fixed", "added", "unresolved"]].sum().sum(axis=1).sort_index()
    pd.testing.assert_series_equal(per_origin, n_o, check_names=False)

    # ``added`` of a cell is exactly the persons who got a location there.
    resolved = assignments[assignments["location_id"].notna()]
    added = resolved.assign(origin_id=resolved["person_id"].map(origin_of)).groupby(
        ["origin_id", "destination_id"]).size()
    cells = balance[balance["added"] > 0].set_index(["origin_id", "destination_id"])["added"]
    pd.testing.assert_series_equal(cells.sort_index(), added.sort_index(), check_names=False)

    # Every unresolved kind is present here, and the primary path carries most of the persons.
    reasons = assignments["unresolved_reason"].value_counts().to_dict()
    assert reasons["no_home_zone"] == 3 and reasons["no_od_support"] == 5
    assert reasons["no_candidate_in_destination"] > 0
    assert len(resolved) > 0.5 * len(supplement)
    # The fixed members on a cell without an OD row stay visible.
    assert _cell(balance, "o2", "Z")["fixed"] == 3 and _cell(balance, "o2", "Z")["overfilled"]
    # Persons already present count against the building weights: the 60 at wA2 exceed its third of any possible
    # total of A (at most 70 present + 100 added), so nobody is added there.
    assert "wA2" not in set(resolved["location_id"])
    message = " ".join(record.getMessage() for record in caplog.records)
    assert "supplement %d: assigned %d" % (len(supplement), len(resolved)) in message


def test_fixed_persons_off_the_od_cells(caplog):
    # Primary path: every fixed person with a home zone sits on an OD cell with a positive weight.
    od = _od([("o1", "A", 1.0), ("o1", "B", 1.0), ("o1", "C", 0.0)])
    on_od = [("f%02d" % i, "o1", "fixed", "A") for i in range(20)] + [("s1", "o1", "supplement", None)]
    with caplog.at_level(logging.INFO, logger=W.__name__):
        _run(_cohort(on_od), od)
    assert "on an OD cell 20 (100.0%), off the OD cells 0 (0.0%)" in _messages(caplog)
    assert _messages(caplog, logging.WARNING) == ""

    # A few fixed persons off the OD cells (no OD row o1 -> Z; zero weight o1 -> C): 2 of 22 = 9.1% > 5%, warned.
    caplog.clear()
    few_off = on_od + [("fz", "o1", "fixed", "Z"), ("fc", "o1", "fixed", "C")]
    with caplog.at_level(logging.INFO, logger=W.__name__):
        _run(_cohort(few_off), od)
    assert "on an OD cell 20 (90.9%), off the OD cells 2 (9.1%)" in _messages(caplog)
    assert "off the OD cells" in _messages(caplog, logging.WARNING)

    # A zone-id format mismatch ("03101" against OD keys "3101") puts every fixed person off the OD cells; the
    # supplement would then over-fill their cells, so this raises instead of drawing.
    od_keys = _od([("o1", "3101", 1.0), ("o1", "3102", 1.0)])
    workplaces = _workplaces([("w1", "3101", 1.0, 1, False), ("w2", "3102", 1.0, 2, False)])
    mismatch = _cohort([("f%02d" % i, "o1", "fixed", "03101") for i in range(5)]
                       + [("s%02d" % i, "o1", "supplement", None) for i in range(5)])
    with pytest.raises(ValueError, match="off the OD cells"):
        _run(mismatch, od_keys, workplaces)


def _shuffled(frame, rng):
    out = frame.iloc[rng.permutation(len(frame))].copy()
    out.index = rng.permutation(len(out)) + 100
    return out


def test_result_is_independent_of_row_order():
    frames = _scenario()
    first = _run(*frames)
    rng = np.random.default_rng(7)
    second = _run(*[_shuffled(frame, rng) for frame in frames])
    pd.testing.assert_frame_equal(_canonical(first[0], ["person_id"]), _canonical(second[0], ["person_id"]))
    keys = ["origin_id", "destination_id", "unresolved_reason"]
    pd.testing.assert_frame_equal(_canonical(first[1], keys), _canonical(second[1], keys))


def test_another_seed_changes_the_draw():
    frames = _scenario()
    one = _canonical(_run(*frames, seed=1)[0], ["person_id"])
    two = _canonical(_run(*frames, seed=2)[0], ["person_id"])
    assert one["person_id"].tolist() == two["person_id"].tolist()
    assert not one["location_id"].fillna("").equals(two["location_id"].fillna(""))


def test_origin_draw_does_not_depend_on_other_origins():
    # Each origin draws from its own generator: an origin added in front ("o0" sorts first) must not shift the
    # zones drawn for the persons of o1 and o2, as one shared stream would.
    cohort, od, workplaces, occupied = _scenario()
    base = _run(cohort, od, workplaces, occupied)[0].set_index("person_id")["destination_id"]
    more = _run(pd.concat([cohort, _cohort([("z%03d" % i, "o0", "supplement", None) for i in range(25)])]),
                pd.concat([od, _od([("o0", "A", 1.0), ("o0", "B", 1.0)])]), workplaces, occupied)[0]
    more = more.set_index("person_id")["destination_id"]
    pd.testing.assert_series_equal(more.loc[base.index], base)


def test_destination_draw_does_not_depend_on_other_destinations():
    # Each destination draws its buildings from its own generator: a destination added in front ("0A" sorts first,
    # reached only by the new origin o0) must not shift the locations drawn in A, B and EXT1, as one shared stream
    # would.
    cohort, od, workplaces, occupied = _scenario()
    base = _run(cohort, od, workplaces, occupied)[0].set_index("person_id")["location_id"]
    more = _run(pd.concat([cohort, _cohort([("z%03d" % i, "o0", "supplement", None) for i in range(25)])]),
                pd.concat([od, _od([("o0", "0A", 1.0)])]),
                pd.concat([workplaces, _workplaces([("w0a", "0A", 1.0, 8, False), ("w0b", "0A", 1.0, 9, False)])],
                          ignore_index=True), occupied)[0]
    more = more.set_index("person_id")["location_id"]
    assert set(more.drop(base.index)) == {"w0a", "w0b"}
    pd.testing.assert_series_equal(more.loc[base.index], base)


@pytest.mark.parametrize("change, match", [
    (lambda c, o, w, p: (pd.concat([c, c.iloc[:1]]), o, w, p), "twice"),
    (lambda c, o, w, p: (c.assign(status=c["status"].replace("fixed", "regular")), o, w, p), "status"),
    (lambda c, o, w, p: (c.assign(destination_id=None), o, w, p), "fixed"),
    (lambda c, o, w, p: (c, o.assign(weight=-o["weight"]), w, p), "weight"),
    (lambda c, o, w, p: (c, pd.concat([o, o.iloc[:1]]), w, p), "twice"),
    (lambda c, o, w, p: (c, o, w, pd.concat([p, _occupied([("nowhere", 1)])])), "nowhere"),
], ids=["duplicated person", "unknown status", "fixed without destination", "negative weight",
        "duplicated OD cell", "occupied location unknown"])
def test_invalid_input_raises(change, match):
    with pytest.raises(ValueError, match=match):
        _run(*change(*_scenario()))
