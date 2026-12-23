"""What the scraped type catalogue lacks for the model series of the KBA (ADR-0291).

The engine step looks up the vehicle types of a car by the name of its model series. For some registered cars
``hsn_tsn_lookup.csv`` has no type there, for two reasons:

* **Other names.** It files the petrol Ford Ecosport as "Eco Sport" and the electric Mercedes GLA as "EQA", and one type code
  can stand for several series. :data:`SERIES_NAMES` lists the further names of a series. Check for a name: the registered
  cars of its types (KBA FZ 6.1) against those of the series and drive type, in ``type_catalogue_coverage.csv`` of the run
  ``fleet-powertrain-first-residents-2026-12-23``.
* **Missing types.** Some are younger than the scrape, others have no public type code. :data:`TABLE` holds them, with a
  source per row.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd

from braunschweig.data.kba import fleet_tables as ft
from braunschweig.data.kba.hsn_tsn import (
    FLEET_BRAND_TO_HSN_TSN, OFFICIAL_FUELS, _model_tail, _technical_family, canonical_brand,
)
from braunschweig.synthesis.vehicles.power import KW_PER_METRIC_HP

logger = logging.getLogger(__name__)

#: Committed table of the missing types, next to the derived KBA tables.
TABLE = "type_catalogue_supplement.csv"
_COLUMNS = ["brand", "hsn", "tsn", "model", "power_kw", "displacement_ccm", "fuel"]

#: KBA model series -> further names of its types: the first words after the marque (lower case, "," and "/" as blanks), or a
#: type code ``HSN/TSN`` where the name does not tell the series. The types under the own name of the series count as well.
SERIES_NAMES: dict[str, tuple[str, ...]] = {
    "ALFA ROMEO ALFA SPIDER": ("2.0 jtdm spider", "2.4 jtdm spider"),
    "BMW 4ER": ("i 4",),
    "BMW 5ER": ("i5", "i 5"),
    "BMW 7ER": ("i7", "i 7"),
    "BMW X1": ("ix1", "i x1"),
    "BMW X2": ("ix2",),
    "BMW X3": ("ix 3",),
    "CITROEN C-ELYSEE": ("c elysee",),
    "CITROEN C3": ("e-c3",),
    "CITROEN C5": ("e-c5",),
    "DACIA BIGSTER": ("duster bigster",),
    "FIAT DOBLO": ("e-doblo",),
    "FIAT ULYSSE": ("e-ulysse", "e-ulysee"),
    "FORD ECOSPORT": ("eco sport",),
    # The KBA counts this older plug-in Custom here, not as FORD TRANSIT CUSTOM.
    "FORD TRANSIT, TOURNEO": ("transit tourneo custom 1.0 hybrid",),
    "FORD TRANSIT COURIER": ("tourneo courier", "e-tourneo courier"),
    "FORD TRANSIT CUSTOM": ("e-transit e-tourneo custom",),
    "MASERATI GRECALE": ("gregale",),
    "MASERATI QUATTROPORTE": ("ghibli d quattroporte", "ghibli s quattroporte", "ghibli quattroporte"),
    "MERCEDES CITAN": ("e-citan",),
    # Without the AMG E 53 coupe and cabrio, which belong to MERCEDES E-KLASSE COUPE.
    "MERCEDES E-KLASSE": ("eqe", "amg eqe", "amg e 53 4-matic", "amg e 53 t", "amg e 53 hybrid", "amg e 63"),
    "MERCEDES GL-KLASSE, GLS": ("gls", "amg gls", "maybach gls"),
    "MERCEDES GLA": ("eqa", "amg gla"),
    "MERCEDES GLB": ("eqb", "amg glb"),
    "MERCEDES GLK, GLC": ("glc", "amg glc", "eqc"),
    "MERCEDES ML-KLASSE, GLE": ("gle", "amg gle"),
    "MERCEDES S-KLASSE": ("eqs", "amg s"),
    "MERCEDES SL": ("amg sl",),
    "MERCEDES V-KLASSE": ("eqv",),
    # The catalogue files the British Mini under the same marque; the KBA counts it as AUSTIN MINI.
    "MINI MINI": ("cooper", "one", "jcw", "jwc", "john", "countryman", "aceman"),
    "OPEL GRANDLAND X": ("e-grandland",),
    "OPEL ZAFIRA LIFE": ("zafira life", "vivaro zafira", "vivaro electric zafira"),
    "PEUGEOT 3008": ("e-3008",),
    "PEUGEOT 408": ("e-408",),
    "PEUGEOT 5008": ("e-5008",),
    "PEUGEOT RIFTER": ("e-rifter",),
    "RENAULT ESPACE": ("3333/BPV",),
    "RENAULT R5": ("r 5",),
    "RENAULT RAFALE": ("3333/BPV",),
    "RENAULT SCENIC": ("3333/BPN",),
    "SUBARU CROSSTREK": ("xv",),
    "SUZUKI S-CROSS": ("sx 4 1.4 hybrid", "sx 4 s-cross", "8306/ACA", "8306/ACB", "8306/ACC", "8306/ACD", "8306/ACK",
                       "8306/ACL", "8306/ACM", "8306/ACN"),
    "SUZUKI VITARA": ("e vitara",),
    "VOLVO 60": ("v60", "v 60", "s 60"),
    "VOLVO 90": ("v90", "v 90", "s 90", "240", "242", "244", "245", "264", "265", "740", "760", "940", "960"),
    "VOLVO XC70": ("v 70 awd xc 70",),
    "VW CADDY": ("abt e-caddy",),
}

#: Series that take only the listed names, because another series shares the first word of their own: OPEL ZAFIRA is the
#: compact van built until 2019.
LISTED_NAMES_ONLY = frozenset({"OPEL ZAFIRA LIFE"})


@dataclass(frozen=True)
class CatalogueAdditions:
    """``types`` in the columns of the catalogue (an empty type code stays empty) and ``names`` like :data:`SERIES_NAMES`."""

    types: pd.DataFrame
    names: Mapping[str, tuple[str, ...]]

    def with_types(self, catalogue: pd.DataFrame) -> pd.DataFrame:
        """The catalogue plus the types it lacks. A type whose code a newer catalogue lists by now is left out."""
        listed = set(zip(catalogue.hsn, catalogue.tsn))
        new = np.array([code not in listed for code in zip(self.types.hsn, self.types.tsn)], dtype=bool)
        added = self.types[new]
        logger.info("[catalogue_additions] %d types added to %d of the catalogue, %d of them without a type code; %d listed "
                    "there by now.", len(added), len(catalogue), int(added.tsn.eq("").sum()), int((~new).sum()))
        return pd.concat([catalogue, added[catalogue.columns]], ignore_index=True)

    def rows_by_series(self, catalogue: pd.DataFrame) -> Iterator[tuple[str, np.ndarray]]:
        """Row positions of the types of every series with further names; a name without any type is logged as a warning."""
        brands, models = catalogue.brand.to_numpy(), catalogue.model
        words = pd.Series([" ".join(_model_tail(brand, model).replace(",", " ").replace("/", " ").split()) + " "
                           for brand, model in zip(brands, models)])
        families = np.array([_technical_family(brand, model) for brand, model in zip(brands, models)], dtype=object)
        codes = (catalogue.hsn + "/" + catalogue.tsn).to_numpy()
        found, without = 0, []
        for series, names in self.names.items():
            brand = canonical_brand(series.split(" ", 1)[0])
            rows = np.zeros(len(catalogue), dtype=bool)
            for name in names:
                named = (brands == brand) & (codes == name if "/" in name else words.str.startswith(name + " ").to_numpy())
                if not named.any():
                    without.append(f"{series}: {name}")
                rows |= named
            found += int(rows.sum())
            if series not in LISTED_NAMES_ONLY:
                rows |= (brands == brand) & (families == _technical_family(brand, series))
            yield series, np.flatnonzero(rows)
        emit = logger.warning if without else logger.info
        emit("[catalogue_additions] %d series with further names: %d types found under them; names without a type: %s.",
             len(self.names), found, "; ".join(without) or "none")


def read(data_path: str) -> CatalogueAdditions:
    """The committed additions; an unusable row of the table raises ``ValueError``."""
    path = os.path.join(data_path, ft.KBA_SUBDIR, TABLE)
    types = pd.read_csv(path, comment="#", dtype={"hsn": str, "tsn": str}, keep_default_na=False)
    missing = {*_COLUMNS, "source_url"} - set(types.columns)
    if missing:
        raise ValueError(f"{path}: missing columns {sorted(missing)}")
    power, displacement = (pd.to_numeric(types[name], errors="coerce") for name in ("power_kw", "displacement_ccm"))
    without_code = types.hsn.eq("") & types.tsn.eq("")
    checks = {
        "brand": types.brand.isin(FLEET_BRAND_TO_HSN_TSN.values())
                 & [model.startswith(brand + " ") for brand, model in zip(types.brand, types.model)],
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
    return CatalogueAdditions(types, SERIES_NAMES)
