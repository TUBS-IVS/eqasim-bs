"""Run one variant of the income step on the prepared archive inputs (experiment harness).

Usage (at the root of a code checkout, PYTHONPATH set to it, one numerical thread):
    python -B variant.py --prepared DIR --out DIR --name NAME [--districts 03101,...]
                         [--spec JSON] [--audit] [--production]

Spec keys: alpha (mean target = L2 + alpha * (placement target - L2), default 1),
strength, wolfsburg_strength, node_limit, maxiter, tolerance_eur, exp (see expfit.py).
Writes NAME.json (aggregates only), NAME.log and NAME_ids.npy (donor ids, stays on the server).
"""

import argparse
import hashlib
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

sys.path.insert(0, str(Path(__file__).resolve().parent))

from braunschweig.popsim import income_balance as ib  # noqa: E402
from braunschweig.popsim import placement_income  # noqa: E402
from braunschweig.popsim.control_groups import evaluate_expression  # noqa: E402

parser = argparse.ArgumentParser()
parser.add_argument("--prepared", required=True)
parser.add_argument("--out", required=True)
parser.add_argument("--name", required=True)
parser.add_argument("--districts", default="all")
parser.add_argument("--spec", default="{}")
parser.add_argument("--audit", action="store_true")
parser.add_argument("--production", action="store_true")
args = parser.parse_args()
spec = json.loads(args.spec)
out = Path(args.out)
out.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.WARNING, filename=str(out / f"{args.name}.log"), filemode="w",
    format="%(asctime)s %(levelname)s %(name)s %(message)s")
for name in ("braunschweig.popsim.income_balance", "braunschweig.popsim.income_selection", "peak.expfit"):
    logging.getLogger(name).setLevel(logging.INFO)


class Counter(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.WARNING)
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage()[:300])


warnings_seen = Counter()
logging.getLogger().addHandler(warnings_seen)

with (Path(args.prepared) / "prepared.pkl").open("rb") as stream:
    P = pickle.load(stream)
slots, ars, diag, hh, pp, controls, expected, crosswalk = (
    P[k] for k in ("slots", "ars", "diag", "hh", "pp", "controls", "expected", "crosswalk"))
config = yaml.safe_load(Path("configs/base_bs.yml").read_text(encoding="utf-8"))["config"]
data_path = config["data_path"]
seed = P["seed"]
targets_all = {str(k): float(v) for k, v in diag["kreis_target_mean"].items()}
codes = sorted(targets_all) if args.districts == "all" else args.districts.split(",")
keep = ars.isin(codes).to_numpy()
sub = slots[keep].copy()
sub_ars = ars[keep]
y_l2 = expected.reindex(sub.H_ID).to_numpy()
assert np.isfinite(y_l2).all()
l2_mean = pd.Series(y_l2).groupby(sub_ars.to_numpy()).mean()
alpha = float(spec.get("alpha", 1.0))
targets = {c: float(l2_mean[c] + alpha * (targets_all[c] - l2_mean[c])) for c in codes}

LABELS = list(placement_income.INCOME_LABEL_BOUNDS_EUR)
EUR = placement_income.label_expected_eur()
VALUES = np.array([EUR[label] for label in LABELS])
assert (np.diff(VALUES) > 0).all() and len(VALUES) == 15
BAND = ib._bands(VALUES)


def hist15(ids):
    y = expected.reindex(np.asarray(ids)).to_numpy()
    k = np.searchsorted(VALUES, y - 1e-6)
    assert np.allclose(VALUES[k], y)
    return np.bincount(k, minlength=15).astype(float)


# Record every fit of a district so the intermediate stages can be described.
captured = {}
state = {"city": None}
original_fit = ib._fit
original_district = ib._district


mean_mode = spec.get("mean", "hard")  # "hard", "free" or {"soft": strength}


def mean_fit(d, slots_, district, target, total_eur, tolerance, seed_, *, limits, extra=(), soft=None,
             strength=None):
    """Optionally drop the exact district mean, or replace it by a soft goal on the income total."""
    if mean_mode == "hard":
        return original_fit(d, slots_, district, target, total_eur, tolerance, seed_, limits=limits,
                            extra=extra, soft=soft, strength=strength)
    neutral = d.assign(y=0.0)
    if mean_mode != "free":
        column = d.y.to_numpy()[:, None] / 1000
        goal = np.array([total_eur / 1000])
        weight = np.array([float(mean_mode["soft"])])
        if soft is None:
            soft, strength = (column, goal), weight
        else:
            width = soft[0].shape[1]
            strength = np.r_[np.broadcast_to(np.asarray(strength, dtype=float), (width,)), weight]
            soft = (np.column_stack([soft[0], column]), np.r_[soft[1], goal])
    return original_fit(neutral, slots_, district, target, 0.0, tolerance, seed_, limits=limits, extra=extra,
                        soft=soft, strength=strength)


def recording_fit(d, slots_, district, target, total_eur, tolerance, seed_, **kwargs):
    ids = mean_fit(d, slots_, district, target, total_eur, tolerance, seed_, **kwargs)
    captured[state["city"]]["fits"].append(np.array(ids))
    return ids


def recording_district(city, homes, *rest, **kwargs):
    state["city"] = city
    captured[city] = {"fits": [], "frozen": homes.H_ID[homes.solve_ars5.ne(city)].to_numpy()}
    return original_district(city, homes, *rest, **kwargs)


ib._fit = recording_fit
ib._district = recording_district
production_fit_distribution = ib._fit_distribution
if "exp" in spec:
    import expfit

    ib._fit_distribution = expfit.make(spec["exp"], production_fit_distribution)

kwargs = dict(
    strength=float(spec.get("strength", config[
        "braunschweig.population.popsim.income_band_strength"])),
    wolfsburg_strength=float(spec.get("wolfsburg_strength", config[
        "braunschweig.population.popsim.income_wolfsburg_band_strength"])),
    tolerance_eur=float(spec.get("tolerance_eur", config[
        "braunschweig.population.popsim.income_mean_tolerance_eur"])),
)
for key, option in (("node_limit", "income_node_limit"), ("maxiter", "income_lp_iterations")):
    full = "braunschweig.population.popsim." + option
    if key in spec or full in config:
        kwargs[key] = int(spec.get(key, config.get(full)))

started = time.time()
error = None
report = {}
new = sub.H_ID.copy()
try:
    if args.production:
        from braunschweig.popsim import stage

        assert args.districts == "all" and not spec
        ctx = SimpleNamespace(config=config.__getitem__, set_info=lambda key, value: None)
        frame, info = stage._balance_placement(ctx, sub, sub_ars, diag, hh, pp, controls, expected, seed, False)
        new, report = frame.H_ID, info["income_balance"]
    else:
        new, report = ib.balance(
            slots=sub.assign(ars5=sub_ars), households=hh, people=pp, controls=controls, expected=expected,
            targets=targets, data_path=data_path, seed=seed, **kwargs)
except ValueError as exc:
    error = str(exc)[:2000]
seconds = time.time() - started
new_ids = np.asarray(new)
np.save(out / f"{args.name}_ids.npy", new_ids)

donors, district_matrix = ib._donor_tables(hh, pp, controls, expected)
hh_i = hh.set_index("H_ID")
srv = pd.read_csv(Path(data_path) / ib.SRV_TABLE, comment="#", dtype={"code": str})
expressions = " ".join(controls.expression.astype(str))
HH_TRAITS = [c for c in ("RegioStaR7", "H_MIETE", "haustyp", "hh_type5", "hh_minor_class", "number_of_cars",
                         "number_of_bicycles", "has_ebike", "oek_status", "H_GR") if c in hh_i]
PP_TRAITS = [c for c in ("pt_ticket_group4", "trip_class", "work_time_class", "leisure_participation",
                         "escort_participation", "employment_status", "education_flag", "P_TAET", "bildung1",
                         "work_by_employment", "student_season_ticket") if c in pp]
person_counts = {
    c: pd.crosstab(pp.H_ID, pp[c].astype(str)).reindex(hh_i.index, fill_value=0) for c in PP_TRAITS}
age = pp.assign(age_band=pd.cut(pp.HP_ALTER, [-1, 17, 29, 44, 64, 200], labels=["0_17", "18_29", "30_44", "45_64", "65p"]))
person_counts["age_band"] = pd.crosstab(age.H_ID, age.age_band.astype(str)).reindex(hh_i.index, fill_value=0)


def mid_reference(home_types):
    share = home_types.value_counts(normalize=True)
    pool = hh_i[hh_i.RegioStaR7.isin(share.index)]
    k = np.searchsorted(VALUES, expected.reindex(pool.index).to_numpy() - 1e-6)
    weights = pd.crosstab(pool.RegioStaR7, k, values=pool.H_GEW, aggfunc="sum").reindex(
        index=share.index, columns=range(15), fill_value=0).fillna(0)
    return (share.to_numpy() @ weights.div(weights.sum(axis=1), axis=0).to_numpy())


def shape(h, s, r):
    n = h.sum()
    p = h / n
    band_share = np.bincount(BAND, p, 5)
    ref_band = np.bincount(BAND, r, 5)
    within = [float(0.5 * np.abs(p[BAND == b] / band_share[b] - r[BAND == b] / ref_band[b]).sum())
              if band_share[b] > 0 else None for b in range(5)]
    survey = s[BAND] * r / ref_band[BAND]
    return {
        "mean_eur": float(h @ VALUES / n),
        "hist": h.astype(int).tolist(),
        "band_share": band_share.tolist(),
        "srv_dev_pp": (100 * (band_share - s)).tolist(),
        "srv_mad_pp": float(100 * np.abs(band_share - s).mean()),
        "within_band_tv": within,
        "shape_tv": float(sum(band_share[b] * within[b] for b in range(5) if within[b] is not None)),
        "tv_to_srv_x_mid": float(0.5 * np.abs(p - survey).sum()),
        "peak_5600_6000_in_5600_7000": float(h[11] / h[11:14].sum()),
        "open_top_in_ge5600": float(h[14] / h[11:].sum()),
        "ge7000_share": float(p[14]),
    }


def trait_tables(ids):
    result = {}
    for c in HH_TRAITS:
        result["hh:" + c] = hh_i[c].reindex(ids).astype(str).value_counts(normalize=True)
    for c, table in person_counts.items():
        totals = table.reindex(ids).sum()
        result["pp:" + c] = totals / totals.sum()
    return result


def diversity(ids, frame):
    counts = pd.Series(ids).value_counts()
    profile = donors[["grid", "size_h"]].reindex(frame.H_ID).to_numpy()
    order = pd.DataFrame({"g": profile[:, 0], "s": profile[:, 1], "id": ids})
    adjacent = int((order.groupby(["g", "s"], sort=False).id.shift() == order.id).sum())
    return {
        "distinct": int(len(counts)),
        "max_copies": int(counts.max()),
        "effective_donors": float(len(ids) ** 2 / (counts.to_numpy(dtype=float) ** 2).sum()),
        "repeats_in_cell": int(pd.DataFrame({"c": frame.ZENSUS100m.to_numpy(), "id": ids}).duplicated().sum()),
        "adjacent_same_profile": adjacent,
        "mean_log_weight": float(np.log(hh_i.H_GEW.reindex(ids)).mean()),
    }


def status_one(ids):
    chosen = donors.reindex(ids)
    low = chosen[chosen.st.eq(1)]
    return {str(int(n)): [int(len(g)), int(g.y.lt(1500).sum())] for n, g in low.groupby("size_h")}


result = {
    "name": args.name,
    "commit": Path("COMMIT").read_text().strip() if Path("COMMIT").exists() else None,
    "spec": spec,
    "districts": codes,
    "seconds": round(seconds, 1),
    "error": error,
    "warnings": warnings_seen.messages[:40],
    "n_warnings": len(warnings_seen.messages),
    "labels": LABELS,
    "values": VALUES.tolist(),
    "inkar": P["inkar"].assign(ars5=P["inkar"].ars5.astype(str)).query("ars5 in @codes")[
        ["ars5", "einkommen_eur", "scale"]].to_dict("records"),
    "ids_sha256": hashlib.sha256(np.ascontiguousarray(new_ids).tobytes()).hexdigest(),
    "per_district": {},
}
for code in codes:
    mask = (sub_ars == code).to_numpy()
    frame = sub[mask]
    old_ids = frame.H_ID.to_numpy()
    ids = new_ids[mask]
    row = srv[(srv.level == "kreis") & (srv.code == code)]
    s = ib._shares(data_path, code)
    r = mid_reference(frame.RegioStaR7)
    ref_band = np.bincount(BAND, r, 5)
    survey = s[BAND] * r / ref_band[BAND]
    entry = {
        "households": int(mask.sum()),
        "target_inkar_eur": targets_all[code],
        "target_used_eur": targets[code],
        "srv_shares": s.tolist(),
        "srv_n_unweighted": int(row.n_unweighted.iloc[0]) if len(row) else None,
        "mid_reference": r.tolist(),
        "mean_mid_type_mix_eur": float(r @ VALUES),
        "mean_srv_x_mid_eur": float(survey @ VALUES),
        "l2": {**shape(hist15(old_ids), s, r), **diversity(old_ids, frame), "status1": status_one(old_ids)},
        "report": report.get(code),
    }
    if error is None:
        entry["final"] = {**shape(hist15(ids), s, r), **diversity(ids, frame), "status1": status_one(ids)}
        entry["changed_slots"] = int((old_ids != ids).sum())
        a, b = pd.Series(old_ids).value_counts(), pd.Series(ids).value_counts()
        entry["multiset_change"] = int(a.sub(b, fill_value=0).abs().sum() / 2)
        old_t, new_t = trait_tables(old_ids), trait_tables(ids)
        entry["trait_shift_pp"] = {
            key: {"controlled": key.split(":", 1)[1] in expressions,
                  "max_abs_pp": float(100 * new_t[key].sub(old_t[key], fill_value=0).abs().max()),
                  "l2": {str(k): round(float(v), 5) for k, v in old_t[key].sort_index().items()},
                  "new": {str(k): round(float(v), 5) for k, v in new_t[key].sort_index().items()}}
            for key in old_t}
        for group, column in (("mean_by_size", "size_h"), ("mean_by_status", "st")):
            entry[group] = {
                str(int(k)): [float(v1), float(v2)] for (k, v1), v2 in zip(
                    donors.reindex(old_ids).groupby(column).y.mean().items(),
                    donors.reindex(ids).groupby(column).y.mean())}
    stages = captured.get(code)
    if stages and stages["fits"]:
        names = ["mean_only"] + [f"fit_{i}" for i in range(1, len(stages["fits"]))]
        entry["stages"] = {
            name: shape(hist15(np.r_[fit, stages["frozen"]]), s, r) for name, fit in zip(names, stages["fits"])}
    result["per_district"][code] = entry

if args.audit and error is None:
    rows = []
    geo = {"KREIS": sub.ZENSUS100m.map(crosswalk), "ZENSUS100m": sub.ZENSUS100m, "ZENSUS1km": sub.ZENSUS1km}
    for (level, table), part in controls.groupby(["geography", "seed_table"]):
        source = hh if table == "households" else pp
        hits = pd.DataFrame(
            {r.control_field: np.asarray(evaluate_expression(r.expression, source), dtype=np.int64)
             for r in part.itertuples()})
        per_donor = hits.groupby(source.H_ID.to_numpy()).sum()
        zone = geo[level].to_numpy()
        old = per_donor.reindex(sub.H_ID.to_numpy()).groupby(zone).sum()
        fresh = per_donor.reindex(new_ids).groupby(zone).sum()
        assert old.shape == fresh.shape and old.index.equals(fresh.index)
        rows.append({"level": level, "table": table, "controls": int(len(part)), "zones": int(len(old)),
                     "comparisons": int(old.size), "changed": int((old.to_numpy() != fresh.to_numpy()).sum())})
    result["audit"] = rows
    result["audit_changed"] = int(sum(r["changed"] for r in rows))
    result["audit_comparisons"] = int(sum(r["comparisons"] for r in rows))

(out / f"{args.name}.json").write_text(
    json.dumps(result, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o)), encoding="utf-8")
print("DONE" if error is None else "FAILED", args.name, round(seconds, 1), error or "")
