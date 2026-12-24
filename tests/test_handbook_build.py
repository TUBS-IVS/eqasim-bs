"""The pages of the chapters and the build of the site up to the Markdown that Sphinx reads.

What matters most: a gap (a number without its source, a part with a broken head, a relation that no longer holds) is
visible in its place and stops nothing else, no mark ever appears as text, and nothing is claimed that this build did not
read (issues, merges). A folder that is no build of the handbook is never emptied.

Sphinx itself is not needed here. The one test that calls it is skipped where Sphinx is not installed, as in ``docs.yml``;
the workflow of the handbook builds the real site.
"""
from __future__ import annotations

import ast
import html
import json
import os
import random
import re
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from braunschweig.documentation.handbook import build
from braunschweig.documentation.handbook.build import MARKER, SOURCE, BuildError, Gap, prepare
from braunschweig.documentation.handbook.chapter_pages import chapter_page
from braunschweig.documentation.handbook.cli import main
from braunschweig.documentation.handbook.history import JAVA_REPOSITORY, HistoryError, Merge
from braunschweig.documentation.handbook.issues import Issue
from braunschweig.documentation.handbook.record_pages import container, flat
from braunschweig.documentation.handbook.site import load_site
from braunschweig.documentation.handbook.site_check import problems
from braunschweig.documentation.handbook.text import Linker, inert, shift_headings, table
from tests.handbook_repository import (CHAPTERS, DELETE, DIRECTIVES, DRIVE_PART, FLEET_CHAPTER, MANIFEST, OWNER_PART,  # noqa: F401
                                       TABLE, repo)

REPO = Path(__file__).resolve().parents[1]
DEFAULT_TARGET = "docs/handbook/_build"
CODE = "braunschweig/synthesis/vehicles/cars/household.py"
NOT_WRITTEN = "The explanation of this part of the model has not been written yet."


@pytest.fixture
def no_network(monkeypatch):
    def refuse(*arguments, **options):
        raise socket.gaierror("no network in this test")
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


def page(repository, path: str) -> str:
    """A page of the last build, as Sphinx reads it."""
    targets = [*repository.root.parent.glob("out-*"), repository.root / DEFAULT_TARGET]
    last = max((target for target in targets if (target / MARKER).is_file()),
               key=lambda target: (target / MARKER).stat().st_mtime_ns)
    return (last / SOURCE / f"{path}.md").read_text(encoding="utf-8")


def headings(text: str) -> list[str]:
    return re.findall(r"^#{1,6} (.+)$", text, re.M)


def section(text: str, title: str) -> str:
    """The text below a heading of level 2, up to the next one."""
    return text.partition(f"\n## {title}\n")[2].partition("\n## ")[0]


def lead_of(text: str) -> str:
    return text.partition("\n## ")[0]


def gaps(prepared) -> list[tuple[str, str]]:
    return [(gap.page, gap.part) for gap in prepared.gaps]


def files_of(target: Path) -> dict[str, bytes]:
    return {path.relative_to(target).as_posix(): path.read_bytes() for path in sorted(target.rglob("*")) if path.is_file()}


def append(repository, path: str, text: str) -> None:
    repository.write(path, (repository.root / path).read_text(encoding="utf-8") + text)


# -- the page of a chapter -------------------------------------------------------------------------------------------

def test_the_outline_of_a_written_chapter(repo):  # noqa: F811
    prepared = prepare(repo.root, repo.out(1), offline=True)
    assert headings(page(repo, "model/fleet")) == [
        "Vehicle fleet", "Purpose and scope", "Methodology", "1. Cars and owners", "2. Drive", "Settings", "Assumptions",
        "Comparison with the input data", "Limitations", "Known problems and planned work", "Features, steps and data", "History"]
    assert prepared.gaps == ()


def test_the_generated_parts_of_a_written_chapter(repo):  # noqa: F811
    prepare(repo.root, repo.out(1), offline=True)
    text = page(repo, "model/fleet")
    lead = lead_of(text)
    assert "1,100,608" in html.unescape(lead) and f"/blob/{repo.head()}/{MANIFEST}" in lead  # the number leads to its source
    assert re.findall(r"<b>(\d+)</b><span>([^<]+)</span>", lead) == [
        ("2", "parts"), ("2", "data sets"), ("2", "active features"), ("0", "features measured against a reference")]
    assert 'id="step-owner"' in text and 'id="step-drive"' in text
    settings = section(text, "Settings")
    assert "`true`" in settings and "Number, type and age are determined consistently for each household." in settings
    assert "(#step-owner)" in settings and "../reference/settings/index.html#setting-fleet_consistency_v2" in settings
    records = section(text, "Features, steps and data")
    for name in ("features/household_fleet", "features/drive_assignment", "steps/braunschweig-synthesis-vehicles-cars-drive",
                 "data/kba_registrations"):
        assert f"(../reference/{name}.html)" in records
    assert "not validated" in records and "The feature household fleet is part of the fleet." in records


def test_the_headline_number_stands_first_in_the_strip(repo):  # noqa: F811
    repo.replace(FLEET_CHAPTER, "comparison: input\n", "comparison: input\nheadline: {number: cars, label: household cars}\n")
    lead = lead_of(chapter_page(load_site(repo.root, None, None), "fleet").text)
    strip = lead[lead.index('<div class="hb-strip'):]
    assert re.search(r"^<div[^>]*><div><b><a [^>]*>1,100,608</a></b><span>household cars</span></div>", strip)


def test_an_unwritten_chapter_says_so_and_shows_the_lists(repo):  # noqa: F811
    prepare(repo.root, repo.out(1), offline=True)
    text = page(repo, "model/home")
    assert f"{NOT_WRITTEN} The following lists are generated from the records." in text
    assert headings(text) == ["Chapter home", "Settings", "Known problems and planned work", "Features, steps and data", "History"]


def test_neighbours_come_from_the_production_graph(repo):  # noqa: F811
    repo.record("stages", "a.home", layer="home")
    site = load_site(repo.root, None, None)
    site.context.snapshots["production"] = {"edges": [["a.home", "braunschweig.synthesis.vehicles.cars.drive"]]}
    assert "This part of the model builds on the chapter [Chapter home](/model/home.md)." in chapter_page(site, "fleet").text
    assert "used in the chapter [Vehicle fleet](/model/fleet.md)" in chapter_page(site, "home").text


def test_an_issue_stands_in_its_chapter_as_typed(repo):  # noqa: F811
    issues = [Issue(12, "<b>Drive</b> [x](javascript:y) of /home/somebody/run", "The *share* is wrong.", (), ("area:fleet",)),
              Issue(13, "Other", None, (), ("area:home",))]
    text = section(chapter_page(load_site(repo.root, issues, None), "fleet").text, "Known problems and planned work")
    assert inert("<b>Drive</b> [x](javascript:y) of local path") in text and inert("The *share* is wrong.") in text
    assert "issues/12" in text and "issues/13" not in text


def test_issues_that_were_not_read_are_not_reported_as_none(repo):  # noqa: F811
    title = "Known problems and planned work"
    assert "not included in this build" in section(chapter_page(load_site(repo.root, None, None), "fleet").text, title)
    other = [Issue(1, "Other", None, (), ("area:home",))]
    text = section(chapter_page(load_site(repo.root, other, None), "fleet").text, title)
    assert "not included" not in text and "No open issue" in text


# -- state of the text and history -----------------------------------------------------------------------------------

def test_the_state_of_the_text_names_the_open_merges(repo):  # noqa: F811
    lead = lead_of(chapter_page(load_site(repo.root, None, None), "fleet").text)
    assert "The text was written against the code of" in lead and repo.start[:9] in lead and "All later merges" in lead
    repo.merge(870, {CODE: "x = 1\n"})
    repo.merge(871, {"docs/other.md": "text\n"})
    repo.merge(872, {CODE: "x = 2\n"}, "Handbook-checked: fleet")
    repo.merge(873, {CODE: "x = 3\n"})
    lead = lead_of(chapter_page(load_site(repo.root, None, None), "fleet").text)
    assert "2 merges" in lead and re.findall(r"\[#(\d+)\]\((\S+)\)", lead) == [
        (number, f"https://github.com/TUBS-IVS/eqasim-bs/pull/{number}") for number in ("873", "870")]


def test_squash_merges_are_read_with_network_and_counted_without(repo, monkeypatch, capsys):  # noqa: F811
    for number, message in ((870, "Change"), (871, "Change\n\nHandbook-checked: fleet"), (872, "Read\n\nHandbook-checked: fleet #870")):
        repo.branch(f"b{number}", {CODE: f"x = {number}\n"} if number != 872 else {"docs/other.md": "x"}, message)
        repo.squash(number, f"b{number}")
    prepare(repo.root, repo.out(1), offline=True)
    lead = lead_of(page(repo, "model/fleet"))
    assert "2 merges that concern this chapter are not reflected" in lead
    assert "The commit messages of 3 squash merges were not read in this build" in lead
    monkeypatch.setattr(build, "fetch_open_issues", lambda token: [Issue(1, "Other", None, (), ("area:home",))])
    prepare(repo.root, repo.out(2))
    lead = lead_of(page(repo, "model/fleet"))
    assert "All later merges that concern this chapter are reflected in it." in lead and "were not read" not in lead
    repo.git("config", "remote.origin.url", (repo.root / "gone").as_uri())
    assert main(["build", "--pages-only"], repo.root) == 1 and not (repo.root / DEFAULT_TARGET).exists()
    message = capsys.readouterr().err
    assert "cannot be read from origin" in message and "--offline" in message


def test_the_history_lists_the_last_ten_merges_of_the_chapter(repo):  # noqa: F811
    for number in range(901, 913):
        repo.merge(number, {CODE: f"x = {number}\n"})
    repo.merge(950, {"docs/other.md": "text\n"})
    table = section(chapter_page(load_site(repo.root, None, None), "fleet").text, "History")
    assert re.findall(r"\[#(\d+)\]", table) == [str(number) for number in range(912, 902, -1)]


def test_the_title_of_a_merge_appears_as_typed(repo):  # noqa: F811
    repo.write(CODE, "x = 1\n")
    repo.git("commit", "-q", "-a", "-m", "Set `a` | <b> {include}`x` (#77)")
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert inert("Set `a` | <b> {include}`x`") in section(chapter_page(load_site(repo.root, None, None), "fleet").text, "History")


def write_matsim(repository, **head: str) -> None:
    """Give the chapter matsim the text of fleet, without parts and numbers."""
    body = (repository.root / FLEET_CHAPTER).read_text(encoding="utf-8").partition("\n---\n")[2].replace("[[n:cars]]", "many")
    lines = "".join(f"{key}: {value}\n" for key, value in {"written_against": repository.start, **head}.items())
    path = f"{CHAPTERS}/matsim/chapter.md"
    old = (repository.root / path).read_text(encoding="utf-8")
    assert old.endswith("\n---\n")
    repository.write(path, f"{old[:-len('---' + chr(10))]}{lines}---\n{body}")


def test_the_chapter_matsim_says_whether_the_java_code_is_included(repo):  # noqa: F811
    write_matsim(repo, written_against_java="a" * 40)
    lead = lead_of(chapter_page(load_site(repo.root, None, None), "matsim").text)
    assert f"The merges of the Java code ({JAVA_REPOSITORY}) are not included in this build" in lead
    assert "All later merges of this repository" in lead  # and not "all later merges"
    java = [Merge("b" * 40, "2026-12-20T10:00:00", 70, "Faster router", ("core/src/main/A.java",), (), (), JAVA_REPOSITORY)]
    lead = lead_of(chapter_page(load_site(repo.root, None, java), "matsim").text)
    assert "1 merge " in lead and f"[{JAVA_REPOSITORY}#70](https://github.com/TUBS-IVS/{JAVA_REPOSITORY}/pull/70)" in lead
    assert "not included" not in lead


def test_the_java_merges_are_read_for_a_written_chapter(repo, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(build, "fetch_open_issues", lambda token: [Issue(1, "Other", None, (), ("area:home",))])
    monkeypatch.setattr(build, "java_merges_of", lambda chapter: asked.append(chapter.written_against_java) or [])
    prepare(repo.root, repo.out(1))
    assert asked == []  # matsim has no text yet
    write_matsim(repo, written_against_java="a" * 40)
    prepare(repo.root, repo.out(2))
    assert asked == ["a" * 40] and "not included" not in lead_of(page(repo, "model/matsim"))
    prepare(repo.root, repo.out(3), offline=True)
    assert asked == ["a" * 40] and "not included in this build" in lead_of(page(repo, "model/matsim"))


# -- gaps ------------------------------------------------------------------------------------------------------------

def test_a_missing_number_leaves_a_visible_gap_and_nothing_else(repo):  # noqa: F811  review focus 4
    complete = prepare(repo.root, repo.out(1), offline=True)
    repo.replace(TABLE, "03103000", "03103999")
    prepared = prepare(repo.root, repo.out(2), offline=True)
    assert gaps(prepared) == [("model/fleet", "drive")]
    assert "number missing" in page(repo, "model/fleet") and prepared.pages == complete.pages
    before, after = files_of(repo.out(1) / SOURCE), files_of(repo.out(2) / SOURCE)
    assert [name for name in before if before[name] != after[name]] == ["model/fleet.md"]
    assert page(repo, "model/fleet").count("hb-gap") == 1


def test_a_relation_that_no_longer_holds_comments_its_sentence(repo):  # noqa: F811
    sentence = "In Wolfsburg, [[n:ev_share]] of the cars are battery-electric."
    repo.part("fleet", "drive", relations=[{"holds": "ev_share > 0.03", "sentence": sentence}])
    assert prepare(repo.root, repo.out(1), offline=True).gaps == ()
    repo.replace(TABLE, "03103000,0.04", "03103000,0.02")
    assert gaps(prepare(repo.root, repo.out(2), offline=True)) == [("model/fleet", "drive")]
    text = page(repo, "model/fleet")
    start = text.index("2. Drive")
    note = re.search(r"::: ?\{container\} hb-gap\n(.*)\n:::", text[start:])
    assert "no longer" in note[1] and "2.0 %" in html.unescape(re.sub("<[^>]*>", "", note[1]))
    assert "[[" not in text and "hb-gap" not in text[:start]


def test_a_part_with_a_broken_head_is_a_gap_and_the_others_stay(repo):  # noqa: F811
    append(repo, OWNER_PART, "\nThe drive follows (see [Drive](drive.md) and [the drive](#step-drive)).\n")
    prepare(repo.root, repo.out(1), offline=True)
    assert "[Drive](#step-drive) and [the drive](#step-drive)" in page(repo, "model/fleet")
    repo.replace(DRIVE_PART, "title: Drive", "titel: Drive")
    prepared = prepare(repo.root, repo.out(2), offline=True)
    text = page(repo, "model/fleet")
    assert gaps(prepared) == [("model/fleet", "drive")]
    assert "1. Cars and owners" in headings(text) and "2. Drive" not in headings(text)
    assert re.search(r"hb-gap\n.*`drive`", section(text, "Methodology"))
    assert "(see Drive and the drive)" in text


def test_gaps_in_the_head_of_a_chapter_and_two_in_one_chapter(repo):  # noqa: F811
    complete = prepare(repo.root, repo.out(1), offline=True)
    repo.replace(TABLE, "03103000", "03103999")
    repo.replace(MANIFEST, "1100608", "many")
    prepared = prepare(repo.root, repo.out(2), offline=True)
    assert sorted(gaps(prepared)) == [("model/fleet", ""), ("model/fleet", "drive")]
    assert page(repo, "model/fleet").count("number missing") == 2 and prepared.pages == complete.pages
    repo.replace(f"{CHAPTERS}/home/chapter.md", "card: The area home in short", "card: The 12 homes")
    prepared = prepare(repo.root, repo.out(3), offline=True)
    assert ("model/home", "") in gaps(prepared) and "hb-gap" in page(repo, "model/home")


def test_a_chapter_with_a_broken_head_leaves_a_complete_site(repo):  # noqa: F811
    complete = prepare(repo.root, repo.out(1), offline=True)
    repo.replace(FLEET_CHAPTER, "title: Vehicle fleet", "titel: Vehicle fleet")
    prepared = prepare(repo.root, repo.out(2), offline=True)
    assert gaps(prepared) == [("model/fleet", "")] and prepared.pages == complete.pages
    text = page(repo, "model/fleet")
    assert "hb-gap" in text and "features/household_fleet.html" in text and NOT_WRITTEN not in text
    assert "model/fleet" in page(repo, "index")  # still in the menu


def test_a_build_with_gaps_ends_with_three(repo, no_network):  # noqa: F811
    repo.replace(FLEET_CHAPTER, "title: Vehicle fleet", "titel: Vehicle fleet")
    assert main(["build", "--pages-only", "--offline"], repo.root) == 3
    listed = json.loads((repo.root / DEFAULT_TARGET / "gaps.json").read_text(encoding="utf-8"))
    assert [(gap["page"], gap["part"]) for gap in listed] == [("model/fleet", "")] and "titel" in listed[0]["message"]


@pytest.mark.parametrize("change, page_with_gap, part, words", [
    (lambda r: r.part("fleet", "owner", steps=["braunschweig.synthesis.vehicles.cars.household", "nope"]), "model/fleet", "owner",
     "'steps' names 'nope'"),
    (lambda r: append(r, DRIVE_PART, "\nThe `nonsense_word` of the drive.\n"), "model/fleet", "drive", "nonsense_word"),
    (lambda r: r.part("fleet", "owner", features=[]), "model/fleet", "", "the active feature 'household_fleet' belongs to no part"),
    (lambda r: r.record("features", "household_fleet", plain_title=DELETE, plain_text=DELETE), "model/fleet", "",
     "docs/registry/features/household_fleet.yml"),
    (lambda r: r.record("data", "kba_registrations", licensing={"license": "paid", "restricted": True, "redistribution": "forbidden"}),
     "model/fleet", "", "docs/handbook/data/fleet_districts.yml"),
    (lambda r: r.write("docs/handbook/data/other.csv", "a,b\n1,2\n"), "index", "", "docs/handbook/data/other.csv: the table has no record"),
])
def test_what_h3_to_h5_find_is_a_gap_on_its_page(repo, change, page_with_gap, part, words):  # noqa: F811
    change(repo)
    prepared = prepare(repo.root, repo.out(1), offline=True)
    assert [(gap.page, gap.part) for gap in prepared.gaps] == [(page_with_gap, part)] and words in prepared.gaps[0].message
    shown = html.unescape(lead_of(page(repo, page_with_gap)))
    assert "hb-gap" in shown and words in shown


# -- marks -----------------------------------------------------------------------------------------------------------

def drive_text(repository, text: str) -> tuple[str, tuple[Gap, ...]]:
    """The part ``drive`` on the page after ``text`` was added to it, and the gaps of the site."""
    append(repository, DRIVE_PART, f"\n{text}\n")
    prepared = prepare(repository.root, repository.out(1), offline=True)
    chapter = page(repository, "model/fleet")
    return chapter[chapter.index("2. Drive"):].partition("\n## ")[0], prepared.gaps


def formulas(text: str) -> list[tuple[str, str]]:
    return [(kind, html.unescape(tex)) for kind, tex in re.findall(r'class="hb-(eq|m)" data-tex="([^"]*)"', text)]


def test_formulas_reach_the_page_as_typed(repo):  # noqa: F811
    text, found = drive_text(repo, r"With [[m: P(a|b) < 1]] we get" + "\n" + r"[[eq: x_{a} * y_{b} < <ev_share> \mid |z|]]"
                             + "\nas *shown*.\n\n| A | B |\n|---|---|\n| [[m: a|b]] | c |")
    assert found == ()
    assert formulas(text) == [("m", "P(a|b) < 1"), ("eq", r"x_{a} * y_{b} < 4.0 \% \mid |z|"), ("m", "a|b")]
    assert re.search(r"\n\n<div class=\"hb-eq\"[^\n]*</div>\n\nas \*shown\*", text)  # the text behind stays Markdown
    assert text.rstrip().splitlines()[-1].count("|") == 3  # no sign of the formula splits the row of a table


def test_tables_are_numbered_and_referred_to(repo):  # noqa: F811
    append(repo, OWNER_PART, "\n[[t:cars]] and [[t:drives]] show it.\n\n[[tab:cars|Cars, by <owner>.]]\n\n| A |\n|---|\n| b |\n")
    text, found = drive_text(repo, "[[tab:drives|Drives.]]\n\n| A |\n|---|\n| b |")
    chapter = page(repo, "model/fleet")
    assert found == () and '<a class="hb-nb" href="#tab-cars">Table 1</a>' in chapter and 'href="#tab-drives">Table 2</a>' in chapter
    caption = re.search(r'<p class="hb-cap" id="tab-cars"><span class="hb-no">Table 1.</span> (.*)</p>\n\n+\| A \|', chapter)
    assert html.unescape(caption[1]) == "Cars, by <owner>." and "<" not in caption[1]
    assert 'id="tab-drives"' in text


def test_a_picture_of_the_readme(repo):  # noqa: F811
    svg = '<svg xmlns="http://www.w3.org/2000/svg"><title>The numbers</title><desc>Many "cars"</desc></svg>'
    repo.write("docs/assets/readme/numbers.svg", svg)
    repo.write("docs/assets/readme/numbers-phone.svg", svg)
    repo.write("docs/assets/readme/other.svg", svg)
    text, found = drive_text(repo, "[[picture:numbers]]")
    assert found == () and 'src="../_static/readme/numbers.svg"' in text and 'srcset="../_static/readme/numbers-phone.svg"' in text
    assert html.unescape(re.search(r'alt="([^"]*)"', text)[1]) == 'The numbers. Many "cars"'
    copied = repo.out(1) / SOURCE / "_static/readme"
    assert sorted(path.name for path in copied.iterdir()) == ["numbers-phone.svg", "numbers.svg"]


@pytest.mark.parametrize("mark, words", [
    ("[[t:nothing]]", "table missing"), ("[[picture:nothing]]", "picture missing"), ("[[picture:../facts]]", "picture missing"),
    ("[[tab:nothing]]", "table missing"), ("[[fig:flow]]", "figure missing"), ("[[f:flow]]", "figure missing"),
    ("[[nothing]]", "missing"), ("[n:ev_share]", "missing"), ("[[n:ev_share|x]]", "missing"), ("[[n:nothing]]", "number missing"),
    ("[[eq: a < <nothing>]]", "number missing"), ("[[n:a[[n:ev_share]]]]", "missing"),
    ("[[tab:x|A [n:ev_share] caption]]", "missing"), ("[[n:ev_share", "missing"), ("a ]] b", "missing")])
def test_what_is_missing_is_a_gap_and_never_text(repo, mark, words):  # noqa: F811
    text, found = drive_text(repo, f"See {mark} here.")
    assert {(gap.page, gap.part) for gap in found} == {("model/fleet", "drive")}
    assert re.search(rf'<span class="hb-gap"[^>]*>[^<]*{words}</span>', text)
    shown = html.unescape(re.sub(r"<[^>]*>", "", text))
    assert not re.search(r"\[\[|\]\]|\[n:", shown), shown


def test_marks_in_code_stay(repo):  # noqa: F811
    repo.write("braunschweig/synthesis/vehicles/cars/drive.py", "# the mark [[n:ev_share]] of the handbook\n")  # a name of the code
    text, found = drive_text(repo, "Write `[[n:ev_share]]` so.\n\n```\n[[n:ev_share]] [[nothing]]\n```\n")
    assert found == () and "`[[n:ev_share]]` so" in text and "```\n[[n:ev_share]] [[nothing]]\n```" in text


def test_code_counts_only_within_one_line(repo):  # noqa: F811
    text, _ = drive_text(repo, "A stray ` sign\nand [[n:ev_share]] and ` again.")
    added = text[text.index("A stray"):]
    assert "[[n:" not in added and "`" not in added  # as code, the link of the number would appear as text


def test_names_in_backticks_become_links(repo):  # noqa: F811
    text, _ = drive_text(repo, f"`vehicles_method` `household_fleet` `{CODE}` `nothing_known`")
    assert "[`vehicles_method`](../reference/settings/index.html#setting-vehicles_method)" in text
    assert "[`household_fleet`](../reference/features/household_fleet.html)" in text
    assert f"[`{CODE}`](https://github.com/TUBS-IVS/eqasim-bs/blob/{repo.head()}/{CODE})" in text
    assert " `nothing_known`" in text


def test_headings_of_a_part_stand_below_its_title(repo):  # noqa: F811
    text, _ = drive_text(repo, "## First\n\ntext\n\n### Second\n\ntext")
    assert re.findall(r"^(#+) (.+)$", text, re.M) == [("####", "First"), ("#####", "Second")]


# -- the build -------------------------------------------------------------------------------------------------------

def test_without_github_a_build_needs_the_word_offline(repo, no_network, capsys):  # noqa: F811
    assert main(["build", "--pages-only"], repo.root) == 1
    assert "--offline" in capsys.readouterr().err
    assert main(["build", "--pages-only", "--offline"], repo.root) == 0
    assert "not included in this build" in page(repo, "reference/problems/index")


def test_an_incomplete_history_stops_the_build(repo, capsys):  # noqa: F811
    repo.merge(870, {CODE: "x = 1\n"})
    shallow = repo.root.parent / "shallow"
    repo.git("clone", "-q", "--depth", "1", repo.root.as_uri(), str(shallow))
    assert main(["build", "--pages-only", "--offline"], shallow) == 1
    assert "git fetch --unshallow" in capsys.readouterr().err
    assert not (shallow / DEFAULT_TARGET).exists()


def test_an_unknown_start_of_a_text_stops_the_build(repo):  # noqa: F811
    repo.replace(FLEET_CHAPTER, f"written_against: {repo.start}", f"written_against: {'b' * 40}")
    with pytest.raises(HistoryError, match="written_against"):
        prepare(repo.root, repo.out(1), offline=True)


def test_two_builds_of_one_commit_differ_only_in_the_date(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(build, "today", lambda: "2026-12-24")
    prepare(repo.root, repo.out(1), offline=True)
    monkeypatch.setattr(build, "today", lambda: "2026-12-25")
    prepare(repo.root, repo.out(2), offline=True)
    first, second = files_of(repo.out(1)), files_of(repo.out(2))
    assert list(first) == list(second)
    assert [name for name in first if first[name] != second[name]] == [f"{SOURCE}/build.json"]
    assert first[f"{SOURCE}/build.json"].replace(b"2026-12-24", b"2026-12-25") == second[f"{SOURCE}/build.json"]


def test_only_a_build_of_the_handbook_is_emptied(repo):  # noqa: F811
    target = repo.out(1)
    target.mkdir()
    (target / "thesis.docx").write_text("the only copy", encoding="utf-8")
    with pytest.raises(BuildError, match="out-1"):
        prepare(repo.root, target, offline=True)
    assert [path.name for path in target.iterdir()] == ["thesis.docx"]
    (target / "thesis.docx").unlink()
    prepare(repo.root, target, offline=True)  # an empty folder is fine
    (target / SOURCE / "old.md").write_text("# Old\n", encoding="utf-8")
    prepare(repo.root, target, offline=True)
    assert not (target / SOURCE / "old.md").exists() and (target / MARKER).is_file()


def test_a_build_that_fails_leaves_the_last_one_alone(repo):  # noqa: F811
    prepare(repo.root, repo.out(1), offline=True)
    before = files_of(repo.out(1))
    repo.replace(FLEET_CHAPTER, f"written_against: {repo.start}", f"written_against: {'b' * 40}")
    with pytest.raises(HistoryError):
        prepare(repo.root, repo.out(1), offline=True)
    assert files_of(repo.out(1)) == before


def test_one_chapter_without_the_records(repo):  # noqa: F811
    prepared = prepare(repo.root, repo.out(1), area="fleet", offline=True)
    pages = {path.relative_to(repo.out(1) / SOURCE).as_posix() for path in (repo.out(1) / SOURCE).rglob("*.md")}
    assert pages == {"index.md", "model/fleet.md"} and prepared.pages == 2
    assert not re.search(r"\]\((?:/|\.\./)", page(repo, "model/fleet"))  # what is not built is plain text
    assert "Household of the cars" in page(repo, "model/fleet")
    with pytest.raises(BuildError, match="nowhere"):
        prepare(repo.root, repo.out(1), area="nowhere", offline=True)


def test_front_matter_and_menu(repo):  # noqa: F811
    prepare(repo.root, repo.out(1), offline=True)

    def head(path: str) -> str:
        return page(repo, path).split("---\n")[1] if page(repo, path).startswith("---\n") else ""

    assert head("model/fleet") == "" and head("reference/features/household_fleet") == "orphan: true\n"
    assert head("reference/runs/fleet-run") == "orphan: true\nnoindex: true\n"
    assert head("reference/runs/index") == "hide-toc: true\n"
    menu = page(repo, "index")
    assert len(re.findall(r"^.+ <model/\w+>$", menu, re.M)) == 15
    assert re.findall(r"^.+ <(reference/\w+)/index>$", menu, re.M) == [
        f"reference/{kind}" for kind in ("features", "steps", "data", "settings", "decisions", "runs", "problems")]
    assert headings(menu)[1:6] == ["Basis", "Population", "Locations", "Traffic", "Results"]
    assert "Household cars with drive, age, engine and Euro class" in menu


def test_a_written_page_is_rendered(repo):  # noqa: F811
    path = "docs/handbook/pages/about.md"
    repo.write(path, "---\ntitle: About\n---\nSee [the fleet](../chapters/fleet/chapter.md) and [[nothing]].\n")
    prepared = prepare(repo.root, repo.out(1), offline=True)
    text = page(repo, "about")
    assert text.startswith("# About\n") and "[the fleet](model/fleet.html)" in text and gaps(prepared) == [("about", "")]
    assert re.search(r"^About <about>$", page(repo, "index"), re.M)
    repo.write(path, "no head")
    prepared = prepare(repo.root, repo.out(2), offline=True)
    assert gaps(prepared) == [("about", "")] and "hb-gap" in page(repo, "index")


def test_without_sphinx_the_command_says_what_to_run(repo, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setattr(build, "missing_packages", lambda: ["sphinx"])
    assert main(["build", "--offline"], repo.root) == 1
    message = capsys.readouterr().err
    assert "-m pip install -r docs/handbook/requirements.txt" in message
    assert "-m braunschweig.documentation handbook build" in message
    assert not (repo.root / DEFAULT_TARGET).exists()


@pytest.mark.parametrize("code, found, expected", [(0, False, 0), (0, True, 3), (2, False, 1), (2, True, 1)])
def test_the_exit_code_of_a_build(repo, monkeypatch, code, found, expected):  # noqa: F811
    if found:
        repo.replace(TABLE, "03103000", "03103999")
    monkeypatch.setattr(build, "missing_packages", lambda: [])
    monkeypatch.setattr(build, "build_html", lambda source, target: code)
    assert main(["build", "--offline"], repo.root) == expected


def test_the_command_check(repo, capsys):  # noqa: F811
    assert main(["check"], repo.root) == 0
    assert main(["check", "--site"], repo.root) == 1  # there is no built site
    assert "handbook build" in capsys.readouterr().err
    folder = repo.root / DEFAULT_TARGET / build.HTML
    folder.mkdir(parents=True)
    (folder / "index.html").write_text('<a href="gone.html">x</a>', encoding="utf-8")
    assert main(["check", "--site"], repo.root) == 1 and main(["check"], repo.root) == 1
    (folder / "index.html").write_text("<p>x</p>", encoding="utf-8")
    assert main(["check", "--site"], repo.root) == 0
    repo.replace(TABLE, "03103000", "03103999")
    assert main(["check"], repo.root) == 1 and main(["check", "--site"], repo.root) == 0


def test_the_pins_are_exact():
    lines = (REPO / "docs/handbook/requirements.txt").read_text(encoding="utf-8").split("\n")
    pins = [line for line in lines if line and not line.startswith("#")]
    assert len(pins) > 10 and [pin for pin in pins if not re.fullmatch(r"[\w.-]+==[\w.]+", pin)] == []


@pytest.fixture
def sphinx():
    """Skips the test where Sphinx is not installed, as in ``docs.yml``. The workflow of the handbook sets
    HANDBOOK_REQUIRE_SPHINX, so that there the test runs or fails."""
    if build.missing_packages():
        reason = f"needs {', '.join(build.missing_packages())} (docs/handbook/requirements.txt)"
        if os.environ.get("HANDBOOK_REQUIRE_SPHINX"):
            pytest.fail(reason)
        pytest.skip(reason)


def test_sphinx_refuses_a_style_sheet_without_the_fade_rule(sphinx, tmp_path):
    """The rule stands in the head of every page; without the condition pages would move for readers who asked for no motion."""
    from sphinx.errors import ExtensionError

    from braunschweig.documentation.handbook.sphinx_ext import _fade_rule

    for name, css in (("without", "a { color: red }"), ("always", "@view-transition { navigation: auto; }")):
        (tmp_path / name / "_static").mkdir(parents=True)
        (tmp_path / name / "_static/handbook.css").write_text(css, encoding="utf-8")
        with pytest.raises(ExtensionError, match="prefers-reduced-motion"):
            _fade_rule(str(tmp_path / name))


def test_sphinx_reads_no_directive_in_a_record_text(sphinx):
    """The parser of the site is the judge, also of random mixtures of the signs that open, close and surround a block."""
    from markdown_it.renderer import RendererHTML
    from myst_parser.config.main import MdParserConfig
    from myst_parser.parsers.mdit import create_md_parser

    conf = ast.parse((Path(__file__).parents[1] / "docs/handbook/conf.py").read_text(encoding="utf-8"))
    settings = {node.targets[0].id: node.value for node in conf.body if isinstance(node, ast.Assign)}
    parser = create_md_parser(MdParserConfig(**{name: ast.literal_eval(settings[f"myst_{name}"])
                                                for name in ("enable_extensions", "disable_syntax")}), RendererHTML)
    linker = Linker(SimpleNamespace(repo_root=".", features=[], stages=[], datasets=[], manifests=[], adrs=[]), "a" * 40)
    signs = random.Random(884)
    texts = [*DIRECTIVES, *("\n".join("".join((signs.choice(("", "", "", " ", "   ", "    ", "> ", "- ", "2. ", "> - ")), signs.choice(
        ("", "~~~", "~~~", "```", "```", "````", "~~~{include} x", "```{include} x", ":::", ":::{include} x", "<b>x</b>", "a `b", "{include} x"))))
        for _ in range(signs.randint(2, 9))) for _ in range(1000))]

    def live(markdown: str) -> list[str]:
        tokens = parser.parse(markdown)
        tokens += [child for token in tokens for child in token.children or ()]
        return [token.info or token.content for token in tokens
                if token.type.startswith("html") or token.type in ("fence", "colon_fence") and token.info.strip().startswith("{")]

    for text in texts:
        shown = linker.markdown(text)
        for finished in (shown, shift_headings(shown, 1), linker.text(text), linker.text([text, text]), linker.text({"a": text}),
                         table(["a"], [[shown]]), f"- **a:** {flat(shown)}", linker.inline(text), f"# {linker.inline(text)}"):
            assert live(finished) == [], (text, finished)
        assert [info for info in live(container("hb-lead", shown)) if info != "{container} hb-lead"] == [], text
    assert live("> ~~~{include} x") and live("a <b>"), "the test sees what it looks for"


def test_sphinx_builds_the_small_site(sphinx, repo):  # noqa: F811
    repo.write("docs/assets/readme/numbers.svg", '<svg xmlns="http://www.w3.org/2000/svg"><title>The numbers</title></svg>')
    repo.write("secret.txt", "content of a file")
    hostile = ("```{include} ../../../../repository/secret.txt\n```\n\n:::{include} x\n:::\n\n% a comment\n\n(target)=\n\n+++\n\n"
               "A {ref}`role` with a note [^1].\n\n[^1]: The note.\n\n~~~{no-such-directive}\n~~~\n\n```{toctree}\nnowhere\n")
    repo.record("features", "household_fleet", description=hostile, plain_text="A {ref}`role` in a sentence.")
    repo.write("docs/decisions/ADR-0001-hostile.md", f"# ADR-0001 \u2014 Hostile\n\n- **Status:** accepted\n\n{hostile}")
    append(repo, DRIVE_PART, "\nWith [[m: P(a|b) < 1]] (ADR-0001) we get\n[[eq: \\frac{x}{y} < <ev_share>]]\n\n"
                             "[[picture:numbers]]\n\n[[eq: \\left( x]]\n\n[[fig:flow]]\n")
    prepared = prepare(repo.root, repo.out(1), offline=True)
    assert gaps(prepared) == [("model/fleet", "drive")]
    assert build.build_html(repo.out(1) / SOURCE, repo.out(1) / build.HTML) == 0
    assert [gap.page for gap in build.formula_gaps(repo.out(1) / SOURCE)] == ["model/fleet"]  # the bracket that is never closed
    fleet = (repo.out(1) / build.HTML / "model/fleet.html").read_text(encoding="utf-8")
    assert '<section id="step-drive">' in fleet and 'href="#step-drive"' in fleet
    assert fleet.count("<math") == 2 and "data-tex" not in fleet and "formula missing" in fleet
    assert '<span class="hb-nb">ADR-0001</span>' in fleet
    assert f'Built on <span class="hb-nb">{build.today()}</span>' in fleet  # the same in every language of the computer
    assert fleet.index("@view-transition") < fleet.index('rel="stylesheet"') and 'name="hb-data"' in fleet
    assert "Report an error" in fleet and repo.head() in fleet and "issues/new?" in fleet
    for name in ("features/household_fleet", "decisions/adr-0001-hostile"):
        written = (repo.out(1) / build.HTML / f"reference/{name}.html").read_text(encoding="utf-8")
        shown = html.unescape(re.sub(r"<[^>]*>", "", written.partition("<article")[2].partition("</article>")[0]))
        assert "content of a file" not in shown
        for line in filter(None, hostile.replace("`role`", "role").split("\n")):
            assert line in shown, (name, line)
    run = (repo.out(1) / build.HTML / "reference/runs/fleet-run.html").read_text(encoding="utf-8")
    assert re.search(r'<span class="hb-nb">\d{4}-\d\d-\d\d</span>', run)
    assert re.search(r'<meta (?=[^>]*name="robots")[^>]*noindex', run) and 'name="robots"' not in fleet
    assert problems(repo.out(1) / build.HTML) == []
