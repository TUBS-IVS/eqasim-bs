"""The configured population method selects its production synpp stage."""

import pytest

from braunschweig.population import selector
from braunschweig.population.methods import POPSIM_MID, POPSIM_OPEN, SIMPLE_IPF_OPEN


@pytest.mark.parametrize("method, expected", [
    (SIMPLE_IPF_OPEN, "braunschweig.ipf.attributed"),
    (POPSIM_OPEN, "braunschweig.popsim.stage"),
    (POPSIM_MID, "braunschweig.popsim.stage"),
])
def test_method_resolves_to_its_producer(method, expected):
    assert selector.resolve_population_producer(method) == expected


def test_selector_rejects_unknown_method():
    with pytest.raises(ValueError):
        selector.resolve_population_producer("nonsense")


def test_selector_constants_are_defined():
    assert selector.POPSIM_OPEN_PRODUCER == "braunschweig.popsim.stage"
