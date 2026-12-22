"""Prepare the inputs of the income step once (experiment harness, not production code).

Usage (at the root of a code checkout, locked eqasim environment):
    python -B prepare.py <archived treatment directory> <scratch output directory>

Reads the archived 2026-12-15 treatment (cache, quality, batch inputs) exactly as the
committed replay does, verifies the same hashes, and writes ONE pickle with the inputs
of ``income_balance.balance`` into the scratch directory. Nothing in the archive is
modified. The pickle holds survey microdata and must stay on the run server.
"""

import hashlib
import logging
import pickle
import sys
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import yaml

from braunschweig.analysis.population_validation import control_acceptance as audit
from braunschweig.popsim import placement_income, stage

if not __debug__:
    raise RuntimeError("Enable assertions")
logging.basicConfig(level=logging.WARNING)
root = Path(sys.argv[1])
out = Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
work = root / "eqasim-bs/eqasim-data/popsim_work_allfeat_opt"
batch = work / "batch_000"
cache = root / "cache"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.sha256(stream.read()).hexdigest()


(pop_path,) = cache.glob("braunschweig.popsim.stage__*.p")
(donor_path,) = cache.glob("braunschweig.popsim.completed_donor__*.p")
(inkar_path,) = cache.glob("braunschweig.data.inkar.household_income__*.p")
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
    ["STAAT", "KREIS", "ZENSUS1km", "ZENSUS100m", "H_ID", "source_batch", "RegionalSchlussel_ARS", "RegioStaR7"]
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
donor_hh = stage._resolve_donor_household_counts(
    don.households, kreis_seed_rng=district_rng, ebike_seed_column="H_ANZPED"
)
donor_pp = stage.attributes.resolve_person_attributes(don.persons, rng=district_rng, households=don.households)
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
inkar = pd.read_pickle(inkar_path)
prepared = dict(
    slots=slots,
    ars=ars,
    diag=diag,
    hh=hh,
    pp=pp,
    controls=controls,
    expected=expected,
    crosswalk=crosswalk,
    inkar=inkar,
    seed=seed,
    l2_income=homes.household_income_eur if "household_income_eur" in homes else None,
)
with (out / "prepared.pkl").open("wb") as stream:
    pickle.dump(prepared, stream, protocol=4)
print("households", len(slots), "controls", len(controls), "seed households", len(hh), "seed persons", len(pp))
print("HH_COLUMNS", sorted(hh.columns))
print("PP_COLUMNS", sorted(pp.columns))
print("SLOT_COLUMNS", sorted(homes.columns))
print("DIAG_KEYS", sorted(diag))
print("INKAR", type(inkar).__name__, getattr(inkar, "columns", None))
print("PREPARE COMPLETE")
