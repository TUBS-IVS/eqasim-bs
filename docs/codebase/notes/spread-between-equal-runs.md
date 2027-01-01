# Spread between two equal runs

One full run is one random draw. A difference between two settings means something only against the difference that chance alone makes. This note says how to measure that difference and use it as a limit (issue #938, ADR-0312).

## Measure

1. Run the same commit, inputs and configuration twice. Only `random_seed` differs. The seed drives the whole chain, so take nothing that depends on it from an earlier cache.
2. For every measure, write one row per solver area with the summed error and the summed reference of the area (reference 0 for a plain count).
3. `braunschweig.analysis.popsim_validation.run_spread.area_spread` takes the two tables and returns per measure the two sums, their difference and the spread. `relative_to_reference` turns them into values per reference.

The scripts of the first use are in [docs/runs/artifacts/popsim-private-households-100pct-2027-01-01](../../runs/artifacts/popsim-private-households-100pct-2027-01-01/README.md): `measure_run.py` writes the tables per area, `limits.py` writes `spread.csv` and `limits.csv`.

## Why solver areas

Two runs give only one difference per measure for the whole region, a poor estimate. PopulationSim solves the areas independently, so their differences are used one by one. The spread then estimates the standard deviation of the region's difference between two equal runs (definition and assumption: module docstring of `run_spread`).

## Use as a limit

`run_spread.upper_limit` gives the largest value of a third run that still counts as not worse. It takes the spread, the observed difference of the two runs and set floors. Fix factor, floors and measures before anybody reads the third run; `judge.py` refuses without the checksum of the limits written earlier.

## What it cannot say

- A random effect that all areas share, for example from the completed donors, is not in the spread. It shows only in the observed difference of the region, which is why that enters the limit.
- One pair of runs gives one observation of that common draw, so its size is known only roughly.
- A measure with one value for the whole region has a difference but no spread.
- The spread belongs to the commit, inputs and measures it was measured with. Do not carry it to another setting without saying so.
- It says how large chance is, not whether a result is close to reality.
