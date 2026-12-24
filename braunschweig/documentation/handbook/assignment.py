"""Which chapter and which part a file, a setting or a data set belongs to.

The answer comes from the records of today and from the heads of the chapters, also for an old merge:

- a code file belongs to the areas of the steps whose ``code`` names it; only if no step does, to the areas of the
  features whose ``code_paths`` name it. In addition it belongs to every chapter whose parts name it under ``code`` or
  ``tables`` or whose numbers are read from it. A folder in a record counts for all files below it;
- a setting belongs to the areas of the features that list it in ``production.flags`` and to the chapters whose parts
  explain it;
- a data set belongs to the ``area`` of its record; otherwise to the areas of the steps that list it in ``inputs`` or
  that its ``used_by`` names; otherwise to the areas of the active features that name its id, or whose
  ``evidence.reference.path`` fits its ``storage.expected_path``.

This sees files, not meaning. A code file that no record names belongs to no chapter; ``unnamed`` lists such files.
"""
from __future__ import annotations

import re
from collections import defaultdict
from fnmatch import fnmatchcase
from functools import cached_property
from typing import Iterable, Iterator, Mapping, Sequence

from braunschweig.documentation.checks import SOURCE_TREES, CheckContext
from braunschweig.documentation.handbook.chapters import Chapter, Handbook, Part
from braunschweig.documentation.handbook.history import JAVA_REPOSITORY, Merge
from braunschweig.documentation.handbook.numbers import NumberError, Sources, functions_of, resolve

#: The chapter that describes the Java code as a whole, because no record assigns its files.
JAVA_AREA = "matsim"
_NOTHING: frozenset[str] = frozenset()


class _Names:
    """Who names a file, itself or by a folder above it."""

    def __init__(self, pairs: Iterable[tuple[str, str]]) -> None:
        self._owners: dict[str, set[str]] = defaultdict(set)
        for path, owner in pairs:
            self._owners[path.rstrip("/")].add(owner)

    def of(self, path: str) -> frozenset[str]:
        parts = path.split("/")
        places = ("/".join(parts[:end]) for end in range(1, len(parts) + 1))
        return _NOTHING.union(*(self._owners.get(place, _NOTHING) for place in places))


def _texts_in(node: object) -> Iterator[str]:
    """Every text of a record, however deep."""
    if isinstance(node, str):
        yield node
    elif isinstance(node, Mapping):
        for value in node.values():
            yield from _texts_in(value)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from _texts_in(value)


def _names_dataset(feature: Mapping, text: str, dataset: str, expected_path: str) -> bool:
    # The plain search first: most features do not hold the id at all, and the expression is slow on long texts.
    if dataset in text and re.search(rf"(?<![\w-]){re.escape(dataset)}(?![\w-])", text):
        return True
    reference = (feature["evidence"].get("reference") or {}).get("path")
    # The reference can be the folder of the data set, and the path of the data set can hold a *.
    return bool(reference) and (fnmatchcase(reference, expected_path)
                                or expected_path.startswith(reference.rstrip("/") + "/"))


def _read_files(text: Chapter | Part, area: str, sources: Sources) -> list[str]:
    """The files that the numbers of a head are read from."""
    files = []
    for binding in (text.numbers or {}).values():
        if not isinstance(binding, Mapping):
            continue  # check H2 fails for it
        files += [binding[key] for key in ("table", "field", "file") if isinstance(binding.get(key), str)]
        if "function" in binding:
            try:
                files.append(resolve(binding, sources, functions_of(area)).source)
            except NumberError:
                continue  # a number without a value has no source either; check H2 fails for it
    return files


class Assignment:
    """The assignment for one state of the repository. The records are read when the first question needs them."""

    def __init__(self, context: CheckContext, handbook: Handbook) -> None:
        self.context = context
        self.handbook = handbook
        # Each chapter asks for the files of the same merges and for all data sets.
        self._areas_of_paths: dict[str, frozenset[str]] = {}
        self._areas_of_datasets: dict[str, frozenset[str]] = {}

    # -- files -------------------------------------------------------------------------------------------------------

    @cached_property
    def _areas_of_stages(self) -> dict[str, str]:
        return {stage["stage"]: stage["layer"] for stage in self.context.stages}

    @cached_property
    def _areas_of_features(self) -> dict[str, str]:
        return {feature["feature"]: feature["area"] for feature in self.context.features}

    @cached_property
    def _stages_of_files(self) -> _Names:
        return _Names((path, stage["stage"]) for stage in self.context.stages for path in stage.get("code") or ())

    @cached_property
    def _features_of_files(self) -> _Names:
        return _Names((path, feature["feature"]) for feature in self.context.features for path in feature["code_paths"])

    @cached_property
    def _texts_of_files(self) -> dict[str, _Names]:
        """Per area: which text of the chapter names a file in its head, by the id of the part ("" for the chapter)."""
        sources = Sources(self.context.repo_root)
        return {area: _Names([*((path, "") for path in _read_files(chapter, area, sources)),
                              *((path, part.id) for part in chapter.parts
                                for path in (*part.code, *part.tables, *_read_files(part, area, sources)))])
                for area, chapter in self.handbook.chapters.items()}

    def _parts(self, area: str) -> Sequence[Part]:
        return self.handbook.chapters[area].parts if area in self.handbook.chapters else ()

    def areas_of_file(self, path: str) -> frozenset[str]:
        if path not in self._areas_of_paths:
            self._areas_of_paths[path] = self._find_areas(path)
        return self._areas_of_paths[path]

    def _find_areas(self, path: str) -> frozenset[str]:
        stages = self._stages_of_files.of(path)
        areas = ({self._areas_of_stages[stage] for stage in stages} if stages
                 else {self._areas_of_features[feature] for feature in self._features_of_files.of(path)})
        return frozenset(areas).union(area for area, names in self._texts_of_files.items() if names.of(path))

    def parts_of_file(self, area: str, path: str) -> tuple[str, ...]:
        """The parts of the chapter that describe the file, in their order; empty if only the chapter as a whole does."""
        stages = self._stages_of_files.of(path)
        features = _NOTHING if stages else self._features_of_files.of(path)
        named = self._texts_of_files[area].of(path) if area in self._texts_of_files else _NOTHING
        return tuple(part.id for part in self._parts(area)
                     if part.id in named or stages.intersection(part.steps) or features.intersection(part.features))

    def unnamed(self, paths: Iterable[str]) -> tuple[str, ...]:
        """The Python files of the model among ``paths`` that no record and no chapter names."""
        return tuple(sorted({path for path in paths if path.endswith(".py") and path.split("/")[0] in SOURCE_TREES
                             and not self.areas_of_file(path)}))

    # -- settings ----------------------------------------------------------------------------------------------------

    @cached_property
    def _features_of_settings(self) -> dict[str, set[str]]:
        features: dict[str, set[str]] = defaultdict(set)
        for feature in self.context.features:
            for key in feature["production"].get("flags") or ():
                features[key].add(feature["feature"])
        return features

    def areas_of_setting(self, key: str) -> frozenset[str]:
        areas = {self._areas_of_features[feature] for feature in self._features_of_settings.get(key, _NOTHING)}
        return frozenset(areas).union(area for area, chapter in self.handbook.chapters.items()
                                      if any(key in (part.settings or {}) for part in chapter.parts))

    def parts_of_setting(self, area: str, key: str) -> tuple[str, ...]:
        """The parts of the chapter that explain the setting or describe a feature that lists it, in their order."""
        features = self._features_of_settings.get(key, _NOTHING)
        return tuple(part.id for part in self._parts(area)
                     if key in (part.settings or {}) or not features.isdisjoint(part.features))

    # -- data sets ---------------------------------------------------------------------------------------------------

    @cached_property
    def _active_features(self) -> list[tuple[Mapping, str]]:
        """The active features, each with all texts of its record, one per line."""
        return [(feature, "\n".join(_texts_in(feature))) for feature in self.context.features if feature["lifecycle"] == "active"]

    def areas_of_dataset(self, dataset: str) -> frozenset[str]:
        """The areas of a data set; empty if it has no chapter yet, ``{"not_used"}`` if its record says so."""
        if dataset not in self._areas_of_datasets:
            self._areas_of_datasets[dataset] = self._find_areas_of_dataset(dataset)
        return self._areas_of_datasets[dataset]

    def _find_areas_of_dataset(self, dataset: str) -> frozenset[str]:
        record = next((record for record in self.context.datasets if record["dataset"] == dataset), None)
        if record is None:
            raise KeyError(f"docs/registry/data/ has no data set '{dataset}'")
        if record.get("area"):
            return frozenset([record["area"]])
        used_by = record.get("used_by") or ()
        steps = {stage["layer"] for stage in self.context.stages
                 if stage["stage"] in used_by or dataset in (stage.get("inputs") or ())}
        if steps:
            return frozenset(steps)
        expected_path = str(record["storage"]["expected_path"])
        return frozenset(feature["area"] for feature, text in self._active_features
                         if _names_dataset(feature, text, dataset, expected_path))

    # -- merges ------------------------------------------------------------------------------------------------------

    def areas_of_change(self, merge: Merge) -> dict[str, tuple[str, ...]]:
        """Each area that the merge concerns, with the files and settings that are the reason."""
        if merge.repository == JAVA_REPOSITORY:
            return {JAVA_AREA: merge.files} if merge.files else {}
        reasons: dict[str, list[str]] = defaultdict(list)
        for path in merge.files:
            for area in self.areas_of_file(path):
                reasons[area].append(path)
        for key in merge.settings:
            for area in self.areas_of_setting(key):
                reasons[area].append(key)
        return {area: tuple(items) for area, items in reasons.items()}
