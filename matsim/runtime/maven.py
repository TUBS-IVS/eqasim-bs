import subprocess as sp
import os, re, shutil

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

    ``run`` builds with it and ``version_output`` asks Maven for its version in it, so a check of that
    output sees the JDK the build will use. Raises RuntimeError when ``java_home`` does not exist.
    """
    build_env = dict(os.environ)
    java_home = context.config("java_home")
    if java_home:
        if not os.path.exists(java_home):
            raise RuntimeError("java_home does not exist: %s" % java_home)
        build_env["JAVA_HOME"] = java_home
        build_env["PATH"] = os.path.join(java_home, "bin") + os.pathsep + build_env.get("PATH", "")
    return build_env

def version_output(context):
    """Output of ``mvn -version`` in the build environment: Maven's version and the Java it runs on.

    Raises RuntimeError with Maven's own explanation when Maven cannot start, for example because
    JAVA_HOME names a folder that does not exist.
    """
    path = shutil.which(context.config("maven_binary"))
    if path in ["", None]:
        raise RuntimeError("Cannot find Maven binary at: %s" % context.config("maven_binary"))
    build_env = build_environment(context)
    try:
        return sp.check_output([path, "-version"], stderr = sp.STDOUT, env = build_env).decode("utf-8", "replace")
    except sp.CalledProcessError as error:
        raise RuntimeError(
            "Maven (%s) does not start. JAVA_HOME is %s and has to be the folder of an installed JDK "
            "(environment variable or config java_home). Maven says: %s" % (
                path, build_env.get("JAVA_HOME") or "not set", error.output.decode("utf-8", "replace").strip())
        ) from error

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
    # The output also names the version of Java, so only the number after "Apache Maven" counts.
    version = re.search(r"Apache Maven (\d+)", version_output(context))

    if version is None or int(version[1]) < 3:
        print("WARNING! Maven of at least version 3.x.x is recommended!")

def execute(context):
    pass
