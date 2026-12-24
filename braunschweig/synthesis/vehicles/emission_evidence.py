"""Link selected engines to reviewed KBA registration groups, without row weights."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from braunschweig.data.kba import fleet_tables, hsn_tsn
from braunschweig.data.kba.feasible_fuels import FUEL_STRING_TO_POWERTRAIN
from braunschweig.data.kba.vehicle_emissions import STAGES
from braunschweig.synthesis.vehicles.fleet_sampling_de import EURO_INTRODUCTION_YEAR
from braunschweig.synthesis.vehicles.variant_power import registration_window, supports

LOG = logging.getLogger(__name__)
# No evidence specific to these variants of Euro 6e in the 2024 register.
FUTURE = {"36EB", "36EC"}
POOLED = {"euro6c": "euro6ab", "euro6e": "euro6d"}
# Earliest documented code references in SV 1, pp. 52, 88–90 (VkBl. or
# KBA notice). These bound evidence at year resolution, not the date when
# a standard became mandatory for new registrations.
DOCUMENTED = {
    code: year for year, codes in (
        (1999, tuple(f"04{i}" for i in range(44, 71))),
        (2008, ("35A0", "35F0", "35J0", "36N0", "36Q0", "36T0")),
        (2012, ("36W0",)),
        (2014, ("36ZA",)),
        (2017, ("36ZD", "36ZG", "36ZJ", "36AA", "36AD", "36AG", "36BA")),
        (2018, ("36AJ", "36AM", "36AP", "36BG", "36CG", "36DG")),
        (2023, ("36EA",)),
    ) for code in codes
}


def labels(cars):
    """The actual model category, retaining a drawn substage where applicable."""
    if "euro6_substage" not in cars:
        return cars.euro_class
    return cars.euro6_substage.where(
        cars.euro6_substage.ne(fleet_tables.EURO6_SUBSTAGE_NOT_APPLICABLE), cars.euro_class)


@dataclass(frozen=True)
class Match:
    fuel: str
    source: str
    reason: str
    codes: tuple[str, ...] = ()
    stages: tuple[str, ...] = ()
    groups: tuple[str, ...] = ()
    period: str = ""
    move_groups: tuple[str, ...] = ()

    def code_for(self, label):
        # A simulated label does not disambiguate several legal versions.
        return self.codes[0] if len(self.codes) == 1 and supports(self.groups, label) else ""

    def status(self, label):
        if self.reason:
            return self.reason
        if not supports(self.groups, label):
            return "conflict"
        if len(self.codes) == 1:
            return "unique_code"
        return "single_group" if len(self.groups) == 1 else "multiple_groups"


def _proxy(drive, fuel, detail):
    """Disclose existing approximations in the 5.1 crosswalk; never rescale factors."""
    if drive == "hybrid":
        return "diesel_hybrid_as_petrol_euro6" if detail == "Diesel/Elektro" else "hybrid_as_petrol_euro6"
    if drive == "phev":
        return "diesel_phev_as_petrol_phev" if detail == "Diesel/Elektro Plug-in" else "pooled_petrol_phev"
    if drive == "other":
        return "unknown_drive_as_petrol"
    if drive == "gas":
        # "0001": converted to liquefied gas, with the type code of a petrol car.
        return {"0001": "bifuel_lpg_as_bifuel_cng", "0005": "lpg_as_bifuel_cng", "0006": "bifuel_lpg_as_bifuel_cng",
                "0009": "natural_gas_as_bifuel_cng", "0007": ""}.get(fuel, "gas_as_bifuel_cng")
    return ""


class Evidence:
    """Cache only the type keys and age bands used during this household draw."""

    def __init__(self, emissions, targets, *, substages):
        self.emissions = emissions
        self.targets = targets
        self.substages = substages
        self._matches = {}

    def groups(self, key, band):
        return self.match(key, band).groups

    def match(self, key, band):
        if (key, band) not in self._matches:
            self._matches[key, band] = self._resolve(key, band)
        return self._matches[key, band]

    def _resolve(self, key, band):
        official = self.emissions.get(key)
        sv42 = self.targets.fuel_codes.get(key)
        if not official:
            return Match(sv42 or "", "sv42" if sv42 else "catalogue", "no_code")
        if len(official) != 1 or (sv42 and sv42 not in official):
            raise ValueError(f"Quarantined KBA fuel key selected: {key}")
        fuel, codes = next(iter(official.items()))
        source = "sv42+sv221" if sv42 else "sv221"
        if not band:
            return Match(fuel, source, "weak")
        if fuel in ("0004", "0015"):
            return Match(fuel, source, "not_applicable")
        if not codes:
            return Match(fuel, source, "no_code")
        period = self.targets.periods.get(key)
        if period is None:
            return Match(fuel, source, "undated")
        lower, upper = registration_window(band)
        # Match the stock prior: only actual additional ADAC offering years
        # extend assignment proxies. Never bridge a gap between listings.
        years = set(range(max(lower, period.start), min(upper, period.end) + 1))
        origin = period.source
        if period.source == "assignment":
            extra = {y for y in self.targets.adac_years.get(key, ()) if period.end < y and lower <= y <= upper}
            if extra:
                origin = "assignment+adac" if years else "adac"
                years.update(extra)
        if not years:
            return Match(fuel, source, "undated")
        candidates = set(codes) - FUTURE
        if not candidates:
            return Match(fuel, source, "future_only", period=origin)
        if not candidates.issubset(STAGES) or not candidates.issubset(DOCUMENTED):
            return Match(fuel, source, "incomplete_map", period=origin)
        # Registration dates are bands. A partial final year remains possible.
        valid = []
        move_stages = set()
        for code in sorted(candidates):
            stage, cutoff = STAGES[code]
            last_year = max((year for year in years
                             if DOCUMENTED[code] <= year and (cutoff is None or year <= cutoff)),
                            default=None)
            if last_year is None:
                continue
            valid.append(code)
            # The same offering year must also meet the model's floor with its one-year allowance.
            headline = "euro6" if stage.startswith("euro6") else stage
            if last_year >= EURO_INTRODUCTION_YEAR[headline] - 1:
                move_stages.add(stage)
        if not valid:
            reason = "future_only" if all(max(years) < DOCUMENTED[c] for c in candidates) else "expired"
            return Match(fuel, source, reason, period=origin)
        stages = tuple(sorted({STAGES[c][0] for c in valid}))
        detail = self.substages and fuel not in ("0008", "0010", "0025", "0026")
        by_stage = {stage: POOLED.get(stage, stage) if detail or not stage.startswith("euro6") else "euro6"
                    for stage in stages}
        groups = tuple(sorted(set(by_stage.values())))
        move_groups = tuple(sorted({by_stage[stage] for stage in move_stages}))
        return Match(fuel, source, "", tuple(valid), stages, groups, origin, move_groups)

    def for_cars(self, cars):
        fields = ["hsn", "tsn", "engine_power_kw", "age_band", "hsn_tsn_match_tier", "powertrain", "fuel_detail"]
        fuels = {**FUEL_STRING_TO_POWERTRAIN, "Autogas": "gas", "Erdgas": "gas"}
        drives = {code: fuels[name] for code, name in hsn_tsn.OFFICIAL_FUELS.items()}
        matches = []
        unknown = Match("", "unresolved", "unknown_drive")
        for hsn, tsn, kw, band, tier, drive, detail in cars[fields].itertuples(index=False, name=None):
            if drive == "other":
                matches.append(unknown)
                continue
            match = self.match((hsn, tsn, kw), band if tier == "exact" else None)
            converted = drive == "gas" and match.fuel == "0001" and detail == "Benzin/Autogas"
            if match.fuel and drives[match.fuel] != drive and not converted:
                raise ValueError(f"Incompatible KBA fuel for {hsn}/{tsn} at {kw} kW: {drive}")
            matches.append(match)
        return matches

    def audit(self, cars, matches, before, original_fuels):
        """Keep variant evidence in the household inventory, outside the XML schema."""
        final = labels(cars)
        cars["euro_before_kba"] = before
        cars["catalogue_fuel"] = [original_fuels.get(key, "") for key in
                                  zip(cars.hsn, cars.tsn, cars.engine_power_kw)]
        cars["kba_fuel_source"] = [m.source for m in matches]
        cars["kba_fuel_code"] = [m.fuel for m in matches]
        cars["kba_period_source"] = [m.period for m in matches]
        cars["kba_emission_stages"] = ["|".join(m.stages) for m in matches]
        cars["kba_emission_groups"] = ["|".join(m.groups) for m in matches]
        cars["kba_emission_code"] = [m.code_for(label) for m, label in zip(matches, final)]
        cars["kba_emission_status"] = [m.status(label) for m, label in zip(matches, final)]
        cars["hbefa_proxy"] = [_proxy(drive, m.fuel, fuel)
                               for drive, m, fuel in zip(cars.powertrain, matches, cars.fuel_detail)]
        LOG.info("[fleet_emissions] changed=%d status=%s proxies=%s",
                 before.ne(final).sum(), cars.kba_emission_status.value_counts().to_dict(),
                 cars.hbefa_proxy.value_counts().to_dict())
