"""The departure-time reference is part of the cache token of the two stages that read it (issue #709, task 6).

``braunschweig.popsim.trips_stage`` and ``braunschweig.synthesis.commute_day.trips_day_stage`` read
``srv2023_departure_time_reference.csv`` in ``execute()`` when the model is ``srv_mapped``. Their
``validate()`` token used to hold only ``data_path`` and the helper sources, so a rebuilt reference (for
example the school-corrected one of ADR-0219 decision 12) left a warm cache in place. The token now holds the
content hash of the table, CRLF-neutral as git stores it; a missing table raises at DAG time.
"""
import shutil
from pathlib import Path

import pytest

from braunschweig.popsim import departure_time_model as M
from braunschweig.popsim import trips_stage
from braunschweig.popsim.stage.config_keys import KEY_DEPARTURE_TIME_MODEL
from braunschweig.synthesis.commute_day import trips_day_stage

REPO = Path(__file__).resolve().parents[1]
COMMITTED_DATA = REPO / "eqasim-data" / "data"
TABLE = M.DEPARTURE_TIME_TABLE


class _Context:
    """The config of a synpp ValidateContext: a mapping of declared options."""

    def __init__(self, data_path, model):
        # The morning return of trips_day_stage is off: its table has its own token entry
        # (tests/test_shift_night_return.py); this file is about the departure-time reference.
        self._config = {"data_path": str(data_path), KEY_DEPARTURE_TIME_MODEL: model,
                        "braunschweig.shift_days.morning_return_enabled": False}

    def config(self, option):
        return self._config[option]


def _data_with_table(tmp_path, text=None):
    srv = tmp_path / "data" / "braunschweig" / "srv"
    srv.mkdir(parents=True)
    if text is None:
        shutil.copyfile(COMMITTED_DATA / "braunschweig" / "srv" / TABLE, srv / TABLE)
    else:
        (srv / TABLE).write_bytes(text)
    return tmp_path / "data"


@pytest.mark.parametrize("stage", [trips_stage, trips_day_stage], ids=["trips_stage", "trips_day_stage"])
def test_a_stage_token_moves_with_the_reference_table_and_needs_it(stage, tmp_path):
    data = _data_with_table(tmp_path, b"a,b\n1,2\n")
    before = stage.validate(_Context(data, "srv_mapped"))
    assert before["files"][TABLE]
    # CRLF and LF copies of one committed table are one token (git stores LF; a Windows checkout holds CRLF)
    (data / "braunschweig" / "srv" / TABLE).write_bytes(b"a,b\r\n1,2\r\n")
    assert stage.validate(_Context(data, "srv_mapped")) == before
    (data / "braunschweig" / "srv" / TABLE).write_bytes(b"a,b\n1,3\n")
    assert stage.validate(_Context(data, "srv_mapped")) != before
    (data / "braunschweig" / "srv" / TABLE).unlink()
    with pytest.raises(RuntimeError, match=TABLE):
        stage.validate(_Context(data, "srv_mapped"))
    # a model that reads no reference needs no table and carries no file hash
    assert stage.validate(_Context(data, "eqasim_uniform"))["files"] == {}


def test_the_departure_time_comparison_token_moves_with_each_reference_table_and_needs_both(tmp_path):
    """``departure_time_vs_srv`` reads both SrV tables in place whatever the model is."""
    from braunschweig.analysis.synthesis import departure_time_vs_srv as comparison
    from braunschweig.calibration import srv_departure_times as srvdt
    srv = tmp_path / "data" / "braunschweig" / "srv"
    srv.mkdir(parents=True)
    tables = (srvdt.DEPARTURE_TIME_TABLE, srvdt.ACTIVITY_DURATION_TABLE)
    for name in tables:
        (srv / name).write_bytes(b"a,b\n1,2\n")

    def token():
        return comparison.validate(_Context(tmp_path / "data", "eqasim_uniform"))

    before = token()
    assert set(before["files"]) == set(tables)
    for name in tables:
        (srv / name).write_bytes(b"a,b\r\n1,2\r\n")  # CRLF checkout of the same table: same token
        assert token() == before
        (srv / name).write_bytes(b"a,b\n1,3\n")
        assert token() != before
        (srv / name).write_bytes(b"a,b\n1,2\n")
    for name in tables:
        (srv / name).unlink()
        with pytest.raises(RuntimeError, match=name):
            token()
        (srv / name).write_bytes(b"a,b\n1,2\n")


def test_the_real_stage_tokens_hash_the_committed_table():
    committed = COMMITTED_DATA / "braunschweig" / "srv" / TABLE
    expected = M.reference_file_token(COMMITTED_DATA, "srv_mapped")
    assert list(expected) == [TABLE] and committed.is_file()
    for stage in (trips_stage, trips_day_stage):
        assert stage.validate(_Context(COMMITTED_DATA, "srv_mapped"))["files"] == expected
