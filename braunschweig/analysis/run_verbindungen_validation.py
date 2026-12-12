"""Re-run the VerBindungen validation against an existing synpp cache.

Loads the cached stage pickles from a completed pipeline run (no pipeline
re-execution) and writes the five validation CSVs into ``--output-dir``.

Note on ``--reference-role``: this cache runner reads pickled stage OUTPUTS,
not the synpp config the run was executed with, so it cannot detect whether
``braunschweig.gravity.verbindungen_anchor_enabled`` was ON when the cached OD
was produced (#193). The caller must state the correct role explicitly --
``fit`` if the cache was built with the inner anchor ON (the OD was
calibrated to this same VerBindungen reference, so check B measures fit, not
independent validation), ``independent`` otherwise. The argument is REQUIRED
(no default): a silently-defaulted ``independent`` against an anchor-ON cache
would overstate validity (final whole-branch review, #193), so a forgetful
caller gets an argparse error instead of a mislabelled output.

Usage::

    python -m braunschweig.analysis.run_verbindungen_validation \
        --working-directory eqasim-data/cache_bs_popsim_mid \
        --output-dir eqasim-data/output_bs_popsim_mid/analysis/verbindungen \
        --reference-role independent
"""
from __future__ import annotations

import argparse

from braunschweig.analysis.synpp_cache import find_cached_stage, load_cached_stage
from braunschweig.analysis.verbindungen_validation import (
    build_validation_outputs, write_validation_outputs,
)


def _load_stage(working_directory: str, stage_name: str, config_path: str | None = None):
    # The home and primary-location stages are aliased in the PopulationSim configs, and synpp caches an
    # aliased stage under the implementing name: synpp_cache resolves the requested name through the
    # aliases of ``config_path`` (default configs/base_bs.yml). The primary-location alias changed on
    # 2026-12-04, so a cache built before needs --config <the config of that run>.
    path, reason = find_cached_stage(working_directory, stage_name, config_path)
    if path is not None:
        print(f"  LOAD {reason} <- {path.name}")
    return load_cached_stage(working_directory, stage_name, config_path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--working-directory", required=True)
    parser.add_argument(
        "--config", default=None,
        help="Config YAML whose aliases: block maps requested stage names to the cached implementing "
             "stages (default configs/base_bs.yml). Pass the config the cached run used when its "
             "aliases differ.")
    parser.add_argument("--output-dir", required=True)
    parser.add_argument(
        "--reference-role", choices=("independent", "fit"), required=True,
        help="Whether the cached OD was calibrated to the VerBindungen "
             "reference (the inner anchor was ON, #193): 'fit' or "
             "'independent'. REQUIRED -- this runner cannot read the run's "
             "config, and a silently-defaulted 'independent' against an "
             "anchor-ON cache would overstate validity.")
    args = parser.parse_args(argv)

    wd = args.working_directory

    def _load(name):
        return _load_stage(wd, name, args.config)

    df_home = _load("synthesis.population.spatial.home.locations")
    df_work, _ = _load("synthesis.population.spatial.primary.locations")
    df_persons = _load("synthesis.population.spatial.primary.candidates")["persons"]
    df_cells, _ = _load("braunschweig.data.verbindungen.zones")
    df_ref_od = _load("braunschweig.data.verbindungen.work_od")
    df_margins = _load("braunschweig.data.verbindungen.margins")
    df_pendler = _load("braunschweig.data.census.pendler")

    outputs = build_validation_outputs(
        df_home, df_work, df_persons, df_cells, df_ref_od, df_margins,
        df_pendler, reference_role=args.reference_role)

    write_validation_outputs(outputs, args.output_dir,
                             reference_role=args.reference_role)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
