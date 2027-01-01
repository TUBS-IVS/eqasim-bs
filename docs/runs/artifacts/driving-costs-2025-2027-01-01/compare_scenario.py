"""Compare the scenario files of two prepare stage directories by their (decompressed) content."""
import gzip, hashlib, json, sys
from pathlib import Path


def digest(path):
    h = hashlib.sha256()
    with (gzip.open if path.suffix == ".gz" else open)(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def stage(run):
    found = sorted(Path(run, "cache").glob("braunschweig.matsim.simulation.prepare__*.cache"))
    return max(found, key=lambda p: p.stat().st_mtime)


a, b = stage(sys.argv[1]), stage(sys.argv[2])
files = {r: {p.relative_to(r).as_posix(): p for p in r.rglob("*") if p.is_file()} for r in (a, b)}
print(a.name, b.name, "only first:", sorted(set(files[a]) - set(files[b])), "only second:", sorted(set(files[b]) - set(files[a])))
result = {n: digest(files[a][n]) == digest(files[b][n]) for n in sorted(set(files[a]) & set(files[b]))}
print("equal", sum(result.values()), "of", len(result))
print("different:", [n for n, same in result.items() if not same])
