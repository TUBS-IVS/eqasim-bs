"""Additional Tier-3 margins from Zensus 2022 table 2000S-2038.

Both cells are counts of completed qualifications. Using the complement of the
high share over *all* persons would classify missing degrees as low or medium.
"""
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.popsim import control_spec as cs

RELATIVE_PATH = "braunschweig/popsim/zensus2022_school_degree_by_kreis_age.csv"
BANDS = tuple((start, start + 9) for start in range(20, 70, 10))
CLASSES = {"high": "(persons.bildung1 == 4)",
           "other_completed": "((persons.bildung1 == 2) | (persons.bildung1 == 3))"}


def path(data_path):
    return Path(data_path) / RELATIVE_PATH


def _name(group, low, high):
    return f"school_age_{group}_{low}_{high}"


def controls():
    """Match the importance of the existing district-level school controls."""
    result = []
    for low, high in BANDS:
        for group, expression in CLASSES.items():
            name = _name(group, low, high)
            result.append(cs.CatalogControl(
                name=name, geography=cs.GEO_KREIS, seed_table=cs.SEED_TABLE_PERSONS,
                importance=1000, census_source=(name,),
                seed_expressions={"mid": f"{expression} & (persons.HP_ALTER >= {low}) "
                                         f"& (persons.HP_ALTER <= {high})", "entd": None},
            ))
    return result


FIELD_BANDS = {f"{_name(group, low, high)}_{cs.GEO_KREIS}": (low, high)
               for low, high in BANDS for group in CLASSES}


def add_targets(districts, data_path):
    """Attach two non-overlapping counts per band without changing district order."""
    if "annual_target_year" in districts:
        fields = [_name(group, low, high) for low, high in BANDS for group in CLASSES]
        if not np.isfinite(districts[fields]).all().all() or (districts[fields] < 0).any().any():
            raise ValueError("Invalid projected school targets")
        return districts
    source = pd.read_csv(path(data_path), comment="#", dtype={"kreis": str})
    table = source.set_index(["kreis", "age_band"], verify_integrity=True)
    codes = districts["ARS_kreis"]
    if codes.duplicated().any() or codes.isna().any():
        raise ValueError("School by age requires unique district codes")
    values = {}
    for low, high in BANDS:
        label = f"{low}_{high}"
        rows = table.reindex(pd.MultiIndex.from_product([codes, [label]]))
        with_degree = rows["n_with"].to_numpy(dtype=float)
        completed = rows["n_completed"].to_numpy(dtype=float)
        valid = (np.isfinite(completed) & (completed > 0) & (with_degree >= 0)
                 & (with_degree <= completed)
                 & np.isclose(rows["share_with"].to_numpy(dtype=float) * completed, with_degree,
                              rtol=1e-8, atol=1e-8))
        if not valid.all():
            raise ValueError(f"Missing or invalid school counts for {label}: {codes[~valid].tolist()}")
        values[_name("high", low, high)] = with_degree
        values[_name("other_completed", low, high)] = completed - with_degree
    return districts.assign(**values)
