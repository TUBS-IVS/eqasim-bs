"""The writer of the register of regular locations (issue #203): Parquet round trip and the JSON sidecar."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.synthesis.regular_locations import output as OUT  # noqa: E402

pytest.importorskip("pyarrow")


def _register() -> pd.DataFrame:
    """Two residents (one fixed, one unresolved) and one in-commuter; ids and nulls as the stage builds them."""
    base = {column: None for column in OUT.REGISTER_COLUMNS}
    base.update(employment_status_conflict=False, work_fixed=False, work_supplement_eligible=False,
                work_role="yes")
    rows = [
        dict(base, person_id=3, residence_group="resident", home_district="03101", work_role_source="employment_status",
             work_supplement_eligible=True, work_resolution="unresolved", work_assignment_source="none",
             work_unresolved_reason="no_home_zone", fixed_workplace_state="fixed", fixed_workplace_evidence="imputed"),
        dict(base, person_id=1, residence_group="resident", home_district="03101", work_role_source="own_workplace_trip",
             work_day_trip="own_workplace", work_day_location_id="w_7", work_fixed=True,
             work_regular_location_id="w_7", work_site_id="vw_wolfsburg_stammwerk", work_regular_zone_id="03103000",
             work_resolution="building", work_assignment_source="fixed_day_location",
             fixed_workplace_state="fixed", fixed_workplace_evidence="reported", commute_day_state="home"),
        dict(base, person_id=900, residence_group="incommuter", home_district="03154", work_role_source="incommuter",
             work_day_location_id="w_8", work_regular_location_id="w_8", work_fixed=True,
             work_resolution="municipality", work_assignment_source="incommuter", fixed_workplace_state="not_observed"),
    ]
    register = pd.DataFrame(rows)
    return register.astype({c: "string" for c in OUT.ID_COLUMNS})


def test_parquet_round_trip_keeps_nulls_and_strings(tmp_path):
    import pyarrow.parquet as pq

    paths = OUT.write_register(_register(), {"random_seed": 1234, "config": {"k": 1}}, str(tmp_path), "bs_")
    assert [Path(p).name for p in paths] == ["bs_regular_locations.parquet", "bs_regular_locations.json"]
    assert sorted(p.name for p in tmp_path.iterdir()) == ["bs_regular_locations.json", "bs_regular_locations.parquet"]

    back = pd.read_parquet(paths[0])
    assert list(back.columns) == list(OUT.REGISTER_COLUMNS)
    assert list(back["person_id"]) == [1, 3, 900] and str(back["person_id"].dtype) == "int64"
    assert back.loc[0, "home_district"] == "03101" and back.loc[2, "home_district"] == "03154"
    assert pd.isna(back.loc[1, "work_regular_location_id"]) and pd.isna(back.loc[2, "commute_day_state"])
    schema = pq.read_schema(paths[0])
    for column in OUT.ID_COLUMNS:
        assert str(schema.field(column).type) in ("string", "large_string"), column
    # pyarrow itself reads a null, never the string "nan".
    assert pq.read_table(paths[0]).column("work_regular_location_id").to_pylist() == ["w_7", None, "w_8"]


def test_sidecar_counts_add_up(tmp_path):
    paths = OUT.write_register(_register(), {"random_seed": 1234, "config": {"k": 1}, "unresolved_share": 0.5},
                               str(tmp_path), "bs_")
    sidecar = json.loads(Path(paths[1]).read_text(encoding="utf-8"))
    assert sidecar["schema_version"] == OUT.REGISTER_SCHEMA_VERSION and sidecar["purposes"] == ["work"]
    assert sidecar["random_seed"] == 1234 and sidecar["config"] == {"k": 1}
    assert sidecar["diagnostics"] == {"unresolved_share": 0.5}
    for group, rows in (("resident", 2), ("incommuter", 1)):
        counts = sidecar["counts"][group]
        assert counts["rows"] == rows
        assert sum(counts["work_assignment_source"].values()) == rows
        assert sum(counts["work_resolution"].values()) == rows
    assert sidecar["counts"]["resident"]["work_unresolved_reason"] == {"no_home_zone": 1, "null": 1}


@pytest.mark.parametrize("change, message", [
    (lambda r: r.assign(work_resolution=["building", "unresolved", "site"]), "work_resolution"),
    (lambda r: r.assign(person_id=[1, 1, 900]), "duplicate"),
    (lambda r: r.assign(work_site_id=pd.array(["nan", None, None], dtype="string")), "'nan'"),
])
def test_writer_refuses_an_invalid_register_and_writes_nothing(tmp_path, change, message):
    with pytest.raises(ValueError, match=message):
        OUT.write_register(change(_register()), {}, str(tmp_path), "bs_")
    assert list(tmp_path.iterdir()) == []


# --------------------------------------------------------------------------- reports (coverage, balance, sites)

_PROVENANCE = {"output_prefix": "bs_", "random_seed": 1234,
               "population": "residents of synthesis.population.enriched and the modelled in-commuters"}


def _report_register() -> pd.DataFrame:
    """Seven persons: residents of two Kreise (fixed, supplement, business visitor drawn away, on leave) and
    two in-commuters, at two sites. Hand-counted expectations are in the tests."""
    base = {column: None for column in OUT.REGISTER_COLUMNS}
    base.update(employment_status_conflict=False, work_fixed=False, work_supplement_eligible=False, work_role="yes")

    def row(person_id, group, district, source, **kwargs):
        return dict(base, person_id=person_id, residence_group=group, home_district=district, work_role_source=source,
                    **kwargs)

    fixed = dict(work_fixed=True, work_assignment_source="fixed_day_location", work_resolution="building",
                 work_day_trip="own_workplace", fixed_workplace_state="fixed")
    rows = [
        # resident, own-workplace trip at site A, at the workplace on the day
        row(1, "resident", "03101", "own_workplace_trip", work_day_location_id="w_1", work_regular_location_id="w_1",
            work_site_id="A", work_day_site_id="A", commute_day_state="at_workplace", **fixed),
        # resident, own-workplace trip at site A, home on the day
        row(2, "resident", "03101", "own_workplace_trip", work_day_location_id="w_1", work_regular_location_id="w_1",
            work_site_id="A", work_day_site_id="A", commute_day_state="home", **fixed),
        # resident, business visitor at site A, drawn to site B by the supplement
        row(3, "resident", "03101", "employment_status", work_day_trip="business_only", work_day_location_id="w_1",
            work_supplement_eligible=True, work_assignment_source="supplementary_gravity", work_resolution="building",
            work_regular_location_id="w_2", work_site_id="B", work_day_site_id="A", fixed_workplace_state="fixed",
            fixed_workplace_evidence="imputed", commute_day_state="absent"),
        # resident of another Kreis, on parental leave, drawn to site B, no commute-day state
        row(4, "resident", "03151", "employment_on_leave", work_supplement_eligible=True,
            work_assignment_source="supplementary_gravity", work_resolution="building", work_day_trip="none",
            work_regular_location_id="w_2", work_site_id="B", fixed_workplace_state="fixed",
            fixed_workplace_evidence="reported"),
        # in-commuters
        row(900, "incommuter", "03154", "incommuter", work_fixed=True, work_assignment_source="incommuter",
            work_resolution="municipality", work_day_trip="own_workplace", work_day_location_id="w_1",
            work_regular_location_id="w_1", work_site_id="A", work_day_site_id="A", fixed_workplace_state="not_observed",
            commute_day_state="at_workplace"),
        row(901, "incommuter", "03154", "incommuter", work_fixed=True, work_assignment_source="incommuter",
            work_resolution="district", work_day_trip="own_workplace", work_day_location_id="w_3",
            work_regular_location_id="w_3", fixed_workplace_state="not_observed"),
        # resident without a role
        row(5, "resident", "03101", "employment_status", work_role="no", work_assignment_source="none",
            work_resolution=None),
    ]
    return pd.DataFrame(rows).astype({c: "string" for c in OUT.ID_COLUMNS})


def _balance() -> pd.DataFrame:
    return pd.DataFrame({"origin_id": ["03101000", None], "destination_id": ["03103000", None],
                         "expected": [2.5, 0.0], "fixed": [2, 1], "added": [1, 0], "signed_difference": [0, 1],
                         "overfilled": [False, True], "unresolved": [0, 0], "unresolved_reason": [None, None]})


def _read_report(directory, name):
    return pd.read_csv(Path(directory) / name, comment="#", keep_default_na=False,
                       dtype={"home_district": str, "work_site_id": str})


def test_rates_are_per_residence_group(tmp_path):
    register = _report_register()
    OUT.write_reports(register, _balance(), str(tmp_path), provenance=_PROVENANCE)
    coverage = _read_report(tmp_path, "work_coverage.csv")

    # Every denominator is the person count of the row's own residence group and Kreis, counted from the register.
    group_size = register.groupby(["residence_group", "home_district"]).size()
    assert len(coverage)
    for (group, district), rows in coverage.groupby(["residence_group", "home_district"]):
        assert rows["persons"].sum() == group_size[(group, district)] == rows["group_persons"].iloc[0]
        assert rows["share_of_group"].sum() == pytest.approx(1.0)
        assert (rows["share_of_group"] == rows["persons"] / group_size[(group, district)]).all()
    assert set(zip(coverage["residence_group"], coverage["home_district"])) == set(group_size.index)
    # The two role sources of the owner decision are told apart; the in-commuters never appear as residents.
    assert coverage.loc[coverage["work_role_source"] == "employment_on_leave", "persons"].sum() == 1
    assert coverage.loc[coverage["residence_group"] == "incommuter", "work_role_source"].unique().tolist() == ["incommuter"]


def test_site_rows_sum_to_the_modelled_total(tmp_path):
    OUT.write_reports(_report_register(), _balance(), str(tmp_path), provenance=_PROVENANCE)
    sites = _read_report(tmp_path, "work_by_site.csv")
    counts = [c for c in sites.columns if c not in ("work_site_id", "residence_group")]
    assert set(sites["residence_group"]) == {"resident", "incommuter", "modelled_total"}
    for site, rows in sites.groupby("work_site_id"):
        parts = rows[rows["residence_group"] != "modelled_total"][counts].sum()
        total = rows[rows["residence_group"] == "modelled_total"][counts].iloc[0]
        assert (parts == total).all(), site
        assert len(rows) == 3
    # Hand counts. Site A: residents 1 and 2 (fixed), in-commuter 900; person 3 is a business visitor who left.
    a = sites[sites["work_site_id"] == "A"].set_index("residence_group")
    assert a.loc["resident", "regular_members"] == 2 and a.loc["resident", "fixed_day_location"] == 2
    assert a.loc["resident", "business_visitors_without_membership"] == 1
    assert a.loc["resident", "state_at_workplace"] == 1 and a.loc["resident", "state_home"] == 1
    assert a.loc["incommuter", "regular_members"] == 1 and a.loc["modelled_total", "regular_members"] == 3
    # Site B: residents 3 and 4 by the supplement, one without a commute-day state.
    b = sites[sites["work_site_id"] == "B"].set_index("residence_group")
    assert b.loc["resident", "supplementary_gravity"] == 2 and b.loc["resident", "regular_members"] == 2
    assert b.loc["resident", "state_absent"] == 1 and b.loc["resident", "state_none"] == 1
    # Counts only: no rate column.
    assert not [c for c in sites.columns if "share" in c or "rate" in c]


def test_reports_carry_the_provenance_header(tmp_path):
    paths = OUT.write_reports(_report_register(), _balance(), str(tmp_path), provenance=_PROVENANCE)
    assert sorted(Path(p).name for p in paths) == ["work_allocation_balance.csv", "work_by_site.csv",
                                                   "work_coverage.csv"]
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(Path(p).name for p in paths)
    for path in paths:
        lines = Path(path).read_text(encoding="utf-8").splitlines()
        header = [line for line in lines if line.startswith("#")]
        assert header and lines[0].startswith("#") and not lines[len(header)].startswith("#")
        text = "\n".join(header)
        assert "bs_" in text and "1234" in text and _PROVENANCE["population"] in text
        assert f"schema version {OUT.REGISTER_SCHEMA_VERSION}" in text
        assert "residents 5" in text and "incommuters 2" in text
    assert len(_read_report(tmp_path, "work_allocation_balance.csv")) == 2


def test_reports_refuse_missing_provenance_and_invalid_state(tmp_path):
    with pytest.raises(ValueError, match="random_seed"):
        OUT.write_reports(_report_register(), _balance(), str(tmp_path), provenance={"output_prefix": "bs_"})
    bad = _report_register().assign(commute_day_state="elsewhere")
    with pytest.raises(ValueError, match="commute_day_state"):
        OUT.write_reports(bad, _balance(), str(tmp_path), provenance=_PROVENANCE)
