"""Regression checks for the hand-off from controlled integerization."""

import pandas as pd
import pytest

from braunschweig.popsim.household_counts import compare_household_counts, read_batch_targets


def test_net_zero_can_hide_two_wrong_cells():
    targets = pd.Series([1, 1, 0], index=["b", "a", "c"])
    placed = pd.DataFrame({"ZENSUS100m": ["b", "b"], "H_ID": [7, 7]})
    result = compare_household_counts(targets, placed)
    assert result.index.tolist() == ["b", "a", "c"]
    assert result.target_h.tolist() == [1, 1, 0]
    assert result.actual_h.tolist() == [2, 0, 0]
    assert result.difference.tolist() == [1, -1, 0]
    assert result.difference.ne(0).sum() == result.difference.abs().sum() == 2


@pytest.mark.parametrize("cell", ["unknown", None])
def test_invalid_placements_cannot_disappear_on_reindex(cell):
    with pytest.raises(ValueError, match="ZENSUS100m"):
        compare_household_counts(pd.Series([0], index=["a"]), pd.DataFrame({"ZENSUS100m": [cell]}))


@pytest.mark.parametrize("targets", [
    pd.Series([1, 0], index=["a", "a"]), pd.Series([1], index=[None]),
    pd.Series([None]), pd.Series([0.5]), pd.Series([-1]), pd.Series([float("inf")]),
])
def test_invalid_controls_are_not_rounded_or_filled(targets):
    with pytest.raises(ValueError, match="target"):
        compare_household_counts(targets, pd.DataFrame(columns=["ZENSUS100m"]))


def test_input_cell_missing_from_both_controls_and_output_cannot_pass(tmp_path):
    data = tmp_path / "batch_000" / "data"
    data.mkdir(parents=True)
    (data / "control_totals_ZENSUS100m.csv").write_text("ZENSUS100m,h\na,1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="ZENSUS100m"):
        read_batch_targets(tmp_path, "h", pd.Series(["a", "b"]))
