"""Tests for scripts/download_zensus_grid.py with a faked download; no network."""
import hashlib
import importlib.util
from pathlib import Path

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "download_zensus_grid.py"
_SPEC = importlib.util.spec_from_file_location("download_zensus_grid", _SCRIPT_PATH)
script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(script)

NOW, FORMER = b"packed again", b"former file with the same values"


def test_a_file_with_the_second_accepted_hash_is_kept_and_accepted(tmp_path, monkeypatch, capsys):
    artefact = {"url": "https://example.org/a.parquet", "name": "a.parquet", "min_size": 1,
                "sha256": hashlib.sha256(NOW).hexdigest(), "same_content": (hashlib.sha256(FORMER).hexdigest(),)}
    monkeypatch.setattr(script, "ARTEFACTS", (artefact,))
    served, asked = [NOW], []

    def fake_download(url, target):
        asked.append(url)
        target.write_bytes(served[0])
    monkeypatch.setattr(script, "download", fake_download)
    target = tmp_path / "a.parquet"
    arguments = ["--dest", str(tmp_path)]
    # A copy of the former file is there: nothing is fetched and it passes the check.
    target.write_bytes(FORMER)
    assert script.main(arguments) == 0
    assert asked == [] and target.read_bytes() == FORMER
    # Any other content is fetched again; a download with the second hash passes too.
    target.write_bytes(b"something else")
    served[0] = FORMER
    assert script.main(arguments) == 0
    assert len(asked) == 1
    served[0] = b"something else"
    target.unlink()
    assert script.main(arguments) == 3
    assert "mismatch" in capsys.readouterr().err
