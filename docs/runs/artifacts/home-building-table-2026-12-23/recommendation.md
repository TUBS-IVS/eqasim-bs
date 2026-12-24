# Home placement with building types filled from the dwellings: outcome

**The new building table is recommended. It meets all four points of the rule for building tables, with and without the rounding by 1 km
square; the simpler one without rounding is chosen.** Its full effect needs both sides: a PopulationSim run and a home placement with the same cell file. The production file stays
until the owner decides.

The census never publishes a 1 or 2. A block of flats is one building with many dwellings, so the building disappears and its dwellings
stay visible. CleanCensus now fills a hidden building type from the published dwellings of that type in the same cell, and the published
numbers of a cell count in full. `dwellings_sq` of run [home-building-table-2026-12-22](../home-building-table-2026-12-22/recommendation.md)
did a simpler version of this inside the replay.

## Rule

The four points are those of the second rule of the earlier run. As fixed in the earlier record, recovered multi-family blocks do not count in
the height comparison.

| Point (against `today`) | today | table of 22 December | `dwellings_sq` | **new table** | new table, rounded by square |
|---|---:|---:|---:|---:|---:|
| **1. More households with a building of their type, in the city and in the surroundings** | | | | **met** | met |
| see the next table | | | | | |
| **2. No more households above the dwellings, person error after the moves at most 1 % higher** | | | | **met** | met |
| households above the dwellings, all rosters | 0 | 0 | 0 | 0 | 0 |
| person error 100 m, corrected dwellings (persons) | 171,835.9 | 171,833.7 | 171,835.4 | 171,831.5 | 171,833.3 |
| person error 1 km, corrected dwellings (persons) | 22,381.2 | 22,379.1 | 22,387.2 | 22,379.2 | 22,379.2 |
| **3. Both distances to the official municipal table after the placement fall** | | | | **met** | met |
| multi-family buildings | 1,938 | see earlier run | 950 | 617 | 626 |
| other building types | 3,641 | see earlier run | 2,382 | 1,238 | 1,054 |
| **4. The building height separates the types no worse** (without recovered blocks) | | | | **met** | met |
| height separation | 0.8590 | see earlier run | 0.8564 | 0.8669 | 0.8671 |
| for information: municipalities outside the official range, multi-family | 49 | see earlier run | 61 | 35 | 36 |
| for information: buildings typed multi-family / other | 46,750 / 7,457 | 43,884 / 6,196 | 46,060 / 8,672 | 45,594 / 9,901 | 45,588 / 10,117 |

Distances are sums over 113 municipalities, in buildings. `_sq` columns of points 3 and 4 are means over ten seeds of the rounding.

## Households with a building of their type

| Households (all / city / surroundings, %) | today | table of 22 December | `dwellings_sq` | **new table** | new table, rounded by square |
|---|---:|---:|---:|---:|---:|
| archived run | 88.24 / 91.26 / 87.26 | 92.91 / 95.31 / 92.13 (rounded by square) | 93.13 / 95.61 / 92.33 | **90.10 / 93.74 / 88.92** | 89.85 / 93.60 / 88.63 |
| PopulationSim with corrected dwellings by type | 89.80 / 91.85 / 89.14 | 91.06 / 93.46 / 90.28 | 94.77 / 96.02 / 94.36 | **95.96 / 96.67 / 95.72** | 95.66 / 96.52 / 95.38 |
| the same with noise correction and household swap | 89.55 / 91.51 / 88.92 | | 94.51 / 95.64 / 94.15 | **96.11 / 96.49 / 95.98** | 95.80 / 96.35 / 95.62 |
| PopulationSim with the finished cell file, noise correction included | | | | **95.97 / 96.76 / 95.72** | |
| the same with household swap | | | | **96.12 / 96.57 / 95.97** | |

- **One side alone gives about 90 %, both together 96 %.** The households of the archived run want types from the former dwellings table, which
  pulled small cells towards the mix of their 1 km square. In 33,909 of these households the census publishes
  dwellings in the cell, but none of the wanted type. With the corrected table it is 8,884. A building table
  without invented types cannot match such households, so with the archived roster the new table looks weaker than the one of 22 December.
- **The matching share is no independent evidence.** The wanted types and the filled buildings come from the same dwellings table. The
  municipal table and the building heights do not depend on the households.

## Why no rounding by square

The rule does not decide between the two, both meet it. This choice was made after the results were known: rounding by square improves only the
distance of the other building types and costs matches with every roster, the other figures hardly change. It stays a script of the earlier
run.

## Limits

- The type of a building is a model value. No observed type per building exists to compare with.
- The municipal table comes from the same census as the cells and checks sums only.
- The height takes part in the typing: the largest buildings of a cell become multi-family first. With the numbers per type and cell alone
  (types shuffled inside each cell) the separation is 0.785 with today's file and
  0.780 with the new table. The new table is not better in this figure.
- In cells without a published type, the height separates the types of the new table a little worse than those of `dwellings_sq`
  (0.722 against 0.746). Point 4 looks at the cells with a published type.
- The first two PopulationSim runs had only the corrected dwellings, not the later corrections of the cell file (ages, owners, vacancy). The
  last two had the finished file, but their households were placed with the new table only. So the comparison with the other tables rests
  on the first two.
- The replays use one seed of the rounding. Only points 3 and 4 were computed for ten.

## Files

| Numbers | File |
|---|---|
| Matching households, person errors, buildings per type, one column per replay (`archive` = archived run, `ref0` = corrected dwellings, `arm3` = with noise correction and swap, `fin2` = finished cell file, `fin3` = the same with swap; `next` = new table, `former` = table of 22 December) | `comparison.csv` |
| Points 3 and 4, ten seeds, municipalities outside the range, shuffled types (`new` = new table) | `rounding.csv` |
| Checksums, settings, commits and runtimes of every replay | `replay_inputs.json` |
| Scripts | `scripts/replay_households.py`, `scripts/collect.py`, and the scripts of run home-building-table-2026-12-22 |
