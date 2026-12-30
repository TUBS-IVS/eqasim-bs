# ADR-0295 · 2026-12-24 · The engine step knows the vehicle types of every model series

- **Status:** accepted (2026-12-24). No validation result is stated (see Limits).
- **Extends:** [ADR-0291](ADR-0291-drive-type-before-model-series.md). There the registrations alone decide which drive types a model series has, so the engine step needs vehicle types for each of them.
- **Amends:** [ADR-0081](ADR-0081-fleet-data-regionalization-ceiling-and-multi-vintage-provenance.md) (point A4: the type code of a car can now be missing), [ADR-0242](ADR-0242-weight-engine-variants-by-age-and-stock.md) and [ADR-0243](ADR-0243-match-household-models-to-final-ages.md) (more types have registered cars and a period). In these points all three describe the setting `fleet_powertrain_first_enabled: false` and keep their text.
- **Related:** Issue [#869](https://github.com/TUBS-IVS/eqasim-bs/issues/869). State: feature record `fleet_powertrain_first`, data records `kba_vehicle_types`, `type_catalogue_supplement`, `kba_model_gas_hydrogen` and `fleet_type_codes`, run manifest [fleet-powertrain-first-residents-2026-12-23](../runs/fleet-powertrain-first-residents-2026-12-23.yml). Code: `braunschweig.data.kba.catalogue_additions`, `braunschweig.data.kba.vehicle_type_codes`, `braunschweig.data.kba.hsn_tsn.HsnTsnLookup`.

## Context

The engine step gives every household car a vehicle type, that is a type code with rated power, displacement and fuel. It draws the type among those of the model series and drive type of the car, by registered cars and by age (ADR-0242). The types come from a catalogue scraped from the web (`hsn_tsn_lookup.csv`), which follows the type classes of the insurers. It does not fit the model series of the KBA:

- **Other names.** The petrol Ford Ecosport stands there as "Eco Sport", the electric Mercedes GLA as "EQA" and the VW Transporter as "T5".
- **Missing types.** It has no motorhomes, few vans, few sports cars and nothing younger than the scrape.
- **Collective entries.** The KBA moves a series with few cars into the entry "Sonstige" of its segment. The catalogue does not say which models are behind it.
- **Gas cars.** It lists cars built for gas. About half of the gas cars in Germany left the factory as petrol cars and keep the type code of a petrol car.

A car without a type got the engine of another series of its marque, of its segment or of any car. The run manifest holds the sizes.

## Decision

With `fleet_powertrain_first_enabled` and strict engine matching on (production):

1. **Names.** `SERIES_NAMES` lists the names of the types of every series that the catalogue files under another name, assigned by hand. A type belongs to the series with the longest name for it: the Focus C-Max is a Ford C-Max and no longer a Ford Focus. Series with the same name share the type. Types with a wrong name are listed by their type code, for example Peugeot 308 types that stand as 309 or 510. A model that the KBA counts in no series lends its engines to no series: those of the Citroen Xsara Picasso do not go to the Citroen Xsara.
2. **Types from the lists of the KBA.** The KBA publishes the registered cars of every type (FZ 6.1) and, for many types, the rating, the fuel and the emission codes (SV 2.2.1). Every type that has both and that the catalogue lacks joins its series (`kba_vehicle_types.csv`). A motorhome has the type code of its converter, so the maker number and the trade name have to show the van it is built on.
3. **Types looked up by hand.** `type_catalogue_supplement.csv` holds types with one public page per row. Some have no public type code, such as those of the Lamborghini Urus.
4. **Collective entries** get the types of the models behind them. These are series of earlier KBA tables that have disappeared since, and models that never had a series of their own. The entry of the cars without a segment gets all types that belong nowhere else ([ADR-0300](ADR-0300-cars-near-the-registered-proportions.md)).
5. **Registered cars and years.** All these types are weighted by registered cars and age like the others. The type data of ADR-0242 gives the year only for types that the catalogue has with the rating of the KBA. The others are as old as their type code. A third list of the KBA, SV 4.2 of 15 August 2025, names the date of every code. A type with registered cars that this list lacks is younger, so its year is 2025.
6. **Gas cars** draw among the types built for gas and the petrol types of their series. The petrol types count with the share of converted cars at their age: the gas cars of an age band (FZ 27.7) that no type built for gas explains. In every age band at least a trace of them remains, because the gas cars of a series that was never built for gas are converted ones at any age. A type that only the catalogue calls a gas type is a petrol type, and so is one with a rotary engine.
7. **Motorhomes.** The lists give a type with a rating for less than half of the motorhomes. The types of a motorhome entry are therefore weighted so that they stand for as many cars as the entry has motorhomes with their drive type. The types of its own motorhomes count in full. The rest goes to similar types: in a series to all its types, vans included; in the collective entry of a marque to those of the marque's other motorhomes; in the entry without a marque to those of all motorhomes.
8. **Displacement.** The two lists of point 2 do not give it. It comes from SV 4.2, too, which lacks the types that are younger. For these, `type_displacement_supplement.csv` holds the displacement that a public page names, as in point 3. A few types of motorhomes are in neither. They get the displacement of the most similar type. That is the type of their series with the same combustion fuel that is nearest in year and rating; a rating 10 % higher counts like three years. If the series has no such type, the displacement stays empty. At present every type has one.
9. **A missing table raises.** With the switch off, none of this is read and the cars are the same as before.

In-commuter cars have no engine step, so this decision concerns household cars only.

## Assumptions

None of these is validated.

- **ASSUMPTION: a type with registered cars that SV 4.2 lacks is younger than this list.** The list does lack some older codes, mostly of vans and motorhomes. But the KBA publishes no rating for them, so the model does not use them. A test checks this with the rated types of the catalogue.
- **ASSUMPTION: a type is registered over five years** from the year of its code on, as in ADR-0242.
- **ASSUMPTION: the displacement of a type that neither SV 4.2 nor a public page gives** is that of the most similar type (point 8). The table [type_displacement_check.csv](../runs/artifacts/fleet-powertrain-first-residents-2026-12-23/type_displacement_check.csv) tests the rule on the types of a year as if the list ended the year before, and on the types with a public page.
- **ASSUMPTION: conversions.** In an age band, every series has the same share of converted cars among its petrol cars.
- **ASSUMPTION: motorhomes without a published type** have the engines of similar vehicles, as in point 7.
- **ASSUMPTION: a model that never had a series** is in the collective entry of the segment whose drive types it fits.

## Rejected

1. **Adding the types of the KBA lists to the pools of marque and segment** as well, for the few cars that still have no type of their entry. Their names do not always show the marque.
2. **Only their own types for motorhomes.** The published ones are those of some converters. They would stand for all others, whatever these are built on.
3. **Only types built for gas for gas cars.** Series whose gas cars were all converted, such as the BMW 3 Series, would have none and take the engine of another series.
4. **A placeholder or the code of a similar model for types without a type code.** Either would state an identity that the type does not have.
5. **The displacement of the most similar type for every type that SV 4.2 lacks.** New models often have new engines, so the rule fails for many of the types with a public page (same table).
6. **The year of a type from the codes around it.** The KBA assigns the codes of a maker in alphabetical order, so this is right for most types. But it fills gaps later: the code of a hybrid Mazda CX-5 of 2025 stands between one of 2011 and one of 2020. SV 4.2 names the date itself.

## Limits

- **More than half of the motorhomes rest on point 7.** No source at hand gives the power of motorhomes, and MiD has no class for them.
- **Types that the catalogue lacks stay out if their rating is not published:** vans approved as trucks, cars imported from the United States and old types. The other types of the series stand for them. The table [type_catalogue_coverage.csv](../runs/artifacts/fleet-powertrain-first-residents-2026-12-23/type_catalogue_coverage.csv) compares the registered cars of every series concerned with the cars behind the types found.
- **Names, makers and collective entries are assigned by hand.** The same table is the check. Where the types found have more cars than registered, several series share them (Renault Clio and Captur, Ford Galaxy and S-Max).
- **The displacement of a few motorhomes is an estimate** until a newer edition of SV 4.2 has their types. No later step of the model needs the displacement.
- **Types without a type code** have no registered cars and no year. They are equally likely, and their cars carry no code either. SV 4.2 has none for them.
- **A new scrape can bring new names.** The log warns about a listed name without a type, not about a type under an unknown name.
- **The lists are of one date.** The types are those registered on 1 January 2026. A newer list needs a new run of the builders.

## Consequences

- Nearly every household car gets an engine of its own model series. Type code, power, displacement and fuel change for many cars, and with them the emission class and the technology that follow from the type. The number of cars per drive type, segment and district does not change.
- The match tier `exact` (`hsn_tsn_match_tier`) means that the type belongs to the KBA entry of the car. For a motorhome or a car of a collective entry it can be the type of a similar model.
- The output names the source of the displacement of every car in the column `displacement_source` (values: `CatalogueAdditions.label_displacements`). `catalogue_fuel`, the fuel label of the scraped catalogue, is the official fuel for the types that the catalogue lacks.
- The log shows the work of each point under `[catalogue_additions]`: types added, ratings, years, displacements, conversion shares, names without a type and the source of the types of motorhomes. `household_report.json` holds the same counts under `type_catalogue`. `[hsn_tsn] match tier rates` counts the cars with an engine of another series.
