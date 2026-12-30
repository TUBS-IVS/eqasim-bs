"""The ``distribution`` block: which pipeline needs which input, paths and file versions."""
from __future__ import annotations

import hashlib
import os

import pytest
import yaml

from braunschweig.documentation import distribution, schema
from braunschweig.documentation.checks import CheckContext, cut_texts

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE = "docs/registry/data/demo_dataset.yml"
HEX = "a" * 64


@pytest.fixture(scope="module")
def context():
    return CheckContext(REPO_ROOT, use_dag_extraction=False)


@pytest.mark.parametrize("dataset, expected", [
    ("cleancensus_kreis_controls", ("popsim_mid", "popsim_open")),
    ("zensus2022_grid_open", ("simple_ipf_open",)),
    ("zensus2022_grid_cells", ("popsim_mid", "popsim_open")),
    # Readable by the code, but switched off in every committed configuration.
    ("urbistat_gemeinde_age", ()),
    ("fleet_variant_power", ()),
    ("building_potentials_workplaces_2025", ()),
    ("shift_place_weights", ("popsim_mid",)),
    ("vg250_ew", ("popsim_mid", "popsim_open", "simple_ipf_open")),
    # No stage of the open IPF workflow reads MiD, but the engine power table of the cars is built from it.
    ("mid2023_b1", ("popsim_mid", "popsim_open", "simple_ipf_open")),
    ("buildings_with_households", ()),
    ("lsn_universities", ()),  # read only with the student flows off, which no committed configuration does
])
def test_pipelines_needing_on_the_real_registries(context, dataset, expected):
    assert distribution.pipelines_needing(dataset, context) == expected


def test_an_input_limited_to_one_pipeline_does_not_count_for_the_others(context):
    stage = {"data.census.filtered"}
    assert distribution.needed_in_graph("mid2023_b1", "popsim_mid", stage, context)
    assert not distribution.needed_in_graph("mid2023_b1", "popsim_open", stage, context)
    assert distribution.needed_in_graph("zensus2022_grid_cells", "popsim_open", stage, context)


def test_an_input_built_from_another_one_makes_that_one_needed(context):
    cars = {"braunschweig.synthesis.vehicles.cars.household"}
    assert distribution.needed_in_graph("mid2023_b1", "simple_ipf_open", cars, context)
    assert not distribution.needed_in_graph("mid2023_b1", "simple_ipf_open", {"synthesis.vehicles.cars.default"}, context)


def test_a_run_that_targets_the_implementation_reads_what_the_record_of_its_alias_names(context):
    """configs/overlays/smoke_kreis_control_fit.yml runs braunschweig.popsim.stage, the record is data.census.filtered."""
    stage = {"braunschweig.popsim.stage"}
    for dataset in ("zensus2022_grid_cells", "cleancensus_kreis_controls", "zensus2022_households_size"):
        assert distribution.needed_in_graph(dataset, "popsim_mid", stage, context), dataset
    assert not distribution.needed_in_graph("zensus2022_grid_cells", "simple_ipf_open", stage, context)


def test_a_run_reads_the_built_input_and_not_its_sources(context):
    cars = {"braunschweig.synthesis.vehicles.cars.household"}
    assert not distribution.needed_in_graph("mid2023_b1", "simple_ipf_open", cars, context, build_sources=False)
    assert distribution.needed_in_graph("mid2023_power", "simple_ipf_open", cars, context, build_sources=False)


def test_the_facts_need_no_decision_record_and_equal_those_of_the_checks(context):
    facts = distribution.load_facts(context.repo_root)
    assert facts.pipeline_nodes == context.pipeline_nodes and all(facts.pipeline_nodes.values())
    assert facts.datasets == context.datasets and facts.stages == context.stages


@pytest.mark.parametrize("block", [
    {"route": "download", "built_from": ["demo"]},
    {"route": "generate", "built_from": "demo"},
])
def test_built_from_is_validated(block):
    with pytest.raises(schema.SchemaError, match="built_from"):
        schema._check_distribution(block, "demo")


def test_local_path_replaces_the_prefix_and_refuses_leaving_the_folder(tmp_path):
    assert distribution.local_path("eqasim-data/data/osm/a.pbf", tmp_path) == tmp_path / "osm" / "a.pbf"
    with pytest.raises(ValueError):
        distribution.local_path("eqasim-data/data/../x", tmp_path)


def test_version_status(tmp_path):
    content = b"abcdef"
    expected = {"sha256": hashlib.sha256(content).hexdigest(), "bytes": len(content)}
    path = tmp_path / "file.bin"
    assert distribution.version_status(path, expected) == "missing"
    path.write_bytes(content)
    assert distribution.version_status(path, expected) == "same"
    path.write_bytes(b"abcdeX")
    assert distribution.version_status(path, expected) == "other_version"
    path.write_bytes(b"abcdefg")
    assert distribution.version_status(path, expected) == "other_version"


def _record(block):
    from tests.test_documentation_schema import minimal_dataset
    return minimal_dataset(distribution=block)


def _good():
    return {"route": "download", "account": "free account",
            "steps": [{"action": "Export.", "page": "https://example.org",
                       "file": "https://example.org/a.zip", "save_as": "eqasim-data/data/a.zip"}],
            "prepare": "python scripts/x.py", "verified": "unverified: not carried out",
            "version_used": {"label": "v1", "newest_only": True,
                             "files": [{"path": "eqasim-data/data/a.zip", "sha256": HEX, "bytes": 10}]}}


def test_a_complete_block_is_accepted():
    schema.parse_dataset(_record(_good()), FILE)
    schema.parse_dataset(_record({"route": "provided", "recompute": "own_mid", "verified": yaml.safe_load("2026-12-28")}), FILE)


def _with(**changes):
    block = _good()
    block.update(changes)
    return block


@pytest.mark.parametrize("block, message", [
    ({"route": "download", "colour": "red"}, "unknown key"),
    (_with(route="mail"), "route"),
    (_with(steps=[{"page": "https://example.org"}]), "action"),
    (_with(steps=[{"action": "x", "file": "https://example.org/a"}]), "save_as"),
    (_with(steps=[{"action": "x", "save_as": "data/a.zip"}]), "eqasim-data/data/"),
    (_with(version_used={"label": "x", "files": [{"path": "eqasim-data/data/a", "sha256": "abc", "bytes": 10}]}), "sha256"),
    (_with(version_used={"label": "x", "files": [{"path": "eqasim-data/data/a", "sha256": HEX, "bytes": 0}]}), "bytes"),
    (_with(version_used={"files": []}), "label"),
    (_with(recompute="own_mid"), "recompute"),
    (_with(verified="yesterday"), "verified"),
    (_with(steps=[{"action": "x", "file": "https://example.org/a", "save_as": "eqasim-data/data/a",
                   "only_file_in_folder": "yes"}]), "only_file_in_folder"),
    (_with(steps=[{"action": "x", "only_file_in_folder": True}]), "only_file_in_folder"),
    (_with(prepare="python scripts/x.py --in eqasim-data/data/<your file>"), "prepare"),
])
def test_schema_errors_name_file_and_key(block, message):
    with pytest.raises(schema.SchemaError, match=message) as error:
        schema.parse_dataset(_record(block), FILE)
    assert FILE in str(error.value)


def test_unquoted_hash_text_in_the_block_is_reported_with_its_line():
    text = "dataset: x\ndistribution:\n  route: download\n  account: see issue #12 for the table\n"
    assert cut_texts(text) == [(4, "#12 for the table")]
    assert cut_texts(text.replace("see issue #12 for the table", '"see issue #12 for the table"')) == []
