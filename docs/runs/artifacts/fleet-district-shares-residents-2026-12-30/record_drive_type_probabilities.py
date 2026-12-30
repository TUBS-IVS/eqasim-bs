"""Record the drive type probabilities of every car of one replay arm (check 5 of the run manifest of issue #913).

    python record_drive_type_probabilities.py replay_district_shares.py arm --arm a
        --code-dir <worktree> --cache <cache> --output <new folder>

Runs the arm exactly as ``replay_district_shares.py`` does, with one addition: the pure helper
``fleet_sampling_de._effective_expected``, which ``sample_fleet`` calls once per draw with the shares of every car
before the rake and the factors of its district, is wrapped so that these inputs are written to
``<output>.pmf/draw_<k>.npz`` before the helper runs unchanged. Nothing of the draw is touched: no random number, no
probability and no result changes, and the vehicles of the arm equal those of the same arm without the recording.
Written per draw: ``p`` (cars x drive types: the probabilities the drive type was drawn from, rows sum to 1), ``kreis``
(home district of every car), ``drawn`` (the drive type drawn) and ``drive_types`` (the column names of ``p``).
"""
import runpy
import sys
from pathlib import Path

import numpy as np

script = sys.argv[1]
arguments = sys.argv[2:]
code_dir = Path(arguments[arguments.index("--code-dir") + 1]).resolve()
output = Path(arguments[arguments.index("--output") + 1])
dump = output.with_name(output.name + ".pmf")
dump.mkdir(parents=True, exist_ok=False)

sys.path.insert(0, str(code_dir))
from braunschweig.synthesis.vehicles import fleet_sampling_de as sampling  # noqa: E402

if code_dir not in Path(sampling.__file__).resolve().parents:
    raise RuntimeError(f"fleet_sampling_de was imported from {sampling.__file__}, not from {code_dir}")

original = sampling._effective_expected
calls = []


def recording(*args, **kwargs):
    if args:
        raise RuntimeError("_effective_expected was expected to be called with keywords only")
    probabilities = np.asarray(kwargs["car_pmfs"], dtype=float) * np.asarray(kwargs["kreis_factors"], dtype=float)
    probabilities /= probabilities.sum(axis=1, keepdims=True)
    np.savez_compressed(dump / f"draw_{len(calls)}.npz", p=probabilities, kreis=np.asarray(kwargs["car_kreis"], dtype=str),
                        drawn=np.asarray(kwargs["drawn_powertrains"], dtype=str),
                        drive_types=np.asarray(kwargs["powertrains"], dtype=str))
    calls.append(len(probabilities))
    print(f"[diag] draw {len(calls) - 1}: {len(probabilities)} cars recorded", flush=True)
    return original(**kwargs)


sampling._effective_expected = recording
sys.argv = [script, *arguments]
runpy.run_path(script, run_name="__main__")
print(f"[diag] recorded draws: {calls}", flush=True)
