"""The start checks of osmconvert and osmosis read the version the installed program reports (#874).

Both checks used to warn on every machine with a recent program: osmconvert was asked with ``-v``, which prints
an error without a version, and osmosis was accepted only as 0.48. The answers below are those of the real
programs (osmconvert 0.8.10, osmosis 0.47 and 0.49.2).
"""
import subprocess

import pytest

import data.osm.osmosis as osmosis
import eqasim_common.data.osm.osmconvert as osmconvert


def _osmconvert_answer(version):
    return {
        "-v": b'osmconvert Error: use "-" to read from standard input or try:  osmconvert -h\n',
        "-h": f"\nosmconvert {version}  Parameter Overview\n(Please use  --help  to get more information.)\n".encode(),
    }


def _osmosis_answer(version):
    return {"-v": f"org.openstreetmap.osmosis.core.Osmosis run\nINFO: Osmosis Version {version}\n".encode()}


class _Context:
    def config(self, key):
        return key.replace("_binary", "")


@pytest.mark.parametrize("module, answers, warns", [
    (osmconvert, _osmconvert_answer("0.8.10"), False),
    (osmconvert, _osmconvert_answer("0.7T"), True),
    (osmosis, _osmosis_answer("0.47"), True),
    (osmosis, _osmosis_answer("0.48.3"), False),
    (osmosis, _osmosis_answer("0.49.2"), False),
])
def test_only_an_old_program_is_warned_about(module, answers, warns, monkeypatch, capsys):
    monkeypatch.setattr(module.shutil, "which", lambda name: name)
    monkeypatch.setattr(subprocess, "check_output", lambda command, **_: answers[command[1]])

    module.validate(_Context())

    assert ("WARNING" in capsys.readouterr().out) is warns
