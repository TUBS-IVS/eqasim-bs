# ADR-0227 · 2026-12-10 · Adults travel to adult learning venues, weighted by teaching places

- **Status:** implemented on branch `feature/i746-adult-education`; evidence: pending run manifest (Task 7 of the plan), to be named `adult-education-venues-<date>`.
- **Amends:** [ADR-0157](ADR-0157-adults-choose-their-education-location-among-all-education-facilities-by-distance.md) Decision 1 (the candidates and their weights of the adult draw). Slope, radius and the nearest-facility fallback of ADR-0157 are unchanged.
- **Issue:** #746. **Data record:** [`adult_education_venues`](../registry/data/adult_education_venues.yml) (provenance, columns, audiences, the meaning of the three weight columns).
- **Owner decisions:** commit the reduced venue table (10 December 2026); time of day stays out of scope (9 December 2026).

## Context

ADR-0157 sends every adult education trip to one of the NDS schools or university buildings, all with the same weight. Adult courses mostly take place elsewhere (adult-education centres, professional academies, language and training sites), and the venue review found no evidence of adult teaching at most primary schools. The committed venue table lists such venues with a weight per venue; how it was built is in the data record, not repeated here.

## Decision

1. New synpp stage `braunschweig.data.schools.adult_learning_venues` loads the committed table and returns the venues of the configured audiences (`education_adult_venue_audiences`, default general and professional) as facilities in EPSG:25832. `capacity` is the configured weight column (`education_adult_venue_weight`, default `choice_weight`; `weight_low` and `weight_high` are the sensitivity bounds). `commune_id` is the municipality polygon that contains the point; a venue in no polygon stops the run with its site ids. The stage logs the kept and dropped venues and places.
2. With `education_adult_venues_enabled` (default ON) the adult draw of `braunschweig.synthesis.locations.education_gravity` chooses among these venues only, with probability proportional to `capacity x exp(slope x distance)`, the same `education_adult_slope` and `education_adult_max_radius_km` as before. Beyond the radius of every venue the nearest venue is taken and counted as fallback by `assign_by_decay` (the existing `[education:adult_education]` rate line). The adult draw still takes one uniform number per person, so no other level moves in the random stream (`bbs_adult`, drawn after the adults, included).
3. A venue at a school address is its own facility `adult_<site>`; the school id keeps only its pupils. The ids are new values of `location_id` for the regular-locations register, not a schema change.
4. Switch OFF is the code of ADR-0157, byte for byte (`test_venue_switch_off_keeps_todays_assignments` pins the assignments of the code before this decision).

ASSUMPTIONS (uncalibrated, not from a table):

- The weights are a proxy for teaching places (rooms or area), not for daily arrivals. The attraction of a venue is taken proportional to its places.
- Taught interest courses follow the MiD leisure coding, and second-chance schools belong to the pupil route, so the audiences general and professional are education destinations and no other audience is.
- Slope -0.15 per km and radius 30 km stay at the ADR-0157 values although the candidates changed; they were never calibrated against adult education trip distances.

## Alternatives considered

- **School rows with equal weights (ADR-0157 as it was):** the review found no evidence of adult teaching at most primary schools, so equal weights send adults to buildings that are not known to teach them. Where there is evidence (for example the course at the Westerbeck school building) the building is a venue of its own in the table.
- **Interest courses as education:** MiD codes them as leisure, so they belong to the leisure purpose, not to education.
- **Time of day of the venues' courses:** out of scope by owner decision of 9 December 2026.

## Consequences

- Output change by design: adult education locations move from school and university buildings to the venues; the distance distribution follows the venue layout. No committed observed reference of adult education trip distances exists in the repository; this is a model assumption, not a validation.
- The venue table enters the stage token as a content digest, so an edited table devalidates the venue stage and the education stage. The education stage declares the new venue stage only with the switch ON; OFF keeps its inputs.
- `commune_id` of a venue row is the layer's value (the 12-digit ARS) while school rows carry the 8-digit AGS; the stage's existing comment states that `commune_id` is not consumed downstream (the location geometry is re-attributed to a Gemeinde), so the two forms are not compared.
- PopulationSim is not affected by this ADR; the role-specific entries solve again under their own ADR.
- Evidence: pending run manifest (Task 7); the log lines of the stage and of the adult draw are its source.
