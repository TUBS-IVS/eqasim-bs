# ADR-0292 · 2026-12-23 · Nobody travels to a workplace beyond 200 km on the simulated day

- **Status:** accepted, on in production since the owner's decision of 2026-12-26. Measured on a full population, share of the absent calibrated, unvalidated.
- **Related:** [ADR-0104](ADR-0104-register-vs-reporting-day-universe-of-out-commuters.md) (register against the simulated day), [ADR-0255](ADR-0255-shift-protection-and-home-office-by-distance.md) (home-office quota), [ADR-0256](ADR-0256-external-worker-reporting-days.md) (in-commuters), [ADR-0270](ADR-0270-adopt-419-test-state-f-and-the-employment-absence-cells-in-production.md) (absence cells), [ADR-0272](ADR-0272-split-own-workplace-targets-by-diary-weekday-in-production.md) (own-work factors), [ADR-0287](ADR-0287-pooled-commuter-flows-are-shared-out.md) (more far workplaces). Feature record: `commute_day_far_no_travel`. Programme: #357.

## Context

The BA register says where an employee is registered, not how often they go there. The day state of ADR-0104 decides who travels, with two gaps beyond the threshold:

- A person is only re-drawn if the donor of their diary works nearer than they do. If the donor also works far away, the person travels every time.
- Only persons with a work trip in their diary get a workplace, so the register's far share is applied to people who travel on that day.

In a full population of December 2026 the share of commuters who travel 100 km or more is several times the 1 % that the regional MiD prints (table W12, work trips, whole numbers).

## Decision

1. With `commute_day_far_no_travel_enabled`, **nobody whose assigned workplace lies beyond `commute_day_far_threshold_km` (200 km, routed) travels there on the reporting day.** They stay in the population with household, car and job.
2. **30 % of them are absent, the others are at home** (`commute_day_far_no_travel_absent_share` 0.30, calibrated, see below). Those at home get a MiD home-office day without any work leg, because the model sends every work leg, a business trip included, to the assigned workplace.
3. **Never absent:** persons with escort duty, and one adult per household if a child under 14 would otherwise be at home without a present adult (18 or older). The 30 % are not refilled for them.
4. Far persons take no part in the home-office quota of ADR-0255.

## Result of the replay

On a full population of December 2026 nobody travels beyond 200 km any more, the share of commuters from 100 km comes close to the printed MiD value, and no child is left alone because of a far commuter. All figures, the arms and the limits are in the [run manifest](../runs/far-commuter-day-rule-2026-12-23.yml). The replay used an absent share of 0.397.

## Result of the full runs

Two full populations of the state of 2026-12-24, one with 0.397 and one with 0.30, are in the [run manifest](../runs/far-commuter-factors-100pct-2026-12-26.yml). ADR-0287 had raised the number of persons with a workplace beyond 200 km by 42 % against the replayed population. With 0.397 clearly more than 1 % of the employed were absent for the distance, so the condition below applied and the share was lowered.

## Why 200 km, why 30 %

- **200 km.** MiD top-codes the usual distance there. The French statistical office leaves out workers beyond 200 km in its commuting statistics because such trips are rarely daily and most of these people return to their main home only at weekends ([Insee Première 1605](https://www.insee.fr/fr/statistiques/2019022)). Insee gives no rate.
- **Starting value 40 %.** MiD 2023, usual distance of 100 km and more (`mid2023_workday_location_by_commute_distance.csv`, row `100_200`, which holds the top code): at the workplace 31.6 % and elsewhere 8.1 % count as away; home office 33.1 % and not working 27.2 % count as at home.
- **Check value: about 1 % of the employed are absent for this reason.** Persons with a second home near work: 1.02 % of the employed in the Microcensus 2008, West Germany 0.6 % (Rüger and Sulak 2017, doi 10.1007/s13147-017-0496-x); 0.7 % and 0.6 % in two surveys of 2007 to 2009 with few cases (Rüger et al. 2011, <https://d-nb.info/1019272414/34>). These figures cover all distances. If a population lies clearly above, the share has to be lowered.
- **30 %.** The share at which 1.02 % of the employed are absent for the distance in the full run, rounded: persons with escort duty and adults kept at home for a child are never absent, so the share applies to the others. It is calibrated to a figure of 2008. The MiD row states more; a possible reason, not tested, is that it also holds one-day trips from 100 to 200 km.

## Assumptions

- The Microcensus share of second homes, which covers all distances and does not ask about a single day, stands for the absences beyond 200 km on the simulated day.
- The MiD row of 100 km and more (starting value only) also holds beyond 200 km. Only 202 persons in it report the top code.
- Who works there that day stays there overnight.
- A home-office day also stands for a day off.
- The figures of 2007 to 2009 still hold. No newer ones were found.

## Rejected

1. **Two thirds absent, one third at home.** It counts people who did not work that day as away. In a first-order test (own evaluation, not archived) they and the wholly absent households exceeded the SrV absences of full-time workers.
2. **An own MiD row for 200 km and more, or a probability that falls with distance.** In an own evaluation of the MiD microdata (not archived) the persons at the top code are not at the workplace less often than those from 100 to 200 km. A continuous distance would also break the far set, because the shift exchange keeps only the side of the threshold.
3. **Fitting the group from 100 km to the regional 1 %.** One more fitted parameter for about the same result.
4. **The in-commuter share of ADR-0256 for residents.** Leaves some residents travelling daily beyond 200 km.

## Consequences

- **The band of 100 to 200 km changes too: about 15 % more of these persons travel.** The quota used to pool both groups. Without the far persons, fewer people of this band are drawn to home, so more of them travel.
- Far absences take slots from the general absence (ADR-0270). More far workplaces (ADR-0287) take more; the absence stage reports cells above their SrV rate.
- **The factors of ADR-0272 were measured again** with the rule on and both weekday splits off (run `far-commuter-factors-100pct-2026-12-26`). They rise, because far persons at home no longer visit their workplace.
- **The share depends on the number of far workplaces.** After a change to the commuter flows, check the absent share of the employed in `state_stage_report.json` and measure the factors again.
- In-commuters keep ADR-0256. Beyond 200 km the two directions differ.
- The home-office days come from few MiD donors, because MiD has no class beyond 200 km and the donors from 100 km stand in.
- Workers without a measurable distance are outside the rule. They are counted, and above `commute_day_far_no_travel_max_unknown_distance_share` the stage raises.

## Not solved

- People registered at a distant head office who work nearby. The register does not mark them.
- Too many commuters between 50 and 100 km (#359).
