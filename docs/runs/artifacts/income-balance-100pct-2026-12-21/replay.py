"""Replay the income step of the verified school-age treatment. Aggregates only.

Run at the repo root with the archived treatment directory as the sole argument.
Requires the locked eqasim environment and the trusted local caches. Use one
thread for OPENBLAS, MKL, OMP and NUMEXPR. No batch or cache is modified.
"""

import hashlib
import json
import logging
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import yaml

from braunschweig.popsim import placement_income, stage
from braunschweig.popsim.control_groups import evaluate_expression
from braunschweig.analysis.population_validation import control_acceptance as audit

if not __debug__:
    raise RuntimeError("Enable assertions for the replay")
logging.basicConfig(level=logging.WARNING)
logging.getLogger("braunschweig.popsim.income_balance").setLevel(logging.INFO)
logging.getLogger("braunschweig.popsim.income_selection").setLevel(logging.INFO)
root = Path(sys.argv[1])
work = root / "eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
batch = work / "batch_000"
cache = root / "cache"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.sha256(stream.read()).hexdigest()


(pop_path,) = cache.glob("braunschweig.popsim.stage__*.p")
(donor_path,) = cache.glob("braunschweig.popsim.completed_donor__*.p")
assert digest(pop_path) == "e42c434eb69827d7a66247b8626eb31cf86bb7f90f5cd39462bcfb9bbb57b361"
assert digest(donor_path) == "b6e40f879343eaaa352b28a2770f1ee19922906f6608da1cdccc0667267ba2e3"
checks = pd.read_csv(root / "quality/inputs.csv")
assert len(checks) == 60
for key in ("data/seed_households.csv", "data/seed_persons.csv", "configs/controls.csv"):
    assert checks[key].nunique() == 1 and checks[key].iloc[0] == digest(batch / key)
hh = pd.read_csv(batch / "data/seed_households.csv", low_memory=False)
pp = pd.read_csv(batch / "data/seed_persons.csv", low_memory=False)
controls = pd.read_csv(batch / "configs/controls.csv")
assert len(controls) == 137
don = pd.read_pickle(donor_path)
pop = pd.read_pickle(pop_path)
assert len(pop) == 1129479
diag = pop.attrs["placement_income_diag"]
homes = pop.drop_duplicates("household_id").reset_index(drop=True)
assert len(homes) == 558187
del pop
slots = homes[
    [
        "STAAT",
        "KREIS",
        "ZENSUS1km",
        "ZENSUS100m",
        "H_ID",
        "source_batch",
        "RegionalSchlussel_ARS",
        "RegioStaR7",
    ]
].copy()
ars = stage.derive_geo_kreis_from_ars(slots.RegionalSchlussel_ARS)
crosswalk = audit.read_solve_crosswalk(work)
assert slots.KREIS.astype(str).str.zfill(5).equals(slots.ZENSUS100m.map(crosswalk))
assert ars.equals(homes.departement_id)
config = yaml.safe_load(Path("configs/base_bs.yml").read_text(encoding="utf-8"))["config"]
seed = config["random_seed"]
assert seed == 1234 and config[stage.KEY_INCOME_BALANCE] and config[stage.KEY_PLACEMENT_INCOME]
ctx = SimpleNamespace(config=config.__getitem__, set_info=lambda key, value: None)
_, rng, district_rng, fill_rng = stage._create_seeded_rngs(ctx)
source = stage._resolve_source("mid")
donor_hh = stage._resolve_donor_household_counts(
    don.households, kreis_seed_rng=district_rng, ebike_seed_column="H_ANZPED"
)
donor_pp = stage.attributes.resolve_person_attributes(
    don.persons, rng=district_rng, households=don.households
)
donor_pp = stage.attributes.resolve_binary_sex(donor_pp, rng=fill_rng, sex_col="HP_SEX")
donor_hh = stage.attributes.resolve_tenure_and_building_type(donor_hh, donor_pp, rng=fill_rng)
for fields, ids, resolved, seed_table in [
    (["H_MIETE", "haustyp", "number_of_cars", "number_of_bicycles", "has_ebike"], ["H_ID"], donor_hh, hh),
    (["HP_SEX", "employment_status"], ["H_ID", "P_ID"], donor_pp, pp),
]:
    res = resolved.set_index(ids)
    old = seed_table.set_index(ids)
    for field in fields:
        assert res[field].reindex(old.index).eq(old[field]).all(), field
print("Prepared donor attributes match the saved seeds")
expected = placement_income.donor_expected_income_eur(donor_hh)
print("Replaying", len(homes), "households", len(controls), "controls")
new, info = stage._balance_placement(ctx, slots, ars, diag, hh, pp, controls, expected, seed, False)
assert "income_balance" in info
assert len(info["income_balance"]) == 8
print("REPORT", json.dumps(info["income_balance"]))
print("Expanding", info["income_balance"]["03101"])
assert info["income_balance"]["03101"]["fine_after"][0] < info["income_balance"]["03101"]["fine_before"][0]
persons, _, _, _, _ = stage._expand_donor_households_to_persons(
    ctx,
    new,
    donor_hh,
    donor_pp,
    rng,
    source,
    "mid",
    None,
    True,
    passenger_availability_enabled=True,
    random_seed=seed,
)
persons, own = placement_income.apply_own_income(persons, random_seed=seed)
assert len(persons) == 1129479 and own["nan_label_rate"] == 0
after = persons.drop_duplicates("household_id").reset_index(drop=True)
assert len(after) == len(homes)
for key in ["H_ID", "ZENSUS100m", "ZENSUS1km", "KREIS"]:
    pd.testing.assert_series_equal(after[key], new[key], check_dtype=False)
assert after.departement_id.equals(ars)
assert after.household_income_eur.notna().all()
print("Checking expanded persons against the seed")
members = persons[["H_ID", "P_ID"]]
for field in ("number_of_cars", "number_of_bicycles", "has_ebike"):
    assert after[field].eq(after.H_ID.map(hh.set_index("H_ID")[field])).all(), field
for field in ("HP_SEX", "employment_status"):
    stored = pp.set_index(["H_ID", "P_ID"])[field].reindex(pd.MultiIndex.from_frame(members))
    assert np.array_equal(persons[field].to_numpy(), stored.to_numpy()), field
assert members.merge(pp[["H_ID", "P_ID"]], how="inner", validate="m:1").shape[0] == len(members)
geo = {"KREIS": slots.ZENSUS100m.map(crosswalk), "ZENSUS100m": slots.ZENSUS100m, "ZENSUS1km": slots.ZENSUS1km}
# Independent evaluation on the actual expanded person and household rows.
# Reattach seed-only attributes by the full donor key before grouping.
audit_rows = []
for level, spec in controls.groupby("geography"):
    a = geo[level]
    for table, rows in spec.groupby("seed_table"):
        if table == "persons":
            old_ids = homes[["H_ID"]].join(a.rename("zone")).merge(pp, on="H_ID", how="left")
            new_ids = members.join(
                persons.ZENSUS100m.map(crosswalk).rename("zone")
                if level == "KREIS"
                else persons[level].rename("zone")
            ).merge(pp, on=["H_ID", "P_ID"], how="left", validate="m:1")
        else:
            old_ids = homes[["H_ID"]].join(a.rename("zone")).merge(hh, on="H_ID", how="left", validate="m:1")
            new_ids = after[["H_ID"]].join(a.rename("zone")).merge(hh, on="H_ID", how="left", validate="m:1")
        assert len(old_ids) == len(new_ids)

        def totals(frame):
            hits = {r.control_field: evaluate_expression(r.expression, frame) for r in rows.itertuples()}
            return pd.DataFrame(hits).groupby(frame.zone).sum()

        original = totals(old_ids)
        updated = totals(new_ids)
        pd.testing.assert_frame_equal(original, updated)
        audit_rows.append(
            dict(
                level=level,
                table=table,
                controls=len(rows),
                zones=len(original),
                comparisons=int(original.size),
                changed=int((original != updated).sum().sum()),
            )
        )
        del old_ids, new_ids
print("AUDIT", json.dumps(audit_rows))
assert sum(r["comparisons"] for r in audit_rows) == 1720696
for code, d in after.groupby("departement_id"):
    base = homes.loc[homes.departement_id == code]
    mean = float(expected.loc[d.H_ID].mean())
    assert abs(mean - diag["kreis_target_mean"][code]) <= config[stage.KEY_INCOME_MEAN_TOLERANCE]
    cuts = [1500, 2600, 3600, 5600]
    report = info["income_balance"][code]
    assert report["source"] == ("srv_region_total" if code == "03103" else "srv_kreis")
    counts = np.bincount(np.searchsorted(cuts, expected.loc[d.H_ID], side="right"), minlength=5)
    np.testing.assert_array_equal(counts, report["band_counts"])
    assert counts[-1] == round(len(d) * report["srv_shares"][-1])
    previous = np.bincount(np.searchsorted(cuts, expected.loc[base.H_ID], side="right"), minlength=5)
    drawn = np.bincount(np.searchsorted(cuts, d.household_income_eur, side="right"), minlength=5)
    print("BANDS", code, json.dumps([previous.tolist(), counts.tolist(), drawn.tolist()]))
    print(
        "DISTRICT",
        code,
        len(d),
        diag["kreis_target_mean"][code],
        mean,
        base.household_income_eur.mean(),
        d.household_income_eur.mean(),
    )
    if code == "03101":
        print("BS_BANDS", expected.loc[d.H_ID].value_counts().sort_index().tolist())
        print(
            "BS_DRAW",
            (d.household_income_eur >= 5600).sum(),
            d.household_income_eur.between(5600, 6000, inclusive="left").sum(),
        )
print("REPLAY COMPLETE")
