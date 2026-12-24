"""The pages of the records: features, steps, data sets, decisions, runs, settings and known problems.

What matters most: text written by others (issues, git messages) appears exactly as typed and is never read as Markdown or
HTML, no page shows a path of a single machine, the name of the run server, a home path or an e-mail address, and every
link from one record page to another points to a page that exists. Each record has one address, and two records never
share one.
"""
from __future__ import annotations

import html
import re
from pathlib import Path

import pytest

from braunschweig.documentation.handbook.history import HistoryError
from braunschweig.documentation.handbook.issues import Issue
from braunschweig.documentation.handbook.record_pages import record_pages
from braunschweig.documentation.handbook.site import SiteError, load_site
from braunschweig.documentation.handbook.text import SERVER, first_sentence, inert, public, slug, table
from tests.handbook_repository import BASE_CONFIG, DELETE, repo  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
HOSTILE = '<script>alert(1)</script> [x](javascript:y) `a` {include}`b` **c** | #12 https://example.org'
NO_COMMENT = "No explanation is recorded for this setting."
#: A home path starts a path: ``spatial/home/locations.py`` and ``at_workplace/home/absent`` are no home paths.
LEAK = re.compile(r"(?<![\w.-])/home/\w|C:\\Users|[\w.+-]+@[\w-]+\.[a-z]{2,}")


def internal_links(text: str) -> set[str]:
    """The pages that a text links to: ``/a/b.md`` and ``data-ref="/a/b"`` become ``a/b``."""
    targets = re.findall(r"\]\((/[^)\s#]*)(?:#[^)\s]*)?\)", text) + re.findall(r'data-ref="(/[^"#]*)"', text)
    return {target.lstrip("/").removesuffix(".md") for target in targets}


def pages_of(repository, issues=None) -> dict:
    return {page.path: page for page in record_pages(load_site(repository.root, issues, None))}


@pytest.fixture(scope="module")
def site():
    return load_site(REPO, None, None)  # the real repository: no network, no issues, no Java history


@pytest.fixture(scope="module")
def real_pages(site):
    return list(record_pages(site))


# -- text written by others -------------------------------------------------------------------------------------------

def test_text_of_others_appears_as_typed():  # review focus 5
    assert html.unescape(inert(HOSTILE)) == HOSTILE
    assert re.fullmatch(r"(?:[\w ,;]|&#\d+;)*", inert(HOSTILE))


@pytest.mark.parametrize("text, shown", [(f"{SERVER}:/home/somebody/prod/run.yml", "run server"),
                                         (r"C:\Users\somebody\x.csv", "local path"), (f"a {SERVER} run", "a run server run")])
def test_machines_do_not_appear(text, shown):
    assert public(text) == shown


def test_the_problems_page_shows_an_issue_as_typed(repo):  # noqa: F811
    issue = Issue(number=12, title=HOSTILE, short=HOSTILE + "\nsecond line", steps=("braunschweig.synthesis.vehicles.cars.drive", HOSTILE),
                  labels=("area:fleet",))
    text = pages_of(repo, [issue])["reference/problems/index"].text
    assert inert(HOSTILE) in text
    assert not re.search(r"<script|\]\(javascript|`a`|\{include\}", text)
    assert "[#12](https://github.com/TUBS-IVS/eqasim-bs/issues/12)" in text  # the generator's own link, not the text's
    assert "/reference/steps/braunschweig-synthesis-vehicles-cars-drive.md" in text  # a step that exists is linked


def test_the_problems_page_says_when_issues_are_not_included(repo):  # noqa: F811
    text = pages_of(repo)["reference/problems/index"].text
    assert "not included in this build" in text
    assert "No known problems" not in text  # an unread list must never look like an empty one


def test_record_text_and_settings_pass_through_public(repo):  # noqa: F811
    leak = f"Read from {SERVER}:/home/somebody/x.csv and C:\\Users\\somebody\\y.csv by {SERVER}. Ask a.b@example.org."
    repo.record("features", "household_fleet", description=leak, notes=leak)
    repo.record("data", "mid2023_b1", title=f"Table on {SERVER}", notes=leak)
    repo.write("docs/runs/fleet-run.yml", (repo.root / "docs/runs/fleet-run.yml").read_text(encoding="utf-8") + f"notes: {leak}\n")
    repo.write("configs/base_bs.yml", BASE_CONFIG + "  java_home: /home/somebody/jdk\n")
    pages = pages_of(repo)
    assert [path for path, page in pages.items() if LEAK.search(page.text) or public(page.text) != page.text] == []
    assert "run server" in pages["reference/features/household_fleet"].text
    assert "local path" in pages["reference/settings/index"].text


# -- addresses and links in the real repository -----------------------------------------------------------------------

def test_every_record_has_one_address_and_every_link_a_page(site, real_pages):  # the real repository
    paths = {page.path for page in real_pages}
    assert len(paths) == len(real_pages) == len(site.context.features) + len(site.context.stages) + len(site.context.datasets) \
        + len(site.context.adrs) + len(site.context.manifests) + 7
    assert {target for page in real_pages for target in internal_links(page.text) if target.startswith("reference/")} <= paths


def test_chapters_are_linked_by_their_address(site, real_pages):
    chapters = {target for page in real_pages for target in internal_links(page.text) if target.startswith("model/")}
    assert chapters and chapters <= {f"model/{area}" for area in site.handbook.chapters}


def test_no_page_shows_a_home_path_or_an_address(real_pages):
    assert [page.path for page in real_pages if LEAK.search(page.text)] == []
    assert [page.path for page in real_pages if re.search(rf"(?<![\w./-]){SERVER}(?![\w/-])", page.text)] == []


def test_two_renders_are_identical(site, real_pages):
    assert [(page.path, page.text, page.indexed) for page in record_pages(site)] == [(page.path, page.text, page.indexed) for page in real_pages]


def test_decisions_and_runs_ask_not_to_be_indexed(real_pages):
    indexed = {page.path.split("/")[1] for page in real_pages if page.indexed and page.path.count("/") == 2 and not page.path.endswith("/index")}
    unindexed = {page.path.split("/")[1] for page in real_pages if not page.indexed}
    assert unindexed == {"decisions", "runs"} and indexed == {"features", "steps", "data"}


# -- the records of the small repository ------------------------------------------------------------------------------

def test_a_step_with_a_plain_title_and_one_without(repo):  # noqa: F811
    repo.record("stages", "braunschweig.synthesis.vehicles.cars.drive", plain_title=DELETE, plain_text=DELETE)
    repo.record("stages", "braunschweig.synthesis.vehicles.cars.household", plain_title="Owners of the cars")
    pages = pages_of(repo)
    plain = pages["reference/steps/braunschweig-synthesis-vehicles-cars-household"].text
    technical = pages["reference/steps/braunschweig-synthesis-vehicles-cars-drive"].text
    assert "The step cars and owners works on the household cars." in plain
    assert plain.startswith("# Owners of the cars\n\n:::{container} hb-subtitle\nCars and owners\n:::\n"), \
        "the technical title stands below the heading"
    assert technical.startswith("# Drive\n\n<span") and "hb-subtitle" not in technical, "a record without a plain title shows its title once"
    index = pages["reference/steps/index"].text
    assert index.index("Owners of the cars") < index.index("braunschweig.synthesis.vehicles.cars.household")
    assert 'class="hb-id"' in index and "::::{container} hb-filter" in index


def test_the_settings_page_has_value_comment_features_and_chapter(repo):  # noqa: F811
    repo.write("configs/base_bs.yml", "config:\n  # The cars are taken from the household of the survey.\n  vehicles_method: household\n"
                                      "  fleet_consistency_v2: true\n")
    repo.record("features", "household_fleet", production={"enabled": True, "flags": ["fleet_consistency_v2", "sampling_rate"]})
    text = pages_of(repo)["reference/settings/index"].text
    row = {key: next(line for line in text.splitlines() if f"`{key}`" in line)
           for key in ("vehicles_method", "fleet_consistency_v2", "sampling_rate")}
    assert "The cars are taken from the household of the survey." in row["vehicles_method"] and NO_COMMENT not in row["vehicles_method"]
    assert NO_COMMENT in row["fleet_consistency_v2"] and "`true`" in row["fleet_consistency_v2"]
    assert "(/reference/features/household_fleet.md)" in row["fleet_consistency_v2"] and "(/model/fleet.md)" in row["fleet_consistency_v2"]
    assert "`1.0`" in row["sampling_rate"], "a value of the overlay counts: the page shows the composed configuration"
    assert "working_directory" not in text, "only the settings of the config block"


def test_a_feature_shows_its_method_text_or_links_the_part(repo):  # noqa: F811
    repo.write("docs/features/method.md", "# Method of the feature\n\nThe owner is **copied** from the survey.\n\n## Detail\n\nMore.\n")
    repo.record("features", "household_fleet", detail_doc="docs/features/method.md")
    repo.record("features", "drive_assignment", detail_doc="docs/handbook/chapters/fleet/owner.md")
    pages = pages_of(repo)
    shown = pages["reference/features/household_fleet"].text
    assert "The owner is **copied** from the survey." in shown and "\n### Detail\n" in shown
    assert "# Method of the feature" not in shown, "the heading of the text is the title of the page"
    assert "(/model/fleet.md#step-owner)" in pages["reference/features/drive_assignment"].text


def test_the_download_instructions_are_linked_once_they_exist(repo):  # noqa: F811
    assert "DOWNLOADS.md" not in pages_of(repo)["reference/data/index"].text
    repo.write("docs/generated/DOWNLOADS.md", "# Downloads\n")
    assert "/docs/generated/DOWNLOADS.md)" in pages_of(repo)["reference/data/index"].text


def test_two_records_never_share_an_address(repo):  # noqa: F811
    for ident in ("a.b", "a-b"):
        repo.record("stages", ident)
    with pytest.raises(SiteError, match="a-b"):
        list(record_pages(load_site(repo.root, None, None)))


def test_the_history_is_read_only_when_a_page_needs_it(repo):  # noqa: F811
    repo.git("update-ref", "-d", "refs/remotes/origin/main")
    site = load_site(repo.root, None, None)
    assert list(record_pages(site))
    with pytest.raises(HistoryError):
        site.merges


# -- the small helpers ------------------------------------------------------------------------------------------------

def test_slug_first_sentence_and_table():
    assert slug("braunschweig.Data_Set 2") == "braunschweig-data_set-2"
    assert first_sentence("Reads the file `a. b` e.g. twice. Then it stops.") == "Reads the file `a. b` e.g. twice."
    assert first_sentence("word " * 100, limit=20).endswith(" …")
    assert table(["A", "B"], [["x|y", "two\nlines"]]) == "| A | B |\n|---|---|\n| x\\|y | two lines |\n"
