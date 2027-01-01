"""The five criteria of the pre-test of 2026-12-31 for every measured state of the regional cell file, as one table.

    python -I pretest_table.py LIMITS.json OUT.csv STATE=MEASURES.json [STATE=MEASURES.json ...]

MEASURES.json is the output of pretest_gate_metrics.py for one regional cell file. The path of the measured file that
it records is left out, because it names a folder on the computer where the pre-test ran. LIMITS.json holds the limits
that were written before any variant was computed (its own time stamp is copied into the table).
"""
import json
import sys

import pandas as pd

limits = json.load(open(sys.argv[1], encoding="utf-8"))
rows = []
for item in sys.argv[3:]:
    state, path = item.split("=", 1)
    m = json.load(open(path, encoding="utf-8"))
    row = {"state": state, "cells": m["cells"], "published_cells": m["published_cells"],
           "g1_cells_with_a_conflict_above_4_persons": m["g1"], "g2_distance_to_published_sizes": m["g2"]}
    row.update({f"g3_mean_squared_deviation_size{i + 1}": v for i, v in enumerate(m["g3"])})
    row.update({"g4_age_signal": m["g4"], "g5_shortfall_ratio_to_v8": m["g5"],
                "g5_ratio_above_1_41_persons_per_cell": m.get("g5_above_tolerance"),
                "persons_short": m.get("shortfall_persons"), "households_moved_against_v8": m.get("moved_households_vs_v8")})
    ok = [m["g1"] <= limits["g1_at_most"], m["g2"] <= limits["g2_at_most"],
          all(v <= limit for v, limit in zip(m["g3"], limits["g3_at_most"])), m["g4"] >= limits["g4_at_least"],
          m["g5"] <= limits["g5_at_most"]]
    row.update({f"g{i + 1}_holds": bool(v) for i, v in enumerate(ok)})
    row["criteria_held"] = int(sum(ok))
    rows.append(row)
limit = {"state": f"limit (written {limits['written']})", "g1_cells_with_a_conflict_above_4_persons": limits["g1_at_most"],
         "g2_distance_to_published_sizes": limits["g2_at_most"], "g4_age_signal": limits["g4_at_least"],
         "g5_shortfall_ratio_to_v8": limits["g5_at_most"]}
limit.update({f"g3_mean_squared_deviation_size{i + 1}": v for i, v in enumerate(limits["g3_at_most"])})
table = pd.DataFrame(rows + [limit])
table.to_csv(sys.argv[2], index=False, float_format="%.6f")
pd.set_option("display.width", 250, "display.max_columns", 40)
print(table.T.to_string())
