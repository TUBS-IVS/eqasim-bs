# ADR-0315 · 2027-01-02 · The reference income of the cost term comes from the region

- **Status:** accepted (2027-01-02, the model owner asked for a regional value). Not validated.
- **Related:** issue [#23](https://github.com/TUBS-IVS/eqasim-bs/issues/23) (calibration of the mode choice), ADR-0313 (cost of a car kilometre), ADR-0314 (population of 2025). The value stands in `configs/model_parameters.yml` ([ADR-0318](ADR-0318-one-file-holds-the-values-of-the-mode-choice-and-the-simulation.md)) and as default in `BraunschweigModeParameters` of eqasim-java-bs. Measurement: run manifest `docs/runs/cost-reference-income-2027-01-02.yml`.

## Context

The mode choice multiplies the cost of a car or public transport trip by (household income / reference income) ^ -0.8169. The reference income was 3,200 EUR per month, a provisional value without a source. The code comment called it the mean income of the synthetic population and asked to replace it with the mean of the next full run.

The mean income is the wrong quantity. The factor is convex, so low incomes raise it more than high incomes lower it. With the mean income of the residents as reference, 4,289 EUR, all costs would count about a quarter more on average. The cost coefficient would then no longer describe the average person.

## Decision

1. The reference is the income at which the mean factor over all residents of the region is 1. Income then shifts the weight of costs between persons, not its mean level.
2. Each resident counts once, with the income of the household, as the mode choice reads it.
3. The value is 3,220 EUR per month. The full population of 2025 gives 3,219.50, the one of the census date 3,213.89. One value serves both years.
4. It has to be derived again with `derive.py` of the run manifest when the exponent or the incomes of the population change.

## Rejected

1. **The mean income of the residents or of the households.** See Context.
2. **The mean factor over households (2,681 EUR).** Persons choose modes, and large households have more persons and higher incomes.
3. **The mean factor over car and public transport trips.** It depends on the chosen modes, so it would move with every step of the calibration.

## Consequences

- Every cost counts 0.5 percent more than with 3,200 EUR, for every person alike. Differences between persons do not change.
- The cost coefficient comes from a model for Paris and the exponent from one for Zurich. This decision sets only the level between the two. ASSUMPTION: both hold for the region.
- The household income is not divided by the size of the household, as in the Zurich model. Persons in large households therefore count as less sensitive to cost.
- The incomes of the population are themselves modelled from MiD and SrV 2023. The value is derived from the model and is no observed income.

## Evidence

`docs/runs/cost-reference-income-2027-01-02.yml`; `ModeChoiceValueOfTimeTest` and `BraunschweigIncomeUtilityTest` in eqasim-java-bs.
