"""Regenerate ``tests/fixtures/incommuter_night_switch_off_digests.json``: the digests of the in-commuter frames of the
two night-day fixtures (``tests.test_shift_incommuter_classes._night_cases``), produced from the production code of
the base commit 64f4d2be, before the night days of the commuters from outside existed (issue #709); only the test
helpers of the fixtures were new at that point. ``test_night_switch_off_gives_todays_frames`` compares the frames with
``braunschweig.incommuters.night_days_enabled`` off against these digests. That the switch off reproduces the base
commit is also confirmed by the 1 % server run of the run manifest ``docs/runs/incommuter-night-days-1pct-2026-12-11.yml``
(switch off against the base commit).

Digest per frame key: ``tests.test_incommuters._frames_digest`` (CSV text with LF line ends and floats at 6
decimals, report dicts as sorted JSON with rounded floats), portable between the CI platforms. Run from the repository
root with the project environment::

    python -m tests.fixtures.make_incommuter_night_off_digests

``EXTRA_KWARGS`` is passed to ``build_incommuter_frames`` so the generator can run on a later commit (the night
switch set to False); at the freezing commit it is empty.
"""
from __future__ import annotations

import json
import os
import sys

DIGESTS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "incommuter_night_switch_off_digests.json")
FROZEN_AT_COMMIT = "64f4d2be"
EXTRA_KWARGS: dict = {}


def main():
    from tests.test_incommuters import _frames_digest  # noqa: PLC0415
    from tests.test_shift_incommuter_classes import _night_cases  # noqa: PLC0415

    cases = {name: _frames_digest(frames) for name, frames in _night_cases(**EXTRA_KWARGS).items()}
    payload = {"frozen_at_commit": FROZEN_AT_COMMIT, "generator": "tests/fixtures/make_incommuter_night_off_digests.py",
               "cases": cases}
    with open(DIGESTS_PATH, "w", encoding="utf-8", newline="\n") as handle:
        json.dump(payload, handle, indent=2, sort_keys=True)
        handle.write("\n")
    print("wrote %s" % DIGESTS_PATH, file=sys.stderr)


if __name__ == "__main__":
    main()
