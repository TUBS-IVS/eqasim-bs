"""Read the immutable delivery and effective baseline for offline corrections."""
from __future__ import annotations

from calendar import monthrange
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
import logging
import math
import re
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

from braunschweig.data.building_potentials import (
    SOURCE_LAYER,
    SOURCE_TO_POTENTIAL,
    load_potentials,
)
from braunschweig.synpp_tokens import file_sha256

LOGGER = logging.getLogger(__name__)


@dataclass
class BuildingPotentialBaseline:
    """Source-schema buildings and traffic layers for a correction build.

    Both building frames use the stable string building_id as their index.
    Take the original assigned_Workers from raw_buildings when calibrating and
    compare candidates against effective_buildings. The crosswalk maps that
    same index to the effective GeoPackage's integer model IDs.
    """

    raw_buildings: gpd.GeoDataFrame
    effective_buildings: gpd.GeoDataFrame
    source_to_internal_id: pd.Series
    pois: gpd.GeoDataFrame
    zones: gpd.GeoDataFrame
    provenance: dict


def _read_buildings(path: Path) -> tuple[gpd.GeoDataFrame, pd.Series]:
    model = load_potentials(str(path))
    # The model loader normalizes fields and drops supplier-only attributes.
    # Preserve the complete source schema for staging and comparisons.
    source = gpd.read_file(path, layer=SOURCE_LAYER)
    ids = source["building_id"]
    if not ids.map(lambda value: isinstance(value, str) and bool(value.strip())).all():
        raise ValueError(f"{path}: source building_id must contain non-empty strings")
    crosswalk = (
        model.set_index("source_building_id")["building_id"]
        .rename_axis("building_id")
        .rename("internal_building_id")
    )
    return source.set_index("building_id").loc[crosswalk.index], crosswalk


def load_baseline(
    delivery_path: str | Path,
    effective_path: str | Path,
    *,
    delivery_vintage: str,
    effective_vintage: str,
) -> BuildingPotentialBaseline:
    """Read both inputs without changing them, and align by stable source ID.

    Vintages describe the inputs supplied by the caller. A file timestamp
    cannot establish the reference date of a historical traffic-zone total.
    """
    delivery_path = Path(delivery_path)
    effective_path = Path(effective_path)
    raw, raw_crosswalk = _read_buildings(delivery_path)
    effective, effective_crosswalk = _read_buildings(effective_path)
    missing = raw.index.difference(effective.index)
    extra = effective.index.difference(raw.index)
    if len(missing) or len(extra):
        raise ValueError(
            f"{effective_path}: building IDs differ from {delivery_path}: "
            f"{len(missing)} missing (first 5: {missing[:5].tolist()}), "
            f"{len(extra)} extra (first 5: {extra[:5].tolist()})"
        )
    if not raw_crosswalk.equals(effective_crosswalk):
        raise ValueError(f"{effective_path}: model ID crosswalk differs from {delivery_path}")

    pois = gpd.read_file(delivery_path, layer="pois")
    zones = gpd.read_file(delivery_path, layer="zones")
    return BuildingPotentialBaseline(
        raw_buildings=raw,
        effective_buildings=effective,
        source_to_internal_id=effective_crosswalk,
        pois=pois,
        zones=zones,
        provenance={
            "delivery": {
                "sha256": file_sha256(delivery_path),
                "layers": {SOURCE_LAYER: len(raw), "pois": len(pois), "zones": len(zones)},
                "vintage": delivery_vintage,
            },
            "effective": {
                "sha256": file_sha256(effective_path),
                "layers": {SOURCE_LAYER: len(effective)},
                "vintage": effective_vintage,
            },
            "potential_columns": list(SOURCE_TO_POTENTIAL),
        },
    )


# The units below describe the numeric fields in the delivered contract.
# Use evidence in another unit to open a review case, not to change a weight.
PURPOSE_UNITS = dict(zip(SOURCE_TO_POTENTIAL, (
    "jobs", "pupils", "enrolments", "childcare_places", "sales_m2", "sales_m2",
    "model_weight", "model_weight", "model_weight", "model_weight", "model_weight", "model_weight",
)))
USE_COLUMNS = (
    "decision_id", "site_id", "branch_id", "purpose", "valid_from", "valid_until", "observed_on",
    "quantity", "unit", "scope", "method", "disposition", "source_ids", "coverage", "old_component", "reason",
)
LINK_COLUMNS = ("decision_id", "building_id", "share", "match_basis")
SOURCE_COLUMNS = ("source_id", "publisher", "document", "record", "locator", "retrieved_on", "sha256")
REFERENCE_COLUMNS = (
    "zone_no", "purpose", "source_ids", "reference_date", "unit", "reference_kind", "quantity",
    "allocation_coverage", "scope", "note",
)
TRANSFER_COLUMNS = (
    "trace_id", "site_id", "source_ids", "old_zone", "new_zone", "old_building_id", "new_building_id",
    "old_purpose", "new_purpose", "quantity", "unit", "basis",
)
DECISION_DETAILS = ("evidence_scope", "uncertainty", "eligibility_rule", "old_component_source_ids")
DECISION_COLUMNS = (
    *USE_COLUMNS, *DECISION_DETAILS, *LINK_COLUMNS[1:], "reported_zone",
    "allocated_quantity", "status", "outcome_reason",
)


def _require_columns(frame, columns, name):
    missing = set(columns) - set(frame.columns)
    if missing:
        raise ValueError(f"{name}: missing columns {sorted(missing)}")


def _quantity(value, context):
    try:
        number = float(value)
    except (ValueError, TypeError) as error:
        raise ValueError(f"{context}: invalid quantity {value!r}") from error
    if not math.isfinite(number) or number < 0:
        raise ValueError(f"{context}: quantity must be finite and nonnegative")
    return number


def _date(value):
    return date.fromisoformat(value) if isinstance(value, str) else value


def _date_bounds(value):
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}", value):
        first = date.fromisoformat(value + "-01")
        return first, first.replace(day=monthrange(first.year, first.month)[1])
    exact = date.fromisoformat(value)
    return exact, exact


def _review_rows(site_uses, site_buildings, as_of):
    _require_columns(site_uses, USE_COLUMNS, "site_uses")
    _require_columns(site_buildings, LINK_COLUMNS, "site_buildings")
    if site_uses["decision_id"].duplicated().any():
        raise ValueError("duplicate decision ID")
    if site_buildings.duplicated(["decision_id", "building_id"]).any():
        raise ValueError("duplicate building link for one decision")
    if unknown := set(site_buildings["decision_id"]) - set(site_uses["decision_id"]):
        raise ValueError(f"links to unknown decisions: {sorted(unknown)}")
    links = {key: group.to_dict("records") for key, group in site_buildings.groupby("decision_id")}
    periods = defaultdict(list)
    rows = []
    for use in site_uses.sort_values("decision_id").to_dict("records"):
        key = use["decision_id"]
        if not all(use[field] for field in ("decision_id", "site_id", "branch_id", "purpose", "source_ids", "unit")):
            raise ValueError(f"{key}: incomplete decision identity or provenance")
        if (use["purpose"] not in PURPOSE_UNITS or use["scope"] not in ("building", "tenant", "site")
                or use["disposition"] not in ("accepted", "review", "rejected")
                or use["coverage"] not in ("complete", "partial")
                or use["method"] not in ("measured", "estimated", "confirmed_zero", "lower_bound", "upper_bound",
                                         "presence", "change")):
            raise ValueError(f"{key}: invalid purpose, scope, disposition, coverage or method")
        _date_bounds(use["observed_on"])
        start, latest_start = _date_bounds(use["valid_from"])
        end, latest_end = _date_bounds(use["valid_until"]) if use["valid_until"] else (date.max, date.max)
        if start >= latest_end:
            raise ValueError(f"{key}: empty or reversed validity interval")
        if use["disposition"] == "accepted":
            periods[(use["site_id"], use["branch_id"], use["purpose"])].append(
                (start, end, latest_end, use["valid_from"], use["valid_until"], key))
        site_links = links.get(key, [])
        if any(not link["match_basis"] for link in site_links):
            raise ValueError(f"{key}: each site link requires a match basis")
        resolved_links = [link for link in site_links if link["building_id"]]
        for link in resolved_links:
            link["share"] = _quantity(link["share"], f"{key} allocation share")
        if (resolved_links and
                (len(resolved_links) != len(site_links) or any(link["share"] <= 0 for link in resolved_links)
                 or not math.isclose(sum(link["share"] for link in resolved_links), 1.0, abs_tol=1e-10))):
            raise ValueError(f"{key}: building allocation shares must be positive and sum to one")
        quantity = _quantity(use["quantity"], key) if use["quantity"] != "" else None
        component = _quantity(use["old_component"], f"{key} old component") if use["old_component"] != "" else None
        if component is not None and (
            len(resolved_links) != 1 or use["scope"] != "tenant" or not use.get("old_component_source_ids")
        ):
            raise ValueError(f"{key}: old component requires provenance and one tenant and one building")
        method = use["method"]
        if method == "confirmed_zero" and quantity != 0:
            raise ValueError(f"{key}: confirmed zero requires a quantity of zero")
        if use["disposition"] == "rejected":
            status, reason = "rejected", "review rejected the decision"
        elif as_of < start or as_of >= latest_end:
            status, reason = "inactive", "outside the validity interval"
        elif as_of < latest_start or as_of >= end:
            status, reason = "unresolved", "effective day unknown within month"
        elif use["disposition"] == "review":
            status, reason = "unresolved", "decision awaits review"
        elif not resolved_links:
            status, reason = "unresolved", "no verified footprint"
        elif method in ("lower_bound", "upper_bound", "presence", "change") or quantity is None:
            status, reason = "unresolved", "evidence does not establish a replacement quantity"
        elif use["unit"] != PURPOSE_UNITS[use["purpose"]]:
            status, reason = "unresolved", "quantity unit differs from the model field"
        else:
            status, reason = "pending", ""
        if use["scope"] == "building" and len(resolved_links) > 1:
            raise ValueError(f"{key}: a building-scoped total can only describe one footprint")
        for link in site_links or [{}]:
            rows.append({
                **{column: use.get(column, "") for column in DECISION_DETAILS}, **use,
                **{column: link.get(column, "") for column in LINK_COLUMNS[1:]},
                "reported_zone": link.get("zone_no", ""),
                "allocated_quantity": quantity * link["share"] if link.get("building_id") and quantity is not None
                else None,
                "status": status, "outcome_reason": reason, "_component": component,
            })
    for identity, intervals in periods.items():
        ordered = sorted(intervals)
        for previous, following in zip(ordered, ordered[1:]):
            if following[0] < previous[2] and following[3] != previous[4]:
                raise ValueError(f"overlap for {identity}: {previous[-1]} and {following[-1]}")
    return pd.DataFrame(rows, columns=[*DECISION_COLUMNS, "_component"])


def _replace_value(group, active, old):
    whole = active["scope"].eq("building")
    complete = active["coverage"].eq("complete")
    if whole.any():
        if len(active) != 1 or not complete.all() or len(group) != 1:
            return None, "building total overlaps other reviews or lacks complete coverage"
        return float(active["allocated_quantity"].sum()), ""
    if complete.any():
        if not complete.all() or len(group) != len(active):
            return None, "combined total lacks a complete and consistent set of premises"
        return float(active["allocated_quantity"].sum()), ""
    components = active["_component"].fillna(0.0)
    if old > 0 and active["_component"].isna().any():
        return None, "positive old total has no recoverable component for every decision"
    recovered = float(components.sum())
    if recovered > old and not math.isclose(recovered, old, abs_tol=1e-9, rel_tol=0.0):
        return None, "recoverable old components exceed the previous total"
    return max(0.0, old - recovered) + float(active["allocated_quantity"].sum()), ""


def decision_statuses(site_uses, site_buildings, as_of):
    """Each decision and building link with its status on ``as_of``, before any value is applied.

    The validation of ``apply_site_decisions`` runs first. ``status`` is ``rejected``, ``inactive`` (``as_of``
    outside the validity interval), ``unresolved`` (reason in ``outcome_reason``; also when ``as_of`` lies in
    a month whose effective day is unknown) or ``pending`` (``apply_site_decisions`` will try to apply it).
    """
    return _review_rows(site_uses, site_buildings, _date(as_of))[list(DECISION_COLUMNS)]


def apply_site_decisions(buildings, site_uses, site_buildings, as_of):
    """Apply reviewed, dated quantities to a source-schema inventory keyed by building ID."""
    result = buildings.copy()
    decisions = _review_rows(site_uses, site_buildings, _date(as_of))
    linked = decisions["building_id"].ne("")
    missing = set(decisions.loc[linked, "building_id"]) - set(buildings.index)
    if missing:
        raise ValueError(f"unknown building links: {sorted(missing)}")
    eligible = linked & ~decisions["status"].isin(["rejected", "inactive"])
    for (building_id, purpose), group in decisions[eligible].groupby(["building_id", "purpose"]):
        active = group[group["status"].eq("pending")]
        if active.empty:
            continue
        old = float(buildings.at[building_id, purpose])
        value, reason = _replace_value(group, active, old)
        if value is None:
            decisions.loc[active.index, ["status", "outcome_reason"]] = ["unresolved", reason]
            continue
        result.at[building_id, purpose] = value
        decision_status = active["method"].where(
            active["coverage"].eq("complete") | active["method"].eq("confirmed_zero"), "estimated")
        decisions.loc[active.index, "status"] = decision_status
        decisions.loc[active.index, "outcome_reason"] = active["coverage"].map({
            "complete": "reviewed total", "partial": "reviewed component; other use remains unresolved",
        })
    return result, decisions[list(DECISION_COLUMNS)].sort_values(["decision_id", "building_id"]).reset_index(drop=True)


def zone_keys(values):
    """Use one traffic zone key across GeoPackage integer, float and CSV representations."""
    def key(value):
        if pd.isna(value) or value in ("", "unzoned"):
            return "unzoned"
        identifier = str(value).removesuffix(".0")
        if not identifier.isdecimal():
            raise ValueError(f"invalid traffic zone: {value!r}")
        return str(int(identifier))

    return values.map(key)


def _potential_pairs(frame, id_column, weight):
    pairs = frame.rename_axis(id_column).reset_index().melt(
        id_vars=[id_column, "zone_no"], value_vars=list(PURPOSE_UNITS), var_name="purpose", value_name=weight,
    )
    pairs["zone_no"] = zone_keys(pairs["zone_no"])
    return pairs


def _summarize_joined(table, keys, fields):
    if table.empty:
        return pd.DataFrame(columns=[*keys, *fields])
    return table.groupby(keys, as_index=False, sort=False).agg({
        field: lambda entries: "|".join(sorted({str(entry) for entry in entries if pd.notna(entry) and entry != ""}))
        for field in fields
    })


def _review_references(references, valid_zones, as_of):
    if references is None:
        return pd.DataFrame(columns=REFERENCE_COLUMNS)
    _require_columns(references, REFERENCE_COLUMNS, "zone references")
    references = references[list(REFERENCE_COLUMNS)].copy()
    references["zone_no"] = zone_keys(references["zone_no"])
    if references.duplicated(["zone_no", "purpose", "reference_date"]).any():
        raise ValueError("duplicate independent reference for a zone, purpose and date")
    for row in references.itertuples(index=False):
        if (row.zone_no not in valid_zones or row.purpose not in PURPOSE_UNITS
                or row.reference_kind not in ("complete", "lower_bound", "upper_bound", "partial", "none")
                or row.allocation_coverage not in ("partial", "complete", "none")
                or not row.scope or not row.source_ids or not row.note):
            raise ValueError(f"invalid zone reference: {row}")
        date.fromisoformat(row.reference_date)
    current = references["reference_date"].eq(as_of)
    if (~current).any():
        # A reference of another date describes another state of the zone; it is not compared here.
        LOGGER.info("[building corrections] zone references: %d of %d dated %s are compared, %d of other dates "
                    "are not", int(current.sum()), len(references), as_of, int((~current).sum()))
    references = references[current].copy()
    references["quantity"] = [
        _quantity(row.quantity, "zone reference") if row.reference_kind != "none" else np.nan
        for row in references.itertuples(index=False)
    ]
    return references


def _reported_traces(transfers, valid_zones, before, after):
    columns = ["zone_no", "purpose", "building_id", *TRANSFER_COLUMNS]
    if transfers is None:
        return pd.DataFrame(columns=columns)
    _require_columns(transfers, TRANSFER_COLUMNS, "transfers")
    if transfers["trace_id"].duplicated().any():
        raise ValueError("duplicate transfer ID")
    rows = []
    for trace in transfers[list(TRANSFER_COLUMNS)].to_dict("records"):
        if not all(trace[field] for field in ("trace_id", "site_id", "source_ids", "basis", "unit")):
            raise ValueError("a trace requires identity, provenance, basis and unit")
        if trace["quantity"] != "":
            _quantity(trace["quantity"], trace["trace_id"])
        for side, inventory in (("old", before), ("new", after)):
            zone, purpose, building = (trace[f"{side}_{suffix}"] for suffix in ("zone", "purpose", "building_id"))
            if building and building not in inventory.index:
                raise ValueError(f"{trace['trace_id']}: unknown {side} transfer building")
            if zone:
                zone = zone_keys(pd.Series([zone])).iat[0]
                if zone not in valid_zones:
                    raise ValueError(f"{trace['trace_id']}: unknown {side} transfer zone")
            if building:
                actual = zone_keys(pd.Series([inventory.at[building, "zone_no"]])).iat[0]
                if zone and zone != actual:
                    raise ValueError(f"{trace['trace_id']}: {side} transfer building conflicts with zone")
                zone = actual
            if purpose and purpose not in PURPOSE_UNITS:
                raise ValueError(f"{trace['trace_id']}: unknown {side} transfer purpose")
            if zone and purpose:
                rows.append({**trace, "zone_no": zone, "purpose": purpose, "building_id": building})
    if set(transfers["trace_id"]) - {row["trace_id"] for row in rows}:
        raise ValueError("each trace needs at least one identified zone and purpose")
    return pd.DataFrame(rows, columns=columns)


def _total_verdict(value, reference, kind):
    if pd.isna(reference):
        return "unresolved"
    if math.isclose(value, reference, rel_tol=1e-10, abs_tol=1e-8):
        return "matches_reference" if kind == "complete" else "unresolved"
    if value < reference and kind in ("complete", "lower_bound"):
        return "below_reference"
    if value > reference and kind in ("complete", "upper_bound"):
        return "above_reference"
    return "unresolved"


def distribution_review(zones, raw, before, after, decisions, *, as_of, references=None, transfers=None, pois=None):
    """Screen every zone/purpose and retain both sides of the recipient comparison."""
    zone_column = "NO" if "NO" in zones else "zone_no"
    keys = zone_keys(zones[zone_column])
    if keys.duplicated().any() or "unzoned" in set(keys):
        raise ValueError("zone layer requires unique, nonmissing traffic zone IDs")
    valid_zones = set(keys) | {"unzoned"}
    zone_columns = ["zone_no", "purpose"]
    cell_keys = [*zone_columns, "building_id"]
    cells = pd.MultiIndex.from_product(
        [sorted(valid_zones - {"unzoned"}, key=int) + ["unzoned"], list(PURPOSE_UNITS)], names=zone_columns,
    ).to_frame(index=False)
    cells["unit"] = cells["purpose"].map(PURPOSE_UNITS)
    cells["zone_name"] = cells["zone_no"].map(pd.Series(zones["NAME"].to_numpy(), index=keys)) if "NAME" in zones else ""
    controls = zones.assign(zone_no=keys).set_index("zone_no")
    historical = {
        (zone, purpose): value
        for purpose in PURPOSE_UNITS if purpose.startswith("assigned_")
        for zone, value in controls.get(purpose.replace("assigned_", "target_", 1), pd.Series(dtype=float)).items()
    }
    cells["historical_control"] = [historical.get(pair, np.nan) for pair in cells[zone_columns].itertuples(index=False)]
    cells["historical_reason"] = np.where(cells.historical_control.notna(), "supplier reference year unknown",
                                          "no historical control supplied for this cell")
    cells["historical_vintage"] = np.where(cells.historical_control.notna(), "unknown", "")
    cells["historical_boundary"] = np.where(cells.historical_control.notna(), "supplier traffic zone", "")
    reported = {
        (zone, purpose): value
        for purpose in PURPOSE_UNITS if purpose in controls
        for zone, value in controls[purpose].items()
    }
    cells["supplier_reported_sum"] = [reported.get(pair, np.nan) for pair in cells[zone_columns].itertuples(index=False)]

    weights = None
    for inventory, name in ((raw, "raw_weight"), (before, "old_weight"), (after, "new_weight")):
        pairs = _potential_pairs(inventory, "building_id", name)
        if unknown := set(pairs["zone_no"]) - valid_zones:
            raise ValueError(f"{name}: unknown traffic zones {sorted(unknown)}")
        weights = pairs if weights is None else weights.merge(pairs, how="outer", on=cell_keys, validate="one_to_one")
    weights["old_present"] = weights["old_weight"].notna()
    weights["new_present"] = weights["new_weight"].notna()
    numeric = ["raw_weight", "old_weight", "new_weight"]
    weights[numeric] = weights[numeric].fillna(0.0)
    weights["gain"] = (weights.new_weight - weights.old_weight).clip(lower=0)
    weights["loss"] = (weights.old_weight - weights.new_weight).clip(lower=0)
    weights["old_positive"] = weights.old_weight.gt(0)
    weights["new_positive"] = weights.new_weight.gt(0)
    summary = weights.groupby(zone_columns).agg(
        raw_sum=("raw_weight", "sum"), baseline_sum=("old_weight", "sum"), candidate_sum=("new_weight", "sum"),
        gross_gain=("gain", "sum"), gross_loss=("loss", "sum"), old_candidates=("old_positive", "sum"),
        new_candidates=("new_positive", "sum"), old_largest=("old_weight", "max"), new_largest=("new_weight", "max"),
    )
    cells = cells.merge(summary, how="left", on=zone_columns)
    cells[summary.columns] = cells[summary.columns].fillna(0.0)
    cells["delta"] = cells.candidate_sum - cells.baseline_sum
    if not np.allclose(cells.gross_gain - cells.gross_loss, cells.delta, rtol=1e-10, atol=1e-8):
        raise RuntimeError("gross building gains and losses do not reconcile to traffic-zone totals")
    cells["baseline_minus_historical"] = cells.baseline_sum - cells.historical_control
    cells["candidate_minus_historical"] = cells.candidate_sum - cells.historical_control
    cells["old_top_share"] = cells.old_largest / cells.baseline_sum.replace(0, np.nan)
    cells["new_top_share"] = cells.new_largest / cells.candidate_sum.replace(0, np.nan)
    cells["historical_positive_without_candidates"] = (cells.historical_control.gt(0) & cells.raw_sum.eq(0))
    cells["historical_zero_with_candidates"] = (cells.historical_control.eq(0) & cells.raw_sum.gt(0))

    active = decisions[~decisions.status.isin(["inactive", "rejected"])].copy()
    current_zone = after["zone_no"].combine_first(before["zone_no"]).reindex(after.index.union(before.index))
    # Prefer the candidate assignment even when it moved into the unzoned group.
    current_zone.loc[after.index] = after["zone_no"]
    active["zone_no"] = zone_keys(active.building_id.map(current_zone).where(active.building_id.ne(""),
                                                                             active.reported_zone))
    active.loc[active.building_id.eq("") & active.reported_zone.eq(""), "zone_no"] = ""
    if unknown := set(active["zone_no"]) - valid_zones - {""}:
        raise ValueError(f"site decisions use unknown traffic zones: {sorted(unknown)}")
    active = active.rename(columns={"decision_id": "decision_ids", "site_id": "site_ids"})
    applied = active.status.isin(["measured", "estimated", "confirmed_zero"])
    active["covered"] = active["allocated_quantity"].where(applied)
    active["applied"] = applied
    active["unmatched"] = active.building_id.eq("")
    active["unresolved"] = active.status.eq("unresolved")
    active["partial"] = applied & active.coverage.eq("partial")
    coverage = active.groupby(zone_columns).agg(
        reviewed_subtotal=("covered", "sum"), decisions=("decision_ids", "nunique"),
        unresolved_links=("unresolved", "sum"), partial_links=("partial", "sum"),
        applied_links=("applied", "sum"), unmatched_links=("unmatched", "sum"),
    )
    coverage["reviewed_subtotal"] = coverage.reviewed_subtotal.where(coverage.applied_links.gt(0))
    cells = cells.merge(coverage, on=zone_columns, how="left")
    coverage_counts = coverage.columns.drop("reviewed_subtotal")
    cells[coverage_counts] = cells[coverage_counts].fillna(0).astype(int)
    refs = _review_references(references, valid_zones, _date(as_of).isoformat()).rename(columns={
        "unit": "reference_unit", "quantity": "reference_quantity", "source_ids": "reference_source_ids",
        "scope": "reference_scope", "note": "reference_note",
    })
    cells = cells.merge(refs, on=zone_columns, how="left")
    comparable = cells.reference_quantity.where(cells.reference_unit.eq(cells.unit)
                                                 & cells.reference_scope.eq("traffic zone"))
    for value, verdict in (("baseline_sum", "baseline_total_verdict"), ("candidate_sum", "candidate_total_verdict")):
        cells[verdict] = [_total_verdict(v, q, k) for v, q, k in zip(cells[value], comparable, cells.reference_kind)]

    traces = _reported_traces(transfers, valid_zones, before, after)
    traced_cells = _summarize_joined(traces.rename(columns={"trace_id": "zone_trace_ids"}), zone_columns,
                                     ["zone_trace_ids"])
    cells = cells.merge(traced_cells, on=zone_columns, how="left")
    changed = cells.gross_gain.gt(0) | cells.gross_loss.gt(0)
    traced = cells.zone_trace_ids.notna()
    affected = changed | traced | cells.decisions.gt(0) | cells.reference_source_ids.notna()
    evidence = _summarize_joined(active, cell_keys, (
        "decision_ids", "site_ids", "source_ids", "match_basis", "status", "outcome_reason",
        "eligibility_rule", "old_component_source_ids",
    ))
    links = weights.merge(evidence, on=cell_keys, how="outer", validate="one_to_one")
    links[numeric + ["gain", "loss"]] = links[numeric + ["gain", "loss"]].fillna(0.0)
    links = links.merge(cells[zone_columns + ["baseline_sum", "candidate_sum"]], on=zone_columns, how="left")
    links = links.merge(
        _summarize_joined(traces.rename(columns={"trace_id": "trace_ids", "site_id": "traced_sites"}), cell_keys,
                          ("trace_ids", "traced_sites")),
        on=cell_keys, how="outer", validate="one_to_one",
    )
    linked_evidence = links.decision_ids.notna() | links.trace_ids.notna()
    unreviewed = links[(links.old_weight.gt(0) | links.new_weight.gt(0)) & ~linked_evidence]
    unreviewed_recipients = unreviewed.groupby(zone_columns).agg(
        recipients_without_evidence=("building_id", "count"), old_unreviewed_weight=("old_weight", "sum"),
        candidate_unreviewed_weight=("new_weight", "sum"),
    )
    cells = cells.merge(unreviewed_recipients, on=zone_columns, how="left")
    cells[unreviewed_recipients.columns] = cells[unreviewed_recipients.columns].fillna(0)
    complete = (cells.allocation_coverage.eq("complete") & cells.unresolved_links.eq(0)
                & cells.partial_links.eq(0) & cells.recipients_without_evidence.eq(0))
    cells["allocation_verdict"] = np.select(
        [complete & changed, complete, changed, cells.decisions.gt(0) | traced],
        ["changed_reviewed", "reviewed_unchanged", "changed_partial", "partially_reviewed"],
        default="unresolved",
    )
    cells["affected"] = affected
    cells["cross_zone_origin"] = np.select(
        [traced, cells.raw_sum.sub(cells.historical_control).abs().gt(1e-8)],
        ["recorded trace", "unknown"], default="",
    )
    selected = (links.raw_weight.gt(0) | links.old_weight.gt(0) | links.new_weight.gt(0)
                | linked_evidence)
    links = links[selected].copy()
    links["old_share"] = links.old_weight / links.baseline_sum.replace(0, np.nan)
    links["new_share"] = links.new_weight / links.candidate_sum.replace(0, np.nan)
    links["old_zone"] = links.building_id.map(zone_keys(before.zone_no))
    links["new_zone"] = links.building_id.map(zone_keys(after.zone_no))
    links["old_purpose"] = links.purpose.where(links.old_present.eq(True), "")
    links["new_purpose"] = links.purpose.where(links.new_present.eq(True), "")
    links["inclusion_reason"] = np.select(
        [links.building_id.eq(""), links.gain.gt(0), links.loss.gt(0),
         links.old_weight.gt(0), links.new_weight.gt(0), links.raw_weight.gt(0)],
        ["unmatched evidence", "gain", "loss", "previous recipient", "candidate recipient", "raw recipient"],
        default="reviewed zero-weight destination",
    )
    for column in ("bosserhof_class", "labels_used", "occupied_m2", "floor_area_m2", "value_assumed"):
        for prefix, inventory in (("old", before), ("new", after)):
            links[f"{prefix}_{column}"] = links.building_id.map(inventory[column]) if column in inventory else np.nan
    if "occupied_m2" in before:
        occupied = links.old_occupied_m2.where(links.old_occupied_m2.gt(0))
        links["raw_weight_per_occupied_m2"] = links.raw_weight / occupied
        links["old_weight_per_occupied_m2"] = links.old_weight / occupied
    if pois is not None and {"building_id", "poi_id"} <= set(pois.columns):
        labels = ["poi_labels_used", "poi_class"]
        poi_fields = ["supplier_poi_ids", *(column for column in labels if column in pois)]
        poi_links = _summarize_joined(pois.rename(columns={"poi_id": "supplier_poi_ids"}), ["building_id"], poi_fields)
        links = links.merge(poi_links, on="building_id", how="left")
    links = links.merge(cells[zone_columns + ["affected", "allocation_verdict", "zone_trace_ids"]],
                        on=zone_columns, how="left")
    links.loc[links.zone_no.eq(""), ["affected", "allocation_verdict"]] = [True, "unresolved"]
    return cells, links.sort_values(cell_keys).reset_index(drop=True)


def merge_pin_updates(pinned_sites: pd.DataFrame, pin_updates: pd.DataFrame) -> pd.DataFrame:
    """Apply reviewed updates to the pinned-sites table of the workplace calibration.

    An update row replaces the pinned row with its ``site_id``; a new ``site_id`` is appended after the
    existing rows. Both tables need the same columns, so an update always states a complete row and
    nothing is filled in silently. The inputs are not changed.
    """
    extra = sorted(set(pin_updates.columns) - set(pinned_sites.columns))
    if extra:
        raise ValueError(f"pin updates: columns outside the pinned-sites schema: {extra}")
    missing = sorted(set(pinned_sites.columns) - set(pin_updates.columns))
    if missing:
        raise ValueError(f"pin updates: lacks columns {missing}")
    duplicated = sorted(set(pin_updates.loc[pin_updates["site_id"].duplicated(), "site_id"]))
    if duplicated:
        raise ValueError(f"pin updates: duplicate site_id {duplicated}")
    columns = list(pinned_sites.columns)
    order = list(pinned_sites["site_id"]) + [site for site in pin_updates["site_id"]
                                              if site not in set(pinned_sites["site_id"])]
    rows = pd.concat([pinned_sites[~pinned_sites["site_id"].isin(pin_updates["site_id"])],
                      pin_updates[columns]])
    return rows.set_index("site_id").loc[order].reset_index()[columns]
