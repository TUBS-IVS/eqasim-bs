import subprocess as sp
import os, re, shutil

import matsim.runtime.java as java

def configure(context):
    context.config("maven_binary", "mvn")
    context.config("maven_skip_tests", False)
    # Optional JDK home for the Maven build. Default "" inherits the process
    # environment. Set it when the build needs a JDK that is not the environment
    # default (the Java level the fork needs is checked in matsim.runtime.eqasim.validate).
    # When set, it is exported as JAVA_HOME (and prepended to PATH) for the Maven
    # subprocess only; see build_environment.
    context.config("java_home", "")

def build_environment(context):
    """Environment of every Maven subprocess: the process environment, with JAVA_HOME and the JDK's
    ``bin`` folder in front of PATH when ``java_home`` is configured.

    ``run`` builds with it and ``validate`` and ``java_version`` ask Maven for its version in it, so
    the check sees the JDK the build will use. Raises RuntimeError when ``java_home`` does not exist.
    """
    build_env = dict(os.environ)
    java_home = context.config("java_home")
    if java_home:
        if not os.path.exists(java_home):
            raise RuntimeError("java_home does not exist: %s" % java_home)
        build_env["JAVA_HOME"] = java_home
        build_env["PATH"] = os.path.join(java_home, "bin") + os.pathsep + build_env.get("PATH", "")
    return build_env

def _version_output(context):
    path = shutil.which(context.config("maven_binary"))
    if path in ["", None]:
        raise RuntimeError("Cannot find Maven binary at: %s" % context.config("maven_binary"))
    return sp.check_output([path, "-version"], stderr = sp.STDOUT, env = build_environment(context)).decode("utf-8", "replace")

def java_version(context):
    """``(major version, runtime path)`` of the Java that Maven runs on, from ``mvn -version`` in the build environment."""
    output = _version_output(context)
    runtime = re.search(r"^\s*Java version:.*?runtime:\s*(.+?)\s*$", output, re.MULTILINE)
    return java.major_version(output), runtime.group(1) if runtime else "unknown (not shown by mvn -version)"

def java_major_version(context):
    """The Java that Maven runs on, as a major version."""
    return java_version(context)[0]

def run(context, arguments = [], cwd = None):
    """
        This function calls Maven.
    """
    # Make sure there is a dependency
    context.stage("matsim.runtime.maven")

    if cwd is None:
        cwd = context.path()

    # Prepare temp folder
    temp_path = "%s/__java_temp" % context.path()
    if not os.path.exists(temp_path):
        os.mkdir(temp_path)

    vm_arguments = [
        "-Djava.io.tmpdir=%s" % temp_path
    ]

    if context.config("maven_skip_tests"):
        vm_arguments.append("-DskipTests=true")

    command_line = [
        shutil.which(context.config("maven_binary"))
    ] + vm_arguments + arguments

    return_code = sp.check_call(command_line, cwd = cwd, env = build_environment(context))

    if not return_code == 0:
        raise RuntimeError("Maven return code: %d" % return_code)

def validate(context):
    if not "3." in _version_output(context):
        print("WARNING! Maven of at least version 3.x.x is recommended!")

def execute(context):
    pass
