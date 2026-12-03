"""Regenerate ``tests/fixtures/incommuter_base_commit_frames.pkl.gz``: the frames of ``build_incommuter_frames`` at the
base commit of ADR-0217 (``BASE_COMMIT``, before the network gate time) on the straight-line fixtures of
``tests/test_incommuters.py`` (``_straight_line_cases``).

The base commit's ``braunschweig/synthesis/incommuters.py`` is read with ``git show`` and loaded under another module
name; its helper modules are the current ones (the branch adds helpers but changes none of the base's). The pickle
records the platform, numpy's default integer and the pandas version it was written with:
``test_the_straight_line_model_reproduces_the_base_commit_frames_exactly`` compares exactly only on that platform,
because integer dtypes and the last bit of some floats differ between platforms (the portable digest test covers the
others). Run from the repository root with the project environment::

    python -m tests.fixtures.make_incommuter_base_commit_frames
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys

import numpy as np
import pandas as pd

BASE_COMMIT = "a1474194"
FIXTURE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "incommuter_base_commit_frames.pkl.gz")


def load_base_module():
    """The base commit's in-commuter module, loaded as ``incommuters_base_<commit>`` (not registered in sys.modules)."""
    source = subprocess.run(["git", "show", f"{BASE_COMMIT}:braunschweig/synthesis/incommuters.py"],
                            capture_output=True, check=True).stdout.decode("utf-8")
    spec = importlib.util.spec_from_loader(f"incommuters_base_{BASE_COMMIT}", loader=None)
    module = importlib.util.module_from_spec(spec)
    exec(compile(source, f"incommuters_base_{BASE_COMMIT}.py", "exec"), module.__dict__)  # noqa: S102
    return module


def main():
    from tests import test_incommuters  # noqa: PLC0415

    test_incommuters.build_incommuter_frames = load_base_module().build_incommuter_frames
    payload = {"base_commit": BASE_COMMIT, "platform": sys.platform, "numpy_default_int": np.dtype(int).name,
               "pandas_version": pd.__version__, "frames": test_incommuters._straight_line_cases()}
    pd.to_pickle(payload, FIXTURE_PATH, compression="gzip")
    print(f"wrote {FIXTURE_PATH} ({os.path.getsize(FIXTURE_PATH)} bytes)")


if __name__ == "__main__":
    main()
