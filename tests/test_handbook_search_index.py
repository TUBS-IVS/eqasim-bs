"""What the quick search finds, the data files of the site, and the command that uses the site in a browser.

The scripts themselves are tested with Node in ``docs/handbook/tests/*.test.mjs``, which the workflow of the handbook runs.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from braunschweig.documentation.handbook.build import PAGES, SOURCE, prepare, write_data
from braunschweig.documentation.handbook.cli import main
from braunschweig.documentation.handbook.search_index import KINDS, entries
from braunschweig.documentation.handbook.site import load_site
from tests.handbook_repository import repo, without_block  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
CSS = (REPO / "docs/handbook/static/handbook.css").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def site():
    return load_site(REPO, None, None, with_gaps=True)


@pytest.fixture
def site_folder(tmp_path):
    """A repository with nothing but a built site of one page."""
    folder = tmp_path / "docs/handbook/_build"
    (folder / "html").mkdir(parents=True)
    (folder / "html/index.html").write_text("<p>x</p>", encoding="utf-8")
    (folder / PAGES).write_text('[{"path": "index", "kind": "page"}]', encoding="utf-8")
    return tmp_path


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
    assert (entry.title, entry.technical, entry.state, entry.tone) == ("Cars of mid2023_b1", "The <b>fleet</b>", "not validated", "warn")
    assert entry.text == "Reads the survey in one step from local path."


def test_a_step_in_production_has_the_color_of_the_tables(repo):  # noqa: F811
    repo.record("stages", "braunschweig.synthesis.vehicles.cars.drive", production=False)
    tones = {entry.state: entry.tone for entry in entries(load_site(repo.root, None, None)) if entry.kind == "step"}
    assert tones == {"in production": "good", "not in production": "mute"}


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


# -- the check in the browser ------------------------------------------------------------------------------------------

def test_the_browser_opens_every_page_but_the_records_and_one_of_each_kind(repo):  # noqa: F811
    repo.record("features", "drive_assignment", description="A much longer description. " * 40)
    prepare(repo.root, repo.out(1), offline=True)
    pages = json.loads((repo.out(1) / PAGES).read_text("utf-8"))
    kinds = Counter(page["kind"] for page in pages)
    assert kinds == {"chapter": 15, "index": 7, "page": 1, "features": 1, "steps": 1, "data": 1, "runs": 1}
    assert {"path": "reference/features/drive_assignment", "kind": "features"} in pages  # the longest page of its kind


def test_a_missing_browser_is_an_error(site_folder, monkeypatch, capsys):
    monkeypatch.setenv("HANDBOOK_BROWSER", "no-such-browser")
    assert main(["check", "--browser"], site_folder) == 1 and "HANDBOOK_BROWSER" in capsys.readouterr().err


def test_a_page_that_does_not_exist_is_not_reported_as_correct(site_folder, capsys):
    assert main(["check", "--browser", "--page", "model/nowhere"], site_folder) == 1
    assert "model/nowhere" in capsys.readouterr().err


# -- page changes ------------------------------------------------------------------------------------------------------

def test_pages_fade_only_where_motion_is_welcome():
    assert "@view-transition" in CSS and "@view-transition" not in without_block(CSS, "@media (prefers-reduced-motion: no-preference)")
