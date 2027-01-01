"""Relative change of insured employment at the place of residence (13111-06-02-4)."""

import csv
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd


SOURCES = {
    "acht_kreise_2022-06-30.csv": "b74f8bb574fedd57d9a50f5d1800ac4e430de2fed8014fb53f149a04954443c1",
    "13111-06-02-4_2025-06-30.csv": "697882c95e39cab43138629f75114d8deaaaf88c90329029250cdc58cb3f60bf",
}
#: Insured employees living in the eight counties, 30 June 2022 and 30 June 2025, as in the two sources.
TOTALS = (462635, 466176)
# Same convention as ADR-0137: the published under-20 group starts at working age.
AGES = (15, 20, 25, 30, 50, 60, 65)
LABELS = ("unter 20", "20-24", "25-29", "30-49", "50-59", "60-64", "65+")
BANDS = {"16_29": (15, 20, 25), "30_39": (30,), "40_49": (30,), "50_59": (50,), "60plus": (60, 65)}


def read_counts(directory: Path, codes) -> pd.DataFrame:
    """Verify the two frozen June releases and keep the seven disjoint age groups per sex."""
    paths = [directory / name for name in SOURCES]
    for path in paths:
        if hashlib.sha256(path.read_bytes()).hexdigest() != SOURCES[path.name]:
            raise ValueError(f"Different employment source: {path.name}")
    original = pd.read_csv(paths[0], sep=";", dtype={"kreis": str})
    labels = ["unter 20 Jahre", *(f"{lo} bis unter {hi} Jahre" for lo, hi in zip(AGES[1:], AGES[2:])),
              "65 Jahre und mehr"]
    names = dict(zip(labels, LABELS))
    with paths[1].open(encoding="latin-1", newline="") as stream:
        rows = [(r[1], names[r[3]], *map(int, r[4:7])) for r in csv.reader(stream, delimiter=";")
                if len(r) >= 7 and r[0] == "30.06.2025" and r[1] in codes and r[3] in names]
    current = pd.DataFrame(rows, columns=original.columns)
    if len(codes) != 8 or (original.insgesamt.sum(), current.insgesamt.sum()) != TOTALS:
        raise ValueError("Incomplete 2022 or 2025 employment source")
    for frame in (original, current):
        if not (frame.maennlich + frame.weiblich).eq(frame.insgesamt).all():
            raise ValueError("Employment counts by sex do not add up")
    combined = original.merge(current, on=["kreis", "alter"], validate="1:1", how="outer", suffixes=("_22", "_25"))
    return pd.concat([pd.DataFrame(dict(county=combined.kreis, sex=sex,
                                        age=combined.alter.map(dict(zip(LABELS, AGES))),
                                        base=combined[col + "_22"], target=combined[col + "_25"]))
                      for sex, col in (("M", "maennlich"), ("F", "weiblich"))], ignore_index=True)


def factors(records, base, current):
    """Combine strata by expected employment. Denominators include non-private residents."""
    expected = pd.MultiIndex.from_product([base.index, ("M", "F"), AGES])
    counts = records.set_index(["county", "sex", "age"], verify_integrity=True)
    if (not base.index.is_unique or not current.index.equals(base.index)
            or not counts.index.sort_values().equals(expected.sort_values())):
        raise ValueError("Incomplete employment change keys")
    result, audit = {}, []
    for county in base.index:
        for sex in ("M", "F"):
            predicted, adjusted = {}, {}
            for age, stop in zip(AGES, (*AGES[1:], 101)):
                cols = [f"{sex}_AGE_{a}" for a in range(age, stop)]
                n0, n1 = (float(pop.loc[county, cols].sum(skipna=False)) for pop in (base, current))
                start, end = counts.loc[(county, sex, age), ["base", "target"]]
                if (not np.isfinite([n0, n1, start, end]).all() or not 0 < start <= n0
                        or not 0 < n1 or not 0 <= end <= n1):
                    raise ValueError(f"Invalid employment change for {county} {sex} {age}")
                predicted[age] = start / n0 * n1
                # ASSUMPTION: changes in insured employment proxy all employed people below 65.
                # Above that age mini-jobs and self-employment are poorly represented.
                adjusted[age] = end if age < 65 else predicted[age]
                audit.append(dict(county=county, sex=sex, age=age, residents_2022=n0, residents_2025=n1,
                                  insured_2022=float(start), insured_2025=float(end),
                                  expected=float(predicted[age]), factor=float(adjusted[age] / predicted[age])))
            for band, ages in BANDS.items():
                result[county, sex, band] = sum(adjusted[a] for a in ages) / sum(predicted[a] for a in ages)
    return pd.Series(result, dtype=float), audit
