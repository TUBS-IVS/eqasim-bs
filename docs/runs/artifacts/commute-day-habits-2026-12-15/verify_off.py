"""On the trusted host run the current flag-off stages against the frozen resident cache."""
import hashlib
import json
import sys
import tempfile
from pathlib import Path

import pandas as pd

from braunschweig.analysis.synthesis import home_office_archive as arc
from braunschweig.synthesis.commute_day import state_stage, trips_day_stage

root = Path(sys.argv[1]).resolve()
cache = root / "cache"
meta = json.loads((cache / "pipeline.json").read_text())
state_name = arc.COMMUTE + "state_stage"
day_name = arc.COMMUTE + "trips_day_stage"
aliases = {
    "synthesis.population.trips": "braunschweig.popsim.trips_stage",
    "synthesis.population.enriched": "braunschweig.popsim.enriched_adapter",
    "synthesis.population.spatial.primary.locations": "braunschweig.synthesis.shift_days.workplace_exchange_stage",
    "synthesis.population.spatial.home.locations": "braunschweig.synthesis.locations.home_cell",
}


def key(name):
    return arc.resolve_stage_hash(meta, name, None)


def load(name):
    return arc._load_stage(cache, key(name), meta)


class FrozenContext:
    def __init__(self, path, stage, decision=None):
        self.path = lambda: path
        self.decision = decision
        self.params = meta[key(stage)]
        self.info = {}

    def stage(self, name):
        name = aliases.get(name, name)
        assert key(name) in self.params["dependencies"], name
        if name == state_name:
            return self.decision
        return load(name)

    def config(self, name):
        if name == "commute_day_home_habits_enabled":
            return False
        value = self.params["config"][name]
        if name in ("data_path", state_stage.MID_DIR):
            return str(root / "eqasim-bs" / value)
        return value

    def set_info(self, name, value):
        self.info[name] = value


def digest(frame):
    sha = hashlib.sha256()
    for start in range(0, len(frame), 100000):
        sha.update(frame.iloc[start:start+100000].to_csv(index=False, header=start == 0).encode())
    return sha.hexdigest()


with tempfile.TemporaryDirectory() as path:
    output = state_stage.execute(FrozenContext(path, state_name))
    expected = load(state_name)
    pd.testing.assert_frame_equal(output["states"], expected["states"], check_exact=True)
    ledger = "home_office_by_distance.csv"
    assert (Path(path) / ledger).read_bytes() == (cache / (key(state_name) + ".cache") / ledger).read_bytes()
    print("OFF decision table", len(output["states"]), "identical and exact ledger bytes", flush=True)
    del expected
    day = trips_day_stage.execute(FrozenContext(path, day_name, output))
    previous = load(day_name)
    pd.testing.assert_frame_equal(day, previous, check_exact=True)
    assert digest(day) == digest(previous)
    print("OFF day table", len(day), "identical including canonical CSV bytes", flush=True)
