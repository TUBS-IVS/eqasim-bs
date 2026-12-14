from itertools import chain
import json

import pytest
import yaml

from scripts import ci_test_shards as shards


def test_platform_checks_require_their_own_matrix_and_green_result():
    """Both checks can run on Linux. A Windows result must never authorize Linux or vice versa."""
    workflow = yaml.safe_load((shards.REPO_ROOT / ".github/workflows/tests.yml").read_text(encoding="utf-8"))
    jobs = workflow["jobs"]
    plan = jobs["plan"]
    lookups = {step["id"]: step["with"] for step in plan["steps"]
               if step.get("uses", "").startswith("actions/cache/restore@")}
    for platform, label in (("windows", "windows-latest"), ("linux", "ubuntu-24.04")):
        matrix = jobs[f"{platform}-shards"]
        check = jobs[f"regression-{platform}"]
        assert check["name"] == f"regression ({label})"
        assert check["if"] == "always()"
        assert set(check["needs"]) == {"plan", f"{platform}-shards"}
        assert matrix["runs-on"] == label
        assert matrix["strategy"]["matrix"]["index"] == list(range(check["env"]["SHARD_COUNT"]))
        assert f"needs.plan.outputs.{platform}_mode" in matrix["if"]
        assert f"needs.plan.outputs.{platform}_mode" in check["env"]["MODE"]
        assert f"steps.{platform}.outputs.cache-hit" in plan["outputs"][f"{platform}_mode"]
        assert f"needs.plan.outputs.{platform}_key" in check["env"]["RESULT_KEY"]
        assert plan["outputs"][f"{platform}_key"] == lookups[platform]["key"]
        assert lookups[platform]["lookup-only"] is True
    assert lookups["linux"]["key"] != lookups["windows"]["key"]


@pytest.mark.parametrize("workflow_file", ["tests.yml", "docs.yml"])
def test_the_workflows_of_the_required_checks_also_run_for_a_queued_merge(workflow_file):
    """A merge queue waits for every required check on the queued merge commit; a workflow that
    does not start for it would block every merge (issue #797)."""
    path = shards.REPO_ROOT / ".github/workflows" / workflow_file
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    # YAML 1.1 reads the bare key `on` as the boolean True.
    triggers = workflow[True]
    assert triggers["merge_group"] == {"types": ["checks_requested"]}
    # The checks of a pull request stay: it must be green before it can enter the queue.
    assert "pull_request" in triggers


def test_discovery_uses_pytest_file_patterns_and_excludes_ignored_directories(tmp_path):
    config = tmp_path / "pytest.ini"
    config.write_text("[pytest]\ntestpaths = tests\n", encoding="utf-8")
    expected = ["tests/nested/check_test.py", "tests/test_both_test.py", "tests/test_front.py"]
    for name in [
        *expected, "tests/helper.py", "tests/.hidden/test_hidden.py",
        "tests/build/test_build.py", "other/test_outside.py",
    ]:
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    assert shards.discover_test_files(tmp_path) == expected
    config.write_text("[pytest]\ntestpaths = tests\npython_files = check_*.py\n", encoding="utf-8")
    assert shards.discover_test_files(tmp_path) == ["tests/nested/check_test.py"]


def test_lpt_uses_current_median_and_breaks_equal_weights_by_path():
    a, b, c, d, e = (f"tests/test_{letter}.py" for letter in "abcde")
    weights = {a: 10, b: 2, c: 6, "tests/test_removed.py": 100}
    expected = [[a, e], [b, c, d]]

    assert shards.assign_shards([a, b, c, d, e], weights, 2) == expected
    assert shards.assign_shards([e, c, b, a, d, a], weights, 2) == expected


def test_plan_reports_missing_and_stale_file_weights_without_polluting_json(monkeypatch, capsys):
    paths = ["tests/test_known.py", "tests/test_new.py"]
    weights = {paths[0]: 0, "tests/test_deleted.py": 30}
    monkeypatch.setattr(shards, "discover_test_files", lambda root: paths)
    monkeypatch.setattr(shards, "load_weights", lambda os: weights)
    for count in (1, 2):
        assert shards.main(["plan", "--os", "linux", "--count", str(count)]) == 0
        captured = capsys.readouterr()
        groups = json.loads(captured.out)["shards"]
        assert sorted(chain.from_iterable(groups)) == paths
        assert "50.0%" in captured.err
        assert paths[1] in captured.err and "tests/test_deleted.py" in captured.err
        # Warn at one average worker's share, keeping all files in the plan.
        assert ("::warning::" in captured.err) == (count == 2)


def test_zero_duration_files_can_fill_every_shard():
    paths = ["tests/test_a.py", "tests/test_b.py"]
    assert shards.assign_shards(paths, dict.fromkeys(paths, 0), 2) == [[paths[0]], [paths[1]]]
    with pytest.raises(ValueError, match="shard count"):
        shards.assign_shards(paths, dict.fromkeys(paths, 0), 3)


def test_shared_fixtures_never_leave_a_diagnostic_shard_empty():
    paths = sorted(["tests/test_regular_locations_stage.py", "tests/test_synpp_fork_order_after.py",
                    "tests/test_fleet_sampling_de.py", "tests/test_fleet_consistency_e2e.py"])
    weights = dict.fromkeys(paths, 1)
    assert shards.assign_shards(paths, weights, len(paths)) == [[path] for path in paths]
    groups = shards.assign_shards(paths, weights, len(paths) - 1)
    assert sorted(map(len, groups)) == [1, 1, 2]
    assert sorted(chain.from_iterable(groups)) == paths


@pytest.mark.parametrize(("platform", "count"), [
    ("windows", 3), ("windows", 4), ("linux", 2), ("windows", 16), ("linux", 8),
])
def test_pilot_layout_is_a_complete_partition(platform, count):
    paths = shards.discover_test_files(shards.REPO_ROOT)
    weights = shards.load_weights(platform)
    groups = shards.assign_shards(paths, weights, count)

    assert len(groups) == count
    assert all(groups)
    assert sorted(chain.from_iterable(groups)) == paths
    for consumers in (
        {"tests/test_regular_locations_stage.py", "tests/test_synpp_fork_order_after.py"},
        {"tests/test_fleet_sampling_de.py", "tests/test_fleet_consistency_e2e.py",
         "tests/test_feasible_fuels.py", "tests/test_hsn_tsn_match.py", "tests/test_run_fleet_stage.py"},
        {"tests/test_braunschweig_data.py", "tests/test_electric_euro.py", "tests/test_fleet_b1_euro_kreis.py",
         "tests/test_fleet_b1_fuel_marginal.py", "tests/test_fleet_ev_income_tilt.py",
         "tests/test_fleet_grid_tilt_wiring.py", "tests/test_fleet_model_fuel_weight.py",
         "tests/test_vehicles_per_household.py", "tests/test_wohnmobile_age_tilt.py"},
        {"tests/test_audit_synpp_helper_hash.py", "tests/test_token_refactor_coverage.py"},
    ):
        assert any(consumers.issubset(group) for group in groups), consumers
