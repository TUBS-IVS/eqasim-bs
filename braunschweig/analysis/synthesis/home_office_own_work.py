"""Own-workplace arrivals by employment status in trusted resident plans."""

import numpy as np
import pandas as pd

from braunschweig.analysis.synthesis.home_office_report import _counts
from braunschweig.calibration import srv_participation_universe as participation
from braunschweig.calibration import srv_work_participation as work
from braunschweig.calibration.srv_distance_targets import WOLFSBURG_KREIS, ZGB_KREISE, _ags8
from braunschweig.popsim.attributes import EMPLOYED_EMPLOYMENT_STATUS_CLASSES

STATUS_14PLUS = "employment_status_14plus"
LEGACY = "employed_809"
CORE = "srv_covered_core"
PRE = "pre_day"
DAY = "diary_change"
WEIGHTS = {"school_corrected": "weight", "plain": "weight_plain"}
OUTCOMES = ("own", "business_only", "neither")
STATUSES = dict(zip(EMPLOYED_EMPLOYMENT_STATUS_CLASSES,
                    ("full_time", "part_time", "marginal", "apprentice")))
SRV_STATUSES = {9: "full_time", 10: "part_time", 11: "marginal", 8: "apprentice"}
SUPPORTS = ["original_household", "chain_household", "attribute_household", "effective_household"]
REFERENCE_FIELDS = ("population", "status", "weight_variant", "n_persons", "own_share",
                    "business_only_share", "reference_state")


def _partition(own, business):
    return {"own": own, "business_only": business & ~own, "neither": ~(own | business)}


def _stages(people, before, day, final):
    def flags(frame):
        data = frame.set_index("person_id", verify_integrity=True).reindex(people.index)
        if data[["own_arrival", "business_trip"]].isna().any().any():
            raise ValueError("Missing physical plan flags for residents")
        return data.own_arrival, data.business_trip

    own, business = flags(before)
    present = people.day_absence_state.eq("present")
    commute_present = present & ~people.commute_day_state.eq("absent").fillna(False)
    return {
        "seed_diary": _partition(people.seed_own_arrival, people.seed_business_trip),
        PRE: _partition(own, business),
        "after_general_absence": _partition(own & present, business & present),
        "after_long_distance_absence": _partition(own & commute_present, business & commute_present),
        DAY: _partition(*flags(day)),
        "portal": _partition(*flags(final)),
    }


def _published(base, cells, supports, gaps=()):
    return all(None not in _counts(base, cells, households, gaps).values()
               for households in supports)


def _stage_counts(stages, people, anchor, shared=None, joint=None):
    """Release the two measured stages first and check every inferable stage change."""
    if people.empty:
        return {stage: dict.fromkeys(OUTCOMES, 0) for stage in stages}
    base = pd.Series(True, index=people.index)
    populations = [base]
    if shared is not None and shared.any() and not shared.all():
        # Both core populations are reported. Protect their intersection and
        # their margins as well as either population's own outcomes.
        populations = [shared, ~shared]
    supports = [people[column] for column in SUPPORTS]
    priority = [anchor, DAY if anchor == PRE else PRE, "after_general_absence",
                "after_long_distance_absence", "seed_diary", "portal"]
    counts = {}
    for fields in [("own",), ("business_only", "neither")]:
        released = []
        for stage in priority:
            values = {name: stages[stage][name] for name in fields}
            if ((joint is not None and any(joint[stage][field] is None for field in fields))
                    or (len(fields) > 1 and counts[stage]["own"] is None)):
                # The two complementary counts would reveal the withheld own count.
                counts.setdefault(stage, {}).update(dict.fromkeys(fields))
                continue
            safe = True
            for members in populations:
                cells = {name: members & values[name] for name in fields}
                gaps = [(mask & members, prior[name] & members)
                        for prior in released for name, mask in values.items()]
                if not _published(members, cells, supports, gaps + [(b, a) for a, b in gaps]):
                    safe = False
                    break
            if safe:
                released.append(values)
            counts.setdefault(stage, {}).update({
                name: int(mask.sum()) if safe else None for name, mask in values.items()
            })
    return counts


def _status_members(status):
    yield "employed", status.notna() | status.isna()
    for name in (*STATUSES.values(), "other_employed"):
        yield name, status.eq(name)


def _protect_status_margins(rows):
    """Withhold another detail when a released total would expose the sole hidden count."""
    for stage_rows in rows.groupby("stage", sort=False).indices.values():
        levels = rows.iloc[stage_rows].set_index("status")
        detail = levels.drop(index="employed")
        for field in ("own", "business_only"):
            if pd.isna(levels.loc["employed", field]) or detail[field].isna().sum() != 1:
                continue
            sibling = detail.loc[detail[field].notna() & detail.denominator.gt(0)].index
            if len(sibling):
                position = stage_rows[levels.index.get_loc(sibling[-1])]
                fields = ["business_only", "neither"]
                if field == "own":
                    fields += ["denominator", "own"]
                rows.loc[rows.index[position], fields] = None
    return rows


def _selected_stages(stages, index):
    return {stage: {name: flags.loc[index] for name, flags in partition.items()}
            for stage, partition in stages.items()}


def _joint_core_disclosure(people, stages):
    """Choose one safe stage sequence on the people shared by both core populations."""
    status = people.employment_status.map(STATUSES).fillna("other_employed")
    policy = {}
    for label, members in _status_members(status):
        group = people.loc[members]
        # The existing SrV comparison also reports the completed workday.
        policy[label] = _stage_counts(_selected_stages(stages, group.index), group, DAY)
    return policy


def _aggregate(people, masks, scope, geography, population, joint, shared=None):
    anchor = PRE if population == STATUS_14PLUS else DAY
    rows = []
    status = people.employment_status.map(STATUSES).fillna("other_employed")
    for label, members in _status_members(status):
        group = people.loc[members]
        stages = _selected_stages(masks, group.index)
        within_shared = None if shared is None else shared.loc[group.index]
        counts = _stage_counts(stages, group, anchor, within_shared, joint[label])
        for stage in stages:
            values = counts[stage]
            rows.append({"stage": stage, "scope": scope, "geography": geography,
                         "population": population, "status": label, **values,
                         "denominator": len(group) if values["own"] is not None else None})
    return _protect_status_margins(pd.DataFrame(rows))


def _protect_overlapping_diagnostics(result, core, fields):
    """Keep withheld core counts out of geography and weekday sums."""
    withheld = core.loc[core[fields[0]].isna(), ["stage", "status"]]
    detail_stages = withheld.loc[withheld.status.ne("employed"), "stage"]
    total_stages = withheld.loc[withheld.status.eq("employed"), "stage"]
    keys = pd.MultiIndex.from_frame(result[["stage", "status"]])
    same_cell = keys.isin(pd.MultiIndex.from_frame(withheld))
    enclosing_total = result.status.eq("employed") & result.stage.isin(detail_stages)
    # If only the total was withheld, its status rows would add up to it.
    total_only = result.stage.isin(total_stages) & ~result.stage.isin(detail_stages)
    diagnostics = result.scope.ne(CORE)
    result.loc[diagnostics & (same_cell | enclosing_total | total_only), list(fields)] = np.nan


def summarise_own_work(people, before, day, final, municipalities, references=None):
    """Measure fixed model cohorts and attach only their matching SrV comparisons."""
    people = people.set_index("person_id", verify_integrity=True)
    stages = _stages(people, before, day, final)
    pre = people.age.ge(participation.MIN_AGE_WORK) & people.employment_status.isin(STATUSES)
    legacy = people.employed
    core = people.home_ags.isin(municipalities) & people.original_kernwo.eq(2)
    legacy_support = legacy & people.kreis.isin(set(ZGB_KREISE) - {WOLFSBURG_KREIS})
    joint = _joint_core_disclosure(people.loc[core & pre & legacy_support], stages)
    core_pre = _aggregate(people.loc[core & pre], stages, CORE, "zgb", STATUS_14PLUS, joint, legacy_support)
    tables = [
        core_pre,
        _aggregate(people.loc[core & legacy_support], stages, CORE, "zgb", LEGACY, joint, pre),
    ]
    for scope, geography, eligible in [
        ("all_model_days", "zgb", pre),
        *[("home_kreis", code, pre & people.kreis.eq(code)) for code in ZGB_KREISE],
        ("home_kreis", "unresolved", pre & ~people.kreis.isin(ZGB_KREISE)),
        *[("model_weekday", str(code), pre & people.original_weekday.eq(code)) for code in range(1, 8)],
        ("model_weekday", "unresolved", pre & ~people.original_weekday.isin(range(1, 8))),
    ]:
        tables.append(_aggregate(people.loc[eligible], stages, scope, geography, STATUS_14PLUS, joint, core))
    result = pd.concat(tables, ignore_index=True)
    # Region and detail partitions coexist. A suppressed district or weekday
    # cannot be recovered as the difference between the total and its siblings.
    for fields in [("denominator", "own", "business_only", "neither"), ("business_only", "neither")]:
        _protect_overlapping_diagnostics(result, core_pre, fields)
        for scope in ("home_kreis", "model_weekday"):
            is_detail = result.scope.eq(scope)
            blocked = result.loc[is_detail].groupby(["stage", "status"])[fields[0]].transform(
                lambda group: group.isna().any())
            result.loc[blocked.index[blocked], list(fields)] = np.nan
    for outcome in OUTCOMES:
        result[f"{outcome}_share"] = result[outcome] / result.denominator.where(result.denominator.gt(0))
    result["model_state"] = np.select([result.own.isna(), result.denominator.eq(0)],
                                      ["suppressed", "zero_sample"], default="available")
    result["business_only_state"] = result.model_state.where(result.business_only.notna(), "suppressed")
    return _attach_references(result, references)


def _attach_references(result, references):
    eligible = result.scope.eq(CORE) & (
        (result.population.eq(STATUS_14PLUS) & result.stage.eq(PRE))
        | (result.population.eq(LEGACY) & result.stage.eq(DAY)))
    measured = result.loc[eligible]
    variants = pd.DataFrame({"weight_variant": list(WEIGHTS)})
    measured = measured.merge(variants, how="cross")
    names = {"own_share": "own_reference_share", "business_only_share": "business_only_reference_share",
             "n_persons": "reference_denominator"}
    if references is not None:
        measured = measured.merge(references.rename(columns=names),
                                  on=["population", "status", "weight_variant"], validate="1:1", how="left")
    else:
        measured = measured.assign(**dict.fromkeys(names.values(), np.nan), reference_state="unavailable")
    measured["reference_state"] = measured.reference_state.fillna("unavailable")
    result = pd.concat([measured, result.loc[~eligible]], ignore_index=True)
    for outcome in ("own", "business_only"):
        result[f"{outcome}_gap_pp"] = 100 * (result[f"{outcome}_share"] - result[f"{outcome}_reference_share"])
    return result


def _protect_srv_status_margin(visible, status, samples, households):
    """Keep the difference between the overall row and the status rows protected."""
    while "employed" in visible:
        detail = visible - {"employed"}
        remainder = ~status.isin(detail)
        if all(_published(sample, {"remainder": sample & remainder}, households) for sample in samples):
            return
        # Protect a second detail before publishing a reconstructible remainder.
        sibling = next((name for name in ("other_employed", "apprentice", "marginal", "part_time", "full_time")
                        if name in detail and status.eq(name).any()), "employed")
        visible.remove(sibling)


def _srv_status_rows(population, frame, flags):
    base = pd.Series(True, index=frame.index)
    status = frame.status.fillna("other_employed")
    households = [frame.HHNR]
    positive = frame[list(WEIGHTS.values())].gt(0)
    samples = [base, positive.weight, positive.weight_plain]
    groups = dict(_status_members(status))
    if population == LEGACY:
        # The historical split has no separate comparison for these categories.
        del groups["marginal"], groups["apprentice"]
    own_safe = set()
    mix_safe = set()
    for name, members in groups.items():
        if not _published(base, {"members": members}, households):
            continue
        active = [sample & members for sample in samples]
        if (positive.loc[members].any().nunique() > 1
                or not all(_published(sample, {"own": sample & flags["own"]}, households) for sample in active)):
            continue
        own_safe.add(name)
        if population == STATUS_14PLUS and all(
            _published(sample, {key: sample & flag for key, flag in flags.items()}, households)
            for sample in active
        ):
            mix_safe.add(name)
    _protect_srv_status_margin(own_safe, status, samples, households)
    mix_safe.intersection_update(own_safe)
    _protect_srv_status_margin(mix_safe, status, samples, households)
    for name, members in groups.items():
        for variant, column in WEIGHTS.items():
            weight = frame.loc[members, column]
            state = ("suppressed" if name not in own_safe else "zero_sample" if not weight.gt(0).any() else "available")
            yield dict(
                population=population, status=name, weight_variant=variant, reference_state=state,
                n_persons=int(members.sum()) if name in own_safe else None,
                own_share=participation._weighted_share(weight, flags["own"][members])
                if name in own_safe else np.nan,
                business_only_share=participation._weighted_share(weight, flags["business_only"][members])
                if name in mix_safe else np.nan,
            )


def summarise_own_work_srv(persons, trips, households):
    """Aggregate the two observed denominators using paired education and original weights."""
    if persons[["HHNR", "PNR"]].isna().any().any() or persons.duplicated(["HHNR", "PNR"]).any():
        raise ValueError("Invalid SrV person keys")
    weights = persons[list(WEIGHTS.values())]
    valid = np.isfinite(weights) & weights.ge(0)
    if not valid.weight.eq(valid.weight_plain).all():
        raise ValueError("SrV weight variants must use the same sample")
    core = persons.loc[valid.all(axis=1) & persons.MITTL_WERKTAG.eq(work.AVERAGE_WEEKDAY)
                       & persons.STICHTAG_WTAG.isin([2, 3, 4])].copy()
    core["pid"] = participation._person_ids(core)
    core["status"] = core.V_ERW.map(SRV_STATUSES)
    direct_purpose = trips[["HHNR", "PNR", "V_ZWECK"]].rename(columns={"V_ZWECK": "E_ZWECK_9"})
    own, _ = participation.persons_with_purpose(direct_purpose, {work.WORK_TRIP_PURPOSE})
    broad, _ = participation.persons_with_purpose(trips, participation.WORK_E_ZWECK_9)
    if own - broad:
        raise ValueError("SrV own-workplace arrivals must be included in broad work")
    universe, _ = participation.prepare_universe_persons(
        core.assign(GEWICHT_P_ZENSUS=core.weight_plain)[participation.PERSON_COLUMNS], households)
    pre_ids = universe.loc[universe.employed.fillna(False)
                           & universe.age.ge(participation.MIN_AGE_WORK), "pid"]
    areas = households.set_index("HHNR", verify_integrity=True).AGS
    covered = core.HHNR.map(_ags8(areas)).str[:5].isin(ZGB_KREISE)
    final = core.loc[covered & core.V_WOHNUNG_HO.isin(work.V_WOHNUNG_HO_ASKED)].copy()
    pre = core.loc[core.pid.isin(pre_ids)].copy()
    pre_flags = _partition(pre.pid.isin(own), pre.pid.isin(broad))
    # As in #809, a valid full-home response takes precedence over a work leg.
    final_flags = _partition(final.V_WOHNUNG_HO.eq(work.NO_HOME_OFFICE_DAY) & final.pid.isin(own),
                             final.V_WOHNUNG_HO.eq(work.NO_HOME_OFFICE_DAY) & final.pid.isin(broad))
    rows = [*_srv_status_rows(STATUS_14PLUS, pre, pre_flags), *_srv_status_rows(LEGACY, final, final_flags)]
    return pd.DataFrame(rows, columns=REFERENCE_FIELDS)
