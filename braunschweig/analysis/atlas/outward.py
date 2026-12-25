"""Data of the outward pages (German and English): region, travel, car use, a day, network, urban form.

Each builder returns ``(page, table)``: ``page`` is the block of the data package the page script
draws, ``table`` the values it shows, one row each and rounded as shown (written as ``data/<page>.csv``
beside the page; single numbers such as a headline or a count in a caption are in ``data/summary.csv``,
``build.summary_rows``). Every value is
a catalogue value of the indicator stage (or, for the network picture, the per-link volumes of the
run archive, with scaling and time window stated); nothing here invents a value, and every row
left out of a map is counted.
"""
from __future__ import annotations

import logging
import math

import numpy as np
import pandas as pd

from braunschweig.analysis.atlas import classes as _classes
from braunschweig.analysis.atlas import geometry as _geometry

LOGGER = logging.getLogger(__name__)

RS7_CODES = ("71", "72", "73", "74", "75", "76", "77")
SHARE_INDICATORS = ("MB03", "MB04")
TRAVEL_STATS = ("MB01", "MB02", "MB05", "MB06", "MB07", "MB08", "MB09")
#: Per-mode figures of the travel page: mean trip distance (MB13, by main mode) and mean speed (MB14, by leg mode).
PER_MODE = ("MB13", "MB14")


def mode_shares(stage, indicator_id: str, zone_system: str, modes: list, bound_pp: float, decimals: int) -> tuple:
    """``({zone_id: {mode: share, other: share}}, [zones without a share])`` of MB03/MB04, rounded once to
    the display ``decimals``. Every qualifier outside ``modes`` is summed into ``other``, and the build fails
    when that sum exceeds ``bound_pp`` in any zone. A zone without a share of a shown mode (no trips) is
    returned in the second list so that the page counts it; outside the municipality level it raises."""
    long = stage.long
    rows = long[(long["indicator_id"] == indicator_id) & (long["zone_system"] == zone_system)
                & (long["group_dimension"] == "all") & (long["zone_id"] != "unassigned")]
    if rows.empty:
        raise ValueError(f"no {indicator_id} rows in zone system {zone_system}")
    known = set(modes) | {"outside", "truck", "other"}
    unknown = sorted(set(rows["qualifier"]) - known)
    if unknown:
        raise ValueError(f"{indicator_id}: qualifiers {unknown} are neither shown modes nor known context modes")
    result, without_share = {}, []
    for zone_id, zone_rows in rows.groupby("zone_id"):
        values = dict(zip(zone_rows["qualifier"], zone_rows["value"].astype(float)))
        if any(math.isnan(values.get(mode, math.nan)) for mode in modes):
            without_share.append(str(zone_id))
            continue
        other = sum(value for qualifier, value in values.items() if qualifier not in modes and not math.isnan(value))
        if other > bound_pp:
            raise ValueError(f"{indicator_id} {zone_system}/{zone_id}: modes outside {modes} hold {other:.2f} pp "
                             f"(bound other_mode_bound_pp = {bound_pp}); show them or raise the bound knowingly")
        result[str(zone_id)] = {**{mode: round(values[mode], decimals) for mode in modes},
                                "other": round(other, decimals)}
    if without_share and zone_system != "gemeinde":
        raise ValueError(f"{indicator_id} {zone_system}: zones {without_share} have no share of a shown mode")
    return result, sorted(without_share)


def _study_area_rows(stage, indicator_id: str) -> pd.DataFrame:
    long = stage.long
    rows = long[(long["indicator_id"] == indicator_id) & (long["zone_system"] == "study_area")
                & (long["zone_id"] == "study_area") & (long["group_dimension"] == "all")]
    if rows.empty or rows["value"].isna().any():
        raise ValueError(f"{indicator_id}: no complete study-area rows in the long table")
    return rows


def _residents_present(stage) -> set:
    """Municipalities with residents in the model (an MB01 row)."""
    return set(stage.rows("MB01", "", "gemeinde")["zone_id"])


#: Indicators that do not depend on residents (workers, facilities, the network, emissions on the links): a missing
#: value there is never explained by "no residents".
TERRITORIAL_INDICATORS = ("US02", "US04", "US06", "CI14")


def no_value_reasons(gemeinde_ids: list, stage, values: dict, low: list, territorial: bool = False) -> dict:
    """Why a municipality has no value of ONE indicator: ``low`` (its cell is low_sample), ``none`` (no
    residents in the model; only for indicators of the residents) or ``missing`` (no row of the indicator).
    Only municipalities without a value get an entry, so the page hatches exactly those."""
    present, low = _residents_present(stage), set(low)
    reasons = {}
    for gid in gemeinde_ids:
        if gid in values:
            continue
        reasons[gid] = "low" if gid in low else "none" if gid not in present and not territorial else "missing"
    return reasons


def _reason_counts(reasons: dict) -> dict:
    return {reason: sum(1 for r in reasons.values() if r == reason) for reason in ("none", "low", "missing")}


def _log_no_value(label: str, n_municipalities: int, reasons: dict) -> None:
    """Log how many municipalities a map leaves without a value, by reason (the page shows the same counts)."""
    counts = _reason_counts(reasons)
    LOGGER.info("[atlas] %s: %d/%d municipalities with a value; no value: none %d, low %d, missing %d",
                label, n_municipalities - len(reasons), n_municipalities,
                counts["none"], counts["low"], counts["missing"])


def map_block(stage, gemeinde_ids: list, indicator_id: str, qualifier: str, spec: dict, residents_stage=None) -> dict:
    """One choropleth of the reliable municipality values plus the municipalities without a value and why.

    ``residents_stage`` names the table that knows which municipalities have residents (the compute stage);
    it defaults to ``stage`` and differs only for indicators of another stage (the climate stage)."""
    values, low = stage.gemeinde_values(indicator_id, qualifier)
    reasons = no_value_reasons(gemeinde_ids, residents_stage or stage, values, low,
                               territorial=indicator_id in TERRITORIAL_INDICATORS)
    _log_no_value(f"{indicator_id}:{qualifier}" if qualifier else indicator_id, len(gemeinde_ids), reasons)
    return {**_classes.choropleth(values, spec), "no_value": reasons, "no_value_counts": _reason_counts(reasons)}


def indicator_series(stage, gemeinde_ids: list, key: str, spec: dict, residents_stage=None) -> dict:
    """Map, settlement-type values and the study-area value of one ``indicator[:qualifier]`` key, each rounded
    once to the display decimals of its class spec (the block every map page with a series selector draws)."""
    indicator_id, _, qualifier = key.partition(":")
    decimals = spec["decimals"]
    return {"map": map_block(stage, gemeinde_ids, indicator_id, qualifier, spec, residents_stage),
            "rs7": _rs7_values(stage, indicator_id, qualifier, decimals),
            "study": round(stage.value(indicator_id, qualifier), decimals), "decimals": decimals}


def series_rows(key: str, series: dict) -> list:
    """The CSV rows of one series of :func:`indicator_series`."""
    rows = [{"series": key, "zone_system": "gemeinde", "zone_id": z, "value": v}
            for z, v in series["map"]["values"].items()]
    rows += [{"series": key, "zone_system": "regiostar7", "zone_id": z, "value": v} for z, v in series["rs7"].items()]
    rows.append({"series": key, "zone_system": "study_area", "zone_id": "study_area", "value": series["study"]})
    return rows


def _rs7_values(stage, indicator_id: str, qualifier: str, decimals: int) -> dict:
    rows = stage.rows(indicator_id, qualifier, "regiostar7")
    missing = sorted(rows.loc[rows["value"].isna(), "zone_id"])
    if missing:
        raise ValueError(f"{indicator_id} {qualifier!r}: settlement types {missing} have no value")
    return {z: round(float(v), decimals) for z, v in zip(rows["zone_id"], rows["value"])}


#: Qualifiers of TS05 (EU UMI HO.3 / AC.1) shown as facts of the region page, in order.
TS05_FACTS = (("HO.3_access_nodes", "region.fact_access_nodes"), ("AC.1_any_peak_window", "region.fact_frequent_nodes"))


def region_page(stage, views, gemeinden, scale, video, residents_ledger=None) -> tuple:
    """``residents_ledger`` (from :func:`pro.residents_ledger`) carries the residents the indicator stage leaves
    out of every per-resident figure; the page names their number under the headline (a known defect)."""
    ids = [g["id"] for g in gemeinden]
    block = map_block(stage, ids, "US01", "", views["classes"]["US01"])
    residents = stage.rows("US01", "", "study_area")
    residents_total = float(residents["numerator"].iloc[0])
    trips_total = float(stage.rows("MB01", "", "study_area")["numerator"].iloc[0]) * scale
    percent = views["decimals"]["percent"]
    facts = [
        {"key": "region.fact_municipalities", "value": len(gemeinden), "kind": "count"},
        {"key": "region.fact_districts", "value": len({g["kreis"] for g in gemeinden}), "kind": "count"},
        {"key": "region.fact_trips", "value": round(trips_total), "kind": "count"},
        {"key": "region.fact_car_vkm", "value": round(stage.value("TS01", "car")), "kind": "count"},
        # every TS02 qualifier (the schedule's transport modes), so no mode drops out of the sum
        {"key": "region.fact_pt_vkm", "value": round(float(_study_area_rows(stage, "TS02")["value"].sum())),
         "kind": "count"},
        {"key": "region.fact_stop_access", "value": round(stage.value("US07"), percent), "kind": "percent"},
        *[{"key": key, "value": round(stage.value("TS05", qualifier)), "kind": "count"} for qualifier, key in TS05_FACTS],
        {"key": "region.fact_links", "value": int(stage.report["counts"]["links_total"]), "kind": "count"},
    ]
    # "one agent per resident" is only true of a full sample; a sampled run gets the scaled wording
    headline_key = "region.headline_unit" if scale == 1.0 else "region.headline_unit_sampled"
    # the ledger counts persons of the sample; the page names them at full scale, like the headline
    excluded = round(residents_ledger["excluded"] * scale) if residents_ledger else 0
    page = {"id": "region", "register": "outward", "headline": round(residents_total), "headline_key": headline_key,
            "map": {"indicator": "US01", **block}, "facts": facts, "video": video, "residents_excluded": excluded,
            "residents_all": round(residents_ledger["simulation"] * scale) if residents_ledger else None}
    table = pd.DataFrame([{"zone_id": zone, "indicator_id": "US01", "value": value}
                          for zone, value in block["values"].items()])
    table = pd.concat([table, pd.DataFrame([{"zone_id": "study_area", "indicator_id": f["key"], "value": f["value"]}
                                            for f in facts])], ignore_index=True)
    return page, table


def per_mode_figures(stage, views, teleported: dict, gemeinde_ids: list, scale: float) -> dict:
    """MB13 (mean trip distance by main mode) and MB14 (mean speed by leg mode) of the shown modes, for the
    study area, every settlement type and the reliable municipality cells, rounded once.

    Trips of another main mode (outside, truck, other) are not in the table: their number (the MB13
    denominators, sampled trips, times ``scale`` = 1 / sample size: full-population scale like every outward
    count) is returned and logged. ``teleported`` (``{mode: km/h}`` from the run's config) marks the
    modes the simulation moves at a fixed speed: their MB14 is that speed, not a result of the traffic."""
    modes, known = list(views["modes"]), set(views["modes"]) | {"outside", "truck", "other"}
    figures, low_all = {}, set()
    for indicator_id in PER_MODE:
        decimals = views["decimals"][indicator_id]
        rows = stage.long[(stage.long["indicator_id"] == indicator_id) & (stage.long["group_dimension"] == "all")]
        unknown = sorted(set(rows["qualifier"]) - known)
        if unknown:
            raise ValueError(f"{indicator_id}: qualifiers {unknown} are neither shown modes nor known context modes")
        rs7, gemeinde, low = {}, {}, set()
        for mode in modes:
            for code, value in _rs7_values(stage, indicator_id, mode, decimals).items():
                rs7.setdefault(code, {})[mode] = value
            values, low_zones = stage.gemeinde_values(indicator_id, mode)
            low |= set(low_zones)
            for zone, value in values.items():
                gemeinde.setdefault(zone, {})[mode] = round(value, decimals)
        low_all |= low
        gemeinde = {zone: row for zone, row in gemeinde.items() if len(row) == len(modes)}
        figures[indicator_id] = {"study_area": {m: round(stage.value(indicator_id, m), decimals) for m in modes},
                                 "rs7": rs7, "gemeinde": gemeinde, "decimals": decimals}
    # a municipality is shown only with a value of every mode in BOTH tables (else its row would mix reliable and
    # missing cells); every other municipality is counted by reason (union over the two tables) and logged
    common = set.intersection(*(set(figures[i]["gemeinde"]) for i in PER_MODE))
    for indicator_id in PER_MODE:
        figures[indicator_id]["gemeinde"] = {z: r for z, r in figures[indicator_id]["gemeinde"].items() if z in common}
    reasons = no_value_reasons(gemeinde_ids, stage, {z: 0.0 for z in common}, sorted(low_all))
    left_out = _reason_counts(reasons)
    LOGGER.info("[atlas] MB13/MB14 per mode: %d of %d municipalities with a value of every mode; left out: none %d, "
                "low %d, missing %d", len(common), len(gemeinde_ids), left_out["none"], left_out["low"],
                left_out["missing"])
    study = stage.long[(stage.long["indicator_id"] == "MB13") & (stage.long["zone_system"] == "study_area")
                       & (stage.long["zone_id"] == "study_area") & (stage.long["group_dimension"] == "all")]
    other = study[~study["qualifier"].isin(modes)]
    other_trips = round(float(other["denominator"].fillna(0).sum()) * scale)
    shown_trips = round(float(study[study["qualifier"].isin(modes)]["denominator"].fillna(0).sum()) * scale)
    LOGGER.info("[atlas] MB13/MB14 per mode: %d trips of the shown modes, %d trips of other main modes (%s) not in "
                "the table", shown_trips, other_trips, ", ".join(sorted(other["qualifier"])))
    speed_decimals = views["decimals"]["MB14"]
    fixed = {mode: round(speed, speed_decimals) for mode, speed in sorted(teleported.items()) if mode in modes}
    return {"modes": modes, **figures, "other_trips": other_trips, "shown_trips": shown_trips, "fixed_speed": fixed,
            "left_out": left_out}


def eu_su1(stage, views) -> list:
    """MB16 (EU UMI SU.1 trips by mode class) for the study area, in the order of views.yml, rounded to trips."""
    rows = stage.long[(stage.long["indicator_id"] == "MB16") & (stage.long["zone_system"] == "study_area")
                      & (stage.long["zone_id"] == "study_area") & (stage.long["group_dimension"] == "all")]
    unknown = sorted(set(rows["qualifier"]) - set(views["eu_su1_classes"]))
    if unknown or rows.empty:
        raise ValueError(f"MB16: classes {unknown} are not in views.yml eu_su1_classes (or no study-area rows)")
    values = dict(zip(rows["qualifier"], rows["value"].astype(float)))
    return [{"class": name, "trips": round(values[name]) if name in values else None}
            for name in views["eu_su1_classes"]]


def travel_page(stage, views, gemeinden, teleported: dict | None = None, *, scale: float) -> tuple:
    modes, bound, percent = views["modes"], views["other_mode_bound_pp"], views["decimals"]["percent"]
    ids = [g["id"] for g in gemeinden]
    shares, no_value = {}, {}
    for indicator_id in SHARE_INDICATORS:
        gemeinde, _without = mode_shares(stage, indicator_id, "gemeinde", modes, bound, percent)
        # the municipality bars show reliable cells only, like every map (low_sample of the car share row)
        _values, low = stage.gemeinde_values(indicator_id, modes[0])
        gemeinde = {zone: value for zone, value in gemeinde.items() if zone not in set(low)}
        no_value[indicator_id] = no_value_reasons(ids, stage, gemeinde, low)
        _log_no_value(f"{indicator_id} mode shares", len(ids), no_value[indicator_id])
        shares[indicator_id] = {
            "study_area": mode_shares(stage, indicator_id, "study_area", modes, bound, percent)[0]["study_area"],
            "rs7": mode_shares(stage, indicator_id, "regiostar7", modes, bound, percent)[0],
            "gemeinde": gemeinde,
        }
    stats = {}
    for indicator_id in TRAVEL_STATS:
        decimals = views["decimals"].get(indicator_id, percent)
        gemeinde, _ = stage.gemeinde_values(indicator_id)
        stats[indicator_id] = {
            "study_area": round(stage.value(indicator_id), decimals),
            "rs7": _rs7_values(stage, indicator_id, "", decimals),
            "gemeinde": {z: round(v, decimals) for z, v in gemeinde.items()},
            "decimals": decimals,
        }
    present_rs7 = sorted(shares["MB03"]["rs7"])
    per_mode = per_mode_figures(stage, views, teleported or {}, ids, scale)
    page = {"id": "travel", "register": "outward", "headline": stats["MB01"]["study_area"],
            "modes": modes, "rs7": present_rs7, "shares": shares, "stats": stats, "per_mode": per_mode,
            "eu_su1": eu_su1(stage, views),
            "no_value": no_value, "no_value_counts": {k: _reason_counts(v) for k, v in no_value.items()}}
    rows = []
    # one block per indicator, with a value (statistics) or a value per mode (shares, per-mode figures) for the whole
    # area, every settlement type and every municipality the page can select
    by_indicator = {**shares, **stats, **{indicator_id: per_mode[indicator_id] for indicator_id in PER_MODE}}
    for indicator_id, block in by_indicator.items():
        for level, zone_system in (("study_area", "study_area"), ("rs7", "regiostar7"), ("gemeinde", "gemeinde")):
            zones = {"study_area": block["study_area"]} if level == "study_area" else block[level]
            for zone_id, cell in zones.items():
                for qualifier, value in (cell if isinstance(cell, dict) else {"": cell}).items():
                    rows.append({"indicator_id": indicator_id, "zone_system": zone_system, "zone_id": zone_id,
                                 "qualifier": qualifier, "value": value})
    rows.extend({"indicator_id": "MB16", "zone_system": "study_area", "zone_id": "study_area",
                 "qualifier": r["class"], "value": r["trips"]} for r in page["eu_su1"])
    # the trip counts of the per-mode caption (full-population scale), so every shown number is in the CSV
    rows.extend({"indicator_id": "trips", "zone_system": "study_area", "zone_id": "study_area", "qualifier": q,
                 "value": per_mode[key]} for q, key in (("shown_modes", "shown_trips"), ("other_main_modes", "other_trips")))
    return page, pd.DataFrame(rows)


def _group_rows(stage, indicator_id: str, qualifier: str, dimension: str) -> pd.DataFrame:
    long = stage.long
    return long[(long["indicator_id"] == indicator_id) & (long["qualifier"] == qualifier)
                & (long["zone_system"] == "study_area") & (long["zone_id"] == "study_area")
                & (long["group_dimension"] == dimension)]


def groups_page(stage, views, *, scale: float) -> tuple:
    """Study-area cells of the long table by person group: MB03 mode shares and the per-resident figures of
    ``views.yml groups.figures`` per group value, rounded once. A group value the stage holds but views.yml does
    not list, or a listed value without a row, stops the build; a ``low_sample`` cell is shown without a value
    and counted (and logged). The persons per group (``n_persons_sample`` of the MB03 cell, sampled persons) are
    shown times ``scale`` = 1 / sample size, at full-population scale like every outward count."""
    modes, bound, percent = views["modes"], views["other_mode_bound_pp"], views["decimals"]["percent"]
    figures = list(views["groups"]["figures"])
    decimals = {f: views["decimals"].get(f, percent) for f in figures}
    known = set(modes) | {"outside", "truck", "other"}
    dimensions, rows, low_cells = [], [], 0
    whole = {"shares": mode_shares(stage, "MB03", "study_area", modes, bound, percent)[0]["study_area"],
             "figures": {f: round(stage.value(f), decimals[f]) for f in figures}}
    rows.extend({"group_dimension": "all", "group_value": "all", "indicator_id": "MB03", "qualifier": m, "value": v}
                for m, v in whole["shares"].items())
    rows.extend({"group_dimension": "all", "group_value": "all", "indicator_id": f, "qualifier": "", "value": v}
                for f, v in whole["figures"].items())
    for dimension, listed in views["groups"]["dimensions"].items():
        listed = [str(v) for v in listed]
        car = _group_rows(stage, "MB03", modes[0], dimension)
        present = set(car["group_value"])
        if present - set(listed) or set(listed) - present:
            raise ValueError(f"group {dimension}: the stage holds {sorted(present)}, views.yml lists {listed}; "
                             "list every value the stage writes (none may be dropped or invented)")
        values = []
        for value in listed:
            cell = {"value": value, "shares": None, "figures": {}, "low": False}
            share_rows = stage.long[(stage.long["indicator_id"] == "MB03") & (stage.long["zone_system"] == "study_area")
                                    & (stage.long["zone_id"] == "study_area")
                                    & (stage.long["group_dimension"] == dimension)
                                    & (stage.long["group_value"] == value)]
            unknown = sorted(set(share_rows["qualifier"]) - known)
            if unknown:
                raise ValueError(f"MB03 group {dimension}={value}: unknown qualifiers {unknown}")
            low = bool(share_rows["low_sample"].any())
            persons = share_rows["n_persons_sample"].max()
            cell["persons"] = None if pd.isna(persons) else round(float(persons) * scale)
            if low:
                cell["low"] = True
                low_cells += 1
            else:
                shares = dict(zip(share_rows["qualifier"], share_rows["value"].astype(float)))
                other = sum(v for q, v in shares.items() if q not in modes and not math.isnan(v))
                if other > bound:
                    raise ValueError(f"MB03 group {dimension}={value}: other modes hold {other:.2f} pp (bound {bound})")
                if any(math.isnan(shares.get(m, math.nan)) for m in modes):
                    raise ValueError(f"MB03 group {dimension}={value}: a shown mode has no share")
                cell["shares"] = {**{m: round(shares[m], percent) for m in modes}, "other": round(other, percent)}
                for figure in figures:
                    frame = _group_rows(stage, figure, "", dimension)
                    frame = frame[frame["group_value"] == value]
                    if len(frame) != 1 or pd.isna(frame["value"].iloc[0]):
                        raise ValueError(f"{figure} group {dimension}={value}: expected one value, got {len(frame)}")
                    cell["figures"][figure] = round(float(frame["value"].iloc[0]), decimals[figure])
                rows.extend({"group_dimension": dimension, "group_value": value, "indicator_id": "MB03",
                             "qualifier": m, "value": v} for m, v in cell["shares"].items())
                rows.extend({"group_dimension": dimension, "group_value": value, "indicator_id": f, "qualifier": "",
                             "value": v} for f, v in cell["figures"].items())
            if cell["persons"] is not None:
                rows.append({"group_dimension": dimension, "group_value": value, "indicator_id": "persons",
                             "qualifier": "", "value": cell["persons"]})
            values.append(cell)
        dimensions.append({"id": dimension, "values": values})
    LOGGER.info("[atlas] groups: %d dimensions, %d cells, %d low_sample cells shown without a value",
                len(dimensions), sum(len(d["values"]) for d in dimensions), low_cells)
    page = {"id": "groups", "register": "outward", "modes": modes, "figures": figures, "decimals": decimals,
            "dimensions": dimensions, "whole": whole, "low_cells": low_cells,
            "headline": whole["figures"][figures[0]]}
    return page, pd.DataFrame(rows, columns=["group_dimension", "group_value", "indicator_id", "qualifier", "value"])


CAR_PAGE_SERIES = [("MB03", mode) for mode in ("car", "car_passenger", "pt", "bicycle", "walk")] + \
                  [("MB04", mode) for mode in ("car", "car_passenger", "pt", "bicycle", "walk")] + \
                  [("MB17", ""), ("MB10", ""), ("MB12", ""), ("MB11", "")]
#: Series shown as a percentage (every other series is a plain number in the decimals of its class spec).
PERCENT_SERIES_PREFIXES = ("MB03", "MB04", "MB10", "MB11", "US05", "CI11", "CI12")


def series_format(key: str, spec: dict) -> dict:
    """How the script formats a series: percent or number, in the display decimals of its class spec."""
    return {"kind": "percent" if key.split(":")[0] in PERCENT_SERIES_PREFIXES else "number",
            "decimals": spec["decimals"]}


def car_page(stage, views, gemeinden) -> tuple:
    ids = [g["id"] for g in gemeinden]
    maps, rs7, study, formats, rows = {}, {}, {}, {}, []
    for indicator_id, qualifier in CAR_PAGE_SERIES:
        key = f"{indicator_id}:{qualifier}" if qualifier else indicator_id
        spec = views["classes"][key]
        series = indicator_series(stage, ids, key, spec)
        maps[key], rs7[key], study[key] = series["map"], series["rs7"], series["study"]
        formats[key] = series_format(key, spec)
        rows.extend(series_rows(key, series))
    page = {"id": "car", "register": "outward", "headline": study["MB03:car"], "maps": maps, "rs7": rs7,
            "study": study, "formats": formats, "series": [k for k in maps]}
    return page, pd.DataFrame(rows)


def check_hour_grid(mb18: pd.DataFrame, modes: list, last_hour: int) -> None:
    """Raise unless every zone holds one value for every mode of the stage in every hour from 0 to ``last_hour``.

    The stage writes this full grid, zeros included (``indicators.behaviour.departure_hour_rows``); a missing cell is a
    damaged or cut table and would otherwise be drawn as an hour without departures. ``modes``: the shown modes;
    ``last_hour``: what the stage report states (``mb18_last_hour``), because a table cut at its end in every zone still
    looks complete by itself."""
    raw_modes = sorted(set(mb18["raw_mode"]))
    missing_modes = sorted(set(modes) - set(raw_modes))
    if missing_modes:
        raise ValueError(f"MB18: the long table holds no rows of the shown modes {missing_modes}")
    expected = len(raw_modes) * (last_hour + 1)
    keys = mb18[["zone_system", "zone_id", "raw_mode", "hour"]]
    cells = keys.groupby(["zone_system", "zone_id"]).size()
    broken = sorted("/".join(zone) for zone in cells.index[cells != expected])
    if "study_area" not in set(mb18["zone_system"]):
        raise ValueError("MB18: the long table holds no rows of the study area")
    if broken or keys.duplicated().any() or not mb18["hour"].between(0, last_hour).all() or mb18["value"].isna().any():
        raise ValueError(f"MB18: the hour profile is incomplete (expected {len(raw_modes)} modes x hours 0 to {last_hour} "
                         f"once per zone, every cell with a value; zones with another number of cells: {broken[:5]}); a "
                         "missing cell is not an hour without departures")


def day_page(stage, views, *, scale: float) -> tuple:
    """Departures by hour (MB18, already at full-population scale in the stage) for the study area and per
    municipality; the count of departures after 24:00 (a sampled count in the stage report) times ``scale``."""
    day, modes = views["day"], [*views["modes"], "other"]
    long = stage.long
    mb18 = long[(long["indicator_id"] == "MB18") & (long["group_dimension"] == "all") & (long["zone_id"] != "unassigned")]
    if mb18.empty:
        raise ValueError("the indicator stage holds no MB18 rows (departures by hour); run the indicator stage of a "
                         "version that computes MB18")
    split = mb18["qualifier"].str.split("/", n=1, expand=True)
    mb18 = mb18.assign(raw_mode=split[0], mode=split[0], hour=split[1].astype(int))
    counts = stage.report["counts"]
    check_hour_grid(mb18, views["modes"], int(counts["mb18_last_hour"]))
    # Modes outside the shown list go to "other" (the stage already sums unknown modes there).
    mb18["mode"] = mb18["mode"].where(mb18["mode"].isin(modes), "other")
    first, last = day["first_hour"], day["last_hour"]
    hours = list(range(first, last + 1))

    def profile(frame):
        table = frame.groupby(["mode", "hour"])["value"].sum()
        return {mode: [round(float(table.get((mode, hour), 0.0))) for hour in hours] for mode in modes}

    study = mb18[mb18["zone_system"] == "study_area"]
    total = float(study["value"].sum())
    shown = float(study[study["hour"].between(first, last)]["value"].sum())
    if total - shown > 0:
        raise ValueError(f"MB18: {total - shown:.0f} departures lie outside the drawn hours {first}-{last} "
                         "(views.yml day.first_hour/last_hour); widen the window instead of dropping them")
    gemeinde = {zone: profile(frame) for zone, frame in mb18[mb18["zone_system"] == "gemeinde"].groupby("zone_id")}
    peak = max(sum(series[mode][i] for mode in modes) for series in gemeinde.values() for i in range(len(hours)))
    radius_per_sqrt = day["max_circle_radius"] / math.sqrt(peak) if peak > 0 else 0.0
    page = {"id": "day", "register": "outward", "hours": hours, "modes": modes, "study": profile(study),
            "gemeinde": gemeinde, "radius_per_sqrt_trip": radius_per_sqrt,
            "after_24h": round(float(counts["mb18_departures_after_24h"]) * scale),
            "headline": round(total)}
    rows = [{"zone_system": "study_area", "zone_id": "study_area", "mode": m, "hour": h, "trips": v}
            for m in modes for h, v in zip(hours, page["study"][m])]
    rows += [{"zone_system": "gemeinde", "zone_id": z, "mode": m, "hour": h, "trips": v}
             for z, series in gemeinde.items() for m in modes for h, v in zip(hours, series[m])]
    return page, pd.DataFrame(rows)


def network_page(stage, views, links: pd.DataFrame, projector, sample_size: float, day_end: str,
                 known_defects: list = ()) -> tuple:
    """Daily volume classes of the links (final iteration, scaled by 1/sample size, whole simulated day,
    which ends at ``day_end``, the qsim endTime of the run's config). ``known_defects``: the text keys of the
    defects found in this run (``views.known_defects``)."""
    for column in ("vol_car", "vol_truck"):
        missing = int(links[column].isna().sum())
        if missing:
            raise ValueError(f"output_links.csv.gz: {missing} links have no {column}; the classes would not add up")
    net = views["network"]
    group_of = {road_class: group for group, classes in net["road_groups"].items() for road_class in classes}
    highway = links["osm:way:highway"].fillna("").astype(str)
    group = highway.map(group_of).fillna("other")
    segments = _geometry.link_segments(links)
    layers, counts = {}, {}
    for vehicle, column in (("car", "vol_car"), ("truck", "vol_truck")):
        volume = links[column].astype(float) / sample_size
        breaks = net["volume_breaks"][vehicle]
        classes = []
        for index, low in enumerate(breaks):
            high = breaks[index + 1] if index + 1 < len(breaks) else math.inf
            selected = (volume >= low) & (volume < high)
            by_group = {g: _geometry.segments_path(segments[selected & (group == g)], projector)
                        for g in [*net["road_groups"], "other"]}
            classes.append({"lo": low, "hi": None if math.isinf(high) else high, "width": net["line_width_px"][index],
                            "n": int(selected.sum()), "paths": {g: d for g, d in by_group.items() if d}})
        layers[vehicle] = classes
        counts[vehicle] = {"drawn": int((volume >= breaks[0]).sum()), "below": int((volume < breaks[0]).sum()),
                           "total": int(len(volume))}
        LOGGER.info("[atlas] network %s: %d/%d links drawn, %d below the first class (%s vehicles)",
                    vehicle, counts[vehicle]["drawn"], counts[vehicle]["total"], counts[vehicle]["below"], breaks[0])
    ts01 = {}
    long = stage.long
    rows = long[(long["indicator_id"] == "TS01") & (long["zone_system"] == "study_area")
                & (long["zone_id"] == "study_area") & long["qualifier"].str.contains("/")]
    for vehicle in ("car", "truck"):
        by_class = rows[rows["qualifier"].str.startswith(vehicle + "/")]
        grouped = {}
        for qualifier, value in zip(by_class["qualifier"], by_class["value"].astype(float)):
            road_class = qualifier.split("/", 1)[1]
            key = group_of.get(road_class, "other")
            grouped[key] = grouped.get(key, 0.0) + value
        total = stage.value("TS01", vehicle)
        if abs(sum(grouped.values()) - total) > 1e-6 * max(total, 1.0):
            raise ValueError(f"TS01 {vehicle}: road classes sum to {sum(grouped.values())}, total is {total}")
        ts01[vehicle] = {"total": round(total), "groups": {g: round(grouped.get(g, 0.0)) for g in [*net["road_groups"], "other"]}}
    other_classes = sorted(set(highway[group == "other"]))
    # TS03 passes MATSim's TrafficAnalysis through; its road-type column holds the classes it knows (catalogue G04),
    # which the page names, so a single class is never read as a breakdown.
    ts03_classes = sorted({q.split("/", 1)[1] for q in stage.long.loc[stage.long["indicator_id"] == "TS03", "qualifier"]
                           if "/" in q and q.split("/", 1)[1] != "all"})
    ts03 = {"congestion_index": round(stage.value("TS03", "congestion_index/all"), views["decimals"]["TS03_index"]),
            "speed_kmh": round(stage.value("TS03", "avg_speed_kmh/all"), views["decimals"]["TS03_speed"]),
            "road_types": ts03_classes,
            "decimals": {"index": views["decimals"]["TS03_index"], "speed": views["decimals"]["TS03_speed"]}}
    page = {"id": "network", "register": "outward", "headline": ts01["car"]["total"], "layers": layers,
            "counts": counts, "ts01": ts01, "groups": [*net["road_groups"], "other"], "other_classes": other_classes,
            "sample_size": sample_size, "day_end": day_end, "ts03": ts03, "known_defects": list(known_defects)}
    rows = [{"indicator_id": "TS01", "vehicle": v, "road_group": g, "value": km, "unit": "vehicle-km"}
            for v, block in ts01.items() for g, km in {"all": block["total"], **block["groups"]}.items()]
    rows += [{"indicator_id": f"TS03:{name}", "vehicle": "", "road_group": "all", "value": ts03[name], "unit": unit}
             for name, unit in (("congestion_index", "index"), ("speed_kmh", "km/h"))]
    return page, pd.DataFrame(rows)


def form_page(stage, views, gemeinden) -> tuple:
    """Scatter and map of the relations plus the urban-form maps. The CSV holds the numbers the page names
    (``labels``), not the dot positions (``values``, one decimal finer): one row per municipality with a value of the
    explanatory indicator, whose map and readout show it also where the outcome has none (no dot there)."""
    ids = [g["id"] for g in gemeinden]
    relations = stage.relations.set_index("hypothesis_id")
    shown, values, labels, maps, rows, decimals_of = [], {}, {}, {}, [], {}
    for hypothesis_id in views["relations"]:
        if hypothesis_id not in relations.index:
            raise ValueError(f"relation {hypothesis_id} is not in indicator_relations_gemeinde.csv")
        relation = relations.loc[hypothesis_id]
        if relation["status"] != "computed":
            raise ValueError(f"relation {hypothesis_id} has status {relation['status']}; only computed ones are shown")
        for side in ("explanatory", "outcome"):
            key = str(relation[side])
            if key not in values:
                indicator_id, _, qualifier = key.partition(":")
                series, _ = stage.gemeinde_values(indicator_id, qualifier)
                spec = views["classes"].get(key)
                decimals = spec["decimals"] if spec else 1
                # positions one decimal finer than the label, so the scatter does not stack on whole numbers
                values[key] = {zone: round(value, decimals + 1) for zone, value in series.items()}
                # the shown number is rounded once, from the stage value, like on every other page
                labels[key] = {zone: round(value, decimals) for zone, value in series.items()}
                decimals_of[key] = decimals
        x, y = str(relation["explanatory"]), str(relation["outcome"])
        if x not in maps:  # also when x was read before as the outcome of an earlier relation
            if x not in views["classes"]:
                raise ValueError(f"views.yml has no classes for {x}, the explanatory side of {hypothesis_id}")
            indicator_id, _, qualifier = x.partition(":")
            maps[x] = map_block(stage, ids, indicator_id, qualifier, views["classes"][x])
        common = sorted(set(values[x]) & set(values[y]))
        if len(common) != int(relation["n_municipalities"]):
            raise ValueError(f"{hypothesis_id}: {len(common)} municipalities with both values, the relation used "
                             f"{relation['n_municipalities']}; the scatter must show the points the number was made of")
        shown.append({"id": hypothesis_id, "x": x, "y": y, "rho": round(float(relation["spearman_rho"]), 2),
                      "n": int(relation["n_municipalities"]), "expected_sign": relation["expected_sign"],
                      "mechanism": relation["mechanism"],
                      "log_x": bool((views["classes"].get(x) or {}).get("axis") == "log")})
        rows.extend({"hypothesis_id": hypothesis_id, "zone_system": "gemeinde", "zone_id": z,
                     "explanatory": labels[x][z], "outcome": labels[y].get(z)} for z in sorted(labels[x]))
    # urban-form indicators of their own (no relation names them): map, settlement types and whole area
    indicators, formats = {}, {}
    for key in views["form_indicators"]:
        spec = views["classes"][key]
        indicators[key] = indicator_series(stage, ids, key, spec)
        formats[key] = series_format(key, spec)
        rows.extend({"hypothesis_id": "", **row} for row in series_rows(key, indicators[key]))
    page = {"id": "form", "register": "outward", "relations": shown, "values": values, "labels": labels,
            "maps": maps, "decimals": decimals_of, "indicators": indicators, "indicator_keys": list(indicators),
            "formats": formats}
    return page, pd.DataFrame(rows)


def residents_by_gemeinde(stage) -> dict:
    rows = stage.rows("US01", "", "gemeinde")
    return {z: float(n) for z, n in zip(rows["zone_id"], rows["numerator"]) if not pd.isna(n)}


def rs7_by_gemeinde(link_zones: pd.DataFrame) -> dict:
    """RegioStaR-7 type of every municipality as the indicator stage assigned it (from its link zones);
    a municipality with two types raises."""
    pairs = link_zones[["gemeinde", "regiostar7"]].drop_duplicates()
    pairs = pairs[pairs["gemeinde"] != "unassigned"]
    duplicated = pairs[pairs["gemeinde"].duplicated(keep=False)]
    if not duplicated.empty:
        raise ValueError(f"municipalities with more than one RegioStaR-7 type in link_zones: {duplicated.head()}")
    return dict(zip(pairs["gemeinde"], pairs["regiostar7"]))


def numpy_safe(value):
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, (np.floating,)):
        return float(value)
    raise TypeError(type(value))
