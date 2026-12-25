"""The chapter files of the handbook and check H1 (docs/handbook/chapters/<area>/).

Defects caught: a wrong file that stops the load instead of being reported with its file name, a chapter or part that
is read in spite of an error, a part order that depends on the platform, CRLF line ends that change the result, and a
repository without chapters that passes H1.
"""
from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from braunschweig.documentation import checks
from braunschweig.documentation.handbook import GROUPS
from braunschweig.documentation.handbook.chapters import load_handbook
from braunschweig.documentation.handbook.checks import check_handbook
from braunschweig.documentation.schema import MODEL_AREAS
from tests.handbook_repository import DELETE, FLEET_CHAPTER, OWNER_PART, repo  # noqa: F401

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PART = """---
title: Age
order: 10
text: Age of each car.
---
"""


def test_the_repository_has_one_valid_chapter_per_area():
    handbook = load_handbook(REPO)
    assert handbook.problems == ()
    assert set(handbook.chapters) == set(MODEL_AREAS)
    assert all(chapter.group in GROUPS for chapter in handbook.chapters.values())
    places = [(chapter.group, chapter.order) for chapter in handbook.chapters.values()]
    assert len(places) == len(set(places)), "two chapters share a place on the start page"


def test_a_chapter_without_text_is_valid_but_not_written(repo):  # noqa: F811
    handbook = load_handbook(repo.root)
    assert handbook.problems == ()
    assert not handbook.chapters["work"].written
    fleet = handbook.chapters["fleet"]
    assert fleet.written and fleet.written_against == repo.start
    assert [part.id for part in fleet.parts] == ["owner", "drive"]
    assert fleet.parts[0].area == "fleet" and fleet.parts[0].file == OWNER_PART


def test_parts_with_the_same_order_are_sorted_by_name(repo):  # noqa: F811
    repo.write("docs/handbook/chapters/fleet/age.md", PART.replace("order: 10", "order: 20"))
    repo.write("docs/handbook/chapters/fleet/brand.md", PART)
    assert [part.id for part in load_handbook(repo.root).chapters["fleet"].parts] == ["brand", "owner", "age", "drive"]


@pytest.mark.parametrize("old, new, message", [
    ("title: Vehicle fleet", "titel: Vehicle fleet", "unknown key(s) ['titel']"),
    ("title: Vehicle fleet", "", "missing required key(s) ['title']"),
    ("group: Traffic", "group: Cars", "'Cars' is not one of"),
    ("written_against: ", "# ", "written_against"),
    ("comparison: input", "comparison: yes", "'comparison'"),
    ("## Assumptions", "", "section 'Assumptions' is missing"),
    ("## Limitations", "## Limitations\n\n## Limitations", "section 'Limitations' occurs twice"),
    ("\n---\n", "\n", "the head does not end with ---"),
    ("area: fleet", "area: work", "'work'"),
    ("order: 10", "order: 10\norder: 20", "'order' occurs twice"),
    ("numbers:\n", "numbers:\n  cars: {function: f, show: count}\n", "'cars' occurs twice"),
    ("card: Household cars with drive, age, engine and Euro class", "card: 2026-13-45", "the head is not valid YAML"),
])
def test_an_error_names_its_file(repo, old, new, message):  # noqa: F811
    repo.replace(FLEET_CHAPTER, old, new)
    problem, = load_handbook(repo.root).problems
    assert problem.file == FLEET_CHAPTER and message in problem.message
    assert problem.part == ""
    assert "fleet" not in load_handbook(repo.root).chapters, "a chapter with an error is left out"


@pytest.mark.parametrize("head, message", [
    ({"titel": "Age"}, "unknown key(s) ['titel']"),
    ({"text": DELETE}, "missing required key(s) ['text']"),
    ({"order": "first"}, "'order'"),
    ({"steps": "one"}, "'steps'"),
])
def test_an_error_in_a_part_leaves_out_only_that_part(repo, head, message):  # noqa: F811
    repo.part("fleet", "owner", **head)
    problem, = load_handbook(repo.root).problems
    assert (problem.file, problem.part) == (OWNER_PART, "owner") and message in problem.message
    assert [part.id for part in load_handbook(repo.root).chapters["fleet"].parts] == ["drive"]


def test_the_text_of_a_written_chapter_needs_all_sections_but_a_head_alone_needs_none(repo):  # noqa: F811
    repo.write("docs/handbook/chapters/work/chapter.md", "---\narea: work\ntitle: Work\ncard: Jobs\ngroup: Locations\n"
                                                         "order: 10\n---\nA lead without sections.\n")
    problem, = load_handbook(repo.root).problems
    assert problem.file == "docs/handbook/chapters/work/chapter.md" and "section 'Purpose and scope' is missing" in problem.message


@pytest.mark.parametrize("area, message", [("matsim", "'written_against_java' is required"), ("work", None)])
def test_only_the_chapter_about_the_java_code_names_its_commit(repo, area, message):  # noqa: F811
    text = (repo.root / FLEET_CHAPTER).read_text(encoding="utf-8").replace("area: fleet", f"area: {area}")
    repo.write(f"docs/handbook/chapters/{area}/chapter.md", text)
    problems = load_handbook(repo.root).problems
    assert [problem.file for problem in problems] == ([f"docs/handbook/chapters/{area}/chapter.md"] if message else [])
    assert all(message in problem.message for problem in problems)


def test_a_folder_that_is_no_model_area_and_missing_chapters_are_reported(repo):  # noqa: F811
    repo.write("docs/handbook/chapters/cars/chapter.md", "---\narea: cars\n---\n")
    os.remove(repo.root / "docs/handbook/chapters/work/chapter.md")
    os.remove(repo.root / "docs/handbook/chapters/home/chapter.md")
    handbook = load_handbook(repo.root)
    assert {problem.file: problem.message for problem in handbook.problems}.keys() == {
        "docs/handbook/chapters/cars", "docs/handbook/chapters/work/chapter.md", "docs/handbook/chapters/home/chapter.md"}
    assert set(handbook.chapters) == set(MODEL_AREAS) - {"work", "home"}


def test_crlf_line_ends_give_the_same_handbook(repo):  # noqa: F811
    expected = load_handbook(repo.root)
    for folder, _, names in os.walk(repo.root / "docs/handbook/chapters"):
        for name in names:
            path = os.path.join(folder, name)
            with open(path, "rb") as stream:
                data = stream.read()
            with open(path, "wb") as stream:
                stream.write(data.replace(b"\n", b"\r\n"))
    assert load_handbook(repo.root) == expected


def _h1(root, context=None):
    context = context or checks.CheckContext(str(root), use_dag_extraction=False)
    return [finding for finding in check_handbook(context) if finding.check == "H1-chapters"]


def test_h1_passes_for_the_small_repository_and_fails_for_each_error(repo):  # noqa: F811
    context = checks.CheckContext(str(repo.root), use_dag_extraction=False)
    assert {finding.severity for finding in check_handbook(context)} == {checks.OK}
    repo.part("fleet", "drive", title=DELETE)
    os.remove(repo.root / "docs/handbook/chapters/work/chapter.md")
    failures = {finding.record: finding for finding in _h1(repo.root) if finding.severity == checks.FAIL}
    assert set(failures) == {"docs/handbook/chapters/fleet/drive.md", "docs/handbook/chapters/work/chapter.md"}
    assert "missing required key(s) ['title']" in failures["docs/handbook/chapters/fleet/drive.md"].message


def test_h1_fails_without_the_handbook_folder(tmp_path):
    # Without a chapter nothing of H3 to H5 can be read, so no repository facts are needed.
    finding, = _h1(tmp_path, SimpleNamespace(repo_root=str(tmp_path)))
    assert finding.severity == checks.FAIL and "docs/handbook" in finding.message


def test_all_checks_run_h1():
    assert any(check.__name__ == "check_handbook" for check in checks.ALL_CHECKS)
