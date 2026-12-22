"""Compare the public-transport ticket groups of a synthetic population with SrV 2023 and MiD 2023.

The per-Kreis ticket control (ADR-0089, ADR-0099) steers the season tickets other than the
Deutschlandticket only as ONE group. The VRB zone fare model (ADR-0133 item 5) prices the
tickets inside that group differently: job and semester tickets ride free Germany-wide, VRB
passes in the VRB only. This script reports that uncontrolled split next to the controlled
groups, at 14+, for the seven Kreise the SrV covers (Wolfsburg is not in the survey).

Inputs (all committed):
  * ``controls_long.csv`` of a run's population validation, control ``pt_ticket_type``: the
    model counts and the MiD 2023 P24.1 counts on the same 14+ Kreis totals;
  * ``srv2023_vrb_ticket_types_14plus.csv`` (scripts/extract_srv_kreis_tables.py).

Region row: the per-Kreis SrV shares are weighted with the MODEL's 14+ persons per Kreis, as the
MiD counts already are. The SrV's own total must not be used here: its weights expand to the
sampled municipalities only and over-represent Braunschweig.

Reading the result: the MiD is the donor survey and enters every control target, so agreement with
it is control fit. The SrV split of the season tickets steers nothing in the ticket control.

Usage (conda env eqasim, from the repository root):
    python scripts/compare_pt_ticket_groups_with_srv.py --controls-long <csv> --out <csv>
"""
from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from braunschweig.data.mid.reference_tables import PT_TICKET_CATEGORIES, PT_TICKET_WORK_STUDY_BOUND  # noqa: E402
from braunschweig.popsim.attributes import pt_ticket_group4_of  # noqa: E402

LOGGER = logging.getLogger("compare_pt_ticket_groups_with_srv")

SRV_TABLE_DEFAULT = (REPO_ROOT / "eqasim-data" / "data" / "braunschweig" / "srv"
                     / "srv2023_vrb_ticket_types_14plus.csv")
CONTROL_NAME = "pt_ticket_type"
REGION_CODE = "srv_region"
# Every category a synthetic person can hold; the synthesis never produces "no_answer" (ADR-0099).
MODEL_CATEGORIES = frozenset(PT_TICKET_CATEGORIES) - {"no_answer"}
GROUPS = ("deutschlandticket", "job_or_semester_ticket", "vrb_pass", "occasional_ticket", "never_pt")


def tariff_group_of(category: pd.Series) -> pd.Series:
    """Tariff group of each model ticket category (four control groups, season tickets split)."""
    group = pd.Series(pt_ticket_group4_of(category), index=category.index, dtype=object)
    season = group == "other_flatrate"
    group[season & category.isin(PT_TICKET_WORK_STUDY_BOUND)] = "job_or_semester_ticket"
    group[season & ~category.isin(PT_TICKET_WORK_STUDY_BOUND)] = "vrb_pass"
    return group


def _require_unique(table: pd.DataFrame, keys: list[str], name: str) -> None:
    duplicated = table.loc[table.duplicated(keys), keys]
    if len(duplicated):
        raise ValueError(f"{name} has {len(duplicated)} duplicate rows for {keys}, first: "
                         f"{duplicated.iloc[0].tolist()}")


def compare(controls_long: pd.DataFrame, srv: pd.DataFrame) -> pd.DataFrame:
    """One row per Kreis (plus the SrV region) and tariff group, shares in percent."""
    model = controls_long[controls_long["control"] == CONTROL_NAME].copy()
    if model.empty:
        raise ValueError(f"controls table has no rows of control {CONTROL_NAME!r}")
    model["code"] = model["geo_id"].astype(str).str.zfill(5)
    # pt_ticket_group4_of counts every category it does not know as an occasional ticket.
    unknown = set(model["category"]) - MODEL_CATEGORIES
    if unknown:
        raise ValueError(f"unexpected ticket categories in the controls table: {sorted(unknown)}")
    _require_unique(model, ["code", "category"], "controls table")
    model["group"] = tariff_group_of(model["category"])

    srv = srv[(srv["resolution"] == "tariff_group") & (srv["level"] == "kreis")]
    _require_unique(srv, ["code", "category"], "SrV table")
    srv_codes = set(srv["code"])
    missing = srv_codes - set(model["code"])
    if missing or not srv_codes:
        raise ValueError(f"SrV Kreise without model rows: {sorted(missing)} (SrV Kreise: {sorted(srv_codes)})")
    LOGGER.info("comparing %d Kreise; in the model but not in the SrV: %s",
                len(srv_codes), sorted(set(model["code"]) - srv_codes))

    counts = (model[model["code"].isin(srv_codes)]
              .groupby(["code", "group"])[["synthetic_count", "target_count"]].sum()
              .rename(columns={"synthetic_count": "model", "target_count": "mid"}))
    shares = srv.rename(columns={"category": "group"}).set_index(["code", "group"])
    table = counts.join(shares[["share", "n_category"]], how="outer")
    if table.isna().any().any():
        raise ValueError("model and SrV do not cover the same Kreis x group cells")
    persons = table.groupby("code")["model"].transform("sum")
    table["srv"] = table["share"] * persons
    table = table[["model", "mid", "srv", "n_category"]].reset_index()

    region = table.groupby("group", as_index=False)[["model", "mid", "srv", "n_category"]].sum()
    table = pd.concat([region.assign(code=REGION_CODE), table], ignore_index=True)
    totals = table.groupby("code")[["model", "mid", "srv"]].transform("sum")
    out = table[["code", "group"]].copy()
    out["model_persons_14plus"] = totals["model"].astype(int)
    for source in ("model", "mid", "srv"):
        out[f"{source}_pct"] = (100.0 * table[source] / totals[source]).round(2)
    out["model_minus_srv_pp"] = (out["model_pct"] - out["srv_pct"]).round(2)
    out["model_minus_mid_pp"] = (out["model_pct"] - out["mid_pct"]).round(2)
    out["srv_respondents_in_group"] = table["n_category"].astype(int)
    out["group"] = pd.Categorical(out["group"], GROUPS, ordered=True)
    out["_region_first"] = out["code"] != REGION_CODE
    return (out.sort_values(["_region_first", "code", "group"])
            .drop(columns="_region_first").reset_index(drop=True))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--controls-long", type=Path, required=True,
                        help="controls_long.csv of a run's population validation")
    parser.add_argument("--srv-table", type=Path, default=SRV_TABLE_DEFAULT)
    parser.add_argument("--out", type=Path, required=True, help="output CSV")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s [%(name)s] %(message)s")

    result = compare(pd.read_csv(args.controls_long, dtype={"geo_id": str}),
                     pd.read_csv(args.srv_table, comment="#", dtype={"code": str}))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    result.to_csv(args.out, index=False, lineterminator="\n")
    LOGGER.info("wrote %s", args.out)
    print(result.to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
