"""
Build the blended per-Kreis control target tables (target2026_*) from the
committed MiD / SrV / LSN / KBA reference tables, per the 2026-07-08
control-sourcing rules (docs/superpowers/specs/, gitignored).

Attributes built:
- economic_status: MiD H4 x SrV rebuilt status, LSN mean-GdE register arbiter
  (rank agreement on high+very_high).
- number_of_cars {0,1,2,3+}: MiD H7 x SrV cars, ALWAYS mixed by sample size whatever
  their difference (ADR-0286; source "blend"); Wolfsburg and Gesamt are MiD. In the
  rural districts REGISTER_DISTRICTS (those where a car category of the two surveys
  differs by more than 5 points) the mean number of cars of the mix is then moved by
  REGISTER_WEIGHT of the way to the KBA private cars per census household
  (kba/derived/kba_private_cars_per_household.csv, column cars_per_household; "3 or
  more" counts as 3 cars in the mix, the register ratio and the tilt). Only the shares
  change (exponential tilt, tilt_to_mean), n_effective stays the sum of both samples;
  source "blend_register". ASSUMPTION: REGISTER_WEIGHT = 0.5 is a judgement, not
  estimated; the register ratio carries the state-wide conversion factor of the KBA table
  (private registrations are not the same as cars of households).
  ASSUMPTION: H7 carries no per-Kreis n; MiD precision weight uses the H4
  n_unweighted of the same Kreis (same survey households).
- has_ebike {yes,no}: SrV for the seven surveyed Kreise and the Gesamt row, no
  blending. Wolfsburg (not surveyed by SrV) = the SrV region share moved by the
  MiD H12.1 odds ratio of Wolfsburg to the MiD region without Wolfsburg
  (mid2023_H12_1.csv, households with at least one e-bike/pedelec,
  keine_angabe renormalized out; ADR-0205). It used the plain SrV region share
  before.
- number_of_bicycles {0..4+}: MiD H12.3 x SrV bikes, always mixed by sample size
  (ADR-0286); no register step.
- pt_ticket_group {deutschlandticket,other_flatrate,not_flatrate}: MiD P24.1 x SrV
  E_OEV_FK on a matched 14+ universe (issue #321); no arbiter -> disagreement shrinks
  MiD. The SrV half is srv2023_ticket_groups_14plus_by_kreis.csv, extracted at 14+ for
  this comparison; the older all-ages dticket table is not usable as a blend input.
- employment_status {vollzeit,teilzeit,geringfuegig,sonstiges,erwerbstaetig_unspec,
  in_ausbildung,nicht_erwerbstaetig}: MiD P9 x SrV V_ERW (feature #172); no arbiter
  -> disagreement shrinks MiD. Wolfsburg (03103, not covered by SrV) and Gesamt
  fall back to MiD automatically.
- pt_ticket_group4 {deutschlandticket,other_flatrate,never_pt,occasional_ticket}:
  four-group variant of pt_ticket_group (issue #329) that splits never_pt out of
  not_flatrate so the population balancer cannot trade never-PT persons into the
  city. MiD P24.1 x SrV E_OEV_FK on the matched 14+ universe, no arbiter ->
  disagreement shrinks MiD; the MiD no_answer (keine_angabe) mass is renormalized
  OUT of the blend inputs (structurally unproducible by the synthesis).

Outputs (committed): eqasim-data/data/braunschweig/targets/target2026_*.csv
with columns ars5,source,n_effective,<categories> (fractions, rows = 8 Kreise
+ Gesamt). These are FINAL targets: the kreis_attribute_control registry must
consume them with prior_n = 0 (blending/shrinkage already applied here).

Usage:
    python scripts/build_blended_kreis_targets.py [--data <eqasim-data/data/braunschweig>] [--out-dir <targets dir>]
"""

from __future__ import annotations

import argparse
import dataclasses
import logging
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from braunschweig.popsim.attributes import EMPLOYMENT_STATUS_BY_P_BKAT  # noqa: E402
from braunschweig.popsim.blended_targets import (  # noqa: E402
    BlendConfig, blend_kreis_target, leave_one_out, odds_transfer, tilt_to_mean)
from braunschweig.popsim.mid_p9 import mid_p9_employment_status_by_kreis  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
log = logging.getLogger("build_targets")

REPO = Path(__file__).resolve().parents[1]
DATA_DEFAULT = REPO / "eqasim-data" / "data" / "braunschweig"

STATUS_CATS = ["very_low", "low", "medium", "high", "very_high"]

# Class taxonomy imported from the source of truth (feature #172), never
# re-listed literally: vollzeit, teilzeit, geringfuegig, sonstiges,
# erwerbstaetig_unspec, in_ausbildung, nicht_erwerbstaetig (P_BKAT code order).
EMPLOYMENT_STATUS_CATS = list(EMPLOYMENT_STATUS_BY_P_BKAT.values())

# Districts whose mean number of cars is moved toward the KBA registrations (ADR-0286): the
# rural districts (code from 03151) in which a car category of MiD H7 and SrV differs by more
# than 5 points; a test recomputes this set from the committed survey tables.
REGISTER_DISTRICTS = ("03153", "03154", "03158")
# ASSUMPTION: half way between the survey mix and the register ratio; a judgement, not estimated.
REGISTER_WEIGHT = 0.5
CAR_COUNT_VALUES = (0, 1, 2, 3)  # "3 or more" counts as 3 cars
KBA_CARS_PER_HOUSEHOLD = Path("kba") / "derived" / "kba_private_cars_per_household.csv"

HEADER_COMMON = """\
# Blended per-Kreis control target, built by scripts/build_blended_kreis_targets.py
# from COMMITTED reference tables only (no raw microdata). Rules: two-survey
# agreement (<= {tol} pp per category) -> precision blend; disagreement with a
# register arbiter -> rank-agreement pick; disagreement without arbiter ->
# MiD shrunk toward Gesamt (lambda = {lam}); Wolfsburg (03103) and Gesamt
# always MiD{ebike_note}. Column `source` records the rule per row;
# shares are fractions summing to 1.
# CONSUMER NOTE: FINAL target - use with kreis_attribute_control prior_n = 0.
# ASSUMPTION (SrV side): stratified PSU design over selected municipalities;
# per-Kreis SrV inputs are assumption-grade (see srv2023_* headers).
"""

HEADER_CARS = f"""\
# Per-Kreis control target for the number of cars per household, built by
# scripts/build_blended_kreis_targets.py from COMMITTED reference tables only (no raw
# microdata). Rules (ADR-0286): MiD H7 and SrV 2023 are ALWAYS mixed by sample size,
# whatever their difference (source `blend`, n_effective = n_mid + n_srv); Wolfsburg (03103)
# and Gesamt are MiD. In {", ".join(REGISTER_DISTRICTS)} (rural districts where a car
# category of the two surveys differs by more than 5 points) the mean number of cars of the
# mix is moved by {REGISTER_WEIGHT} of the way to the KBA private cars per census household
# (kba_private_cars_per_household.csv, column cars_per_household; "3 or more" counts as 3
# cars) and the shares are tilted to that mean (source `blend_register`; n_effective unchanged).
# ASSUMPTION: the weight {REGISTER_WEIGHT} is a judgement, not estimated; the register ratio
# carries one state-wide conversion factor from private registrations to household cars.
# Shares are fractions summing to 1.
# CONSUMER NOTE: FINAL target - use with kreis_attribute_control prior_n = 0.
# ASSUMPTION (SrV side): stratified PSU design over selected municipalities;
# per-Kreis SrV inputs are assumption-grade (see srv2023_* headers).
"""

HEADER_BICYCLES = """\
# Per-Kreis control target for the number of bicycles per household, built by
# scripts/build_blended_kreis_targets.py from COMMITTED reference tables only (no raw
# microdata). Rule (ADR-0286): MiD H12.3 and SrV 2023 are ALWAYS mixed by sample size,
# whatever their difference (source `blend`, n_effective = n_mid + n_srv); Wolfsburg (03103)
# and Gesamt are MiD. No register step. Shares are fractions summing to 1.
# CONSUMER NOTE: FINAL target - use with kreis_attribute_control prior_n = 0.
# ASSUMPTION (SrV side): stratified PSU design over selected municipalities;
# per-Kreis SrV inputs are assumption-grade (see srv2023_* headers).
"""


def read_csv(path: Path, **kw) -> pd.DataFrame:
    if not path.exists():
        raise FileNotFoundError(f"required committed input missing: {path}")
    return pd.read_csv(path, comment="#", **kw)


def srv_kreis_rows(path: Path, rename: dict) -> pd.DataFrame:
    df = read_csv(path, dtype={"code": str})
    df = df[df["level"] == "kreis"].rename(columns=rename)
    return df[["code", "n_unweighted", *rename.values()]] if rename else df


def build_economic_status(data: Path, config: BlendConfig) -> pd.DataFrame:
    mid = read_csv(data / "mid" / "mid2023_H4_status_by_kreis.csv",
                   dtype={"ars5": str})
    mid["ars5"] = mid["ars5"].replace({"03ZGB": "Gesamt"})
    mid[STATUS_CATS] = mid[STATUS_CATS].astype(float) / 100.0  # row-% -> fractions
    srv = read_csv(data / "srv" / "srv2023_economic_status_by_kreis.csv",
                   dtype={"code": str})
    srv = srv[srv["level"] == "kreis"]
    lsn = read_csv(data / "lsn" / "lsn2022_income_tax_by_kreis.csv",
                   dtype={"ars5": str}).set_index("ars5")
    arbiter = lsn.loc[lsn.index != "03NDS", "mean_gde_eur"]
    return blend_kreis_target(
        mid[["ars5", "n_unweighted", *STATUS_CATS]],
        srv[["code", "n_unweighted", *STATUS_CATS]],
        STATUS_CATS, arbiter=arbiter,
        rank_score_columns=["high", "very_high"], config=config)


def number_of_cars_mix(data: Path, config: BlendConfig) -> pd.DataFrame:
    """MiD H7 x SrV cars mixed by sample size, before the register step (ADR-0286)."""
    cats = ["cars_0", "cars_1", "cars_2", "cars_3plus"]
    mid = read_csv(data / "mid" / "mid2023_H7_cars_by_kreis.csv",
                   dtype={"ars5": str}).rename(
        columns={"0": "cars_0", "1": "cars_1", "2": "cars_2", "3": "cars_3plus"})
    # ASSUMPTION: H7 has no n column; take the same-survey household n from H4.
    h4 = read_csv(data / "mid" / "mid2023_H4_status_by_kreis.csv",
                  dtype={"ars5": str})
    h4["ars5"] = h4["ars5"].replace({"03ZGB": "Gesamt"})
    mid = mid.merge(h4[["ars5", "n_unweighted"]], on="ars5", how="left")
    srv = srv_kreis_rows(data / "srv" / "srv2023_cars_by_kreis.csv", {})
    return blend_kreis_target(mid[["ars5", "n_unweighted", *cats]],
                              srv[["code", "n_unweighted", *cats]],
                              cats, config=dataclasses.replace(config, always_blend=True))


def build_number_of_cars(data: Path, config: BlendConfig) -> pd.DataFrame:
    """Number-of-cars target: both surveys mixed, then the register step (ADR-0286).

    In each register district the mean number of cars of the mix (3+ counted as 3) is moved
    by ``REGISTER_WEIGHT`` of the way to the KBA private cars per census household; the shares
    are tilted to the new mean (``tilt_to_mean``). Only the shares change: ``n_effective``
    keeps the sum of both samples. The districts and the weight are the module constants, not
    parameters, because the header of the written table states exactly these values.
    ``ValueError`` (there is no fallback to the mix) for a register district without a row in
    the register table, with a register value that is not finite and positive, or whose mix row
    is not a two-survey ``blend`` (a district without an SrV row would be tilted from MiD alone).
    """
    cats = ["cars_0", "cars_1", "cars_2", "cars_3plus"]
    frame = number_of_cars_mix(data, config)
    register = read_csv(data / KBA_CARS_PER_HOUSEHOLD, dtype={"ars5": str}).set_index("ars5")
    frame = frame.set_index("ars5")
    for ars5 in REGISTER_DISTRICTS:
        if ars5 not in register.index:
            raise ValueError(f"{KBA_CARS_PER_HOUSEHOLD} has no row for register district "
                             f"{ars5}; rebuild it from the KBA workbook.")
        if ars5 not in frame.index:
            raise ValueError(f"number_of_cars mix has no row for register district {ars5}.")
        if frame.loc[ars5, "source"] != "blend":
            raise ValueError(f"register district {ars5}: the mix row has source "
                             f"'{frame.loc[ars5, 'source']}', expected 'blend' (both surveys); "
                             "the register step would move one survey alone.")
        register_mean = float(register.loc[ars5, "cars_per_household"])
        if not np.isfinite(register_mean) or register_mean <= 0:
            raise ValueError(f"{KBA_CARS_PER_HOUSEHOLD} row {ars5}: cars_per_household = "
                             f"{register_mean} is not finite and positive.")
        shares = frame.loc[ars5, cats].to_numpy(dtype=float)
        mix_mean = float(shares @ np.asarray(CAR_COUNT_VALUES, dtype=float))
        target_mean = (1.0 - REGISTER_WEIGHT) * mix_mean + REGISTER_WEIGHT * register_mean
        frame.loc[ars5, cats] = tilt_to_mean(shares, CAR_COUNT_VALUES, target_mean)
        frame.loc[ars5, "source"] = "blend_register"
        log.info("number_of_cars register step %s: mix mean %.4f cars, register %.4f, "
                 "result %.4f (weight %.2f)", ars5, mix_mean, register_mean, target_mean,
                 REGISTER_WEIGHT)
    log.info("number_of_cars register step: %d of %d districts moved (%s)",
             len(REGISTER_DISTRICTS), len(frame) - 1, ", ".join(REGISTER_DISTRICTS))
    return frame.reset_index()


def build_number_of_bicycles(data: Path, config: BlendConfig) -> pd.DataFrame:
    """Number-of-bicycles target: MiD H12.3 x SrV bikes always mixed by sample size (ADR-0286)."""
    cats = ["bikes_0", "bikes_1", "bikes_2", "bikes_3", "bikes_4plus"]
    mid = read_csv(data / "mid" / "mid2023_H12_3_bikes_by_kreis.csv",
                   dtype={"ars5": str}).rename(
        columns={"0": "bikes_0", "1": "bikes_1", "2": "bikes_2",
                 "3": "bikes_3", "4": "bikes_4plus"})
    h4 = read_csv(data / "mid" / "mid2023_H4_status_by_kreis.csv",
                  dtype={"ars5": str})
    h4["ars5"] = h4["ars5"].replace({"03ZGB": "Gesamt"})
    mid = mid.merge(h4[["ars5", "n_unweighted"]], on="ars5", how="left")
    srv = srv_kreis_rows(data / "srv" / "srv2023_bikes_incl_ebikes_by_kreis.csv", {})
    return blend_kreis_target(mid[["ars5", "n_unweighted", *cats]],
                              srv[["code", "n_unweighted", *cats]],
                              cats, config=dataclasses.replace(config, always_blend=True))


def build_employment_status(data: Path, config: BlendConfig) -> pd.DataFrame:
    # mid_p9_employment_status_by_kreis expects the data_path ONE LEVEL ABOVE
    # `data` (it joins "braunschweig/mid/mid2023_P9.csv" itself), unlike the
    # other build_* helpers here, which already take the "braunschweig" dir.
    mid = mid_p9_employment_status_by_kreis(str(data.parent)).rename(
        columns={"code": "ars5"})
    srv = read_csv(data / "srv" / "srv2023_employment_status_by_kreis.csv",
                   dtype={"code": str})
    return blend_kreis_target(
        mid[["ars5", "n_unweighted", *EMPLOYMENT_STATUS_CATS]],
        srv[["code", "n_unweighted", *EMPLOYMENT_STATUS_CATS]],
        EMPLOYMENT_STATUS_CATS, config=config)


H12_1_COUNT_COLUMNS = ["ebikes_0", "ebikes_1", "ebikes_2", "ebikes_3", "ebikes_4plus"]


def _mid_h12_1_row(data: Path, ars5: str) -> pd.Series:
    mid = read_csv(data / "mid" / "mid2023_H12_1.csv", dtype={"ars5": str}).set_index("ars5")
    if ars5 not in mid.index:
        raise ValueError(f"mid2023_H12_1.csv has no row for {ars5}; regenerate it "
                         "with scripts/extract_mid_tables.py.")
    return mid.loc[ars5]


def mid_h12_1_ebike_share(data: Path, ars5: str) -> tuple[float, int]:
    """Share of households with at least one e-bike/pedelec in one row of MiD H12.1.

    ``ars5`` is a Kreis or ``03ZGB`` (the Gesamt row). Returns ``(share, n_unweighted)``. The
    printed row-% are integers; the keine_angabe mass is renormalized OUT (the seed's has_ebike
    is never "unknown"), so the share is (sum of the 1..4+ columns) / (sum of the 0..4+
    columns). Raises ``ValueError`` when the row is missing or has no answering households:
    there is no fallback.
    """
    row = _mid_h12_1_row(data, ars5)
    answered = float(sum(float(row[c]) for c in H12_1_COUNT_COLUMNS))
    if answered <= 0:
        raise ValueError(f"mid2023_H12_1.csv row {ars5}: no answering households "
                         f"(the 0..4+ columns sum to {answered}).")
    return (answered - float(row["ebikes_0"])) / answered, int(row["n_unweighted"])


def mid_h12_1_region_share_without(data: Path, ars5: str) -> float:
    """MiD H12.1 e-bike share of the region (Gesamt row) with one Kreis removed.

    The Kreis leaves by its weighted households (column ``n_weighted``), the weights the
    Gesamt row itself is built from.
    """
    gesamt_share, _ = mid_h12_1_ebike_share(data, "03ZGB")
    kreis_share, _ = mid_h12_1_ebike_share(data, ars5)
    return leave_one_out(gesamt_share, float(_mid_h12_1_row(data, "03ZGB")["n_weighted"]),
                         kreis_share, float(_mid_h12_1_row(data, ars5)["n_weighted"]))


def build_has_ebike(data: Path) -> pd.DataFrame:
    # SrV for the seven surveyed Kreise and Gesamt, no blending. Wolfsburg (not surveyed by
    # SrV) = the SrV region share moved by the MiD H12.1 odds ratio of Wolfsburg to the MiD
    # region without Wolfsburg -- the SrV region never holds Wolfsburg (ADR-0205).
    srv = read_csv(data / "srv" / "srv2023_ebike_household_by_kreis.csv",
                   dtype={"code": str})
    kreis = srv[srv["level"] == "kreis"]
    total = float(srv[srv["level"] == "total"]["share_hh_with_ebike"].iloc[0])
    total_n = int(srv[srv["level"] == "total"]["n_unweighted"].iloc[0])
    rows = [{"ars5": r["code"], "source": "srv",
             "n_effective": int(r["n_unweighted"]),
             "ebike_yes": float(r["share_hh_with_ebike"]),
             "ebike_no": 1.0 - float(r["share_hh_with_ebike"])}
            for _, r in kreis.iterrows()]
    mid_wob, wob_n = mid_h12_1_ebike_share(data, "03103")
    mid_region = mid_h12_1_region_share_without(data, "03103")
    wob_share = odds_transfer(total, mid_wob, mid_region)
    log.info("has_ebike: Wolfsburg (03103) = SrV region %.4f x MiD H12.1 odds ratio "
             "(Wolfsburg %.4f, region without Wolfsburg %.4f) -> ebike_yes %.4f; "
             "n_unweighted %d MiD households", total, mid_wob, mid_region, wob_share, wob_n)
    rows.append({"ars5": "03103", "source": "srv_region_total_mid_h12_1_odds",
                 "n_effective": wob_n, "ebike_yes": wob_share, "ebike_no": 1.0 - wob_share})
    rows.append({"ars5": "Gesamt", "source": "srv", "n_effective": total_n,
                 "ebike_yes": total, "ebike_no": 1.0 - total})
    return pd.DataFrame(rows)


def build_pt_ticket_group(data: Path, config: BlendConfig) -> pd.DataFrame:
    """Three-group PT ticket target: MiD P24.1 x SrV E_OEV_FK, no arbiter (issue #321).

    Both inputs are put on the SAME 14+ universe and the SAME three groups before blending;
    the SrV half comes from ``srv2023_ticket_groups_14plus_by_kreis.csv``, which the
    extractor builds at 14+ precisely for this comparison (the older
    ``srv2023_dticket_by_kreis.csv`` is all-ages and carries only one category, so it is
    NOT usable here).

    Measured 2026-08-18 on the matched universe: the two surveys agree closely on the
    simulation-relevant FLATRATE aggregate -- region 17.37% (SrV) vs 19.00% (MiD), i.e.
    1.63pp, and Braunschweig 25.65% vs 26.00%, i.e. 0.35pp -- while disagreeing per Kreis
    by up to 8pp (Goslar -7.99pp, Salzgitter -6.71pp, Helmstedt -6.09pp; Peine +2.56pp,
    Wolfenbuettel +2.87pp). That is exactly the configuration this blender exists for:
    precision blend where the two agree within the tolerance, MiD shrunk toward Gesamt
    where they disagree and no arbiter exists, MiD for Wolfsburg (no SrV coverage) and for
    the Gesamt row.

    ADR-0060 rejected an SrV PT-subscription CONTROL because E_OEV_FK is usage-conditional
    (asked of persons with PT use in the last 12 months). That objection stands for the
    ticket-type SHAPE, but the extraction keeps the non-users (code -8) in the universe as
    not_flatrate, which makes the FLATRATE construct comparable -- and the measured
    agreement above is the evidence. Using SrV as one half of a blend rather than as the
    target is the treatment every other per-Kreis target here gets.
    """
    from braunschweig.data.mid.reference_tables import (
        P24_RAW_COLUMN_BY_CATEGORY, PT_TICKET_CATEGORIES)
    from braunschweig.popsim.attributes import (
        PT_TICKET_DEUTSCHLANDTICKET, PT_TICKET_GROUPS, PT_TICKET_OTHER_FLATRATE)

    cats = list(PT_TICKET_GROUPS)
    mid_raw = read_csv(data / "mid" / "mid2023_P24_1.csv", dtype={"ars5": str})
    p24_cats = list(PT_TICKET_CATEGORIES)
    other = [c for c in p24_cats if c in PT_TICKET_OTHER_FLATRATE]
    rest = [c for c in p24_cats
            if c != PT_TICKET_DEUTSCHLANDTICKET and c not in PT_TICKET_OTHER_FLATRATE]
    # mid2023_P24_1.csv keeps the codebook-German raw column headers (the
    # raw-CSV boundary, see reference_tables.P24_RAW_COLUMN_BY_CATEGORY); every
    # read of a P24_TICKET_CATEGORIES category from this frame must go through
    # that mapping, never index the raw row by the English category directly
    # (issue #329 -- this exact KeyError class was found twice elsewhere).
    def _raw(row, category: str) -> float:
        return float(row[P24_RAW_COLUMN_BY_CATEGORY[category]])

    mid_rows = []
    for _, r in mid_raw.iterrows():
        total = float(sum(_raw(r, c) for c in p24_cats))
        if total <= 0:
            raise ValueError(f"build_pt_ticket_group: P24.1 row {r['ars5']} sums to {total}")
        mid_rows.append({
            "ars5": "Gesamt" if str(r["ars5"]) == "03ZGB" else str(r["ars5"]),
            "n_unweighted": int(r["n_unweighted"]),
            PT_TICKET_DEUTSCHLANDTICKET: _raw(r, PT_TICKET_DEUTSCHLANDTICKET) / total,
            "other_flatrate": sum(_raw(r, c) for c in other) / total,
            "not_flatrate": sum(_raw(r, c) for c in rest) / total,
        })
    mid = pd.DataFrame(mid_rows)

    srv = srv_kreis_rows(
        data / "srv" / "srv2023_ticket_groups_14plus_by_kreis.csv", {})
    return blend_kreis_target(mid[["ars5", "n_unweighted", *cats]],
                              srv[["code", "n_unweighted", *cats]],
                              cats, config=config)


def build_pt_ticket_group4(data: Path, config: BlendConfig) -> pd.DataFrame:
    """Four-group PT ticket target: MiD P24.1 x SrV E_OEV_FK, no arbiter (issue #329).

    Same construction as ``build_pt_ticket_group`` with two differences: never_pt is
    split out of not_flatrate on BOTH halves (on the MiD side via the raw never-PT
    codebook column, i.e. ``P24_RAW_COLUMN_BY_CATEGORY["never_pt"]`` -- the German
    header stays at the raw-CSV boundary in ``reference_tables``; SrV code -8),
    and the MiD no_answer (keine_angabe) mass is renormalized OUT -- the synthesis
    imputes MiD code 99 pool-proportionally and can never produce the category, so
    folding its mass into any group would fabricate bias. ASSUMPTION (recorded in
    the ADR and the CSV header): MiD never_pt is a ticket-question answer, SrV -8
    a usage-derived skip ("no PT use in the past 12 months") -- close constructs,
    not identical; region-level corroboration: SrV weighted never_pt 28.6%
    (unweighted respondent rate 33.1%) vs MiD 36%.
    """
    from braunschweig.data.mid.reference_tables import (
        P24_RAW_COLUMN_BY_CATEGORY, PT_TICKET_CATEGORIES)
    from braunschweig.popsim.attributes import (
        PT_TICKET_DEUTSCHLANDTICKET, PT_TICKET_GROUPS4, PT_TICKET_OTHER_FLATRATE)

    cats = list(PT_TICKET_GROUPS4)
    mid_raw = read_csv(data / "mid" / "mid2023_P24_1.csv", dtype={"ars5": str})
    p24_cats = list(PT_TICKET_CATEGORIES)
    other_flat = [c for c in p24_cats if c in PT_TICKET_OTHER_FLATRATE]
    occasional = [c for c in p24_cats
                  if c != PT_TICKET_DEUTSCHLANDTICKET
                  and c not in PT_TICKET_OTHER_FLATRATE
                  and c not in ("never_pt", "no_answer")]
    # mid2023_P24_1.csv keeps the codebook-German raw column headers (see
    # build_pt_ticket_group's _raw helper above for the same rationale, issue #329).
    def _raw(row, category: str) -> float:
        return float(row[P24_RAW_COLUMN_BY_CATEGORY[category]])

    mid_rows = []
    for _, r in mid_raw.iterrows():
        # Renormalize OUT the no_answer mass: the synthesis imputes MiD code 99
        # (keine_angabe) pool-proportionally over the OTHER categories and can
        # never itself produce this category, so it must not be blended in.
        total = float(sum(_raw(r, c) for c in p24_cats if c != "no_answer"))
        if total <= 0:
            raise ValueError(
                f"build_pt_ticket_group4: P24.1 row {r['ars5']} has zero mass "
                f"outside no_answer")
        mid_rows.append({
            "ars5": "Gesamt" if str(r["ars5"]) == "03ZGB" else str(r["ars5"]),
            "n_unweighted": int(r["n_unweighted"]),
            PT_TICKET_DEUTSCHLANDTICKET: _raw(r, PT_TICKET_DEUTSCHLANDTICKET) / total,
            "other_flatrate": sum(_raw(r, c) for c in other_flat) / total,
            "never_pt": _raw(r, "never_pt") / total,
            "occasional_ticket": sum(_raw(r, c) for c in occasional) / total,
        })
    mid = pd.DataFrame(mid_rows)

    srv = srv_kreis_rows(
        data / "srv" / "srv2023_ticket_groups4_14plus_by_kreis.csv", {})
    return blend_kreis_target(mid[["ars5", "n_unweighted", *cats]],
                              srv[["code", "n_unweighted", *cats]],
                              cats, config=config)


def write_target(df: pd.DataFrame, out_path: Path, config: BlendConfig,
                 ebike: bool = False, note: str = "", header: str = HEADER_COMMON) -> None:
    """Write one target table. ``note`` records a per-file exception to the common
    blending rules in the header, so a single-source file cannot be mistaken for a
    blended one (``ebike`` is the pre-existing shorthand for its own exception)."""
    if ebike:
        note = ("; EXCEPTION this file: no blending -- the seven surveyed Kreise "
                "and Gesamt are SrV, Wolfsburg is the SrV region share moved by the "
                "MiD H12.1 odds ratio of Wolfsburg to the MiD region without "
                "Wolfsburg (households with at least one e-bike/pedelec, keine_angabe "
                "renormalized out; ADR-0205)")
    header = header.format(tol=config.tolerance_pp,
                           lam=config.disagreement_shrink_lambda,
                           ebike_note=note)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        f.write(header)
        df.round(4).to_csv(f, index=False)
    log.info("wrote %s (%d rows; sources: %s)", out_path, len(df),
             df["source"].value_counts().to_dict())


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA_DEFAULT)
    parser.add_argument("--out-dir", type=Path,
                        default=DATA_DEFAULT / "targets")
    parser.add_argument("--tolerance-pp", type=float, default=5.0)
    parser.add_argument("--shrink-lambda", type=float, default=0.3)
    args = parser.parse_args(argv)
    config = BlendConfig(tolerance_pp=args.tolerance_pp,
                         disagreement_shrink_lambda=args.shrink_lambda)
    write_target(build_economic_status(args.data, config),
                 args.out_dir / "target2026_economic_status_by_kreis.csv", config)
    write_target(build_number_of_cars(args.data, config),
                 args.out_dir / "target2026_number_of_cars_by_kreis.csv", config,
                 header=HEADER_CARS)
    write_target(build_has_ebike(args.data),
                 args.out_dir / "target2026_has_ebike_by_kreis.csv", config,
                 ebike=True)
    write_target(build_number_of_bicycles(args.data, config),
                 args.out_dir / "target2026_number_of_bicycles_by_kreis.csv", config,
                 header=HEADER_BICYCLES)
    write_target(build_pt_ticket_group(args.data, config),
                 args.out_dir / "target2026_pt_ticket_group_by_kreis.csv", config,
                 note=("; NOTE this file: the SrV half is "
                       "srv2023_ticket_groups_14plus_by_kreis.csv (14+, matching MiD "
                       "P24.1's base) and NOT the all-ages srv2023_dticket_by_kreis.csv. "
                       "Non-PT-users (E_OEV_FK -8, ~a third of the SrV sample) count as "
                       "not_flatrate and Freifahrtberechtigung (code 60) likewise, so "
                       "both halves carry the same construct -- see ADR and the SrV "
                       "table header"))
    write_target(build_employment_status(args.data, config),
                 args.out_dir / "target2026_employment_status_by_kreis.csv", config)
    write_target(build_pt_ticket_group4(args.data, config),
                 args.out_dir / "target2026_pt_ticket_group4_by_kreis.csv", config,
                 note=("; NOTE this file: four-group variant of "
                       "target2026_pt_ticket_group (issue #329). never_pt = the raw "
                       "MiD never-PT column of P24.1 (see reference_tables."
                       "P24_RAW_COLUMN_BY_CATEGORY) x SrV E_OEV_FK -8 (usage-derived "
                       "skip; close but not identical constructs, see ADR); "
                       "Freifahrtberechtigung (SrV 60) counts as occasional_ticket; "
                       "the MiD no_answer mass is renormalized OUT (structurally "
                       "unproducible by the synthesis). FINAL target - prior_n = 0"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
