"""Measure how own-workplace targets would have to be set so the FINISHED day meets SrV (#419).

PopulationSim controls the share of assigned diaries with a work trip and with a visit to
the own workplace. Its targets are SrV rates of the finished day (Tue-Thu, among present
persons), but they are applied to the diaries BEFORE the day rules: general and
long-distance absence and the home-office replacement days (ADR-0255). This read-only
script measures, on one trusted 100 % archive, the transitions of the SAME persons from
the assigned diary to the finished day and derives candidate target rules from them.

Three sub-commands, each writing aggregate JSON only (no person rows):

``srv``    local, on the SrV delivery: shares of own-workplace visits, business-only work
           days and any work trip by employment group, among present persons and including
           the absent, both weightings, with household-clustered standard errors. The shares
           are cross-checked against ``summarise_own_work_srv`` and released only where that
           function releases them.
``model``  on the server, on one archive: the same shares per stage (seed diary, assigned
           plan, after absence, finished day before portal clipping) for four universes,
           the own-visit and business-only transitions to the finished day, and the
           full-time workplace share by assigned commute-distance class. Every released
           count family passes the household support rule of ``home_office_own_work``.
``rules``  local, from the two JSON files: decomposition of the gap per group and the
           computed effect of three candidate target rules.

Only actual replacements count as a loss: a home-office day that the assigned diary already
held (``commute_day_state == "home"`` without an executed donor) is unchanged by the rule and
never counted, so the home-office effect is not corrected twice.
"""

from __future__ import annotations

import argparse
import json
import runpy
from pathlib import Path

import numpy as np
import pandas as pd

GROUPS = ("employed", "full_time", "part_time", "marginal", "apprentice")
WEIGHT_COLUMNS = {"school_corrected": "weight", "plain": "weight_plain"}
TUE_THU_KERNWO = 2


# --------------------------------------------------------------------------------------
# SrV
# --------------------------------------------------------------------------------------

def _clustered_share(flag: pd.Series, weight: pd.Series, households: pd.Series) -> tuple[float, float]:
    """Weighted share with a household-clustered linearisation standard error (fixed weights)."""
    keep = weight.gt(0)
    flag, weight, households = flag[keep].astype(float), weight[keep], households[keep]
    w = weight / weight.sum()
    rate = float((flag * w).sum())
    scores = ((flag - rate) * w).groupby(households).sum()
    g = len(scores)
    se = float(np.linalg.norm(scores) * np.sqrt(g / (g - 1))) if g > 1 else float("nan")
    return rate, se


def _load_srv(raw_dir: Path):
    from braunschweig.analysis.synthesis import home_office_references as refs

    school = refs.school
    persons = school.read_srv_persons(raw_dir, refs_factors())
    answers = pd.read_csv(raw_dir / school.PERSONS_FILE,
                          usecols=refs._PERSON_KEY + ["V_WOHNUNG_HO", "STICHTAG_WTAG"], **school.CSV_READ_KWARGS)
    described = persons.merge(answers, on=refs._PERSON_KEY, how="left", validate="1:1")
    trips = pd.read_csv(raw_dir / refs._TRIPS_FILE, usecols=refs._PERSON_KEY + ["V_ZWECK", "E_ZWECK_9"],
                        **school.CSV_READ_KWARGS)
    households = pd.read_csv(raw_dir / school.HOUSEHOLDS_FILE, usecols=["HHNR", "AGS"], **school.CSV_READ_KWARGS)
    return described, trips, households


def refs_factors() -> Path:
    from scripts.audit_home_office import FACTORS

    return FACTORS


def srv_measure(raw_dir: Path) -> dict:
    """Reproduce the membership of ``summarise_own_work_srv`` and add standard errors."""
    from braunschweig.analysis.synthesis import home_office_own_work as own_work
    from braunschweig.calibration import srv_participation_universe as participation
    from braunschweig.calibration import srv_work_participation as work
    from braunschweig.calibration.srv_distance_targets import ZGB_KREISE, _ags8

    persons, trips, households = _load_srv(raw_dir)
    published = own_work.summarise_own_work_srv(persons, trips, households)
    weights = persons[list(WEIGHT_COLUMNS.values())]
    valid = np.isfinite(weights) & weights.ge(0)
    core = persons.loc[valid.all(axis=1) & persons.MITTL_WERKTAG.eq(work.AVERAGE_WEEKDAY)
                       & persons.STICHTAG_WTAG.isin([2, 3, 4])].reset_index(drop=True)
    core["pid"] = participation._person_ids(core)
    core["status"] = pd.to_numeric(core.V_ERW, errors="coerce").map(own_work.SRV_STATUSES)
    direct = trips[["HHNR", "PNR", "V_ZWECK"]].rename(columns={"V_ZWECK": "E_ZWECK_9"})
    own_ids, _ = participation.persons_with_purpose(direct, {work.WORK_TRIP_PURPOSE})
    broad_ids, _ = participation.persons_with_purpose(trips, participation.WORK_E_ZWECK_9)
    universe, _ = participation.prepare_universe_persons(
        core.assign(GEWICHT_P_ZENSUS=core.weight_plain)[participation.PERSON_COLUMNS], households)
    present_ids = universe.loc[universe.employed.fillna(False) & universe.age.ge(participation.MIN_AGE_WORK), "pid"]
    areas = households.set_index("HHNR", verify_integrity=True).AGS
    covered = core.HHNR.map(_ags8(areas)).str[:5].isin(ZGB_KREISE)
    age = pd.to_numeric(core.V_ALTER, errors="coerce")
    populations = {
        "present": (core.pid.isin(present_ids), own_work.STATUS_14PLUS, ("own", "business_only", "any_work")),
        "incl_absent": (covered & age.ge(participation.MIN_AGE_WORK) & core.status.notna(),
                        own_work.STATUS_14PLUS_DAY, ("own",)),
    }
    own = core.pid.isin(own_ids)
    broad = core.pid.isin(broad_ids)
    flags = {"own": own, "business_only": broad & ~own, "any_work": own | broad}
    status = core.status.fillna("other_employed")
    rows = []
    for population, (members, name, measures) in populations.items():
        for group, in_group in own_work._status_members(status):
            if group not in GROUPS:
                continue
            for variant, column in WEIGHT_COLUMNS.items():
                ref = published.loc[published.population.eq(name) & published.status.eq(group)
                                    & published.weight_variant.eq(variant)]
                if len(ref) != 1:
                    raise ValueError(f"missing SrV reference row {population}/{group}/{variant}")
                ref = ref.iloc[0]
                row = dict(population=population, group=group, weight_variant=variant,
                           reference_state=ref.reference_state)
                if ref.reference_state == "available":
                    sel = members & in_group
                    row["n_persons"] = int(sel.sum())
                    for measure in measures:
                        rate, se = _clustered_share(flags[measure][sel], core.loc[sel, column], core.loc[sel, "HHNR"])
                        row[measure], row[measure + "_se"] = rate, se
                    if abs(row["own"] - ref.own_share) > 1e-12:
                        raise ValueError(f"own share differs from summarise_own_work_srv for {population}/{group}")
                    if "business_only" in row and abs(row["business_only"] - ref.business_only_share) > 1e-12:
                        raise ValueError(f"business share differs from summarise_own_work_srv for {group}")
                rows.append(row)
    return {"source": "SrV 2023 delivery, STICHTAG Tue-Thu, average weekday", "rows": rows}


# --------------------------------------------------------------------------------------
# Model archive
# --------------------------------------------------------------------------------------

DAY_STATES = ("own", "business_only", "mobile_no_work", "no_trip", "absent")


def _day_state(own, business, travel, absent):
    """Finished-day state; absence wins, then own visit, business-only, any other travel."""
    return pd.Series(np.select([absent, own, business, travel],
                               ["absent", "own", "business_only", "mobile_no_work"], default="no_trip"),
                     index=own.index)


def model_people(run_root: Path, reference: Path) -> tuple[pd.DataFrame, dict]:
    """One row per resident aged 14+ in the four employment groups, with stage flags."""
    from braunschweig.analysis.synthesis import home_office_archive as archive
    from braunschweig.analysis.synthesis import home_office_own_work as work

    package = json.loads(reference.read_text(encoding="utf-8"))
    municipalities = set(package["municipalities"])
    data = archive.read_archive(run_root, resident_stages=True, own_work_by_status=True)
    decision = runpy.run_path("docs/runs/artifacts/own-work-four-status-100pct-2026-12-16/decision.py")
    decision["verify_resident_changes"](data, run_root)
    own = data["own_work"]
    people = own["people"].set_index("person_id", verify_integrity=True)
    cache = run_root / "cache"
    meta = json.loads((cache / "pipeline.json").read_text(encoding="utf-8"))
    keys = data["provenance"]["stages"]
    state = archive._load_stage(cache, keys[archive.COMMUTE + "state_stage"]["key"], meta)
    stats = meta[keys[archive.COMMUTE + "trips_day_stage"]["key"]]["info"]["commute_day_trips_diagnostics"]["diagnostics"]
    states = archive.executed_states(own["people"], state["states"], stats).set_index("person_id")
    people["replaced"] = people.index.isin(states.index[states.donor_id.notna()])
    stages = work._stages(people, own["before"], own["day"], own["final"])
    flags = {}
    for name in ("seed_diary", work.PRE, work.DAY):
        flags[name + "_own"] = stages[name]["own"]
        flags[name + "_business_only"] = stages[name]["business_only"]
    day = own["day"].set_index("person_id", verify_integrity=True).reindex(people.index)
    if day.any_travel.isna().any():
        raise ValueError("missing day travel flags")
    p = people.assign(**flags)
    p["day_travel"] = day.any_travel.astype(bool)
    p["absent"] = p.day_absence_state.ne("present") | p.commute_day_state.eq("absent").fillna(False)
    p["group"] = p.employment_status.map(work.STATUSES)
    p = p.loc[p.age.ge(work.participation.MIN_AGE_WORK) & p.group.notna()].copy()
    p["area44"] = p.home_ags.isin(municipalities)
    p["tue_thu"] = p.original_kernwo.eq(TUE_THU_KERNWO)
    if p[["original_kernwo", "home_ags", *work.SUPPORTS]].isna().any().any():
        raise ValueError("incomplete cohort fields")
    p["day_state"] = _day_state(p[work.DAY + "_own"], p[work.DAY + "_business_only"], p.day_travel, p.absent)
    unexplained = p[work.PRE + "_own"] & ~p.absent & ~p.replaced & ~p[work.DAY + "_own"]
    if unexplained.any():
        raise ValueError("own visit lost outside absence and executed replacement")
    resident = data["people"].set_index("person_id")
    p["distance_bin"] = resident.distance_bin.reindex(p.index)
    p["mechanism_eligible"] = resident.mechanism_eligible.reindex(p.index)
    provenance = {k: data["provenance"][k] for k in ("run", "revision", "seed", "stages", "own_work_control")}
    popsim_config = meta[keys[archive.POPSIM_STAGE]["key"]]["config"]
    provenance["own_work_weekday_split"] = {
        name: popsim_config.get(archive.POPSIM + name, "absent") for name in SPLIT_SWITCHES}
    ledger = pd.DataFrame(state["diagnostics"]["home_office_by_distance"])
    provenance["day_rule_checks"] = {
        "children_with_absent_escorter": int(stats["n_children_with_absent_escorter"]),
        "home_unmatched": int(stats["n_home_unmatched"]),
        "home_office_classes": int(len(ledger)),
        "home_office_classes_met": int(ledger.target.eq(ledger.matched_home + ledger.inherited_home).sum()),
        "protected_shift_home_after": int(state["diagnostics"]["protected_shift_home_after"]),
        "home_diaries_introducing_shift_at_shift_site":
            int(state["diagnostics"]["home_diaries_introducing_shift_at_shift_site"]),
    }
    return p, provenance


def _released(frame: pd.DataFrame, cells: dict) -> dict | None:
    from braunschweig.analysis.synthesis import home_office_own_work as work

    base = pd.Series(True, index=frame.index)
    supports = [frame[f] for f in work.SUPPORTS]
    if frame.empty or not work._published(base, {k: v for k, v in cells.items()}, supports):
        return None
    return {k: int(v.sum()) for k, v in cells.items()}


UNIVERSES = {
    "area44_tue_thu": lambda p: p.area44 & p.tue_thu,
    "area44_mon_fri": lambda p: p.area44,
    "area44_mon_fri_without_tue_thu": lambda p: p.area44 & ~p.tue_thu,
    "kreise8_tue_thu": lambda p: p.tue_thu,
    "kreise8_mon_fri": lambda p: pd.Series(True, index=p.index),
    "kreise8_mon_fri_without_tue_thu": lambda p: ~p.tue_thu,
}


def model_measure(p: pd.DataFrame) -> dict:
    rows = []
    for universe, select in UNIVERSES.items():
        u = p.loc[select(p)]
        for group in GROUPS:
            g = u if group == "employed" else u.loc[u.group.eq(group)]
            present = ~g.absent
            pre_own, pre_bus = g["pre_day_own"], g["pre_day_business_only"]
            row = dict(universe=universe, group=group)
            row["shares_all"] = _released(g, {
                "seed_own": g.seed_diary_own, "pre_own": pre_own, "pre_business_only": pre_bus,
                "absent": g.absent, "day_own": g.diary_change_own,
                "day_business_only": g.diary_change_business_only})
            gp = g.loc[present]
            row["shares_present"] = _released(gp, {
                "pre_own": gp.pre_day_own, "pre_business_only": gp.pre_day_business_only,
                "day_own": gp.diary_change_own, "day_business_only": gp.diary_change_business_only,
                "day_no_trip": gp.day_state.eq("no_trip")})
            for origin, mask in (("own", pre_own), ("business_only", pre_bus & ~pre_own)):
                o = g.loc[mask]
                cells = {
                    "kept": ~o.absent & ~o.replaced & o.day_state.eq(origin),
                    "lost_to_absence": o.absent,
                    **{f"replaced_to_{s}": o.replaced & o.day_state.eq(s) for s in DAY_STATES[:4]},
                }
                row[f"transitions_from_{origin}"] = _released(o, cells)
            # Gains through replacement: diary without own visit, finished day with one.
            o = g.loc[~pre_own & present]
            row["replaced_gain_own"] = _released(o, {"gain": o.replaced & o.diary_change_own,
                                                     "replaced": o.replaced})
            n = len(g)
            row["n"] = n if row["shares_all"] is not None else None
            row["n_present"] = int(present.sum()) if row["shares_present"] is not None else None
            rows.append(row)
    return {"rows": rows, "distance_guard": distance_guard(p), "donor_guard": donor_guard(p)}


def donor_guard(p: pd.DataFrame) -> dict:
    """Distinct and effective number of donor households behind full-time workplace days.

    Present full-time residents of the eight districts with an own visit on the finished day,
    keyed by the household of the diary they finally carry (``effective_household``). The
    effective number is 1 / sum(share^2) over those households: it falls when the workplace
    days concentrate on fewer donors, even at an unchanged distinct count.
    """
    days = p.loc[p.group.eq("full_time") & ~p.absent & p.diary_change_own, "effective_household"]
    shares = days.value_counts(normalize=True)
    return {"persons": int(len(days)), "distinct_households": int(len(shares)),
            "effective_households": float(1 / shares.pow(2).sum())}


def distance_guard(p: pd.DataFrame) -> list[dict]:
    """Full-time present residents: finished-day own-visit share by assigned distance class."""
    out = []
    ft = p.loc[p.group.eq("full_time") & ~p.absent]
    eligible = ft.mechanism_eligible.astype("boolean").fillna(False).map(
        {True: "donor_answered", False: "donor_not_answered"})
    bins = ft.distance_bin.astype("string").fillna("none")
    for (answered, distance), g in ft.groupby([eligible, bins], sort=True):
        counts = _released(g, {"pre_own": g.pre_day_own, "day_own": g.diary_change_own, "replaced": g.replaced})
        out.append(dict(donor=answered, distance_class=distance, n=len(g) if counts else None, counts=counts))
    for distance, g in ft.groupby(bins, sort=True):
        counts = _released(g, {"pre_own": g.pre_day_own, "day_own": g.diary_change_own, "replaced": g.replaced})
        out.append(dict(donor="all", distance_class=distance, n=len(g) if counts else None, counts=counts))
    return out


# --------------------------------------------------------------------------------------
# Rules
# --------------------------------------------------------------------------------------

def _share(row, block, key, denominator):
    counts = row.get(block)
    return None if counts is None or not row.get(denominator) else counts[key] / row[denominator]


def rules(srv: dict, model: dict, variant: str = "school_corrected") -> pd.DataFrame:
    """Decompose the gap per group and compute three candidate target rules.

    t      share of assigned diaries with an own visit, all eight districts, Mon-Fri, all
           persons (PopulationSim universe; equals the unsplit target up to the control
           tolerance, which holds only on a run solved without the weekday split)
    p_tt   same share among the present, comparison universe (44 municipalities, Tue-Thu)
    d_tt   finished-day share among the present, comparison universe
    rho    share of own-visit diaries of present persons lost to an executed replacement
    s      SrV own-visit share among the present (Tue-Thu)

    (a) gross up by the measured replacement loss only: t_a = t / (1 - rho_all),
        predicted d_tt_a = d_tt * t_a / t (proportional scaling of the diary share).
    (b) split by diary weekday group: Tue-Thu diaries t_b = s / (1 - rho_tt), Mon/Fri
        diaries keep their current level (ASSUMPTION: no regional Mon/Fri reference).
    (c) one empirical calibration factor k = s / d_tt per group: t_c = t * k.
    """
    rows = {(r["universe"], r["group"]): r for r in model["rows"]}
    ref = {(r["population"], r["group"]): r for r in srv["rows"] if r["weight_variant"] == variant}
    out = []
    for group in GROUPS:
        all8, tt = rows[("kreise8_mon_fri", group)], rows[("area44_tue_thu", group)]
        mf44 = rows[("area44_mon_fri", group)]
        rest44 = rows[("area44_mon_fri_without_tue_thu", group)]
        s_row = ref.get(("present", group), {})
        s = s_row.get("own")
        res = dict(group=group, srv_present=s, srv_present_se=s_row.get("own_se"),
                   srv_incl_absent=ref.get(("incl_absent", group), {}).get("own"))
        res["t"] = _share(all8, "shares_all", "pre_own", "n")
        res["pre_tt_all"] = _share(tt, "shares_all", "pre_own", "n")
        res["p_tt"] = _share(tt, "shares_present", "pre_own", "n_present")
        res["d_tt"] = _share(tt, "shares_present", "day_own", "n_present")
        res["d_tt_incl_absent"] = _share(tt, "shares_all", "day_own", "n")
        res["d_mf44"] = _share(mf44, "shares_present", "day_own", "n_present")
        res["d_rest44"] = _share(rest44, "shares_present", "day_own", "n_present")

        def rho(row):
            trans = row.get("transitions_from_own")
            if trans is None:
                return None
            lost = sum(v for k, v in trans.items() if k.startswith("replaced_to_") and k != "replaced_to_own")
            present = sum(v for k, v in trans.items() if k != "lost_to_absence")
            return lost / present if present else None

        res["rho_all"], res["rho_tt"] = rho(all8), rho(tt)
        if None in (s, res["t"], res["d_tt"], res["rho_all"], res["rho_tt"], res["d_mf44"]):
            out.append(res)
            continue
        res["gap"] = res["d_tt"] - s
        res["replacement_loss_points"] = res["p_tt"] * res["rho_tt"]
        res["head_start_points"] = res["p_tt"] - s
        res["t_a"] = res["t"] / (1 - res["rho_all"])
        res["d_tt_a"] = res["d_tt"] * res["t_a"] / res["t"]
        res["d_mf44_a"] = res["d_mf44"] * res["t_a"] / res["t"]
        res["t_b_tue_thu"] = s / (1 - res["rho_tt"])
        res["d_tt_b"] = s
        n_tt, n_rest = tt["n_present"], rest44["n_present"]
        res["d_mf44_b"] = (n_tt * s + n_rest * res["d_rest44"]) / (n_tt + n_rest) if None not in (n_tt, n_rest) else None
        res["k"] = s / res["d_tt"]
        res["t_c"] = res["t"] * res["k"]
        res["d_tt_c"] = s
        res["d_mf44_c"] = res["d_mf44"] * res["k"]
        out.append(res)
    return pd.DataFrame(out)


def net_replacement_loss(row: dict) -> float | None:
    """Net drop of the own-visit share of the present, from the assigned diary to the finished day.

    The loss for a group whose transition cells are withheld for disclosure: it needs only the two released totals.
    Among present persons an own visit changes only by an executed replacement (``model_people`` raises otherwise),
    so it differs from the transition loss only by replacements that gain a visit.
    """
    before = _share(row, "shares_present", "pre_own", "n_present")
    after = _share(row, "shares_present", "day_own", "n_present")
    return None if not before or after is None else 1 - after / before


FACTOR_STATUSES = {"vollzeit": "full_time", "teilzeit": "part_time"}
#: The PopulationSim switches that split the own-work targets by weekday. The factors are defined
#: against the UNSPLIT target, so a run solved with a split cannot give them: its Mon-Fri diary share
#: is the mean of the split targets, and factors measured on it would drift (ADR-0272).
SPLIT_SWITCHES = ("own_work_weekday_loss_split", "own_work_weekday_loss_split_apprentices")
#: Archive of test state F, on which the committed factors were measured.
F_ARCHIVE_RUN = "variant-e-absence"
F_CAVEAT = """\
# CAVEAT (ADR-0272): measured on test state F, before main moved part of the out-commuters to nearer
#   workplaces (PR 841); the replacement loss grows with commute distance (ADR-0255), so it is probably
#   slightly too large for production. Keeping these factors requires re-measuring them with this
#   script on the first production-state run with both weekday-split switches off.
"""


def check_unsplit_run(provenance: dict) -> None:
    """Refuse a model measurement whose PopulationSim solve used a weekday split.

    Older archives predate the switches; they record ``"absent"`` and count as unsplit.
    """
    switches = provenance.get("own_work_weekday_split")
    if switches is None:
        raise ValueError("model output lacks the weekday-split switches; re-run the model sub-command")
    on = [name for name, value in switches.items() if value not in ("absent", False, "false", "off")]
    if on:
        raise ValueError(f"the measured run solved with {on} on; the factors need a run with both weekday-split "
                         "switches off (ADR-0272)")


def weekday_factors(srv: dict, model: dict, variant: str = "school_corrected") -> pd.DataFrame:
    """The two factors of rule b per split main status, with every input they are built from.

    factor_tue_thu = (s / (1 - rho_tt)) / t   Tue-Thu diaries: SrV share grossed up by the
                                               measured replacement loss of their own visits
    factor_mon_fri = e / t                    Mon/Fri diaries keep their measured level
                                               (ASSUMPTION: no regional Mon/Fri reference)

    s: SrV own share among the present, Tue-Thu (``variant`` weighting); rho_tt: own visits of
    present persons lost to an executed replacement, 44 SrV municipalities, Tue-Thu diaries, or the net
    drop (:func:`net_replacement_loss`) where the transition cells of the group are not released;
    ``replacement_loss_source`` names which;
    t: assigned-diary own share, all eight districts, Mon-Fri, all persons (PopulationSim
    universe of the unsplit target); e: the same for Mon/Fri diaries only. Raises when an input
    is not released.
    """
    frame = rules(srv, model, variant).set_index("group")
    rows = {(r["universe"], r["group"]): r for r in model["rows"]}
    out = []
    for status, group in FACTOR_STATUSES.items():
        r = frame.loc[group]
        edge = _share(rows[("kreise8_mon_fri_without_tue_thu", group)], "shares_all", "pre_own", "n")
        loss, source = r.rho_tt, "transitions"
        if loss is None or not np.isfinite(loss):
            loss, source = net_replacement_loss(rows[("area44_tue_thu", group)]), "net_drop"
            print(f"weekday factors: transition cells of {group} withheld, replacement loss from the net drop")
        inputs = dict(srv_own_present_tue_thu=r.srv_present, replacement_loss_tue_thu=loss,
                      diary_own_mon_fri=r.t, diary_own_mon_fri_only=edge)
        if any(v is None or not np.isfinite(v) for v in inputs.values()):
            raise ValueError(f"weekday factors: unreleased or missing input for {group}: {inputs}")
        out.append(dict(employment_status=status,
                        factor_tue_thu=inputs["srv_own_present_tue_thu"]
                        / (1 - inputs["replacement_loss_tue_thu"]) / inputs["diary_own_mon_fri"],
                        factor_mon_fri=edge / inputs["diary_own_mon_fri"], **inputs,
                        replacement_loss_source=source))
    return pd.DataFrame(out)


POOLED_SRV_TABLE = Path("eqasim-data/data/braunschweig/srv/srv2023_own_work_by_status_by_kreis.csv")


def apprentice_weekday_factors(model: dict, pooled_table: Path = POOLED_SRV_TABLE) -> pd.DataFrame:
    """Rule b factors for apprentices, with every input.

    SrV releases no own-visit rate among the present for apprentices alone, so the Tue-Thu target
    takes the pooled rate of marginal workers and apprentices (region row ``other_employed``,
    school-corrected, of the committed SrV table) -- the rate the unsplit target already applies
    to apprentices (ASSUMPTION: apprentices visit like the pool). The replacement loss is the net
    drop of the present apprentices' own share from the assigned diary to the finished day (44
    municipalities, Tue-Thu); the transition cells themselves are not released for this group.
    The Mon/Fri-only diary share is derived from the released all-day and Tue-Thu cells.
    """
    table = pd.read_csv(pooled_table, comment="#", dtype={"code": str})
    pooled = table.loc[table.code.eq("03ZGB") & table.level.eq("total") & table.status.eq("other_employed")
                       & table.weight_variant.eq("school_corrected"), "p_own"]
    if len(pooled) != 1 or not np.isfinite(pooled.iloc[0]):
        raise ValueError(f"apprentice factors: no pooled regional own rate in {pooled_table}")
    rows = {(r["universe"], r["group"]): r for r in model["rows"]}
    tt, every, tt8 = (rows[(u, "apprentice")] for u in ("area44_tue_thu", "kreise8_mon_fri", "kreise8_tue_thu"))
    loss = net_replacement_loss(tt)
    t = _share(every, "shares_all", "pre_own", "n")
    if None in (loss, t) or tt8.get("shares_all") is None:
        raise ValueError("apprentice factors: unreleased input")
    n_edge = every["n"] - tt8["n"]
    edge = (every["shares_all"]["pre_own"] - tt8["shares_all"]["pre_own"]) / n_edge
    s = float(pooled.iloc[0])
    return pd.DataFrame([dict(employment_status="in_ausbildung", factor_tue_thu=s / (1 - loss) / t,
                              factor_mon_fri=edge / t, srv_own_present_tue_thu_pooled=s,
                              replacement_loss_tue_thu=loss, diary_own_mon_fri=t,
                              diary_own_mon_fri_only=edge)])


APPRENTICE_FACTOR_HEADER = """\
# Weekday factors of the apprentice own-workplace targets, #419 rule b apprentice extension
# (switch braunschweig.population.popsim.own_work_weekday_loss_split_apprentices).
# Built with scripts/measure_own_work_target_transitions.py factors --apprentices from the model
#   archive {run} (eqasim-bs {revision}, random_seed {seed}, own-work control {control}) and the
#   committed SrV table srv2023_own_work_by_status_by_kreis.csv (region other_employed, school-corrected).
# factor_tue_thu = srv_own_present_tue_thu_pooled / (1 - replacement_loss_tue_thu) / diary_own_mon_fri
#   (ASSUMPTION: apprentices visit like the pooled marginal and apprentice respondents; the loss is
#   the net drop of the present apprentices' own share, 44 municipalities, Tue-Thu)
# factor_mon_fri = diary_own_mon_fri_only / diary_own_mon_fri (ASSUMPTION: Mon/Fri diaries keep the
#   measured level; derived from the all-day and Tue-Thu cells, eight districts, all persons).
# A calibrated, not a validated, correction.
{caveat}"""


FACTOR_HEADER = """\
# Weekday factors of the own-workplace targets, #419 rule b (Feature Registry
# participation_universe_controls; switch braunschweig.population.popsim.own_work_weekday_loss_split).
# Built with scripts/measure_own_work_target_transitions.py factors from:
#   SrV 2023 delivery (srv sub-command), school-corrected weighting, Tue-Thu, present employed 14+;
#   model archive {run} (eqasim-bs {revision}, random_seed {seed}, own-work control {control}),
#   residents 14+ in the four employment groups, assigned diary (PopulationSim trips) to the
#   finished day before portal clipping; Tue-Thu = original MiD kernwo 2.
# factor_tue_thu = srv_own_present_tue_thu / (1 - replacement_loss_tue_thu) / diary_own_mon_fri
# factor_mon_fri = diary_own_mon_fri_only / diary_own_mon_fri (ASSUMPTION: Mon/Fri diaries keep
#   the measured level; there is no regional Mon/Fri reference).
# replacement_loss_source: transitions = own visits of present persons lost to a replacement day; net_drop = drop of
#   the own share of the present, where the transition cells of the group are withheld for disclosure.
# A calibrated, not a validated, correction: the SrV value carries its sampling error.
{caveat}"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("srv")
    a.add_argument("--srv-raw", type=Path, required=True)
    a.add_argument("--output", type=Path, required=True)
    b = sub.add_parser("model")
    b.add_argument("--run-root", type=Path, required=True)
    b.add_argument("--srv-reference", type=Path, required=True, help="Package with the 44 municipalities")
    b.add_argument("--output", type=Path, required=True)
    d = sub.add_parser("factors")
    d.add_argument("--srv", type=Path, required=True)
    d.add_argument("--model", type=Path, required=True)
    d.add_argument("--output", type=Path, required=True)
    d.add_argument("--apprentices", action="store_true", help="Write the apprentice extension table instead")
    c = sub.add_parser("rules")
    c.add_argument("--srv", type=Path, required=True)
    c.add_argument("--model", type=Path, required=True)
    c.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "srv":
        result = srv_measure(args.srv_raw)
    elif args.command == "model":
        people, provenance = model_people(args.run_root.resolve(), args.srv_reference)
        result = {"provenance": provenance, **model_measure(people)}
    elif args.command == "factors":
        srv, model = (json.loads(path.read_text(encoding="utf-8")) for path in (args.srv, args.model))
        prov = model["provenance"]
        check_unsplit_run(prov)
        header = (APPRENTICE_FACTOR_HEADER if args.apprentices else FACTOR_HEADER).format(
            run=prov["run"], revision=prov["revision"], seed=prov["seed"], control=prov["own_work_control"],
            caveat=F_CAVEAT if prov["run"] == F_ARCHIVE_RUN else "")
        table = apprentice_weekday_factors(model) if args.apprentices else weekday_factors(srv, model)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(header)
            table.to_csv(handle, index=False, lineterminator="\n", float_format="%.10f")
        return
    else:
        srv, model = (json.loads(path.read_text(encoding="utf-8")) for path in (args.srv, args.model))
        frames = {v: rules(srv, model, v) for v in WEIGHT_COLUMNS}
        result = {v: f.to_dict("records") for v, f in frames.items()}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=1, default=float, allow_nan=True) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
