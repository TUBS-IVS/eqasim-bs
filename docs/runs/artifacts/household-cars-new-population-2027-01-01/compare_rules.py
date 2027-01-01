"""Run one version of the stage for tours with fixed modes again on the stored inputs of a run (read only).

    python compare_rules.py CODE_FOLDER RUN_FOLDER WORK_FOLDER

Prints the report block on the household cars and how the result differs from the one that the run has stored. With the code
of the run there must be no difference, which shows that the repetition is exact.
"""
import json
import logging
import os
import pickle
import sys
from pathlib import Path

code, run, work = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve()
sys.path.insert(0, str(code))
os.chdir(run / "eqasim-bs")  # the settings name the input data relative to this folder
from synpp.pipeline import ConfigurationContext  # noqa: E402

from braunschweig.config_compose import compose  # noqa: E402
from braunschweig.synthesis.outside_tour_modes import config_keys as keys  # noqa: E402
from braunschweig.synthesis.outside_tour_modes import stage  # noqa: E402

settings = compose(str(code / "configs" / "base_bs.yml"), str(run / "run.yml"))
declared = ConfigurationContext(dict(settings["config"]))
stage.configure(declared)
cache = run / "cache"
work.mkdir(parents=True, exist_ok=True)


def entry(name):
    """The newest stored result of a stage, its name resolved through the aliases."""
    while name in settings.get("aliases", {}):
        name = settings["aliases"][name]
    return max(cache.glob(f"{name}__*.p"), key=lambda path: path.stat().st_mtime)


class Context:
    def __init__(self):
        self.loaded = {}

    def config(self, key):
        return declared.required_config[key] if key in declared.required_config else settings["config"][key]

    def stage(self, name):
        if name not in self.loaded:
            self.loaded[name] = pickle.loads(entry(name).read_bytes())
        return self.loaded[name]

    def path(self, name=None):
        return str(work if name is None else entry(name).with_suffix(".cache"))


logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s", filename=work / "stage.log", filemode="w")
context = Context()
ends = {}
rules = stage._household_cars.limit_fixed_drivers


def keep_the_ends(trips, tour_ids, outside, persons, endpoints, *others, **named):
    """The rules, unchanged; remembers which trips start and end at the same place."""
    same = endpoints["ox"].eq(endpoints["dx"]).to_numpy() & endpoints["oy"].eq(endpoints["dy"]).to_numpy()
    ends["same_place"] = {key: bool(value) for key, value in zip(zip(trips["person_id"], trips["trip_index"]), same)}
    return rules(trips, tour_ids, outside, persons, endpoints, *others, **named)


stage._household_cars.limit_fixed_drivers = keep_the_ends
result = stage.execute(context)
stored_path = entry("braunschweig.synthesis.outside_tour_modes.stage")
stored = pickle.loads(stored_path.read_bytes())
report = json.loads((work / keys.REPORT_FILE_NAME).read_text())
before = json.loads((stored_path.with_suffix(".cache") / keys.REPORT_FILE_NAME).read_text())
print("household cars, this code:", json.dumps(report["household_cars"]))
print("household cars, the run:  ", json.dumps(before["household_cars"]))
assert result.index.equals(stored.index) and list(result.columns) == list(stored.columns)
differs = result["mode"].ne(stored["mode"])
print(f"trips {len(result)}, other mode than in the run {int(differs.sum())} on the days of {result.loc[differs, 'person_id'].nunique()} "
      f"persons; all other columns equal: {result.drop(columns='mode').equals(stored.drop(columns='mode'))}")
if differs.any():
    changed = result.loc[differs]
    same = sum(ends["same_place"][key] for key in zip(changed["person_id"], changed["trip_index"]))
    print(f"of these trips {same} start and end at the same place")
    print(changed.assign(stored=stored["mode"]).groupby(["stored", "mode"]).size().to_string())
