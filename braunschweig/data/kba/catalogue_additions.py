"""What the scraped type catalogue lacks for the model series of the KBA (ADR-0291).

The engine step looks up the vehicle types of a car by the name of its model series. For many registered cars
``hsn_tsn_lookup.csv`` has no type there, or types of another series, for two reasons:

* **Other names.** It files the VW Transporter as "T5", the petrol Ford Ecosport as "Eco Sport" and the electric Mercedes GLA
  as "EQA", and one type code can stand for several series. :data:`SERIES_NAMES` lists the names of a series, :data:`MARQUES`
  its marques. Check for a name: the registered cars of its types (KBA FZ 6.1) against those of the series and drive type, in
  ``type_catalogue_coverage.csv`` of the run ``fleet-powertrain-first-residents-2026-12-23``.
* **Missing types.** Some are younger than the scrape, some marques are missing altogether, others have no public type code.
  :data:`TABLE` holds them, with a source per row.

The catalogue also knows only the types built for gas. Half of the gas cars left the factory as petrol cars and keep the type
code of a petrol car (:meth:`CatalogueAdditions.with_registrations`).
"""

from __future__ import annotations

import logging
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Optional

import numpy as np
import pandas as pd

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.data.kba.hsn_tsn import (
    FLEET_BRAND_TO_HSN_TSN, OFFICIAL_FUELS, _model_tail, _technical_family, canonical_brand,
)
from braunschweig.synthesis.vehicles.power import KW_PER_METRIC_HP

if TYPE_CHECKING:
    from braunschweig.synthesis.vehicles.variant_power import VariantTargets

logger = logging.getLogger(__name__)

#: Committed table of the missing types, next to the derived KBA tables.
TABLE = "type_catalogue_supplement.csv"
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
    "BMW 3ER": ("m 340",),
    "BMW 4ER": ("i 4", "m 4", "m4", "m 440"),
    # The type codes are the plug-in M5.
    "BMW 5ER": ("i5", "i 5", "m 550", "7909/ADP", "7909/ADQ"),
    "BMW 7ER": ("i7", "i 7", "m 760"),
    "BMW 8ER": ("m8", "m 850"),
    "BMW X1": ("ix1", "i x1"),
    "BMW X2": ("ix2", "x 20 d"),
    "BMW X3": ("ix 3",),
    "CHEVROLET AVEO": ("aveo", "kalos aveo"),
    "CHEVROLET LACETTI": ("lacetti",),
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
    "HYUNDAI GV70": ("gv 70",),
    "HYUNDAI H-1 STAREX": ("starex",),
    "HYUNDAI IONIQ5": ("ionic 5",),
    "INFINITI Q30": ("q 30",),
    "JAGUAR XF": ("xfr",),
    "JAGUAR XK": ("xkr", "xkrs"),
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
    # The catalogue has wrong numbers: two types of the 2008 stand as 208, one of the 306 as 308, and types of the 308 and the
    # 508 as 309, 509, 510 and 511.
    "PEUGEOT 2008": ("e-2008", "1889/ACE", "1889/ACF"),
    "PEUGEOT 206": ("206+",),
    "PEUGEOT 208": ("e-208",),
    "PEUGEOT 3008": ("e-3008",),
    "PEUGEOT 306": ("3003/840",),
    "PEUGEOT 308": ("e-308", "1889/AEL", "2525/ACU", "2525/ACV"),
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
    "SMART FORTWO": ("0.6", "0.7 cabrio", "0.8 cdi"),
    "SMART ROADSTER": ("0.7 roadster", "brabus 0.7"),
    "SUBARU CROSSTREK": ("xv",),
    "SUBARU JUSTY": ("sirion 1.0 subaru",),
    "SUBARU OUTBACK": ("2.5 awd",),
    "SUZUKI S-CROSS": ("sx 4 1.4 hybrid", "sx 4 s-cross", "8306/ACA", "8306/ACB", "8306/ACC", "8306/ACD", "8306/ACK",
                       "8306/ACL", "8306/ACM", "8306/ACN"),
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
    "VOLVO C40": ("c40 xc",),
    "VOLVO V50": ("v 50",),
    "VOLVO XC40": ("c40 xc",),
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

_TYPE_CODE = re.compile("[0-9]{4}/[0-9A-Z]{3}")


@dataclass(frozen=True)
class CatalogueAdditions:
    """``types`` in the columns of the catalogue (an empty type code stays empty), ``names`` like :data:`SERIES_NAMES` and
    ``without_series`` like :data:`WITHOUT_SERIES`."""

    types: pd.DataFrame
    names: Mapping[str, tuple[str, ...]]
    without_series: Mapping[str, tuple[str, ...]]
    #: Petrol and gas cars (columns) per age band (KBA FZ 27.7).
    cars_by_age: pd.DataFrame
    #: Share of the cars converted to gas among all cars with the type code of a petrol car, per age band. ``None`` before
    #: :meth:`with_registrations`: gas cars then only get types built for gas.
    converted_share: Optional[np.ndarray] = None

    def with_registrations(self, emissions: Mapping, targets: VariantTargets) -> tuple[CatalogueAdditions, VariantTargets]:
        """Add what the registered cars per vehicle type tell (KBA FZ 6.1 in ``targets``, KBA SV 2.2.1 in ``emissions``).

        ASSUMPTION: the gas cars of an age that no type built for gas explains are petrol cars converted to liquefied gas, with
        the same share in every series.
        """
        built = np.zeros(len(ft.AGE_BAND_LABELS))
        for key, fuels in emissions.items():
            if key in targets.periods and not fuels.keys().isdisjoint(GAS_CODES):
                built += targets.cars_by_age(key)
        petrol, gas = (self.cars_by_age[name].to_numpy(dtype=float) for name in ("petrol", "gas"))
        converted = np.clip(gas - built, 0.0, None)
        share = converted / (petrol + converted)
        logger.info("[catalogue_additions] %d gas cars, %d of types built for gas. Converted later, per 1,000 cars with the type "
                    "of a petrol car: %s.", gas.sum(), built.sum(),
                    ", ".join(f"{band} {1000 * value:.1f}" for band, value in zip(ft.AGE_BAND_LABELS, share)))
        return replace(self, converted_share=share), targets

    def with_petrol_types(self, catalogue: pd.DataFrame) -> pd.DataFrame:
        """The catalogue after :func:`~braunschweig.data.kba.hsn_tsn._official_catalogue`, with the petrol types that it calls gas
        types: those without an official fuel code and without a word for gas in the name."""
        wrong = (catalogue.fuel.isin(["Benzin/Autogas", "Benzin/Erdgas"]) & ~catalogue["_official_fuel"]
                 & ~catalogue.model.str.contains(_GAS_WORDS))
        logger.info("[catalogue_additions] %d types called gas types in the catalogue are petrol types.", int(wrong.sum()))
        return catalogue.assign(fuel=catalogue.fuel.mask(wrong, "Benzin"))

    def with_types(self, catalogue: pd.DataFrame) -> pd.DataFrame:
        """The catalogue plus the types it lacks. A type whose code a newer catalogue lists by now is left out."""
        listed = set(zip(catalogue.hsn, catalogue.tsn))
        new = np.array([code not in listed for code in zip(self.types.hsn, self.types.tsn)], dtype=bool)
        added = self.types[new]
        logger.info("[catalogue_additions] %d types added to %d of the catalogue, %d of them without a type code; %d listed "
                    "there by now.", len(added), len(catalogue), int(added.tsn.eq("").sum()), int((~new).sum()))
        return pd.concat([catalogue, added[catalogue.columns]], ignore_index=True)

    def rows_by_series(self, catalogue: pd.DataFrame) -> tuple[dict[str, np.ndarray], np.ndarray]:
        """Row positions of the types of every series in ``names``, and a mask of all types found under a listed name.

        The masked types belong to these series alone, or to none (``without_series``), whatever their family name is. A name
        without a type is logged as a warning.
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
            rows = np.flatnonzero(np.isin(brands, MARQUES.get(token, (canonical_brand(token),))))
            claim = np.zeros(len(catalogue), dtype=int)
            for name in names:
                if _TYPE_CODE.fullmatch(name):
                    found, length = codes[rows] == name, 100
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

        best = np.zeros(len(catalogue), dtype=int)
        for token, names in self.without_series.items():
            best = np.maximum(best, claim_by_names(token, names))
        kept_out, claims = int((best > 0).sum()), {}
        for series, names in self.names.items():
            claims[series] = claim_by_names(series, names)
            own = canonical_brand(series.split(" ", 1)[0])
            if own is not None:  # the family name of a series counts less than any listed name
                claims[series][(claims[series] == 0) & (brands == own) & (families == _technical_family(own, series))] = 1
            best = np.maximum(best, claims[series])
        by_series = {}
        for series, claim in claims.items():
            rows = np.flatnonzero((claim > 0) & (claim == best))
            # The catalogue lists some types under two marques of one series, such as Seat and Cupra.
            repeated = pd.Series(codes[rows]).duplicated().to_numpy() & (codes[rows] != "/")
            by_series[series] = rows[~repeated]
        emit = logger.warning if without else logger.info
        emit("[catalogue_additions] %d series with listed names: %d types found under them, %d more kept out of every series; "
             "names without a type: %s.", len(self.names), int((best > 1).sum()) - kept_out, kept_out, "; ".join(without) or "none")
        return by_series, best > 1


def read(data_path: str) -> CatalogueAdditions:
    """The committed additions; an unusable row of the table raises ``ValueError``."""
    path = os.path.join(data_path, ft.KBA_SUBDIR, TABLE)
    types = pd.read_csv(path, comment="#", dtype={"hsn": str, "tsn": str}, keep_default_na=False)
    missing = {*_COLUMNS, "source_url"} - set(types.columns)
    if missing:
        raise ValueError(f"{path}: missing columns {sorted(missing)}")
    power, displacement = (pd.to_numeric(types[name], errors="coerce") for name in ("power_kw", "displacement_ccm"))
    without_code = types.hsn.eq("") & types.tsn.eq("")
    marques = {*FLEET_BRAND_TO_HSN_TSN.values(), *(marque for group in MARQUES.values() for marque in group)}
    checks = {
        "brand": types.brand.isin(marques) & [model.startswith(brand + " ") for brand, model in zip(types.brand, types.model)],
        "type code": without_code | (types.hsn.str.fullmatch("[0-9]{4}") & types.tsn.str.fullmatch("[A-Z0-9]{3}")),
        "power": power.gt(0) & power.mod(1).eq(0),
        "displacement": displacement.ge(0) & displacement.eq(0).eq(types.fuel.eq("Elektro")),
        "fuel": types.fuel.isin(OFFICIAL_FUELS.values()),
        "source": types.source_url.str.startswith("https://"),
        "repeated type": ~types.duplicated(_COLUMNS),
    }
    for what, usable in checks.items():
        if not usable.all():
            raise ValueError(f"{path}: unusable {what} in {types.model[~usable].tolist()}")
    types["power_ps"] = (types.power_kw / KW_PER_METRIC_HP).round().astype(int)
    cars_by_age = ft.load_age_fuel(data_path).pivot(index="age_band", columns="fuel", values="pkw_count")
    return CatalogueAdditions(types, SERIES_NAMES, WITHOUT_SERIES, cars_by_age.loc[list(ft.AGE_BAND_LABELS), ["petrol", "gas"]])
