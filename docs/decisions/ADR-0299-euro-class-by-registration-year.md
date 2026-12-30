# ADR-0299 · 2026-12-26 · The Euro class of a car follows the years in which it could be registered

- **Status:** accepted (2026-12-26). No validation result is stated (see Limits).
- **Amends:** [ADR-0020](ADR-0020-fleet-internal-consistency-v2-income-coupled-vehicle-age.md) (its rule which Euro classes an age can have), [ADR-0082](ADR-0082-fleet-realism-round-2-review-fixes-and-three-data-enhancements.md) (item 7: the part of Euro 6 is no longer drawn without the age), [ADR-0246](ADR-0246-reconcile-household-euro-groups-with-kba.md) (types without an emission code) and [ADR-0247](ADR-0247-exchange-dated-euro-labels-across-age-bands.md) (the introduction year as a floor). In these points all four describe the setting `fleet_euro_by_registration_year_enabled: false` and keep their text.
- **Related:** [ADR-0300](ADR-0300-cars-near-the-registered-proportions.md) (the other half of the same repair). Issue [#869](https://github.com/TUBS-IVS/eqasim-bs/issues/869). State: feature record `fleet_euro_by_registration_year`, run manifest [fleet-registered-proportions-residents-2026-12-26](../runs/fleet-registered-proportions-residents-2026-12-26.yml). Code: `braunschweig.synthesis.vehicles.euro_phase_in`, `braunschweig.synthesis.vehicles.fleet_sampling_de.EuroByRegistrationYear`, `braunschweig.synthesis.vehicles.emission_evidence.Evidence`.

## Context

The KBA publishes the cars of a drive type per age band and the cars of a district per Euro class, but never both together. The fleet needs both for every car. So far a yes-or-no rule joined them: a class was possible in an age band if it had been introduced by the oldest year of the band. Then the two counts were fitted to the possible pairs. This had four consequences:

- **New classes came too late.** A band covers five years. Cars of 2010 to 2014 could not have Euro 6, although it was sold from 2012 on.
- **Old classes never ended.** Nothing kept a Euro 3 car out of the years after 2006, in which no new car could have Euro 3 any more. The engine step then looked for an engine that fits, and gave many cars one of the few vehicle types that do.
- **The ages were wrong.** With the pairs ruled out, the two counts of the KBA cannot both be met. The fit kept the Euro classes and gave up the ages.
- **The parts of Euro 6 did not know the age.** A car of 2015 could have Euro 6d, which began in 2018.

Many cars of 15 years and more have a vehicle type without a published emission code. They kept the class they had drawn, whatever their years, and could not trade it for a fitting one.

## Decision

With `fleet_euro_by_registration_year_enabled` (default, production):

1. **Every class has its years.** `PHASE_IN` holds two years per class: the first with cars of the class and the first without cars of the class before. They come from the directives [91/441/EEC](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:31991L0441), [94/12/EC](https://eur-lex.europa.eu/legal-content/EN/TXT/HTML/?uri=CELEX:31994L0012) and 98/69/EC and from the KBA list SV 1, which names the emission codes and their last registration dates. In between, the share of the new class grows by the same amount every year.
2. **The two counts of the KBA are fitted to these years.** For every district and drive type the fit starts from the mix of the classes in the five years of each age band. A car outside the years of its class is ten times rarer with every year of distance, but not impossible. So both counts are met everywhere.
3. **The three parts of Euro 6 are classes of their own in this fit.** They follow the age like the others.
4. **A petrol or diesel type without a published emission code has the classes of its registration years.** Its cars take part in the exchange of Euro classes between cars (ADR-0246 to ADR-0249).
5. **The exchange asks for the years of the emission code only.** The second floor, the introduction year of the model minus one, is gone. It kept cars of 2012 from their Euro 6 although the code of their type is that old.
6. **Household cars and in-commuters** use the same tables. In-commuters have no engine step, so points 4 and 5 do not concern them.

## Assumptions

None of these is validated. The run manifest holds the two checks.

- **ASSUMPTION: a new class grows evenly** between its two years. The table [euro_phase_in_check.csv](../runs/artifacts/fleet-registered-proportions-residents-2026-12-26/euro_phase_in_check.csv) compares this with the emission codes of the registered petrol and diesel types. Many types have several codes, so the codes give a lowest and a highest share per year. The assumption lies between them, apart from fractions of a percent and from the later parts of Euro 6 in 2019 and 2020. The even growth stays there, too: until August 2019 the law still allowed new cars of the first part.
- **ASSUMPTION: ten times rarer per year outside the years of a class** (`RARER_PER_YEAR`). Such cars exist, for example with a retrofitted catalyst or registered late.
- **ASSUMPTION: cars of 30 years and more** have the mix of the five newest years of their band.

## Rejected

1. **Only the years of the law.** The two counts of the KBA then contradict each other in many districts. The table [euro_outside_registration_years.csv](../runs/artifacts/fleet-registered-proportions-residents-2026-12-26/euro_outside_registration_years.csv) shows in how many, and how many cars have to lie outside.
2. **A softer yes-or-no rule,** for example by the newest year of a band. It lets the new classes in, but the old ones still never end, and a class that began in the last year of a band counts as much as one that filled it.
3. **The classes of every year from the emission codes of the types.** The codes of petrol and diesel types begin in 2005, and most types have several of them.
4. **Classes by years for all drive types without a code.** There are few such cars with gas, hybrid or battery-electric drive, and the exchange of Euro classes only moves petrol and diesel cars.

## Limits

- **The two counts are not of the same cars.** The ages are those of all cars of Germany, the classes those of a district. A district with more old cars than Germany shows this as cars outside the years of their class.
- **Cars without a class and cars from before Euro 1** are one group in the KBA tables (`other`). The model takes all of them for old cars.
- **Some vintage cars have a Euro class that their type cannot have.** The KBA counts more petrol cars of 30 years and more than petrol cars without a class. So at least 29 % of them have one, and the KBA does not say which. The model gives Euro 1 and 2 to cars of this age at random, and the exchange does not repair all of them. The run manifest counts them.
- **A type without a code** can have every class of its years. Its class is a draw, not a finding: `kba_emission_status` stays `no_code`.
- **No emissions of real cars were compared.** The exchange makes engine, age and class possible together, not true.

## Consequences

- The next fleet run changes the age, the Euro class and the emission type of many household cars and in-commuters. The number of cars per district, drive type and Euro class follows the same KBA counts as before.
- With the switch off the fleet is the one before this decision.
- The column `kba_period_source` now names the source of the years for types without a code, too.
