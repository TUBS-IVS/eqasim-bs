"""What the quick search finds and the data files of the site.

The scripts themselves are tested with Node in ``docs/handbook/tests/*.test.mjs``, which the workflow of the handbook runs.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from braunschweig.documentation.handbook.build import SOURCE, prepare, write_data
from braunschweig.documentation.handbook.search_index import KINDS, entries
from braunschweig.documentation.handbook.site import load_site
from tests.handbook_repository import repo, without_block  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
CSS = (REPO / "docs/handbook/static/handbook.css").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def site():
    return load_site(REPO, None, None, with_gaps=True)


def index_of(target: Path) -> list[dict]:
    """The entries as the browser gets them, by the name that every page of the build carries."""
    name = json.loads((target / SOURCE / "build.json").read_text("utf-8"))["data"]["index"]
    written = (target / SOURCE / name).read_text("utf-8")
    return json.loads(re.fullmatch(r'hbData\("index",(.*)\);\n', written)[1])


def page_exists(repository, path: str) -> bool:
    page, _, anchor = path.partition("#")
    file = repository.out(1) / SOURCE / f"{page.removesuffix('.html')}.md"
    return page.endswith(".html") and file.is_file() and (not anchor or f'id="{anchor}"' in file.read_text("utf-8"))


# -- entries ---------------------------------------------------------------------------------------------------------

def test_everything_with_a_page_can_be_found(site):
    found = Counter(entry.kind for entry in entries(site))
    assert (found["chapter"], found["feature"], found["step"]) == (15, len(site.context.features), len(site.context.stages))
    assert (found["data"], found["decision"], found["run"]) == (len(site.context.datasets), len(site.context.adrs), len(site.context.manifests))
    assert found["setting"] > 0 and found["page"] > 0


def test_an_entry_leads_to_a_page_of_the_build(repo):  # noqa: F811
    repo.write("docs/handbook/pages/about.md", "---\ntitle: About\n---\nText.\n")
    repo.write("docs/decisions/ADR-0001-a-choice.md", "# ADR-0001 — A choice\n\n- **Status:** accepted\n")
    prepare(repo.root, repo.out(1), offline=True)
    found = entries(load_site(repo.root, None, None))
    assert {entry.kind for entry in found} == set(KINDS)
    assert [entry.path for entry in found if not page_exists(repo, entry.path)] == []
    assert len({entry.path for entry in found}) == len(found)


def test_an_entry_holds_plain_words(repo):  # noqa: F811
    repo.record("features", "household_fleet", plain_title="Cars of `mid2023_b1`", title="The <b>fleet</b>",
                plain_text="Reads [the survey](../data/x.yml) in **one** step from /home/somebody/data. A second sentence.")
    (entry,) = [entry for entry in entries(load_site(repo.root, None, None)) if entry.ident == "household_fleet"]
    assert (entry.title, entry.technical, entry.state) == ("Cars of mid2023_b1", "The <b>fleet</b>", "not validated")
    assert entry.text == "Reads the survey in one step from local path."


def test_the_index_of_one_chapter_holds_only_what_is_built(repo):  # noqa: F811
    prepare(repo.root, repo.out(1), area="fleet", offline=True)
    assert [entry["path"] for entry in index_of(repo.out(1))] == [
        "model/fleet.html", "model/fleet.html#step-owner", "model/fleet.html#step-drive", "index.html"]


# -- data files --------------------------------------------------------------------------------------------------------

def test_a_title_cannot_end_the_data_file(tmp_path):
    path = write_data(tmp_path, "index", [{"title": "</script>\u2028<b>"}])
    written = (tmp_path / path).read_text("utf-8")
    assert "</" not in written and "\u2028" not in written


def test_another_content_has_another_address(tmp_path):
    assert write_data(tmp_path, "index", [1]) != write_data(tmp_path, "index", [2])


# -- page changes ------------------------------------------------------------------------------------------------------

def test_pages_fade_only_where_motion_is_welcome():
    assert "@view-transition" in CSS and "@view-transition" not in without_block(CSS, "@media (prefers-reduced-motion: no-preference)")
