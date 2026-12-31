"""What would a PERFECT population score against the published (perturbed) census counts? Exploratory, after the result.

    python -I noise_floor.py TARGETS COMPARE_DIR

TARGETS is the fixed table of published values (run popsim-household-margins-v8), COMPARE_DIR the output of
compare_cell_files.py. The exported exact targets of both arms (exact_targets_v8_on.parquet, exact_targets_v10_on.parquet)
have to lie next to TARGETS; they are used for the last table only.

Noise model of CleanCensus (docs/METHOD.md, section 7, "Noise model"): a true 0 is published as 0; a true 1 (2) as 3 with
probability 1/3 (2/3), else 0; a true count from 3 on is shifted by at most 4, never to 1 or 2, with mean 0 and variance
1.385**2 + 1/12; from 7 on the shift is a rounded normal number. ASSUMPTION: this model, which CleanCensus derives from the
published tables, describes the perturbation. The floor takes the finished population of an arm as the truth and gives the
expected absolute difference between its counts and their published versions. A population far above the floor has real
errors; one below it follows the noise.
"""
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

SD, MAX = 1.385, 4
VAR = SD ** 2 + 1 / 12


def pmf(t):
    """Probability of each shift for the true count t (dict shift -> probability)."""
    if t == 0:
        return {0: 1.0}
    if t in (1, 2):
        return {3 - t: t / 3, -t: 1 - t / 3}
    if t >= 3 + MAX:
        cdf = lambda x: 0.5 * (1 + math.erf(x / (SD * math.sqrt(2))))
        p = {d: cdf(d + 0.5) - cdf(d - 0.5) for d in range(-MAX + 1, MAX)}
        p[-MAX], p[MAX] = cdf(-MAX + 0.5), 1 - cdf(MAX - 0.5)
        return p
    support = np.array([d for d in range(-MAX, MAX + 1) if t + d == 0 or t + d >= 3], float)
    a, b = 0.0, -1 / (2 * VAR)
    for _ in range(200):  # Newton on the two moments of the maximum-entropy distribution
        w = np.exp(a * support + b * support ** 2); w /= w.sum()
        m1, m2 = w @ support, w @ support ** 2
        m3, m4 = w @ support ** 3, w @ support ** 4
        jac = np.array([[m2 - m1 * m1, m3 - m1 * m2], [m3 - m1 * m2, m4 - m2 * m2]])
        step = np.linalg.solve(jac, np.array([m1, m2 - VAR]))
        a, b = a - step[0], b - step[1]
        if np.abs(step).max() < 1e-13:
            break
    assert abs(m1) < 1e-9 and abs(m2 - VAR) < 1e-9, (t, m1, m2)
    return dict(zip(support.astype(int), w))


TABLE = {t: pmf(t) for t in range(0, 3 + MAX + 1)}
p3, p4 = TABLE[3], TABLE[4]
print(f"check against METHOD.md: true 3 published as 0 {100 * p3[-3]:.1f} %, as 3 {100 * p3[0]:.1f} %, as 4 {100 * p3[1]:.1f} % (14.7, 51.1, 25.5); true 4 as 0 {100 * p4[-4]:.1f} % (4.6)")
ABS = np.array([sum(abs(d) * p for d, p in TABLE[t].items()) for t in range(0, 8)])
SQ = np.array([sum(d * d * p for d, p in TABLE[t].items()) for t in range(0, 8)])
# The same, given that the published count is above 0 (a cell without a published number is not compared).
ABS_PUB = np.array([0.0] + [sum(abs(d) * p for d, p in TABLE[t].items() if t + d > 0) / sum(p for d, p in TABLE[t].items() if t + d > 0) for t in range(1, 8)])
print("expected absolute shift by true count 0..7+:", np.round(ABS, 3), "| given a published number:", np.round(ABS_PUB, 3), "| squared:", np.round(SQ, 2))

ref = pd.read_parquet(sys.argv[1])
M = [f"members{i}" for i in range(1, 7)]
published = ref.v8_rawh.gt(0).to_numpy()
obs = ref[[f"observed_size_{i}" for i in range(1, 7)]].fillna(0).to_numpy(float)
res = ref.v8_rawp.where(ref.v8_rawp > 0).to_numpy(float)
has_res = np.isfinite(res)
rows = []
for arm in ("v8", "v10"):
    for phase in ("population", "homes"):
        c = pd.read_parquet(Path(sys.argv[2]) / f"cells_{arm}_{phase}.parquet").reindex(ref.index)
        sizes, persons = c[M].to_numpy(int), c.persons.to_numpy(int)
        floor_sizes = ABS[np.minimum(sizes[published], 7)].sum()
        floor_res = ABS_PUB[np.minimum(persons[has_res], 7)].sum()
        got_sizes = np.abs(sizes - obs)[published].sum()
        got_res = np.abs(persons - res)[has_res].sum()
        rows.append(dict(arm=arm, phase=phase, sizes=got_sizes, sizes_floor=floor_sizes, sizes_excess=got_sizes - floor_sizes,
                         residents=got_res, residents_floor=floor_res, residents_excess=got_res - floor_res))
out = pd.DataFrame(rows)
pd.set_option("display.width", 200)
print(out.round(0).to_string(index=False))
for phase in ("population", "homes"):
    a, b = (out[(out.arm == x) & (out.phase == phase)].iloc[0] for x in ("v8", "v10"))
    print(f"{phase}: excess over the floor, sizes v8 {a.sizes_excess:,.0f} -> v10 {b.sizes_excess:,.0f}; residents v8 {a.residents_excess:,.0f} -> v10 {b.residents_excess:,.0f}; "
          f"both v8 {a.sizes_excess + a.residents_excess:,.0f} -> v10 {b.sizes_excess + b.residents_excess:,.0f}")

print("\nDo the published tables agree with each other in sum? (cells with a published household row and published residents)")
both = published & has_res
k = np.arange(1, 7)
np.seterr(divide="ignore", invalid="ignore")  # cells without households give no mean and are masked below
need = obs @ k
print(f"   cells {both.sum()}: residents {res[both].sum():,.0f} | persons the published sizes need at least {need[both].sum():,.0f} ({100 * need[both].sum() / res[both].sum():.1f} %)"
      f" | published households {ref.v8_rawh.to_numpy()[both].sum():,.0f} | sum of the six published sizes {obs[both].sum():,.0f}")
print(f"   share of cells where the published sizes need more persons than published: {100 * (need > res)[both].mean():.1f} %")
ms = ref.observed_mean_size.to_numpy(float)
h = ref.v8_rawh.to_numpy(float)
ok = both & np.isfinite(ms) & (obs.sum(1) > 0)
t8 = pd.read_parquet(Path(sys.argv[1]).parent / "exact_targets_v8_on.parquet").set_index("ZENSUS100m").reindex(ref.index)
t10 = pd.read_parquet(Path(sys.argv[1]).parent / "exact_targets_v10_on.parquet").set_index("ZENSUS100m").reindex(ref.index)
S = [f"{s}_Groesse_des_privaten_Haushalts_100m_Gitter" for s in ("1_Person", "2_Personen", "3_Personen", "4_Personen", "5_Personen", "6_Personen_und_mehr")]
moved = np.abs(t10[S].to_numpy(float) - t8[S].to_numpy(float)).sum(1) / 2
print("\nPublished mean household size against three ways to compute it (mean absolute difference in persons per household, weighted by households)")
for label, g in (("all cells with a published mean", ok), ("at least 15 published households", ok & (h >= 15)), ("v10 changes 0.5 and more households", ok & (moved >= 0.5)), ("v10 changes 2 and more households", ok & (moved >= 2))):
    w = h[g]
    line = [f"   {label} ({g.sum()} cells):"]
    for name, value in (("published residents / published households", res / h), ("minimum from the published sizes", need / np.where(obs.sum(1) > 0, obs.sum(1), 1)),
                        ("minimum from the v8 sizes", (t8[S].to_numpy(float) @ k) / t8[S].sum(axis=1).to_numpy(float)), ("minimum from the v10 sizes", (t10[S].to_numpy(float) @ k) / t10[S].sum(axis=1).to_numpy(float))):
        line.append(f"{name} {np.average(np.abs(value[g] - ms[g]), weights=w):.3f}")
    print(" | ".join(line))
