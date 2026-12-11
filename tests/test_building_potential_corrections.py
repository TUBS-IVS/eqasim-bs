"""Regression coverage for the offline correction baseline intake."""
import hashlib
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pytest
from geopandas.testing import assert_geodataframe_equal
from shapely.geometry import Point, box

from braunschweig.data.building_potentials import SOURCE_TO_POTENTIAL


@pytest.fixture
def baseline_buildings():
    return gpd.GeoDataFrame(
        {
            "building_id": ["way/123", "DENIAL001"],
            "bosserhof_class": ["Retail", "School"],
            "label_en": ["Shop", "School"],
            "zone_no": [None, 42.0],
            "value_assumed": [0, 1],
            "floor_area_m2": [100.0, 65.0],
            "storeys": [1.0, 2.0],
            "supplier_note": ["keep", "also keep"],
            **{
                name: [float(i), float(i + 12)]
                for i, name in enumerate(SOURCE_TO_POTENTIAL, start=1)
            },
        },
        geometry=[box(600000, 5800000, 600010, 5800010), box(600020, 5800000, 600030, 5800010)],
        crs="EPSG:25832",
    )


def _write_baseline(tmp_path, raw, effective):
    delivery = tmp_path / "delivery.gpkg"
    release = tmp_path / "release.gpkg"
    raw.to_file(delivery, layer="buildings", index=False)
    gpd.GeoDataFrame(
        {"poi_id": ["node/3"]}, geometry=[Point(600005, 5800005)], crs=raw.crs
    ).to_file(delivery, layer="pois", index=False)
    gpd.GeoDataFrame(
        {"zone_no": [42]}, geometry=[box(600015, 5799990, 600040, 5800020)], crs=raw.crs
    ).to_file(delivery, layer="zones", index=False)
    effective.to_file(release, layer="buildings", index=False)
    return delivery, release


def _load_baseline(delivery, release):
    from braunschweig.data.building_potential_corrections import load_baseline

    return load_baseline(
        delivery,
        release,
        delivery_vintage="Synthetic delivery",
        effective_vintage="Synthetic 2025b",
    )


def test_empty_corrections_reproduce_effective_input(tmp_path, baseline_buildings):
    raw = baseline_buildings
    effective = raw.iloc[::-1].copy()
    effective.loc[effective["building_id"] == "way/123", "assigned_Workers"] = 91.0
    delivery, release = _write_baseline(tmp_path, raw, effective)

    baseline = _load_baseline(delivery, release)

    assert_geodataframe_equal(baseline.raw_buildings, raw.set_index("building_id").sort_index())
    assert_geodataframe_equal(
        baseline.effective_buildings, effective.set_index("building_id").sort_index()
    )
    pd.testing.assert_series_equal(
        baseline.source_to_internal_id,
        pd.Series(
            [0, 1],
            index=pd.Index(["DENIAL001", "way/123"], name="building_id"),
            name="internal_building_id",
            dtype="int64",
        ),
    )
    assert baseline.pois["poi_id"].tolist() == ["node/3"]
    assert baseline.zones["zone_no"].tolist() == [42]
    assert baseline.provenance == {
        "delivery": {
            "sha256": hashlib.sha256(delivery.read_bytes()).hexdigest(),
            "layers": {"buildings": 2, "pois": 1, "zones": 1},
            "vintage": "Synthetic delivery",
        },
        "effective": {
            "sha256": hashlib.sha256(release.read_bytes()).hexdigest(),
            "layers": {"buildings": 2},
            "vintage": "Synthetic 2025b",
        },
        "potential_columns": list(SOURCE_TO_POTENTIAL),
    }


@pytest.mark.parametrize(
    ("defect", "message"),
    [
        ("duplicate", "source building_id must be unique"),
        ("blank", "source building_id must contain non-empty strings"),
        ("crs", "expected EPSG:25832"),
        ("column", "missing columns.*assigned_Workers"),
        ("ids", "building IDs differ.*way/123.*way/456"),
    ],
)
def test_baseline_rejects_invalid_input(tmp_path, baseline_buildings, defect, message):
    raw = baseline_buildings
    effective = raw.copy()
    if defect == "duplicate":
        raw.loc[1, "building_id"] = "way/123"
    elif defect == "blank":
        effective.loc[0, "building_id"] = " "
    elif defect == "crs":
        effective = effective.to_crs("EPSG:4326")
    elif defect == "column":
        raw = raw.drop(columns="assigned_Workers")
    elif defect == "ids":
        effective.loc[0, "building_id"] = "way/456"
    delivery, release = _write_baseline(tmp_path, raw, effective)

    with pytest.raises(ValueError, match=message):
        _load_baseline(delivery, release)


DAILY = "assigned_Retail_Daily"


def _use(decision_id, site, value, **fields):
    return dict(decision_id=decision_id, site_id=site, branch_id="main", purpose=DAILY,
                valid_from="2025-01-01", valid_until="", observed_on="2025-12-01",
                quantity=str(value), unit="sales_m2", scope="tenant",
                method="measured", disposition="accepted", source_ids="doc",
                coverage="partial", old_component="", reason="") | fields


def _link(decision_id, building_id, share="1", match_basis="verified outline"):
    return dict(decision_id=decision_id, building_id=building_id, share=share, match_basis=match_basis)


def test_dated_site_decisions(baseline_buildings):
    from braunschweig.data.building_potential_corrections import apply_site_decisions

    buildings = baseline_buildings.set_index("building_id")
    buildings[DAILY] = 0.0
    uses = pd.DataFrame([
        _use("a", "bakery", 20, valid_until="2025-07-01"),
        _use("b", "bakery", 40, valid_from="2025-07-01"),
        _use("c", "market", 80),
        _use("d", "campus", 100, valid_from="2025-07"),
        _use("e", "bound", 500, method="upper_bound"),
        _use("f", "unknown", "", method="presence"),
    ])
    links = pd.DataFrame([
        _link("a", "way/123"), _link("b", "DENIAL001"),
        _link("c", "way/123"),
        _link("d", "way/123", "0.25"), _link("d", "DENIAL001", "0.75"),
        _link("e", "DENIAL001"), _link("f", "way/123"),
    ])
    june, _ = apply_site_decisions(buildings, uses, links, "2025-06-30")
    july, ledger = apply_site_decisions(buildings, uses, links, "2025-07-01")
    august, _ = apply_site_decisions(buildings, uses, links, "2025-08-01")
    assert june[DAILY].tolist() == [100, 0]
    assert july[DAILY].tolist() == [80, 40]
    assert august[DAILY].tolist() == [105, 115]
    assert set(ledger.loc[ledger.status == "unresolved", "decision_id"]) == {"d", "e", "f"}
    assert set(ledger.loc[ledger.decision_id == "c", "status"]) == {"estimated"}
    overlap = pd.concat([uses, pd.DataFrame([_use("g", "market", 80)])], ignore_index=True)
    with pytest.raises(ValueError, match="overlap"):
        apply_site_decisions(buildings, overlap, links, "2025-08-01")
    duplicate = pd.concat([links, pd.DataFrame([_link("c", "way/123", match_basis="duplicate node")])])
    with pytest.raises(ValueError, match="duplicate"):
        apply_site_decisions(buildings, uses, duplicate, "2025-08-01")

    buildings.loc["way/123", DAILY] = 100
    tenant = pd.DataFrame([_use("a", "bakery", 35)])
    tenant_link = links[links.decision_id == "a"]
    carried, open_case = apply_site_decisions(buildings, tenant, tenant_link, "2025-06-30")
    assert carried.at["way/123", DAILY] == 100
    assert open_case.status.tolist() == ["unresolved"]
    tenant = tenant.assign(old_component="20", old_component_source_ids="old-doc")
    component, reviewed = apply_site_decisions(buildings, tenant, tenant_link, "2025-06-30")
    assert component.at["way/123", DAILY] == 115
    assert reviewed.old_component_source_ids.tolist() == ["old-doc"]


def test_distribution_separates_total_and_allocation(baseline_buildings):
    from braunschweig.data.building_potential_corrections import distribution_review

    old = baseline_buildings.set_index("building_id")
    old = pd.concat([old, old.loc[["way/123"]].rename(index={"way/123": "third"}),
                     old.loc[["way/123"]].rename(index={"way/123": "omitted"}),
                     old.loc[["way/123"]].rename(index={"way/123": "large"}),
                     old.loc[["way/123"]].rename(index={"way/123": "transfer"})])
    old["zone_no"] = [42, 42, 43, 42, 44, 43]
    old[DAILY] = [90., 10., 0., 0., 200., 5.]
    new = old.copy()
    new[DAILY] = [10., 90., 0., 0., 200., 5.]
    new.loc["transfer", "zone_no"] = 44
    old.loc["third", DAILY] = 7
    new = pd.concat([new.drop(index="third"), new.loc[["omitted"]].rename(index={"omitted": "new"})])
    new.loc["new", DAILY] = 3
    zones = pd.DataFrame({"NO": [42, 43, 44], "target_Retail_Daily": [150., 5., 200.]})
    evidence = pd.DataFrame([
        dict(zone_no="42", purpose=DAILY, source_ids="doc", reference_date="2025-12-31",
             unit="sales_m2", reference_kind="complete", quantity="100",
             allocation_coverage="partial", scope="traffic zone", note="Oversized historical control"),
        dict(zone_no="44", purpose=DAILY, source_ids="doc", reference_date="2025-12-31",
             unit="sales_m2", reference_kind="complete", quantity="205",
             allocation_coverage="complete", scope="traffic zone", note="Verified large destination"),
    ])
    trace = pd.DataFrame([
        dict(trace_id="t", site_id="moving", source_ids="doc", old_zone="43", new_zone="44",
             old_building_id="transfer", new_building_id="transfer", old_purpose=DAILY,
             new_purpose=DAILY, quantity="5", unit="sales_m2", basis="documented relocation"),
    ])
    uses = pd.DataFrame([
        _use("a", "first", 10, scope="building", coverage="complete"),
        _use("b", "second", 90, scope="building", coverage="complete"),
        _use("c", "omitted store", "", method="presence"),
        _use("d", "unmatched store", "", method="presence"),
        _use("e", "unknown location", "", method="presence"),
    ])
    links = pd.DataFrame([_link("a", "way/123"), _link("b", "DENIAL001"), _link("c", "omitted"),
                          _link("d", "", "", "address only") | {"zone_no": "43"}]).fillna("")
    from braunschweig.data.building_potential_corrections import apply_site_decisions
    _, decisions = apply_site_decisions(old, uses, links, "2025-12-31")
    cells, allocations = distribution_review(
        zones, old, old, new, decisions, references=evidence, transfers=trace, as_of="2025-12-31",
    )
    retail = cells[cells.purpose == DAILY].set_index("zone_no")
    cell = retail.loc["42"]
    assert len(cells) == 4 * len(SOURCE_TO_POTENTIAL)
    assert (cell.baseline_sum, cell.candidate_sum, cell.gross_gain, cell.gross_loss) == (100, 103, 83, 80)
    cell_shift = allocations.loc[(allocations.zone_no == "42") & (allocations.decision_ids.isin(["a", "b"]))]
    assert set(zip(cell_shift.building_id, cell_shift.gain, cell_shift.loss)) == {
        ("way/123", 0, 80), ("DENIAL001", 80, 0),
    }
    assert cell.baseline_total_verdict == "matches_reference"
    assert cell.allocation_verdict == "changed_partial"
    assert cell.historical_control == 150
    assert retail.loc["43", "baseline_total_verdict"] == "unresolved"
    assert retail.loc["44", "candidate_total_verdict"] == "matches_reference"
    assert retail.loc["43", "gross_loss"] == 12
    assert retail.loc["43", "unmatched_links"] == 1
    assert pd.isna(retail.loc["43", "reviewed_subtotal"])
    assert allocations.loc[allocations.decision_ids.eq("e"), "zone_no"].tolist() == [""]
    assert retail.loc["44", "gross_gain"] == 5
    assert set(allocations.loc[(allocations.zone_no == "42") & (allocations.purpose == DAILY),
                               "site_ids"].dropna()) == {"first", "second", "omitted store"}
    added = allocations.loc[allocations.building_id.eq("new") & allocations.purpose.eq(DAILY)].iloc[0]
    assert (added.gain, added.new_share) == (3, 3 / 103)
    assert set(allocations.loc[allocations.trace_ids == "t", "zone_no"]) == {"43", "44"}
    assert "large" in allocations.loc[allocations.zone_no == "44", "building_id"].tolist()

    # With the extra footprint's weight removed, the two documented edits cancel in the zone total.
    new.loc["new", DAILY] = 0
    cells, _ = distribution_review(zones, old, old, new, decisions, references=evidence,
                                   transfers=trace, as_of="2025-12-31")
    unchanged_total = cells.loc[cells.zone_no.eq("42") & cells.purpose.eq(DAILY)].iloc[0]
    assert (unchanged_total.delta, unchanged_total.gross_gain, unchanged_total.gross_loss) == (0, 80, 80)
    assert unchanged_total.candidate_total_verdict == "matches_reference"
    assert unchanged_total.allocation_verdict == "changed_partial"


def test_repeated_build(tmp_path, baseline_buildings, monkeypatch):
    import json
    from scripts import prepare_building_potentials_2025 as cli

    raw = baseline_buildings
    effective = raw.copy()
    effective.loc[0, "assigned_Workers"] = 91.0
    delivery, release = _write_baseline(tmp_path, raw, effective)
    pd.DataFrame([dict(source_id="doc", publisher="Fixture", document="Survey v1", record="page 1",
                       locator="licensed:fixture", retrieved_on="2025-12-31", sha256="")]).to_csv(
                           tmp_path / "sources.csv", index=False)
    pd.DataFrame([_use("a", "shop", 10, scope="building", coverage="complete")]).to_csv(
        tmp_path / "site_uses.csv", index=False)
    pd.DataFrame([_link("a", "way/123")]).to_csv(tmp_path / "site_buildings.csv", index=False)
    manifest = tmp_path / "inputs.json"
    manifest.write_text(json.dumps({
        "version": 1, "delivery": {"path": delivery.name, "vintage": "fixture raw"},
        "effective": {"path": release.name, "vintage": "fixture calibrated"},
        "sources": "sources.csv", "site_uses": "site_uses.csv", "site_buildings": "site_buildings.csv",
        "statistical_references": {"school": "fixture school", "work": "fixture work",
                                   "childcare": "fixture childcare"},
    }), encoding="utf-8")

    def build(out):
        return cli.main(["--as-of", "2025-12-31", "--release-id", "fixture", "--manifest",
                         str(manifest), "--out-dir", str(out)])

    first, second = tmp_path / "first", tmp_path / "second"
    assert build(first) == 0
    write = cli._write_candidate
    with monkeypatch.context() as patch:
        def fail_write(*args, **kwargs):
            write(*args, **kwargs)
            raise OSError("interrupted write")

        patch.setattr(cli, "_write_candidate", fail_write)
        with pytest.raises(OSError, match="interrupted write"):
            build(second)
    assert not second.exists()
    assert not list(tmp_path.glob(".second.*"))
    assert build(second) == 0
    with pytest.raises(FileExistsError):
        build(first)
    outputs = [json.loads((out / "release.json").read_text()) for out in (first, second)]
    assert outputs[0]["logical_sha256"] == outputs[1]["logical_sha256"]
    basis = outputs[0]["input_sha256_basis"]
    assert basis["sources"] == basis["site_uses"] == basis["manifest"] == cli.TEXT_BASIS
    assert basis["delivery"] == basis["effective"] == cli.BYTES_BASIS
    assert set(basis) == set(outputs[0]["input_sha256"])
    assert outputs[0]["files"]["building_potentials.gpkg"]["sha256"] == hashlib.sha256(
        (first / "building_potentials.gpkg").read_bytes()
    ).hexdigest()
    a, b = [gpd.read_file(out / "building_potentials.gpkg", layer="buildings") for out in (first, second)]
    assert_geodataframe_equal(a, b)
    edited = a.set_index("building_id").loc["way/123"]
    assert edited[DAILY] == 10
    assert edited["assigned_Workers"] == 91
    for name in ("sources.csv", "decisions.csv", "building_purpose_review.csv",
                 "zone_purpose_review.csv", "allocation_review.csv"):
        assert (first / name).read_bytes() == (second / name).read_bytes()

def test_retail_units_periods_and_tenants(baseline_buildings):
    from braunschweig.data.building_potential_corrections import apply_site_decisions

    uses, links = _evidence_table("site_uses.csv"), _evidence_table("site_buildings.csv")
    buildings = baseline_buildings.copy()
    buildings["building_id"] = ["way/1384432873", "way/1433694819"]
    buildings = buildings.set_index("building_id")
    buildings[DAILY] = 0.0
    links = links[links.building_id.isin(buildings.index)]
    uses = uses[uses.decision_id.isin(links.decision_id)]
    for date, expected in [
        ("2025-05-07", [0, 0]), ("2025-05-08", [1150, 0]),
        ("2025-09-24", [1150, 0]), ("2025-09-25", [1150, 750]),
    ]:
        candidate, _ = apply_site_decisions(buildings, uses, links, date)
        assert candidate[DAILY].tolist() == expected
        pd.testing.assert_series_equal(candidate["assigned_Retail_Non_Daily"],
                                       buildings["assigned_Retail_Non_Daily"])

def test_retail_zone_reconciliation(baseline_buildings):
    from braunschweig.data.building_potential_corrections import apply_site_decisions, distribution_review

    old = baseline_buildings.set_index("building_id")
    old["zone_no"] = [42, 43]
    old[DAILY] = [100.0, 0.0]
    uses = pd.DataFrame([
        _use("resize", "market", 20, old_component="60", old_component_source_ids="poi"),
        _use("open", "new market", 25, valid_from="2025-09-25", method="estimated"),
        _use("annex", "extension", 250, method="change"),
        _use("centre", "centre rent", 600, method="upper_bound", unit="lettable_m2"),
    ])
    links = pd.DataFrame([_link("resize", "way/123"), _link("open", "DENIAL001"),
                          _link("annex", "way/123"), _link("centre", "DENIAL001")])
    new, ledger = apply_site_decisions(old, uses, links, "2025-12-31")
    assert set(ledger.loc[ledger.status == "unresolved", "decision_id"]) == {"annex", "centre"}
    zones = pd.DataFrame({"NO": [42, 43], "target_Retail_Daily": [110.0, 0.0]})
    cells, _ = distribution_review(zones, old, old, new, ledger, as_of="2025-12-31")
    retail = cells[cells.purpose == DAILY].set_index("zone_no")
    assert retail.loc["42", ["baseline_minus_historical", "delta", "candidate_minus_historical"]].tolist() == [-10, -40, -50]
    assert retail.loc[["42", "43", "unzoned"], "candidate_sum"].tolist() == [60, 25, 0]
    assert retail.candidate_sum.sum() == 85
    assert cells.loc[cells.purpose == "value_errands", "historical_control"].isna().all()


def test_education_site_scopes(baseline_buildings):
    """Allocate each institution once, including separate institutions at one address."""
    from braunschweig.data.building_potential_corrections import apply_site_decisions

    reviewed = _evidence_table("site_uses.csv").merge(_evidence_table("site_buildings.csv"), on="decision_id")
    reviewed = reviewed[reviewed.decision_id.str.startswith("lsn-abs_")]
    assert reviewed["site_id"].is_unique
    sassenburg = reviewed[reviewed.zone_no.str.startswith("3151025")]
    assert dict(zip(sassenburg.site_id, sassenburg.quantity.astype(float))) == {
        "abs_34009": 140, "abs_34010": 218, "abs_34034": 218,
    }

    buildings = baseline_buildings.set_index("building_id")
    school = dict(purpose="assigned_School", unit="pupils", coverage="complete", scope="site")
    nursery = dict(purpose="assigned_Kindergarten", unit="childcare_places",
                   coverage="complete", scope="site")
    uses = pd.DataFrame([
        _use("a", "split-school", 100, **school),
        _use("b", "second-institution", 30, **school),
        _use("c", "uncertain-school", 200, disposition="review", **school),
        _use("d", "municipal-nursery", 60, **nursery),
        _use("e", "independent-provider", 25, **nursery),
    ])
    links = pd.DataFrame([
        _link("a", "way/123", "0.4"), _link("a", "DENIAL001", "0.6"),
        _link("b", "way/123"), _link("c", "", "", "conflicting footprints"),
        _link("d", "way/123"), _link("e", "DENIAL001"),
    ])
    result, ledger = apply_site_decisions(buildings, uses, links, "2025-12-31")
    assert result.assigned_School.tolist() == [70, 60]
    assert result.assigned_Kindergarten.tolist() == [60, 25]
    assert ledger.loc[ledger.decision_id.eq("c"), "status"].tolist() == ["unresolved"]

def test_multiuse_periods_and_consumer_scope(baseline_buildings):
    from braunschweig.data.building_potential_corrections import apply_site_decisions

    # The venue decisions of this check; later decisions on the same buildings (a retail estimate,
    # an errands weight) have their own checks.
    venue_decisions = {"stadthalle-assigned_Leisure", "stadthalle-value_business", "stadthalle-value_meetup",
                       "phaeno-closure", "mosaik-old"}
    uses, links = _evidence_table("site_uses.csv"), _evidence_table("site_buildings.csv")
    uses = uses[uses.decision_id.isin(venue_decisions)]
    links = links[links.decision_id.isin(venue_decisions)]
    buildings = pd.concat([baseline_buildings.iloc[[0]]] * 4, ignore_index=True)
    buildings["building_id"] = [
        "DENIAL01000051AX", "DENIAL9100005Mr5", "DENIAL0500003Dte", "DENIAL8400008moZ"]
    buildings = buildings.set_index("building_id")
    for field in ("assigned_Leisure", "value_meetup", "value_business", "value_errands"):
        buildings[field] = 15.0
    links = links[links.building_id.isin(buildings.index)]
    uses = uses[uses.decision_id.isin(links.decision_id)]
    for day, museum in [("01-01", 15), ("10-26", 15), ("10-27", 0), ("12-12", 0),
                        ("12-13", 15), ("12-31", 15)]:
        result, decisions = apply_site_decisions(buildings, uses, links, "2025-" + day)
        assert result.iloc[0][["assigned_Leisure", "value_meetup", "value_business"]].tolist() == [0]*3
        assert result.iloc[1].assigned_Leisure == museum
        assert result.iloc[2].value_errands == 15
        assert result.iloc[3].assigned_Leisure == 0
        pd.testing.assert_series_equal(result["assigned_Workers"], buildings["assigned_Workers"])


EVIDENCE = Path(__file__).resolve().parents[1] / "eqasim-data/data/braunschweig/buildings/corrections_2025"


def _evidence_table(name):
    return pd.read_csv(EVIDENCE / name, dtype=str, keep_default_na=False)


def test_merge_pin_updates_replaces_appends_and_refuses():
    from braunschweig.data.building_potential_corrections import merge_pin_updates

    pinned = pd.DataFrame({"site_id": ["a", "b", "c"], "headcount": [10.0, 20.0, 30.0], "note": ["x", "y", "z"]})
    updates = pd.DataFrame({"site_id": ["b", "d"], "headcount": [25.0, 40.0], "note": ["new b", "new d"]})
    merged = merge_pin_updates(pinned, updates)
    assert merged["site_id"].tolist() == ["a", "b", "c", "d"]
    assert merged["headcount"].tolist() == [10.0, 25.0, 30.0, 40.0]
    assert merged["note"].tolist() == ["x", "new b", "z", "new d"]
    assert list(merged.columns) == list(pinned.columns)
    assert pinned["headcount"].tolist() == [10.0, 20.0, 30.0], "the input table must not change"
    assert merge_pin_updates(pinned, updates.iloc[0:0]).equals(pinned)
    with pytest.raises(ValueError, match="outside the pinned-sites schema.*extra"):
        merge_pin_updates(pinned, updates.assign(extra=1))
    with pytest.raises(ValueError, match="duplicate site_id.*b"):
        merge_pin_updates(pinned, pd.concat([updates, updates.iloc[[0]]]))
    with pytest.raises(ValueError, match="lacks columns.*note"):
        merge_pin_updates(pinned, updates.drop(columns="note"))


def test_every_committed_decision_names_existing_sources():
    sources = _evidence_table("sources.csv")
    assert sources["source_id"].is_unique
    known = set(sources["source_id"])
    for name in ("site_uses.csv", "zone_references.csv", "transfers.csv"):
        table = _evidence_table(name)
        for column in ("source_ids", "old_component_source_ids"):
            if column in table:
                used = {part for value in table[column] for part in value.split("|") if part}
                assert used <= known, f"{name} {column}: unknown {sorted(used - known)}"
    uses, links = _evidence_table("site_uses.csv"), _evidence_table("site_buildings.csv")
    assert uses["decision_id"].is_unique
    assert set(links["decision_id"]) == set(uses["decision_id"]), "links and decisions must match one to one"


def test_no_source_points_to_a_local_file_except_the_delivery():
    sources = _evidence_table("sources.csv")
    local = sources[sources["locator"].str.startswith("local:")]
    assert local["source_id"].tolist() == ["delivery-pois"]


def test_text_inputs_hash_the_same_with_crlf_or_lf_line_endings(tmp_path):
    """A Windows checkout holds CRLF (or a mix) where git stores LF; the recorded digest must not differ."""
    from scripts import prepare_building_potentials_2025 as cli

    lf, crlf, mixed = tmp_path / "lf.csv", tmp_path / "crlf.csv", tmp_path / "mixed.csv"
    lf.write_bytes(b"a,b\n1,2\n3,4\n")
    crlf.write_bytes(b"a,b\r\n1,2\r\n3,4\r\n")
    mixed.write_bytes(b"a,b\r\n1,2\n3,4\r\n")
    digests, bases = cli._input_digests({"lf": lf, "crlf": crlf, "mixed": mixed})
    assert digests["lf"] == digests["crlf"] == digests["mixed"]
    assert digests["lf"] == hashlib.sha256(lf.read_bytes()).hexdigest()
    assert set(bases.values()) == {cli.TEXT_BASIS}
    # A binary input is hashed as it is on disk, even where it happens to contain a CRLF pair.
    binary = tmp_path / "x.gpkg"
    binary.write_bytes(b"\x00\r\n\x01")
    digest, basis = cli._input_digest(binary)
    assert digest == hashlib.sha256(binary.read_bytes()).hexdigest()
    assert basis == cli.BYTES_BASIS
