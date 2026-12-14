"""Exercise the seed declaration and its effect on the MiD expansion."""

from types import SimpleNamespace

from braunschweig.popsim import stage
from braunschweig.popsim.sources.mid import MidSource
from tests.test_popsim_assembly import _merged, _mid_households, _mid_persons


def test_stage_declares_random_seed_and_threads_rng():
    declared = {}

    def record(key, default=None, **kwargs):
        return declared.setdefault(key, default)

    stage.configure(SimpleNamespace(config=record, stage=lambda *args, **kwargs: None))
    assert "random_seed" in declared  # synpp must invalidate cached persons on a seed change.

    def expand(seed):
        settings = {"random_seed": seed, stage.KEY_INCOME_KC: False, stage.KEY_INCOME_TILT: False}
        context = SimpleNamespace(config=settings.__getitem__, set_info=lambda key, value: None)
        _, rng, _, _ = stage._create_seeded_rngs(context)
        # One observed man and one observed woman form the pool. Expand the
        # second household twice so we see two draws for its missing value.
        donors = _mid_persons().assign(HP_SEX=[1, 2, 9])
        households = _merged().iloc[[0, 1, 1]].reset_index(drop=True)
        persons, *_ = stage._expand_donor_households_to_persons(
            context, households, _mid_households(), donors, rng, MidSource(), "mid", None, False)
        return persons["sex"].tolist()

    # Fixed draws from the historical +74511 stream. Known values stay intact.
    assert expand(1234) == ["male", "female", "male", "male"]
    assert expand(1235) == ["male", "female", "male", "female"]
