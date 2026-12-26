"""Which merge concerns which chapter, check H6 and the commands ``handbook open`` and ``handbook checked``.

The defect that matters most: a page that says "nothing open" although a merge changed what the chapter describes.
So every way to lose a merge has its case: an incomplete history, a list that ends too early, a line of somebody else
that closes a merge, a text written on a branch that did not see what main got meanwhile, a renamed file. The other
way round, a merge that concerns nobody or is settled must not be listed, or nobody reads the list.
"""
from __future__ import annotations

import pytest

from braunschweig.documentation import __main__ as documentation
from braunschweig.documentation import checks
from braunschweig.documentation.handbook import cli, history
from braunschweig.documentation.handbook.assignment import Assignment
from braunschweig.documentation.handbook.chapters import load_handbook
from braunschweig.documentation.handbook.checks import check_handbook
from braunschweig.documentation.handbook.cli import main
from braunschweig.documentation.handbook.history import (Checked, HistoryError, branch_change, open_merges, parse_checked,
                                                         read_java_merges, read_merges, with_needed_messages)
from tests.handbook_repository import (BASE_CONFIG, CHAPTERS, DELETE, FLEET_BODY, FLEET_CHAPTER, OVERLAY, OWNER_BODY,  # noqa: F401
                                       OWNER_HEAD, OWNER_PART, TABLE, TABLE_CSV, SmallRepository, _build, repo)

HOUSEHOLD = "braunschweig/synthesis/vehicles/cars/household.py"  # a file of the part owner
DRIVE = "braunschweig/synthesis/vehicles/cars/drive.py"  # a file of the part drive
NEW_TEXT = OWNER_HEAD + OWNER_BODY + "Company cars count as well.\n"


def assignment_of(repo) -> Assignment:  # noqa: F811
    return Assignment(checks.CheckContext(str(repo.root), use_dag_extraction=False), load_handbook(repo.root))


def open_numbers(repo, area, merges=None):  # noqa: F811
    assignment = assignment_of(repo)
    merges = read_merges(repo.root) if merges is None else merges
    return [merge.number for merge in open_merges(load_handbook(repo.root).chapters[area], merges, assignment)]


def land(repo, number, files, message=""):  # noqa: F811
    """One commit on main as a squash merge leaves it: fewer git processes than ``repo.merge``, which are slow on Windows.

    Origin knows no pull request with this number, so only the message of this commit counts.
    """
    for path, text in files.items():
        repo.write(path, text)
    repo.git("add", "--", *files)
    repo.git("commit", "-q", "--allow-empty", "-m", f"Change {number} (#{number})\n\n{message}")
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")


def h6(repo):  # noqa: F811
    context = checks.CheckContext(str(repo.root), use_dag_extraction=False)
    return [finding for finding in check_handbook(context) if finding.check.startswith("H6")]


# -- open merges -------------------------------------------------------------------------------------------------------

def test_a_merge_is_open_until_it_is_reflected(repo):  # noqa: F811
    repo.merge(1, {HOUSEHOLD: "a = 1"})
    repo.merge(2, {HOUSEHOLD: "a = 2", OWNER_PART: NEW_TEXT})
    repo.merge(3, {HOUSEHOLD: "a = 3"}, "Rename a\n\nHandbook-checked: fleet")
    fourth = repo.merge(4, {HOUSEHOLD: "a = 4"}, "* Rename b\n\n* Handbook-checked: fleet", squash=True)
    repo.merge(5, {"README.md": "changed"})
    assert open_numbers(repo, "fleet") == [1]
    newest, squashed, *_, first = read_merges(repo.root, since=repo.start)[:5]
    assert (squashed.commit, squashed.number, squashed.title) == (fourth, 4, "Change 4")
    assert (first.number, first.title, first.files, first.repository) == (1, "Change 1", (HOUSEHOLD,), "eqasim-bs")
    # A list that ends before the merge is no proof that nothing is open.
    with pytest.raises(HistoryError, match="do not reach back"):
        open_numbers(repo, "fleet", read_merges(repo.root, limit=2))
    repo.merge(6, {"docs/notes.md": "x"}, "Read the text again\n\nHandbook-checked: fleet #1")
    assert open_numbers(repo, "fleet") == []


def test_a_line_closes_only_what_it_names(repo):  # noqa: F811
    """Neither an earlier merge nor another chapter nor a wrong number closes a merge; a commit id does."""
    land(repo, 1, {"README.md": "x"}, "Handbook-checked: fleet #2")
    land(repo, 2, {HOUSEHOLD: "a = 2"}, "Handbook-checked: work")
    second = repo.head()
    land(repo, 3, {"README.md": "y"}, "Handbook-checked: work #2\nHandbook-checked: fleet #22 eqasim-java-bs#2")
    assert open_numbers(repo, "fleet") == [2]
    # GitHub appends the number of the pull request to the subject of a squash merge.
    repo.git("commit", "-q", "--allow-empty", "-m", f"Handbook-checked: fleet {second[:7]} (#4)")
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert open_numbers(repo, "fleet") == []


def test_parallel_branches_do_not_close_each_other(repo):  # noqa: F811
    """A bare line belongs to the merge that holds it, also when another branch takes it over with main."""
    for name, text in (("first", "a = 1"), ("second", "a = 2")):
        repo.git("switch", "-q", "-c", name, "main")
        repo.write(HOUSEHOLD if name == "first" else DRIVE, text)
        repo.git("commit", "-q", "-am", f"Change {name}" + ("\n\nHandbook-checked: fleet" if name == "second" else ""))
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #12 from tubs/second", "second")
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    repo.git("switch", "-q", "first")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge main into first", "main")
    change = branch_change(repo.root)
    assert (change.files, change.checked) == ((HOUSEHOLD,), ()), "what main brought is no change of the branch"
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #11 from tubs/first", "first")
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    assert open_numbers(repo, "fleet") == [11]


@pytest.mark.parametrize("saw_main, expected", [(False, [4, 2]), (True, [4])])
def test_a_text_written_on_a_branch_does_not_know_what_main_got_meanwhile(repo, saw_main, expected):  # noqa: F811
    repo.git("switch", "-q", "-c", "text")
    repo.git("switch", "-q", "main")
    land(repo, 2, {DRIVE: "b = 2"})
    repo.git("switch", "-q", "text")
    if saw_main:
        repo.git("merge", "-q", "--no-ff", "-m", "Merge main", "main")
    repo.write(HOUSEHOLD, "a = 1")
    repo.git("commit", "-q", "-am", "Change that the text describes")
    written_against = repo.head()
    repo.git("switch", "-q", "main")
    repo.git("merge", "-q", "--no-ff", "-m", "Merge pull request #3 from tubs/text", "text")  # holds written_against
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    land(repo, 4, {HOUSEHOLD: "a = 4"})
    repo.replace(FLEET_CHAPTER, repo.start, written_against)
    assert open_numbers(repo, "fleet") == expected


# -- the commits of squash merges -----------------------------------------------------------------------------------------

READ = "Handbook-checked: fleet"


def open_with_messages(repo):  # noqa: F811
    """What is open for the chapter fleet once the commits of the squash merges were read, as in a build with network."""
    chapter = load_handbook(repo.root).chapters["fleet"]
    assignment = assignment_of(repo)
    merges = with_needed_messages([chapter], read_merges(repo.root, since=repo.start), assignment)
    assert [merge.commit for merge in merges] == [merge.commit for merge in read_merges(repo.root, since=repo.start)]
    return [merge.number for merge in open_merges(chapter, merges, assignment)]


def test_the_commits_of_a_squash_merge_come_from_origin(repo):  # noqa: F811
    """The message of a squash merge on GitHub is its title only, so a line in a commit of the branch is not on main."""
    for number, message in ((1, "Change a"), (2, f"Change a again\n\n{READ}"), (3, "Change a once more"), (4, f"Read\n\n{READ} #1")):
        repo.branch(f"b{number}", {HOUSEHOLD: f"a = {number}"} if number != 4 else {"docs/notes.md": "x"}, message)
        repo.squash(number, f"b{number}")
    repo.origin_elsewhere()
    refs = repo.git("for-each-ref")
    assert open_numbers(repo, "fleet") == [3, 2, 1], "without the network more is open, never less"
    assert open_with_messages(repo) == [3]
    assert repo.git("for-each-ref") == refs and not (repo.root / ".git/FETCH_HEAD").exists(), "the fetch leaves no trace"


def test_the_commits_that_are_here_are_not_fetched(repo, monkeypatch):  # noqa: F811
    repo.branch("b1", {HOUSEHOLD: "a = 1"}, f"Change a\n\n{READ}")
    repo.squash(1, "b1")
    asked = []
    original = history._run
    monkeypatch.setattr(history, "_run", lambda root, *arguments, **more: asked.append(arguments[0]) or original(root, *arguments, **more))
    assert open_with_messages(repo) == [] and "ls-remote" in asked and "fetch" not in asked


def test_a_line_counts_once(repo):  # noqa: F811
    repo.branch("b1", {HOUSEHOLD: "a = 1"}, f"Change a\n\n{READ}\n{READ} #7")
    repo.git("update-ref", "refs/pull/1/head", "b1")
    repo.git("merge", "-q", "--squash", "b1")
    repo.git("commit", "-q", "-m", f"Change a (#1)\n\n* Change a\n\n{READ}\n{READ} #7")
    repo.git("update-ref", "refs/remotes/origin/main", "HEAD")
    merge, = history.with_commit_messages(repo.root, read_merges(repo.root, limit=1))
    assert merge.checked == (Checked("fleet", ()), Checked("fleet", ("#7",))) and not merge.unread


def take_over_main(repo):  # noqa: F811
    """The branch took over a later main with a merge commit, whose line closes that merge only."""
    repo.branch("b2", {DRIVE: "b = 2"})
    repo.merge(1, {HOUSEHOLD: "a = 1"}, READ)
    repo.git("checkout", "-q", "b2")
    repo.git("merge", "-q", "-m", "Merge main", "main")
    repo.git("checkout", "-q", "main")
    repo.squash(2, "b2")


def take_over_a_squashed_sibling(repo):  # noqa: F811
    """The branch merged a sibling that then came to main as a squash: its commits are not on main."""
    repo.branch("b1", {HOUSEHOLD: "a = 1"}, f"Change a\n\n{READ}")
    repo.branch("b2", {DRIVE: "b = 2"})
    repo.git("checkout", "-q", "b2")
    repo.git("merge", "-q", "-m", "Merge b1", "b1")
    repo.git("checkout", "-q", "main")
    repo.squash(1, "b1")
    repo.squash(2, "b2")


def take_over_an_open_sibling(repo):  # noqa: F811
    """The branch merged a part of a sibling whose pull request is not merged at all."""
    repo.branch("b1", {HOUSEHOLD: "a = 1"}, f"Change a\n\n{READ}")
    repo.branch("b2", {DRIVE: "b = 2"})
    repo.git("checkout", "-q", "b2")
    repo.git("merge", "-q", "-m", "Merge b1", "b1")
    repo.git("checkout", "-q", "main")
    repo.git("update-ref", "refs/pull/1/head", repo.branch("b1", {HOUSEHOLD: "a = 3"}))
    repo.squash(2, "b2")


def begin_on_an_open_branch(repo):  # noqa: F811
    """The branch began on the last commit of another pull request, which is still open."""
    repo.git("update-ref", "refs/pull/1/head", repo.branch("b1", {HOUSEHOLD: "a = 1"}, f"Change a\n\n{READ}"))
    repo.branch("b2", {DRIVE: "b = 2"}, start="b1")
    repo.squash(2, "b2")


def begin_on_a_branch_that_went_on(repo):  # noqa: F811
    """The branch began on another one, which got a further commit and was merged first."""
    repo.branch("b1", {HOUSEHOLD: "a = 1"}, f"Change a\n\n{READ}")
    repo.branch("b2", {DRIVE: "b = 2"}, start="b1")
    repo.branch("b1", {"docs/notes.md": "x"})
    repo.squash(1, "b1")
    repo.git("checkout", "-q", "b2")
    repo.git("merge", "-q", "-m", "Merge main", "-X", "ours", "main")
    repo.git("checkout", "-q", "main")
    repo.squash(2, "b2")


def begin_on_an_open_branch_that_went_on(repo):  # noqa: F811
    """The branch began on the first commit of another pull request, which got a further one and is still open."""
    repo.branch("b1", {HOUSEHOLD: "a = 1"}, f"Change a\n\n{READ}")
    repo.branch("b2", {DRIVE: "b = 2"}, start="b1")
    repo.git("update-ref", "refs/pull/1/head", repo.branch("b1", {"docs/notes.md": "x"}))
    repo.squash(2, "b2")


def direct_commit_with_the_number_of_an_open_pull_request(repo):  # noqa: F811
    repo.git("update-ref", "refs/pull/2/head", repo.branch("b2", {DRIVE: "b = 2"}, f"Change b\n\n{READ}"))
    land(repo, 2, {HOUSEHOLD: "a = 1"})


@pytest.mark.parametrize("history_of", [take_over_main, take_over_a_squashed_sibling, take_over_an_open_sibling,
                                        begin_on_an_open_branch, begin_on_a_branch_that_went_on,
                                        begin_on_an_open_branch_that_went_on, direct_commit_with_the_number_of_an_open_pull_request])
def test_a_line_of_another_branch_does_not_close_a_squash_merge(repo, history_of):  # noqa: F811
    history_of(repo)
    assert open_with_messages(repo) == [2]


def test_a_line_with_numbers_counts_only_if_its_pull_request_was_merged(repo):  # noqa: F811
    """The text may have been corrected in the same pull request, so its line says nothing about the text on main."""
    land(repo, 1, {HOUSEHOLD: "a = 1"})
    repo.git("update-ref", "refs/pull/5/head", repo.branch("b5", {"docs/notes.md": "x"}, f"Read\n\n{READ} #1"))
    land(repo, 5, {"docs/other.md": "y"})
    assert open_with_messages(repo) == [1]


def test_a_line_of_a_branch_that_was_merged_before_the_list_begins(repo):  # noqa: F811
    """The text knows the first merge, so the list does not hold it; its line still does not close the second."""
    begin_on_a_branch_that_went_on(repo)
    repo.replace(FLEET_CHAPTER, repo.start, repo.git("rev-parse", "main^"))
    assert open_with_messages(SmallRepository(repo.root, repo.git("rev-parse", "main^"))) == [2]


def test_a_branch_keeps_its_line_when_others_hold_its_commits(repo):  # noqa: F811
    """A branch that began on it, and one with a lower number that merged it, do not take its line away."""
    repo.branch("b2", {HOUSEHOLD: "a = 2"}, f"Change a\n\n{READ}")
    repo.branch("b3", {"docs/three.md": "x"}, start="b2")
    repo.branch("b1", {"docs/one.md": "x"})
    repo.git("checkout", "-q", "b1")
    repo.git("merge", "-q", "-m", "Merge b2", "b2")
    repo.git("checkout", "-q", "main")
    repo.branch("b2", {"docs/two.md": "x"}, "Fix a finding of the review")
    for number in (2, 3, 1):
        repo.squash(number, f"b{number}")
    assert open_with_messages(repo) == []


def test_origin_that_does_not_answer_is_an_error(repo, capsys):  # noqa: F811
    repo.branch("b1", {HOUSEHOLD: "a = 1"})
    repo.squash(1, "b1")
    repo.git("update-ref", "-d", "refs/pull/1/head")
    repo.git("update-ref", "-d", "refs/pull/999999/head")
    with pytest.raises(HistoryError, match="lists no pull requests"):
        open_with_messages(repo)
    repo.git("config", "remote.origin.url", (repo.root / "gone").as_uri())
    with pytest.raises(HistoryError, match="1 squash merge.* cannot be read from origin"):
        open_with_messages(repo)
    assert main(["open", "fleet"], repo.root) == 1
    captured = capsys.readouterr()
    assert "cannot be read from origin" in captured.err and "open merge" not in captured.out


def test_origin_is_asked_only_if_the_answer_needs_it(repo, monkeypatch):  # noqa: F811
    monkeypatch.setattr(history, "_pull_heads", lambda root: pytest.fail("the network is not needed"))
    repo.branch("b1", {"docs/notes.md": "x"})
    repo.squash(1, "b1")
    assert open_with_messages(repo) == [] and main(["open", "fleet"], repo.root) == 0
    repo.branch("b2", {HOUSEHOLD: "a = 2"})
    repo.squash(2, "b2")
    finding, = h6(repo)
    assert "#2" in finding.message and "1 squash merge" in finding.message, "the check needs no network and says what it left out"


# -- a history that cannot answer -----------------------------------------------------------------------------------------

def make_shallow(repo):  # noqa: F811
    root = repo.root.parent / "shallow"
    repo.git("clone", "-q", "--depth", "1", repo.root.as_uri(), str(root))
    return SmallRepository(root, repo.start)


def unknown_commit(repo):  # noqa: F811
    repo.replace(FLEET_CHAPTER, repo.start, "ab" * 20)
    return repo


def commit_of_a_branch(repo):  # noqa: F811
    """It exists now, and vanishes with the branch after a squash merge."""
    repo.replace(FLEET_CHAPTER, repo.start, repo.branch("text", {"docs/notes.md": "x"}))
    return repo


def commit_after_main(repo):  # noqa: F811
    """A commit of a branch that contains the whole main."""
    before = repo.head()
    repo.git("commit", "-q", "--allow-empty", "-m", "Not on origin/main")
    repo.replace(FLEET_CHAPTER, repo.start, repo.head())
    assert repo.git("rev-parse", "refs/remotes/origin/main") == before
    return repo


def no_main(repo):  # noqa: F811
    repo.git("update-ref", "-d", "refs/remotes/origin/main")
    return repo


def no_repository(repo):  # noqa: F811
    """A downloaded ZIP, unpacked in a folder of another repository."""
    root = repo.root / "unpacked"
    for path in (*(repo.root / "docs").rglob("*"), *(repo.root / "configs").rglob("*")):
        if path.is_file():
            target = root / path.relative_to(repo.root)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    return SmallRepository(root, repo.start)


@pytest.mark.parametrize("break_history, message", [
    (make_shallow, "fetch --unshallow"), (unknown_commit, "written_against"), (no_main, "origin/main"),
    (commit_of_a_branch, "git merge-base HEAD origin/main"), (commit_after_main, "git merge-base HEAD origin/main"),
    (no_repository, "no git repository")])
def test_unknown_history_is_never_nothing_open(repo, break_history, message, capsys):  # noqa: F811
    broken = break_history(repo)
    with pytest.raises(HistoryError, match=message):
        open_numbers(broken, "fleet")
    assert main(["open", "fleet"], broken.root) == 1
    captured = capsys.readouterr()
    assert message in captured.err and "open merge" not in captured.out


@pytest.mark.parametrize("line, result", [
    ("Handbook-checked: fleet", Checked("fleet", ())),
    ("* Handbook-checked: fleet #870 #873", Checked("fleet", ("#870", "#873"))),
    ("Handbook-checked: fleet #870, #873\r", Checked("fleet", ("#870", "#873"))),
    ("Handbook-checked: matsim eqasim-java-bs#70", Checked("matsim", ("eqasim-java-bs#70",))),
    ("Handbook-checked: fleet 4c7fb1fb6", Checked("fleet", ("4c7fb1fb6",))),
    ("Handbook-checked: cars", None), ("Handbook-checked: fleet and work", None), ("Handbook-checked:", None),
    ("Handbook-checked: fleet 870", None), ("Handbook checked: fleet", None),
])
def test_the_line_is_understood_or_reported(line, result):
    understood, reported = parse_checked(f"Change a\n\nThe text says Handbook-checked: somewhere.\n{line}\nEnd")
    assert understood == ([result] if result else [])
    assert reported == ([] if result else [line.strip()])


# -- what belongs to a chapter -------------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def model(tmp_path_factory):
    """A repository with records of three areas and a history that tests only read (building it takes seconds)."""
    root = tmp_path_factory.mktemp("handbook-history") / "repository"
    repository = SmallRepository(root, _build(root))
    evidence = {"tests": ["tests/test_cars.py"], "off_path_byte_identical": {"claimed": "not_applicable"},
                "fallback_rate": {"instrumented": False}}
    repository.record("features", "commuting", area="work", code_paths=[HOUSEHOLD, "braunschweig/work/"],
                      production={"enabled": True, "flags": ["vehicles_method", "sampling_rate"]},
                      evidence={**evidence, "reference": {"kind": "none", "path": "data/work/", "note": "See work_survey."}})
    repository.record("features", "retired", area="home", lifecycle="parked", code_paths=["braunschweig/home.py"],
                      evidence={**evidence, "reference": {"kind": "none", "path": "data/homes.csv", "note": "See homes."}})
    repository.record("stages", "braunschweig.freight", layer="freight", code=["braunschweig/freight"],
                      inputs=["trucks"])
    datasets = {"with_area": {"area": "cordon", "used_by": ["braunschweig.freight"]}, "trucks": {},
                "roads": {"used_by": ["braunschweig.freight"]}, "work_survey": {}, "unknown": {}, "homes": {},
                "work_folder": {"storage": {"expected_path": "data/work/trips.csv"}}, "unused": {"area": "not_used"}}
    for ident, fields in datasets.items():
        repository.record("data", ident, **{"area": DELETE, **fields})
    repository.git("add", "--", "docs/registry")
    repository.git("commit", "-q", "-m", "Records")
    land(repository, 1, {"configs/base_bs.yml": "# a comment\n" + BASE_CONFIG})
    land(repository, 2, {"configs/base_bs.yml": BASE_CONFIG.replace("household", "legacy").replace("true", "1")})
    land(repository, 3, {"configs/overlays/test_100pct.yml": OVERLAY.replace("1.0", "0.5")})
    land(repository, 4, {TABLE: TABLE_CSV.replace("0.03", "0.05"), "braunschweig/new.py": "a = 1"})
    repository.git("mv", DRIVE, "braunschweig/drive.py")
    repository.git("commit", "-q", "-m", "Move the drive (#5)")
    repository.git("update-ref", "refs/remotes/origin/main", "HEAD")
    return repository


def test_a_file_belongs_to_its_steps_and_otherwise_to_its_features(model):
    assignment = assignment_of(model)
    areas = {path: assignment.areas_of_file(path) for path in (
        HOUSEHOLD, "braunschweig/work/model.py", "braunschweig/workplace.py", "braunschweig/freight/tours.py", TABLE,
        "docs/runs/fleet-run.yml")}
    assert areas == {
        HOUSEHOLD: {"fleet"},  # a step names it, so the feature commuting of the area work does not count
        "braunschweig/work/model.py": {"work"}, "braunschweig/workplace.py": set(),
        "braunschweig/freight/tours.py": {"freight"},
        TABLE: {"fleet"}, "docs/runs/fleet-run.yml": {"fleet"}}  # read by a number of a part and of the chapter
    assert assignment.parts_of_file("fleet", HOUSEHOLD) == ("owner",)
    assert assignment.parts_of_file("fleet", TABLE) == ("drive",)
    assert assignment.parts_of_file("fleet", "docs/runs/fleet-run.yml") == ()
    assert assignment.unnamed(["braunschweig/new.py", HOUSEHOLD, "docs/notes.md", "tests/test_cars.py"]) == ("braunschweig/new.py",)


def test_a_data_set_belongs_to_its_own_area_its_steps_or_its_features(model):
    assignment = assignment_of(model)
    areas = {ident: set(assignment.areas_of_dataset(ident)) for ident in (
        "with_area", "trucks", "roads", "work_survey", "work_folder", "unknown", "homes", "unused")}
    assert areas == {"with_area": {"cordon"}, "trucks": {"freight"}, "roads": {"freight"}, "work_survey": {"work"},
                     "work_folder": {"work"}, "unknown": set(), "homes": set(),  # only a parked feature names homes
                     "unused": {"not_used"}}


def test_a_merge_concerns_the_chapters_of_what_it_changes(model):
    assignment = assignment_of(model)
    changes = {merge.number: assignment.areas_of_change(merge) for merge in read_merges(model.root, limit=5)}
    assert changes == {
        1: {},  # a comment
        2: {"work": ("vehicles_method",), "fleet": ("fleet_consistency_v2",)},  # true and 1 are different values
        3: {"work": ("sampling_rate",)},  # in the overlay
        4: {"fleet": (TABLE,)},
        5: {"fleet": (DRIVE,)}}  # the records still name the old place of the file


# -- the branch, H6 and the commands -----------------------------------------------------------------------------------------

def test_h6_names_the_part_until_it_is_settled(repo):  # noqa: F811
    repo.git("switch", "-c", "change")
    assert h6(repo) == [] and branch_change(repo.root) is None
    repo.write(HOUSEHOLD, "a = 9")
    repo.write("configs/base_bs.yml", BASE_CONFIG.replace("true", "false"))
    before_the_commit = h6(repo)
    repo.git("commit", "-am", "Change a")
    finding, = h6(repo)
    assert before_the_commit == [finding], "uncommitted edits count"
    assert finding.severity == checks.WARN
    assert all(word in finding.message for word in ("owner.md", HOUSEHOLD, "fleet_consistency_v2", "handbook checked fleet"))
    assert "drive.md" not in finding.message
    assert main(["checked", "fleet"], repo.root) == 0 and h6(repo) == []


def test_h6_lists_open_merges_and_lines_it_cannot_read(repo):  # noqa: F811
    land(repo, 7, {HOUSEHOLD: "a = 1"})
    repo.git("switch", "-c", "change")
    repo.git("commit", "--allow-empty", "-m", "Read the text\n\nHandbook-checked: fleet and work")
    opened, misread = h6(repo)
    assert {opened.severity, misread.severity} == {checks.WARN}
    assert opened.record == FLEET_CHAPTER and "#7" in opened.message
    assert "Handbook-checked: fleet and work" in misread.message


@pytest.mark.parametrize("break_history, severity", [(make_shallow, checks.WARN), (unknown_commit, checks.WARN),
                                                     (commit_of_a_branch, checks.WARN), (no_main, checks.SKIP)])
def test_h6_says_once_that_it_does_not_know(repo, break_history, severity):  # noqa: F811
    finding, = h6(break_history(repo))
    assert finding.severity == severity


def test_h6_is_silent_while_no_chapter_has_a_text(repo, monkeypatch):  # noqa: F811
    repo.replace(FLEET_CHAPTER, FLEET_BODY, "")
    repo.write(HOUSEHOLD, "a = 9")
    monkeypatch.setattr(history, "_run", lambda *_, **__: pytest.fail("no text, so git has nothing to say"))
    assert h6(repo) == []


def test_checked_never_sweeps_up_staged_files(repo, capsys):  # noqa: F811
    repo.git("switch", "-c", "change")
    repo.write(HOUSEHOLD, "a = 9")
    repo.git("add", HOUSEHOLD)
    before = repo.head()
    assert main(["checked", "fleet"], repo.root) == 1 and repo.head() == before
    assert HOUSEHOLD in capsys.readouterr().err


def test_checked_closes_the_named_merges_with_exactly_one_line(repo, capsys):  # noqa: F811
    land(repo, 1, {HOUSEHOLD: "a = 1"})
    land(repo, 2, {DRIVE: "b = 1"})
    repo.git("switch", "-c", "change")
    assert main(["open"], repo.root) == 0
    listed = capsys.readouterr().out
    assert all(word in listed for word in ("fleet", "#1", "Change 1", HOUSEHOLD, "#2", "Change 2", DRIVE))
    repo.write(DRIVE, "b = 2")  # an edit that is not staged stays where it is
    before = repo.head()
    assert main(["checked", "fleet", "#1"], repo.root) == 0
    assert repo.git("log", "-1", "--format=%B") == "Handbook-checked: fleet #1"
    assert repo.git("diff", "--name-only", before, "HEAD") == "" and repo.git("diff", "--name-only") == DRIVE
    capsys.readouterr()
    assert main(["open", "fleet"], repo.root) == 0
    listed = capsys.readouterr().out
    assert "#2" in listed and "#1" not in listed
    assert main(["checked", "fleet", "2"], repo.root) == 0, "a shell takes an unquoted #2 for a comment"
    assert repo.git("log", "-1", "--format=%B") == "Handbook-checked: fleet #2"


@pytest.fixture(scope="module")
def refusing(tmp_path_factory):
    """One repository for all refusals, because none of them may change it."""
    root = tmp_path_factory.mktemp("handbook-refusals") / "repository"
    repository = SmallRepository(root, _build(root))
    land(repository, 1, {HOUSEHOLD: "a = 1"})
    land(repository, 2, {HOUSEHOLD: "a = 2"}, "Handbook-checked: fleet")
    repository.git("branch", "change")
    return repository


@pytest.mark.parametrize("branch, arguments, message", [
    ("main", ["fleet", "#1"], "main"),
    ("change", ["cars"], "cars"),
    ("change", ["fleet", "#1", "#5"], "#5"),  # never opened
    ("change", ["fleet", "#2"], "#2"),  # settled by its own line
    ("change", ["fleet", "one"], "one"),
    ("change", ["fleet"], "#1"),  # nothing to settle on the branch: the number was probably lost as a shell comment
])
def test_checked_refuses_what_it_cannot_record(refusing, capsys, branch, arguments, message):
    refusing.git("switch", "-q", branch)
    before = refusing.head()
    assert main(["checked", *arguments], refusing.root) == 1 and refusing.head() == before
    assert message in capsys.readouterr().err


def test_a_wrong_chapter_file_stops_the_commands(repo, capsys):  # noqa: F811
    """A part that cannot be read names no files, so the list of open merges would be too short."""
    repo.replace(OWNER_PART, "order: 10", "order: first")
    assert main(["open", "fleet"], repo.root) == 1
    assert OWNER_PART in capsys.readouterr().err


def test_the_command_line_hands_the_handbook_commands_on(monkeypatch):
    monkeypatch.setattr(cli, "main", lambda argv, repo_root=None: (argv, repo_root))
    assert documentation.main(["handbook", "checked", "fleet", "#1"]) == (["checked", "fleet", "#1"], None)


# -- the Java repository -----------------------------------------------------------------------------------------------------

@pytest.fixture
def java(tmp_path):
    """A repository in the place of eqasim-java-bs."""
    root = tmp_path / "java"
    root.mkdir()
    repository = SmallRepository(root, "")
    repository.git("init", "-q", "-b", "main")
    for key, value in (("user.name", "Handbook test"), ("user.email", "test@example.org"), ("commit.gpgsign", "false")):
        repository.git("config", key, value)
    repository.git("commit", "-q", "--allow-empty", "-m", "Start")
    repository.start = repository.head()
    return repository


def test_java_merges_concern_the_matsim_chapter_as_a_whole(repo, java, tmp_path, monkeypatch, capsys):  # noqa: F811
    land(java, 70, {"core/src/main/A.java": "a"})
    land(java, 71, {"docs/notes.md": "b"})
    clone = tmp_path / "clone"
    monkeypatch.setattr(history, "JAVA_URL", str(java.root))
    assert [merge.number for merge in read_java_merges(java.start, clone)] == [70]
    land(java, 72, {"braunschweig/src/main/B.java": "c", "docs/notes.md": "c"})
    merges = read_java_merges(java.start, clone)  # the clone is there already and has to catch up
    assert [(merge.number, merge.files) for merge in merges] == [(72, ("braunschweig/src/main/B.java",)),
                                                                 (70, ("core/src/main/A.java",))]
    with pytest.raises(HistoryError, match="1111111"):
        read_java_merges("1" * 40, clone)
    assert set(assignment_of(repo).areas_of_change(merges[0])) == {"matsim"}

    head = (f"---\narea: matsim\ntitle: MATSim\ncard: The simulation\ngroup: Traffic\norder: 20\n"
            f"written_against: {repo.start}\nwritten_against_java: {java.start}\n---\n")
    body = FLEET_BODY.replace("[[n:cars]]", "many")
    land(repo, 1, {f"{CHAPTERS}/matsim/chapter.md": head + body})
    land(repo, 2, {"README.md": "x"}, "Handbook-checked: matsim eqasim-java-bs#70 #72")
    assert open_numbers(repo, "matsim", [*merges, *read_merges(repo.root)]) == [72], "#72 is no merge of the Java repository"
    repo.git("switch", "-c", "change")
    assert main(["open", "matsim"], repo.root) == 0
    assert "eqasim-java-bs#72" in capsys.readouterr().out
    assert main(["checked", "matsim", "eqasim-java-bs#72"], repo.root) == 0
    assert repo.git("log", "-1", "--format=%B") == "Handbook-checked: matsim eqasim-java-bs#72"
    repo.replace(f"{CHAPTERS}/matsim/chapter.md", f"written_against_java: {java.start}\n", "")
    assert main(["open", "matsim"], repo.root) == 1
    assert "written_against_java" in capsys.readouterr().err
