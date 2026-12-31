"""Command line of the results page builder.

    python -m braunschweig.analysis.atlas build --run-id prod100_cold_20261205 \\
        --indicator-manifest <id> --count-manifest <id> --indicators-dir <stage dir> \\
        --archive-dir <output_path> --run-record <run folder>/run.json --vg250 <zip> \\
        --landuse <landuse.parquet> --out <folder> [--video <mp4> --video-manifest <id> [--video-poster <png>]]
        [--climate-dir <stage dir> --climate-manifest <id> --emissions-report <emissions_summary_report.json>]
        [--mid-rerun-dir <folder> --mid-rerun-manifest <id>] [--overwrite]
"""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path

from braunschweig.analysis.atlas import build as _build


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="python -m braunschweig.analysis.atlas",
                                     description="Build the results page of one run (outward and modeller pages).")
    sub = parser.add_subparsers(dest="command", required=True)
    command = sub.add_parser("build", help="build the page into an output folder")
    command.add_argument("--run-id", required=True, help="run name, as in the run folder's run.json")
    command.add_argument("--indicator-manifest", required=True, help="docs/runs id of the indicator stage run")
    command.add_argument("--count-manifest", required=True, help="docs/runs id of the count comparison")
    command.add_argument("--indicators-dir", required=True, type=Path, help="stage dir of braunschweig.indicators.compute")
    command.add_argument("--archive-dir", required=True, type=Path,
                         help="the run's output_path (holds matsim_output/ and analysis/)")
    command.add_argument("--run-record", required=True, type=Path, help="run.json of the run folder")
    command.add_argument("--vg250", required=True, type=Path, help="vg250-ew_12-31.utm32s.gpkg.ebenen.zip")
    command.add_argument("--landuse", required=True, type=Path, help="landuse.parquet (ATKIS Basis-DLM)")
    command.add_argument("--out", required=True, type=Path, help="output folder (must not exist or be empty)")
    command.add_argument("--video", type=Path, default=None, help="optional video for the overview page (copied to media/)")
    command.add_argument("--video-poster", type=Path, default=None, help="optional still shown before the video plays")
    command.add_argument("--video-manifest", default=None, help="docs/runs id of the render run (required with --video)")
    command.add_argument("--climate-dir", type=Path, default=None,
                         help="optional stage dir of braunschweig.indicators.climate on this run's emissions; without it "
                              "the climate page shows the emission block as pending")
    command.add_argument("--climate-manifest", default=None, help="docs/runs id of the climate stage run (required "
                                                                  "with --climate-dir)")
    command.add_argument("--emissions-report", type=Path, default=None,
                         help="emissions_summary_report.json of the emission chain behind --climate-dir (method, HBEFA "
                              "tables, excluded vehicle types; required with --climate-dir)")
    command.add_argument("--mid-rerun-dir", type=Path, default=None,
                         help="optional output folder of run_mid_validation run with --sim-cache (commute mode vs MiD "
                              "P12_1); without it the comparison is a named gap")
    command.add_argument("--mid-rerun-manifest", default=None, help="docs/runs id of that rerun (required with "
                                                                    "--mid-rerun-dir)")
    command.add_argument("--overwrite", action="store_true", help="replace a non-empty output folder")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    result = _build.build(run_id=args.run_id, indicator_manifest_id=args.indicator_manifest,
                          count_manifest_id=args.count_manifest, indicators_dir=args.indicators_dir,
                          archive_dir=args.archive_dir, run_record=args.run_record, vg250_zip=args.vg250,
                          landuse=args.landuse, out=args.out, video=args.video, video_poster=args.video_poster,
                          video_manifest_id=args.video_manifest, climate_dir=args.climate_dir,
                          climate_manifest_id=args.climate_manifest, emissions_report=args.emissions_report,
                          mid_rerun_dir=args.mid_rerun_dir, mid_rerun_manifest_id=args.mid_rerun_manifest,
                          overwrite=args.overwrite)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
