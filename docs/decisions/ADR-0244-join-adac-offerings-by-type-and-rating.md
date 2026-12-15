# ADR-0244 · 2026-12-13 · Join ADAC offerings by type and rating

## Status

Enabled in [issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316).

## Context

ADR-0243 still relied on assumed five-year assignment windows for most
matches. The [public ADAC catalogue](https://www.adac.de/rund-ums-fahrzeug/autokatalog/)
provides specifications per offered trim. A public bulk query by HSN and
TSN was not identified. A generation page lists variants by model, fuel
and advertised kW. Its links lead to the type keys and technical ratings.

## Decision

Use an explicit, offline preparation step for B28. Start with public links
for frequent keys from the preceding resident run and prior reviewed
examples. For a selected generation, prioritise the longest-listed trim
through the register year per fuel and advertised kW. Also accept explicit
detail URLs. This deterministic sample limits repeated requests for
equipment variants. Respect the public site rules and use sequential,
spaced requests. Do not use site search endpoints or private interfaces.
Keep only the facts needed for matching, their provenance and the source
links in the local cache. Synthesis hashes a fixed snapshot and makes no
network requests.

Read the displayed model start and end separately from the generation.
Match each listed HSN and TSN to the corrected catalogue and verify rated
kW, brand, family, drive and displacement where available. For conventional
engines the output is the engine rating. For electrified drives distinguish
the BEV rated power or combustion rating from the reported system maximum.
Count a listed calendar year once even if multiple trims cover it. Bound
the observations by key allocation and the fleet register year.

Keep the ADR-0242 and ADR-0243 manufacturer intervals. For keys with a
five-year proxy, extend the exposure only by additional observed years.
Preserve existing support because a partial trim sample cannot establish
a production end. For example, [an earlier Passat](https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/vw/passat/b8/241918/)
and [a later one](https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/vw/passat/b8-facelift/315037/)
both carry 0603/BQS. Gaps between listed years provide no new evidence.
The suffix `_adac` means a documented offering intersects the selected
age band. It cannot establish the exact production year of a synthetic car.

Use additional peak or system kW only for exact technology matches whose
age band intersects the offering. Suppress conflicting maxima, including
conflicts with reviewed references. A later model can expose ambiguity
even when it lies outside the fleet year. Retain prior exclusions where
a partial sample cannot resolve existing trim or software uncertainty.
For example, the [Spring 45](https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/dacia/spring/1generation-facelift/333894/)
and [Spring 65](https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/dacia/spring/1generation-facelift/333897/)
share 8212/AFG and 19 rated kW, with maxima of 33 and 48 kW. Never add
combustion and electric motor powers. Keep unchanged MiD class calibration
for petrol and diesel only.

## Consequences

The sample favours common models. Coverage and the set of observed peaks
are selective. A single observed maximum does not establish uniqueness
across unobserved variants. See the [paired resident replay](../runs/fleet-adac-residents-2026-12-13.yml).
Disable `fleet_adac_catalogue_enabled` to reproduce ADR-0243 without B28.
Use `--no-adac` for the pre-ADAC replay when supplying a baseline.
