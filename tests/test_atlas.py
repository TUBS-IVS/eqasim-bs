"""Results page builder (braunschweig.analysis.atlas): the number decisions, the fail-fast checks and the
page policy (opens from a folder, no colour literal outside the tokens, every text key present).

Expected values are hand-computed; the builder's end-to-end run on prod100_cold_20261205 is recorded in run
manifest results-page-prod100-cold-20261205-2026-12-18.
"""
from __future__ import annotations

import copy
import json
import re

import pandas as pd
import pytest

from braunschweig.analysis.atlas import classes, inputs, outward, text, tokens, views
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
    shares = outward.mode_shares(_shares(0.4, "outside"), "MB03", "gemeinde", modes, 1.0)
    assert shares == {"g1": {"car": 60.0, "car_passenger": 10.0, "pt": 9.0, "bicycle": 10.0, "walk": 11.0,
                             "other": 0.4}}
    with pytest.raises(ValueError, match="other_mode_bound_pp"):
        outward.mode_shares(_shares(1.5, "outside"), "MB03", "gemeinde", modes, 1.0)
    with pytest.raises(ValueError, match="neither shown modes"):
        outward.mode_shares(_shares(0.0, "ride_pooling"), "MB03", "gemeinde", modes, 1.0)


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
    assert '<script src="data/package.js"></script>' in page
    fonts = sorted(path.name for path in (WEB / "fonts").iterdir())
    assert "OFL-Barlow.txt" in fonts and "OFL-Newsreader.txt" in fonts
    assert {face[3] for face in build_module.FONT_FACES} <= set(fonts)
