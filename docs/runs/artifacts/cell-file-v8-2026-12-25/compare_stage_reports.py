"""Put the reports (census_filtered_report.json) of two runs of braunschweig.popsim.stage next to each other.

One row per single value of either report; lists (batches, controls) and file paths are left out.
Usage: python compare_stage_reports.py PREVIOUS.json NEW.json OUT.csv
"""
import csv
import json
import sys
from pathlib import Path


def flat(node: dict, prefix: str = "") -> dict:
    rows = {}
    for key, value in node.items():
        if isinstance(value, dict):
            rows.update(flat(value, f"{prefix}{key}/"))
        elif not isinstance(value, list) and not (isinstance(value, str) and "/" in value):
            rows[f"{prefix}{key}"] = value
    return rows


if __name__ == "__main__":
    previous, new = (flat(json.loads(Path(p).read_text(encoding="utf-8"))) for p in sys.argv[1:3])
    with open(sys.argv[3], "w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target, lineterminator="\n")
        writer.writerow(["entry", "previous", "new", "equal"])
        for entry in sorted(previous.keys() | new.keys()):
            a, b = previous.get(entry, "missing"), new.get(entry, "missing")
            writer.writerow([entry, a, b, a == b])
