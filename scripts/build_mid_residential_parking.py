"""Build the MiD B1 and SrV SciUse residential parking aggregates (ADR-0240)."""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba.fleet_tables import KBA_SUBDIR
from braunschweig.synthesis.vehicles.age_income import MIN_CELL_WEIGHT
from braunschweig.synthesis.vehicles.residential_parking import (
    ACCESS, ACCESS_KEYS, HOME_USE, HOUSING, MIN_EFFECTIVE_HH, NON_HOME, PARKING,
    PARKING_FILES, PARK_KEYS, USE_KEYS, uniform,
)
from scripts.build_mid_antrieb_by_status import ANTRIEB_MAP, OEK_STATUS_MAP

DEFAULT_MID = REPO.parent / "popsimprep/inputs/MiD2023/MiD2023_B1_Datensatzpaket/CSV"
DATA = REPO / "eqasim-data/data"
SEED = 1234
MIN_OUTCOME_HH = 5
LOG = logging.getLogger("build_mid_residential_parking")


def _validate(frame, keys, weight):
    if frame[keys].isna().any().any() or frame.duplicated(keys).any():
        raise ValueError(f"Missing or duplicate survey keys {keys}")
    if not (np.isfinite(frame[weight]) & (frame[weight] > 0)).all():
        raise ValueError(f"Invalid survey weight {weight}")


def _response(frame, codes):
    valid = frame.outcome.notna()
    audit = dict(total=len(frame), valid=valid.sum(), structural=codes.isin([101, 202]).sum(),
                 item_missing=codes.eq(9).sum(), excluded_rate=1 - valid.mean())
    for key in ("area", "status", "drive"):
        audit["response_by_" + key] = valid.groupby(frame[key].fillna("unknown")).mean().round(5).to_dict()
    return audit


def mid_samples(cars, households):
    """Separate vehicle and household universes before filtering item responses."""
    _validate(cars, ["H_ID", "A_ID"], "A_GEW")
    _validate(households, ["H_ID"], "H_GEW")
    owners = households.loc[households.H_ANZAUTO.isin([1, 2, 3])].copy()
    if not cars.H_ID.isin(owners.H_ID).all():
        raise ValueError("MiD vehicle without a car-owning household")
    for field, labels in (("A_STELL", PARKING), ("A_LADEN", ACCESS)):
        if not cars[field].isin([*range(1, len(labels) + 1), 9, 101, 202]).all():
            raise ValueError(f"Unexpected {field} code")
    if not cars.A_LADEN.eq(cars.H_ID.map(owners.set_index("H_ID").A_LADEN)).all():
        raise ValueError("Inconsistent A_LADEN between MiD cars and household")
    owners["area"] = owners.RegioStaR7.where(owners.RegioStaR7.between(71, 77)).astype("Int64").astype("string")
    owners["status"] = owners.oek_status.map(OEK_STATUS_MAP)
    owners["housing"] = owners.haustyp.map({1: HOUSING[0], 2: HOUSING[1], 3: HOUSING[1]})
    owners["count"] = owners.H_ANZAUTO.astype(str)
    frame = cars.join(owners.set_index("H_ID")[["area", "status", "housing", "count"]], on="H_ID")
    frame["holder"] = frame.A_HALTER.map({1: "private", 2: "company", 3: "other"})
    frame["drive"] = frame.A_ANTRIEB.map(ANTRIEB_MAP)
    frame["outcome"] = frame.A_STELL.map(dict(enumerate(PARKING, 1)))
    frame["hh"], frame["weight"] = frame.H_ID, frame.A_GEW
    flags = pd.DataFrame(dict(bev=frame.drive.eq("bev"), phev=frame.drive.eq("phev"),
                              missing=frame.drive.isna(), private=frame.outcome.eq("private"),
                              unanswered=frame.outcome.isna())).groupby(frame.hh).sum()
    owners = owners.join(flags, on="H_ID")
    complete = owners.H_ID.map(frame.hh.value_counts()).eq(owners.H_ANZAUTO)
    owners["drive"] = np.select(
        [owners.bev.gt(0), ~complete | owners.missing.gt(0), owners.phev.gt(0)],
        ["bev", "unknown", "phev"], default="neither")
    owners["parking"] = np.select(
        [owners.private.gt(0), ~complete | owners.unanswered.gt(0)],
        ["private", "unknown"], default="no_private")
    owners["outcome"] = owners.A_LADEN.map(dict(enumerate(ACCESS, 1)))
    owners["hh"], owners["weight"] = owners.H_ID, owners.H_GEW
    audit = dict(households=len(households), unmatched=(~owners.H_ID.isin(frame.hh)).sum(),
                 incomplete=(~complete).sum(), anzladen_unclassified=cars.anzladen.eq(95).sum(),
                 parking=_response(frame, frame.A_STELL), access=_response(owners, owners.A_LADEN))
    columns = ["hh", "weight", "outcome", "housing"]
    return (frame.loc[frame.outcome.notna(), columns + list(PARK_KEYS)].copy(),
            owners.loc[owners.outcome.notna(), columns + list(ACCESS_KEYS)].copy(), audit)


def srv_samples(h):
    """Retain the survey's actual first pair and active, detailed plug-ins."""
    _validate(h, ["HHNR"], "GEWICHT_HH_ZENSUS")
    if (h.V_ANZ_PKW < 0).any() or not (h.E_ANZ_PKW_PRIV + h.E_ANZ_PKW_DIENST == h.V_ANZ_PKW).all():
        raise ValueError("Inconsistent SrV household vehicle totals")
    blocks = []
    for slot in (1, 2, 3):
        part = h.loc[h.V_ANZ_PKW >= slot]
        blocks.append(pd.DataFrame(dict(
            hh=part.HHNR, slot=slot, weight=part.GEWICHT_HH_ZENSUS, stratum=part.ST_CODE,
            holder=part[f"V_PKWART{slot}"].map({1: "private", 2: "company"}),
            drive=part[f"V_ANTRIEB{slot}"].map({6: "bev", 4: "phev"}),
            registration=part[f"V_ZUL{slot}"], park=part[f"V_STELLPL{slot}"],
            location=part[f"V_LADEORT{slot}"])))
    cars = pd.concat(blocks, ignore_index=True)
    _validate(cars, ["hh", "slot"], "weight")
    active = cars.loc[cars.registration.isin([1, 2])]
    first = active.loc[active.slot.eq(1), ["hh", "weight", "stratum", "park"]]
    second = active.loc[active.slot.eq(2), ["hh", "park"]]
    pairs = first.merge(second, on="hh", suffixes=("_a", "_b"), validate="1:1")
    pairs = pairs.loc[pairs.park_a.isin([1, 2, 3]) & pairs.park_b.isin([1, 2, 3])].copy()
    plugs = active.loc[active.drive.notna()].copy()
    # Very few "other" responses. Pool with public parking near work for disclosure.
    plugs["outcome"] = plugs.location.map({
        1: "home_station", 2: "public_near_home", 3: "employer", 4: "other_non_home",
        5: "retail", 6: "charging_park", 7: "other_non_home"})
    audit = dict(households=len(h), reported=h.V_ANZ_PKW.sum(), detailed=len(cars),
                 beyond_limit=h.V_ANZ_PKW.sum() - len(cars), truncated=h.V_ANZ_PKW.gt(3).sum(),
                 deregistered=cars.registration.eq(3).sum(), active=len(active),
                 pair_candidates=h.V_ANZ_PKW.ge(2).sum(), pairs=len(pairs), plugs=len(plugs),
                 structural=plugs.location.eq(-8).sum(), valid=plugs.outcome.notna().sum(),
                 excluded_rate=plugs.outcome.isna().mean() if len(plugs) else None)
    complete = h.loc[h.V_ANZ_PKW.le(3)].set_index("HHNR")
    for drives in (["bev"], ["bev", "phev"]):
        counts = cars.drive.isin(drives).groupby(cars.hh).sum()
        audit["_".join(drives) + "_mismatch"] = (
            counts.reindex(complete.index, fill_value=0) != complete.V_ANZ_PKW_EANTRIEB).sum()
    return pairs, plugs.loc[plugs.outcome.notna()].copy(), audit


def _cells(frame, keys, labels, regional):
    """Keep weights on the survey scale. Cluster before assessing household support."""
    data = frame[keys + ["hh", "weight"]].copy()
    data["sum_w2"] = data.weight ** 2
    data["n"] = 1
    for label in labels:
        data[label] = data.weight * frame.outcome.eq(label)
    grouped = data.groupby(keys + ["hh"], observed=True).sum()
    grouped["sum_hh_w2"] = grouped.weight ** 2
    groups = grouped.groupby(level=keys)
    cells = groups.sum().rename(columns={"weight": "sum_w"})
    cells["n_hh"] = groups.size()
    cells["n_eff"] = cells.sum_w ** 2 / cells.sum_w2
    cells["n_eff_hh"] = cells.sum_w ** 2 / cells.sum_hh_w2
    counts = grouped[list(labels)].gt(0).groupby(level=keys).sum()
    keep = (cells.n_hh >= MIN_EFFECTIVE_HH) & ~((counts > 0) & (counts < MIN_OUTCOME_HH)).any(axis=1)
    if regional:
        keep &= cells.n_eff_hh >= MIN_EFFECTIVE_HH
    else:
        keep &= cells.sum_w >= MIN_CELL_WEIGHT
    result = cells.loc[keep].copy()
    for label in labels:
        result[label + "_mass"] = result[label]
        result[label] /= result.sum_w
    return result, len(cells)


def _gain(frame, delta):
    """Bootstrap paired weighted Brier gains by independent source household."""
    pairs = frame[["hh", "weight"]].assign(gain=frame.weight * delta).dropna()
    if pairs.empty:
        return dict(keep=False, coverage=0.)
    w, gain = pairs.groupby("hh")[["weight", "gain"]].sum().to_numpy().T
    rng = np.random.default_rng(SEED)
    estimates = []
    for _ in range(500):
        idx = rng.integers(len(w), size=len(w))
        estimates.append(gain[idx].sum() / w[idx].sum())
    lo, hi = np.quantile(estimates, [.025, .975])
    eff = w.sum() ** 2 / (w ** 2).sum()
    return dict(n_hh=len(w), n_eff_hh=eff, coverage=w.sum() / frame.weight.sum(),
                gain=gain.sum() / w.sum(), lower=lo, upper=hi, keep=bool(lo > 0 and eff >= MIN_EFFECTIVE_HH))


def _losses(frame, folds, keys, labels, regional):
    loss = pd.Series(np.nan, index=frame.index)
    for fold in folds.unique():
        test = frame.loc[folds == fold]
        cells, _ = _cells(frame.loc[folds != fold], keys, labels, regional)
        if cells.empty:
            continue
        matched = test.join(cells[list(labels)], on=keys, how="inner")
        loss.loc[matched.index] = sum((matched[y] - matched.outcome.eq(y)) ** 2 for y in labels)
    return loss


def distributions(frame, keys, labels, audit, regional=False):
    """Compare each refinement with its supported parent on held-out households."""
    frame = frame.reset_index(drop=True).copy()
    frame["pool"] = "all"
    split = {hh: int(uniform(SEED, "holdout", hh) * 5) for hh in frame.hh.unique()}
    folds = {"holdout": frame.hh.map(split)}
    if regional:
        folds["transfer"] = frame.stratum
    results = []
    parent = {}
    for size in range(len(keys) + 1):
        plain = parent
        for housing in ([False] if regional else [False, True]):
            group = ["pool", *keys[:size]] + (["housing"] if housing else [])
            level = "_".join(group[1:]) or "pool"
            table, total = _cells(frame, group, labels, regional)
            record = audit[level] = dict(thin=total - len(table), cells=total,
                                         thin_rate=1 - len(table) / total if total else None)
            if table.empty:
                if size == 0 and not housing and not regional:
                    raise ValueError(f"No supported MiD base for {labels}")
                continue
            # Compare a housing split to the same conditioning cell without
            # housing. The next unstratified level must retain its own parent.
            baseline = plain if housing else parent
            losses = {}
            for name, split in folds.items():
                loss = _losses(frame, split, group, labels, regional)
                if baseline:
                    record[name] = _gain(frame, baseline[name] - loss)
                    loss = loss.fillna(baseline[name])
                losses[name] = loss
            if not housing:
                plain = losses
            if baseline and not all(record[name]["keep"] for name in folds):
                continue
            record["selected"] = True
            if not housing:
                parent = losses
            rows = table.reset_index().drop(columns="pool")
            rows["level"] = level
            for key in (*keys, "housing"):
                if key not in rows:
                    rows[key] = "all"
            results.append(rows)
    return pd.concat(results, ignore_index=True) if results else pd.DataFrame()


def _pair_table(pairs):
    w = pairs.weight.to_numpy()
    a, b = pairs.park_a.to_numpy() - 1, pairs.park_b.to_numpy() - 1
    mass = np.zeros((3, 3))
    np.add.at(mass, (a, b), w)
    joint = (mass + mass.T) / (2 * w.sum())
    marginal = joint.sum(axis=1)
    independent = np.outer(marginal, marginal)
    return joint, independent


def association(pairs):
    """Test symmetric first-pair dependence, weighting each household once."""
    if pairs.empty:
        return dict(selected=False, n_hh=0)
    w = pairs.weight.to_numpy()
    audit = dict(n_hh=len(w), sum_w=w.sum(), sum_w2=w @ w, n_eff_hh=w.sum() ** 2 / (w @ w))
    for i, j in ((1, 1), (1, 2), (2, 2)):
        matched = ((pairs.park_a == i) & (pairs.park_b == j)) | ((pairs.park_a == j) & (pairs.park_b == i))
        weights = w[matched]
        if not len(weights) or weights.sum() ** 2 / (weights @ weights) < MIN_EFFECTIVE_HH:
            return dict(audit, selected=False)
    for name, folds in (("transfer", pairs.stratum),
                        ("holdout", pairs.hh.map(lambda hh: int(uniform(SEED, "holdout", hh) * 5)))):
        delta = pd.Series(np.nan, index=pairs.index)
        for fold in folds.unique():
            test = pairs.loc[folds == fold]
            joint, base = _pair_table(pairs.loc[folds != fold])
            a, b = test.park_a.to_numpy() - 1, test.park_b.to_numpy() - 1
            delta.loc[test.index] = (base ** 2 - joint ** 2).sum() + 2 * (joint[a, b] - base[a, b])
        audit[name] = _gain(pairs, delta)
    joint, base = _pair_table(pairs)
    return dict(audit, selected=audit["transfer"]["keep"] and audit["holdout"]["keep"],
                joint=joint.tolist(), mass=(joint * w.sum()).tolist(),
                factors=(joint[:2, :2] / base[:2, :2]).tolist())


def _metadata(release, *paths):
    hashes = {}
    for path in paths:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        hashes[path.name] = digest.hexdigest()
        LOG.info("%s %s sha256=%s", release, path.resolve(), digest.hexdigest())
    return dict(release=release, sha256=hashes, seed=SEED, builder=Path(__file__).name)


def _json(data, **options):
    return json.dumps(data, default=lambda x: x.item(), allow_nan=False, **options)


def build(mid_path, srv_path, data_path):
    """Regenerate the two national tables and the separate regional extract."""
    auto = mid_path / "MiD2023_Autos.csv"
    hh = mid_path / "MiD2023_Haushalte.csv"
    srv = srv_path / "SrV2023_Haushalte.csv"
    mid = _metadata("MiD 2023 B1 v1.1 Germany", auto, hh)
    regional = _metadata("SrV 2023 Braunschweig + RGB SciUse v4", srv)
    cars, households, audit = mid_samples(
        pd.read_csv(auto, usecols=["H_ID", "A_ID", "A_GEW", "A_ANTRIEB", "A_HALTER",
                                   "A_STELL", "A_LADEN", "anzladen"]),
        pd.read_csv(hh, usecols=["H_ID", "H_GEW", "H_ANZAUTO", "A_LADEN", "RegioStaR7",
                                 "oek_status", "haustyp"]))
    LOG.info("MiD response %s", _json(audit))
    mid["audit"] = audit
    names = ["HHNR", "ST_CODE", "GEWICHT_HH_ZENSUS", "V_ANZ_PKW", "V_ANZ_PKW_EANTRIEB",
             "E_ANZ_PKW_PRIV", "E_ANZ_PKW_DIENST"]
    names += [f"{v}{s}" for v in ("V_PKWART", "V_ZUL", "V_ANTRIEB", "V_STELLPL", "V_LADEORT")
              for s in (1, 2, 3)]
    pairs, plugs, regional["audit"] = srv_samples(pd.read_csv(
        srv, usecols=names, encoding="cp1252", sep=";", decimal=","))
    regional["pairs"] = association(pairs)
    regional["support"] = {}
    for name, labels in (("use", HOME_USE), ("non_home", NON_HOME)):
        sample = plugs.loc[plugs.outcome.ne("home_station")].copy() if name == "non_home" else plugs.copy()
        if name == "use":
            sample.loc[sample.outcome.ne("home_station"), "outcome"] = "away"
        support = regional["support"][name] = {}
        regional[name] = distributions(sample, USE_KEYS, labels, support, regional=True).to_dict("records")
    LOG.info("SrV %s %s", _json(regional["audit"]), _json(regional["support"]))
    parking, access = {}, {}
    tables = [distributions(cars, PARK_KEYS, PARKING, parking),
              distributions(households, ACCESS_KEYS, ACCESS, access)]
    out = data_path / KBA_SUBDIR
    out.mkdir(parents=True, exist_ok=True)
    for filename, table, diagnostics, weight in zip(
            PARKING_FILES, tables, [parking, access], ["A_GEW", "H_GEW"]):
        LOG.info("%s %s", filename, _json(diagnostics))
        with (out / filename).open("w", encoding="utf-8", newline="") as stream:
            stream.write("# " + _json(dict(mid, support=diagnostics, weight=weight)) + "\n")
            table.to_csv(stream, index=False, lineterminator="\n")
    (out / PARKING_FILES[2]).write_text(_json(regional, indent=2) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mid-path", type=Path, default=DEFAULT_MID, help="MiD B1 CSV directory")
    parser.add_argument("--srv-path", type=Path, default=DATA / "braunschweig/srv/srv2023_raw")
    parser.add_argument("--data-path", type=Path, default=DATA)
    args = parser.parse_args()
    build(args.mid_path, args.srv_path, args.data_path)
