#!/usr/bin/env python3
"""Measurement helper for issue #693. NOT pipeline code.

Step 4 of the BASt count comparison: the verdict per station by the rule pre-registered in issue #693
(comment 7408528081, owner decision 2026-12-04), applied unchanged:

* SQV = 1 / (1 + sqrt((m - c)^2 / (f * c))), Friedrich, Pestel, Schiller, Simon (2019), TRR 2673(4),
  eq. 27, with f = 10,000 (their Table 2, traffic volume per day);
* all vehicles, cross-section: pass if SQV >= 0.85, one verdict per station; a station without a 2024
  count gets no verdict;
* per direction: SQV reported, no verdict;
* heavy vehicles: model and count volume and the difference of the shares in percentage points, no
  bound;
* no overall verdict and no required share of stations (the script prints counts only as a summary
  of the per-station verdicts, never a pass or fail of the set).
"""
import argparse
import csv
import math

F = 10000.0
PASS = 0.85


def sqv(m, c):
    return 1.0 / (1.0 + math.sqrt((m - c) ** 2 / (F * c)))


def allowed_deviation(c):
    """Equation 28 of the paper: the deviation at which SQV equals the class bound."""
    return ((1.0 - PASS) / PASS) * math.sqrt(F * c)


def read_csv(path):
    with open(path, encoding="utf-8") as handle:
        return list(csv.DictReader(handle))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations", required=True, help="committed BASt extract")
    parser.add_argument("--links", required=True, help="station_links.csv")
    parser.add_argument("--volumes", required=True, help="volumes_<archive>.csv of count_volumes.py")
    parser.add_argument("--archive-label", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    stations = {r["DZ_Nr"]: r for r in read_csv(args.stations)}
    volumes = {r["link_id"]: {k: int(v) for k, v in r.items() if k != "link_id"} for r in read_csv(args.volumes)}
    rows = []
    for link in read_csv(args.links):
        st = stations[link["DZ_Nr"]]
        a, b = volumes[link["link_a"]], volumes[link["link_b"]]

        def total(v):
            return v["entered_light"] + v["entered_heavy"] + v["entered_other"]

        m = total(a) + total(b)
        m_heavy = a["entered_heavy"] + b["entered_heavy"]
        row = {"archive": args.archive_label, "DZ_Nr": st["DZ_Nr"], "DZ_Name": st["DZ_Name"],
               "road": st["Str_Kl"] + st["Str_Nr"], "count_kfz": st["DTV_Kfz_W_MobisFr_Q"], "model_kfz": m,
               "model_other": a["entered_other"] + b["entered_other"],
               "model_after_24h": sum(v["entered_after_24h_light"] + v["entered_after_24h_heavy"]
                                      + v["entered_after_24h_other"] for v in (a, b)),
               "trips_starting_or_ending_on_links": sum(v["enters_traffic"] + v["leaves_traffic"] for v in (a, b))}
        if st["DTV_Kfz_W_MobisFr_Q"]:
            c = int(st["DTV_Kfz_W_MobisFr_Q"])
            value = sqv(m, c)
            row.update({"difference": m - c, "relative_difference_pct": "%.1f" % (100.0 * (m - c) / c),
                        "allowed_deviation": "%.0f" % allowed_deviation(c), "sqv": "%.3f" % value,
                        "verdict": "pass" if value >= PASS else "fail"})
        else:
            row.update({"difference": "", "relative_difference_pct": "", "allowed_deviation": "", "sqv": "",
                        "verdict": "no 2024 count"})
        # Directions: reported only.
        for side, volume, label in (("a", a, link["label_a"]), ("b", b, link["label_b"])):
            count = st.get("DTV_Kfz_W_MobisFr_" + label, "") if label in ("Ri1", "Ri2") else ""
            row["dir_%s_label" % side] = label
            row["dir_%s_model" % side] = total(volume)
            row["dir_%s_count" % side] = count
            row["dir_%s_sqv" % side] = "%.3f" % sqv(total(volume), int(count)) if count else ""
        # Heavy vehicles: reported only.
        c_heavy = st["DTV_SV_W_MobisFr_Q"]
        row["count_sv"] = c_heavy
        row["model_sv"] = m_heavy
        row["count_sv_share_pct"] = st["pSV_W_MobisFr_Q"]
        row["model_sv_share_pct"] = "%.1f" % (100.0 * m_heavy / m) if m else ""
        row["sv_share_difference_pp"] = ("%.1f" % (100.0 * m_heavy / m - float(st["pSV_W_MobisFr_Q"]))
                                         if m and st["pSV_W_MobisFr_Q"] else "")
        rows.append(row)
    with open(args.out, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    judged = [r for r in rows if r["verdict"] in ("pass", "fail")]
    print("%s: %d stations, %d with a verdict: %d pass, %d fail (per-station verdicts; no overall verdict)" % (
        args.archive_label, len(rows), len(judged), sum(r["verdict"] == "pass" for r in judged),
        sum(r["verdict"] == "fail" for r in judged)))
    for r in rows:
        print("%s %-26s %-5s c=%-7s m=%-7s %6s%% SQV=%-5s %-13s SV c=%-6s m=%-6s share %s%% vs %s%%" % (
            r["DZ_Nr"], r["DZ_Name"], r["road"], r["count_kfz"], r["model_kfz"], r["relative_difference_pct"],
            r["sqv"], r["verdict"], r["count_sv"], r["model_sv"], r["count_sv_share_pct"], r["model_sv_share_pct"]))


if __name__ == "__main__":
    main()
