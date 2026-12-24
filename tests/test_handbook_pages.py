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
from types import SimpleNamespace

import pytest

from braunschweig.documentation.handbook.history import HistoryError
from braunschweig.documentation.handbook.issues import Issue
from braunschweig.documentation.handbook.record_pages import ADR_KIND, MEASURED, VALID, decision_kind, feature_status, flat, record_pages
from braunschweig.documentation.handbook.site import SiteError, load_site
from braunschweig.documentation.handbook.text import SERVER, Linker, cell, first_sentence, inert, public, slug, table
from braunschweig.documentation.schema import VALIDATION_STATES
from tests.handbook_repository import BASE_CONFIG, DELETE, DIRECTIVES, repo  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
HOSTILE = '<script>alert(1)</script> [x](javascript:y) `a` {include}`b` **c** | #12 https://example.org'
#: What MyST would run, hide or read as a file; in lists and quotes, unclosed, with blank lines inside.
MYST = """Before.

```{include} /etc/hosts
:literal:

inside one
```

~~~~{raw} html
inside two
~~~~

- ```{literalinclude} conf.py
  inside three
  ```

> ~~~{eval-rst}
> inside four
> ~~~

:::{admonition} Title
inside five
:::

(target)=
% inside six
+++
A {ref}`role`, a [^1] and [<b>words</b>](https://example.org).

[^1]: inside seven

""" + "\n\nBetween.\n\n".join(text.replace("<b>x</b>", "x") for text in DIRECTIVES)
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


def opens_a_directive(text: str) -> list[str]:
    """The lines of a page that could begin a directive, without those of the generator.

    Only a block of code that begins at the left edge surely holds what stands in it: a list or a quote can end before.
    """
    found, fence = [], ""
    for line in text.splitlines():
        if fence:
            fence = "" if line == fence else fence
        elif opening := re.match(r"(`{3,}|~{3,})(?!\s*\{)[^`]*$", line):
            fence = opening[1]
        elif re.match(r"[ \t>*+-]*(`{3,}|~{3,}|:{3,})\s*\{(?!container\} hb-)", line):
            found.append(line)
    return found


def test_markup_of_myst_in_a_record_or_a_decision_appears_as_typed(repo):  # noqa: F811
    repo.record("features", "household_fleet", title="```{include} /etc/hosts", plain_title=":::{include} /etc/hosts",
                plain_text="A {ref}`role` in a sentence.", description=MYST, validation={"state": "unvalidated", "runs": [], "note": MYST})
    repo.write("docs/decisions/ADR-0001-hostile.md", f"# ADR-0001 \u2014 {{include}}`x`\n\n- **Status:** accepted\n\n{MYST}")
    pages = pages_of(repo)
    for path in ("reference/features/household_fleet", "reference/decisions/adr-0001-hostile"):
        assert opens_a_directive(pages[path].text) == [], path
        shown = html.unescape(pages[path].text)
        for line in MYST.splitlines():  # the signs of a list or quote stand before the block of code that shows the fence
            assert line.lstrip(" ->") in shown, (path, line)
        assert "<b>" not in pages[path].text
    assert opens_a_directive("```{include} x") and opens_a_directive("> ~~~{raw} html"), "the test sees a directive"


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_a_block_of_code_in_a_list_or_a_table_becomes_code_in_the_line(fence):
    linker = Linker(SimpleNamespace(repo_root=".", features=[], stages=[], datasets=[], manifests=[], adrs=[]), "a" * 40)
    block = f"{fence}bash\nrun <x>\n  stop\n{fence}"
    assert linker.text([block, "next"]) == "- `run <x> stop`\n- next"
    assert linker.text({"first": f"Do:\n{block}"}) == "- **first:** Do: `run <x> stop`"
    assert cell(linker.markdown(block)) == flat(linker.markdown(block)) == "`run <x> stop`"


def test_code_in_a_record_stays_code(repo):  # noqa: F811
    code = "```bash\n# a comment\n\nrun <file> | sort  # {x}\n```"
    repo.record("features", "household_fleet", description=f"Run it:\n\n{code}\n\n| A | B |\n|---|---|\n| `a|<b>` | c |\n\nUse `<name>`.")
    text = pages_of(repo)["reference/features/household_fleet"].text
    assert code in text and "`<name>`" in text and "<b>" not in text


@pytest.mark.parametrize("text, shown", [
    (r"in \\files.example.org\share\team\x.csv.", "in local path."), (r"(\files.example.org\share\team)", "(local path)"),
    (r"in \\server\Urban Lab - Part 2 (UL)\data\x.csv and more", "in local path and more"),
    (r'{"path": "\\\\server\\share\\x"}', '{"path": "local path"}'), ("from X:/team/data/x.csv, once", "from local path, once"),
    (r"X:\team and Y:\data", "local path and local path"),
    (r"\frac{a}{b}\cdot c, \d+\.\d+ and https://example.org/x", r"\frac{a}{b}\cdot c, \d+\.\d+ and https://example.org/x")])
def test_network_shares_do_not_appear(text, shown):
    assert public(text) == shown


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


def test_every_state_of_validation_has_a_badge():
    assert set(VALID) == set(VALIDATION_STATES) and set(MEASURED) < set(VALID)
    assert "behavior validated" in feature_status({"lifecycle": "active", "validation": {"state": "behaviourally_validated"}})


def test_title_summary_and_steps_of_an_issue_stand_on_lines_of_their_own(repo):  # noqa: F811
    issue = Issue(number=12, title="A title", short="A summary", steps=("braunschweig.synthesis.vehicles.cars.drive",), labels=("area:fleet",))
    assert "A title<br>\n  A summary<br>\n  Steps: " in pages_of(repo, [issue])["reference/problems/index"].text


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


@pytest.mark.parametrize("status, kind", [
    ("accepted 2026-07-13. No output change. Supersedes the \"Phase 1\" clause in the feature.", "active"),
    ("active; the \"rejected: a static memory cap\" alternative is superseded by ADR-0126", "active"),
    ("active (its data source, the parquet of the old release, is superseded by ADR-0190; the strategy is unchanged)", "active"),
    ("accepted (quality A/B vs float reference PENDING)", "active"),
    ("accepted pending owner review at the PR; production flag ON", "active"),
    ("accepted; production flag ON; superseded in part by ADR-0140 (2026-10-08)", "superseded in part"),
    ("active (implemented); partly superseded by ADR-0152 (pt gates)", "superseded in part"),
    ("active on PR #77. Part A (the derived `other` potential) is SUPERSEDED by ADR-0190: the other", "superseded in part"),
    ("superseded by ADR-0139 (2026-09-30): the ring stays reproducible", "superseded"), ("**superseded** by ADR-0025", "superseded"),
    ("Implemented on the worktree; maintainer acceptance pending. Originally drafted as ADR-0121", "proposed"),
    ("proposed. The kind was chosen; the rest is confirmed by merging this record", "proposed"),
    ("rejected (design only; recommend formal close)", "rejected"), ("experimental, off in production", "experimental"),
    ("", "see text"), ("Option B, see the discussion of what was accepted", "see text")])
def test_the_first_word_of_a_status_decides(status, kind):
    assert decision_kind(status) == kind and kind in ADR_KIND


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
