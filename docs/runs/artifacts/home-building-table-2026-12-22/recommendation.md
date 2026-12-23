# Building types for the home placement: outcome of the decision rules

A later table, with the building types filled from the dwellings in the cell file itself, meets all four points: run
[home-building-table-2026-12-23](../home-building-table-2026-12-23/recommendation.md).

**No variant is recommended, the production file stays.** Every variant with the rounding by 1 km square fails point 4,
the building height. `dwellings_sq` comes closest: it meets points 1 to 3, and the height separates its types only a
little worse than those of today (0.8587 against 0.8608).

The variants, measures and checks are defined in the module texts of `scripts/replay.py`, `scripts/yardsticks.py`,
`scripts/compare.py`, `scripts/municipal_check.py` and `scripts/fill_types.py`. In short: `today` is the production
file, `new` the file with harmonized building types, `new_gaps_only` uses `new` only where the published types are
missing or incomplete. `_sq` stands for the rounding of all cells of a 1 km square together. `dwellings_sq` fills
missing types from the published dwellings by building type of the same cell.

## Outcome of the rule for the rounding by square

A variant is recommended only if it meets all four points against `today`. The yardsticks of points 3 and 4 are means
over ten seeds of the rounding. `new` and `new_gaps_only` are shown for comparison, the first rule decided on them.

| Point (against `today`) | today | new | new_gaps_only | today_sq | new_sq | new_gaps_only_sq | dwellings_sq |
|---|---:|---:|---:|---:|---:|---:|---:|
| **1. More households with a building of their type, in the city and in the surroundings** | | met | met | **not met** | **met** | **met** | **met** |
| all households | 88.24 % | 92.81 % | 91.26 % | 88.22 % | 92.91 % | 91.37 % | 93.13 % |
| city of Braunschweig | 91.26 % | 95.39 % | 93.96 % | 91.27 % | 95.31 % | 93.96 % | 95.61 % |
| surroundings | 87.26 % | 91.97 % | 90.38 % | 87.24 % | 92.13 % | 90.53 % | 92.33 % |
| **2. No more households above the dwellings, person error after the moves at most 1 % higher** | | met | met | **met** | **met** | **met** | **met** |
| `n_overcapacity` | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| person error 100 m (persons) | 168,370.8 | 168,365.2 | 168,367.8 | 168,369.6 | 168,365.2 | 168,366.5 | 168,371.8 |
| person error 1 km (persons) | 22,426.1 | 22,430.1 | 22,424.1 | 22,426.1 | 22,428.1 | 22,418.1 | 22,420.0 |
| **3. Both distances to the official municipal table after the placement fall** | | not met | met | **not met** | **met** | **met** | **met** |
| multi-family buildings | 1,938 | 424 | 583 | 1,941 | 436 | 576 | 950 |
| other building types | 3,641 | 4,871 | 3,570 | 3,638 | 854 | 1,647 | 2,382 |
| **4. The building height separates the types no worse** | | not met | not met | **not met** | **not met** | **not met** | **not met** |
| height separation | 0.8608 | 0.8343 | 0.8514 | 0.8604 | 0.8179 | 0.8457 | 0.8587 |
| for information: without recovered blocks | 0.8590 | 0.8318 | 0.8492 | 0.8586 | 0.8153 | 0.8436 | 0.8565 |
| Buildings typed multi-family / other | 46,750 / 7,457 | 43,884 / 6,196 | 44,698 / 7,493 | 46,758 / 7,456 | 46,636 / 10,222 | 45,728 / 9,418 | 46,060 / 8,672 |

The distances are sums over 113 municipalities, in buildings. Point 4 is the probability that a random multi-family
building is higher than a random one- or two-family building.

Recovered blocks count in point 4. Where a cell has dwellings in multi-family buildings but no building of that type,
the home placement turns its largest building into one if it has at least four storeys. The rule names the buildings it
leaves out (no height, or a cell without a published type), and these blocks are not among them. The yardstick counted
them before its first result was known. Without every building that is such a block in any variant (837 buildings) the
outcome is the same.

### When the rule was fixed

It replaces the first rule for the `_sq` variants and was written before any run with this rounding. The first rule
had two faults, described below: its point 5 rejects correct data, and its point 4 looked at the file before rounding
instead of the buildings the model works with. `dwellings_sq` was added later, before its yardsticks were known.

## What a matching house proves

The gain in matching houses overstates the real gain. The type a household wants comes from a dwellings table that is
adjusted by the same procedure as the buildings, which pulls both towards the mix of their 1 km square. A house can
therefore match a type that the census does not show in that cell.

| Matching households | today | new | new_gaps_only | today_sq | new_sq | new_gaps_only_sq | dwellings_sq |
|---|---:|---:|---:|---:|---:|---:|---:|
| all | 492,558 | +25,502 | +16,840 | -106 | +26,065 | +17,459 | +27,307 |
| the census publishes dwellings of the wanted type in the cell | 485,456 | +13,517 | +10,956 | -85 | +12,919 | +11,179 | +28,452 |
| it publishes 0 dwellings of that type | 4,156 | +11,769 | +5,668 | -21 | +12,869 | +6,080 | -956 |
| of these, multi-family | 859 | +8,236 | +3,793 | +3 | +9,175 | +4,114 | -572 |
| it publishes no dwellings by type | 2,946 | +216 | +216 | 0 | +277 | +200 | -189 |
| Share with a matching house where the wanted type is published | 93.30 % | 95.90 % | 95.41 % | 93.29 % | 95.79 % | 95.45 % | 98.77 % |

- About half of the gain of `new` and `new_sq` is not backed by published dwellings.
- "Not backed" is no proof of an error. A published 0 can hide up to 4 dwellings of a building type, because the noise
  in the census shifts a number by at most 4. For multi-family buildings that is a single house with 3 or 4 dwellings.
- **Point 1 is no independent evidence for `dwellings_sq`.** Its types come from the same dwellings table as the
  wanted types of the households, so its matches are backed by construction. Points 3 and 4 are independent of the
  types the households want, but each has a limit of its own (see "Limits").
- Point 2 cannot tell the variants apart. The placement offers at least as many dwellings as a cell has households,
  so `n_overcapacity` is always 0. The person error before the moves is the same in all variants, and the moves
  hardly depend on the building types.

## What stands out

- **The rounding by square keeps the buildings of the file.** `new` loses 4,028 of 10,225 buildings of other types
  and 2,793 of 44,900 multi-family buildings when every cell is rounded alone. `new_sq` keeps both. After the
  placement its distance for other types falls from 4,871 to 854.
- **It does not help the height.** The additional multi-family buildings are smaller than the present ones, and
  `new_sq` separates the types worst of all.
- **It changes next to nothing for `today`,** where the rounding of single cells loses no buildings either (39,339 of
  39,337.0 multi-family buildings remain).
- **More municipalities leave the official range for multi-family buildings with `dwellings_sq`,** although the total
  distance halves: 61 of 113 instead of 49 (`new_sq` 47, `new` 17).
- **In cells without a published type, the height separates the types of `dwellings_sq` as well as those of `new`:**
  0.763 against 0.762 where both have a type (`new_sq`: 0.746). The shares per cell differ, though. Within a 1 km square
  the share of multi-family buildings follows the building height with a correlation of 0.36 in `dwellings_sq` and of
  0.01 in `new`. None of this counts in the rule.

## Outcome of the first rule

**No variant meets all five points.** The five points were fixed before any run with the new file. All three variants
fail point 5, the building height. `new_gaps_only` also fails point 4. The numbers are unchanged, the reasons are
corrected after a review.

| Point (against `today`) | today | new | new_keep_height | new_gaps_only |
|---|---:|---:|---:|---:|
| **1. More households with a building of their type, in the city and in the surroundings** | | **met** | **met** | **met** |
| city of Braunschweig | 91.26 % | 95.39 % | 94.91 % | 93.96 % |
| surroundings | 87.26 % | 91.97 % | 91.42 % | 90.38 % |
| **2. No more households above the dwellings of a building** | | **met** | **met** | **met** |
| `n_overcapacity` | 0 | 0 | 0 | 0 |
| **3. Person error after the moves at most 1 % higher** | | **met** | **met** | **met** |
| 100 m (persons) | 168,370.8 | 168,365.2 (-0.003 %) | 168,364.3 (-0.004 %) | 168,367.8 (-0.002 %) |
| 1 km (persons) | 22,426.1 | 22,430.1 (+0.018 %) | 22,432.1 (+0.027 %) | 22,424.1 (-0.009 %) |
| **4. Smaller distance to the official municipal table (sum over 113 municipalities, buildings)** | | **met** | **met** | **not met** |
| all buildings | 7,161.0 | 766.9 | 766.9 | 4,170.0 |
| other building types | 2,606.0 | 370.6 | 1,322.5 | 958.6 |
| multi-family buildings | 379.0 | 54.7 | 108.3 | 1,491.4 |
| **5. New multi-family buildings are closer in median height to those that already were than to those that stay one- or two-family** | | **not met** | **not met** | **not met** |
| median height of the new ones | | 9.17 m | 9.21 m | 9.24 m |
| median height, multi-family before and after | | 12.46 m | 12.36 m | 12.31 m |
| median height, one- or two-family before and after | | 8.57 m | 8.57 m | 8.57 m |
| distance to the first / second group | | 3.29 / 0.60 m | 3.15 / 0.64 m | 3.07 / 0.67 m |

- **Point 5 rejects correct data as well, and it alone rules out `new`.** The model gives the multi-family type to the
  largest buildings of a cell first, so every additional one is smaller. In cells with several published multi-family
  buildings next to other types, the smallest of them has a median height of 9.93 m. The point asks for more than
  about 10.5 m.
- **Point 4 checked the file, not the buildings the model works with.** After the placement the gain of `new` for
  multi-family buildings remains (1,938 to 424), but other types get worse (3,641 to 4,871).
- **`new_gaps_only` fails point 4 because of how it was counted.** In 10,960 cells with households the published types
  add up to more than the published buildings (126,528 against 98,207). Scaled to the buildings, its distance is 25.5
  instead of 1,491.4. The same scaling raises `today` from 379.0 to 3,232.0. The placement uses only the shares of
  the types, so nothing changes there.
- **"All buildings" in point 4 says nothing about types.** For multi-family buildings, the number of municipalities
  outside the official range rises from 19 to 26 with `new`, although the total distance falls.
- **Municipal table and height do point in different directions, but less than first reported.** With `new`, the
  buildings that lose the multi-family type are higher than those that gain it, 11.04 m against 9.17 m in the median.
  Part of this comes from cells where today's type is the height rule itself. In cells with published types it is
  10.40 m against 9.22 m, and 48 % against 31 % have at least four storeys.
- **One third of the gain of `new` comes from cells whose published types were already complete:** 8,662 of 25,502
  households. 13,819 are in cells with partial types and 3,008 in cells with buildings but no type.

## Limits

- The type of a building is a model value. No observed type per building exists to compare with.
- The municipal table checks sums only, not whether the right building gets the type. It comes from the same census
  as the cells. `dwellings_sq` is even closer to it: its numbers of dwellings per building come from the 1 km tables of
  the same region and census.
- **The building height comes from another source, but it takes part in the typing of every variant.** The buildings
  with the largest area x storeys of a cell become multi-family first, and recovered blocks need four storeys. With the
  numbers of buildings per type and cell alone (types shuffled inside each cell, no recovered blocks), the separation
  of point 4 is 0.785 in `today` and 0.764 in `dwellings_sq`. The difference to the table comes from the typing.
- **In cells without a published type the new file does not know where the multi-family buildings are.** Inside a
  1 km square its shares do not follow the building height there (see "What stands out"), while the published shares in
  complete cells do (correlation 0.52). Which of these cells gets a multi-family building is close to chance.
- `dwellings_sq` counts the part of a building total that no table explains as one- or two-family buildings. This is
  an assumption. In 906 cells it decides all types, because they have a building total but neither buildings nor
  dwellings by type. The placement uses 764 of them, with 2,510 buildings. The height rule of `today` makes 376 of these
  multi-family, the assumption none (a few become multi-family later as recovered blocks).
- 14.4 % of the buildings have no height. They are not part of any height comparison.
- The replays use one seed of the rounding. Only the yardsticks of points 3 and 4 were computed for ten.

## Sources

| Numbers | File |
|---|---|
| Matching households, person errors, buildings per type of the replays | `comparison.csv` |
| Points 3 and 4 of the rule for the rounding by square, ten seeds, municipalities outside the range, recovered blocks, shuffled types | `rounding.csv` |
| Point 4 of the first rule, scaled types | `municipal_check.csv`, rows `sum` |
| Point 5 of the first rule, heights and storeys (`published_type`: cells with published types) | `type_changes.csv` |
| Cells with too many types or a building total only, smallest published multi-family building, correlation with the height | `limits.csv` |
| Dwellings per building behind `dwellings_sq` | computed by `scripts/dwellings_per_building.py` from the official 1 km tables |
| Code commits, settings, checksums, runtimes | `replay_inputs.json` |

Official table: census 2022, regional table "Gebaeude und Wohnungen", SHA256
`82da8578a4657e20752b436a756ed27846c77f96e3f7333bdea7f4fe29a8b551`.
