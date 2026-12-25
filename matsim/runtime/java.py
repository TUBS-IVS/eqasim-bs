import subprocess as sp
import os, re, shutil

import matsim.runtime.process_watchdog as process_watchdog

from braunschweig import synpp_tokens

# Helpers whose code this stage runs: synpp hashes only this module's source, so their
# source goes into the stage token (audit C2, ADR-0136).
_HELPER_MODULES = (process_watchdog,)
_DEFERRED_HELPER_MODULE_NAMES = ()

# Config keys of the hang watchdog (issue #330). Kept as constants so the stages
# that must declare them cannot drift from what run() reads.
KEY_HANG_TIMEOUT = "java_hang_timeout_s"
KEY_HANG_MIN_CPU = "java_hang_min_cpu_seconds"

def configure(context):
    context.config("java_binary", "java")
    context.config("java_memory", "50G")

    # Hang watchdog for the spawned JVM: a process that stays alive without
    # accumulating CPU time is terminated so a hung JVM fails the run loudly
    # instead of stalling synpp for hours (issue #330; see process_watchdog for
    # the 2026-08-20 evidence). Declared volatile because an operational guard
    # has no influence on any result: keeping it out of the stage hash means
    # changing the timeout never invalidates a cached stage.
    context.config(KEY_HANG_TIMEOUT, process_watchdog.DEFAULT_HANG_TIMEOUT_S,
                   volatile = True)
    context.config(KEY_HANG_MIN_CPU, process_watchdog.DEFAULT_HANG_MIN_CPU_SECONDS,
                   volatile = True)

def run(context, entry_point, arguments = [], class_path = None, vm_arguments = [], cwd = None, memory = None, mode = "raise", stdout=None):
    """
        This function calls java code. There are three modes:
        - return_code: Returns the return code of the Java call
        - output: Returns the output of the Java call
        - raise (default): Raises an exception if the return code is not zero
    """
    # Make sure there is a dependency
    context.stage("matsim.runtime.java")

    # Prepare temp folder
    temp_path = "%s/__java_temp" % context.path()
    if not os.path.exists(temp_path):
        os.mkdir(temp_path)

    # Prepare arguments
    # Clamp the configured heap to what this run can still give the JVM: the memory
    # budget of the machine it landed on MINUS the memory the driver process already
    # holds (C2, measured in docs/runs/prod100-java-heap-driver-rss-2026-11-04.yml). The
    # config value stays untouched on purpose: java_memory is part of this stage's
    # hash, so rewriting it would invalidate every Java-dependent stage.
    from braunschweig.java_heap import effective_java_heap
    memory = context.config("java_memory") if memory is None else memory
    memory = effective_java_heap(memory)
    vm_arguments = [
        "-Xmx" + memory,
        "-Djava.io.tmpdir=%s" % temp_path,
        "-Dmatsim.useLocalDtds=true"
    ] + vm_arguments

    # Prepare classpath
    if type(class_path) == list or type(class_path) == tuple:
        class_path = ":".join(class_path)

    # Preapre CWD
    if cwd is None:
        cwd = context.path()

    # Prepare command line
    command_line = [
        shutil.which(context.config("java_binary")),
        "-cp", class_path
    ] + vm_arguments + [
        entry_point
    ] + arguments

    command_line = list(map(str, command_line))

    print("Executing java:", " ".join(command_line))

    if mode == "raise" or mode == "return_code":
        # Guarded wait instead of a bare check_call: a JVM that stops accumulating
        # CPU time is terminated so the stage fails loudly rather than stalling the
        # pipeline indefinitely (issue #330). With the watchdog disabled
        # (java_hang_timeout_s: 0) this is behaviourally identical to check_call --
        # wait for the process, raise CalledProcessError on a non-zero return code.
        process = sp.Popen(command_line, cwd = cwd, stdout=stdout)
        return_code = process_watchdog.wait_with_hang_watchdog(
            process,
            hang_timeout_s = float(context.config(KEY_HANG_TIMEOUT)),
            min_cpu_seconds = float(context.config(KEY_HANG_MIN_CPU))
        )

        if not return_code == 0:
            raise sp.CalledProcessError(return_code, command_line)

        return return_code
    elif mode == "output":
        return sp.check_output(command_line, cwd = cwd)
    else:
        raise RuntimeError("Mode is expected to be one of 'raise', 'return_code' or 'output'")

#: ``Java version: 21.0.7, vendor: ...`` in the output of ``mvn -version``.
_MAVEN_JAVA_VERSION = re.compile(r"^\s*Java version:\s*(\d+)(?:\.(\d+))?", re.MULTILINE)
#: ``openjdk version "25.0.4.1" 2026-08-18 LTS`` and ``java version "1.8.0_292"`` in the output of ``java -version``.
_JAVA_VERSION = re.compile(r'\bversion\s+"(\d+)(?:\.(\d+))?')

def major_version(version_text):
    """Major Java version named in the output of ``java -version`` or ``mvn -version``.

    Maven's own version stands in the first line of ``mvn -version``, so the line ``Java version: ...`` is
    looked for first. The legacy scheme ``1.8.0_292`` means Java 8. Raises RuntimeError when the text
    names no Java version: a guess here would let a wrong JDK through to the Maven build.
    """
    for pattern in (_MAVEN_JAVA_VERSION, _JAVA_VERSION):
        found = pattern.search(version_text)
        if found:
            first, second = found.groups()
            return int(second) if first == "1" and second is not None else int(first)
    raise RuntimeError("Cannot read a Java version from this output of `java -version` / `mvn -version`: %r"
                       % version_text.strip()[:300])

def binary_version(context):
    """``(major version, path)`` of the Java that ``java.run`` starts: ``java_binary`` looked up on the PATH."""
    path = shutil.which(context.config("java_binary"))
    if path in ["", None]:
        raise RuntimeError("Cannot find Java binary at: %s" % context.config("java_binary"))
    return major_version(sp.check_output([path, "-version"], stderr = sp.STDOUT).decode("utf-8", "replace")), path

def validate(context):
    """Check the Java binary and include the watchdog's source in the stage cache identity (ADR-0136).

    The hang watchdog's code is hashed, so a code change to it re-executes this stage once. execute()
    writes nothing, so its output is identical; the stages downstream are spared by the content-addressed
    cache only where the re-executed parent reproduces its output byte for byte (not measured). The
    operational thresholds stay volatile config keys (ADR-0095), so tuning them still re-executes nothing.
    """
    major, path = binary_version(context)
    if major < 11:
        print("WARNING! A Java JDK of at least version 11 is recommended; %s is Java %d." % (path, major))

    return synpp_tokens.source_token(
        _HELPER_MODULES, _DEFERRED_HELPER_MODULE_NAMES,
        stage_label=__name__ + ".validate()")

def execute(context):
    pass
