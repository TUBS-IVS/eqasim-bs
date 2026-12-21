"""Pure logic of the ad-hoc HBEFA 5.1 auto-clicker (``scripts/hbefa51_autoclick/hbefa51_autoclick.py``).

The clicking itself needs the licensed Windows client and cannot run in CI; these tests cover what
decides whether a run is safe: recipe validation before the client is touched, the read-back
comparison after the form is filled, and the export metadata (no local paths).
"""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

TOOL_DIR = Path(__file__).resolve().parents[1] / "scripts" / "hbefa51_autoclick"


@pytest.fixture(scope="module")
def tool():
    spec = importlib.util.spec_from_file_location("hbefa51_autoclick", TOOL_DIR / "hbefa51_autoclick.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)  # must not import pywinauto (absent on Linux CI)
    return module


def _recipe(**overrides):
    recipe = {
        "name": "hbefa51_2024_cold_vehcat",
        "country": "Germany",
        "checkboxes": {"Select emission categories to calculate:": ["start em. (excess emissions)"]},
        "dialogs": {"Select pollutants": "ALL", "Years": ["2024"], "Fleet aggregation levels": ["vehcat"]},
        "expect_counts": {"pollutant": 47},
    }
    recipe.update(overrides)
    return recipe


@pytest.mark.parametrize("path", sorted(TOOL_DIR.glob("recipes/*.yml")), ids=lambda p: p.stem)
def test_committed_recipes_are_valid(tool, path):
    recipe = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert tool.validate_recipe(recipe) == []
    assert recipe["name"].startswith("hbefa51_")


@pytest.mark.parametrize("name", ["../escape", "a/b", "", None, "x y"])
def test_name_must_be_a_plain_file_stem(tool, name):
    assert any("name" in p for p in tool.validate_recipe(_recipe(name=name)))


def test_unknown_key_is_refused(tool):
    assert any("unknown keys" in p for p in tool.validate_recipe(_recipe(combo={"a": "b"})))


def test_select_all_needs_a_stated_count(tool):
    problems = tool.validate_recipe(_recipe(expect_counts={}))
    assert any("'pollutant'" in p for p in problems)


@pytest.mark.parametrize("override", [{"dialogs": {"Years": []}}, {"combos": {"Row:": ["True"]}}, {"country": 1}])
def test_empty_or_mistyped_values_are_refused(tool, override):
    assert tool.validate_recipe(_recipe(**override)) != []


def test_filtered_dialog_needs_a_stated_result(tool):
    dialogs = {"Individual traffic situations": {"filters": {"area": ["Urban"]}, "button": "Select all filtered TS"}}
    problems = tool.validate_recipe(_recipe(dialogs=dialogs, expect_counts={}))
    assert any("idts" in p for p in problems)
    assert tool.validate_recipe(_recipe(dialogs=dialogs, expect_counts={"idts": 175})) == []


@pytest.mark.parametrize("dialog", ["Fleet filters", "Age class fliter"])
def test_unverified_dialog_only_in_dry_run(tool, dialog):
    recipe = _recipe(dialogs={dialog: ["x"]})
    assert any("never verified" in p for p in tool.validate_recipe(recipe))
    assert tool.validate_recipe(recipe, dry_run=True) == []


def test_unknown_dialog_is_refused(tool):
    assert any("unknown dialog" in p for p in tool.validate_recipe(_recipe(dialogs={"Additional units": ["x"]})))


def test_bad_expect_count_is_refused(tool):
    assert any("positive integer" in p for p in tool.validate_recipe(_recipe(expect_counts={"idts": "175"})))


def test_read_back_matching_the_recipe_passes(tool):
    recipe = _recipe(dialogs={"Years": ["2024"], "Ambient condition patterns": ["a", "b"]},
                     expect={"emcat": "start", "idpatternambientcond": "211,212"}, expect_counts={"idts": 2})
    # Id lists may come back in another order.
    inputs = {"yearref": "2024", "idpatternambientcond": "212,211", "emcat": "start", "idts": "5,6"}
    assert tool.check_inputs(recipe, inputs) == []


def test_read_back_mismatches_are_all_reported(tool):
    recipe = _recipe(dialogs={"Years": ["2024"], "Ambient condition patterns": ["a", "b", "c"],
                              "Gradients": ["0%"]},
                     expect={"emcat": "start"}, expect_counts={"idts": 175})
    inputs = {"yearref": "1990", "idpatternambientcond": "211,212", "idgrad": "30",
              "emcat": "hot", "idts": "1,2"}
    problems = " | ".join(tool.check_inputs(recipe, inputs))
    assert "yearref" in problems
    assert "idpatternambientcond has 2 entries" in problems
    assert "emcat" in problems
    assert "idts has 2 entries" in problems
    assert "idgrad" not in problems  # one gradient selected, one read back


def test_dialog_title_check(tool):
    assert tool._dialog_matches("Years", "Select years")
    assert tool._dialog_matches("Fleet aggregation levels", "Select fleet aggregation level of results")
    assert not tool._dialog_matches("Select pollutants", "Additional units")


def test_export_metadata_holds_no_local_paths(tool, tmp_path):
    recipe_path = TOOL_DIR / "recipes" / "hbefa51_2024_cold_vehcat.yml"
    target = tmp_path / "out" / "hbefa51_2024_cold_vehcat.csv"
    meta = tool.export_metadata(recipe_path, {"name": "x"}, {"emcat": "start"}, {"bytes": 1}, target)
    assert meta["recipe_file"] == "scripts/hbefa51_autoclick/recipes/hbefa51_2024_cold_vehcat.yml"
    assert meta["csv"] == "hbefa51_2024_cold_vehcat.csv"
    text = repr(meta)
    assert str(tmp_path) not in text
    assert str(Path.home()) not in text


def test_check_mode_validates_without_touching_the_client(tool, tmp_path):
    recipes = [str(p) for p in sorted(TOOL_DIR.glob("recipes/*.yml"))]
    assert tool.main([*recipes, "--check", "--out-dir", str(tmp_path)]) == 0


def test_check_mode_refuses_duplicate_output_names(tool, tmp_path):
    path = str(TOOL_DIR / "recipes" / "hbefa51_2024_cold_vehcat.yml")
    assert tool.main([path, path, "--check", "--out-dir", str(tmp_path)]) == 2


def test_existing_export_is_refused_before_anything_runs(tool, tmp_path):
    path = TOOL_DIR / "recipes" / "hbefa51_2024_cold_vehcat.yml"
    (tmp_path / "hbefa51_2024_cold_vehcat.csv").write_text("old", encoding="utf-8")
    assert tool.main([str(path), "--check", "--out-dir", str(tmp_path)]) == 2
    assert tool.main([str(path), "--check", "--out-dir", str(tmp_path), "--overwrite"]) == 0


@pytest.fixture
def failing_export(tool, monkeypatch):
    """main() with the GUI steps replaced: the form verifies, the export writes a partial CSV and fails."""
    def run_and_export(client, recipe, target, timeout, stall_seconds):
        target.write_text("partial", encoding="utf-8")
        raise tool.AutoclickError("server answered: error")

    monkeypatch.setattr(tool, "get_client", lambda exe, login_timeout: None)
    monkeypatch.setattr(tool, "fill_form", lambda client, recipe, stall_seconds: {})
    monkeypatch.setattr(tool, "run_and_export", run_and_export)
    return str(TOOL_DIR / "recipes" / "hbefa51_2024_cold_vehcat.yml")


@pytest.mark.parametrize("old_files", [("csv", "json"), ("json",), ()], ids=["csv+json", "json-only", "none"])
def test_failed_export_restores_the_old_files_and_leaves_no_partial(tool, failing_export, tmp_path, old_files):
    stem = tmp_path / "hbefa51_2024_cold_vehcat"
    old = {"csv": stem.with_suffix(".csv"), "json": stem.with_suffix(".query.json")}
    for kind in old_files:
        old[kind].write_text(f"old {kind}", encoding="utf-8")
    assert tool.main([failing_export, "--out-dir", str(tmp_path), "--overwrite"]) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(old[k].name for k in old_files)
    for kind in old_files:
        assert old[kind].read_text(encoding="utf-8") == f"old {kind}"


def test_leftover_of_an_aborted_overwrite_blocks_the_next_run(tool, tmp_path):
    # A watchdog exit skips the restore; a new set-aside would then overwrite the real old export.
    path = TOOL_DIR / "recipes" / "hbefa51_2024_cold_vehcat.yml"
    (tmp_path / "hbefa51_2024_cold_vehcat.csv.previous").write_text("old", encoding="utf-8")
    assert tool.main([str(path), "--check", "--out-dir", str(tmp_path), "--overwrite"]) == 2


def test_failed_restore_is_reported_not_raised(tool, tmp_path):
    missing = tmp_path / "gone.csv.previous"  # e.g. the file is locked or already removed
    tool._restore([missing], tmp_path / "gone.csv")  # must not raise out of main's finally
