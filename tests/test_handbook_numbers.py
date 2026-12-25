"""The numbers in the texts of the handbook and check H2 (braunschweig/documentation/handbook/numbers.py).

Defects caught: a page that shows another number than its source (a wrong row, one of two different passages, a piece
of a longer number, a decimal comma read as thousands, a rounding error of binary floats, an empty cell as zero), a
sentence whose relation no longer holds, a number typed into a text, and a wrong head that stops the check instead of
being reported.
"""
from __future__ import annotations

import sys
from dataclasses import replace
from datetime import date
from types import ModuleType, SimpleNamespace

import pytest

from braunschweig.documentation.checks import FAIL, OK, CheckContext
from braunschweig.documentation.handbook import numbers as numbers_module
from braunschweig.documentation.handbook.chapters import Chapter, Page, Part, load_handbook
from braunschweig.documentation.handbook.checks import check_handbook
from braunschweig.documentation.handbook.numbers import (NumberError, Sources, functions_of, holds, numbers_of,
                                                         resolve, show, text_problems, typed_numbers)
from tests.handbook_repository import CHAPTERS, DRIVE_PART, FLEET_CHAPTER, OWNER_PART, TABLE, repo  # noqa: F401

RUN = "docs/runs/some-run.yml"
CSV = "data/shares.csv"
SHARES = "# source: fixture\nags8,name,share,note\n03103000,Wolfsburg,0.04,\n03101000,Braunschweig,0.0255,x\n"
FACTS = ('{"run": {"residents": 1129483, "cities": [{"name": "A", "cars": 5}, {"name": "B", "cars": 8113}, '
         '{"name": "C"}, {"name": "C"}], "share": 0.727, "empty": null, "ok": true}}')


@pytest.fixture
def write(tmp_path):
    def write(path, text):
        target = tmp_path / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return Sources(tmp_path)
    return write


# -- one number ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("value, form, shown", [
    (1100608, "count", "1,100,608"), ("10,665", "count", "10,665"), ("10665", "count", "10,665"), (12.0, "count", "12"),
    ("12.0", "count", "12"), ("11.052", "decimal1", "11.1"), ("\u22123.71", "decimal1", "-3.7"),
    (0.772, "share0", "77 %"), (0.772, "share1", "77.2 %"), ("0.772", "share1", "77.2 %"),
    (67.68, "percent0", "68 %"), (67.68, "percent1", "67.7 %"),
    (11.052, "decimal0", "11"), (11.052, "decimal1", "11.1"), (11.052, "decimal2", "11.05"),
    (1129483, "million2", "1.13 million"),
    ("2026-12-05", "date", "5 December 2026"), (date(2026, 12, 5), "date", "5 December 2026"),
    (11, "word", "eleven"), (0, "word", "zero"), (12, "word", "twelve"),
    ("five years", "text", "five years"), (2026, "text", "2026"),
    # half away from zero, as the decimal digits say; most of these come out smaller with binary floats or half to even
    (2.675, "decimal2", "2.68"), ("2.675", "decimal2", "2.68"), (0.0015, "share1", "0.2 %"), (0.0005, "share1", "0.1 %"),
    (0.285 * 100, "decimal0", "29"), (0.5, "decimal0", "1"), (-2.5, "decimal0", "-3"), (1005000, "million2", "1.01 million"),
    (-0.04, "decimal1", "0.0"), ("4e-05", "share1", "0.0 %"), (12345.678, "decimal1", "12,345.7"),
])
def test_a_value_is_shown_as_a_reader_expects(value, form, shown):
    assert show(value, form) == shown


@pytest.mark.parametrize("value, form, message", [
    (True, "count", "True"), (None, "count", "None"), (float("nan"), "decimal1", "nan"), (float("inf"), "count", "inf"),
    ("", "count", "empty"), ("  ", "text", "empty"), (None, "text", "None"), (True, "text", "True"), ("nan", "text", "nan"),
    ("1,5", "decimal1", "1,5"), ("1.234,5", "decimal1", "1.234,5"), ("0,665", "decimal1", "0,665"),
    ("12,34", "count", "12,34"), ("1,2345", "count", "1,2345"), ("1.100.608", "count", "1.100.608"),
    ("12.000", "count", "12.000"), ("5.000", "word", "5.000"), ("129.483", "million2", "129.483"), ("1 100", "count", "1 100"),
    ("77 %", "percent0", "77 %"), ("03103000", "count", "03103000"),
    ("petrol", "count", "petrol"), ([1], "count", "[1]"), ({"a": 1}, "text", "a"), (10 ** 30, "count", "too large"),
    pytest.param(10 ** 400, "count", "too large", id="400 digits"),
    (0.772, "count", "whole number"), (2.5, "word", "whole number"), (13, "word", "zero to twelve"),
    (-1, "word", "zero to twelve"), ("5.12.2026", "date", "5.12.2026"), ("2026-13-01", "date", "2026-13-01"),
    (20261205, "date", "20261205"), (1, "percent2", "percent2"), (1, None, "None"), (1, ["count"], "count"),
])
def test_a_value_that_does_not_fit_is_never_shown(value, form, message):
    with pytest.raises(NumberError) as error:
        show(value, form)
    assert message in str(error.value)


# -- the sources -----------------------------------------------------------------------------------------------------

def test_a_passage_gives_its_number_and_its_file(write):
    sources = write(RUN, "notes: >\n  Of 579501 household cars,\n  23555 changed\n")
    bound = resolve({"file": RUN, "find": r"household cars, (\d+) changed", "show": "count"}, sources, {})
    assert (bound.value, bound.shown, bound.source) == (23555, "23,555", RUN)


def test_a_passage_is_found_across_the_lines_of_a_comment(write):
    sources = write("code.py", "    # the mean age of petrol\r\n    # cars is 12.05\r\n#: years, see issue\n#869\n")
    assert resolve({"file": "code.py", "find": r"petrol cars is ([\d.]+) years", "show": "decimal1"}, sources, {}).shown == "12.1"
    assert sources.text("code.py").endswith("issue #869"), "the number of an issue at a line start is no comment sign"


def test_two_different_numbers_are_never_guessed(write):                                          # review focus 2
    sources = write(RUN, "notes: fell from 28164 to 22983\nvalidation: fell from 28164 to 21000\n")
    with pytest.raises(NumberError, match="22983.*21000"):
        resolve({"file": RUN, "find": r"from 28164 to (\d+)", "show": "count"}, sources, {})


@pytest.mark.parametrize("find", [
    r"Of 579501 household cars.* (\d+) changed", r"Of 579501 household cars.*? (\d+) changed", r"Of 579501[^.]* (\d+) changed",
    r"Of 579501[\w ,]* (\d+) changed", r"Of 579501\D+(\d+) changed", r"Of 579501(?: \S+)+ (\d+) changed",
    r"(?:cars, |In freight )(\d+) changed", r"cars, (\d+) changed|none", r"cars, (?=\d)(\d+)", r"(?i)cars, (\d+) changed",
    r"cars,\s+(\d+)", r"Of 579501 (.+) changed", r"Of 579501 ([^.]+) changed", r"Of 579501 ([\w ,]+) changed"])
def test_a_pattern_cannot_reach_into_another_passage(write, find):                                # review focus 2
    sources = write(RUN, "Of 579501 household cars, 23555 changed, in freight 77 changed\n"
                         "Of 579501 household cars, 21000 changed\n")
    with pytest.raises(NumberError):
        resolve({"file": RUN, "find": find, "show": "text"}, sources, {})


@pytest.mark.parametrize("find", [r"(\d*)", r"(\d*|x)", r"(|12)", r"\d{0,2}(?P<cars>\d?)"])
def test_a_group_that_can_be_empty_is_refused(write, find):  # it once kept the search at the end of the file for ever
    with pytest.raises(NumberError, match="empty"):
        resolve({"file": RUN, "find": find, "show": "count"}, write(RUN, "12"), {})


@pytest.mark.parametrize("text, find, words", [
    ("fell from 5 to 6 to 7", r"\d+ to (\d+)", ["6, 7"]),
    ("Of 579501 cars, 23555 changed. Of 1100 cars, 77 changed", r"Of \d+ cars, (\d+) changed", ["23555, 77"]),
    ("7 cars, later 10,665 cars", r"(\d+) cars", ["10,665"]), ("15 to 7", r"5 to (\d+)", ["'15'"])])
def test_overlapping_passages_and_cut_edges_are_seen(write, text, find, words):
    with pytest.raises(NumberError) as error:
        resolve({"file": RUN, "find": find, "show": "count"}, write(RUN, text), {})
    assert [word for word in words if word not in str(error.value)] == [], str(error.value)


@pytest.mark.parametrize("text, form, shown", [
    ("of 10,665 cars and of 10665 cars", "count", "10,665"), ("of 0.77 cars, of 0.770 cars", "share0", "77 %")])
def test_the_same_number_found_twice_is_one_number(write, text, form, shown):
    assert resolve({"file": RUN, "find": r"of ([\d.,]+) cars", "show": form}, write(RUN, text), {}).shown == shown


@pytest.mark.parametrize("text, find, whole", [
    ("to 22,983 cars", r"to (\d+)", "22,983"), ("is 26.769%", r"is (\d+)", "26.769"), ("LIMIT = 100_000", r"= (\d+)", "100_000"),
    ("fell to 579501.", r"to \d+(\d)", "579501"), ("about 15 000 legs", r"about (\d+)", "15 000"),
    ("to 22'983 cars", r"to (\d+)", "22'983"),
    ("to 22\u2019983 cars", r"(\d+) cars", "22\u2019983"),
    ("control 12 247 h", r"(\d+) h", "12 247"), ("of 1\u00a0100\u202f608 cars", r"(\d+) cars", "1 100 608"),
    ("share of .772", r"of \.(\d+)", ".772"), ("by 1.2e-05", r"by ([\d.]+)", "1.2e-05"),
])
def test_a_piece_of_a_longer_number_is_refused(write, text, find, whole):
    with pytest.raises(NumberError) as error:
        resolve({"file": RUN, "find": find, "show": "text"}, write(RUN, text), {})
    assert f"'{whole}'" in str(error.value)


@pytest.mark.parametrize("text, find", [
    ("Goslar -3.71pp", r"Goslar -([\d.]+)pp"), ("Goslar \u22123.71pp", r"([\d.]+)pp"), ("(-3.71", r"([\d.]+)"),
    ("-3.71pp", r"([\d.]+)pp"), ("aged 12-14", r"aged 12(-\d+)"), ("Goslar \u20113.71pp", r"([\d.]+)pp"),
    ("gap: - 5 cars", r"(\d+) cars"), ("(- 5 cars)", r"- (\d+)"), ("gap = \u2212 5 cars", r"(\d+) cars"),
    ("- 5 cars", r"(\d+) cars")])
def test_a_sign_is_neither_dropped_nor_invented(write, text, find):
    with pytest.raises(NumberError, match="sign"):
        resolve({"file": RUN, "find": find, "show": "decimal2"}, write(RUN, text), {})


@pytest.mark.parametrize("text, find, shown", [
    ("fell to 8212.", r"to (\d+)", "8212"), ("CUTS = (65, 100)", r"\((\d+)", "65"), ("date: '2026-12-05'", r"'([\d-]+)'",
    "2026-12-05"),
    ("aged 12-14 years", r"-(\d+) years", "14"), ("1 - 5 %", r"- (\d+) %", "5"), ("the fleet - 5 cars", r"(\d+) cars", "5"),
    ("aged 12\u201114 years", r"(\d+) years", "14"), ("5%-10%", r"-(\d+)", "10"),
    ("Goslar -3.71pp", r"Goslar (-[\d.]+)pp", "-3.71"),
    ("in 2025 665 cars", r"(\d+) cars", "665"),
   
    ("100kW", r"(\d+)", "100"), ("**0.772 against", r"([\d.]+)", "0.772"), ("a 5-year proxy", r"a (\d)", "5")])
def test_a_whole_number_is_not_taken_for_a_piece(write, text, find, shown):
    assert resolve({"file": RUN, "find": find, "show": "text"}, write(RUN, text), {}).shown == shown


@pytest.mark.parametrize("binding, value, shown, source", [
    ({"table": CSV, "where": {"ags8": "03101000"}, "column": "share", "show": "share1"}, 0.0255, "2.6 %", CSV),
    ({"table": CSV, "count": "rows", "show": "word"}, 2, "two", CSV),
    ({"table": CSV, "count": "name", "show": "count"}, 2, "2", CSV),
    ({"field": "facts.json", "path": "run/residents", "show": "million2"}, 1129483, "1.13 million", "facts.json"),
    ({"field": "facts.json", "path": "run/cities/name=B/cars", "show": "count"}, 8113, "8,113", "facts.json"),
    ({"field": "clock.yml", "path": "date", "show": "date"}, date(2026, 12, 5), "5 December 2026", "clock.yml"),
    ({"function": "largest_gap", "show": "decimal1"}, 2.25, "2.3", CSV),
])
def test_each_kind_of_source_gives_value_text_and_file(files, binding, value, shown, source):
    bound = resolve(binding, files, {"largest_gap": lambda sources: (len(sources.rows(CSV)) + 0.25, CSV)})
    assert (bound.value, bound.shown, bound.source) == (value, shown, source)


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    """Files that a binding can name, right and wrong ones; written once, because the tests only read them."""
    root = tmp_path_factory.mktemp("sources")
    (root / "data").mkdir()
    (root / "docs/runs").mkdir(parents=True)
    for path, text in ((CSV, SHARES), (RUN, "Of 579501 household cars\n"), ("facts.json", FACTS), ("broken.json", "{"),
                       ("double.json", '{"a": 1, "a": 2}'), ("double.yml", "a: 1\nb: 1\na: 2\n"),
                       ("clock.yml", "run: {time: 1:30}\ndate: 2026-12-05\n"), ("data/none.csv", "ags8,share\n"),
                       ("data/double.csv", "ags8,share,share\n03103000,1,2\n"),
                       ("data/ragged.csv", "ags8,share\n03103000,1,2\n"),
                       ("data/quote.csv", 'ags8,share\n03103000,"1\n03101000,2\n'),
                       ("values.json", '{"a": 0.02, "b": 0.05, "cars": 12, "none": null}')):
        (root / path).write_text(text, encoding="utf-8")
    return Sources(root)


def _cell(**change):
    binding = {"table": CSV, "where": {"ags8": "03103000"}, "column": "share", "show": "share1", **change}
    return {key: value for key, value in binding.items() if value is not None}


def _passage(find=r"Of (\d+)", **change):
    return {"file": RUN, "find": find, "show": "count", **change}


def _raises(sources):
    return {}["gone"]


FUNCTIONS = {"broken": _raises, "alone": lambda sources: 5, "gone": lambda sources: (5, "data/gone.csv")}


@pytest.mark.parametrize("binding, words", [
    (_cell(table="data/gone.csv"), ["data/gone.csv", "does not exist"]),
    (_cell(table="../shares.csv"), ["../shares.csv", "relative to the repository"]),
    (_cell(table="data\\shares.csv"), ["relative to the repository"]),
    (_cell(table="d" * 5000), ["does not exist"]),
    (_cell(where={"ags8": "03103999"}), ["0 rows", CSV, "03103999"]),
    (_cell(where={"ags8": 0o3103000}), ["0 rows", "quotes"]),
    (_cell(where=None), ["2 rows"]),
    (_cell(where={"ags": "03103000"}), ["no column 'ags'", "ags8"]),
    (_cell(where={"name": False}), ["quotes"]),
    (_cell(where=["ags8"]), ["'where'"]),
    (_cell(column="ev_share"), ["no column 'ev_share'", "share"]),
    (_cell(column="name"), ["Wolfsburg", "no number", CSV]),
    (_cell(column="note"), ["empty", CSV]),
    (_cell(table="data/none.csv"), ["data/none.csv", "no rows"]),
    (_cell(table="data/double.csv"), ["'share'", "twice"]),
    (_cell(table="data/ragged.csv"), ["data/ragged.csv", "cells"]),
    (_cell(table="data/quote.csv"), ["data/quote.csv", "no valid CSV"]),
    ({"table": CSV, "count": "note", "show": "count"}, ["empty"]),
    ({"table": CSV, "count": "ags", "show": "count"}, ["no column 'ags'"]),
    ({"table": CSV, "count": "rows", "where": {"ags8": "03103000"}, "show": "count"}, ["where", "is no binding"]),
    ({"field": "facts.json", "path": "run/persons", "show": "count"}, ["run/persons", "residents"]),
    ({"field": "facts.json", "path": "run/cities/1/cars", "show": "count"}, ["run/cities/1", "position"]),
    ({"field": "facts.json", "path": "run/cities/name=D/cars", "show": "count"}, ["run/cities/name=D", "0 entries"]),
    ({"field": "facts.json", "path": "run/cities/name=C/name", "show": "text"}, ["run/cities/name=C", "2 entries"]),
    ({"field": "facts.json", "path": "run/residents/all", "show": "count"}, ["run/residents/all"]),
    ({"field": "facts.json", "path": "run", "show": "text"}, ["facts.json"]),
    ({"field": "facts.json", "path": "run/empty", "show": "count"}, ["None"]),
    ({"field": "facts.json", "path": "run/ok", "show": "count"}, ["True"]),
    ({"field": "broken.json", "path": "run", "show": "count"}, ["broken.json"]),
    ({"field": "double.json", "path": "a", "show": "count"}, ["double.json", "'a'", "twice"]),
    ({"field": "double.yml", "path": "a", "show": "count"}, ["double.yml", "'a'", "twice"]),
    ({"field": "clock.yml", "path": "run/time", "show": "count"}, ["1:30"]),
    ({"field": CSV, "path": "a", "show": "count"}, ["neither JSON nor YAML"]),
    (_passage(r"In total (\d+)"), [RUN, r"In total (\d+)", "passage"]),
    (_passage(r"Of \d+"), ["exactly one group"]),
    (_passage(r"(Of) (\d+)"), ["exactly one group"]),
    (_passage(r"Of (\d+"), ["no valid pattern"]),
    (_passage(r"Of.* (\d+)"), ["gap", r"\d+"]),
    (_passage(show="counts"), ["counts", "count", "share1"]),
    (_passage(r"household (\w+)"), ["cars", "no number"]),
    ({"function": "smallest_gap", "show": "count"}, ["smallest_gap", "alone"]),
    ({"function": "broken", "show": "count"}, ["broken", "KeyError"]),
    ({"function": "alone", "show": "count"}, ["alone", "value and source"]),
    ({"function": "gone", "show": "count"}, ["data/gone.csv", "does not exist"]),
    ({"file": RUN, "find": r"Of (\d+)"}, ["show", "is no binding"]),
    ({"file": RUN, "find": 5, "show": "count"}, ["'find'", "text"]),
    ({"file": [RUN], "find": r"Of (\d+)", "show": "count"}, ["'file'", "text"]),
    ({"show": "count"}, ["is no binding"]),
    ("579501", ["579501", "is no binding"]),
])
def test_a_number_without_a_clear_source_says_what_is_wrong(files, binding, words):
    with pytest.raises(NumberError) as error:
        resolve(binding, files, FUNCTIONS)
    assert [word for word in words if word not in str(error.value)] == [], str(error.value)


def test_a_file_is_read_once(write, tmp_path):
    sources = write(CSV, SHARES)
    first = sources.rows(CSV)
    (tmp_path / CSV).unlink()
    assert sources.rows(CSV) is first and "Wolfsburg" in sources.text(CSV)


# -- relations -------------------------------------------------------------------------------------------------------

VALUES = {"a": 0.3, "b": 0.2, "c": "10,665", "zero": 0, "word": "petrol", "min": 4}


@pytest.mark.parametrize("condition, expected", [
    ("a > b", True), ("a < b", False), ("a >= 0.3 and b != 0.3", True), ("a < b or b <= 0.2", True), ("not a == b", True),
    ("a - b == 0.1", True), ("a * 10 + b / 2 == 3.1", True), ("abs(b - a) < 0.1", False), ("min(a, b, 1) == b", True),
    ("max(a, b) == a", True), ("0 < b < a < 1", True), ("c == 10665", True), ("-a < +b", True), (" min > 3 ", True)])
def test_a_relation_is_computed_with_the_exact_values(condition, expected):
    assert holds(condition, VALUES) is expected


@pytest.mark.parametrize("condition, message", [
    ("__import__('os')", "__import__"), ("a > 0 or __import__('os')", "__import__"), ("a.real > 0", "a.real"),
    ("a ** 2 > 0", "a ** 2"), ("a in b", "a in b"), ("a is b", "a is b"), ("[a] > 0", "[a]"), ("(lambda: a)() > 0", "lambda"),
    ("a > 0 if b else a > 1", "if"), ("a > 'x'", "'x'"), ("a > True", "True"), ("abs(a, b) > 0", "abs"), ("min(*a) > 0", "min"),
    ("round(a) > 0", "round"), ("max(a, b, key=abs) > 0", "max"), ("a", "comparison"), ("a + b", "comparison"),
    ("(a > b) + 1 > 0", "a > b"), ("not a", "not a"), ("d > 0", "'d'"), ("a > 0 or d > 0", "'d'"), ("word > 0", "petrol"),
    ("a / zero > 0", "zero"), ("a >", "a >"), ("", "empty"), (True, "True"), (None, "None"), ("a > b; b", "a > b; b"),
    ("a \0> b", "relation"), pytest.param("(" * 500 + "a" + ")" * 500, "relation", id="500 brackets"),
    pytest.param("not " * 5000 + "a > b", "relation", id="5000 times not"),
    ("a > 1e999", "inf"), pytest.param("a > 1" + "0" * 400, "too large", id="400 digits")])
def test_a_relation_refuses_everything_else(condition, message):
    with pytest.raises(NumberError) as error:
        holds(condition, VALUES)
    assert message in str(error.value)


# -- typed numbers ---------------------------------------------------------------------------------------------------

def test_a_typed_number_is_found_and_a_name_is_not():
    text = "MiD 2023 covers 12 districts (ADR-0085, step 4, RegioStaR 7, FZ 27.10). [[n:cars]] cars, `fleet_2025`."
    assert [hit for hit in typed_numbers(text, ["FZ 27.10"]) if "12" in hit] and len(typed_numbers(text, ["FZ 27.10"])) == 1


@pytest.mark.parametrize("text", [
    "SrV 2023 and Zensus 2022, EPSG:25832.", "RegioStaR 17 types", "Euro 6 cars, Euro 6d-temp, stages 6ab, 6d-temp or 6d and 6e.",
    "Steps 6 to 10, steps 5 and 9, steps 1, 2 and 11.", "(1) Households own cars.\n\n(12) Cars have owners.",
    "### 10. Consistency", "Planned in issue #869 (issues #12 and #13).", "The survey MiD\n2023 is used.",
    "``a 1 ` 2`` and `b 3`, (`c4`)", "```\nx = 5\n```", "~~~text\n```\n5\n~~~",
    "[text](/runs/2026.md#step-3) and [b](<a 5> \"title\")",
    "<https://example.org/2026>, https://example.org/a?b=5",
    "[[eq: t = \\frac{1}{2} <limit>]] [[m: x_1]] [[fig:map2]] [[tab:t2|Caption]]",
    "The type catalog (HSN/TSN) by FZ\n27.10, table A7.2."])
def test_names_marks_code_and_link_targets_are_no_typed_numbers(text):
    assert typed_numbers(text, ["FZ 27.10", "A7.2"]) == []


@pytest.mark.parametrize("text, found", [
    ("In 2023, 579,501 cars.", ["2023", "579,501"]), ("## 12 districts", ["12"]), ("## 1.13 million", ["1.13"]),
    ("Euro 60 and Euro 5.50", ["60", "5.50"]), ("ADR-00851", ["00851"]), ("MiD 2023,5", ["2023,5"]), ("MiD 20235", ["20235"]),
    ("In steps 5 and 9, 12 districts", ["12"]), ("In steps 5, 12 districts", ["12"]), ("In step 4 and 12 districts", ["12"]),
    ("Step\n\n4 districts", ["4"]), ("[12 districts](a.md)", ["12"]), ("[a](b.md \"12 districts\")", ["12"]),
    ("a](12 districts)", ["12"]), ("[[tab:t|The 12 districts]]", ["12"]), ("[[579,501]]", ["579,501"]),
    ("[[eq: x = 1\n12 districts ]]", ["1", "12"]), ("[[eq: x and 12 [[n:cars]]", ["12"]),
    ("\\`12 districts\\`", ["12"]), ("- a ` b\n- 12 cars ` c", ["12"]), ("## A ` b\n12 cars and `c`", ["12"]),
    ("| a ` | 12 | ` |", ["12"]), ("it`s 12, isn`t it", ["12"]), ("x`12, b` y", ["12"]), ("|`|12|`|", ["12"]),
    ("`a\nb` 12 `c`", ["12"]), ("[[x:12 districts]]", ["12"]),
    ("A ` alone.\n\n12 districts and `b`", ["12"]), ("```{note}\nThe 12 districts\n```\n7 more\n```\n5\n```", ["12", "7"]),
    ("```\nx = 5\n\n12 districts", ["5", "12"]), (":::{note}\n12 districts\n:::", ["12"]), ("| 12 | [[n:x]] |", ["12"]),
    ("FZ 27.105 and 2FZ 27.10", ["27.105", "2", "27.10"])])
def test_a_typed_number_is_found_beside_them(text, found):
    assert [hit.split(" in ")[0] for hit in typed_numbers(text, ["FZ 27.10"])] == found


# -- a chapter -------------------------------------------------------------------------------------------------------

def _value(name, show="count"):
    """A binding to a field of ``values.json``."""
    return {"field": "values.json", "path": name, "show": show}


A, B, CARS = _value("a", "share0"), _value("b", "share0"), _value("cars")


def _chapter(body="[[n:cars]] cars", numbers=None, part=None, **fields):
    parts = () if part is None else (Part(**{"area": "fleet", "id": "drive", "file": DRIVE_PART, "body": "", "title": "Drive",
                                             "order": 10, "text": "Drive.", **part}),)
    return Chapter(area="fleet", title="Fleet", card="Cars", group="Traffic", order=10, file=FLEET_CHAPTER, body=body,
                   parts=parts, numbers={"cars": CARS} if numbers is None else numbers, **fields)


def test_a_relation_that_no_longer_holds_names_file_part_and_sentence(repo):  # noqa: F811
    repo.replace(DRIVE_PART, "[[n:ev_share]] of the cars", "The highest share is observed in Wolfsburg:")
    repo.write("one.csv", "x,y\n0.02,0.05\n")
    cell = {name: {"table": "one.csv", "column": column, "show": "share0"} for name, column in (("a", "x"), ("b", "y"))}
    repo.part("fleet", "drive", relations=[{"holds": "a > b", "sentence": "The highest share is observed in Wolfsburg"}],
              numbers=cell)
    problem, = numbers_of(load_handbook(repo.root).chapters["fleet"], Sources(repo.root), {}).problems
    assert (problem.file, problem.part) == (DRIVE_PART, "drive")
    assert "The highest share is observed in Wolfsburg" in problem.message and "a > b" in problem.message


def test_a_number_of_the_chapter_is_visible_in_all_parts_and_one_of_a_part_only_there(files):
    chapter = _chapter(part={"body": "[[n:cars]], [[n:a]]", "numbers": {"a": A}}, headline={"number": "cars", "label": "cars"})
    numbers = numbers_of(chapter, files, {})
    assert numbers.problems == ()
    assert {name: bound.shown for name, bound in numbers.of("drive").items()} == {"cars": "12", "a": "2 %"}
    assert list(numbers.of("")) == ["cars"]


def test_a_number_used_only_in_a_part_a_formula_a_headline_or_a_relation_is_used(files):
    relation = {"holds": "a < b", "sentence": "The share  rises"}
    chapter = _chapter("[[m: x < <b>]] The share\nrises.", {"cars": CARS, "a": A, "b": B, "c": CARS}, relations=(relation,),
                       headline={"number": "c", "label": "cars"}, part={"body": "[[n:cars]]"})
    assert numbers_of(chapter, files, {}).problems == ()


@pytest.mark.parametrize("item, part, words", [
    (_chapter("[[n:cars]] of [[n:car]] and [[n:car]]"), "", ["[[n:car]]", "'numbers'"]),
    (_chapter("[[n:cars]] [[n: cars]]"), "", ["[[n: cars]]"]),
    (_chapter("[[n:cars]] [[eq: x = <limit>]]"), "", ["<limit>"]),
    (_chapter(headline={"number": "car", "label": "cars"}), "", ["headline", "'car'"]),
    (_chapter("No number."), "", ["'cars'", "nobody uses"]),
    (_chapter("`[[n:cars]]` is a mark."), "", ["'cars'", "nobody uses"]),
    (_chapter(part={"body": "[[n:a]]"}), "drive", ["[[n:a]]"]),
    (_chapter("[[n:cars]] [[n:a]]", part={"body": "[[n:a]]", "numbers": {"a": A}}), "", ["[[n:a]]"]),
    (_chapter(part={"body": "[[n:cars]]", "numbers": {"cars": A}}), "drive", ["'cars'", FLEET_CHAPTER]),
    (_chapter(part={"numbers": {"a": A}}), "drive", ["'a'", "nobody uses"]),
    (_chapter(numbers={"cars": _value("none")}), "", ["'cars'", "values.json", "None"]),
    (_chapter("text", {5: CARS}), "", ["5", "name"]),
    (_chapter("[[n:car-s]]", {"car-s": CARS}), "", ["'car-s'", "name"]),
    (_chapter(numbers={"cars": 579501}), "", ["'cars'", "579501"]),
    (_chapter(relations=("cars > 3",)), "", ["relation", "holds", "sentence"]),
    (_chapter(relations=({"holds": "cars > 3"},)), "", ["relation", "sentence"]),
    (_chapter(relations=({"holds": True, "sentence": "cars"},)), "", ["relation", "True"]),
    (_chapter(relations=({"holds": "cars > 3", "sentence": " "},)), "", ["relation", "sentence"]),
    (_chapter(relations=({"holds": "cars > car", "sentence": "cars"},)), "", ["cars > car", "'car'"]),
    (_chapter(relations=({"holds": "3 > 2", "sentence": "cars"},)), "", ["3 > 2", "no number"]),
    (_chapter(relations=({"holds": "cars > 3", "sentence": "The cars"},)), "", ["cars > 3", "The cars", "no longer occurs"]),
    (_chapter(relations=({"holds": "cars / 0 > 3", "sentence": "cars"},)), "", ["zero"]),
    (Page(id="about", file="docs/handbook/pages/about.md", title="About", body="[[n:cars]]"), "", ["[[n:cars]]"]),
])
def test_a_wrong_head_or_text_is_one_problem_with_file_and_part(files, item, part, words):
    problem, = numbers_of(item, files, {}).problems
    assert (problem.file, problem.part) == (DRIVE_PART if part else item.file, part)
    assert [word for word in words if word not in problem.message] == [], problem.message


@pytest.mark.parametrize("body, marks", [
    ("[[x:12 districts]]", ["[[x:12 districts]]"]), ("[[N:cars]] and [[n:cars]", ["[[N:cars]]", "[[n:cars]"]),
    ("[[glance]]", ["[[glance]]"]), ("[[fig:map|The districts]] [[t:x|12]]", ["[[fig:map|The districts]]", "[[t:x|12]]"]),
    ("[[n:cars|12]]", ["[[n:cars|12]]"]), ("[[m: P(a|b)]] [[eq: |x| = y]]", []),
    ("[n:cars]] [n:cars]", ["[n:cars]", "[n:cars]"]), ("[[ n:cars]]", ["[[ n:cars]]"]),
    ("[[eq: x\n= y]]", ["[[eq: x", "]]"]),
    ("`[[x:a]]` [[n:cars]] [[tab:t|A [b]]] [[t:t]] [[eq: a [b] ]] [[m: a]] [[picture:p]] [[fig:f]] [[f:f]] [a](b.md)", [])])
def test_a_mark_that_does_not_exist_is_a_problem(body, marks):
    messages = [problem.message for problem in text_problems(_chapter(body)) if "mark" in problem.message]
    assert len(messages) == len(marks) and all(mark in message for mark, message in zip(marks, messages)), messages


@pytest.mark.parametrize("name", ["579,501", "77 %", "77%", "12 districts", "12 km", "12km", "5 km grid", "covers 12 districts",
    "about 12",
                                  "In Wolfsburg 12 cars", "In Wolfsburg 12km", "In Wolfsburg 12 MW", "Table 5 %", "46251-02"])
def test_a_number_with_its_unit_is_no_name(name):
    problem, = text_problems(_chapter(names=(name,)))
    assert (problem.file, problem.part) == (FLEET_CHAPTER, "") and f"'{name}'" in problem.message and "'names'" in problem.message


def test_a_name_with_its_own_letters_is_a_name():
    names = ("FZ 27.10", "HBEFA 5.1", "A7.2", "SV 2.2.1", "Table 5", "Destatis 46251-02", "Districts (46251-02)", "CO2",
    "RegioStaR")
    assert text_problems(_chapter(names=names)) == []


HEAD = {"title": "The 12 parts", "card": "In 12 parts", "headline": {"number": "cars", "label": "cars of 12"},
        "source_groups": {"kba": {"title": "KBA", "note": "Of 12 tables", "colour": "work2"}}}
PART_HEAD = {"title": "The 12 parts", "short": "12 parts", "text": "In 12 parts.", "gives": ("Number", "12 values"),
             "brief": "12 values", "settings": {"limit_5": "Trips above 12 km"},
             "sources": ({"data": "mid2023_b1", "label": "12 tables", "group": "mid"},)}


@pytest.mark.parametrize("item, part, key", [
    *((replace(_chapter(), **{key: value}), "", key) for key, value in HEAD.items()),
    (_chapter(source_groups={"kba": {"title": "The 12 tables", "note": "Registrations"}}), "", "source_groups"),
    *((_chapter(part={key: value}), "drive", key) for key, value in PART_HEAD.items()),
    (Page(id="about", file="docs/handbook/pages/about.md", title="The 12 parts", body=""), "", "title")])
def test_a_number_typed_into_a_sentence_of_the_head_is_a_problem(item, part, key):
    problem, = text_problems(item)
    assert (problem.file, problem.part) == (DRIVE_PART if part else item.file, part)
    assert f"'{key}'" in problem.message and "12 in " in problem.message


def test_a_head_may_use_the_same_names_but_no_marks():
    assert text_problems(_chapter(names=("Table 5",), part={"text": "Rows of Table 5 and Euro 6."})) == []
    problem, = text_problems(_chapter(part={"text": "The [[n:cars]] cars of MiD 2023."}))
    assert problem.part == "drive" and "mark" in problem.message and "[[n:cars]]" in problem.message


def test_a_number_that_fails_is_missing_and_reported_once(files):
    relation = {"holds": "cars > a", "sentence": "cars"}
    chapter = _chapter(numbers={"cars": _value("gone"), "a": A}, relations=(relation,), part={"body": "[[n:cars]]"})
    numbers = numbers_of(chapter, files, {})
    assert len(numbers.problems) == 1 and "'cars'" in numbers.problems[0].message
    assert "cars" not in numbers.of("") and "cars" not in numbers.of("drive") and "a" in numbers.of("drive")


def test_a_name_that_is_bound_twice_shows_neither_number(files):
    numbers = numbers_of(_chapter(part={"body": "[[n:cars]]", "numbers": {"cars": A}}), files, {})
    assert numbers.of("drive") == {} and numbers.of("")["cars"].shown == "12"


# -- functions of a chapter and the check ----------------------------------------------------------------------------

def test_the_functions_of_a_chapter_come_from_its_figures(monkeypatch, tmp_path):
    package = f"{numbers_module.__package__}.figures"
    monkeypatch.setitem(sys.modules, package, SimpleNamespace(__path__=[str(tmp_path)]))
    for name in ("freight", "home", "work"):
        monkeypatch.delitem(sys.modules, f"{package}.{name}", raising=False)
    fleet = ModuleType(f"{package}.fleet")
    fleet.NUMBERS = {"largest_gap": len}
    monkeypatch.setitem(sys.modules, f"{package}.fleet", fleet)
    (tmp_path / "home.py").write_text("import a_library_that_is_missing\n", encoding="utf-8")
    assert functions_of("fleet") == {"largest_gap": len}
    assert functions_of("work") == {}, "a chapter without figures has no functions"
    with pytest.raises(ModuleNotFoundError, match="a_library_that_is_missing"):
        functions_of("home")


def _h2(root):
    return [finding for finding in check_handbook(CheckContext(str(root), use_dag_extraction=False))
            if finding.check == "H2-numbers"]


def test_h2_passes_for_the_small_repository_and_names_each_wrong_text(repo):  # noqa: F811
    assert [finding.severity for finding in _h2(repo.root)] == [OK]
    repo.replace(TABLE, "03103000", "03103999")
    repo.replace(OWNER_PART, "The number of cars", "The number of 12 cars")
    repo.write("docs/handbook/pages/about.md", "---\ntitle: About\nnames: [Table 5]\n---\nTable 5 has 7 rows.\n")
    repo.write(f"{CHAPTERS}/work/age.md", "---\ntitle: Age\norder: 10\ntext: Age.\n---\nA chapter without a text: 5 [[n:x]]\n")
    findings = {finding.record: finding for finding in _h2(repo.root)}
    assert set(findings) == {DRIVE_PART, OWNER_PART, "docs/handbook/pages/about.md"}
    assert all(finding.severity == FAIL and finding.record in finding.message for finding in findings.values())
    assert "0 rows" in findings[DRIVE_PART].message
    assert "number of 12 cars" in findings[OWNER_PART].message
    assert "7 in " in findings["docs/handbook/pages/about.md"].message


def test_h2_reads_the_head_of_a_chapter_without_a_text(repo):  # noqa: F811
    repo.replace(f"{CHAPTERS}/work/chapter.md", "The area work in short", "Workplaces of 12 districts")
    finding, = _h2(repo.root)
    assert (finding.record, finding.severity) == (f"{CHAPTERS}/work/chapter.md", FAIL) and "'card'" in finding.message


def test_the_names_of_the_chapter_apply_in_its_parts(repo):  # noqa: F811
    repo.replace(OWNER_PART, "The number of cars", "By FZ 27.10, the number of cars")
    assert [finding.record for finding in _h2(repo.root)] == [OWNER_PART]
    repo.replace(FLEET_CHAPTER, "comparison: input", "comparison: input\nnames: [FZ 27.10]")
    assert [finding.severity for finding in _h2(repo.root)] == [OK]
