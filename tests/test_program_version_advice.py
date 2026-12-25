"""The start checks of the external programs advise a newer version only for an old one (#874).

The checks of osmconvert and osmosis used to warn on every machine with a recent program: osmconvert was asked
with ``-v``, which prints an error without a version, and osmosis was accepted only as 0.48. The check of Maven
looked for ``3.`` anywhere in the output, which also holds the version of Java, and missed Maven 4. The answers
below have the form of the real programs (osmconvert 0.8.10, osmosis 0.47 and 0.49.2, Maven 3.6.3).
"""
import subprocess

import pytest

import data.osm.osmosis as osmosis
import eqasim_common.data.osm.osmconvert as osmconvert
import matsim.runtime.java as java
import matsim.runtime.maven as maven


def _osmconvert_answer(version):
    return {
        "-v": b'osmconvert Error: use "-" to read from standard input or try:  osmconvert -h\n',
        "-h": f"\nosmconvert {version}  Parameter Overview\n(Please use  --help  to get more information.)\n".encode(),
    }


def _osmosis_answer(version):
    return {"-v": f"org.openstreetmap.osmosis.core.Osmosis run\nINFO: Osmosis Version {version}\n".encode()}


def _java_answer(version):
    return {"-version": f'openjdk version "{version}"\nOpenJDK Runtime Environment\n'.encode()}


def _maven_answer(version, java_version):
    return {"-version": (f"Apache Maven {version} (cecedd343002696d0abb50b32b541b8a6ba2883f)\n"
                         f"Maven home: /usr/share/maven\nJava version: {java_version}, vendor: Debian\n").encode()}


class _Context:
    def config(self, key):
        if key == "java_home":
            return ""
        return key.replace("_binary", "")


@pytest.mark.parametrize("module, answers, warns", [
    (osmconvert, _osmconvert_answer("0.8.10"), False),
    (osmconvert, _osmconvert_answer("0.7T"), True),
    (osmconvert, _osmconvert_answer("0.9"), False),
    (osmosis, _osmosis_answer("0.47"), True),
    (osmosis, _osmosis_answer("0.48.3"), False),
    (osmosis, _osmosis_answer("0.49.2"), False),
    (osmosis, {"-v": b"no version here\n"}, True),
    (java, _java_answer("25"), False),
    (java, {"-version": b'java version "1.8.0_292"\n'}, True),
    (maven, _maven_answer("3.6.3", "25.0.3"), False),
    (maven, _maven_answer("4.0.0", "25.0.3"), False),
    (maven, _maven_answer("2.2.1", "13.0.2"), True),
])
def test_only_an_old_program_is_warned_about(module, answers, warns, monkeypatch, capsys):
    monkeypatch.setattr(module.shutil, "which", lambda name: name)
    monkeypatch.setattr(subprocess, "check_output", lambda command, **_: answers[command[1]])

    module.validate(_Context())

    assert ("WARNING" in capsys.readouterr().out) is warns
