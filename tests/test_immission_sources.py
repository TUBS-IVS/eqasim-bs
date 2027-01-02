"""The GRAL line sources of ``braunschweig.immission.sources`` (#760, ADR-0297 P2) on synthetic files.

Defects these tests catch: mass lost or doubled between the corrected per-link file and the segments (a link
cut by the border keeping its whole emission, a second scaling by the sample size, gram read as kg), hours
after 24:00 dropped or scaled with another factor, a warm cordon vehicle's cold start kept or a later one
removed, a fallback that fires uncounted or unbounded, negative emission handed to GRAL, a clustering that
moves mass between links, and a domain link changed by the cordon correction used as if it had hourly values.
All numbers are synthetic and computed by hand.
"""
from __future__ import annotations

import gzip
import json

import numpy as np
import pandas as pd
import pytest

from braunschweig.immission import hourly_link_emissions as hourly
from braunschweig.immission import line_sources as lines
from braunschweig.immission import sources
from braunschweig.immission.domain import Domain
from tests.emissions_archive import write_archive

DOMAIN = Domain(0.0, 0.0, 400.0, 400.0, evaluation_buffer=0.0)


def _warm(time, link, grams, vehicle="v", kind="warm"):
    return (f'\t<event time="{time}" type="{kind}EmissionEvent" linkId="{link}" vehicleId="{vehicle}" '
            f'CO="99.0" NO2="77.0" NOx="{grams}" />\n')


def _run(time, kind, link, vehicle="v"):
    return f'\t<event time="{time}" type="{kind}" link="{link}" vehicle="{vehicle}"  />\n'


def _events_file(path, rows):
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write('<?xml version="1.0" encoding="utf-8"?>\n<events version="1.0">\n' + "".join(rows)
                     + "</events>\n")
    return path


def _hours(day=None, late=None, entries=None, links=1):
    """EventHours of ``links`` links from ``{(link, hour): value}`` maps."""
    arrays = [np.zeros((links, 24)) for _ in range(4)]
    for target, values in ((arrays[0], day), (arrays[1], late), (arrays[2], entries)):
        for (link, hour), value in (values or {}).items():
            target[link, hour] = value
    return hourly.EventHours(*arrays, counts={})


def _links(rows):
    return pd.DataFrame(rows, columns=["link", "geometry", "lanes", "length"])


def test_parser_bins_by_hour_and_drops_only_the_first_cordon_departure(tmp_path):
    path = _events_file(tmp_path / "events.xml.gz", [
        _run(100.0, "vehicle enters traffic", "a&amp;b", "c"),
        _warm(100.0, "a&amp;b", 5.0, "c", kind="cold"),   # first departure of the cordon vehicle: dropped
        _warm(200.0, "a&amp;b", 1.0, "c"),                # its warm emission stays
        _run(300.0, "vehicle leaves traffic", "a&amp;b", "c"),
        _warm(7300.0, "a&amp;b", 3.0, "c", kind="cold"),  # a later departure keeps its cold start
        _warm(90000.0, "a&amp;b", 2.0),                   # 25:00 -> hour 1, late
        _warm(100.0, "outside", 1000.0),
        _run(3700.0, "entered link", "a&amp;b"),
    ])

    result = hourly.read_event_hours(path, ["a&b"], {"c"})

    assert result.day_grams[0, [0, 2]].tolist() == [1.0, 3.0] and result.day_grams.sum() == 4.0
    assert result.late_grams[0, 1] == 2.0 and result.late_grams.sum() == 2.0
    assert result.day_entries[0, [0, 1]].tolist() == [1.0, 1.0]
    assert result.counts["cordon_cold_events_dropped"] == 1
    assert result.counts["cordon_cold_grams_dropped_sample"] == 5.0


def test_emissions_in_a_speed_period_count_for_the_link_of_the_run(tmp_path):
    """The emissions view puts driving in a period with another speed limit on a twin link (ADR-0209)."""
    events = _events_file(tmp_path / "events.xml.gz", [
        _run(3600.0, "entered link", "1_night"), _warm(3700.0, "1_night", 2.0), _warm(30000.0, "1", 3.0)])
    hours = hourly.read_event_hours(events, ["1"], link_aliases={"1_night": "1"})
    assert hours.day_grams[0, 1] == 2.0 and hours.day_grams[0, 8] == 3.0
    assert hours.day_entries[0, 1] == 1


def test_a_truncated_events_file_raises(tmp_path):
    path = tmp_path / "events.xml.gz"
    with gzip.open(path, "wt", encoding="utf-8") as handle:
        handle.write("<events>\n" + _warm(1.0, "a", 1.0))
    with pytest.raises(ValueError, match="closing"):
        hourly.read_event_hours(path, ["a"])


@pytest.mark.parametrize("grams", ["NaN", "Infinity"])
def test_an_emission_event_that_is_not_finite_raises(tmp_path, grams):
    """As a shape it would end in the traffic fallback, although the emission tool is broken."""
    path = _events_file(tmp_path / "events.xml.gz", [_warm(100.0, "1", 1.0), _warm(200.0, "1", grams)])
    with pytest.raises(ValueError, match="not finite"):
        hourly.read_event_hours(path, ["1"])


def test_a_dropped_cordon_cold_event_that_is_not_finite_raises_too(tmp_path):
    path = _events_file(tmp_path / "events.xml.gz", [
        _warm(100.0, "1", "NaN", "c", kind="cold"), _warm(200.0, "1", 1.0, "c")])
    with pytest.raises(ValueError, match="not finite"):
        hourly.read_event_hours(path, ["1"], {"c"})


def test_after_24_hours_fold_with_the_same_factor():
    # Sample 0.1: T = 10 x events = 40 g at 07:00, 10 g at 01:00 of the next day; corrected 80 g -> k = 2.
    events = _hours(day={(0, 7): 4.0}, late={(0, 1): 1.0})

    result = hourly.hourly_emissions(np.array([80.0]), events, 0.1, 0.1)

    assert result.grams[0, 7] == pytest.approx(80.0) and result.grams[0, 1] == pytest.approx(20.0)
    assert result.late_grams[0] == pytest.approx(20.0)
    report = hourly.shares_report(result, np.ones(1), 0.0, 0.0)
    assert report["folded_after_24h_share"] == pytest.approx(0.2)
    assert report["links_by_method"]["event_shape"]["links"] == 1


def test_fallbacks_are_counted_and_bounded():
    # Link 0 fits; link 1 has events of 1 % of its value (traffic shape); link 2 has nothing (flat).
    events = _hours(day={(0, 3): 100.0, (1, 3): 1.0}, entries={(1, 5): 3.0, (1, 6): 1.0}, links=3)

    result = hourly.hourly_emissions(np.array([100.0, 100.0, 48.0]), events, 1.0, 0.1)

    assert result.method.tolist() == ["event_shape", "traffic_shape", "flat_shape"]
    assert result.grams[1, [5, 6]].tolist() == [75.0, 25.0]
    assert result.grams[2].tolist() == [2.0] * 24
    report = hourly.shares_report(result, np.ones(3), 0.6, 0.0)
    assert report["fallback_emission_share"] == pytest.approx(148.0 / 248.0)
    with pytest.raises(ValueError, match="event shape does not fit"):
        hourly.shares_report(result, np.ones(3), 0.5, 0.0)


def test_negative_values_are_clipped_and_the_link_keeps_its_value():
    events = _hours(day={(0, 1): -2.0, (0, 2): 12.0, (1, 1): 10.0}, links=2)

    result = hourly.hourly_emissions(np.array([10.0, -4.0]), events, 1.0, 0.1)

    assert result.grams[0, [1, 2]].tolist() == [0.0, pytest.approx(10.0)]
    assert result.grams[1].sum() == 0.0 and result.method[1] == "negative_corrected"
    assert result.clipped_grams.tolist() == [2.0, 4.0]
    with pytest.raises(ValueError, match="clipped"):
        hourly.shares_report(result, np.ones(2), 0.0, 0.5)


def test_a_link_cut_by_the_border_keeps_only_its_inside_share_in_both_directions():
    clipped = lines.clip_links(_links([
        ("in", "LINESTRING (100 200, 500 200)", 2.0, 400.0),  # 300 of 400 m inside
        ("back", "LINESTRING (500 200, 100 200)", 1.0, 400.0),
        ("far", "LINESTRING (900 900, 950 900)", 1.0, 50.0),
    ]), DOMAIN, 3.5)
    grams = np.zeros((2, 24))
    grams[0, 8], grams[1, 17] = 400.0, 800.0

    segments, groups, factors = lines.hourly_segments(clipped, grams)

    assert clipped.link_ids == ["in", "back"] and len(groups) == 24
    assert clipped.inside_fraction == pytest.approx([0.75, 0.75], rel=1e-4)
    assert segments["source_group"].tolist() == [9, 18]
    # 400 g over 400 m in one hour = 1 kg per km and hour; 800 g gives 2.
    assert segments["emission_kg_per_hour_km"].tolist() == [1.0, 2.0]
    assert segments["width_meters"].tolist() == [7.0, 3.5]
    assert segments[["x1", "x2"]].max().max() < 400.0
    assert lines.require_conserved_mass(segments, factors, clipped, grams) == pytest.approx(0.9, rel=1e-4)


def test_clusters_keep_the_daily_mass_of_every_link():
    clipped = lines.clip_links(_links([(str(i), f"LINESTRING (10 {10 * i + 10}, 110 {10 * i + 10})", 1.0, 100.0)
                                       for i in range(4)]), DOMAIN, 3.5)
    grams = np.zeros((4, 24))
    grams[0, 7], grams[1, 7], grams[2, 17] = 100.0, 300.0, 200.0
    grams[3, 7], grams[3, 17] = 30.0, 10.0

    segments, groups, factors, report = lines.cluster_segments(clipped, grams, 2, 1)

    assert groups == [1, 2] and factors.mean(axis=1) == pytest.approx([1.0, 1.0])
    kilograms = pd.Series(lines.segment_day_kilograms(segments, factors)).groupby(segments["link"]).sum()
    assert kilograms.to_dict() == pytest.approx({"0": 0.1, "1": 0.3, "2": 0.2, "3": 0.04})
    # The morning cluster is 430 g at 07:00 and 10 g at 17:00 over 440 g; misplaced are the parts that moved.
    assert report["misplaced_emission_share"] == pytest.approx(
        (400 * 10 / 440 + 40 * abs(0.75 - 430 / 440)) / 640, rel=1e-6)


def test_emission_share_inside_buildings():
    clipped = lines.clip_links(_links([("a", "LINESTRING (0.01 10, 80.01 10)", 1.0, 80.0)]), DOMAIN, 3.5)
    grams = np.zeros((1, 24))
    grams[0, 0] = 80.0
    segments, _, factors = lines.hourly_segments(clipped, grams)
    heights = np.zeros(DOMAIN.shape(DOMAIN.flow_cell))
    heights[2, :5] = 9.0  # row 2 = y 8..12, columns 0..4 = x 0..20

    assert lines.emission_share_inside_buildings(segments, factors, heights, DOMAIN) == pytest.approx(0.25, abs=0.01)

    # Four lanes (14 m, y 3..17) in a street that is free from y 4 to 16: 2 of the 14 m lie on buildings.
    wide = segments.assign(width_meters=14.0)
    heights[:] = 9.0
    heights[1:4] = 0.0
    assert lines.emission_share_inside_buildings(wide, factors, heights, DOMAIN) == pytest.approx(2 / 14, abs=0.02)


class _Context:
    def __init__(self, root, overrides):
        self.root = root
        self.results = {}
        self.values = {}
        self.configure_values = overrides
        sources.configure(self)

    def stage(self, name):
        return self.results.get(name)

    def config(self, key, default=None):
        if default is not None:
            self.values[key] = self.configure_values.get(key, default)
        return self.values[key]

    def path(self, name=sources.__name__):
        directory = self.root / name
        directory.mkdir(parents=True, exist_ok=True)
        return str(directory)


def _stage_context(tmp_path, corrected_text, **overrides):
    """A synthetic archive with one link from x = 100 to 500 (domain ends at 400), sample size 0.1."""
    archive = write_archive(tmp_path / "output")
    with gzip.open(archive / "output_links.csv.gz", "wt", encoding="utf-8") as handle:
        handle.write("link;from_node;to_node;length;lanes;modes;vol_car;vol_truck;osm:way:highway;geometry\n"
                     "1;1;2;400.0;1.0;car;0;0;tertiary;LINESTRING (100 200, 500 200)\n")
    context = _Context(tmp_path / "cache", {
        "immission_domain_bounds_meters": [0.0, 0.0, 400.0, 400.0], "immission_evaluation_buffer_meters": 0.0,
        **overrides})
    context.results = {
        sources.SUMMARY_STAGE: {"files": {"per_link": "corrected.csv"}},
        sources.EVENTS_STAGE: {"files": {"per_link": "tool.csv"}},
        sources.INPUTS_STAGE: {"archive": str(archive), "settings": {"emitting_network_modes": ["car", "truck"]},
                               "speed_period_links": {}},
        sources.VEHICLE_EVENTS_STAGE: {"events_path": "events.xml.gz", "archive_sample_size": 0.1},
    }
    (tmp_path / "cache" / sources.SUMMARY_STAGE).mkdir(parents=True)
    (tmp_path / "cache" / sources.EVENTS_STAGE).mkdir(parents=True)
    (tmp_path / "cache" / sources.VEHICLE_EVENTS_STAGE).mkdir(parents=True)
    (tmp_path / "cache" / sources.SUMMARY_STAGE / "corrected.csv").write_text(corrected_text, encoding="utf-8")
    (tmp_path / "cache" / sources.EVENTS_STAGE / "tool.csv").write_text("linkId,NOx\n1,8000.0\n", encoding="utf-8")
    _events_file(tmp_path / "cache" / sources.VEHICLE_EVENTS_STAGE / "events.xml.gz",
                 [_warm(25200.0, "1", 600.0), _warm(61200.0, "1", 200.0), _warm(90000.0, "1", 80.0)])
    return context


def test_the_stage_conserves_the_corrected_value_inside_the_domain(tmp_path):
    context = _stage_context(tmp_path, "linkId,NOx\n1,8000.0\n")

    result = sources.execute(context)

    # 8000 g corrected plus 800 g folded (80 g sample x 10), of which three quarters lie inside.
    assert result["groups"] == list(range(1, 25)) and result["pollutant"] == "NOx"
    kilograms = lines.segment_day_kilograms(result["segments"], result["group_hour_factors"])
    assert kilograms.sum() == pytest.approx(0.75 * 8.8, rel=1e-4)
    by_group = result["segments"].set_index("source_group")["emission_kg_per_hour_km"]
    assert by_group.to_dict() == pytest.approx({2: 2.0, 8: 15.0, 18: 5.0})
    report = json.loads((tmp_path / "cache" / sources.__name__ / sources.REPORT_FILE_NAME).read_text())
    assert report["emissions"]["folded_after_24h_share"] == pytest.approx(800.0 / 8800.0)
    assert report["emissions"]["fallback_emission_share"] == 0.0


@pytest.mark.parametrize("late_grams, stops", [(1.0, False), (60.0, True)])
def test_links_that_emit_only_after_24_hours_are_counted_and_bounded(tmp_path, late_grams, stops):
    context = _stage_context(tmp_path, "linkId,NOx\n1,8000.0\n")
    links_path = f"{context.results[sources.INPUTS_STAGE]['archive']}/output_links.csv.gz"
    with gzip.open(links_path, "at", encoding="utf-8") as handle:
        handle.write("2;1;2;400.0;1.0;car;0;0;tertiary;LINESTRING (100 300, 500 300)\n")
    _events_file(tmp_path / "cache" / sources.VEHICLE_EVENTS_STAGE / "events.xml.gz",
                 [_warm(25200.0, "1", 800.0), _warm(90000.0, "2", late_grams)])
    if stops:  # 600 g against 8000 g of link 1, both three quarters inside
        with pytest.raises(ValueError, match="only from 24:00 on hold 7.50%"):
            sources.execute(context)
        return
    sources.execute(context)
    report = json.loads((tmp_path / "cache" / sources.__name__ / sources.REPORT_FILE_NAME).read_text())
    assert report["links_only_after_24h"]["links"] == 1
    assert report["links_only_after_24h"]["share_of_domain_emission"] == pytest.approx(10.0 / 8000.0, rel=1e-4)


@pytest.mark.parametrize("grams, end, stops", [(6.0, "200 300", False), (-60.0, "200 300", True),
                                               (6.0, "200.0005 300", False)])  # below GRAL's shortest segment
def test_links_drawn_as_a_point_are_counted_and_bounded(tmp_path, grams, end, stops):
    """A loop with one node has a length attribute and emissions but no line; its loss must not be silent."""
    context = _stage_context(tmp_path, f"linkId,NOx\n1,8000.0\n2,{grams}\n")
    links_path = f"{context.results[sources.INPUTS_STAGE]['archive']}/output_links.csv.gz"
    with gzip.open(links_path, "at", encoding="utf-8") as handle:
        handle.write(f"2;1;1;66.0;1.0;car;0;0;residential;LINESTRING (200 300, {end})\n")
    if stops:  # 60 g against 0.75 x 8800 g inside the domain, above the bound of 0.1 %
        with pytest.raises(ValueError, match="immission_maximum_unplaced_share"):
            sources.execute(context)
        return
    result = sources.execute(context)
    assert set(result["segments"]["link"]) == {"1"}
    report = json.loads((tmp_path / "cache" / sources.__name__ / sources.REPORT_FILE_NAME).read_text())
    left_out = report["links_without_extent_with_emission"]
    assert left_out["links"] == ["2"] and left_out["grams_before_24h"] == 6.0
    assert left_out["share_of_domain_emission"] == pytest.approx(6.0 / 6600.0, rel=1e-4)


def test_the_stage_refuses_a_domain_link_the_cordon_correction_lowered(tmp_path):
    with pytest.raises(ValueError, match="cordon-corrected"):
        sources.execute(_stage_context(tmp_path, "linkId,NOx\n1,7999.0\n"))


@pytest.mark.parametrize("key, value", [("immission_source_group_mode", "daily"), ("immission_profile_clusters", True),
                                        ("immission_maximum_clipped_share", "0.1")])
def test_settings_are_validated(tmp_path, key, value):
    with pytest.raises(ValueError, match=key):
        sources.execute(_stage_context(tmp_path, "linkId,NOx\n1,8000.0\n", **{key: value}))
