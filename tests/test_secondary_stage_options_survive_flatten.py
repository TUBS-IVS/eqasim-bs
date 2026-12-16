"""Every option the secondary-location stages declare stays readable at execute time (issue #748).

synpp's ``flatten()`` recurses into dict-valued options and emits one leaf per nested key, so an
EMPTY dict (as a default or as the config value) leaves no leaf: the option vanishes from the
stage's ``required_config`` and ``ExecuteContext.config(option)`` raises "Config option ... is not
requested" on every real run (the same pitfall ``tests/test_gravity_slope_config.py`` documents for
``gravity_slope_by_regiostar7``). The stages' own ``configure`` runs here in synpp's real
``ConfigurationContext`` on the production configuration (``configs/base_bs.yml`` with the
100 % overlay), with and without the keys of this branch.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from synpp.pipeline import ConfigurationContext, flatten, has_config_value

from braunschweig.config_compose import deep_merge

REPO = Path(__file__).resolve().parents[1]

#: Options this branch added; each must also work when a config omits it (code default).
BRANCH_OPTIONS = ("secondary_scorer_weights_by_potential", "secondary_visit_weight",
                  "secondary_escort_education_source")


def _production_config() -> dict:
    with open(REPO / "configs" / "base_bs.yml", encoding="utf-8") as fh:
        base = yaml.safe_load(fh)
    with open(REPO / "configs" / "overlays" / "test_100pct.yml", encoding="utf-8") as fh:
        overlay = yaml.safe_load(fh)
    merged, _changes = deep_merge(base, overlay)
    return merged["config"]


def _stage_modules():
    from braunschweig.synthesis.locations import dwelling_slots, secondary_candidates, secondary_chainsolvers
    return {"secondary_chainsolvers": secondary_chainsolvers, "secondary_candidates": secondary_candidates,
            "dwelling_slots": dwelling_slots}


@pytest.mark.parametrize("omit", [False, True], ids=["as configured", "branch keys omitted"])
@pytest.mark.parametrize("stage", ["secondary_chainsolvers", "secondary_candidates", "dwelling_slots"])
def test_every_declared_option_survives_flatten(stage, omit):
    config = _production_config()
    if omit:
        config = {k: v for k, v in config.items() if k not in BRANCH_OPTIONS}
    context = ConfigurationContext(config)
    _stage_modules()[stage].configure(context)
    flattened = flatten(context.required_config)
    lost = sorted(option for option in context.required_config if not has_config_value(option, flattened))
    assert not lost, "options dropped by synpp's flatten (empty dict?): %s" % lost


def test_weights_by_potential_default_is_none_not_an_empty_dict():
    context = ConfigurationContext({k: v for k, v in _production_config().items()
                                    if k != "secondary_scorer_weights_by_potential"})
    _stage_modules()["secondary_chainsolvers"].configure(context)
    assert context.required_config["secondary_scorer_weights_by_potential"] is None


@pytest.mark.parametrize("setting", ["production", "omitted", "linear"])
def test_secondary_size_term_reaches_the_solver(setting):
    """A stale config or stage default must not restore the raw size advantage."""
    import numpy as np

    from braunschweig.synthesis.locations import secondary_chainsolvers as sc
    from scripts.calibrate_secondary_scorer import ConfigView

    config = _production_config()
    key = "secondary_scorer_attr_transform"
    if setting == "omitted":
        config.pop(key)
    elif setting == "linear":
        config[key] = "linear"
    context = ConfigurationContext(config)
    sc.configure(context)
    spec = sc._build_scorer_spec(
        ConfigView(context.required_config), context.required_config["secondary_building_potentials"])
    spec.pop("_cs_parameters")
    scores = sc.build_scorer(**spec).score(potentials=[1., 1000.], dist_deviations=[0., 10.])
    if setting == "linear":
        assert scores.tobytes() == np.array([1., 990.]).tobytes()
    else:
        np.testing.assert_allclose(scores, [0., np.log(1000.) - 10.])
