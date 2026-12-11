"""Regenerate ``tests/fixtures/shift_exchange_off_golden/``: the output of the workplace exchange stage
(``braunschweig.synthesis.shift_days.workplace_exchange_stage.execute``) on the stage fixture of
``tests/test_shift_workplace_exchange.py`` (``_world`` with ``_forty_persons``), written at the commit BEFORE the
shift-site floors entered the exchange (issue #709, part 2). ``test_floors_off_is_byte_identical`` compares the stage
with the floors switched off against these files, so the history shows the expectation was frozen first.

Files: ``work.csv`` (the returned work frame: index, ``person_id``, ``commune_id``, ``location_id`` and the point
coordinates ``x``, ``y`` in EPSG:25832 metres) and the four reports of the stage as written. Run from the repository
root with the project environment::

    python -m tests.fixtures.make_shift_exchange_off_golden

Extra keyword config passed through ``EXTRA_CONFIG`` lets the generator run on a later commit (the floors key set
to false); at the freezing commit it is empty.
"""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
from pathlib import Path

GOLDEN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shift_exchange_off_golden")
REPORT_FILES = ("workplace_exchange_stage_report.json", "exchange_diagnostics.csv", "exchange_by_site.csv",
                "exchange_sensitivity.csv")
EXTRA_CONFIG: dict = {}


def work_table(work):
    """The returned work frame as a plain table (index kept as ``row_index``)."""
    import pandas as pd  # noqa: PLC0415

    return pd.DataFrame({"row_index": work.index.to_numpy(), "person_id": work["person_id"].to_numpy(),
                         "commune_id": work["commune_id"].to_numpy(), "location_id": work["location_id"].to_numpy(),
                         "x": work.geometry.x.to_numpy(), "y": work.geometry.y.to_numpy()})


def main():
    from braunschweig.synthesis.shift_days import workplace_exchange_stage as stage  # noqa: PLC0415
    from tests import test_shift_workplace_exchange as fixture  # noqa: PLC0415

    with tempfile.TemporaryDirectory() as scratch:
        persons, workplaces = fixture._forty_persons()
        context, _, out_dir = fixture._world(Path(scratch), persons, workplaces, config=dict(EXTRA_CONFIG))
        work, _ = stage.execute(context)
        os.makedirs(GOLDEN_DIR, exist_ok=True)
        work_table(work).to_csv(os.path.join(GOLDEN_DIR, "work.csv"), index=False, lineterminator="\n")
        for name in REPORT_FILES:
            shutil.copyfile(os.path.join(str(out_dir), name), os.path.join(GOLDEN_DIR, name))
    print("wrote %s" % GOLDEN_DIR, file=sys.stderr)


if __name__ == "__main__":
    main()
