"""Compare two converted table folders on their shared keys (run manifest emissions-hbefa51-all-pollutants-2026-12-10).

Usage: python compare_conversions.py <older output folder> <newer output folder>
Join key: every column except Case and the value columns. Relative EFA difference |a - b| / max(|a|, 1e-30).
"""
import sys, csv, glob
def load(d, pat):
    f = glob.glob(d + "/" + pat)[0]
    return {tuple(r[k] for k in r if k not in ("Case", "V_weighted", "EFA_weighted", "V", "EFA")): (float(r.get("EFA_weighted") or r.get("EFA")), float(r.get("V_weighted") or r.get("V")))
            for r in csv.DictReader(open(f, newline="", encoding="utf-8"), delimiter=";")}
for pat in ("*average.csv", "*detailed.csv"):
    a, b = load(sys.argv[1], pat), load(sys.argv[2], pat)
    common = set(a) & set(b)
    diff = max(abs(a[k][0] - b[k][0]) / max(abs(a[k][0]), 1e-30) for k in common)
    vdiff = max(abs(a[k][1] - b[k][1]) for k in common)
    print(pat, "old", len(a), "common", len(common), "max rel EFA diff", diff, "max abs v diff", vdiff)
