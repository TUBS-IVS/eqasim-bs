"""Replay the income step of the stage on the prepared archive inputs and describe the result.

    python -B replay.py <prepared directory> <output directory>

Run at the root of a checkout with PYTHONPATH set to it and one numerical thread. The
prepared directory comes from prepare.py of the run income-balance-variants-2026-12-22.
The script calls the stage function ``_balance_placement`` with the base configuration,
recounts every PopulationSim control for the old and the new donors, and writes
``districts.csv`` (aggregates only), ``income_classes.csv`` and ``replay.json``.
``assignment_ids.npy`` holds donor ids and stays on the run server.
"""

import csv
import json
import logging
import pickle
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import yaml

from braunschweig.popsim import income_balance as ib
from braunschweig.popsim import placement_income, stage
from braunschweig.popsim.control_groups import evaluate_expression

prepared, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
logging.basicConfig(level=logging.WARNING, filename=str(out / "replay.log"), filemode="w",
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
for name in ("braunschweig.popsim.income_balance", "braunschweig.popsim.income_selection"):
    logging.getLogger(name).setLevel(logging.INFO)


class Warnings(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage()[:300])


seen = Warnings()
logging.getLogger().addHandler(seen)
with (prepared / "prepared.pkl").open("rb") as stream:
    P = pickle.load(stream)
slots, ars, diag, hh, pp, controls, expected, crosswalk = (
    P[k] for k in ("slots", "ars", "diag", "hh", "pp", "controls", "expected", "crosswalk"))
config = yaml.safe_load(Path("configs/base_bs.yml").read_text(encoding="utf-8"))["config"]
assert config[stage.KEY_INCOME_BALANCE] and config[stage.KEY_PLACEMENT_INCOME]
ctx = SimpleNamespace(config=config.__getitem__, set_info=lambda key, value: None)
started = time.time()
frame, info = stage._balance_placement(ctx, slots, ars, diag, hh, pp, controls, expected, P["seed"], False)
seconds = time.time() - started
report = info["income_balance"]
old_ids, new_ids = slots.H_ID.to_numpy(), frame.H_ID.to_numpy()
np.save(out / "assignment_ids.npy", new_ids)

LABELS = list(placement_income.INCOME_LABEL_BOUNDS_EUR)
EUR = placement_income.label_expected_eur()
VALUES = np.array([EUR[label] for label in LABELS])
BAND = ib._bands(VALUES)
BAND_NAMES = ["lt_1500", "1500_2600", "2600_3600", "3600_5600", "ge_5600"]
hh_i = hh.set_index("H_ID")
donors, _ = ib._donor_tables(hh, pp, controls, expected)
targets = {str(k): float(v) for k, v in diag["kreis_target_mean"].items()}


def hist15(ids):
    y = expected.reindex(ids).to_numpy()
    k = np.searchsorted(VALUES, y - 1e-6)
    assert np.allclose(VALUES[k], y)
    return np.bincount(k, minlength=15).astype(float)


def mid_reference(home_types):
    share = home_types.value_counts(normalize=True)
    pool = hh_i[hh_i.RegioStaR7.isin(share.index)]
    k = np.searchsorted(VALUES, expected.reindex(pool.index).to_numpy() - 1e-6)
    weights = pd.crosstab(pool.RegioStaR7, k, values=pool.H_GEW, aggfunc="sum").reindex(
        index=share.index, columns=range(15), fill_value=0).fillna(0)
    return share.to_numpy() @ weights.div(weights.sum(axis=1), axis=0).to_numpy()


def describe(ids, part, srv, reference):
    h = hist15(ids)
    n = h.sum()
    p = h / n
    band_share = np.bincount(BAND, p, 5)
    ref_band = np.bincount(BAND, reference, 5)
    within = [0.5 * np.abs(p[BAND == b] / band_share[b] - reference[BAND == b] / ref_band[b]).sum()
              for b in range(5)]
    counts = pd.Series(ids).value_counts()
    profile = donors[["grid", "size_h"]].reindex(part.H_ID).to_numpy()
    order = pd.DataFrame({"g": profile[:, 0], "s": profile[:, 1], "id": ids})
    chosen = donors.reindex(ids)
    large = chosen[chosen.st.eq(1) & chosen.size_h.ge(4)]
    return {
        "mean_eur": round(float(h @ VALUES / n), 2),
        **{f"share_{name}": round(float(v), 5) for name, v in zip(BAND_NAMES, band_share)},
        "srv_mean_abs_deviation_pp": round(float(100 * np.abs(band_share - srv).mean()), 3),
        "misplaced_within_bands_share": round(float(sum(band_share[b] * within[b] for b in range(5))), 4),
        "share_under_500": round(float(p[0]), 5),
        "share_3600_4000": round(float(p[7]), 5),
        "share_5600_6000": round(float(p[11]), 5),
        "share_ge_7000": round(float(p[14]), 5),
        "share_5600_6000_in_5600_7000": round(float(h[11] / h[11:14].sum()), 4),
        "share_ge_7000_in_ge_5600": round(float(h[14] / h[11:].sum()), 4),
        "distinct_donors": int(len(counts)),
        "effective_donors": int(round(len(ids) ** 2 / (counts.to_numpy(dtype=float) ** 2).sum())),
        "max_copies": int(counts.max()),
        "repeats_in_100m_cell": int(pd.DataFrame({"c": part.ZENSUS100m.to_numpy(), "id": ids}).duplicated().sum()),
        "adjacent_same_profile": int((order.groupby(["g", "s"], sort=False).id.shift() == order.id).sum()),
        "status1_size4plus": int(len(large)),
        "status1_size4plus_ge_1500": int(large.y.ge(1500).sum()),
    }, h


rows, classes = [], []
for code in sorted(targets):
    mask = (ars == code).to_numpy()
    part = slots[mask]
    srv = ib._shares(config["data_path"], code)
    reference = mid_reference(part.RegioStaR7)
    survey = srv[BAND] * reference / np.bincount(BAND, reference, 5)[BAND]
    common = {"district": code, "households": int(mask.sum()), "placement_target_mean_eur": round(targets[code], 2),
              "srv_x_mid_reference_mean_eur": round(float(survey @ VALUES), 2),
              **{f"srv_share_{name}": round(float(v), 4) for name, v in zip(BAND_NAMES, srv)}}
    before, h_old = describe(old_ids[mask], part, srv, reference)
    after, h_new = describe(new_ids[mask], part, srv, reference)
    a, b = pd.Series(old_ids[mask]).value_counts(), pd.Series(new_ids[mask]).value_counts()
    after["donor_multiset_change_share"] = round(float(a.sub(b, fill_value=0).abs().sum() / 2 / mask.sum()), 4)
    rows.append({"state": "input", **common, **before})
    rows.append({"state": "balanced", **common, **after})
    for k, label in enumerate(LABELS):
        classes.append({"district": code, "income_class": label, "srv_band": BAND_NAMES[BAND[k]],
                        "share_input": round(h_old[k] / mask.sum(), 5), "share_balanced": round(h_new[k] / mask.sum(), 5),
                        "share_srv_x_mid_reference": round(float(survey[k]), 5)})

audit = []
geo = {"KREIS": slots.ZENSUS100m.map(crosswalk).to_numpy(), "ZENSUS100m": slots.ZENSUS100m.to_numpy(),
       "ZENSUS1km": slots.ZENSUS1km.to_numpy()}
for (level, table), part in controls.groupby(["geography", "seed_table"]):
    source = hh if table == "households" else pp
    hits = pd.DataFrame({r.control_field: np.asarray(evaluate_expression(r.expression, source), dtype=np.int64)
                         for r in part.itertuples()})
    per_donor = hits.groupby(source.H_ID.to_numpy()).sum()
    old = per_donor.reindex(old_ids).groupby(geo[level]).sum()
    new = per_donor.reindex(new_ids).groupby(geo[level]).sum()
    assert old.index.equals(new.index)
    audit.append({"level": level, "seed_table": table, "controls": int(len(part)), "zones": int(len(old)),
                  "comparisons": int(old.size), "changed": int((old.to_numpy() != new.to_numpy()).sum())})

for name, table in (("districts.csv", rows), ("income_classes.csv", classes), ("control_check.csv", audit)):
    fields = list(dict.fromkeys(key for row in table for key in row))
    with (out / name).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(table)
(out / "replay.json").write_text(json.dumps({
    "seconds": round(seconds, 1), "households": int(len(slots)), "report": report,
    "warnings": seen.messages, "audit_changed": int(sum(r["changed"] for r in audit)),
    "audit_comparisons": int(sum(r["comparisons"] for r in audit)),
}, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")
print("REPLAY COMPLETE", round(seconds, 1), "s, changed control counts",
      sum(r["changed"] for r in audit), "of", sum(r["comparisons"] for r in audit))
