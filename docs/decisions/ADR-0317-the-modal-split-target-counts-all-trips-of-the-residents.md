# ADR-0317 · 2027-01-02 · The observed modal split for the mode-choice calibration counts all trips of the residents of the surveyed municipalities

- **Status:** active on branch `feature/i23-srv-modal-split` (not merged); owner assessment pending.
- **Issue:** #23. **Numbering:** checked on 2027-01-02 on all remote branches and local worktrees; 0315 and 0316 are reserved by parallel sessions.
- **Related:** [ADR-0055](ADR-0055-srv-2023-aggregates-use-zensus-expansion-weights-standard.md) (expansion weight), [ADR-0253](ADR-0253-srv-weighted-references.md) and [ADR-0285](ADR-0285-the-srv-distance-targets-use-the-school-corrected-weight.md) (school factor), [ADR-0145](ADR-0145-outside-tour-modes-from-srv-after-the-location-choice.md) (the table by purpose and distance).

## Context

The calibration of the mode choice needs an observed modal split, and none was committed. The table by distance band leaves out the trips
without a valid GIS length, a fifth of all trips, and these have another mode mix. The comparison of the run `prod100_cold_20261205` quoted
a combined car share of 51.69 % from SrV 2023 without a derivation in the repository.

## Decision

1. The reference is `srv2023_modal_split.csv` (data record [srv2023_modal_split](../registry/data/srv2023_modal_split.yml)), cell `region` / `all`:
   every trip with a known main mode, of residents of all ages, on an average weekday, weighted with `GEWICHT_W_ZENSUS` times the school factor.
2. The same file holds the region under single changed definitions (`variant`). A comparison with the model uses the cell whose definition
   the model side can reproduce, and names it. Once the day plans leave out the business trips between two stays at work (owner's decision
   of 2027-01-02, issue #901, [ADR-0316](ADR-0316-business-trips-between-stays-at-work-are-commercial-traffic.md)), that cell is `without_business_between_work`. `region` / `all` stays the full observation.
3. Each share has a standard error and a 95 % interval with the household as the sampling unit inside the study area (ASSUMPTION: the strata of the sample). The error is
   computed by linearisation, not by a bootstrap: the result needs no seed, and zero shares keep an interval (Korn-Graubard).
4. No published value rests on one to nine households, neither a cell nor a single mode in it (owner's decision of 2027-01-02). This is
   stricter than the ten-household rule of the other SrV aggregates, which looks at the cell. So trips of unknown purpose have no row, the top
   distance band starts at 20 km, and walking and cycling are one value from 10 km on. The extraction stops if a value would break the rule.
   The older table `srv2023_mode_by_distance_band.csv` was published before this rule and still shows such values, walking beyond 10 km among
   them, so the rule protects new values only. That table stays as it is (owner's decision of 2027-01-02): the outside-tour modes of production read it.
5. The distance bands use the survey's valid GIS lengths, as the distance table does. None is 100 km or longer, so the top band ends there.
   Using every computed length instead would fill the long band, but with lengths the survey itself rejects.
6. Wolfsburg gets no row and no substitute.

## The quoted 51.69 %

It is reproducible. It is the same set of trips (58,101) with the expansion weight alone, without the school factor: 51.687 %. The
comparison file of that run gives walk 25.88, bicycle 15.82, car 41.29, car passenger 10.39 and pt 6.60 %, and all five agree with the variant
`plain_weight`. That file is local and not committed, so this last step cannot be checked from the repository. The variant
`both_ends_in_region` rounds to 51.69 % too; that is a coincidence, its single modes differ. With the school factor the share is 52.48 %.
The quoted figure is therefore an earlier definition, not the target.

## Rejected alternatives

- **The expansion weight alone.** The survey's own weight, and the earlier comparison used it. Rejected because the survey over-represents the
  higher school degrees and the other SrV references of the model carry the factor (ADR-0253, ADR-0285). The cost of the
  choice is visible in the variant `plain_weight`.
- **Only trips with a valid GIS length.** Comparable with the distance table, but it drops a fifth of the trips, and those have more walking and less cycling.
- **Only trips the survey flags as valid** (duration and length given, below 100 km). Removes long trips and trips with a missing answer about length,
  neither of which makes the mode unknown.
- **One substitute split for Wolfsburg.** No observation in this survey supports one.

## Consequences

- No model parameter and no stage changes; no stage reads the file.
- The table is an observation of 2023 for 44 municipalities. Whether the model meets it is not assessed here; that needs a run manifest with the
  comparison.
- The differences between the survey and the model that a comparison has to handle (trips out of the region, business trips, strolls, young
  children) are listed in the limitations of the data record.
