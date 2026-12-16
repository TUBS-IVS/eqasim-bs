# Building-level activity potentials


Building-level activity potentials redistribute synthetic activity locations
(work, secondary, education) from the commune/zone (TAZ) level down to individual
buildings. Without this feature every person's activity is placed at a zone
centroid or a uniform random building; with it, buildings are weighted by a
per-activity-type potential (built from 3D building **volume** x an LLM-assigned
building-use weight, see below) so that major employment hubs, shopping centres,
and schools attract proportionally more trips.

**Data source & methodology.** The potentials are produced by the **TUBS-IVS
[Activities-and-Potentials-Calculation-Pipeline](https://github.com/TUBS-IVS/Activities-and-Potentials-Calculation-Pipeline)**
(separate, public repository), documented in Patel, Bienzeisler & Friedrich,
*"Deriving Activities and Their Potentials at Building-Level Using Large Language
Models"* (preprint, submitted to Transportation Research Procedia, EWGT2026). The
method is **not** a simple floor-area heuristic; it is a four-stage pipeline:

1. **Geometric preprocessing** — clean ALKIS authoritative 3D cadastral buildings,
   compute footprint area and **volume (`volume_m3`)**, merge duplicate/overlapping
   polygons (POI-aware), supplement missing buildings with OSM footprints.
2. **Semantic enrichment** — extract/clean OSM POIs, spatial-join ALKIS function
   labels + OSM land-use + OSM building tags, attach POIs to buildings (intersection
   + 100 m nearest-neighbour), aggregate to one record per building.
3. **LLM classification** — each building record is turned into a natural-language
   sentence; a Large Language Model assigns a **MiD activity label** plus a
   **Bosserhof building-use / worker-density class** (`bosserhof_class_clean`).
   Reported quality on 123 manually validated buildings: 82.4% F1 on activity
   labels, 81.3% accuracy on the dominant building-use class.
4. **Activity-informed disaggregation** — zone-level totals (workers, pupils,
   shoppers, ...) are redistributed to buildings **proportional to building volume x
   Bosserhof weight**, with a hierarchical spatial fallback (TAZ -> neighbours ->
   study area) and **percentile-based volume caps that prevent unrealistic
   concentrations**. This already concentrates worker potential around the real
   employment hubs (Volkswagen, Siemens, TU Braunschweig, municipal hospital).

**Release in use (ADR-0190).** Production reads release 2025c (`braunschweig/buildings/releases/2025c/workplace/workplace_potentials.gpkg`, ADR-0231, data record `building_potentials_2025c`), built from release 2025b of the work weights (ADR-0216), which is built from the delivered file below. The model reads the delivered GeoPackage
`eqasim-data/data/braunschweig/buildings/08_redistribution.gpkg` (layer
`buildings`, one row per activity building) directly; no conversion step.
Its layers, columns, counts, hash and open questions are in the data record
`building_potentials_redistribution`. The stage maps the source columns to the
internal names the consumers use: `potential_work`, `potential_school`,
`potential_university`, `potential_kindergarten`, `potential_retail_daily`,
`potential_retail_non_daily`, `potential_leisure` (from `assigned_*`) and
`potential_errands` (from `value_errands`, the potential of the `other`
purpose and of the errand location categories; with
`secondary_building_potentials` on, the `other` destinations are the buildings
with `potential_errands > 0`, not the legacy OSM/ALKIS catalog points). `value_business`,
`value_sports`, `value_meetup` and `value_lessons` are carried but not read by
any placement. Each `potential_*` is a modelled weight, NOT an observed
per-building headcount. The file is not committed; copy a delivered release
unchanged to the path above and check it against the record's SHA-256.

The superseded release (data record `building_activity_potentials`, a parquet
with `potential_generic` and `volume_m3` on all buildings) is no longer read.

**Stage.** `braunschweig.data.building_potentials` validates the GeoPackage on load and
**raises** if the file, the layer or a column is absent, the CRS is not
EPSG:25832, or a potential is NaN or negative (fail-fast, no silent fallback). The stage is consumed by the three downstream
feature stages that redistribute locations.

**Feature flags (all default true in code; OFF in non-real-data configs).**

| Config key | Stage / effect |
|---|---|
| `work_building_potentials` | `braunschweig.synthesis.locations.work` — weighted building draw for work locations |
| `secondary_building_potentials` | `braunschweig.synthesis.locations.secondary` — weighted building draw for secondary locations |
| `secondary_scorer_mode` | `"combined"` uses both potential and distance deviation; `"distance"` reverts to distance-only |
| `secondary_scorer_attr_transform` | `log` (default) uses ln(P) with a 1e-9 floor. `linear` restores the raw potential. `log1p` uses ln(1 + P). See ADR-0230 D13. |
| `secondary_scorer_pot_weight` | Weight on the potential term in the combined scorer (default `1.0`) |
| `secondary_scorer_dist_dev_weight` | Weight on the distance-deviation term in the combined scorer (default `1.0`) |
| `education_building_distribution` | `braunschweig.synthesis.locations.education_gravity` — weighted building draw within the assigned school/facility |

**Run config split.** The composed all-features base (`configs/base_bs.yml`,
combined with any `configs/overlays/*.yml` scale) and the standalone fixture
`configs/fixtures/config_local_braunschweig.yml` set all four flags to `true`
and include `building_potentials_path`. (Prior to the config-composition cleanup, #230, this was set individually per
committed real-data run config -- `config_server_braunschweig_100pct.yml`,
`config_server_braunschweig_1pct_allfeat_popsim.yml`,
`config_server_braunschweig_25pct_allfeat_popsim.yml`,
`config_freight_validate.yml` -- all now superseded/removed in favour of the
single composed base.) The local-only
(gitignored) `config_local_braunschweig_1pct_allfeat_full.yml` also enables
the feature but is not committed. All other configs set the three boolean
flags to `false` and omit the path, so the feature is off and no local-only
GeoPackage is required.

**Aggregate controls are unaffected.** Work-zone totals (GENESIS SvB), OD
gravity flows, and NDS school enrollment totals remain the authoritative
controls. The building potentials only govern the *within-zone / within-school*
spatial distribution of already-placed activities.

For childcare, `kita_service_areas` (default true) changes how the existing
potentials reach each site. A parcel can contain several childcare buildings.
Each building contributes once across matching sites. Sites without evidence use
the median of matched local weights, or the regional median in an unmatched unit.
The [decision](../decisions/ADR-0259-childcare-premises-and-age-eligibility.md)
also defines service ages. Set this switch to false for the old childcare path.

**OFF path** (`kita_service_areas: false`, `work_building_potentials: false`, `secondary_building_potentials:
false`, `education_building_distribution: false`) is byte-identical to the
pre-feature pipeline: activity locations are placed by the existing zone-level
or uniform-random-building logic, no building potentials are loaded, and the
`braunschweig.data.building_potentials` stage is never requested.

Tests: `tests/test_building_activity_potentials_stage.py`,
`tests/test_building_potential_attach.py`,
`tests/test_work_building_potentials.py`,
`tests/test_secondary_building_potentials.py`,
`tests/test_education_building_distribution.py`.
