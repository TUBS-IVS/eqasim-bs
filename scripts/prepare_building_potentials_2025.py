"""Prepare a dated, auditable building-potential candidate offline.

Example:
    python scripts/prepare_building_potentials_2025.py --as-of 2025-12-31 \
        --release-id 2025-retail-r01 \
        --out-dir eqasim-data/data/braunschweig/buildings/releases/2025-retail-r01

The default manifest is buildings/corrections_2025/manifest.json beneath
eqasim-data/data/braunschweig (a local, untracked file; the tracked manifest.portable.json holds
manifest-relative paths and is turned into a local one by ``localize_manifest``).
All relative input paths are manifest-relative.

With the optional manifest entry ``retail_rule`` the build applies the retail plausibility rule
(``braunschweig.data.retail_plausibility``, ADR-0231) and writes ``retail_rule_review.csv``,
``retail_rule_large_changes.csv`` and a ``retail_rule`` summary in ``release.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from braunschweig.data import building_potential_corrections as rules  # noqa: E402
from braunschweig.data import retail_plausibility as retail_rule  # noqa: E402
from braunschweig.data.building_potentials import load_potentials  # noqa: E402
from braunschweig.synpp_tokens import file_sha256, text_file_sha256  # noqa: E402
from scripts import prepare_workplace_potentials as workplace  # noqa: E402

CORRECTIONS_DIR = Path("eqasim-data/data/braunschweig/buildings/corrections_2025")
DEFAULT_MANIFEST = ROOT / CORRECTIONS_DIR / "manifest.json"
GPKG = "building_potentials.gpkg"
WORK_FILES = {
    "employees_workbook", "suppressed_priors", "pinned_sites", "municipalities_zip", "kreis_totals_table",
}
REVIEWED_PINS = "reviewed_pins"
PIN_UPDATES = "pin_updates"
# Manifest entries that name committed evidence tables. A localized manifest resolves them against the
# evidence folder and every other path (delivery, effective release, workplace inputs) against the
# checkout that holds the gitignored data.
EVIDENCE_KEYS = ("sources", "site_uses", "site_buildings", "zone_references", "transfers", "footprints")
WORK_SETTINGS = {
    "municipalities_member", "municipalities_layer", "kreis_totals", "max_site_share",
    "max_unplaced_share", "max_nearest_municipality_share", "max_estimated_share",
    "max_unexplained_residual_share",
}
WORK = "assigned_Workers"
PIN_UPDATES_PATH = f"workplace.{PIN_UPDATES}"
# Optional manifest entry {"formats": <retail_formats.csv>, "parameters": <retail_rule_parameters.json>}: both are
# committed evidence files. With it the build applies the retail plausibility rule (ADR-0231); without it
# the build is unchanged.
RETAIL_RULE = "retail_rule"
RETAIL_RULE_FILES = ("formats", "parameters")
RETAIL_REVIEW = "retail_rule_review.csv"
RETAIL_LARGE_CHANGES = "retail_rule_large_changes.csv"
# Column of the format table that the rule does not need but the review table does (the OSM shop types of
# the matched map features); required up front so that a table without it fails before the build starts.
REVIEW_FORMAT_COLUMN = "map_shop_types"


def _read_csv(path, columns):
    frame = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
    missing = set(columns) - set(frame.columns)
    if missing:
        raise ValueError(f"{path}: missing columns {sorted(missing)}")
    if any((frame[column] != frame[column].str.strip()).any() for column in frame):
        raise ValueError(f"{path}: strip leading and trailing spaces from input fields")
    return frame


def _validate_sources(sources, *tables):
    required = set(rules.SOURCE_COLUMNS) - {"sha256"}
    if sources["source_id"].duplicated().any() or any(sources[field].eq("").any() for field in required):
        raise ValueError("sources require unique IDs, publisher, document, record, locator and retrieval date")
    for row in sources.itertuples(index=False):
        date.fromisoformat(row.retrieved_on)
        if row.sha256 and re.fullmatch(r"[a-fA-F0-9]{64}", row.sha256) is None:
            raise ValueError(f"{row.source_id}: invalid SHA-256 digest")
    for table in tables:
        for column in ("source_ids", "old_component_source_ids"):
            if column not in table:
                continue
            used = set().union(*(value.split("|") for value in table[column] if value))
            if missing := used - set(sources["source_id"]):
                raise ValueError(f"unknown source IDs: {sorted(missing)}")


def _read_inputs(path):
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    if manifest.get("version") != 1:
        raise ValueError("expected correction manifest version 1")
    refs = manifest.get("statistical_references", {})
    if any(not refs.get(name) for name in ("school", "work", "childcare")):
        raise ValueError("manifest must declare school, work and childcare statistical references")
    input_files = {"manifest": path}
    for key in ("delivery", "effective"):
        input_files[key] = path.parent / manifest[key]["path"]
        if not manifest[key].get("vintage"):
            raise ValueError(f"{key}: manifest must declare the vintage")
    for key in ("sources", "site_uses", "site_buildings", "zone_references", "transfers", "footprints"):
        if key in manifest:
            input_files[key] = path.parent / manifest[key]
    if RETAIL_RULE in manifest:
        entry = manifest[RETAIL_RULE]
        if not isinstance(entry, dict) or set(entry) != set(RETAIL_RULE_FILES):
            raise ValueError(f"{RETAIL_RULE}: expected exactly the keys {list(RETAIL_RULE_FILES)}, got {entry!r}")
        for key in RETAIL_RULE_FILES:
            input_files[f"{RETAIL_RULE}.{key}"] = path.parent / entry[key]
    if "workplace" in manifest:
        work = manifest["workplace"]
        unknown = set(work) - WORK_FILES - WORK_SETTINGS - {REVIEWED_PINS, PIN_UPDATES}
        missing = WORK_FILES - set(work)
        if unknown or missing:
            raise ValueError(f"workplace controls: unexpected keys {sorted(unknown)}, missing {sorted(missing)}")
        if REVIEWED_PINS in work and PIN_UPDATES in work:
            raise ValueError(f"workplace controls: give {REVIEWED_PINS} or {PIN_UPDATES}, not both")
        for key in (WORK_FILES | {REVIEWED_PINS, PIN_UPDATES}) & work.keys():
            input_files[f"workplace.{key}"] = path.parent / work[key]
    return manifest, input_files


def localize_manifest(portable_path, *, evidence_dir, data_checkout):
    """Resolve a portable manifest into one that holds absolute local paths.

    Evidence tables (``EVIDENCE_KEYS``, the ``retail_rule`` files and ``workplace.pin_updates``) are looked
    up in ``evidence_dir``.
    The delivery, the effective release and the workplace inputs are resolved as if the manifest sat in
    the corrections folder of this evidence tree (a tracked input such as the pinned sites is found there)
    or else of the checkout ``data_checkout``, which holds the gitignored data. The result is for local
    builds and tests and is never committed.
    """
    portable_path = Path(portable_path)
    manifest = json.loads(portable_path.read_text(encoding="utf-8-sig"))
    data_base = Path(data_checkout) / CORRECTIONS_DIR
    evidence_base = Path(evidence_dir)

    def resolve(base, value):
        return str((base / value).resolve())

    def resolve_data(value):
        own = (evidence_base / value).resolve()
        return str(own) if own.exists() else resolve(data_base, value)

    for key in EVIDENCE_KEYS:
        if key in manifest:
            manifest[key] = resolve(evidence_base, manifest[key])
    if RETAIL_RULE in manifest:
        manifest[RETAIL_RULE] = {key: resolve(evidence_base, value) for key, value in manifest[RETAIL_RULE].items()}
    for key in ("delivery", "effective"):
        manifest[key] = {**manifest[key], "path": resolve_data(manifest[key]["path"])}
    work = manifest.get("workplace", {})
    for key in sorted((WORK_FILES | {REVIEWED_PINS, PIN_UPDATES}) & work.keys()):
        work[key] = (resolve(evidence_base, work[key]) if key in (REVIEWED_PINS, PIN_UPDATES)
                     else resolve_data(work[key]))
    return manifest


#: Inputs read as committed text: a Windows checkout holds CRLF where a Linux checkout of the same commit
#: holds LF, so their digest reads CRLF as LF. Every other input (GeoPackages, workbooks, archives) is hashed
#: as raw bytes.
TEXT_INPUT_SUFFIXES = (".csv", ".json")
TEXT_BASIS = "text, CRLF read as LF"
BYTES_BASIS = "raw bytes"


def _input_digest(path):
    """SHA-256 of one input and the basis it is taken on (text inputs newline-normalised)."""
    if Path(path).suffix.lower() in TEXT_INPUT_SUFFIXES:
        return text_file_sha256(path), TEXT_BASIS
    return file_sha256(path), BYTES_BASIS


def _input_digests(paths):
    """Digest of every input by key, and the basis of each digest by key."""
    digests, bases = {}, {}
    for key, path in paths.items():
        digests[key], bases[key] = _input_digest(path)
    return digests, bases


def _portable_workplace(work, paths):
    """The workplace block of ``release.json`` without absolute local paths.

    A localized manifest holds absolute paths for the workplace inputs; the release records each such input
    by its file name and SHA-256 instead, so the release names no user, drive or server directory.
    """
    if work is None:
        return None
    portable = {}
    for key, value in work.items():
        path = paths.get(f"workplace.{key}")
        portable[key] = ({"file": path.name, "sha256": _input_digest(path)[0]} if path is not None else value)
    return portable


def _merged_pins(pinned_sites, pin_updates, staging):
    """Write the pinned sites with the reviewed updates applied and return the new file's path."""
    merged = rules.merge_pin_updates(
        workplace.read_pinned_sites(pinned_sites), workplace.read_pinned_sites(pin_updates),
    )
    headcount = merged["headcount"]
    if (headcount.dropna() % 1 == 0).all():
        # Whole-number headcounts are written as such ("2000", not "2000.0"); a presence-only row stays empty.
        merged["headcount"] = headcount.astype("Int64")
    path = staging / "pinned_sites_reviewed.csv"
    _write_csv(merged, path)
    return path


def _add_footprints(raw, uses, links, footprint_path):
    """Extend the immutable inventory only with reviewed distinct polygons."""
    added = gpd.read_file(footprint_path, layer="buildings").set_index("building_id")
    if (added.crs != raw.crs or set(added.columns) != set(raw.columns) or not added.index.is_unique
            or not all(isinstance(value, str) and value.strip() for value in added.index)
            or len(added.index.intersection(raw.index))):
        raise ValueError("footprints must match the delivery schema and CRS and have new string IDs")
    if (not added.geometry.is_valid.all() or added.geometry.is_empty.any()
            or not added.geom_type.isin(["Polygon", "MultiPolygon"]).all()
            or added.geometry.normalize().to_wkb().duplicated().any()):
        raise ValueError("new footprints must have distinct valid polygon geometry")
    raw_geometry = set(raw.geometry.normalize().to_wkb())
    if added.geometry.normalize().to_wkb().isin(raw_geometry).any():
        raise ValueError("new footprint duplicates delivered geometry")
    if not added[list(rules.PURPOSE_UNITS)].eq(0).all().all():
        raise ValueError("new footprint quantities must come from reviewed decisions")
    justified = links[links["decision_id"].isin(uses.loc[uses["disposition"].eq("accepted"), "decision_id"])]
    if not added.index.isin(justified["building_id"]).all():
        raise ValueError("each added footprint requires a reviewed site link")
    return pd.concat([raw, added.loc[:, raw.columns]]).sort_index()


def _derive_retail_rule(paths, inventory, pois, sources, uses, links, as_of):
    """Compose the ring removals with the retail plausibility rule (ADR-0231,
    ``retail_plausibility.compose_retail_rule``) and return the composition and the formats table.

    The removals are applied first and protect nothing; the rule judges every building on the after-removal
    values and supersedes the removals on the pairs it decides; buildings with accepted real retail evidence
    are left to that evidence."""
    parameters = retail_rule.load_retail_rule_parameters(paths[f"{RETAIL_RULE}.parameters"])
    if missing := set(parameters.source_ids.values()) - set(sources["source_id"]):
        raise ValueError(f"{RETAIL_RULE}: parameter source IDs missing in sources.csv: {sorted(missing)}")
    if uses["decision_id"].str.startswith(retail_rule.DECISION_PREFIX).any():
        raise ValueError(f"evidence decision IDs must not start with {retail_rule.DECISION_PREFIX!r}")
    formats = retail_rule.read_retail_formats(paths[f"{RETAIL_RULE}.formats"])
    if REVIEW_FORMAT_COLUMN not in formats.columns:
        raise ValueError(f"{RETAIL_RULE}: {paths[f'{RETAIL_RULE}.formats'].name} lacks the column "
                         f"{REVIEW_FORMAT_COLUMN!r} that the review table needs; found {list(formats.columns)}")
    composition = retail_rule.compose_retail_rule(
        inventory, pois, formats, uses, links, parameters, date.fromisoformat(as_of))
    return composition, formats


def _check_retail_rule(result, decisions, edited):
    """Fail unless every rule decision was applied and every judged building carries the rule's values."""
    rule_rows = decisions[decisions["decision_id"].str.startswith(retail_rule.DECISION_PREFIX)]
    if len(rule_rows) != len(result.site_uses) or not rule_rows["status"].eq("estimated").all():
        failed = rule_rows.loc[rule_rows["status"].ne("estimated"), ["decision_id", "outcome_reason"]]
        raise ValueError(f"{RETAIL_RULE}: {len(failed)} of {len(result.site_uses)} rule decisions not applied "
                         f"(first 5: {failed.head().to_dict('records')})")
    judged = result.audit[~result.audit["action"].isin(["protected", "protected_partial"])].set_index("building_id")
    for field, column in ((retail_rule.DAILY_FIELD, "daily_after_m2"),
                          (retail_rule.NON_DAILY_FIELD, "non_daily_after_m2")):
        differs = edited.loc[judged.index, field].ne(judged[column])
        if differs.any():
            raise ValueError(f"{RETAIL_RULE}: {field} of {int(differs.sum())} judged buildings differs from the "
                             f"rule (first 5: {differs.index[differs][:5].tolist()})")


def _check_ring_removals(decisions):
    """Fail when a ring removal active on the candidate date was not applied.

    A removal that shares a (building, purpose) group with another accepted decision ends ``unresolved`` and the
    building would silently keep the delivered value including the received component.
    """
    removals = decisions[decisions["decision_id"].str.startswith(retail_rule.RING_REMOVAL_PREFIX)
                         & ~decisions["status"].isin(["inactive", "rejected"])]
    failed = removals[removals["status"].ne("estimated")]
    if len(failed):
        raise ValueError(f"{len(failed)} of {len(removals)} ring removals not applied; buildings "
                         f"{sorted(set(failed['building_id']))[:10]} also carry another decision for the same "
                         f"purpose (first 5: {failed.head()[['decision_id', 'outcome_reason']].to_dict('records')})")


def _check_protected_applied(composition, decisions):
    """Fail when a building the retail rule left to accepted evidence got no applied evidence value.

    The rule skips a protected (building, field) pair; if ``apply_site_decisions`` then leaves its decision
    ``unresolved``, the delivered value would stay unchecked while the review says "protected".
    """
    failed = retail_rule.unapplied_protected_pairs(composition.protected, decisions)
    if failed:
        reasons = decisions[decisions[["building_id", "purpose"]].apply(tuple, axis=1).isin(failed)]
        raise ValueError(f"{RETAIL_RULE}: {len(failed)} protected building fields have no applied evidence "
                         f"decision; buildings {sorted({building for building, _ in failed})[:10]} (first 5: "
                         f"{reasons.head()[['decision_id', 'purpose', 'status', 'outcome_reason']].to_dict('records')})")


def _ring_columns(ring):
    """Per building and retail field: the ring component removed before the rule judged the building and the
    removal's outcome (``applied`` or ``superseded by the retail rule``)."""
    columns = {}
    for field, prefix in ((retail_rule.DAILY_FIELD, "daily"), (retail_rule.NON_DAILY_FIELD, "non_daily")):
        rows = ring[ring["purpose"].eq(field)].set_index("building_id")
        columns[f"{prefix}_ring_component_m2"] = rows["component_m2"]
        columns[f"{prefix}_ring_removal"] = rows["outcome"]
    return pd.DataFrame(columns).rename_axis("building_id").reset_index()


def _retail_rule_report(composition, formats, inventory):
    """The review table (one row per retail building), the large-change table and the release.json summary.

    The ``*_before_m2`` values are the delivered values after the ring removals (the values the rule judged);
    ``*_ring_component_m2`` and ``*_ring_removal`` name the removed component and whether the removal was
    applied or superseded by the rule. ``retail_after_rule_m2`` is the retail area after the rule but before
    the evidence decisions are applied; protected buildings keep their judged value there.
    """
    result, ring = composition.rule, composition.ring_removals
    review = result.audit.merge(formats[["building_id", "map_shop_types"]], on="building_id", how="left")
    review = review.merge(_ring_columns(ring), on="building_id", how="left")
    for prefix in ("daily", "non_daily"):
        review[f"{prefix}_ring_component_m2"] = review[f"{prefix}_ring_component_m2"].fillna(0.0)
        review[f"{prefix}_ring_removal"] = review[f"{prefix}_ring_removal"].fillna("")
    review.insert(1, "zone_no", review["building_id"].map(rules.zone_keys(inventory["zone_no"])))
    large = retail_rule.large_retail_changes(review)
    summary = retail_rule.summarize_retail_rule(result.audit)
    basis = retail_rule.estimate_basis_counts(result.audit)
    rates = retail_rule.estimate_basis_rates(result.audit)
    record = {
        "retail_buildings": int(summary.buildings.sum()), "decisions": len(result.site_uses),
        "retail_before_m2": float(summary.retail_before_m2.sum()),
        "retail_after_rule_m2": float(summary.retail_after_rule_m2.sum()),
        "large_changes": len(large), "large_change_threshold_m2": retail_rule.LARGE_CHANGE_M2,
        "estimate_basis": basis,
        "estimate_basis_primary_share": basis["retail_poi"] / max(sum(basis.values()), 1),
        "estimate_basis_replaced_with_retail_pois": rates["with_retail_pois"],
        "estimate_basis_primary_share_with_retail_pois": (None if rates["with_retail_pois"] == 0
                                                           else rates["primary_share_with_retail_pois"]),
        "ring_removals": retail_rule.ring_removal_counts(ring),
        "actions": {action: {"buildings": int(row.buildings), "changed_buildings": int(row.changed_buildings),
                             "building_share": float(row.building_share),
                             "retail_before_m2": float(row.retail_before_m2),
                             "retail_after_rule_m2": float(row.retail_after_rule_m2),
                             "retail_before_share": float(row.retail_before_share)}
                    for action, row in summary.iterrows()},
    }
    return review, large, record


def _collect_workplace(staging, out_dir, manifest, paths, baseline, edited, release_id):
    effective = baseline.effective_buildings
    raw = baseline.raw_buildings
    work_changed = not edited[WORK].reindex(raw.index).equals(raw[WORK]) or edited.loc[
        edited.index.difference(raw.index), WORK
    ].ne(0).any()
    if "workplace" not in manifest:
        if work_changed:
            raise ValueError("workplace decisions require the statistical calibration inputs")
        result = edited.copy()
        result[WORK] = effective[WORK].reindex(edited.index, fill_value=0)
        return result, "carried effective workplaces"
    reviewed_pins = paths.get(f"workplace.{REVIEWED_PINS}")
    published_pins = None
    if PIN_UPDATES_PATH in paths:
        # The merged table is written into the staging directory, which is renamed to out_dir; the workplace
        # release records its final path, never the staging one (no longer there after the rename).
        reviewed_pins = _merged_pins(paths["workplace.pinned_sites"], paths[PIN_UPDATES_PATH], staging)
        published_pins = out_dir / reviewed_pins.name
    if reviewed_pins is not None and work_changed:
        raise ValueError("reviewed pins require raw work weights; record numerical workplace corrections in the pin table")

    upstream = staging / "workplace_input.gpkg"
    pyogrio.write_dataframe(edited.reset_index(), upstream, layer="buildings")
    pyogrio.write_dataframe(baseline.zones, upstream, layer="zones", append=True)
    pyogrio.write_dataframe(baseline.pois, upstream, layer="pois", append=True)
    release_path = staging / "workplace"
    args = workplace.build_parser().parse_args([
        "--release-id", release_id, "--potentials", str(upstream), "--out-dir", str(release_path),
    ])
    for key, value in manifest["workplace"].items():
        if key not in (REVIEWED_PINS, PIN_UPDATES):
            setattr(args, key, paths[f"workplace.{key}"] if key in WORK_FILES else value)
    if reviewed_pins is not None:
        args.pinned_sites = reviewed_pins
    workplace.run_release(args, published_dir=out_dir / release_path.name,
                          published_potentials=out_dir / upstream.name, published_pinned_sites=published_pins)
    built = gpd.read_file(release_path / "workplace_potentials.gpkg", layer="buildings").set_index("building_id")
    result = edited.copy()
    result[WORK] = built[WORK].reindex(result.index)
    if reviewed_pins is None and not work_changed:
        matched = result.loc[effective.index, WORK].eq(effective[WORK])
        if not matched.all():
            raise ValueError(
                f"workplace controls differ from the effective baseline for {(~matched).sum()} buildings"
                f" (first 5: {matched.index[~matched][:5].tolist()})"
            )
    basis = ("recalibrated from raw workplaces and reviewed pins" if reviewed_pins is not None
             else "recalibrated from raw workplaces with baseline controls")
    return result, basis


def _write_candidate(staging, buildings):
    pyogrio.write_dataframe(buildings.reset_index(), staging / GPKG, layer="buildings")
    actual = gpd.read_file(staging / GPKG, layer="buildings").set_index("building_id")
    pd.testing.assert_frame_equal(
        pd.DataFrame(actual.drop(columns=actual.geometry.name)),
        pd.DataFrame(buildings.drop(columns=buildings.geometry.name)),
        check_dtype=False, check_exact=True,
    )
    if actual.crs != buildings.crs or not actual.geometry.to_wkb().equals(buildings.geometry.to_wkb()):
        raise ValueError("candidate footprint geometries changed on write")
    model = load_potentials(str(staging / GPKG))
    assignments = model.set_index("source_building_id")["building_id"].rename_axis("building_id")
    return assignments


def _building_review(baseline, candidate, decisions, assignments, as_of, work_basis):
    pairs = None
    for inventory, value in ((baseline.raw_buildings, "raw_before"),
                             (baseline.effective_buildings, "effective_before"), (candidate, "candidate")):
        values = inventory[list(rules.PURPOSE_UNITS)].reset_index().melt(
            id_vars="building_id", var_name="purpose", value_name=value,
        )
        pairs = values if pairs is None else pairs.merge(values, on=["building_id", "purpose"], how="outer")
    active = decisions[~decisions.status.isin(["inactive", "rejected"]) & decisions.building_id.ne("")]
    metadata = rules._summarize_joined(active, ["building_id", "purpose"], (
        "decision_id", "site_id", "source_ids", "status", "outcome_reason",
        "valid_from", "valid_until", "observed_on", "method", "coverage", "reason", "uncertainty",
        "old_component_source_ids",
    ))
    pairs = pairs.merge(metadata, on=["building_id", "purpose"], how="left")
    pairs["as_of"] = as_of
    pairs["unit"] = pairs["purpose"].map(rules.PURPOSE_UNITS)
    pairs["delta"] = pairs.candidate.fillna(0) - pairs.effective_before.fillna(0)
    pairs["old_internal_id"] = pairs.building_id.map(baseline.source_to_internal_id).astype("Int64")
    pairs["new_internal_id"] = pairs.building_id.map(assignments).astype("Int64")
    pairs["old_zone"] = pairs.building_id.map(rules.zone_keys(baseline.effective_buildings.zone_no))
    pairs["new_zone"] = pairs.building_id.map(rules.zone_keys(candidate.zone_no))
    pairs["footprint_coverage"] = np.select(
        [pairs.old_internal_id.isna(), pairs.new_internal_id.isna()], ["added", "removed"], default="retained",
    )
    recalibrated = pairs.purpose.eq(WORK) & pairs.delta.ne(0) & pairs.status.isna()
    pairs.loc[recalibrated, "status"] = "estimated"
    pairs.loc[recalibrated, "outcome_reason"] = "see workplace/building_changes.csv and municipality_ledger.csv"
    pairs["status"] = pairs.status.fillna("carried")
    pairs["outcome_reason"] = pairs.outcome_reason.fillna("no reviewed replacement or confirmation")
    pairs["workplace_basis"] = np.where(pairs.purpose.eq(WORK), work_basis, "")
    return pairs.sort_values(["building_id", "purpose"])


def _write_csv(frame, path):
    frame.to_csv(path, index=False, lineterminator="\n")


def _digest_build(buildings, staging, table_names):
    # GeoPackage timestamps are intentionally outside the logical comparison.
    ordered = pd.DataFrame(buildings.reset_index()).copy()
    ordered[buildings.geometry.name] = buildings.geometry.to_wkb(hex=True).to_numpy()
    logical = hashlib.sha256()
    logical.update(str(buildings.crs.to_epsg()).encode())
    logical.update(ordered.to_csv(index=False, lineterminator="\n").encode())
    for name in sorted(table_names):
        logical.update(name.encode())
        logical.update(file_sha256(staging / name).encode())
    return logical.hexdigest()


def _print_summary(decisions, candidate, fallback):
    cases = decisions[~decisions.status.isin(["inactive", "rejected"])].copy()
    cases["zone_no"] = rules.zone_keys(cases.building_id.map(candidate.zone_no).where(
        cases.building_id.ne(""), cases.reported_zone,
    ))
    cases["district"] = cases.zone_no.map(lambda zone: zone.zfill(10)[:5] if zone != "unzoned" else "unzoned")
    cases["result"] = np.where(cases.status.eq("unresolved"), "outstanding", "applied")
    if cases.empty:
        print("No active site decisions. Building evidence remains open.")
    else:
        print(cases.groupby(["district", "purpose", "result"]).decision_id.nunique().to_string())
    print(f"Unresolved independent totals: {fallback}")


def build_release(manifest_path, as_of, release_id, out_dir):
    """Build and verify in private staging before a single directory rename."""
    if not workplace.RELEASE_ID_PATTERN.fullmatch(release_id):
        raise ValueError("invalid release ID")
    if date.fromisoformat(as_of).year != 2025:
        raise ValueError("candidate date must be in 2025")
    if out_dir.exists() or out_dir.is_symlink():
        raise FileExistsError(f"output directory exists: {out_dir}")
    manifest, paths = _read_inputs(manifest_path)
    before_hashes, hash_bases = _input_digests(paths)
    for key in ("delivery", "effective"):
        expected = manifest[key].get("sha256")
        if expected and expected != before_hashes[key]:
            raise ValueError(f"{key}: SHA-256 differs from the declared input")
    baseline = rules.load_baseline(paths["delivery"], paths["effective"],
                                   delivery_vintage=manifest["delivery"]["vintage"],
                                   effective_vintage=manifest["effective"]["vintage"])
    sources = _read_csv(paths["sources"], rules.SOURCE_COLUMNS)
    uses = _read_csv(paths["site_uses"], rules.USE_COLUMNS)
    links = _read_csv(paths["site_buildings"], rules.LINK_COLUMNS)
    refs = _read_csv(paths["zone_references"], rules.REFERENCE_COLUMNS) if "zone_references" in paths else None
    transfers = _read_csv(paths["transfers"], rules.TRANSFER_COLUMNS) if "transfers" in paths else None
    _validate_sources(sources, uses, *(table for table in (refs, transfers) if table is not None))
    raw = baseline.effective_buildings.copy()
    raw[WORK] = baseline.raw_buildings[WORK]
    if "footprints" in paths:
        raw = _add_footprints(raw, uses, links, paths["footprints"])
    rule = None
    if RETAIL_RULE in manifest:
        # The rule's decisions join the evidence as reviewed replacements before any decision is applied.
        # Ring removals first, then the rule on the after-removal values; the rule's decisions join the
        # evidence as reviewed replacements and supersede the removals on the pairs they decide.
        composition, formats = _derive_retail_rule(paths, raw, baseline.pois, sources, uses, links, as_of)
        rule, uses, links = composition.rule, composition.site_uses, composition.site_buildings
    edited, decisions = rules.apply_site_decisions(raw, uses, links, as_of)
    if rule is not None:
        _check_retail_rule(rule, decisions, edited)
        _check_protected_applied(composition, decisions)
    _check_ring_removals(decisions)
    added = edited.index.difference(baseline.effective_buildings.index)
    supported = decisions.loc[decisions.status.isin(["measured", "estimated", "confirmed_zero"]), "building_id"]
    if not added.isin(supported).all():
        raise ValueError("each added footprint requires a supported decision at the candidate date")

    out_dir.parent.mkdir(parents=True, exist_ok=True)
    lock = out_dir.parent / f".{out_dir.name}.lock"
    lock.mkdir()
    try:
        # TemporaryDirectory cleans up its own directory, including after a failed write.
        with tempfile.TemporaryDirectory(prefix=f".{out_dir.name}.", dir=out_dir.parent) as temp:
            staging = Path(temp) / "candidate"
            staging.mkdir()
            candidate, work_basis = _collect_workplace(
                staging, out_dir, manifest, paths, baseline, edited, release_id,
            )
            assignments = _write_candidate(staging, candidate)
            cells, allocations = rules.distribution_review(
                baseline.zones, baseline.raw_buildings, baseline.effective_buildings, candidate, decisions,
                as_of=as_of, references=refs, transfers=transfers, pois=baseline.pois,
            )
            pairs = _building_review(baseline, candidate, decisions, assignments, as_of, work_basis)
            tables = {
                "sources.csv": sources.sort_values("source_id"), "decisions.csv": decisions,
                "building_purpose_review.csv": pairs, "zone_purpose_review.csv": cells,
                "allocation_review.csv": allocations,
            }
            if transfers is not None:
                tables["transfer_evidence.csv"] = transfers.sort_values("trace_id")
            if rule is not None:
                review, large, rule_record = _retail_rule_report(composition, formats, raw)
                tables[RETAIL_REVIEW] = review
                tables[RETAIL_LARGE_CHANGES] = large
            for name, table in tables.items():
                _write_csv(table, staging / name)
            if before_hashes != _input_digests(paths)[0]:
                raise RuntimeError("an input changed while the candidate was being built")
            files = {path.relative_to(staging).as_posix(): workplace.file_record(
                path, recorded_path=path.relative_to(staging).as_posix(),
            ) for path in sorted(staging.rglob("*")) if path.is_file()}
            unresolved = int(cells.candidate_total_verdict.eq("unresolved").sum())
            metadata = {
                "version": 1, "release_id": release_id, "status": "candidate", "as_of": as_of,
                "statistical_references": manifest["statistical_references"], "baseline": baseline.provenance,
                "workplace_basis": work_basis, "input_sha256": before_hashes, "input_sha256_basis": hash_bases, "workplace": _portable_workplace(manifest.get("workplace"), paths),

                "logical_sha256": _digest_build(candidate, staging, tables),
                "files": files, "row_counts": {name: len(table) for name, table in tables.items()},
                "unresolved_totals": unresolved,
                "unresolved_allocations": int((~cells.allocation_verdict.isin(
                    ["changed_reviewed", "reviewed_unchanged"],
                )).sum()),
            }
            if rule is not None:
                metadata[RETAIL_RULE] = rule_record
            (staging / "release.json").write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n",
                                                 encoding="utf-8", newline="\n")
            if out_dir.exists() or out_dir.is_symlink():
                raise FileExistsError(f"output directory exists: {out_dir}")
            staging.rename(out_dir)
    finally:
        lock.rmdir()
    _print_summary(decisions, candidate, unresolved)
    print(out_dir)
    return out_dir


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("Example:")[0].strip())
    parser.add_argument("--as-of", required=True, help="effective date in 2025 (YYYY-MM-DD)")
    parser.add_argument("--release-id", required=True)
    parser.add_argument("--out-dir", required=True, type=Path)
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    args = parser.parse_args(argv)
    # Shows the rate line of the retail rule and the workplace calibration's log.
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    build_release(args.manifest, args.as_of, args.release_id, args.out_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
