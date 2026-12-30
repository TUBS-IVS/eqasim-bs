#!/usr/bin/env python3
"""Model series of the registered vehicle types that the scraped type catalogue lacks, cannot date or cannot place (ADR-0295).

The engine of a synthetic car is drawn from the registered types of its KBA model series. The scraped catalogue follows the
type classes of the insurers. It has no motorhomes, few vans and few sports cars, and nothing in it says which types are
behind the collective entries of the KBA ("Sonstige"). ``kba_vehicle_types.csv`` adds, from the KBA list FZ 6.1 of all
registered types:

* **Missing types** for which the KBA publishes the rating and the fuel (SV 2.2.1). A motorhome has the type code of its
  converter and a name such as "B 525 SL", so :data:`SERIES_BY_MAKER` gives the van it is built on. The names of the others
  show the series, like those of the catalogue.
* **Types with a wrong rating.** The catalogue has another rating than the KBA, so ``fleet_model_age.json`` does not date them.
* **Models of the collective entries.** The KBA moves a series with fewer than about 1,000 cars into the entry "Sonstige" of
  its segment. :data:`COLLECTIVE_MODELS` lists the models found there: series of earlier KBA tables that have disappeared, and
  models whose registered cars fit the drive types of the entry.
* **Types without a segment.** The KBA assigns two of 100 cars to no segment (ADR-0300). ASSUMPTION: their types are all those
  that belong to no series and no collective entry of another segment, mostly vintage cars such as the VW Kaefer, and the
  old types that :func:`old_types_outside_their_series` finds.

The table holds names and registered cars only. The model reads the rating, the fuel and the emission codes from the local
KBA data at run time.

Usage (writes to ``kba/derived``, overwriting the committed table; run ``build_kba_model_gas_hydrogen.py`` afterwards)::

    python scripts/build_kba_vehicle_types.py

Needs the workbook FZ 6 of 1 January 2026 in ``kba/raw`` and the local type data ``hsn_tsn_lookup.csv``,
``fleet_model_age.json``, ``fleet_emissions.json`` and ``fleet_type_codes.json`` (docs/registry/data).
"""
from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter
from pathlib import Path
from typing import Optional

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from braunschweig.data.kba import catalogue_additions, fleet_tables as ft, vehicle_emissions
from braunschweig.data.kba.hsn_tsn import HSN_TSN_RELATIVE_PATH, OFFICIAL_FUELS
from braunschweig.synthesis.vehicles.variant_power import MODEL_TABLE, VariantTargets
from scripts.build_fleet_variant_power import registered_types
from scripts.build_kba_model_gas_hydrogen import WORKBOOK, dated_catalogue, types_of_series, write

LOG = logging.getLogger("build_kba_vehicle_types")

COLLECTIVE = ft.COLLECTIVE_ENTRY

#: First year of the youngest types that :func:`old_types_outside_their_series` may find: 20 years before the KBA list.
LAST_OLD_YEAR = 2005

_FIAT = {"": "FIAT DUCATO", "unbekannt": "FIAT SONSTIGE", "alfa romeo": None, "500 hybrid": None, "panda": None}
_MERCEDES = {"": "MERCEDES SPRINTER", "marco polo": "MERCEDES V-KLASSE", "viano": "MERCEDES VIANO",
             "uvr 012 ccmb": "MERCEDES VITO", "unbekannt": "MERCEDES SONSTIGE",
             **dict.fromkeys(("amg", "cla ", "clk", "e ", "g500", "g65", "g-klasse", "maybach", "s 650 maybach", "s 680", "sl65",
                              "slr"), None)}

#: Maker number -> first letters of a trade name (lower case) -> KBA series, for the missing types of makers whose names do not
#: show it: motorhomes, and models built for another marque. The longest match counts and ``""`` is any other name. ``None``
#: leaves the type to its name, like a passenger car. A series with motorhomes gets the type for these alone.
SERIES_BY_MAKER: dict[str, dict[str, Optional[str]]] = {
    "0603": {"": "VW TRANSPORTER", "caddy": "VW CADDY", "golf": None, "xl1": None,
             **dict.fromkeys(("crafter", "r09", "r06;r09", "r20;r06", "maxia van", "car,globetrail", "car 602", "sven hedin",
                              "globebus performance", "twin max"), "VW CRAFTER")},
    "0999": _MERCEDES,
    "1313": _MERCEDES,
    "1329": {"": COLLECTIVE},
    "1516": {"": "MAN TGE", "alkoven": "MAN SONSTIGE"},
    "1655": {"": COLLECTIVE},
    "1727": _FIAT,
    "2222": _MERCEDES,
    "2228": {"": COLLECTIVE},
    "2424": _FIAT,
    "2525": {"compass": "JEEP COMPASS", "mokka": "OPEL MOKKA"},
    "3001": {"": "CITROEN JUMPER",
             **dict.fromkeys(("campster", "jumpy", "mode", "swan", "uvr 032", "vanster"), "CITROEN JUMPY")},
    "3003": {"": "PEUGEOT BOXER", "crosscamp pe": "OPEL ZAFIRA LIFE", "ulysse": "FIAT ULYSSE",
             **dict.fromkeys(("crosscamp op", "uvr 0", "vivaro"), "OPEL VIVARO"),
             **dict.fromkeys(("expert", "patagonia", "vanster"), "PEUGEOT SONSTIGE")},
    "3333": {"": "RENAULT MASTER", "active": "RENAULT TRAFIC", "asx": "MITSUBISHI ASX", "bc/et": "RENAULT TRAFIC",
             **dict.fromkeys(("austral", "captur", "clio"), None)},
    "4136": _FIAT,
    "4192": {"": "IVECO DAILY"},
    "5013": {"crosscamp": COLLECTIVE},
    "7731": {"": "MAN SONSTIGE"},
    "8566": {"": "FORD TRANSIT, TOURNEO", "kuga": None, "unbekannt": "FORD SONSTIGE",
             **dict.fromkeys(("compact", "ford nugget", "gp1", "nugget"), "FORD TRANSIT CUSTOM")},
}

#: Maker number -> marque, where the catalogue has no type of the maker or mostly those of another marque. A trade name that
#: starts with a marque has that marque.
MARQUE_OF_MAKER: dict[str, str] = {
    "0583": "Porsche", "0999": "Mercedes-Benz", "1006": "Chevrolet", "1313": "Mercedes-Benz", "1369": "KTM",
    "1414": "Mercedes-Benz", "1480": "Tesla", "1550": "McLaren", "1568": "Aiways", "1731": "KTM", "1863": "Borgward",
    "1883": "Dallara", "1889": "Citroen", "2030": "LEVC", "2062": "Lotus", "2091": "Bentley", "2184": "Maxus", "2189": "Zeekr",
    "2197": "Rolls-Royce", "2256": "BAW", "2280": "GWM", "2325": "Fisker", "2338": "Lucid", "2391": "VinFast", "2428": "Xpeng",
    "2464": "Changan", "2468": "Togg", "2495": "Chery", "2513": "Kia", "2525": "Citroen", "2626": "Leapmotor", "3000": "Bugatti",
    "4014": "Maserati", "4019": "Ferrari", "6007": "KTM", "7612": "Santana", "7909": "BMW",
}

#: KBA series -> names of missing types like :data:`~braunschweig.data.kba.catalogue_additions.SERIES_NAMES`, in the spelling
#: of the KBA list FZ 6.1.
TRADE_NAMES: dict[str, tuple[str, ...]] = {
    "BENTLEY CONTINENTAL": ("contintental", "cont.*", "bentl.cont.*", "flying spur"),
    "BMW 3ER": ("m340i",),
    "BMW 4ER": ("i4", "m440i"),
    "BMW 7ER": ("740d", "760i"),
    "BMW X3": ("ix3",),
    "DS 3": ("ds3",),
    "DS 4": ("ds4", "n°4"),
    "DS 7": ("ds7",),
    "LEXUS NX": ("nx*",),
    "LEXUS RX": ("rx*",),
    "MASERATI GRANTURISMO": ("coupe", "grancabrio", "gransport"),
    "MERCEDES G-KLASSE": ("g500", "g65"),
    "MERCEDES S-KLASSE": ("maybach s600 650",),
    "MERCEDES SL": ("sl65",),
    "RENAULT CAPTUR": ("captur symbioz",),
    "TOYOTA BZ4": ("bz4x",),
}

#: Segment -> marque -> models that the KBA counts in the collective entry of the segment, named like
#: :data:`~braunschweig.data.kba.catalogue_additions.SERIES_NAMES`; ``*`` alone is every model of the marque without a longer
#: name. The type codes are the Genesis saloon, the Cadillac CT6, the Mitsubishi Pajero Sport and a Space Wagon that the catalogue
#: calls Space Runner. ASSUMPTION for the models that never had a series of their own: the segment whose drive types they fit.
COLLECTIVE_MODELS: dict[str, dict[str, tuple[str, ...]]] = {
    "minis": {"Daihatsu": ("move",), "Mitsubishi": ("i-miev",), "Seat": ("marbella",), "Smart": ("crossblade",)},
    "kleinwagen": {
        "Citroen": ("ax",), "Daewoo": ("lanos",), "Daihatsu": ("yrv",), "Fiat": ("palio",), "Kia": ("pride",), "Lancia": ("y",),
        "Mazda": ("121", "mx-3"), "Nio": ("firefly",), "Renault": ("a 290",), "Rover": ("25", "200", "214", "216"),
        "Skoda": ("favorit",)},
    "kompaktklasse": {
        "Alfa Romeo": ("145", "146"), "Chrysler": ("neon",), "Citroen": ("zx",), "Daewoo": ("nexia",), "Fiat": ("brava",),
        "Honda": ("concerto",), "Hyundai": ("lantra",), "Kia": ("ev4", "k4", "sephia", "shuma"), "Lada": ("samara",),
        "Nissan": ("100 nx", "sunny"), "Peugeot": ("301", "309"), "Rover": ("45", "400", "414", "416", "420"),
        "Toyota": ("paseo",), "VW": ("xl1",), "Volvo": ("440", "460", "480")},
    "mittelklasse": {
        "Alfa Romeo": ("155",), "Cadillac": ("ats", "ats-v", "bls"), "Chevrolet": ("epica", "malibu"), "Daewoo": ("evanda",),
        "Fiat": ("linea", "marea"), "Ford": ("cougar",), "Genesis": ("g 70",), "Honda": ("integra",),
        "Hyundai": ("elantra", "genesis"), "Infiniti": ("g", "q 50", "q 60"), "Kia": ("magentis",),
        "Lancia": ("dedra", "flavia", "lybra"), "Lexus": ("rc", "rc-f"), "Mazda": ("mx-6", "rx-7", "xedos 6"),
        "Mitsubishi": ("sigma",), "Nio": ("et 5",), "Nissan": ("200 sx",), "Renault": ("latitude",), "Rover": ("618", "620"),
        "Subaru": ("wrx",), "Xpeng": ("p7i",)},
    "obere_mittelklasse": {
        "Alfa Romeo": ("164", "166"), "BYD": ("han",), "Cadillac": ("cts", "seville", "sts"), "Chrysler": ("300 m",),
        "Citroen": ("c6", "ds 9", "xm"), "Genesis": ("g 80",), "Honda": ("legend",),
        "Hyundai": ("grandeur", "xg", "8252/AFB", "8252/AGM"),
        "Infiniti": ("m", "q 70"), "Kia": ("opirus",), "Lancia": ("kappa", "thema"), "Lexus": ("es",), "Mazda": ("xedos 9",),
        "Nissan": ("maxima",), "Peugeot": ("605", "607"), "Renault": ("safrane", "vel satis"), "Toyota": ("mirai",),
        "Volvo": ("es90",)},
    "oberklasse": {
        "Bentley": ("arnage", "azure", "brooklands", "mulsanne"), "Cadillac": ("1766/AAL",), "Genesis": ("g90",),
        "Hyundai": ("g90",),
        "Jaguar": ("daimler", "xjr"), "Lancia": ("thesis",), "Lexus": ("ls",), "Lotus": ("emeya",), "Lucid": ("air",),
        "Mercedes-Benz": ("maybach",), "Nio": ("et7",), "Polestar": ("1",), "Rolls-Royce": ("*",)},
    "suv": {
        "Aiways": ("u5", "u6"), "BYD": ("atto 2", "tang"), "Borgward": ("*",), "Cadillac": ("lyriq", "srx", "xt4", "xt5"),
        "Changan": ("*",), "Chery": ("*",), "Citroen": ("n°8",), "Ferrari": ("purosangue",), "Fisker": ("ocean",),
        "GWM": ("wey",), "Genesis": ("gv 60", "gv 80"), "Hyundai": ("ioniq 9", "nexo"), "Infiniti": ("ex", "qx 50"),
        "Jaguar": ("i-pace",), "Kia": ("ev5",), "Leapmotor": ("b10",), "Lexus": ("m", "rz"), "Lotus": ("eletre",),
        "Lucid": ("gravity",), "Lynk-Co": ("& co 02", "& co 08"), "MG": ("mgs6",), "Maxus": ("euniq",), "Mazda": ("cx-9",),
        "Mitsubishi": ("7107/264", "7107/265", "7107/285", "7107/291"),
        "Nio": ("el 6", "el 7", "el 8", "el8", "es8"), "Peugeot": ("4008",), "Polestar": ("3",),
        "Rolls-Royce": ("cullinan", "black badge cullinan"), "Subaru": ("solterra", "tribeca"), "Togg": ("t10x",),
        "Toyota": ("highlander",), "VinFast": ("*",), "Zeekr": ("*",)},
    "gelaendewagen": {
        "Bentley": ("bentayga",), "Chevrolet": ("blazer", "tahoe", "trailblazer"), "Daihatsu": ("feroza",), "Hummer": ("h3",),
        "Hyundai": ("galloper",), "Isuzu": ("monterey", "trooper"), "Kia": ("retona",), "Nissan": ("terrano",),
        "Santana": ("*",), "Ssangyong": ("kyron", "musso"), "Toyota": ("4-runner",)},
    "sportwagen": {
        "Alfa Romeo": ("4 c", "8c", "gtv"), "BMW": ("3.0 csl",), "Bugatti": ("*",), "Cadillac": ("xlr",), "Dallara": ("*",),
        "Ferrari": ("*",), "Fiat": ("alfa romeo8c",), "Ford": ("gt",), "Honda": ("nsx",), "KTM": ("*",),
        "Lamborghini": ("gallardo",), "Lexus": ("lc", "lfa", "sc"), "Lotus": ("emira",), "MG": ("cyberster",),
        "Maserati": ("gt2stradale", "mcpura"), "McLaren": ("*",), "Mercedes-Benz": ("slr",), "Nissan": ("300 zx", "301 zx", "gt-r"),
        "Porsche": ("718 4.0",), "Subaru": ("svx",)},
    "mini_vans": {
        "Chevrolet": ("rezzo",), "Daewoo": ("rezzo",), "Daihatsu": ("gran move",), "Fiat": ("multipla",),
        "Mitsubishi": ("space runner",), "Nissan": ("cube",)},
    "grossraum_vans": {
        "Citroen": ("evasion",), "Ford": ("windstar",), "Honda": ("shuttle", "stream"), "Hyundai": ("joice", "trajet"),
        "Lancia": ("phedra", "zeta"), "Lexus": ("lm", "lm350h"), "Maxus": ("mifa",), "Mazda": ("mpv",),
        "Mitsubishi": ("space gear", "space wagon", "7107/262"), "Nissan": ("serena",), "Opel": ("sintra",), "Peugeot": ("806",),
        "Renault": ("avantime",), "Ssangyong": ("rodius",), "Toyota": ("picnic",)},
    "utilities": {
        "BAW": ("*",), "Kia": ("pv5",), "LEVC": ("*",), "Mitsubishi": ("l 300",), "Nissan": ("interstar", "nv 400"),
        "Renault": ("rapid",), "Seat": ("inca",), "Subaru": ("e 12",), "Suzuki": ("carry",)},
}


def _series_by_maker(hsn: str, trade_name: str) -> Optional[str]:
    """KBA series of a missing type from :data:`SERIES_BY_MAKER`, ``None`` if its name has to show it."""
    starts = SERIES_BY_MAKER.get(hsn, {})
    found = [start for start in starts if trade_name.lower().startswith(start)]
    return starts[max(found, key=len)] if found else None


def _catalogue_names(catalogue: pd.DataFrame, types: pd.DataFrame) -> pd.DataFrame:
    """Columns ``brand`` and ``model`` of the missing ``types`` in the spelling of the catalogue, empty without a marque."""
    of_maker = {**catalogue.groupby("hsn").brand.agg(lambda brand: brand.mode()[0]), **MARQUE_OF_MAKER}
    marques = sorted({*catalogue.brand, *of_maker.values()}, key=len, reverse=True)
    names = []
    for hsn, name in zip(types.hsn, types.trade_name):
        text = " ".join(name.replace(",", " ").replace(";", " ").split())
        named = next((marque for marque in marques if text.lower().startswith(marque.lower() + " ")), None)
        brand = named or of_maker.get(hsn, "")
        names.append((brand, f"{brand} {text[len(named) + 1:] if named else text}".strip()))
    return pd.DataFrame(names, columns=["brand", "model"], index=types.index)


def _segment_and_series_by_name(types: pd.DataFrame, series) -> list[set[tuple[str, str]]]:
    """Per row of ``types`` (``brand``, ``hsn``, ``tsn``, ``model``) the pairs of segment and KBA series that its name fits.

    The segment is empty for a series and that of the collective entry for one of its models. The longest name wins, as in
    :meth:`~braunschweig.data.kba.catalogue_additions.CatalogueAdditions.rows_by_series`.
    """
    names = {model: () for model in series if not model.endswith("SONSTIGE")}
    for rules in (catalogue_additions.SERIES_NAMES, TRADE_NAMES):
        names.update({model: (*names[model], *rules[model]) for model in rules if model in names})
    marques, segments = dict(catalogue_additions.MARQUES), {}
    for segment, models in COLLECTIVE_MODELS.items():
        for marque, starts in models.items():
            entry = f"{segment}:{marque}".replace(" ", "")
            names[entry], marques[entry], segments[entry] = starts, (marque,), segment
    rules = catalogue_additions.CatalogueAdditions(
        types=pd.DataFrame(), names=names, without_series=catalogue_additions.WITHOUT_SERIES, cars_by_age=pd.DataFrame(),
        vehicle_types=pd.DataFrame(columns=["hsn", "tsn", "segment", "model"]), motorhomes=pd.DataFrame(), marques=marques)
    found = [set() for _ in range(len(types))]
    for (_, model), rows in rules.rows_by_series(types)[0].items():
        for row in rows:
            found[row].add((segments[model], COLLECTIVE) if model in segments else ("", model))
    return found


def series_of_types(catalogue: pd.DataFrame, missing: pd.DataFrame, series: pd.DataFrame) -> pd.DataFrame:
    """The rows ``hsn, tsn, segment, model`` of the table, see :func:`~braunschweig.data.kba.fleet_tables.load_vehicle_types`.

    Args:
        catalogue: Types of the catalogue, ``brand, hsn, tsn, model, undated``. The model needs a row for one without a year
            (``undated``), for one in a collective entry and for one without a series, not for the others.
        missing: Registered types that the catalogue lacks, ``hsn, tsn, trade_name, registered_cars``.
        series: Rows ``segment, model`` of the national stock of model series.
    """
    given = [_series_by_maker(hsn, name) for hsn, name in zip(missing.hsn, missing.trade_name)]
    motorhomes = set(series.model[series.segment.eq("wohnmobile")])
    rows = [(hsn, tsn, "wohnmobile" if model in motorhomes else "", model)
            for hsn, tsn, model in zip(missing.hsn, missing.tsn, given) if model is not None]
    others = missing[[model is None for model in given]]
    types = pd.concat([catalogue, pd.concat([others, _catalogue_names(catalogue, others)], axis=1).assign(undated=True)],
                      ignore_index=True)
    placed = {(hsn, tsn) for hsn, tsn, *_ in rows}
    for row, places in zip(types.itertuples(), _segment_and_series_by_name(types, dict.fromkeys(series.model))):
        segments = {segment for segment, _ in places}
        if len(segments) > 1:
            raise ValueError(f"{row.hsn}/{row.tsn} {row.model} is in a collective entry and elsewhere: {sorted(places)}")
        if places:
            placed.add((row.hsn, row.tsn))
        rows += [(row.hsn, row.tsn, segment, model) for segment, model in places if segment or row.undated]
    rows += [(*code, ft.UNASSIGNED_SEGMENT, COLLECTIVE) for code in zip(types.hsn, types.tsn) if code not in placed]
    return pd.DataFrame(rows, columns=["hsn", "tsn", "segment", "model"]).drop_duplicates(ignore_index=True)


def oldest_surplus(counted: pd.Series, types: dict[str, set], periods: dict) -> dict[str, list]:
    """The oldest types for which the KBA count of their model series has no room, as ``{series: [type, ...]}``.

    Args:
        counted: Cars of every series by the KBA.
        types: Keys in ``periods`` of the types with the name of the series. Series that share a type are compared together.
        periods: Registered cars and years of every type (:class:`~braunschweig.synthesis.vehicles.variant_power.Period`).
    """
    left, found = {model: set(types[model]) for model in counted.index}, {}
    while left:
        model, keys = left.popitem()
        models = [model]
        while sharing := [other for other, others in left.items() if others & keys]:
            keys = keys.union(*map(left.pop, sharing))
            models += sharing
        surplus = sum(periods[key].stock for key in keys) - counted[models].sum()
        for key in sorted(keys, key=lambda key: (periods[key].start, key)):
            cars = periods[key].stock
            if periods[key].start > LAST_OLD_YEAR or surplus < cars / 2:  # a type moves if at least half of its cars have to
                break
            surplus -= cars
            found.setdefault(" + ".join(sorted(models)), []).append(key)
    return found


def old_types_outside_their_series(data_path: str, table: pd.DataFrame) -> set[tuple[str, str]]:
    """Type codes with the name of a model series whose cars the KBA does not count there.

    The KBA counts only the newer generations of some series: the BMW 7 Series from 2002 on, the Fiat 500 from 2007 on. The
    types with the name of such a series have more registered cars than the series. ASSUMPTION: the oldest types up to
    :data:`LAST_OLD_YEAR` are the surplus, and the KBA assigns them to no segment, because the collective entries of the
    segments have no room for them.

    Args:
        data_path: Folder of the model data.
        table: The other rows of the table (:func:`vehicle_types`).
    """
    lookup, targets, _ = dated_catalogue(data_path, table)
    stock = ft.load_segment_model(data_path).merge(ft.load_model_fuel(data_path), on=["segment", "model"], validate="one_to_one")
    stock = stock[~stock.segment.isin(("wohnmobile", ft.UNASSIGNED_SEGMENT)) & ~stock.model.str.endswith("SONSTIGE")]
    found, cars = set(), Counter()
    for drive, powertrains in (("petrol", ("petrol", "gas")), ("diesel", ("diesel",))):  # the KBA counts gas cars as petrol cars
        counted = (stock["count"] * stock[f"{drive}_share"]).groupby(stock.model).sum()
        types = {}
        for model in counted.index:
            pools = [types_of_series(lookup, model, powertrain) for powertrain in powertrains]
            types[model] = {key for pool in pools if pool is not None
                            for key in zip(pool.hsn, pool.tsn, pool.power_kw) if key in targets.periods}
        for name, keys in oldest_surplus(counted[counted > 0], types, targets.periods).items():
            found |= {key[:2] for key in keys}
            cars[name] += sum(targets.periods[key].stock for key in keys)
    LOG.info("%d old types with %d cars have the name of a series but no room in it: %s", len(found), sum(cars.values()),
             "; ".join(f"{name} {number}" for name, number in cars.most_common(40)))
    return found


def vehicle_types(data_path: str, workbook: Path) -> pd.DataFrame:
    """``hsn, tsn, trade_name, registered_cars, segment, model`` of every registered type that needs a row."""
    folder = Path(data_path) / ft.KBA_SUBDIR
    registered = registered_types(workbook)
    published = catalogue_additions.ratings(vehicle_emissions.read(folder / vehicle_emissions.TABLE))
    periods = VariantTargets.read(folder / MODEL_TABLE, model_age=True).periods
    codes = list(zip(registered.hsn, registered.tsn))
    rated = {code for code in codes if published.get(code, (0, ""))[1] in OFFICIAL_FUELS}
    undated = {code for code in rated if (*code, published[code][0]) not in periods}

    columns = ["brand", "hsn", "tsn", "model"]
    catalogue = pd.concat([pd.read_csv(Path(data_path) / HSN_TSN_RELATIVE_PATH, dtype={"hsn": str, "tsn": str})[columns],
                           catalogue_additions.read_supplement(data_path)[columns]], ignore_index=True)
    catalogue["undated"] = [code in undated for code in zip(catalogue.hsn, catalogue.tsn)]
    listed = set(zip(catalogue.hsn, catalogue.tsn))
    missing = registered[[code in rated and code not in listed for code in codes]]
    unsupported = registered[[code in published and code not in rated for code in codes]]
    LOG.info("%d registered types, %d with a published rating and fuel. The catalogue lacks %d of these, with %d cars. %d types "
             "with %d cars have a fuel code the model does not know.", len(registered), len(rated), len(missing),
             missing.registered_cars.sum(), len(unsupported), unsupported.registered_cars.sum())
    table = series_of_types(catalogue, missing, ft.load_segment_model(data_path)).merge(
        registered, on=["hsn", "tsn"], validate="many_to_one")
    table = table[["hsn", "tsn", "trade_name", "registered_cars", "segment", "model"]]
    old = old_types_outside_their_series(data_path, table)
    old = registered[[code in old for code in codes]].assign(segment=ft.UNASSIGNED_SEGMENT, model=COLLECTIVE)
    table = pd.concat([table, old[table.columns]], ignore_index=True)
    without = table[table.segment.eq(ft.UNASSIGNED_SEGMENT)]
    LOG.info("%d types with %d cars belong to no segment, the most frequent: %s", len(without), without.registered_cars.sum(),
             "; ".join(f"{row.trade_name} {row.registered_cars}" for row in without.nlargest(20, "registered_cars").itertuples()))
    return table.sort_values(["model", "segment", "hsn", "tsn"], ignore_index=True)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data-path", type=Path, default=REPO / "eqasim-data" / "data")
    parser.add_argument("--workbook", type=Path, default=None,
                        help=f"KBA FZ 6 (default: <data-path>/braunschweig/kba/{WORKBOOK.as_posix()})")
    parser.add_argument("--out-dir", type=Path, default=None, help="default: <data-path>/braunschweig/kba/derived")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    derived = args.data_path / ft.KBA_SUBDIR
    table = vehicle_types(str(args.data_path), args.workbook or derived.parent / WORKBOOK)
    write(table, (args.out_dir or derived) / ft.VEHICLE_TYPES_TABLE,
          "Registered vehicle types that the scraped type catalogue lacks, cannot date or cannot place, with their KBA model "
          "series. 1 January 2026. Type codes, names and cars: KBA FZ 6.1. Series: own assignment.",
          "scripts/build_kba_vehicle_types.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
