"""The GRAL dispersion stage of the immission chain (#760), with a fake GRAL and one optional real run.

The fake is a Python script named ``GRAL.dll`` that the stage starts with ``immission_dotnet_binary`` set to
the Python interpreter. It reads the project files the stage wrote and answers in GRAL V26.01's formats:
situation ``s`` and source group ``g`` give the concentration ``10 s + g`` in the cell of column 1, row 2.
Its flow fields hold their weather line, and the residual is the wind direction / 10000, so a field stored or
read under the wrong situation number shows.
The real-GRAL test needs ``IMMISSION_GRAL_PATH`` (folder with GRAL.dll V26.01) and is skipped without it.
All emissions are placeholders.

Defects caught here: wrong weights or a lost chunk in the annual sum, a mirrored or shifted result raster,
a failed GRAL run taken as done (exit code 0) or a killed one whose files look complete, an interrupted run computed from the start or resumed under
changed inputs or beside other flow fields, a flow field reused for other weather, computed inside a dispersion run
or replaced by a second process, flow fields that do
not converge passing unseen or stopping a run they hardly matter for, another GRAL binary, and (real run) wrong file formats,
wind direction convention or a ``.gff`` that is not found again. For scripts/compute_immission_flow_fields.py:
fields stored under a fingerprint the stage does not look for, and failed fields reported as a complete store.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sys
import textwrap
import time
import types

import numpy as np
import pandas as pd
import pytest
import yaml

from braunschweig.immission import dispersion
from braunschweig.immission import domain as domain_module
from braunschweig.immission import gral_project as project
from braunschweig.immission import gral_run as run
from braunschweig.synpp_tokens import file_sha256

WEST, SOUTH = 600000.0, 5790000.0

FAKE_GRAL = textwrap.dedent(r'''
    import os, struct, sys
    directory, span = sys.argv[1], sys.argv[2]
    first, last = (int(v) for v in span.split(":")[1:])
    mode = os.environ.get("FAKE_GRAL_MODE", "")
    with open(os.environ["FAKE_GRAL_CALLS"], "a") as calls:
        calls.write(os.path.basename(directory) + "\n")
    os.chdir(directory)
    geb = [line.split("!")[0].strip() for line in open("GRAL.geb")]
    cell = float(geb[0])
    groups = [int(v) for v in geb[6].split(",") if v]
    west, south = float(geb[7]), float(geb[9])
    rows = [line.split(",") for line in open("line.dat").read().splitlines()[5:]]
    total = sum(float(r[13]) * ((float(r[6]) - float(r[3])) ** 2 + (float(r[7]) - float(r[4])) ** 2) ** 0.5
                for r in rows) * 0.001
    particles = int(open("in.dat").readline().split()[0]) * 3600
    dispersion = os.path.basename(os.getcwd()).startswith("gral_")
    if mode == "raised_particles" and dispersion:
        particles = particles * 3 // 2
    if mode == "wrong_emission":
        total *= 1.01
    with open("Logfile_GRALCore(%d_%d).txt" % (first, last), "w") as log:
        log.write("Total number of line source segments: %d\n" % (len(rows) - (mode == "dropped_segment")))
        log.write("Total emission [kg/h]: %s\n" % ("%.3f" % total).replace(".", ","))
        log.write("Using a total of %d particles (x part./s) within the model domain\n" % particles)
        if os.path.exists("buildings.dat"):
            log.write("Total number of blocked cells in 2D: %d\n" % (
                len(open("buildings.dat").readlines()) - (mode == "wrong_cells")))
    buildings = os.path.exists("buildings.dat")
    gff = open("GFF_FilePath.txt").readline().strip() if buildings else ""
    weather = open("meteopgt.all").read().splitlines()[2:]
    problems = []
    receptors = [line.split(",") for line in open("Receptor.dat").read().splitlines()[1:]] \
        if os.path.exists("Receptor.dat") else []
    for s in range(first, last + 1):
        print("Weather number: %d" % s)
        if mode == "crash_at_3" and s == 3:
            sys.exit(0)
        if buildings:
            field = os.path.join(gff, "%05d.gff" % s)
            own = ",".join(weather[s - 1].split(",")[:3])
            if not (os.path.exists(field) and os.path.exists("GRAL_geometries.txt") and open(field).read() == own
                    and mode != "refused_field"):
                direction = own.split(",")[0]
                print("ITERATION 100: 0,050")
                print("ITERATION 500: " + ("%.3f" % (float(direction) / 1000)).replace(".", ","))
                if mode == "not_converged" and direction == "9":
                    problems.append("GRAL Error: Convergence not fullfilled for flow field: %d" % s)
                open(field, "w").write(own)
                open("GRAL_geometries.txt", "w").write("geometry")
        for g in groups:
            if mode == "missing_file" and s == 2 and g == 2:
                continue
            with open("%05d-1%02d.con" % (s, g), "wb") as con:
                con.write(struct.pack("<i", -1))
                con.write(struct.pack("<iif", int(west + 1.5 * cell), int(south + 2.5 * cell), 10 * s + g))
                corner = {(2, 1): float("nan"), (3, 2): 500.0}.get((s, g))
                if mode == "lost_particle" and corner is not None:
                    con.write(struct.pack("<iif", int(west + 0.5 * cell), int(south + 0.5 * cell), corner))
                if mode in ("nan_east", "nan_north") and (s, g) == (2, 1):
                    con.write(struct.pack("<iif", int(west + (1.5 if mode == "nan_east" else 0.5) * cell),
                                          int(south + (1.5 if mode == "nan_north" else 0.5) * cell), float("nan")))
    if receptors:
        with open("ReceptorConcentrations.dat", "w") as out:
            out.write("header\n" * 6)
            for s in range(1, last + 1):
                out.write("" if s < first else "".join(
                    "NaN\t" if mode == "nan_receptor" and (s, g) == (2, 1) else "%d\t" % (100 * s + g + 1000 * r)
                    for g in groups for r in range(len(receptors))))
                out.write("\n")
        with open("Receptor_Timeseries_Transient.txt", "w", encoding="utf-16") as out:
            out.write("header\n" * 5 + "\nEst. statistical error [%%] SimulationSpan:(%d_%d)\t" % (first, last))
            if mode == "no_error_at_1" and first == 1:
                out.write("unreadable")
                sys.exit(0)
            out.write("".join("%d,0%%\t" % (first + g) for r in receptors for g in groups) + "\n")
    if mode == "problem_report":
        problems.append("GRAL Error: something fatal")
    if problems:
        open("Problemreport_GRAL.txt", "w").write("\n".join(problems) + "\n")
    if mode == "killed":
        sys.exit(137)
''')


class _Context:
    """Configure- and execute-time synpp stand-in: declared defaults, stage results and stage directories."""

    def __init__(self, root, values, results):
        self.root, self.values, self.results = root, dict(values), results
        self.declared = False

    def config(self, key, *default):
        if not self.declared:
            self.values.setdefault(key, *default)
            return self.values[key]
        assert not default, "synpp's ExecuteContext.config takes no default"
        return self.values[key]

    def stage(self, name):
        return self.results.get(name)

    def path(self, name=None):
        directory = self.root / (name or "dispersion")
        directory.mkdir(parents=True, exist_ok=True)
        return str(directory)


def _inputs(second_speed=2.0):
    """Three situations, two source groups on a 40 m domain; see ``test_annual_sum`` for the hand values."""
    hour_counts = np.zeros((3, 24), dtype=int)
    hour_counts[0, 0], hour_counts[0, 12], hour_counts[1, 0], hour_counts[2, 13] = 2, 1, 1, 4
    meteorology = {
        "situations": pd.DataFrame({
            "situation": [1, 2, 3], "wind_direction_degrees": [270.0, 90.0, 180.0],
            "wind_speed_meters_per_second": [3.0, second_speed, 4.0], "stability_class": [4, 6, 4],
            "hours": [3, 1, 4]}),
        "hour_counts": hour_counts, "valid_hours": 8, "anemometer_height_meters": 17.9,
        "surface_roughness_meters": 0.5, "sector_width_degrees": 10}
    factors = np.zeros((2, 24))
    factors[0, :12] = 1.0
    factors[1, :] = 0.5
    segments = pd.DataFrame({
        "source_group": [1, 2], "link": ["a", "b"], "x1": WEST + 5, "y1": SOUTH + 5, "x2": WEST + 35,
        "y2": [SOUTH + 5, SOUTH + 25], "width_meters": 7.0, "emission_kg_per_hour_km": [2.0, 1.0]})
    sources = {"segments": segments, "groups": [1, 2], "group_hour_factors": factors, "pollutant": "NOx"}
    return meteorology, sources


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """``build(**overrides)`` gives a stage context with the fake GRAL; ``calls()`` the started projects."""
    gral = tmp_path / "gral"
    gral.mkdir()
    (gral / "GRAL.dll").write_text(FAKE_GRAL, encoding="ascii")
    calls = tmp_path / "calls.txt"
    monkeypatch.setenv("FAKE_GRAL_CALLS", str(calls))
    monkeypatch.delenv("FAKE_GRAL_MODE", raising=False)
    # Package S owns line_sources; this stage only passes its arguments through and reports the share.
    monkeypatch.setitem(sys.modules, "braunschweig.immission.line_sources",
                        types.SimpleNamespace(emission_share_inside_buildings=lambda *args: 0.25))

    def build(second_speed=2.0, building_height=12.0, **overrides):
        meteorology, sources = _inputs(second_speed)
        heights = np.zeros((10, 10), dtype=np.float32)
        heights[7, 3] = building_height
        context = _Context(tmp_path / "cache", {
            domain_module.KEY_DOMAIN: [WEST, SOUTH, WEST + 40, SOUTH + 40], domain_module.KEY_EVALUATION_BUFFER: 0,
            dispersion.KEY_GRAL_PATH: str(gral), dispersion.KEY_GRAL_SHA256: file_sha256(gral / "GRAL.dll"),
            dispersion.KEY_DOTNET: sys.executable, dispersion.KEY_STORE: str(tmp_path / "store"),
            dispersion.KEY_CHUNK: 2,
            dispersion.KEY_RECEPTORS: [["free", WEST + 10, SOUTH + 10], ["roof", WEST + 14, SOUTH + 30],
                                       ["away", WEST + 500, SOUTH]],
            **overrides}, {})
        dispersion.configure(context)
        context.declared = True
        context.results = {dispersion.METEOROLOGY_STAGE: meteorology, dispersion.SOURCES_STAGE: sources,
                           dispersion.BUILDINGS_STAGE: {"height_path": "building_heights.npz", "enabled": True}}
        np.savez(os.path.join(context.path(dispersion.BUILDINGS_STAGE), "building_heights.npz"),
                 height_meters=heights)
        return context

    def started():
        projects = calls.read_text().split() if calls.exists() else []
        calls.unlink(missing_ok=True)
        return projects

    return types.SimpleNamespace(build=build, calls=started)


FLOW = ["flow_00001", "flow_00002", "flow_00003"]  # one process per field
DISPERSION = ["gral_00001_00002", "gral_00003_00003"]


def _report(context):
    with open(os.path.join(context.path(), dispersion.REPORT_FILE_NAME), encoding="utf-8") as handle:
        return json.load(handle)


def test_annual_sum_receptors_and_reuse(fake):
    context = fake.build()
    result = dispersion.execute(context)
    # w[s, g] = sum_h hour_counts[s, h] * factors[g, h] / 8:
    #   group 1 (factor 1 in hours 0..11): s1 2/8, s2 1/8, s3 0
    #   group 2 (factor 0.5 all day):      s1 1.5/8, s2 0.5/8, s3 2/8
    with np.load(os.path.join(context.path(), result["accumulated_path"])) as data:
        field = data["concentration"]
    assert field.shape == (2, 10, 10) and field.dtype == np.float32
    assert field[0, 2, 1] == pytest.approx((2 * 11 + 1 * 21) / 8)
    assert field[1, 2, 1] == pytest.approx((1.5 * 12 + 0.5 * 22 + 2 * 32) / 8)
    assert np.count_nonzero(field) == 2
    table = result["receptors"].set_index(["receptor_id", "source_group"])
    # The fake gives 100 s + g at the first receptor; chunk errors are (first situation + g) percent.
    assert table.loc[("free", 1), "concentration"] == pytest.approx((2 * 101 + 1 * 201) / 8)
    first_chunk, second_chunk = 1.5 * 102 + 0.5 * 202, 2 * 302
    assert table.loc[("free", 2), "concentration"] == pytest.approx((first_chunk + second_chunk) / 8)
    assert table.loc[("free", 2), "relative_error"] == pytest.approx(
        (first_chunk * 0.03 + second_chunk * 0.05) / (first_chunk + second_chunk))
    assert set(result["receptors"]["receptor_id"]) == {"free"}  # no value on a roof or outside the domain
    assert list(result["residuals"]["flow_field"]) == ["computed"] * 3
    assert list(result["residuals"]["residual"]) == pytest.approx([0.027, 0.009, 0.018])
    report = _report(context)
    assert {r["receptor_id"]: r["status"] for r in report["receptors"]} == {
        "free": "ok", "roof": "inside_building", "away": "outside_domain"}
    assert report["emission_share_on_segments_in_building_cells"] == 0.25
    assert report["flow_fields_above_stop_residual"] == 2
    # Group 1 has only the first chunk (2 %), group 2 the mean above; both are 1/8 of a weighted sum.
    group_1, group_2 = 0.02 * (2 * 101 + 201), first_chunk * 0.03 + second_chunk * 0.05
    total = 2 * 101 + 201 + first_chunk + second_chunk
    error = report["receptor_statistical_error_of_the_annual_mean"]["free"]
    assert error["not_cancelling"] == pytest.approx((group_1 + group_2) / total)
    assert error["independent"] == pytest.approx((group_1 ** 2 + group_2 ** 2) ** 0.5 / total)
    assert report["flow_fields_above_stop_residual_hour_share"] == pytest.approx(7 / 8)
    assert report["flow_fields_reported_not_converged"] == []
    assert fake.calls() == FLOW + DISPERSION

    # The same inputs again: everything comes from the checkpoints.
    again = dispersion.execute(fake.build())
    assert fake.calls() == [] and _report(context)["chunks_resumed"] == 2
    assert again["receptors"].equals(result["receptors"])

    # Other weather in situation 2 only: dispersion runs again, only that flow field is computed.
    changed = dispersion.execute(fake.build(second_speed=2.5))
    assert fake.calls() == ["flow_00002"] + DISPERSION
    assert list(changed["residuals"]["flow_field"]) == ["reused", "computed", "reused"]
    assert list(changed["residuals"]["residual"]) == pytest.approx([0.027, 0.009, 0.018])

    # Another building raster: no stored field fits.
    rebuilt = dispersion.execute(fake.build(building_height=20.0))
    assert list(rebuilt["residuals"]["flow_field"]) == ["computed"] * 3


@pytest.mark.parametrize("mode, message", [
    ("problem_report", "something fatal"), ("missing_file", "00002-102.con"), ("dropped_segment", "dropped some"),
    ("wrong_emission", "total emission"), ("wrong_cells", "blocked 0 flow cells"),
    ("raised_particles", "raises the particles by 50"), ("refused_field", "did not accept"),
    ("killed", "exit code 137")])
def test_a_run_that_did_not_end_properly_is_not_taken_as_done(fake, monkeypatch, mode, message):
    monkeypatch.setenv("FAKE_GRAL_MODE", mode)
    context = fake.build()
    with pytest.raises(RuntimeError, match=message):
        dispersion.execute(context)
    store = context.values[dispersion.KEY_STORE]
    assert not [name for _, _, names in os.walk(store) for name in names if name.startswith("chunk")]


def test_unconverged_flow_fields_are_bounded_by_their_hours(fake, monkeypatch):
    monkeypatch.setenv("FAKE_GRAL_MODE", "not_converged")  # situation 2, one of the 8 hours
    with pytest.raises(RuntimeError, match="12.5%"):
        dispersion.execute(fake.build())
    assert fake.calls() == FLOW, "the bound stops the run before any dispersion"
    context = fake.build(**{dispersion.KEY_UNCONVERGED: 0.2})
    result = dispersion.execute(context)
    assert fake.calls() == DISPERSION
    assert list(result["residuals"]["converged"]) == [True, False, True]
    report = _report(context)
    assert report["flow_fields_reported_not_converged"] == [2]
    assert report["flow_fields_reported_not_converged_hour_share"] == pytest.approx(1 / 8)
    dispersion.execute(fake.build(**{dispersion.KEY_UNCONVERGED: 0.2}))  # from the checkpoints
    assert _report(context)["flow_fields_reported_not_converged"] == [2]


def test_lost_particles_do_not_reach_the_field_and_are_reported(fake, monkeypatch, caplog):
    monkeypatch.setenv("FAKE_GRAL_MODE", "lost_particle")  # NaN in one corner cell, a finite 500 in another
    context = fake.build()
    result = dispersion.execute(context)
    with np.load(os.path.join(context.path(), result["accumulated_path"])) as data:
        field = data["concentration"]
    assert field[0, 2, 1] == pytest.approx((2 * 11 + 1 * 21) / 8)
    assert np.count_nonzero(field) == 2, "neither the NaN nor the finite value of a corner cell is used"
    assert "00002-101.con" in caplog.text and "00003-102.con" in caplog.text
    report = _report(context)
    assert (report["concentration_files_with_lost_particles"], report["concentration_files"]) == (2, 6)
    dispersion.execute(fake.build())  # from the checkpoints
    assert _report(context)["concentration_files_with_lost_particles"] == 2


@pytest.mark.parametrize("corner, spoilt", [
    (2.0, False), (np.nan, True), (170.0, True),
    (7.0, False)])  # above the mean, but not twice the highest neighbour
def test_the_corner_cell_takes_the_mean_of_its_neighbours(corner, spoilt):
    field = np.full((20, 20), 1.0, dtype=np.float32)
    field[0, 1], field[1, 0], field[1, 1] = 2.0, 3.0, 4.0
    field[0, 0] = corner
    assert project.replace_corner_cell(field) is spoilt
    assert field[0, 0] == 3.0


@pytest.mark.parametrize("mode", ["nan_east", "nan_north", "nan_receptor"])
def test_nan_in_any_other_cell_or_at_a_receptor_stops_the_run(fake, monkeypatch, mode):
    monkeypatch.setenv("FAKE_GRAL_MODE", mode)
    with pytest.raises(ValueError, match="negative or non-finite"):
        dispersion.execute(fake.build())


def test_too_few_particles_stop_the_run_before_the_flow_pass(fake):
    # 2 segments with at least 16 particles each against 10 configured ones.
    with pytest.raises(RuntimeError, match="raises the particles by 220"):
        dispersion.execute(fake.build(immission_particles_per_second=1, immission_dispersion_time_seconds=10))
    assert fake.calls() == []


def test_a_checkpoint_is_held_against_the_particle_bound_of_the_run_that_reads_it(fake, monkeypatch):
    monkeypatch.setenv("FAKE_GRAL_MODE", "raised_particles")
    dispersion.execute(fake.build(**{dispersion.KEY_PARTICLE_RAISE: 0.6}))
    fake.calls()
    with pytest.raises(RuntimeError, match="raises the particles by 50"):
        dispersion.execute(fake.build())
    assert fake.calls() == []


def test_the_target_error_flags_receptors_above_it_and_those_without_an_estimate(fake, monkeypatch):
    context = fake.build(**{dispersion.KEY_RECEPTOR_ERROR: 0.001})
    dispersion.execute(context)
    report = _report(context)
    assert report["receptors_above_the_target_error"] == ["free"] and not report["receptors_with_an_unknown_error"]

    dispersion.execute(fake.build())  # default 10 %, errors of 2 to 5 %
    report = _report(context)
    assert not report["receptors_above_the_target_error"] and not report["receptors_with_an_unknown_error"]

    shutil.rmtree(os.path.join(context.values[dispersion.KEY_STORE], "runs"))
    monkeypatch.setenv("FAKE_GRAL_MODE", "no_error_at_1")
    dispersion.execute(fake.build())
    report = _report(context)
    assert not report["receptors_above_the_target_error"]
    assert report["receptors_with_an_unknown_error"] == ["free"]


def test_a_wrong_target_error_stops_before_gral_runs(fake):
    with pytest.raises(ValueError, match=dispersion.KEY_RECEPTOR_ERROR):
        dispersion.execute(fake.build(**{dispersion.KEY_RECEPTOR_ERROR: 0}))
    assert fake.calls() == []


def _replace_stored_fields(store):
    """What another run leaves that computed the same fields again: other bytes, with a fitting ``field.json``."""
    for base, _, names in os.walk(os.path.join(store, "fields")):
        if "field.gff" in names:
            field, note = os.path.join(base, "field.gff"), os.path.join(base, "field.json")
            with open(field, "a") as handle:
                handle.write("x")
            with open(note) as handle:
                content = json.load(handle)
            with open(note, "w") as handle:
                json.dump({**content, "sha256": file_sha256(field)}, handle)


def test_a_field_replaced_by_another_run_is_refused(fake, monkeypatch):
    """Field and ``field.json`` fit each other, but not the record of the run that reads them."""
    computed = run.flow_fields

    def replaced_after(catalogue, options, situations):
        records = computed(catalogue, options, situations)
        _replace_stored_fields(options.store)
        return records

    monkeypatch.setattr(run, "flow_fields", replaced_after)
    with pytest.raises(RuntimeError, match="sha256"):
        dispersion.execute(fake.build())


def test_a_checkpoint_of_another_flow_field_is_computed_again(fake):
    """Otherwise a comparison of two emission inputs would hold a difference of the wind as well."""
    context = fake.build()
    dispersion.execute(context)
    fake.calls()
    _replace_stored_fields(context.values[dispersion.KEY_STORE])
    with pytest.raises(RuntimeError, match="did not accept"):  # the fake GRAL knows only its own bytes
        dispersion.execute(fake.build())
    assert fake.calls() == DISPERSION[:1]


def test_a_field_stored_by_a_second_process_in_the_meantime_is_kept(fake, tmp_path, monkeypatch):
    """The parallel solver never repeats a field, so replacing it would spoil what the other run computes on it."""
    catalogue = _catalogue(gral_sha256="a")
    options = run.Options([sys.executable, str(tmp_path / "gral" / "GRAL.dll")], str(tmp_path / "store"),
                          str(tmp_path / "work"))
    process, others = run.run_process, []

    def second_process_is_faster(*arguments):
        lines = process(*arguments)
        if not others:
            others.append(None)  # the nested call below must not nest again
            run.flow_fields(catalogue, run.Options(options.command, options.store, str(tmp_path / "work_2")), [1])
            _replace_stored_fields(options.store)
        return lines

    monkeypatch.setattr(run, "run_process", second_process_is_faster)
    record, = run.flow_fields(catalogue, options, [1])
    field, = (tmp_path / "store" / "fields").rglob("field.gff")
    assert field.read_text().endswith("x") and record["sha256"] == file_sha256(field)
    assert {path.name for path in field.parent.iterdir()} == {"field.gff", "field.json"}


def test_a_store_step_killed_halfway_leaves_no_record_of_an_older_field(fake, tmp_path, monkeypatch):
    """A record whose field is gone must not survive beside a new field: its sha256 would refuse that one for good."""
    catalogue = _catalogue(gral_sha256="a")
    options = run.Options([sys.executable, str(tmp_path / "gral" / "GRAL.dll")], str(tmp_path / "store"),
                          str(tmp_path / "work"))
    run.flow_fields(catalogue, options, [1])
    field, = (tmp_path / "store" / "fields").rglob("field.gff")
    field.unlink()
    replace = os.replace

    def killed_before_the_record(source, target):
        if os.path.basename(target) == "field.json":
            raise KeyboardInterrupt
        replace(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", killed_before_the_record)
        with pytest.raises(KeyboardInterrupt):
            run.flow_fields(catalogue, options, [1])
    assert run.missing_flow_fields(catalogue, options, [1]) == [1]
    record, = run.flow_fields(catalogue, options, [1])
    assert record["flow_field"] == "computed" and record["sha256"] == file_sha256(field)


def test_a_changed_stored_field_is_refused(fake):
    context = fake.build()
    dispersion.execute(context)
    store = context.values[dispersion.KEY_STORE]
    shutil.rmtree(os.path.join(store, "runs"))
    for base, _, names in os.walk(os.path.join(store, "fields")):
        if "field.gff" in names:
            with open(os.path.join(base, "field.gff"), "a") as handle:
                handle.write("x")
    with pytest.raises(RuntimeError, match="sha256"):
        dispersion.execute(context)


@pytest.fixture
def ahead(fake, tmp_path, monkeypatch):
    """``run(*options)`` starts scripts/compute_immission_flow_fields.py on the inputs of ``fake.build()``."""
    from scripts import compute_immission_flow_fields as script

    context = fake.build()
    config = tmp_path / "run.yml"
    config.write_text(yaml.safe_dump({"config": context.values}), encoding="utf-8")

    def write_buildings(stage_context):
        shutil.copy(os.path.join(context.path(dispersion.BUILDINGS_STAGE), "building_heights.npz"), stage_context.path())
        return context.results[dispersion.BUILDINGS_STAGE]

    for module, execute in ((script.meteorology, lambda _: context.results[dispersion.METEOROLOGY_STAGE]),
                            (script.buildings, write_buildings)):
        monkeypatch.setattr(module, "configure", lambda _: None)
        monkeypatch.setattr(module, "execute", execute)
    work = tmp_path / "work"

    def start(*options):
        return script.main(["--config", str(config), "--work", str(work), "--minimum-disk-gb", "0",
                            "--minimum-memory-gb", "0", "--poll-seconds", "0.05", *options])

    def records():
        return [json.loads(line) for line in (work / "flow_fields.jsonl").read_text().splitlines()]

    return types.SimpleNamespace(run=start, records=records, context=context, control=work / "control")


def test_the_stage_finds_the_flow_fields_computed_ahead(fake, ahead):
    assert ahead.run("--situations", "2") == 0
    assert fake.calls() == ["flow_00002"]
    assert ahead.run("--workers", "2", "3") == 0  # the other two, by two workers at once
    assert sorted(fake.calls()) == ["flow_00001", "flow_00003"]
    assert {r["situation"]: r["residual"] for r in ahead.records()} == pytest.approx({1: 0.027, 2: 0.009, 3: 0.018})
    result = dispersion.execute(ahead.context)
    assert fake.calls() == DISPERSION, "the stage computes no flow field again"
    assert list(result["residuals"]["flow_field"]) == ["reused"] * 3
    assert ahead.run() == 0 and fake.calls() == []
    next(ahead.control.parents[1].glob("store/fields/*/field.gff")).unlink()
    assert ahead.run("--dry-run") == 1, "field.json alone is no stored field"


def test_failed_or_stopped_flow_fields_are_not_reported_as_complete(fake, ahead, monkeypatch):
    monkeypatch.setenv("FAKE_GRAL_MODE", "problem_report")  # GRAL still exits with code 0
    assert ahead.run() == 1
    assert [r["flow_field"] for r in ahead.records()] == ["failed"] * 3 and len(fake.calls()) == 3
    monkeypatch.delenv("FAKE_GRAL_MODE")
    (ahead.control / "stop").touch()
    assert ahead.run() == 1 and fake.calls() == []


@pytest.mark.parametrize("content", ["0", "8,8", None])
def test_an_unusable_control_file_costs_no_field(fake, ahead, monkeypatch, content):
    compute = run.flow_fields

    def spoil_control_file(*arguments):
        path = ahead.control / "workers"
        path.unlink(missing_ok=True) if content is None else path.write_text(content)
        return compute(*arguments)

    monkeypatch.setattr(run, "flow_fields", spoil_control_file)
    assert ahead.run() == 0
    assert sorted(r["situation"] for r in ahead.records()) == [1, 2, 3]


def test_workers_that_waited_for_memory_do_not_start_together(fake, ahead, monkeypatch):
    """Each must see the memory the previous GRAL has taken, or they overfill a shared server at once."""
    from scripts import compute_immission_flow_fields as script

    begin, starts, compute = time.monotonic(), [], run.flow_fields
    monkeypatch.setattr(script.psutil, "virtual_memory", lambda: types.SimpleNamespace(
        available=0 if time.monotonic() - begin < 1.0 else 1e12))
    monkeypatch.setattr(run, "flow_fields", lambda *a: (starts.append(time.monotonic()), compute(*a))[1])
    assert ahead.run("--workers", "1", "1", "1", "--minimum-memory-gb", "1") == 0
    assert len(starts) == 3 and min(np.diff(sorted(starts))) > 0.1  # 4 polls of 0.05 s, less the scheduler's jitter


def test_a_full_disk_after_the_last_field_does_not_keep_the_script_waiting(fake, ahead, monkeypatch):
    checked_in_vain = []

    def disk_usage(_):
        full = (ahead.control.parent / "flow_fields.jsonl").exists()  # the only requested field is stored
        if full:
            checked_in_vain.append(True)
            (ahead.control / "stop").touch()  # ends the script where it would wait for ever
        return types.SimpleNamespace(free=0 if full else 1e12)

    monkeypatch.setattr(shutil, "disk_usage", disk_usage)
    assert ahead.run("--situations", "2", "--minimum-disk-gb", "1") == 0
    assert not checked_in_vain


def test_a_full_work_folder_on_its_own_volume_stops_new_fields(fake, ahead, monkeypatch):
    def disk_usage(path):
        full = os.path.samefile(path, ahead.control.parent)
        if full:
            (ahead.control / "stop").touch()  # ends the script where it would wait for room
        return types.SimpleNamespace(free=0 if full else 1e12)

    monkeypatch.setattr(shutil, "disk_usage", disk_usage)
    assert ahead.run("--minimum-disk-gb", "1") == 1 and fake.calls() == []


def _catalogue(**changes):
    area = domain_module.Domain(WEST, SOUTH, WEST + 40, SOUTH + 40, evaluation_buffer=0.0)
    heights = np.zeros((10, 10))
    heights[7, 3] = changes.pop("height", 12.0)
    text, _ = project.buildings_text(heights, area)
    assert text == f"{WEST + 14:.3f},{SOUTH + 30:.3f},0,{heights[7, 3]:.2f}\n"  # column 3 east, row 7 north
    segments = _inputs()[1]["segments"]
    segments["emission_kg_per_hour_km"] *= changes.pop("rate", 1.0)
    values = {
        "domain": area, "sources": project.line_sources(segments, area, 0.5), "meteo_header": "17.9,1,10",
        "meteo_lines": ["27,3,4", "9,2,6"], "roughness_meters": 0.5, "buildings": text, "receptors": [],
        "receptor_height_meters": 3.0, "weights": np.ones((2, 2)), "hour_shares": np.array([0.5, 0.5]),
        "gral_sha256": "a", "settings": project.Settings(**changes.pop("settings", {}))}
    return run.Catalogue(**{**values, **changes})


@pytest.mark.parametrize("changes, new_field, new_run", [
    ({"roughness_meters": 0.6}, True, True), ({"height": 13.0}, True, True), ({"gral_sha256": "b"}, True, True),
    ({"meteo_header": "10,1,10"}, True, True), ({"meteo_lines": ["27,3.1,4", "9,2,6"]}, True, True),
    ({"settings": {"flow_maximum_iterations": 600}}, True, True), ({"settings": {"vertical_layers": 50}}, True, True),
    ({"settings": {"flow_reproducible": True}}, True, True),
    ({"meteo_lines": ["27,3,4", "9,2.1,6"]}, False, True), ({"rate": 2.0}, False, True),
    ({"weights": np.full((2, 2), 2.0)}, False, True), ({"settings": {"particles_per_second": 200}}, False, True),
    ({"settings": {"slice_height_meters": 4.0}}, False, True), ({"settings": {"threads": 3}}, False, False),
    ({"domain": domain_module.Domain(WEST, SOUTH, WEST + 40, SOUTH + 40, concentration_cell=5.0,
                                     evaluation_buffer=0.0)}, False, True)])
def test_store_keys_follow_what_the_field_and_the_run_depend_on(changes, new_field, new_run):
    base, changed = _catalogue(), _catalogue(**changes)
    assert (run.field_fingerprint(base, 1) != run.field_fingerprint(changed, 1)) == new_field
    assert (run.run_fingerprint(base) != run.run_fingerprint(changed)) == new_run


def test_the_run_key_names_the_loaded_code_without_its_comments(tmp_path):
    """A module edited after its import must not store old results under the key of the new code."""
    with open(run.__file__, encoding="utf-8") as handle:
        source = handle.read()

    def load(name, text):
        path = tmp_path / f"{name}.py"
        path.write_text(text, encoding="utf-8")
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        finally:
            del sys.modules[name]
        return module, path

    changed_source = source.replace("GRAL_STOP_RESIDUAL = 0.012", "GRAL_STOP_RESIDUAL = 0.013")
    assert changed_source != source
    key = run.run_fingerprint(_catalogue())
    original, path = load("gral_run_original", source)
    path.write_text(changed_source, encoding="utf-8")
    assert original.run_fingerprint(_catalogue()) == key
    assert load("gral_run_commented", source + "\n# a comment\n")[0].run_fingerprint(_catalogue()) == key
    assert load("gral_run_changed", changed_source)[0].run_fingerprint(_catalogue()) != key


@pytest.mark.parametrize("maximum", [100, 550])
def test_iterations_that_blind_the_convergence_report_are_refused(maximum):
    with pytest.raises(ValueError, match="multiples of 100"):
        project.Settings(flow_maximum_iterations=maximum)


def test_an_interrupted_run_resumes_after_the_last_complete_chunk(fake, monkeypatch):
    monkeypatch.setenv("FAKE_GRAL_MODE", "crash_at_3")
    with pytest.raises(RuntimeError):
        dispersion.execute(fake.build())
    assert fake.calls() == FLOW + DISPERSION
    monkeypatch.delenv("FAKE_GRAL_MODE")
    result = dispersion.execute(fake.build())
    assert fake.calls() == ["gral_00003_00003"]
    with np.load(os.path.join(fake.build().path(), result["accumulated_path"])) as data:
        assert data["concentration"][0, 2, 1] == pytest.approx((2 * 11 + 1 * 21) / 8)


def test_another_binary_and_a_source_on_the_border_stop_before_gral_runs(fake):
    with pytest.raises(ValueError, match="sha256"):
        dispersion.execute(fake.build(**{dispersion.KEY_GRAL_SHA256: "0" * 64}))
    context = fake.build()
    context.results[dispersion.SOURCES_STAGE]["segments"].loc[0, "x1"] = WEST  # GRAL would drop it silently
    with pytest.raises(ValueError, match="border"):
        dispersion.execute(context)
    assert fake.calls() == []


@pytest.mark.skipif(not os.environ.get("IMMISSION_GRAL_PATH"), reason="IMMISSION_GRAL_PATH (GRAL V26.01) not set")
def test_real_gral_round_trip_downwind_linearity_and_stored_fields(tmp_path):
    """One to two minutes: a flow pass and two dispersion runs of two situations, 75 x 75 flow cells, one building.

    Linearity holds exactly because every dispersion reads the stored flow fields: on a field GRAL has just
    computed the particle paths differ slightly (measured: 1 % mean cell difference).
    """
    binary = os.path.join(os.environ["IMMISSION_GRAL_PATH"], "GRAL.dll")
    assert file_sha256(binary) == dispersion.GRAL_V2601_SHA256
    area = domain_module.Domain(WEST, SOUTH, WEST + 300, SOUTH + 300, flow_cell=4.0, concentration_cell=4.0,
                                evaluation_buffer=0.0)
    heights = np.zeros(area.shape(4.0))
    heights[55:60, 10:15] = 12.0  # north-west, away from the compared strips
    settings = project.Settings(threads=min(6, os.cpu_count() or 1), particles_per_second=50,
                                flow_maximum_iterations=200)

    def catalogue(rate):
        sources = project.line_sources(pd.DataFrame({
            "source_group": [1], "x1": [WEST + 50], "y1": [SOUTH + 150], "x2": [WEST + 250], "y2": [SOUTH + 150],
            "width_meters": [7.0], "emission_kg_per_hour_km": [rate]}), area, settings.source_height_meters)
        return run.Catalogue(
            domain=area, settings=settings, sources=sources, meteo_header=project.meteo_header(10, 10),
            # Wind FROM south, then from north.
            meteo_lines=[project.meteo_line(180, 3.0, 4), project.meteo_line(0, 3.0, 4)],
            roughness_meters=0.5, buildings=project.buildings_text(heights, area)[0],
            receptors=[(WEST + 150, SOUTH + 170)], receptor_height_meters=3.0, weights=np.array([[1.0], [1.0]]),
            hour_shares=np.array([0.5, 0.5]),
            gral_sha256=dispersion.GRAL_V2601_SHA256)

    options = run.Options(command=[shutil.which("dotnet") or "dotnet", binary], store=str(tmp_path / "store"),
                          work_directory=str(tmp_path / "work"), situation_timeout_seconds=600,
                          keep_situation_fields=True)
    single = run.run_catalogue(catalogue(1.0), options)
    fields = [project.read_con(os.path.join(single["run_directory"], "situations", project.con_file_name(s, 1)), area)
              for s in (1, 2)]
    for field in fields:
        project.replace_corner_cell(field)  # as the stage does with every file
    north, south = slice(40, 50), slice(25, 35)  # 10 to 50 m from the road at row 37.5
    for field, downwind, upwind in ((fields[0], north, south), (fields[1], south, north)):
        assert field[downwind, 25:50].mean() > 5 * field[upwind, 25:50].mean()
    np.testing.assert_allclose(single["concentration"][0], fields[0] + fields[1], rtol=1e-6)
    assert single["receptor"][0, 0] > 0 and np.isfinite(single["receptor_error"][0, 0])
    assert [record["flow_field"] for record in single["records"]] == ["computed", "computed"]

    double = run.run_catalogue(catalogue(2.0), options)
    assert [record["flow_field"] for record in double["records"]] == ["reused", "reused"]
    np.testing.assert_allclose(double["concentration"], 2 * single["concentration"], rtol=1e-5)
    np.testing.assert_allclose(double["receptor"], 2 * single["receptor"], rtol=1e-5)
