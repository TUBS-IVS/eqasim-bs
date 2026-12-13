"""Build the MiD 2023 holder distribution and SrV 2023 regional contrasts (ADR-0237)."""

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
from braunschweig.synthesis.vehicles.holder import HOLDERS, LEVELS, MIN_EFFECTIVE_HH, holder_digest
from braunschweig.synthesis.vehicles.residential_parking import DISTRICT_FILE, read_district_car_controls
from scripts.build_mid_age_by_segment_status import SEG_KBA_MAP
from scripts.build_mid_antrieb_by_status import ANTRIEB_MAP, OEK_STATUS_MAP

DEFAULT_MID = REPO.parent / "popsimprep/inputs/MiD2023/MiD2023_B1_Datensatzpaket/CSV"
DATA = REPO / "eqasim-data/data"
MIN_OUTCOME_HH = 5  # Additional publication guard, not a licence threshold.
SEED = 1234
LOG = logging.getLogger("build_mid_holder")
SRV_DRIVE = {1: "petrol", 2: "diesel", 3: "gas", 4: "phev", 5: "hybrid", 6: "bev", 7: "other"}


def _validate(frame, keys, weight):
    if frame[keys].isna().any().any() or frame.duplicated(keys).any():
        raise ValueError(f"Missing or duplicate survey keys {keys}")
    if not (np.isfinite(frame[weight]) & (frame[weight] > 0)).all():
        raise ValueError(f"Invalid survey weight {weight}")


def mid_cars(cars, households):
    """Keep holder responses independently of unrelated survey modules."""
    _validate(cars, ["H_ID", "A_ID"], "A_GEW")
    _validate(households, ["H_ID"], "H_GEW")
    if not cars.H_ID.isin(households.H_ID).all():
        raise ValueError("MiD car without a household")
    if not cars.A_HALTER.isin([1, 2, 3, 9, 101, 202]).all():
        raise ValueError("Unexpected MiD A_HALTER code")
    known = cars.A_HALTER.isin([1, 2, 3])
    owners = households.H_ANZAUTO.isin([1, 2, 3])
    frame = pd.DataFrame({
        "hh": cars.H_ID, "weight": cars.A_GEW,
        "holder": cars.A_HALTER.map(dict(enumerate(HOLDERS, 1))),
        "powertrain": cars.A_ANTRIEB.map(ANTRIEB_MAP),
        "segment": cars.seg_kba.where(cars.seg_kba.between(1, 12)).map(SEG_KBA_MAP),
        "economic_status": cars.oek_status.map(OEK_STATUS_MAP),
        "raumtyp": cars.RegioStaR7.where(cars.RegioStaR7.between(71, 77)),
    })
    audit = dict(cars=len(cars), households=cars.H_ID.nunique(), owners=owners.sum(),
                 unmatched_households=(owners & ~households.H_ID.isin(cars.H_ID)).sum(),
                 item_missing=(cars.A_HALTER == 9).sum(), structural=cars.A_HALTER.isin([101, 202]).sum(),
                 retained=known.sum(), excluded_rate=1 - known.mean())
    for col in LEVELS["area"]:
        audit[f"unknown_{col}"] = frame.loc[known, col].isna().sum()
        if col != "segment":
            group = frame[col].fillna("unknown")
            audit[f"response_by_{col}"] = known.groupby(group).mean().round(5).to_dict()
    return frame.loc[known].copy(), audit


def srv_cars(h):
    """Unpivot the first three detailed cars. Keep reported totals separately."""
    _validate(h, ["HHNR"], "GEWICHT_HH_ZENSUS")
    if (h.V_ANZ_PKW < 0).any() or not (h.E_ANZ_PKW_DIENST + h.E_ANZ_PKW_PRIV == h.V_ANZ_PKW).all():
        raise ValueError("SrV household vehicle totals disagree")
    blocks = []
    for slot in (1, 2, 3):
        part = h.loc[h.V_ANZ_PKW >= slot]
        blocks.append(pd.DataFrame({
            "hh": part.HHNR, "weight": part.GEWICHT_HH_ZENSUS, "slot": slot,
            "area": part.REGIOSTAR7, "stratum": part.ST_CODE,
            "powertrain": part[f"V_ANTRIEB{slot}"].map(SRV_DRIVE),
            "holder": part[f"V_PKWART{slot}"].map({1: "private", 2: "company"}),
            "registration": part[f"V_ZUL{slot}"],
        }))
    cars = pd.concat(blocks, ignore_index=True)
    _validate(cars, ["hh", "slot"], "weight")
    cars["elsewhere"] = cars.registration == 2
    active = cars.registration.isin([1, 2]) & cars.holder.notna()
    audit = dict(households=len(h), reported=h.V_ANZ_PKW.sum(), detailed=len(cars),
                 beyond_limit=h.V_ANZ_PKW.sum() - len(cars), truncated_households=(h.V_ANZ_PKW > 3).sum(),
                 deregistered=(cars.registration == 3).sum(), unknown_holder=cars.holder.isna().sum(),
                 unknown_registration=(~cars.registration.isin([1, 2, 3])).sum(),
                 retained=active.sum(), excluded_rate=1 - active.mean(),
                 unknown_powertrain=cars.loc[active, "powertrain"].isna().sum())
    complete = h.loc[h.V_ANZ_PKW <= 3].set_index("HHNR")
    for drives in (["bev"], ["bev", "phev"]):
        count = cars.powertrain.isin(drives).groupby(cars.hh).sum()
        audit["_".join(drives) + "_mismatch"] = (
            count.reindex(complete.index, fill_value=0) != complete.V_ANZ_PKW_EANTRIEB).sum()
    return cars.loc[active].copy(), audit


def district_company_comparison(active, households, districts) -> pd.DataFrame:
    """Compare residence-district shares using the private-plus-company vehicle base."""
    report = districts.set_index("kreis_ags5", verify_integrity=True)
    holder_pct = report[["private_holder_pct", "company_holder_pct"]]
    comparable_pct = holder_pct.sum(axis=1)
    if (not np.isfinite(holder_pct.to_numpy()).all() or holder_pct.lt(0).any().any()
            or holder_pct.gt(100).any().any() or comparable_pct.le(0).any()):
        raise ValueError("Invalid MiD district holder percentages")

    kreis = households.set_index("HHNR", verify_integrity=True).AGS.astype("string").str.zfill(8)
    kreis = kreis.str.slice(stop=5).rename("kreis_ags5")
    cars = active.join(kreis, on="hh", validate="many_to_one")
    cars = cars.loc[cars.kreis_ags5.isin(report.index)]
    cars = cars.assign(company_weight=cars.weight.where(cars.holder.eq("company"), 0))
    by_hh = cars.groupby(["kreis_ags5", "hh"]).weight.sum()
    stats = cars.groupby("kreis_ags5").agg(
        srv_raw_n=("weight", "size"), srv_weighted_n=("weight", "sum"),
        srv_company_weight=("company_weight", "sum"),
    )
    stats["srv_households"] = by_hh.groupby(level="kreis_ags5").size()
    stats["effective_households"] = (
        stats.srv_weighted_n.pow(2) / by_hh.pow(2).groupby(level="kreis_ags5").sum()
    )
    stats["srv_share"] = stats.pop("srv_company_weight") / stats.srv_weighted_n

    # Published MiD counts describe all holders. Only the percentages can be rebased.
    report = report[["raw_n", "weighted_n"]].add_prefix("mid_")
    report["mid_share"] = holder_pct.company_holder_pct / comparable_pct
    report = report.join(stats)
    report["srv_minus_mid_pp"] = 100 * (report.srv_share - report.mid_share)
    return report


def _stats(frame, keys, outcomes, regional):
    """Cluster vehicle weights before calculating household effective support."""
    columns = list(outcomes)
    data = frame[keys + ["hh", "weight"]].copy()
    data["sum_w2"] = data.weight ** 2
    for name, mask in outcomes.items():
        data[name] = data.weight * mask
    grouped = data.groupby(keys, observed=True)
    stats = grouped.weight.agg(n="size", sum_w="sum")
    stats["sum_w2"] = grouped.sum_w2.sum()
    stats["n_eff"] = stats.sum_w ** 2 / stats.sum_w2
    by_hh = data.groupby(keys + ["hh"], observed=True)[["weight", *columns]].sum()
    cluster = by_hh.groupby(level=keys)
    stats["n_hh"] = cluster.size()
    stats["sum_hh_w2"] = by_hh.weight.pow(2).groupby(level=keys).sum()
    stats["n_eff_hh"] = stats.sum_w ** 2 / stats.sum_hh_w2
    supported = stats.n_eff_hh.ge(MIN_EFFECTIVE_HH) if regional else stats.sum_w.ge(MIN_CELL_WEIGHT)
    supported &= stats.n_hh >= MIN_EFFECTIVE_HH
    for name in columns:
        supported &= by_hh[name].gt(0).groupby(level=keys).sum() >= MIN_OUTCOME_HH
        stats[name + "_mass"] = cluster[name].sum()
        stats[name] = stats[name + "_mass"] / stats.sum_w
    if "elsewhere" in columns:
        p = cluster.elsewhere.transform("sum") / cluster.weight.transform("sum")
        residual = by_hh.elsewhere - p * by_hh.weight
        stats["se"] = residual.pow(2).groupby(level=keys).sum().pow(.5) / stats.sum_w
    stats = stats.reset_index()
    stats.attrs["thin"] = int((~supported).sum())
    stats.attrs["cells"] = len(stats)
    return stats.loc[supported.to_numpy()].copy()


def _distribution(frame, keys, labels, regional=False):
    return _stats(frame, keys, {y: frame.holder == y for y in labels}, regional)


def _gain(train, test, parent, child, labels, regional):
    """Paired Brier loss difference on common supported households."""
    paired = test.copy()
    for prefix, keys in (("base", parent), ("child", child)):
        stats = _distribution(train, keys, labels, regional)
        probs = stats.set_index(keys)[list(labels)].add_prefix(prefix)
        paired = paired.join(probs, on=keys, how="inner")
    if paired.empty:
        return paired[["hh", "weight"]].assign(delta=0.)
    loss = {}
    for prefix in ("base", "child"):
        loss[prefix] = sum((paired[prefix + y] - (paired.holder == y).astype(float)) ** 2 for y in labels)
    return paired[["hh", "weight"]].assign(delta=(loss["child"] - loss["base"]) * paired.weight)


def _compare(frame, parent, child, labels, regional=False, transfer=False):
    if transfer:
        parts = [_gain(frame[frame.stratum != s], frame[frame.stratum == s],
                       parent, child, labels, regional) for s in frame.stratum.unique()]
        pairs = pd.concat(parts)
        total = frame.weight.sum()
    else:
        train = frame[~frame.holdout]
        test = frame[frame.holdout]
        pairs = _gain(train, test, parent, child, labels, regional)
        total = test.weight.sum()
    hh = pairs.groupby("hh")[["weight", "delta"]].sum()
    if hh.empty:
        return dict(retain=False, n_hh=0, coverage=0.)
    w, delta = hh.weight.to_numpy(), hh.delta.to_numpy()
    rng = np.random.default_rng(SEED)
    estimates = []
    for _ in range(500):
        sample = rng.integers(len(hh), size=len(hh))
        estimates.append(delta[sample].sum() / w[sample].sum())
    lower, upper = np.quantile(estimates, [.025, .975])
    eff = w.sum() ** 2 / (w ** 2).sum()
    return dict(n_hh=len(hh), n_eff_hh=eff, coverage=w.sum() / total,
                brier_delta=delta.sum() / w.sum(), lower=lower, upper=upper,
                retain=bool(upper < 0 and eff >= MIN_EFFECTIVE_HH))


def _split(frame):
    # Assign households once before fitting. Cloned rows keep their source split.
    ids = frame.hh.drop_duplicates()
    test = ids.map(lambda i: int.from_bytes(holder_digest(SEED, "holdout", i)[:8], "big") % 5 == 0)
    frame["holdout"] = frame.hh.isin(ids[test])


def _national(frame, audit):
    frame["scope"] = "all"
    _split(frame)
    rows = []
    parent = ["scope"]
    audit["levels"] = {}
    for level, keys in LEVELS.items():
        keys = keys or parent
        result = {} if level == "national" else _compare(frame, parent, keys, HOLDERS)
        stats = _distribution(frame, keys, HOLDERS)
        result.update(cells=stats.attrs["cells"], thin=stats.attrs["thin"],
                      thin_rate=stats.attrs["thin"] / max(1, stats.attrs["cells"]))
        audit["levels"][level] = result
        if not result.get("retain", True):
            continue
        if stats.empty:
            raise ValueError("Missing supported MiD national holder distribution")
        rows.append(stats.assign(level=level))
        parent = keys
    table = pd.concat(rows, ignore_index=True).drop(columns="scope")
    for key in LEVELS["area"]:
        if key not in table:
            table[key] = "all"
        elif key == "raumtyp":
            table[key] = table[key].astype("Int64").astype("string")
        table[key] = table[key].fillna("all")
    return table


def regional_targets(cars, levels):
    """Compile disjoint residual targets across comparable, observed geography."""
    remaining = cars.copy()
    targets = []
    for level in [*levels, "pooled"]:
        keys = ["powertrain"] if level == "pooled" else ["powertrain", level]
        stats = _distribution(remaining, keys, HOLDERS[:2], regional=True)
        LOG.info("SrV residual %s thin %d/%d", level, stats.attrs["thin"], stats.attrs["cells"])
        for row in stats.to_dict("records"):
            targets.append(dict(level=level, share=row["company"], **row))
        remaining = remaining.merge(stats[keys].assign(used=True), on=keys, how="left")
        remaining = remaining[remaining.used.isna()].drop(columns="used")
    LOG.info("SrV unsupported residual or unknown drive %d/%d (%.2f%%), neutral increment",
             len(remaining), len(cars), 100 * len(remaining) / len(cars))
    return targets


def _regional(cars, audit):
    _split(cars)
    parent = ["powertrain"]
    levels = []
    for level in ("area", "stratum"):
        child = ["powertrain", level]
        result = _compare(cars, parent, child, HOLDERS[:2], regional=True)
        audit[level] = result
        if level == "area":
            audit["transfer"] = _compare(cars, parent, child, HOLDERS[:2], regional=True, transfer=True)
        if result["retain"]:
            levels.insert(0, level)
            parent = child
    return regional_targets(cars, levels)


def _registration(cars, audit):
    records = []
    data = cars.assign(group=cars.holder, holder=np.where(cars.elsewhere, "away", "home"))
    audit["registration_area"] = _compare(data, ["group"], ["group", "area"],
                                          ["away", "home"], regional=True)
    keys = [["holder"]]
    if audit["registration_area"]["retain"]:
        keys.append(["holder", "area"])
    for group in keys:
        stats = _stats(cars, group, {"elsewhere": cars.elsewhere, "home": ~cars.elsewhere}, True)
        if len(group) == 1:
            if len(stats) != 2:
                raise ValueError("Missing SrV registration support for private or company cars")
            stats["area"] = "all"
        records.extend(stats.rename(columns={"elsewhere": "share"}).to_dict("records"))
    return records


def _household_counts(cars, households, id_col, count_col, weight_col):
    """Use one household weight for the distribution of company car counts."""
    counts = cars.assign(company=cars.holder.eq("company")).groupby("hh").company.agg(["size", "sum"])
    counts = counts.join(households.set_index(id_col)[[count_col, weight_col]])
    complete = counts.loc[(counts["size"] == counts[count_col]) & counts["size"].between(1, 3)].copy()
    complete["fleet"] = np.where(complete["size"] == 1, "one", "multi")
    complete["company"] = complete["sum"].clip(upper=2)
    result = {}
    for fleet, part in complete.groupby("fleet"):
        weights = part[weight_col]
        mass = weights.groupby(part.company).sum()
        if part.company.value_counts().min() < MIN_OUTCOME_HH:
            raise ValueError(f"Insufficient household support for {fleet} company counts")
        result[fleet] = dict(n=len(part), sum_w=weights.sum(), sum_w2=weights.pow(2).sum(),
                             n_eff=weights.sum() ** 2 / weights.pow(2).sum(),
                             share=(mass / weights.sum()).to_dict(), mass=mass.to_dict())
    return result


def _source(path, release):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    LOG.info("%s %s sha256=%s", release, path.resolve(), digest.hexdigest())
    return digest.hexdigest()


def _json(data, **options):
    return json.dumps(data, default=lambda x: x.item(), allow_nan=False, **options)


def build(mid_path, srv_path, data_path):
    """Write supported aggregates only. Source paths and source IDs stay local."""
    out = data_path / KBA_SUBDIR
    districts = read_district_car_controls(out / DISTRICT_FILE)
    auto = mid_path / "MiD2023_Autos.csv"
    hh = mid_path / "MiD2023_Haushalte.csv"
    srv = srv_path / "SrV2023_Haushalte.csv"
    release = "MiD 2023 B1 v1.1"
    mid_meta = dict(release=release, seed=SEED, sha256={p.name: _source(p, release) for p in (auto, hh)})
    households = pd.read_csv(hh, usecols=["H_ID", "H_ANZAUTO", "H_GEW"])
    cars, audit = mid_cars(pd.read_csv(auto, usecols=[
        "H_ID", "A_ID", "A_HALTER", "A_GEW", "A_ANTRIEB", "seg_kba", "oek_status", "RegioStaR7",
    ]), households)
    table = _national(cars, audit)
    mid_meta["audit"] = audit
    mid_meta["company_counts"] = _household_counts(cars, households, "H_ID", "H_ANZAUTO", "H_GEW")
    LOG.info("MiD %s", _json(audit))

    release = "SrV 2023 Braunschweig + RGB SciUse v4"
    regional = dict(release=release, seed=SEED, sha256={srv.name: _source(srv, release)})
    names = ["HHNR", "AGS", "ST_CODE", "REGIOSTAR7", "GEWICHT_HH_ZENSUS", "V_ANZ_PKW",
             "V_ANZ_PKW_EANTRIEB", "E_ANZ_PKW_DIENST", "E_ANZ_PKW_PRIV"]
    names += [f"{v}{s}" for v in ("V_PKWART", "V_ZUL", "V_ANTRIEB") for s in (1, 2, 3)]
    h = pd.read_csv(srv, usecols=names, encoding="cp1252", sep=";", decimal=",", dtype={"AGS": str})
    h["ags"] = h.AGS.str.zfill(8)
    coverage = h[["ags", "ST_CODE", "REGIOSTAR7"]].drop_duplicates().set_index("ags").sort_index()
    reference = pd.read_csv(data_path / "braunschweig/srv/srv2023_covered_municipalities.csv",
                            comment="#", dtype={"ags": str})
    if (coverage.index.has_duplicates or set(coverage.index) != set(reference.ags)
            or not coverage.REGIOSTAR7.between(71, 77).all() or coverage.ST_CODE.isna().any()):
        raise ValueError("Inconsistent SrV AGS coverage, stratum or RegioStaR7")
    regional["coverage"] = coverage.rename(columns={"ST_CODE": "stratum", "REGIOSTAR7": "area"}).to_dict("index")
    active, audit = srv_cars(h)
    comparison = district_company_comparison(active, h, districts)
    LOG.info(
        "Offline company share by residence district (MiD A6 bases include all holders)\n%s",
        comparison.to_string(
            na_rep="unavailable",
            formatters={"mid_share": "{:.2%}".format, "srv_share": "{:.2%}".format},
            float_format="{:.2f}".format,
        ),
    )
    regional["targets"] = _regional(active, audit)
    regional["registration"] = _registration(active, audit)
    regional["company_counts"] = _household_counts(active, h, "HHNR", "V_ANZ_PKW", "GEWICHT_HH_ZENSUS")
    regional["audit"] = audit
    LOG.info("SrV %s", _json(audit))
    out.mkdir(parents=True, exist_ok=True)
    metadata = _json(mid_meta)
    regional_json = _json(regional, indent=2)
    with (out / "mid2023_holder.csv").open("w", encoding="utf-8", newline="") as stream:
        stream.write("# " + metadata + "\n")
        table.to_csv(stream, index=False, lineterminator="\n")
    (out / "srv2023_holder.json").write_text(regional_json + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mid-path", type=Path, default=DEFAULT_MID, help="MiD B1 CSV directory")
    parser.add_argument("--srv-path", type=Path, default=DATA / "braunschweig/srv/srv2023_raw")
    parser.add_argument("--data-path", type=Path, default=DATA)
    args = parser.parse_args()
    build(args.mid_path, args.srv_path, args.data_path)
