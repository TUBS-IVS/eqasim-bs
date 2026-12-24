"""Run: python -m pytest test_round_types.py (in this folder, with the repository root on PYTHONPATH).

Whole buildings per type and cell that keep the buildings per type of every 1 km square.

Defects these tests catch: a cell that gains or loses a building (float32 shares whose sum misses the number of
buildings), a type that drifts within a square, published whole numbers that change, a result that depends on the
order or the selection of the cells, squares that all round the same way, and counts that
``assign_building_types`` rounds a second time.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from braunschweig.synthesis.locations import building_typing as bt
from round_types import round_types_by_square

COLUMNS = ["geb_efh_zfh", "geb_mfh", "geb_sonst"]


def _cell(square, number):
    """Cell ``number`` (0 to 99) of the 1 km square ``square`` (north and east in km)."""
    return f"CRS3035RES100mN{square[0] * 1000 + number // 10 * 100}E{square[1] * 1000 + number % 10 * 100}"


def _cells(rows):
    return pd.DataFrame(rows, columns=["ZENSUS100m", *COLUMNS])


def _harmonized_cells(rng, squares=((3230, 4350), (3230, 4351), (3231, 4350)), cells_per_square=60):
    """Fractional float32 counts with structural zeros, and buildings that differ from their sum."""
    rows, n_buildings = [], {}
    for square in squares:
        for number in range(cells_per_square):
            counts = rng.random(3) * rng.choice([0.3, 4.0, 30.0]) * (rng.random(3) < 0.7)
            rows.append([_cell(square, number), *counts])
            n_buildings[_cell(square, number)] = int(rng.integers(0, 25))
    return _cells(rows).astype(dict.fromkeys(COLUMNS, "float32")), pd.Series(n_buildings)


def test_cells_keep_their_buildings_and_squares_keep_their_types():
    cells, n_buildings = _harmonized_cells(np.random.default_rng(1))
    k = cells.ZENSUS100m.map(n_buildings).to_numpy()
    counts = cells[COLUMNS].to_numpy(dtype=float)
    total = counts.sum(axis=1)
    chosen = (k > 0) & (total > 0)
    real = counts[chosen] / total[chosen, None] * k[chosen, None]
    square = cells.ZENSUS100m[chosen].str.replace(r"\d\d\dE(\d+)\d\d\d$", r"E\1", regex=True).to_numpy()
    assert 0 < chosen.sum() < len(cells) and len(set(square)) == 3

    for seed in range(20):
        rounded = round_types_by_square(cells, n_buildings, seed)

        assert list(rounded.columns) == list(cells.columns) and rounded.index.equals(cells.index)
        result = rounded[COLUMNS].to_numpy(dtype=float)
        np.testing.assert_array_equal(result[chosen].sum(axis=1), k[chosen])
        assert (np.abs(result[chosen] - real) < 1).all() and (result[chosen] == np.rint(result[chosen])).all()
        for name in set(square):
            by_type, expected = result[chosen][square == name].sum(axis=0), real[square == name].sum(axis=0)
            assert (np.abs(by_type - expected) < 1).all(), (name, by_type, expected)
        # Cells without a building or without a type keep their counts.
        np.testing.assert_array_equal(result[~chosen], counts[~chosen])


def test_float32_counts_do_not_cost_a_building():
    # In float32 the types of a cell miss k by about 1e-7 * k, which moves a building in one of some million real
    # cells. A million buildings per cell make the same error large enough to see it here.
    cells, _ = _harmonized_cells(np.random.default_rng(5), cells_per_square=40)
    cells[COLUMNS] += np.float32(0.1)
    n_buildings = pd.Series(1_000_003, index=cells.ZENSUS100m)

    for seed in range(10):
        rounded = round_types_by_square(cells, n_buildings, seed)
        assert rounded[COLUMNS].sum(axis=1).eq(1_000_003).all()


def test_whole_numbers_that_add_up_to_the_buildings_stay():
    square = (3230, 4350)
    cells = _cells([[_cell(square, 0), 7, 2, 1], [_cell(square, 1), 0, 3, 0], [_cell(square, 2), 0.5, 0.25, 0.25]])
    n_buildings = pd.Series({_cell(square, 0): 10, _cell(square, 1): 3, _cell(square, 2): 5})

    for seed in range(20):
        rounded = round_types_by_square(cells, n_buildings, seed)
        assert rounded[COLUMNS].iloc[:2].to_numpy().tolist() == [[7, 2, 1], [0, 3, 0]]


def test_a_single_cell_is_rounded():
    cell = _cell((3230, 4350), 0)

    rounded = round_types_by_square(_cells([[cell, 0.5, 0.25, 0.25]]), pd.Series({cell: 4}), 1234)

    assert rounded.to_numpy().tolist() == [[cell, 2, 1, 1]]


def test_order_of_the_rows_and_other_squares_do_not_matter():
    cells, n_buildings = _harmonized_cells(np.random.default_rng(2))
    rounded = round_types_by_square(cells, n_buildings, 1234)

    shuffled = cells.sample(frac=1.0, random_state=0)
    again = round_types_by_square(shuffled, n_buildings.sample(frac=1.0, random_state=1), 1234)
    pd.testing.assert_frame_equal(again.sort_index(), rounded)

    one_square = cells.iloc[60:120]
    alone = round_types_by_square(one_square, n_buildings.loc[one_square.ZENSUS100m], 1234)
    pd.testing.assert_frame_equal(alone, rounded.iloc[60:120])


def test_assign_building_types_gives_exactly_the_rounded_numbers():
    cells, n_buildings = _harmonized_cells(np.random.default_rng(3))
    rounded = round_types_by_square(cells, n_buildings, 1234).set_index("ZENSUS100m")
    typed_cells = 0
    for cell, counts in rounded.iterrows():
        k = int(n_buildings[cell])
        if k == 0 or counts.sum() == 0:
            continue
        footprints = pd.DataFrame({"building_id": range(k), "area_m2": np.arange(k) * 10.0 + 50, "height_m": 9.0})
        geb = {kind: counts[f"geb_{kind}"] for kind in ("efh_zfh", "mfh", "sonst")}
        given = bt.assign_building_types(footprints, geb, None).btype.value_counts()
        assert {kind: given.get(kind, 0) for kind in geb} == geb
        typed_cells += 1
    assert typed_cells > 100


def test_rounding_is_unbiased_over_seeds_and_over_squares():
    # 400 draws put four standard errors of a single cell at about 0.1 buildings; takes about two seconds.
    square = (3230, 4350)
    cells = _cells([[_cell(square, 0), 0.62, 0.30, 0.08], [_cell(square, 1), 2.4, 0.1, 0.0],
                    [_cell(square, 2), 5.0, 1.5, 1.1]])
    n_buildings = pd.Series({_cell(square, 0): 1, _cell(square, 1): 4, _cell(square, 2): 6})
    counts = cells[COLUMNS].to_numpy()
    real = counts / counts.sum(axis=1, keepdims=True) * np.array([[1], [4], [6]])
    draws = np.stack([round_types_by_square(cells, n_buildings, seed)[COLUMNS].to_numpy() for seed in range(400)])
    standard_error = draws.std(axis=0, ddof=1) / np.sqrt(len(draws))
    assert (np.abs(draws.mean(axis=0) - real) <= 4 * standard_error + 1e-12).all()

    # The same content in 400 squares under one seed: a seed without the location would round all of them alike.
    many = [_cell((3000 + number // 20, 4300 + number % 20), 0) for number in range(400)]
    rounded = round_types_by_square(_cells([[cell, 0.7, 0.3, 0.0] for cell in many]), pd.Series(1, index=many), 1234)
    assert abs(rounded.geb_mfh.mean() - 0.3) <= 4 * np.sqrt(0.3 * 0.7 / 400)


@pytest.mark.parametrize("change, message", [
    (lambda cells, n: (pd.concat([cells, cells.iloc[:1]]), n), "more than once"),
    (lambda cells, n: (cells.assign(geb_mfh=np.nan), n), "finite"),
    (lambda cells, n: (cells, n + 0.5), "whole"),
], ids=["duplicate_cell", "missing_count", "fractional_number_of_buildings"])
def test_invalid_input_is_refused(change, message):
    cells, n_buildings = _harmonized_cells(np.random.default_rng(4), cells_per_square=5)
    with pytest.raises(ValueError, match=message):
        round_types_by_square(*change(cells, n_buildings), 1234)
