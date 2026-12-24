"""Tests for scripts/fetch_input_data.py, the helper that fetches the public inputs.

Every download goes to a local ``http.server`` in a thread: no test reaches the internet and no
real data record is read. The records are small dictionaries of the shape of the ``distribution``
block (``docs/codebase/notes/download-guide.md``).
"""
import hashlib
import http.server
import importlib.util
import shlex
import ssl
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

_SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "fetch_input_data.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("fetch_input_data", _SCRIPT_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules["fetch_input_data"] = module
    spec.loader.exec_module(module)
    return module


fetch = _load_script()

PAYLOAD = b"PK-fake-archive-" * 64
PAYLOAD_SHA = hashlib.sha256(PAYLOAD).hexdigest()


class _Handler(http.server.BaseHTTPRequestHandler):
    requests = []

    def log_message(self, *args):  # keep the test output quiet
        pass

    def do_GET(self):
        self.requests.append(self.path)
        if self.path == "/ok.zip":
            self._send(200, "application/zip", PAYLOAD)
        elif self.path == "/page.zip":
            self._send(200, "text/html; charset=utf-8", b"<html>please log in</html>")
        elif self.path == "/broken.zip":
            # Promise 1000 bytes, deliver 100, then drop the connection.
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", "1000")
            self.end_headers()
            self.wfile.write(b"x" * 100)
            self.wfile.flush()
            self.close_connection = True
        elif self.path == "/to-file.zip":
            self.send_response(302)
            self.send_header("Location", "file:///etc/passwd")
            self.send_header("Content-Length", "0")
            self.end_headers()
        else:
            self._send(404, "text/plain", b"not here")

    def _send(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def server():
    _Handler.requests = []
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(base=f"http://127.0.0.1:{httpd.server_address[1]}", requests=_Handler.requests)
    httpd.shutdown()
    httpd.server_close()


def _record(dataset="demo", url=None, save_as="eqasim-data/data/demo/ok.zip", sha=PAYLOAD_SHA, size=len(PAYLOAD),
            extra_steps=(), prepare=None):
    step = {"action": "Download the archive.", "save_as": save_as}
    if url is not None:
        step["file"] = url
    block = {"route": "download", "steps": [step, *extra_steps]}
    if sha is not None:
        block["version_used"] = {"label": "demo 2026", "files": [{"path": save_as, "sha256": sha, "bytes": size}]}
    if prepare is not None:
        block["prepare"] = prepare
    return {"dataset": dataset, "distribution": block}


def _no_part_files(folder):
    return not list(Path(folder).rglob("*.part"))


def test_download_creates_folders_and_reports_hash_and_size(server, tmp_path):
    record = _record(url=f"{server.base}/ok.zip", save_as="eqasim-data/data/deep/er/ok.zip")
    [result] = fetch.fetch_record(record, tmp_path)
    target = tmp_path / "deep" / "er" / "ok.zip"
    assert result.status == "downloaded"
    assert target.read_bytes() == PAYLOAD
    assert PAYLOAD_SHA in result.detail and str(len(PAYLOAD)) in result.detail
    assert _no_part_files(tmp_path)


@pytest.mark.parametrize("route,expected", [
    ("/page.zip", "web page"),     # 200 with text/html for a .zip
    ("/missing.zip", "404"),
    ("/broken.zip", "1000"),      # promised length, connection dropped half-way
    ("/to-file.zip", "file"),     # a redirect to a non-web address
])
def test_failed_download_leaves_no_target_and_no_part_file(server, tmp_path, route, expected, capsys):
    url = f"{server.base}{route}"
    record = _record(dataset="broken_one", url=url, sha=None)
    [result] = fetch.fetch_record(record, tmp_path)
    assert result.status == "failed"
    assert "broken_one" in result.detail and url in result.detail and expected in result.detail
    assert not (tmp_path / "demo" / "ok.zip").exists()
    assert _no_part_files(tmp_path)


def test_main_exits_1_when_a_download_failed(server, tmp_path, monkeypatch):
    _patch_context(monkeypatch, [_record(url=f"{server.base}/missing.zip")])
    assert fetch.main(["--data-path", str(tmp_path)]) == 1
    _patch_context(monkeypatch, [_record(url=f"{server.base}/ok.zip")])
    assert fetch.main(["--data-path", str(tmp_path)]) == 0


def test_other_version_is_kept_and_force_replaces_it(server, tmp_path):
    target = tmp_path / "demo" / "ok.zip"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"older delivery")
    record = _record(url=f"{server.base}/ok.zip")
    [result] = fetch.fetch_record(record, tmp_path)
    assert result.status == "other_version"
    assert target.read_bytes() == b"older delivery" and server.requests == []
    [forced] = fetch.fetch_record(record, tmp_path, force=True)
    assert forced.status == "downloaded" and target.read_bytes() == PAYLOAD


def test_present_file_with_the_recorded_hash_makes_no_request(server, tmp_path):
    target = tmp_path / "demo" / "ok.zip"
    target.parent.mkdir(parents=True)
    target.write_bytes(PAYLOAD)
    [result] = fetch.fetch_record(_record(url=f"{server.base}/ok.zip"), tmp_path)
    assert result.status == "present" and server.requests == []


def test_a_step_with_only_a_page_is_by_hand(tmp_path, capsys, monkeypatch):
    step = {"action": "Apply for the package.", "page": "https://example.org/apply", "save_as": "eqasim-data/data/by/hand"}
    record = {"dataset": "needs_person", "distribution": {"route": "apply", "steps": [step]}}
    [result] = fetch.fetch_record(record, tmp_path)
    assert result.status == "by_hand"
    _patch_context(monkeypatch, [record])
    assert fetch.main(["--data-path", str(tmp_path)]) == 0
    shown = capsys.readouterr().out
    assert "Apply for the package." in shown and "https://example.org/apply" in shown and "by/hand" in shown


def test_pipeline_filter_and_dry_run(server, tmp_path, monkeypatch, capsys):
    in_ipf = _record(dataset="ipf_table", url=f"{server.base}/ok.zip", save_as="eqasim-data/data/ipf/ok.zip")
    only_mid = _record(dataset="mid2023_b1", url=f"{server.base}/ok.zip", save_as="eqasim-data/data/mid/ok.zip")
    _patch_context(monkeypatch, [in_ipf, only_mid], readers={"ipf_table": ["simple_ipf_open", "popsim_mid"],
                                                              "mid2023_b1": ["popsim_mid"]})
    assert fetch.main(["--data-path", str(tmp_path), "--pipeline", "simple_ipf_open", "--dry-run"]) == 0
    shown = capsys.readouterr().out
    assert "ipf_table" in shown and "mid2023_b1" not in shown
    assert server.requests == [] and not any(tmp_path.iterdir())
    assert fetch.main(["--data-path", str(tmp_path), "--only", "nothing_like_it"]) == 2


@pytest.mark.parametrize("save_as", ["eqasim-data/data/../escape.zip", "elsewhere/ok.zip", "eqasim-data/data//abs/../../x"])
def test_a_path_that_leaves_the_data_folder_is_refused(server, tmp_path, save_as):
    data = tmp_path / "data"
    data.mkdir()
    [result] = _fetch_all(_record(url=f"{server.base}/ok.zip", save_as=save_as, sha=None), data)
    assert result.status == "failed" and "demo" in result.detail
    assert server.requests == [] and not (tmp_path / "escape.zip").exists()


@pytest.mark.parametrize("address", ["ftp://example.org/ok.zip", "file:///etc/passwd", "example.org/ok.zip"])
def test_only_http_and_https_addresses_are_fetched(tmp_path, address):
    [result] = fetch.fetch_record(_record(url=address, sha=None), tmp_path)
    assert result.status == "failed" and address in result.detail and "http" in result.detail
    assert _no_part_files(tmp_path)


def test_prepare_runs_only_when_every_file_is_there_and_without_a_shell(server, tmp_path, monkeypatch, capsys):
    marker = tmp_path / "marker.txt"
    code = "import pathlib, sys; pathlib.Path(sys.argv[1]).write_text(repr(sys.argv[2:]))"
    command = f"python -c {shlex.quote(code)} {shlex.quote(marker.as_posix())} a && b"
    data = tmp_path / "data"
    record = _record(url=f"{server.base}/ok.zip", prepare=command)
    _patch_context(monkeypatch, [record])
    # Without --prepare the command is only shown.
    (data / "demo").mkdir(parents=True)
    (data / "demo" / "ok.zip").write_bytes(PAYLOAD)
    assert fetch.main(["--data-path", str(data)]) == 0
    assert "&& b" in capsys.readouterr().out and not marker.exists()
    # A missing file: not run either, and the output says why.
    (data / "demo" / "ok.zip").unlink()
    assert fetch.main(["--data-path", str(data), "--prepare", "--dry-run"]) == 0
    assert not marker.exists()
    # All files there: the command is shown first, then run; "&&" is an argument, not an operator.
    (data / "demo" / "ok.zip").write_bytes(PAYLOAD)
    capsys.readouterr()
    assert fetch.main(["--data-path", str(data), "--prepare"]) == 0
    shown = capsys.readouterr().out
    assert "python -c" in shown
    assert marker.read_text() == "['a', '&&', 'b']"


def test_a_failing_prepare_command_fails_the_run(tmp_path, monkeypatch):
    target = tmp_path / "demo" / "ok.zip"
    target.parent.mkdir(parents=True)
    target.write_bytes(PAYLOAD)
    record = _record(url="http://127.0.0.1:9/ok.zip", prepare='python -c "raise SystemExit(3)"')
    _patch_context(monkeypatch, [record])
    assert fetch.main(["--data-path", str(tmp_path), "--prepare"]) == 1


# ---------------------------------------------------------------------------------------------- helpers

def _fetch_all(record, data):
    return fetch.fetch_record(record, data)


def _patch_context(monkeypatch, records, readers=None):
    """Replace the repository registries by ``records``; ``readers`` maps a dataset to its pipelines."""
    readers = readers or {record["dataset"]: ["popsim_mid", "popsim_open", "simple_ipf_open"] for record in records}
    pipelines = ("popsim_mid", "popsim_open", "simple_ipf_open")
    stages = [{"stage": f"reads_{dataset}", "inputs": [dataset]} for dataset in readers]
    nodes = {pipeline: {f"reads_{dataset}" for dataset, ways in readers.items() if pipeline in ways}
             for pipeline in pipelines}
    context = SimpleNamespace(datasets=records, stages=stages, pipeline_nodes=nodes)
    monkeypatch.setattr(fetch, "load_context", lambda: context)


def test_unreadable_system_certificates_lead_to_the_certifi_list_and_never_to_an_unchecked_connection(monkeypatch,
                                                                                                      capsys):
    certifi = pytest.importorskip("certifi")
    real, seen = ssl.create_default_context, []

    def broken_store(*args, cafile=None, **kwargs):
        seen.append(cafile)
        if cafile is None:
            raise ssl.SSLError("[ASN1: NOT_ENOUGH_DATA] not enough data")
        return real(*args, cafile=cafile, **kwargs)
    monkeypatch.setattr(ssl, "create_default_context", broken_store)
    fetch.tls_context.cache_clear()
    try:
        context = fetch.tls_context()
    finally:
        fetch.tls_context.cache_clear()
    assert seen == [None, certifi.where()]
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert "certifi" in capsys.readouterr().out
