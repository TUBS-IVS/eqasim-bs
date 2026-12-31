"""Donor-to-cell fit measures of a finished PopulationSim run (issue #927)."""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from braunschweig.analysis.popsim_batch_diagnostics import donor_fit as df_mod
from braunschweig.popsim import control_spec
from braunschweig.synthesis.locations.cell_building_signals import BUILDING_COUNT_COLS


def _seed_households(haustyp):
    return pd.DataFrame({"H_ID": [1, 2, 3], "haustyp": haustyp})


def _seed_persons(bildung2, ages, extra=None):
    frame = pd.DataFrame({"H_ID": [1.0, 2.0, 3.0], "HP_ALTER": ages, "bildung2": bildung2})
    return frame if extra is None else frame.assign(**extra)


def _households(ids, kreise):
    return pd.DataFrame({"H_ID": ids, "KREIS": kreise})


def test_copies_surroundings_and_proxy_members_per_scope():
    # Donor 1 is copied three times (all in Braunschweig, one of them into an apartment cell), donor 2 once.
    households = _households([1, 1, 1, 2], [3101, 3101, 3101, 3158])
    one_two = pd.Series([True, True, False, False])
    seed_households = _seed_households([1, 3, 1])
    # Donor 1 has a proxy member of 15; the code 206 of donor 2 belongs to a child and does not count.
    seed_persons = _seed_persons([206, 206, 1], [15, 14, 40])

    out = df_mod.donor_fit(households, seed_households, seed_persons, one_two).set_index("scope")

    assert list(out.index) == ["region", "03101", "03158"]
    region = out.loc["region"]
    assert (region["households"], region["distinct_donors"]) == (4, 2)
    assert region["effective_donors"] == pytest.approx(1.6)
    assert region["share_from_donors_above_20_copies"] == 0.0
    assert region["share_other_surroundings"] == pytest.approx(0.25)
    assert region["share_with_proxy_member"] == pytest.approx(0.75)
    assert out.loc["03101", "share_other_surroundings"] == pytest.approx(1 / 3)
    assert out.loc["03158", "share_with_proxy_member"] == 0.0

    # A seed with the vocational degree resolution keeps the reported codes in bildung2_raw.
    resolved = _seed_persons([1, 5, 1], [15, 14, 40], extra={"bildung2_raw": [206, 206, 1]})
    pd.testing.assert_frame_equal(
        df_mod.donor_fit(households, seed_households, resolved, one_two).set_index("scope"), out)


def test_only_donors_above_twenty_copies_count():
    households = _households([1] * 21 + [2] * 20, [3101] * 41)
    out = df_mod.donor_fit(households, _seed_households([1, 1, 1]), _seed_persons([206, 1, 1], [40, 40, 40]),
                           pd.Series([True] * 41))
    assert out.set_index("scope").loc["region", "share_from_donors_above_20_copies"] == pytest.approx(21 / 41)


@pytest.mark.parametrize("ids, haustyp, bildung2, match", [
    ([9], [1, 1, 1], [206, 1, 1], "not in the seed"),
    ([1], [1, 1, 1], [1, 1, 1], "206"),
    ([1], [95, 1, 1], [206, 1, 1], "haustyp"),
])
def test_unusable_input_raises(ids, haustyp, bildung2, match):
    with pytest.raises(ValueError, match=match):
        df_mod.donor_fit(_households(ids, [3101]), _seed_households(haustyp),
                         _seed_persons(bildung2, [40, 40, 40]), pd.Series([True]))


def test_command_line_reads_stage_output_batches_and_cells(tmp_path):
    """Two households of donor 1, one in a house cell and one in an apartment cell: half are in other surroundings."""
    cell_ids = ["CRS3035RES100mN2689200E4331000", "CRS3035RES100mN2699200E4341000"]
    cells = pd.DataFrame({
        "GITTER_ID_100m": cell_ids,
        "RegionalSchlüssel_ARS": ["031010000000"] * 2,
        control_spec.HH_TOTAL_CENSUS_COLUMN.replace("_100m_Gitter", "_100m-Gitter"): [5.0, 5.0],
    })
    for kind, columns in BUILDING_COUNT_COLS.items():
        for column in columns:
            cells[column.replace("_100m_Gitter", "_100m-Gitter")] = [1.0 if kind == "efh_zfh" else 0.0,
                                                                    1.0 if kind == "mfh" else 0.0]
    cells.to_parquet(tmp_path / "cells.parquet")
    # Stage output: one row per person; household "a" has two persons and counts once.
    pd.DataFrame({"household_id": ["a", "a", "b"], "H_ID": [1, 1, 1], "KREIS": [3101] * 3,
                  "ZENSUS100m": [cell_ids[0], cell_ids[0], cell_ids[1]]}).to_pickle(tmp_path / "stage.p")
    for batch in ("batch_000", "batch_001"):
        data = tmp_path / "work" / batch / "data"
        data.mkdir(parents=True)
        _seed_households([1, 2, 1]).to_csv(data / "seed_households.csv", index=False)
        _seed_persons([206, 1, 1], [40, 40, 40]).to_csv(data / "seed_persons.csv", index=False)

    assert df_mod.main(["--stage-output", str(tmp_path / "stage.p"), "--batches", str(tmp_path / "work"),
                        "--cells-100m", str(tmp_path / "cells.parquet"), "--out", str(tmp_path / "out" / "fit.csv")]) == 0

    region = pd.read_csv(tmp_path / "out" / "fit.csv").set_index("scope").loc["region"]
    assert region["households"] == 2
    assert np.isclose(region["share_other_surroundings"], 0.5)
    assert np.isclose(region["share_with_proxy_member"], 1.0)
