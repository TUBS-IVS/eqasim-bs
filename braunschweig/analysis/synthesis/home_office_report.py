"""Aggregate the home-office audit without exporting resident or diary keys."""

from math import isclose

import numpy as np
import pandas as pd

from braunschweig.analysis.synthesis.home_office_audit import location_answers
from braunschweig.calibration.commute_day_state_reference import (
    COMMUTE_CLASS_LABELS,
    MID_AT_HOME,
    MID_AT_WORKPLACE,
    MID_OTHER_PLACE,
    MID_DID_NOT_WORK_ON_DAY,
    MID_WORKED_ON_DAY,
)
from braunschweig.calibration.srv_distance_targets import WOLFSBURG_KREIS, ZGB_KREISE

_COVERED_KREISE = set(ZGB_KREISE) - {WOLFSBURG_KREIS}
_AGE_BANDS = ("20_29", "30_39", "40_49", "50_59", "60_69")
_SCHOOLS = ("with", "without", "other")
_SRV_CLASSES = ("full_home", "own_trip", "neither", "unknown")
_WEIGHTS = ("plain", "school_corrected")
_DAY_SCOPES = {"mon_fri": (1, 2, 3), "tue_thu": (2,)}
_MIN_CELL = 10
_BAND = 0.03
_MID_ROUNDING = 0.005

_MID_COLUMNS = (
    "table_id", "pdf_page", "day_scope", "population", "measure", "share", "mean_days",
    "n_unweighted", "multiple_response", "role",
)
_SRV_COLUMNS = (
    "weight_variant", "geography", "age_band", "school_class", "measure", "n_persons",
    "n_households", "kish_persons", "weighted_base", "share",
)
_MID_MEASURES = {
    "worked": "P34.3",
    "any_home": "P35",
    "usual_workplace": "P35",
    "other_place": "P35",
    "home_only": "P35",
    "mixed": "P35",
}


def _mask(series, value):
    return series.eq(value).fillna(False).astype(bool)


def _restricted(mask, households):
    """Audit residents and distinct source households, including repeated diaries."""
    n = int(mask.sum())
    return n > 0 and (n < _MIN_CELL or households[mask].nunique() < _MIN_CELL)


def _counts(eligible, cells, households, gaps=()):
    """Release a related count family together to protect small cells by subtraction."""
    counts = {name: int(mask.sum()) for name, mask in cells.items()}
    suppress = _restricted(eligible, households) or any(
        _restricted(mask, households) or _restricted(eligible & ~mask, households)
        for mask in cells.values()
    )
    suppress = suppress or any(
        _restricted(mask & gap, households) or _restricted(gap & ~mask, households)
        for mask, gap in gaps
    )
    return dict.fromkeys(counts) if suppress else counts


def _day_items(days, source):
    work = pd.to_numeric(days[f"{source}_P_STARB1"], errors="coerce")
    worked = _mask(work, MID_WORKED_ON_DAY)
    locations = location_answers(days, source, errors="coerce")
    home, usual, other = locations["home"], locations["usual"], locations["other"]
    valid_location = worked & (home | usual | other)
    return {
        "worked": worked,
        "valid_work": worked | _mask(work, MID_DID_NOT_WORK_ON_DAY),
        "valid_location": valid_location,
        "p35_base": valid_location | (worked & locations["nonresponse"]),
        "any_home": worked & home,
        "usual_workplace": worked & usual,
        "other_place": worked & other,
        "home_only": worked & locations["home_only"],
        "mixed": worked & home & (usual | other),
    }


def _survey_input(frame, columns, key):
    if frame.empty:
        return pd.DataFrame(columns=columns)
    frame = frame.loc[:, list(columns)].copy()
    if frame.duplicated(key).any():
        raise ValueError(f"Duplicate reference rows for {key}")
    frame["share"] = pd.to_numeric(frame["share"], errors="raise")
    if not frame["share"].dropna().between(0, 1).all():
        raise ValueError("Reference shares must be fractions between 0 and 1")
    return frame


def _groups(days):
    yield "total", "all", "all", pd.Series(True, index=days.index)
    in_range = days["age_band"].isin(_AGE_BANDS)
    for school in _SCHOOLS:
        members = in_range & _mask(days["school_class"], school)
        if members.any():
            yield "school", "20_69", school, members
    for age in _AGE_BANDS:
        for school in _SCHOOLS:
            members = _mask(days["age_band"], age) & _mask(
                days["school_class"], school
            )
            if members.any():
                yield "age_school", age, school, members
    if not in_range.all():
        yield "age_school", "outside", "all", ~in_range


def _interview_coverage(days, answers):
    """Report item response by original MiD interview mode, before exchanges."""
    if "original_MODE" not in days:
        return []
    modes = days["original_MODE"].astype("Int64").astype("string").fillna("unknown")
    rows = []
    for mode in sorted(modes.unique()):
        group = modes.eq(mode)
        counts = _counts(group, {
            "n_employed": group,
            "n_original_missing_work": group & ~answers["valid_work"],
            "n_original_worked": group & answers["worked"],
            "n_original_missing_location_among_workers": group & answers["worked"] & ~answers["valid_location"],
            "n_original_valid_location_among_workers": group & answers["valid_location"],
            "n_original_off": group & answers["valid_work"] & ~answers["worked"],
        }, days["original_H_ID"])
        if counts["n_employed"] is None:
            # The overall total would disclose the last unreleased mode.
            return []
        rows.append({"level": "interview_mode", "population": "all_residents",
                     "interview_mode": mode, "suppressed": False, **counts})
    return rows


def _coverage(days, groups, items, households):
    blank = days["commute_day_state"].isna() | _mask(days["commute_day_state"], "")
    present = _mask(days["day_absence_state"], "present")
    absent = days["day_absence_state"].isin(("absent_household", "absent_individual"))
    rows = []
    for population, members in groups.items():
        for keys, eligible, gaps, suppress_base in members:
            row = {**keys, "population": population}
            blank_cells = {
                "n_absent_among_blanks": blank & absent,
                "n_present_among_blanks": blank & present,
                "n_unresolved_absence_among_blanks": blank & ~(present | absent),
            }
            row["n_employed"] = int(eligible.sum())
            row.update(_counts(
                eligible, {"n_commute_blank": eligible & blank}, households,
                ((blank, gap) for gap in gaps),
            ))
            row.update(_counts(
                eligible & blank, {name: eligible & mask for name, mask in blank_cells.items()},
                households, ((mask, gap & blank) for gap in gaps for mask in blank_cells.values()),
            ))
            for source, diary in items.items():
                source_households = days[f"{source}_H_ID"]
                missing = {
                    f"n_{source}_missing_work": ~diary["valid_work"],
                    f"n_{source}_worked": diary["worked"],
                    f"n_{source}_missing_location_among_workers": diary["worked"] & ~diary["valid_location"],
                    f"n_{source}_valid_location_among_workers": diary["valid_location"],
                }
                row.update(_counts(
                    eligible, {name: eligible & mask for name, mask in missing.items()},
                    source_households, ((mask, gap) for gap in gaps for mask in missing.values()),
                ))
                if keys["level"] == "total" and population == "all_residents":
                    # Preserve the survey's derived single-code split for #419.
                    # Multiple answers are evaluated separately in the P35 table.
                    base = eligible & blank & present
                    location = days[f"{source}_starb2"]
                    worked = diary["worked"]
                    assigned = {
                        "did_not_work": diary["valid_work"] & ~worked,
                        "home": worked & _mask(location, MID_AT_HOME),
                        "usual": worked & _mask(location, MID_AT_WORKPLACE),
                        "other": worked & location.isin(MID_OTHER_PLACE),
                        "worked_unknown": worked & ~location.isin([MID_AT_HOME, MID_AT_WORKPLACE, *MID_OTHER_PLACE]),
                        "unanswered": ~diary["valid_work"],
                    }
                    row.update(_counts(base, {f"present_blank_{source}_{label}": base & mask
                                              for label, mask in assigned.items()}, source_households))
                if keys["level"] == "total":
                    frequency = source_households[eligible].value_counts()
                    if not suppress_base and len(frequency) >= _MIN_CELL:
                        row[f"n_{source}_donor_households"] = len(frequency)
                        row[f"{source}_household_concentration"] = ((frequency / frequency.sum()) ** 2).sum()
            if suppress_base:
                row.update(dict.fromkeys(column for column in row if column.startswith("n_")))
            rows.append(row)

    frame = pd.DataFrame(rows)
    # Keep total rows and suppress a whole non-total breakdown for a count
    # family if a sibling's protected count could otherwise be reconstructed.
    for population in groups:
        total = frame["population"].eq(population) & frame["level"].eq("total")
        breakdown = frame["population"].eq(population) & ~frame["level"].eq("total")
        counts = frame.filter(regex=r"^n_(?!.*donor_households)").columns
        withheld = frame.loc[total | breakdown, counts].isna().any()
        frame.loc[breakdown, withheld.index[withheld]] = np.nan
    frame["suppressed"] = frame.loc[:, counts].isna().any(axis=1)
    modes = _interview_coverage(days, items["original"])
    if modes:
        frame = pd.concat([frame, pd.DataFrame(modes)], ignore_index=True)
    return frame


def _srv_verdict(lower, upper, reference):
    target_low, target_high = reference - _BAND, reference + _BAND
    left_touch = isclose(lower, target_low, abs_tol=1e-12, rel_tol=0.0)
    right_touch = isclose(upper, target_high, abs_tol=1e-12, rel_tol=0.0)
    if (lower >= target_low or left_touch) and (upper <= target_high or right_touch):
        return "pass"
    if upper < target_low and not isclose(upper, target_low, abs_tol=1e-12, rel_tol=0.0):
        return "below_band"
    if lower > target_high and not isclose(lower, target_high, abs_tol=1e-12, rel_tol=0.0):
        return "above_band"
    return "inconclusive"


def _srv_comparison(days, groups, reference, households):
    rows = []
    unresolved = _mask(days["srv_class"], "unknown")
    reference = reference[reference["geography"].eq("zgb")]
    support = []
    known = {outcome: _mask(days["srv_class"], outcome) for outcome in _SRV_CLASSES}
    # A true final own arrival is observed independently of the diary.
    possible = {
        "full_home": days["full_home_possible"],
        "own_trip": known["own_trip"] | (unresolved & days["own_arrival"]),
        "neither": known["neither"] | (unresolved & ~days["own_arrival"]),
    }
    for keys, eligible, gaps, suppress_base in groups:
        classes = {name: eligible & mask for name, mask in known.items()}
        upper = {name: eligible & mask for name, mask in possible.items()}
        # The upper increment must be protected as well as both endpoints.
        cells = {
            **known, **{f"{name}_possible": mask for name, mask in possible.items()},
            **{f"{name}_uncertain": mask & ~known[name] for name, mask in possible.items()},
        }
        release = _counts(
            eligible, {name: eligible & mask for name, mask in cells.items()},
            households, ((mask, gap) for gap in gaps for mask in cells.values()),
        )
        support.append((keys, eligible, classes, upper, suppress_base or release["unknown"] is None))

    # Totals and overlapping school and decade rows can reconstruct a single gap.
    suppress_groups = any(suppressed for keys, *_, suppressed in support if keys["level"] != "total")
    for keys, eligible, classes, upper, suppressed in support:
        suppressed |= suppress_groups and keys["level"] != "total"
        n = int(eligible.sum())
        group_ref = reference[
            reference["age_band"].eq(keys["age_band"])
            & reference["school_class"].eq(keys["school_class"])
        ]
        for measure in upper:
            lower = int(classes[measure].sum()) / n if n and not suppressed else None
            high = int(upper[measure].sum()) / n if n and not suppressed else None
            common = {
                **keys, "source": "srv", "measure": measure, "day_scope": "tue_thu",
                "model_geography": "seven_kreis_proxy", "reference_geography": "zgb",
                "model_population": "employed_residents",
                "reference_population": "employed_valid_workday_answers",
                "reference_day_scope": "average_weekday",
                "lower_share": lower, "upper_share": high,
                "comparison_role": "diagnostic_seven_kreis_proxy",
                "reference_share": None, "reference_kish_persons": None,
            }
            verdicts = []
            measure_ref = group_ref[group_ref["measure"].eq(measure)].set_index("weight_variant")
            for variant in _WEIGHTS:
                observed = measure_ref.loc[variant] if variant in measure_ref.index else {}
                rate = observed.get("share")
                ref_n = observed.get("n_persons")
                ref_hh = observed.get("n_households")
                has_rate = pd.notna(rate)
                ref_suppressed = has_rate and (
                    pd.isna(ref_n) or pd.isna(ref_hh) or ref_n < _MIN_CELL or ref_hh < _MIN_CELL
                )
                status = "missing_reference"
                if ref_suppressed or suppressed:
                    status = "suppressed"
                elif has_rate:
                    status = "no_model_base" if lower is None else _srv_verdict(lower, high, rate)
                verdicts.append(status)
                failed = status in ("below_band", "above_band")
                row = {
                    **common, "weight_variant": variant, "status": "fail" if failed else status,
                    "failure_direction": status if failed else None,
                    "weight_role": "composition_sensitivity" if variant == "school_corrected" else "historical",
                }
                if has_rate and not ref_suppressed:
                    row.update({
                        "reference_share": rate,
                        "reference_n_persons": ref_n,
                        "reference_n_households": ref_hh,
                        "reference_kish_persons": observed.get("kish_persons"),
                        "reference_weighted_base": observed.get("weighted_base"),
                        "lower_difference_pp": 100 * (lower - rate) if lower is not None else None,
                        "upper_difference_pp": 100 * (high - rate) if high is not None else None,
                    })
                rows.append(row)
            verdict = verdicts[0] if verdicts[0] == verdicts[1] else "inconclusive"
            failed = verdict in ("below_band", "above_band")
            rows.append({
                **common,
                "weight_variant": "combined",
                "n_denominator": None if suppressed else n,
                "n_numerator": None if suppressed else int(classes[measure].sum()),
                "n_upper_numerator": None if suppressed else int(upper[measure].sum()),
                "n_unresolved": None if suppressed else int(classes["unknown"].sum()),
                "status": "fail" if failed else ("pass" if verdict == "pass" else "inconclusive"),
                "failure_direction": verdict if failed else None,
                "comparison_role": "weight_sensitivity",
            })
    return rows


def _mid_reference_fields(row):
    result = {
        "table_id": row["table_id"],
        "pdf_page": row["pdf_page"],
        "reference_day_scope": row["day_scope"],
        "reference_geography": "grossraum_braunschweig",
        "reference_population": row["population"],
        "reference_share": row["share"],
        "reference_mean_days": row["mean_days"],
        "reference_n_persons": row["n_unweighted"],
        "multiple_response": row["multiple_response"],
        "reference_role": row["role"],
    }
    if pd.notna(row["share"]):
        result["reference_lower_share"] = max(0.0, row["share"] - _MID_ROUNDING)
        result["reference_upper_share"] = min(1.0, row["share"] + _MID_ROUNDING)
    return result


def _survey_counts(eligible, cells, supports, gaps):
    """Both diaries must support a published paired comparison."""
    for households in supports:
        result = _counts(eligible, cells, households, gaps)
        if result["base"] is None:
            return result
    return result


def _p35_including_nonresponse(eligible, valid, unresolved, published, answers, measures, supports):
    """Protect the increment over valid answers and the remaining nonrespondents.

    On the paired base an original F can coincide with a valid effective
    response. Its measure counts then also differ between the two bases.
    """
    extra = published & ~valid
    cells = {
        "base": published, "extra": extra, "missing": unresolved & ~published,
        **{m: extra & answers[m] for m in measures},
    }
    gaps = [(answers[m], base) for base in (published, extra) for m in measures]
    return _survey_counts(eligible, cells, supports, gaps)


def _protect_paired_gaps(releases, table, measures, answers, supports):
    """Keep the paired sensitivity and withhold margins that expose its remainder."""
    paired, paired_f, valid_pair, unresolved_pair, published_pair = releases["effective_overlap", table]
    if paired["base"] is None:
        return

    def restricted(mask):
        return any(_restricted(mask, households) for households in supports)

    events = [answers[m] for m in measures]
    if table == "P35":
        events.append(answers["any_home"] & ~(answers["home_only"] | answers["mixed"]))

    def unsafe(gap, *, has_base=True):
        return gap.any() and any(
            restricted(gap & event) or (has_base and restricted(gap & ~event)) for event in events
        )

    for diary in ("effective", "effective_respondents"):
        counts, inclusive, valid, unresolved, published = releases[diary, table]
        valid_gap = valid & ~valid_pair
        # Unpaired P34.3 workers equal P35 valid places plus unresolved places.
        if table == "P34.3" and restricted(valid_gap & answers["worked"]):
            releases[diary, "P35"][0]["unresolved"] = None
        if counts["base"] is None:
            continue
        if unsafe(valid_gap):
            counts.update(dict.fromkeys(counts))
            inclusive["base"] = None
            continue
        if table != "P35":
            continue
        if restricted(unresolved & ~unresolved_pair):
            paired["unresolved"] = None
        if paired_f["base"] is None:
            continue
        # A valid effective answer paired with an original F enters only the
        # inclusive pair. The unpaired numerator is available even without F.
        gap = published & ~published_pair
        has_base = inclusive["base"] is not None
        if unsafe(gap, has_base=has_base) or (has_base and (
            restricted(gap & unresolved) or restricted(unresolved & ~unresolved_pair & ~published)
        )):
            paired_f["base"] = None


def _mid_comparison(days, reference, items, weekdays):
    rows = []
    overall = {"age_band": "all", "school_class": "all", "level": "total"}
    for scope, codes in _DAY_SCOPES.items():
        original_days = weekdays["original"].isin(codes)
        effective_days = weekdays["effective"].isin(codes)
        diaries = (
            ("original", original_days),
            ("effective", original_days),
            ("effective_overlap", original_days & effective_days),
            ("effective_respondents", effective_days),
        )
        tables = (
            ("P34.3", "valid_work", ("worked",)),
            ("P35", "valid_location", tuple(measure for measure in _MID_MEASURES if measure != "worked")),
        )
        releases = {}
        for diary, eligible in diaries:
            source = "original" if diary == "original" else "effective"
            items_for_source = items[source]
            households = days[f"{source}_H_ID"]
            for table, base, measures in tables:
                overlap = diary == "effective_overlap"
                valid = eligible & items_for_source[base]
                if overlap:
                    valid &= items["original"][base]
                unresolved = eligible & ~valid
                if table == "P35":
                    unresolved = eligible & items_for_source["worked"] & ~items_for_source[base]
                    if overlap:
                        unresolved &= items["original"]["p35_base"]
                cells = {"base": valid, "unresolved": unresolved}
                # The category intersections can disclose a small mixed or home-only cell.
                for measure in measures:
                    cells[measure] = valid & items_for_source[measure]
                if table == "P35":
                    cells["partial_home"] = cells["any_home"] & ~(cells["home_only"] | cells["mixed"])
                if source == "effective" and diary != "effective_overlap":
                    different = eligible & (original_days != effective_days)
                    for measure in measures:
                        cells[f"{measure}_weekday_change"] = cells[measure] & different
                    cells["base_weekday_change"] = valid & different
                supports = [households, days["original_H_ID"]] if overlap else [households]
                gaps = [(cells[m], valid) for m in measures]
                released = _survey_counts(eligible, cells, supports, gaps)
                published = None
                published_counts = {"base": None}
                if table == "P35" and released["base"] is not None:
                    published = eligible & items_for_source["p35_base"]
                    if overlap:
                        published &= items["original"]["p35_base"]
                    published_counts = _p35_including_nonresponse(
                        eligible, valid, unresolved, published, items_for_source, measures, supports
                    )
                releases[diary, table] = released, published_counts, valid, unresolved, published

        for table, _, measures in tables:
            _protect_paired_gaps(releases, table, measures, items["effective"],
                                 [days["effective_H_ID"], days["original_H_ID"]])
        for diary, _ in diaries:
            for table, base, measures in tables:
                released, published_counts, *_ = releases[diary, table]
                n = released["base"]
                published_n = published_counts["base"]
                for measure in measures:
                    count = released[measure]
                    model_share = count / n if n else None
                    row = {
                        **overall, "source": "mid", "diary": diary, "day_scope": scope,
                        "weight_variant": "published",
                        "model_geography": "all_model_residents",
                        "model_population": base, "table_id": table, "measure": measure,
                        "n_denominator": n, "n_numerator": count,
                        "n_unresolved": released["unresolved"],
                        "lower_share": model_share, "upper_share": model_share,
                        "comparison_role": "weekday_sensitivity" if "effective_" in diary else "descriptive",
                        "status": "suppressed" if n is None else ("descriptive" if n else "no_model_base"),
                    }
                    comparison_share = model_share
                    if table == "P35":
                        row["n_p35_including_nonresponse"] = published_n
                        comparison_share = (
                            (count + published_counts[measure]) / published_n
                            if published_n else None
                        )
                        row["p35_share_including_nonresponse"] = comparison_share
                    # The diagnostic unions C–E. P35 publishes these categories separately.
                    observed = reference[
                        reference["table_id"].eq(table) & reference["day_scope"].eq(scope)
                        & reference["measure"].eq(measure)
                    ]
                    if len(observed) == 1 and measure != "other_place":
                        row.update(_mid_reference_fields(observed.iloc[0]))
                        rate = row["reference_share"]
                        if comparison_share is not None and pd.notna(rate):
                            row["lower_difference_pp"] = 100 * (comparison_share - row["reference_upper_share"])
                            row["upper_difference_pp"] = 100 * (comparison_share - row["reference_lower_share"])
                    rows.append(row)

    # Preserve published categories and weekly quantities as their own evidence rows.
    for _, published in reference.iterrows():
        rows.append({
            **overall, "source": "mid_published", **_mid_reference_fields(published),
            "measure": published["measure"], "status": "descriptive",
            "comparison_role": "published_reference", "weight_variant": "published",
        })
    return rows


def _compatibility(mid, srv):
    pairs = (
        ("p35_home_vs_srv_full_home", "P35", "any_home", "full_home",
         "Home mention and full home day differ in event, denominator, geography and coverage"),
        ("p35_usual_vs_srv_own_trip", "P35", "usual_workplace", "own_trip",
         "A workplace mention and a final arrival measure different events"),
        ("p34_worked_vs_srv_not_neither", "P34.3", "worked", "neither",
         "The SrV neither category can include work elsewhere"),
        ("p14_frequency_vs_srv_weekly", "P14.2", "mean_days_per_week", None,
         "Weekly user definition, age and reporting period are unaligned"),
    )
    overall = {"age_band": "all", "school_class": "all", "level": "total"}
    rows = []
    for candidate, table, measure, counterpart, reason in pairs:
        mid_rows = mid[mid["table_id"].eq(table) & mid["measure"].eq(measure)]
        if table != "P14.2":
            mid_rows = mid_rows[mid_rows["day_scope"].eq("tue_thu")]
        mid_fields = _mid_reference_fields(mid_rows.iloc[0]) if len(mid_rows) == 1 else {}
        for variant in _WEIGHTS:
            srv_rows = srv[
                srv["weight_variant"].eq(variant) & srv["geography"].eq("zgb")
                & srv["age_band"].eq("all") & srv["school_class"].eq("all")
                & srv["measure"].eq(counterpart)
            ]
            row = {
                **overall, "source": "compatibility", "candidate": candidate,
                "measure": measure, "table_id": table, "counterpart_measure": counterpart,
                "weight_variant": variant, "status": "not_comparable", "exclusion_reason": reason,
                "comparison_role": "excluded_from_pooling", **mid_fields,
                "counterpart_geography": "zgb",
                "counterpart_population": "employed_valid_workday_answers" if counterpart else None,
                "counterpart_day_scope": "average_weekday" if counterpart else None,
            }
            if len(srv_rows) == 1:
                observed = srv_rows.iloc[0]
                counts = observed[["n_persons", "n_households"]]
                if counts.notna().all() and counts.ge(_MIN_CELL).all():
                    row["counterpart_n_persons"] = observed["n_persons"]
                    row["counterpart_kish_persons"] = observed["kish_persons"]
            rows.append(row)
    return rows


def _outcomes(days, groups, households):
    behaviour = []
    conflicts = []
    measures = {
        "own_arrival": days["own_arrival"],
        "mixed_diary_work": days["mid_mixed"],
        "full_home": _mask(days["srv_class"], "full_home"),
        "full_home_possible": days["full_home_possible"],
        "full_home_uncertain": days["full_home_possible"] & ~_mask(days["srv_class"], "full_home"),
        "unknown": _mask(days["srv_class"], "unknown"),
    }
    for name in ("business_trip", "work_in_progress"):
        if name in days:
            measures[name] = days[name]
    # Check differences within each nested pair. Keep the primary outcome
    # available even when a detail would disclose a small remainder.
    details = {}
    if "travel_on_full_home_day" in days:
        travel = days["travel_on_full_home_day"]
        details["travel_on_full_home_day"] = [travel, measures["full_home"] & ~travel]
    if "in_area_own_arrival" in days:
        inside = days["in_area_own_arrival"]
        details["in_area_own_arrival"] = [inside, measures["own_arrival"] ^ inside]
    if "broad_work_arrival" in days:
        broad = days["broad_work_arrival"]
        details["broad_work_arrival"] = [broad, broad & ~measures["own_arrival"]]
        if "business_trip" in measures:
            details["broad_work_arrival"].append(broad & ~measures["business_trip"])
    for population in ("all_residents", "srv_proxy"):
        for keys, eligible, gaps, suppress_base in groups[population]:
            cells = {name: eligible & mask for name, mask in measures.items()}
            released = _counts(
                eligible, cells, households, ((mask, gap) for gap in gaps for mask in measures.values()),
            )
            for name, masks in details.items():
                released[name] = _counts(
                    eligible, {i: eligible & mask for i, mask in enumerate(masks)}, households,
                    ((mask, gap) for gap in gaps for mask in masks),
                )[0]
            n = int(eligible.sum())
            for measure, count in released.items():
                if suppress_base:
                    count = None
                behaviour.append({
                    **keys, "population": population, "measure": measure, "count": count,
                    "n_denominator": n if count is not None else None,
                    "share": count / n if count is not None and n else None,
                    "suppressed": count is None,
                })
            if keys["level"] == "total":
                conflict = _counts(
                    eligible, {"conflict": eligible & days["conflict"]}, households,
                    ((days["conflict"], gap) for gap in gaps),
                )
                count = None if suppress_base else conflict["conflict"]
                conflicts.append({
                    **keys, "population": population, "measure": "conflict", "count": count,
                    "n_denominator": n if count is not None else None, "suppressed": count is None,
                })
    behaviour = pd.DataFrame(behaviour)
    for population in ("all_residents", "srv_proxy"):
        breakdown = behaviour["population"].eq(population) & ~behaviour["level"].eq("total")
        bad = behaviour.loc[breakdown & behaviour["suppressed"], "measure"]
        hide = breakdown & behaviour["measure"].isin(bad)
        behaviour.loc[hide, ["count", "n_denominator", "share"]] = np.nan
        behaviour.loc[hide, "suppressed"] = True
    return behaviour, pd.DataFrame(conflicts)


def _diary_behaviour(days, all_residents, households):
    rows = []
    cells_by_source = []
    for source in ("original", "effective"):
        weekday = pd.to_numeric(days[f"{source}_ST_WOTAG"], errors="coerce")
        cells = {code: _mask(weekday, code) for code in range(1, 8)}
        cells["unknown"] = ~weekday.isin(range(1, 8))
        cells_by_source.append(cells)
    original, effective = cells_by_source
    # Protect changes between waves as well as the marginal weekday counts.
    weekday_cells = {
        f"{source}_{code}": mask
        for source, cells in zip(("original", "effective"), cells_by_source)
        for code, mask in cells.items()
    }
    weekday_cells.update({
        f"changed_{code}": original[code] ^ effective[code] for code in original
    })
    released = _counts(all_residents, weekday_cells, households)
    if _counts(all_residents, weekday_cells, days["original_H_ID"])["original_1"] is None:
        released = dict.fromkeys(released)
    for source in ("original", "effective"):
        for code in original:
            count = released[f"{source}_{code}"]
            rows.append({
                "population": "all_residents", "measure": "diary_weekday", "diary": source,
                "weekday": code, "count": count, "suppressed": count is None,
                "n_denominator": len(days) if count is not None else None,
            })

    required = {"mechanism_eligible", "distance_bin", "replacement_executed"}
    if "replacement_executed" in days:
        replacement = {"replacement_executed": _mask(days["replacement_executed"], True)}
        count = _counts(all_residents, replacement, households)["replacement_executed"]
        rows.append({
            "population": "all_residents", "measure": "replacement_executed",
            "count": count, "suppressed": count is None,
            "n_denominator": len(days) if count is not None else None,
        })
    if not required.issubset(days):
        rows.append({"measure": "mechanism_home", "distance_bin": None, "status": "not_available"})
        return rows

    measured = _mask(days["mechanism_eligible"], True)
    distance = days["distance_bin"].where(~(measured & _mask(days["distance_bin"], "gt200")), "100_200")
    if (distance.notna() & ~distance.isin(COMMUTE_CLASS_LABELS)).any() or (measured & distance.isna()).any():
        raise ValueError("Invalid distance bands for the home-office mechanism")
    present = _mask(days["day_absence_state"], "present")
    matched = present & _mask(days["replacement_executed"], True)
    inherited = present & ~matched & (
        days["commute_day_state"].isna() | _mask(days["commute_day_state"], "")
    ) & _mask(pd.to_numeric(days["original_starb2"], errors="coerce"), MID_AT_HOME) & _mask(
        pd.to_numeric(days["original_P_STARB1"], errors="coerce"), MID_WORKED_ON_DAY
    )
    mechanism = []
    for population, cohort in (("mid_comparable", measured), ("outside_reference", ~measured)):
        bands = COMMUTE_CLASS_LABELS[:-1] if population == "mid_comparable" else (
            *COMMUTE_CLASS_LABELS, "no_usable_distance"
        )
        for band in bands:
            eligible = cohort & _mask(distance.fillna("no_usable_distance"), band)
            cells = {"n_matched": eligible & matched}
            if population == "mid_comparable":
                cells["n_inherited"] = eligible & inherited
            counts = _counts(eligible, cells, households)
            suppressed = counts["n_matched"] is None
            n = None if suppressed else int(eligible.sum())
            total = None
            if population == "mid_comparable" and not suppressed:
                total = counts["n_inherited"] + counts["n_matched"]
            mechanism.append({
                "population": population, "measure": "mechanism_home", "distance_bin": band,
                **counts, "n_denominator": n, "count": total,
                "share": total / n if n and total is not None else None,
                "suppressed": suppressed, "status": "suppressed" if suppressed else "descriptive",
            })
    if any(row["suppressed"] for row in mechanism):
        # A published total replacement count must not expose a withheld band.
        for row in mechanism:
            row.update(
                count=None, n_matched=None, n_inherited=None,
                share=None, suppressed=True, status="suppressed",
            )
    return rows + mechanism


def summarise_days(days: pd.DataFrame, references: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    """Return coverage, comparison, conflict and behaviour tables for employed residents.

    MiD comparison keys use P34.3/P35, mon_fri/tue_thu and the measures in
    _MID_MEASURES. Effective responses use original scope, with a second
    comparison on overlap and a sensitivity selected by effective weekdays.
    P35 shares use valid locations. Differences from published P35 shares
    use p35_share_including_nonresponse and its separate base including F.
    SrV counts are on the combined row once per estimand. Individual weight
    rows compare the same unweighted resident bounds with separate references.
    Optional mechanism fields are distance_bin (MiD labels, including gt200
    for transfers), mechanism_eligible (original comparable cohort) and
    replacement_executed (actual home-office swap recorded by the adapter).
    """
    days = days.reset_index(drop=True)
    if days["person_id"].isna().any() or days["person_id"].duplicated().any():
        raise ValueError("Expected one classified day per employed resident")
    if not days["srv_class"].isin(_SRV_CLASSES).all():
        raise ValueError("Unrecognised SrV day classification")
    classification_flags = days[["own_arrival", "full_home_possible", "mid_mixed", "conflict", "srv_in_scope"]]
    if not classification_flags.isin([True, False]).all().all():
        raise ValueError("Expected a non-missing classification flag for every resident")
    home_day = _mask(days["srv_class"], "full_home")
    possible = days["full_home_possible"].astype(bool)
    if (home_day & ~possible).any() or (
        possible & (~days["srv_class"].isin(("full_home", "unknown")) | days["own_arrival"])
    ).any():
        raise ValueError("The full-home bound disagrees with the classified day")
    if not days["school_class"].isin(_SCHOOLS).all() or not days["age_band"].isin(
        (*_AGE_BANDS, "outside")
    ).all():
        raise ValueError("Unrecognised school class or age band")

    srv = _survey_input(references["srv"], _SRV_COLUMNS, list(_SRV_COLUMNS[:5]))
    paired = srv[srv["weight_variant"].isin(_WEIGHTS)]
    sizes = paired.groupby(["geography", "age_band", "school_class", "measure"])[
        ["n_persons", "n_households"]
    ].nunique()
    if sizes.gt(1).any().any():
        raise ValueError("SrV weight variants have different respondent bases")
    mid = _survey_input(references["mid"], _MID_COLUMNS, ["table_id", "day_scope", "population", "measure"])
    # A general absence has no executed diary. Use the original household
    # for disclosure checks on these residents, leaving their answers missing.
    households = days["effective_H_ID"].fillna(days["original_H_ID"])
    items = {source: _day_items(days, source) for source in ("original", "effective")}
    # Align the reference-reader's labels with the model grouping and measures.
    mid["measure"] = mid["measure"].replace({"usual": "usual_workplace"})
    srv["age_band"] = srv["age_band"].replace({"outside_20_69": "outside"})
    weekdays = {
        source: pd.to_numeric(days[f"{source}_kernwo"], errors="coerce") for source in items
    }
    all_residents = pd.Series(True, index=days.index)
    resolved = days["kreis"].astype("string").str.fullmatch(r"[0-9]{5}", na=False).astype(bool)
    covered = days["kreis"].isin(_COVERED_KREISE)
    srv_scope = covered & _mask(weekdays["original"], 2)
    if not srv_scope.equals(_mask(days["srv_in_scope"], True)):
        raise ValueError("SrV flags must use the covered Kreise and original Tue–Thu diary")
    scopes = {
        "all_residents": all_residents,
        "resolved_kreis": resolved,
        "seven_kreis": covered,
        "srv_proxy": srv_scope,
    }
    if "srv_municipality" in days:
        scopes["surveyed_municipalities"] = srv_scope & days["srv_municipality"]
    groups = {population: [] for population in scopes}
    for level, age, school, group in _groups(days):
        keys = {"level": level, "age_band": age, "school_class": school}
        released = []
        for population, scope in scopes.items():
            eligible = scope & group
            # Keep the largest safe base if two nested scopes differ by a small cell.
            gaps = [previous & ~eligible for previous in released if not previous.equals(eligible)]
            suppress = _restricted(eligible, households) or any(_restricted(gap, households) for gap in gaps)
            if not suppress and not any(previous.equals(eligible) for previous in released):
                released.append(eligible)
            groups[population].append((keys, eligible, gaps, suppress))
    regional = []
    if "surveyed_municipalities" in groups:
        regional = _srv_comparison(days, groups["surveyed_municipalities"], srv, households)
        for row in regional:
            row["model_geography"] = "surveyed_municipalities"
            row["comparison_role"] = "municipal_footprint_" + row["comparison_role"]
    comparison = pd.DataFrame([
        *regional,
        *_srv_comparison(days, groups["srv_proxy"], srv, households),
        *_mid_comparison(days, mid, items, weekdays),
        *_compatibility(mid, srv),
    ])
    comparison["pooled_share"] = None
    behaviour, conflicts = _outcomes(days, groups, households)
    diary_behaviour = pd.DataFrame(_diary_behaviour(days, all_residents, households))
    return {
        "coverage": _coverage(days, groups, items, households),
        "survey_comparison": comparison,
        "conflicts": conflicts,
        "behaviour": pd.concat([behaviour, diary_behaviour], ignore_index=True),
    }
