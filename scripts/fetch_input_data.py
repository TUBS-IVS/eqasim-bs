"""Fetch the public inputs of the model, as far as a program may, and list the rest for a person.

It reads the ``distribution`` block of the dataset records (``docs/registry/data/*.yml``, described in
``docs/codebase/notes/download-guide.md``). For every step with a ``file`` address it downloads the file to
``save_as``; every step without one is shown as work for a person (action, page, target). It never logs in
and sends nothing but a generic user agent. A file is written to ``<target>.part`` first and renamed only after
the status, the content type and the length have been checked, so a failed download leaves nothing behind.

Typical calls::

    python scripts/fetch_input_data.py --pipeline simple_ipf_open --dry-run
    python scripts/fetch_input_data.py --pipeline popsim_open --only regiostar
    python scripts/fetch_input_data.py --only regiostar --prepare

``--prepare`` runs the committed ``prepare`` command of a record once all files of the record are there. It
needs ``--only`` and the default data folder, which the commands name. The commands run after all downloads,
in the order in which ``--only`` names the datasets: name a dataset before the one that reads its result. It shows the command first and runs it
without a shell. Without ``--prepare`` the command is only shown.
The exit code is 1 when something failed, otherwise 0. Standard library, PyYAML and the documentation
package only; certifi is used where Python cannot read the certificates of the system.
"""
from __future__ import annotations

import argparse
import hashlib
import http.client
import os
import shlex
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Sequence

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from braunschweig.documentation import distribution, schema  # noqa: E402  (needs the repository on sys.path)

DEFAULT_DATA_PATH = "eqasim-data/data"
USER_AGENT = "eqasim-bs-fetch-input-data"
TIMEOUT_SECONDS = 60
_CHUNK_BYTES = 1 << 20
_WEB_PAGE_TYPES = ("text/html", "application/xhtml+xml")
_PAGE_SUFFIXES = (".html", ".htm")
_PYTHON_NAMES = ("python", "python3")

PRESENT, OTHER_VERSION, DOWNLOADED, BY_HAND, FAILED = "present", "other_version", "downloaded", "by_hand", "failed"


@dataclass(frozen=True)
class Result:
    """What happened to one step of one record (``status`` is one of the five constants above)."""

    dataset: str
    path: str
    status: str
    detail: str


class DownloadError(Exception):
    """A download that must not leave a file behind; the message is the reason."""


def _require_web_address(url: str) -> None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"only http and https addresses are fetched, not '{url}'")


class _WebOnlyRedirects(urllib.request.HTTPRedirectHandler):
    """Follow redirects, but only to http and https addresses (urllib would also follow ``ftp``)."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _require_web_address(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


@lru_cache(maxsize=1)
def tls_context() -> ssl.SSLContext:
    """The default TLS context; where Python cannot read the Windows certificate store, with certifi's list.

    Python 3.10 with OpenSSL 3.6 raises ``[ASN1: NOT_ENOUGH_DATA]`` for every certificate of that store. The server
    certificate is checked in both cases.
    """
    try:
        return ssl.create_default_context()
    except ssl.SSLError as error:
        try:
            import certifi
        except ImportError:
            raise error from None
        print(f"Note: Python cannot read the certificates of this system ({error}); using the list of certifi.")
        return ssl.create_default_context(cafile=certifi.where())


def use_readable_certificates() -> None:
    """Let every later ``urllib.request.urlopen``/``urlretrieve`` of this process use ``tls_context()``."""
    urllib.request.install_opener(
        urllib.request.build_opener(urllib.request.HTTPSHandler(context=tls_context())))


def download(url: str, target: Path) -> tuple:
    """Download ``url`` to ``target`` and return ``(sha256, bytes)``; raises ``DownloadError`` with the reason."""
    part = target.with_name(target.name + ".part")
    try:
        _require_web_address(url)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        # The https handler is there for an http address too: a redirect may lead to https.
        handlers = [_WebOnlyRedirects, urllib.request.HTTPSHandler(context=tls_context())]
        with urllib.request.build_opener(*handlers).open(request, timeout=TIMEOUT_SECONDS) as response:
            content_type = response.headers.get_content_type()
            if content_type in _WEB_PAGE_TYPES and target.suffix.lower() not in _PAGE_SUFFIXES:
                raise DownloadError(f"a web page ({content_type}) came instead of the file; the address "
                                     "probably needs a login or a click on a page")
            promised = response.headers.get("Content-Length")
            target.parent.mkdir(parents=True, exist_ok=True)
            digest, size = hashlib.sha256(), 0
            with open(part, "wb") as handle:
                for chunk in iter(lambda: response.read(_CHUNK_BYTES), b""):
                    handle.write(chunk)
                    digest.update(chunk)
                    size += len(chunk)
        if promised is not None and size != int(promised):
            raise DownloadError(f"the connection ended after {size} of {promised} bytes")
        if size == 0:
            raise DownloadError("the answer was empty")
        os.replace(part, target)
        return digest.hexdigest(), size
    except urllib.error.HTTPError as error:
        raise DownloadError(f"the server answered {error.code} {error.reason}") from error
    except urllib.error.URLError as error:
        raise DownloadError(f"no connection: {error.reason}") from error
    except http.client.HTTPException as error:
        raise DownloadError(f"the connection broke: {type(error).__name__}") from error
    except (OSError, ValueError) as error:
        raise DownloadError(str(error)) from error
    finally:
        if part.exists():
            part.unlink()


def _target_of(save_as: str, data_path: Path) -> Path:
    """The place of ``save_as`` below ``data_path``; a path that leaves the data folder is refused."""
    target = distribution.local_path(save_as, data_path)
    root = Path(data_path).resolve()
    if root != target.resolve() and root not in target.resolve().parents:
        raise ValueError(f"'{save_as}' leaves the data folder")
    return target


def _by_hand_detail(step: dict, target: Optional[str]) -> str:
    parts = [f"action: {step['action']}"]
    if step.get("page"):
        parts.append(f"page: {step['page']}")
    if target:
        parts.append(f"save to: {target}")
    return " | ".join(parts)


def _recorded_result(save_as: str, expected_files: dict, data_path: Path) -> List[Path]:
    """The recorded files, when ``save_as`` is not one of them and all of them are there; otherwise none."""
    if save_as in expected_files:
        return []
    paths = [distribution.local_path(path, data_path) for path in expected_files]
    return paths if all(path.is_file() for path in paths) else []


def _other_files(target: Path) -> List[Path]:
    """The files in the folder of ``target`` that have its suffix, without ``target`` itself."""
    if not target.parent.is_dir():
        return []
    return sorted(path for path in target.parent.iterdir()
                  if path.is_file() and path.suffix.lower() == target.suffix.lower() and path != target)


def _fetch_step(dataset: str, step: dict, expected_files: dict, label: str, newest_only: bool,
                data_path: Path, force: bool, dry_run: bool) -> Result:
    save_as, url = step.get("save_as"), step.get("file")
    target = None
    if save_as:
        try:
            target = _target_of(save_as, data_path)
        except ValueError as error:
            return Result(dataset, save_as, FAILED, f"{dataset}: {url or 'no address'}: {error}")
    shown = target.as_posix() if target else ""
    if not url:
        return Result(dataset, shown, BY_HAND, _by_hand_detail(step, shown))
    try:
        _require_web_address(url)
    except ValueError as error:
        return Result(dataset, shown, FAILED, f"{dataset}: {url}: {error}")
    if target.is_dir():
        return Result(dataset, shown, FAILED, f"{dataset}: {url}: the target is a folder, not a file")

    try:
        recorded = [] if force or target.exists() else _recorded_result(save_as, expected_files, data_path)
    except ValueError as error:
        return Result(dataset, shown, FAILED, f"{dataset}: {url}: {error}")
    others = _other_files(target) if step.get("only_file_in_folder") else []
    if recorded and all(other in recorded for other in others):
        names = ", ".join(path.as_posix() for path in recorded)
        return Result(dataset, shown, PRESENT, f"not downloaded, the recorded result is there: {names}")
    if others:  # also with --force: replacing the target would not remove the other file
        names = ", ".join(path.name for path in others)
        return Result(dataset, shown, OTHER_VERSION,
                      f"not downloaded: {names} lies in the folder, and the pipeline reads every "
                      f"{target.suffix} file there; remove one first")

    expected = expected_files.get(save_as)
    replacing = False
    if target.exists():
        if expected is not None:
            state = distribution.version_status(target, expected)
            if state == "same" and not force:
                return Result(dataset, shown, PRESENT, "same version as recorded")
            if state == "other_version" and not force:
                note = " (the provider offers only its newest version)" if newest_only else ""
                return Result(dataset, shown, OTHER_VERSION,
                              f"differs from the recorded version '{label}'{note}; kept, use --force to replace")
        elif not force:
            return Result(dataset, shown, PRESENT, "no recorded hash to compare; kept, use --force to replace")
        replacing = True
    verb = "replace" if replacing else "download"
    if dry_run:
        return Result(dataset, shown, DOWNLOADED, f"dry run, nothing written: would {verb} from {url}")
    print(f"[{dataset}] downloading {url}", flush=True)
    try:
        sha, size = download(url, target)
    except DownloadError as error:
        return Result(dataset, shown, FAILED, f"{dataset}: {url}: {error}")
    if expected is None:
        comparison = "no recorded hash to compare"
    elif sha.lower() == str(expected["sha256"]).lower():
        comparison = "same version as recorded"
    else:
        comparison = f"differs from the recorded version '{label}'; check before you rely on it"
    return Result(dataset, shown, DOWNLOADED, f"{size} bytes, sha256 {sha}; {comparison}")


def fetch_record(record: dict, data_path: Path, *, force: bool = False, dry_run: bool = False) -> List[Result]:
    """Handle every step of the ``distribution`` block of ``record``; one ``Result`` per step.

    A step with a ``file`` address is downloaded to ``save_as`` below ``data_path`` (a present file is kept when
    it is the recorded version, or when no hash is recorded; ``force`` replaces it). It is not downloaded when
    ``save_as`` is none of the recorded files and all of those are there (``force`` overrides this), or when the
    step says ``only_file_in_folder`` and another file of its suffix lies in the folder (``force`` does not). A
    step without an address is ``by_hand``. Nothing is written with ``dry_run``.
    """
    dataset = record["dataset"]
    block = record.get("distribution") or {}
    version = block.get("version_used") or {}
    expected_files = {entry["path"]: entry for entry in version.get("files") or []}
    return [_fetch_step(dataset, step, expected_files, version.get("label", ""), bool(version.get("newest_only")),
                        Path(data_path), force, dry_run)
            for step in block.get("steps") or []]


# ---------------------------------------------------------------------------------------------- prepare

def _missing_files(record: dict, data_path: Path) -> List[str]:
    missing = []
    for step in (record.get("distribution") or {}).get("steps") or []:
        if step.get("save_as") and not _target_of(step["save_as"], data_path).exists():
            missing.append(step["save_as"])
    return missing


def _recorded_output(record: dict, data_path: Path) -> List[str]:
    """The recorded files, when the ``prepare`` command has nothing to do; otherwise none.

    That is the case when every file of ``version_used`` is there with its recorded hash and at least one of them
    is not what a download step saves. A record that lists only its downloads says nothing about the output of the
    command.
    """
    block = record.get("distribution") or {}
    files = (block.get("version_used") or {}).get("files") or []
    downloads = {step.get("save_as") for step in block.get("steps") or [] if step.get("file")}
    if all(entry["path"] in downloads for entry in files):
        return []
    for entry in files:
        if distribution.version_status(distribution.local_path(entry["path"], data_path), entry) != "same":
            return []
    return [entry["path"] for entry in files]


def _run_prepare(record: dict, data_path: Path, run: bool, force: bool, dry_run: bool) -> Optional[Result]:
    """Show the ``prepare`` command of the record; with ``run`` and all files there, also run it.

    It is not run when the recorded result is there already (``_recorded_output``), unless ``force``.
    """
    dataset = record["dataset"]
    command = (record.get("distribution") or {}).get("prepare")
    if not command:
        return None
    print(f"[{dataset}] prepare command: {command}")
    if not run:
        print(f"[{dataset}] not run; use --only {dataset} --prepare once all files of the record are there")
        return None
    try:
        recorded = [] if force else _recorded_output(record, data_path)
        if recorded:
            print(f"[{dataset}] not run, the recorded result is there: {', '.join(recorded)}; "
                  "use --force to run the command")
            return None
        missing = _missing_files(record, data_path)
    except ValueError as error:
        return Result(dataset, "", FAILED, f"{dataset}: prepare: {error}")
    if missing:
        print(f"[{dataset}] not run, these files are not there yet: {', '.join(missing)}")
        return None
    if dry_run:
        print(f"[{dataset}] dry run: the command was not run")
        return None
    argv = shlex.split(command)
    if argv and argv[0] in _PYTHON_NAMES:
        argv[0] = sys.executable  # the interpreter that runs this helper, not whatever "python" is on the path
    try:
        code = subprocess.run(argv, cwd=REPO_ROOT, check=False).returncode  # no shell: an argument stays an argument
    except OSError as error:
        return Result(dataset, "", FAILED, f"{dataset}: prepare command '{command}': {error}")
    if code != 0:
        return Result(dataset, "", FAILED, f"{dataset}: prepare command '{command}' ended with exit code {code}")
    return None


# ---------------------------------------------------------------------------------------------- command line

def load_context():
    """The registries and stage graphs of this checkout (the facts ``distribution.pipelines_needing`` reads)."""
    return distribution.load_facts(str(REPO_ROOT))


def _print_table(results: List[Result], dry_run: bool) -> None:
    print()
    print("dataset | status | target | detail")
    for result in results:
        print(f"{result.dataset} | {result.status} | {result.path or '-'} | {result.detail}")
    count = {status: sum(1 for result in results if result.status == status)
             for status in (PRESENT, OTHER_VERSION, DOWNLOADED, BY_HAND, FAILED)}
    done = count[PRESENT] + (0 if dry_run else count[DOWNLOADED])
    would = f", {count[DOWNLOADED]} would be fetched" if dry_run else ""
    print(f"Done: {done}{would}. Other version kept: {count[OTHER_VERSION]}. "
          f"By hand: {count[BY_HAND]}. Failed: {count[FAILED]}.")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Fetch the public inputs of the model and list the rest.")
    parser.add_argument("--data-path", default=DEFAULT_DATA_PATH, help="data folder (default: %(default)s)")
    parser.add_argument("--pipeline", choices=schema.PIPELINES, help="only the datasets this pipeline reads")
    parser.add_argument("--only", nargs="+", metavar="ID", help="only these datasets")
    parser.add_argument("--dry-run", action="store_true", help="write nothing, show what would happen")
    parser.add_argument("--force", action="store_true", help="replace files that are present")
    parser.add_argument("--prepare", action="store_true",
                        help="run the prepare command of the datasets of --only once all their files are there")
    args = parser.parse_args(argv)
    data_path = Path(args.data_path)
    if args.prepare and not args.only:
        parser.error("--prepare needs --only: name the datasets whose command is to run")
    if args.prepare and data_path.resolve() != (REPO_ROOT / DEFAULT_DATA_PATH).resolve():
        parser.error(f"--prepare cannot be used with another --data-path: the commands name {DEFAULT_DATA_PATH} "
                     "(run it from the repository root)")

    try:
        context = load_context()
    except Exception as error:  # noqa: BLE001 - said once and the run stops: without the registries nothing is known
        print(f"cannot read the registries: {type(error).__name__}: {error}")
        return 2
    records = {record["dataset"]: record for record in context.datasets}
    unknown = [name for name in args.only or [] if name not in records]
    if unknown:
        print(f"unknown dataset(s): {', '.join(unknown)}; the records are in docs/registry/data/")
        return 2

    results: List[Result] = []
    without_block: List[str] = []
    fetched: List[str] = []
    for dataset in sorted(records):
        record = records[dataset]
        if args.only and dataset not in args.only:
            continue
        needing = distribution.pipelines_needing(dataset, context)
        if not args.only and not needing:
            continue  # a record no pipeline reads is no input a person has to get
        if args.pipeline and args.pipeline not in needing:
            continue
        if not record.get("distribution"):
            without_block.append(dataset)
            continue
        results.extend(fetch_record(record, data_path, force=args.force, dry_run=args.dry_run))
        fetched.append(dataset)

    # The commands run after all downloads and in the order of --only, because one can read the result of another.
    failed = {result.dataset for result in results if result.status == FAILED}
    named = {dataset: place for place, dataset in reversed(list(enumerate(args.only or [])))}
    for dataset in sorted(fetched, key=lambda name: (named.get(name, 0), name)):
        if dataset in failed:
            continue
        prepared = _run_prepare(records[dataset], data_path, args.prepare, args.force, args.dry_run)
        if prepared is not None:
            results.append(prepared)

    if without_block:
        print(f"No distribution block yet (nothing to fetch or show): {', '.join(without_block)}")
    _print_table(results, args.dry_run)
    return 1 if any(result.status == FAILED for result in results) else 0


if __name__ == "__main__":
    sys.exit(main())
