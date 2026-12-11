"""Build the retail format table of the 2025 building evidence (issue #748, Task 3a).

The table classifies every building of the supplier's retail inventory into a small-retail format
(kiosk, bakery counter, fuel shop, or none) and a retail size class, and flags buildings with outdoor
sales, vacancy or former use, a large grocery format, or a named retail use. The conditions are a
port of the reviewed regional retail scenario r05 (``regional.py``): they are the rule that decided which
buildings carry a small-format estimate, so that this rule can be committed and reviewed without the local
research folder. The format and size-class conditions are unchanged; the vacancy, outdoor-sales (nursery)
and named-retail patterns match whole words, which is a deliberate difference (ADR-0231).

Inputs (all local, none committed):

* ``--inventory``: the supplier retail building inventory (one row per building and retail purpose; the
  columns ``building_id``, ``llm_type`` (supplier building description) and ``bosserhof_class`` are read),
* ``--map-uses``: the frozen OSM shop uses matched to buildings (``source_building_id``, ``purpose``,
  ``shop``),
* ``--delivery``: the supplier delivery (GeoPackage) whose ``pois`` table gives the number of daily-retail
  points of interest per building.

Outputs: the table ``retail_formats.csv`` (no geometry, and no supplier text: the supplier's building
description and class are read here to derive the format, size class and flags, and are not written; the
OSM shop types of the matched map features are kept) and ``retail_formats.json`` beside it (SHA-256 of the
three inputs, row and class counts). Counts per format and size class are logged.

Example:
    python scripts/build_retail_format_table.py --inventory <regional-r03-retail-buildings.csv> \
        --map-uses <retail_map_uses.csv> --delivery <08_redistribution.gpkg> \
        --out eqasim-data/data/braunschweig/buildings/corrections_2025/retail_formats.csv
"""

from __future__ import annotations

import argparse
import json
import logging
import re
import sqlite3
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from braunschweig.synpp_tokens import file_sha256  # noqa: E402

LOGGER = logging.getLogger("build_retail_format_table")

DAILY_FIELD = "assigned_Retail_Daily"
NON_DAILY_FIELD = "assigned_Retail_Non_Daily"
COLUMNS = ["building_id", "retail_format", "size_class", "outdoor_sales", "vacant_or_former",
           "large_grocery_format", "named_retail_use", "map_shop_types"]
RETAIL_FORMATS = ("kiosk", "bakery_counter", "fuel_shop", "none")
SIZE_CLASSES = ("shopping_centre", "department_store", "grocery_large", "furniture", "default")

# Maximum number of daily-retail points of interest and distinct daily map shop types of a small format.
MAX_DAILY_POIS_SMALL_FORMAT = 1
MAX_DAILY_MAP_SHOP_TYPES_SMALL_FORMAT = 1

# Conditions ported from the r05 regional retail scenario, unchanged except for the three flag patterns marked
# below (word boundaries, deliberate difference to r05, ADR-0231 "Differences to the r05 review"): r05
# matched plain substrings, so "former " matched "transformer station", "nursery" a day nursery and
# "shop" a workshop. Descriptions and classes are compared in lower case.
LARGE_FOOD_TEXT = re.compile(
    r"supermarket|hypermarket|discount (store|market)|grocery store|shopping cent|drugstore|department store")
LARGE_FOOD_CLASSES = ("discount stores", "hypermarkets / superstores", "shopping centers", "department stores")
OTHER_DAILY_TEXT = re.compile(
    r"butcher|convenience store|food market|delicatessen|greengrocer|beverage (store|shop)|bakery and a shop"
    r"|grocery|organic food")
FUEL_TEXT = re.compile(r"petrol station|gas station|fuel station|filling station")
KIOSK_WORDS = ("kiosk", "newsagent")
KIOSK_MAP_SHOP_TYPES = frozenset({"kiosk", "convenience"})
BAKERY_TEXT = re.compile(r"bakery|baker.s shop")
BAKERY_MAP_SHOP_TYPES = frozenset({"bakery"})
BAKERY_EXCLUDED_TEXT = re.compile(r"factory|wholesale|industrial|production facility")
OUTDOOR_TEXT = re.compile(
    r"garden cent|car dealer|used car|car sales|car lot|vehicle dealer|building materials|timber yard"
    r"|hardware|diy|outdoor sales")
# A nursery is outdoor sales (a plant nursery) unless the description names childcare. Differs from r05, which
# matched the substring "nursery" and so exempted day nurseries from the rule.
PLANT_NURSERY_TEXT = re.compile(r"\b(?:plant|garden|tree) nurser(?:y|ies)\b")
NURSERY_TEXT = re.compile(r"\bnurser(?:y|ies)\b")
CHILDCARE_TEXT = re.compile(
    r"\bday nurser|\bnurser(?:y|ies) (?:school|class|centre|center)|kindergarten|child ?care|day ?care|pre-?school"
    r"|cr[eè]che")
OUTDOOR_CLASSES = ("car dealerships", "diy stores")
# Whole words (differs from r05: "former " matched "transformer station", "closed" matched "enclosed").
VACANT_TEXT = re.compile(r"\bvacant\b|\bformer\b|\babandoned\b|\bclosed\b")
# Whole words for shop and store (differs from r05: "shop" matched "workshop", "store" matched "storey").
NAMED_RETAIL_TEXT = re.compile(
    r"\bshop(?:s|ping)?\b|\bstores?\b|supermarket|retail|chemist|pharmacy|florist|optician|butcher|bookshop"
    r"|furniture|boutique")
GROCERY_SIZE_TEXT = re.compile(r"supermarket|hypermarket|discount (store|market)|grocery store")
GROCERY_SIZE_CLASSES = ("discount stores", "hypermarkets / superstores")


def as_text(value) -> str:
    """The text r05 compared: ``str(value)``, so a missing description becomes the string ``nan``."""
    return str(value)


def _outdoor_text(text: str) -> bool:
    """Outdoor sales named in the description; a nursery counts unless the description names childcare."""
    if OUTDOOR_TEXT.search(text) or PLANT_NURSERY_TEXT.search(text):
        return True
    return bool(NURSERY_TEXT.search(text)) and not CHILDCARE_TEXT.search(text)


def classify_retail_building(description: str, building_class: str, n_daily_pois: int,
                             map_shop_types: frozenset) -> dict:
    """Classify one building by its supplier description, supplier class and delivered or mapped retail.

    ``n_daily_pois`` is the number of delivered points of interest with daily-retail sales in the building
    and ``map_shop_types`` the OSM shop values of the daily-retail map features matched to it. The result
    holds ``retail_format``, ``size_class`` and the four flags ``outdoor_sales``, ``vacant_or_former``,
    ``large_grocery_format`` and ``named_retail_use``. The size class is chosen in the order shopping
    centre, department store, large grocery, furniture, default.
    """
    text = description.lower()
    category = building_class.lower()
    large_food = bool(LARGE_FOOD_TEXT.search(text)) or category in LARGE_FOOD_CLASSES
    other_daily = OTHER_DAILY_TEXT.search(text)

    retail_format = "none"
    if (n_daily_pois <= MAX_DAILY_POIS_SMALL_FORMAT and not large_food and not other_daily
            and len(map_shop_types) <= MAX_DAILY_MAP_SHOP_TYPES_SMALL_FORMAT):
        if FUEL_TEXT.search(text):
            retail_format = "fuel_shop"
        elif any(word in text for word in KIOSK_WORDS) and map_shop_types.issubset(KIOSK_MAP_SHOP_TYPES):
            retail_format = "kiosk"
        elif (BAKERY_TEXT.search(text) and map_shop_types.issubset(BAKERY_MAP_SHOP_TYPES)
              and not BAKERY_EXCLUDED_TEXT.search(text)):
            retail_format = "bakery_counter"

    if category == "shopping centers":
        size_class = "shopping_centre"
    elif category == "department stores":
        size_class = "department_store"
    elif GROCERY_SIZE_TEXT.search(text) or category in GROCERY_SIZE_CLASSES:
        size_class = "grocery_large"
    elif category == "furniture stores":
        size_class = "furniture"
    else:
        size_class = "default"

    return {
        "retail_format": retail_format,
        "size_class": size_class,
        "outdoor_sales": _outdoor_text(text) or category in OUTDOOR_CLASSES,
        "vacant_or_former": bool(VACANT_TEXT.search(text)),
        "large_grocery_format": large_food,
        "named_retail_use": bool(NAMED_RETAIL_TEXT.search(text)),
    }


def _require_columns(frame: pd.DataFrame, columns, label: str) -> None:
    missing = [name for name in columns if name not in frame.columns]
    if missing:
        raise ValueError(f"{label} lacks the required columns {missing}; found {list(frame.columns)}")


def _daily_poi_counts(delivery: Path) -> pd.Series:
    """Number of delivered points of interest with daily-retail sales per building."""
    with sqlite3.connect(delivery.resolve().as_uri() + "?mode=ro", uri=True) as database:
        pois = pd.read_sql(
            f"select building_id, {DAILY_FIELD}, {NON_DAILY_FIELD} from pois "
            f"where {DAILY_FIELD} > 0 or {NON_DAILY_FIELD} > 0", database)
    return pois[pois[DAILY_FIELD] > 0].groupby("building_id").size()


def build_table(inventory_path, map_uses_path, delivery_path, out_path) -> pd.DataFrame:
    """Build ``retail_formats.csv`` and ``retail_formats.json`` (beside it); return the table."""
    inventory_path, map_uses_path, delivery_path, out_path = map(Path, (inventory_path, map_uses_path,
                                                                        delivery_path, out_path))
    for path in (inventory_path, map_uses_path, delivery_path):
        if not path.is_file():
            raise FileNotFoundError(f"input file not found: {path.name} (given: {path})")

    inventory = pd.read_csv(inventory_path, low_memory=False)
    _require_columns(inventory, ["building_id", "llm_type", "bosserhof_class"], "retail inventory")
    buildings = inventory.drop_duplicates("building_id").set_index("building_id")
    if buildings.empty:
        raise ValueError("retail inventory holds no building")

    map_uses = pd.read_csv(map_uses_path, low_memory=False)
    _require_columns(map_uses, ["source_building_id", "purpose", "shop"], "frozen map uses")
    daily_map = map_uses.dropna(subset=["source_building_id"])
    daily_map = daily_map[daily_map["purpose"].eq(DAILY_FIELD)]
    shop_types = daily_map.groupby("source_building_id")["shop"].agg(lambda shops: frozenset(shops.dropna()))
    daily_pois = _daily_poi_counts(delivery_path)

    outside = int((~daily_pois.index.isin(buildings.index)).sum())
    if outside:
        LOGGER.warning("[retail format] %d delivery buildings with daily retail are not in the inventory", outside)
    outside = int((~shop_types.index.isin(buildings.index)).sum())
    if outside:
        LOGGER.warning("[retail format] %d map-matched buildings are not in the inventory", outside)

    rows = []
    for building_id, record in buildings.iterrows():
        description, building_class = record["llm_type"], record["bosserhof_class"]
        types = shop_types.get(building_id, frozenset())
        result = classify_retail_building(as_text(description), as_text(building_class),
                                          int(daily_pois.get(building_id, 0)), types)
        rows.append({"building_id": building_id, **result, "map_shop_types": "|".join(sorted(types))})
    table = pd.DataFrame(rows, columns=COLUMNS)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(out_path, index=False)
    record = {
        "task": "retail format table of the 2025 building evidence (issue #748)",
        "rule": ("scripts/build_retail_format_table.py, function classify_retail_building "
                 "(port of r05 regional.py, whole-word flag patterns)"),
        "inventory_sha256": file_sha256(inventory_path),
        "map_uses_sha256": file_sha256(map_uses_path),
        "delivery_sha256": file_sha256(delivery_path),
        "rows": len(table),
        "counts_retail_format": {name: int((table["retail_format"] == name).sum()) for name in RETAIL_FORMATS},
        "counts_size_class": {name: int((table["size_class"] == name).sum()) for name in SIZE_CLASSES},
        "counts_flags": {name: int(table[name].sum()) for name in
                         ("outdoor_sales", "vacant_or_former", "large_grocery_format", "named_retail_use")},
    }
    out_path.with_name("retail_formats.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    for column, names in (("retail_format", RETAIL_FORMATS), ("size_class", SIZE_CLASSES)):
        shares = ", ".join(f"{name} {int((table[column] == name).sum())}" for name in names)
        LOGGER.info("[retail format] %d buildings by %s: %s", len(table), column, shares)
    return table


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--inventory", required=True, type=Path, help="supplier retail building inventory CSV")
    parser.add_argument("--map-uses", required=True, type=Path, help="frozen OSM shop uses matched to buildings")
    parser.add_argument("--delivery", required=True, type=Path, help="supplier delivery GeoPackage")
    parser.add_argument("--out", required=True, type=Path, help="retail_formats.csv to write")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    build_table(args.inventory, args.map_uses, args.delivery, args.out)


if __name__ == "__main__":
    main()
