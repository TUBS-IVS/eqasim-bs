"""A small git repository with a handbook, the fixture ``repo`` of every ``tests/test_handbook_*.py``.

It holds what the handbook checks read, in the smallest valid form: 15 chapter heads (the chapter
``fleet`` with a text and the parts ``owner`` and ``drive``), two features, two steps and two data
sets of the area ``fleet``, one run manifest, one table with its record and a base configuration
with an overlay. Everything is committed; ``refs/remotes/origin/main`` is the main line and follows
``merge()``. Its ``origin`` is the repository itself, with the last commit of each pull request under
``refs/pull/<number>/head`` as on GitHub; ``origin_elsewhere()`` moves it out. The history is two commits: ``start`` holds the model files and all heads, and the
next commit adds the text of ``fleet``, which names ``start`` in ``written_against`` (a commit
cannot name itself). The fixture needs only PyYAML, pytest and git, and no other file of the repository.

A test imports the fixture with ``from tests.handbook_repository import repo  # noqa: F401``.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

AREAS = ("population", "attributes", "behavior", "fleet", "home", "work", "education", "secondary",
         "cordon", "freight", "matsim", "analysis", "validation", "infrastructure", "spatial")
_GROUPS = ("Basis", "Population", "Locations", "Traffic", "Results")
_PIPELINES = {"popsim_mid": "active", "popsim_open": "active", "simple_ipf_open": "active"}
_UNSET = "0" * 40

#: Pass as the value of a key to remove the key from a head or a record.
DELETE = object()

CHAPTERS = "docs/handbook/chapters"
FLEET_CHAPTER = f"{CHAPTERS}/fleet/chapter.md"
OWNER_PART = f"{CHAPTERS}/fleet/owner.md"
DRIVE_PART = f"{CHAPTERS}/fleet/drive.md"
TABLE = "docs/handbook/data/fleet_districts.csv"
MANIFEST = "docs/runs/fleet-run.yml"

#: The keys that tests of the loader change in a head; the rest of the head follows from them.
FLEET_HEAD = r"""---
area: fleet
title: Vehicle fleet
card: Household cars with drive, age, engine and Euro class
group: Traffic
order: 10
written_against: {start}
comparison: input
source_groups:
  mid: {title: MiD 2023, note: National travel survey, colour: work}
  kba: {title: KBA and Destatis, note: Registration statistics, colour: work}
numbers:
  cars: {file: docs/runs/fleet-run.yml, find: "Of (\\d+) household cars", show: count}
---
"""

FLEET_BODY = """The fleet of the production run consists of [[n:cars]] household cars.

## Purpose and scope

The chapter describes the household cars of the residents.

## Methodology

Each car is assigned an owner and a drive.

## Assumptions

Households with three or more cars own exactly three.

## Comparison with the input data

The comparison shows the fit to the registration statistics only.

## Limitations

The fleet counts company cars like private cars.
"""

OWNER_HEAD = """---
title: Cars and owners
order: 10
text: Number of cars per household and assignment to the adults with a driver's license.
gives: [Number of cars, Owner]
sources: [{data: mid2023_b1, label: Household in MiD 2023, group: mid}]
data: []
steps: [braunschweig.synthesis.vehicles.cars.household]
features: [household_fleet]
settings: {fleet_consistency_v2: "Number, type and age are determined consistently for each household."}
code: [braunschweig/synthesis/vehicles/cars/household.py]
tables: []
names: []
numbers: {}
relations: []
---
"""

OWNER_BODY = "The number of cars is adopted from the household of the survey.\n"

DRIVE_HEAD = r"""---
title: Drive
order: 20
text: Drive of each car, drawn from the registration statistics.
gives: [Drive]
sources: [{data: kba_registrations, label: Registrations of the KBA, group: kba}]
steps: [braunschweig.synthesis.vehicles.cars.drive]
features: [drive_assignment]
code: [braunschweig/synthesis/vehicles/cars/drive.py]
numbers:
  ev_share: {table: docs/handbook/data/fleet_districts.csv, where: {ags8: "03103000"}, column: ev_share, show: share1}
---
"""

DRIVE_BODY = "In Wolfsburg, [[n:ev_share]] of the cars are battery-electric.\n"

TABLE_CSV = "ags8,ev_share\n03103000,0.04\n03101000,0.03\n"

TABLE_RECORD = """kind: computed
description: Share of battery-electric cars per district.
columns: {ags8: district key, ev_share: share of battery-electric cars}
datasets: [kba_registrations]
command: python -m braunschweig.documentation handbook tables fleet
"""

MANIFEST_TEXT = """id: fleet-run
date: '2026-12-05'
repository: {commit: unknown, branch: unknown}
configuration: {base: configs/base_bs.yml, overlays: [configs/overlays/test_100pct.yml]}
sampling: {rate: 100%, scope: ZGB-8}
pipeline: {targets: [matsim.output]}
classification: [production]
status:
  execution: completed
  notes: Of 1100608 household cars, 4 % are battery-electric.
source: fixture of the handbook tests
"""

BASE_CONFIG = "config:\n  vehicles_method: household\n  fleet_consistency_v2: true\n"
OVERLAY = "working_directory: cache_fixture\nrun: [matsim.output]\nconfig:\n  sampling_rate: 1.0\n"


def _dump(document: object) -> str:
    return yaml.safe_dump(document, sort_keys=False, allow_unicode=True, width=200)


def _split(text: str) -> tuple[dict, str]:
    """Head and body of a file of the form ``---``, head, ``---``, body."""
    assert text.startswith("---\n"), "a handbook file starts with ---"
    head, _, body = text[4:].partition("\n---\n")
    return yaml.safe_load(head) or {}, body


def _join(head: dict, body: str) -> str:
    return f"---\n{_dump(head)}---\n{body}"


def _plain(title: str, text: str) -> dict:
    return {"plain_title": title, "plain_text": text}


def _record_template(kind: str, ident: str) -> dict:
    """A valid record of the area ``fleet`` that tests change with ``SmallRepository.record``."""
    plain = _plain(f"Plain title of {ident}", f"The record {ident} has a plain sentence.")
    if kind == "features":
        return {"feature": ident, "title": f"Feature {ident}", "area": "fleet", "description": "A feature.",
                "stages": [], "pipelines": dict(_PIPELINES), "lifecycle": "active",
                "production": {"enabled": True}, "code_paths": ["braunschweig/synthesis/vehicles/cars/household.py"],
                "evidence": {"tests": ["tests/test_cars.py"],
                             "off_path_byte_identical": {"claimed": "not_applicable"},
                             "fallback_rate": {"instrumented": False},
                             "reference": {"kind": "none", "note": "Nothing to compare with in the fixture."}},
                "validation": {"state": "unvalidated", "runs": []}, **plain}
    if kind == "stages":
        return {"stage": ident, "title": f"Step {ident}", "layer": "fleet", "description": "A step.",
                "lineage": {"type": "braunschweig_new"}, "code": ["braunschweig/synthesis/vehicles/cars/household.py"],
                "pipelines": dict(_PIPELINES), "production": True, **plain}
    assert kind == "data", f"unknown kind of record: {kind}"
    return {"dataset": ident, "title": f"Data set {ident}", "provider": "Fixture", "roles": ["donor"],
            "acquisition": {"method": "manual_download"}, "storage": {"expected_path": f"data/{ident}.csv"},
            "licensing": {"license": "open", "restricted": False, "redistribution": "allowed"},
            "requirements": {"synthesis": "required", "matsim": "not_needed", "production": "required"},
            "area": "fleet", **plain}


_ID_KEY = {"features": "feature", "stages": "stage", "data": "dataset"}


def _records(files: dict) -> None:
    owner_stage = "braunschweig.synthesis.vehicles.cars.household"
    drive_stage = "braunschweig.synthesis.vehicles.cars.drive"
    for ident, stage, code in (("household_fleet", owner_stage, "household"), ("drive_assignment", drive_stage, "drive")):
        feature = _record_template("features", ident)
        feature.update(title=ident.replace("_", " ").capitalize(), stages=[stage],
                       code_paths=[f"braunschweig/synthesis/vehicles/cars/{code}.py"],
                       plain_title=f"{ident.split('_')[0].capitalize()} of the cars",
                       plain_text=f"The feature {ident.replace('_', ' ')} is part of the fleet.")
        files[f"docs/registry/features/{ident}.yml"] = _dump(feature)
    for stage, code, title in ((owner_stage, "household", "Cars and owners"), (drive_stage, "drive", "Drive")):
        record = _record_template("stages", stage)
        record.update(title=title, code=[f"braunschweig/synthesis/vehicles/cars/{code}.py"],
                      plain_title=title, plain_text=f"The step {title.lower()} works on the household cars.")
        files[f"docs/registry/stages/{stage}.yml"] = _dump(record)
    for ident, title in (("mid2023_b1", "Household table of MiD 2023"), ("kba_registrations", "Registrations of the KBA")):
        record = _record_template("data", ident)
        record.update(title=title, plain_title=title, plain_text=f"The data set {title} is used for the fleet.")
        files[f"docs/registry/data/{ident}.yml"] = _dump(record)


def _files(start: str) -> dict:
    files = {
        "docs/decisions/README.md": "# Decisions\n",
        "docs/features/README.md": "# Features\n",
        "docs/codebase/notes/README.md": "# Notes\n",
        "configs/base_bs.yml": BASE_CONFIG,
        "configs/overlays/test_100pct.yml": OVERLAY,
        MANIFEST: MANIFEST_TEXT,
        TABLE: TABLE_CSV,
        "docs/handbook/data/fleet_districts.yml": TABLE_RECORD,
        "tests/test_cars.py": "",
        "braunschweig/synthesis/vehicles/cars/household.py": "",
        "braunschweig/synthesis/vehicles/cars/drive.py": "",
        OWNER_PART: OWNER_HEAD + OWNER_BODY,
        DRIVE_PART: DRIVE_HEAD + DRIVE_BODY,
    }
    _records(files)
    for index, area in enumerate(AREAS):
        if area != "fleet":
            head = {"area": area, "title": f"Chapter {area}", "card": f"The area {area} in short",
                    "group": _GROUPS[index % len(_GROUPS)], "order": 10 * (index + 1)}
            files[f"{CHAPTERS}/{area}/chapter.md"] = _join(head, "")
    files[FLEET_CHAPTER] = FLEET_HEAD.replace("{start}", start) + FLEET_BODY
    return files


def without_block(css: str, head: str) -> str:
    """A style sheet without the blocks that start with ``head``, with everything inside them."""
    while (start := css.find(head)) >= 0:
        end = css.index("{", start) + 1
        depth = 1
        while depth:
            depth += {"{": 1, "}": -1}.get(css[end], 0)
            end += 1
        css = css[:start] + css[end:]
    return css


#: Record texts that would run a directive of MyST if they reached a page as they are.
DIRECTIVES = (
    "```{include} /etc/hosts\n:literal:\n\ninside one\n```", "~~~~{raw} html\ninside two\n~~~~", "```{toctree}\nnever closed",
    "- ```{literalinclude} conf.py\n  inside three\n  ```", "> ~~~{eval-rst}\n> inside four\n> ~~~",
    ":::{admonition} Title\ninside five\n:::", "> - :::{include} x",
    "> ~~~\n\n> ~~~{include} /etc/hosts\n> ~~~", "> - ~~~\n> a\n> - ~~~{include} /etc/hosts\n>   ~~~",  # a list or quote that ends
    "first\r~~~{include} /etc/hosts\r~~~", "first\r:::{include} /etc/hosts\r:::", "first\u2028~~~{include} /etc/hosts\u2028~~~",
    "~~~\n{include} /etc/hosts\n~~~", "~~~\n> ~~~\n~~~\n<b>x</b>\n~~~",  # joined in one line; no end of the block
    "~~~\nfoo\n        ~~~\n~~~{include} /etc/hosts\n~~~\n\nafter", "text\n2. ~~~\n   x\n   ~~~\n\n~~~\n<b>x</b>\n~~~",
    "~~~\n:::\n<b>x</b>\n~~~",  # ends a container of the generator
)


class SmallRepository:
    """The repository of one test: change files, records and the history, and read git."""

    def __init__(self, root: Path, start: str) -> None:
        self.root = root
        self.start = start

    def write(self, path: str, text: str) -> None:
        """Write a file with LF line ends, whatever the platform."""
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)

    def _read(self, path: str) -> str:
        return (self.root / path).read_text(encoding="utf-8")

    def replace(self, path: str, old: str, new: str) -> None:
        text = self._read(path)
        assert text.count(old) == 1, f"{old!r} occurs {text.count(old)} times in {path}, not once"
        self.write(path, text.replace(old, new))

    def part(self, area: str, part: str, **head: object) -> None:
        """Set keys in the head of a part; the value ``DELETE`` removes a key."""
        path = f"{CHAPTERS}/{area}/{part}.md"
        document, body = _split(self._read(path))
        for key, value in head.items():
            if value is DELETE:
                document.pop(key, None)
            else:
                document[key] = value
        self.write(path, _join(document, body))

    def record(self, kind: str, ident: str, **fields: object) -> None:
        """Set top-level fields of a record of ``docs/registry/<kind>/``; a new one starts valid, in the area fleet."""
        path = f"docs/registry/{kind}/{ident}.yml"
        document = yaml.safe_load(self._read(path)) if (self.root / path).exists() else _record_template(kind, ident)
        for key, value in fields.items():
            if value is DELETE:
                document.pop(key, None)
            else:
                document[key] = value
        self.write(path, _dump(document))

    def git(self, *arguments: str) -> str:
        completed = subprocess.run(["git", *arguments], cwd=self.root, capture_output=True, encoding="utf-8",
                                   errors="replace", check=False)
        assert completed.returncode == 0, f"git {' '.join(arguments)}: {completed.stderr.strip()}"
        return completed.stdout.strip()

    def head(self) -> str:
        return self.git("rev-parse", "HEAD")

    def out(self, number: int) -> Path:
        """A folder beside the repository for one build of the handbook; it does not exist yet."""
        return self.root.parent / f"out-{number}"

    def branch(self, name: str, files: dict[str, str], message: str = "", *, start: str = "main") -> str:
        """One commit on the branch ``name``, which begins at ``start`` if it does not exist yet; main stays checked out."""
        exists = self.git("branch", "--list", name) != ""
        self.git("checkout", "-q", *([name] if exists else ["-b", name, start]))
        for path, text in files.items():
            self.write(path, text)
        self.git("add", "--", *files)
        self.git("commit", "-q", "--allow-empty", "-m", message or f"Commit on {name}")
        commit = self.head()
        self.git("checkout", "-q", "main")
        return commit

    def squash(self, number: int, name: str) -> str:
        """Merge the branch ``name`` as the pull request ``number`` into main, as a squash whose message is its title only."""
        self.git("update-ref", f"refs/pull/{number}/head", name)
        self.git("merge", "-q", "--squash", name)
        self.git("commit", "-q", "--allow-empty", "-m", f"Change {number} (#{number})")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        return self.head()

    def origin_elsewhere(self) -> None:
        """Move origin to a repository of its own; the commits of squashed branches are then not here any more."""
        folder = self.root.parent / "origin.git"
        self.git("clone", "-q", "--mirror", self.root.as_uri(), str(folder))
        self.git("config", "remote.origin.url", folder.as_uri())
        for ref in self.git("for-each-ref", "--format=%(refname)", "refs/pull", "refs/heads").splitlines():
            if ref != "refs/heads/main":
                self.git("update-ref", "-d", ref)
        self.git("reflog", "expire", "--expire=now", "--all")
        self.git("gc", "-q", "--prune=now")

    def merge(self, number: int, files: dict[str, str], message: str = "", *, squash: bool = False) -> str:
        """Merge a branch that changes ``files`` into main, as GitHub does, and move ``origin/main`` along.

        A merge commit has the subject ``Merge pull request #<number> from ...`` and the branch's own commit
        holds the message as its body. A squash gives one commit ``Change <number> (#<number>)`` with the message;
        ``squash()`` gives one without.
        """
        branch = f"change-{number}"
        title = f"Change {number}"
        self.git("checkout", "-q", "-b", branch)
        for path, text in files.items():
            self.write(path, text)
        self.git("add", "--", *files)
        if squash:
            self.git("commit", "-q", "--allow-empty", "-m", f"{title} (branch)")
            self.git("update-ref", f"refs/pull/{number}/head", "HEAD")
            self.git("checkout", "-q", "main")
            self.git("merge", "-q", "--squash", branch)
            self.git("commit", "-q", "--allow-empty", "-m", f"{title} (#{number})" + (f"\n\n{message}" if message else ""))
        else:
            self.git("commit", "-q", "--allow-empty", "-m", title + (f"\n\n{message}" if message else ""))
            self.git("checkout", "-q", "main")
            self.git("merge", "-q", "--no-ff", "-m", f"Merge pull request #{number} from tubs/{branch}\n\n{title}", branch)
        self.git("branch", "-q", "-D", branch)
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        return self.head()


def _build(root: Path) -> str:
    """Make the repository in ``root``; returns the commit that the text of ``fleet`` is written against."""
    root.mkdir(parents=True)
    repository = SmallRepository(root, _UNSET)
    (root.parent / "no-hooks").mkdir()  # an empty template: no sample hooks to copy for each test
    repository.git("init", "-q", "-b", "main", f"--template={root.parent / 'no-hooks'}")
    for key, value in (("user.name", "Handbook test"), ("user.email", "test@example.org"),
                       ("core.autocrlf", "false"), ("commit.gpgsign", "false"), ("remote.origin.url", ".")):
        repository.git("config", key, value)
    for path, text in _files(_UNSET).items():
        repository.write(path, text)
    repository.git("add", "--", *_files(_UNSET))
    repository.git("commit", "-q", "-m", "Model files and chapter heads")
    start = repository.head()
    repository.replace(FLEET_CHAPTER, f"written_against: {_UNSET}", f"written_against: {start}")
    repository.git("add", "--", FLEET_CHAPTER)
    repository.git("commit", "-q", "-m", "Text of the chapter fleet")
    repository.git("update-ref", "refs/remotes/origin/main", "HEAD")
    repository.git("update-ref", "refs/pull/999999/head", start)  # a pull request without own commits: origin lists some
    repository.git("gc", "-q", "--prune=now")  # one pack instead of a file per object: copying a file is slow on Windows
    return start


_TEMPLATE: list = []  # the repository is built once per session and copied for each test


@pytest.fixture
def repo(tmp_path_factory, tmp_path) -> SmallRepository:
    if not _TEMPLATE:
        template = tmp_path_factory.mktemp("handbook-template") / "repository"
        _TEMPLATE.extend([template, _build(template)])
    template, start = _TEMPLATE
    root = tmp_path / "repository"
    shutil.copytree(template, root)
    return SmallRepository(root, start)
