"""Measure the role mix of the non-students aged 18 to 29 per Kreis (issue #746, Task 4).

Usage (plain pandas; the pickle is the cache file of ``synthesis.population.sampled``, a
DataFrame with HP_ALTER, P_TAET and departement_id):
    python scripts/measure_education_role_mix.py --sampled <synthesis.population.sampled__*.p> \
        --run-id <run id> --source-commit <code commit of the run> --out <csv>

The CSV starts with ``#`` header lines (run id, code commit of the run, SHA-256 of the pickle, the
role definition and the ASSUMPTION label); the definitions live in
``braunschweig.calibration.education_role_mix``. No person-level data is written.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import pickle
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.calibration import education_role_mix as M  # noqa: E402

LOG = logging.getLogger("measure_education_role_mix")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def header_lines(run_id: str, source_commit: str, pickle_sha256: str) -> list:
    return [
        "# Role mix of non-students aged 18 to 29 per Kreis (issue #746)",
        "# run id: %s" % run_id,
        "# code commit of the run: %s" % source_commit,
        "# sha256 of the sampled pickle: %s" % pickle_sha256,
        "# universe: %d <= HP_ALTER <= %d and own P_TAET != %d (student)"
        % (M.AGE_MIN, M.AGE_MAX, M.STATUS_STUDENT),
        "# apprentices: P_TAET == %d; pupils: P_TAET == %d; shares = count / non_students"
        % (M.STATUS_APPRENTICE, M.STATUS_PUPIL),
        "# ASSUMPTION when used as a control: role mix held at the level of this run "
        "(a model output, not an official school membership)",
    ]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--sampled", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--source-commit", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    pickle_sha256 = _sha256(args.sampled)
    with open(args.sampled, "rb") as handle:
        persons = pickle.load(handle)
    table = M.role_mix_by_kreis(persons)
    LOG.info("[role mix] %d Kreise, %d non-students aged 18-29 in total",
             len(table), int(table["non_students"].sum()))
    LOG.info("\n%s", table.to_string(index=False))

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", newline="\n") as handle:
        handle.write("\n".join(header_lines(args.run_id, args.source_commit, pickle_sha256)) + "\n")
        table.to_csv(handle, index=False, lineterminator="\n", float_format="%.6f")
    LOG.info("[role mix] wrote %s", args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
