"""Compare external-destination Gemeinden of two primary-location outputs with the BA 2025 table.

Pre-registered comparison of run manifest
``docs/runs/i419-verbindungen-external-destinations-100pct-2026-12-18.yml``: OFF arm = production
assignment, ON arm = ``braunschweig.verbindungen.external_workplaces_by_home`` true. Written before
the ON arm existed. Prints and writes aggregates only (no per-person or per-pair rows), so the output
file may leave the run server.

Run with the eqasim env on the server:

    python compare.py --off OFF.p --on ON.p --homes HOMES.p --persons PERSONS.p \
        --ba statistik_pendler_20261218152443.csv --out summary.json [--info info.json]

``OFF.p`` and ``ON.p`` are pickled ``(work, education)`` tuples of
``braunschweig.locations.synthesis.replacement_education_gravity``; ``HOMES.p`` the pickled home
locations (``household_id``, ``commune_id``); ``PERSONS.p`` a pickled frame with ``person_id`` and
``household_id``. ``--info`` is the stage info ``external_workplaces_by_home`` of the ON arm as JSON.
"""

import argparse
import json
import pickle

import numpy as np
import pandas as pd

ZGB = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")
MIN_PAIR = 50          # pre-registered: pairs with a BA total below this are dropped
DRAWS = 200            # pre-registered: parametric redraws
SEED = 20261218
OTHER = "OTHER"        # the "Übrige Gemeinden (Kreis)" bucket


def load(path):
    with open(path, "rb") as handle:
        return pickle.load(handle)


def ags8(value):
    """Normalise a commune id to an 8-digit AGS.

    External workplaces carry ``EXT`` + AGS8. Home communes carry the 12-digit ARS
    (Land 2, Bezirk 1, Kreis 2, Gemeindeverband 4, Gemeinde 3), whose AGS is the first five plus
    the last three digits; the first eight digits would name the Gemeindeverband instead.
    """
    text = str(value)
    if text.startswith("EXT"):
        text = text[3:]
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) == 12:
        return digits[:5] + digits[9:]
    if len(digits) != 8:
        raise ValueError(f"Commune id is neither an 8-digit AGS nor a 12-digit ARS: {value!r}")
    return digits


def read_ba(path):
    """Long table (origin, kreis, category, flow) of named Gemeinden and per-Kreis 'other' rows."""
    rows = pd.read_csv(path, sep=";", skiprows=11, dtype=str, encoding="utf-8-sig")
    rows.columns = ["home_name", "home", "work_name", "work", "total", "men", "women", "german",
                    "foreign", "apprentices"]
    rows = rows.dropna(subset=["home", "work", "total"])
    rows = rows.loc[rows.work.str.len().eq(8) & rows.home.str.fullmatch(r"\d{8}")].copy()
    rows["flow"] = pd.to_numeric(rows.total.str.replace(".", "", regex=False), errors="coerce")
    unreadable = int(rows.flow.isna().sum())
    rows["flow"] = rows.flow.fillna(0.0)
    rows["kreis"] = rows.work.str[:5]
    rows["category"] = np.where(rows.work.str.endswith("xxx"), OTHER, rows.work)
    rows = rows.loc[~rows.kreis.isin(ZGB)]
    table = rows.groupby(["home", "kreis", "category"], as_index=False).flow.sum()
    return table, unreadable


def model_counts(work, persons, homes, reference):
    """Model workers per (origin, kreis, category); Gemeinden the BA does not name go to OTHER."""
    external = work.loc[work.commune_id.astype(str).str.startswith("EXT"), ["person_id", "commune_id"]]
    household = persons.set_index("person_id").household_id
    home = homes.set_index("household_id").commune_id.map(ags8)
    frame = pd.DataFrame({"home": external.person_id.map(household).map(home).to_numpy(),
                          "work": external.commune_id.map(ags8).to_numpy()})
    if frame.home.isna().any():
        raise ValueError("External worker without a home Gemeinde")
    frame["kreis"] = frame.work.str[:5]
    named = set(zip(reference.home, reference.category))
    frame["category"] = [w if (h, w) in named else OTHER for h, w in zip(frame.home, frame.work)]
    return frame.groupby(["home", "kreis", "category"]).size().rename("n").reset_index(), frame


def pairs_table(reference, counts):
    """Align both on (origin, kreis, category) for pairs with BA total >= MIN_PAIR."""
    totals = reference.groupby(["home", "kreis"]).flow.sum().rename("pair_ref")
    keep = totals[totals >= MIN_PAIR].index
    ref = reference.set_index(["home", "kreis"]).loc[lambda d: d.index.isin(keep)].reset_index()
    merged = ref.merge(counts, on=["home", "kreis", "category"], how="outer").fillna({"flow": 0, "n": 0})
    merged = merged.loc[pd.MultiIndex.from_frame(merged[["home", "kreis"]]).isin(keep)]
    merged["pair_ref"] = merged.set_index(["home", "kreis"]).index.map(totals)
    merged["pair_n"] = merged.groupby(["home", "kreis"]).n.transform("sum")
    return merged.loc[merged.pair_n.gt(0)].reset_index(drop=True)


def wape(table, n_column):
    share = table[n_column] / table.groupby(["home", "kreis"])[n_column].transform("sum")
    return float((share * table.pair_ref - table.flow).abs().sum() / table.flow.sum())


def redraw(table, probabilities, rng):
    """Multinomial redraw of each pair's model size from the given shares."""
    drawn = np.zeros(len(table))
    for _, index in table.groupby(["home", "kreis"]).indices.items():
        p = probabilities[index]
        drawn[index] = rng.multinomial(int(table.pair_n.iloc[index[0]]), p / p.sum())
    return drawn


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("off", "on", "homes", "persons", "ba", "out"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--info")
    args = parser.parse_args()

    work_off, edu_off = load(args.off)
    work_on, edu_on = load(args.on)
    homes, persons = load(args.homes), load(args.persons)
    result = {"pre_registered": {"min_pair": MIN_PAIR, "draws": DRAWS, "seed": SEED}}

    # GUARD 4: everything except external workplaces identical (OFF arm validity).
    off = work_off.set_index("person_id").sort_index()
    on = work_on.set_index("person_id").sort_index()
    if not off.index.equals(on.index):
        raise ValueError("Worker sets differ between the arms")
    ext_off = off.commune_id.astype(str).str.startswith("EXT")
    ext_on = on.commune_id.astype(str).str.startswith("EXT")
    same = (off.location_id.astype(str).eq(on.location_id.astype(str))
            & off.geometry.geom_equals(on.geometry))
    edu_a = edu_off.set_index("person_id").sort_index()
    edu_b = edu_on.set_index("person_id").sort_index()
    edu_same = (edu_a.index.equals(edu_b.index)
                and bool(edu_a.location_id.astype(str).eq(edu_b.location_id.astype(str)).all())
                and bool(edu_a.geometry.geom_equals(edu_b.geometry).all()))
    result["guard4"] = {"non_external_workers": int((~ext_off).sum()),
                        "non_external_identical": int(same[~ext_off].sum()),
                        "education_identical": edu_same,
                        "external_flag_identical": bool(ext_off.equals(ext_on))}
    # GUARD 1: destination Kreis of every external worker identical.
    kreis_same = off.commune_id[ext_off].astype(str).str[3:8].eq(on.commune_id[ext_off].astype(str).str[3:8])
    result["guard1"] = {"external_workers": int(ext_off.sum()), "kreis_identical": int(kreis_same.sum()),
                        "gemeinde_changed": int((~same[ext_off]).sum())}

    reference, unreadable = read_ba(args.ba)
    result["reference"] = {"rows": int(len(reference)), "unreadable_values": unreadable,
                           "flow_outside_zgb": float(reference.flow.sum())}
    counts_off, frame_off = model_counts(work_off, persons, homes, reference)
    counts_on, _ = model_counts(work_on, persons, homes, reference)
    named_keys = set(reference.loc[reference.category.ne(OTHER), "category"])
    result["key_match"] = {
        "model_destinations": int(frame_off.work.nunique()),
        "model_destinations_never_named_by_ba": int((~frame_off.work.drop_duplicates().isin(named_keys)).sum()),
        "model_homes": int(frame_off.home.nunique()),
        "model_homes_missing_in_ba": int((~frame_off.home.drop_duplicates().isin(set(reference.home))).sum())}

    table = pairs_table(reference, counts_off.rename(columns={"n": "n_off"}).merge(
        counts_on.rename(columns={"n": "n_on"}), on=["home", "kreis", "category"], how="outer").fillna(0)
        .assign(n=lambda d: d.n_off)[["home", "kreis", "category", "n_off", "n_on", "n"]])
    table = table.fillna({"n_off": 0, "n_on": 0})
    if not np.allclose(table.groupby(["home", "kreis"]).n_off.sum(), table.groupby(["home", "kreis"]).n_on.sum()):
        raise ValueError("Pair sizes differ between the arms although the Kreis is fixed")
    w_off, w_on = wape(table, "n_off"), wape(table, "n_on")
    rng = np.random.default_rng(SEED)
    share_off = table.n_off.to_numpy(float)
    share_on = table.n_on.to_numpy(float)
    share_ref = table.flow.to_numpy(float)
    deltas, floors = [], []
    for _ in range(DRAWS):
        table["a"], table["b"], table["c"] = (redraw(table, share_off, rng), redraw(table, share_on, rng),
                                              redraw(table, share_ref, rng))
        deltas.append(wape(table, "a") - wape(table, "b"))
        floors.append(wape(table, "c"))
    per_kreis = {}
    for kreis in ZGB:
        part = table.loc[table.home.str[:5].eq(kreis)]
        if part.flow.sum() > 0:
            per_kreis[kreis] = {"pairs": int(part.groupby(["home", "kreis"]).ngroups),
                                "reference": float(part.flow.sum()),
                                "wape_off": wape(part, "n_off"), "wape_on": wape(part, "n_on")}
    delta = w_off - w_on
    sd = float(np.std(deltas, ddof=1))
    improved = sum(v["wape_off"] > v["wape_on"] for v in per_kreis.values())
    result["primary"] = {
        "pairs": int(table.groupby(["home", "kreis"]).ngroups),
        "reference_in_pairs": float(table.flow.sum()), "model_in_pairs": float(table.n_off.sum()),
        "model_external_total": int(ext_off.sum()),
        "wape_off": w_off, "wape_on": w_on, "delta_pp": 100 * delta, "delta_sd_pp": 100 * sd,
        "floor_mean": float(np.mean(floors)), "floor_p95": float(np.quantile(floors, 0.95)),
        "kreise_improved": improved, "per_home_kreis": per_kreis}
    checks = {"delta_ge_2pp": 100 * delta >= 2.0, "delta_ge_2sd": delta >= 2 * sd, "kreise_ge_6": improved >= 6,
              "guard1": result["guard1"]["kreis_identical"] == result["guard1"]["external_workers"],
              "guard4": (result["guard4"]["non_external_identical"] == result["guard4"]["non_external_workers"]
                         and edu_same and result["guard4"]["external_flag_identical"])}
    if args.info:
        with open(args.info) as handle:
            info = json.load(handle)
        result["info"] = info
        checks["guard2_fallback"] = info["fallback_share"] <= 0.50
        checks["guard2_home_cell"] = info["missing_home_cell"] / max(info["external"], 1) <= 0.01
        checks["guard3_far"] = abs(info["over_200"] - info["under_200"]) <= 0.01 * info["external"]
    result["checks"] = checks
    result["fits"] = all(checks.values()) and "guard3_far" in checks
    with open(args.out, "w") as handle:
        json.dump(result, handle, indent=2, default=float)
    print(json.dumps(result, indent=2, default=float))


if __name__ == "__main__":
    main()
