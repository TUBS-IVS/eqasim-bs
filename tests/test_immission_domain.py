"""Domain and grids of the immission stages (#760): the frame every GRAL input is written in."""
import numpy as np
import pytest

from braunschweig.immission import domain as D


def test_default_domain_holds_the_traffic_station_away_from_the_border():
    domain = D.Domain(*D.DEFAULT_DOMAIN)
    assert domain.in_evaluation_area(605127.0, 5791823.0)
    assert domain.shape(4.0) == (750, 750)


def test_cell_indices_follow_south_west_origin():
    domain = D.Domain(0.0, 0.0, 40.0, 20.0, flow_cell=10.0, concentration_cell=10.0, evaluation_buffer=0.0)
    row, column, inside = domain.cell_indices([0.0, 39.9, 40.0, np.nan], [0.0, 10.0, 5.0, 5.0], 10.0)
    assert row[:2].tolist() == [0, 1] and column[:2].tolist() == [0, 3]
    assert inside.tolist() == [True, True, False, False]
    x, y = domain.cell_centres(10.0)
    assert x.tolist() == [5.0, 15.0, 25.0, 35.0] and y.tolist() == [5.0, 15.0]


@pytest.mark.parametrize("arguments, message", [
    ((0.0, 0.0, 41.0, 20.0, 10.0, 10.0, 0.0), "no multiple"),
    ((40.0, 0.0, 0.0, 20.0, 10.0, 10.0, 0.0), "west, south, east, north"),
    ((0.0, 0.0, 40.0, 20.0, 10.0, 10.0, 10.0), "no area to evaluate"),
    ((0.0, 0.0, 40.0, float("nan"), 10.0, 10.0, 0.0), "finite"),
])
def test_an_unusable_domain_is_refused(arguments, message):
    with pytest.raises(ValueError, match=message):
        D.Domain(*arguments)
