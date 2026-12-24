"""The check of the built site in a browser: serve it on this computer and let ``docs/handbook/tests/browser.mjs`` use it.

What is checked on a page, and how, is defined in that script; this module chooses the pages and starts it with Node. The
start page and the first chapter are also opened from the disk, as in a site that was downloaded. Standard library only.
"""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import threading
import time
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterator

from braunschweig.documentation.handbook import HANDBOOK
from braunschweig.documentation.handbook.build import GENERATOR_ROOT, PAGES, page_kind

logger = logging.getLogger("braunschweig")

SCRIPT = GENERATOR_ROOT / HANDBOOK / "tests" / "browser.mjs"


class BrowserCheckError(RuntimeError):
    """The check could not run; the message says why and what to do."""


class _Files(SimpleHTTPRequestHandler):
    """The files of the site. The types are fixed, because Windows takes them from its registry, where a program may change them."""

    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml",
                      ".html": "text/html; charset=utf-8"}
    protocol_version = "HTTP/1.1"  # keeps connections open

    def log_message(self, format: str, *arguments: object) -> None:
        """Nothing: a file that is missing is reported by the browser."""


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # several pages load at the same time; with the default of 5, Windows refuses connections

    def handle_error(self, request: object, client_address: object) -> None:
        """Nothing: a browser drops a connection when it leaves a page. A file that did not arrive is reported by the browser."""


@contextmanager
def _served(site: Path) -> Iterator[str]:
    with _Server(("127.0.0.1", 0), partial(_Files, directory=str(site))) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}"
        finally:
            server.shutdown()


def _pages(site: Path, page: str | None) -> list[dict[str, str]]:
    if page is not None:
        path = page.strip("/").removesuffix(".html")
        if not (site / f"{path}.html").is_file():
            raise BrowserCheckError(f"the built site has no page '{path}': write its address inside the site, such as model/fleet")
        return [{"path": path, "kind": page_kind(path)}]
    listed = site.parent / PAGES
    if not listed.is_file():
        raise BrowserCheckError(f"{listed} is missing, which 'handbook build' writes beside the site: build the site again")
    return json.loads(listed.read_text(encoding="utf-8"))


def check_browser(site: Path, page: str | None = None, shots: Path | None = None) -> list[str]:
    """The problems of the pages of ``pages.json``, or of the one page with this address, at both window sizes.

    ``shots`` is a folder for a picture of each page. Raises ``BrowserCheckError`` if Node or the browser is missing.
    """
    node = shutil.which("node")
    if node is None:
        raise BrowserCheckError("there is no program 'node'. The check in the browser needs Node 20 or newer (https://nodejs.org) "
                                "and Chrome or Edge, or another browser of this kind named by HANDBOOK_BROWSER")
    pages = _pages(site, page)
    disk = [entry for entry in pages if entry["path"] == "index"] + [entry for entry in pages if entry["kind"] == "chapter"][:1]
    start = time.monotonic()
    with _served(site) as address:
        checks = [{"address": address, "pages": pages, "pictures": True}, {"address": site.resolve().as_uri(), "pages": disk}]
        request = {"checks": checks, "shots": str(shots.resolve()) if shots else None}
        done = subprocess.run([node, str(SCRIPT)], input=json.dumps(request), capture_output=True, encoding="utf-8", errors="replace", check=False)
    if done.returncode != 0:
        raise BrowserCheckError(f"the check in the browser could not run: {done.stderr.strip()}")
    logger.info("[handbook] %d page(s) used in the browser in %.0f s", len(pages), time.monotonic() - start)
    return json.loads(done.stdout)
