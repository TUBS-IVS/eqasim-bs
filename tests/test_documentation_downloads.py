"""The download guide page (render.render_downloads) on a small synthetic registry."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from braunschweig.documentation import render

HEX = "b" * 64
ALL = {"popsim_mid", "popsim_open", "simple_ipf_open"}


def _record(dataset, title, route, pipelines=ALL, provider="Provider A", **block):
    return {
        "dataset": dataset, "title": title, "provider": provider,
        "acquisition": {"method": "manual_download", "source": f"source text of {dataset}"},
        "licensing": {"license": "dl-de/by-2-0", "restricted": False, "redistribution": "allowed"},
        "used_by": [f"{dataset}.stage"], "pipelines": pipelines,
        "distribution": {"route": route, **block},
    }


def _context(records):
    stages = [{"stage": f"{record['dataset']}.stage"} for record in records]
    nodes = {pipeline: {f"{record['dataset']}.stage" for record in records if pipeline in record["pipelines"]}
             for pipeline in ALL}
    datasets = [{key: value for key, value in record.items() if key != "pipelines"} for record in records]
    return SimpleNamespace(datasets=datasets, stages=stages, pipeline_nodes=nodes)


STEPS = [{"action": "Open the page and choose the district."},
         {"action": "Export the table as CSV.", "page": "https://example.org/export"},
         {"action": "Save it.", "file": "https://example.org/a.zip", "save_as": "eqasim-data/data/a.zip"}]

RECORDS = [
    _record("dl_set", "Download table", "download", steps=STEPS, prepare="python scripts/prepare_x.py",
            account="free account at example.org", verified="2026-12-28",
            version_used={"label": "Export of 2026-03-14", "newest_only": True,
                          "files": [{"path": "eqasim-data/data/a.zip", "sha256": HEX, "bytes": 2048}]}),
    _record("untested_set", "Untested table", "download", provider="Provider B"),
    _record("apply_set", "Applied package", "apply", pipelines={"popsim_mid"},
            steps=[{"action": "Fill in the form.", "page": "https://example.org/form"},
                   {"action": "Put the delivery here.", "save_as": "eqasim-data/data/form"}]),
    _record("request_set", "Requested table", "on_request",
            steps=[{"action": "Write to the maintainers.", "page": "https://example.org/request"}]),
    _record("gen_set", "Generated table", "generate", built_from=["dl_set"], prepare="python scripts/build_y.py"),
    _record("provided_set", "Committed table", "provided", recompute="own_mid"),
    _record("provided_unknown", "Committed table without recompute", "provided"),
    _record("unread_set", "Nobody reads this", "download", pipelines=set()),
]


@pytest.fixture(scope="module")
def page():
    return render.render_downloads(_context(RECORDS))


def _section(page, heading):
    start = page.index(f"\n## {heading}")
    end = page.find("\n## ", start + 1)
    return page[start:end if end != -1 else len(page)]


def test_every_record_is_in_its_section_and_unread_ones_are_left_out(page):
    wanted = {"Download": ["Download table", "Untested table"], "Apply": ["Applied package"],
              "Request": ["Requested table"], "Generate": ["Generated table"],
              "Already in the repository": ["Committed table", "Committed table without recompute"]}
    order = [page.index(f"\n## {heading}") for heading in wanted]
    assert order == sorted(order)
    for heading, titles in wanted.items():
        for title in titles:
            assert title in _section(page, heading)
    assert "Nobody reads this" not in page


def test_entries_are_grouped_by_provider(page):
    download = _section(page, "Download")
    assert download.index("### Provider A") < download.index("Download table") < download.index("### Provider B")
    assert download.index("### Provider B") < download.index("Untested table")


def test_an_entry_shows_what_a_person_needs(page):
    entry = _section(page, "Download").split("#### ")[1]
    assert entry.index("1. Open the page") < entry.index("2. Export the table") < entry.index("3. Save it.")
    for fact in ("free account at example.org", "python scripts/prepare_x.py", "Export of 2026-03-14",
                 HEX, "2.0 KiB", "dl-de/by-2-0", "2026-12-28", "https://example.org/export",
                 "https://example.org/a.zip"):
        assert fact in entry
    assert "can no longer be downloaded" in entry


def test_a_step_names_the_place_of_the_file_with_and_without_an_address(page):
    assert "File: <https://example.org/a.zip>. Place: `eqasim-data/data/a.zip`." in page
    assert "Put the delivery here. Place: `eqasim-data/data/form`." in page


def test_a_long_licence_text_points_to_the_record():
    record = _record("long_set", "Many sources", "download")
    record["licensing"]["license"] = "one of many terms, " * 20
    page = render.render_downloads(_context([record]))
    assert "one of many terms" not in page and "read them in the record" in page


def test_an_entry_without_tested_steps_says_so_first_and_shows_the_source(page):
    entry = [part for part in page.split("#### ") if part.startswith("Untested table")][0]
    assert entry.index("not tested") < entry.index("source text of untested_set")


def test_a_dataset_only_one_way_needs_is_not_listed_for_the_others(page):
    entry = [part for part in page.split("#### ") if part.startswith("Applied package")][0]
    assert "Production (MiD)" in entry
    assert "PopulationSim with open data" not in entry and "Simple IPF" not in entry
    rows = {name: line for line in page.splitlines() for name in
            ("Production (MiD)", "PopulationSim with open data", "Simple IPF with open data")
            if line.startswith(f"| {name}")}
    assert rows["Production (MiD)"].split("|")[3:5] != rows["PopulationSim with open data"].split("|")[3:5]


def test_a_generated_entry_links_to_what_it_is_built_from(page):
    entry = [part for part in page.split("#### ") if part.startswith("Generated table")][0]
    assert "**Built from:** [Download table](#download-table)" in entry


def test_the_provided_table_says_no_more_than_the_record_does(page):
    section = _section(page, "Already in the repository")
    row_known = [line for line in section.splitlines() if "[Committed table](" in line][0]
    row_unknown = [line for line in section.splitlines() if "[Committed table without recompute](" in line][0]
    assert "own MiD" in row_known
    assert row_unknown.rstrip().endswith("|  |")


def test_the_page_names_the_ways_and_the_small_examples(page):
    assert "(id `popsim_mid`)" in page
    assert "small example" in page.lower()
    assert "Production (MiD)" in page


def test_two_renders_are_identical(page):
    assert render.render_downloads(_context(RECORDS)) == page


def test_the_page_is_part_of_the_rendered_views():
    from braunschweig.documentation import checks
    import os
    context = checks.CheckContext(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                  use_dag_extraction=False)
    views = render.render_all(context)
    assert views["DOWNLOADS.md"].startswith(render.BANNER)
