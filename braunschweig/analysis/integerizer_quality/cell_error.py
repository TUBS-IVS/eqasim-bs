"""Per-100m-cell realised-vs-target error for the ZENSUS100m PopulationSim controls.

Realised counts are recomputed from the ID-only synthetic output joined to the seed the
batch was balanced on (``data/seed_households.csv`` and ``data/seed_persons.csv``); control
definitions come from control_spec (not re-encoded). Target = the per-batch
control_totals_ZENSUS100m.csv that PopulationSim balanced against.
"""
from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Iterable, Tuple, Union

import pandas as pd

# Moved to braunschweig.popsim.control_groups (second consumer: the stage's contract check);
# re-exported so callers of this module do not change.
from braunschweig.popsim.control_groups import evaluate_expression  # noqa: F401

logger = logging.getLogger(__name__)

_CELL = "ZENSUS100m"


def realised_counts(
    synthetic_households: pd.DataFrame,
    donor_households: pd.DataFrame,
    donor_persons: pd.DataFrame,
    controls: Iterable,
) -> Tuple[pd.DataFrame, int, int]:
    """Long [zensus100m, control, realised] for ZENSUS100m-geography controls.

    Person counts come from ``donor_persons`` via the synthetic household's
    ``H_ID``; ``donor_households`` supplies household-level attributes.

    Returns
    -------
    tuple[pd.DataFrame, int, int, set[str]]
        ``(frame, n_resolved, n_skipped, resolved_fields)`` so the caller can
        enforce a primary-vs-fallback rate guard (CLAUDE.md mandatory) AND
        restrict the target side to controls that were actually evaluated --
        otherwise a skipped control's target merges against realised=0 and
        fabricates a 100% error (2026-07-12 validation audit).
    """
    from braunschweig.popsim import control_spec

    rows = []
    n_resolved = 0
    n_skipped = 0
    resolved_fields: set = set()

    # Deduplicate the household donor on H_ID so the household-table join is
    # one row per synthetic household (no silent fan-out).  Log a warning when
    # duplicates are present so the issue is always observable.
    n_before = len(donor_households)
    donor_hh_unique = donor_households.drop_duplicates("H_ID")
    n_dropped = n_before - len(donor_hh_unique)
    if n_dropped > 0:
        logger.warning(
            "[integerizer_quality] dropped %d duplicate H_ID row(s) from the "
            "household donor before the realised-count join (kept %d).",
            n_dropped, len(donor_hh_unique),
        )

    hh = synthetic_households[[_CELL, "H_ID"]]

    for control in controls:
        if getattr(control, "geography", None) != _CELL:
            continue
        expr = control.expression_for("mid")
        if expr is None:
            n_skipped += 1
            logger.info("[integerizer_quality] control %s: no mid expression; skipped",
                        control.name)
            continue
        # Route on seed_table (CatalogControl has NO 'family' field).
        if control.seed_table == control_spec.SEED_TABLE_PERSONS:
            frame = hh.merge(donor_persons, on="H_ID", how="left")
        else:
            frame = hh.merge(donor_hh_unique, on="H_ID", how="left")
        try:
            mask = evaluate_expression(expr, frame)
        except Exception as error:  # surface, never silently swallow
            n_skipped += 1
            logger.warning(
                "[integerizer_quality] control %s: expression %r failed (%s); skipped",
                control.name, expr, error,
            )
            continue
        n_resolved += 1
        # Key the realised count by the geography-suffixed control field
        # (``{name}_{geography}``) -- this is the SAME identifier the control_totals
        # target files carry (e.g. ``has_car_ZENSUS100m``). Keying by the bare
        # ``control.name`` made the target<-realised merge in cell_error_table never
        # match, so realised was filled 0 everywhere (fabricated -100% fit).
        control_field = f"{control.name}_{control.geography}"
        resolved_fields.add(control_field)
        counts = frame.loc[mask].groupby(_CELL).size()
        for cell, n in counts.items():
            rows.append({"zensus100m": cell, "control": control_field, "realised": int(n)})

    return (pd.DataFrame(rows, columns=["zensus100m", "control", "realised"]),
            n_resolved, n_skipped, resolved_fields)


def _load_targets(control_totals_path: Union[str, Path]) -> pd.DataFrame:
    """control_totals_ZENSUS100m.csv -> long [zensus100m, control, target]."""
    df = pd.read_csv(control_totals_path)
    id_col = _CELL if _CELL in df.columns else df.columns[0]
    long = df.melt(id_vars=[id_col], var_name="control", value_name="target")
    return long.rename(columns={id_col: "zensus100m"})


class BatchSeeds:
    """Seed households and persons of finished batches; equal files (by content) are parsed once.

    The seed carries the attributes PopulationSim balanced on, including those the stage completes (tenure,
    building type, sex, family type). Donors rebuilt from the survey files lack that completion, and such
    households would count in none of the controls that need it.
    """

    def __init__(self) -> None:
        self._digests, self._frames = None, None

    def read(self, batch_dir: Path) -> Tuple[pd.DataFrame, pd.DataFrame]:
        paths = [Path(batch_dir) / "data" / name for name in ("seed_households.csv", "seed_persons.csv")]
        for path in paths:
            if not path.is_file():
                raise FileNotFoundError(f"[integerizer_quality] batch {Path(batch_dir).name}: {path} is missing; "
                                        "the realised counts need the seed the batch was balanced on")
        digests = [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]
        if digests != self._digests:
            self._frames, self._digests = tuple(pd.read_csv(path) for path in paths), digests
            logger.info("[integerizer_quality] seed read from %s: %d households, %d persons",
                        paths[0].parent, *map(len, self._frames))
        return self._frames


def batch_controls(tiers, employment_grid: bool, building_type_control: str) -> list:
    """The ZENSUS100m controls of a run; ``building_type_control`` is its config key of the same name (#927)."""
    from braunschweig.popsim import control_spec

    catalog = control_spec.full_catalog(include_tiers=tuple(tiers), include_employment_grid=employment_grid,
                                        building_type_control=building_type_control)
    return [control for control in catalog if getattr(control, "geography", None) == _CELL]


def batch_errors(batch_dir, controls: Iterable, seeds: BatchSeeds) -> Tuple[pd.DataFrame, int, int]:
    """Long [zensus100m, control, realised, target, abs_error] of one batch, and the resolved and skipped controls.

    Raises ``ValueError`` when a synthetic household has no donor in the seed of the batch, or when the
    targets count the surroundings (#927) and ``controls`` do not, or the other way round.
    """
    from braunschweig.popsim import control_spec

    batch_dir = Path(batch_dir)
    controls = list(controls)
    seed_households, seed_persons = seeds.read(batch_dir)
    syn_hh = pd.read_csv(batch_dir / "output" / "synthetic_households.csv")
    unknown = ~syn_hh["H_ID"].isin(seed_households["H_ID"])
    if unknown.any():
        raise ValueError(f"[integerizer_quality] batch {batch_dir.name}: {int(unknown.sum())} of {len(syn_hh)} "
                         "synthetic households have a donor that is not in the seed of the batch")
    realised, n_resolved, n_skipped, resolved_fields = realised_counts(
        syn_hh, seed_households, seed_persons, controls)
    target = _load_targets(batch_dir / "data" / "control_totals_ZENSUS100m.csv")
    surroundings_fields = {f"{c.name}_{c.geography}" for c in control_spec.surroundings_controls()}
    expects_surroundings = bool(surroundings_fields & {f"{c.name}_{c.geography}" for c in controls})
    in_target = surroundings_fields & set(target["control"])
    if in_target - resolved_fields or (expects_surroundings and not in_target):
        raise ValueError(
            f"[integerizer_quality] batch {batch_dir.name}: the targets and the building_type_control of the "
            f"evaluated controls disagree (surroundings targets not evaluated: "
            f"{sorted(in_target - resolved_fields)}; surroundings targets in the file: {len(in_target)}); pass the "
            "run's braunschweig.population.popsim.building_type_control and check the seed columns haustyp and H_MIETE")
    # Only score controls that were actually EVALUATED against the synthetic
    # population. A skipped control (missing seed column / no expression)
    # produces no realised rows; keeping its target and filling realised=0
    # fabricates a 100% error for a control we simply could not measure
    # (2026-07-12 validation audit). Dropped target controls are logged.
    dropped = sorted(set(target["control"]) - resolved_fields)
    if dropped:
        logger.warning(
            "batch %s: %d target control(s) were not evaluated and are "
            "EXCLUDED from the error table (not scored as 100%% error): %s",
            batch_dir.name, len(dropped), dropped[:5])
    target = target[target["control"].isin(resolved_fields)]
    merged = target.merge(realised, on=["zensus100m", "control"], how="left")
    merged["realised"] = merged["realised"].fillna(0).astype(int)
    merged["abs_error"] = (merged["realised"] - merged["target"]).abs()
    # Carry the KREIS column forward from synthetic_households when available.
    if "KREIS" in syn_hh.columns:
        cell_kreis = syn_hh[[_CELL, "KREIS"]].drop_duplicates(_CELL)
        merged = merged.merge(cell_kreis.rename(columns={_CELL: "zensus100m"}), on="zensus100m", how="left")
    return merged, n_resolved, n_skipped


def cell_error_table(work_dir, *, tiers, employment_grid: bool, building_type_control: str) -> pd.DataFrame:
    """Long [zensus100m, control, realised, target, abs_error, batch, KREIS] over all batches.

    ``building_type_control`` is the run's config key of the same name (#927); see :func:`batch_errors` for
    the errors raised when it does not match the targets.
    """
    from tqdm import tqdm

    work_dir = Path(work_dir)
    controls = batch_controls(tiers, employment_grid, building_type_control)
    logger.info("[integerizer_quality] %d ZENSUS100m controls, evaluated per batch on its own seed", len(controls))

    parts = []
    total_resolved = 0
    total_skipped = 0
    seeds = BatchSeeds()
    batch_dirs = sorted(work_dir.glob("batch_*"))
    # Progress bar over the per-batch realised-vs-target evaluation so the run's duration is visible.
    for batch_dir in tqdm(batch_dirs, desc="[integerizer_quality] batches", unit="batch"):
        if not ((batch_dir / "output" / "synthetic_households.csv").is_file()
                and (batch_dir / "data" / "control_totals_ZENSUS100m.csv").is_file()):
            logger.warning("batch %s: missing synthetic_households or control_totals; skipped",
                           batch_dir.name)
            continue
        merged, n_resolved, n_skipped = batch_errors(batch_dir, controls, seeds)
        total_resolved += n_resolved
        total_skipped += n_skipped
        merged["batch"] = batch_dir.name
        parts.append(merged)

    logger.info("[integerizer_quality] control expressions resolved %d, skipped %d",
                total_resolved, total_skipped)
    if total_resolved == 0:
        raise RuntimeError(
            "integerizer_quality: NO control expression resolved against the synthetic "
            "population -- realised counts would be all-zero (fabricated 100%% error). "
            "Check the control_spec expression format / seed attribute columns."
        )

    long = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(
        columns=["zensus100m", "control", "realised", "target", "abs_error", "batch"])

    # Defense-in-depth: the realised counts must actually ALIGN to the targets after
    # the per-batch target<-realised merge. If realised is 0 on (almost) every cell
    # that has a positive target, the realised and target control keys are not matching
    # (e.g. a {name}_{geography} suffix mismatch) -- which silently fabricates a -100%
    # fit. Fail loud. (A control genuinely absent from a cell legitimately contributes
    # 0, so some zeros are expected; ~0% realised>0 across the whole frame is the signal
    # that the keys did not join -- the exact bug class that slipped past the
    # expression-resolved guard, since NaN-attribute comparisons evaluate to False.)
    if len(long):
        pos_target = long["target"] > 0
        n_pos = int(pos_target.sum())
        n_realised_pos = int((long.loc[pos_target, "realised"] > 0).sum())
        share = (n_realised_pos / n_pos) if n_pos else 0.0
        logger.info(
            "[integerizer_quality] realised>0 on %d/%d positive-target cells (%.1f%%)",
            n_realised_pos, n_pos, 100.0 * share,
        )
        if n_pos and share < 0.01:
            raise RuntimeError(
                "integerizer_quality: realised is ~0 on essentially all positive-target "
                "cells (%.2f%%) -- the realised and target control keys are not aligning "
                "(check the {name}_{geography} control field). Refusing to emit a "
                "fabricated ~100%% error." % (100.0 * share)
            )

    return long
