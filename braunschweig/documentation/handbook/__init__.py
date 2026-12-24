"""The model handbook: chapters, parts and pages below ``docs/handbook/``, and the checks of H1 to H6.

This module holds the paths, the addresses and the five groups of the start page. The other modules are
named in ``docs/codebase/notes/model-handbook.md``. Like the rest of ``braunschweig.documentation`` the package
imports the standard library and PyYAML only (``sphinx_ext.py`` and ``tables/`` are the two exceptions).
"""
from __future__ import annotations

#: The handbook folder, relative to the repository root.
HANDBOOK = "docs/handbook"
#: The facts of the README, which the handbook reads instead of repeating them.
README_FACTS = "docs/assets/readme/facts.json"
#: The pictures of the README, as ``<name>.svg``; a text can show one with ``[[picture:<name>]]``.
README_PICTURES = "docs/assets/readme"
REPO_URL = "https://github.com/TUBS-IVS/eqasim-bs"
JAVA_URL = "https://github.com/TUBS-IVS/eqasim-java-bs"
SITE_URL = "https://tubs-ivs.github.io/eqasim-bs/"

#: The groups of the start page, in the order they are shown.
GROUPS = ("Basis", "Population", "Locations", "Traffic", "Results")
