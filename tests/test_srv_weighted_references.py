"""One respondent factor, distinct base weights and a sparse distance-band reversal."""
from argparse import ArgumentParser

import pandas as pd
import pytest

from braunschweig.calibration import srv_weight_options as options
from braunschweig.synthesis.outside_tour_modes.srv_table import ModeShareTable


def test_repeated_trips_keep_their_own_weight_and_person_key(monkeypatch, tmp_path):
    people = pd.DataFrame({"HHNR": [1, 2, 1], "PNR": [1, 1, 2],
                           "GEWICHT_P_ZENSUS": [100., 30., 10.]})
    trips = pd.DataFrame({"HHNR": [2, 1, 2, 1], "PNR": [1, 2, 1, 1],
                         "GEWICHT_W_ZENSUS": [10., 2., 4., 7.]}, index=[5, 1, 7, 9])
    parser = ArgumentParser()
    options.add_arguments(parser)
    plain = parser.parse_args(["--plain-weight"])
    assert options.reweight(trips, tmp_path, plain, "GEWICHT_W_ZENSUS") is trips
    assert options.reweight(people, tmp_path, plain) is people
    assert options.provenance(plain) == []
    monkeypatch.setattr(options.S, "read_srv_persons", lambda raw: people)
    monkeypatch.setattr(options.S, "school_weight_factor", lambda persons, factors: pd.Series([.5, 2., 1.]))
    args = parser.parse_args([])
    result = options.reweight(trips, tmp_path, args, "GEWICHT_W_ZENSUS")
    assert result.index.equals(trips.index)
    assert result.GEWICHT_W_ZENSUS.tolist() == [20., 2., 8., 3.5]
    assert options.reweight(people, tmp_path, args).GEWICHT_P_ZENSUS.tolist() == [50., 60., 10.]
    assert trips.GEWICHT_W_ZENSUS.tolist() == [10., 2., 4., 7.]
    with pytest.raises(ValueError, match="missing"):
        options.reweight(trips.assign(HHNR=99), tmp_path, args, "GEWICHT_W_ZENSUS")


def test_active_modes_do_not_reappear_only_in_a_more_distant_band():
    table = ModeShareTable({"other": [
        (0., 5., "0_5", {"walk": .4, "bicycle": .2, "pt": .4}),
        (5., 10., "5_10", {"walk": .009, "bicycle": .01, "pt": .981}),
        (10., 20., "10_20", {"walk": .012, "bicycle": .02, "pt": .968}),
    ]})
    decision = table.contiguous_active_modes(.01)
    assert table.cell("other", 11.)[1]["walk"] == .012
    assert decision.plausible_modes(decision.cell("other", 11.)[1], .01) == ("bicycle", "pt")
    assert decision.cell("other", 1.) == table.cell("other", 1.)
    assert decision.top_cell("other") == decision.cell("other", 11.)
