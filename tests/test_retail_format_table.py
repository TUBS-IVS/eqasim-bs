"""The retail format table of the 2025 building evidence (issue #748, Task 3a).

The pure classification function is tested on small examples. The data-gated test rebuilds the table
from the two local retail inventories and the supplier delivery and compares it with the small-format
column of the reviewed r05 retail scenario. It needs gitignored local inputs, looked up in:

* EQASIM_BS_BUILDINGS_CHECKOUT, then this checkout, then the main checkout (delivery and r05 review),
* EQASIM_BS_BUILDING_RESEARCH_DIR: a folder that holds ``task3/regional-r03-retail-buildings.csv`` and
  ``task3/retail_map_uses.csv`` (the research folder of the earlier Codex review).

Without them the data-gated tests skip with the missing path in the reason.
"""
import json
import os
from pathlib import Path

import pandas as pd
import pytest

from scripts import build_retail_format_table as table
from tests.test_year_end_2025_release import DELIVERY, EVIDENCE, _checkouts

RESEARCH_VARIABLE = "EQASIM_BS_BUILDING_RESEARCH_DIR"
INVENTORY = "task3/regional-r03-retail-buildings.csv"
MAP_USES = "task3/retail_map_uses.csv"
R05_REVIEW = "scratch/building-potentials-regional-r05/building-review.csv"


def test_committed_table_carries_no_supplier_text():
    """The supplier's delivery restricts redistribution: the committed table holds derived classes, flags and
    OSM shop types only, no building description or class text (and the writer does not produce one)."""
    header = (EVIDENCE / "retail_formats.csv").read_text(encoding="utf-8").splitlines()[0].split(",")
    assert header == table.COLUMNS
    assert not {"classification_text", "llm_type", "bosserhof_class"} & set(header)


def _classify(description, building_class="", n_daily_pois=0, map_shop_types=frozenset()):
    return table.classify_retail_building(description, building_class, n_daily_pois, frozenset(map_shop_types))


def test_kiosk_bakery_and_fuel_shop_are_recognised():
    assert _classify("Petrol station with shop")["retail_format"] == "fuel_shop"
    assert _classify("Gas station")["retail_format"] == "fuel_shop"
    assert _classify("Kiosk", map_shop_types={"kiosk"})["retail_format"] == "kiosk"
    assert _classify("Newsagent", map_shop_types={"convenience"})["retail_format"] == "kiosk"
    assert _classify("Kiosk")["retail_format"] == "kiosk"  # no mapped shop type contradicts the description
    assert _classify("Bakery", map_shop_types={"bakery"})["retail_format"] == "bakery_counter"
    assert _classify("Baker's shop")["retail_format"] == "bakery_counter"
    # a mapped shop type outside the kiosk or bakery families contradicts the description
    assert _classify("Kiosk", map_shop_types={"supermarket"})["retail_format"] == "none"
    assert _classify("Bakery", map_shop_types={"kiosk"})["retail_format"] == "none"
    assert _classify("Small office building")["retail_format"] == "none"


def test_flag_patterns_match_whole_words_only():
    """r05 matched substrings: 'former ' hit 'transformer station', 'closed' hit 'enclosed', 'nursery' hit a day
    nursery and 'store' hit 'storey' (ADR-0231, "Differences to the r05 review")."""
    for text in ("Electrical transformer station", "Enclosed market hall", "Disclosed storage building"):
        assert not _classify(text)["vacant_or_former"], text
    for text in ("Day nursery with a kiosk", "Nursery school", "Kindergarten and nursery", "Childcare nursery"):
        assert not _classify(text)["outdoor_sales"], text
    for text in ("Three-storey building", "Small industrial workshop", "Car repair workshop"):
        assert not _classify(text)["named_retail_use"], text
    for text in ("Vacant shop", "Former bank building", "Abandoned warehouse", "Closed supermarket"):
        assert _classify(text)["vacant_or_former"], text
    for text in ("Plant nursery", "Garden nursery with shop", "Tree nursery", "Nursery"):
        assert _classify(text)["outdoor_sales"], text
    for text in ("Shop", "Clothing store", "Pet shops", "Shopping centre", "Bookshop", "Pharmacy"):
        assert _classify(text)["named_retail_use"], text
    # a childcare nursery that also sells plants stays outdoor sales through the explicit plant nursery wording
    assert _classify("Day nursery next to a plant nursery")["outdoor_sales"]


def test_bakery_factory_is_no_bakery_counter():
    for text in ("Bakery factory", "Bakery wholesale", "Industrial bakery", "Bakery production facility"):
        assert _classify(text, map_shop_types={"bakery"})["retail_format"] == "none", text


def test_two_daily_pois_are_no_small_format():
    assert _classify("Kiosk", n_daily_pois=1)["retail_format"] == "kiosk"
    assert _classify("Kiosk", n_daily_pois=2)["retail_format"] == "none"
    assert _classify("Petrol station", map_shop_types={"kiosk", "bakery"})["retail_format"] == "none"
    assert _classify("Bakery and a shop", map_shop_types={"bakery"})["retail_format"] == "none"
    assert _classify("Kiosk and grocery store", map_shop_types={"kiosk"})["retail_format"] == "none"
    assert _classify("Petrol station", building_class="discount stores")["retail_format"] == "none"


def test_outdoor_vacant_and_large_grocery_flags():
    assert _classify("Garden centre")["outdoor_sales"]
    assert _classify("Building materials store")["outdoor_sales"]
    assert _classify("Shop", building_class="car dealerships")["outdoor_sales"]
    assert _classify("Shop", building_class="DIY stores")["outdoor_sales"]
    assert not _classify("Kiosk")["outdoor_sales"]
    assert _classify("Former supermarket")["vacant_or_former"]
    assert _classify("Vacant shop")["vacant_or_former"]
    assert not _classify("Supermarket")["vacant_or_former"]
    assert _classify("Supermarket")["large_grocery_format"]
    assert _classify("Discount market")["large_grocery_format"]
    assert _classify("Small shop", building_class="Hypermarkets / Superstores")["large_grocery_format"]
    assert not _classify("Kiosk")["large_grocery_format"]
    assert _classify("Chemist")["named_retail_use"]
    assert not _classify("Fire station")["named_retail_use"]


def test_size_class_order():
    assert _classify("Shop", "shopping centers")["size_class"] == "shopping_centre"
    assert _classify("Shop", "department stores")["size_class"] == "department_store"
    assert _classify("Supermarket", "")["size_class"] == "grocery_large"
    assert _classify("Shop", "discount stores")["size_class"] == "grocery_large"
    assert _classify("Shop", "furniture stores")["size_class"] == "furniture"
    assert _classify("Shop", "other")["size_class"] == "default"
    # the first matching class wins: a shopping centre with a supermarket text is a shopping centre,
    # a department store with a furniture class is not asked twice
    assert _classify("Supermarket", "shopping centers")["size_class"] == "shopping_centre"
    assert _classify("Supermarket", "department stores")["size_class"] == "department_store"


def test_missing_text_is_read_as_the_string_nan_like_r05():
    # r05 applied str() to missing descriptions, which turned NaN into "nan"; the port keeps the text rule
    assert _classify("nan")["retail_format"] == "none"
    assert table.as_text(float("nan")) == "nan"
    assert table.as_text("Kiosk") == "Kiosk"


def _research_dir():
    value = os.environ.get(RESEARCH_VARIABLE)
    if value and (Path(value) / INVENTORY).is_file() and (Path(value) / MAP_USES).is_file():
        return Path(value)
    pytest.skip(f"retail inventories missing ({INVENTORY} and {MAP_USES}); set {RESEARCH_VARIABLE} to the folder "
                "that holds the task3 folder of the research review")


def _local_checkout():
    for root in _checkouts():
        if (root / DELIVERY).is_file() and (root / R05_REVIEW).is_file():
            return root
    pytest.skip(f"local inputs missing ({DELIVERY} and {R05_REVIEW}); set EQASIM_BS_BUILDINGS_CHECKOUT to a "
                "checkout root that holds them")


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    research = _research_dir()
    checkout = _local_checkout()
    out = tmp_path_factory.mktemp("retail_formats") / "retail_formats.csv"
    table.build_table(research / INVENTORY, research / MAP_USES, checkout / DELIVERY, out)
    return pd.read_csv(out, dtype=str, keep_default_na=False), checkout, out


def test_format_table_reproduces_the_r05_small_formats(built):
    frame, checkout, _ = built
    review = pd.read_csv(checkout / R05_REVIEW, usecols=["building_id", "small_format"], keep_default_na=False)
    expected = review["small_format"].str.replace(" ", "_").replace("", "none")
    expected.index = review["building_id"]
    actual = frame.set_index("building_id")["retail_format"]
    assert len(actual) == len(expected) == 39786
    assert actual.index.is_unique
    mismatch = actual.reindex(expected.index) != expected
    assert not mismatch.any(), (f"{int(mismatch.sum())} buildings differ from r05; first: "
                                f"{[(b, actual[b], expected[b]) for b in expected.index[mismatch][:3]]}")
    assert set(actual) == {"kiosk", "bakery_counter", "fuel_shop", "none"}


def test_format_table_columns_and_committed_hashes(built):
    frame, _, _ = built
    assert list(frame.columns) == table.COLUMNS
    assert set(frame["size_class"]) <= {"shopping_centre", "department_store", "grocery_large", "furniture",
                                        "default"}
    for column in ("outdoor_sales", "vacant_or_former", "large_grocery_format", "named_retail_use"):
        assert set(frame[column]) <= {"True", "False"}


def test_committed_table_matches_a_rebuild(built):
    frame, _, _ = built
    committed = EVIDENCE / "retail_formats.csv"
    assert committed.is_file()
    assert pd.read_csv(committed, dtype=str, keep_default_na=False).equals(frame)
    record = json.loads((EVIDENCE / "retail_formats.json").read_text(encoding="utf-8"))
    research = _research_dir()
    assert record["inventory_sha256"] == table.file_sha256(research / INVENTORY)
    assert record["map_uses_sha256"] == table.file_sha256(research / MAP_USES)
    assert record["rows"] == len(frame)
