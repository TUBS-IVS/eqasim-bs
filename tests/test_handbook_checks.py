"""Checks H3 (names), H4 (completeness) and H5 (tables) of the handbook, and the H6 warning for an old table.

Defects caught: a text that names a feature, step, data set, setting, table, picture, decision or run that does not
exist; a feature, step or data set of the model that no part describes and that nobody notices; a table without a
record or with a data set that must not be redistributed; a chapter without a text that is checked although it must
not stop a pull request; a check that runs on the real repository and fails there.
"""
from __future__ import annotations

import json
import os

import pytest

from braunschweig.documentation.checks import FAIL, OK, WARN, CheckContext
from braunschweig.documentation.handbook import checks as handbook_checks
from braunschweig.documentation.handbook.checks import check_handbook
from braunschweig.documentation.handbook.tables import load_table_records
from tests.handbook_repository import (AREAS, CHAPTERS, DELETE, FLEET_BODY, FLEET_CHAPTER, MANIFEST_TEXT, OWNER_PART, TABLE, repo)  # noqa: F401

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FLEET = f"{CHAPTERS}/fleet"
DATA = "docs/handbook/data"
OWNER_STEP = "braunschweig.synthesis.vehicles.cars.household"
RESULT_RECORD = """kind: result
description: Household cars per district.
columns: {ags8: district key, cars: household cars}
datasets: [kba_registrations]
command: python -m braunschweig.documentation handbook tables fleet --run fleet-run
scripts: [braunschweig/synthesis/vehicles/cars/drive.py]
run: fleet-run
sample: 1.0
collected: 2026-12-28
inputs: [{file: vehicles.csv, sha256: "%s"}]
""" % ("a1" * 32)


def findings(repo, prefix):
    context = CheckContext(str(repo.root), use_dag_extraction=False)
    return [finding for finding in check_handbook(context) if finding.check.startswith(prefix)]


def failures(repo, prefix):
    return [finding for finding in findings(repo, prefix) if finding.severity == FAIL]


def write_all_chapters(repo):
    """A text for every area, so that a data set without a chapter is no longer only a warning."""
    for area in AREAS:
        if area != "fleet":
            repo.write(f"{CHAPTERS}/{area}/chapter.md",
                       f"---\narea: {area}\ntitle: Chapter {area}\ncard: The area {area}\ngroup: Basis\norder: 10\n"
                       f"written_against: {repo.start}\nwritten_against_java: {'a' * 40}\n---\n" + FLEET_BODY.split("\n", 2)[2])


def result_table(repo, name="cars", **changes):
    repo.write(f"{DATA}/{name}.csv", "ags8,cars\n03103000,5\n")
    repo.write(f"{DATA}/{name}.yml", "".join(RESULT_RECORD.replace(old, new) for old, new in changes.items())
               if changes else RESULT_RECORD)


def drop_table(repo):
    os.remove(repo.root / TABLE)


def spoil(path, old, new):
    return lambda repo: repo.replace(path, old, new)


NOT_IN_A_PART = ("docs/handbook/chapters/fleet: the active feature 'household_fleet' belongs to no part. Add it to "
                 "'features' of the part that describes it, or write a new part (docs/codebase/notes/model-handbook.md, "
                 '"Something new in the model").')


@pytest.mark.parametrize("change, check, words", [
    # H3
    (lambda r: r.part("fleet", "owner", features=["household_fleet", "nope"]), "H3", [OWNER_PART, "'nope'", "feature"]),
    (lambda r: r.part("fleet", "owner", steps=[OWNER_STEP, "nope"]), "H3", [OWNER_PART, "'nope'", "step"]),
    (lambda r: r.part("fleet", "owner", data=["nope"]), "H3", [OWNER_PART, "'nope'", "data set"]),
    (lambda r: r.part("fleet", "owner", sources=[{"data": "nope", "label": "A", "group": "mid"}]), "H3",
     [OWNER_PART, "'nope'", "data set"]),
    (lambda r: r.part("fleet", "owner", settings={"nope_setting": "A setting that does not exist."}), "H3",
     [OWNER_PART, "'nope_setting'", "setting"]),
    (lambda r: r.part("fleet", "owner", tables=["docs/handbook/data/nope.csv"]), "H3", [OWNER_PART, "nope.csv", "table"]),
    (lambda r: r.part("fleet", "owner", code=["braunschweig/nope.py"]), "H3", [OWNER_PART, "braunschweig/nope.py"]),
    (spoil(FLEET_CHAPTER, "Each car is", "[[picture:nope]] Each car is"), "H3", [FLEET_CHAPTER, "nope.svg", "picture"]),
    (spoil(FLEET_CHAPTER, "Each car is", "ADR-9999 says each car is"), "H3", [FLEET_CHAPTER, "ADR-9999", "decision"]),
    (spoil(FLEET_CHAPTER, "Each car is", "The `nonsense_word` of each car is"), "H3",
     [FLEET_CHAPTER, "`nonsense_word`", "backticks"]),
    (lambda r: (r.replace(FLEET_CHAPTER, "comparison: input", "comparison: validation"),
                r.replace(FLEET_CHAPTER, "## Comparison with the input data", "## Validation")), "H3",
     [FLEET_CHAPTER, "Validation", "run manifest"]),
    # H4
    (lambda r: r.part("fleet", "owner", features=[]), "H4", [NOT_IN_A_PART]),
    (lambda r: r.part("fleet", "owner", steps=[]), "H4", ["docs/handbook/chapters/fleet: the production step", "'steps'"]),
    (lambda r: r.part("fleet", "drive", sources=[]), "H4", ["docs/handbook/chapters/fleet: the data set 'kba_registrations'",
                                                          "'sources'"]),
    (lambda r: r.record("features", "household_fleet", plain_title=DELETE, plain_text=DELETE), "H4",
     ["docs/registry/features/household_fleet.yml", "plain_title"]),
    (lambda r: (r.record("data", "mid2023_b1", area="not_used"), r.record("stages", OWNER_STEP, inputs=["mid2023_b1"])),
     "H4", ["docs/registry/data/mid2023_b1.yml", "not_used", OWNER_STEP]),
    # H5
    (lambda r: r.write(f"{DATA}/other.csv", "a,b\n1,2\n"), "H5", [f"{DATA}/other.csv", f"{DATA}/other.yml"]),
    (drop_table, "H5", ["docs/handbook/data/fleet_districts.yml", "fleet_districts.csv"]),
    (spoil(f"{DATA}/fleet_districts.yml", "[kba_registrations]", "[nope]"), "H5", [f"{DATA}/fleet_districts.yml", "'nope'"]),
    (lambda r: r.record("data", "kba_registrations", licensing={"license": "paid", "restricted": True,
                                                                "redistribution": "forbidden"}),
     "H5", [f"{DATA}/fleet_districts.yml", "kba_registrations", "redistribution"]),
    (lambda r: result_table(r, **{"run: fleet-run": "run: ghost-run"}), "H5", [f"{DATA}/cars.yml", "ghost-run", "manifest"]),
    (lambda r: result_table(r, **{"scripts: [braunschweig/synthesis/vehicles/cars/drive.py]": "scripts: [nope.py]"}), "H5",
     [f"{DATA}/cars.yml", "nope.py"]),
    (lambda r: result_table(r, **{"sample: 1.0\n": ""}), "H5", [f"{DATA}/cars.yml", "'sample'"]),
    (lambda r: r.write(f"{DATA}/fleet_districts.csv", "x" * 1_100_000), "H5", [f"{DATA}/fleet_districts.csv", "1 MB"]),
])
def test_each_check_names_the_file_to_change(repo, change, check, words):  # noqa: F811
    assert not failures(repo, check), "the small repository starts valid"
    change(repo)
    messages = " ".join(f"{finding.record} {finding.message}" for finding in failures(repo, check))
    assert messages, f"no FAIL of {check}"
    for word in words:
        assert word in messages, f"{word!r} not in: {messages}"


def test_a_valid_text_passes_with_names_in_backticks(repo):  # noqa: F811
    repo.write("docs/assets/readme/card-cars.svg", "<svg/>")
    repo.write("docs/decisions/ADR-0143-test.md", "# ADR-0143 \u2014 A decision\n")
    repo.replace(FLEET_CHAPTER, "Each car is assigned an owner and a drive.",
                 "Each car is assigned an owner and a drive by `household_fleet`, `drive_assignment`, "
                 f"`{OWNER_STEP}`, `kba_registrations`, `fleet_consistency_v2`, `fleet_districts`, `fleet-run`, "
                 "`braunschweig/synthesis/vehicles/cars/`, `docs/handbook/data/fleet_districts.csv` and ADR-0143.\n\n"
                 "[[picture:card-cars]]\n\n```\n`not a name` in a block of code\n```")
    repo.part("fleet", "owner", tables=["docs/handbook/data/fleet_districts.csv"])
    assert [finding for finding in findings(repo, "H3") if finding.severity != OK] == []


def test_a_word_of_the_code_files_of_the_chapter_is_a_name(repo):  # noqa: F811
    repo.write("braunschweig/synthesis/vehicles/cars/other.py", "def adopt_cars(household):\n    return household\n")
    repo.replace(FLEET_CHAPTER, "Each car is", "The function `adopt_cars` adds a car. Each car is")
    assert failures(repo, "H3"), "a word of a code file that no part names is no name"
    repo.part("fleet", "owner", code=["braunschweig/synthesis/vehicles/cars/household.py",
                                      "braunschweig/synthesis/vehicles/cars/other.py"])
    assert not failures(repo, "H3")


def test_h4_fails_for_the_exact_message_of_the_brief(repo):  # noqa: F811
    repo.part("fleet", "owner", features=[])
    messages = [finding.message for finding in failures(repo, "H4")]
    assert NOT_IN_A_PART in messages


def test_a_data_set_without_chapter_warns_until_all_chapters_have_a_text(repo):  # noqa: F811
    repo.record("data", "orphan", area=DELETE)
    warned = [finding for finding in findings(repo, "H4") if "orphan" in finding.message]
    assert [finding.severity for finding in warned] == [WARN] and "docs/registry/data/<id>.yml" in warned[0].message
    write_all_chapters(repo)
    failed = [finding for finding in findings(repo, "H4") if finding.severity == FAIL]
    assert any("orphan" in finding.message for finding in failed)


def test_a_chapter_without_text_is_not_checked(repo):  # noqa: F811
    """A part of a chapter without a text names nothing that exists, and its features belong to no part: no FAIL."""
    repo.write(f"{CHAPTERS}/work/chapter.md", "---\narea: work\ntitle: Work\ncard: Jobs\ngroup: Locations\norder: 10\n---\n")
    repo.write(f"{CHAPTERS}/work/jobs.md", "---\ntitle: Jobs\norder: 10\ntext: Jobs of the workers.\nfeatures: [nope]\n"
                                            "steps: [nope]\ndata: [nope]\ntables: [nope.csv]\n---\nThe `nothing` of jobs.\n")
    repo.record("features", "work_feature", area="work", stages=[])
    repo.record("data", "work_data", area="work")
    assert [finding for finding in findings(repo, "H") if finding.severity == FAIL] == []


def test_a_table_record_is_read_and_a_wrong_one_is_a_problem(repo):  # noqa: F811
    result_table(repo)
    repo.write(f"{DATA}/broken.csv", "a\n1\n")
    repo.write(f"{DATA}/broken.yml", "kind: result\ndescription: x\n")
    records, problems = load_table_records(repo.root)
    assert sorted(record.name for record in records) == ["cars", "fleet_districts"]
    car = next(record for record in records if record.name == "cars")
    assert (car.run, car.sample, car.collected, car.table) == ("fleet-run", 1.0, "2026-12-28", f"{DATA}/cars.csv")
    problem, = problems
    assert problem.file == f"{DATA}/broken.yml" and "missing required key(s)" in problem.message


def test_all_tables_together_may_not_exceed_the_limit(repo, monkeypatch):  # noqa: F811
    result_table(repo)
    monkeypatch.setattr(handbook_checks, "MAX_TABLES_BYTES", 30)
    messages = " ".join(finding.message for finding in failures(repo, "H5"))
    assert "together" in messages and "10 MB" in messages


def test_a_table_from_an_older_run_than_the_reference_run_warns(repo):  # noqa: F811
    repo.write("docs/runs/old-run.yml", MANIFEST_TEXT.replace("id: fleet-run", "id: old-run").replace("2026-12-05", "2026-01-01"))
    repo.write("docs/assets/readme/facts.json", json.dumps({"run": {"id": "fleet-run"}}))
    result_table(repo, **{"run: fleet-run": "run: old-run"})
    assert not failures(repo, "H")
    warned = [finding for finding in findings(repo, "H6") if finding.severity == WARN and "old-run" in finding.message]
    assert len(warned) == 1 and f"{DATA}/cars.yml" in warned[0].record
    result_table(repo)
    assert not [finding for finding in findings(repo, "H6") if "cars" in finding.record]


def test_the_repository_passes():
    context = CheckContext(REPO, use_dag_extraction=False)
    found = [finding for finding in check_handbook(context) if finding.check[:2] in ("H3", "H4", "H5")]
    assert {finding.check[:2] for finding in found} == {"H3", "H4", "H5"}, "each check reports, also when all is well"
    assert [str(finding) for finding in found if finding.severity == FAIL] == []
