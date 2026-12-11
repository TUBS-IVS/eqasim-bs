"""The committed 2025 evidence set rebuilds the reviewed release r06 (data-gated).

The tests need the gitignored local inputs: the supplier delivery, the 2025b release, the workplace
control inputs and the reviewed release r06 of the evidence set before this one (the retail-rule checks
also the r05 retail review). They are looked up in the environment variable EQASIM_BS_BUILDINGS_CHECKOUT
(a checkout root), then in this checkout, then in the main checkout of the same git repository (a worktree
has no gitignored data). Without them the data-gated tests skip with the missing path in the reason.

Two builds run once per module, about 50 s each: the committed manifest (with the retail plausibility
rule of ADR-0231) and the same manifest without its ``retail_rule`` entry (the rule switched off). The
off build must reproduce r06 outside the 296 rule cells and the cells of the decisions added after r06;
the on build must differ from it only in the cells the rule decides or where a rule decision supersedes a
ring removal.
"""
import getpass
import json
import logging
import os
import re
import subprocess
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest

from braunschweig.data import retail_plausibility as retail_rule
from braunschweig.data.building_potential_corrections import merge_pin_updates
from braunschweig.data.building_potentials import SOURCE_TO_POTENTIAL
from scripts import prepare_building_potentials_2025 as cli
from scripts import prepare_workplace_potentials as workplace

LOGGER = logging.getLogger(__name__)
REPO = Path(__file__).resolve().parents[1]
EVIDENCE = REPO / "eqasim-data/data/braunschweig/buildings/corrections_2025"
DELIVERY = "eqasim-data/data/braunschweig/buildings/08_redistribution.gpkg"
R06 = "scratch/building-potentials-all-r06"
R05_REVIEW = "scratch/building-potentials-regional-r05/building-review.csv"
CHECKOUT_VARIABLE = "EQASIM_BS_BUILDINGS_CHECKOUT"
AS_OF = "2025-12-31"
RULE_PREFIX = "regional-r05-"
TOLERANCE = 1e-8
DAILY, NON_DAILY = retail_rule.DAILY_FIELD, retail_rule.NON_DAILY_FIELD


def _checkouts():
    candidates = []
    if os.environ.get(CHECKOUT_VARIABLE):
        candidates.append(Path(os.environ[CHECKOUT_VARIABLE]))
    candidates.append(REPO)
    common = subprocess.run(["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=REPO,
                            capture_output=True, text=True)
    if common.returncode == 0 and common.stdout.strip():
        candidates.append(Path(common.stdout.strip()).parent)
    return candidates


def _local_checkout():
    """The first checkout that holds the delivery and release r06, else a skip with the reason."""
    for root in _checkouts():
        if (root / DELIVERY).is_file() and (root / R06 / "release/building_potentials.gpkg").is_file():
            return root
    pytest.skip(f"local inputs missing ({DELIVERY} and {R06}/release/building_potentials.gpkg); set "
                f"{CHECKOUT_VARIABLE} to a checkout root that holds them")


class _Records(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.records = []

    def emit(self, record):
        self.records.append(record)


def _build(checkout, work, *, with_rule):
    """Build from the committed manifest (data-file paths into the local checkout); return the release
    folder and the log records of the build."""
    manifest = cli.localize_manifest(EVIDENCE / "manifest.portable.json", evidence_dir=EVIDENCE,
                                     data_checkout=checkout)
    if not with_rule:
        del manifest[cli.RETAIL_RULE]
    path = work / "manifest.json"
    path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    root, handler = logging.getLogger(), _Records()
    level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    try:
        out = cli.build_release(path, AS_OF, "test-year-end", work / "release")
    finally:
        root.removeHandler(handler)
        root.setLevel(level)
    return out, handler.records


def _buildings(out):
    return gpd.read_file(out / "building_potentials.gpkg", layer="buildings").set_index("building_id")


@pytest.fixture(scope="module")
def checkout():
    return _local_checkout()


@pytest.fixture(scope="module")
def release(checkout, tmp_path_factory):
    return _build(checkout, tmp_path_factory.mktemp("year_end"), with_rule=True)[0]


@pytest.fixture(scope="module")
def built(release):
    return _buildings(release)


@pytest.fixture(scope="module")
def release_without_rule(checkout, tmp_path_factory):
    return _build(checkout, tmp_path_factory.mktemp("year_end_off"), with_rule=False)


@pytest.fixture(scope="module")
def review(release):
    return pd.read_csv(release / cli.RETAIL_REVIEW, dtype={"building_id": str, "zone_no": str},
                       keep_default_na=False, na_values=[""]).set_index("building_id")


def _rule_pairs(checkout):
    """The (building, purpose) pairs of the r05 rule rows that this evidence set no longer carries."""
    uses = pd.read_csv(checkout / R06 / "site_uses.csv", dtype=str, keep_default_na=False)
    links = pd.read_csv(checkout / R06 / "site_buildings.csv", dtype=str, keep_default_na=False)
    kept = set(pd.read_csv(EVIDENCE / "site_uses.csv", dtype=str, keep_default_na=False)["decision_id"])
    dropped = uses[uses["decision_id"].str.startswith(RULE_PREFIX) & ~uses["decision_id"].isin(kept)]
    pairs = dropped.merge(links, on="decision_id")[["building_id", "purpose"]]
    return set(pairs.itertuples(index=False, name=None)), len(dropped)


def test_release_json_names_no_absolute_local_path(release):
    """A localized manifest holds absolute paths; the release must record its inputs by name and digest."""
    text = (release / "release.json").read_text(encoding="utf-8")
    assert re.search(r"[A-Za-z]:[\\/]|\\\\|\"/(?:Users|home|mnt|c)/", text) is None
    for name in {getpass.getuser(), Path.home().name}:
        assert name.lower() not in text.lower()
    work = json.loads(text)["workplace"]
    assert all(set(work[key]) == {"file", "sha256"} for key in cli.WORK_FILES)


def test_workplace_release_json_names_no_staging_directory(release):
    """The merged pin table is staged and renamed with the release: the workplace release records its final
    path (a staging path would no longer exist), never a '.<release id>.<random>' temporary directory."""
    text = (release / "workplace" / "release.json").read_text(encoding="utf-8")
    inputs = json.loads(text)["inputs"]
    assert "/.test-year-end." not in text and "\\.test-year-end." not in text
    assert inputs["pinned_sites"]["path"] == "pinned_sites_reviewed.csv"
    assert inputs["potentials"]["path"] == "workplace_input.gpkg"



def test_committed_evidence_reproduces_r06_outside_the_rule_rows_and_later_decisions(checkout, release_without_rule):
    """Without the rule, the build equals r06 in every cell except the 296 cells of the dropped r05 rule rows,
    the cells of the decisions added after r06 and the one added footprint."""
    built = _buildings(release_without_rule[0])
    expected = gpd.read_file(checkout / R06 / "release/building_potentials.gpkg",
                             layer="buildings").set_index("building_id")
    # Decisions and footprints added after r06 (Task 3b of #748) change their own cells and one building.
    added = set(built.index) - set(expected.index)
    assert added == set(gpd.read_file(EVIDENCE / "footprints.gpkg", layer="buildings")["building_id"])
    built, expected = built.drop(index=list(added)), expected.loc[built.index.difference(list(added))]
    built = built.loc[expected.index]
    uses = pd.read_csv(EVIDENCE / "site_uses.csv", dtype=str, keep_default_na=False)
    links = pd.read_csv(EVIDENCE / "site_buildings.csv", dtype=str, keep_default_na=False)
    new_ids = _new_decision_ids(checkout)
    new_pairs = uses[uses["decision_id"].isin(new_ids)].merge(links, on="decision_id")[["building_id", "purpose"]]
    pairs, rows = _rule_pairs(checkout)
    assert rows == 296, "the evidence set must drop exactly the 296 r05 rule rows"
    rule_cells = pd.DataFrame(False, index=built.index, columns=list(SOURCE_TO_POTENTIAL))
    for building, purpose in pairs:
        rule_cells.loc[building, purpose] = True
    assert rule_cells.to_numpy().sum() == len(pairs) > 0
    for building, purpose in new_pairs.itertuples(index=False, name=None):
        if building in rule_cells.index:
            rule_cells.loc[building, purpose] = True
    for field in SOURCE_TO_POTENTIAL:
        keep = ~rule_cells[field].to_numpy()
        difference = np.abs(built[field].to_numpy()[keep] - expected[field].to_numpy()[keep])
        assert difference.max() <= TOLERANCE, (
            f"{field}: {int((difference > TOLERANCE).sum())} buildings differ from r06, "
            f"first {built.index[keep][difference > TOLERANCE][:5].tolist()}")


def test_build_without_the_rule_leaves_no_trace(release_without_rule):
    out, records = release_without_rule
    assert not (out / cli.RETAIL_REVIEW).exists() and not (out / cli.RETAIL_LARGE_CHANGES).exists()
    assert cli.RETAIL_RULE not in json.loads((out / "release.json").read_text(encoding="utf-8"))
    decisions = pd.read_csv(out / "decisions.csv", dtype=str, keep_default_na=False)
    assert not decisions["decision_id"].str.startswith(retail_rule.DECISION_PREFIX).any()
    assert not [record for record in records if record.name == retail_rule.LOGGER.name
                or "retail rule" in record.getMessage().lower()]


def test_rule_changes_only_the_cells_it_decides(release, built, release_without_rule):
    without = _buildings(release_without_rule[0]).loc[built.index]
    decisions = pd.read_csv(release / "decisions.csv", dtype=str, keep_default_na=False)
    decided = decisions[decisions["decision_id"].str.startswith(retail_rule.DECISION_PREFIX)]
    assert len(decided) > 0 and decided["status"].eq("estimated").all()
    cells = pd.DataFrame(False, index=built.index, columns=list(SOURCE_TO_POTENTIAL))
    for row in decided.itertuples():
        cells.loc[row.building_id, row.purpose] = True
        assert built.at[row.building_id, row.purpose] == float(row.quantity)
    for field in SOURCE_TO_POTENTIAL:
        keep = ~cells[field].to_numpy()
        difference = np.abs(built[field].to_numpy()[keep] - without[field].to_numpy()[keep])
        assert difference.max() <= TOLERANCE, (
            f"{field}: {int((difference > TOLERANCE).sum())} undecided buildings changed with the rule")


# Two Broitzem recipients exceed their occupied area only because of the sales area they received from another
# zone. Owner decision 5 (take the moved component off) takes precedence over r05's area estimate: after the
# removal both fit into their occupied area and are carried (ADR-0231, "Differences to the r05 review").
R05_SUPERSEDED_BY_RING_REMOVAL = ("DENIAL0100003v1d", "DENIAL010000d2LM")


def test_rule_reproduces_the_r05_rule_values(checkout, release, built, review):
    """The fields r05's rule set (format estimate: daily; area estimate: both) equal r05; a field r05's rule did not
    set equals r05's value minus the ring removal applied on it (owner decision 5; 0 where none)."""
    path = checkout / R05_REVIEW
    if not path.is_file():
        pytest.skip(f"local input missing: {R05_REVIEW}")
    r05 = pd.read_csv(path, low_memory=False).set_index("building_id")
    r05 = r05[r05["action"].isin(["format estimate", "area estimate"])]
    assert len(r05) == 291
    assert r05.loc[list(R05_SUPERSEDED_BY_RING_REMOVAL), "action"].eq("area estimate").all()
    assert review.loc[list(R05_SUPERSEDED_BY_RING_REMOVAL), "action"].eq("carried").all()
    r05 = r05.drop(index=list(R05_SUPERSEDED_BY_RING_REMOVAL))
    decisions = pd.read_csv(release / "decisions.csv", dtype=str, keep_default_na=False)
    applied = decisions[decisions["decision_id"].str.startswith(RING_PREFIX) & decisions["status"].eq("estimated")]
    removed = applied.set_index(["building_id", "purpose"])["old_component"].astype(float)
    for field, column in ((DAILY, "daily_r05"), (NON_DAILY, "non_daily_r05")):
        set_by_r05 = r05["action"].eq("area estimate") | (field == DAILY)
        component = pd.Series([removed.get((building, field), 0.0) for building in r05.index], index=r05.index)
        assert not component[set_by_r05].gt(0).any(), f"{field}: a removal stays on a field the rule decides"
        expected = r05[column] - component.where(~set_by_r05, 0.0)
        difference = (built.loc[r05.index, field] - expected).abs()
        assert difference.max() <= 0.01, f"{field}: {difference.gt(0.01).sum()} buildings differ from r05, " \
                                         f"first {difference.index[difference.gt(0.01)][:5].tolist()}"
        LOGGER.info("r05 %s: %d fields set by r05's rule, %d not set, %d of them with an applied ring removal",
                    field, int(set_by_r05.sum()), int((~set_by_r05).sum()), int(component[~set_by_r05].gt(0).sum()))


def test_confirmed_centres_keep_their_values(built, review):
    city_galerie, schloss_arkaden = "DENIAL9100005MxH", "DENIAL0100005xF6"  # Porschestrasse 45, Wolfsburg
    assert review.at[city_galerie, "size_class"] == "shopping_centre"
    # The rule carries both. The City-Galerie's daily value is the delivered one minus the component it received
    # from another zone (owner decision 5); the published centre figure is no decision on that field.
    for building in (city_galerie, schloss_arkaden):
        row = review.loc[building]
        assert row.action == "carried"
        # The CSV reader of pandas parses floats to within a few units in the last place.
        assert (built.at[building, DAILY], built.at[building, NON_DAILY]) == pytest.approx(
            (row.daily_before_m2, row.non_daily_before_m2), abs=TOLERANCE)


def test_no_replaced_building_exceeds_its_occupied_area_after_the_rule(built, review):
    replaced = review.index[review["action"].eq("replaced_above_occupied")]
    assert len(replaced) > 0
    occupied = np.minimum(built.loc[replaced, "occupied_m2"], built.loc[replaced, "floor_area_m2"])
    total = built.loc[replaced, DAILY] + built.loc[replaced, NON_DAILY]
    over = total > occupied + retail_rule.AREA_TOLERANCE_M2
    assert not over.any(), f"{int(over.sum())} replaced buildings exceed their occupied area: " \
                           f"{over.index[over][:5].tolist()}"


def test_rule_report_on_real_data(release, built, review):
    summary = json.loads((release / "release.json").read_text(encoding="utf-8"))[cli.RETAIL_RULE]
    actions = review["action"]
    assert {action: entry["buildings"] for action, entry in summary["actions"].items()} \
        == {action: int(actions.eq(action).sum()) for action in retail_rule.ACTIONS}
    before = review.daily_before_m2 + review.non_daily_before_m2
    assert summary["retail_before_m2"] == pytest.approx(before.sum())
    replaced = review[actions.eq("replaced_above_occupied")]
    assert summary["estimate_basis"] == replaced["basis_kind"].value_counts().reindex(
        ["retail_poi", "occupied_area"], fill_value=0).to_dict()
    # The primary basis works on real data: most replaced buildings that have retail POIs use them.
    assert summary["estimate_basis"]["retail_poi"] > 0
    with_pois = replaced[replaced["has_retail_poi"]]
    assert summary["estimate_basis_replaced_with_retail_pois"] == len(with_pois) > 0
    assert summary["estimate_basis_primary_share_with_retail_pois"] == pytest.approx(
        with_pois["basis_kind"].eq("retail_poi").mean())
    large = pd.read_csv(release / cli.RETAIL_LARGE_CHANGES, dtype={"building_id": str})
    assert len(large) == summary["large_changes"] and large["loss_m2"].gt(retail_rule.LARGE_CHANGE_M2).all()
    assert actions["DENIAL0100005yh8"] == "protected"  # Magni kiosk
    for building in ("DENIAL0600001z8i", "DENIAL0600001xQo", "DENIAL060000dxeK",  # Ahlumer Strasse 94, neighbours
                     "DENIAL0100003w2z", "DENIAL0100002avo"):  # tattoo studios, Lammer Heide 6
        assert actions[building] == "replaced_above_occupied", building
    district = review["zone_no"].map(lambda zone: zone.zfill(10)[:5])
    after = built.loc[review.index, DAILY] + built.loc[review.index, NON_DAILY]
    table = pd.DataFrame({"district": district, "before_m2": before, "after_m2": after,
                          "changed": (after - before).abs().gt(0)}).groupby("district").agg(
        buildings=("before_m2", "size"), changed=("changed", "sum"), before_m2=("before_m2", "sum"),
        after_m2=("after_m2", "sum"))
    LOGGER.info("retail buildings and retail m2 per district before and after the rule:\n%s",
                table.round(0).to_string())
    assert table.buildings.sum() == len(review)


def test_merged_pins_equal_the_r06_reviewed_pins(checkout):
    pinned = workplace.read_pinned_sites(REPO / "eqasim-data/data/braunschweig/svb/workplace_pinned_sites.csv")
    updates = workplace.read_pinned_sites(EVIDENCE / "workplace-evidence/pin_updates.csv")
    merged = merge_pin_updates(pinned, updates)
    reviewed = workplace.read_pinned_sites(checkout / R06 / "reviewed-pins.csv")
    pd.testing.assert_frame_equal(
        merged.sort_values("site_id").reset_index(drop=True),
        reviewed.sort_values("site_id").reset_index(drop=True), check_dtype=False,
    )


def test_altewiek_galeria_and_injoy_values(built):
    daily, non_daily = DAILY, NON_DAILY
    assert built.at["DENIAL0100005yh8", daily] == 35  # Magni kiosk
    assert built.at["DENIAL0100005xLY", daily] == 30  # Kuhstrasse 32
    assert built.at["DENIAL0100005xEI", daily] == 20  # Magnikirchstrasse 1
    assert built.at["DENIAL0100005xIu", daily] == 35  # Am Magnitor 6
    assert built.at["DENIAL0100005y9O", non_daily] == 75  # Bohlweg 72: 30 + 45
    assert built.at["DENIAL0100005y9O", "assigned_Workers"] == 7  # residual premises of the former Galeria
    assert built.at["DENIAL9100009JQX", "value_sports"] == 650  # INJOY, successor of the closed period


# --- the mapped shops without weight and the components received from another zone (#748, Task 3b) ---

SHOP_LIST = "scratch/building-potentials-r06-second-review/mapped-shops-without-weight-r06.csv"
RESEARCH_VARIABLE = "EQASIM_BS_BUILDING_RESEARCH_DIR"
RING_RECIPIENTS = "task3/regional_ring_recipients.csv"
NOTE = REPO / "docs/codebase/notes/building-potential-corrections.md"
OPEN_RING = EVIDENCE / "ring_components_open.csv"
MAPPED_PREFIX, RING_PREFIX = "mapped-shop-", "ring-removal-"
LISTED_FEATURE = r"^\| `((?:node|way|relation)/\d+)` \|"


def _new_decision_ids(checkout):
    """The decisions of the committed evidence that r06 did not have (ids absent from the r06 inputs)."""
    r06 = pd.read_csv(checkout / R06 / "site_uses.csv", dtype=str, keep_default_na=False)
    committed = pd.read_csv(EVIDENCE / "site_uses.csv", dtype=str, keep_default_na=False)
    return set(committed["decision_id"]) - set(r06["decision_id"])


def _earlier_protected_pairs(checkout):
    """The (building, field) pairs of accepted decisions that existed before this task and replace a total.

    Tenant-partial decisions (``scope`` tenant, ``coverage`` partial) compose additively on one pair (each
    takes its old component off and adds its quantity), so a later tenant-partial decision may join them."""
    new = _new_decision_ids(checkout)
    uses = pd.read_csv(EVIDENCE / "site_uses.csv", dtype=str, keep_default_na=False)
    links = pd.read_csv(EVIDENCE / "site_buildings.csv", dtype=str, keep_default_na=False)
    tenant = uses["scope"].eq("tenant") & uses["coverage"].eq("partial")
    old = uses[uses["disposition"].eq("accepted") & ~uses["decision_id"].isin(new) & ~tenant]
    pairs = old.merge(links, on="decision_id")[["building_id", "purpose"]]
    return set(pairs.itertuples(index=False, name=None))


def test_missing_mapped_shops_are_decided_or_listed(checkout, release):
    path = checkout / SHOP_LIST
    if not path.is_file():
        pytest.skip(f"local input missing: {SHOP_LIST}")
    features = pd.read_csv(path, encoding="utf-8", encoding_errors="replace")
    assert len(features) == 80 and features["osm_feature"].is_unique
    decisions = pd.read_csv(release / "decisions.csv", dtype=str, keep_default_na=False)
    mapped = decisions[decisions["decision_id"].str.startswith(MAPPED_PREFIX)]
    assert mapped["status"].eq("estimated").all(), "every mapped-shop decision must apply"
    decided = set(mapped["site_id"])
    import re
    listed = set(re.findall(LISTED_FEATURE, NOTE.read_text(encoding="utf-8"), flags=re.MULTILINE))
    wanted = set(features["osm_feature"])
    assert decided <= wanted and decided.isdisjoint(listed), "a feature is either decided or listed"
    missing = wanted - decided - listed
    assert not missing, f"{len(missing)} features neither decided nor listed: {sorted(missing)[:5]}"
    assert not (listed - wanted), f"listed features not in the input list: {sorted(listed - wanted)[:5]}"
    # No new decision touches a pair that an earlier accepted total protects; a new decision may join an earlier
    # tenant-partial decision only as a tenant-partial decision (they compose additively), and then both apply.
    new = decisions[decisions["decision_id"].isin(_new_decision_ids(checkout))]
    pairs = set(new[["building_id", "purpose"]].itertuples(index=False, name=None))
    clash = pairs & _earlier_protected_pairs(checkout)
    assert not clash, f"new decisions touch protected pairs: {sorted(clash)[:5]}"
    earlier = decisions[~decisions["decision_id"].isin(_new_decision_ids(checkout)) & decisions["scope"].eq("tenant")
                        & decisions["status"].eq("estimated")]
    joined = new.merge(earlier[["building_id", "purpose"]].drop_duplicates(), on=["building_id", "purpose"])
    assert len(joined) > 0, "ALDI Kaestorf: a ring removal joins the earlier tenant decision"
    assert joined["scope"].eq("tenant").all() and joined["coverage"].eq("partial").all()
    assert joined["status"].eq("estimated").all()
    by_reason = pd.Series([r for r in re.findall(r"^\| `(?:node|way|relation)/\d+` \|[^|]*\|[^|]*\| ([^|]*) \|",
                                                 NOTE.read_text(encoding="utf-8"), flags=re.MULTILINE)])
    LOGGER.info("mapped shops: %d decided, %d open of %d; open by reason:\n%s", len(decided), len(listed),
                len(wanted), by_reason.str.replace(r"[\d.]+", "#", regex=True).value_counts().to_string())


def test_moved_zone_components_are_removed_once(checkout, release, built, review):
    """Every traced (building, field) pair carries one removal that the build either applied (value = delivered
    minus the component, floored at zero, composed additively with earlier tenant decisions) or dropped because
    a rule decision supersedes it (value = the rule's, listed in the review), unless it is listed open; the rule
    judges every removal building on its after-removal values."""
    research = os.environ.get(RESEARCH_VARIABLE)
    if not research or not (Path(research) / RING_RECIPIENTS).is_file():
        pytest.skip(f"set {RESEARCH_VARIABLE} to the research folder that holds {RING_RECIPIENTS}")
    ring = pd.read_csv(Path(research) / RING_RECIPIENTS)
    traced = ring.groupby(["recipient_building", "purpose"])["building_transfer"].sum()
    committed = pd.read_csv(EVIDENCE / "site_uses.csv", dtype=str, keep_default_na=False)
    committed = committed[committed["decision_id"].str.startswith(RING_PREFIX)].merge(
        pd.read_csv(EVIDENCE / "site_buildings.csv", dtype=str, keep_default_na=False), on="decision_id")
    assert not committed.duplicated(["building_id", "purpose"]).any(), "one removal per building and field"
    committed = committed.set_index(["building_id", "purpose"])
    open_pairs = pd.read_csv(OPEN_RING, dtype={"building_id": str})
    open_index = pd.MultiIndex.from_frame(open_pairs[["building_id", "purpose"]])
    assert open_pairs["reason"].ne("").all()
    assert set(traced.index) == set(committed.index) | set(open_index), "every traced pair is removed or open"
    assert not committed.index.isin(open_index).any(), "never both"
    for pair, component in committed["old_component"].astype(float).items():
        assert component == pytest.approx(traced[pair], abs=1e-9), pair
    # transfers.csv owns the Broitzem amounts: the removals copy them exactly.
    transfers = pd.read_csv(EVIDENCE / "transfers.csv", dtype=str, keep_default_na=False)
    for row in transfers.itertuples():
        assert committed.at[(row.new_building_id, row.new_purpose), "old_component"] == row.quantity

    decisions = pd.read_csv(release / "decisions.csv", dtype=str, keep_default_na=False)
    applied = decisions[decisions["decision_id"].str.startswith(RING_PREFIX)]
    assert applied["status"].eq("estimated").all()
    applied_index = pd.MultiIndex.from_frame(applied[["building_id", "purpose"]])
    delivered = pd.read_csv(release / "building_purpose_review.csv", low_memory=False).set_index(
        ["building_id", "purpose"])["effective_before"]
    columns = {DAILY: ("daily_ring_removal", "daily_before_m2"), NON_DAILY: ("non_daily_ring_removal", "non_daily_before_m2")}
    rule_values = decisions[decisions["decision_id"].str.startswith(retail_rule.DECISION_PREFIX)].set_index(
        ["building_id", "purpose"])["quantity"].astype(float)
    tenant = decisions[decisions["scope"].eq("tenant") & decisions["status"].eq("estimated")
                       & ~decisions["decision_id"].str.startswith(RING_PREFIX)]
    superseded = 0
    for pair, component in committed["old_component"].astype(float).items():
        building, field = pair
        outcome_column, before_column = columns[field]
        listed = review.at[building, outcome_column] if building in review.index else ""
        after_removal = max(0.0, delivered[pair] - component)
        if pair in applied_index:
            assert listed in ("", "applied"), pair
            earlier = tenant[(tenant["building_id"] == building) & (tenant["purpose"] == field)]
            expected = max(0.0, delivered[pair] - component - pd.to_numeric(earlier["old_component"], errors="coerce").fillna(0.0).sum()) \
                + earlier["quantity"].astype(float).sum()
            assert built.at[building, field] == pytest.approx(expected, abs=1e-8), pair
        else:
            superseded += 1
            assert listed == retail_rule.RING_SUPERSEDED, pair
            assert built.at[building, field] == rule_values[pair], pair
        if building in review.index:  # the rule judged the after-removal value
            assert review.at[building, before_column] == pytest.approx(after_removal, abs=1e-8), pair
    # ALDI Kaestorf: the tenant decision (1,087 m2 for a 915.23 m2 old component) and the removal compose.
    assert built.at["DENIAL9100008nWW", DAILY] == pytest.approx(1458.2, abs=0.05)
    # Five Broitzem recipients exceeded their occupied area only through the received component.
    broitzem = ["DENIAL0100003uWJ", "DENIAL0100003v1d", "DENIAL0100003vEt", "DENIAL0100003w2w", "DENIAL010000d2LM"]
    assert review.loc[broitzem, "action"].eq("carried").all()
    counts = json.loads((release / "release.json").read_text(encoding="utf-8"))[cli.RETAIL_RULE]["ring_removals"]
    assert sum(entry["pairs"] for entry in counts[retail_rule.RING_APPLIED].values()) == len(applied)
    assert sum(entry["pairs"] for entry in counts[retail_rule.RING_SUPERSEDED].values()) == superseded
    LOGGER.info("ring components: %d pairs traced, %d removals applied, %d superseded by the retail rule, %d open",
                len(traced), len(applied), superseded, len(open_pairs))
