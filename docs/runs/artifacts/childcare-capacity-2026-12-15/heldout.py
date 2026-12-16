"""Mask reviewed sizes before estimating them. Never use supplement-derived weights here."""

import os
from pathlib import Path
import pandas as pd
import numpy as np
from child_archive import root
from braunschweig.data.schools.kita_facilities import apply_kita_evidence

out = Path(os.environ["OUT"])
catalog = pd.read_pickle(out / "frozen.p")[2]
evidence = pd.read_csv("eqasim-data/data/braunschweig/schools/kita_capacity_evidence.csv")
evidence = evidence[evidence.basis.ne("historical")].copy()
known = evidence[evidence.limit_total.notna() & evidence.nursery.notna()]
held = known.groupby("establishment_id").limit_total.first()
excluded = evidence.establishment_id.isin(held.index)
evidence.loc[excluded, ["limit_total", "limit_u3", "limit_age3_5"]] = np.nan
guess = apply_kita_evidence(catalog, evidence)
check = pd.DataFrame(
    dict(
        limit=held,
        building=catalog.register_capacity.groupby(guess.establishment_id).sum().reindex(held.index),
        groups=guess.groupby("establishment_id").capacity.sum().reindex(held.index),
    )
)
assert len(check) == 3
print(check)
print(
    "Building/group mean absolute error",
    check[["building", "groups"]].sub(check.limit, axis=0).abs().mean().to_dict(),
)
check.to_csv(out / "held_out.csv", float_format="%.4f")
# Unverified mapped capacities are diagnostic only. State priors are per establishment.
survey = pd.read_pickle(root / "education_sites.p").query('education_type=="kindergarten"')
import json

tags = [json.loads(v) if isinstance(v, str) else v if isinstance(v, dict) else {} for v in survey.kita_tags]
obs = pd.Series([t.get("capacity") for t in tags], index=survey.kita_source)
trial = catalog.loc[~catalog.kita_source.isin(evidence.kita_source)].copy()
trial["osm"] = pd.to_numeric(trial.kita_source.map(obs), errors="coerce")
trial["type"] = trial.service.map({"nursery": 2786 / 145, "preschool": 80992 / 1750, "mixed": 277318 / 3571})
trial = trial.dropna(subset=["type", "osm"])
print("Sample of tagged points", trial.groupby("service").size().to_dict())
print(trial[["capacity", "type"]].sub(trial.osm, axis=0).abs().groupby(trial.service).mean())
