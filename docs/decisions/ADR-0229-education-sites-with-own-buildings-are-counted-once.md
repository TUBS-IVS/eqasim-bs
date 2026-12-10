# ADR-0229 · 2026-12-10 · Education sites with their own buildings are counted once

- **Status:** active on branch `fix/i748-education-sites-once` (Tasks 6 and 6a of the plan of issue #748); both switches default ON.
- **Numbering:** first committed as ADR-0228; renumbered to ADR-0229 because branch `feature/i748-per-activity-scoring` holds ADR-0228 (per-activity scoring).
- **Issue:** #748 (building inputs 2025 and destination scoring).
- **Numbers:** none from a probe. What the rules change in a run is measured by the stages themselves: `education_report.json` in the cache folder of `eqasim_common.locations.education` (sites dropped) and `osm_locations_report.json` in the cache folder of `eqasim_common.data.osm.locations` (chunks read again, nodes, childcare rows).

## Context

`eqasim_common.data.osm.locations` reads every OSM feature that carries an education value (`kindergarten`, `school`, `university`) in its `building` or its `amenity` tag, and `eqasim_common.locations.education` weights each feature by its area times its floors. OSM maps an education facility as its buildings (`building=kindergarten`), as its grounds (`amenity=kindergarten` on the site polygon) or as both. A facility mapped both ways entered the pool twice, and its grounds, the larger polygon without a `building:levels` tag, carried most of its weight.

Motivating example: Kindergarten Kilindum in WB Linden (OSM way 98478464) is the grounds polygon with `amenity=kindergarten` and no `building` tag; two features with `building=kindergarten` lie inside it. Its grounds carried far more weight than its two buildings together, so most of the facility's weight sat at the grounds' centroid.

## Decision

1. **The rule.** For each education type T, a polygon is a *site* of type T when its `amenity` gives type T (`amenity=childcare` gives kindergarten, see "Every education site is read") and its `building` tag is not T; a polygon is an *own building* of type T when `building == T` (the building tag itself names the type). A node is never a site and never an own building. A site is flagged when its polygon contains the representative point of at least one own building of type T from the same OSM chunk (one chunk is one municipality). A feature with `building=yes` and an education amenity is a site, never an own building. A site containing only buildings of another education type (a kindergarten site with a `building=school` inside) is not flagged. The rule is in `eqasim_common.data.osm.education_sites.flag_education_sites_with_buildings`.
2. **Where it runs.** The OSM stage computes the column `education_site_with_buildings` per chunk on the polygons, before their geometry is replaced by the centroid; every non-education row gets False. The education stage drops the flagged rows (`drop_sites_counted_once`), logs `[education] sites counted once: dropped <n> site polygons (<share>% of the education weight)` with one line per type, and writes the counts per type and in total (rows, dropped site polygons, weight before the drop, dropped weight, dropped share of the weight) to `education_report.json`.
3. **Switch.** `education_sites_counted_once` (default true), declared in the education stage's `configure()`. False keeps every row; the report is still written, with `"enabled": false` and zero counts, and the log has one `DISABLED` line and no warning from this rule.
4. **Not repeated offline.** `scripts/preprocess_osm_pois.py` repeats the stage's filter lists for an offline parquet, but no model stage reads education rows from that parquet (only the offline check of `scripts/extract_nds_schools.py` does), so the rule is not added there.

## Rationale

- The own building is the better carrier of the facility's weight: it is where the pupils and children are, and its area times floors is a building measure, while the grounds' area includes yards and playing fields.
- Same-type only: a building of another education type inside a site belongs to another facility (a school next to a nursery on shared grounds), so it must not remove the site.
- The representative point, not the centroid, is tested: it lies inside the building even for L- or U-shaped footprints, whose centroid can fall outside.
- Per chunk: the polygons exist only inside the chunk loop of the OSM stage, and a facility does not cross a municipal border.

## Rejected options

- **Drop the own buildings and keep the grounds.** It keeps the double-weighted polygon and loses the building measure.
- **Clip the grounds' weight to its buildings' weight instead of dropping it.** It needs a weight rule for the yard that no source sizes; dropping removes the double count without a new parameter.
- **Count a generic building with an education amenity (`building=yes` + `amenity=kindergarten`) as an own building.** It would catch more doubly mapped facilities, but such a feature may itself be a whole facility mapped as one polygon; the narrower condition fires only where the building tag itself names the type. Widening it is the owner's decision (plan of #748, Task 6, Step 0); until then such a pair stays counted twice.

## Consequences

- Primary kindergarten, school and university placement and the education escort candidates change, because all of them read `eqasim_common.locations.education`, the only reader of the OSM location frame. Location ids (`edu_<n>`) shift after each dropped row.
- Both stages re-execute once (their own code and their new `validate()` token over the rule module, ADR-0194), and so does every stage downstream whose input changes.
- Known limitation: a site without own buildings keeps its area-based weight, so grounds mapped alone still weigh more than a comparable building. The log size term of Part 3 of #748 (secondary destination scoring) damps it where destinations are scored.

## Every education site is read

Added with Task 6a (owner decision of 2026-12-10).

**Cause.** The OSM stage lost education sites in three ways:

- *A chunk read that aborts.* pyrosm's `get_buildings` raises `AttributeError` when a matched relation has no assembled geometry (a relation clipped by the municipality chunk). The stage caught the error as "no feature of this type in the chunk", so every education way of that municipality vanished with the one relation; Liebenburg and Schladen-Werla lost all their kindergartens this way.
- *Points.* `get_buildings` returns ways and relations only, so an establishment mapped as a node was never read (for example the kindergartens of Hohenhameln).
- *`amenity=childcare`* was not in the education filter.

**Decision.**

5. **Retry without relations.** When `get_buildings` raises for a location type and chunk, the chunk is read again with `get_data_by_custom_criteria` on ways only, with the same filter. Each (location type, chunk) is counted as read primary, read without relations, or empty; the share read without relations among the chunks with features is logged per location type and warns above `FALLBACK_WARN_RATE` of the stage (it is a fallback: the chunk's relations are lost). It applies to every location type, although only the education rows have a reader.
6. **Education nodes.** For the education location type the chunk's nodes are read with the same filter. A node is not read when a read way or relation of the same education type lies within 50 m of it (`education_sites.NODE_DUPLICATE_DISTANCE_METERS`; ASSUMPTION: within that distance it is the same establishment mapped twice; not a sourced value). A node has no area, so its weight in the education stage is the minimum area times its floors (`building:levels`, else the default floors).
7. **Childcare.** `amenity=childcare` is read and typed as kindergarten (`education_sites.AMENITY_EDUCATION_TYPES`, used by both stages). Caveat accepted by the owner: OSM childcare also covers Kindertagespflege, which the LSN nursery statistic does not count. The place totals per unit stay fixed by that statistic, so only the split of places inside a unit changes.
8. **Switch.** `education_osm_read_all_sites` (default true), declared in the OSM stage's `configure()`. False reproduces the earlier reading exactly (no retry, no nodes, no childcare); the report `osm_locations_report.json` is still written, with `"enabled": false` and zero counts, and the log has one `DISABLED` line and no warning from these rules. The site rule of decision 1 runs on the new rows too: a childcare polygon is a kindergarten site.

`scripts/preprocess_osm_pois.py` keeps its filter lists unchanged, for the reason of decision 4.

**Effect.** The kindergartens of the units whose features were lost become candidates again, so the split of kindergarten places inside those units and the education escort candidates change; schools and universities can gain the sites of the aborted chunks and their nodes. Every stage downstream of the OSM stage recomputes once.

## Kindergarten units without any site

Added with Task 6b (owner rulings of 2026-12-10).

**Cause.** Three LSN units (Liebenburg, Hohenhameln, Schladen-Werla) had no kindergarten site in the model, so `braunschweig.data.schools.kita_facilities` could not place their register places: the OSM stage had lost their sites (see "Every education site is read": an aborted chunk read and points). That fix brings OSM sites back. The supplement table below additionally makes these units independent of how well OSM maps their Kitas: it carries one row per establishment, with the places a municipal or operator page publishes.

**Decision.**

9. **Supplement table.** `eqasim-data/data/braunschweig/schools/kita_site_supplements.csv` (record `docs/registry/data/kita_site_supplements.yml`, sources in the sibling `kita_site_supplements_sources.csv`) lists the establishments of the three units. Config key `kita_site_supplements_path`, declared in the stage's `configure()`; the stage's `validate()` fails early when the file is missing and folds its SHA-256 into the stage token. `build_kita_facilities(..., supplements=None)` (the default) reproduces the earlier output exactly.
10. **Per unit with supplement rows** (the researched list is the unit's complete establishment list), in this order:
    - The number of rows must equal the register's `einrichtungen` of the unit; otherwise `build_kita_facilities` raises.
    - A row with `places` gets exactly that capacity.
    - An OSM kindergarten site of the same unit within 100 m of a row (EPSG:25832, `SUPPLEMENT_ABSORB_DISTANCE_METERS`) is the same establishment and is absorbed, not placed as a second point. No name match is required. ASSUMPTION: OSM names are outdated or missing (a site named "Kindergarten Pusteblume" sits at another establishment's address); not a sourced value.
    - Every other OSM site of a supplemented unit gets no capacity: with a complete list it is a duplicate farther than 100 m, an outdated feature or childminding. They are counted and logged, never placed.
    - rest = register places of the unit minus the published places. rest < 0 raises, and so does rest = 0 while a row has no places.
    - The rest goes equally to the rows without places (ASSUMPTION: only the unit total is known for them). If every row has places, it goes proportionally to them (ASSUMPTION: the gap between the register and the published places is spread by size). The OSM weights play no part in a supplemented unit, so a researched establishment never ends with 0.
11. **No site at all raises.** A unit with register places and neither an OSM site nor a supplement row raises `ValueError` in `build_kita_facilities`; the earlier warning in `execute` (children silently redistributed to other units' Kitas) is gone. The stage logs `[kita] units with OSM sites <n>/<total>, supplemented <k> (<places> places)` (the places on supplement establishments), the OSM sites absorbed, the OSM sites dropped in supplemented units, and which of the rest routes the supplemented units took.
12. **Legacy calibration.** `braunschweig/calibration/_legacy_education_slopes.py` reads the same table from its default path and fails loudly if it is missing, because without it the units without an OSM site raise.

**Known limitation.** An establishment that OSM maps farther than 100 m from the researched coordinate is dropped as an OSM site and placed at the researched coordinate; the 100 m radius is an ASSUMPTION, not a sourced value.

**Records.** The rows are not copied here; the CSV and its sources table own them. Tests: `tests/test_kita_facilities.py` (the rulings; data-gated `test_every_unit_places_its_register_total`).

## Evidence

- Code: `eqasim_common/data/osm/education_sites.py`, `eqasim_common.data.osm.locations.execute`, `eqasim_common.locations.education.execute`.
- Tests: `tests/test_education_sites_counted_once.py` (rule cases for all three types, the reported counts, the off path; data-gated test of the Kilindum chunk); `tests/test_osm_locations_read_all_sites.py` (retry, nodes, duplicates, childcare, the off path; data-gated tests of the Liebenburg, Schladen-Werla and Hohenhameln chunks).
