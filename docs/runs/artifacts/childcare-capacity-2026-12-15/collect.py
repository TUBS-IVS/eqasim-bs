"""Publish aggregate diagnostics only. The pickle inputs stay in the private run folder."""

import os
from pathlib import Path
import pandas as pd

out = Path(os.environ["OUT"])
totals = []
audit = []
for case in "ABCQDP":
    metrics = pd.read_csv(out / f"{case}_summary.csv")
    totals.append(metrics)
    for ledger in metrics.ledger:
        frame = pd.read_csv(out / f"{case}_{ledger}.csv")
        known = frame.dropna(subset=["limit"])
        assert len(known) == (16 if case in "BCD" else 15)
        assert not known.establishment_id.duplicated().any()
        assert known.limit.sum() == (901 if case in "BCD" else 888)
        if case != "A":
            assert (known.used <= known.limit).all()
        audit.append(known.assign(case=case, ledger=ledger))
pd.concat(totals, ignore_index=True).to_csv(out / "comparison.csv", index=False, float_format="%.6f")
pd.concat(audit, ignore_index=True).to_csv(out / "limits.csv", index=False, float_format="%.6f")
print(pd.concat(totals).groupby("case").n.sum().to_dict())
