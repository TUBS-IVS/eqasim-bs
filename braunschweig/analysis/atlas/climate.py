"""Data of the outward page "Climate and air" (German and English).

Two blocks from two stages:

* the car fleet of the residents (CI11 low-emission car drivers, CI12 drivers without a fleet vehicle, CI13 fleet
  by energy and Euro class) from the compute stage ``braunschweig.indicators.compute``: always shown;
* the emissions of road traffic (CI01, CI03, CI04, CI05, CI06, CI14, CI15) from the climate stage
  ``braunschweig.indicators.climate`` run on the emission outputs of the same run, plus the emission chain's
  summary report (method, HBEFA tables, excluded vehicle types). Without a climate stage the block is
  ``pending`` and the page says why: it never shows an emission number from elsewhere.

Every value is a catalogue value of one of the two stages, rounded once to its display decimals (views.yml
``climate.decimals``). Coverage is reported as the stage reports it: CI01, CI05 and CI15 cover the whole
simulated network and the whole simulated time, CI03 and CI14 the links inside the municipality union up to
24:00. Model output, compared to nothing.
"""
from __future__ import annotations

import logging

import pandas as pd

from braunschweig.analysis.atlas import outward as _outward
from braunschweig.emissions import totals as _totals

LOGGER = logging.getLogger(__name__)

FLEET_SERIES = ("CI11", "CI12")
#: Relative tolerance of the residents check between the climate stage and the compute stage.
_RESIDENTS_TOLERANCE = 1e-9
#: Relative tolerance between CI01 of the climate stage (t) and the CO2 total of the emission summary report (kg)
#: given to the builder: CI01 is that total / 1000, so only the CSV round trip may differ; the cordon correction
#: alone moves the total by about 3e-3, so a report of another emission output is caught.
_SUMMARY_PAIRING_TOLERANCE = 1e-6


def fleet_block(stage, views, gemeinde_ids: list) -> tuple:
    """CI11/CI12 as maps with settlement types and whole area, the CI11 split by technology and the CI13 matrix."""
    series, formats, rows = {}, {}, []
    for key in FLEET_SERIES:
        spec = views["classes"][key]
        series[key] = _outward.indicator_series(stage, gemeinde_ids, key, spec)
        formats[key] = _outward.series_format(key, spec)
        rows.extend(_outward.series_rows(key, series[key]))
    decimals = views["classes"]["CI11"]["decimals"]
    split = {q: round(stage.value("CI11", q), decimals) for q in ("bev", "phev")}
    energies, euros = views["climate"]["energy_classes"], views["climate"]["euro_classes"]
    ci13 = stage.long[(stage.long["indicator_id"] == "CI13") & (stage.long["zone_system"] == "study_area")
                      & (stage.long["zone_id"] == "study_area") & (stage.long["group_dimension"] == "all")]
    if ci13.empty:
        raise ValueError("CI13: no study-area rows in the long table")
    matrix = {energy: {euro: 0 for euro in euros} for energy in energies}
    for qualifier, value in zip(ci13["qualifier"], ci13["value"].astype(float)):
        energy, _, euro = qualifier.partition("/")
        if energy not in matrix or euro not in matrix[energy]:
            raise ValueError(f"CI13 class {qualifier!r} is not in views.yml climate.energy_classes/euro_classes; list "
                             "it instead of dropping vehicles")
        matrix[energy][euro] = round(value)
    row_totals = {energy: sum(row.values()) for energy, row in matrix.items()}
    total = sum(row_totals.values())
    shown_euros = [euro for euro in euros if any(matrix[energy][euro] for energy in energies)]
    rows.extend({"series": f"CI13:{energy}/{euro}", "zone_system": "study_area", "zone_id": "study_area", "value": n}
                for energy, row in matrix.items() for euro, n in row.items() if n)
    rows.extend({"series": f"CI11:{q}", "zone_system": "study_area", "zone_id": "study_area", "value": v}
                for q, v in split.items())
    LOGGER.info("[atlas] climate fleet: CI13 %d vehicles of residents in %d classes", total, len(ci13))
    return {"series": series, "formats": formats, "keys": list(series), "ci11_split": split,
            "ci13": {"energies": energies, "euros": shown_euros, "matrix": matrix, "row_totals": row_totals,
                     "total": total}}, rows


def check_summary_pairing(climate, co2: str, emissions_report: dict) -> None:
    """The emission summary report given to the builder must be the one the climate stage read: the page takes the
    method, the excluded types and the cordon-correction note from it. CI01 is the report's CO2 total / 1000 (whole
    network, whole simulated time), so the two must agree; otherwise the page could call uncorrected values corrected
    or the reverse."""
    total = (emissions_report.get("summary", {}).get("pollutants", {}).get(co2, {}) or {}).get("total_kg")
    if total is None:
        raise ValueError(f"the emission summary report holds no summary total of {co2}: the builder cannot check that it "
                         "belongs to the climate stage")
    ci01_kg = 1000.0 * climate.value("CI01", co2)
    if abs(ci01_kg - float(total)) > _SUMMARY_PAIRING_TOLERANCE * abs(float(total)):
        raise ValueError(f"CI01 of the climate stage is {ci01_kg} kg {co2}, the emission summary report holds {total} kg: "
                         "the report belongs to another emission output than the one the climate stage read")
    LOGGER.info("[atlas] climate: emission summary report matches the climate stage (%s total %.1f kg)", co2, float(total))


def emissions_block(climate, stage, views, gemeinde_ids: list, emissions_report: dict, sample_size: float) -> tuple:
    """The climate-stage values the page shows, the CI14 map and the coverage, rounded once."""
    report, decimals = climate.report, views["climate"]["decimals"]
    settings = report["settings"]
    co2, energy, air = settings["co2"], settings["energy"], list(settings["air"])
    residents = float(stage.report["counts"]["residents"]) / sample_size
    if abs(float(report["residents_scaled"]) - residents) > _RESIDENTS_TOLERANCE * residents:
        raise ValueError(f"the climate stage divided by {report['residents_scaled']} residents, the compute stage "
                         f"holds {residents}: it was run on another compute stage")
    key = f"CI14:{co2}/per_km2"
    if key not in views["classes"]:
        raise ValueError(f"views.yml has no class breaks for {key}")
    spec = views["classes"][key]
    series = _outward.indicator_series(climate, gemeinde_ids, key, spec, residents_stage=stage)
    rows = _outward.series_rows(key, series)
    totals = [
        {"id": "CI01", "qualifier": co2, "value": round(climate.value("CI01", co2), decimals["CI01"]),
         "unit_key": "climate.unit_t_day", "coverage": "network"},
        {"id": "CI14", "qualifier": co2, "value": round(climate.value("CI14", co2), decimals["CI14"]),
         "unit_key": "climate.unit_t_day", "coverage": "territory"},
        {"id": "CI03", "qualifier": "territorial_per_resident",
         "value": round(climate.value("CI03", "territorial_per_resident"), decimals["CI03"]),
         "unit_key": "climate.unit_kg_resident_day", "coverage": "territory"},
        {"id": "CI04", "qualifier": co2, "value": round(climate.value("CI04", co2), decimals["CI04"]),
         "unit_key": "climate.unit_g_vkm", "coverage": "network"},
        {"id": "CI15", "qualifier": energy, "value": round(climate.value("CI15", energy), decimals["CI15"]),
         "unit_key": "climate.unit_mwh_day", "coverage": "network"},
        {"id": "CI06", "qualifier": energy, "value": round(climate.value("CI06", energy), decimals["CI06"]),
         "unit_key": "climate.unit_mj_vkm", "coverage": "network"},
    ]
    for total in totals:
        total["decimals"] = decimals[total["id"]]
    pollutants = [{"pollutant": name, "kg_day": round(climate.value("CI05", name), decimals["CI05"]),
                   "g_resident_day": round(climate.value("CI05", f"{name}/per_resident"), decimals["CI05_per_resident"]),
                   "territory_kg_day": round(climate.value("CI14", name), decimals["CI05"]),
                   "decimals": {"kg": decimals["CI05"], "g": decimals["CI05_per_resident"]}} for name in air]
    # CI15 also carries <energy>/<vehicle class> rows (issue 837): another split of the same total, no technology
    class_rows = [f"{energy}/{name}" for name in (*_totals.VEHICLE_CLASSES, _totals.UNCLASSIFIED)]
    technology = climate.long[(climate.long["indicator_id"] == "CI15") & climate.long["qualifier"].str.startswith(energy + "/")
                              & ~climate.long["qualifier"].isin(class_rows)
                              & (climate.long["zone_system"] == "study_area")]
    by_technology = [{"technology": q.split("/", 1)[1], "mwh_day": round(float(v), decimals["CI15"]),
                      "decimals": decimals["CI15"]}
                     for q, v in zip(technology["qualifier"], technology["value"])]
    by_technology.sort(key=lambda r: -r["mwh_day"])
    per_link = report["per_link"]
    co2_cover = per_link["pollutants"][co2]
    share = decimals["share"]
    coverage = {
        "links_in_file": int(per_link["counts"]["links_in_emission_file"]),
        "links_outside_territory": int(per_link["counts"]["links_outside_territory"]),
        "territory_share_pct": round(100.0 * co2_cover["study_area_kg"] / co2_cover["all_links_kg"], share),
        "after_24h_share_pct": round(100.0 * (1.0 - co2_cover["summary_before_24h_kg"] / co2_cover["summary_total_kg"]),
                                     share) if co2_cover.get("summary_before_24h_kg") else None,
        "decimals": share,
    }
    check_summary_pairing(climate, co2, emissions_report)
    summary = emissions_report.get("settings", {})
    tables = emissions_report.get("hbefa_tables", {})
    if "excluded_types" not in emissions_report:
        LOGGER.warning("[atlas] climate: the emission summary report names no excluded_types; the page says unknown")
    method = {"computation_method": summary.get("computation_method"),
              "hbefa_case": sorted({str(t.get("case")) for t in tables.values() if t.get("case")}),
              "excluded_types": list(emissions_report["excluded_types"]) if "excluded_types" in emissions_report
              else None,
              # the emissions lane's correction of the false cold starts at the cordon (ADR-0209 B9) writes its own
              # block into the summary report; only then does the page call the border values corrected
              "cordon_corrected": "cordon_cold_start_correction" in emissions_report}
    if not method["computation_method"]:
        raise ValueError("the emission summary report names no computation_method; the page must name the method")
    LOGGER.info("[atlas] climate: cordon cold-start correction %s", "applied (corrected emission files)"
                if method["cordon_corrected"] else "NOT applied: the page warns about the border values")
    shown = [(f"{t['id']}:{t['qualifier']}", t["value"]) for t in totals]
    for p in pollutants:
        shown += [(f"CI05:{p['pollutant']}", p["kg_day"]), (f"CI05:{p['pollutant']}/per_resident", p["g_resident_day"]),
                  (f"CI14:{p['pollutant']}", p["territory_kg_day"])]
    shown += [(f"CI15:{energy}/{r['technology']}", r["mwh_day"]) for r in by_technology]
    rows += [{"series": series_key, "zone_system": "study_area", "zone_id": "study_area", "value": value}
             for series_key, value in shown]
    LOGGER.info("[atlas] climate emissions: method %s, %d links in the emission file, %d outside the territory; "
                "territory holds %.1f %% of the %s on all links", method["computation_method"], coverage["links_in_file"],
                coverage["links_outside_territory"], coverage["territory_share_pct"], co2)
    not_reported = [name for name in views["climate"]["expected_air"] if name not in air]
    if not_reported:
        LOGGER.warning("[atlas] climate: the climate stage reports no %s; the page names them as not yet reported",
                       ", ".join(not_reported))
    return {"state": "computed", "co2": co2, "not_reported": not_reported, "energy": energy, "totals": totals, "pollutants": pollutants,
            "by_technology": by_technology, "coverage": coverage, "method": method, "map_series": key, "map": series,
            "format": _outward.series_format(key, spec)}, rows


def climate_page(stage, views, gemeinden, climate=None, emissions_report=None, sample_size: float = 1.0,
                 climate_manifest_id: str | None = None) -> tuple:
    ids = [g["id"] for g in gemeinden]
    fleet, rows = fleet_block(stage, views, ids)
    if climate is None:
        emissions = {"state": "pending", "reason_key": "climate.pending_reason"}
        LOGGER.info("[atlas] climate: no climate stage given; the emission block is shown as pending, without numbers")
    else:
        emissions, emission_rows = emissions_block(climate, stage, views, ids, emissions_report or {}, sample_size)
        emissions["manifest"] = climate_manifest_id
        rows += emission_rows
    # the headline is CO2 when the emissions are there, else the size of the residents' fleet (a sum of CI13 rows)
    headline = next(t["value"] for t in emissions["totals"] if t["id"] == "CI01") if climate is not None \
        else fleet["ci13"]["total"]
    page = {"id": "climate", "register": "outward", "headline": headline, "fleet": fleet, "emissions": emissions}
    return page, pd.DataFrame(rows, columns=["series", "zone_system", "zone_id", "value"])
