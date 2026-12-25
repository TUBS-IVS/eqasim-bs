import hashlib
import re
import subprocess as sp
import os, os.path, shutil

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

# eqasim-java-bs sits on upstream eqasim-java v2.2.0 (ab938aaac, 2026-06-03) but keeps
# its own release line on top, so the fork's version is NOT the upstream one (see
# TUBS-IVS/eqasim-java-bs docs/versioning.md). The braunschweig module version drives the
# built jar NAME (braunschweig-<version>.jar) and execute() looks for exactly that file.
#
# For the source-build path that version is READ from the built tree's pom, NOT from this
# constant (resolve_source_version, ADR-0098): the pom owns the number, and a python copy
# of it broke the pipeline twice. The fork's release automation lists braunschweig/pom.xml
# among its release files, so every fork release renames our jar -- v2.3.0 and v2.3.1
# (2026-08-21, a pure version bump carrying no code at all) each did, and the workflow
# runs on every merge to main. Note what a release does NOT do here: the pipeline builds
# from eqasim_source_path and validate() keys its cache on the content digest of the Java
# source tree (source_tree_digest), so a plain `git pull` in that tree already delivers a
# java fix and triggers the rebuild, while a checkout, a copy or an agent worktree that
# leaves the content unchanged does not.
#
# This constant remains the fallback for the two paths that have no such pom -- a prebuilt
# eqasim_path jar, and the legacy upstream clone -- and is kept current (2.3.1, the fork's
# latest release) so the fallback is not misleading. An explicit eqasim_version config
# still overrides everything.
#
# The Java level the fork needs is the ``maven.compiler.source`` of its root pom: validate()
# reads it (java_level_from_pom) and refuses a source build on an older Java, so no copy of
# the number lives here (see docs/archive/UPGRADE_SYNPP_AND_JAVA.md for the history).
DEFAULT_EQASIM_VERSION = "2.3.1"
DEFAULT_EQASIM_BRANCH = "main"
# Only used by the legacy upstream-clone path below, which builds upstream's bavaria
# module at this commit. That commit is upstream v2.2.0, so using the legacy path also
# requires setting eqasim_version to the UPSTREAM version explicitly -- the default
# above is the fork's version and would look for a bavaria-<fork version>.jar that
# upstream never produces. The mismatch fails loudly in execute() rather than silently.
DEFAULT_EQASIM_COMMIT = "ab938aaac"

#: Relative location of the module pom that decides the built jar's name.
BRAUNSCHWEIG_POM = os.path.join("braunschweig", "pom.xml")
#: Relative location of the root pom that decides the Java level of the build.
ROOT_POM = "pom.xml"

#: Byte-reproducible jars (issue #474): early cutoff (ADR-0149) spares the MATSim chain behind
#: this stage only if a rebuild from the same source reproduces the stage's output hash.
#: Without a fixed Maven project.build.outputTimestamp the jar, source and shade plugins stamp
#: every entry they write with the build time. Passed on the command line, so the fork's poms
#: (TUBS-IVS/eqasim-java-bs) need no change; the plugins it pins (jar 3.5.0, source 3.4.0,
#: shade 3.6.2) honour it. An arbitrary fixed instant, not the build date; it is part of
#: execute(), so changing it rebuilds the jar once.
OUTPUT_TIMESTAMP = "2026-01-01T00:00:00Z"
REPRODUCIBLE_BUILD_ARGUMENT = "-Dproject.build.outputTimestamp=%s" % OUTPUT_TIMESTAMP
#: Maven's incremental-build state (maven-status/*/inputFiles.lst) lists the absolute paths of
#: the copied sources, so it differs between working directories while every jar is identical.
#: No consumer reads it; the jars stay hashed.
_OUTPUT_HASH_EXCLUDE = ("*/target/maven-status/*",)

#: File suffixes of the Java source tree that enter the content digest of the jar.
SOURCE_SUFFIXES = (".java", ".xml", ".properties")
#: Directory names (at any depth) whose files are not source: build output and the
#: worktrees of agent sessions that live inside the Java repository.
SOURCE_EXCLUDED_DIRECTORIES = ("target", ".claude")
#: Basename of a tracked file the Maven shade plugin rewrites on every local build of the
#: fork (braunschweig/dependency-reduced-pom.xml). It is build output, not source, and
#: hashing it would flip the digest after each build.
SOURCE_EXCLUDED_FILE_NAMES = ("dependency-reduced-pom.xml",)


def _sha256_file(path):
    """sha256 hex of a file's raw bytes (the shared definition in ``braunschweig.synpp_tokens``)."""
    return synpp_tokens.file_sha256(path)


def _sha256_text_file(path):
    """sha256 hex of a text file with CRLF normalised to LF (``core.autocrlf`` checkouts); the
    shared definition in ``braunschweig.synpp_tokens``, so the jar-source digest and every other
    committed-text digest follow one rule."""
    return synpp_tokens.text_file_sha256(path)


def _git_output(git_binary, source_path, arguments):
    """stdout bytes of ``git -C source_path <arguments>``; any failure is a RuntimeError."""
    # Resolve the binary the way matsim/runtime/git.py run does (shutil.which).
    resolved = shutil.which(git_binary)
    if resolved is None:
        raise RuntimeError(
            "Cannot find git binary %s to list the Java sources of eqasim_source_path %s"
            % (git_binary, source_path))
    try:
        return sp.run([resolved, "-C", source_path] + arguments, check = True,
                      capture_output = True).stdout
    except sp.CalledProcessError as error:
        raise RuntimeError(
            "Cannot list the Java sources of eqasim_source_path %s with git (is it a git work "
            "tree?): %s" % (source_path, error.stderr.decode("utf-8", "replace").strip()))
    except OSError as error:
        raise RuntimeError(
            "Cannot run git (%s) to list the Java sources of eqasim_source_path %s: %s"
            % (git_binary, source_path, error))


def source_tree_digest(source_path, git_binary = "git"):
    """Content digest (sha256 hex) of the Java source tree at ``source_path``.

    Covers the tracked and the untracked-but-not-ignored files with a source suffix
    (``SOURCE_SUFFIXES``), excluding ``target/`` and ``.claude/`` at any depth and the
    shade plugin's ``dependency-reduced-pom.xml`` (``SOURCE_EXCLUDED_FILE_NAMES``). Each file
    enters as its relative path plus its content hash, so the digest is independent of
    mtimes: checkouts, copies and worktrees do not rebuild the jar, a real edit does.
    All three suffixes are text, so CRLF is normalised to LF before hashing: a Windows
    ``core.autocrlf`` checkout and an LF checkout of the same commit give the same digest.

    The file list comes from ``git ls-files`` (run with ``git_binary``, the pipeline's
    ``git_binary`` option); there is deliberately no fallback to a directory walk or to
    mtimes: a silent fallback would key the cache on a different rule. RuntimeError is
    raised when: the path is not a git work tree; the path is not the ROOT of its own work
    tree (a subdirectory of another repository, possibly one that gitignores it, would be
    listed against the wrong repository); a file name is not valid UTF-8; or no source file
    survives the filters (an empty token would never change).
    """
    toplevel = _git_output(git_binary, source_path, ["rev-parse", "--show-toplevel"])
    toplevel = toplevel.decode("utf-8", "replace").strip()
    if not os.path.exists(toplevel) or not os.path.samefile(toplevel, source_path):
        raise RuntimeError(
            "eqasim_source_path %s must be the root of its own git work tree, but git reports "
            "the work tree root %s; the content digest would list files of another repository"
            % (source_path, toplevel))

    listing = _git_output(git_binary, source_path,
                          ["ls-files", "-z", "--cached", "--others", "--exclude-standard"])
    try:
        names = listing.decode("utf-8").split("\0")
    except UnicodeDecodeError as error:
        raise RuntimeError(
            "git listed a file name below eqasim_source_path %s that is not valid UTF-8 (%s); "
            "rename it so the content digest can include it" % (source_path, error))

    digest = hashlib.sha256()
    hashed_files = 0
    for relative in sorted(p for p in names if p):
        normalised = relative.replace(os.sep, "/")
        if not normalised.endswith(SOURCE_SUFFIXES):
            continue
        if normalised.rsplit("/", 1)[-1] in SOURCE_EXCLUDED_FILE_NAMES:
            continue
        # A file under a directory named target or .claude at any depth is not source.
        if any(directory in SOURCE_EXCLUDED_DIRECTORIES
               for directory in normalised.split("/")[:-1]):
            continue
        absolute = os.path.join(source_path, relative)
        # Tracked but deleted in the work tree: it is gone from the build, so it is skipped.
        if not os.path.isfile(absolute):
            continue
        digest.update(normalised.encode("utf-8") + b"\0"
                      + _sha256_text_file(absolute).encode("utf-8") + b"\n")
        hashed_files += 1
    if hashed_files == 0:
        raise RuntimeError(
            "git listed no source files (%s) below eqasim_source_path %s; the content digest "
            "would be constant and a Java edit would never rebuild the jar"
            % (", ".join(SOURCE_SUFFIXES), source_path))
    return digest.hexdigest()


def module_version_from_pom(pom_path):
    """Version the braunschweig module inherits from its ``<parent>``.

    That value names the artifact (``braunschweig-<version>.jar``), so it is the
    single source of truth for what the build produces. Read with a regex rather
    than an XML parser on purpose: the pom declares a default namespace, which
    turns every ElementTree path into namespace bookkeeping for one string, and
    the ``<parent>`` block is unambiguous. Only the parent block is searched --
    the dependency entries below it carry the same number and must not be picked
    up positionally.

    Raises RuntimeError when the file cannot be read or has no parent version;
    callers decide whether that is fatal (see :func:`resolve_source_version`).
    """
    try:
        with open(pom_path, encoding = "utf-8") as f:
            content = f.read()
    except OSError as error:
        raise RuntimeError("Cannot read the braunschweig pom at %s: %s" % (pom_path, error))

    parent = re.search(r"<parent>(.*?)</parent>", content, re.DOTALL)
    if parent is None:
        raise RuntimeError("No <parent> block in %s, so the module version is unknown" % pom_path)

    version = re.search(r"<version>\s*([^<\s]+)\s*</version>", parent.group(1))
    if version is None:
        raise RuntimeError("No <version> inside the <parent> block of %s" % pom_path)

    return version.group(1)


def java_level_from_pom(pom_path):
    """Java level the fork's build needs: ``<maven.compiler.source>`` of its root pom.

    The pom owns the number (ADR-0098), so a source build is checked against it and not against
    a copy in python. Read with a regex like :func:`module_version_from_pom`. Raises RuntimeError
    when the file cannot be read or names no whole-number level.
    """
    try:
        with open(pom_path, encoding = "utf-8") as f:
            content = f.read()
    except OSError as error:
        raise RuntimeError("Cannot read the root pom at %s: %s" % (pom_path, error))

    level = re.search(r"<maven\.compiler\.source>\s*(\d+)\s*</maven\.compiler\.source>", content)
    if level is None:
        raise RuntimeError("No whole-number <maven.compiler.source> in %s, so the Java level of the build "
                           "is unknown" % pom_path)

    return int(level.group(1))


def _java_of_maven(context):
    """``(major version, runtime path)`` of the Java that Maven runs on, as ``mvn -version`` states it."""
    output = maven.version_output(context)
    runtime = re.search(r"^\s*Java version:.*?runtime:\s*(.+?)\s*$", output, re.MULTILINE)
    return java.major_version(output), runtime.group(1) if runtime else "unknown (not shown by mvn -version)"


def _require_java_level(context, source_path):
    """Refuse a source build when the Java of the run or the Java of Maven is older than the pom asks.

    A newer Java passes. Without this check a run on the wrong Java computes for hours and dies in the
    Maven build. The Java version does not enter the stage token: the bytecode level comes from the
    pom, which the content digest covers.
    """
    pom_path = os.path.join(source_path, ROOT_POM)
    level = java_level_from_pom(pom_path)
    run_version, run_path = java.binary_version(context)
    if run_version < level:
        raise RuntimeError(
            "The Java of the run is too old for eqasim_source_path: java_binary %s is Java %d, but "
            "<maven.compiler.source> in %s needs at least Java %d. Put the bin folder of a JDK %d or newer "
            "first on the PATH, or set java_binary to its java executable."
            % (run_path, run_version, pom_path, level, level))
    maven_version, maven_runtime = _java_of_maven(context)
    if maven_version < level:
        raise RuntimeError(
            "The Java of Maven is too old for eqasim_source_path: Maven runs on Java %d (%s), but "
            "<maven.compiler.source> in %s needs at least Java %d. Set JAVA_HOME (config java_home) to a JDK %d "
            "or newer; the PATH decides only when JAVA_HOME is not set."
            % (maven_version, maven_runtime, pom_path, level, level))


def resolve_source_version(source_path, configured_version, log = print):
    """Version to expect from a source build of ``source_path``.

    Precedence: an explicit ``eqasim_version`` config wins (the escape hatch for
    a deliberately pinned build), otherwise the value is READ from the module pom
    of the tree that is actually built. Keeping a copy of that number in python
    broke the pipeline twice, because the fork's release automation lists
    ``braunschweig/pom.xml`` among its release files, so every fork release
    renames our jar while delivering no code (issue #347).

    If the pom cannot be read, ``DEFAULT_EQASIM_VERSION`` is used -- but loudly,
    never silently: an unnoticed fallback here surfaces later as a confusing
    "JAR not built" abort instead of the real cause.
    """
    if configured_version:
        log("Using the configured eqasim_version %s for the source build." % configured_version)
        return configured_version

    pom_path = os.path.join(source_path, BRAUNSCHWEIG_POM)

    try:
        version = module_version_from_pom(pom_path)
    except RuntimeError as error:
        log("WARNING! Falling back to the built-in eqasim version %s: %s"
            % (DEFAULT_EQASIM_VERSION, error))
        return DEFAULT_EQASIM_VERSION

    log("Expecting braunschweig-%s.jar (version read from %s)." % (version, pom_path))
    return version


def configure(context):
    context.stage("matsim.runtime.git")
    context.stage("matsim.runtime.java")
    context.stage("matsim.runtime.maven")

    # None -> derive the version from the built tree's pom (see resolve_source_version).
    # An explicit value still wins, which the legacy upstream-clone path below needs.
    context.config("eqasim_version", None)
    context.config("eqasim_branch", DEFAULT_EQASIM_BRANCH)
    context.config("eqasim_commit", DEFAULT_EQASIM_COMMIT)
    context.config("eqasim_repository", "https://github.com/eqasim-org/eqasim-java.git")
    context.config("eqasim_path", "")
    # Build OUR own editable Java project (eqasim-java-bs, the renamed braunschweig
    # module) from a local source tree instead of cloning upstream. When set, no git
    # clone happens; the source is copied in and Maven-built, so local Java edits take
    # effect on the next run (see validate(), which keys the cache on the source content digest).
    context.config("eqasim_source_path", "")

    # Same synpp per-stage config contract as pt2matsim (issue #229): delegate to the
    # helpers' own configure() so the declares cannot drift from what git.run /
    # maven.run actually read.
    git.configure(context)
    maven.configure(context)
    # validate() asks the Java of the run for its version (same default as java.configure).
    context.config("java_binary", "java")

def run(context, command, arguments):
    # The eqasim stage returns the relative path of the built/provided jar (bavaria
    # legacy clone OR our braunschweig project); use it so this works for both.
    jar_relative = context.stage("matsim.runtime.eqasim")
    jar_path = "%s/%s" % (context.path("matsim.runtime.eqasim"), jar_relative)
    java.run(context, command, arguments, jar_path)

def execute(context):
    configured_version = context.config("eqasim_version")
    eqasim_path = context.config("eqasim_path")
    source_path = context.config("eqasim_source_path")

    # Paths 1 and 3 have no braunschweig pom to read, so they keep the constant.
    version = configured_version or DEFAULT_EQASIM_VERSION

    # 1) A prebuilt jar is provided directly (mainly for unit-test inputs).
    if eqasim_path != "":
        target = "%s/eqasim-java/braunschweig/target" % context.path()
        os.makedirs(target, exist_ok = True)
        shutil.copy(eqasim_path, "%s/braunschweig-%s.jar" % (target, version))
        return "eqasim-java/braunschweig/target/braunschweig-%s.jar" % version

    # 2) Build OUR OWN editable project from a local source tree (no git clone).
    if source_path != "":
        destination = "%s/eqasim-java" % context.path()
        if os.path.exists(destination):
            shutil.rmtree(destination)
        shutil.copytree(source_path, destination,
                        ignore = shutil.ignore_patterns("target", ".git", ".claude"))
        # Read the version from the COPIED tree -- that is the one maven builds, and
        # a pom change already devalidates this stage through validate()'s content digest.
        version = resolve_source_version(destination, configured_version)
        maven.run(context, ["-Pstandalone", "--projects", "braunschweig", "--also-make",
                            "package", "-DskipTests=true", REPRODUCIBLE_BUILD_ARGUMENT],
                  cwd = destination)
        jar = "eqasim-java/braunschweig/target/braunschweig-%s.jar" % version
        if not os.path.exists("%s/%s" % (context.path(), jar)):
            raise RuntimeError(
                "braunschweig-%s.jar not built from eqasim_source_path %s. The expected "
                "name comes from %s; check the maven output above for the real failure."
                % (version, source_path, os.path.join(destination, BRAUNSCHWEIG_POM)))
        return jar

    # 3) Legacy: clone the upstream eqasim-java (bavaria module) and build it.
    branch = context.config("eqasim_branch")
    git.run(context, [
        "clone", "--single-branch", "-b", branch,
        context.config("eqasim_repository"), "eqasim-java"
    ])
    git.run(context, ["checkout", context.config("eqasim_commit")],
            cwd = "{}/eqasim-java".format(context.path()))
    maven.run(context, ["-Pstandalone", "--projects", "bavaria", "--also-make", "package",
                        "-DskipTests=true", REPRODUCIBLE_BUILD_ARGUMENT],
              cwd = "%s/eqasim-java" % context.path())
    jar = "eqasim-java/bavaria/target/bavaria-%s.jar" % version
    if not os.path.exists("%s/%s" % (context.path(), jar)):
        raise RuntimeError("The JAR was not created correctly. Wrong eqasim_version specified?")
    return jar

def validate(context):
    # Content, not mtime: a checkout, copy or agent worktree must not rebuild the jar and
    # with it every Java-dependent stage; an edited source file still does.
    # Same precedence as execute(): a prebuilt eqasim_path jar wins over eqasim_source_path,
    # so the token always describes the jar that is actually provided.
    helpers = synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")
    path = context.config("eqasim_path")
    if path != "":
        if not os.path.exists(path):
            raise RuntimeError("Cannot find eqasim at: %s" % path)
        return {"provided": {"format": 1, "jar": _sha256_file(path)}, "helpers": helpers}

    source_path = context.config("eqasim_source_path")
    if source_path != "":
        if not os.path.exists(source_path):
            raise RuntimeError("eqasim_source_path does not exist: %s" % source_path)
        digest = source_tree_digest(source_path, context.config("git_binary"))
        _require_java_level(context, source_path)
        return {"provided": {"format": 1, "source": digest}, "helpers": helpers}

    return {"provided": True, "helpers": helpers}
