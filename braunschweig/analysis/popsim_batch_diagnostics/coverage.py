"""Seed-record coverage of the PopulationSim control groups and universe checks.

For every control group (``braunschweig.popsim.control_groups``) this reports the seed
records that no control category counts, and whether the household-level group targets
add up to the household total.  Read-only; works on a loaded ``BatchFolder``.
"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from braunschweig.analysis.popsim_batch_diagnostics.batch_folder import (
    BatchFolder, control_totals)
from braunschweig.popsim import attributes
from braunschweig.popsim.control_groups import (
    CONTROL_GROUPS, group_targets, is_exhaustive, seed_group_hits)

logger = logging.getLogger(__name__)

COVERAGE_COLUMNS = ["group", "seed_table", "exhaustive", "n_categories", "n_universe",
                    "n_uncovered", "n_multi_hit", "seed_weight_share", "synthetic_share",
                    "ratio"]
RESOLVED_COLUMNS = ["attribute", "raw_codes", "seed_table", "n_records", "seed_weight_share",
                    "synthetic_share", "ratio"]
# (raw column, seed table, codes, True when the rows are those NOT in ``codes``, youngest age
# the resolution changes or None for every record)
RESOLVED_RECORDS = (("HP_SEX_raw", "persons", (3, 9), False, None),
                    ("H_MIETE_raw", "households", (1, 2), True, None),
                    ("haustyp_raw", "households", (95,), False, None),
                    ("bildung2_raw", "persons",
                     (attributes.VOCATIONAL_DEGREE_OTHER_CODE, *attributes.VOCATIONAL_DEGREE_DRAWN_CODES),
                     False, attributes.VOCATIONAL_DEGREE_MIN_AGE))
UNIVERSE_COLUMNS = ["group", "geography", "target_sum", "household_total", "ratio"]


def _record_weights(batch: BatchFolder, table: str, usage: pd.Series):
    """Seed weight and synthetic copies per record of ``table`` (persons inherit)."""
    id_col = batch.household_id_col
    weight = batch.seed_households.set_index(id_col)[batch.weight_col]
    unknown = usage.index.difference(weight.index)
    if len(unknown):
        raise ValueError(f"batch {batch.name}: usage has {len(unknown)} household id(s) not in "
                         f"the seed households (first: {unknown[:10].tolist()})")
    copies = usage.reindex(weight.index).fillna(0)
    if table == "households":
        return weight.to_numpy(float), copies.to_numpy(float)
    ids = batch.seed_persons[id_col]
    return weight.reindex(ids).to_numpy(float), copies.reindex(ids).to_numpy(float)


def coverage_table(batch: BatchFolder, usage: pd.Series, groups=CONTROL_GROUPS) -> pd.DataFrame:
    """Per control group: universe records matched by no / several categories.

    ``usage`` is indexed by seed household id (copies); absent households have 0.
    ``seed_weight_share`` and ``synthetic_share`` are the shares of the uncovered
    records within the universe (weighted by the household weight / copies);
    ``ratio`` is their quotient (NaN when the seed share is 0).  Groups without a
    control in the batch are skipped and counted in one log line.
    """
    frames = {"households": batch.seed_households, "persons": batch.seed_persons}
    spec = batch.control_spec
    rows, skipped = [], []
    for group in groups:
        targets = group_targets(group, spec, batch.total_hh_control)
        if not targets:
            skipped.append(group.name)
            continue
        frame = frames[group.seed_table]
        hits, in_universe = seed_group_hits(group, spec, frame, batch.total_hh_control)
        weight, copies = _record_weights(batch, group.seed_table, usage)
        # n_uncovered and n_multi_hit are counted inside the universe only.
        uncovered = in_universe & (hits == 0)
        weight_total, copies_total = weight[in_universe].sum(), copies[in_universe].sum()
        seed_share = weight[uncovered].sum() / weight_total if weight_total else np.nan
        synthetic_share = copies[uncovered].sum() / copies_total if copies_total else np.nan
        if np.isnan(seed_share) or seed_share == 0:
            ratio = np.nan
        else:
            ratio = synthetic_share / seed_share
        rows.append({
            "group": group.name, "seed_table": group.seed_table,
            "exhaustive": is_exhaustive(group, spec, batch.total_hh_control), "n_categories": len(targets),
            "n_universe": int(in_universe.sum()), "n_uncovered": int(uncovered.sum()),
            "n_multi_hit": int((in_universe & (hits >= 2)).sum()),
            "seed_weight_share": seed_share, "synthetic_share": synthetic_share,
            "ratio": ratio})
    logger.info("[popsim_batch_diagnostics] coverage: %d of %d groups have no control in "
                "%s%s", len(skipped), len(groups), batch.name,
                f": {', '.join(skipped)}" if skipped else "")
    return pd.DataFrame(rows, columns=COVERAGE_COLUMNS)


def resolved_record_shares(batch: BatchFolder, usage: pd.Series) -> pd.DataFrame:
    """Seed and synthetic shares of the seed records the stage resolution changed, by raw code.

    A record is selected by its raw MiD code (the columns of ``RESOLVED_RECORDS``) before the
    resolution and, where the resolution has an age limit, by ``HP_ALTER`` from that age (younger
    persons keep their code); ``raw_codes`` is the comma-separated code list,
    prefixed ``not `` when the complement is selected.  The denominator is the whole seed
    table, weighted as in ``coverage_table`` (same ``_record_weights``); that equals the
    universe of ``coverage_table`` for the age_sex, tenure and building_type groups (universe
    None), so the rows compare like for like with the baseline ``control_coverage.csv``.
    NaN raw values are excluded from the ``not`` rows (a missing raw code is not "other").
    Descriptive only.  A seed without a raw column gets no row; the skipped columns are
    logged once.
    """
    frames = {"households": batch.seed_households, "persons": batch.seed_persons}
    rows, skipped = [], []
    for column, table, codes, complement, min_age in RESOLVED_RECORDS:
        frame = frames[table]
        if column not in frame.columns:
            skipped.append(column)
            continue
        raw = frame[column]
        if complement:
            selected = (raw.notna() & ~raw.isin(codes)).to_numpy()
        else:
            selected = raw.isin(codes).to_numpy()
        if min_age is not None:
            selected = selected & (frame["HP_ALTER"] >= min_age).to_numpy()
        weight, copies = _record_weights(batch, table, usage)
        weight_total, copies_total = weight.sum(), copies.sum()
        seed_share = weight[selected].sum() / weight_total if weight_total else np.nan
        synthetic_share = copies[selected].sum() / copies_total if copies_total else np.nan
        ratio = np.nan if np.isnan(seed_share) or seed_share == 0 else synthetic_share / seed_share
        rows.append({
            "attribute": column,
            "raw_codes": ("not " if complement else "") + ",".join(str(c) for c in codes),
            "seed_table": table, "n_records": int(selected.sum()),
            "seed_weight_share": seed_share, "synthetic_share": synthetic_share,
            "ratio": ratio})
    logger.info("[popsim_batch_diagnostics] resolved_record_shares: %d of %d raw columns absent "
                "in %s%s", len(skipped), len(RESOLVED_RECORDS), batch.name,
                f": {', '.join(skipped)}" if skipped else "")
    return pd.DataFrame(rows, columns=RESOLVED_COLUMNS)


def universe_table(batch: BatchFolder, groups=CONTROL_GROUPS) -> pd.DataFrame:
    """Household group targets versus the household total, per geography.

    Covers household-table groups that are exhaustive and have no universe filter.
    ``household_total`` is the batch's ``total_hh_control`` sum over its cells; it is
    compared with each group's target sum in the group's own geography.  This assumes
    the batch's zone targets are apportioned to the same households (true for the
    stage's batch apportionment).  Covered groups without a target (in a geography) are
    counted and logged.
    """
    spec = batch.control_spec
    total_row = spec[spec["target"] == batch.total_hh_control]
    if total_row.empty:
        raise ValueError(f"batch {batch.name}: household-total control "
                         f"{batch.total_hh_control!r} is not in the control specification")
    total_geography = total_row["geography"].iloc[0]
    household_total = float(control_totals(batch, total_geography)[
        batch.total_hh_control].sum())
    geography_of = dict(zip(spec["target"], spec["geography"]))
    rows, skipped, checked = [], [], 0
    for group in groups:
        if group.seed_table != "households" or not group.exhaustive \
                or group.universe is not None:
            continue
        checked += 1
        targets = group_targets(group, spec, batch.total_hh_control)
        if not targets:
            skipped.append(group.name)
            continue
        for geography in batch.geographies:
            in_geography = [t for t in targets if geography_of[t] == geography]
            if not in_geography:
                logger.info("[popsim_batch_diagnostics] universe: group %s has no control "
                            "in geography %s of %s", group.name, geography, batch.name)
                continue
            target_sum = float(control_totals(batch, geography)[in_geography].to_numpy().sum())
            ratio = target_sum / household_total if household_total else np.nan
            rows.append({"group": group.name, "geography": geography,
                         "target_sum": target_sum, "household_total": household_total,
                         "ratio": ratio})
    logger.info("[popsim_batch_diagnostics] universe: %d of %d checkable groups have no "
                "control in %s%s", len(skipped), checked, batch.name,
                f": {', '.join(skipped)}" if skipped else "")
    return pd.DataFrame(rows, columns=UNIVERSE_COLUMNS)
