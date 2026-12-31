"""Compare the recorded drive type probabilities of two replay arms (check 5 of the run manifest of issue #913).

    python compare_drive_type_probabilities.py <before>.pmf <after>.pmf [--cities 03101 03103]

The folders come from ``record_drive_type_probabilities.py``. Question: when the grid factor is no longer applied in
the two cities, does any car OUTSIDE them get another probability of its drive type? And where in the order of a draw
does the first car with another result sit? Prints one JSON object with counts only (no car, no household).
"""
import argparse
import json
from pathlib import Path

import numpy as np

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("before", type=Path)
parser.add_argument("after", type=Path)
parser.add_argument("--cities", nargs="+", default=["03101", "03103"])
args = parser.parse_args()

result = {"before": str(args.before), "after": str(args.after), "cities": args.cities, "draws": []}
draws = sorted(path.name for path in args.before.glob("draw_*.npz"))
if draws != sorted(path.name for path in args.after.glob("draw_*.npz")) or not draws:
    raise SystemExit(f"The two folders do not hold the same draws: {draws}")
for name in draws:
    before, after = np.load(args.before / name), np.load(args.after / name)
    if not (before["kreis"] == after["kreis"]).all() or not (before["drive_types"] == after["drive_types"]).all():
        raise SystemExit(f"{name}: the cars or the drive types of the two arms differ")
    outside = ~np.isin(before["kreis"], args.cities)
    difference = np.abs(before["p"] - after["p"]).max(axis=1)
    changed = before["drawn"] != after["drawn"]
    first = int(np.argmax(changed)) if changed.any() else None
    row = {
        "draw": name, "cars": int(len(outside)), "cars_outside_the_cities": int(outside.sum()),
        "cars_in_the_cities": int((~outside).sum()),
        "outside_cars_with_another_probability": int((difference[outside] > 0).sum()),
        "largest_difference_of_a_probability_outside": float(difference[outside].max()),
        "city_cars_with_another_probability": int((difference[~outside] > 0).sum()),
        "largest_difference_of_a_probability_in_the_cities": float(difference[~outside].max()),
        "cars_with_another_drive_type": int(changed.sum()),
        "outside_cars_with_another_drive_type": int((changed & outside).sum()),
        "city_cars_with_another_drive_type": int((changed & ~outside).sum()),
    }
    if first is not None:
        row.update({
            "position_of_the_first_car_with_another_drive_type": first,
            "its_home_is_in_the_cities": bool(~outside[first]),
            "outside_cars_before_it": int(outside[:first].sum()),
            "city_cars_before_it": int((~outside)[:first].sum()),
            "outside_cars_before_it_with_another_drive_type": int((changed & outside)[:first].sum()),
            "share_of_outside_cars_after_it_with_another_drive_type": round(
                float((changed & outside)[first:].sum() / max(int(outside[first:].sum()), 1)), 4),
        })
        # A car before the first change sits at the same place of the random sequence in both arms. If the probabilities
        # of the outside cars are the same, every one of them must have the same drive type there.
        row["city_cars_before_it_with_another_probability"] = int((difference[:first][~outside[:first]] > 0).sum())
    for district in sorted(set(before["kreis"])):
        rows = before["kreis"] == district
        row.setdefault("by_district", {})[str(district)] = {
            "cars": int(rows.sum()), "cars_with_another_probability": int((difference[rows] > 0).sum()),
            "largest_difference": float(difference[rows].max()),
            "cars_with_another_drive_type": int(changed[rows].sum())}
    result["draws"].append(row)
print(json.dumps(result, indent=1))
