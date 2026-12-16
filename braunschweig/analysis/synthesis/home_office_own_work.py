"""Own-workplace arrivals by employment status in trusted resident plans."""

import numpy as np
import pandas as pd

from braunschweig.analysis.synthesis.home_office_report import _counts
from braunschweig.calibration import srv_participation_universe as participation
from braunschweig.calibration import srv_work_participation as work
from braunschweig.calibration.srv_distance_targets import WOLFSBURG_KREIS, ZGB_KREISE, _ags8
from braunschweig.popsim.attributes import EMPLOYED_EMPLOYMENT_STATUS_CLASSES

STATUS_14PLUS = "employment_status_14plus"
STATUS_14PLUS_DAY = "employment_status_14plus_day"
LEGACY = "employed_809"
CORE = "srv_covered_core"
PRE = "pre_day"
DAY = "diary_change"
WEIGHTS = {"school_corrected": "weight", "plain": "weight_plain"}
OUTCOMES = ("own", "business_only", "neither")
STATUSES = dict(zip(EMPLOYED_EMPLOYMENT_STATUS_CLASSES,
                    ("full_time", "part_time", "marginal", "apprentice")))
SRV_STATUSES = {9: "full_time", 10: "part_time", 11: "marginal", 8: "apprentice"}
POOLED_PRE_DAY_STATUSES = frozenset({"marginal", "apprentice"})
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
        (result.population.eq(STATUS_14PLUS) & result.stage.isin([PRE, DAY]))
        | (result.population.eq(LEGACY) & result.stage.eq(DAY)))
    measured = result.loc[eligible].copy()
    # Keep one fixed model cohort. The survey alone has a different base after absence.
    completed = measured.population.eq(STATUS_14PLUS) & measured.stage.eq(DAY)
    measured.loc[completed, "population"] = STATUS_14PLUS_DAY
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
    unasked = measured.population.eq(LEGACY) & measured.status.eq("apprentice")
    measured.loc[unasked, "reference_state"] = "not_applicable"
    measured.loc[measured.population.eq(STATUS_14PLUS_DAY), "population"] = STATUS_14PLUS
    result = pd.concat([measured, result.loc[~eligible]], ignore_index=True)
    for outcome in ("own", "business_only"):
        result[f"{outcome}_gap_pp"] = 100 * (result[f"{outcome}_share"] - result[f"{outcome}_reference_share"])
    return result


def _protect_srv_status_margin(visible, status, samples, households, flags):
    """Keep the difference between the overall row and the status rows protected."""
    while "employed" in visible:
        detail = visible - {"employed"}
        remainder = ~status.isin(detail)
        # A hidden detail can also be recovered from the total and its siblings
        # when the detail itself is large but its difference from another table is small.
        n_hidden = status[remainder].nunique()
        if n_hidden == 0:
            return
        if n_hidden > 1 and all(
            _published(sample & remainder, {key: sample & remainder & flag for key, flag in flags.items()},
                       households) for sample in samples
        ):
            return
        # Protect a second detail before publishing a reconstructible remainder.
        sibling = next((name for name in ("other_employed", "apprentice", "marginal", "part_time", "full_time")
                        if name in detail and status.eq(name).any()), "employed")
        visible.remove(sibling)


def _srv_status_rows(population, frame, flags, blocked=()):
    base = pd.Series(True, index=frame.index)
    status = frame.status.fillna("other_employed")
    households = [frame.HHNR]
    positive = frame[list(WEIGHTS.values())].gt(0)
    samples = [base, positive.weight, positive.weight_plain]
    groups = dict(_status_members(status))
    if population == LEGACY:
        # V_ERW 8 was not asked the home-office question.
        del groups["apprentice"]
    # Published broad rates use the pre-day denominator. Broad minus own
    # would give business only, even without an explicit business column.
    pre_day = population == STATUS_14PLUS
    releases = flags if pre_day else {"own": flags["own"]}
    own_safe = set()
    for name, members in groups.items():
        if name in blocked or not _published(base, {"members": members}, households):
            continue
        active = [sample & members for sample in samples]
        if positive.loc[members].any().nunique() == 1 and all(
            _published(sample, {key: sample & flag for key, flag in releases.items()}, households)
            for sample in active
        ):
            own_safe.add(name)
    if pre_day:
        # Only the pooled input rate is releasable, regardless of individual support.
        own_safe.difference_update(POOLED_PRE_DAY_STATUSES)
    # The #809 total also exists in the reporting-day table. Protect siblings
    # against that total even if this particular projection withholds it.
    if population == LEGACY and "employed" in blocked:
        own_safe.add("employed")
    _protect_srv_status_margin(own_safe, status, samples, households, releases)
    own_safe.difference_update(blocked)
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
                if pre_day and name in own_safe else np.nan,
            )


def _education_diagnostics(frame, status, age, own, education, supports, weights, *, role=None,
                           release_classes=True):
    """Diagnose actual destinations. Education does not identify a type of school."""
    young = age.between(18, 29)
    samples = [pd.Series(True, index=frame.index), *(column.gt(0) for column in weights.values())]

    def safe(members, cells):
        return all(_published(members & sample,
                              {k: members & sample & v for k, v in cells.items()}, supports)
                   for sample in samples)

    def margin(members):
        if not members.any() or not safe(members, {"education": education}):
            return None
        if not all(weight[members].gt(0).any() for weight in weights.values()):
            return None
        return {"education_share": {key: participation._weighted_share(weight[members], education[members])
                                    for key, weight in weights.items()}}

    classes = {"work_only": own & ~education, "education_only": education & ~own,
               "both": own & education, "neither": ~own & ~education}
    overall = margin(status)
    if overall is not None:
        # Never release a partial partition or rebuild an otherwise protected own count.
        overall["classes"] = ({k: int((status & v).sum()) for k, v in classes.items()}
                              if release_classes and safe(status, classes) else None)
    # The age cut and the P_TAET cut give education totals only. Check both
    # sides of each new margin, including the part outside 18–29.
    split_safe = safe(status & ~young, {"education": education})
    result = {"status_14plus": overall, "status_18_29": margin(status & young) if split_safe else None}
    if role is not None:
        compatible = all(safe(young & group, {"education": education})
                         for group in (status & role, status & ~role, role & ~status))
        result["role_18_29"] = margin(role & young) if compatible and split_safe else None
    return result


def model_apprentice_education(people, day, municipalities, *, release_classes=True):
    """Compare P_BKAT apprenticeship with the P_TAET role on completed, unclipped days."""
    members = (people.home_ags.isin(municipalities) & people.original_kernwo.eq(2)
               & people.age.ge(participation.MIN_AGE_WORK))
    group = people.loc[members].set_index("person_id", verify_integrity=True)
    flags = day.set_index("person_id", verify_integrity=True).loc[group.index]
    if flags[["education_arrival", "own_arrival"]].isna().any().any():
        raise ValueError("Incomplete apprenticeship visit markers")
    return _education_diagnostics(
        group, group.employment_status.eq("in_ausbildung"), group.age,
        flags.own_arrival, flags.education_arrival, [group[col] for col in SUPPORTS],
        {"model": pd.Series(1., index=group.index)}, role=group.apprentice_role, release_classes=release_classes)


def _unknown_codes(core, age, status_day, trips):
    """Report unknown responses independently of negative answers and structural skips."""
    def count(base, flag):
        for sample in (base, base & core.weight.gt(0), base & core.weight_plain.gt(0)):
            if not _published(sample, {"unknown": sample & flag}, [core.HHNR]):
                return None
        return int((base & flag).sum())

    employment = pd.to_numeric(core.V_ERW, errors="coerce")
    purpose = trips[["V_ZWECK", "E_ZWECK_9"]].apply(pd.to_numeric, errors="coerce")
    unknown = participation._person_ids(trips.loc[(purpose.isna() | purpose.lt(0)).any(axis=1)])
    return {
        "age": count(pd.Series(True, index=core.index), age.isna() | age.lt(0)),
        "employment_14plus": count(age.ge(participation.MIN_AGE_WORK), employment.isna() | employment.lt(0)),
        "trip_purpose": count(status_day, core.pid.isin(unknown)),
    }


def _unsafe_differences(core, first, second, first_own, second_own):
    """Check both directions of overlapping bases, visits and non-visits under both weights."""
    blocked = set()
    for label, members in _status_members(core.status.fillna("other_employed")):
        group = core.loc[members & (first | second)]
        if group.empty:
            continue
        a, b = first.loc[group.index], second.loc[group.index]
        x, y = first_own.loc[group.index], second_own.loc[group.index]
        pairs = [(a, b), (a & x, b & y), (a & ~x, b & ~y)]
        for sample in (a | b, group.weight.gt(0), group.weight_plain.gt(0)):
            gaps = [(left & sample, right & sample) for left, right in pairs]
            if not _published(sample, {"base": sample}, [group.HHNR],
                              gaps + [(right, left) for left, right in gaps]):
                blocked.add(label)
                break
    return blocked


def _against_reporting_total(core, members, legacy, own, legacy_own):
    """Protect the independently reported #809 base, also after subtracting apprentices.

    Only the unweighted base is additive across the matched status rows. Its
    difference from #809 is supported by people on either side of the change.
    No status-specific weighted bases or unweighted visit counts are exported.
    Check changes in classification among shared respondents separately.
    """
    blocked = set()
    for selected in (members, members & core.status.ne("apprentice")):
        base = selected | legacy
        different = selected ^ legacy
        reclassified = selected & legacy & (own ^ legacy_own)
        for sample in (base, base & core.weight.gt(0), base & core.weight_plain.gt(0)):
            cells = {"membership": sample & different, "classification": sample & reclassified}
            if not _published(sample, cells, [core.HHNR]):
                # Withhold the total and its contributing details as a unit.
                blocked.add("employed")
                blocked.update(core.loc[selected, "status"])
                break
    return blocked


def summarise_own_work_srv(persons, trips, households):
    """Keep the two status-based stages separate from the historical #809 comparison."""
    if persons[["HHNR", "PNR"]].isna().any().any() or persons.duplicated(["HHNR", "PNR"]).any():
        raise ValueError("Invalid SrV person keys")
    weights = persons[list(WEIGHTS.values())]
    valid = np.isfinite(weights) & weights.ge(0)
    if not valid.weight.eq(valid.weight_plain).all():
        raise ValueError("SrV weight variants must use the same sample")
    core = persons.loc[valid.all(axis=1) & persons.MITTL_WERKTAG.eq(work.AVERAGE_WEEKDAY)
                       & persons.STICHTAG_WTAG.isin([2, 3, 4])].reset_index(drop=True)
    core["pid"] = participation._person_ids(core)
    core["status"] = pd.to_numeric(core.V_ERW, errors="coerce").map(SRV_STATUSES)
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
    age = pd.to_numeric(core.V_ALTER, errors="coerce")
    status_day = covered & age.ge(participation.MIN_AGE_WORK) & core.status.notna()
    pre = core.pid.isin(pre_ids)
    legacy = covered & core.V_WOHNUNG_HO.isin(work.V_WOHNUNG_HO_ASKED)
    own_visit = core.pid.isin(own)
    broad_visit = core.pid.isin(broad)
    # As in #809, a valid full-home response takes precedence over a work leg.
    no_home = core.V_WOHNUNG_HO.eq(work.NO_HOME_OFFICE_DAY)
    legacy_own = no_home & own_visit
    pre_blocked = _against_reporting_total(core, pre, legacy, own_visit, legacy_own)
    day_blocked = _unsafe_differences(core, pre, status_day, own_visit, own_visit)
    day_blocked |= _against_reporting_total(core, status_day, legacy, own_visit, legacy_own)
    # Prioritise the matched day over any conflicting new historical breakdown.
    historical_blocked = _unsafe_differences(core, status_day, legacy, own_visit, legacy_own)
    historical_blocked |= _unsafe_differences(core, pre, legacy, own_visit, legacy_own)

    def estimates(population, members, own_flag, broad_flag, blocked=()):
        flags = _partition(own_flag[members], broad_flag[members])
        return list(_srv_status_rows(population, core.loc[members], flags, blocked))

    rows = estimates(STATUS_14PLUS, pre, own_visit, broad_visit, pre_blocked)
    for row in rows:
        # Without a new, positive-weight absence base the day rate would
        # simply reproduce the protected pre-day rate.
        if row["reference_state"] == "suppressed":
            group = core.status.eq(row["status"]) if row["status"] != "employed" else status_day
            positive = core[WEIGHTS[row["weight_variant"]]].gt(0)
            if not (positive & status_day & ~pre & group).any():
                day_blocked.add(row["status"])
            if not (positive & legacy & ~pre & group).any():
                historical_blocked.add(row["status"])
    rows += estimates(STATUS_14PLUS_DAY, status_day, own_visit, broad_visit, day_blocked)
    rows += estimates(LEGACY, legacy, legacy_own, no_home & broad_visit, historical_blocked)
    result = pd.DataFrame(rows, columns=REFERENCE_FIELDS)
    result.attrs["unknown_codes"] = _unknown_codes(core, age, status_day, trips)
    education, _ = participation.persons_with_purpose(trips, participation.EDUCATION_E_ZWECK_9)
    apprentice_available = result.loc[result.population.eq(STATUS_14PLUS_DAY)
                                      & result.status.eq("apprentice"), "reference_state"].eq("available").all()
    result.attrs["apprentice_education"] = _education_diagnostics(
        core, status_day & core.status.eq("apprentice"), age, own_visit, core.pid.isin(education),
        [core.HHNR], {key: core[col] for key, col in WEIGHTS.items()}, release_classes=apprentice_available)
    return result
