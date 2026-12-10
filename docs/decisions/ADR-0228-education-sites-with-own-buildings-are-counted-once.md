# ADR-0228 · 2026-12-10 · Education sites with their own buildings are counted once

- **Status:** active on branch `fix/i748-education-sites-once` (Task 6 of the plan of issue #748); the switch defaults ON.
- **Numbering:** ADR-0228 is the id the lead of issue #748 assigned to this rule for this branch.
- **Issue:** #748 (building inputs 2025 and destination scoring).
- **Numbers:** none from a probe. What the rule drops in a run is measured by the stage itself and written to `education_report.json` in the cache folder of `eqasim_common.locations.education`.

## Context

`eqasim_common.data.osm.locations` reads every OSM feature that carries an education value (`kindergarten`, `school`, `university`) in its `building` or its `amenity` tag, and `eqasim_common.locations.education` weights each feature by its area times its floors. OSM maps an education facility as its buildings (`building=kindergarten`), as its grounds (`amenity=kindergarten` on the site polygon) or as both. A facility mapped both ways entered the pool twice, and its grounds, the larger polygon without a `building:levels` tag, carried most of its weight.

Motivating example: Kindergarten Kilindum in WB Linden (OSM way 98478464) is the grounds polygon with `amenity=kindergarten` and no `building` tag; two features with `building=kindergarten` lie inside it. Its grounds carried far more weight than its two buildings together, so most of the facility's weight sat at the grounds' centroid.

## Decision

1. **The rule.** For each education type T, a feature is a *site* of type T when `amenity == T` and its `building` tag is not T; a feature is an *own building* of type T when `building == T` (the building tag itself names the type). A site is flagged when its polygon contains the representative point of at least one own building of type T from the same OSM chunk (one chunk is one municipality). A feature with `building=yes` and an education amenity is a site, never an own building. A site containing only buildings of another education type (a kindergarten site with a `building=school` inside) is not flagged. The rule is in `eqasim_common.data.osm.education_sites.flag_education_sites_with_buildings`.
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

## Kindergarten units without any site

Added by the follow-up commit of Task 6b on this branch.

## Evidence

- Code: `eqasim_common/data/osm/education_sites.py`, `eqasim_common.data.osm.locations.execute`, `eqasim_common.locations.education.execute`.
- Tests: `tests/test_education_sites_counted_once.py` (rule cases for all three types, the reported counts, the off path; data-gated test of the Kilindum chunk).
