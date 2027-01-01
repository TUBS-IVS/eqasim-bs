"""View of the census cells with private households only (#938)."""

import logging

import numpy as np
import pandas as pd
import pytest

from braunschweig.data.census import estimation
from braunschweig.popsim import private_households as ph

SIZE_COLS = [f"size_{k}" for k in range(1, 7)]
ARS_A = "031010000000"
ARS_B = "031020000000"
ARS_C = "031030000000"


def frame(rows):
    """Cells from (ars, residents, outside, six household counts)."""
    data = {
        ph.MUNICIPALITY_COLUMN: [r[0] for r in rows],
        ph.RESIDENTS_COLUMN: [float(r[1]) for r in rows],
        ph.OUTSIDE_COLUMN: [float(r[2]) for r in rows],
    }
    for k, col in enumerate(SIZE_COLS):
        data[col] = [float(r[3][k]) for r in rows]
    return pd.DataFrame(data, index=[f"cell{i}" for i in range(len(rows))])


def persons_needed(cells):
    return float((cells[SIZE_COLS].to_numpy() @ np.arange(1, 7)).sum())


def test_outside_column_is_the_one_of_the_census_estimation():
    assert ph.OUTSIDE_COLUMN == estimation.OUTSIDE


def test_census_and_annual_profiles_remove_non_private_residents_once():
    from pathlib import Path
    from braunschweig.popsim.stage import _keep_private_households

    root = Path(__file__).resolve().parents[1] / "configs"
    def enabled(overlay):
        cfg = estimation.config_compose.compose(root / "base_bs.yml", root / "overlays" / overlay)
        return cfg["config"][estimation.KEY_PRIVATE_HOUSEHOLDS_ONLY]

    floor = frame([(ARS_A, 100, 8, [92, 0, 0, 0, 0, 0])])
    assert enabled("test_100pct.yml") is True
    census, _ = ph.to_private_households(floor, size_cols=SIZE_COLS)
    assert census[ph.RESIDENTS_COLUMN].item() == 92
    private = {f"private_{sex}_AGE_{age}": [92. if sex == "F" and age == 40 else 0.]
               for sex in "MF" for age in range(101)}
    annual = estimation.private_grid(pd.DataFrame({estimation.CELL: ["cell0"], "private_estimate": [92.],
                                                  "outside_estimate": [8.], "POP_TOTAL_100m_adj": [100.], **private}))
    cells, _ = _keep_private_households(None, annual, "annual", enabled=enabled("bs_2025.yml"))
    assert cells[ph.RESIDENTS_COLUMN].item() == 92
    assert ph.OUTSIDE_COLUMN not in cells


def test_residents_outside_households_leave_every_resident_column_in_proportion():
    cells = pd.DataFrame(
        {
            ph.MUNICIPALITY_COLUMN: [ARS_A] * 4,
            ph.RESIDENTS_COLUMN: [100.0, 7.0, 20.0, 0.0],
            ph.OUTSIDE_COLUMN: [30.0, 0.0, 25.0, 0.0],
            "M_AGE_80": [10.0, 0.1 + 0.2, 4.0, 0.0],
            "F_AGE_20_29_agg": [40.0, 1.0 / 3.0, 8.0, 0.0],
            "AGE_80_plus_agg": [20.0, 2.0, 5.0, 0.0],
            "M_TOTAL": [48.0, 3.0, 9.0, 0.0],
            "TOTAL": [100, 7, 20, 0],
            "Insgesamt_Haushalte": [50.0, 3.0, 2.0, 0.0],
            "tenure_owner": [11.0, 2.0, 1.0, 0.0],
        }
    )
    original = cells.copy()

    result, report = ph.to_private_households(cells, size_cols=SIZE_COLS)

    pd.testing.assert_frame_equal(cells, original)
    first = result.iloc[0]
    assert first["M_AGE_80"] == pytest.approx(7.0)
    assert first["F_AGE_20_29_agg"] == pytest.approx(28.0)
    assert first["AGE_80_plus_agg"] == pytest.approx(14.0)
    assert first["M_TOTAL"] == pytest.approx(33.6)
    assert first["TOTAL"] == pytest.approx(70.0)
    assert first[ph.RESIDENTS_COLUMN] == pytest.approx(70.0)
    # Nobody outside: bit for bit.
    for col in cells.columns:
        assert result[col].iloc[1] == original[col].iloc[1], col
    # More outside than residents: emptied; nobody at all: stays 0, not NaN.
    for col in ["M_AGE_80", "F_AGE_20_29_agg", "M_TOTAL", "TOTAL", ph.RESIDENTS_COLUMN]:
        assert result[col].iloc[2] == 0.0, col
        assert result[col].iloc[3] == 0.0, col
    for col in ["Insgesamt_Haushalte", "tenure_owner", ph.MUNICIPALITY_COLUMN, ph.OUTSIDE_COLUMN]:
        pd.testing.assert_series_equal(result[col], original[col])
    assert report["household_sizes"] is None
    assert report["residents"] == pytest.approx(127.0)
    assert report["residents_outside_households"] == pytest.approx(50.0)
    assert report["private_residents"] == pytest.approx(77.0)
    assert (report["cells"], report["cells_changed"], report["cells_limited"]) == (4, 2, 1)
    assert report["persons_limited"] == pytest.approx(5.0)


def test_float_noise_beyond_the_residents_is_no_limited_cell():
    # The real cells hold sums of floats: a cell inhabited only by persons outside may exceed its residents by 1e-6.
    cells = frame([(ARS_A, 20, 20 + 1e-6, (0,) * 6), (ARS_A, 7, 7.5, (0,) * 6), (ARS_A, 9, 0, (4, 1, 1, 0, 0, 0))])

    result, report = ph.to_private_households(cells, size_cols=SIZE_COLS)

    assert result[ph.RESIDENTS_COLUMN].tolist() == [0.0, 0.0, 9.0]
    assert report["cells_limited"] == 1
    assert report["persons_limited"] == pytest.approx(0.5, abs=1e-9)


def two_cells(outside_b):
    return frame([(ARS_A, 16, 0, (2, 4, 2, 0, 0, 0)), (ARS_A, 19, outside_b, (1, 1, 0, 0, 0, 1))])


def test_household_sizes_need_exactly_the_private_residents():
    cells = two_cells(outside_b=13)  # 22 private residents, the sizes need 25

    result, report = ph.to_private_households(cells, size_cols=SIZE_COLS)

    assert persons_needed(result) == pytest.approx(22.0, abs=1e-6)
    np.testing.assert_allclose(result[SIZE_COLS].sum(axis=1), [8.0, 3.0], atol=1e-9)
    assert (result[SIZE_COLS].to_numpy()[cells[SIZE_COLS].to_numpy() == 0] == 0).all()
    share_before = cells["size_1"] / cells[SIZE_COLS].sum(axis=1)
    share_after = result["size_1"] / result[SIZE_COLS].sum(axis=1)
    assert (share_after > share_before).all()
    sizes = report["household_sizes"]
    assert (sizes["municipalities"], sizes["aligned"], sizes["not_aligned"]) == (1, 1, [])
    assert sizes["households"] == pytest.approx(11.0)
    assert sizes["households_not_aligned"] == 0.0
    assert sizes["households_moved"] == pytest.approx((result[SIZE_COLS] - cells[SIZE_COLS]).abs().to_numpy().sum() / 2)
    assert sizes["persons_needed_before"] == pytest.approx(25.0)
    assert sizes["persons_needed_after"] == pytest.approx(22.0)

    shuffled, _ = ph.to_private_households(cells.iloc[::-1], size_cols=SIZE_COLS)
    pd.testing.assert_frame_equal(shuffled.loc[result.index], result, atol=1e-9, rtol=0)

    table = ph.by_municipality(cells, result, size_cols=SIZE_COLS)
    assert table.to_dict("records") == [
        {
            "municipality_ars": ARS_A,
            "residents": 35.0,
            "residents_outside_households": pytest.approx(13.0),
            "private_residents": pytest.approx(22.0),
            "households": 11.0,
            "households_moved_to_another_size": pytest.approx(sizes["households_moved"]),
        }
    ]


def test_household_sizes_stay_when_they_already_fit():
    cells = two_cells(outside_b=10)  # 25 private residents

    result, _ = ph.to_private_households(cells, size_cols=SIZE_COLS)

    np.testing.assert_allclose(result[SIZE_COLS], cells[SIZE_COLS], atol=1e-9)


def test_municipality_without_solution_keeps_its_sizes_and_is_reported(caplog):
    cells = frame(
        [
            (ARS_B, 24, 10, (10, 0, 0, 0, 0, 0)),  # 14 private residents, one-person households only
            (ARS_A, 4, 1, (3, 0, 0, 0, 0, 0)),
            (ARS_A, 50, 0, (0, 0, 0, 0, 0, 0)),  # residents without households: not part of the total
            (ARS_C, 5, 0, (0, 0, 0, 0, 0, 0)),
        ]
    )

    with caplog.at_level(logging.INFO, logger=ph.__name__):
        result, report = ph.to_private_households(cells, size_cols=SIZE_COLS)

    pd.testing.assert_frame_equal(result[SIZE_COLS], cells[SIZE_COLS])
    sizes = report["household_sizes"]
    assert (sizes["municipalities"], sizes["aligned"], sizes["not_aligned"]) == (3, 2, [ARS_B])
    assert sizes["households_not_aligned"] == pytest.approx(10.0)
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert "76.9%" in warnings[0].getMessage()


def test_few_households_without_solution_are_no_warning(caplog):
    cells = frame([(ARS_A, 1001, 1, (1000, 0, 0, 0, 0, 0)), (ARS_B, 9, 0, (5, 0, 0, 0, 0, 0))])

    with caplog.at_level(logging.INFO, logger=ph.__name__):
        _, report = ph.to_private_households(cells, size_cols=SIZE_COLS)

    assert report["household_sizes"]["not_aligned"] == [ARS_B]
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert [r for r in caplog.records if r.levelno == logging.INFO]


@pytest.mark.parametrize("bad", [None, -1.0, np.nan, np.inf])
def test_invalid_outside_value_raises_with_count_and_labels(bad):
    cells = two_cells(outside_b=10)
    cells[ph.OUTSIDE_COLUMN] = pd.Series([bad, 10.0], index=cells.index, dtype=object).astype(float)

    with pytest.raises(ValueError, match=r"1 cell.*cell0"):
        ph.to_private_households(cells, size_cols=SIZE_COLS)


@pytest.mark.parametrize(
    "change, message",
    [
        (lambda c: c.drop(columns=ph.OUTSIDE_COLUMN), ph.OUTSIDE_COLUMN),
        (lambda c: c.assign(**{ph.OUTSIDE_COLUMN: 0.0}), "outside private households"),
        (lambda c: c.drop(columns="size_6"), "size_6"),
        (lambda c: c.assign(size_2=-1.0), "size_2"),
        (lambda c: c.assign(**{ph.MUNICIPALITY_COLUMN: None}), ph.MUNICIPALITY_COLUMN),
    ],
    ids=["no-outside-column", "nobody-outside", "five-size-columns", "negative-households", "no-municipality"],
)
def test_unusable_frame_raises(change, message):
    with pytest.raises(ValueError, match=message):
        ph.to_private_households(change(two_cells(outside_b=10)), size_cols=SIZE_COLS)
