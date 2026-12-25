"""Sphinx settings of the model handbook: Furo theme and MyST Markdown.

``python -m braunschweig.documentation handbook build`` copies this file beside the generated pages and runs Sphinx there;
the folder of this file holds no page that Sphinx could read.
"""
import json
from pathlib import Path

_build = json.loads((Path(__file__).parent / "build.json").read_text(encoding="utf-8"))

project = "eqasim-bs model handbook"
html_title = "eqasim-bs model handbook"
language = "en"
extensions = ["myst_parser", "braunschweig.documentation.handbook.sphinx_ext"]
handbook_commit = _build["commit"]
handbook_built = _build["built"]
handbook_data = _build["data"]

myst_enable_extensions = ["colon_fence"]
# The records and texts are common Markdown. These signs of MyST would hide a line that starts with "%", or turn a word in
# braces before code into a call; without them the page shows what was typed (see text.py for directives).
myst_disable_syntax = ["myst_line_comment", "myst_block_break", "myst_target", "myst_role", "footnote_def", "footnote_ref"]
myst_heading_anchors = 4
# The generator has resolved every link inside the site already (build.py), so Sphinx does not look them up again.
myst_all_links_external = True
# A record may show a block of code that is no valid JSON or YAML. It is shown without colors, which must not stop the build.
suppress_warnings = ["misc.highlighting_failure"]

html_theme = "furo"
html_static_path = ["_static"]
html_css_files = ["handbook.css"]
html_js_files = [("handbook.js", {"defer": "defer"}), ("quick.js", {"defer": "defer"})]
html_copy_source = False
html_show_sourcelink = False
html_show_sphinx = False
html_show_copyright = False
html_use_index = False
