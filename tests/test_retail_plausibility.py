"""The retail plausibility rule of the 2025 building evidence (issue #748, ADR-0231).

Small synthetic buildings, one per case of the rule, run through ``derive_retail_rule_decisions`` with the
committed parameter file; the expected values are computed by hand from that file, so a changed parameter
fails here on purpose.
"""
import logging
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from braunschweig.data import retail_plausibility as rule
from braunschweig.data.building_potential_corrections import apply_site_decisions

REPO = Path(__file__).resolve().parents[1]
EVIDENCE = REPO / "eqasim-data/data/braunschweig/buildings/corrections_2025"
D, N = "assigned_Retail_Daily", "assigned_Retail_Non_Daily"
AS_OF = date(2025, 12, 31)


@pytest.fixture(scope="module")
def parameters():
    return rule.load_retail_rule_parameters(EVIDENCE / "retail_rule_parameters.json")


def _frames(*cases):
    """Buildings, POIs and format rows of synthetic cases (dicts; omitted keys take neutral defaults)."""
    buildings, pois, formats = [], [], []
    for case in cases:
        building_id = case["id"]
        occupied = case.get("occupied", 100.0)
        buildings.append({"building_id": building_id, "floor_area_m2": case.get("floor", occupied),
                          "occupied_m2": occupied, D: case.get("daily", 0.0), N: case.get("non_daily", 0.0),
                          "zone_no": 1})
        for number, (area, daily, non_daily) in enumerate(case.get("pois", ())):
            pois.append({"building_id": building_id, "poi_id": f"{building_id}-{number}", "occupied_m2": area,
                         D: daily, N: non_daily})
        formats.append({
            "building_id": building_id, "retail_format": case.get("format", "none"),
            "size_class": case.get("size_class", "default"), "outdoor_sales": case.get("outdoor", False),
            "vacant_or_former": case.get("vacant", False), "large_grocery_format": case.get("large_grocery", False),
            "named_retail_use": case.get("named", True), "map_shop_types": "",
        })
    pois = pd.DataFrame(pois, columns=["building_id", "poi_id", "occupied_m2", D, N])
    return pd.DataFrame(buildings).set_index("building_id"), pois, pd.DataFrame(formats)


def _derive(parameters, *cases, protected=frozenset()):
    buildings, pois, formats = _frames(*cases)
    return rule.derive_retail_rule_decisions(buildings, pois, formats, set(protected), parameters, AS_OF)


def _decided(result):
    """New values by (building, field) from the emitted decisions."""
    quantities = result.site_uses.merge(result.site_buildings, on="decision_id")
    return {(row.building_id, row.purpose): float(row.quantity) for row in quantities.itertuples()}


def _action(result, building_id):
    return result.audit.set_index("building_id").at[building_id, "action"]


def test_rule_never_touches_an_evidenced_building_purpose(parameters):
    result = _derive(parameters, {"id": "magni", "daily": 8000.0, "occupied": 100.0}, protected={("magni", D)})
    assert result.site_uses.empty and result.site_buildings.empty
    assert _action(result, "magni") == "protected"


def _evidence(*decisions):
    """Accepted building-scope evidence rows (decision_id, building, field, valid_from, valid_until)."""
    uses, links = [], []
    for decision_id, building_id, field, valid_from, valid_until in decisions:
        uses.append({"decision_id": decision_id, "site_id": building_id, "branch_id": building_id, "purpose": field,
                     "valid_from": valid_from, "valid_until": valid_until, "observed_on": "2025-12-31",
                     "quantity": "0", "unit": "sales_m2", "scope": "building", "method": "confirmed_zero",
                     "disposition": "accepted", "source_ids": "evidence", "coverage": "complete",
                     "old_component": "", "reason": "test"})
        links.append({"decision_id": decision_id, "building_id": building_id, "share": "1", "match_basis": "test"})
    return pd.DataFrame(uses), pd.DataFrame(links)


def test_only_evidence_valid_on_the_date_protects(parameters):
    # A closure that ended before the build date is inactive there; the rule judges the building.
    uses, links = _evidence(("closed", "ended", D, "2025-01-01", "2025-11-27"),
                            ("current", "valid", D, "2025-01-01", "2026-01-01"))
    protected = rule.protected_retail_pairs(uses, links, AS_OF)
    assert protected == {("valid", D)}
    result = _derive(parameters, {"id": "ended", "daily": 8000.0, "occupied": 100.0},
                     {"id": "valid", "daily": 8000.0, "occupied": 100.0}, protected=protected)
    assert _action(result, "ended") == "replaced_above_occupied" and _action(result, "valid") == "protected"
    assert rule.protected_retail_pairs(uses, links, date(2025, 6, 30)) == {("ended", D), ("valid", D)}


def test_partly_protected_building_keeps_its_other_field(parameters):
    result = _derive(parameters, {"id": "mixed", "daily": 40.0, "non_daily": 5000.0, "occupied": 100.0},
                     protected={("mixed", D)})
    assert result.site_uses.empty
    audit = result.audit.set_index("building_id").loc["mixed"]
    assert audit.action == "protected_partial"
    assert (audit.non_daily_before_m2, audit.non_daily_after_m2) == (5000.0, 5000.0)


def test_value_below_the_occupied_area_is_carried(parameters):
    # 0.54 x 30,000 m2 of retail POI area = 16,200 m2 would be lower than the surveyed 20,776 m2.
    result = _derive(parameters, {"id": "centre", "daily": 6776.0, "non_daily": 14000.0, "occupied": 30800.0,
                                  "floor": 40000.0, "size_class": "shopping_centre",
                                  "pois": [(30000.0, 6776.0, 14000.0)]})
    assert result.site_uses.empty
    assert _action(result, "centre") == "carried"


def test_format_value_is_set_up_and_down_within_the_shop_area(parameters):
    result = _derive(
        parameters,
        {"id": "small_bakery", "daily": 10.0, "occupied": 200.0, "format": "bakery_counter"},
        {"id": "large_bakery", "daily": 119.0, "occupied": 200.0, "format": "bakery_counter"},
        {"id": "kiosk", "daily": 60.0, "occupied": 40.0, "format": "kiosk"},
        {"id": "bakery_label", "non_daily": 50.0, "occupied": 200.0, "format": "bakery_counter"},
    )
    assert _decided(result) == {("small_bakery", D): 30.0, ("large_bakery", D): 30.0, ("kiosk", D): 30.0}
    actions = result.audit.set_index("building_id").action
    assert actions[["small_bakery", "large_bakery", "kiosk"]].eq("format_value").all()
    assert actions["bakery_label"] == "carried"


def test_replacement_keeps_the_assortment_ratio(parameters):
    result = _derive(parameters, {"id": "mixed", "daily": 900.0, "non_daily": 300.0, "occupied": 600.0,
                                  "pois": [(250.0, 900.0, 0.0), (150.0, 0.0, 300.0), (80.0, 0.0, 0.0)]})
    assert _decided(result) == pytest.approx({("mixed", D): 195.0, ("mixed", N): 65.0}, abs=1e-9)
    audit = result.audit.set_index("building_id").loc["mixed"]
    assert (audit.action, audit.estimate_basis_m2, audit.sales_fraction) == ("replaced_above_occupied", 400.0, 0.65)
    uses = result.site_uses.set_index("decision_id")
    assert list(uses.index) == [f"retail-rule-mixed-{D}", f"retail-rule-mixed-{N}"]
    assert uses[["method", "disposition", "scope", "coverage", "valid_from", "unit"]].drop_duplicates().values.tolist() \
        == [["estimated", "accepted", "building", "complete", "2025-12-31", "sales_m2"]]
    assert set(uses.source_ids) == {"zia-retail"}
    assert uses.reason.str.contains("replaced_above_occupied").all()
    # The decisions are ordinary reviewed replacements: the correction code applies them unchanged.
    buildings, _, _ = _frames({"id": "mixed", "daily": 900.0, "non_daily": 300.0, "occupied": 600.0})
    edited, decisions = apply_site_decisions(buildings, result.site_uses, result.site_buildings, AS_OF)
    assert edited.loc["mixed", [D, N]].tolist() == pytest.approx([195.0, 65.0], abs=1e-9)
    assert decisions.status.eq("estimated").all()


def test_unnamed_use_above_the_occupied_area_is_replaced(parameters):
    result = _derive(parameters, {"id": "tattoo", "non_daily": 2584.0, "occupied": 157.6, "named": False})
    assert _decided(result) == pytest.approx({("tattoo", N): 102.44}, abs=1e-9)
    audit = result.audit.set_index("building_id").loc["tattoo"]
    assert audit.action == "replaced_above_occupied" and bool(audit.unnamed_retail_use)


@pytest.mark.parametrize("case, basis, kind", [
    ({"pois": [(300.0, 1000.0, 0.0)], "occupied": 500.0, "floor": 500.0}, 300.0, "retail_poi"),  # matching POIs
    ({"pois": [(300.0, 990.0, 0.0)], "occupied": 500.0, "floor": 500.0}, 500.0, "occupied_area"),  # POIs miss 10 m2
    ({"pois": [(900.0, 1000.0, 0.0)], "occupied": 1200.0, "floor": 800.0}, 800.0, "retail_poi"),  # floor caps both
])
def test_estimate_basis_prefers_retail_pois_and_never_exceeds_the_floor_area(parameters, case, basis, kind):
    result = _derive(parameters, {"id": "shop", "daily": 1000.0, **case})
    audit = result.audit.set_index("building_id").loc["shop"]
    assert audit.action == "replaced_above_occupied"
    assert (audit.estimate_basis_m2, audit.basis_kind) == (basis, kind)
    assert audit.occupied_m2 == min(case["occupied"], case["floor"])
    assert _decided(result) == pytest.approx({("shop", D): 0.65 * basis}, abs=1e-9)


def test_outdoor_vacant_and_small_grocery_buildings_stay_open(parameters):
    above = {"daily": 2000.0, "occupied": 300.0, "floor": 300.0}
    result = _derive(
        parameters,
        {"id": "garden", **above, "outdoor": True},
        {"id": "vacant_garden", **above, "outdoor": True, "vacant": True},
        {"id": "grocery_399", **above, "floor": 399.0, "large_grocery": True, "size_class": "grocery_large"},
        {"id": "grocery_400", **above, "floor": 400.0, "large_grocery": True, "size_class": "grocery_large"},
        {"id": "no_area", "daily": 2000.0, "occupied": 0.0, "floor": 300.0, "format": "kiosk"},
    )
    actions = result.audit.set_index("building_id").action.to_dict()
    assert actions == {"garden": "open_outdoor_sales", "vacant_garden": "open_vacant",
                       "grocery_399": "open_small_grocery", "grocery_400": "replaced_above_occupied",
                       "no_area": "open_no_occupied_area"}
    assert set(_decided(result)) == {("grocery_400", D)}
    reasons = result.audit.set_index("building_id").reason
    assert "check site extent" in reasons["grocery_399"]


def test_envelope_conflict_withdraws_only_a_raise(parameters):
    result = _derive(
        parameters,
        # The format value (35 m2) plus non-daily 95 m2 would raise the total above the 100 m2 building.
        {"id": "raised", "daily": 10.0, "non_daily": 95.0, "occupied": 100.0, "format": "kiosk"},
        # Lowering 500 m2 daily to 35 m2 leaves 2,035 m2 above the 1,000 m2 floor, but below the old 2,500 m2.
        {"id": "lowered", "daily": 500.0, "non_daily": 2000.0, "occupied": 1000.0, "format": "kiosk"},
    )
    audit = result.audit.set_index("building_id")
    assert audit.action.to_dict() == {"raised": "open_envelope", "lowered": "format_value"}
    assert (audit.at["raised", "daily_after_m2"], audit.at["raised", "non_daily_after_m2"]) == (10.0, 95.0)
    assert _decided(result) == {("lowered", D): 35.0}


def test_counts_and_rates_are_reported(parameters, caplog):
    cases = (
        {"id": "protected", "daily": 70.0, "occupied": 10.0},
        {"id": "kiosk", "daily": 60.0, "occupied": 100.0, "format": "kiosk"},
        {"id": "replaced", "non_daily": 2584.0, "occupied": 157.6, "named": False},
        {"id": "replaced_poi", "daily": 400.0, "occupied": 100.0, "pois": [(80.0, 400.0, 0.0)]},
        {"id": "carried", "daily": 50.0, "non_daily": 20.0, "occupied": 100.0},
        {"id": "garden", "non_daily": 900.0, "occupied": 100.0, "outdoor": True},
        {"id": "empty", "occupied": 100.0},  # no retail: not a retail building
    )
    with caplog.at_level(logging.INFO, logger=rule.LOGGER.name):
        result = _derive(parameters, *cases, protected={("protected", D)})
    summary = rule.summarize_retail_rule(result.audit)
    assert list(summary.index) == list(rule.ACTIONS)
    assert summary.buildings.sum() == len(result.audit) == 6
    assert summary.retail_before_m2.sum() == pytest.approx(70.0 + 60.0 + 2584.0 + 400.0 + 70.0 + 900.0)
    assert summary.retail_after_rule_m2.sum() == pytest.approx(70.0 + 35.0 + 102.44 + 52.0 + 70.0 + 900.0)
    assert summary.loc["format_value", "retail_after_rule_m2"] == pytest.approx(35.0)
    assert summary.building_share.sum() == pytest.approx(1.0)
    assert rule.estimate_basis_counts(result.audit) == {"retail_poi": 1, "occupied_area": 1}
    lines = [record.getMessage() for record in caplog.records if record.name == rule.LOGGER.name]
    assert len(lines) == 2 and all(action in lines[0] for action in rule.ACTIONS)
    assert all(kind in lines[1] for kind in ("retail POI area", "occupied area"))


def test_primary_basis_rate_among_buildings_with_retail_pois_warns_below_the_bound(parameters, caplog):
    # Both replaced buildings have retail POIs; only one POI set carries its building's value, so the primary
    # rate among buildings with retail POIs is 1/2, below the committed bound.
    assert parameters.min_primary_basis_share > 0.5
    with caplog.at_level(logging.INFO, logger=rule.LOGGER.name):
        result = _derive(parameters,
                         {"id": "matched", "daily": 400.0, "occupied": 100.0, "pois": [(80.0, 400.0, 0.0)]},
                         {"id": "missed", "daily": 400.0, "occupied": 100.0, "pois": [(80.0, 300.0, 0.0)]},
                         {"id": "no_poi", "daily": 400.0, "occupied": 100.0})
    rates = rule.estimate_basis_rates(result.audit)
    assert (rates["replaced"], rates["retail_poi"], rates["with_retail_pois"]) == (3, 1, 2)
    assert rates["primary_share"] == pytest.approx(1 / 3)
    assert rates["primary_share_with_retail_pois"] == pytest.approx(0.5)
    warnings = [record for record in caplog.records if record.levelno == logging.WARNING]
    assert len(warnings) == 1 and "50.0%" in warnings[0].getMessage()
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=rule.LOGGER.name):
        _derive(parameters, {"id": "matched", "daily": 400.0, "occupied": 100.0, "pois": [(80.0, 400.0, 0.0)]},
                {"id": "no_poi", "daily": 400.0, "occupied": 100.0})
    assert not [record for record in caplog.records if record.levelno == logging.WARNING]


# --- components received from another zone (ring removals) and the rule ---

def _tenant_rows(rows):
    """Accepted tenant-partial rows (decision_id, building, field, quantity, old_component)."""
    uses, links = [], []
    for decision_id, building_id, field, quantity, component in rows:
        uses.append({"decision_id": decision_id, "site_id": decision_id, "branch_id": "test", "purpose": field,
                     "valid_from": "2025-12-31", "valid_until": "2026-01-01", "observed_on": "2025-12-31",
                     "quantity": quantity, "unit": "sales_m2", "scope": "tenant", "method": "estimated",
                     "disposition": "accepted", "source_ids": "evidence", "coverage": "partial",
                     "old_component": component, "reason": "test", "evidence_scope": "", "uncertainty": "",
                     "eligibility_rule": "", "old_component_source_ids": "evidence"})
        links.append({"decision_id": decision_id, "building_id": building_id, "share": "1", "match_basis": "test"})
    return pd.DataFrame(uses), pd.DataFrame(links)


def _compose(parameters, cases, rows):
    buildings, pois, formats = _frames(*cases)
    uses, links = _tenant_rows(rows)
    return buildings, rule.compose_retail_rule(buildings, pois, formats, uses, links, parameters, AS_OF)


def test_ring_removals_compose_with_the_rule(parameters):
    cases = ({"id": "kept", "daily": 80.0, "occupied": 100.0},
             # The delivery's retail POIs carry the delivered value, received component included.
             {"id": "superseded", "daily": 500.0, "occupied": 100.0, "pois": [(80.0, 500.0, 0.0)]},
             {"id": "evidence", "daily": 400.0, "occupied": 100.0})
    rows = (("ring-removal-kept-Daily", "kept", D, "0", "30"),
            ("ring-removal-superseded-Daily", "superseded", D, "0", "50"),
            ("shop-evidence-Daily", "evidence", D, "120", "100"),
            ("ring-removal-evidence-Daily", "evidence", D, "0", "50"))
    buildings, composed = _compose(parameters, cases, rows)
    audit = composed.rule.audit.set_index("building_id")
    # The rule judges the values after the removal: 80 - 30 = 50 fits into 100 m2, 500 - 50 = 450 does not.
    assert audit.action.to_dict() == {"kept": "carried", "superseded": "replaced_above_occupied",
                                      "evidence": "protected"}
    assert (audit.at["kept", "daily_before_m2"], audit.at["superseded", "daily_before_m2"]) == (50.0, 450.0)
    # The POIs are matched against the delivered values they were allocated from, so the primary basis holds.
    assert audit.at["superseded", "basis_kind"] == "retail_poi"
    removals = composed.ring_removals.set_index("building_id")
    assert removals.outcome.to_dict() == {"kept": "applied", "superseded": "superseded by the retail rule",
                                          "evidence": "applied"}
    assert removals.at["superseded", "rule_action"] == "replaced_above_occupied"
    assert "ring-removal-superseded-Daily" not in set(composed.site_uses.decision_id)
    edited, decisions = apply_site_decisions(buildings, composed.site_uses, composed.site_buildings, AS_OF)
    assert decisions.status.eq("estimated").all()
    # kept: 80 - 30; superseded: the rule value 0.65 x 80 m2 of retail POI area; evidence: max(0, 400 - 100 - 50) + 120.
    assert edited[D].to_dict() == pytest.approx({"kept": 50.0, "superseded": 52.0, "evidence": 370.0}, abs=1e-9)


def test_format_value_keys_on_the_delivered_daily_value(parameters):
    # A kiosk whose whole delivered daily value was received from another zone still gets its format value: the
    # format value estimates the shop's own area. A kiosk label without delivered daily retail gets no daily.
    cases = ({"id": "moved_kiosk", "daily": 185.0, "occupied": 190.0, "format": "kiosk"},
             {"id": "label_only", "non_daily": 50.0, "occupied": 200.0, "format": "kiosk"})
    buildings, composed = _compose(parameters, cases, (("ring-removal-moved_kiosk-Daily", "moved_kiosk", D, "0", "185"),))
    audit = composed.rule.audit.set_index("building_id")
    assert audit.action.to_dict() == {"moved_kiosk": "format_value", "label_only": "carried"}
    assert composed.ring_removals.set_index("building_id").at["moved_kiosk", "outcome"] == rule.RING_SUPERSEDED
    edited, _ = apply_site_decisions(buildings, composed.site_uses, composed.site_buildings, AS_OF)
    assert edited.loc["moved_kiosk", [D, N]].tolist() == [35.0, 0.0]
    assert edited.loc["label_only", [D, N]].tolist() == [0.0, 50.0]


def test_build_fails_when_a_ring_removal_shares_its_pair_with_a_whole_building_decision():
    from scripts import prepare_building_potentials_2025 as cli

    buildings, _, _ = _frames({"id": "shop", "daily": 500.0, "occupied": 100.0},
                              {"id": "other", "daily": 500.0, "occupied": 100.0})
    uses, links = _tenant_rows((("ring-removal-shop-Daily", "shop", D, "0", "30"),
                                ("ring-removal-other-Daily", "other", D, "0", "30")))
    # An accepted whole-building zero on one building lands in the same (building, purpose) group as its removal.
    whole = uses.iloc[[0]].assign(decision_id="shop-zero-Daily", site_id="shop-zero-Daily", scope="building",
                                  method="confirmed_zero", coverage="complete", quantity="0", old_component="")
    uses = pd.concat([uses, whole], ignore_index=True)
    links = pd.concat([links, links.iloc[[0]].assign(decision_id="shop-zero-Daily")], ignore_index=True)
    _, decisions = apply_site_decisions(buildings, uses, links, AS_OF)
    assert decisions.set_index("decision_id").at["ring-removal-shop-Daily", "status"] == "unresolved"
    with pytest.raises(ValueError, match=r"ring removals not applied.*shop"):
        cli._check_ring_removals(decisions)
    cli._check_ring_removals(decisions[~decisions["building_id"].eq("shop")])


def test_build_fails_when_a_protected_pair_gets_no_applied_evidence(parameters):
    from scripts import prepare_building_potentials_2025 as cli

    cases = ({"id": "partial", "daily": 900.0, "occupied": 100.0}, {"id": "whole", "daily": 900.0, "occupied": 100.0})
    # An accepted tenant-partial decision without old_component protects its building, but it cannot be applied.
    rows = (("shop-partial-Daily", "partial", D, "120", ""), ("shop-whole-Daily", "whole", D, "120", "100"))
    buildings, composed = _compose(parameters, cases, rows)
    assert composed.protected == {("partial", D), ("whole", D)}
    assert composed.rule.audit.set_index("building_id").action.to_dict() == {"partial": "protected",
                                                                           "whole": "protected"}
    edited, decisions = apply_site_decisions(buildings, composed.site_uses, composed.site_buildings, AS_OF)
    statuses = decisions.set_index("decision_id").status
    assert statuses.to_dict() == {"shop-partial-Daily": "unresolved", "shop-whole-Daily": "estimated"}
    assert edited.loc["partial", D] == 900.0  # the delivered value stays unchecked
    assert rule.unapplied_protected_pairs(composed.protected, decisions) == [("partial", D)]
    with pytest.raises(ValueError, match=r"1 protected building fields have no applied evidence.*partial"):
        cli._check_protected_applied(composed, decisions)
    # The same evidence with an old_component applies, so the check passes.
    rows = (("shop-partial-Daily", "partial", D, "120", "100"), rows[1])
    buildings, composed = _compose(parameters, cases, rows)
    _, decisions = apply_site_decisions(buildings, composed.site_uses, composed.site_buildings, AS_OF)
    assert rule.unapplied_protected_pairs(composed.protected, decisions) == []
    cli._check_protected_applied(composed, decisions)


@pytest.mark.parametrize("rows, message", [
    # A row with the removal marker that adds sales area is not a pure removal.
    ((("ring-removal-shop-Daily", "shop", D, "5", "30"),), "ring removal"),
    # A tenant decision without the marker on a pair the rule decides would make the rule decision unresolved.
    ((("ring-removal-shop-Daily", "shop", D, "0", "30"), ("shop-tenant-Daily", "shop", D, "10", "0")),
     "collide"),
])
def test_ring_removal_marker_and_collisions_fail_early(parameters, rows, message):
    # The collision case: the tenant row is accepted, so the building is protected and the rule decides
    # nothing; turn it into a review row, which protects nothing and stays unresolved next to a rule decision.
    buildings, pois, formats = _frames({"id": "shop", "daily": 500.0, "occupied": 100.0})
    uses, links = _tenant_rows(rows)
    uses.loc[uses.decision_id.eq("shop-tenant-Daily"), "disposition"] = "review"
    with pytest.raises(ValueError, match=message):
        rule.compose_retail_rule(buildings, pois, formats, uses, links, parameters, AS_OF)


@pytest.mark.parametrize("change, message", [
    (lambda formats: formats.drop(columns="size_class"), "size_class"),
    (lambda formats: formats.assign(retail_format="newsstand"), "newsstand"),
    (lambda formats: formats.assign(size_class="outlet"), "outlet"),
    (lambda formats: formats.iloc[0:0], "kiosk"),
])
def test_invalid_format_table_fails_early(parameters, change, message):
    buildings, pois, formats = _frames({"id": "kiosk", "daily": 60.0, "format": "kiosk"})
    with pytest.raises(ValueError, match=message):
        rule.derive_retail_rule_decisions(buildings, pois, change(formats), set(), parameters, AS_OF)


def test_committed_parameters_cite_committed_sources(parameters):
    sources = set(pd.read_csv(EVIDENCE / "sources.csv", dtype=str, keep_default_na=False)["source_id"])
    assert set(parameters.source_ids.values()) <= sources
    assert set(parameters.format_sales_m2) == {"kiosk", "bakery_counter", "fuel_shop"}


def test_build_requires_the_map_shop_types_column_before_the_build_starts(tmp_path):
    """The review table needs map_shop_types; a format table without it must fail at once, not after the build."""
    from braunschweig.data import building_potential_corrections as corrections
    from scripts import prepare_building_potentials_2025 as cli
    from tests.test_year_end_2025_release import EVIDENCE

    formats = pd.read_csv(EVIDENCE / "retail_formats.csv", dtype=str, keep_default_na=False)
    formats.drop(columns=["map_shop_types"]).to_csv(tmp_path / "formats.csv", index=False)
    paths = {f"{cli.RETAIL_RULE}.formats": tmp_path / "formats.csv",
             f"{cli.RETAIL_RULE}.parameters": EVIDENCE / "retail_rule_parameters.json"}
    sources = cli._read_csv(EVIDENCE / "sources.csv", corrections.SOURCE_COLUMNS)
    uses = cli._read_csv(EVIDENCE / "site_uses.csv", corrections.USE_COLUMNS)
    with pytest.raises(ValueError, match="map_shop_types"):
        cli._derive_retail_rule(paths, None, None, sources, uses, None, "2025-12-31")
