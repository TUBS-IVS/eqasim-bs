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
    _default_data_path(monkeypatch, data)
    prepare = ["--data-path", str(data), "--only", "demo", "--prepare"]
    # Without --prepare the command is only shown.
    (data / "demo").mkdir(parents=True)
    (data / "demo" / "ok.zip").write_bytes(PAYLOAD)
    assert fetch.main(["--data-path", str(data)]) == 0
    assert "&& b" in capsys.readouterr().out and not marker.exists()
    # A missing file: not run either, and the output says why.
    (data / "demo" / "ok.zip").unlink()
    assert fetch.main([*prepare, "--dry-run"]) == 0
    assert not marker.exists()
    # All files there: the command is shown first, then run; "&&" is an argument, not an operator.
    (data / "demo" / "ok.zip").write_bytes(PAYLOAD)
    capsys.readouterr()
    assert fetch.main(prepare) == 0
    shown = capsys.readouterr().out
    assert "python -c" in shown
    assert marker.read_text() == "['a', '&&', 'b']"


def test_commands_run_after_all_downloads_in_the_order_of_only(server, tmp_path, monkeypatch):
    log = tmp_path / "log.txt"
    code = ("import pathlib, sys; there = sorted(p.name for p in pathlib.Path(sys.argv[2]).iterdir()); "
            "open(sys.argv[1], 'a').write(sys.argv[3] + ' ' + ','.join(there) + ';')")
    data = tmp_path / "data"
    records = [_record(dataset=name, url=f"{server.base}/ok.zip", save_as=f"eqasim-data/data/demo/{name}.zip",
                       prepare=" ".join(["python -c", shlex.quote(code), shlex.quote(log.as_posix()),
                                         shlex.quote((data / "demo").as_posix()), name]))
               for name in ("a", "b")]
    _patch_context(monkeypatch, records)
    _default_data_path(monkeypatch, data)
    assert fetch.main(["--data-path", str(data), "--only", "b", "a", "--prepare"]) == 0
    assert log.read_text() == "b a.zip,b.zip;a a.zip,b.zip;"


def test_a_failing_prepare_command_fails_the_run(tmp_path, monkeypatch):
    target = tmp_path / "demo" / "ok.zip"
    target.parent.mkdir(parents=True)
    target.write_bytes(PAYLOAD)
    record = _record(url="http://127.0.0.1:9/ok.zip", prepare='python -c "raise SystemExit(3)"')
    _patch_context(monkeypatch, [record])
    _default_data_path(monkeypatch, tmp_path)
    assert fetch.main(["--data-path", str(tmp_path), "--only", "demo", "--prepare"]) == 1


@pytest.mark.parametrize("arguments,message", [
    (["--prepare"], "--only"),
    (["--prepare", "--only", "demo", "--data-path", "somewhere/else"], "--data-path"),
])
def test_prepare_needs_named_datasets_and_the_default_data_folder(monkeypatch, capsys, arguments, message):
    _patch_context(monkeypatch, [_record(prepare='python -c "raise SystemExit(3)"')])
    with pytest.raises(SystemExit) as stopped:
        fetch.main(arguments)
    assert stopped.value.code == 2 and message in capsys.readouterr().err


def test_prepare_does_not_overwrite_a_recorded_result_unless_forced(server, tmp_path, monkeypatch, capsys):
    # The record lists the result of the command next to the download; with both as recorded nothing is to do.
    record = _record(url=f"{server.base}/ok.zip", prepare='python -c "raise SystemExit(3)"')
    record["distribution"]["version_used"]["files"].append(
        {"path": "eqasim-data/data/demo/built.csv", "sha256": PAYLOAD_SHA, "bytes": len(PAYLOAD)})
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "ok.zip").write_bytes(PAYLOAD)
    (tmp_path / "demo" / "built.csv").write_bytes(PAYLOAD)
    _patch_context(monkeypatch, [record])
    _default_data_path(monkeypatch, tmp_path)
    arguments = ["--data-path", str(tmp_path), "--only", "demo", "--prepare"]
    assert fetch.main(arguments) == 0
    shown = capsys.readouterr().out
    assert "not run" in shown and "demo/built.csv" in shown
    assert fetch.main([*arguments, "--force"]) == 1  # run, and the command fails
    # A result of another version is not the recorded one: the command runs.
    (tmp_path / "demo" / "built.csv").write_bytes(b"older")
    assert fetch.main(arguments) == 1


def test_no_download_when_the_recorded_result_is_there(server, tmp_path):
    # The recorded files are not what the step saves (a dated feed, a ring cut from a larger file).
    record = _record(url=f"{server.base}/ok.zip", save_as="eqasim-data/data/demo/source.zip", sha=None)
    record["distribution"]["version_used"] = {"label": "demo 2026", "files": [
        {"path": f"eqasim-data/data/demo/{name}", "sha256": PAYLOAD_SHA, "bytes": len(PAYLOAD)}
        for name in ("result.a", "result.b")]}
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "result.a").write_bytes(PAYLOAD)
    [incomplete] = fetch.fetch_record(record, tmp_path, dry_run=True)
    assert incomplete.status == "downloaded"  # one recorded file is missing, so the source is needed
    (tmp_path / "demo" / "result.b").write_bytes(PAYLOAD)
    for dry_run in (True, False):
        [result] = fetch.fetch_record(record, tmp_path, dry_run=dry_run)
        assert result.status == "present"
        assert "result.a" in result.detail and "result.b" in result.detail
    assert server.requests == []
    [forced] = fetch.fetch_record(record, tmp_path, force=True)
    assert forced.status == "downloaded" and (tmp_path / "demo" / "source.zip").read_bytes() == PAYLOAD


def test_a_second_file_of_the_same_suffix_stops_the_download_of_a_single_file_folder(server, tmp_path):
    record = _record(url=f"{server.base}/ok.zip", save_as="eqasim-data/data/gtfs/new.zip", sha=None)
    record["distribution"]["steps"][0]["only_file_in_folder"] = True
    record["distribution"]["version_used"] = {"label": "demo 2026", "files": [
        {"path": "eqasim-data/data/gtfs/dated.zip", "sha256": PAYLOAD_SHA, "bytes": len(PAYLOAD)}]}
    folder = tmp_path / "gtfs"
    folder.mkdir()
    (folder / "notes.txt").write_bytes(b"not read by the pipeline")
    # The recorded feed alone is the recorded result.
    (folder / "dated.zip").write_bytes(PAYLOAD)
    [recorded] = fetch.fetch_record(record, tmp_path)
    assert recorded.status == "present" and "dated.zip" in recorded.detail
    # Another feed next to it: the pipeline would merge both, also with --force.
    (folder / "other.ZIP").write_bytes(b"another feed")
    for options in ({}, {"force": True}, {"dry_run": True}):
        [result] = fetch.fetch_record(record, tmp_path, **options)
        assert result.status == "other_version" and "other.ZIP" in result.detail and "remove" in result.detail
    assert server.requests == [] and not (folder / "new.zip").exists()
    (folder / "other.ZIP").unlink()
    (folder / "dated.zip").unlink()
    [downloaded] = fetch.fetch_record(record, tmp_path)
    assert downloaded.status == "downloaded"
    [kept] = fetch.fetch_record(record, tmp_path)  # the target itself does not count as another file
    assert kept.status == "present"


def test_an_http_address_gets_the_certificate_context_too(server, tmp_path, monkeypatch):
    # A redirect may lead from http to https; the handler for it must already hold the readable certificates.
    used = []
    real = fetch.tls_context()
    monkeypatch.setattr(fetch, "tls_context", lambda: used.append(True) or real)
    fetch.download(f"{server.base}/ok.zip", tmp_path / "ok.zip")
    assert used


# ---------------------------------------------------------------------------------------------- helpers

def _default_data_path(monkeypatch, data):
    """``--prepare`` accepts only the default data folder; let ``data`` be that folder."""
    monkeypatch.setattr(fetch, "DEFAULT_DATA_PATH", str(data))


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
