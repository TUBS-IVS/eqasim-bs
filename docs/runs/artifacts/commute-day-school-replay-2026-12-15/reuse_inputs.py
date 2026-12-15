"""Reuse only independently verified upstream artifacts in the isolated resident replay."""
import json
import shutil
import sys
from functools import lru_cache
from pathlib import Path

from braunschweig.synpp_fork.output_hash import hash_stage_output
from matsim.runtime.eqasim import _OUTPUT_HASH_EXCLUDE as MAVEN_STATUS

prior, school, replay = (Path(arg).resolve() for arg in sys.argv[1:])
src, dst = prior / "cache", replay / "cache"
if src == dst or dst == school / "cache" or not (replay / "run.json").is_file():
    raise ValueError("Expected a new isolated replay")
base = json.loads((src / "pipeline.json").read_text())
selected = json.loads((dst / "pipeline.json").read_text())
school_cache = json.loads((school / "cache/pipeline.json").read_text())
if selected != school_cache:
    raise ValueError("Start with a physical copy of the #709 treatment cache")
for key, item in selected.items():
    if hash_stage_output(str(dst), key) != item["output_hash"]:
        raise ValueError(f"Unverified population input {key}")
pop, = [k for k in selected if k.startswith("braunschweig.popsim.stage__")]
if selected[pop]["output_hash"]["pickle"] != "e42c434eb69827d7a66247b8626eb31cf86bb7f90f5cd39462bcfb9bbb57b361":
    raise ValueError("Not the #709 treatment population")

# Never import another population, donor cache, or any of their descendants.
seen = set()


@lru_cache(None)
def depends_on_population(key):
    seen.add(key)
    dependencies = [depends_on_population(parent) for parent in base[key]["dependencies"]]
    return key.startswith(("braunschweig.popsim.stage__", "braunschweig.popsim.completed_donor__")) or any(dependencies)


target, = [k for k in base if k.startswith("braunschweig.synthesis.portal_trips.trips_final__")]
depends_on_population(target)
n = 0
for key in sorted(seen):
    if depends_on_population(key):
        continue
    if key in selected:
        if selected[key]["output_hash"] != base[key]["output_hash"]:
            raise ValueError(f"Overlapping inputs disagree at {key}")
        continue
    if Path(key).name != key or not (src / (key + ".p")).is_file():
        raise ValueError(key)
    for suffix in (".p", ".cache"):
        path = src / (key + suffix)
        out = dst / path.name
        if path.is_symlink() or out.is_symlink():
            raise ValueError(path.name)
        if path.is_dir() and not out.exists():
            shutil.copytree(path, out, symlinks=True)
        elif path.is_file() and not out.exists():
            shutil.copy2(path, out)
    excluded = MAVEN_STATUS if key.startswith("matsim.runtime.eqasim__") else ()
    if hash_stage_output(str(dst), key, excluded) != base[key]["output_hash"]:
        raise ValueError(f"Copied artifact does not match {key}")
    selected[key] = base[key]
    n += 1
work = Path("eqasim-data/popsim_work_allfeat_opt")
mapping = school / "eqasim-bs" / work / "pseudonym_map.csv"
where = replay / "eqasim-bs" / work
where.mkdir(exist_ok=True)
if not (where / mapping.name).exists():
    shutil.copy2(mapping, where)
if (where / mapping.name).read_bytes() != mapping.read_bytes():
    raise ValueError("Incorrect population map")
tmp = dst / "pipeline.json.new"
tmp.write_text(json.dumps(selected))
tmp.replace(dst / "pipeline.json")
print(f"Verified {n} additional independent inputs. Run the normal staleness gate before launch.")
