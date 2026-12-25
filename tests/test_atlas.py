"""Results page builder (braunschweig.analysis.atlas): the number decisions, the fail-fast checks and the
page policy (opens from a folder, no colour literal outside the tokens, every text key present).

Expected values are hand-computed; the builder's end-to-end run on prod100_cold_20261205 is recorded in run
manifest results-page-prod100-cold-20261205-2026-12-18.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import re
import shutil
import sys
import types
from pathlib import Path

import pandas as pd
import pytest

from braunschweig.analysis.atlas import classes, compare, inputs, outward, pro, text, tokens, views
from braunschweig.analysis.atlas import build as build_module

WEB = build_module.WEB_DIR


def test_the_committed_tokens_pass_the_colour_gates_and_weak_colours_are_refused():
    committed = tokens.load()  # raises if any gate fails
    assert tokens.check(committed) == []
    css = tokens.css_variables(committed)
    assert "--field: #2337C6;" in css and "--mode-car-passenger: #C46A35;" in css
    # Each defect a careless edit could introduce must be named, not pass silently.
    defects = {
        "ink": ("palette", "inkSecondary", "#9AA0A6"),           # grey text below 4.5:1 on paper
        "ramp": ("fieldRamp", 1, "#3E50CD"),                     # a ramp step too close to its neighbour
        "adjacent": ("modes", "car_passenger", "#9A3326"),       # passenger almost the car colour
        "midpoint": ("diverging", "mid", "#D9B0B0"),             # a hue at the diverging midpoint
    }
    for name, (group, key, value) in defects.items():
        broken = copy.deepcopy(committed)
        if group == "modes":
            broken["modes"]["colors"][key] = value
        else:
            broken[group][key] = value
        assert tokens.check(broken), name


def test_values_are_classed_as_displayed_and_the_histogram_holds_every_municipality():
    values = {"a": 49.6, "b": 50.0, "c": 54.94, "d": 65.0, "e": 12.0}
    result = classes.choropleth(values, {"breaks": [50, 55, 60, 65], "decimals": 0, "histogram_bin": 5})
    # 49.6 is shown as 50 and so drawn in the class 50-55; 54.94 shows as 55 -> class 55-60; 65 opens the top class.
    assert result["classes"] == {"a": 1, "b": 1, "c": 2, "d": 4, "e": 0}
    assert result["counts"] == [1, 2, 1, 0, 1]
    assert result["labels"][0] == [None, 50] and result["labels"][-1] == [65, None]
    bins = result["histogram"]
    assert sum(b["n"] for b in bins) == 5 and bins[0]["lo"] == 10 and bins[-1]["hi"] == 70
    assert {(b["lo"], b["cls"]) for b in bins if b["n"]} == {(10, 0), (50, 1), (55, 2), (65, 4)}
    skewed = classes.choropleth({"a": 30.0, "b": 700.0}, {"breaks": [50, 100, 200, 500], "decimals": 0,
                                                         "histogram_bin": None})
    assert [b["n"] for b in skewed["histogram"]] == [1, 0, 0, 0, 1]


def test_fractional_bins_hold_the_largest_value_and_every_bin_has_the_class_of_its_values():
    # Regression: float edges built by repeated addition dropped the maximum (0.6 / 0.05 is 11.999...), and a
    # bin of width 2 between the breaks 95 and 99 was coloured by its lower edge while holding values of two classes.
    spec = {"breaks": [0.2, 0.3, 0.4, 0.5], "decimals": 2, "histogram_bin": 0.05}
    values = dict(zip("abcdef", [0.15, 0.30, 0.35, 0.60, 0.70, 0.95]))
    result = classes.choropleth(values, spec)
    assert result["classes"] == {"a": 0, "b": 2, "c": 2, "d": 4, "e": 4, "f": 4}
    occupied = [(b["lo"], b["n"], b["cls"]) for b in result["histogram"] if b["n"]]
    assert occupied == [(0.15, 1, 0), (0.3, 1, 2), (0.35, 1, 2), (0.6, 1, 4), (0.7, 1, 4), (0.95, 1, 4)]
    assert classes.choropleth({"a": 0.41, "b": 0.6}, spec)["histogram"][-1]["n"] == 1
    for key, spec in views.load()["classes"].items():
        if spec["histogram_bin"] is None:
            continue
        lowest, highest = spec["breaks"][0] - 3 * spec["histogram_bin"], spec["breaks"][-1] + 3 * spec["histogram_bin"]
        steps = int(round((highest - lowest) / spec["histogram_bin"] * 2))
        probe = {str(i): lowest + i * spec["histogram_bin"] / 2 for i in range(steps + 1)}
        result = classes.choropleth(probe, spec)
        for item in result["histogram"]:
            inside = [z for z, v in result["values"].items() if item["lo"] <= v < item["hi"] - 1e-9]
            assert all(result["classes"][z] == item["cls"] for z in inside), (key, item)


@pytest.mark.parametrize("change,message", [
    (lambda v: v["classes"]["MB17"].update(breaks=[15, 15, 25, 30]), "strictly increasing"),
    (lambda v: v["classes"]["MB17"].update(breaks=[1, 2, 3, 4, 5]), "classes"),
    (lambda v: v["classes"]["US07"].update(histogram_bin=2), "not whole multiples"),
    # values are binned as displayed (whole percent): half-point bins stayed empty and were labelled "3-3"
    (lambda v: v["classes"]["MB04:walk"].update(histogram_bin=0.5), "no whole multiple of the display step"),
    (lambda v: v["network"]["road_groups"]["local"].append("motorway"), "road class motorway"),
    (lambda v: v.update(other_mode_bound_pp=-1), "other_mode_bound_pp"),
])
def test_a_wrong_display_setting_stops_the_build(change, message):
    settings = views.load()
    change(settings)
    with pytest.raises(ValueError, match=message):
        views.validate(settings)


class _Stage:
    """The part of StageTables that mode_shares reads."""

    def __init__(self, rows):
        self.long = pd.DataFrame(rows, columns=["indicator_id", "qualifier", "zone_system", "zone_id",
                                                "group_dimension", "value"])


def _shares(other_value, extra_qualifier="other"):
    rows = [["MB03", mode, "gemeinde", "g1", "all", value]
            for mode, value in (("car", 60.0), ("car_passenger", 10.0), ("pt", 9.0), ("bicycle", 10.0), ("walk", 11.0))]
    rows.append(["MB03", extra_qualifier, "gemeinde", "g1", "all", other_value])
    rows.append(["MB03", "car", "gemeinde", "unassigned", "all", 99.0])
    return _Stage(rows)


def test_modes_outside_the_shown_list_are_summed_and_bounded_never_dropped():
    modes = ["car", "car_passenger", "pt", "bicycle", "walk"]
    shares, without = outward.mode_shares(_shares(0.4, "outside"), "MB03", "gemeinde", modes, 1.0, 1)
    assert shares == {"g1": {"car": 60.0, "car_passenger": 10.0, "pt": 9.0, "bicycle": 10.0, "walk": 11.0,
                             "other": 0.4}} and without == []
    with pytest.raises(ValueError, match="other_mode_bound_pp"):
        outward.mode_shares(_shares(1.5, "outside"), "MB03", "gemeinde", modes, 1.0, 1)
    with pytest.raises(ValueError, match="neither shown modes"):
        outward.mode_shares(_shares(0.0, "ride_pooling"), "MB03", "gemeinde", modes, 1.0, 1)
    # A zone without a share (no trips) is returned to be counted on the page; above the municipality level it raises.
    gap = _shares(0.0, "outside")
    gap.long.loc[gap.long["qualifier"] == "pt", "value"] = float("nan")
    assert outward.mode_shares(gap, "MB03", "gemeinde", modes, 1.0, 1)[1] == ["g1"]
    gap.long["zone_system"] = "regiostar7"
    with pytest.raises(ValueError, match="no share of a shown mode"):
        outward.mode_shares(gap, "MB03", "regiostar7", modes, 1.0, 1)


def test_the_page_refuses_an_archive_the_indicator_stage_did_not_read(tmp_path):
    archive = tmp_path / "output" / "matsim_output"
    archive.mkdir(parents=True)
    (archive / "output_events.xml.gz").write_bytes(b"0123456789")
    (archive / "ARCHIVE_INFO.json").write_text(json.dumps({"created": "x"}), encoding="utf-8")
    actual = {"archive_info_sha256": inputs.sha256(archive / "ARCHIVE_INFO.json"), "events_size_bytes": 10}
    assert inputs.check_archive_identity({"archive_info": actual}, tmp_path / "output") == actual
    other = dict(actual, events_size_bytes=11)
    with pytest.raises(ValueError, match="not the one the indicator stage read"):
        inputs.check_archive_identity({"archive_info": other}, tmp_path / "output")


def test_a_text_without_its_english_version_fails_and_modeller_texts_need_german_only(tmp_path):
    path = tmp_path / "strings.yml"
    path.write_text('"page.region": {de: "Region", en: "Region"}\n"pro.run.lead": {de: "nur Deutsch"}\n',
                    encoding="utf-8")
    assert set(text.load(path)) == {"page.region", "pro.run.lead"}
    path.write_text('"page.region": {de: "Region"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="page.region: no text in en"):
        text.load(path)


def test_every_text_key_the_page_script_names_exists_in_both_languages():
    script = (WEB / "atlas.js").read_text(encoding="utf-8")
    strings = text.load()
    used = text.keys_in_script(script)
    assert "region.lead" in used and "mode." in used  # the scan sees keys and prefixes
    missing = sorted(key for key in used if not text.is_prefix(key) and key not in strings)
    assert missing == []


def test_the_page_opens_from_a_folder_and_keeps_every_colour_in_the_tokens():
    """Structural policy (justified source check): file:// forbids fetch and ES modules, the page must not reach
    the network, and colours, fonts and durations live only in design/tokens.json."""
    script = (WEB / "atlas.js").read_text(encoding="utf-8")
    style = (WEB / "atlas.css").read_text(encoding="utf-8")
    page = (WEB / "index.html").read_text(encoding="utf-8")
    for source in (script, style, page):
        assert not re.search(r"\bfetch\(|XMLHttpRequest|\bimport\s|type=\"module\"|https?://(?!www\.w3\.org/2000/svg)",
                             source)
    for source in (script, style):
        assert not re.search(r"#[0-9A-Fa-f]{3,8}\b|\brgba?\(|\bhsla?\(", source)
        assert "Barlow" not in source and "Newsreader" not in source
    # settings and texts of one run or manifest belong into views.yml, bound to it (never into the script)
    assert "defect_a2" not in script and "bast_2024" not in script
    assert '<script src="data/package.js"></script>' in page
    fonts = sorted(path.name for path in (WEB / "fonts").iterdir())
    assert "OFL-Barlow.txt" in fonts and "OFL-Newsreader.txt" in fonts
    assert {face[3] for face in build_module.FONT_FACES} <= set(fonts)


# ---------------------------------------------------------------------------------------------------------------
# Page data on the synthetic run of tests/atlas_fixture.py (three municipalities: A reliable, B low_sample, C no
# residents) and one end-to-end build. Values are hand-chosen in the fixture.
# ---------------------------------------------------------------------------------------------------------------

from tests import atlas_fixture as fx  # noqa: E402


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    """Writes the synthetic run once and builds the page once (about two seconds: VG250, land use, archive)."""
    root = tmp_path_factory.mktemp("atlas")
    arguments = fx.write_run(root)
    result = build_module.build(**arguments)
    text_js = (arguments["out"] / "data" / "package.js").read_text(encoding="utf-8")
    package = json.loads(text_js[len("window.ATLAS = "):].rstrip().rstrip(";"))
    stage = inputs.StageTables(arguments["indicators_dir"])
    gemeinden = [{"id": g, "kreis": g[:5]} for g in (fx.A, fx.B, fx.C)]
    return {"root": root, "arguments": arguments, "result": result, "package": package, "stage": stage,
            "gemeinden": gemeinden, "views": views.load(), "pages": {p["id"]: p for p in package["pages"]}}


def test_the_build_writes_a_folder_that_opens_alone_with_its_rows_and_provenance(run):
    out = run["arguments"]["out"]
    assert run["result"]["pages"] == ["region", "travel", "groups", "car", "day", "network", "form", "climate", "about",
                                      "run", "compare", "counts"]
    for name in ("index.html", "assets/atlas.js", "assets/atlas.css", "assets/fonts/OFL-Barlow.txt", "data/package.js",
                 "data/region.csv", "data/counts_empty_tables.csv", "PROVENANCE.txt"):
        assert (out / name).is_file(), name
    provenance = (out / "PROVENANCE.txt").read_text(encoding="utf-8")
    assert provenance.startswith(build_module.PROVENANCE_MARKER) and "NOT accepted as the status quo" in provenance
    assert run["package"]["provenance"]["builder_commit"] == "unknown"  # no git repository around the fixture
    assert "--font-display: 'Barlow'" in (out / "assets" / "atlas.css").read_text(encoding="utf-8")
    assert run["package"]["settings"] == {"proximity_km": 1.0, "residents_cross_border": 5}
    # the comparisons CSV keeps rows apart that one column alone would merge (settlement type x level, source x control)
    compare_rows = pd.read_csv(out / "data" / "compare.csv", dtype={"key": str})
    assert "72/grundschule" in set(compare_rows["key"]) and "PopulationSim/sex" in set(compare_rows["key"])
    # every value the comparisons page shows is in the CSV, also those outside a rows table (ADR-0273 D2)
    shown = {(r.comparison, "" if pd.isna(r.key) else r.key, r.field): r.value for r in compare_rows.itertuples()}
    assert float(shown[("srv_commute", "03101", "emd")]) == 0.035
    assert float(shown[("srv_commute", "", "region.emd")]) == 0.038
    assert float(shown[("education_srv", "kindergarten", "noise_floor")]) == 0.02
    assert float(shown[("departures", "", "emd")]) == 0.0066
    assert float(shown[("verbindungen", "weighted_tvd", "metrics.value")]) == 0.117
    assert float(shown[("integerizer", "03101", "mean_abs_error")]) == 16.4
    assert {c for c, _, _ in shown} == set(run["pages"]["compare"]["items"]) - {"commute_mode"}
    empty = pd.read_csv(out / "data" / "counts_empty_tables.csv")
    assert set(zip(empty["path"], empty["state"])) == {("matsim_output/analysis/general/run_info.csv", "header_only"),
                                                       ("simwrapper", "missing_folder")}


def _numbers(value, left_out: tuple, path: str = "") -> dict:
    """``{path: number}`` of every number in a page block, without the entries named in ``left_out``."""
    if path.rsplit(".", 1)[-1] in left_out or path in left_out:
        return {}
    if isinstance(value, dict):
        parts = [_numbers(v, left_out, f"{path}.{k}" if path else str(k)) for k, v in value.items()]
    elif isinstance(value, list):
        parts = [_numbers(v, left_out, f"{path}[{i}]") for i, v in enumerate(value)]
    else:
        return {path: float(value)} if isinstance(value, (int, float)) and not isinstance(value, bool) else {}
    return {k: v for part in parts for k, v in part.items()}


#: Entries of the package that are no shown value: class index and histogram bins (a tally of the municipality rows),
#: display formats, dot positions of the scatter (its labels are the shown numbers), the hour axis (an identity column).
NOT_SHOWN = ("classes", "histogram", "decimals", "formats", "form.values", "day.hours")
#: Identity columns of the page tables: with them every value is found as the thing it is, not only as a number.
IDENTITY = {"region": ["zone_id", "indicator_id"], "travel": ["indicator_id", "zone_system", "zone_id", "qualifier"],
            "groups": ["group_dimension", "group_value", "indicator_id", "qualifier"],
            "car": ["series", "zone_system", "zone_id"], "climate": ["series", "zone_system", "zone_id"],
            "day": ["zone_system", "zone_id", "mode", "hour"], "network": ["indicator_id", "vehicle", "road_group"]}


def _series_cells(key: str, series_map: dict, rs7: dict, study) -> dict:
    cells = {(key, "gemeinde", zone): value for zone, value in series_map["values"].items()}
    cells.update({(key, "regiostar7", zone): value for zone, value in rs7.items()})
    return {**cells, (key, "study_area", "study_area"): study}


def _cells_by_identity(pages: dict) -> dict:
    """``{page: {identity: number}}`` of what the script reads from the entries that are rows of the page tables."""
    region, travel, groups, car, day, network, climate = (pages[name] for name in (
        "region", "travel", "groups", "car", "day", "network", "climate"))
    cells = {page: {} for page in IDENTITY}
    cells["region"] = {**{(zone, "US01"): v for zone, v in region["map"]["values"].items()},
                       **{("study_area", f["key"]): f["value"] for f in region["facts"]}}
    blocks = {**travel["shares"], **travel["stats"], **{i: travel["per_mode"][i] for i in ("MB13", "MB14")}}
    for indicator, block in blocks.items():
        zones = [("study_area", "study_area", block["study_area"])] + [
            (system, zone, cell) for level, system in (("rs7", "regiostar7"), ("gemeinde", "gemeinde"))
            for zone, cell in block[level].items()]
        for system, zone, cell in zones:
            for qualifier, value in (cell if isinstance(cell, dict) else {"": cell}).items():
                cells["travel"][indicator, system, zone, qualifier] = value
    cells["travel"].update({("MB16", "study_area", "study_area", r["class"]): r["trips"] for r in travel["eu_su1"]})
    whole = {"shares": groups["whole"]["shares"], "figures": groups["whole"]["figures"], "persons": None}
    for dimension, value, cell in [("all", "all", whole)] + [(d["id"], c["value"], c) for d in groups["dimensions"]
                                                             for c in d["values"]]:
        cells["groups"].update({(dimension, value, "MB03", mode): v for mode, v in (cell["shares"] or {}).items()})
        cells["groups"].update({(dimension, value, figure, ""): v for figure, v in cell["figures"].items()})
        if cell["persons"] is not None:
            cells["groups"][dimension, value, "persons", ""] = cell["persons"]
    for key in car["series"]:
        cells["car"].update(_series_cells(key, car["maps"][key], car["rs7"][key], car["study"][key]))
    for system, zone, profile in [("study_area", "study_area", day["study"])] + [("gemeinde", z, p) for z, p in
                                                                                day["gemeinde"].items()]:
        cells["day"].update({(system, zone, mode, str(hour)): n for mode, series in profile.items()
                             for hour, n in zip(day["hours"], series)})
    for vehicle, block in network["ts01"].items():
        cells["network"].update({("TS01", vehicle, group): v for group, v in {"all": block["total"], **block["groups"]}.items()})
    cells["network"].update({(f"TS03:{name}", "", "all"): network["ts03"][name] for name in ("congestion_index", "speed_kmh")})
    fleet, emissions = climate["fleet"], climate["emissions"]
    for key, series in {**fleet["series"], emissions["map_series"]: emissions["map"]}.items():
        cells["climate"].update(_series_cells(key, series["map"], series["rs7"], series["study"]))
    single = {**{f"CI11:{q}": v for q, v in fleet["ci11_split"].items()},
              **{f"CI13:{energy}/{euro}": n for energy, row in fleet["ci13"]["matrix"].items() for euro, n in row.items() if n},
              **{f"{t['id']}:{t['qualifier']}": t["value"] for t in emissions["totals"]},
              **{f"CI15:{emissions['energy']}/{r['technology']}": r["mwh_day"] for r in emissions["by_technology"]}}
    for p in emissions["pollutants"]:
        single.update({f"CI05:{p['pollutant']}": p["kg_day"], f"CI05:{p['pollutant']}/per_resident": p["g_resident_day"],
                       f"CI14:{p['pollutant']}": p["territory_kg_day"]})
    cells["climate"].update({(key, "study_area", "study_area"): v for key, v in single.items()})
    return cells


def test_every_number_of_every_page_is_in_a_csv_as_shown(full):
    """ADR-0273 D2. Regression: travel.csv lacked the municipality rows of the statistics and of MB13/MB14, form.csv
    held the dot positions, climate.csv lacked the BEV/PHEV split, the technologies and two pollutant columns,
    network.csv lacked TS03, and no file held the headlines, captions and the ledger.

    Compared by identity: summary.csv (page and path) and the tables of IDENTITY. The tables of the pages form, run,
    compare, counts and about are searched for the number only, so a value in the wrong row of these is not seen here
    (form: asserted below; compare: by key in the build test; run: in the convergence test)."""
    data = full["out"] / "data"
    pages = {page["id"]: page for page in full["package"]["pages"]}
    summary = pd.read_csv(data / "summary.csv", dtype=str, keep_default_na=False)
    summary = summary.set_index(["page", "field"])["value"].to_dict()
    assert {name: float(summary["settings", name]) for name in full["package"]["settings"]} == full["package"]["settings"]
    by_identity = _cells_by_identity(pages)
    for page_id, page in pages.items():
        # a fleet class without a car is drawn as a dash, not as 0
        numbers = {path: number for path, number in _numbers({page_id: page}, NOT_SHOWN).items()
                   if number != 0 or ".ci13.matrix." not in path}
        in_summary = {path: number for path, number in numbers.items() if (page_id, path[len(page_id) + 1:]) in summary}
        assert {path: float(summary[page_id, path[len(page_id) + 1:]]) for path in in_summary} == in_summary
        table = pd.read_csv(data / f"{page_id}.csv", dtype=str, keep_default_na=False)
        if page_id in IDENTITY:
            written = table.set_index(IDENTITY[page_id])["trips" if page_id == "day" else "value"]
            assert written.index.is_unique, page_id
            expected = {key: float(v) for key, v in by_identity[page_id].items() if v is not None}
            found = {key: float(v) for key, v in written.items() if v != "" and key[0] != "trips"}
            assert found == expected, page_id
            table_numbers = set(expected.values())
        else:
            table_numbers = set(pd.to_numeric(table.stack(), errors="coerce").dropna())
        assert {path for path, number in numbers.items() if path not in in_summary and number not in table_numbers} == set()

    travel = pd.read_csv(data / "travel.csv", dtype={"zone_id": str})
    assert set(travel["zone_system"]) == {"study_area", "regiostar7", "gemeinde"}
    in_a = travel[(travel["zone_id"] == fx.A)].fillna({"qualifier": ""}).set_index(["indicator_id", "qualifier"])["value"]
    assert (in_a["MB13", "car"], in_a["MB14", "walk"], in_a["MB02", ""], in_a["MB03", "car"]) == (11.1, 4.5, 82, 52)
    form = pd.read_csv(data / "form.csv", dtype={"zone_id": str})
    form = form[form["hypothesis_id"].notna()].set_index(["hypothesis_id", "zone_id"])  # the others are the maps of their own
    assert form.loc[("H02", fx.A), "outcome"] == 52  # the shown label; the dot sits at 52.5
    # B has a land-use mix and no reliable walking share: on the map and in the readout with one number, no dot
    assert form.loc[("H03", fx.B), "explanatory"] == 0.3 and pd.isna(form.loc[("H03", fx.B), "outcome"])
    climate = pd.read_csv(data / "climate.csv").set_index(["series", "zone_id"])["value"]
    assert [climate[key, "study_area"] for key in ("CI11:bev", "CI11:phev", "CI15:FC_MJ/petrol", "CI05:NOx",
                                                   "CI05:NOx/per_resident", "CI14:NOx")] == [4.3, 1.6, 20001, 13138, 12.59, 9000]
    assert summary["region", "headline"] == "50020" and summary["travel", "per_mode.other_trips"] == str(fx.OUTSIDE_TRIPS)
    assert summary["run", "ledger.stuck.links"] == "4" and summary["counts", "cordon.entries_total"] == "113"
    assert summary["settings", "proximity_km"] == "1.0"  # named in an indicator label, in no page block


def test_the_same_quantity_shows_the_same_number_on_every_page(run):
    # Regression: MB03 car 52.46 % was rounded to 52.5 on the travel page and again to "53 %" by the script, while
    # the car page showed 52. Python now rounds once, to what is shown.
    pages = run["pages"]
    assert pages["travel"]["shares"]["MB03"]["study_area"]["car"] == 52
    assert pages["car"]["study"]["MB03:car"] == 52 and pages["car"]["headline"] == 52
    assert pages["travel"]["shares"]["MB03"]["rs7"]["72"]["walk"] == 18
    assert pages["run"]["convergence"]["modes"]["car"][-1] == 52.5  # modestats share, shown with one decimal
    assert pages["run"]["convergence"]["score"][-1] == -1.23


def test_only_municipalities_without_a_value_of_the_shown_indicator_are_hatched(run):
    pages = run["pages"]
    # US01 is a zone total: every municipality has it, so the density map hatches none (it hatched C and B before).
    assert pages["region"]["map"]["no_value"] == {}
    assert pages["car"]["maps"]["MB03:car"]["no_value"] == {fx.B: "low", fx.C: "none"}
    assert pages["car"]["maps"]["MB03:car"]["no_value_counts"] == {"none": 1, "low": 1, "missing": 0}
    assert pages["form"]["maps"]["US04"]["no_value"] == {}
    assert pages["travel"]["no_value"]["MB03"] == {fx.B: "low", fx.C: "none"}
    assert set(pages["travel"]["shares"]["MB03"]["gemeinde"]) == {fx.A}


def test_the_form_page_labels_round_the_stage_value_once(run):
    """Dots sit on values one decimal finer; the shown numbers are rounded once from the stage (no 18.46 -> 18.5 -> 19)."""
    page = run["pages"]["form"]
    # MB04:car 52.46 (0 decimals): the dot sits at 52.5, the label must read 52 like the headline, not 53
    assert page["values"]["MB04:car"][fx.A] == 52.5 and page["labels"]["MB04:car"][fx.A] == 52
    assert all(set(page["labels"][key]) == set(page["values"][key]) for key in page["values"])


def test_a_map_logs_how_many_municipalities_have_no_value(run, caplog):
    stage, views_, gemeinden = run["stage"], run["views"], run["gemeinden"]
    ids = [g["id"] for g in gemeinden]
    with caplog.at_level(logging.INFO, logger=outward.LOGGER.name):
        outward.map_block(stage, ids, "MB03", "car", views_["classes"]["MB03:car"])
    # the exclusion counts must reach the log, not only the page (CLAUDE.md "Fallback transparency")
    assert re.search(r"MB03:car\b.*\b1/3\b.*none 1, low 1, missing 0", caplog.text)


def test_region_page_scales_the_trip_count_and_sums_every_transit_mode(run):
    stage, views_, gemeinden = run["stage"], run["views"], run["gemeinden"]
    page, _ = outward.region_page(stage, views_, gemeinden, 2.0, None)
    facts = {f["key"]: f["value"] for f in page["facts"]}
    assert facts["region.fact_trips"] == 200000 and facts["region.fact_pt_vkm"] == 1500
    assert facts["region.fact_municipalities"] == 3 and facts["region.fact_districts"] == 3
    assert page["headline"] == 50020 and page["headline_key"] == "region.headline_unit_sampled"
    assert run["pages"]["region"]["headline_key"] == "region.headline_unit"


def test_day_page_profiles_circle_scale_and_the_hour_window(run):
    page = run["pages"]["day"]
    assert page["hours"] == list(range(0, 30)) and page["headline"] == 16
    assert page["study"]["car"][7] == 12 and page["study"]["walk"][8] == 4 and page["study"]["other"][7] == 0
    assert page["gemeinde"][fx.A]["car"][7] == 10 and page["gemeinde"][fx.B]["car"][7] == 2
    assert page["radius_per_sqrt_trip"] == pytest.approx(run["views"]["day"]["max_circle_radius"] / 10 ** 0.5)
    narrow = copy.deepcopy(run["views"])
    narrow["day"]["last_hour"] = 7  # the 08:00 walk trips would fall off the chart
    with pytest.raises(ValueError, match="outside the drawn hours"):
        outward.day_page(run["stage"], narrow, scale=1.0)
    # a missing cell of the stage's full grid is a damaged table, never an hour without departures
    cut = copy.copy(run["stage"])
    long = run["stage"].long
    cut.long = long[~((long["indicator_id"] == "MB18") & (long["qualifier"] == "car/07") & (long["zone_id"] == "study_area"))]
    with pytest.raises(ValueError, match="profile is incomplete.*study_area"):
        outward.day_page(cut, run["views"], scale=1.0)
    # cut at the end in every zone the table looks complete by itself; the stage report knows the last hour
    cut.long = long[~((long["indicator_id"] == "MB18") & long["qualifier"].str.endswith(("/22", "/23")))]
    with pytest.raises(ValueError, match="hours 0 to 23"):
        outward.day_page(cut, run["views"], scale=1.0)


def test_network_page_classes_links_counts_the_rest_and_checks_its_sums(run):
    page = run["pages"]["network"]
    car = {c["lo"]: c["n"] for c in page["layers"]["car"]}
    assert car[2000] == 1 and car[40000] == 1 and sum(car.values()) == 2
    assert page["counts"]["car"] == {"drawn": 2, "below": 1, "total": 3}
    assert page["counts"]["truck"] == {"drawn": 1, "below": 2, "total": 3}
    assert page["ts01"]["car"]["groups"]["motorway"] == 600 and page["ts01"]["car"]["groups"]["local"] == 400
    assert page["day_end"] == "30:00:00" and page["other_classes"] == []
    stage, links = run["stage"], _links(run)
    projector = _projector()
    broken = copy.copy(stage)
    broken.long = stage.long.copy()
    broken.long.loc[broken.long["qualifier"] == "car/residential", "value"] = 300.0
    with pytest.raises(ValueError, match="road classes sum"):
        outward.network_page(broken, run["views"], links, projector, 1.0, "30:00:00")
    links.loc[0, "vol_truck"] = float("nan")
    with pytest.raises(ValueError, match="have no vol_truck"):
        outward.network_page(stage, run["views"], links, projector, 1.0, "30:00:00")


def _links(run):
    from braunschweig.indicators import archive_tables
    return archive_tables.read_links(run["arguments"]["archive_dir"] / "matsim_output")


def _projector():
    from braunschweig.analysis.atlas import geometry
    return geometry.Projector((600000, 5790000, 609000, 5793000), 1000.0, 2500.0, 1)


def test_form_page_shows_exactly_the_municipalities_the_correlation_used(run):
    page = run["pages"]["form"]
    assert [r["id"] for r in page["relations"]] == run["views"]["relations"]
    assert page["relations"][0]["n"] == 1 and page["relations"][0]["log_x"] is True
    stage = copy.copy(run["stage"])
    stage.relations = run["stage"].relations.copy()
    stage.relations.loc[stage.relations["hypothesis_id"] == "H01", "n_municipalities"] = 2
    with pytest.raises(ValueError, match="H01: 1 municipalities with both values"):
        outward.form_page(stage, run["views"], run["gemeinden"])
    # MB17 is the outcome of H01 and here also the explanatory side of H02: the later relation needs its map
    stage.relations = run["stage"].relations.copy()
    stage.relations.loc[stage.relations["hypothesis_id"] == "H02", "explanatory"] = "MB17"
    chained, _ = outward.form_page(stage, run["views"], run["gemeinden"])
    assert chained["maps"]["MB17"]["values"] == {fx.A: 17}


def test_travel_and_car_pages_take_every_value_from_the_long_table(run):
    travel, car = run["pages"]["travel"], run["pages"]["car"]
    assert travel["headline"] == 3.0 and travel["stats"]["MB02"]["rs7"] == {"72": 82, "77": 82}
    assert travel["shares"]["MB04"]["study_area"]["other"] == 0  # outside 0.2 pp, below the bound, shown as 0
    assert car["rs7"]["MB17"] == {"72": 17, "77": 17} and car["maps"]["MB17"]["values"] == {fx.A: 17}
    assert len(car["series"]) == 14
    # occupancy is a ratio with two decimals, the season-ticket share a percentage (formats made in Python)
    assert car["formats"]["MB12"] == {"kind": "number", "decimals": 2} and car["study"]["MB12"] == 1.2
    assert car["formats"]["MB11"] == {"kind": "percent", "decimals": 0} and car["study"]["MB11"] == 17


def test_comparisons_keep_the_role_of_each_source_and_the_values_the_analysis_wrote(run):
    page = run["pages"]["compare"]
    items = page["items"]
    assert {k: v["role"] for k, v in items.items()} == {
        "plan": "fit", "departures": "fit", "work_participation": "fit", "commute_km": "fit", "commute_bands": "fit",
        "srv_commute": "fit", "education_t43": "fit", "education_srv": "fit", "verbindungen": "fit",
        "mode_by_distance": "model", "licence_pct": "fit", "employment_pct": "partial", "population": "fit",
        "integerizer": "fit", "students": "fit", "commute_mode": "independent"}
    # the commute-mode gap (no rerun) is not counted as a comparison
    assert page["roles"] == {"fit": 13, "partial": 1, "model": 1} and items["commute_mode"]["rows"] == []
    assert items["commute_km"]["rows"] == [{"kreis": "03101", "model": 27.9, "reference": 19.1, "delta": 8.8}]
    rate = next(r for r in items["plan"]["rows"] if r["metric"] == "mobility_rate")
    assert rate == {"metric": "mobility_rate", "share": True, "model": 84.6, "reference": 84.4, "delta": 0.2}
    assert items["departures"]["emd"] == 0.0066
    work = items["work_participation"]
    assert work["rows"] == [{"kreis": "03101", "model": 62.8, "reference": 62.8, "delta": 0.1}]
    assert work["without_reference"] == ["03103"] and work["region"] == {"model": 63.5, "reference": 65.1, "delta": -1.7}
    srv = items["srv_commute"]
    assert [(r["kreis"], r["emd"], r["classification"]) for r in srv["rows"]] == [("03101", 0.035, "ok"),
                                                                                 ("03157", 0.08, "gap")]
    # gap codes zero-filled and the region cell named as such (never looked up as a district)
    assert (srv["region"]["emd"], srv["gap_codes"], srv["emd_threshold"], srv["min_persons"]) == \
        (0.038, ["03157", "region"], 0.08, 200)
    assert items["education_srv"]["rows"] == [{"level": "kindergarten", "emd": 0.019, "noise_floor": 0.02,
                                               "classification": "ok", "n_reference": 647, "district_gaps": 1,
                                               "districts": 2}]
    assert next(m for m in items["verbindungen"]["metrics"] if m["metric"] == "weighted_tvd")["value"] == 0.117
    assert next(m for m in items["verbindungen"]["metrics"] if m["metric"] == "n_origins_compared")["decimals"] == 0
    distance = items["mode_by_distance"]
    # residents only (the freight row is left out), the cordon pseudo-mode counted apart, classes ordered by distance
    assert distance["rows"][0]["trips"] == 100 and distance["rows"][0]["shares"] == {
        "car": 20, "car_passenger": 0, "pt": 0, "bicycle": 10, "walk": 70, "other": 0}
    # 5,246 of 10,000 trips: 52 % on the bar and in the CSV, not 52.5 here and "53 %" on the bar
    assert (distance["rows"][1]["group"], distance["rows"][1]["high_m"], distance["rows"][1]["shares"]["car"]) == \
        ("20000+", None, 52)
    assert distance["outside_trips"] == 5
    assert items["integerizer"]["rows"] == [{"kreis": "03101", "mean_abs_error": 16.4, "cells": 4726}]
    assert items["students"]["rows"] == [{"kreis": "03101", "model": 5.5, "reference": 7.8, "delta": -2.2,
                                          "difference_in_se": -3.2}]
    assert items["students"]["without_reference"] == ["03103"]
    analysis = run["arguments"]["archive_dir"] / "analysis"
    for path, change, message in (
            (analysis / "mid_validation" / "employment_vs_p9.csv", lambda t: t + "99999,Elsewhere,1.0,1.0,0.0\n",
             "not districts of the study area"),
            # the role comes from the summary's reference_role row; an unknown role is refused, never guessed
            (analysis / "verbindungen" / "verbindungen_validation_summary.csv",
             lambda t: t.replace("reference_role,fit", "reference_role,partly"), "reference_role")):
        original = path.read_text(encoding="utf-8")
        try:
            path.write_text(change(original), encoding="utf-8")
            with pytest.raises(ValueError, match=message):
                compare.compare_page(run["arguments"]["archive_dir"], run["views"])
        finally:
            path.write_text(original, encoding="utf-8")


def test_the_mid_rerun_fills_the_commute_mode_comparison_only_for_this_archive(run, tmp_path):
    archive = run["arguments"]["archive_dir"]
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    arguments = fx.write_mid_rerun(tmp_path, runs_dir, archive)
    rerun = inputs.read_mid_rerun(arguments["mid_rerun_dir"], archive)
    page, _ = compare.compare_page(archive, run["views"], rerun, "mid-rerun-fixture")
    assert page["items"]["commute_mode"]["rows"][0] == {"mode": "Car", "model": 78.0, "reference": 70.0, "delta": 8.0}
    assert page["roles"]["independent"] == 1
    report = arguments["mid_rerun_dir"] / "report.json"
    data = json.loads(report.read_text(encoding="utf-8"))
    report.write_text(json.dumps(dict(data, output_dir=str(tmp_path))), encoding="utf-8")
    with pytest.raises(ValueError, match="not the archive"):
        inputs.read_mid_rerun(arguments["mid_rerun_dir"], archive)
    report.write_text(json.dumps(dict(data, eqasim_trips_path=None)), encoding="utf-8")
    with pytest.raises(ValueError, match="without --sim-cache"):
        inputs.read_mid_rerun(arguments["mid_rerun_dir"], archive)
    # --sim-cache is free: the synthesis tables of this archive can meet the simulated trips of another run
    other_trips = str(tmp_path / "other_run" / "matsim_output" / "eqasim_trips.csv.gz")
    report.write_text(json.dumps(dict(data, eqasim_trips_path=other_trips)), encoding="utf-8")
    with pytest.raises(ValueError, match="points at another run"):
        inputs.read_mid_rerun(arguments["mid_rerun_dir"], archive)


def test_the_definitions_ledger_recomputes_every_count_it_explains(run, tmp_path):
    pages = run["pages"]
    ledger = pages["run"]["ledger"]
    # 50,020 persons without a subpopulation, 5 of them with a trip across the border (isOutside true)
    assert ledger["residents"] == {"residents": 50020, "cross_border": 5}
    # MATSim's "Stuck Agents" is the number of distinct links (three links and one event without a link)
    assert ledger["stuck"] == {"events": 5, "persons": 5, "links": 4, "matsim_stuck_row": 4,
                               "matsim_mobile_agents": 49000, "stuck_analysis_last": 5}
    # each row says whether the build recomputed its definition or it was read in the code
    assert [(r["key"], r["value"], r["state"], r["checked"]) for r in ledger["car"]] == [
        ("pro.ledger.mb03", 52.5, "ok", "code"), ("pro.ledger.modestats", 52.5, "ok", "code"),
        ("pro.ledger.simwrapper", None, "missing", None), ("pro.ledger.termination", 63.0, "ok", "code"),
        ("pro.ledger.mid_rerun", None, "missing", None)]
    # hand checks (event recount, bytecode) are named only for the run they were made on
    assert pages["run"]["evidence"] is None and ledger["sample_size"] == 1.0
    with_evidence = copy.deepcopy(run["views"])
    with_evidence["ledger_evidence"] = [{"run_id": fx.RUN_ID, "manifest": "m", "checks": ["termination_events"]}]
    record = inputs.read_run_record(run["arguments"]["run_record"])
    manifest = inputs.read_run_manifest(fx.INDICATOR_MANIFEST, run["arguments"]["runs_dir"])
    page, _ = pro.run_page(run["arguments"]["archive_dir"], run["stage"], record, manifest, with_evidence)
    assert page["evidence"] == {"manifest": "m", "checks": ["termination_events"]}
    assert next(r for r in page["ledger"]["car"] if r["key"] == "pro.ledger.termination")["checked"] == "events"
    archive = run["arguments"]["archive_dir"]
    with pytest.raises(ValueError, match="no longer holds"):
        pro.residents_ledger(archive / "matsim_output", run["stage"], {"by_subpopulation": {"residents": {"n_persons": 50015}}})
    # a stage that still leaves the border-crossing residents out (the definition before ADR-0221 of 2026-12-23) is refused
    old_stage = types.SimpleNamespace(report={"counts": {"residents": 50015}})
    with pytest.raises(ValueError, match="another resident definition"):
        pro.residents_ledger(archive / "matsim_output", old_stage, {"by_subpopulation": {"residents": {"n_persons": 50020}}})
    copy_root = tmp_path / "archive"
    (copy_root / "analysis" / "stuck").mkdir(parents=True)
    (copy_root / "matsim_output" / "analysis" / "population").mkdir(parents=True)
    (copy_root / "analysis" / "stuck" / "stuck_agents.csv").write_bytes(
        (archive / "analysis" / "stuck" / "stuck_agents.csv").read_bytes())
    (copy_root / "matsim_output" / "analysis" / "population" / "stuck_agents.csv").write_text(
        "Total mobile Agents,49000,user-group\nStuck Agents,5,person-circle-xmark\n", encoding="utf-8")
    stuck_analysis = pd.DataFrame({"iteration": [0], "count": [5]})
    with pytest.raises(ValueError, match="distinct links"):
        pro.stuck_ledger(copy_root, {"n_stuck": 5}, stuck_analysis)
    modestats = pd.DataFrame({"car": [0.5246]})
    termination = pd.DataFrame({"indicator:mode_share:car": [0.63]})
    (copy_root / "simwrapper").mkdir()
    final = copy_root / "simwrapper" / "mode_share_final.csv"
    final.write_text("mode,share_pct\ncar,52.46\n", encoding="utf-8")  # modestats without outside: as defined
    rows = pro.car_share_ledger(copy_root, run["stage"], modestats, termination, {"mode_share_pct": {"car": 52.54}})
    assert {r["key"]: r["value"] for r in rows}["pro.ledger.simwrapper"] == 52.5
    assert {r["key"]: r["value"] for r in rows}["pro.ledger.mid_rerun"] == 52.5
    final.write_text("mode,share_pct\ncar,50.0\n", encoding="utf-8")
    with pytest.raises(ValueError, match="no longer holds"):
        pro.car_share_ledger(copy_root, run["stage"], modestats, termination, None)


def test_run_page_reads_runtime_termination_distance_and_synthesis_as_written(run):
    page = run["pages"]["run"]
    assert page["runtime"] == {"iterations": [0, 1], "total_min": [30.0, 40.0], "mobsim_min": [20.0, 25.0],
                               "missing": 0, "median_min": 35.0, "sum_hours": 1.2}
    termination = page["termination"]
    assert termination["modes"] == [{"mode": "car", "indicator_pct": 63.0, "criterion": 0.0005, "below_threshold": True}]
    # the last row is labelled 0 instead of 1 (#772)
    assert (termination["mismatched_labels"], termination["last_label"], termination["last_iteration"]) == (1, 0, 1)
    assert page["convergence"]["trip_km"] == [10.95, 11.2]
    assert page["synthesis"]["file"] == "fixture_meta.json"
    assert {"name": "hts", "value": "entd"} in page["synthesis"]["fields"]


def test_convergence_series_are_joined_by_iteration_not_by_row(run, tmp_path):
    archive = tmp_path / "output"
    shutil.copytree(run["arguments"]["archive_dir"], archive)
    record = inputs.read_run_record(run["arguments"]["run_record"])
    manifest = inputs.read_run_manifest(fx.INDICATOR_MANIFEST, run["arguments"]["runs_dir"])
    modestats = archive / "matsim_output" / "modestats.csv"
    header, first, last = modestats.read_text(encoding="utf-8").splitlines()
    modestats.write_text("\n".join([header, last, first]) + "\n", encoding="utf-8")
    page, table = pro.run_page(archive, run["stage"], record, manifest, run["views"])
    assert page["convergence"]["modes"]["car"] == [50.0, 52.5]
    assert next(r["value"] for r in page["ledger"]["car"] if r["key"] == "pro.ledger.modestats") == 52.5
    assert table.set_index("iteration")["share_car_pct"].to_dict() == {0: 50.0, 1: 52.5}
    modestats.write_text("\n".join([header, first, "2" + last[1:]]) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="modestats.csv .* same iterations"):
        pro.run_page(archive, run["stage"], record, manifest, run["views"])
    # no iteration with a duration: no median and no sum (NaN would stop the build at the JSON, 0 h would be wrong)
    runtime = pro.runtime_per_iteration(pd.DataFrame({"iteration": [0], "mobsim": [None], "iteration.1": [None]}))
    assert (runtime["missing"], runtime["median_min"], runtime["sum_hours"], runtime["total_min"]) == (1, None, None, [None])


def test_travel_page_per_mode_figures_mark_fixed_speeds_and_count_other_modes(run):
    travel = run["pages"]["travel"]
    per_mode = travel["per_mode"]
    assert per_mode["MB13"]["study_area"]["car"] == 11.1 and per_mode["MB13"]["study_area"]["walk"] == 0.6
    assert per_mode["MB14"]["study_area"]["walk"] == 4.5 and per_mode["MB14"]["study_area"]["bicycle"] == 15.0
    # walk is teleported at 1.25 m/s in the run's config: its speed is fixed, not a result
    assert per_mode["fixed_speed"] == {"walk": 4.5}
    assert (per_mode["other_trips"], per_mode["shown_trips"]) == (fx.OUTSIDE_TRIPS, 500)
    assert set(per_mode["MB13"]["gemeinde"]) == {fx.A} and set(per_mode["MB13"]["rs7"]) == {"72", "77"}
    # every municipality not shown is counted by reason: B low_sample, C without residents
    assert per_mode["left_out"] == {"none": 1, "low": 1, "missing": 0}
    assert [r["class"] for r in travel["eu_su1"]] == run["views"]["eu_su1_classes"]
    assert next(r for r in travel["eu_su1"] if r["class"] == "individual_motorised")["trips"] == 1980227
    assert (travel["stats"]["MB07"]["study_area"], travel["stats"]["MB09"]["study_area"]) == (17, 30)
    stage = copy.copy(run["stage"])
    stage.long = run["stage"].long.copy()
    stage.long.loc[(stage.long["indicator_id"] == "MB16") & (stage.long["qualifier"] == "other"), "qualifier"] = "ferry"
    with pytest.raises(ValueError, match="MB16"):
        outward.travel_page(stage, run["views"], run["gemeinden"], {}, scale=1.0)


def test_outward_person_and_trip_counts_are_scaled_to_the_full_population(run):
    # a 10 % run: the persons per group and the trips of the per-mode table are shown times 1 / sample size
    groups, _ = outward.groups_page(run["stage"], run["views"], scale=10.0)
    full = run["pages"]["groups"]
    persons = [(c["value"], c["persons"]) for d in full["dimensions"] for c in d["values"]]
    assert persons and all(p is not None for _, p in persons)
    assert [(c["value"], c["persons"]) for d in groups["dimensions"] for c in d["values"]] == \
        [(value, p * 10) for value, p in persons]
    travel, travel_rows = outward.travel_page(run["stage"], run["views"], run["gemeinden"], {}, scale=10.0)
    assert (travel["per_mode"]["other_trips"], travel["per_mode"]["shown_trips"]) == (fx.OUTSIDE_TRIPS * 10, 5000)
    # the shown counts are in the page CSVs too
    trips = travel_rows[travel_rows["indicator_id"] == "trips"].set_index("qualifier")["value"].to_dict()
    assert trips == {"shown_modes": 5000, "other_main_modes": fx.OUTSIDE_TRIPS * 10}
    _, group_rows = outward.groups_page(run["stage"], run["views"], scale=10.0)
    assert sorted(group_rows[group_rows["indicator_id"] == "persons"]["value"]) == \
        sorted(p * 10 for _, p in persons)
    # the departures after 24:00 are a sampled count in the stage report
    stage = copy.copy(run["stage"])
    stage.report = copy.deepcopy(run["stage"].report)
    stage.report["counts"]["mb18_departures_after_24h"] = 3
    day, _ = outward.day_page(stage, run["views"], scale=10.0)
    assert day["after_24h"] == 30


def test_the_border_limit_is_named_under_distances_and_times_only_and_at_full_scale(run, tmp_path):
    """Distances and times of residents who cross the border end there (ADR-0221). The note belongs under the figures
    that add them up, not under trip shares or household attributes, and counts people, not sampled persons."""
    pages = run["pages"]
    limited = {key.partition(":")[0] for key in pages["car"]["ends_at_border"]}
    assert limited == {"MB04", "MB12", "MB17"} and {"MB03:car", "MB10", "MB11"}.isdisjoint(pages["car"]["ends_at_border"])
    # H01 density against car km, H02 against the share of person-km; H03 mix against walking trips, H07 against no car
    relations = {r["id"]: r["ends_at_border"] for r in pages["form"]["relations"]}
    assert relations == {"H01": True, "H02": True, "H03": False, "H04": False, "H05": False, "H06": False, "H07": False,
                         "H08": True}
    build_module.build(**fx.write_run(tmp_path, sample_size=0.5))
    text_js = (tmp_path / "page" / "data" / "package.js").read_text(encoding="utf-8")
    half = json.loads(text_js[len("window.ATLAS = "):].rstrip().rstrip(";"))
    assert half["settings"]["residents_cross_border"] == 10  # 5 sampled persons
    ledger = next(p for p in half["pages"] if p["id"] == "run")["ledger"]
    assert (ledger["residents"]["cross_border"], ledger["sample_size"]) == (5, 0.5)  # the ledger counts the file


def test_srv_cells_without_a_usable_reference_are_shown_without_numbers(run, tmp_path):
    # the analysis writes NaN EMD / noise floor, source none and classification no_reference or no_model for them
    analysis = tmp_path / "analysis"
    srv = analysis / "srv_distance_validation"
    shutil.copytree(run["arguments"]["archive_dir"] / "analysis" / "srv_distance_validation", srv)
    with (srv / "commute_by_kreis.csv").open("a", encoding="utf-8") as handle:
        handle.write("03103,all,,,no_reference,none,0\n03102,all,,0.031,no_model,srv,90\n")
    with (srv / "education_by_kreis_level.csv").open("a", encoding="utf-8") as handle:
        handle.write("zgb,grundschule,,,no_reference,0\n03101,grundschule,,,no_model,12\n")
    rows = {r["kreis"]: r for r in compare.srv_commute(analysis)["rows"]}
    assert rows["03103"] == {"kreis": "03103", "emd": None, "noise_floor": None, "classification": "no_reference",
                             "source": "none", "n_reference": 0}
    assert (rows["03102"]["emd"], rows["03102"]["noise_floor"], rows["03102"]["classification"]) == \
        (None, 0.031, "no_model")
    level = next(r for r in compare.education_srv(analysis) if r["level"] == "grundschule")
    assert (level["emd"], level["noise_floor"], level["classification"]) == (None, None, "no_reference")
    # the page has a text for every classification and source the analysis can write
    strings = text.load()
    for key in ("pro.cls.no_reference", "pro.cls.no_model", "pro.source.none"):
        assert key in strings, key


def test_groups_page_rounds_once_counts_low_cells_and_refuses_unlisted_values(run):
    page = run["pages"]["groups"]
    income = next(d for d in page["dimensions"] if d["id"] == "income_quintile")
    assert [c["figures"]["MB01"] for c in income["values"]] == [2.6, 3.0, 3.0, 3.0, 3.2]
    assert income["values"][0]["shares"]["car"] == 52 and page["whole"]["figures"]["MB01"] == 3.0
    ticket = next(d for d in page["dimensions"] if d["id"] == "pt_subscription")
    low = next(c for c in ticket["values"] if c["value"] == "other_ticket")
    assert low["low"] is True and low["shares"] is None and low["figures"] == {} and page["low_cells"] == 1
    narrow = copy.deepcopy(run["views"])
    narrow["groups"]["dimensions"]["income_quintile"] = ["q1", "q2", "q3", "q4"]
    with pytest.raises(ValueError, match="group income_quintile"):
        outward.groups_page(run["stage"], narrow, scale=1.0)


def test_region_network_and_form_pages_show_the_new_catalogue_values(run):
    pages = run["pages"]
    facts = {f["key"]: f["value"] for f in pages["region"]["facts"]}
    assert (facts["region.fact_access_nodes"], facts["region.fact_frequent_nodes"]) == (7250, 1175)
    assert pages["network"]["ts03"]["congestion_index"] == 0.85 and pages["network"]["ts03"]["speed_kmh"] == 44
    assert pages["network"]["ts03"]["road_types"] == ["unclassified"]
    form = pages["form"]
    assert form["indicator_keys"] == run["views"]["form_indicators"]
    # road space per resident: the municipality without residents has no value and is hatched as such
    assert form["indicators"]["US10"]["map"]["no_value"] == {fx.C: "none"}
    assert form["indicators"]["US02"]["rs7"] == {"72": 120, "77": 1} and form["indicators"]["US08:shop"]["study"] == 367
    # a missing value of a territorial indicator (workers, network, emissions) is never explained by "no residents"
    assert outward.no_value_reasons([fx.C], run["stage"], {}, [], territorial=True) == {fx.C: "missing"}
    assert outward.no_value_reasons([fx.C], run["stage"], {}, []) == {fx.C: "none"}


def test_climate_page_is_pending_without_a_stage_and_rounds_the_stage_values_with_one(run, tmp_path):
    from braunschweig.analysis.atlas import climate
    page = run["pages"]["climate"]
    assert page["emissions"] == {"state": "pending", "reason_key": "climate.pending_reason"}
    fleet = page["fleet"]
    # without emissions the headline is the residents' fleet (sum of the CI13 rows), summed in Python per energy class
    assert fleet["ci11_split"] == {"bev": 4.3, "phev": 1.6} and page["headline"] == 15
    assert fleet["ci13"]["matrix"]["zev"]["none"] == 2 and fleet["ci13"]["row_totals"]["petrol_incl_hev"] == 10
    assert fleet["ci13"]["euros"] == ["euro_5_6c", "euro_6d", "none"]
    runs_dir = tmp_path / "runs"
    runs_dir.mkdir()
    arguments = fx.write_climate(tmp_path, runs_dir)
    tables = inputs.ClimateTables(arguments["climate_dir"])
    report = json.loads(arguments["emissions_report"].read_text(encoding="utf-8"))
    computed, _ = climate.climate_page(run["stage"], run["views"], run["gemeinden"], tables, report, 1.0, "climate-fixture")
    emissions = computed["emissions"]
    assert computed["headline"] == 7122
    assert {t["id"]: t["value"] for t in emissions["totals"]} == {"CI01": 7122, "CI14": 5000, "CI03": 0.1, "CI04": 222,
                                                                  "CI15": 29438, "CI06": 3.3}
    assert emissions["pollutants"][0] == {"pollutant": "NOx", "kg_day": 13138, "g_resident_day": 12.59,
                                          "territory_kg_day": 9000, "decimals": {"kg": 0, "g": 2}}
    assert [r["technology"] for r in emissions["by_technology"]] == ["petrol", "electricity"]
    assert (emissions["coverage"]["territory_share_pct"], emissions["coverage"]["after_24h_share_pct"]) == (83.3, 1.0)
    assert emissions["method"]["computation_method"] == "StopAndGoFraction"
    # the stage reported NOx only: the other CI05 components are named as not yet reported, never shown as zero
    assert emissions["not_reported"] == ["PM2_5", "PM2_5_non_exhaust", "PM_non_exhaust"]
    assert emissions["map"]["map"]["classes"] == {fx.A: 2, fx.B: 0, fx.C: 4}
    # a summary report without excluded_types is shown as unknown, never as "no type excluded"
    unknown, _ = climate.climate_page(run["stage"], run["views"], run["gemeinden"], tables,
                                      {k: v for k, v in report.items() if k != "excluded_types"}, 1.0, "climate-fixture")
    assert unknown["emissions"]["method"]["excluded_types"] is None
    # the border values are called corrected only when the summary report carries the cordon correction block
    assert emissions["method"]["cordon_corrected"] is False
    corrected, _ = climate.climate_page(run["stage"], run["views"], run["gemeinden"], tables,
                                        dict(report, cordon_cold_start_correction={"report": "x"}), 1.0, "climate-fixture")
    assert corrected["emissions"]["method"]["cordon_corrected"] is True
    # a summary report of another emission output (here: the cordon correction moved the CO2 total) stops the build,
    # so the page never calls values corrected that the climate stage did not read, or the reverse
    other = dict(report, summary={"pollutants": {"CO2_rep": {"total_kg": 7100220.0}}})
    with pytest.raises(ValueError, match="another emission output"):
        climate.climate_page(run["stage"], run["views"], run["gemeinden"], tables, other, 1.0, "climate-fixture")
    with pytest.raises(ValueError, match="holds no summary total"):
        climate.climate_page(run["stage"], run["views"], run["gemeinden"], tables,
                             {k: v for k, v in report.items() if k != "summary"}, 1.0, "climate-fixture")
    tables.report["residents_scaled"] = 1.0
    with pytest.raises(ValueError, match="another compute stage"):
        climate.climate_page(run["stage"], run["views"], run["gemeinden"], tables, report, 1.0, "climate-fixture")


def test_about_page_lists_registry_sources_and_counts_the_comparisons_by_role(run, tmp_path):
    from braunschweig.analysis.atlas import about
    page = run["pages"]["about"]
    assert len(page["sources"]) == len(run["views"]["about"]["data_sources"])
    assert page["sources"][0] == {"id": "vg250_ew", "title": "Title of vg250_ew", "provider": "Provider",
                                  "vintage": "2023 edition", "licence": "CC BY 4.0"}
    # 13 fits of the comparisons page and the cordon, BASt independent
    # model-only figures are listed but not counted as comparisons
    assert page["validation"] == {"by_role": {"model": 1, "fit": 14, "partial": 1, "independent": 1}, "total": 16}
    with pytest.raises(FileNotFoundError, match="Data Registry record"):
        about.data_sources(tmp_path, ["missing_dataset"])


def test_cordon_scales_agents_to_the_full_population_before_comparing_with_the_ba_counts(run, tmp_path):
    folder = tmp_path / "analysis" / "cordon"
    folder.mkdir(parents=True)
    (folder / "gate_volumes.csv").write_text("gate_id,inbound,outbound,n_kreise,gate_x,gate_y\ng1,30,99,2,601000,5791000\n",
                                             encoding="utf-8")
    (folder / "gates.csv").write_text("entry_x,entry_y,entry_kind,direction,mode,n,gate_id\n1,1,road_gate,ein,car,6,g1\n"
                                      "1,1,road_gate,aus,car,4,g1\n", encoding="utf-8")
    # a 50 % sample: 5 agents are 10 people; the target of 12 is at full scale; out-commuters are no in-commuters
    (folder / "commuter_validation.csv").write_text("ars5,direction,n,n_target,n_scaled,abs_dev,pct_dev\n"
                                                    "1001,ein,5,12,10,-2,-16.7\n1001,aus,20,50,40,-10,-20\n", encoding="utf-8")
    result = pro.cordon(tmp_path, _projector(), 5, 0.5)
    assert (result["agents_scaled"], result["target"], result["max_abs_dev"], result["origins"]) == (10, 12, 2, 1)
    assert [(g["gate"], g["entries"]) for g in result["gates"]] == [("g1", 12)] and result["entries_total"] == 12
    with pytest.raises(ValueError, match="another run"):
        pro.cordon(tmp_path, _projector(), 5, 1.0)
    # reporting days on: n is the registered stock of external workers, the visitors are that day's agents
    (folder / "commuter_validation.csv").write_text("ars5,direction,n,n_target,n_scaled,abs_dev,pct_dev,workplace_visitors\n"
                                                    "1001,ein,5,12,10,-2,-16.7,3\n", encoding="utf-8")
    stock = pro.cordon(tmp_path, _projector(), 5, 0.5)
    assert (stock["stock"], stock["agents_scaled"], stock["visitors_scaled"]) == (True, 10, 6)


def test_counts_page_shows_bast_cordon_and_the_health_board(run):
    counts = run["pages"]["counts"]
    assert (counts["passes"], counts["n"], counts["without_count"]) == (1, 1, ["Sued (2)"])
    cordon = counts["cordon"]
    # only road-gate points sum per gate (gates.csv keeps the first agent's gate per entry point): rail stations,
    # real origins and a row without gate_id are counted apart, by kind
    assert [(g["gate"], g["entries"]) for g in cordon["gates"]] == [("gate_0004", 25)]
    assert (cordon["entries_total"], cordon["road_gate_entries"], cordon["without_gate_id"]) == (113, 25, 3)
    assert cordon["not_on_gate"] == {"rail_station": 10, "real_origin": 75, "road_gate": 3}
    assert cordon["mode_pct"] == {"car": 77.9, "pt": 22.1}
    assert cordon["entry_kinds"] == {"rail_station": 10, "real_origin": 75, "road_gate": 28}
    assert (cordon["agents_scaled"], cordon["target"], cordon["max_abs_dev"], cordon["origins"], cordon["stock"]) == \
        (50, 51, 1, 2, False)
    health = counts["health"]
    assert health["stuck_by_hour"] == {"13": 1, "30": 4} and health["stuck_by_mode"] == {"walk": 3, "pt": 1, "none": 1}
    assert health["stuck_by_link"][0] == {"link": "10", "stuck": 2} and health["stuck_links_total"] == 4
    assert health["blank_kpis"] is None and health["missing_folders"] == ["simwrapper"]
    assert health["coverage_by_status"]["pending_emission_factors"] == ["CI01"]
    homes = next(r for r in health["stage_counts"] if r["key"] == "pro.health.homes_plan")
    assert homes["share_pct"] == 0.04


#: Files a build opened while OPENED["record"] is a list (an audit hook sees every open() of the process and cannot be
#: removed; it does nothing outside the build of the fixture below).
OPENED = {"record": None}


def _record_open(event, arguments):
    if event == "open" and OPENED["record"] is not None and isinstance(arguments[0], (str, bytes)):
        OPENED["record"].append(os.path.realpath(os.fsdecode(arguments[0])))


@pytest.fixture(scope="module")
def full(run, tmp_path_factory):
    """The page built with every optional input (climate stage, MiD rerun, video), and the archive files it opened."""
    root = tmp_path_factory.mktemp("atlas_full")
    arguments = dict(run["arguments"], out=root / "page")
    arguments.update(fx.write_climate(root, arguments["runs_dir"]))
    arguments.update(fx.write_mid_rerun(root, arguments["runs_dir"], arguments["archive_dir"]))
    video = root / "morning.mp4"
    video.write_bytes(b"not a real video")
    fx.write_manifest(arguments["runs_dir"], "render-fixture", [video], sampling={"scope": f"Vehicles of {fx.RUN_ID}."})
    arguments.update(video=video, video_manifest_id="render-fixture")
    sys.addaudithook(_record_open)
    patch = pytest.MonkeyPatch()

    def scan(path, *rest, original=inputs.head_lines):
        # the health board looks at the first lines of EVERY table: those are counted, not read for a value
        OPENED["record"], kept = None, OPENED["record"]
        try:
            return original(path, *rest)
        finally:
            OPENED["record"] = kept

    patch.setattr(inputs, "head_lines", scan)
    OPENED["record"] = []
    try:
        build_module.build(**arguments)  # the text check covers the climate, rerun and video branches of the script
        opened = set(OPENED["record"])
    finally:
        OPENED["record"] = None
        patch.undo()
    text_js = (arguments["out"] / "data" / "package.js").read_text(encoding="utf-8")
    return {"arguments": arguments, "out": arguments["out"], "opened": opened,
            "package": json.loads(text_js[len("window.ATLAS = "):].rstrip().rstrip(";"))}


def test_a_build_with_every_optional_input_names_them_and_has_every_text(full, tmp_path):
    arguments, pages = full["arguments"], {p["id"]: p for p in full["package"]["pages"]}
    assert pages["climate"]["emissions"]["state"] == "computed" and pages["compare"]["items"]["commute_mode"]["rows"]
    provenance = (full["out"] / "PROVENANCE.txt").read_text(encoding="utf-8")
    assert "climate stage: run manifest climate-fixture" in provenance and "MiD rerun: run manifest mid-rerun-fixture" in provenance
    # a video of a render without texts of its own claims no time window, extent or colours
    assert pages["region"]["video"] == {"src": "media/morning.mp4", "label_key": "region.video_label",
                                        "caption_key": "region.video_caption"}
    with pytest.raises(ValueError, match="--climate-dir needs"):
        build_module.build(**dict(arguments, out=tmp_path / "x", climate_manifest_id=None))


def test_the_provenance_lists_a_digest_of_every_table_the_pages_read(full):
    # Regression: a changed verdict or analysis table left every digest of PROVENANCE.txt unchanged.
    provenance = (full["out"] / "PROVENANCE.txt").read_text(encoding="utf-8")
    root = os.path.realpath(full["arguments"]["archive_dir"])
    read = {os.path.relpath(path, root).replace(os.sep, "/") for path in full["opened"] if path.startswith(root + os.sep)}
    read.discard("matsim_output/ARCHIVE_INFO.json")  # its digest is the archive identity
    assert "analysis/plan_structure_vs_srv/headline.csv" in read and "matsim_output/scorestats.csv" in read
    assert {name for name in read if f"  archive/{name}: " not in provenance} == set()
    verdict = "docs/runs/artifacts/counts-fixture/verdict_fixture_run.csv"
    digest = inputs.sha256(full["arguments"]["repo_root"] / verdict)
    assert f"  repository/{verdict}: {digest}" in provenance
    assert "  repository/eqasim-data/data/braunschweig/counts/bast_dz_2024_study_area.csv: " in provenance


def _rewrite(path, change):
    """A change to an input file, undone by the returned function."""
    original = path.read_bytes()
    path.write_text(change(original.decode("utf-8")), encoding="utf-8")
    return lambda: path.write_bytes(original)


@pytest.mark.parametrize("target,change,message", [
    # another run's run.json beside this archive: its name and commits would stand over this archive's results
    ("run_record", lambda t: json.dumps(dict(json.loads(t), run_dir="/runs/another_run")), "those of another run"),
    ("run_record", lambda t: json.dumps({k: v for k, v in json.loads(t).items() if k != "run_dir"}), "names no run_dir"),
    # a manifest of other files than the ones given
    (fx.INDICATOR_MANIFEST, lambda t: re.sub("sha256 [0-9a-f]{64}", "sha256 " + "0" * 64, t), "does not record the sha256"),
    ("mid-rerun-fixture", lambda t: "id: mid-rerun-fixture\n", "does not record the sha256"),
    ("render-fixture", lambda t: "id: render-fixture\n", "does not record the sha256"),
    # a climate stage of another run of the same population: equal residents, its own summary report, its own manifest
    ("climate-fixture", lambda t: t.replace(fx.INDICATOR_MANIFEST, "indicators-of-another-run"), "another compute stage"),
    # the id of a later run that begins with this one's is another run
    ("climate-fixture", lambda t: t.replace(fx.INDICATOR_MANIFEST, fx.INDICATOR_MANIFEST + "-rerun"), "another compute stage"),
    # the right video file, recorded as the render of another run
    ("render-fixture", lambda t: t.replace(fx.RUN_ID, fx.RUN_ID + "_v2"), "the video shows another run"),
])
def test_inputs_of_another_run_stop_the_build_and_leave_the_old_page(full, target, change, message):
    arguments = full["arguments"]
    path = arguments["run_record"] if target == "run_record" else arguments["runs_dir"] / f"{target}.yml"
    before = (full["out"] / "PROVENANCE.txt").read_bytes()
    undo = _rewrite(path, change)
    try:
        with pytest.raises(ValueError, match=message):
            build_module.build(**arguments, overwrite=True)
    finally:
        undo()
    # Regression: --overwrite deleted the old page before the inputs were read
    assert (full["out"] / "PROVENANCE.txt").read_bytes() == before


def test_overwrite_swaps_the_page_only_when_the_new_one_is_complete(run, tmp_path, monkeypatch, caplog):
    arguments = dict(run["arguments"], out=tmp_path / "page", overwrite=True)
    shutil.copytree(run["arguments"]["out"], arguments["out"])
    stale = arguments["out"] / "data" / "stale.csv"
    stale.write_text("from the old page\n", encoding="utf-8")
    settings = tmp_path / "views.yml"
    committed = run["arguments"]["views_path"].read_text(encoding="utf-8")
    settings.write_text(re.sub(r"max_output_megabytes: .*", "max_output_megabytes: 0.001", committed), encoding="utf-8")
    with pytest.raises(ValueError, match="max_output_megabytes"):  # the last check, after everything was written
        build_module.build(**dict(arguments, views_path=settings))
    assert stale.is_file()

    def interrupted(source, destination, rename=Path.rename):
        if ".building-" in source.name and not source.name.endswith("-previous"):
            raise KeyboardInterrupt  # Ctrl-C between moving the old page aside and the new one in
        return rename(source, destination)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", interrupted)
        with pytest.raises(KeyboardInterrupt):
            build_module.build(**arguments)
    assert stale.is_file()
    build_module.build(**arguments)
    assert not stale.exists() and (arguments["out"] / "index.html").is_file()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["page", "views.yml"]  # no half-built folder is left
    # the new page stands, the old folder cannot be deleted: said by name, not a failed build
    rmtree = shutil.rmtree

    def locked(path, *rest, **options):
        if str(path).endswith("-previous"):
            raise PermissionError("in use")
        return rmtree(path, *rest, **options)

    monkeypatch.setattr(shutil, "rmtree", locked)
    build_module.build(**arguments)
    left = [path for path in tmp_path.iterdir() if path.name.endswith("-previous")]
    assert (arguments["out"] / "index.html").is_file() and len(left) == 1 and left[0].name in caplog.text


def test_texts_of_one_run_or_manifest_stand_only_where_they_were_found(run):
    """The A2 defect, the rule and year of the counts and the video's time window are facts of one run or manifest;
    the script stated them for every run."""
    pages, committed = run["pages"], views.load()
    assert pages["network"]["known_defects"] == [] and pages["counts"]["known_defects"] == []
    assert views.known_defects(committed, "prod100_cold_20261205", "network") == [{"key": "network.defect_a2"}]
    assert views.video_texts(committed, "renderer-morning-prod100-cold-20261205-2026-12-18")["caption_key"] == \
        "region.video_caption_morning"
    assert (pages["counts"]["year"], pages["counts"]["sqv_min"]) == (2031, 0.85)
    with pytest.raises(ValueError, match="no entry for counts-fixture"):
        views.count_comparison(committed, fx.COUNT_MANIFEST)
    verdict = pd.DataFrame({"DZ_Nr": [1, 2, 3], "sqv": [0.9, 0.85, 0.7], "verdict": ["pass", "fail", "fail"]})
    pro.check_count_rule(verdict, 0.85, "m")  # 0.850 may be a rounded 0.8496
    with pytest.raises(ValueError, match=r"stations \[1\] do not follow the rule"):
        pro.check_count_rule(verdict.assign(verdict="fail"), 0.85, "m")
    # a counted station the rule was not applied to keeps no verdict of its own
    for broken in (verdict.assign(sqv=[0.9, None, 0.7], verdict="pass"), verdict.assign(verdict=["pass", None, "fail"])):
        with pytest.raises(ValueError, match=r"stations \[2\] have a count but no SQV or no verdict"):
            pro.check_count_rule(broken, 0.85, "m")


def test_the_builder_refuses_text_prefixes_it_cannot_enumerate_and_folders_it_did_not_write(run, tmp_path):
    strings = text.load()
    with pytest.raises(ValueError, match="does not enumerate"):
        build_module._check_texts(strings, "t('surprise.' + x)", run["package"], run["views"])
    foreign = tmp_path / "foreign"
    foreign.mkdir()
    (foreign / "notes.txt").write_text("keep me", encoding="utf-8")
    with pytest.raises(FileExistsError, match="not a results page folder"):
        build_module.build(**dict(run["arguments"], out=foreign, overwrite=True))
    assert (foreign / "notes.txt").is_file()
    with pytest.raises(ValueError, match="--video-poster needs --video"):
        build_module.build(**dict(run["arguments"], out=tmp_path / "x", video_poster=tmp_path / "poster.png"))
