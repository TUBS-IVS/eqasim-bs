"""Fit reporting-day home-office counts within commute bands, preserving observed diary days."""

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.calibration import commute_day_state_reference as reference
from braunschweig.calibration import work_time_classes
from braunschweig.popsim.mid.csv_format import MID_PERSONS_FILE, detect_csv_separator
from braunschweig.synthesis.commute_day.matching import HARD_CRITERIA


logger = logging.getLogger(__name__)

# Lower ranks come first. Keep neutral reasons separate for aggregate diagnostics.
HABIT_RANK = {"whole_day": 0, "other": 1, "missing": 1, "inconsistent": 1, "no": 2}


def matchable_workers(persons_home, donors):
    """Workers with a donor at the matcher's widest permitted level (minimum cell = 1)."""
    hard = list(HARD_CRITERIA)
    households = pd.MultiIndex.from_frame(persons_home[hard])
    donors = donors.dropna(subset=hard)
    all_cells = pd.MultiIndex.from_frame(donors[hard].drop_duplicates())
    no_education = donors.loc[~donors.has_education_leg.fillna(True).astype(bool), hard].drop_duplicates()
    possible = households.isin(pd.MultiIndex.from_frame(no_education)) | (
        persons_home.has_education_location.fillna(False).astype(bool) & households.isin(all_cells))
    return persons_home.loc[possible, "person_id"]


def shift_sites(workplaces, places):
    """Workers assigned to shift sites after workplace exchange."""
    assigned = workplaces[["person_id", "location_id"]].merge(
        places[["location_id", "is_shift_place"]], on="location_id", how="left", validate="many_to_one")
    if assigned.is_shift_place.isna().any():
        raise ValueError("A worker's assigned location is absent from the shift-place classification")
    return assigned.loc[assigned.is_shift_place, "person_id"]


def shift_days(trips, person_ids=None):
    """Classify the full diary of each requested worker or donor with the production rules."""
    columns = ["person_id", "trip_index", "arrival_time", "departure_time", "to_own_workplace",
               "is_synthetic_closure", work_time_classes.FOLLOWED_BY_DROPPED_LEG, work_time_classes.TIME_IMPUTED]
    if "is_morning_return" in trips:
        columns.append("is_morning_return")
    diaries = trips[columns] if person_ids is None else trips.loc[trips.person_id.isin(person_ids), columns]
    if diaries.empty:
        return diaries.person_id
    classes = work_time_classes.classify_persons(
        work_time_classes.stays_from_trip_table(diaries), ["person_id"])
    return classes.loc[classes.work_time_class.isin(work_time_classes.SHIFT_CLASSES), "person_id"]


def diary_days(persons, mid_dir):
    """MiD weekday/module respondents with known state and a measured usual commute distance."""
    observed, _ = diary_inputs(persons, mid_dir, home_habits_enabled=False)
    return observed


def _recipient_habits(persons, raw):
    """Require agreement about whole days or explicit denial before changing priority."""
    answers = raw.set_index(["H_ID", "P_ID"], verify_integrity=True)
    codes = pd.to_numeric(answers.hoff1_diff, errors="coerce").where(answers.M_HOFF.eq(reference.MID_MODULE))
    # MiD 2023, supplementary study materials, p. 136, hoff1_diff (link in mid2023_b1.yml).
    # 1 whole days, 2 parts of days, 3 both, 4 varies, 5 never. Code 3 includes whole days.
    categories = codes.map({1: "whole_day", 2: "other", 3: "whole_day", 4: "other", 5: "no"})
    index = pd.Index(persons.person_id)

    def lookup(prefix):
        keys = [prefix + "H_ID", prefix + "P_ID"]
        missing = [key for key in keys if key not in persons]
        if missing:
            logger.warning("[commute day state] Missing %s. All home-office habits will have neutral priority.",
                           ", ".join(missing))
            return pd.Series(index=index, dtype=object)
        values = categories.reindex(pd.MultiIndex.from_frame(persons[keys]))
        return values.set_axis(index)

    attribute = lookup("attribute_source_")
    diary = lookup("source_")
    agreed = attribute.where(attribute.eq(diary), "inconsistent")
    return agreed.mask(attribute.isna() | diary.isna(), "missing")


def diary_inputs(persons, mid_dir, *, home_habits_enabled):
    """Read comparable days and optional recipient habits from one MiD persons extract."""
    path = Path(mid_dir) / MID_PERSONS_FILE
    keys = ["H_ID", "P_ID"]
    columns = keys + ["P_ARB_ENTF", "arbwo", "M_HOFF", "P_STARB1", "starb2"]
    if home_habits_enabled:
        columns.append("hoff1_diff")
    raw = pd.read_csv(path, sep=detect_csv_separator(path), usecols=columns)
    respondents = reference._mid_universe(raw)
    respondents["diary_state"] = reference._person_state(respondents)
    measured = respondents.loc[respondents.diary_state.ne("missing") & respondents.distance_class.notna()]
    # A completed member's executed diary can differ from their attribute donor.
    source = ["source_H_ID", "source_P_ID"]
    if not all(name in persons for name in source):
        if any(name in persons for name in source) or (
                "member_imputed" in persons and persons.member_imputed.any()):
            raise ValueError("Missing complete plan-source keys for home-office measurement")
        source = keys
    people = persons.loc[persons.employed, ["person_id", *source]].rename(columns=dict(zip(source, keys)))
    observed = people.merge(measured[keys + ["diary_state", "distance_class"]], on=keys,
                            validate="many_to_one").set_index("person_id", verify_integrity=True)
    habits = _recipient_habits(persons, raw) if home_habits_enabled else None
    return observed, habits


def habit_coverage(report, warn_shares):
    """Report agreement among eligible recipients before ranking or applying caps."""
    coverage = {}
    for cohort, group in report.groupby("cohort"):
        total = int(group.eligible_workers.sum())
        missing = int(group.eligible_missing.sum())
        inconsistent = int(group.eligible_inconsistent.sum())
        fallback = missing + inconsistent
        resolved = total - fallback
        share = fallback / total if total else None
        coverage[cohort] = dict(eligible=total, resolved=resolved, missing=missing,
                                inconsistent=inconsistent, fallback_share=share)
        if not total:
            logger.info("[commute day state] %s has no eligible home-office candidates", cohort)
            continue
        logger.info("[commute day state] %s home-office habits resolved %d/%d (%.2f%%), "
                    "neutral fallback %d/%d (%.2f%%), missing %d, inconsistent %d",
                    cohort, resolved, total, 100 * resolved / total, fallback, total,
                    100 * share, missing, inconsistent)
        if share > warn_shares[cohort]:
            logger.warning("[commute day state] %s home-office habit fallback %.2f%% exceeds %.2f%%. "
                           "Check module coverage and the attribute and initial diary keys.",
                           cohort, 100 * share, 100 * warn_shares[cohort])
    return coverage


def allocate(states, workers, observed, absent, protected, eligible, table, rng, *, habits=None):
    """Return adjusted states and exact integer-count diagnostics for both measured and other workers.

    The comparable cohort includes employed residents whose executed diary provides a known
    workday state and usual distance in the MiD module. Use assigned distance wherever a day
    workplace exists. Other respondents keep their diary distance and observed home day.
    Apply the fitted replacement probability to otherwise eligible workers outside the survey
    comparison. With recipient habits, cap each outside count at its first present draw and
    prioritise habitual whole days within each pool. Without habits, retain the original
    allocation and report schema.
    """
    s = states.set_index("person_id", verify_integrity=True).copy()
    w = workers.set_index("person_id", verify_integrity=True)
    dist = w.assigned_distance_class
    original = s.commute_day_state.copy()
    present = ~s.index.isin(absent)
    was_home = original.eq("home") & present
    # General absence takes precedence in the reporting-day plan. Retain the legacy underlying
    # state for absent workers except where the shift protection expressly excludes home.
    barred = s.index.isin(protected)
    s.loc[original.eq("home") & (present | barred), ["commute_day_state", "reason"]] = [
        "at_workplace", "home_quota_reassigned"]
    s.loc[original.eq("home") & barred, "reason"] = "onsite_shift"

    measured_band = observed.distance_class.copy()
    with_work = measured_band.index.intersection(s.index)
    measured_band.loc[with_work] = dist.reindex(with_work)
    # MiD top-codes distances at 200 km. Pool the model tail only for comparison with MiD.
    measured_band = measured_band.replace({"gt200": "100_200"})
    inherited = observed.diary_state.eq("at_home") & ~observed.index.isin(s.index.union(pd.Index(absent)))
    refs = table.set_index("distance_class", verify_integrity=True)
    can_select = present & ~barred & original.ne("absent") & s.index.isin(eligible)
    candidates = pd.DataFrame({"old_home": was_home, "tie": rng.random_sample(len(s))}, index=s.index)
    candidates = candidates.loc[can_select]
    if habits is None:
        candidates = candidates.sort_values(["old_home", "tie"], ascending=[False, True])
    else:
        habits = habits.reindex(candidates.index).fillna("missing")
        candidates["rank"] = habits.map(HABIT_RANK)
        candidates = candidates.sort_values(["rank", "old_home", "tie"], ascending=[True, False, True])
    report = []

    def place(label, members, target, fixed, denominator, share, cohort, source):
        baseline = int(fixed + was_home.reindex(members, fill_value=False).sum())
        uncapped = target
        if habits is not None and cohort == "outside_reference":
            target = min(target, baseline)
        need = target - fixed
        ranked = candidates.index[candidates.index.isin(members)]
        if need < 0 or len(ranked) < need:
            raise ValueError(f"Home-office target infeasible in {cohort}/{label}: target {target}, "
                             f"observed home days {fixed}, eligible workers {len(ranked)}")
        selected = ranked[:need]
        s.loc[selected, "commute_day_state"] = "home"
        s.loc[selected, "reason"] = "distance_band_home_office"
        row = dict(cohort=cohort, distance_class=label, persons=int(denominator),
                   target_source=source, eligible_workers=len(ranked),
                   reference_share=share, target=int(target), inherited_home=int(fixed),
                   selected=int(need), baseline_home=baseline)
        if habits is not None:
            row.update(uncapped_target=uncapped, cap_binding=target < uncapped,
                       zero_cap_binding=target == 0 and uncapped > 0)
            for group, ids in (("eligible", ranked), ("selected", selected)):
                counts = habits.loc[ids].value_counts()
                for category in HABIT_RANK:
                    row[f"{group}_{category}"] = int(counts.get(category, 0))
        report.append(row)
        return need / len(ranked) if len(ranked) else None

    probabilities = {}
    for label, members in measured_band.dropna().groupby(measured_band.dropna(), sort=True).groups.items():
        share = float(refs.at[label, "share_at_home"])
        if not np.isfinite(share) or not 0 <= share <= 1:
            raise ValueError(f"Invalid MiD home-office reference for {label}: {share}")
        probabilities[label] = place(
            label, members, int(np.floor(len(members) * share + 0.5)), int(inherited.loc[members].sum()),
            len(members), share, "mid_comparable", "weighted_survey_share")
    other = dist.loc[~dist.index.isin(measured_band.dropna().index)]
    for label, members in other.groupby(other, sort=True).groups.items():
        probability = probabilities.get("100_200" if label == "gt200" else label)
        if probability is None:
            target = int(was_home.loc[members].sum())
            source = "no_comparable_draw_pool_keep_existing_total"
        else:
            pool_size = int(can_select.loc[members].sum())
            target = int(np.floor(pool_size * probability + 0.5))
            source = "fitted_replacement_probability"
        place(label, members, target, 0, len(members), np.nan, "outside_reference", source)
    return s.reset_index(), pd.DataFrame(report)


def check_result(report, final_home, workers, observed):
    """Recount matched, present replacements by distance alongside inherited diary days."""
    counts = workers.set_index("person_id").loc[final_home, ["assigned_distance_class"]].copy()
    comparable = counts.index.isin(observed.index)
    counts["cohort"] = np.where(comparable, "mid_comparable", "outside_reference")
    counts["distance_class"] = counts.assigned_distance_class.where(
        ~comparable, counts.assigned_distance_class.replace({"gt200": "100_200"}))
    added = counts.groupby(["cohort", "distance_class"]).size().rename("matched_home")
    if report.empty:
        if len(final_home):
            raise RuntimeError("Home-office replacements exist without a measured commute band")
        return report
    result = report.join(added, on=["cohort", "distance_class"])
    result["matched_home"] = result.matched_home.fillna(0).astype(int)
    result["final_home"] = result.inherited_home + result.matched_home
    if not result.final_home.equals(result.target) or result.matched_home.sum() != len(final_home):
        raise RuntimeError("The matched reporting-day home-office counts differ from the allocated targets")
    result["final_share"] = result.final_home / result.persons
    result["difference_pp"] = 100 * (result.final_share - result.reference_share)
    return result
