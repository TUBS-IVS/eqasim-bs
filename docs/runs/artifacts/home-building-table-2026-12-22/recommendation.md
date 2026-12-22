# Harmonized building types for the home placement: outcome of the decision rule

**No variant meets all five points, so the rule does not recommend the cell file with harmonized building
types.** All three variants fail point 5, the building height. `new_gaps_only` also fails point 4.

The five points were fixed before any run with the new file, and so was the rule for `new_gaps_only`. The
variants and all definitions are in the module texts of `scripts/replay.py`, `scripts/compare.py` and
`scripts/municipal_check.py`.

## The five points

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

Point 5 has the same outcome when all buildings that are multi-family today form the first group (median
12.10 m), and in every cell class with at least five new multi-family buildings.

The preference rules do not apply, because they choose between variants that meet all points. For information:
`new_keep_height` matches fewer households than `new`. `new_gaps_only` is farther from the municipal table than
`new` for multi-family buildings.

## How to read the matching share

The share of matching households is partly circular. In the new file, dwellings and buildings are adjusted by the
same procedure, which pulls both towards the mix of their 1 km square, and the households were drawn to fit the
dwellings. A better match is therefore no evidence of better building types. The municipal table and the building
height are not used in that adjustment, so they decide. The municipal table comes from the same census as the
cells. The building height comes from another source.

## What stands out

- **The two outside yardsticks disagree.** The new file is much closer to the municipal table. But the buildings
  that lose the multi-family type are higher than those that gain it: 11.04 m against 9.17 m in the median with
  `new`, and 63 % against 27 % have at least four storeys.
- **One third of the gain comes from cells whose published types were already complete.** Of 25,502 additional
  matching households with `new`, 8,662 (34 %) are in such cells, 13,819 (54 %) in cells with partial types and
  3,008 (12 %) in cells with buildings but no type.
- **Fewer buildings are typed as multi-family, although the new file reports more of them:** 43,884 instead of
  46,750. There are two causes. The height rule no longer applies in cells that had no published type. And the
  home stage rounds the number of buildings per type in every cell, which drops the fractions of the new file:
  42,107 multi-family buildings remain of 44,899.5 before rounding, and 6,196 of 10,224.5 buildings of other
  types. With the published whole numbers of `today` nothing is lost (39,339 of 39,337.0).
- **Mixing both files counts multi-family buildings too often.** `new_gaps_only` has 52,138 in the municipalities,
  the official table allows at most 51,008. The new types of a cell are balanced against the new types of the
  other cells in its square. Keeping the published types in some of them breaks that balance.

## Limits

- The type of a building is a model value. No observed type per building exists to compare with.
- The municipal table checks sums only, not whether the right building gets the type.
- The home stage gives the multi-family type to the largest buildings of a cell first. Additional ones therefore
  tend to be smaller than those already chosen, which makes point 5 hard to meet for any file. The rule was fixed
  beforehand and is applied as written.
- 14.4 % of the compared buildings have no height. They have own rows in `type_changes.csv` and are not part of point 5.

## Sources

| Numbers | File |
|---|---|
| Points 1 to 3, gain per cell class, buildings per type | `comparison.csv` |
| Point 4 | `municipal_check.csv`, rows `sum` |
| Point 5, storeys | `type_changes.csv` |
| Code commit, settings, checksums, runtimes | `replay_inputs.json` |

Official table: census 2022, regional table "Gebaeude und Wohnungen", SHA256
`82da8578a4657e20752b436a756ed27846c77f96e3f7333bdea7f4fe29a8b551`.
