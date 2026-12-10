# ADR-0221 · 2026-12-04 · The indicator catalogue is one YAML file, computed post-run from the archive

- **Status:** active (provisional where marked: the owner decisions listed under "Open points" are not taken)
- **Numbering:** drafted as 0220 on 2026-12-04; renumbered to 0221 on 2026-12-07 when merging `origin/main`, which had taken 0220 meanwhile (checked free across all remote branches).
- **Issue:** #728. **Feature record:** `indicator_catalogue`.
  **Method:** `docs/features/indicator-catalogue.md`.
- **Who decided what:** Felix asked for a state-of-the-art catalogue for UCFL tasks MOB-03 to MOB-07 with a running
  model link, computed offline after the simulation (2026-12-04). Every decision below was set by the implementing
  session (Claude), checked by an independent review (Fable model) and reported to the owner; each names how to
  reverse it.

## Context

- UCFL work package MOB owes a catalogue of urban-structure, travel-behaviour and climate-impact indicators
  (milestone MS2.1) and later the status-quo description from the model (MS2.3).
- The project's starting point was a literature table (WBCSD 2015, Kraus & Proff 2021, SuM4All 2017) without
  selection, units, spatial levels or model link.
- Research of 2026-12-04 (sources in the catalogue, VERIFIED or SECONDARY per item) found the binding EU
  Implementing Regulation (EU) 2026/1554 (11 urban mobility indicators, a transport model admissible for SU.1), the
  BMV/Difu 2025 set of 24 indicators, BISKO 2026 (territorial, well-to-wheel CO2e), and no published computation of a
  SUMI or SDG indicator set from a MATSim run.
- The run archive (`<output_path>/matsim_output`) already holds what most indicators need (trips, legs, persons with
  income, activities, facilities, network volumes, schedule, fleet).

## Decision

- **D1. One machine-readable source.** `braunschweig/indicators/catalogue.yml` holds every indicator (definition,
  unit, levels, sources, model status and method, assumptions, limitations), the MOB-06 hypotheses, the output
  gaps, the settings with their reasons and two crosswalks (starting table; EU UMI/SUMI/BMV). The Excel file for the
  partners is rendered from it (`python -m braunschweig.indicators.catalogue --xlsx`), never edited by hand.
- **D2. Read-only post-run stages, like ADR-0209.** `braunschweig.indicators.compute` reads the archive and the
  municipality polygons and RegioStaR types; `braunschweig.indicators.climate` reads `braunschweig.emissions.summary`.
  No upstream stage, no Java code and no simulation setting changes. Reverse: none needed; the stages are requested
  explicitly and are in no run list.
- **D3. Code and catalogue cannot drift.** The stages raise when an id marked `computed` (resp.
  `pending_emission_factors`) is not produced or an uncatalogued id is.
- **D4. Long table with numerator, denominator and sample count** per indicator x qualifier x zone x person group;
  cells below 30 sampled residents are flagged `low_sample`, not dropped (ASSUMPTION; key
  `indicators_min_persons_per_cell`).
- **D5. Zones:** study area = union of the municipalities (territorial; points in no polygon are `unassigned`,
  bounded by `indicators_max_unassigned_share`, default 1 %), district, municipality, RegioStaR-7 and the INSPIRE
  1 km grid (EPSG:3035 ids, joinable with Zensus 2022).
- **D6. Person groups:** equivalised household income quintiles (modified OECD scale) by value thresholds, so a
  household never splits; age band, sex, employment, car availability, ticket type.
- **D7. GHG hierarchy (provisional until the HBEFA licence):** headline = territorial well-to-wheel CO2e from HBEFA
  final energy x TREMOD/BISKO factors, public transport supply-based (CI02, `needs_external_data`); secondary =
  HBEFA tank-to-wheel CO2 (CI01; CO2_rep recommended). HBEFA CO2e is not used until its boundary is documented.
  The pollutant keys of the climate stage have no default.
- **D8. Two per-capita principles, never one bare "CO2 per resident":** CI03 = territorial emissions over residents
  (a BISKO comparison ratio); CI07 = the residents' own footprint (headline per capita, needs per-vehicle events).
- **D9. No annual values in the stages.** Annualisation is class-specific (cars vs trucks) and documented in the
  catalogue settings (BASt count-station ratios to be committed; Berlin 0.91 / 0.82 as transferred ASSUMPTION).
- **D10. SDG 11.2.1 distances, straight line, with a detour bracket** (radius / 1.3, ASSUMPTION); the indicator name
  says it is not the SDG network method.
- **D11. EU AC.1 by line and access node** (GTFS stop id; per-link schedule copies merged), both readings of "in
  peak hours" reported; peak windows 07-08 and 16-17 (ASSUMPTION; the Member State fixes them).
- **D12. MOB-06 hypotheses are a model-internal gradient check:** Spearman across municipalities, at least 20
  usable municipalities, no p-values, each hypothesis tagged `input_inherited`, `mechanistic` or `emergent`; never
  reported as confirmation of the literature.
- **D13 (added 2026-12-10, MS2.1 report). The MOB-06 matrix covers all three groups and its confounders.** Set by the
  session preparing the MS2.1 report (Claude), not yet seen by the owner. The task plan asks for hypotheses between
  urban structure, behaviour AND climate impact, with influence and disturbance variables; H01-H07 covered structure
  -> behaviour only and H07 had no source. Added: a source for H07 (Van Acker & Witlox 2010; Cullinane 2002);
  H08 job proximity -> car driver km (the D with the largest VMT elasticities); H09 density -> CO2 footprint
  (CI07) and H10 car driver km -> CI07, tagged with the new mechanism `definitional`; a `confounders` block
  (self-selection, income and car ownership, long-distance compensation, ecological correlation), each with its
  model treatment. The catalogue now refuses a hypothesis without a source, an unknown mechanism and a confounder
  that names an unknown hypothesis. Every new source is metadata-verified via Crossref; its finding comes from the
  abstract, as its `checked` field says. H09 and H10 are `indicator_missing` and the present wiring cannot
  evaluate them even once CI07 exists (issue 692): the gradient check runs only in the compute stage, on that
  stage's own table, and CI07 comes from the emission chain, which the compute stage must not depend on (D2).
  Evaluating them needs the check to run on a table that also holds the climate-stage rows; that step is not
  built and belongs to the CI07 work. Reverse: delete the entries; nothing else reads them.

## Rejected

- **Per-trip fares as the basis of the affordability indicator:** SUMI defines it on the monthly pass price, so a
  tariff value is needed, not a fare output.
- **UBA g CO2e/pkm for territorial public transport:** it embeds national occupancy, so emissions would rise with
  ridership at an unchanged timetable; kept only for person attribution (CI07).
- **Rank-based income quintiles (`rank(method="first")`):** file order would decide quintile membership of tied
  incomes and could split a household.
- **A scalar annualisation factor on total CO2:** cars and trucks need different factors.

## Open points (owner)

- The HBEFA 5.1 tables (licence obtained 2026-12, preparation in issue 688); which CO2 quantity (CO2_rep vs
  CO2_TOTAL); the WTW factor table to commit (TREMOD/BISKO). Read 2026-12-10: the BISKO method paper (catalogue
  source BISKO, 7th edition, balance year 2024) tabulates well-to-wheel factors itself: petrol 0.336 and diesel
  0.339 t CO2e/MWh for 2024 including the biofuel blend (Table 10, p. 26; gas vehicles are counted with petrol or
  diesel), federal grid mix 0.420 t CO2e/MWh (Table 6, p. 18). Committing them is still the owner's decision.
- Whether the catalogue's selection (47 entries, 34 computed now) is the MS2.1 selection or needs cutting.

