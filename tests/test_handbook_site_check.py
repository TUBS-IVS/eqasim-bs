"""The checks of the built site: what a reader would stumble over, and what must not go online."""
from __future__ import annotations

import pytest

from braunschweig.documentation.handbook.site_check import problems

GOOD = """<!DOCTYPE html><html><head>
<link rel="canonical" href="https://tubs-ivs.github.io/eqasim-bs/index.html"><link rel="stylesheet" href="_static/a.css?v=1">
<script src="_static/a.js?v=2"></script></head><body>
<a href="#top">x</a><a href="model/fleet.html#step-drive">x</a><a href="model/">x</a><a href="#">x</a>
<a href="https://example.org/home/x">x</a>
<img src="data:image/png;base64,AAAA"><img src="_static/a%20b.svg"><svg><use href="#top"></use></svg>
<p id="top">spatial/home/locations.py, at_workplace/home/absent, 12@noon, actions/checkout@v4</p>
<p>\\frac{a}{b} \\d+\\.\\d+ A/B: x</p><code>[[n:cars]]</code><pre>[[fig:x]] :::</pre></body></html>"""


def site(folder, body: str):
    """A correct site of three pages with ``body`` added to its start page."""
    (folder / "_static").mkdir()
    (folder / "model").mkdir()
    for name in ("a.js", "a b.svg"):
        (folder / "_static" / name).write_text("", encoding="utf-8")
    (folder / "_static/a.css").write_text("@font-face { src: url(a.js) }", encoding="utf-8")
    (folder / "model/fleet.html").write_text('<h2 id="step-drive">x</h2><a href="../index.html#top">x</a>', encoding="utf-8")
    (folder / "model/index.html").write_text("<p>x</p>", encoding="utf-8")
    (folder / "index.html").write_text(GOOD.replace("</body>", f"{body}</body>"), encoding="utf-8")
    return folder


def test_a_correct_site_has_no_problems(tmp_path):
    assert problems(site(tmp_path, "")) == []


@pytest.mark.parametrize("html, words", [
    ('<a href="gone.html">x</a>', "dead link"), ('<a href="index.html#gone">x</a>', "missing anchor"),
    ('<a href="#gone">x</a>', "missing anchor"), ('<a href="Model/fleet.html">x</a>', "dead link"),
    ('<a href="/model/fleet.md">x</a>', "dead link"), ('<a href="../other.html">x</a>', "dead link"),
    ('<img src="_static/gone.svg">', "dead link"), ('<source srcset="_static/a.js, _static/gone.svg 2x">', "dead link"),
    ('<script src="https://cdn.example.org/x.js"></script>', "other server"), ('<img src="//cdn.example.org/x.png">', "other server"),
    ('<link rel="stylesheet" href="https://cdn.example.org/x.css">', "other server"),
    ('<iframe src="https://example.org"></iframe>', "other server"),
    ('<p style="background: url(https://example.org/a.png)">x</p>', "other server"),
    ('<style>@import "https://example.org/a.css";</style>', "other server"),
    ("<p>/home/somebody/run</p>", "home path"), ("<p>&#47;home&#47;some<wbr>body</p>", "home path"),
    ("<code>/home/<wbr>somebody</code>", "home path"), (r"<p>C:\Users\somebody</p>", "home path"),
    ('<p title="/home/somebody/run">x</p>', "home path"),
    (r"<p>\\files.example.org\share\x</p>", "network share"), (r"<p>\files.example.<wbr>org\share</p>", "network share"),
    (r"<code>\\server\share</code>", "network share"), (r"<p>X:\team\x.csv</p>", "network share"),
    ("<p>somebody@example.org</p>", "e-mail address"), ('<a href="mailto:somebody@example.org">x</a>', "e-mail address"),
    ("<p>[[n:cars]]</p>", "left over"), ("<p>[<em>[n:cars]</em>]</p>", "left over"), ("<p>::: hb-gap</p>", "left over"),
    ("<p>:::{container} hb-lead</p>", "left over"),
    ('<span class="hb-m" data-tex="x"></span>', "left over"), ('<a data-ref="/model/fleet">x</a>', "left over"),
    ("<p>[x](/model/fleet.md)</p>", "left over")])
def test_the_site_check_finds(tmp_path, html, words):
    found = problems(site(tmp_path, html))
    assert len(found) == 1 and words in found[0] and found[0].startswith("index.html: ")


def test_a_style_sheet_that_loads_from_another_server(tmp_path):
    folder = site(tmp_path, "")
    (folder / "_static/a.css").write_text("@font-face { src: url('https://example.org/a.woff') }", encoding="utf-8")
    found = problems(folder)
    assert len(found) == 1 and found[0].startswith("_static/a.css: ") and "other server" in found[0]


def test_an_empty_folder_is_no_site(tmp_path):
    found = problems(tmp_path)
    assert len(found) == 1 and "index.html" in found[0]
