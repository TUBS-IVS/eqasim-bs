"""Contract and content of the committed adult learning venue table (#746)."""

import importlib.util
import os
from pathlib import Path

import pandas as pd
import pytest

from braunschweig.data.schools import adult_learning_venues as V

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "eqasim-data" / "data" / "braunschweig" / "adult_education"
REVIEW_SUBDIR = Path("logs") / "prod100_cold_20261205_hex_it20" / "adult_education_venues"


def _script():
    spec = importlib.util.spec_from_file_location("extract_adult_education_venues",
                                                  REPO / "scripts" / "extract_adult_education_venues.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(site_id, audience="general", **over):
    row = {c: "" for c in V.VENUE_COLUMNS}
    row.update(site_id=site_id, location_id=V.venue_location_id(site_id), venue_name="v " + site_id,
               audience=audience, venue_evidence="documented", x_25832="600000", y_25832="5790000",
               weight_low="5", choice_weight="10", weight_high="20", source_keys="k1")
    row.update(over)
    return row


def _frame(**over_second):
    rows = [_row("a"), _row("b", **over_second), _row("c")]
    return pd.DataFrame(rows)


def test_venue_location_id_is_prefixed_and_safe():
    assert V.venue_location_id("osm:way/28841407") == "adult_osm_way_28841407"
    assert V.venue_location_id("DENIAL0100005xHq") == "adult_DENIAL0100005xHq"


@pytest.mark.parametrize("change, offender", [
    ({"location_id": "adult_a", "venue_name": "dup-site"}, "a"),
    ({"location_id": "adult_a"}, "a, b"),
    ({"x_25832": "nan"}, "b"),
    ({"choice_weight": "0", "weight_low": "0"}, "b"),
    ({"weight_low": "11"}, "b"),
    ({"weight_high": "9"}, "b"),
    ({"audience": "interest_course"}, "b"),
    ({"source_keys": ""}, "b"),
])
def test_validation_refuses_duplicates_bad_weights_and_unknown_audiences(change, offender):
    frame = _frame(**change)
    if change.get("venue_name") == "dup-site":  # the same site_id twice (and the same location_id)
        frame.loc[1, "site_id"] = "a"
    with pytest.raises(ValueError) as error:
        V.validate_venue_table(frame)
    assert offender in str(error.value)


def test_validation_refuses_a_missing_column():
    with pytest.raises(ValueError, match="lacks columns"):
        V.validate_venue_table(_frame().drop(columns=["audience"]))


def test_validation_allows_a_plausible_row_without_source_key():
    V.validate_venue_table(_frame(venue_evidence="plausible", source_keys=""))


def _inventory():
    audiences = ["general", "professional", "restricted", "interest_course", "event_only"]
    rows = [_row("s%d" % i, audience=a, source_keys="k1 k2") for i, a in enumerate(audiences)]
    # local-only columns that must not be copied
    frame = pd.DataFrame(rows)
    frame["school_register_ids"] = "R1"
    frame["registered_learners"] = "99"
    frame["decision_note"] = "internal"
    return frame


def test_extraction_keeps_institutional_audiences_and_used_sources():
    script = _script()
    sources = pd.DataFrame({"source_key": ["k1", "k2", "k3"], "url": ["u1", "u2", "u3"], "scope": ["s1", "s2", "s3"]})
    venues, kept_sources = script.reduce_inventory(_inventory(), sources)
    assert list(venues["audience"]) == ["general", "professional", "restricted"]
    assert tuple(venues.columns) == V.VENUE_COLUMNS
    assert list(kept_sources["source_key"]) == ["k1", "k2"]
    with pytest.raises(ValueError, match="k2"):
        script.reduce_inventory(_inventory(), sources[sources["source_key"] != "k2"])


@pytest.fixture(scope="module")
def committed():
    return V.read_venue_table(DATA / "adult_education_venues.csv")


def test_committed_table_counts_and_weights(committed):
    V.validate_venue_table(committed)
    assert len(committed) == 134
    weights = committed.assign(w=pd.to_numeric(committed["choice_weight"])).groupby("audience")["w"].agg(["count", "sum"])
    assert weights.loc["general"].tolist() == [98, 2312]
    assert weights.loc["professional"].tolist() == [27, 830]
    assert weights.loc["restricted"].tolist() == [9, 180]
    x = pd.to_numeric(committed["x_25832"])
    y = pd.to_numeric(committed["y_25832"])
    assert x.between(560_000, 650_000).all() and y.between(5_720_000, 5_850_000).all()
    forbidden = {"school_register_ids", "footprint_m2", "floor_area_m2", "registered_learners", "decision_note"}
    assert not forbidden & set(committed.columns)


def test_westerbeck_course_site_is_the_igs_not_the_primary_school(committed):
    igs = committed[committed["teaching_address"] == "Hauptstraße 110"]
    assert len(igs) == 1
    assert igs.iloc[0]["district_code"] == "03151" and float(igs.iloc[0]["choice_weight"]) == 15
    assert not committed["teaching_address"].str.startswith("Am Felde 2").any()


def _review_dir():
    candidates = []
    if os.environ.get("ADULT_VENUE_REVIEW_DIR"):
        candidates.append(Path(os.environ["ADULT_VENUE_REVIEW_DIR"]))
    candidates.append(REPO / REVIEW_SUBDIR)
    if len(REPO.parents) > 2 and REPO.parent.name == "worktrees":
        candidates.append(REPO.parents[2] / REVIEW_SUBDIR)  # main checkout of a worktree
    for candidate in candidates:
        if (candidate / "venues.csv").exists() and (candidate / "sources.csv").exists():
            return candidate
    return None


def test_extraction_reproduces_the_committed_tables(tmp_path):
    review = _review_dir()
    if review is None:
        pytest.skip("local venue review table not present (set ADULT_VENUE_REVIEW_DIR or keep logs/ of the main checkout)")
    script = _script()
    script.extract(review / "venues.csv", review / "sources.csv", tmp_path, "any")
    for name in (script.VENUES_FILE, script.SOURCES_FILE):
        def body(path):
            return [l for l in path.read_text(encoding="utf-8").splitlines() if not l.startswith("# code_commit=")]
        assert body(tmp_path / name) == body(DATA / name)


def test_no_school_register_id_in_the_committed_files_and_extraction_drops_it():
    script = _script()
    sources = pd.DataFrame({"source_key": ["k1", "k2"], "url": ["u", "u"],
                            "scope": ["Weekly course. School register abs_38313. No dated evidence.", "Plain."]})
    inventory = _inventory()
    inventory["source_keys"] = "k1 k2"
    _, kept = script.reduce_inventory(inventory, sources)
    assert not kept["scope"].str.contains(r"\babs_\d+").any()
    assert kept.loc[0, "scope"] == "Weekly course. No dated evidence."
    for name in ("adult_education_venues.csv", "adult_education_venue_sources.csv"):
        frame = V.read_venue_table(DATA / name)
        assert not frame.apply(lambda col: col.str.contains(r"\babs_\d+")).any().any(), name
