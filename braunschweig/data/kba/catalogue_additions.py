"""What the scraped type catalogue lacks for the model series of the KBA (ADR-0295).

The engine step looks up the vehicle types of a car by the name of its model series. For many registered cars
``hsn_tsn_lookup.csv`` has no type there, or types of another series, for two reasons:

* **Other names.** It files the VW Transporter as "T5", the petrol Ford Ecosport as "Eco Sport" and the electric Mercedes GLA
  as "EQA", and one type code can stand for several series. :data:`SERIES_NAMES` lists the names of a series, :data:`MARQUES`
  its marques. Check for a name: the registered cars of its types (KBA FZ 6.1) against those of the series and drive type, in
  ``type_catalogue_coverage.csv`` of the run ``fleet-powertrain-first-residents-2026-12-23``.
* **Missing types.** The catalogue follows the type classes of the insurers, which have no motorhomes, few vans and few sports
  cars. The lists of the KBA have them: ``kba_vehicle_types.csv`` with the cars and the series (FZ 6.1),
  ``fleet_emissions.json`` with the rating and the fuel (SV 2.2.1), and ``fleet_displacement.json`` with the displacement
  (SV 4.2). The first table also gives the types of models that the KBA counts in no series, only in the collective entry of a
  segment ("Sonstige").
* **Types the KBA does not publish.** :data:`TABLE` holds types without a public type code and types younger than the lists,
  with a source per row.

The catalogue also knows only the types built for gas. Half of the gas cars left the factory as petrol cars and keep the type
code of a petrol car (:meth:`CatalogueAdditions.with_registrations`). For half of the motorhomes the KBA publishes no rating.
They get the types of similar motorhomes (:meth:`CatalogueAdditions.motorhome_types`).
"""

from __future__ import annotations

import logging
import os
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import TYPE_CHECKING, Optional

import numpy as np
import pandas as pd

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.data.kba.hsn_tsn import (
    FLEET_BRAND_TO_HSN_TSN, OFFICIAL_FUELS, _model_tail, _technical_family, canonical_brand,
)
from braunschweig.synthesis.vehicles.power import KW_PER_METRIC_HP
from braunschweig.synthesis.vehicles.variant_power import Period

if TYPE_CHECKING:
    from braunschweig.synthesis.vehicles.variant_power import VariantTargets

logger = logging.getLogger(__name__)

#: Committed table of the missing types, written by hand, next to the derived KBA tables.
TABLE = "type_catalogue_supplement.csv"
#: Another one with the displacement of types that the KBA list SV 4.2 lacks.
DISPLACEMENT_TABLE = "type_displacement_supplement.csv"
_COLUMNS = ["brand", "hsn", "tsn", "model", "power_kw", "displacement_ccm", "fuel"]

#: Official fuel codes of the types built for gas (KBA SV 1): liquefied gas, petrol and liquefied gas, petrol and natural gas,
#: natural gas.
GAS_CODES = ("0005", "0006", "0007", "0009")
#: Words that mark a type built for gas. The scraped catalogue also calls petrol types gas types, such as the Renault Clio 1.2.
_GAS_WORDS = re.compile(r"\b(?:cng|lpg|ngt|afv|autogas|erdgas|natural ?(?:gas|power)|(?:bi|eco|flex|tri|dual)[ -]?(?:fuel|power)"
                        r"|blue[ -]?power|g[ -]?tron|g[ -]?tec|tgi|316 ?g)\b", re.IGNORECASE)

#: First word of a KBA series -> marques of its types, where they are not just the one of
#: :func:`~braunschweig.data.kba.hsn_tsn.canonical_brand`. They count for the names in :data:`SERIES_NAMES` only.
MARQUES: dict[str, tuple[str, ...]] = {
    "ALPINE": ("Alpine", "Renault"),
    "ASTON": ("Aston Martin",),
    "AUSTIN": ("Austin", "Mini"),
    "BENTLEY": ("Bentley",),
    "CHEVROLET": ("Chevrolet", "Daewoo"),
    "DS": ("Citroen",),
    "FERRARI": ("Ferrari",),
    "GWM": ("GWM",),
    "HYUNDAI": ("Hyundai", "Genesis"),
    "JEEP": ("Jeep", "Chrysler"),
    "KGM": ("Ssangyong",),
    "LEAPMOTOR": ("Leapmotor",),
    "MG": ("MG", "Rover"),
    "MORGAN": ("Morgan",),
    "SEAT": ("Seat", "Cupra"),
    "XPENG": ("Xpeng",),
}

#: KBA model series -> names of its types. A name is the first words after the marque (lower case, "," and "/" as blanks), with
#: ``*`` for any words in between. A maker number in front (``0708/300 sl``) limits it to the types of that maker. A type code
#: ``HSN/TSN`` stands for one type whose name is wrong, says nothing or fits several series; the insurers' type classes
#: (https://www.dieversicherer.de/typklassen) give the model of a code. A type belongs to the series with the longest name for
#: it: "Focus C-Max" to FORD C-MAX, not to FORD FOCUS. Series with the same name share its types. The family name of a series
#: counts as well, but any name listed here beats it. That is why a series like TOYOTA COROLLA lists its own name: otherwise
#: its types would also belong to TOYOTA COROLLA VERSO, which has the same family name.
SERIES_NAMES: dict[str, tuple[str, ...]] = {
    "ALFA ROMEO ALFA SPIDER": ("2.0 jtdm spider", "2.4 jtdm spider"),
    "ALPINE A110": ("a 110", "alpine a 110"),
    "ASTON MARTIN V8": ("v8 vantage",),
    "AUDI A1": ("s1",),
    "AUDI A3": ("s3", "rs 3"),
    # Without the RS 4: the KBA counts it in no series, as it does the M3 and the petrol M5 of BMW.
    "AUDI A4": ("s4", "80", "90", "cabrio", "kabrio"),
    "AUDI A5": ("s5", "rs 5"),
    # There is no estate of the A7; the "A7 3.0 TDI Avant" of the catalogue is an A6.
    "AUDI A6": ("s6", "rs 6", "rs6", "a7 * avant"),
    "AUDI A7": ("s7", "rs 7", "rs7"),
    "AUDI A8": ("s8",),
    "AUDI E-TRON GT": ("rs e-tron gt", "s e-tron gt"),
    "AUDI Q2": ("sq 2",),
    "AUDI Q3": ("rs q3",),
    "AUDI Q5": ("sq 5", "sq5"),
    "AUDI Q6": ("sq 6",),
    "AUDI Q7": ("sq 7",),
    "AUDI Q8": ("sq 8", "rs q8", "rs q84.0", "50 e-tron", "55 e-tron", "s e-tron"),
    "AUDI TT": ("tts",),
    "AUSTIN MINI": ("cooper", "mk ii", "1000"),
    "BENTLEY CONTINENTAL": ("continental",),
    "BMW 1ER": ("m 135", "m 140", "7909/AAU"),
    "BMW 2ER": ("m 235", "m 240", "m2", "m 2"),
    "BMW 3ER": ("m 340", "active-hybrid 3"),
    "BMW 4ER": ("i 4", "m 4", "m4", "m 440"),
    # The type codes are the plug-in M5.
    "BMW 5ER": ("i5", "i 5", "m 550", "active-hybrid 5", "7909/ADP", "7909/ADQ"),
    "BMW 7ER": ("i7", "i 7", "m 760", "active-hybrid 7"),
    "BMW 8ER": ("m8", "m 850"),
    "BMW X1": ("ix1", "i x1"),
    "BMW X2": ("ix2", "x 20 d"),
    "BMW X3": ("ix 3",),
    "CHEVROLET AVEO": ("aveo", "kalos aveo"),
    "CHEVROLET LACETTI": ("lacetti",),
    "CHEVROLET MATIZ": ("matiz",),
    "CHEVROLET NUBIRA": ("nubira",),
    "CHRYSLER 300C": ("300 c",),
    "CHRYSLER VOYAGER": ("grand voyager",),
    "CITROEN BERLINGO": ("e-berlingo",),
    "CITROEN C-CROSSER": ("c crosser",),
    "CITROEN C-ELYSEE": ("c elysee",),
    "CITROEN C-ZERO": ("c zero",),
    "CITROEN C3": ("e-c3",),
    "CITROEN C4": ("c4", "e-c4"),
    "CITROEN C4 CACTUS": ("c4 cactus", "c4 * cactus"),
    "CITROEN C5": ("e-c5", "c 5"),
    "DACIA BIGSTER": ("duster bigster",),
    "DACIA DOKKER": ("lodgy dokker", "logan * dokker"),
    "DACIA DUSTER": ("duster bigster", "logan * duster"),
    "DACIA LODGY": ("lodgy dokker", "logan * lodgy"),
    "DACIA LOGAN": ("logan * dokker", "logan * duster"),
    "DS 3": ("ds 3",),
    "DS 4": ("ds 4",),
    "DS 5": ("ds 5",),
    "DS 7": ("ds 7",),
    "FERRARI 488": ("488",),
    "FERRARI F 430": ("f430",),
    "FIAT 500": ("abarth 500 e",),
    "FIAT DOBLO": ("e-doblo",),
    "FIAT FREEMONT": ("journey",),
    "FIAT PUNTO": ("grande punto",),
    "FIAT ULYSSE": ("e-ulysse", "e-ulysee"),
    "FORD C-MAX": ("focus c-max", "focus * c-max", "grand c-max"),
    "FORD ECOSPORT": ("eco sport",),
    "FORD GALAXY": ("galaxy s-max",),
    "FORD GRAND C-MAX": ("grand c-max",),
    "FORD KA": ("ka+", "street ka"),
    "FORD S-MAX": ("galaxy s-max",),
    "FORD TRANSIT CONNECT": ("tourneo connect",),
    "FORD TRANSIT COURIER": ("tourneo courier", "e-tourneo courier"),
    "FORD TRANSIT CUSTOM": ("e-transit e-tourneo custom",),
    # The KBA counts this older plug-in Custom here, not as FORD TRANSIT CUSTOM.
    "FORD TRANSIT, TOURNEO": ("transit tourneo custom 1.0 hybrid",),
    "GWM ORA 03": ("ora 03", "ora funky cat"),
    "GWM WEY 05": ("wey 05", "wey coffee 01"),
    "HONDA E:NY1": ("e:ny 1",),
    "HONDA S2000": ("s 2000",),
    "HYUNDAI COUPE": ("lantra * coupe", "s-coupe"),
    "HYUNDAI GV70": ("gv 70",),
    "HYUNDAI H-1 STAREX": ("starex",),
    "HYUNDAI IONIQ5": ("ionic 5",),
    "INFINITI FX, QX70": ("qx 70",),
    "INFINITI Q30": ("q 30",),
    "JAGUAR XF": ("xfr", "xfr-s"),
    "JAGUAR XK": ("xkr", "xkrs"),
    "JEEP CHEROKEE": ("cherokee",),
    "JEEP COMMANDER": ("grand cherokee commander",),
    "JEEP GRAND CHEROKEE": ("grand cherokee commander",),
    "KGM KORANDO": ("korando",),
    "KGM REXTON": ("rexton",),
    "KGM TIVOLI": ("tivoli", "xlv"),
    "KGM TORRES": ("torres", "torre"),
    "KIA CEED": ("xceed",),
    "KIA NIRO": ("e-niro",),
    "KIA SOUL": ("e-soul",),
    "KIA SPORTAGE": ("sportsage",),
    "LADA GRANTA": ("2192", "2194"),
    "LANCIA MUSA": ("idea lancia",),
    "LANCIA VOYAGER": ("grand voyager",),
    "LAND ROVER RANGE ROVER": ("p530", "sv p615"),
    "LAND ROVER RANGE ROVER SPORT": ("sports p530", "sports sv p635"),
    "LEAPMOTOR C10": ("c10",),
    "LEAPMOTOR T03": ("t03",),
    "LEXUS GS": ("gs-f",),
    "MASERATI GHIBLI": ("ghibli d quattroporte", "ghibli s quattroporte", "ghibli quattroporte"),
    "MASERATI GRECALE": ("gregale",),
    "MASERATI LEVANTE": ("trofeo",),
    "MASERATI QUATTROPORTE": ("ghibli d quattroporte", "ghibli s quattroporte", "ghibli quattroporte"),
    "MERCEDES A-KLASSE": ("amg a", "a35"),
    "MERCEDES AMG GT": ("amg gts", "gt", "gt-c", "gt-r", "gt-s"),
    "MERCEDES C-KLASSE": ("amg c", "clc"),
    "MERCEDES CITAN": ("e-citan",),
    "MERCEDES CLA-KLASSE": ("amg cla",),
    "MERCEDES CLE": ("amg cle",),
    "MERCEDES CLS": ("amg cls",),
    # Maker number 0708 is the time from 1989 on. With the older 0709 the types would have more cars than registered.
    "MERCEDES E-KLASSE": ("eqe", "amg eqe", "amg e", "0708/200 e", "0708/220 e", "0708/230 e", "0708/260 e",
                          "0708/280 e", "0708/300 e", "0708/320 e", "0708/400 e", "0708/500 e", "0708/200 te", "0708/220 te",
                          "0708/230 te", "0708/280 te", "0708/300 te", "0708/320 te", "0708/220 ce", "0708/230 ce",
                          "0708/300 ce", "0708/320 ce", "0708/200 d", "0708/250 d", "0708/300 d", "0708/250 td",
                          "0708/300 td", "0708/300 t td"),
    "MERCEDES E-KLASSE COUPE": ("e * coupe", "amg e * coupe", "amg e * cabrio", "1313/e * cabrio", "2222/e * cabrio"),
    "MERCEDES G-KLASSE": ("amg g", "0708/300 ge", "0708/230 ge", "0708/300 gd", "0708/290 gd", "0710/290 gd", "0708/350 gd",
                          "0708/250 gd"),
    "MERCEDES GL-KLASSE, GLS": ("gls", "amg gls", "maybach gls"),
    "MERCEDES GLA": ("eqa", "amg gla"),
    "MERCEDES GLB": ("eqb", "amg glb"),
    "MERCEDES GLK, GLC": ("glc", "amg glc", "eqc"),
    "MERCEDES L 300-REIHE": ("207 d", "207 kb", "208 d", "208 kombi-kleinbus", "209 d", "210 d", "210 kb", "210 kombi-kleinbus",
                             "310 d"),
    "MERCEDES ML-KLASSE, GLE": ("gle", "amg gle"),
    "MERCEDES S-KLASSE": ("eqs", "amg s", "0708/260 se", "0708/280 se", "0708/300 se", "0708/400 se", "0708/400 420 se",
                          "0708/420 se", "0708/500 se", "0708/560 se", "0708/600 se", "0708/300 350 s"),
    "MERCEDES SL": ("amg sl", "0708/280 sl", "0708/300 sl", "0708/320 sl", "0708/420 sl", "0708/500 sl", "0708/600 sl"),
    "MERCEDES SLK, SLC": ("slc", "amg slc"),
    "MERCEDES V-KLASSE": ("eqv",),
    "MERCEDES VIANO": ("viano",),
    "MERCEDES VITO": ("e-vito", "viano"),
    "MG ROEWE 3": ("mg3",),
    "MG ROEWE 4": ("mg4",),
    "MG ROEWE 5": ("mg5",),
    "MG ROEWE MARVEL": ("marvel",),
    "MG ROEWE RX6": ("hs", "ehs"),
    "MG ROEWE S5": ("mgs5",),
    "MG ROEWE ZS": ("zs",),
    "MG ROVER 75, MG ZT": ("75", "mg zt"),
    "MG ROVER MGF, MG TF": ("mgf", "mg tf"),
    # With the maker number of BMW, because the British Mini (AUSTIN MINI) stands under the same marque.
    "MINI MINI": ("0005/cooper", "0005/one", "0005/jcw", "0005/jwc", "0005/john", "0005/countryman", "0005/aceman"),
    "MITSUBISHI MIRAGE, SPACE STAR": ("space star 1.0", "space star 1.2"),
    "MITSUBISHI PAJERO": ("pajero",),
    "MITSUBISHI PAJERO PININ": ("pajero pinin",),
    "MORGAN 4/4": ("4 4",),
    "NISSAN 350Z": ("350 z",),
    "NISSAN 370Z": ("370 z",),
    "NISSAN ALMERA": ("almera",),
    "NISSAN ALMERA TINO": ("almera tino",),
    "NISSAN NV200": ("nv 200", "e-nv 200"),
    "NISSAN NV300": ("nv 300",),
    "NISSAN PRIMASTAR": ("nv 300",),
    "NISSAN QASHQAI": ("qasqai",),
    "OPEL GRANDLAND X": ("e-grandland",),
    "OPEL ZAFIRA": ("zafira", "zafira-a", "zafira-b", "zafira-c"),
    "OPEL ZAFIRA LIFE": ("zafira life", "vivaro zafira", "vivaro electric zafira"),
    # The catalogue has wrong numbers: two types of the 2008 stand as 208, types of the 306 as 308 and 309, and types of the 308
    # and the 508 as 301, 309, 509, 510 and 511.
    "PEUGEOT 2008": ("e-2008", "1889/ACE", "1889/ACF"),
    "PEUGEOT 206": ("206+",),
    "PEUGEOT 208": ("e-208",),
    "PEUGEOT 3008": ("e-3008",),
    "PEUGEOT 306": ("3003/824", "3003/840"),
    "PEUGEOT 308": ("e-308", "1889/AEL", "2525/ACU", "2525/ACV", "3003/AZN"),
    "PEUGEOT 408": ("e-408",),
    "PEUGEOT 5008": ("e-5008",),
    "PEUGEOT 508": ("509", "1889/AEB", "2525/ACW"),
    "PEUGEOT RIFTER": ("e-rifter",),
    # The catalogue counts the 911 up as well. The types of this series from 1989 on have as many cars as the KBA counts in it.
    "PORSCHE 911": ("912 3.6", "912 3.8", "912 carrera", "913 carrera", "914 carrera"),
    "PORSCHE BOXSTER": ("718 boxster",),
    "PORSCHE CAYMAN": ("718 cayman",),
    "PORSCHE PANAMERA": ("0583/AOD", "0583/AOE"),
    "RENAULT AUSTRAL": ("3333/BPV",),
    "RENAULT CAPTUR": ("clio captur", "captur clio", "3333/BOU"),
    "RENAULT CLIO": ("clio captur", "captur clio"),
    "RENAULT ESPACE": ("grand espace", "3333/BPV"),
    "RENAULT MEGANE": ("3333/BPN",),
    "RENAULT R19": ("r 19",),
    "RENAULT R4": ("r 4",),
    "RENAULT R5": ("r 5",),
    "RENAULT RAFALE": ("3333/BPV",),
    "RENAULT SCENIC": ("megane scenic", "3333/BPN"),
    "RENAULT SYMBIOZ": ("captur symbioz", "3333/BOU"),
    "SAAB 9-3": ("900",),
    "SEAT ATECA": ("ateca",),
    "SEAT LEON": ("leon",),
    "SEAT TAVASCAN": ("tavascan", "tavascan4-drive"),
    "SKODA OCTAVIA": ("8004/AYS",),
    "SMART FORTWO": ("0.6", "0.7 cabrio", "0.8 cdi", "brabus 0.6"),
    "SMART ROADSTER": ("0.7 roadster", "brabus 0.7"),
    "SUBARU CROSSTREK": ("xv",),
    "SUBARU JUSTY": ("sirion 1.0 subaru",),
    "SUBARU LEGACY": ("7106/ADJ",),
    "SUBARU OUTBACK": ("2.5 awd", "7106/ADJ"),
    "SUZUKI S-CROSS": ("sx 4 1.4 hybrid", "sx 4 s-cross", "8306/ACA", "8306/ACB", "8306/ACC", "8306/ACD", "8306/ACK",
                       "8306/ACL", "8306/ACM", "8306/ACN"),
    "SUZUKI SAMURAI": ("sj 410",),
    "SUZUKI SWACE": ("swace1.8",),
    "SUZUKI VITARA": ("e vitara",),
    # The 2.0 hybrids of 2025 have only the end of their code as a name: "ZE1HE(EU,M)", as Corolla Cross "XG1TJ(JP,M)".
    "TOYOTA COROLLA": ("corolla", "eu m", "jp m"),
    "TOYOTA COROLLA VERSO": ("corolla verso",),
    "TOYOTA MR-2": ("mr 2",),
    "TOYOTA PRIUS": ("prius",),
    "TOYOTA PRIUS PLUS": ("prius+",),
    "TOYOTA PROACE": ("crosscamp",),
    "TOYOTA RAV 4": ("rav4",),
    "TOYOTA VERSO": ("verso",),
    "TOYOTA VERSO-S": ("verso-s",),
    "TOYOTA YARIS": ("yaris",),
    "TOYOTA YARIS VERSO": ("yaris verso",),
    "VOLVO 40": ("v 40", "s 40"),
    "VOLVO 60": ("v60", "v 60", "s 60"),
    "VOLVO 70": ("v 70", "s 70", "c 70", "850"),
    "VOLVO 80": ("s 80",),
    "VOLVO 90": ("v90", "v 90", "s 90", "240", "242", "244", "245", "264", "265", "740", "760", "940", "960"),
    "VOLVO C40": ("c40 xc", "ex ec"),
    "VOLVO V50": ("v 50",),
    "VOLVO XC40": ("c40 xc", "ex ec"),
    "VOLVO XC70": ("v 70 awd xc 70",),
    "VW BEETLE": ("new beetle",),
    "VW CADDY": ("abt e-caddy",),
    "VW ID.4, ID.5": ("id.5",),
    "VW JETTA": ("bora",),
    # The KBA counts T1 to T3 as VW TYP 2.
    "VW TRANSPORTER": ("t4", "t5", "t6", "t7", "t 7", "2.0 tdi transporter", "e-transporter", "abt e-caravelle"),
    "VW TYP 2": ("t1", "t2", "t3"),
    "XPENG G6": ("g6",),
    "XPENG G9": ("g9",),
}

#: First word of a KBA series -> names of models that the KBA counts in no series, only in its collective entries, although a
#: series has the same family name: the Citroen Xsara Picasso is not in CITROEN XSARA. No series gets their types.
WITHOUT_SERIES: dict[str, tuple[str, ...]] = {
    "ALFA": ("gt 1300 junior", "gt 1600 junior"),
    "CITROEN": ("xsara picasso",),
    "MITSUBISHI": ("space gear", "space runner", "space wagon"),
}

_MOTORHOMES = "wohnmobile"
#: These motorhomes are trucks. They have nothing in common with the only van of the marque, MAN TGE.
_TRUCKS = "MAN SONSTIGE"

_TYPE_CODE = re.compile("[0-9]{4}/[0-9A-Z]{3}")
#: Claim of a series on a type that is listed by its code. A name counts less, see :meth:`CatalogueAdditions.rows_by_series`.
_BY_CODE = 100

#: First year of the type codes in letters. The KBA gives them to the types of a maker in alphabetical order.
FIRST_YEAR_OF_LETTER_CODES = 2005
#: Years from the first to the last registration of a type, like ``scripts/build_fleet_variant_power.py`` assumes.
ASSUMED_YEARS_ON_SALE = 5
#: Fewer dated types than this say nothing about the year of a combination of emission codes.
MINIMUM_DATED_TYPES = 5
#: How far two types are apart in years: the years between them plus this many times the logarithm of the ratio of their ratings.
#: A rating 10 % higher counts like three years. See :meth:`CatalogueAdditions.with_displacements`.
YEARS_PER_RATING = 30
#: Where the displacement of an added type comes from, see :meth:`CatalogueAdditions.label_displacements`.
_DISPLACEMENT_SOURCES = ("sv42", "looked_up", "similar_type", "unknown", "not_applicable")
#: Fuels of the types without a combustion engine. Their displacement is 0, as in the catalogue.
_WITHOUT_COMBUSTION = ("Elektro", "Wasserstoff/Elektro")


def ratings(emissions: Mapping) -> dict[tuple[str, str], tuple[int, str]]:
    """Rating in kW and fuel code of every type code for which the KBA publishes exactly one of each (SV 2.2.1)."""
    published = defaultdict(set)
    for (hsn, tsn, power_kw), fuels in emissions.items():
        published[hsn, tsn].update((power_kw, fuel) for fuel in fuels)
    return {code: next(iter(pairs)) for code, pairs in published.items() if len(pairs) == 1}


def _code_number(tsn: str) -> int:
    """Position of a type code in letters among those of its maker: 0 for AAA, 1 for AAB."""
    number = 0
    for letter in tsn:
        number = 26 * number + ord(letter) - ord("A")
    return number


def _assignment_years(keys: list, periods: Mapping, emissions: Mapping) -> tuple[list[int], list[str]]:
    """Estimated year in which the KBA assigned the type codes (in letters) of ``keys``, and how it was found.

    ASSUMPTIONS, compared with the known years of types that the estimate did not see in ``type_year_check.csv`` of the run
    ``fleet-powertrain-first-residents-2026-12-23``:

    * ``neighbours``: a code is as old as the next dated codes of the same maker.
    * ``emission codes``: for a maker without a dated type, the median year of the types of all makers with the same fuel and
      emission codes, or else of the oldest single code.
    * ``interpolated``: otherwise between the types of the maker dated that way, from the first codes in letters on.
    """
    by_maker, by_combination, by_code = defaultdict(dict), defaultdict(list), defaultdict(list)
    for (hsn, tsn, power_kw), period in periods.items():
        if period.source != "assignment" or not tsn.isalpha():
            continue
        by_maker[hsn][_code_number(tsn)] = period.start
        for fuel, codes in emissions.get((hsn, tsn, power_kw), {}).items():
            by_combination[fuel, codes].append(period.start)
            for code in codes:
                by_code[fuel, code].append(period.start)

    def from_emission_codes(key) -> Optional[float]:
        for fuel, codes in emissions[key].items():
            same = by_combination.get((fuel, codes), ())
            if len(same) >= MINIMUM_DATED_TYPES:
                return np.median(same)
            single = [np.median(years) for code in codes if len(years := by_code.get((fuel, code), ())) >= MINIMUM_DATED_TYPES]
            if single:
                return min(single)
        return None

    ways, makers = [], {}
    for hsn, tsn, power_kw in keys:
        if hsn in by_maker:
            ways.append("neighbours")
            continue
        year = from_emission_codes((hsn, tsn, power_kw))
        ways.append("interpolated" if year is None else "emission codes")
        years = makers.setdefault(hsn, {0: FIRST_YEAR_OF_LETTER_CODES})
        if year is not None:
            years[_code_number(tsn)] = year
    known = {hsn: sorted(years.items()) for hsn, years in {**by_maker, **makers}.items()}
    return [int(np.interp(_code_number(tsn), *zip(*known[hsn])).round()) for hsn, tsn, _ in keys], ways


@dataclass(frozen=True)
class CatalogueAdditions:
    """``types`` in the columns of the catalogue (an empty type code stays empty), ``names`` like :data:`SERIES_NAMES`,
    ``without_series`` like :data:`WITHOUT_SERIES` and ``marques`` like :data:`MARQUES`."""

    types: pd.DataFrame
    names: Mapping[str, tuple[str, ...]]
    without_series: Mapping[str, tuple[str, ...]]
    #: Petrol and gas cars (columns) per age band (KBA FZ 27.7).
    cars_by_age: pd.DataFrame
    #: Types from the lists of the KBA (:func:`~braunschweig.data.kba.fleet_tables.load_vehicle_types`).
    vehicle_types: pd.DataFrame
    #: Registered motorhomes per KBA series or collective entry (index) and drive type (columns). The KBA counts gas and hydrogen
    #: cars as ``petrol``.
    motorhomes: pd.DataFrame
    marques: Mapping[str, tuple[str, ...]] = field(default_factory=lambda: MARQUES)
    #: Share of the cars converted to gas among all cars with the type code of a petrol car, per age band. ``None`` before
    #: :meth:`with_registrations`: gas cars then only get types built for gas.
    converted_share: Optional[np.ndarray] = None
    #: Those of ``vehicle_types`` with a published rating and fuel, in the columns of the catalogue. ``None`` before
    #: :meth:`with_registrations`: the types that the catalogue lacks then stay out.
    rated_types: Optional[pd.DataFrame] = None
    #: Registered cars and years per type code and rating. ``None`` before :meth:`with_registrations`: motorhomes then only get
    #: the types of their own series.
    periods: Optional[Mapping[tuple[str, str, int], Period]] = None
    #: Displacement in cm3 per type code and rating (KBA SV 4.2). ``None`` where the caller of :meth:`with_registrations` does not
    #: need it: the types from the lists of the KBA then have none.
    displacements: Optional[Mapping[tuple[str, str, int], int]] = None
    #: Displacement in cm3 per type code, for types that ``displacements`` lacks (:data:`DISPLACEMENT_TABLE`).
    displacements_by_hand: Mapping[tuple[str, str], int] = field(default_factory=dict)
    #: Where the displacement of the types comes from that the catalogue lacks, by type code and rating. Filled by
    #: :meth:`with_types` and :meth:`with_displacements`, read by :meth:`label_displacements`.
    displacement_sources: dict = field(default_factory=dict)
    #: How many types and cars each step added, replaced or left out, for the report file of the stage. The object that
    #: :meth:`with_registrations` returns fills the same dictionary.
    counts: dict = field(default_factory=dict)

    @cached_property
    def series(self) -> Mapping[str, tuple[str, ...]]:
        """Names of every KBA series that the additions know, empty where only the lists of the KBA give types."""
        return {**dict.fromkeys([*self.motorhomes.index, *self.vehicle_types.model], ()), **self.names}

    def with_registrations(self, emissions: Mapping, targets: VariantTargets, displacements: Optional[Mapping] = None,
                           ) -> tuple[CatalogueAdditions, VariantTargets]:
        """Add what the KBA publishes per vehicle type: the cars (FZ 6.1, in ``targets`` and ``vehicle_types``), the rating, the
        fuel and the emission codes (SV 2.2.1, ``emissions``) and the displacement (SV 4.2, ``displacements``).

        The types of ``vehicle_types`` that ``targets`` does not date get an estimated year (:func:`_assignment_years`).

        ASSUMPTION: the gas cars of an age that no type built for gas explains are petrol cars converted to liquefied gas, with
        the same share in every series. A trace of them is left where those types explain all gas cars of an age, because the gas
        cars of a series that was never built for gas are converted ones at any age.
        """
        rated = self._with_ratings(emissions, targets.fuel_codes)
        keys = list(zip(rated.hsn, rated.tsn, rated.power_kw))
        undated = [i for i, key in enumerate(keys) if key not in targets.periods]
        years, ways = _assignment_years([keys[i] for i in undated], targets.periods, emissions)
        cars = rated.registered_cars.to_numpy()
        estimated = {keys[i]: Period(int(cars[i]), year, year + ASSUMED_YEARS_ON_SALE - 1, "assignment")
                     for i, year in zip(undated, years)}
        targets = replace(targets, periods={**targets.periods, **estimated})
        by_way = Counter()
        for i, way in zip(undated, ways):
            by_way[way] += int(cars[i])
        self.counts["estimated_years"] = {"types": len(undated), "cars_by_way": dict(by_way)}
        logger.info("[catalogue_additions] %d types with %d cars from the lists of the KBA get an estimated year, cars by way: %s.",
                    len(undated), cars[undated].sum(), dict(by_way))

        built = np.zeros(len(ft.AGE_BAND_LABELS))
        for key, fuels in emissions.items():
            if key in targets.periods and not fuels.keys().isdisjoint(GAS_CODES):
                built += targets.cars_by_age(key)
        petrol, gas = (self.cars_by_age[name].to_numpy(dtype=float) for name in ("petrol", "gas"))
        converted = np.clip(gas - built, 1.0, None)
        share = converted / (petrol + converted)
        count = self.counts["gas_cars"] = {"registered": round(gas.sum()), "of_types_built_for_gas": round(built.sum())}
        logger.info("[catalogue_additions] %d gas cars, %d of types built for gas. Converted later, per 1,000 cars with the type "
                    "of a petrol car: %s.", *count.values(),
                    ", ".join(f"{band} {1000 * value:.1f}" for band, value in zip(ft.AGE_BAND_LABELS, share)))
        additions = replace(self, converted_share=share, rated_types=rated, periods=targets.periods, displacements=displacements)
        return additions, targets

    def _with_ratings(self, emissions: Mapping, fuel_codes: Mapping) -> pd.DataFrame:
        """The types of ``vehicle_types`` with a published rating and fuel, in the columns of the catalogue. The displacement
        is unknown (NaN), except for cars without a combustion engine."""
        types = self.vehicle_types.drop_duplicates(["hsn", "tsn"])
        published = ratings(emissions)
        rating = [published.get(code, (0, "")) for code in zip(types.hsn, types.tsn)]
        # A fuel code that the KBA list SV 4.2 contradicts or that the model does not know is no use. The KBA publishes the
        # ratings only for type codes in letters, and only these can be dated.
        usable = np.array([fuel in OFFICIAL_FUELS and tsn.isalpha() and fuel_codes.get((hsn, tsn, power_kw), fuel) == fuel
                           for hsn, tsn, (power_kw, fuel) in zip(types.hsn, types.tsn, rating)], dtype=bool)
        cars = types.registered_cars.to_numpy()
        count = self.counts["types_of_the_kba_lists"] = {
            "with_rating": int(usable.sum()), "all": len(types),
            "cars_with_rating": int(cars[usable].sum()), "cars": int(cars.sum())}
        emit = logger.info if 2 * count["cars_with_rating"] >= count["cars"] else logger.warning
        emit("[catalogue_additions] %d of %d types from the lists of the KBA have a rating, with %d of %d cars.", *count.values())
        power_kw = np.array([power_kw for power_kw, _ in rating], dtype=int)[usable]
        fuel = [OFFICIAL_FUELS[code] for (_, code), use in zip(rating, usable) if use]
        return pd.DataFrame(dict(
            brand="", hsn=types.hsn[usable], tsn=types.tsn[usable], model=types.trade_name[usable], power_kw=power_kw,
            power_ps=(power_kw / KW_PER_METRIC_HP).round().astype(int), fuel=fuel, _official_fuel=True,
            displacement_ccm=[0.0 if name in _WITHOUT_COMBUSTION else np.nan for name in fuel], registered_cars=cars[usable]))

    def official_fuels(self) -> dict[tuple[str, str, int], str]:
        """Fuel of the types from the lists of the KBA, by type code and rating."""
        rated = self.rated_types
        return {} if rated is None else dict(zip(zip(rated.hsn, rated.tsn, rated.power_kw), rated.fuel))

    def with_petrol_types(self, catalogue: pd.DataFrame) -> pd.DataFrame:
        """The catalogue after :func:`~braunschweig.data.kba.hsn_tsn._official_catalogue`, with the petrol types under other names:
        those it calls gas types without an official fuel code and without a word for gas in the name, and the rotary engines,
        which are petrol cars to the KBA."""
        no_gas = (catalogue.fuel.isin(["Benzin/Autogas", "Benzin/Erdgas"]) & ~catalogue["_official_fuel"]
                  & ~catalogue.model.str.contains(_GAS_WORDS))
        rotary = catalogue.fuel.eq("Wankel")
        count = self.counts["turned_into_petrol_types"] = {
            "called_gas_types": int(no_gas.sum()), "rotary_engines": int(rotary.sum())}
        logger.info("[catalogue_additions] %d types called gas types in the catalogue and %d with a rotary engine are petrol "
                    "types.", *count.values())
        return catalogue.assign(fuel=catalogue.fuel.mask(no_gas | rotary, "Benzin"))

    def with_types(self, catalogue: pd.DataFrame) -> pd.DataFrame:
        """The catalogue plus ``types``, and with the ratings of the KBA where it has another one.

        A type whose code a newer catalogue lists by now is left out. The types from the lists of the KBA only join the types
        of their series (:meth:`with_rated_types`), because their marque is no name of the catalogue.
        """
        catalogue = self._with_published_ratings(catalogue)
        listed = set(zip(catalogue.hsn, catalogue.tsn))
        new = np.array([code not in listed for code in zip(self.types.hsn, self.types.tsn)], dtype=bool)
        added = self.types[new]
        count = self.counts["types_looked_up"] = {
            "added": len(added), "types_of_the_catalogue": len(catalogue), "added_without_a_type_code": int(added.tsn.eq("").sum()),
            "listed_by_now": int((~new).sum())}
        logger.info("[catalogue_additions] %d types added to %d of the catalogue, %d of them without a type code; %d listed "
                    "there by now.", *count.values())
        self.displacement_sources.update(dict.fromkeys(zip(added.hsn, added.tsn, added.power_kw), "looked_up"))
        return pd.concat([catalogue, added[catalogue.columns]], ignore_index=True)

    def _with_published_ratings(self, catalogue: pd.DataFrame) -> pd.DataFrame:
        if self.rated_types is None:
            return catalogue
        rated = self.rated_types
        listed = set(zip(catalogue.hsn, catalogue.tsn, catalogue.power_kw))
        wrong = {(hsn, tsn): (power_kw, power_ps)
                 for hsn, tsn, power_kw, power_ps in zip(rated.hsn, rated.tsn, rated.power_kw, rated.power_ps)
                 if (hsn, tsn, power_kw) not in listed}
        old = list(zip(catalogue.power_kw, catalogue.power_ps))
        new = [wrong.get(code, rating) for code, rating in zip(zip(catalogue.hsn, catalogue.tsn), old)]
        self.counts["ratings_replaced"] = sum(map(tuple.__ne__, new, old))
        logger.info("[catalogue_additions] %d types of the catalogue get the rating of the KBA.", self.counts["ratings_replaced"])
        return catalogue.assign(power_kw=[power_kw for power_kw, _ in new], power_ps=[power_ps for _, power_ps in new])

    def with_rated_types(self, catalogue: pd.DataFrame) -> pd.DataFrame:
        """The catalogue plus the types from the lists of the KBA that it lacks."""
        if self.rated_types is None:
            return catalogue
        listed = set(zip(catalogue.hsn, catalogue.tsn))
        new = [code not in listed for code in zip(self.rated_types.hsn, self.rated_types.tsn)]
        count = self.counts["types_added_from_the_kba_lists"] = {
            "types": sum(new), "cars": int(self.rated_types.registered_cars[new].sum())}
        logger.info("[catalogue_additions] %d types with %d cars from the lists of the KBA, which the catalogue lacks.",
                    *count.values())
        return pd.concat([catalogue, self.rated_types[new]], ignore_index=True)

    def rows_by_series(self, catalogue: pd.DataFrame) -> tuple[dict[tuple[Optional[str], str], np.ndarray], np.ndarray]:
        """Row positions of the types by segment and series, and a mask of the types that belong to these series alone.

        The segment is ``None`` for the types of a series in all its segments. With a segment, the types that only its cars in
        this segment have are added to them. The masked types were found under a listed name or by their code. They belong to
        no other series, whatever their family name is, and to none if they are ``without_series``. A name without a type is
        logged as a warning.
        """
        brands, models, makers = (catalogue[name].to_numpy() for name in ("brand", "model", "hsn"))
        codes = (catalogue.hsn + "/" + catalogue.tsn).to_numpy()
        words = pd.Series([" ".join(_model_tail(brand, model).replace(",", " ").replace("/", " ").split()) + " "
                           for brand, model in zip(brands, models)])
        families = np.array([_technical_family(brand, model) for brand, model in zip(brands, models)], dtype=object)
        without = []

        def claim_by_names(series: str, names: tuple[str, ...]) -> np.ndarray:
            """Per type: 0 without one of the names, else at least 2, the longer the name the higher."""
            token = series.split(" ", 1)[0]
            rows = np.flatnonzero(np.isin(brands, self.marques.get(token, (canonical_brand(token),))))
            claim = np.zeros(len(catalogue), dtype=np.uint8)
            for name in names:
                if _TYPE_CODE.fullmatch(name):
                    found, length = codes[rows] == name, _BY_CODE
                else:
                    maker, _, start = name.rpartition("/")
                    found = words[rows].str.match(re.escape(start).replace(r"\*", ".*") + " ").to_numpy(dtype=bool)
                    if maker:
                        found &= makers[rows] == maker
                    length = 1 + len(re.findall("[^ /*]+", name))
                if not found.any():
                    without.append(f"{series}: {name}")
                claim[rows[found]] = np.maximum(claim[rows[found]], length)
            return claim

        best = np.zeros(len(catalogue), dtype=np.uint8)
        for token, names in self.without_series.items():
            best = np.maximum(best, claim_by_names(token, names))
        kept_out, claims = int((best > 0).sum()), {}
        for series, names in self.series.items():
            claim = claims[None, series] = claim_by_names(series, names)
            own = canonical_brand(series.split(" ", 1)[0])
            if own is not None:  # the family name of a series counts less than any listed name
                claim[(claim == 0) & (brands == own) & (families == _technical_family(own, series))] = 1
            best = np.maximum(best, claim)
        found_by_name, rows_of = int((best > 1).sum()) - kept_out, pd.Series(codes).groupby(codes).indices
        for (segment, series), types in self.vehicle_types.groupby(["segment", "model"]):
            rows = [row for code in types.hsn + "/" + types.tsn for row in rows_of.get(code, ())]
            claims.setdefault((segment or None, series), np.zeros(len(catalogue), dtype=np.uint8))[rows] = _BY_CODE
            best[rows] = _BY_CODE
        by_series = {}
        for (segment, series), claim in claims.items():
            of_series = (claim > 0) & (claim == best)
            if segment is not None and (None, series) in claims:
                of_series |= (claims[None, series] > 0) & (claims[None, series] == best)
            rows = np.flatnonzero(of_series)
            # The catalogue lists some types under two marques of one series, such as Seat and Cupra.
            repeated = pd.Series(codes[rows]).duplicated().to_numpy() & (codes[rows] != "/")
            by_series[segment, series] = rows[~repeated]
        listed = pd.unique(self.vehicle_types.hsn + "/" + self.vehicle_types.tsn)
        found_by_code = sum(code in rows_of for code in listed)
        self.counts["types_by_series"] = {
            "found_by_name": found_by_name, "kept_out_of_every_series": kept_out, "names_without_a_type": without,
            "found_by_code": found_by_code, "listed_by_code": len(listed)}
        emit = logger.warning if without or found_by_code < len(listed) else logger.info
        emit("[catalogue_additions] %d series with listed names: %d types found under them, %d more kept out of every series; "
             "names without a type: %s. %d of %d types from the lists of the KBA are there.", len(self.names), found_by_name,
             kept_out, "; ".join(without) or "none", found_by_code, len(listed))
        return by_series, best > 1

    def with_displacements(self, catalogue: pd.DataFrame, by_series: Mapping) -> pd.DataFrame:
        """The catalogue after :meth:`with_rated_types`, with the displacement of the types added there.

        The KBA list SV 4.2 (``displacements``) gives it for nearly all of them, the table written by hand
        (``displacements_by_hand``) for most others. ASSUMPTION: any other type has the displacement of the most similar type of
        its series (``by_series``, from :meth:`rows_by_series`) that burns the same fuel, by year and rating
        (:data:`YEARS_PER_RATING`). Of several equally similar types the most frequent displacement counts. How often this is
        right: ADR-0295.
        """
        if self.displacements is None:
            return catalogue
        keys = list(zip(catalogue.hsn, catalogue.tsn, catalogue.power_kw))
        displacement = catalogue.displacement_ccm.to_numpy(dtype=float).copy()
        added, source = np.flatnonzero(catalogue.registered_cars.notna()), {}
        for row in added:
            if displacement[row] == 0:
                source[row] = "not_applicable"
            elif keys[row] in self.displacements:
                displacement[row], source[row] = self.displacements[keys[row]], "sv42"
            elif keys[row][:2] in self.displacements_by_hand:
                displacement[row], source[row] = self.displacements_by_hand[keys[row][:2]], "looked_up"
        year = np.array([self.periods[key].start if key in self.periods else np.nan for key in keys])
        rating, burns = np.log(catalogue.power_kw.to_numpy(dtype=float)), catalogue.fuel.str.split("/").str[0].to_numpy()
        known = (displacement > 0) & np.isfinite(year)
        for row in added[np.isnan(displacement[added])]:
            similar = np.unique(np.concatenate([rows for rows in by_series.values() if row in rows]))
            similar = similar[known[similar] & (burns[similar] == burns[row])]
            source[row] = "similar_type" if len(similar) else "unknown"
            if len(similar):
                apart = np.abs(year[similar] - year[row]) + YEARS_PER_RATING * np.abs(rating[similar] - rating[row])
                values, number = np.unique(displacement[similar[np.isclose(apart, apart.min())]], return_counts=True)
                displacement[row] = values[number.argmax()]
        self.displacement_sources.update({keys[row]: name for row, name in source.items()})
        by_source = catalogue.registered_cars.iloc[list(source)].astype(int).groupby(np.array(list(source.values()), dtype=object))
        types, cars = (part.reindex(_DISPLACEMENT_SOURCES, fill_value=0).to_dict() for part in (by_source.size(), by_source.sum()))
        self.counts["displacement_of_added_types"] = {"types": types, "cars": cars}
        emit = logger.warning if cars["similar_type"] + cars["unknown"] > cars["sv42"] else logger.info
        emit("[catalogue_additions] Displacement of the types from the lists of the KBA with a combustion engine: %d types with "
             "%d cars from SV 4.2, %d with %d cars looked up by hand, %d with %d cars from a similar type, %d with %d cars "
             "unknown.",
             *(count[name] for name in _DISPLACEMENT_SOURCES[:4] for count in (types, cars)))
        return catalogue.assign(displacement_ccm=displacement)

    def label_displacements(self, cars: pd.DataFrame) -> None:
        """Add the column ``displacement_source`` to the finished cars.

        ``catalogue``: the scraped type catalogue. ``sv42``: the KBA list SV 4.2. ``looked_up``: a public page
        (:data:`TABLE`, :data:`DISPLACEMENT_TABLE`). ``similar_type``: the assumption of :meth:`with_displacements`. ``unknown``:
        no value. ``not_applicable``: no combustion engine.
        """
        source = pd.Series([self.displacement_sources.get(key, "catalogue") for key in
                            zip(cars.hsn, cars.tsn, cars.engine_power_kw)], index=cars.index, dtype=object)
        cars["displacement_source"] = source.mask(cars.displacement_ccm.isna(), "unknown").mask(
            cars.displacement_ccm.eq(0), "not_applicable")
        count = self.counts["cars_by_displacement_source"] = cars.displacement_source.value_counts().to_dict()
        logger.info("[catalogue_additions] Source of the displacement of %d cars: %s.", len(cars),
                    ", ".join(f"{name} {number}" for name, number in count.items()))

    def motorhome_types(self, catalogue: pd.DataFrame, by_series: Mapping) -> dict[tuple[str, str], tuple[np.ndarray, np.ndarray]]:
        """Per motorhome entry of the KBA the row positions of its types, and the share of their registered cars that counts.

        ``by_series`` holds the types of each series, from :meth:`rows_by_series`. With the shares (types x age bands), the types
        of an entry stand for as many cars as it has motorhomes of their drive type. The types that only its motorhomes have
        count in full. ASSUMPTIONS for the motorhomes that these do not explain:

        * In a series they have the types of the whole series, vans included.
        * In the collective entry of a marque, and in a series without a type of the drive, they have the types of the other
          motorhomes of the marque. Only the trucks of MAN keep to their own.
        * In the collective entry without a marque they have the types of all other motorhomes.
        """
        if self.periods is None:
            return {}
        size, codes = len(catalogue), (catalogue.hsn + "/" + catalogue.tsn).to_numpy()
        # The catalogue lists some types under two marques: only the first row counts.
        cars, place, first = np.zeros(size), np.arange(size), {}
        for row, key in enumerate(zip(catalogue.hsn, catalogue.tsn, catalogue.power_kw)):
            if key in self.periods:
                cars[row], place[row] = self.periods[key].stock, first.setdefault(key, row)
        drives = catalogue.fuel.map(FUEL_STRING_TO_POWERTRAIN)
        drives = drives.where(drives.isin(self.motorhomes.columns), "petrol").to_numpy()
        rows_of, stock, own_stock = {}, {}, {}
        own_types = self.vehicle_types[self.vehicle_types.segment.eq(_MOTORHOMES)]
        for entry in self.motorhomes.index:
            rows = rows_of[entry] = place[by_series.get((_MOTORHOMES, entry), by_series[None, entry])]
            types = own_types[own_types.model.eq(entry)]
            own = rows[np.isin(codes[rows], (types.hsn + "/" + types.tsn).to_numpy())]
            stock[entry], own_stock[entry] = np.zeros(size), np.zeros(size)
            stock[entry][rows], own_stock[entry][own] = cars[rows], cars[own]
        without_own, nothing = {}, np.zeros(size)

        def spread(entry: str, similar: np.ndarray, way: str) -> np.ndarray:
            """Motorhomes of the entry per type. ``similar`` are those per type of the entries that a collective one is like."""
            motorhomes = np.zeros(size)
            for drive, registered in self.motorhomes.loc[entry].items():
                of_drive = drives == drive
                own, types, source = own_stock[entry] * of_drive, stock[entry] * of_drive, "series"
                has_types = of_drive[rows_of[entry]].any()  # maybe of unknown stock and years, which is no reason to look further
                if entry.endswith("SONSTIGE") or not has_types:
                    types, source = types + similar * of_drive, way
                rest = max(registered - own.sum(), 0.0)
                without_own[entry, drive] = source if has_types or types.any() else "no type", rest
                if types.any():  # at least one car for the others, or an age without an own type would find none
                    motorhomes += own + max(rest, 1.0) * types / types.sum()
            return motorhomes

        marques = {entry: entry.split(" ", 1)[0] for entry in self.motorhomes.index if entry != ft.COLLECTIVE_ENTRY}
        of_marque = defaultdict(lambda: np.zeros(size))
        for entry, marque in marques.items():
            if not entry.endswith("SONSTIGE"):
                of_marque[marque] += spread(entry, nothing, "marque")
        motorhomes = {entry: spread(entry, nothing if entry == _TRUCKS else of_marque[marque], "marque")
                      for entry, marque in marques.items()}
        if ft.COLLECTIVE_ENTRY in self.motorhomes.index:
            motorhomes[ft.COLLECTIVE_ENTRY] = spread(ft.COLLECTIVE_ENTRY, sum(motorhomes.values()), "all motorhomes")

        by_source = Counter()
        for source, rest in without_own.values():
            by_source[source] += rest
        registered = self.motorhomes.to_numpy().sum()
        self.counts["motorhomes"] = {
            "registered": round(registered), "of_a_published_type": round(registered - sum(by_source.values())),
            "others_by_source": {source: round(rest) for source, rest in by_source.items()}}
        emit = logger.warning if by_source["no type"] > registered / 100 else logger.info
        emit("[catalogue_additions] %d motorhomes, %.1f %% with a published type of their own. The others get the types of: %s.",
             registered, 100 * (1 - sum(by_source.values()) / registered),
             ", ".join(f"{source} {100 * rest / registered:.1f} %" for source, rest in by_source.items()))
        found = {}
        for entry, number in motorhomes.items():
            rows = np.union1d(rows_of[entry], np.flatnonzero(number)).astype(int)
            share = np.divide(number[rows], cars[rows], out=np.ones(len(rows)), where=cars[rows] > 0)
            found[_MOTORHOMES, entry] = rows, np.tile(share[:, None], len(ft.AGE_BAND_LABELS))
        return found


def _read_by_hand(data_path: str, table: str, columns: list[str]) -> tuple[str, pd.DataFrame]:
    """Path and rows of a table written by hand; a missing column raises ``ValueError``."""
    path = os.path.join(data_path, ft.KBA_SUBDIR, table)
    types = pd.read_csv(path, comment="#", dtype={"hsn": str, "tsn": str}, keep_default_na=False)
    missing = {*columns, "source_url"} - set(types.columns)
    if missing:
        raise ValueError(f"{path}: missing columns {sorted(missing)}")
    return path, types


def _require(path: str, types: pd.DataFrame, checks: Mapping[str, pd.Series]) -> None:
    """Raise ``ValueError`` with the names of the types that fail one of the ``checks``."""
    for what, usable in checks.items():
        if not usable.all():
            raise ValueError(f"{path}: unusable {what} in {types.model[~usable].tolist()}")


def read_supplement(data_path: str) -> pd.DataFrame:
    """The types of :data:`TABLE` in the columns of the catalogue; an unusable row raises ``ValueError``."""
    path, types = _read_by_hand(data_path, TABLE, _COLUMNS)
    power, displacement = (pd.to_numeric(types[name], errors="coerce") for name in ("power_kw", "displacement_ccm"))
    without_code = types.hsn.eq("") & types.tsn.eq("")
    marques = {*FLEET_BRAND_TO_HSN_TSN.values(), *(marque for group in MARQUES.values() for marque in group)}
    _require(path, types, {
        "brand": types.brand.isin(marques) & [model.startswith(brand + " ") for brand, model in zip(types.brand, types.model)],
        "type code": without_code | (types.hsn.str.fullmatch("[0-9]{4}") & types.tsn.str.fullmatch("[A-Z0-9]{3}")),
        "power": power.gt(0) & power.mod(1).eq(0),
        "displacement": displacement.ge(0) & displacement.eq(0).eq(types.fuel.eq("Elektro")),
        "fuel": types.fuel.isin(OFFICIAL_FUELS.values()),
        "source": types.source_url.str.startswith("https://"),
        "repeated type": ~types.duplicated(_COLUMNS),
    })
    types["power_ps"] = (types.power_kw / KW_PER_METRIC_HP).round().astype(int)
    return types


def read_displacements(data_path: str) -> dict[tuple[str, str], int]:
    """Displacement in cm3 per type code of :data:`DISPLACEMENT_TABLE`; an unusable row raises ``ValueError``."""
    path, types = _read_by_hand(data_path, DISPLACEMENT_TABLE, ["hsn", "tsn", "model", "displacement_ccm"])
    displacement = pd.to_numeric(types.displacement_ccm, errors="coerce")
    _require(path, types, {
        "type code": types.hsn.str.fullmatch("[0-9]{4}") & types.tsn.str.fullmatch("[A-Z]{3}"),
        "displacement": displacement.gt(0) & displacement.mod(1).eq(0),
        "source": types.source_url.str.startswith("https://"),
        "repeated type": ~types.duplicated(["hsn", "tsn"]),
    })
    return dict(zip(zip(types.hsn, types.tsn), displacement.astype(int)))


def read(data_path: str) -> CatalogueAdditions:
    """The committed additions; an unusable table raises."""
    types, displacements = read_supplement(data_path), read_displacements(data_path)
    cars_by_age = ft.load_age_fuel(data_path).pivot(index="age_band", columns="fuel", values="pkw_count")
    stock = ft.load_segment_model(data_path).merge(ft.load_model_fuel(data_path), on=["segment", "model"], validate="one_to_one")
    stock = stock[stock.segment.eq(_MOTORHOMES)].set_index("model")
    drives = ["petrol", "diesel", "hybrid", "phev", "bev"]
    motorhomes = stock[[f"{drive}_share" for drive in drives]].mul(stock["count"], axis=0).set_axis(drives, axis=1)
    return CatalogueAdditions(types, SERIES_NAMES, WITHOUT_SERIES, cars_by_age.loc[list(ft.AGE_BAND_LABELS), ["petrol", "gas"]],
                              ft.load_vehicle_types(data_path), motorhomes, displacements_by_hand=displacements)
