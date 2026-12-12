"""Cache lookup of the cache-reading analysis CLIs (braunschweig.analysis.synpp_cache).

The analysis-suite tests cover the gate (requested name, alias, ambiguous cache); this file covers what
they cannot: a real unpickle through an alias given by a run's own config, and the newest-of-several rule
with its warning.
"""
import logging
import os
import pickle

import pytest

from braunschweig.analysis import synpp_cache as SC


def test_loads_through_the_alias_of_the_given_config_and_warns_on_several_hashes(tmp_path, caplog):
    config = tmp_path / "run.yml"
    config.write_text("aliases:\n  requested.stage: implementing.stage\n", encoding="utf-8")
    cache = tmp_path / "cache"; cache.mkdir()
    old, new = cache / "implementing.stage__aaa.p", cache / "implementing.stage__bbb.p"
    old.write_bytes(pickle.dumps({"run": "old"}))
    new.write_bytes(pickle.dumps({"run": "new"}))
    os.utime(old, (1_000_000, 1_000_000))
    os.utime(new, (2_000_000, 2_000_000))
    with caplog.at_level(logging.WARNING, logger=SC.LOGGER.name):
        assert SC.load_cached_stage(cache, "requested.stage", config_path=config) == {"run": "new"}
    assert "2 cached pickles of 'implementing.stage'" in caplog.text
    # Without the run's config the default (production) aliases do not know the name: a loud error.
    with pytest.raises(RuntimeError, match="no cached pickle for 'requested.stage'"):
        SC.load_cached_stage(cache, "requested.stage")
