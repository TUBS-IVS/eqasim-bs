"""Wrapper around the external ``osmconvert`` binary.

Origin: eqasim-bavaria @ b20fbe6, file ``bavaria/data/osm/osmconvert.py``.
Moved to ``eqasim_common`` in Phase 2.1 of the eqasim-bs refactor;
inherited unchanged but for the question for the version in ``validate``.
"""

import subprocess as sp
import re, shutil, os

def configure(context):
    context.config("osmconvert_binary", "osmconvert")

def run(context, arguments = [], cwd = None):
    """
        This function calls osmconvert.
    """
    # Make sure there is a dependency
    # context.stage("data.osm.osmconvert")

    if cwd is None:
        cwd = context.path()

    # Prepare command line
    command_line = [
        shutil.which(context.config("osmconvert_binary"))
    ] + arguments

    # Run osmconvert
    return_code = sp.check_call(command_line, cwd = cwd)

    if not return_code == 0:
        raise RuntimeError("osmconvert return code: %d" % return_code)

def validate(context):
    if shutil.which(context.config("osmconvert_binary")) in ["", None]:
        raise RuntimeError("Cannot find osmconvert binary at: %s" % context.config("osmconvert_binary"))

    # "-h" prints the version. "-v" without an input file prints an error instead, whatever the version is.
    version = re.search(rb"osmconvert (\d+)\.(\d+)", sp.check_output([
        shutil.which(context.config("osmconvert_binary")),
        "-h"
    ], stderr = sp.STDOUT))

    if version is None or (int(version[1]), int(version[2])) < (0, 8):
        print("WARNING! osmconvert of at least version 0.8.x is recommended!")

def execute(context):
    pass
