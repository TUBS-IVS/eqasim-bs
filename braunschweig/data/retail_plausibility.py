"""One retail plausibility rule for every retail building of the 2025 building evidence (ADR-0231).

The supplier delivery allocates daily and non-daily retail sales area (m2) to buildings. Some of these
values are physically impossible (more sales area than the building's uses occupy) or far from the format
of a small shop. The rule judges every retail building once, in a fixed case order, and expresses each
change as an ordinary reviewed decision (``site_uses`` and ``site_buildings`` rows) that the release build
appends before ``apply_site_decisions``; it never edits a value itself. Buildings with an accepted
evidence decision on a retail field that is valid on the build date are left to that evidence.

Cases, tested in this order; the first that applies wins (parameter values in
``corrections_2025/retail_rule_parameters.json``):

1. ``protected`` / ``protected_partial``: an accepted evidence decision on a retail field of the building
   is valid on the build date (any status but ``inactive`` in
   ``building_potential_corrections.decision_statuses``); both fields stay unchanged
   (``protected_partial`` when the other field holds sales area without such evidence).
2. ``open_vacant``: the description names a vacant or former use; unchanged.
3. ``open_outdoor_sales``: outdoor sales (garden centre, car dealer, building materials, DIY); unchanged,
   because the indoor area bounds nothing.
4. ``open_small_grocery``: a large grocery format on less than ``small_grocery_floor_m2`` of floor;
   unchanged ("check site extent").
5. ``format_value``: a small format (kiosk, bakery counter, fuel shop) with delivered daily retail (before any
   ring removal: the format value estimates the shop's own area, independent of a component received from
   another zone); daily := min(format value, ``format_area_share_bound`` x occupied area), raising or
   lowering; non-daily stays. No daily retail is created where the delivery had none.
6. ``replaced_above_occupied``: daily + non-daily above the occupied area (+ ``AREA_TOLERANCE_M2``); the
   total := min(old total, estimate basis x sales fraction of the size class), both fields scaled by one
   factor so the daily/non-daily ratio stays.
7. ``carried``: the total fits into the occupied area; unchanged.
8. ``open_no_occupied_area``: the occupied area is missing or zero; unchanged. Cases 5 to 7 compare
   with the occupied area, so a building without one reaches this case instead of being set to zero.

After cases 5 and 6, ``open_envelope``: if the new total exceeds the building's floor area
(+ ``AREA_TOLERANCE_M2``) and the old total, the change is withdrawn. A change that lowers the total is kept
even when the building stays above its floor area: the guard blocks increases, not corrections.

Occupied area: the building's ``occupied_m2``, at most its ``floor_area_m2``. Estimate basis (audit column
``basis_kind``): primarily the summed ``occupied_m2`` of the building's retail points of interest (delivery
``pois`` with daily or non-daily sales; ``retail_poi``) when those POIs carry the building's two delivered
retail values within ``AREA_TOLERANCE_M2`` each and their area is positive; otherwise, as fallback, the occupied
area (``occupied_area``); at most the floor area. The primary and fallback counts among the replaced
buildings are logged (``estimate_basis_rates``), with the primary rate among the replaced buildings that have
retail POIs at all; a warning fires when that rate is below ``estimate_basis_min_primary_share``.

Components received from another zone (``compose_retail_rule``): the supplier's distribution pooled the sales
area of some zones into the buildings of touching zones. The evidence removes such a component with a pure
ring removal, marked by the ``decision_id`` prefix ``RING_REMOVAL_PREFIX`` (accepted, tenant scope, partial
coverage, quantity 0, the traced amount as ``old_component``). A removal is not evidence about the building's
own sales area, so it protects nothing: the removals active on the build date are applied first, and the rule
judges every building on the values after the removal. Where the rule decides a building and field that
carries a removal, the rule's value supersedes the removal (the removal is dropped and reported); every other
removal stays.
"""
from __future__ import annotations

import json
import logging
import math
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

import numpy as np
import pandas as pd

from braunschweig.data.building_potential_corrections import (
    DECISION_DETAILS,
    LINK_COLUMNS,
    USE_COLUMNS,
    apply_site_decisions,
    decision_statuses,
)

LOGGER = logging.getLogger(__name__)

DAILY_FIELD = "assigned_Retail_Daily"
NON_DAILY_FIELD = "assigned_Retail_Non_Daily"
RETAIL_FIELDS = (DAILY_FIELD, NON_DAILY_FIELD)
SMALL_FORMATS = ("kiosk", "bakery_counter", "fuel_shop")
NO_FORMAT = "none"
SIZE_CLASSES = ("shopping_centre", "department_store", "grocery_large", "furniture")
DEFAULT_SIZE_CLASS = "default"
FLAG_COLUMNS = ("outdoor_sales", "vacant_or_former", "large_grocery_format", "named_retail_use")
FORMAT_COLUMNS = ("building_id", "retail_format", "size_class", *FLAG_COLUMNS)
BUILDING_COLUMNS = ("floor_area_m2", "occupied_m2", *RETAIL_FIELDS)
POI_COLUMNS = ("building_id", "occupied_m2", *RETAIL_FIELDS)
ACTIONS = (
    "protected", "protected_partial", "open_vacant", "open_outdoor_sales", "open_small_grocery",
    "format_value", "replaced_above_occupied", "carried", "open_envelope", "open_no_occupied_area",
)
AUDIT_COLUMNS = (
    "building_id", "action", "daily_before_m2", "daily_after_m2", "non_daily_before_m2", "non_daily_after_m2",
    "occupied_m2", "floor_area_m2", "estimate_basis_m2", "basis_kind", "sales_fraction", "retail_format",
    "size_class", "unnamed_retail_use", "has_retail_poi", "reason",
)
# Estimate basis of case 6: primary (retail points of interest) and fallback (occupied area).
BASIS_KINDS = ("retail_poi", "occupied_area")
DECISION_PREFIX = "retail-rule-"
# Marker of a pure ring removal (see the module docstring); checked by ``compose_retail_rule``.
RING_REMOVAL_PREFIX = "ring-removal-"
APPLIED_STATUSES = ("measured", "estimated", "confirmed_zero")
RING_APPLIED = "applied"
RING_SUPERSEDED = "superseded by the retail rule"
RING_COLUMNS = ("decision_id", "building_id", "purpose", "component_m2", "delivered_m2", "after_removal_m2",
                "outcome", "rule_action")
# Absolute tolerance (m2) of every area comparison of the rule: the trigger of case 6, the envelope check
# and the match of POI values with building values. It absorbs the rounding of the delivered values and
# equals the tolerance of the r05 review.
AREA_TOLERANCE_M2 = 0.01
# Reporting threshold (m2 of lost retail area per building) of retail_rule_large_changes.csv. It selects
# buildings for a manual look and changes no value.
LARGE_CHANGE_M2 = 1000.0
EVIDENCE_SCOPE = "retail plausibility rule (ADR-0231)"
UNCERTAINTY = ("Typical value (small-format sales area or sales share of the size class) applied to delivered "
               "areas; no site measurement.")
LINK_BASIS = "building judged by the retail plausibility rule"


@dataclass(frozen=True)
class RetailRuleParameters:
    """Values of the rule; ``source_ids`` maps each parameter (``format_sales_m2.kiosk``, ...) to a source."""

    format_sales_m2: Mapping[str, float]
    format_area_share_bound: float
    sales_fraction_by_class: Mapping[str, float]
    default_sales_fraction: float
    small_grocery_floor_m2: float
    source_ids: Mapping[str, str]
    # Reporting bound, changes no value: below it the primary estimate basis is reported as a warning.
    min_primary_basis_share: float = 0.0


@dataclass(frozen=True)
class RetailRuleResult:
    """Decisions in the schema of ``site_uses.csv`` and ``site_buildings.csv``, and one audit row per
    retail building (``AUDIT_COLUMNS``). ``*_before_m2`` are the values the rule judged (in the build: the
    delivered values after the ring removals, see ``compose_retail_rule``). ``*_after_m2`` are the values
    after the rule but before the evidence decisions are applied: protected buildings show their judged
    values, and their release values come from the evidence. The same holds for ``retail_after_rule_m2`` of
    the summary."""

    site_uses: pd.DataFrame
    site_buildings: pd.DataFrame
    audit: pd.DataFrame


def _parameter(entry, name, upper=None):
    if not isinstance(entry, dict) or set(entry) - {"value", "unit", "source_id", "note"} \
            or not {"value", "unit", "source_id"} <= set(entry):
        raise ValueError(f"retail rule parameter {name}: expected value, unit, source_id (and note), got {entry!r}")
    value, source = entry["value"], entry["source_id"]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0 \
            or (upper is not None and value > upper):
        bound = f" and at most {upper}" if upper is not None else ""
        raise ValueError(f"retail rule parameter {name}: value must be a positive number{bound}, got {value!r}")
    if not isinstance(source, str) or not source.strip():
        raise ValueError(f"retail rule parameter {name}: source_id must name a row of sources.csv")
    return float(value), source


def _group(raw, name, keys, upper=None):
    entries = raw.get(name)
    if not isinstance(entries, dict) or set(entries) != set(keys):
        found = sorted(entries) if isinstance(entries, dict) else entries
        raise ValueError(f"retail rule parameter {name}: expected exactly {sorted(keys)}, got {found}")
    return {key: _parameter(entries[key], f"{name}.{key}", upper) for key in keys}


def load_retail_rule_parameters(path: Path) -> RetailRuleParameters:
    """Read and validate ``retail_rule_parameters.json`` (version 1). Raise on any missing, unknown or
    non-positive entry, a share or fraction above one, or an entry without a source id."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    expected = {"version", "description", "format_sales_m2", "format_area_share_bound", "sales_fraction_by_class",
                "default_sales_fraction", "small_grocery_floor_m2", "estimate_basis_min_primary_share"}
    if raw.get("version") != 1 or set(raw) != expected:
        raise ValueError(f"{path}: expected version 1 with keys {sorted(expected)}, got {sorted(raw)}")
    formats = _group(raw, "format_sales_m2", SMALL_FORMATS)
    fractions = _group(raw, "sales_fraction_by_class", SIZE_CLASSES, upper=1.0)
    scalars = {name: _parameter(raw[name], name, upper)
               for name, upper in (("format_area_share_bound", 1.0), ("default_sales_fraction", 1.0),
                                   ("small_grocery_floor_m2", None),
                                   ("estimate_basis_min_primary_share", 1.0))}
    sources = {**{f"format_sales_m2.{key}": source for key, (_, source) in formats.items()},
               **{f"sales_fraction_by_class.{key}": source for key, (_, source) in fractions.items()},
               **{name: source for name, (_, source) in scalars.items()}}
    return RetailRuleParameters(
        format_sales_m2=MappingProxyType({key: value for key, (value, _) in formats.items()}),
        format_area_share_bound=scalars["format_area_share_bound"][0],
        sales_fraction_by_class=MappingProxyType({key: value for key, (value, _) in fractions.items()}),
        default_sales_fraction=scalars["default_sales_fraction"][0],
        small_grocery_floor_m2=scalars["small_grocery_floor_m2"][0],
        source_ids=MappingProxyType(sources),
        min_primary_basis_share=scalars["estimate_basis_min_primary_share"][0],
    )


def read_retail_formats(path: Path) -> pd.DataFrame:
    """Read ``retail_formats.csv``; the four flags must be written ``True`` or ``False``."""
    formats = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8")
    _require(formats, FORMAT_COLUMNS, f"{Path(path).name}")
    for column in FLAG_COLUMNS:
        unknown = sorted(set(formats[column]) - {"True", "False"})
        if unknown:
            raise ValueError(f"{Path(path).name}: {column} must be True or False, found {unknown[:5]}")
        formats[column] = formats[column].eq("True")
    return formats


def protected_retail_pairs(site_uses: pd.DataFrame, site_buildings: pd.DataFrame,
                           as_of: date) -> set[tuple[str, str]]:
    """The (building_id, field) pairs of accepted evidence decisions on a retail field valid on ``as_of``.

    Validity follows the decision statuses of the build (``decision_statuses``): every status but
    ``inactive`` counts, so a decision whose effective day within its month is unknown still protects.
    """
    rows = decision_statuses(site_uses, site_buildings, as_of)
    valid = rows[rows["disposition"].eq("accepted") & rows["purpose"].isin(RETAIL_FIELDS)
                 & rows["status"].ne("inactive") & rows["building_id"].ne("")]
    return set(valid[["building_id", "purpose"]].itertuples(index=False, name=None))


def _require(frame, columns, name):
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError(f"{name}: missing columns {missing}; found {list(frame.columns)}")


def _validated_formats(formats):
    _require(formats, FORMAT_COLUMNS, "retail formats")
    if formats["building_id"].duplicated().any():
        raise ValueError(f"retail formats: duplicate building_id "
                         f"{formats.loc[formats['building_id'].duplicated(), 'building_id'].head().tolist()}")
    for column, allowed in (("retail_format", (*SMALL_FORMATS, NO_FORMAT)),
                            ("size_class", (*SIZE_CLASSES, DEFAULT_SIZE_CLASS))):
        unknown = sorted(set(formats[column]) - set(allowed))
        if unknown:
            raise ValueError(f"retail formats: unknown {column} {unknown[:5]}; expected one of {list(allowed)}")
    for column in FLAG_COLUMNS:
        if not pd.api.types.is_bool_dtype(formats[column]):
            raise ValueError(f"retail formats: {column} must be boolean (read the table with read_retail_formats)")
    return formats.set_index("building_id")


def _retail_pois(pois):
    _require(pois, POI_COLUMNS, "delivery pois")
    retail = pois[pois[DAILY_FIELD].gt(0) | pois[NON_DAILY_FIELD].gt(0)]
    values = retail[["occupied_m2", *RETAIL_FIELDS]]
    if not np.isfinite(values.to_numpy(dtype=float)).all() or values.lt(0).any().any():
        raise ValueError("delivery pois: retail points of interest need finite, nonnegative areas and values")
    return retail.groupby("building_id").agg(
        area_m2=("occupied_m2", "sum"), daily_m2=(DAILY_FIELD, "sum"), non_daily_m2=(NON_DAILY_FIELD, "sum"))


def _audit_row(building_id, action, before, after, occupied, floor, reason, fmt=None, basis=np.nan,
               basis_kind="", fraction=np.nan, has_retail_poi=False):
    return {
        "building_id": building_id, "action": action,
        "daily_before_m2": before[0], "daily_after_m2": after[0],
        "non_daily_before_m2": before[1], "non_daily_after_m2": after[1],
        "occupied_m2": occupied, "floor_area_m2": floor, "estimate_basis_m2": basis, "basis_kind": basis_kind,
        "sales_fraction": fraction,
        "retail_format": fmt.retail_format if fmt is not None else "",
        "size_class": fmt.size_class if fmt is not None else "",
        "unnamed_retail_use": (not fmt.named_retail_use) if fmt is not None else False,
        "has_retail_poi": has_retail_poi, "reason": reason,
    }


def _judge(before, occupied, floor, fmt, poi, delivered, parameters):
    """Cases 2 to 8 of one unprotected building as a dict: action, after, reason, sources and, for case 6,
    basis, basis_kind and fraction. ``delivered`` are the retail values the POIs are matched against."""
    daily, non_daily = before
    total = daily + non_daily
    if fmt.vacant_or_former:
        return {"action": "open_vacant", "after": before,
                "reason": "vacant or former use in the description; needs a dated site decision"}
    if fmt.outdoor_sales:
        return {"action": "open_outdoor_sales", "after": before,
                "reason": "outdoor sales (garden centre, car dealer, building materials, DIY); the indoor area "
                          "bounds nothing"}
    if fmt.large_grocery_format and floor < parameters.small_grocery_floor_m2:
        return {"action": "open_small_grocery", "after": before,
                "reason": f"large grocery format on {floor:.2f} m2 of floor, less than "
                          f"{parameters.small_grocery_floor_m2:g} m2; check site extent"}
    if not occupied > 0:
        return {"action": "open_no_occupied_area", "after": before,
                "reason": "no occupied area to compare the retail area with"}
    if fmt.retail_format != NO_FORMAT and delivered[0] > 0:
        value = parameters.format_sales_m2[fmt.retail_format]
        bound = parameters.format_area_share_bound * occupied
        after = (min(value, bound), non_daily)
        reason = (f"{fmt.retail_format} format value {value:g} m2, at most {parameters.format_area_share_bound:g} "
                  f"x occupied area {occupied:.2f} m2 = {bound:.2f} m2; daily {daily:.2f} -> {after[0]:.2f} m2")
        sources = (parameters.source_ids[f"format_sales_m2.{fmt.retail_format}"],
                   parameters.source_ids["format_area_share_bound"])
        return {"action": "format_value", "after": after, "reason": reason, "sources": sources}
    if total > occupied + AREA_TOLERANCE_M2:
        matched = (poi is not None and poi.area_m2 > 0
                   and abs(poi.daily_m2 - delivered[0]) <= AREA_TOLERANCE_M2
                   and abs(poi.non_daily_m2 - delivered[1]) <= AREA_TOLERANCE_M2)
        basis, basis_kind = (min(poi.area_m2, floor), "retail_poi") if matched else (occupied, "occupied_area")
        if fmt.size_class == DEFAULT_SIZE_CLASS:
            fraction, source = parameters.default_sales_fraction, parameters.source_ids["default_sales_fraction"]
        else:
            fraction = parameters.sales_fraction_by_class[fmt.size_class]
            source = parameters.source_ids[f"sales_fraction_by_class.{fmt.size_class}"]
        target = min(total, basis * fraction)
        factor = target / total
        after = (daily * factor, non_daily * factor)
        kind = "retail POI area" if matched else "occupied area"
        reason = (f"retail {total:.2f} m2 above occupied area {occupied:.2f} m2; total := min({total:.2f}, "
                  f"{kind} {basis:.2f} m2 x sales fraction {fraction:g} ({fmt.size_class})) = {target:.2f} m2, "
                  f"daily/non-daily ratio kept")
        return {"action": "replaced_above_occupied", "after": after, "reason": reason, "sources": (source,),
                "basis": basis, "basis_kind": basis_kind, "fraction": fraction}
    return {"action": "carried", "after": before,
            "reason": f"retail {total:.2f} m2 within occupied area {occupied:.2f} m2"}


def _decision(building_id, field, quantity, action, reason, source_ids, as_of):
    decision_id = f"{DECISION_PREFIX}{building_id}-{field}"
    use = {column: "" for column in (*USE_COLUMNS, *DECISION_DETAILS)}
    use.update({
        "decision_id": decision_id, "site_id": f"{DECISION_PREFIX}{building_id}", "branch_id": building_id,
        "purpose": field, "valid_from": as_of.isoformat(), "valid_until": (as_of + timedelta(days=1)).isoformat(),
        "observed_on": as_of.isoformat(), "quantity": repr(float(quantity)), "unit": "sales_m2",
        "scope": "building", "method": "estimated", "disposition": "accepted",
        "source_ids": "|".join(dict.fromkeys(source_ids)), "coverage": "complete",
        "reason": f"{action}: {reason}", "evidence_scope": EVIDENCE_SCOPE, "uncertainty": UNCERTAINTY,
    })
    link = {"decision_id": decision_id, "building_id": building_id, "share": "1", "match_basis": LINK_BASIS}
    return use, link


def derive_retail_rule_decisions(buildings: pd.DataFrame, pois: pd.DataFrame, formats: pd.DataFrame,
                                 protected: set[tuple[str, str]], parameters: RetailRuleParameters,
                                 as_of: date, delivered: pd.DataFrame | None = None) -> RetailRuleResult:
    """Judge every retail building (positive daily or non-daily retail, or a protected retail field).

    ``buildings`` is indexed by ``building_id`` and carries ``floor_area_m2``, ``occupied_m2`` and the two
    retail fields (m2) to judge (in the build: after the ring removals, before any other evidence decision;
    see ``compose_retail_rule``). ``pois`` is the delivery's ``pois`` layer, ``formats``
    the retail format table (one row per building, flags boolean; see ``read_retail_formats``),
    ``protected`` the (building_id, field) pairs of accepted evidence decisions valid on ``as_of``
    (``protected_retail_pairs``). ``delivered`` (indexed like ``buildings``, the two retail fields; default
    ``buildings``) holds the values the delivery allocated to the buildings: the retail POIs are matched
    against them, because the POI layer carries the delivered values also where a ring removal lowered the
    judged value. Decisions are valid on ``as_of`` only. Raises on a missing column, an
    unknown format or size class, a judged building without a format row, or a negative or non-finite
    retail value. Logs one line with count and rate per action and one with the primary and fallback
    estimate basis of the replaced buildings.
    """
    _require(buildings, BUILDING_COLUMNS, "buildings")
    if not buildings.index.is_unique:
        raise ValueError("buildings: building_id must be unique")
    values = buildings[list(RETAIL_FIELDS)].to_numpy(dtype=float)
    if not np.isfinite(values).all() or (values < 0).any():
        raise ValueError("buildings: retail fields must be finite and nonnegative")
    table = _validated_formats(formats)
    poi_areas = _retail_pois(pois)
    delivered = buildings if delivered is None else delivered
    _require(delivered, RETAIL_FIELDS, "delivered values")
    protected_fields = {}
    for building_id, field in protected:
        if field not in RETAIL_FIELDS:
            raise ValueError(f"protected pair ({building_id}, {field}) names no retail field")
        protected_fields.setdefault(building_id, set()).add(field)
    # A small format with delivered daily retail is judged (case 5) also when a ring removal left it no retail.
    small_format = table.index[table["retail_format"].ne(NO_FORMAT)]
    delivered_daily = delivered[DAILY_FIELD].reindex(buildings.index, fill_value=0.0)
    retail = buildings[(buildings[DAILY_FIELD] > 0) | (buildings[NON_DAILY_FIELD] > 0)
                       | buildings.index.isin(list(protected_fields))
                       | (buildings.index.isin(small_format) & (delivered_daily > 0))]
    judged = retail.index[~retail.index.isin(list(protected_fields))]
    missing = judged.difference(table.index)
    if len(missing):
        raise ValueError(f"retail formats: no row for {len(missing)} retail buildings "
                         f"(first 5: {missing[:5].tolist()})")

    audit, uses, links = [], [], []
    for building_id, row in retail.iterrows():
        before = (float(row[DAILY_FIELD]), float(row[NON_DAILY_FIELD]))
        floor = float(row["floor_area_m2"])
        occupied = float(np.minimum(float(row["occupied_m2"]), floor))  # NaN when either area is missing
        fmt = table.loc[building_id] if building_id in table.index else None
        has_poi = building_id in poi_areas.index
        fields = protected_fields.get(building_id)
        if fields:
            others = [field for field, value in zip(RETAIL_FIELDS, before) if field not in fields and value > 0]
            action = "protected_partial" if others else "protected"
            reason = (f"accepted evidence decision on {' and '.join(sorted(fields))}"
                      + (f"; {' and '.join(others)} without evidence stays unchanged" if others else ""))
            audit.append(_audit_row(building_id, action, before, before, occupied, floor, reason, fmt,
                                    has_retail_poi=has_poi))
            continue
        allocated = (float(delivered.at[building_id, DAILY_FIELD]), float(delivered.at[building_id, NON_DAILY_FIELD]))
        case = _judge(before, occupied, floor, fmt, poi_areas.loc[building_id] if building_id in poi_areas.index
                      else None, allocated, parameters)
        action, after, reason, sources = case["action"], case["after"], case["reason"], case.get("sources", ())
        # The envelope guard blocks increases only: a change that lowers the total is kept even when the
        # building stays above its floor area.
        if (action in ("format_value", "replaced_above_occupied") and sum(after) > floor + AREA_TOLERANCE_M2
                and sum(after) > sum(before)):
            reason = (f"{action} would raise the retail area to {sum(after):.2f} m2, above the floor area "
                      f"{floor:.2f} m2; change withdrawn")
            action, after, sources = "open_envelope", before, ()
        audit.append(_audit_row(building_id, action, before, after, occupied, floor, reason, fmt,
                                case.get("basis", np.nan), case.get("basis_kind", ""), case.get("fraction", np.nan),
                                has_poi))
        for field, old, new in zip(RETAIL_FIELDS, before, after):
            if new != old:
                use, link = _decision(building_id, field, new, action, reason, sources, as_of)
                uses.append(use)
                links.append(link)

    result = RetailRuleResult(
        site_uses=pd.DataFrame(uses, columns=[*USE_COLUMNS, *DECISION_DETAILS]),
        site_buildings=pd.DataFrame(links, columns=list(LINK_COLUMNS)),
        audit=pd.DataFrame(audit, columns=list(AUDIT_COLUMNS)),
    )
    LOGGER.info("[retail rule] %s", _summary_line(summarize_retail_rule(result.audit), len(result.site_uses)))
    _log_estimate_basis(estimate_basis_rates(result.audit), parameters.min_primary_basis_share)
    return result


def estimate_basis_counts(audit: pd.DataFrame) -> dict[str, int]:
    """Replaced buildings by estimate basis: ``retail_poi`` (primary) and ``occupied_area`` (fallback)."""
    replaced = audit.loc[audit["action"].eq("replaced_above_occupied"), "basis_kind"]
    return {kind: int(replaced.eq(kind).sum()) for kind in BASIS_KINDS}


def estimate_basis_rates(audit: pd.DataFrame) -> dict[str, float]:
    """Counts and rates of the estimate basis among the replaced buildings.

    ``primary_share`` is the share of all replaced buildings on the primary basis. A replaced building
    without any retail POI cannot use the primary basis, so ``primary_share_with_retail_pois`` (the share
    among the replaced buildings that have retail POIs) is the rate of the primary method itself; it is
    ``nan`` when no replaced building has retail POIs."""
    replaced = audit[audit["action"].eq("replaced_above_occupied")]
    with_pois = replaced[replaced["has_retail_poi"].astype(bool)]
    primary = int(replaced["basis_kind"].eq("retail_poi").sum())
    return {
        "replaced": len(replaced), "retail_poi": primary,
        "occupied_area": int(replaced["basis_kind"].eq("occupied_area").sum()),
        "with_retail_pois": len(with_pois),
        "primary_share": primary / len(replaced) if len(replaced) else float("nan"),
        "primary_share_with_retail_pois": (int(with_pois["basis_kind"].eq("retail_poi").sum()) / len(with_pois)
                                           if len(with_pois) else float("nan")),
    }


def _log_estimate_basis(rates, min_primary_share):
    replaced, primary, fallback = rates["replaced"], rates["retail_poi"], rates["occupied_area"]
    line = (f"[retail rule] estimate basis of {replaced} replaced buildings: retail POI area (primary) "
            f"{primary} ({primary / max(replaced, 1):.1%}), occupied area (fallback) {fallback} "
            f"({fallback / max(replaced, 1):.1%}); primary among the {rates['with_retail_pois']} replaced "
            f"buildings with retail POIs: {rates['primary_share_with_retail_pois']:.1%}")
    if rates["with_retail_pois"] and rates["primary_share_with_retail_pois"] < min_primary_share:
        # Retail POIs exist but rarely carry their building's values: the POI join is likely broken (key format).
        LOGGER.warning("%s, below the bound %.1f%%; check the POI building IDs", line, 100 * min_primary_share)
    else:
        LOGGER.info(line)


def summarize_retail_rule(audit: pd.DataFrame) -> pd.DataFrame:
    """Buildings, changed buildings and retail m2 before and after the rule (before evidence values are
    applied) per action (all ``ACTIONS``)."""
    frame = audit.assign(
        before=audit.daily_before_m2 + audit.non_daily_before_m2,
        after=audit.daily_after_m2 + audit.non_daily_after_m2,
        changed=(audit.daily_after_m2.ne(audit.daily_before_m2)
                 | audit.non_daily_after_m2.ne(audit.non_daily_before_m2)),
    )
    summary = frame.groupby("action").agg(
        buildings=("building_id", "size"), changed_buildings=("changed", "sum"),
        retail_before_m2=("before", "sum"), retail_after_rule_m2=("after", "sum"),
    ).reindex(list(ACTIONS)).fillna(0)
    summary[["buildings", "changed_buildings"]] = summary[["buildings", "changed_buildings"]].astype(int)
    summary["building_share"] = summary.buildings / max(len(audit), 1)
    summary["retail_before_share"] = summary.retail_before_m2 / (frame.before.sum() or 1.0)
    summary.index.name = "action"
    return summary


def large_retail_changes(audit: pd.DataFrame, threshold_m2: float = LARGE_CHANGE_M2) -> pd.DataFrame:
    """Audit rows of buildings whose retail total falls by more than ``threshold_m2``, largest loss first."""
    loss = (audit.daily_before_m2 + audit.non_daily_before_m2) - (audit.daily_after_m2 + audit.non_daily_after_m2)
    return audit.assign(loss_m2=loss)[loss > threshold_m2].sort_values("loss_m2", ascending=False)


def _summary_line(summary, decisions):
    buildings = int(summary.buildings.sum())
    before, after = summary.retail_before_m2.sum(), summary.retail_after_rule_m2.sum()
    parts = [f"{action} {int(row.buildings)} ({row.building_share:.1%}, {row.retail_before_m2:.0f} m2 = "
             f"{row.retail_before_share:.1%} of retail before)" for action, row in summary.iterrows()]
    return (f"{buildings} retail buildings, {decisions} decisions, retail {before:.0f} m2 before, "
            f"{after:.0f} m2 after the rule (before evidence values): " + "; ".join(parts))


@dataclass(frozen=True)
class RetailRuleComposition:
    """The evidence to apply and the rule's result after composing ring removals with the rule.

    ``site_uses`` and ``site_buildings`` hold the real evidence, the ring removals the rule did not supersede
    and the rule's decisions; ``build_release`` applies them in one ``apply_site_decisions`` call. ``rule``
    is the rule's result on the after-removal values. ``ring_removals`` has one row per ring removal active
    on the build date (``RING_COLUMNS``): its component, the delivered and the after-removal value, its
    ``outcome`` (``RING_APPLIED`` or ``RING_SUPERSEDED``) and the rule's action on its building (empty when
    the rule did not judge the building, because no retail is left after the removal). ``protected`` holds
    the (building_id, field) pairs the rule left to the real evidence (``protected_retail_pairs``); protection
    holds only if that evidence applies, which ``unapplied_protected_pairs`` checks after the final apply."""

    site_uses: pd.DataFrame
    site_buildings: pd.DataFrame
    rule: RetailRuleResult
    ring_removals: pd.DataFrame
    protected: frozenset


def _ring_removal_mask(site_uses, site_buildings):
    """Rows of ``site_uses`` that carry the ring-removal marker; raise if one of them is not a pure removal."""
    marked = site_uses["decision_id"].str.startswith(RING_REMOVAL_PREFIX)
    links = site_buildings.groupby("decision_id")["building_id"].agg(lambda ids: list(ids))
    invalid = []
    for row in site_uses[marked].itertuples(index=False):
        try:
            pure = (row.disposition == "accepted" and row.scope == "tenant" and row.coverage == "partial"
                    and row.purpose in RETAIL_FIELDS and float(row.quantity) == 0.0
                    and float(row.old_component) > 0.0 and bool(row.old_component_source_ids)
                    and len(links.get(row.decision_id, [])) == 1 and links[row.decision_id][0] != "")
        except (TypeError, ValueError):
            pure = False
        if not pure:
            invalid.append(row.decision_id)
    if invalid:
        raise ValueError(
            f"{len(invalid)} decisions with the prefix {RING_REMOVAL_PREFIX!r} are not a pure ring removal (accepted, "
            f"tenant scope, partial coverage, a retail field, quantity 0, a positive old_component with its "
            f"source ids, one building link); first 5: {invalid[:5]}")
    return marked


def compose_retail_rule(buildings: pd.DataFrame, pois: pd.DataFrame, formats: pd.DataFrame,
                        site_uses: pd.DataFrame, site_buildings: pd.DataFrame, parameters: RetailRuleParameters,
                        as_of: date) -> RetailRuleComposition:
    """Apply the ring removals first, judge every building on the after-removal values, and let the rule's
    decisions supersede the removals on the pairs they decide (module docstring).

    ``buildings`` is the inventory before any evidence decision (``BUILDING_COLUMNS`` at least);
    ``site_uses`` and ``site_buildings`` are the whole evidence. Protection comes from the real evidence
    only. Raises if a marked row is not a pure removal, if a removal active on ``as_of`` does not apply on
    its own, or if another decision active on ``as_of`` sits on a pair the rule decides (the rule decision
    would collide with it). Logs one line with the removals applied and superseded and their m2.
    """
    marked = _ring_removal_mask(site_uses, site_buildings)
    removal_ids = set(site_uses.loc[marked, "decision_id"])
    removal_links = site_buildings["decision_id"].isin(removal_ids)
    evidence_uses, evidence_links = site_uses[~marked], site_buildings[~removal_links]
    protected = protected_retail_pairs(evidence_uses, evidence_links, as_of)

    _require(buildings, BUILDING_COLUMNS, "buildings")
    delivered = pd.DataFrame(buildings[list(BUILDING_COLUMNS)])
    after, applied = apply_site_decisions(delivered, site_uses[marked], site_buildings[removal_links], as_of)
    active = applied[~applied["status"].isin(["inactive", "rejected"])]
    if not active["status"].eq("estimated").all():
        failed = active.loc[active["status"].ne("estimated"), ["decision_id", "outcome_reason"]]
        raise ValueError(f"{len(failed)} ring removals active on {as_of} do not apply on their own "
                         f"(first 5: {failed.head().to_dict('records')})")
    result = derive_retail_rule_decisions(after, pois, formats, protected, parameters, as_of, delivered=delivered)

    rule_pairs = result.site_uses[["decision_id", "purpose"]].merge(result.site_buildings, on="decision_id")
    decided = set(rule_pairs[["building_id", "purpose"]].itertuples(index=False, name=None))
    actions = result.audit.set_index("building_id")["action"]
    ring = pd.DataFrame({
        "decision_id": active["decision_id"], "building_id": active["building_id"], "purpose": active["purpose"],
        "component_m2": active["old_component"].astype(float),
        "delivered_m2": [float(delivered.at[b, p]) for b, p in zip(active["building_id"], active["purpose"])],
        "after_removal_m2": [float(after.at[b, p]) for b, p in zip(active["building_id"], active["purpose"])],
        "outcome": [RING_SUPERSEDED if pair in decided else RING_APPLIED
                    for pair in zip(active["building_id"], active["purpose"])],
        "rule_action": active["building_id"].map(actions).fillna("").to_numpy(),
    }, columns=list(RING_COLUMNS)).sort_values(["building_id", "purpose"]).reset_index(drop=True)
    superseded = set(ring.loc[ring["outcome"].eq(RING_SUPERSEDED), "decision_id"])
    kept_uses = site_uses[~site_uses["decision_id"].isin(superseded)]
    kept_links = site_buildings[~site_buildings["decision_id"].isin(superseded)]

    statuses = decision_statuses(kept_uses, kept_links, as_of)
    live = statuses[~statuses["status"].isin(["inactive", "rejected"]) & statuses["building_id"].ne("")]
    collisions = [row.decision_id for row in live.itertuples(index=False) if (row.building_id, row.purpose) in decided]
    if collisions:
        raise ValueError(f"{len(collisions)} decisions active on {as_of} collide with a retail rule decision on "
                         f"the same building and field (first 5: {collisions[:5]}); accept, reject or date them")

    _log_ring_removals(ring, as_of)
    return RetailRuleComposition(
        site_uses=pd.concat([kept_uses, result.site_uses], ignore_index=True).fillna(""),
        site_buildings=pd.concat([kept_links, result.site_buildings], ignore_index=True).fillna(""),
        rule=result, ring_removals=ring, protected=frozenset(protected),
    )


def unapplied_protected_pairs(protected, decisions: pd.DataFrame) -> list[tuple[str, str]]:
    """The protected (building_id, field) pairs without an applied evidence decision in ``decisions``.

    ``decisions`` is the second result of ``apply_site_decisions`` on the composed evidence. A pair is protected
    because an accepted decision sits on it (``protected_retail_pairs``), but ``apply_site_decisions`` can still
    leave that decision ``unresolved`` (for example a tenant-partial decision without ``old_component``); the
    rule skipped the building, so the delivered value would stay unchecked. A pair counts as applied when a
    decision of the real evidence (neither a ring removal nor a rule decision) on it ended ``measured``,
    ``estimated`` or ``confirmed_zero``.
    """
    own = decisions["decision_id"].str.startswith((RING_REMOVAL_PREFIX, DECISION_PREFIX))
    applied = decisions[~own & decisions["status"].isin(APPLIED_STATUSES)]
    done = set(applied[["building_id", "purpose"]].itertuples(index=False, name=None))
    return sorted(pair for pair in protected if pair not in done)


def ring_removal_counts(ring: pd.DataFrame) -> dict:
    """Ring removals per outcome and field: pairs and component m2 (``RetailRuleComposition.ring_removals``)."""
    counts = {}
    for outcome in (RING_APPLIED, RING_SUPERSEDED):
        rows = ring[ring["outcome"].eq(outcome)]
        counts[outcome] = {field: {"pairs": int(rows["purpose"].eq(field).sum()),
                                   "component_m2": float(rows.loc[rows["purpose"].eq(field), "component_m2"].sum())}
                           for field in RETAIL_FIELDS}
    return counts


def _log_ring_removals(ring, as_of):
    counts = ring_removal_counts(ring)
    parts = [f"{outcome} " + ", ".join(f"{field} {entry['pairs']} ({entry['component_m2']:.0f} m2)"
                                       for field, entry in fields.items())
             for outcome, fields in counts.items()]
    LOGGER.info("[retail rule] ring removals active on %s: %d pairs; %s", as_of, len(ring), "; ".join(parts))
