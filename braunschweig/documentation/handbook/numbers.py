"""Bind every number of a handbook text to its source (check H2).

A text holds a name, ``[[n:cars]]``. The head of the file says under ``numbers`` where the value comes from and how it
is shown. A binding is one of these, and any other set of keys is an error:

- ``{table, where, column, show}``: one cell of a CSV file; ``where`` must match exactly one row;
- ``{table, count, show}``: the number of rows (``count: rows``) or of the different values of a column;
- ``{field, path, show}``: a field of a JSON or YAML file, its keys joined by ``/``; ``name=Wolfsburg`` chooses the
  entry of a list that has this value;
- ``{file, find, show}``: a passage of any text file; ``find`` holds its words and one group around the number;
- ``{function, show}``: a function of the chapter (``NUMBERS`` in ``figures/<area>.py``), which returns value and source.

A source that is missing, ambiguous or no number raises ``NumberError``; nothing is guessed and there is no default
value. ``numbers_of`` turns each error of a chapter into a ``Problem``, so that a wrong head never stops the check.
"""
from __future__ import annotations

import ast
import csv
import importlib
import io
import json
import math
import operator
import re
import reprlib
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Callable, Mapping, Sequence

from braunschweig.documentation.handbook.chapters import Chapter, Page, Part, Problem, load_yaml, unique_keys


class NumberError(ValueError):
    """A number or a relation that cannot be used; the message says why and what to change."""


_shortened = reprlib.Repr()
_shortened.maxstring = _shortened.maxother = 200
_shortened.maxlist = _shortened.maxdict = 12


def _short(value: object) -> str:
    """A value for a message; a whole file or table is cut."""
    return _shortened.repr(value)


@dataclass(frozen=True)
class Bound:
    """A number with its source: the unrounded value, the text on the page and the path of the file in the repository."""

    value: object
    shown: str
    source: str


# -- how a value is shown --------------------------------------------------------------------------------------------

#: A number as text: digits with an optional decimal point, thousands separated by commas or not at all. A decimal
#: comma (``1,5``, ``0,665``) and a key with a leading zero (``03103000``) do not match, so they are never read as
#: another number.
_MINUS = "\u2212"
_NUMBER = re.compile(rf"[+{_MINUS}-]?(?:0|[1-9][0-9]*|[1-9][0-9]{{0,2}}(?:,[0-9]{{3}})+)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]{{1,3}})?")
#: ``12.000`` is 12 in English and 12,000 in German. In a form for whole numbers it is refused; ``11.052 kW`` is fine.
_EITHER_WAY = re.compile(rf"[+{_MINUS}-]?[1-9][0-9]{{0,2}}\.[0-9]{{3}}")
_WHOLE_FORMS = ("count", "word", "million2")
#: Form: digits after the decimal point, power of ten the value is multiplied by, unit.
_ROUNDED = {"share0": (0, 2, " %"), "share1": (1, 2, " %"), "percent0": (0, 0, " %"), "percent1": (1, 0, " %"),
            "decimal0": (0, 0, ""), "decimal1": (1, 0, ""), "decimal2": (2, 0, ""), "million2": (2, -6, " million")}
FORMS = ("count", *_ROUNDED, "date", "word", "text")
_WORDS = "zero one two three four five six seven eight nine ten eleven twelve".split()
_MONTHS = "January February March April May June July August September October November December".split()
#: Larger numbers are refused: they are a mistake, and all smaller ones are rounded exactly.
_LARGEST_POWER = 20


def _decimal(value: object) -> Decimal:
    """The number as decimal digits. A float counts with its 15 reliable digits, so 0.285 * 100 is 28.5."""
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise NumberError("the value is empty")
        if not _NUMBER.fullmatch(text):
            raise NumberError(f"'{text}' is no number: expected digits with a decimal point, such as 1100608, 1,100,608 "
                              "or 0.772")
        number = Decimal(text.replace(",", "").replace(_MINUS, "-"))
    elif (isinstance(value, bool) or not isinstance(value, (int, float))
          or (isinstance(value, float) and not math.isfinite(value))):
        raise NumberError(f"{_short(value)} is no number")
    else:
        number = Decimal(f"{value:.15g}") if isinstance(value, float) else Decimal(value)
    if number.adjusted() > _LARGEST_POWER:
        raise NumberError(f"the number is too large to be shown (more than {_LARGEST_POWER + 1} digits)")
    return number


def _date(value: object) -> date:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value.strip()):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass  # a day that does not exist, reported below
    raise NumberError(f"{_short(value)} is no date such as 2026-12-05")


def _text(value: object) -> str:
    if (isinstance(value, bool) or not isinstance(value, (str, int, float, date))
            or str(value).strip().lower().lstrip("+-") in ("nan", "inf", "infinity")):
        raise NumberError(f"{_short(value)} is neither a text nor a number")
    if not str(value).strip():
        raise NumberError("the value is empty")
    return str(value)


def _rounded(number: Decimal, digits: int) -> str:
    # Adding zero turns a negative zero into zero: -0.04 is shown as 0.0, not as -0.0.
    return f"{number.quantize(Decimal(1).scaleb(-digits), rounding=ROUND_HALF_UP) + 0:,f}"


def _check_form(form: object) -> None:
    if not isinstance(form, str) or form not in FORMS:
        raise NumberError(f"'show' is {form!r}, it must be one of {list(FORMS)}")


def show(value: object, form: str) -> str:
    """The text of a value in one of the ``FORMS``.

    Numbers are rounded half away from zero in decimal arithmetic, as a reader expects: 2.675 with ``decimal2`` is
    2.68 and the share 0.0015 with ``share1`` is 0.2 % (binary floats give 2.67 and 0.1 %). A string is read exactly: a
    comma separates thousands, so ``10,665`` is 10665, and ``1,5`` and ``1.234,5`` are errors. ``count`` and ``word`` do
    not round: a value with a fraction is an error. ``text`` is unchanged. An empty value, None, a bool, NaN and
    infinity are errors in every form.
    """
    _check_form(form)
    if form == "text":
        return _text(value)
    if form == "date":
        day = _date(value)
        return f"{day.day} {_MONTHS[day.month - 1]} {day.year}"
    if form in _WHOLE_FORMS and isinstance(value, str) and _EITHER_WAY.fullmatch(value.strip()):
        raise NumberError(f"'{value.strip()}' may mean thousands, as in German, or a fraction: with 'show: {form}' the "
                          "source must write it as 12000 or 12,000")
    number = _decimal(value)
    if form in _ROUNDED:
        digits, power, unit = _ROUNDED[form]
        return _rounded(number.scaleb(power), digits) + unit
    if number != number.to_integral_value():
        raise NumberError(f"{value} is no whole number, which 'show: {form}' needs: use decimal0 to round it")
    if form == "count":
        return _rounded(number, 0)
    if not 0 <= number < len(_WORDS):
        raise NumberError(f"{value} has no word: 'show: word' is for zero to twelve, use count")
    return _WORDS[int(number)]


def _plain_number(value: object) -> int | float:
    """The unrounded number; a string becomes an int or a float."""
    number = _decimal(value)
    if not isinstance(value, str):
        return value  # type: ignore[return-value]  # checked by _decimal
    return int(number) if number == number.to_integral_value() else float(number)


def _value(raw: object, form: str) -> object:
    """What the raw content of a source means in this form; two passages with equal values are the same number."""
    return raw if form == "text" else _date(raw) if form == "date" else _plain_number(raw)


# -- the files -------------------------------------------------------------------------------------------------------

#: A comment sign at the start of a line; ``#869`` is the number of an issue that a line break moved there.
_COMMENT_SIGN = re.compile(r"^[ \t]*(?:#+:?|//+)(?![0-9])", re.M)


class Sources:
    """The files of the repository that numbers come from. Each file is read and parsed once.

    What ``rows`` and ``tree`` return is shared by all callers and must not be changed.
    """

    def __init__(self, repo_root: str | Path) -> None:
        self._root = Path(repo_root)
        self._parsed: dict[tuple[str, str], object] = {}

    def file(self, path: str) -> Path:
        """The file itself. The path is relative to the repository, because the page links to it."""
        if not isinstance(path, str) or "\\" in path or ":" in path or any(part in ("", ".", "..") for part in path.split("/")):
            raise NumberError(f"{path!r} must be relative to the repository and written with /, such as docs/runs/<id>.yml")
        file = self._root / path
        try:
            exists = file.is_file()
        except OSError:  # for example a name that is too long for the file system
            exists = False
        if not exists:
            raise NumberError(f"the file {path} does not exist: name the file that holds the number now")
        return file

    def _once(self, kind: str, path: str, parse: Callable[[], object]) -> object:
        if (kind, path) not in self._parsed:
            self._parsed[kind, path] = parse()
        return self._parsed[kind, path]

    def _raw(self, path: str) -> str:
        def read() -> str:
            try:
                return self.file(path).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeDecodeError) as error:
                raise NumberError(f"{path} cannot be read as UTF-8 text: {error}") from error
        return self._once("raw", path, read)

    def text(self, path: str) -> str:
        """The file as one line: white space reduced to single blanks, comment signs at line starts dropped."""
        return self._once("text", path, lambda: " ".join(_COMMENT_SIGN.sub(" ", self._raw(path)).split()))

    def rows(self, path: str) -> list[dict[str, str]]:
        """The rows of a CSV file with a header line; lines starting with # are skipped."""
        def parse() -> list[dict[str, str]]:
            lines = [line for line in io.StringIO(self._raw(path)) if not line.startswith("#")]
            try:
                header, *rows = [row for row in csv.reader(lines, strict=True) if row] or [[]]
            except csv.Error as error:
                raise NumberError(f"{path} is no valid CSV file: {error}") from error
            for column in header:
                if header.count(column) > 1:
                    raise NumberError(f"the column '{column}' occurs twice in {path}: rename one of them")
            for row in rows:
                if len(row) != len(header):
                    raise NumberError(f"{path}: a row has {len(row)} cells and the header {len(header)}: {_short(row)}")
            if not rows:
                raise NumberError(f"the table {path} has no rows")
            return [dict(zip(header, row)) for row in rows]
        return self._once("rows", path, parse)

    def tree(self, path: str) -> object:
        """The content of a JSON or YAML file."""
        def parse() -> object:
            raw = self._raw(path)
            try:
                if path.endswith(".json"):
                    return json.loads(raw, object_pairs_hook=unique_keys)
                if path.endswith((".yml", ".yaml")):
                    return load_yaml(raw)
            except ValueError as error:
                raise NumberError(f"{path} cannot be read: {error}") from error
            raise NumberError(f"{path} is neither JSON nor YAML: use 'file' and 'find' for a passage of another file")
        return self._once("tree", path, parse)


#: The computed numbers of a chapter: each function returns the value and the path of its source.
Functions = Mapping[str, Callable[[Sources], "tuple[object, str]"]]


# -- the kinds of bindings; each reader returns the raw value and the path of its source --------------------------------

#: A whole number as it stands in a file, thousands also separated by blanks or apostrophes, to notice a pattern that
#: takes only a piece of it (``Sources.text`` has turned every kind of blank into a normal one).
_WHOLE = re.compile(r"(?:(?<![\w.])\.)?(?:(?<![0-9])[0-9]{1,3}(?:[ '\u2019][0-9]{3})+(?![0-9])"
                    r"|[0-9]+(?:_[0-9]+)*(?:,[0-9]{3}(?![0-9]))*)(?:\.[0-9]+)*(?:[eE][+-]?[0-9]+)?")
#: Signs before and after a match that are searched for the whole number.
_NEIGHBORHOOD = 40
#: Hyphen, hyphen without a line break, en dash and minus: each is used as a sign in front of a number.
_MINUS_SIGNS = "-\u2011\u2013" + _MINUS
#: A sign with a blank before the number, where it cannot be a dash between words.
_SIGN_AND_BLANK = re.compile(rf"(?:^|[:=(\[{{<>|,;]) ?[{_MINUS_SIGNS}] $")
# What ``find`` may hold. No part of it can match a variable number of words, so it cannot reach from one passage into
# another one, and all passages it fits are found.
_WORDS_OF_PASSAGE = r"(?:[^\\.^$*+?{}\[\]|()]|\\[^\w\s]|\\ )"
_OTHER_NUMBER = r"(?:\\d|\[(?:\\d|0-9|[.,])+\])(?:\+|\{[0-9]+(?:,[0-9]*)?\})?"
_IN_GROUP = (rf"(?:{_WORDS_OF_PASSAGE}|\\[dw]|\[-?(?:\\[dw]|0-9|a-z|A-Z|[^\\\[\]^\s-])+-?\]"
             r"|[+*?|]|\{[0-9]+(?:,[0-9]*)?\})")
_FIND = re.compile(rf"(?:{_WORDS_OF_PASSAGE}|{_OTHER_NUMBER})*(\({_IN_GROUP}+\))(?:{_WORDS_OF_PASSAGE}|{_OTHER_NUMBER})*")


def _require_columns(rows: list[dict[str, str]], path: str, columns: Sequence[object]) -> None:
    for column in columns:
        if column not in rows[0]:
            raise NumberError(f"{path} has no column '{column}': it has {list(rows[0])}")


def _cell(binding: Mapping, sources: Sources, functions: Functions) -> tuple[object, str]:
    path, where = binding["table"], binding.get("where", {})
    if not isinstance(where, Mapping):
        raise NumberError(f"'where' must map columns to values, got {where!r}")
    rows = sources.rows(path)
    _require_columns(rows, path, [*where, binding["column"]])
    for column, value in where.items():
        if isinstance(value, bool) or not isinstance(value, (str, int, float, date)):
            raise NumberError(f"'where' looks for {column} = {value!r}: write the content of the cell in quotes")
    hits = [row for row in rows if all(row[column] == str(value) for column, value in where.items())]
    if len(hits) != 1:
        wanted = ", ".join(f"{column} = {value}" for column, value in where.items()) or "no condition"
        raise NumberError(f"{len(hits)} rows of {path} match 'where' ({wanted}), exactly one is needed; a value with a "
                          "leading zero needs quotes")
    return hits[0][binding["column"]], path


def _count(binding: Mapping, sources: Sources, functions: Functions) -> tuple[object, str]:
    path, column = binding["table"], binding["count"]
    rows = sources.rows(path)
    if column == "rows":
        return len(rows), path
    _require_columns(rows, path, [column])
    values = {row[column] for row in rows}
    if any(not value.strip() for value in values):
        raise NumberError(f"the column '{column}' of {path} has empty cells, which cannot be counted as a value")
    return len(values), path


def _field(binding: Mapping, sources: Sources, functions: Functions) -> tuple[object, str]:
    path = binding["field"]
    node, parts = sources.tree(path), binding["path"].split("/")
    for depth, part in enumerate(parts, 1):
        place = f"'{'/'.join(parts[:depth])}'"
        if isinstance(node, list):  # never by position: a new entry would silently move the number to another one
            key, _, wanted = part.partition("=")
            hits = [entry for entry in node if isinstance(entry, dict) and key in entry and str(entry[key]) == wanted]
            if len(hits) != 1:
                raise NumberError(f"{len(hits)} entries of a list in {path} match {place}, exactly one is needed: choose "
                                  "it by one of its keys, such as name=Wolfsburg, never by its position")
        else:
            hits = [entry for key, entry in node.items() if str(key) == part] if isinstance(node, dict) else []
            if len(hits) != 1:
                there = _short([str(key) for key in node]) if isinstance(node, dict) else "a single value"
                raise NumberError(f"{path} has no field {place}: in its place there is {there}")
        node = hits[0]
    return node, path


def _check_edges(text: str, hit: re.Match, path: str) -> None:
    """Raise if a match cuts a number in two or leaves out its sign.

    Limit: in ``the fleet - 5 cars`` the sign counts as a dash between words. The same holds at the start of a line,
    where it is the sign of a list; ``Sources.text`` keeps no line starts.
    """
    start, end = hit.span(1)
    edges = {hit.start(), start, end, hit.end()}
    for whole in _WHOLE.finditer(text, max(0, hit.start() - _NEIGHBORHOOD), hit.end() + _NEIGHBORHOOD):
        if any(whole.start() < edge < whole.end() for edge in edges):
            raise NumberError(f"'find' takes only a piece of '{whole[0]}' in {path} ('{hit[0]}' with '{hit[1]}' in the "
                              "group): let it cover the whole number, which must be written like 15000 or 15,000")
    # A minus after a letter, a digit or a percent sign is a hyphen or a range (5-year, 12-14, 5%-10%), not a sign.
    signed = hit[1][:1] and hit[1][0] in _MINUS_SIGNS
    before = text[max(0, start - 4):start]
    if signed and re.search(r"[\w%]$", before):
        raise NumberError(f"the group of 'find' takes the hyphen before '{hit[1][1:]}' in {path} for a minus sign")
    unsigned = _SIGN_AND_BLANK.search(before) or re.search(rf"(?<![\w%])[{_MINUS_SIGNS}]$", before)
    if re.match(r"[0-9.]", hit[1]) and unsigned:
        raise NumberError(f"the group of 'find' leaves out the minus sign before '{hit[1]}' in {path}: put the sign into "
                          "the group, or use a function for the amount")


def _passage(binding: Mapping, sources: Sources, functions: Functions) -> tuple[object, str]:
    path, find = binding["file"], binding["find"]
    try:
        pattern = re.compile(find)
    except (re.error, OverflowError, RecursionError) as error:
        raise NumberError(f"'find' is no valid pattern ({error}): {find}") from error
    if pattern.groups != 1:
        raise NumberError(f"'find' needs exactly one group ( ) around the number, it has {pattern.groups}: {find}")
    allowed = _FIND.fullmatch(find)
    if not allowed:
        raise NumberError("'find' may hold the words of the passage, one group such as (\\d+) or ([\\d.,]+), and \\d+ or "
                          "[\\d.,]+ for another number. A gap such as .* or \\s+ could reach into another passage: write "
                          f"the words in between, one blank for any white space, and . ( ) as \\. \\( \\): {find}")
    if re.fullmatch(allowed[1], ""):  # it would match between any two signs, also at the end of the file for ever
        raise NumberError(f"the group of 'find' can be empty: write \\d+ instead of \\d*, and no empty alternative: {find}")
    text, found, ends, position = sources.text(path), {}, set(), 0
    # The search goes on behind the start of each match, not behind its end, so that overlapping passages are found.
    # Its later starts inside the same passage end in the same group and are skipped.
    while len(found) < 2 and (hit := pattern.search(text, position)):
        position = hit.start() + 1
        if hit.end(1) in ends:
            continue
        ends.add(hit.end(1))
        _check_edges(text, hit, path)
        try:
            found.setdefault(_value(hit[1], binding["show"]), hit[1])
        except NumberError as error:
            raise NumberError(f"{path}: {error}") from error
    if not found:
        raise NumberError(f"the passage '{find}' does not occur in {path}: read the file and correct 'find' or the text")
    if len(found) > 1:
        raise NumberError(f"'{find}' finds different numbers in {path}: {', '.join(found.values())}. Extend 'find' until "
                          "only the right passage matches")
    return next(iter(found.values())), path


def _function(binding: Mapping, sources: Sources, functions: Functions) -> tuple[object, str]:
    name = binding["function"]
    if name not in functions:
        raise NumberError(f"the function '{name}' is not in NUMBERS of the figures of this chapter: there are "
                          f"{sorted(functions)}")
    try:
        result = functions[name](sources)
    except Exception as error:  # any error of a chapter's own code is a missing number, not the end of the check
        raise NumberError(f"the function '{name}' stopped with {type(error).__name__}: {error}") from error
    if not (isinstance(result, tuple) and len(result) == 2):
        raise NumberError(f"the function '{name}' must return value and source, got {_short(result)}")
    sources.file(result[1])  # the page links to it
    return result


#: The keys of each kind of binding: required, optional, reader. Every binding also needs ``show``.
_KINDS = (
    (("table", "column"), ("where",), _cell),
    (("table", "count"), (), _count),
    (("field", "path"), (), _field),
    (("file", "find"), (), _passage),
    (("function",), (), _function),
)


def resolve(binding: Mapping, sources: Sources, functions: Functions) -> Bound:
    """The number that a binding names; raises ``NumberError`` if it is not found or not unique."""
    keys = set(binding) if isinstance(binding, Mapping) else set()
    kind = next((kind for kind in _KINDS if {*kind[0], "show"} <= keys <= {*kind[0], *kind[1], "show"}), None)
    if kind is None:
        allowed = "; ".join(", ".join([*required, *(f"{key} (optional)" for key in optional), "show"])
                            for required, optional, _ in _KINDS)
        raise NumberError(f"{_short(binding)} is no binding. The possible sets of keys are: {allowed}")
    _check_form(binding["show"])
    for key in kind[0]:
        if not isinstance(binding[key], str) or not binding[key].strip():
            raise NumberError(f"'{key}' must be a text, got {binding[key]!r}")
    raw, source = kind[2](binding, sources, functions)
    try:
        return Bound(_value(raw, binding["show"]), show(raw, binding["show"]), source)
    except NumberError as error:
        raise NumberError(f"{source}: {error}") from error


# -- relations -------------------------------------------------------------------------------------------------------

_COMPARISONS = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
                ast.Eq: operator.eq, ast.NotEq: operator.ne}
_ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
#: Function: smallest and largest number of arguments.
_CALLS = {"abs": (abs, 1, 1), "min": (min, 2, 99), "max": (max, 2, 99)}


def _parse_condition(condition: object) -> ast.expr:
    if not isinstance(condition, str) or not condition.strip():
        raise NumberError(f"the relation is {'empty' if isinstance(condition, str) else repr(condition)}: write a "
                          "comparison such as 'a > b'")
    try:
        return ast.parse(condition.strip(), mode="eval").body
    except (SyntaxError, ValueError, MemoryError, RecursionError) as error:
        raise NumberError(f"the relation {_short(condition)} cannot be read: {error or type(error).__name__}") from error


def _fraction(value: object, name: str) -> Fraction:
    try:
        return Fraction(repr(_plain_number(value)))  # the decimal digits, so that 0.3 - 0.2 == 0.1
    except NumberError as error:
        raise NumberError(f"'{name}' cannot be compared: {error}") from error


def _compute(node: ast.AST, values: Mapping[str, object]) -> Fraction | bool:
    """Compute a condition node by node; every node that is not listed here raises.

    All operands are computed, also behind an ``or`` that is decided already: a wrong half must not stay unnoticed.
    """
    def operands(nodes: Sequence[ast.AST], kind: type) -> list:
        results = [_compute(item, values) for item in nodes]
        for item, result in zip(nodes, results):
            if not isinstance(result, kind):
                raise NumberError(f"'{ast.unparse(item)}' must be a {'comparison' if kind is bool else 'number'}")
        return results

    if isinstance(node, ast.BoolOp):
        return (all if isinstance(node.op, ast.And) else any)(operands(node.values, bool))
    if isinstance(node, ast.Compare) and all(type(sign) in _COMPARISONS for sign in node.ops):
        numbers = operands([node.left, *node.comparators], Fraction)
        return all(_COMPARISONS[type(sign)](*pair) for sign, pair in zip(node.ops, zip(numbers, numbers[1:])))
    if isinstance(node, ast.BinOp) and type(node.op) in _ARITHMETIC:
        return _ARITHMETIC[type(node.op)](*operands([node.left, node.right], Fraction))
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return not operands([node.operand], bool)[0]
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        number, = operands([node.operand], Fraction)
        return -number if isinstance(node.op, ast.USub) else number
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _CALLS and not node.keywords:
        function, least, most = _CALLS[node.func.id]
        if least <= len(node.args) <= most:
            return function(*operands(node.args, Fraction))
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return _fraction(node.value, ast.unparse(node))
    if isinstance(node, ast.Name):
        if node.id not in values:
            raise NumberError(f"'{node.id}' is not bound under 'numbers'")
        return _fraction(values[node.id], node.id)
    raise NumberError(f"'{ast.unparse(node)}' is not allowed in a relation: it may use comparisons, and, or, not, "
                      "+ - * /, abs(x), min(x, y) and max(x, y) of numbers")


def holds(condition: str, values: Mapping[str, object]) -> bool:
    """Whether a relation between numbers is true, computed exactly with the unrounded values.

    The condition is parsed, never executed. Whatever is no relation between known numbers raises ``NumberError``.
    """
    node = _parse_condition(condition)
    try:
        result = _compute(node, values)
        if not isinstance(result, bool):
            raise NumberError("it is no comparison")
        return result
    except NumberError as error:
        raise NumberError(f"the relation {_short(condition)} cannot be checked: {error}") from error
    except ZeroDivisionError as error:
        raise NumberError(f"the relation '{condition}' cannot be checked: it divides by zero") from error
    except RecursionError as error:
        raise NumberError(f"the relation {_short(condition)} is nested too deeply") from error


def _names_in(condition: object) -> list[str]:
    """The numbers that a relation uses; none if it cannot be read, which ``holds`` reports."""
    try:
        nodes = list(ast.walk(_parse_condition(condition)))
    except NumberError:
        return []
    called = {id(node.func) for node in nodes if isinstance(node, ast.Call)}
    return [node.id for node in nodes if isinstance(node, ast.Name) and id(node) not in called]


# -- the text --------------------------------------------------------------------------------------------------------

#: White space inside a name, also where a line of the text ends, but not across an empty line.
_GAP = r"(?:[ \t\xa0]+|[ \t\xa0]*\n[ \t]*)"
_NAME_START, _NAME_END = r"(?<!\w)(?<![0-9][.,])", r"(?!\w|[.,][0-9])"
#: Names with digits that every text may use. Further names stand under ``names`` in the head of the file.
COMMON_NAMES = (
    r"(?:MiD|SrV|Zensus) (?:19|20)[0-9]{2}",
    r"ADR-[0-9]{4}",
    r"EPSG:[0-9]{4,6}",
    r"RegioStaR (?:7|17)",
    r"Euro [0-6](?:[a-e]|ab)?", r"6(?:ab|c|d|e)",                            # Euro classes and the stages of Euro 6
    r"[Ss]tep [0-9]{1,2}", r"[Ss]teps [0-9]{1,2}(?:(?:, [0-9]{1,2})*,? (?:and|or|to) [0-9]{1,2})?",
    r"[Ii]ssues? #[0-9]+(?:(?:, #[0-9]+)*,? (?:and|or|to) #[0-9]+)?",
)
#: Numbers of paragraphs, ``(1)``, and of headings, ``### 1.``, at the start of a line.
_LINE_NUMBERS = (r"^[ \t]*\([0-9]{1,2}\)(?=\s)", r"^\#{1,6}[ \t]+(?:[0-9]{1,2}\.)+(?=[ \t])")
#: The marks a text can use, each with a colon and its content: number, table, reference to a table, formula in a line
#: of its own or in the text, README picture, figure, reference to a figure. Only ``[[tab:name|caption]]`` has a caption.
MARKS = ("n", "tab", "t", "eq", "m", "picture", "fig", "f")
#: What is left of a mark that does not exist, after the existing ones are blanked.
_LOOKS_LIKE_A_MARK = re.compile(rf"\[\[[^\n\[\]]*\]{{0,2}}|\]\]|\[(?:{'|'.join(MARKS)}):[^\n\[\]]*\]")
#: What is not examined: code in backticks, marks, targets of links, addresses. Code stands in one line, touches its
#: backticks and no word outside, and has no cell border: a stray backtick then never hides the text behind it.
_HIDDEN = re.compile(rf"""
    (?<![\w`\\])(?P<ticks>`+)(?![\s`])(?:(?!(?P=ticks))(?:\\\||[^\n|]))+(?<![\s`])(?P=ticks)(?![\w`])
  | \[\[(?P<mark>{'|'.join(MARKS)}):(?P<content>(?:(?!\[\[|\]\])[^\n])*)\]\]
  | \]\([ \t]*(?:<[^<>\n]*>|[^\s()<>]*(?:\([^\s()]*\)[^\s()<>]*)*)(?=[ \t]*(?:\)|["']))
  | https?://[^\s<>()\[\]|"`]+
""", re.X | re.S)
_FENCE = re.compile(r"[ \t]*(`{3,}|~{3,})[ \t]*(.*?)[ \t]*$")
#: A number inside a formula, ``[[eq: t < <limit>]]``.
_FORMULA_NUMBER = re.compile(r"<(\w+)>")
_TYPED = re.compile(r"\d+(?:[.,]\d+)*")
_SURROUNDINGS = 30


def _blank(text: str) -> str:
    """As many signs as before, so that positions stay the same; NUL joins nothing and is no white space."""
    return re.sub(r"[^\n]", "\0", text)


def _without_code_blocks(text: str) -> str:
    """Blank the fenced code blocks. The content of a directive (```{note}) is text of the page and stays."""
    lines = text.split("\n")
    result, open_fences = list(lines), []  # of each open fence: its signs, whether it is code, its line
    for index, line in enumerate(lines):
        fence = _FENCE.match(line)
        in_code = bool(open_fences) and open_fences[-1][1]
        if fence and open_fences and fence[1].startswith(open_fences[-1][0]) and not fence[2]:
            open_fences.pop()
            result[index] = _blank(line)
        elif in_code:
            result[index] = _blank(line)
        elif fence and "`" not in fence[2]:
            code = not fence[2].startswith("{")
            open_fences.append((fence[1], code, index))
            result[index] = _blank(line) if code else _blank(line[:fence.end(1)]) + line[fence.end(1):]
    if open_fences and open_fences[-1][1]:  # never closed: rather examine too much than hide the rest of the text
        result[open_fences[-1][2]:] = lines[open_fences[-1][2]:]
    return "\n".join(result)


def _read_marks(text: str) -> tuple[str, dict[str, str]]:
    """The text with everything blanked that is not examined, and the numbers its marks use, each with its mark."""
    used: dict[str, str] = {}

    def hide(hit: re.Match) -> str:
        mark, content = hit["mark"], hit["content"]
        if mark and "|" in content and mark not in ("tab", "eq", "m"):  # in a formula it is a sign of TeX, as in P(a|b)
            return hit[0]  # stays in the text, where ``text_problems`` reports it
        if mark == "n":
            used.setdefault(content, hit[0])
        elif mark in ("eq", "m"):
            for name in _FORMULA_NUMBER.findall(content):
                used.setdefault(name, f"<{name}> in {hit[0]}")
        elif mark == "tab" and "|" in content:  # the caption is text that a reader sees
            caption = len(content.partition("|")[2]) + len("]]")
            return _blank(hit[0][:-caption]) + hit[0][-caption:-2] + _blank("]]")
        return _blank(hit[0])

    return _HIDDEN.sub(hide, _without_code_blocks(text)), used


def replace_marks(text: str, replace: Callable[[str, str], str], leftover: Callable[[str], str]) -> str:
    """The text with ``replace(mark, content)`` for each mark and ``leftover(text)`` for what only looks like one.

    What ``text_problems`` does not examine stays as it is: code, the targets of links and addresses. ``leftover`` gets
    exactly what ``text_problems`` reports as a mark that does not exist, so that neither can reach a page as text. What
    looks like a mark inside the caption of a table belongs to the caption and is left to ``replace``.
    """
    marks = [hit for hit in _HIDDEN.finditer(_without_code_blocks(text)) if hit["mark"]]
    captions = [hit.span() for hit in marks if hit["mark"] == "tab"]
    left = [hit for hit in _LOOKS_LIKE_A_MARK.finditer(_read_marks(text)[0])
            if not any(start <= hit.start() and hit.end() <= end for start, end in captions)]
    marks = [hit for hit in marks if not any(other.start() < hit.end() and hit.start() < other.end() for other in left)]
    result, position = [], 0
    for hit in sorted([*marks, *left], key=lambda hit: hit.start()):
        result += [text[position:hit.start()],
                   replace(hit["mark"], hit["content"]) if hit.re is _HIDDEN else leftover(text[hit.start():hit.end()])]
        position = hit.end()
    return "".join([*result, text[position:]])


def fill_formula(tex: str, values: Mapping[str, Bound]) -> str | None:
    """A formula with its numbers ``<name>`` in the notation of TeX; None if one of them has no value."""
    if any(name not in values for name in _FORMULA_NUMBER.findall(tex)):
        return None
    return _FORMULA_NUMBER.sub(lambda hit: values[hit[1]].shown.replace("%", r"\%").replace(",", "{,}"), tex)


#: A number in a name with what stands before and after it.
_NUMBER_IN_NAME = re.compile(r"[0-9](?:[0-9.,:/-]*[0-9])?")
#: The number follows its letters directly (A7.2) or a word with a capital letter (FZ 27.10, Districts (46251-02)).
_BELONGS = re.compile(r"(?:[^\W\d_]|\b\w*[A-Z]\w*[^\w%]{1,2})$")


def _is_name(name: str) -> bool:
    """Whether every number in the name belongs to the letters before it, and no unit or other word follows it."""
    return all(_BELONGS.search(name[:number.start()]) and not re.match(r"\s*%|\s+[^\W\d_]|[a-z]{2}", name[number.end():])
               for number in _NUMBER_IN_NAME.finditer(name))


def _names_pattern(names: Sequence[str]) -> re.Pattern:
    listed = []
    for name in sorted(filter(str.strip, names), key=len, reverse=True):
        words = name.split()
        listed.append((_NAME_START if words[0][0].isalnum() else "") + _GAP.join(map(re.escape, words))
                      + (_NAME_END if words[-1][-1].isalnum() else ""))
    common = "|".join(COMMON_NAMES).replace(" ", _GAP)
    return re.compile("|".join([*listed, f"{_NAME_START}(?:{common}){_NAME_END}", *_LINE_NUMBERS]), re.M)


def typed_numbers(text: str, names: Sequence[str]) -> list[str]:
    """The numbers typed into a text, each with its surroundings: ``12 in 'MiD 2023 covers 12 districts'``.

    Every digit counts except in ``COMMON_NAMES``, in the given names, in line numbers, marks, code and link targets.
    A caption of a table is text and counts; a formula is a mark and does not.
    """
    examined = _names_pattern(names).sub(lambda hit: _blank(hit[0]), _read_marks(text)[0])
    hits = []
    for hit in _TYPED.finditer(examined):
        before = text[:hit.start()].rpartition("\n")[2][-_SURROUNDINGS:]
        after = text[hit.end():].partition("\n")[0][:_SURROUNDINGS]
        hits.append(f"{hit[0]} in '{(before + hit[0] + after).strip()}'")
    return hits


# -- a chapter or a page ---------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Numbers:
    """The numbers of a chapter or a page, and what is wrong with them."""

    problems: tuple[Problem, ...]
    bound: Mapping[str, Mapping[str, Bound]]

    def of(self, part: str) -> dict[str, Bound]:
        """The numbers that the text of a part can use, "" for the chapter or page itself; a failed one is missing."""
        return dict(self.bound[part])


def _texts(item: Chapter | Page) -> list[tuple[Chapter | Page | Part, str]]:
    """The chapter or page itself with "" and each part of a chapter with its id."""
    return [(item, ""), *((part, part.id) for part in (item.parts if isinstance(item, Chapter) else ()))]


def _sentences(text: Chapter | Page | Part) -> list[tuple[str, str]]:
    """What a page shows of a head: each sentence with its key."""
    shown = [("title", text.title)]
    if isinstance(text, Chapter):
        shown += [("card", text.card), ("headline", (text.headline or {}).get("label"))]
        shown += [("source_groups", group.get(key)) for group in (text.source_groups or {}).values() for key in ("title", "note")]
    elif isinstance(text, Part):
        shown += [("short", text.short), ("text", text.text), ("brief", text.brief)]
        shown += [("gives", entry) for entry in text.gives] + [("sources", source.get("label")) for source in text.sources]
        shown += [("settings", sentence) for sentence in (text.settings or {}).values()]
    return [(key, sentence) for key, sentence in shown if isinstance(sentence, str)]


def text_problems(item: Chapter | Page) -> list[Problem]:
    """What must not stand in the texts of a chapter with its parts, or of a page.

    These are numbers typed into a text or into a sentence of the head that a page shows, marks that do not exist, marks
    in a head, where they are not replaced, and entries of ``names`` that would only hide a typed number. The names of a
    chapter apply in its parts too. Of a chapter without a text only its own head is examined, which the start page shows.
    """
    problems = []
    for text, part in _texts(item) if item.body.strip() else [(item, "")]:
        names = (*item.names, *(text.names if part else ()))
        messages = [f"'names' holds '{name}', whose number does not belong to a name such as FZ 27.10: bind the number "
                    "under 'numbers', or list the name with its own letters only" for name in text.names if not _is_name(name)]
        marks = ", ".join("[[tab:name|caption]]" if mark == "tab" else f"[[{mark}:...]]" for mark in MARKS)
        problems += [Problem(text.file, part, f"the text uses the mark {hit[0]}, which does not exist in this form: the marks "
                                              f"are {marks}", missing=text.body[hit.start():hit.end()])
                     for hit in _LOOKS_LIKE_A_MARK.finditer(_read_marks(text.body)[0])]
        messages += [f"a number is typed into the text: {hit}. Bind it under 'numbers' in the head and write [[n:<name>]], "
                     "or add the name it is part of to 'names'" for hit in typed_numbers(text.body, names)]
        for key, sentence in _sentences(text):
            if re.search(r"\[\[|\]\]", sentence) or _LOOKS_LIKE_A_MARK.search(sentence):
                messages.append(f"'{key}' in the head holds a mark, which is replaced only in the text below the head: "
                                f"'{sentence}'. Write the sentence without it")
            messages += [f"a number is typed into '{key}' in the head: {hit}. Marks are not possible there: write the "
                         "sentence without the number, or add the name it is part of to 'names'"
                         for hit in typed_numbers(sentence, names)]
        problems += [Problem(text.file, part, message) for message in messages]
    return problems


def _relation_problems(relation: object, body: str, bound: Mapping[str, Bound], failed: set) -> list[str]:
    """What is wrong with a relation, a message each; the page comments its sentence, whatever the reason."""
    if not isinstance(relation, dict) or set(relation) != {"holds", "sentence"}:
        return [f"the relation {_short(relation)} must be a mapping with the keys holds and sentence"]
    condition, sentence = relation["holds"], relation["sentence"]
    if not isinstance(sentence, str) or not sentence.strip():
        return [f"the relation {condition!r} needs under 'sentence' the sentence of the text that rests on it"]
    problems = []
    if " ".join(sentence.split()) not in " ".join(body.split()):
        problems.append(f"the sentence of the relation '{condition}' no longer occurs in the text: '{sentence}'. Copy it "
                        "as it stands in the text now, or remove the relation")
    names = _names_in(condition)
    if any(name in failed for name in names) and all(name in failed or name in bound for name in names):
        return problems  # the missing number is reported already
    try:
        if holds(condition, {name: number.value for name, number in bound.items()}) and names:
            return problems
    except NumberError as error:
        return [*problems, f"{error}. It belongs to the sentence '{sentence}'"]
    if not names:
        return [*problems, f"the relation '{condition}' uses no number of the head, so it checks nothing: '{sentence}'"]
    values = ", ".join(f"{name} = {bound[name].value}" for name in dict.fromkeys(names))
    return [*problems, f"the relation '{condition}' no longer holds ({values}). Correct the sentence that rests on it, "
                       f"then the relation: '{sentence}'"]


def numbers_of(item: Chapter | Page, sources: Sources, functions: Functions) -> Numbers:
    """Resolve all numbers and check all relations of a chapter with its parts, or of a page.

    A number of the chapter can be used in all parts, a number of a part only there. Nothing in a head or a text raises:
    a missing source, a name without a binding, a binding nobody uses, a relation that no longer holds and a wrong
    format each become one ``Problem`` with the file, the part and what to change.
    """
    problems: list[Problem] = []
    bound: dict[str, dict[str, Bound]] = {}
    common, common_failed, common_used = {}, set(), set()
    for text, part in _texts(item):
        def report(message: str, missing: str = "", sentence: object = "") -> None:
            problems.append(Problem(text.file, part, message, missing, sentence if isinstance(sentence, str) else ""))

        values, failed = dict(common), set(common_failed)
        own = text.numbers or {}
        for name, binding in own.items():
            try:
                if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                    raise NumberError("a name consists of letters, digits and _ and starts with a letter")
                if name in values or name in failed:
                    raise NumberError(f"the name is bound in {item.file} already, which holds for all parts: choose another")
                values[name] = resolve(binding, sources, functions)
            except NumberError as error:
                values.pop(name, None)
                failed.add(name)
                report(f"number {name!r}: {error}", missing=str(name))
        used = dict(_read_marks(text.body)[1])
        if isinstance(text, Chapter) and text.headline:
            used.setdefault(text.headline["number"], f"'{text.headline['number']}' as its headline")
        for name, place in used.items():
            if name not in values and name not in failed:
                report(f"the text uses {place}, but no number has this name: bind it under 'numbers' in the head of this "
                       "file, or of chapter.md for all parts", missing=name)
        for relation in text.relations:
            for message in _relation_problems(relation, text.body, values, failed):
                report(message, sentence=relation.get("sentence") if isinstance(relation, dict) else "")
            if isinstance(relation, dict):
                used.update(dict.fromkeys(_names_in(relation.get("holds")), ""))
        if text is item:
            common, common_failed = values, failed
        else:
            for name in own:
                if name in values and name not in used:
                    report(f"number '{name}': nobody uses it: remove the binding, or write [[n:{name}]] in the text")
        common_used |= set(used)
        bound[part] = values
    for name in common:
        if name not in common_used:
            problems.append(Problem(item.file, "", f"number '{name}': nobody uses it: remove the binding, or write "
                                                   f"[[n:{name}]] in the text"))
    return Numbers(problems=tuple(problems), bound=bound)


def functions_of(area: str) -> Functions:
    """``NUMBERS`` of ``figures/<area>.py``; empty for a chapter without such a module."""
    package = f"{__package__}.figures"
    try:
        module = importlib.import_module(f"{package}.{area}")
    except ModuleNotFoundError as error:
        if error.name in (package, f"{package}.{area}"):
            return {}
        raise  # the module is there and one of its own imports is missing
    return getattr(module, "NUMBERS", {})
