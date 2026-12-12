from itertools import chain

import pytest

from scripts import ci_test_shards as shards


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


def test_zero_duration_files_can_fill_every_shard():
    paths = ["tests/test_a.py", "tests/test_b.py"]
    assert shards.assign_shards(paths, dict.fromkeys(paths, 0), 2) == [[paths[0]], [paths[1]]]
    with pytest.raises(ValueError, match="shard count"):
        shards.assign_shards(paths, dict.fromkeys(paths, 0), 3)


def test_one_shard_per_file_can_separate_shared_fixture_consumers():
    paths = ["tests/test_regular_locations_stage.py", "tests/test_synpp_fork_order_after.py"]
    assert shards.assign_shards(paths, dict.fromkeys(paths, 1), len(paths)) == [[path] for path in paths]


@pytest.mark.parametrize(("platform", "count"), [("windows", 3), ("linux", 2)])
def test_pilot_layout_is_a_complete_partition(platform, count):
    paths = shards.discover_test_files(shards.REPO_ROOT)
    weights = shards.load_weights(platform)
    groups = shards.assign_shards(paths, weights, count)

    assert len(groups) == count
    assert all(groups)
    assert sorted(chain.from_iterable(groups)) == paths
    registry_consumers = {"tests/test_regular_locations_stage.py", "tests/test_synpp_fork_order_after.py"}
    assert any(registry_consumers.issubset(group) for group in groups)
