"""Data of the outward pages (German and English): region, travel, car use, a day, network, urban form.

Each builder returns ``(page, table)``: ``page`` is the block of the data package the page script
draws, ``table`` the rows it shows (written as ``data/<page>.csv`` beside the page). Every value is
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
TRAVEL_STATS = ("MB01", "MB02", "MB05", "MB06", "MB08")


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


def no_value_reasons(gemeinde_ids: list, stage, values: dict, low: list) -> dict:
    """Why a municipality has no value of ONE indicator: ``low`` (its cell is low_sample), ``none`` (no
    residents in the model) or ``missing`` (no row of the indicator). Only municipalities without a value
    get an entry, so the page hatches exactly those (never one that has a value)."""
    present, low = _residents_present(stage), set(low)
    reasons = {}
    for gid in gemeinde_ids:
        if gid in values:
            continue
        reasons[gid] = "low" if gid in low else "none" if gid not in present else "missing"
    return reasons


def _reason_counts(reasons: dict) -> dict:
    return {reason: sum(1 for r in reasons.values() if r == reason) for reason in ("none", "low", "missing")}


def _log_no_value(label: str, n_municipalities: int, reasons: dict) -> None:
    """Log how many municipalities a map leaves without a value, by reason (the page shows the same counts)."""
    counts = _reason_counts(reasons)
    LOGGER.info("[atlas] %s: %d/%d municipalities with a value; no value: none %d, low %d, missing %d",
                label, n_municipalities - len(reasons), n_municipalities,
                counts["none"], counts["low"], counts["missing"])


def map_block(stage, gemeinde_ids: list, indicator_id: str, qualifier: str, spec: dict) -> dict:
    """One choropleth of the reliable municipality values plus the municipalities without a value and why."""
    values, low = stage.gemeinde_values(indicator_id, qualifier)
    reasons = no_value_reasons(gemeinde_ids, stage, values, low)
    _log_no_value(f"{indicator_id}:{qualifier}" if qualifier else indicator_id, len(gemeinde_ids), reasons)
    return {**_classes.choropleth(values, spec), "no_value": reasons, "no_value_counts": _reason_counts(reasons)}


def _rs7_values(stage, indicator_id: str, qualifier: str, decimals: int) -> dict:
    rows = stage.rows(indicator_id, qualifier, "regiostar7")
    missing = sorted(rows.loc[rows["value"].isna(), "zone_id"])
    if missing:
        raise ValueError(f"{indicator_id} {qualifier!r}: settlement types {missing} have no value")
    return {z: round(float(v), decimals) for z, v in zip(rows["zone_id"], rows["value"])}


def region_page(stage, views, gemeinden, scale, video) -> tuple:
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
        {"key": "region.fact_links", "value": int(stage.report["counts"]["links_total"]), "kind": "count"},
    ]
    # "one agent per resident" is only true of a full sample; a sampled run gets the scaled wording
    headline_key = "region.headline_unit" if scale == 1.0 else "region.headline_unit_sampled"
    page = {"id": "region", "register": "outward", "headline": round(residents_total), "headline_key": headline_key,
            "map": {"indicator": "US01", **block}, "facts": facts, "video": video}
    table = pd.DataFrame([{"zone_id": zone, "indicator_id": "US01", "value": value}
                          for zone, value in block["values"].items()])
    table = pd.concat([table, pd.DataFrame([{"zone_id": "study_area", "indicator_id": f["key"], "value": f["value"]}
                                            for f in facts])], ignore_index=True)
    return page, table


def travel_page(stage, views, gemeinden) -> tuple:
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
        }
    present_rs7 = sorted(shares["MB03"]["rs7"])
    page = {"id": "travel", "register": "outward", "headline": stats["MB01"]["study_area"],
            "modes": modes, "rs7": present_rs7, "shares": shares, "stats": stats,
            "no_value": no_value, "no_value_counts": {k: _reason_counts(v) for k, v in no_value.items()}}
    rows = []
    for indicator_id, by_level in shares.items():
        for level in ("rs7", "gemeinde"):
            for zone_id, values in by_level[level].items():
                rows.extend({"indicator_id": indicator_id, "zone_system": level, "zone_id": zone_id,
                             "qualifier": mode, "value": value} for mode, value in values.items())
        rows.extend({"indicator_id": indicator_id, "zone_system": "study_area", "zone_id": "study_area",
                     "qualifier": mode, "value": value} for mode, value in by_level["study_area"].items())
    return page, pd.DataFrame(rows)


CAR_PAGE_SERIES = [("MB03", mode) for mode in ("car", "car_passenger", "pt", "bicycle", "walk")] + \
                  [("MB04", mode) for mode in ("car", "car_passenger", "pt", "bicycle", "walk")] + \
                  [("MB17", ""), ("MB10", "")]


def car_page(stage, views, gemeinden) -> tuple:
    ids = [g["id"] for g in gemeinden]
    maps, rs7, study, rows = {}, {}, {}, []
    for indicator_id, qualifier in CAR_PAGE_SERIES:
        key = f"{indicator_id}:{qualifier}" if qualifier else indicator_id
        spec = views["classes"][key]
        maps[key] = map_block(stage, ids, indicator_id, qualifier, spec)
        rs7[key] = _rs7_values(stage, indicator_id, qualifier, spec["decimals"])
        study[key] = round(stage.value(indicator_id, qualifier), spec["decimals"])
        rows.extend({"series": key, "zone_system": "gemeinde", "zone_id": z, "value": v}
                    for z, v in maps[key]["values"].items())
        rows.extend({"series": key, "zone_system": "regiostar7", "zone_id": z, "value": v} for z, v in rs7[key].items())
        rows.append({"series": key, "zone_system": "study_area", "zone_id": "study_area", "value": study[key]})
    page = {"id": "car", "register": "outward", "headline": study["MB03:car"], "maps": maps, "rs7": rs7,
            "study": study, "series": [k for k in maps]}
    return page, pd.DataFrame(rows)


def day_page(stage, views) -> tuple:
    day, modes = views["day"], [*views["modes"], "other"]
    long = stage.long
    mb18 = long[(long["indicator_id"] == "MB18") & (long["group_dimension"] == "all") & (long["zone_id"] != "unassigned")]
    if mb18.empty:
        raise ValueError("the indicator stage holds no MB18 rows (departures by hour); run the indicator stage of a "
                         "version that computes MB18")
    split = mb18["qualifier"].str.split("/", n=1, expand=True)
    mb18 = mb18.assign(mode=split[0], hour=split[1].astype(int))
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
            "after_24h": int(stage.report["counts"].get("mb18_departures_after_24h", 0)),
            "headline": round(total)}
    rows = [{"zone_system": "study_area", "zone_id": "study_area", "mode": m, "hour": h, "trips": v}
            for m in modes for h, v in zip(hours, page["study"][m])]
    rows += [{"zone_system": "gemeinde", "zone_id": z, "mode": m, "hour": h, "trips": v}
             for z, series in gemeinde.items() for m in modes for h, v in zip(hours, series[m])]
    return page, pd.DataFrame(rows)


def network_page(stage, views, links: pd.DataFrame, projector, sample_size: float, day_end: str) -> tuple:
    """Daily volume classes of the links (final iteration, scaled by 1/sample size, whole simulated day,
    which ends at ``day_end``, the qsim endTime of the run's config)."""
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
    page = {"id": "network", "register": "outward", "headline": ts01["car"]["total"], "layers": layers,
            "counts": counts, "ts01": ts01, "groups": [*net["road_groups"], "other"], "other_classes": other_classes,
            "sample_size": sample_size, "day_end": day_end}
    table = pd.DataFrame([{"vehicle": v, "road_group": g, "vehicle_km": km} for v, block in ts01.items()
                          for g, km in block["groups"].items()])
    return page, table


def form_page(stage, views, gemeinden) -> tuple:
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
                if side == "explanatory":
                    if spec is None:
                        raise ValueError(f"views.yml has no classes for {key}, the explanatory side of {hypothesis_id}")
                    maps[key] = map_block(stage, ids, indicator_id, qualifier, spec)
        x, y = str(relation["explanatory"]), str(relation["outcome"])
        common = sorted(set(values[x]) & set(values[y]))
        if len(common) != int(relation["n_municipalities"]):
            raise ValueError(f"{hypothesis_id}: {len(common)} municipalities with both values, the relation used "
                             f"{relation['n_municipalities']}; the scatter must show the points the number was made of")
        shown.append({"id": hypothesis_id, "x": x, "y": y, "rho": round(float(relation["spearman_rho"]), 2),
                      "n": int(relation["n_municipalities"]), "expected_sign": relation["expected_sign"],
                      "mechanism": relation["mechanism"],
                      "log_x": bool((views["classes"].get(x) or {}).get("axis") == "log")})
        rows.extend({"hypothesis_id": hypothesis_id, "zone_id": z, "explanatory": values[x][z], "outcome": values[y][z]}
                    for z in common)
    page = {"id": "form", "register": "outward", "relations": shown, "values": values, "labels": labels,
            "maps": maps, "decimals": decimals_of}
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
