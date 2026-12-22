"""Turn the variant result files into the committed comparison tables (aggregates only).

    python summarise.py <results directory> <output directory>

The results directory holds one sub-directory per job file with the JSON files that
``variant.py`` wrote. Shares are fractions of the district's households. The reference
distribution is the SrV band share of the district, spread inside each band like the
H_GEW-weighted MiD households of the district's RegioStaR 7 types (an assumption, see the
run manifest).
"""
import csv
import json
import sys
from pathlib import Path

import numpy as np

results, out = Path(sys.argv[1]), Path(sys.argv[2])
out.mkdir(parents=True, exist_ok=True)
BAND = np.array([0, 0, 0, 1, 1, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4])
BAND_NAMES = ["lt_1500", "1500_2600", "2600_3600", "3600_5600", "ge_5600"]

# variant name in the tables -> (sub-directory, file stem or stem prefix, description)
BRAUNSCHWEIG = {
    "forced_mean": ("pub_bs", "V0", "pushed code: exact district mean, exact SrV bands"),
    "a_top_band_soft_4": ("pub_bs", "A1_s4", "exact mean, SrV band from EUR 5600 soft (weight 4)"),
    "a_top_band_soft_1": ("pub_bs", "A1_s1", "exact mean, SrV band from EUR 5600 soft (weight 1)"),
    "b_fine_weight_16": ("pub_bs", "B16", "exact mean, MiD fine reference weight 16"),
    "b_fine_weight_64": ("pub_bs", "B64", "exact mean, MiD fine reference weight 64"),
    "b_fine_weight_256": ("pub_bs", "B256", "exact mean, MiD fine reference weight 256"),
    "open_class_in_reference": ("pub_bs", "D_unpin", "exact mean, open class not pinned and part of the fine reference"),
    "all_bands_soft_4_forced_mean": ("pub_bs", "S4_hardmean", "exact mean, SrV bands above EUR 1500 soft (weight 4)"),
    "mean_75_percent": ("pub_bs", "a075", "exact mean at 75 % of the way from the input mean to the target"),
    "mean_50_percent": ("pub_bs", "a050", "exact mean at 50 % of the way"),
    "mean_25_percent": ("pub_bs", "a025", "exact mean at 25 % of the way"),
    "mean_kept_at_input": ("pub_bs", "a000", "exact mean at the input mean"),
    "no_mean_exact_srv": ("pub_bs", "M0_free", "no mean constraint, exact SrV bands"),
    "no_mean_soft_srv_16": ("pub_bs", "S16_free", "no mean constraint, SrV bands above EUR 1500 soft (weight 16)"),
    "no_mean_soft_srv_4": ("pub_bs", "S4_free", "no mean constraint, SrV bands above EUR 1500 soft (weight 4)"),
}
DISTRICTS = {
    "forced_mean": ("published", "V0_all", "pushed code: exact district mean, exact SrV bands"),
    "no_mean_exact_srv": ("pub_all", "M0_free_", "no mean constraint, exact SrV bands"),
    "no_mean_soft_srv_16": ("pub_all", "S16_free_", "no mean constraint, SrV bands soft (weight 16)"),
    "no_mean_soft_srv_4": ("pub_all", "S4_free_", "no mean constraint, SrV bands soft (weight 4)"),
    "soft_16_cap_always_pinned": ("pub_pins", "P16_", "as soft 16, size-based cap in every district, pinned class counts kept"),
    "soft_16_cap_always_unpinned": ("pub_pins", "N16_", "as soft 16, size-based cap in every district, no pinned class counts"),
}
COLUMNS = [
    "variant", "description", "district", "households", "placement_target_mean_eur", "mean_eur",
    "srv_x_mid_reference_mean_eur", *[f"share_{b}" for b in BAND_NAMES], *[f"srv_share_{b}" for b in BAND_NAMES],
    "srv_mean_abs_deviation_pp", "misplaced_within_bands_share", "share_under_500", "share_3600_4000",
    "share_5600_6000", "share_ge_7000", "share_5600_6000_in_5600_7000", "share_ge_7000_in_ge_5600",
    "distinct_donors", "effective_donors", "max_copies", "donor_multiset_change_share", "error",
]


def load(folder, stem):
    path = results / folder / f"{stem}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def row(variant, description, code, entry, state, error=None):
    n = entry["households"]
    base = {
        "variant": variant, "description": description, "district": code, "households": n,
        "placement_target_mean_eur": round(entry["target_inkar_eur"], 2),
        "srv_x_mid_reference_mean_eur": round(entry["mean_srv_x_mid_eur"], 2), "error": error or "",
        **{f"srv_share_{b}": round(s, 4) for b, s in zip(BAND_NAMES, entry["srv_shares"])},
    }
    if state is None:
        return base
    hist = np.array(state["hist"], float) / n
    changed = entry.get("multiset_change")
    base.update({
        "mean_eur": round(state["mean_eur"], 2),
        **{f"share_{b}": round(s, 5) for b, s in zip(BAND_NAMES, state["band_share"])},
        "srv_mean_abs_deviation_pp": round(state["srv_mad_pp"], 3),
        "misplaced_within_bands_share": round(state["shape_tv"], 4),
        "share_under_500": round(hist[0], 5), "share_3600_4000": round(hist[7], 5),
        "share_5600_6000": round(hist[11], 5), "share_ge_7000": round(hist[14], 5),
        "share_5600_6000_in_5600_7000": round(state["peak_5600_6000_in_5600_7000"], 4),
        "share_ge_7000_in_ge_5600": round(state["open_top_in_ge5600"], 4),
        "distinct_donors": state["distinct"], "effective_donors": round(state["effective_donors"]),
        "max_copies": state["max_copies"],
        "donor_multiset_change_share": "" if changed is None or state is entry["l2"] else round(changed / n, 4),
    })
    return base


def write(name, rows):
    with (out / name).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(name, len(rows), "rows")


rows = []
first = load("pub_bs", "V0")["per_district"]["03101"]
rows.append(row("input", "population before the income step", "03101", first, first["l2"]))
for variant, (folder, stem, description) in BRAUNSCHWEIG.items():
    result = load(folder, stem)
    entry = result["per_district"]["03101"]
    rows.append(row(variant, description, "03101", entry, entry.get("final"), result["error"]))
write("variants_braunschweig.csv", rows)

rows = []
base = load("published", "V0_all")["per_district"]
for code, entry in base.items():
    rows.append(row("input", "population before the income step", code, entry, entry["l2"]))
for variant, (folder, stem, description) in DISTRICTS.items():
    for code in base:
        result = load(folder, stem) if stem == "V0_all" else load(folder, stem + code)
        if result is None:
            continue
        entry = result["per_district"][code]
        rows.append(row(variant, description, code, entry, entry.get("final"), result["error"]))
write("variants_districts.csv", rows)

labels = load("pub_bs", "V0")["labels"]
entry = base["03101"]
n = entry["households"]
reference = np.array(entry["mid_reference"])
srv = np.array(entry["srv_shares"])
survey = srv[BAND] * reference / np.bincount(BAND, reference, 5)[BAND]
soft = load("pub_all", "S16_free_03101")["per_district"]["03101"]["final"]["hist"]
with (out / "income_classes_braunschweig.csv").open("w", newline="", encoding="utf-8") as stream:
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(["income_class", "srv_band", "share_input", "share_forced_mean", "share_no_mean_soft_srv_16",
                     "share_srv_x_mid_reference"])
    for k, label in enumerate(labels):
        writer.writerow([label, BAND_NAMES[BAND[k]], round(entry["l2"]["hist"][k] / n, 5),
                         round(entry["final"]["hist"][k] / n, 5), round(soft[k] / n, 5), round(survey[k], 5)])
print("income_classes_braunschweig.csv", len(labels), "rows")
