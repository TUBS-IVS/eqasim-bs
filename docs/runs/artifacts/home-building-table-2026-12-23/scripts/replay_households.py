"""replay.py with the households of another PopulationSim run instead of the archived roster. Everything else is unchanged.

usage: as replay.py, plus --households FILE (output of braunschweig.popsim.stage, one row per person)
Needed since the dwellings by type changed: the archived households want the types of the former dwellings table.
"""
import sys
from pathlib import Path

import pandas as pd

import replay

i = sys.argv.index("--households")
households = Path(sys.argv[i + 1])
del sys.argv[i:i + 2]
archived_paths = replay.input_paths
replay.input_paths = lambda archive: {**archived_paths(archive), "synthesis.population.sampled": households}
replay.EXPECTED_HOUSEHOLDS = pd.read_pickle(households).household_id.nunique()
print(f"[replay_households] {households}: {replay.EXPECTED_HOUSEHOLDS} households", flush=True)
replay.main()
