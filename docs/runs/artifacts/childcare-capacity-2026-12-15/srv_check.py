"""Compare six routed-distance bands against the frozen SrV-2023 education table."""

import os
from pathlib import Path
import pandas as pd
import numpy as np
from child_archive import root, Context
from braunschweig.synthesis.regular_locations import stage as r
from braunschweig.calibration.metrics import emd_on_bands

out = Path(os.environ["OUT"])
kids = pd.read_pickle(out / "frozen.p")[0].set_index("person_id")
ref = pd.read_csv(
    "eqasim-data/data/braunschweig/srv/srv2023_education_distance_by_kreis_level.csv",
    comment="#",
    dtype={"code": str},
)
ref = ref[ref.education_level == "kindergarten"].set_index("code")
ctx = Context()
ctx.configured = True
hh = ctx.stage(r.HOME_ZONES_STAGE)[["household_id", "commune_id"]].drop_duplicates()
kreis = kids.household_id.map(hh.set_index("household_id").commune_id).str[:5]
assert kreis.notna().all()
rows = []
for case in os.environ.get("ARMS", "A B C D P Q").split():
    if case == "A":
        draw, sites = pd.read_pickle(root / "child_both.p")
    else:
        draw, sites, _ = pd.read_pickle(out / f"{case}_private.p")
    where = sites.set_index("location_id").loc[draw.set_index("person_id").loc[kids.index, "location_id"]]
    dist = (
        np.hypot(where.geometry.x.to_numpy() - kids.geometry.x, where.geometry.y.to_numpy() - kids.geometry.y)
        * 0.0013
    )
    for code in ["zgb", "surveyed", *sorted(kreis.unique())]:
        sel = (
            kreis.eq(code)
            if code not in ("zgb", "surveyed")
            else (kreis.ne("03103") if code == "surveyed" else kreis.notna())
        )
        target = ref.loc["zgb" if code == "surveyed" else code]
        cols = ["share_" + s for s in ("0_1", "1_2", "2_5", "5_10", "10_20", "20_plus")]
        p = np.histogram(dist.loc[sel], bins=[0, 1, 2, 5, 10, 20, np.inf])[0] / sel.sum()
        q = target[cols].to_numpy(float)
        rows.append(
            dict(
                case=case,
                code=code,
                source=target.source,
                n_ref=target.n_persons,
                n=int(sel.sum()),
                model_mean=dist.loc[sel].mean(),
                ref_mean=target.mean_km,
                emd=emd_on_bands(p, q),
                shrunk_emd=emd_on_bands(p, target[[col.replace("share_", "share_shrunk_") for col in cols]]),
                **dict(zip(cols, p)),
                **dict(zip(["ref_" + col for col in cols], q)),
            )
        )
result = pd.DataFrame(rows)
result.to_csv(out / "srv.csv", index=False, float_format="%.7f")
print(
    result[result.code == "surveyed"][
        ["case", "emd", "model_mean", "share_0_1", "share_1_2", "share_2_5", "share_5_10", "ref_share_0_1"]
    ]
    .round(4)
    .to_string(index=False)
)
print(result.pivot(index="code", columns="case", values="emd").round(3).to_string())
