"""Shared school correction for raw SrV person and trip extractors (ADR-0253)."""
import hashlib
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.calibration import srv_school_weight as S

DEFAULT_FACTORS = (Path(__file__).resolve().parents[2] / "eqasim-data/data/braunschweig/srv"
                   / "srv2023_school_weight_factors.csv")
KEY = ["HHNR", "PNR"]


def add_arguments(parser):
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--school-weight-factors", type=Path, default=DEFAULT_FACTORS,
                       help="Apply the respondent's school factor to the original expansion weight.")
    group.add_argument("--plain-weight", action="store_true",
                       help="Use the original SrV expansion weight without the school correction.")


def provenance(args, scope="All estimates"):
    if args.plain_weight:
        return []
    path = args.school_weight_factors
    digest = hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()
    return [f"# {scope}: multiply the base weight by the respondent's school factor (ADR-0253).",
            f"# Factors: {path.name}, SHA256 (LF) {digest}."]


def reweight(frame, raw, args, column="GEWICHT_P_ZENSUS"):
    """Match the factor once per record, retaining the survey's own weight for this unit."""
    if args.plain_weight:
        return frame
    people = S.read_srv_persons(raw)
    factors = S.read_school_weight_factors(args.school_weight_factors)
    scale = S.school_weight_factor(people, factors)
    lookup = people.assign(scale=scale).set_index(KEY, verify_integrity=True)["scale"]
    multiplier = lookup.reindex(pd.MultiIndex.from_frame(frame[KEY])).to_numpy(dtype=float)
    weight = pd.to_numeric(frame[column], errors="raise")
    valid = weight.ge(0).to_numpy()
    if (valid & (~np.isfinite(multiplier) | (multiplier <= 0))).any():
        raise ValueError(f"{column}: missing or invalid school factor for a valid survey record")
    return frame.assign(**{column: weight * np.where(valid, multiplier, 1.)})
