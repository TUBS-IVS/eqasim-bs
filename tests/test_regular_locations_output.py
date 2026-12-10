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
