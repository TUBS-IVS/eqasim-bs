"""Compare one serial pytest JUnit report with its same-platform shard reports."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import sys
import xml.etree.ElementTree as ET


Case = tuple[str, str, str, str, str]
MAX_DIFFERENCES = 12


def read_report(path: Path) -> Counter[Case]:
    """Count testcase records by identity, outcome, and skip reason."""
    root = ET.parse(path).getroot()
    if root.tag not in {"testsuite", "testsuites"}:
        raise ValueError(f"expected testsuite or testsuites, got {root.tag!r}")

    cases: Counter[Case] = Counter()
    for case in root.iter("testcase"):
        classname = case.get("classname")
        name = case.get("name")
        if classname is None or not name:
            raise ValueError("testcase is missing classname or name")
        for outcome in ("failure", "error"):
            if case.find(outcome) is not None:
                raise ValueError(f"{classname}::{name} reports {outcome}")

        skip = case.find("skipped")
        if skip is None:
            cases[classname, name, "passed", "", ""] += 1
        else:
            message = skip.get("message", "")
            # Ordinary pytest skips carry the reason in message. Collection skips
            # use a fixed message and put the reason in the element text.
            skip_type = skip.get("type", "")
            if not skip_type and message == "collection skipped":
                outcome = "collection skipped"
                reason = skip.text or ""
            else:
                outcome = "skipped"
                reason = message or skip.text or ""
            cases[classname, name, outcome, skip_type, reason] += 1

    for element in root.iter():
        if element.tag in {"failure", "error"}:
            raise ValueError(f"report contains <{element.tag}> outside a testcase")
        if element.tag in {"testsuite", "testsuites"}:
            for attribute in ("failures", "errors"):
                count = int(element.get(attribute, "0"))
                if count:
                    raise ValueError(
                        f"{element.tag} {element.get('name', '')!r} reports {attribute}={count}"
                    )
    if not cases:
        raise ValueError("no testcase records")
    return cases


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("serial", type=Path, help="JUnit XML from the serial job")
    parser.add_argument("shards", type=Path, nargs="+", help="One JUnit XML per shard")
    args = parser.parse_args(argv)

    serial: Counter[Case] = Counter()
    split: Counter[Case] = Counter()
    for path, target in [(args.serial, serial), *((path, split) for path in args.shards)]:
        try:
            target.update(read_report(path))
        except (OSError, ET.ParseError, ValueError) as error:
            print(f"{path}: {error}", file=sys.stderr)
            return 2

    serial_total, split_total = serial.total(), split.total()
    if serial == split:
        print(f"Match: {serial_total} testcase records across {len(args.shards)} shard report(s)")
        return 0

    differences = sorted(case for case in serial.keys() | split.keys() if serial[case] != split[case])
    print(f"JUnit mismatch: {serial_total} serial vs {split_total} split testcase records"
          f" ({len(differences)} differing identity/outcome/reason entries)", file=sys.stderr)
    for case in differences[:MAX_DIFFERENCES]:
        classname, name, outcome, skip_type, reason = case
        detail = f" ({skip_type})" if skip_type else ""
        if reason:
            excerpt = reason if len(reason) <= 180 else reason[:177] + "..."
            detail += f" {excerpt!r}"
        print(
            f"  {classname}::{name} [{outcome}{detail}] serial={serial[case]}, split={split[case]}",
            file=sys.stderr,
        )
    if len(differences) > MAX_DIFFERENCES:
        print(f"  ... {len(differences) - MAX_DIFFERENCES} more entries", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
