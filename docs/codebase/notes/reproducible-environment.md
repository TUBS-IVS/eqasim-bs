# Reproducible runtime environments

The Linux runtime is a captured, audited production-server snapshot with one later
security patch (Brotli, below), not a new solver result. `environments/server-linux-64.lock` lists the 310 installed
conda artifacts as exact URLs, MD5 checksums, SHA-256 checksums, versions, and
builds. `environments/requirements-server-linux-64.txt` records the
effective pip installations (the file owns the list) and their exact PyPI artifact URLs and SHA-256
hashes. It is the canonical environment for WSL2 and the Linux production
server.

The captured server ran Python 3.10.10 on `linux-64`. The committed export
deliberately omits its machine paths, package file lists, and other local
metadata. Its source was a read-only production environment snapshot collected
on 2026-09-15.

On 2026-12-30 only the Brotli packages were changed, for the security hole CVE-2026-111497 (an out-of-bounds write in the
Brotli decoder). The libraries that pyarrow links are conda packages (`libbrotli*`, `brotli`, `brotli-bin`, now 1.1.1).
The Python packages `brotli` and `brotlicffi`, used by urllib3 and py7zr, carry a decoder of their own; conda-forge has
no patched Python 3.10 build of them, so they left the conda list and come from PyPI in the pip layer. The new lists
were taken from an environment built next to the production one on the same server: every other package is
unchanged, the environment check of `isolated_run.py gate` matches 310 of 310 conda and 16 of 16 pip entries, and Parquet
files written with it (Brotli, Snappy, gzip, Zstandard) are byte-identical to those of the old environment. On
Windows, conda still installs its two Python packages, because urllib3 and py7zr require them, and pip replaces them.
The production environment itself was not changed: on 2026-12-30 it still had Brotli 1.1.0 and matched the old lists.
An environment built before this change fails the gate for commits after it, and the other way round: build a fresh one
under another name (`EQASIM_CONDA_ENV`), or change the Brotli packages of an existing one, once no run needs the old lists.

## Install the Linux server snapshot

Install conda artifacts first, then reproduce the server's effective pip layer:

```bash
micromamba create --prefix /path/to/eqasim-server --file environments/server-linux-64.lock
/path/to/eqasim-server/bin/python -m pip install --no-deps -r environments/requirements-server-linux-64.txt
```

The `--no-deps` flag is required: the conda lock already provides the complete
base graph and the requirements file captures only packages that the production
server installed through pip. For an offline WSL host, prefetch or mirror the
artifact URLs in the two files. The `chainsolvers` entry is the exact VCS commit
`f3301926c5f6980489d4f5691035f6d09b58bb7b`; stage that checkout or an equivalent
archive before the pip step.

The pip layer intentionally overrides some conda-installed packages. In
particular, the server has conda `pytest=7.2.2` but its effective runtime is pip
`pytest=9.1.1`, pulled in with the pinned `chainsolvers` installation. This is
documented and replayed rather than hidden. The full captured pip layer is
listed in `environments/requirements-server-linux-64.txt`.

## Match configuration as well as packages

Keep a dated, byte-checked copy of the server's `configs/base_bs.yml` for local
reproduction. Record its server commit and SHA-256; the current repository base
can evolve independently. Apply a committed scope overlay with
`braunschweig.config_compose.compose`, then a local resource override with
`deep_merge`. Persist that resolved YAML and pass the single file to
`scripts/run_synpp.py`; its CLI accepts one config or base plus one overlay,
not three config arguments. Only reduce worker counts and Java memory for local
capacity; preserve model flags, calibration values, seeds and input definitions.
An environment mirror alone does not provision input data, the PopulationSim
environment or the Java build tools.

The Linux shell wrappers require JDK 25. Bootstrap installs the captured Linux
snapshot for a new environment and preserves an existing one; it never re-solves the server from the Windows source
file. A run whose commit carries a changed Linux snapshot is stopped by the
environment check of `scripts/isolated_run.py gate`
([isolated-server-runs.md](isolated-server-runs.md)), which requires an explicit
environment refresh.

If initial pip installation is interrupted after conda creation, fix the artifact
access problem and explicitly run `bash scripts/bootstrap_server.sh --repair-pip`.
This replays the captured pip layer with `--no-deps` and then runs `pip check`;
it never deletes the environment. A normal rerun still preserves an existing
environment without reinstalling its packages.

## Windows development and CI

`environment.yml` remains the editable portable source for Windows. Its
`pytest=9.1.1` pin matches the production server's effective version.
`environments/conda-lock.yml` and `environments/conda-win-64.lock` are the
Windows-only conda-lock 4.0.2 resolution; install the unified lock with:

```powershell
conda-lock install --conda (Get-Command micromamba).Source --name eqasim environments/conda-lock.yml
```

The explicit Windows file is for auditing and cache seeding. Use the unified
lock for installation so its pip section is also applied.

## Refresh policy

Do not regenerate the Linux snapshot from `environment.yml`: it represents a
known production runtime. Refresh it only from a new read-only server snapshot,
then record both the conda artifacts and the effective pip metadata again. Take the
snapshot only from an environment that has the patched Brotli packages (at least the versions
pinned in `environment.yml`); a snapshot of an older one would bring the
vulnerable versions back, and no test would notice. The one exception to a snapshot of
production is a security patch: build the environment from the current lists on the server, change only the
affected packages, prove that nothing else moved, and take the lists from it.

Regenerate the Windows lock after changing `environment.yml` with the recorded
tool version, and never edit either lock file by hand: Windows CI and the README
install the unified `conda-lock.yml`, so an entry added only to the explicit
`conda-win-64.lock` never reaches an installed environment.

```bash
MAPPING=https://raw.githubusercontent.com/conda-forge/conda-forge-bot-data/ec11ab5bb86d198e26b745af80c110b38bec3783/mappings/pypi/grayskull_pypi_mapping.json
uvx --from conda-lock==4.0.2 conda-lock lock --micromamba --pypi_to_conda_lookup_file "$MAPPING" --file environment.yml --platform win-64 --kind lock --lockfile environments/conda-lock.yml --update <changed package> ...
uvx --from conda-lock==4.0.2 conda-lock render --platform win-64 --kind explicit --filename-template 'environments/conda-{platform}.lock' environments/conda-lock.yml
```

- `--pypi_to_conda_lookup_file` is required with conda-lock 4.0.2: its built-in
  PyPI-to-conda name mapping URL (`regro/cf-graph-countyfair`) returns 404 since
  the file moved to `conda-forge/conda-forge-bot-data`. The URL above is pinned
  to a commit so a re-lock is repeatable.
- `--update` with the changed packages keeps the other direct pins, but the
  conda solver still re-resolves transitive libraries (openssl, glib, the VC
  runtime, ...), up or down. Review the diff of `conda-win-64.lock` and prove the lock
  with a fresh `conda-lock install` before committing it.
- conda-lock 4.0.2 fails with micromamba 2.10 (`TypeError: string indices must be integers`), which prints its package
  list in a new format. Pass an older one with `--conda <path to micromamba>`; 2.3.3 works (2026-12-30).
- Pin a new pip package's own wheel dependencies in `environment.yml` to the
  versions of `environments/requirements-server-linux-64.txt`; otherwise the
  Windows lock picks the newest releases and the platforms diverge.

The PopulationSim runtime of the popsim stage is a separate uv project, `environments/populationsim/`; see [populationsim-fork.md](populationsim-fork.md).
