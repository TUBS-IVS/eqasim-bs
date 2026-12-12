import gzip
import inspect
import pickle
from pathlib import Path
from types import SimpleNamespace

import pytest

from braunschweig.matsim.scenario import supply_gtfs, transit_next_day as t
from braunschweig.synpp_fork.output_hash import hash_stage_output
from matsim.runtime import java
from tests.test_transit_next_day import SCHEDULE, VEHICLES


class _Ctx:
    def __init__(self, path, hours):
        self._path, self._cfg, self.stages, self.configs = str(path), {t.KEY_NEXT_DAY_HOURS: hours}, [], {}

    def path(self, name=None):
        return self._path

    def config(self, key, default=None):
        self.configs[key] = default
        return self._cfg.get(key, default)

    def stage(self, name):
        self.stages.append(name)
        if name == "data.spatial.iris":
            return SimpleNamespace(crs="EPSG:25832")


def _write_gtfs(root, calendar, calendar_dates=None):
    root.mkdir(parents=True, exist_ok=True)
    (root / "calendar.txt").write_text(calendar, encoding="utf-8")
    if calendar_dates is not None:
        (root / "calendar_dates.txt").write_text(calendar_dates, encoding="utf-8")
    return str(root)


def test_execute_renames_the_delegate_output_and_writes_the_extended_files(tmp_path, monkeypatch):
    (tmp_path / "transit_schedule.xml.gz").write_bytes(gzip.compress(SCHEDULE))
    (tmp_path / "transit_vehicles.xml.gz").write_bytes(gzip.compress(VEHICLES))
    monkeypatch.setattr(supply_gtfs.delegate, "execute",
                        lambda context: {"schedule_path": "transit_schedule.xml.gz",
                                         "vehicles_path": "transit_vehicles.xml.gz"})
    monkeypatch.setattr(supply_gtfs, "_estimated_service_day", lambda context: ("2026-06-12", 7))
    out = supply_gtfs.execute(_Ctx(tmp_path, 6.0))
    assert out["schedule_path"] == "transit_schedule.xml.gz"
    assert out["service_day_schedule_path"] == "transit_schedule_service_day.xml.gz"
    assert out["service_day_vehicles_path"] == "transit_vehicles_service_day.xml.gz"
    assert (tmp_path / "transit_schedule_service_day.xml.gz").exists()
    assert out["next_day"]["n_duplicated"] == 1
    assert out["estimated_service_day"] == ("2026-06-12", 7)
    assert "d1_d2" in gzip.decompress((tmp_path / "transit_schedule.xml.gz").read_bytes()).decode()


def test_execute_rejects_a_negative_horizon(tmp_path, monkeypatch):
    (tmp_path / "transit_schedule.xml.gz").write_bytes(gzip.compress(SCHEDULE))
    (tmp_path / "transit_vehicles.xml.gz").write_bytes(gzip.compress(VEHICLES))
    monkeypatch.setattr(supply_gtfs.delegate, "execute",
                        lambda context: {"schedule_path": "transit_schedule.xml.gz",
                                         "vehicles_path": "transit_vehicles.xml.gz"})
    monkeypatch.setattr(supply_gtfs, "_estimated_service_day", lambda context: ("2026-06-12", 7))
    with pytest.raises(ValueError):
        supply_gtfs.execute(_Ctx(tmp_path, -1.0))


def test_configure_declares_the_key_with_its_default(monkeypatch):
    monkeypatch.setattr(supply_gtfs.delegate, "configure", lambda context: None)
    ctx = _Ctx(".", 6.0)
    supply_gtfs.configure(ctx)
    assert ctx.configs[t.KEY_NEXT_DAY_HOURS] == t.DEFAULT_NEXT_DAY_HOURS
    assert "osm_road_enrichment" not in ctx.configs


def _convert(tmp_path, monkeypatch, mode, dates, *, timestamp=1, roads=True):
    root = tmp_path / "gtfs.cache"
    root.mkdir(exist_ok=True)
    ctx = _Ctx(root, 6.0)
    ctx._cfg.update(gtfs_date=mode, osm_road_enrichment=roads, java_binary="java", java_memory="1G",
                    java_hang_timeout_s=0, java_hang_min_cpu_seconds=0, pt2matsim_version="22.3")

    def convert(command, *, cwd, stdout):
        assert command[-4] == mode
        if stdout is not None:
            for date in dates:
                stdout.write(f"{timestamp} INFO Extracting schedule from date {date}\n".encode())
        Path(command[-2]).write_bytes(gzip.compress(SCHEDULE, mtime=0))
        Path(command[-1]).write_bytes(gzip.compress(VEHICLES, mtime=0))
        return SimpleNamespace(wait=lambda: 0)

    monkeypatch.setattr(java, "sp", SimpleNamespace(Popen=convert))
    monkeypatch.setattr(gzip, "time", SimpleNamespace(time=lambda: timestamp))
    monkeypatch.setattr(supply_gtfs, "_estimated_service_day", lambda context: None)
    return supply_gtfs.execute(ctx)


@pytest.mark.parametrize("mode", ["dayWithMostServices", "dayWithMostTrips"])
def test_automatic_service_date_and_output_hash_are_independent_of_road_flag_and_clock(
        tmp_path, monkeypatch, mode):
    def digest(timestamp, roads, date):
        result = _convert(tmp_path, monkeypatch, mode, [date], timestamp=timestamp, roads=roads)
        assert result["selected_service_date"] == date
        (tmp_path / "gtfs.p").write_bytes(pickle.dumps(result))
        return hash_stage_output(tmp_path, "gtfs", supply_gtfs._OUTPUT_HASH_EXCLUDE)

    first = digest(1, True, "2026-12-08")
    assert first["n_files"] == 4  # Both service-day files and both extended files.
    assert digest(2, False, "2026-12-08") == first
    assert digest(2, False, "2026-12-09") != first


@pytest.mark.parametrize("dates", [[], ["2026-12-08", "2026-12-09"]])
def test_automatic_selection_requires_one_distinct_converter_date(tmp_path, monkeypatch, dates):
    with pytest.raises(RuntimeError, match="Expected one service date"):
        _convert(tmp_path, monkeypatch, "dayWithMostServices", dates)


def test_validate_token_changes_with_the_helper_source(monkeypatch):
    first = supply_gtfs.validate(_Ctx(".", 6.0))
    assert first == supply_gtfs.validate(_Ctx(".", 6.0))
    real = inspect.getsource
    monkeypatch.setattr(inspect, "getsource",
                        lambda m: real(m) + "\nX = 1\n" if m is t else real(m))
    assert supply_gtfs.validate(_Ctx(".", 6.0)) != first


def test_a_pinned_gtfs_date_is_logged_instead_of_an_estimate(tmp_path, caplog):
    ctx = _Ctx(tmp_path, 6.0)
    ctx._cfg["gtfs_date"] = "2026-06-09"
    with caplog.at_level("INFO", logger=supply_gtfs.logger.name):
        assert supply_gtfs._estimated_service_day(ctx) is None
    assert any("service day not estimated: gtfs_date pinned to 2026-06-09" in r.getMessage()
               for r in caplog.records)
