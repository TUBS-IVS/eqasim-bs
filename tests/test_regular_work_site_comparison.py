"""The one-site comparison of the register with the plans (issue #203): the fixed set, the timed work arrival and
the register's members of the site, on a hand-written three-person population."""
from __future__ import annotations

import gzip
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from scripts import regular_work_site_comparison as COMPARE  # noqa: E402

pytest.importorskip("pyarrow")

SITE = "site_x"


def _plan(*activities, selected="yes"):
    return f'<plan selected="{selected}">' + '<leg mode="car" dep_time="08:00:00"/>'.join(activities) + "</plan>"


def _home(end="07:30:00"):
    return f'<activity type="home" x="0.0" y="0.0" facility="home_1" end_time="{end}"/>'


def _work(facility, start="08:00:00"):
    start_attribute = f' start_time="{start}"' if start else ""
    return f'<activity type="work" x="1.0" y="1.0" facility="{facility}"{start_attribute} end_time="16:00:00"/>'


def _person(person_id, *plans):
    return (f'<person id="{person_id}"><attributes><attribute name="x" class="java.lang.String">1</attribute>'
            f'</attributes>{"".join(plans)}</person>')


def _write_population(path, *persons):
    text = ('<?xml version="1.0" encoding="utf-8"?><population>'
            '<attributes><attribute name="coordinateReferenceSystem" class="java.lang.String">EPSG:25832</attribute>'
            "</attributes>" + "".join(persons) + "</population>")
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write(text)
    return str(path)


def _write_register(path, *rows):
    columns = ["person_id", "residence_group", "work_day_trip", "work_day_location_id", "work_day_site_id",
               "work_site_id", "work_assignment_source", "commute_day_state", "day_absence_state", "work_role",
               "fixed_workplace_state"]
    frame = pd.DataFrame(rows, columns=columns).astype({c: "string" for c in columns if c != "person_id"})
    frame.to_parquet(path, index=False)
    return str(path)


def _register(tmp_path):
    return _write_register(
        tmp_path / "register.parquet",
        # 1: timed arrival at an access sub-facility of the day location, kept at the site
        (1, "resident", "own_workplace", "work_5", SITE, SITE, "fixed_day_location", "at_workplace", "present", "yes",
         "fixed"),
        # 2: home-office day, no work activity in the selected plan, kept
        (2, "resident", "own_workplace", "work_5", SITE, SITE, "fixed_day_location", "home", "present", "yes",
         "fixed"),
        # 9: in-commuter whose facility is ic_work_9
        (9, "incommuter", "own_workplace", "work_9", SITE, SITE, "incommuter", "at_workplace", None, "yes",
         "not_observed"),
        # Business visitors at the site: 3 drawn by the supplement to another site, 5 drawn back to the site, 6 without
        # a work role, 7 without a fixed workplace, 11 a supplement person left unresolved; 4: new supplementary member
        (3, "resident", "business_only", "work_5", SITE, "site_y", "supplementary_gravity", "absent", "present", "yes",
         "fixed"),
        (5, "resident", "business_only", "work_5", SITE, SITE, "supplementary_gravity", "at_workplace", "present",
         "yes", "fixed"),
        (6, "resident", "business_only", "work_5", SITE, None, "none", "absent", "present", "no", None),
        (7, "resident", "business_only", "work_5", SITE, None, "none", "absent", "present", "yes",
         "no_fixed_workplace"),
        (11, "resident", "business_only", "work_5", SITE, None, "none", "absent", "present", "yes", "fixed"),
        (4, "resident", "none", None, None, SITE, "supplementary_gravity", None, "present", "yes", "fixed"),
        # 8: another site altogether
        (8, "resident", "own_workplace", "work_6", "site_y", "site_y", "fixed_day_location", "at_workplace", "present",
         "yes", "fixed"),
    )


def _rows(frame):
    return {(r.block, r.residence_group, r.category): r.persons for r in frame.itertuples()}


def _population(tmp_path, override=None):
    persons = {
        1: _person(1, _plan(_home(), _work("work_5__access_2"), _home(end="")), _plan(_home(), selected="no")),
        # the unselected plan has a timed arrival; only the selected plan counts
        2: _person(2, _plan(_home("")), _plan(_home(), _work("work_5"), selected="no")),
        9: _person(9, _plan(_home(), _work("ic_work_9"), _home(end=""))),
        # persons outside the site's fixed set are never read into the result
        **{p: _person(p, _plan(_home(), _work("work_5"), _home(end=""))) for p in (3, 5, 6, 7, 11)},
        8: _person(8, _plan(_home(), _work("work_6"))),
        # regression: freight agents carry non-numeric ids and must be skipped, not crash the scan
        "freight": _person("freight_incoming_0", _plan(_home(), _work("work_5"))),
    }
    persons.update(override or {})
    return _write_population(tmp_path / "population.xml.gz", *persons.values())


def test_fixed_set_arrivals_and_site_members(tmp_path):
    register, population = _register(tmp_path), _population(tmp_path)
    frame, provenance = COMPARE.compare(register, population, SITE)
    rows = _rows(frame)

    # Fixed set: residents 1, 2 (own workplace) and 3, 5, 6, 7, 11 (business visitors), in-commuter 9; person 4 has
    # no day work location.
    assert rows[("fixed_set_by_work_day_trip", "resident", "own_workplace")] == 2
    assert rows[("fixed_set_by_work_day_trip", "resident", "business_only")] == 5
    assert rows[("fixed_set_by_work_day_trip", "incommuter", "own_workplace")] == 1
    # Timed arrivals: person 1 at work_5__access_2 (-> work_5), persons 3, 5, 6, 7, 11 at work_5, in-commuter 9 at
    # ic_work_9; person 2 has a timed arrival only in the unselected plan.
    assert rows[("fixed_set_by_arrival", "resident", "with_timed_arrival")] == 6
    assert rows[("fixed_set_by_arrival", "resident", "without_timed_arrival")] == 1
    assert rows[("fixed_set_by_arrival", "incommuter", "with_timed_arrival")] == 1
    assert rows[("without_arrival_by_reason", "resident", "no_work_activity")] == 1
    assert rows[("without_arrival_by_commute_day_state", "resident", "home")] == 1
    assert rows[("without_arrival_by_day_absence_state", "resident", "present")] == 1
    assert rows[("fixed_set_by_arrival", "all_groups", "with_timed_arrival")] == 7
    # The register's members of the site: 1, 2 and 9 kept at their day location, 5 drawn back by the supplement, 4 new;
    # the leavers of the fixed set split by why they left.
    members = {category: rows[("register_site_members", "resident", category)] for category in (
        "fixed_set_kept_at_day_location", "fixed_set_business_visitor_drawn_back",
        "fixed_set_left_business_visitor_supplement_elsewhere", "fixed_set_left_business_visitor_no_role",
        "fixed_set_left_business_visitor_no_fixed_workplace", "fixed_set_left_business_visitor_unresolved",
        "fixed_set_left_other", "new_supplementary_members", "new_members_other_source", "regular_members_total")}
    assert members == {
        "fixed_set_kept_at_day_location": 2, "fixed_set_business_visitor_drawn_back": 1,
        "fixed_set_left_business_visitor_supplement_elsewhere": 1, "fixed_set_left_business_visitor_no_role": 1,
        "fixed_set_left_business_visitor_no_fixed_workplace": 1, "fixed_set_left_business_visitor_unresolved": 1,
        "fixed_set_left_other": 0, "new_supplementary_members": 1, "new_members_other_source": 0,
        "regular_members_total": 4}
    assert rows[("register_site_members", "incommuter", "fixed_set_kept_at_day_location")] == 1
    assert rows[("register_site_members", "incommuter", "regular_members_total")] == 1
    assert not [c for b, _, c in rows if b == "register_site_members" and c == "fixed_set_kept"]
    # Nothing of the new members leaks into the fixed-set blocks.
    assert not [b for b, _, c in rows if b.startswith("fixed_set_by") and "new" in c]
    assert provenance["fixed_set_persons"] == 8 and provenance["fixed_set_without_plan"] == 0
    assert provenance["population_persons_read"] == 10


def test_untimed_first_work_activity_is_not_an_arrival(tmp_path):
    # The work activity of person 1 carries no start time (a plan that starts at work): not an arrival, and told
    # apart from "no work activity" and never called absent.
    population = _population(tmp_path, {1: _person(1, _plan(_work("work_5", start=None), _home(end="")))})
    frame, _ = COMPARE.compare(_register(tmp_path), population, SITE)
    rows = _rows(frame)
    assert rows[("fixed_set_by_arrival", "resident", "with_timed_arrival")] == 5
    assert rows[("fixed_set_by_arrival", "resident", "without_timed_arrival")] == 2
    assert rows[("without_arrival_by_reason", "resident", "work_activity_without_start_time")] == 1
    assert rows[("without_arrival_by_reason", "resident", "no_work_activity")] == 1
    assert not any("absent" in category and block.startswith("without_arrival_by_reason")
                   for block, _, category in rows)


def test_owner_mismatch_raises(tmp_path):
    # The in-commuter facility ic_work_<id> of another person in the plan of person 9.
    population = _population(tmp_path, {9: _person(9, _plan(_home(), _work("ic_work_8")))})
    with pytest.raises(ValueError, match="ic_work_8"):
        COMPARE.compare(_register(tmp_path), population, SITE)


def test_a_fixed_set_person_missing_from_the_population_is_counted_not_dropped(tmp_path):
    population = _write_population(tmp_path / "population.xml.gz", _person(1, _plan(_home(), _work("work_5"))))
    frame, provenance = COMPARE.compare(_register(tmp_path), population, SITE)
    rows = _rows(frame)
    assert provenance["fixed_set_without_plan"] == 7
    assert rows[("without_arrival_by_reason", "resident", "no_selected_plan_in_population")] == 6
    assert rows[("without_arrival_by_reason", "incommuter", "no_selected_plan_in_population")] == 1


def test_unknown_site_raises(tmp_path):
    with pytest.raises(ValueError, match="no_such_site"):
        COMPARE.compare(_register(tmp_path), _population(tmp_path), "no_such_site")


def test_main_writes_the_csv_with_a_provenance_header(tmp_path, capsys):
    out = tmp_path / "comparison.csv"
    status = COMPARE.main(["--register", _register(tmp_path), "--population", _population(tmp_path), "--site", SITE,
                           "--out", str(out)])
    assert status == 0
    lines = out.read_text(encoding="utf-8").splitlines()
    header = [line for line in lines if line.startswith("#")]
    assert lines[0].startswith("#") and any(SITE in line for line in header)
    assert any("fixed set" in line for line in header)
    table = pd.read_csv(out, comment="#")
    assert list(table.columns) == ["block", "residence_group", "category", "persons"]
    assert SITE in capsys.readouterr().out
