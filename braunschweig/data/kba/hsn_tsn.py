"""HSN/TSN engine-attribute lookup + matcher for the synthetic fleet.

This module attaches engine technical attributes -- representative engine power
(kW and PS), displacement (ccm), a dominant fuel and a representative HSN/TSN
code -- to every synthetic fleet vehicle by matching on the vehicle's brand and
model family. The data come from the local-only KBA HSN/TSN directory
``<data_path>/braunschweig/kba/hsn_tsn_lookup.csv`` (31423 variant rows, columns
``brand, hsn, tsn, model, power_ps, power_kw, displacement_ccm, fuel``; built by
``scripts/scrape_hsn_tsn.py``). The CSV is part of the gitignored ``eqasim-data``
tree; the scrape script regenerates it.

Provenance / scope of the match
-------------------------------
The match is *inherently approximate*. The KBA fleet generative chain
(:mod:`braunschweig.synthesis.vehicles.fleet_sampling_de`) draws a coarse
**model family** (a KBA Modellreihe such as ``VW GOLF`` or ``FIAT 500``), while
the HSN/TSN file lists the much finer **variant** strings (``VW Golf VII 2.0
TDI``, ``VW Golf I Cabrio L`` ...). One model family can span decades.
Strict matching can condition a whole catalogue row on the sampled age band,
German type-code stock and supported survey power classes. These attributes
are plausible examples, not observations of the specific car.

Brand canonicalisation
----------------------
The HSN/TSN file uses 62 display brand names ("Alfa Romeo", "Mercedes-Benz",
"VW", ...). The fleet ``brand`` column is the first whitespace token of the KBA
Modellreihe string (so "VOLKSWAGEN"/"VW" -> ``VW``, "MERCEDES" -> the family
"Mercedes-Benz", "ALFA" -> "Alfa Romeo"). :data:`FLEET_BRAND_TO_HSN_TSN` maps the
fleet brand tokens onto the HSN/TSN display brands. Fleet marques absent from the
HSN/TSN file (e.g. ASTON, BENTLEY, DS, FERRARI) map to ``None`` and fall back to
the brand-level / global median; the unmapped brands encountered are logged.

Model-family normalisation
--------------------------
:func:`model_family` produces a single normalised token shared by both sides:

  1. lower-case the model string and strip surrounding whitespace;
  2. strip the canonical brand display name prefix if present (HSN/TSN side),
     else strip the leading fleet brand token (fleet side);
  3. drop a redundant leading marque token that some KBA strings repeat
     (e.g. "ALFA ROMEO ALFA 147" -> after stripping "alfa romeo" the tail is
     "alfa 147"; the leading "alfa" is dropped -> "147");
  4. return the first remaining whitespace token (e.g. "golf", "500",
     "c-klasse"). An empty result (model is only the brand) yields ``""``.

So KBA "GOLF" and HSN/TSN "VW Golf VII 2.0 TDI" both normalise to ``golf``.

No-silent-fallback rule
-----------------------
:func:`attach_hsn_tsn` records, per vehicle, which match TIER produced the
record -- ``exact`` ((brand, family, fuel group)), ``model`` ((brand, family)),
``brand`` (brand median) or ``global`` (global median) -- and logs the tier
rates. A low ``exact + model`` rate signals a brand/model normalisation bug
(not merely sparse data) and is logged at WARNING level.
"""

from __future__ import annotations

import logging
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import cached_property
from typing import TYPE_CHECKING, Callable, Optional

import numpy as np
import pandas as pd

from braunschweig.synthesis.vehicles.power import (
    POWER_BIN_EDGES_KW,
    REGIONAL_THRESHOLD_KW,
    PowerTargets,
    VariantWeights,
    vehicle_power_rng,
)

if TYPE_CHECKING:
    from braunschweig.data.kba.catalogue_additions import CatalogueAdditions
    from braunschweig.synthesis.vehicles.variant_power import VariantTargets

# Relative path of the KBA segment-model CSV inside the synpp ``data_path``.
KBA_SEGMENT_MODEL_RELATIVE_PATH = os.path.join(
    "braunschweig", "kba", "derived", "kba_segment_model.csv"
)

logger = logging.getLogger(__name__)

#: Relative path of the HSN/TSN lookup CSV inside the synpp ``data_path``.
HSN_TSN_RELATIVE_PATH = os.path.join("braunschweig", "kba", "hsn_tsn_lookup.csv")

# KBA SV 1, part A 3, pp. 82-83 (see fleet_model_age). B26 contains
# only electrified types. Do not broaden its input contract for B29.
ELECTRIFIED_FUELS = {
    "0008": "Benzin/Elektro", "0010": "Diesel/Elektro",
    "0025": "Benzin/Elektro Plug-in", "0026": "Diesel/Elektro Plug-in",
    "0015": "Wasserstoff/Elektro",
}
OFFICIAL_FUELS = {
    **ELECTRIFIED_FUELS,
    "0001": "Benzin", "0002": "Diesel", "0004": "Elektro",
    "0005": "Autogas", "0006": "Benzin/Autogas",
    "0007": "Benzin/Erdgas", "0009": "Erdgas", "0023": "Benzin/Alkohol",
}
VariantKey = tuple[str, str, int]

#: Required columns of the HSN/TSN lookup CSV (schema contract; a missing /
#: renamed column must fail loudly rather than load silently).
REQUIRED_COLUMNS = (
    "brand", "hsn", "tsn", "model", "power_ps", "power_kw",
    "displacement_ccm", "fuel",
)

#: Fleet brand token (first token of the KBA Modellreihe, upper-case) -> the
#: HSN/TSN display brand name. Built by inspecting BOTH label sets: the 62
#: HSN/TSN display brands and the 62 fleet brand tokens. Fleet marques with no
#: HSN/TSN counterpart are intentionally absent (they resolve to ``None`` ->
#: brand/global fallback, logged). Two-word display brands ("Alfa Romeo",
#: "Mercedes-Benz", "Land Rover") are reached from the single fleet token
#: ("ALFA", "MERCEDES", "LAND").
FLEET_BRAND_TO_HSN_TSN: dict[str, str] = {
    "ABARTH": "Abarth",
    "ALFA": "Alfa Romeo",
    "ALPINE": "Alpine",
    "AUDI": "Audi",
    "AUSTIN": "Austin",         # "Austin" now present in 62-brand lookup; was "Rover".
    "BMW": "BMW",
    "BYD": "BYD",
    "CADILLAC": "Cadillac",
    "CHEVROLET": "Chevrolet",   # Fleet Chevrolet (Spark, Matiz, Aveo, Captiva, Cruze, Orlando, Corvette, Trax, Kalos, Camaro, Nubira, Lacetti, Epica, Rezzo) in KBA lookup.
    "CHRYSLER": "Chrysler",
    "CITROEN": "Citroen",
    "CUPRA": "Cupra",
    "DACIA": "Dacia",
    "DAEWOO": "Daewoo",
    "DAIHATSU": "Daihatsu",
    "DODGE": "Dodge",
    "FIAT": "Fiat",
    "FORD": "Ford",
    "GENESIS": "Genesis",
    "HONDA": "Honda",
    "HUMMER": "Hummer",
    "HYUNDAI": "Hyundai",
    "INEOS": "Ineos",
    "INFINITI": "Infiniti",
    "ISUZU": "Isuzu",
    "IVECO": "Iveco",
    "JAGUAR": "Jaguar",
    "JEEP": "Jeep",
    "KIA": "Kia",
    "LADA": "Lada",
    "LAMBORGHINI": "Lamborghini",
    "LANCIA": "Lancia",
    "LAND": "Land Rover",
    "LEXUS": "Lexus",
    "LOTUS": "Lotus",
    "LYNK": "Lynk-Co",
    "MAN": "MAN",
    "MASERATI": "Maserati",
    "MAZDA": "Mazda",
    "MERCEDES": "Mercedes-Benz",
    "MINI": "Mini",
    "MITSUBISHI": "Mitsubishi",
    "NIO": "Nio",
    "NISSAN": "Nissan",
    "OPEL": "Opel",
    "PEUGEOT": "Peugeot",
    "POLESTAR": "Polestar",
    "PORSCHE": "Porsche",
    "RENAULT": "Renault",
    "ROVER": "Rover",
    "SAAB": "Saab",
    "SEAT": "Seat",
    "SKODA": "Skoda",
    "SMART": "Smart",
    "SSANGYONG": "Ssangyong",
    "SUBARU": "Subaru",
    "SUZUKI": "Suzuki",
    "TALBOT": "Talbot",
    "TESLA": "Tesla",
    "TOYOTA": "Toyota",
    "VOLKSWAGEN": "VW",
    "VOLVO": "Volvo",
    "VW": "VW",
}

#: Our canonical powertrain (:data:`braunschweig.data.kba.fleet_tables.POWERTRAIN_LABELS`)
#: -> the dominant HSN/TSN fuel string used for the optional exact-tier
#: refinement. Hybrids and gas span several HSN/TSN fuel spellings; we map them
#: to their primary-energy spelling and accept a substring match in the lookup
#: (see :meth:`HsnTsnLookup.lookup`). Powertrains with no clean HSN/TSN fuel
#: counterpart map to ``None`` -> no fuel refinement (model-tier match).
POWERTRAIN_TO_FUEL_GROUP: dict[str, Optional[str]] = {
    "petrol": "Benzin",
    "diesel": "Diesel",
    "gas": "Benzin/Autogas",
    "bev": "Elektro",
    "phev": "Benzin/Elektro Plug-in",
    "hybrid": "Benzin/Elektro",
    "hydrogen": "Wasserstoff/Elektro",
    "other": None,
}


def canonical_brand(fleet_brand: str) -> Optional[str]:
    """Map a fleet brand token to its HSN/TSN display brand, or ``None``.

    The fleet brand is the first whitespace token of the KBA Modellreihe string
    (upper-case). Returns the HSN/TSN display brand name when known, else
    ``None`` (the caller falls back to the brand/global median and logs it).
    """
    if fleet_brand is None:
        return None
    return FLEET_BRAND_TO_HSN_TSN.get(str(fleet_brand).strip().upper())


def powertrain_to_fuel_group(powertrain: str) -> Optional[str]:
    """Map a canonical powertrain to its dominant HSN/TSN fuel string (or ``None``)."""
    if powertrain is None:
        return None
    return POWERTRAIN_TO_FUEL_GROUP.get(str(powertrain).strip().lower())


def model_family(brand: str, model: str) -> str:
    """Normalise a model string to a single brand-stripped family token.

    See the module docstring for the exact steps. ``brand`` is the HSN/TSN
    display brand (e.g. "VW", "Alfa Romeo") used to strip the leading brand
    prefix; ``model`` is either an HSN/TSN variant string or a KBA Modellreihe
    string. Returns the lower-cased first remaining token, or ``""`` when the
    model is only the brand name.
    """
    text = _model_tail(brand, model)
    return _strip_generation_suffix(text.split(" ", 1)[0])


def _model_tail(brand: str, model: str) -> str:
    """Keep the text after the marque, including model codes split across tokens."""
    if model is None:
        return ""
    text = str(model).strip().lower()
    if not text:
        return ""

    # 1. Strip the canonical display-brand prefix (HSN/TSN side, e.g.
    #    "vw golf ..." -> "golf ...", "mercedes-benz c-klasse" -> "c-klasse").
    if brand:
        brand_lower = str(brand).strip().lower()
        if text.startswith(brand_lower + " "):
            text = text[len(brand_lower) + 1:].strip()
        else:
            # 2. Fleet side: the KBA Modellreihe is "BRAND MODEL"; the first
            #    token is the (single-word) fleet brand token. Drop it.
            first, _, rest = text.partition(" ")
            if rest and not _looks_like_model_token(first):
                text = rest.strip()

    if not text:
        return ""

    # 3. Drop a redundant leading marque token some KBA strings repeat (e.g.
    #    "alfa romeo alfa 147" -> "alfa 147"); the leading "alfa" is dropped.
    first, _, rest = text.partition(" ")
    if rest and brand and first == str(brand).strip().lower().split(" ")[0]:
        text = rest.strip()

    return text


def marques_of_series(brand: str) -> tuple[str, ...]:
    """Marques whose types the KBA files under the series of ``brand``: it groups Cupra under SEAT."""
    return ("Seat", "Cupra") if brand == "Seat" else (brand,)


def _technical_family(brand: str, model: str) -> str:
    """Resolve catalogue spelling and family collisions only for engine matching."""
    text = _model_tail(brand, model)
    if brand == "Lynk-Co":
        text = text.removeprefix("& co ")
    if brand == "BMW" and text.startswith("i x"):
        text = "ix" + text[3:]
    if brand == "VW":
        text = text.replace("id. ", "id.")
    if brand == "Seat" and text.startswith("m ii"):
        text = "mii" + text[4:]
    first, _, rest = text.partition(" ")
    family = _strip_generation_suffix(first)
    second = rest.partition(" ")[0].rstrip(",")
    # The historic BMW 700 is not a 7 Series.
    if brand == "BMW" and first != "700" and re.fullmatch(r"[1-8][0-9]{2}", first):
        return first[0] + "er"
    if brand == "Smart":
        return family.removeprefix("#")
    if brand == "Renault" and family in {"r4", "r5"}:
        return family[1:]
    # Only join model codes, never ratings such as Enyaq 80 or C 200.
    if second.isdigit() and (
        family in {"i", "ix", "ev", "ioniq", "ex", "xc", "bz", "atto", "sealion"}
        or (brand == "BMW" and family == "x")
        or (brand == "Audi" and family == "q")
        or (brand == "Volvo" and family == "c")
    ):
        return family + second
    if family in {"model", "amg"} or (brand == "BYD" and second in {"surf", "u"}):
        return f"{family} {second}".strip()
    if brand == "Mercedes-Benz" and family == "e" and "coupe" in rest.split():
        return "e coupe"
    if brand == "Land Rover" and family in {"range", "discovery"}:
        # The catalogue may place Sport after the engine code or use Sports.
        if family == "range" and second == "rover":
            for variant in ("evoque", "velar"):
                if variant in rest.split():
                    return variant
        if re.search(r"\bsports?\b", rest):
            return family + " sport"
    if brand == "Ford" and family == "transit":
        submodel = re.search(r"\b(connect|courier|custom)\b", rest)
        if submodel:
            return f"{family} {submodel[1]}"
    return family


def _strip_generation_suffix(token: str) -> str:
    """Collapse a model-family token to its generation-independent stem.

    Bridges the two taxonomies' suffix conventions so both sides agree:

      * Mercedes ``"c-klasse"`` (KBA Modellreihe) -> ``"c"`` (HSN/TSN uses the
        single-letter class), via an explicit ``-klasse`` strip;
      * Opel/VW generation suffixes ``"corsa-d"`` / ``"astra-k"`` /
        ``"ascona-c"`` (HSN/TSN) -> ``"corsa"`` / ``"astra"`` / ``"ascona"``, so
        they match the suffix-less KBA family ``"corsa"`` / ``"astra"``;
      * Trailing comma from KBA comma-separated multi-model strings
        (``"glk,"`` -> ``"glk"``, ``"mirage,"`` -> ``"mirage"``): the KBA
        Modellreihe sometimes lists two successor models as ``"MERCEDES GLK,
        GLC"``; the first token carries a trailing comma that must be stripped
        so it matches the single-model lookup key ``"glk"``;
      * Trailing exclamation mark from HSN/TSN brand quirks (``"up!"`` ->
        ``"up"``): VW's city car is stored as ``"VW Up! 1.0"`` in the HSN/TSN
        file but the KBA Modellreihe uses ``"VW UP"`` (no ``!``); stripping the
        ``!`` makes both sides agree on ``"up"``.

    The generation strip fires ONLY when the suffix is a short trailing
    ``-<1-2 chars>`` AND the stem before it is at least three characters, so
    genuine hyphenated names with a short STEM are preserved (``"c-max"``,
    ``"b-max"``, ``"gt-r"``, ``"e-tron"`` keep their hyphen).
    """
    if not token:
        return ""
    # Strip trailing comma (comma-separated multi-model KBA strings).
    if token.endswith(","):
        token = token[:-1]
    # Strip trailing exclamation mark (e.g. HSN/TSN "up!" -> "up").
    if token.endswith("!"):
        token = token[:-1]
    if not token:
        return ""
    if token.endswith("-klasse"):
        return token[: -len("-klasse")]
    head, sep, tail = token.rpartition("-")
    if sep and len(head) >= 3 and 1 <= len(tail) <= 2:
        return head
    return token


def _looks_like_model_token(token: str) -> bool:
    """Heuristic: a token that is clearly a model designator, not a brand word.

    Used only on the fleet-side branch of :func:`model_family` to avoid stripping
    a leading token that is actually the model (defensive; KBA Modellreihe
    strings always start with the brand, so this rarely triggers).
    """
    # Numeric / alphanumeric model codes ("500", "147", "a-klasse", "id.3").
    return bool(token) and (token[0].isdigit() or "-" in token or "." in token)


@dataclass(frozen=True)
class EngineRecord:
    """Representative engine attributes for a brand/model family (median aggregate)."""

    power_kw: float
    power_ps: float
    displacement_ccm: float
    fuel_detail: str
    hsn: str
    tsn: str

    def as_columns(self) -> dict[str, object]:
        """Return the record as the five public attach columns."""
        return {
            "engine_power_kw": self.power_kw,
            "engine_power_ps": self.power_ps,
            "displacement_ccm": self.displacement_ccm,
            "fuel_detail": self.fuel_detail,
            "hsn": self.hsn,
            "tsn": self.tsn,
        }


@dataclass(frozen=True)
class VariantPool:
    """A pool of HSN/TSN variant rows for a fallback tier (brand or global).

    Holds parallel numpy arrays for a uniform-random draw; the fuel_detail is
    the authoritative HSN/TSN fuel-group string for this pool (already
    fuel-conditioned by how the pool is constructed). The arrays may contain
    many rows; drawing a random index each time ensures unmatched cars are NOT
    all assigned one identical engine fingerprint.
    """

    power_kw: np.ndarray
    power_ps: np.ndarray
    displacement: np.ndarray
    fuel_detail: str       # authoritative fuel string for this pool (already fuel-filtered)
    hsn: np.ndarray
    tsn: np.ndarray
    fuel_specific: bool = False
    mixed_fuels: Optional[np.ndarray] = None
    non_plug_in: Optional[np.ndarray] = None
    undated_pool: Optional["VariantPool"] = None
    #: Share of the registered cars of every type (rows) that counts here, per age band (columns). ``None``: all of them.
    stock_factors: Optional[np.ndarray] = None

    @classmethod
    def from_group(cls, group: pd.DataFrame, fuel_detail: str) -> "VariantPool":
        """Build a pool from a subset of the HSN/TSN frame."""
        fuel_specific = bool(group["fuel"].eq(fuel_detail).all())
        # Older catalogue rows sometimes use the generic hybrid fuel for explicit plug-ins.
        keep = None
        if fuel_specific and fuel_detail in ("Benzin/Elektro", "Diesel/Elektro"):
            plug = group["model"].str.contains(r"\b(?:phev|plug[ -]?in)\b", case=False, na=False)
            if "_official_fuel" in group:
                plug &= ~group["_official_fuel"]
            if plug.any():
                keep = ~plug.to_numpy(dtype=bool)
        return cls(
            power_kw=group["power_kw"].to_numpy(dtype=float),
            power_ps=group["power_ps"].to_numpy(dtype=float),
            displacement=group["displacement_ccm"].to_numpy(dtype=float),
            fuel_detail=fuel_detail,
            hsn=group["hsn"].to_numpy(dtype=str),
            tsn=group["tsn"].to_numpy(dtype=str),
            fuel_specific=fuel_specific,
            mixed_fuels=None if fuel_specific else group["fuel"].to_numpy(),
            non_plug_in=keep,
        )

    @cached_property
    def compatible(self) -> Optional["VariantPool"]:
        """Keep ambiguous plug-ins out of ordinary hybrid pools at every tier."""
        keep = self.non_plug_in
        if keep is None:
            return self
        if not keep.any():
            return None
        return VariantPool(self.power_kw[keep], self.power_ps[keep], self.displacement[keep],
                           self.fuel_detail, self.hsn[keep], self.tsn[keep], fuel_specific=True,
                           stock_factors=None if self.stock_factors is None else self.stock_factors[keep])

    @classmethod
    def combine(cls, pools: list["VariantPool"]) -> "VariantPool":
        """Pool compatible fuels of one family for a single dated stock draw."""
        if len(pools) == 1:
            return pools[0]
        factors = None
        if any(p.stock_factors is not None for p in pools):
            bands = next(p.stock_factors.shape[1] for p in pools if p.stock_factors is not None)
            factors = np.concatenate([np.ones((len(p.hsn), bands)) if p.stock_factors is None else p.stock_factors
                                      for p in pools])
        return cls(
            power_kw=np.concatenate([p.power_kw for p in pools]),
            power_ps=np.concatenate([p.power_ps for p in pools]),
            displacement=np.concatenate([p.displacement for p in pools]),
            fuel_detail=pools[0].fuel_detail,
            hsn=np.concatenate([p.hsn for p in pools]),
            tsn=np.concatenate([p.tsn for p in pools]),
            mixed_fuels=np.concatenate([np.repeat(p.fuel_detail, len(p.hsn)) for p in pools]),
            undated_pool=pools[0],
            stock_factors=factors,
        )

    def converted_to_gas(self, share: np.ndarray) -> "VariantPool":
        """These petrol types as cars converted to liquefied gas later, with the ``share`` of converted cars per age band."""
        factors = np.tile(share, (len(self.hsn), 1))
        return replace(self, fuel_detail="Benzin/Autogas",
                       stock_factors=factors if self.stock_factors is None else factors * self.stock_factors)


def _draw_record(pool: VariantPool, rng: np.random.Generator, *, row_fuel: bool = False) -> EngineRecord:
    """Draw one variant uniformly from a pool (deterministic via rng)."""
    return _record_at(pool, int(rng.integers(len(pool.power_kw))), row_fuel=row_fuel)


def _record_at(pool: VariantPool, i: int, *, row_fuel: bool = False) -> EngineRecord:
    fuel = pool.mixed_fuels[i] if row_fuel and pool.mixed_fuels is not None else pool.fuel_detail
    return EngineRecord(pool.power_kw[i], pool.power_ps[i], pool.displacement[i],
                        fuel, pool.hsn[i], pool.tsn[i])


def _aggregate(group: pd.DataFrame) -> EngineRecord:
    """Collapse the HSN/TSN rows of one match key to a representative record.

    Power and displacement are the MEDIAN over the variants (robust to the wide
    spread of generations within a model family); the (hsn, tsn) pair is the
    most common one; the fuel is the most common (dominant) fuel string.
    """
    power_kw = float(np.median(group["power_kw"].to_numpy(dtype=float)))
    power_ps = float(np.median(group["power_ps"].to_numpy(dtype=float)))
    displacement = float(np.median(group["displacement_ccm"].to_numpy(dtype=float)))
    fuel_detail = str(group["fuel"].mode().iloc[0]) if len(group) else ""
    hsn_tsn_pairs = list(zip(group["hsn"].astype(str), group["tsn"].astype(str)))
    hsn, tsn = Counter(hsn_tsn_pairs).most_common(1)[0][0] if hsn_tsn_pairs else ("", "")
    return EngineRecord(power_kw, power_ps, displacement, fuel_detail, hsn, tsn)


def _official_catalogue(df, fuel_codes, emissions):
    """Resolve SV 4.2 and SV 2.2.1 once, before any family or fallback pools."""
    original = {}
    conflicts = {}
    counts = Counter()
    fuels = []
    official = []
    for row in df.itertuples():
        if not (row.power_kw > 0 and float(row.power_kw).is_integer()):
            raise ValueError(f"Invalid catalogue kW for {row.hsn}/{row.tsn}: {row.power_kw}")
        key = row.hsn, row.tsn, int(row.power_kw)
        original[key] = row.fuel
        codes = set(emissions.get(key, ()))
        if key in fuel_codes:
            codes.add(fuel_codes[key])
        official.append(bool(codes))
        if len(codes) > 1:
            conflicts[key] = tuple(sorted(codes))
            counts["conflicting"] += 1
            fuels.append(None)
        elif codes:
            code = codes.pop()
            if code not in OFFICIAL_FUELS:
                raise ValueError(f"Unsupported KBA fuel {code} for {key}")
            fuel = OFFICIAL_FUELS[code]
            counts["corrected" if fuel != row.fuel else "confirmed"] += 1
            fuels.append(fuel)
        else:
            counts["catalogue"] += 1
            fuels.append(row.fuel)

    fallback = counts["catalogue"]
    emit = logger.warning if conflicts or fallback > len(df) / 2 else logger.info
    emit("[fleet_fuels] rows=%d confirmed=%d corrected=%d catalogue=%d (%.1f%%) "
         "excluded=%d conflicting_keys=%d examples=%s", len(df), counts["confirmed"],
         counts["corrected"], fallback, 100 * fallback / max(1, len(df)),
         counts["conflicting"], len(conflicts), list(conflicts.items())[:5])
    df = df.assign(fuel=fuels, _official_fuel=official).dropna(subset=["fuel"])
    if df.empty:
        raise ValueError("No compatible HSN/TSN variants after KBA fuel screening")
    return df, original, conflicts


@dataclass
class HsnTsnLookup:
    """In-memory HSN/TSN lookup keyed by (canonical brand, model family[, fuel]).

    Tiers (queried in order by :meth:`lookup`):

      * ``brand_model_fuel_records`` -- (brand, family, fuel group) -> record
        (the EXACT tier, when the powertrain fuel group is known and present);
      * ``brand_model_records``      -- (brand, family) -> record (MODEL tier);
      * ``brand_records``            -- brand -> median record (BRAND tier);
      * ``segment_fuel_pools``       -- (segment, fuel group) -> pool (SEGMENT tier,
        Task 3: between brand and global; requires segment kwarg to lookup/attach);
      * ``global_record``            -- global median over all variants.
    """

    brand_model_fuel_records: dict[tuple[str, str, str], EngineRecord]
    brand_model_records: dict[tuple[str, str], EngineRecord]
    brand_records: dict[str, EngineRecord]
    global_record: EngineRecord
    brand_fuel_records: dict[tuple[str, str], EngineRecord] = field(default_factory=dict)
    global_fuel_records: dict[str, EngineRecord] = field(default_factory=dict)
    # Variant pools for the pooled fallback tiers (brand/global) — used by
    # attach_hsn_tsn to draw a per-vehicle engine rather than returning one
    # identical median for every unmatched car (Bug 1 fix). Keyed by
    # (brand, fuel_group) and fuel_group respectively (mirroring the median dicts).
    brand_fuel_pools: dict[tuple[str, str], VariantPool] = field(default_factory=dict)
    global_fuel_pools: dict[str, VariantPool] = field(default_factory=dict)
    brand_pools: dict[str, VariantPool] = field(default_factory=dict)
    global_pool: Optional[VariantPool] = field(default=None)
    # Task 3: segment-conditioned engine pool, keyed by (segment, fuel_group).
    # Populated when from_data_path is called (kba_segment_model.csv available).
    # Empty dict when only from_frame is used (e.g. in unit tests without data_path).
    segment_fuel_pools: dict[tuple[str, str], VariantPool] = field(default_factory=dict)
    # Task 4: variant pools for the exact/model tiers, keyed by
    # (brand, family, fuel_group) and (brand, family) respectively. These restore
    # within-group engine variance for the closest match tiers (exact/model) while
    # preserving the pool median as the central value (same as the old deterministic
    # median record).
    brand_model_fuel_pools: dict[tuple[str, str, str], VariantPool] = field(default_factory=dict)
    brand_model_pools: dict[tuple[str, str], VariantPool] = field(default_factory=dict)
    # Diagnostic counters (no-silent-fallback rule).
    _tier_counts: Counter = field(default_factory=Counter)
    _unmapped_brands: Counter = field(default_factory=Counter)
    _variants: Optional[pd.DataFrame] = field(default=None, repr=False, compare=False)
    original_fuels: dict[VariantKey, str] = field(default_factory=dict, repr=False)
    fuel_conflicts: dict[VariantKey, tuple[str, ...]] = field(default_factory=dict)
    additions: Optional[CatalogueAdditions] = field(default=None, repr=False, compare=False)

    @classmethod
    def from_data_path(cls, data_path: str, *, fuel_codes=None, emissions=None,
                       additions: Optional[CatalogueAdditions] = None) -> "HsnTsnLookup":
        """Build the lookup from ``<data_path>/braunschweig/kba/hsn_tsn_lookup.csv``.

        Also loads ``kba_segment_model.csv`` (when present) to build
        segment-conditioned engine pools (Task 3: segment tier between brand
        and global). The segment tagging is opportunistic; a missing
        kba_segment_model.csv only suppresses the segment tier.

        ``additions`` (:mod:`braunschweig.data.kba.catalogue_additions`) puts the types the
        catalogue lacks into every pool and tells strict matching the names of the types of a
        model series. ``None`` (default) leaves the catalogue as scraped.
        """
        path = os.path.join(data_path, HSN_TSN_RELATIVE_PATH)
        if not os.path.exists(path):
            raise FileNotFoundError(
                f"HSN/TSN lookup not found: {path} (run scripts/scrape_hsn_tsn.py "
                f"to (re)generate it; the CSV is local-only / gitignored)."
            )
        # dtype=str at READ time: HSN is a purely numeric 4-digit code with a
        # leading zero ("0603"); int64 inference strips it irreversibly and the
        # later astype(str) would emit "603" on every vehicle. TSN only stays
        # correct by the accident of letter TSNs forcing object dtype.
        df = pd.read_csv(path, dtype={"hsn": str, "tsn": str})
        missing = set(REQUIRED_COLUMNS) - set(df.columns)
        if missing:
            raise RuntimeError(
                f"{path}: missing columns {sorted(missing)} (have "
                f"{sorted(df.columns)}) -- schema drift; re-run scrape_hsn_tsn.py."
            )

        if additions is not None:
            df = additions.with_types(df)
        if emissions is not None:
            df, original, conflicts = _official_catalogue(df, fuel_codes or {}, emissions)
            if additions is not None:
                df = additions.with_petrol_types(df)
        elif fuel_codes is not None:
            fuels = [ELECTRIFIED_FUELS.get(fuel_codes.get((r.hsn, r.tsn, r.power_kw)), r.fuel)
                     for r in df.itertuples()]
            logger.info("[fleet_fuels] SV 4.2 keys=%d corrected=%d of %d catalogue rows",
                        len(fuel_codes), df.fuel.ne(fuels).sum(), len(df))
            df["fuel"] = fuels

        # Task 3: build (canonical_brand, family) -> segment map from
        # kba_segment_model.csv so we can tag every HSN/TSN variant row with a
        # KBA segment and build segment-conditioned variant pools.
        family_to_segment: dict[tuple[str, str], str] = {}
        seg_model_path = os.path.join(data_path, KBA_SEGMENT_MODEL_RELATIVE_PATH)
        if os.path.exists(seg_model_path):
            try:
                df_seg = pd.read_csv(seg_model_path, comment="#")
                for _, row in df_seg.iterrows():
                    seg_model_str = str(row["model"])
                    segment = str(row["segment"])
                    brand_token = seg_model_str.split(" ", 1)[0].upper()
                    cb = canonical_brand(brand_token)
                    if cb is None:
                        continue
                    fam = model_family(cb, seg_model_str)
                    if fam:
                        family_to_segment[(cb, fam)] = segment
                logger.debug(
                    "[hsn_tsn] built family->segment map: %d entries from %s",
                    len(family_to_segment), seg_model_path,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "[hsn_tsn] could not load kba_segment_model.csv for segment "
                    "tagging (segment tier will be skipped): %s", exc,
                )
        else:
            logger.debug(
                "[hsn_tsn] kba_segment_model.csv not found at %s; "
                "segment tier disabled.", seg_model_path,
            )

        lookup = cls.from_frame(df, family_to_segment=family_to_segment)
        lookup.additions = additions
        if emissions is not None:
            # The scraped catalogue has no label for the types from the lists of the KBA: they carry their official fuel.
            lookup.original_fuels = original if additions is None else {**additions.official_fuels(), **original}
            lookup.fuel_conflicts = conflicts
        return lookup

    @classmethod
    def from_frame(
        cls,
        df: pd.DataFrame,
        family_to_segment: Optional[dict[tuple[str, str], str]] = None,
    ) -> "HsnTsnLookup":
        """Build the lookup from an in-memory HSN/TSN frame (used by tests).

        Parameters
        ----------
        df : HSN/TSN variant frame (columns: brand, hsn, tsn, model, power_ps,
            power_kw, displacement_ccm, fuel).
        family_to_segment : optional ``(canonical_brand, family) -> segment`` map
            built from ``kba_segment_model.csv`` in :meth:`from_data_path`. When
            ``None`` (tests / callers without data_path) the segment tier is
            silently disabled (``segment_fuel_pools`` stays empty).
        """
        df = df.copy()
        df["hsn"] = df["hsn"].astype(str)
        df["tsn"] = df["tsn"].astype(str)
        df["fuel"] = df["fuel"].astype(str)
        # The display brand is the match brand; the family is brand-stripped.
        df["_family"] = [model_family(b, m) for b, m in zip(df["brand"], df["model"])]

        brand_model_fuel: dict[tuple[str, str, str], EngineRecord] = {}
        brand_model: dict[tuple[str, str], EngineRecord] = {}
        brand_recs: dict[str, EngineRecord] = {}

        for brand, brand_group in df.groupby("brand"):
            brand_recs[str(brand)] = _aggregate(brand_group)
            for family, fam_group in brand_group.groupby("_family"):
                if not family:
                    continue
                brand_model[(str(brand), str(family))] = _aggregate(fam_group)
                for fuel, fuel_group in fam_group.groupby("fuel"):
                    brand_model_fuel[(str(brand), str(family), str(fuel))] = \
                        _aggregate(fuel_group)

        global_record = _aggregate(df)

        # Task 4: variant pools for the exact/model tiers.
        # ASSUMPTION: the HSN/TSN catalog is unweighted (one row per variant),
        # so the pool draw is uniform over variants; the median is preserved as
        # the pool's central value.
        brand_model_fuel_pools: dict[tuple[str, str, str], VariantPool] = {}
        brand_model_pools: dict[tuple[str, str], VariantPool] = {}
        for brand, brand_group in df.groupby("brand"):
            for family, fam_group in brand_group.groupby("_family"):
                if not family:
                    continue
                brand_model_pools[(str(brand), str(family))] = VariantPool.from_group(
                    fam_group,
                    str(fam_group["fuel"].mode().iloc[0]) if len(fam_group) else "")
                for fuel, fuel_group in fam_group.groupby("fuel"):
                    brand_model_fuel_pools[(str(brand), str(family), str(fuel))] = \
                        VariantPool.from_group(fuel_group, str(fuel))

        brand_fuel: dict[tuple[str, str], EngineRecord] = {}
        brand_fuel_pools: dict[tuple[str, str], VariantPool] = {}
        brand_pools: dict[str, VariantPool] = {}
        for brand, brand_group in df.groupby("brand"):
            brand_pools[str(brand)] = VariantPool.from_group(
                brand_group, str(brand_group["fuel"].mode().iloc[0]) if len(brand_group) else "")
            for fuel, fuel_group in brand_group.groupby("fuel"):
                brand_fuel[(str(brand), str(fuel))] = _aggregate(fuel_group)
                brand_fuel_pools[(str(brand), str(fuel))] = VariantPool.from_group(
                    fuel_group, str(fuel))
        global_fuel: dict[str, EngineRecord] = {}
        global_fuel_pools: dict[str, VariantPool] = {}
        for fuel, fuel_group in df.groupby("fuel"):
            global_fuel[str(fuel)] = _aggregate(fuel_group)
            global_fuel_pools[str(fuel)] = VariantPool.from_group(fuel_group, str(fuel))
        global_pool = VariantPool.from_group(
            df, str(df["fuel"].mode().iloc[0]) if len(df) else "")

        # Task 3: build segment-conditioned variant pools when the
        # family_to_segment map was provided (from_data_path path).
        # Tag each HSN/TSN row with its KBA segment via the (brand, family) key.
        segment_fuel_pools: dict[tuple[str, str], VariantPool] = {}
        if family_to_segment:
            df["_segment"] = [
                family_to_segment.get((str(b), str(f)), "")
                for b, f in zip(df["brand"], df["_family"])
            ]
            tagged = df[df["_segment"] != ""]
            n_tagged = len(tagged)
            n_pools = 0
            for (segment, fuel), seg_fuel_group in tagged.groupby(["_segment", "fuel"]):
                if len(seg_fuel_group) == 0:
                    continue
                segment_fuel_pools[(str(segment), str(fuel))] = VariantPool.from_group(
                    seg_fuel_group, str(fuel)
                )
                n_pools += 1
            logger.debug(
                "[hsn_tsn] segment pools: %d HSN/TSN rows tagged, %d "
                "(segment, fuel) pools built",
                n_tagged, n_pools,
            )

        return cls(
            brand_model_fuel_records=brand_model_fuel,
            brand_model_records=brand_model,
            brand_records=brand_recs,
            global_record=global_record,
            brand_fuel_records=brand_fuel,
            global_fuel_records=global_fuel,
            brand_fuel_pools=brand_fuel_pools,
            global_fuel_pools=global_fuel_pools,
            brand_pools=brand_pools,
            global_pool=global_pool,
            segment_fuel_pools=segment_fuel_pools,
            brand_model_fuel_pools=brand_model_fuel_pools,
            brand_model_pools=brand_model_pools,
            _variants=df,
        )

    @cached_property
    def _technical_pools(self) -> dict[tuple[Optional[str], str, str], VariantPool]:
        """Split ambiguous pools once. Preserve unambiguous direct matches and their draws.

        Keys are (marque, family, fuel), and for the series the additions know (None, KBA series, fuel), or
        (segment, KBA series, fuel) where its cars in this segment have further types.
        """
        pools = self.brand_model_fuel_pools.copy()
        variants = self._variants
        if variants is None:
            raise ValueError("Strict matching requires a lookup built from variant rows")
        by_series, named = {}, np.zeros(len(variants), dtype=bool)
        if self.additions is not None:
            variants = self.additions.with_rated_types(variants)
            by_series, named = self.additions.rows_by_series(variants)
            variants = self.additions.with_displacements(variants, by_series)
        rows = defaultdict(list)
        columns = ["brand", "model", "_family", "fuel"]
        for i, (brand, model, old, fuel) in enumerate(
            variants[columns].itertuples(index=False, name=None)
        ):
            family = _technical_family(brand, model)
            if old != family or named[i]:
                # Both the old pool and an existing destination (e.g. I 5 and I5)
                # change membership. Rebuild both from their complete row sets.
                pools.pop((brand, old, fuel), None)
                pools.pop((brand, family, fuel), None)
            if family and not named[i]:
                rows[brand, family, fuel].append(i)
        for key, positions in rows.items():
            if key not in pools:
                pools[key] = VariantPool.from_group(variants.iloc[positions], key[2])
        types = {key: (positions, None) for key, positions in by_series.items()}
        if self.additions is not None:
            types.update(self.additions.motorhome_types(variants, by_series))
        for (segment, series), (positions, factors) in types.items():
            group = variants.iloc[positions]
            for fuel, places in group.groupby("fuel").indices.items():
                pool = VariantPool.from_group(group.iloc[places], fuel)
                pools[segment, series, fuel] = pool if factors is None else replace(pool, stock_factors=factors[places])
        return pools

    def _strict_pool(self, brand: Optional[str], model: str, drive: str,
                     fuels: list[str], segment: Optional[str]) -> tuple[VariantPool, str]:
        """Prefer the most specific pool with a compatible catalogue fuel."""
        if self.original_fuels and drive == "gas":
            # The scraped catalogue only has bifuel labels. SV 2.2.1 also
            # distinguishes vehicles running on LPG or natural gas alone.
            fuels = [*fuels, "Autogas", "Erdgas"]

        if self.additions is not None and model in self.additions.series:
            families = [(None, model)]  # its marque needs no counterpart in the catalogue
            if segment:
                families.insert(0, (segment, model))
        elif brand:
            family = _technical_family(brand, model)
            families = [(marque, family) for marque in marques_of_series(brand)]
        else:
            families = []

        def candidates():
            for key in families:
                if self.original_fuels and drive in ("hybrid", "phev", "gas"):
                    pools = [p.compatible for fuel in fuels
                             if (p := self._technical_pools.get((*key, fuel))) is not None
                             and p.compatible is not None]
                    if drive == "gas" and self.additions is not None and self.additions.converted_share is not None:
                        petrol = self._technical_pools.get((*key, "Benzin"))
                        if petrol is not None:
                            pools.append(petrol.converted_to_gas(self.additions.converted_share))
                    if pools:
                        yield VariantPool.combine(pools), "exact"
                    continue
                for fuel in fuels:
                    yield self._technical_pools.get((*key, fuel)), "exact"
            if brand:
                for fuel in fuels:
                    yield self.brand_fuel_pools.get((brand, fuel)), "brand"
            if segment:
                for fuel in fuels:
                    yield self.segment_fuel_pools.get((segment, fuel)), "segment"
            for fuel in fuels:
                yield self.global_fuel_pools.get(fuel), "global"

        for pool, tier in candidates():
            if pool is not None and pool.compatible is not None:
                return pool.compatible, tier
        raise ValueError(f"No compatible HSN/TSN variants for {model!r} ({drive}, {fuels})")

    def lookup(self, fleet_brand: str, family: str,
               powertrain: Optional[str] = None,
               segment: Optional[str] = None) -> tuple[EngineRecord, str]:
        """Resolve (fleet brand, model family, powertrain[, segment]) -> (record, tier).

        Tier order: exact (brand+family+fuel group) -> model (brand+family) ->
        brand (brand median) -> segment (segment+fuel pool, Task 3) ->
        global (global median). The fuel group is the dominant HSN/TSN fuel
        string for the powertrain; an exact-tier hit additionally requires that
        fuel group to be present for the model family, else the match drops to
        the model tier (so a model with no electric variant in the HSN/TSN file
        still gets its combustion median).

        The ``segment`` parameter enables the SEGMENT tier (between brand and
        global): when given and ``segment_fuel_pools`` contains an entry for
        ``(segment, fuel_group)``, that pool is used. Pass ``None`` (default)
        to skip the segment tier entirely (OFF-safe for callers without segment
        data and for from_frame-built lookups without segment pools).
        """
        brand = canonical_brand(fleet_brand)
        fuel_group = powertrain_to_fuel_group(powertrain)
        if brand is None:
            if fleet_brand:
                self._unmapped_brands[str(fleet_brand)] += 1
            # No brand match: try segment tier first, then global.
            if segment is not None and fuel_group is not None and self.segment_fuel_pools:
                pool = self.segment_fuel_pools.get((str(segment), fuel_group))
                if pool is not None:
                    self._tier_counts["segment"] += 1
                    # Return global_record as a placeholder; attach_hsn_tsn
                    # detects tier=="segment" and draws from the pool directly.
                    return self.global_record, "segment"
            self._tier_counts["global"] += 1
            if fuel_group is not None:
                rec = self.global_fuel_records.get(fuel_group)
                if rec is not None:
                    return rec, "global"
            return self.global_record, "global"

        if family:
            if fuel_group is not None:
                rec = self.brand_model_fuel_records.get((brand, family, fuel_group))
                if rec is not None:
                    self._tier_counts["exact"] += 1
                    return rec, "exact"
            rec = self.brand_model_records.get((brand, family))
            if rec is not None:
                self._tier_counts["model"] += 1
                return rec, "model"

        # BRAND tier, fuel-conditioned first.
        if fuel_group is not None:
            rec = self.brand_fuel_records.get((brand, fuel_group))
            if rec is not None:
                self._tier_counts["brand"] += 1
                return rec, "brand"
        rec = self.brand_records.get(brand)
        if rec is not None:
            self._tier_counts["brand"] += 1
            return rec, "brand"

        # SEGMENT tier (Task 3): between brand and global.
        # Only active when the caller passes a segment AND segment_fuel_pools
        # are populated (i.e. from_data_path with kba_segment_model.csv).
        if segment is not None and fuel_group is not None and self.segment_fuel_pools:
            pool = self.segment_fuel_pools.get((str(segment), fuel_group))
            if pool is not None:
                self._tier_counts["segment"] += 1
                # Return global_record as a placeholder; attach_hsn_tsn detects
                # tier=="segment" and draws from the pool directly.
                return self.global_record, "segment"

        # GLOBAL tier, fuel-conditioned first.
        if fuel_group is not None:
            rec = self.global_fuel_records.get(fuel_group)
            if rec is not None:
                self._tier_counts["global"] += 1
                return rec, "global"
        self._tier_counts["global"] += 1
        return self.global_record, "global"

    def get_pool(self, fleet_brand: str,
                 powertrain: Optional[str] = None) -> Optional[VariantPool]:
        """Return the best-matching variant pool for a brand/global fallback.

        Used by :func:`attach_hsn_tsn` for the pooled tiers (brand/global) so
        that the drawn engine varies per vehicle rather than being a single
        constant median. Returns ``None`` when the pool dicts are empty (e.g.
        a lookup built before Task 2; callers fall back to the median record).
        """
        brand = canonical_brand(fleet_brand)
        fuel_group = powertrain_to_fuel_group(powertrain)
        if brand is not None and fuel_group is not None:
            pool = self.brand_fuel_pools.get((brand, fuel_group))
            if pool is not None:
                return pool
            pool = self.brand_pools.get(brand)
            if pool is not None:
                return pool
        elif brand is not None:
            pool = self.brand_pools.get(brand)
            if pool is not None:
                return pool
        # Global fallback.
        if fuel_group is not None:
            pool = self.global_fuel_pools.get(fuel_group)
            if pool is not None:
                return pool
        return self.global_pool

    def get_segment_pool(self, segment: str,
                         powertrain: Optional[str] = None) -> Optional[VariantPool]:
        """Return the segment-conditioned variant pool for a segment/fuel combo.

        Used by :func:`attach_hsn_tsn` when tier is ``"segment"`` so that
        each vehicle draws a varied engine from the matching segment+fuel pool.
        Returns ``None`` when the segment tier is not populated or the
        (segment, fuel_group) pair is absent.
        """
        if not self.segment_fuel_pools:
            return None
        fuel_group = powertrain_to_fuel_group(powertrain)
        if fuel_group is None:
            return None
        return self.segment_fuel_pools.get((str(segment), fuel_group))

    def get_model_pool(self, brand: str, family: str,
                       fuel: Optional[str] = None) -> Optional[VariantPool]:
        """Return the variant pool for the exact or model tier.

        Used by :func:`attach_hsn_tsn` for exact/model tier draws so that each
        vehicle receives a varied engine rather than one identical median.
        Tries the fuel-conditioned pool (exact tier key) first; falls back to
        the fuel-agnostic model pool (model tier key). Returns ``None`` when no
        pool is present (e.g. lookup built without Task 4 pools or unknown brand).
        """
        if fuel is not None:
            pool = self.brand_model_fuel_pools.get((brand, family, fuel))
            if pool is not None:
                return pool
        return self.brand_model_pools.get((brand, family))

    def log_tier_rates(self) -> None:
        """Log the per-tier match rates (no-silent-fallback rule).

        A low ``exact + model`` rate is escalated to WARNING because it signals a
        brand/model normalisation bug rather than merely sparse reference data.
        """
        total = sum(self._tier_counts.values())
        if total == 0:
            logger.info("[hsn_tsn] no vehicles matched (empty fleet).")
            return
        exact = self._tier_counts.get("exact", 0)
        model = self._tier_counts.get("model", 0)
        brand = self._tier_counts.get("brand", 0)
        glob = self._tier_counts.get("global", 0)
        exact_model_rate = (exact + model) / total
        emit = logger.warning if exact_model_rate < 0.5 else logger.info
        emit(
            "[hsn_tsn] match tier rates over %d vehicles: exact %d (%.1f%%), "
            "model %d (%.1f%%), brand %d (%.1f%%), global %d (%.1f%%); "
            "exact+model %.1f%%",
            total, exact, 100.0 * exact / total, model, 100.0 * model / total,
            brand, 100.0 * brand / total, glob, 100.0 * glob / total,
            100.0 * exact_model_rate,
        )
        if self._unmapped_brands:
            top = ", ".join(
                f"{b}={c}" for b, c in self._unmapped_brands.most_common(10))
            logger.warning(
                "[hsn_tsn] %d unmapped fleet brand(s) used segment or global "
                "fallback (top: %s); add them to FLEET_BRAND_TO_HSN_TSN if a "
                "HSN/TSN counterpart exists.",
                len(self._unmapped_brands), top,
            )


# Task 4: exact and model tiers now draw from variant pools (like brand/global/
# segment), so they are added to the pooled set. The exact/model pools preserve
# the pool median as the central value while restoring within-group engine variance.
_POOLED_TIERS = frozenset({"exact", "model", "brand", "global", "segment"})


def attach_hsn_tsn(df_vehicles: pd.DataFrame,
                   data_path: Optional[str] = None,
                   lookup: Optional[HsnTsnLookup] = None,
                   random_seed: int = 0,
                   keep_tier: bool = True,
                   *, power_targets: Optional[PowerTargets] = None,
                   strict_matching: bool = False,
                   variant_targets: Optional[VariantTargets] = None,
                   supported_groups: Optional[Callable[[VariantKey, str], tuple[str, ...]]] = None,
                   report: Optional[dict] = None,
                   ) -> pd.DataFrame:
    """Attach the five HSN/TSN engine columns to every fleet vehicle.

    For each vehicle the matcher looks up (brand, model family, powertrain) and,
    on a miss, falls back to (brand, model family) -> brand median -> global
    median. The added columns are ``engine_power_kw``, ``engine_power_ps``,
    ``displacement_ccm``, ``fuel_detail``, ``hsn``, ``tsn``. Match-tier rates are
    logged (no-silent-fallback rule).

    By default, ``fuel_detail`` is derived from the vehicle's own ``powertrain`` via
    :data:`POWERTRAIN_TO_FUEL_GROUP`; it is never copied verbatim from the lookup
    record (which may reflect a different fuel for the same model family). This
    ensures a diesel car never carries "Benzin" in ``fuel_detail``.

    For ALL pooled tiers (``exact``, ``model``, ``brand``, ``segment``, ``global``)
    the engine numbers (power_kw/ps, displacement, hsn/tsn) are drawn uniformly
    at random from the matched variant pool so that vehicles do NOT all share one
    identical engine fingerprint. The draw is deterministic given ``random_seed``.
    The exact/model draws use a brand+family[+fuel] pool (Task 4: within-group
    variance restored; pool median equals the old deterministic record). Pooled
    draws are never cached so every vehicle gets an independent draw.

    Parameters
    ----------
    df_vehicles : DataFrame with at least ``brand``, ``model`` and ``powertrain``
        columns (as produced by
        :func:`braunschweig.synthesis.vehicles.fleet_sampling_de.sample_fleet`).
    data_path : synpp ``data_path``; used to build the lookup when ``lookup`` is
        ``None``.
    lookup : an optional pre-built :class:`HsnTsnLookup` (avoids re-reading the
        CSV when attaching to several frames).
    random_seed : integer seed for the numpy RNG used to draw from variant pools
        for the pooled fallback tiers. Default 0 (fully deterministic).
    keep_tier : when ``True`` (default) the diagnostic ``hsn_tsn_match_tier``
        column is kept on the returned frame (handy for analysis / tests); set
        ``False`` to drop it.
    power_targets : optionally reweight compatible brand, segment and global
        variant pools with MiD power targets. Requires ``household_id``, a unique
        ``vehicle_id`` and ``segment``. Adds ``power_source`` independently of
        ``keep_tier``. The original pool draw still advances the legacy stream.
    strict_matching : distinguish multi-token model codes and require actual
        catalogue fuel compatibility for known drives. Use the catalogue fuel
        in ``fuel_detail``. Only ``exact`` indicates a compatible family match.
        For a missing family, try brand, segment and global in that order.
    variant_targets : optionally replace strict exact draws with stock- and
        age-conditioned draws after advancing the original random streams.
    supported_groups : optionally resolve a dated conventional engine's Euro
        conflict within its exact fuel, family and final catalogue rating.
    """
    record_columns = ["brand", "model", "powertrain"]
    required = set(record_columns)
    if variant_targets is not None:
        if not strict_matching or power_targets is None:
            raise ValueError("Variant calibration requires strict matching and power targets")
        record_columns.append("age_band")
        required.add("age_band")
    if supported_groups is not None:
        if variant_targets is None:
            raise ValueError("Euro preferences require dated variant targets")
        record_columns.append("euro_class")
        if "euro6_substage" in df_vehicles:
            record_columns.append("euro6_substage")
    if power_targets is not None:
        record_columns.extend(["household_id", "vehicle_id"])
        required.update((*record_columns, "segment"))
    missing = required - set(df_vehicles.columns)
    if missing:
        raise ValueError(
            f"attach_hsn_tsn: df_vehicles is missing required columns "
            f"{sorted(missing)}"
        )
    if power_targets is not None and (
        df_vehicles[["household_id", "vehicle_id"]].isna().any().any()
        or not df_vehicles["vehicle_id"].is_unique
    ):
        raise ValueError("MiD power conditioning requires non-null household and unique vehicle IDs")
    if lookup is None:
        if data_path is None:
            raise ValueError("attach_hsn_tsn: provide either data_path or lookup")
        lookup = HsnTsnLookup.from_data_path(data_path)

    # Task 3: read the "segment" column when present; None otherwise so the
    # segment tier is skipped (OFF-safe for callers without segment data).
    has_segment = "segment" in df_vehicles.columns
    segment_values: list[Optional[str]] = (
        df_vehicles["segment"].tolist() if has_segment else [None] * len(df_vehicles)
    )

    rng = np.random.default_rng(random_seed)
    fuels_by_drive = defaultdict(list)
    if strict_matching:
        # Import here because feasibility itself uses the upstream family keys.
        from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN

        for fuel, drive in FUEL_STRING_TO_POWERTRAIN.items():
            fuels_by_drive[drive].append(fuel)
        strict_pools = {}
        correction_rng = np.random.default_rng(np.random.SeedSequence(random_seed, spawn_key=(1,)))

    n = len(df_vehicles)
    power_kw = [0.0] * n
    power_ps = [0.0] * n
    displacement = [0.0] * n
    fuel_detail = [""] * n
    hsn = [""] * n
    tsn = [""] * n
    tier = [""] * n
    power_sources: list[str] = []
    variant_groups = defaultdict(dict)
    weights_cache: dict[tuple[int, str, str], VariantWeights] = {}
    regional_rates = power_targets.regional_rates if power_targets is not None else {}
    proposals: dict[str, dict[int, EngineRecord]] = {drive: {} for drive in regional_rates}
    eligible: Counter = Counter()
    target_coverage = candidate_coverage = 0.0
    uncovered_bins: Counter = Counter()
    compared = 0

    def store_record(i: int, rec: EngineRecord, drive: str) -> None:
        power_kw[i] = rec.power_kw
        power_ps[i] = rec.power_ps
        displacement[i] = rec.displacement_ccm
        # A mixed fallback pool's dominant fuel must not override the vehicle's drive.
        fuel_detail[i] = (rec.fuel_detail if strict_matching else
                          POWERTRAIN_TO_FUEL_GROUP.get(str(drive).lower()) or rec.fuel_detail)
        hsn[i] = rec.hsn
        tsn[i] = rec.tsn

    # Cache is ONLY for exact/model tiers (deterministic medians). Pooled tiers
    # (brand/global/segment) are drawn per-vehicle from the variant pool and must
    # NOT be cached (each draw must use the rng so different vehicles get different
    # engines).
    cache: dict[tuple[str, str, str, str], tuple[EngineRecord, str]] = {}
    records = df_vehicles[record_columns].to_dict(orient="records")
    for i, row in enumerate(records):
        brand = row["brand"]
        model = row["model"]
        powertrain = row["powertrain"]
        seg = segment_values[i]
        seg_str = None if pd.isna(seg) else str(seg)
        family = model_family(canonical_brand(brand) or "", model)
        # Include segment in cache key so different segments don't share a cache entry.
        key = (str(brand), str(family), str(powertrain), str(seg_str))
        pool = None

        cached = cache.get(key)
        if cached is not None:
            rec, vehicle_tier = cached
            # Pooled tiers are never cached — they must always draw per-vehicle.
            # If somehow a pooled tier ends up cached (shouldn't happen), draw anyway.
            if vehicle_tier in _POOLED_TIERS:
                cached = None

        if cached is None:
            rec_raw, vehicle_tier = lookup.lookup(brand, family, powertrain,
                                                  segment=seg_str)
            if vehicle_tier in _POOLED_TIERS:
                # Pool draw: per-vehicle random engine from the matched variant
                # distribution. Never cached so every vehicle gets an independent draw.
                if vehicle_tier in ("exact", "model"):
                    # Task 4: draw from the brand+family[+fuel] variant pool so that
                    # exact/model matched vehicles get varied engine attributes rather
                    # than the same deterministic median. The canonical brand is
                    # already resolved in the lookup; resolve it here for the pool key.
                    cb = canonical_brand(brand) or ""
                    fuel_group = powertrain_to_fuel_group(powertrain)
                    pool = lookup.get_model_pool(cb, family, fuel_group)
                elif vehicle_tier == "segment" and seg_str is not None:
                    pool = lookup.get_segment_pool(seg_str, powertrain)
                else:
                    pool = lookup.get_pool(brand, powertrain)
                if pool is not None and len(pool.power_kw) > 0:
                    rec = _draw_record(pool, rng, row_fuel=strict_matching)
                else:
                    rec = rec_raw
                # Do NOT add to cache — the next vehicle at this spec must draw again.
            else:
                # No remaining deterministic (non-pooled) tiers after Task 4; keep
                # the cache branch for forward compatibility.
                rec = rec_raw
                cache[key] = (rec, vehicle_tier)
        else:
            rec, vehicle_tier = cached

        # Draw corrections separately after advancing the original stream:
        # changing to a singleton pool would otherwise shift subsequent draws.
        fuels = fuels_by_drive.get(str(powertrain).strip().lower()) if strict_matching else None
        if fuels:
            strict_key = (brand, model, powertrain, seg_str)
            if strict_key not in strict_pools:
                strict_pools[strict_key] = lookup._strict_pool(
                    canonical_brand(brand), model, powertrain, fuels, seg_str)
            strict_pool, strict_tier = strict_pools[strict_key]
            # Only a dated stock draw may combine fuels. If that draw has no
            # support, retain the first compatible pool and its original stream.
            provisional = strict_pool.undated_pool or strict_pool
            if pool is not provisional:
                rec = _draw_record(provisional, correction_rng)
            pool = strict_pool
            if vehicle_tier != strict_tier:
                lookup._tier_counts[vehicle_tier] -= 1
                lookup._tier_counts[strict_tier] += 1
                if strict_tier == "exact" and canonical_brand(brand) is None:
                    lookup._unmapped_brands[str(brand)] -= 1  # the additions name its series
                vehicle_tier = strict_tier

        if power_targets is not None:
            if vehicle_tier in ("exact", "model"):
                power_sources.append(f"hsn_tsn_{vehicle_tier}")
                if variant_targets is not None and vehicle_tier == "exact" and fuels:
                    families = variant_groups[seg_str, powertrain, row["age_band"]]
                    families.setdefault(id(pool), (pool, []))[1].append(i)
            else:
                weights_key = (id(pool), str(seg_str), str(powertrain))
                if weights_key not in weights_cache:
                    weights_cache[weights_key] = _power_weights(
                        power_targets, pool, seg_str, powertrain, strict_pool=bool(fuels))
                weights = weights_cache[weights_key]
                power_sources.append(weights.source)
                if weights.target_coverage is not None:
                    target_coverage += weights.target_coverage
                    candidate_coverage += weights.candidate_coverage
                    uncovered_bins.update(weights.uncovered_bins)
                    compared += 1
                if weights.cumulative_weights is not None:
                    power_rng = vehicle_power_rng(random_seed, row["household_id"], row["vehicle_id"])
                    cdf = weights.cumulative_weights
                    draw = power_rng.random() * cdf[-1]
                    index = int(np.searchsorted(cdf, draw, side="right"))
                    rec = _record_at(pool, index)
                    if weights.regional_cdf is not None and np.isfinite(weights.regional_offsets[index]):
                        eligible[powertrain] += 1
                        paired_draw = draw - weights.regional_offsets[index]
                        alternative = _record_at(pool, int(np.searchsorted(
                            weights.regional_cdf, paired_draw, side="right")))
                        if alternative != rec:
                            proposals[powertrain][i] = alternative

        store_record(i, rec, powertrain)
        tier[i] = vehicle_tier

    if variant_targets is not None:
        regional_kw = None
        if variant_targets.age_margins and regional_rates:
            regional_kw = np.asarray(power_kw)
            for changes in proposals.values():
                for i, record in changes.items():
                    regional_kw[i] = record.power_kw
        draws = variant_targets.draws(variant_groups, records, random_seed, power_sources,
                                     regional_rates, regional_kw=regional_kw, report=report)
        for i, pool, j, alternative in draws:
            drive = records[i]["powertrain"]
            store_record(i, _record_at(pool, j, row_fuel=True), drive)
            if alternative is not None:
                eligible[drive] += 1
                if alternative != j:
                    proposals[drive][i] = _record_at(pool, alternative, row_fuel=True)

    if regional_rates:
        regional = {}
        baseline_kw = np.asarray(power_kw)
        for drive, (target, _) in regional_rates.items():
            mask = df_vehicles["powertrain"].eq(drive).to_numpy(dtype=bool, na_value=False)
            if _accept_regional_power(drive, target, mask, baseline_kw, proposals[drive], eligible[drive],
                                      report=regional):
                for i, alternative in proposals[drive].items():
                    store_record(i, alternative, drive)
        if report is not None:
            report["regional"] = regional

    if variant_targets is not None:
        if supported_groups is not None:
            for i, pool, j in variant_targets.replacements(
                    variant_groups, records, random_seed, hsn, tsn, power_kw, supported_groups, report=report):
                store_record(i, _record_at(pool, j), records[i]["powertrain"])
        variant_targets.label_periods(power_sources, tier, hsn, tsn, power_kw, records)

    out = df_vehicles.copy()
    out["engine_power_kw"] = power_kw
    out["engine_power_ps"] = power_ps
    out["displacement_ccm"] = displacement
    out["fuel_detail"] = fuel_detail
    out["hsn"] = hsn
    out["tsn"] = tsn
    out["hsn_tsn_match_tier"] = tier
    if power_targets is not None:
        out["power_source"] = power_sources
        _log_power_sources(power_sources, compared, target_coverage, candidate_coverage,
                           uncovered_bins, report=report)

    # Log the per-vehicle tier rates from the attached column (authoritative;
    # independent of the lookup's own internal counter, which the spec-cache
    # short-circuits on repeats).
    _log_tier_rates_from_column(tier, +lookup._unmapped_brands, report=report)  # "+" drops the zeros

    if not keep_tier:
        out = out.drop(columns="hsn_tsn_match_tier")
    return out


def _accept_regional_power(drive: str, target: float, mask: np.ndarray, power_kw: np.ndarray,
                           proposals: dict[int, EngineRecord], eligible: int, *, report=None) -> bool:
    """Compare one paired proposal against the full drive stock, including strong matches."""
    valid = mask & np.isfinite(power_kw) & (power_kw > 0)
    n = int(valid.sum())
    if not n:
        if report is not None:
            report[drive] = dict(valid=0, eligible=eligible, proposed_changes=len(proposals),
                                 accepted=False, changed=0)
        if mask.any():
            logger.warning("[fleet_power] regional %s: no valid power records", drive)
        return False
    high = power_kw >= REGIONAL_THRESHOLD_KW
    baseline = int(high[valid].sum())
    proposed = baseline + sum(int(rec.power_kw >= REGIONAL_THRESHOLD_KW) - int(high[i])
                              for i, rec in proposals.items())
    # The target must lie strictly beyond the midpoint in the proposed direction.
    # Compare shares directly so a half-car tie cannot round into an improvement.
    midpoint = (baseline + proposed) / (2 * n)
    accepted = ((proposed > baseline and target > midpoint)
                or (proposed < baseline and target < midpoint))
    if report is not None:
        report[drive] = dict(valid=n, eligible=eligible, proposed_changes=len(proposals),
                             accepted=bool(accepted), changed=len(proposals) if accepted else 0)
    logger.info("[fleet_power] regional %s: valid=%d baseline=%.3f%% proposal=%.3f%% target=%.3f%% "
                "eligible=%d proposed_changes=%d accepted=%s changed=%d",
                drive, n, 100 * baseline / n, 100 * proposed / n, 100 * target,
                eligible, len(proposals), accepted, len(proposals) if accepted else 0)
    return accepted


def _power_weights(targets: PowerTargets, pool: Optional[VariantPool],
                   segment: Optional[str], powertrain: str,
                   *, strict_pool: bool = False) -> VariantWeights:
    # Strict pools already passed the drive check, including SV-only fuels.
    # A legacy mixed pool also has a fuel label (its mode).
    if (pool is None or not pool.fuel_specific
            or (not strict_pool and pool.fuel_detail != powertrain_to_fuel_group(powertrain))):
        return VariantWeights("legacy_no_compatible_pool")
    viable = (np.isfinite(pool.power_kw) & (pool.power_kw > 0)
              & np.isfinite(pool.power_ps) & (pool.power_ps > 0)
              & np.isfinite(pool.displacement) & (pool.displacement >= 0)
              & ~np.isin(pool.hsn, ("", "nan")) & ~np.isin(pool.tsn, ("", "nan")))
    if not viable.any():
        return VariantWeights("legacy_no_compatible_pool")
    return targets.weights_for(segment, powertrain, pool.power_kw, viable)


def _log_power_sources(sources: list[str], compared: int,
                       target_coverage: float, candidate_coverage: float,
                       uncovered_bins: Counter, *, report=None) -> None:
    counts = Counter(sources)
    if report is not None:
        report["power_sources"] = dict(counts)
    conditioned = counts["mid_segment_powertrain"] + counts["mid_segment"]
    fallback = sum(count for source, count in counts.items() if source.startswith("legacy_"))
    weak = conditioned + fallback
    if not weak:
        logger.info("[fleet_power] no weak matches eligible for survey weighting among %d vehicles "
                    "(%d plug-in matches excluded)", len(sources), counts["catalogue_plug_in"])
        return
    uncovered = 1 - target_coverage / compared if compared else None
    uncovered_ranges = {f"{POWER_BIN_EDGES_KW[i]}-{POWER_BIN_EDGES_KW[i + 1]}": count
                        for i, count in sorted(uncovered_bins.items())}
    emit = logger.warning if fallback > conditioned or (uncovered is not None and uncovered > 0.5) else logger.info
    emit("[fleet_power] conditioned %d/%d eligible weak matches (%.1f%%), fallback %d (%.1f%%), "
         "source counts %s; compared %d/%d, mean uncovered target mass %s, mean candidate coverage %s; "
         "uncovered target bins in kW (affected vehicles) %s",
         conditioned, weak, 100 * conditioned / weak, fallback, 100 * fallback / weak,
         dict(counts), compared, weak, f"{uncovered:.1%}" if compared else "n/a",
         f"{candidate_coverage / compared:.1%}" if compared else "n/a", uncovered_ranges)


def _log_tier_rates_from_column(tier: list[str], unmapped: Counter, *, report=None) -> None:
    """Log per-vehicle tier rates computed from the attached tier column."""
    total = len(tier)
    counts = Counter(tier)
    if report is not None:
        report["tiers"] = dict(counts)
    if total == 0:
        logger.info("[hsn_tsn] no vehicles matched (empty fleet).")
        return
    exact = counts.get("exact", 0)
    model = counts.get("model", 0)
    brand = counts.get("brand", 0)
    segment = counts.get("segment", 0)
    glob = counts.get("global", 0)
    exact_model_rate = (exact + model) / total
    emit = logger.warning if exact_model_rate < 0.5 else logger.info
    emit(
        "[hsn_tsn] match tier rates over %d vehicles: exact %d (%.1f%%), "
        "model %d (%.1f%%), brand %d (%.1f%%), segment %d (%.1f%%), "
        "global %d (%.1f%%); exact+model %.1f%%",
        total, exact, 100.0 * exact / total, model, 100.0 * model / total,
        brand, 100.0 * brand / total, segment, 100.0 * segment / total,
        glob, 100.0 * glob / total,
        100.0 * exact_model_rate,
    )
    if unmapped:
        top = ", ".join(f"{b}={c}" for b, c in unmapped.most_common(10))
        logger.warning(
            "[hsn_tsn] %d unmapped fleet brand(s) used segment or global fallback "
            "(top: %s); add them to FLEET_BRAND_TO_HSN_TSN if a HSN/TSN "
            "counterpart exists.", len(unmapped), top,
        )
