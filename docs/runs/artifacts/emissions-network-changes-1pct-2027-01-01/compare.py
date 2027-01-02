"""Which links get another result when the speed periods are left out? Counts only, no emission value is printed.

Usage: python compare.py WORK_FOLDER WORK_FOLDER_WITHOUT_TWINS
"""
import csv
import json
import sys
from pathlib import Path

#: Two rows with the tool's four decimals may be added up on one side.
TOLERANCE = 2e-4
with_twins, without_twins = (Path(p) / "braunschweig.emissions.events" for p in sys.argv[1:3])


def read(path):
    with open(path, newline="", encoding="utf-8") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        return header, {row[0]: [float(value) for value in row[1:]] for row in reader}


header, run = read(with_twins / "emissions_per_link_of_the_run.csv")
other_header, other = read(without_twins / "emissions_per_link.csv")
if header != other_header:
    raise RuntimeError("the two files hold different pollutants")
twins = {link.split("_freespeed_")[0] for link in read(with_twins / "emissions_per_link.csv")[1] if "_freespeed_" in link}
both = run.keys() & other.keys()
changed = {link for link in both if any(abs(a - b) > TOLERANCE for a, b in zip(run[link], other[link]))}
print(json.dumps({
    "links_in_both": len(both), "links_in_one_only": len(run.keys() ^ other.keys()),
    "links_driven_in_a_speed_period": len(twins), "links_with_another_result": len(changed),
    "of_these_not_driven_in_a_speed_period": len(changed - twins)}, indent=1))
