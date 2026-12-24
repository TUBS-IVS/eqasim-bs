import subprocess as sp
import re, shutil, os

from braunschweig import synpp_tokens

# Helpers whose code this stage runs: synpp hashes only this module's source, so their
# source goes into the stage token (audit C2, ADR-0136). ``resources`` is imported inside
# ``run`` and ``population.methods`` is reached through it, so both are hashed by name.
_HELPER_MODULES = ()
_DEFERRED_HELPER_MODULE_NAMES = (
    "braunschweig.population.methods",
    "braunschweig.resources",
)

def configure(context):
    context.config("osmosis_binary", "osmosis")

    context.config("java_binary", "java")
    context.config("java_memory", "50G")

def run(context, arguments = [], cwd = None):
    """
        This function calls osmosis.
    """
    # Make sure there is a dependency
    context.stage("data.osm.osmosis")

    if cwd is None:
        cwd = context.path()

    # Prepare command line
    command_line = [
        shutil.which(context.config("osmosis_binary"))
    ] + arguments

    # Prepare environment
    environment = os.environ.copy()
    environment["JAVACMD"] = shutil.which(context.config("java_binary"))
    # Clamp the configured heap to the machine this run actually landed on. The
    # config value stays untouched on purpose: java_memory is part of this
    # stage's hash, so rewriting it would invalidate every Java-dependent stage.
    from braunschweig.resources import effective_java_memory
    environment["JAVACMD_OPTIONS"] = "-Xmx%s" % effective_java_memory(
        context.config("java_memory"))

    # Run Osmosis
    return_code = sp.check_call(command_line, cwd = cwd, env = environment)

    if not return_code == 0:
        raise RuntimeError("Osmosis return code: %d" % return_code)

def validate(context):
    if shutil.which(context.config("osmosis_binary")) in ["", None]:
        raise RuntimeError("Cannot find Osmosis binary at: %s" % context.config("osmosis_binary"))

    version = re.search(rb"Osmosis Version (\d+)\.(\d+)", sp.check_output([
        shutil.which(context.config("osmosis_binary")),
        "-v"
    ], stderr = sp.STDOUT))

    if version is None or (int(version[1]), int(version[2])) < (0, 48):
        print("WARNING! Osmosis of at least version 0.48.x is recommended!")

    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")

def execute(context):
    pass
