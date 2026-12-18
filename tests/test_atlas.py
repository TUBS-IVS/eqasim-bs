"""Results page builder (braunschweig.analysis.atlas): the number decisions, the fail-fast checks and the
page policy (opens from a folder, no colour literal outside the tokens, every text key present).

Expected values are hand-computed; the builder's end-to-end run on prod100_cold_20261205 is recorded in run
manifest results-page-prod100-cold-20261205-2026-12-18.
"""
from __future__ import annotations

import copy
import json
import logging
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
    assert run["result"]["pages"] == ["region", "travel", "car", "day", "network", "form", "run", "counts"]
    for name in ("index.html", "assets/atlas.js", "assets/atlas.css", "assets/fonts/OFL-Barlow.txt", "data/package.js",
                 "data/region.csv", "data/counts_empty_tables.csv", "PROVENANCE.txt"):
        assert (out / name).is_file(), name
    provenance = (out / "PROVENANCE.txt").read_text(encoding="utf-8")
    assert provenance.startswith(build_module.PROVENANCE_MARKER) and "NOT accepted as the status quo" in provenance
    assert run["package"]["provenance"]["builder_commit"] == "unknown"  # no git repository around the fixture
    assert "--font-display: 'Barlow'" in (out / "assets" / "atlas.css").read_text(encoding="utf-8")
    assert run["package"]["settings"] == {"proximity_km": 1.0}
    empty = pd.read_csv(out / "data" / "counts_empty_tables.csv")
    assert set(zip(empty["path"], empty["state"])) == {("matsim_output/analysis/general/run_info.csv", "header_only"),
                                                       ("simwrapper", "missing_folder")}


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
        outward.day_page(run["stage"], narrow)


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


def test_travel_and_car_pages_take_every_value_from_the_long_table(run):
    travel, car = run["pages"]["travel"], run["pages"]["car"]
    assert travel["headline"] == 3.0 and travel["stats"]["MB02"]["rs7"] == {"72": 82, "77": 82}
    assert travel["shares"]["MB04"]["study_area"]["other"] == 0  # outside 0.2 pp, below the bound, shown as 0
    assert car["rs7"]["MB17"] == {"72": 17, "77": 17} and car["maps"]["MB17"]["values"] == {fx.A: 17}
    assert len(car["series"]) == 12


def test_modeller_pages_keep_the_roles_and_deviations_of_their_sources(run):
    page = run["pages"]["run"]
    comparisons = page["comparisons"]
    assert {k: comparisons[k]["role"] for k in ("plan", "departures", "commute_km", "licence_pct", "employment_pct")} \
        == {"plan": "fit", "departures": "fit", "commute_km": "fit", "licence_pct": "fit", "employment_pct": "partial"}
    assert comparisons["commute_km"]["rows"] == [{"kreis": "03101", "model": 27.9, "reference": 19.1, "delta": 8.8}]
    rate = next(r for r in comparisons["plan"]["rows"] if r["metric"] == "mobility_rate")
    assert rate == {"metric": "mobility_rate", "share": True, "model": 84.6, "reference": 84.4, "delta": 0.2}
    assert comparisons["departures"]["emd"] == 0.0066 and comparisons["commute_mode_empty"] is True
    counts = run["pages"]["counts"]
    assert (counts["passes"], counts["n"], counts["without_count"]) == (1, 1, ["Sued (2)"])
    assert counts["health"]["missing_folders"] == ["simwrapper"] and counts["health"]["checked_tables"] >= 1
    homes = next(r for r in counts["health"]["stage_counts"] if r["key"] == "pro.health.homes_plan")
    assert homes["share_pct"] == 0.04
    bad = run["arguments"]["archive_dir"] / "analysis" / "mid_validation" / "employment_vs_p9.csv"
    original = bad.read_text(encoding="utf-8")
    try:
        bad.write_text(original + "99999,Elsewhere,1.0,1.0,0.0\n", encoding="utf-8")
        from braunschweig.analysis.atlas import pro
        with pytest.raises(ValueError, match="not districts of the study area"):
            pro.comparisons(run["arguments"]["archive_dir"], run["views"])
    finally:
        bad.write_text(original, encoding="utf-8")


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
