import subprocess as sp
import os, os.path

import matsim.runtime.git as git
import matsim.runtime.java as java
import matsim.runtime.maven as maven

from braunschweig import synpp_tokens

# Helpers whose code this stage runs (ADR-0194): ``git``, ``java`` and ``maven`` are declared stages it
# runs as libraries, so the DAG edge covers their output, not this code. ``process_watchdog`` is
# imported by ``java`` and hashed by name.
_HELPER_MODULES = (git, java, maven)
_DEFERRED_HELPER_MODULE_NAMES = (
    "matsim.runtime.process_watchdog",
)

def configure(context):
    context.stage("matsim.runtime.git")
    context.stage("matsim.runtime.java")
    context.stage("matsim.runtime.maven")

    context.config("pt2matsim_version", "22.3")
    context.config("pt2matsim_branch", "v22.3")

    # synpp scopes config per stage: execute() may only read options THIS stage's
    # configure() declared (issue #229; "Config option git_binary is not requested").
    # Delegate to the helpers' own configure() so the declares cannot drift from the
    # options git.run / maven.run / java.run actually read.
    git.configure(context)
    maven.configure(context)
    java.configure(context)

def run(context, command, arguments, vm_arguments=[], *, stdout=None):
    version = context.config("pt2matsim_version")

    # Make sure there is a dependency
    context.stage("matsim.runtime.pt2matsim")

    jar_path = "%s/pt2matsim/target/pt2matsim-%s-shaded.jar" % (
        context.path("matsim.runtime.pt2matsim"), version
    )
    java.run(context, command, arguments, jar_path, vm_arguments, stdout=stdout)

def validate(context):
    """Hash the helper modules this stage runs into the stage token (ADR-0194)."""
    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")

def execute(context):
    version = context.config("pt2matsim_version")
    branch = context.config("pt2matsim_branch")

    # Clone repository and checkout version
    git.run(context, [
        "clone", "https://github.com/matsim-org/pt2matsim.git",
        "--branch", branch,
        "--single-branch", "pt2matsim",
        "--depth", "1"
    ])

    # Build pt2matsim
    maven.run(context, ["package", "-DskipTests=true"], cwd = "%s/pt2matsim" % context.path())
    jar_path = "%s/pt2matsim/target/pt2matsim-%s-shaded.jar" % (context.path(), version)

    # Test pt2matsim
    java.run(context, "org.matsim.pt2matsim.run.CreateDefaultOsmConfig", [
        "test_config.xml"
    ], jar_path)

    assert os.path.exists("%s/test_config.xml" % context.path())
