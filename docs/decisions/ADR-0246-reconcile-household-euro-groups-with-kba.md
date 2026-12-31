# ADR-0246 · 2026-12-13 · Match resident engines and Euro groups to KBA evidence

## Status

Enabled on the strict, age-aware resident path for [issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316).

Pointer 2026-12-26: with `fleet_euro_by_registration_year_enabled` on (production) petrol and diesel types
without an emission code take part with the Euro classes of their registration years ([ADR-0299](ADR-0299-euro-class-by-registration-year.md)).

## Context

The engine draw in ADR-0245 already uses final age, offering dates and stock.
The regional Euro draw controls fleet composition but can assign a passenger
car a concept inconsistent with its synthetic engine. Even HSN, TSN, kW and
fuel together can identify several legal versions. The target here is fewer
technical conflicts at unchanged fleet margins. A catalogue match cannot
identify a registration, a battery operating mode or a measured emission.

## Decision

1. Build [B29](../registry/data/fleet_emissions.yml) offline from KBA SV 2.2.1
   and SV 1. Retain distinct codes and fuels. Discard laboratory measurements.
   Match the catalogue rating, never PS, BEV peak power or plug-in system power.
   Compare fuels **after** matching HSN, TSN and kW. An unambiguous SV 4.2
   or SV 2.2.1 fuel overrides the text. Remove disputed keys before constructing
   any pool. Use the same corrected rows for B28 joins, model matching and
   engine choice. B28 stores page facts and is checked afresh against these
   rows by code, rating, drive, family, make and available displacement.
2. Keep the existing power fit and paired regional decision. In a family with
   several compatible hybrid, plug-in or gas fuels, let dated stock determine
   their weights. If an exact conventional engine conflicts with the initial
   label, prefer a supported variant of identical family, fuel and rated kW
   using the stock prior conditional on this rating. Move all engine fields
   together before attaching peak attributes. Preserve unresolved choices.
3. Intersect the actual B26/B28 year support with the age band in 2024.
   Use the years of the code references in SV 1 (pp. 52 and 88–90) as
   conservative lower bounds on available evidence and the ordinary
   registration cutoffs as inclusive upper years. An offering or reference
   year cannot establish the date of registration. Exclude 36EB and 36EC
   without specific 2024 evidence. For the distinctions see
   [Regulation (EU) 2017/1151, Annex I, Appendix 6](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:02017R1151-20200125)
   and [Regulation (EU) 2023/443, Annex II](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:32023R0443).
   Keep weak, undated, future-only, expired, unknown-drive and incompletely
   mapped records on their initial Euro assignments. Ordinary M1 mappings
   deliberately omit exceptional and heavier classes without reviewed support.
4. Exchange existing Euro packets within district, segment, powertrain,
   household economic status and final age band. Only Euro 6 substages may
   subsequently move across bands of that same stock. Use grouped transport
   with integer margins, minimise conflicts before moves and preserve the
   original assignment on a new conflict or no improvement. Break ties by
   seed and vehicle ID. Hybrids and plug-ins retain headline resolution.
   Rebuild the MATSim types from the final labels, retaining the configured
   size map. Append routing defaults afterwards.

## Consequences

The vehicle inventory records the initial effective Euro label, original fuel
text, official evidence and date source (including mixed assignment and ADAC
years), candidate stages and pooled groups,
and the final status. A raw code is shown only when the supported set is a
singleton consistent with the final label. Where a substage is unavailable,
check support only at headline resolution. A simulation draw cannot prove
a code. The columns remain outside the XML attribute list. Post-run analysis
resolves the assigned vehicle ID to the existing type and translates its
technology with `braunschweig.emissions.vehicle_types`.

Retain the HBEFA 5.1 crosswalk. Euro 6c shares the 6ab concept and Euro 6e
shares 6d. Keep the existing DPF and software-update mixtures. The inventory
identifies the CNG proxy for LPG, petrol Euro 6 proxy for ordinary hybrids,
pooled petrol plug-in factor including diesel plug-ins, and the petrol proxy
for other drives. Apply no extra electric share. Introducing another factor
requires verified warm and cold coverage in `braunschweig.emissions.inputs`.
No change to the preflight, missing-factor thresholds, traffic, Java or old
archives is implied by these assignments.

Setting `fleet_kba_emissions_enabled: false` restores the ADR-0245 draw and
schema, with no B29 file required. The same applies outside the strict
age-aware model path and with `fleet_consistency_v2: false`, whose legacy
electric labels are incompatible with the v2 packets. See the [resident replay](../runs/fleet-kba-emissions-residents-2026-12-13.yml)
for coverage and remaining conflicts.
