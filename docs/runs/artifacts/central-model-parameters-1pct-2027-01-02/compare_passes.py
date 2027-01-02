"""Compare the quick passes A (built-in values), B (central file) and C (other car constant). Run in the scenario folder."""
import gzip
import hashlib
import json
import sys

import pandas as pd

trips = {v: pd.read_csv(f"out_{v}/output_trips.csv.gz", sep=";", dtype=str) for v in "ABC"}
result = {"trips": len(trips["A"]),
          "mode_shares": {v: t["mode"].value_counts(normalize=True).sort_index().round(6).to_dict() for v, t in trips.items()},
          "trip_tables_equal_A_B": bool(trips["A"].equals(trips["B"])),
          "trips_with_another_mode_A_C": int((trips["A"]["mode"] != trips["C"]["mode"]).sum()),
          "sha256_plans_unpacked": {v: hashlib.sha256(gzip.open(f"out_{v}/output_plans.xml.gz").read()).hexdigest() for v in "ABC"}}
with open(sys.argv[1], "w", newline="\n") as handle:
    json.dump(result, handle, indent=1)
    handle.write("\n")
