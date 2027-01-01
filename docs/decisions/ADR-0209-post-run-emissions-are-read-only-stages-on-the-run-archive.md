# ADR-0209 · 2026-11-26 · Post-run emissions are read-only stages on the run archive

- **Status:** active (provisional where marked: four owner decisions are open, see "Open points")
- **Numbering:** 0209 checked free across all remote branches on 2026-11-26 (highest taken: 0208 on `main`, 0207 on a branch; 0206 is unused).
- **Issue:** #688. **Feature record:** `post_run_emissions`. **Method:** `docs/features/post-run-emissions.md`.
- **Who decided what:** D1, D2, D4 and D11 are owner decisions (the co-maintainer, 2026-11-26). D3 and D5 to D10 were set by the
  implementing session (Claude) and reported to the owner; each can be reversed by the default or table it names.

## Context

- The fleet synthesis writes HBEFA attributes on the passenger-car vehicle types (ADR-0019, ADR-0021), but nothing
  computed emissions from a run.
- MATSim's emissions contrib needs only the standard events of a finished run, HBEFA keys on every vehicle type that
  drives, an HBEFA road type on every link and four HBEFA tables.
- In the archive of a run, `heavy_truck` and the six transit types carry no HBEFA attributes, `default_car_passenger`
  carries the passenger-car average, three technology names differ from the contrib's ids, and no link has a road
  type (run manifest `emissions-wiring-1pct-2026-11-26`).
- HBEFA is licensed software. No table is on the run server; licence status and version at the institute were not
  clarified on 2026-11-26.

## Decision

- **D1. Post-run, never inside the MATSim loop.** Emissions are computed from `output_events` of the archive
  `<output_path>/matsim_output`; the simulation writes nothing extra.
- **D2. Read-only consumer with its own view.** Four synpp stages (`braunschweig.data.hbefa`,
  `braunschweig.emissions.inputs`, `.events`, `.summary`) read the archive (ADR-0101; ordering after `matsim.output`
  only, ADR-0177) and write into their own stage directories. What the tool needs is added in a copy, the
  *emissions view*; the archive stays byte-identical. No upstream stage, no Java code and no file of
  `braunschweig/synthesis/vehicles/` is changed.
- **D3. The calculation is MATSim's `AirPollutionAnalysis` from the existing pipeline jar,** called through
  `matsim.runtime.eqasim.run`. Python stages only.
- **D4. Owner assumptions** (committed in `braunschweig/emissions/vehicle_type_rules.csv`): public transport emits
  nothing, car passengers emit nothing, `heavy_truck` is the HBEFA heavy-goods-vehicle average without cold start
  (superseded 2026-12-17: with the 5.1 cold start, open point 2), scaling is `1 / sampling_rate`.
- **D5. HBEFA tables are never downloaded, committed or copied.** Four config keys without default name the files.
  The MATSim sample tables are refused by file name and content hash; a table whose rows repeat a lookup key is
  refused.
- **D6. Road type per link: a faithful port of MATSim's `OsmHbefaMapping`** with its class table committed
  (`osm_hbefa_road_classes.csv`). PROVISIONAL: the owner has not confirmed the method.
- **D7. Every lookup is checked before the Java run,** by replaying the contrib's lookup order on the key columns
  of the tables. The chain stops when a lookup has no answer. Two fallback bounds default to 0
  (`emissions_max_road_type_fallback_length_share`, `emissions_max_detailed_fallback_type_share`), so a fallback is
  accepted on purpose or not at all.
- **D8. The computation method has no default** (`emissions_computation_method`: `StopAndGoFraction` or
  `AverageSpeed`). PROVISIONAL until the owner chooses; until then every run names its method.
- **D9. Defaults set without the owner:** lookup behaviour `tryDetailedThenTechnologyAverageThenAverageTable`;
  table consistency check `consistent`; grid size 1000 m; coordinate system `EPSG:25832`; emitting network modes
  `car`, `truck`; fallback road type `URB/Local/50`; `handleHighAverageSpeeds` false.
- **D10. Totals come from the tool's per-vehicle-type file,** the after-24:00 share is reported, nothing is scaled
  a second time, and the events stage stops when `sampling_rate` differs from the rate the archive was simulated
  with. The summary writes into its stage directory only.
- **D11. Not in the production run list.** `configs/base_bs.yml`, `scripts/verify_braunschweig_inputs.py` and the
  README are not touched; the chain is requested explicitly with its own overlay.

## Rationale

- **D1, D2:** the contrib needs only standard events (checked in the pinned jar). Fixing vehicle types upstream
  would change the hashes of the fleet and simulation stages and invalidate the cached 100 % simulation; a view
  keeps every existing cache valid and the feature free of overlap with the fleet, freight and simulation work.
- **D3:** the tool writes CSV per vehicle type, network mode, link and grid, scales by the sample size, and is
  what SimWrapper's emissions dashboard reads. It is in the jar already (`application` module).
- **D5:** a run on the sample tables looks plausible and is meaningless (their values are altered on purpose), and
  they ship inside the run jar, so a path check alone would not stop it. The tool keys a table row without
  `Year`, `Gradient` and `Case` and silently keeps the later of two rows with one key.
- **D6:** the contrib class cannot run on this network (it reads the link attribute `type`; the network carries
  `osm:way:highway`). A port keeps the method traceable to a published implementation instead of inventing a
  mapping. On the 100 % model network every drivable link was mapped, none fell back (run manifest).
- **D7:** the tool has no lookup counter and stops with an exception at the first missing key, which on a full
  archive is hours into the events. Without the pre-check a fleet could also be answered entirely by the average
  table and nobody would see it.
- **D9:** the full lookup order is needed because `default_car` and `heavy_truck` are average types. The contrib's
  default consistency level `allCombinations` cannot hold for a detailed table with more than one vehicle
  category. 100 m, the tool's own grid default, ran out of an 8 GB heap on a 1 % archive; 1000 m finished; the
  raster cannot be switched off. The coordinates of the archive are EPSG:25832 values under MATSim's placeholder
  label `Atlantis`; the view puts the real name on config, network and schedule, because the tool fails when it
  has to transform from the placeholder (found by the wiring run).
- **D10:** the tool's total, per-link and grid files drop every emission from 24:00 on; the per-vehicle-type file
  does not. The tool already multiplies by `1 / sample size` and scales by whatever rate it is given.
- **D11:** the stages stay out of `docs/registry/dag/production.json` while no real table exists and sibling
  branches edit the shared files.

## Rejected alternatives

- **An own Java runner in the `braunschweig` module:** `matsim.runtime.eqasim.validate` hashes the whole Java
  tree; a new class rebuilds the jar and invalidates the 100 % simulation (ADR-0149).
- **Re-implementing the HBEFA lookup in Python:** it would duplicate a scientific model that then needs its own
  validation. Only the ORDER of the lookup is replayed, on key columns, to predict what the tool will do.
- **eqasim's tools as the primary path** (`org.eqasim.core.components.emissions`, read in `eqasim-java-bs` at
  ae6a10a): `RunComputeEmissionsEvents` writes the contrib's emission events (`output_emissions_events.xml.gz`)
  and no table, does not scale by the sample size, counts no fallback (an unknown road class gets
  `URB/Access/30` with a log line per link) and uses the average tables alone when no detailed table is named;
  `RunExportEmissionsNetwork` writes a shapefile with the coordinate system `epsg:2154` hard-coded. What they
  offer and this chain does not is listed under "Consequences"; the events tool became the optional
  per-vehicle stage of amendment C1.
- **Downloading tables like `eqasim-org/eqasim-france` (`data/hbefa/raw.py`):** that stage fetches the sample
  tables (read on 2026-11-26, not pinned to a commit).
- **Editing `braunschweig/synthesis/vehicles/hbefa.py`** to rename the three technology names: it would change the
  fleet stage's hash; `technology_names.csv` translates them in the view.
- **A pre-check per dimension** (vehicle keys and road types separately): the tool falls back per full key and
  component, so only a joint replay predicts it.
- **Skipping quietly when the archive is missing,** as the dashboards do: the emissions stages are requested
  explicitly, so a missing archive raises.

## Consequences

- No emission value exists yet. The chain is proven to be wired on a real archive with the sample tables (run
  manifest); a result needs licensed tables.
- A new simulation under the same `output_path` re-runs the chain (archive identity in the `inputs` token). After
  an invocation that also ran the simulation, the next invocation re-runs the chain once.
- The first run on real tables will probably need the type bound of D7 raised or the fleet's technology and
  concept names aligned with the tables: whether the fleet's emission concepts (`PC P-Hybrid`, `PC PHEV petrol`,
  `PC BEV`) match real tables is UNVERIFIED.
- ASSUMPTION, unverified, set by the implementing session: `petrol (hybrid)` -> `petrol (4S)`
  (`technology_names.csv`), because the contrib has no hybrid technology id. The wiring run showed that this
  choice decides which table level answers the hybrids; real tables must confirm or replace it.
- What eqasim's tools offer and this chain does not: (a) the emission events themselves, per vehicle, link and
  time, from which any aggregation can be made later (by person, trip or hour) without the 24:00 cut-off and
  without the raster the MATSim tool always builds; (b) the contrib's own `OsmHbefaMapping` class instead of a
  port, by copying `osm:way:highway` into the link attribute `type` in memory. The two mappings differ for
  ramps: eqasim sends every `*_link` class to `unclassified` (classed by speed), the port keeps the contrib's
  own reading (`motorway_link` is a motorway). Same in both: consistency level `consistent`, the full lookup
  order, vehicle description from the engine information, abort on a vehicle without type. Tried on
  2026-11-27 (run manifest `emissions-events-tool-wiring-1pct-2026-11-27`, sample tables, issue #692): the
  events tool runs on the view once its input paths are overridden; its output repeats every event of the
  run next to the emission events and is many times the size of the events file; the two road-type rules
  differ on most ramp links and nowhere else, and those links carry a few percent of the vehicle-km. The
  manifest holds the counts.
- Three modules replay contrib behaviour and must be re-checked on a MATSim version change
  (`docs/codebase/notes/post-run-emissions.md`).

## Open points (owner)

1. DECIDED (owner, 2026-11-26): HBEFA 5.1. Licence acquired 2026-12-07 (data record `hbefa_emission_factors`). See "Amendment 2026-11-26".
2. DECIDED (owner, 2026-12-17): `heavy_truck` gets the cold-start factors of HBEFA 5.1; this replaces "without cold
   start" in D4, which rested on HBEFA up to 4.2 having none. The 5.1 cold export holds heavy-goods-vehicle rows for all
   26 parking and distance classes (vehicle-category export of 2026-12-17), and the converted cold average
   table answers all 26 lookups for them (run manifest `emissions-hbefa51-cold-conversion-2026-12-17`). Known
   limits: the cut-off beyond 2 km and false cold starts at the cordon (B5).
3. Confirmation of the road-type method (D6). The model network's free speeds are not legal limits everywhere, so
   on many links the speed band comes from the clamp. Measured cause: amendment, A4. The owner asked on
   2026-11-27 for the OSM speed tags per way as the basis of a possible second rule (measured: A4); D6 itself
   is still not confirmed, and no second rule is specified.
4. `StopAndGoFraction` against `AverageSpeed` (D8); to be compared on real tables. Neither method is validated
   against measured emissions (amendment, A5).

## Amendment 2026-11-26: version decision and findings of the method review

Read-only review of the contrib source (matsim-libs `main` 5499e50b), the HBEFA documents and the literature.
No code changed. No emission value exists; nothing below is a validation.

- **A1. Version (owner): HBEFA 5.1.** Facts behind it: the 5.1 application offers only 4.2 besides 5.1, "for
  comparison or pure informative purposes"; versions up to 4.x are Access applications for which the HBEFA site
  refers to INFRAS (`HBEFA51_help_en.pdf`, 20 Oct 2025; hbefa.net/en/software). Consequence: a 5.1 export does
  not fit the contrib's reader as it is (D3). The help file lists other column names (`Pollutant`, `Vehicle
  category`, no `EFA_weighted`), cold-start factors on a continuous grid of parking time, temperature and trip
  distance instead of the 4.x classes, and does not document the separator, the database column names or the
  text form of a traffic situation. The conversion belongs to `braunschweig.data.hbefa` (Python) and can only
  be specified on a licensed export; slice 8 starts as a format test. UNVERIFIED: that the reader of the pinned
  jar accepts converted 5.1 tables.
- **A2. Exports must be weighted.** Unweighted sub-segment factors are valid for 50,000 km cumulative mileage
  and 20 °C, without the mileage correction (HBEFA help files 4.1 and 5.1, update documentation 5.1). A table by
  emission concept must therefore be a weighted export for the reference year. The reference year is an open
  owner choice.
- **A3. Heavy-vehicle cold start exists from 5.1 on** ("HBEFA provides cold start emissions for HDV for the
  first time in the version 5.1", update documentation v1.1; 4.1: passenger cars and light duty vehicles only;
  the 4.2 update documentation is silent). The contrib already looks the rows up, so no Java change is needed
  to use them.
- **A4. The network carries no speed limit.** No link of the 100 % network (`prod100_20260925`) has
  `allowed_speed` or an OSM `maxspeed` attribute (attribute names counted on the archive network; D6 report:
  `speed_from_allowed_speed_links` 0 of 214,807). pt2matsim 22.3 sets the freespeed to the OSM `maxspeed` tag
  when one exists and to a class default otherwise (residential 15 km/h, tertiary 25 km/h; defaults read on
  `master`), and does not keep the tag. A low class default distorts the level of service under both
  computation methods. `osm:way:id` is on every link, so a side table from the OSM extract is possible without
  changing the network. Measured afterwards (run manifest `emissions-road-type-parity-2026-11-26`): about a
  quarter of the links usable by car or truck sit on a class default that cannot be a signed limit (15 or
  25 km/h); the exact figures and the upper bound for the other classes are in the manifest. Read back from
  the OSM extract by way id on 2026-11-27 (run manifest `emissions-osm-maxspeed-2026-11-27`): the tag was
  found for every usable link; about two thirds of them come from a way with a numeric `maxspeed`, about a
  third from a way without the tag, and nearly every link on a class default is one of the latter. The
  manifest holds the exact counts, which replace the upper bound.
- **A5. Evidence on the two methods.** `StopAndGoFraction` rests on one test road (304 m, NOx, Euro 3,
  compared with the model PHEM, figures only; Hülsmann et al. 2011, VSP working paper 10-15). `AverageSpeed`
  became the contrib default in commit 1630a309cd (2020) without a documented reason; the 2011 "average speed"
  variant interpolated between levels of service, today's picks one. No comparison of the two after 2011 and no
  MATSim study validated against measured emissions were found. D8 (no default) stands.
- **A6. Own Java code, reason corrected.** The rejected alternative above holds for a class INSIDE the fork
  (`eqasim-java-bs`), whose source digest decides the pipeline jar. A separate jar with own classes only,
  compiled against the pipeline jar, would not touch that digest. It stays rejected for now for other reasons:
  the workflows and `environment.yml` provide no Java, so the code would run on neither CI platform while the
  port is tested on both; it could replace the road-type port only, because the contrib's factor lookup is
  private (`WarmEmissionAnalysisModule.getEf`); and a second mapping after the UBA guideline (UBA Texte
  108/2025) is our own method in any case. A separate jar is the vehicle if a Java-only need arises.
- **A7. Follow-up work, not implemented.** (a) Prove the port equal to the contrib's `OsmHbefaMapping` on every
  link of the 100 % network, per jar version, and bind the proof to the jar: the stage refuses a jar without
  one. (b) Long term, what belongs in Java goes to matsim-libs (a road-type option in `AirPollutionAnalysis`
  reading a named OSM attribute, lookup statistics, a 5.1 reader), which would shrink the three replay modules
  without an own build. State of (a): the proof itself is done for the contrib version of the current pipeline
  jars (run manifest `emissions-road-type-parity-2026-11-26`: same road type on every link usable by car or
  truck of the 100 % network; the two sides differ only on transit-only links without an OSM class, which no
  emitting vehicle uses). The binding is implemented: `braunschweig.emissions.events` compares the class
  files of the pipeline jar that decide the original's result with the committed proof record and refuses
  any other jar, without a switch (`braunschweig/emissions/road_type_proof.py`); the proven cases are a test
  of the port. A second network with other OSM classes or speeds would extend the cases, not replace the
  check.

## Amendment 2026-12-08: converting HBEFA 5.1 exports (warm tables)

Measured on two licensed 5.1 exports by the owner (application "HBEFA 5.1.010"; local, never committed): a
comma-separated table with "speaking" column titles, one row per pollutant x traffic situation x sub-segment,
`Weight` = share of the sub-segment in the vehicle-km of its vehicle category in that traffic situation (sums to 1
per category, pollutant and situation on all 6 categories x 175 urban situations). The `Traffic situation` text
already carries the contrib's level-of-service suffixes (`Satur.`, `St+Go`, `St+Go2`); only the extra column
`Level of service` spells them out. Pollutants renamed against 4.x: `EC` (MJ/vehkm) = `FC_MJ`, `PM10-ex` = `PM`.

- **B1. Reference year 2024 (owner, 2026-12-08).** Reverse by exporting another year; the converter takes any one
  year per file and refuses a mixed file.
- **B2. Conversion in Python, `braunschweig/emissions/hbefa51.py` (implementing session).** It writes the warm
  average and warm detailed tables in the contrib layout from one weighted 5.1 export at sub-segment level. The
  average table is the `Weight`-weighted mean of the sub-segments; checked 2026-12-10 against HBEFA's own export at
  vehicle-category level: equal on all 22,050 values up to a relative 1.7e-08 (run manifest
  emissions-hbefa51-all-pollutants-2026-12-10). A1 placed the conversion in `braunschweig.data.hbefa`; it
  sits next to the other emissions modules instead, because it is a one-off tool run by the licence holder, not a
  stage, and the stage keeps reading finished tables.
- **B3. Plug-in hybrids and bifuel cars: both energies weighted by their share of the vehicle-km (owner,
  2026-12-08).** 5.1 writes one sub-segment per energy (`_(El)`, `_(P)`, `_(CNG)`); a contrib vehicle type has
  one key. The `Weight`-weighted mean keeps the vehicle-km totals exact. Alternative rejected by the owner: the
  combustion row only (would overstate the emissions of plug-in hybrids).
- **B4. A committed crosswalk from the fleet's concepts to 5.1 sub-segments (owner chose a crosswalk table,
  2026-12-08; its rows were set by the implementing session).** `braunschweig/emissions/hbefa51_crosswalk.csv`:
  each fleet (technology, concept) gets the weighted mean of the 5.1 sub-segments it names, with a status per row.
  Rows marked `ASSUMPTION_unverified`: Euro-6c is put with Euro-6ab (the fleet has no 6c); the fleet's petrol full
  hybrid (`PC P-Hybrid`, 5.1 has no petrol full-hybrid car) gets the petrol Euro-6 mean; diesel Euro-0 gets diesel
  Euro-1 and CNG Euro-0 to 3 get CNG Euro-4 (5.1 has no older concepts); `PC Fuel Cell` has no 5.1 data and gets
  no detailed row: an archive with a fuel-cell car is refused by the pre-check of `braunschweig.emissions.inputs`
  (default `emissions_max_detailed_fallback_type_share` 0) unless that share is raised deliberately, and the
  type then gets the average table. The 100 % archive `prod100_20260925` has no fuel-cell type. 5.1 has no size class for
  passenger cars: small, medium and large get the same factors. A test keeps the crosswalk complete for every
  (powertrain, Euro class) the vehicle stage can write. Reverse a row by editing the table.
- **B5. Extending the contrib for 5.1 (owner question, 2026-12-08), assessment of the implementing session.** The
  warm conversion loses nothing that changes a result: the energy weighting is exact for totals, the gradient is
  0 % in 4.x tables as well (the converter refuses any other gradient), and Braunschweig is flat. Where a contrib change could matter is the cold start (A1:
  5.1 describes a continuous grid of parking time, temperature and trip distance; the contrib reads 13 parking
  classes x 2 distances at one temperature). Per A6 and A7(b), any Java goes upstream to matsim-libs (issue
  matsim-org/matsim-libs#4115 asks for HBEFA version handling) or into a separate jar, never into the fork that
  decides the pipeline jar.
  ANSWERED (implementing session, 2026-12-18; run manifest `emissions-hbefa51-cold-conversion-2026-12-17`):
  - **No contrib change is needed to read 5.1.** HBEFA 5.1 offers exactly the 26 patterns the contrib looks up
    (`TØ,0-1h,0-1km` .. `TØ,>12h,1-2km`); the temperature part is one value (the average), which the contrib
    ignores anyway.
  - **What the contrib loses: the excess beyond 2 km.** It emits the 0-1km factor at the start and the 1-2km
    factor minus it after 1 km, and nothing more. Measured on HBEFA's patterns 211-215 (average parking time,
    trip length up to >20 km): cars keep 97-99 % of the full excess for CO and HC, 82 % for NOx, 49 % for CO2;
    heavy goods vehicles keep 27-63 % (NOx 36 %, CO2 33 %). Against hot emissions of the same trip this is a
    few percent for cars (NOx 1.9 %, CO2 2.4 % of a 10 km trip) and large for heavy goods vehicles (NOx 28 %
    of a 10 km trip); HBEFA values, the hot factor a plain urban mean, the trip lengths illustrative.
  - **Decision: no Java now; the 2 km cut-off stays and is stated.** Reason: for cars the loss is small; for
    heavy trucks the larger error is the false cold start at the cordon (through and in-commuting trucks enter
    the model warm but are first seen there and get the >12 h factor), and extending the cold start beyond
    2 km would multiply exactly those starts. Order of work: count cordon starts on the first real run;
    correct them; only then, if real heavy-truck starts carry a material share, correct beyond 2 km, preferably
    as a post-run Python step on the cold-start events rather than in Java. HBEFA has no parking x distance grid
    beyond 2 km at average temperature, so such a correction would scale the 1-2km factor by the
    trip-length ratio of patterns 211-215: an assumption to be stated. The shares above are at average parking
    time; at +10 °C after more than 12 h of parking (the class a first departure gets) the contrib keeps a
    little less (car NOx 79 % instead of 82 %, heavy goods vehicle NOx 29 % instead of 36 %), which does not
    change the decision. Reverse by opening that work earlier.
- **Still open** (cold-start conversion done 2026-12-17/18, B7):
  `CO2(total)`, `NO2` and PM2.5 (missing in the first exports; the `AirPollutionAnalysis` raster needs
  `CO2_TOTAL`; done 2026-12-10, see B6); the 5.1 name pair `PM10-nx` = `PM (non-exhaust)` is unverified until the list "Pollutant
  definitions" is read (the client's local parameter list names `PM10-nx` "PM10 (non-exhaust, total)"); the
  export header showed the user role "(public)", to be checked against the licence account.
- **B6. Which pollutants are converted (implementing session, 2026-12-10).** An export with every 5.1 pollutant
  (47) holds 23 the contrib has a component for; 21 of them are converted, `Pb` and `SO2` are left out (below).
  `hbefa51_pollutants.csv` lists all 47 with a status. Converted:
  the 12 of B2 plus `CO2(total)`, `NO2`, `NH3`, `Benzene`, PM2.5 exhaust and non-exhaust, black carbon exhaust and
  non-exhaust, and exhaust particle number (`PN23-ex` -> `PN`, ASSUMPTION_unverified like the PM2.5 pair). Left
  out and counted in the report: `not_in_contrib` (cadmium and zinc, the aldehydes `HCHO` and `CH3CHO`, `HNCO`,
  `HNO2`, toluene, xylene, positive wheel energy, non-exhaust particle number `PN23-nx`, and the
  tyre/brake/road/resuspension split of non-exhaust PM and PN, whose PM sums `PM10-nx`/`PM2.5-nx` are converted) and `incomplete_in_export` (`Pb`, `SO2`: no row for the CNG, LNG and LPG sub-segments, so a
  vehicle-category average would be wrong). Reverse a row by changing its status once the contrib or the export
  covers it. The tool writes `FC_MJ` in MJ and `PN` as a particle count, not in grams; the summary stage
  states the unit per pollutant in its columns `unit_total` and `unit_per_vehicle_km` (`totals.COMPONENT_BASE_UNITS`;
  the outputs are described in the stage record `braunschweig.emissions.summary` and in
  `docs/features/post-run-emissions.md`, "Outputs and units").

- **B7. Cold-start conversion and technology-average rows (implementing session, 2026-12-17/18).**
  `convert_cold` converts a 5.1 start-emission export (per start, sub-segment level, weighted, the 26 patterns
  of B5, one temperature) the same way as the warm one; an export that leaves one of the 26 lookups open, mixes
  temperatures or holds another pattern is refused, because the tool stops at a lookup without a row.
  Negative NOx and NO2 cold factors of some concepts are kept (HBEFA behaviour). Both detailed tables also get
  one row per crosswalk technology with size class and concept `average`: the Weight-weighted mean over the
  union of the sub-segments of the technology's fleet concepts, each counted once. Reason: the consistency
  checker of the pinned jar (read from the bytecode of `HbefaConsistencyChecker`) stops the run under
  `tryDetailedThenTechnologyAverageElseAbort` and `tryDetailedThenTechnologyAverageThenAverageTable` (our
  default) when the `SizeClasse` or `EmConcept` column of either detailed table holds no `average`; it checks
  presence, not coverage. Side effect: a type whose concept has no row now gets its technology average
  before the vehicle-category average table (the pre-check still counts it as a fallback). The rows equal
  HBEFA's own technology aggregation (relative difference at most 5.5e-08, run manifest
  `emissions-hbefa51-cold-conversion-2026-12-17`). Not reversible on its own: without the rows the checker
  stops every run under the lookup the average-table types `default_car` and `heavy_truck` need, the checker
  stays on (ADR-0251), and the optional events stage fixes it to `consistent` (C4a). Drop the rows only
  together with a new decision on lookup behaviour and checker.
- **B8. Category-average rows and the speed table of `AverageSpeed` (implementing session, 2026-12-18).** The
  first real run (run manifest `emissions-hbefa51-first-run-prod100-cold-2026-12-18`) stopped three minutes
  into `AverageSpeed` at the first heavy truck, while `StopAndGoFraction` on the same tables ran through.
  Read from the bytecode of emissions-2026.0-2026w12: whenever a detailed warm table is loaded (every lookup
  behaviour but `directlyTryAverageTable`), `EmissionModule.createLookupTables` builds the traffic-speed
  table of `AverageSpeed` from that table alone, keyed by vehicle category and road type, and
  `WarmEmissionAnalysisModule.getTrafficSituation` throws when the vehicle's category has no `FREEFLOW`
  speed there, before any factor lookup and its fallback to the average table. Our detailed tables held
  passenger cars only. `StopAndGoFraction` reads its speeds from the factor the lookup finds and is not
  affected. Decision: the converter repeats the average-table rows of every other category (heavy goods
  vehicle, light commercial vehicle, coach, urban bus; motorcycle warm only) in both detailed tables with
  technology, size class and concept `average`; their values equal the average table's, so a lookup
  answered there gives what the average table gives (proven on the real tables: the detailed tables without
  the new rows are byte-identical to the old ones, all 20,247 new rows equal their average-table row). The
  pre-check (D7) now replays the speed-table source under `AverageSpeed` and refuses a type whose category
  lacks a free-flow speed on a drivable road type, so the gap stops the chain in the input stage instead of
  in Java. Known property kept: the speed table holds one speed per (category, road type, situation), the
  last row the tool reads; for passenger cars that is one arbitrary sub-segment or technology row. Measured
  spread of the speeds over all car rows of a cell: median 0.16 %, at most 2.1 % for the heavy, saturated
  and stop-and-go speeds that set the thresholds, 10.6 % for one free-flow cell (`URB/Local/50`). Side effect
  (end review 2026-12-19): under `onlyTryDetailedElseAbort` and `tryDetailedThenTechnologyAverageElseAbort` the
  average types `heavy_truck` and alike, which aborted before, are now answered at level `detailed` with the
  average-table values; the default behaviour gives the same numbers as before. Reverse by
  dropping the rows only together with `directlyTryAverageTable` or without `AverageSpeed`.
- **B9. Correcting the false cold starts at the cordon (owner chose option A, 2026-12-18; method by the
  implementing session after outside review).** The scenario is cut out of a larger region; a vehicle that
  enters from outside (car after an `outside` activity, freight truck whose `freight_start` lies on the cordon,
  `trip_type` incoming or transit) arrives warm, but the contrib gives every first departure of a vehicle the
  longest parking class. On the first real run these are 53,952 car and 40,413 truck first departures (of
  621,447 and 56,353). Decision: `braunschweig.emissions.summary` subtracts, after the run, exactly what the
  tool emitted for them (`braunschweig/emissions/cordon_cold_starts.py`, config key
  `emissions_cordon_cold_start_correction`, default on; the activity type, the freight start type and the
  cordon trip types are config keys). Replayed from the bytecode of `ColdEmissionHandler`
  (emissions-2026.0-2026w12): a first departure has parking 43,200 s, class 13 (">12h"); part 1 is the
  0-1km factor on the departure link at departure; part 2, the 1-2km factor minus the 0-1km factor, falls on
  the link being left when the summed length of the links left (departure link first, arrival link never)
  first exceeds 1,000 m (strictly); each component is looked up on its own in the order of D7; all values are
  scaled by 1 / sample size. Routes come from `output_experienced_plans.xml.gz` (matched by person, departure
  time and start link); the time of part 2, which no output holds, is approximated by the share of the leg
  distance driven, and decides only whether part 2 lies before 24:00 (per-link file and day total) or after
  (per-vehicle-type file only). The tool's files stay untouched; corrected copies of the per-link and
  per-vehicle-type files are written by the summary, its totals are the corrected ones, the uncorrected totals
  stay beside them, and `braunschweig.indicators.climate` reads the corrected copies when the summary names
  them. Guards: changed cold tables (sha256 against the inputs stage), a cordon vehicle without type, a
  component without factor, a link or row the tool did not write, more taken than the tool wrote, more than
  1 % of the cordon departures without a route or with a route that does not match its leg, more than 1 % of
  the first departures without a preceding activity or (freight) without a trip type, and a subtraction taken
  from the rows of the written per-link file that does not add up to the before-24:00 subtraction all raise.
  The events stage's other files (per network mode, per-link per metre, grids) stay uncorrected. ASSUMPTIONS: every cordon first departure is warm (a through truck has
  driven for long; an in-commuting car from 10-40 km away too); later departures after an `outside` activity
  (78,877 car departures: the vehicle left the area and came back) keep the parking time the tool computed
  from the stay outside. Rejected: injecting a short stop before the cordon departure (the 0-1 h class still
  keeps 25-56 % of the >12 h factor), zero-cold twin vehicle types (doubles every table key), placing part 2
  on the departure link (outside review: the link is known exactly from the route). Numbers per method: run
  manifest `emissions-hbefa51-first-run-prod100-cold-2026-12-18`. Reverse by setting the key to false; the
  summary is then byte-identical to the stage before B9.
  **Negative per-link values (same session, not asked).** HBEFA 5.1's negative cold-start excess (B7) makes a
  few links of the tool's per-link file negative (first run: NOx on 8 links, -0.21 g of 13,032 kg; NO2 on 31
  links); the climate stage refused any negative value and so lost CI14 for NOx and NO2. Now negatives are kept
  (no clipping, which would change totals and hide the HBEFA behaviour), counted and reported, and raise only
  above a share of the pollutant's per-link total (`indicators_max_negative_link_share` and, for the corrected
  copy, `emissions_max_negative_link_share`, default 1e-6). Reverse by setting the bound to 0.
  **Step 2, the excess beyond 2 km (B5), is not built (owner, 2026-12-21).** Sized on the first run (run
  manifest `emissions-hbefa51-first-run-prod100-cold-2026-12-18`): trucks about 309 kg NOx/day (about 8 % of
  the corrected heavy-truck NOx), cars 73-130 kg NOx/day (about 0.8-1.4 %). Reasons: HBEFA 5.1 has no 4-5 km
  class at average temperature (patterns 211-215), so the excess beyond 2 km rests on an extrapolation with
  three assumptions (vehicle-category average, the +10 °C ratio, linear between 4-5 km and >20 km); scaling
  negative NOx/NO2 factors by a trip-length ratio is not defensible as it stands; and later departures after
  `outside` would have to be excluded (outside review, 2026-12-18). A number that looks more precise than its
  basis is worse than a named gap. Consequence: the contrib's 2 km cut-off stays a stated limitation of every
  emission result; truck cold-start NOx is understated, in the order of up to about 8 % of the heavy-truck NOx
  (estimate, not a bound). Reverse when truck NOx becomes central to a result (e.g. hotspots at logistics
  sites) or HBEFA offers trip-length classes beyond 2 km: then build it as its own post-run step beside B9,
  with its own switch.

## Amendment 2026-12-08: optional stage for the emission events (#692)

- **C1. eqasim's events tool becomes an optional stage, off by default (owner, issue #692).**
  `braunschweig.emissions.vehicle_link_events` runs `org.eqasim.core.components.emissions.RunComputeEmissionsEvents`
  from the pipeline jar on the view of `braunschweig.emissions.inputs`, with the input overrides of run manifest
  `emissions-events-tool-wiring-1pct-2026-11-27`, and writes into its own stage directory (the run's events are
  linked there because the tool reads them from its output directory). No run list names it and no stage
  depends on it, so the OFF path changes nothing (a test pins it). It complements, not replaces,
  `braunschweig.emissions.events`: the primary path stays the MATSim tool and the summary.
- **C2. The file is kept as the tool writes it, no filter (owner, 2026-12-04, issue #692).** A filter that keeps
  only the emission events saved about 11 % on the 1 % archive (run manifest
  `emissions-events-named-pipe-1pct-2026-12-04`) and would add a reader that can block.
- **C3. The road-type difference is accepted and stated, not corrected (owner, 2026-12-04, issue #692).** The
  tool applies the contrib's `OsmHbefaMapping` after sending every `*_link` class to `unclassified`, so it types
  most ramp links differently from `braunschweig.emissions.events` (counts and vehicle-km: run manifest
  `emissions-events-tool-wiring-1pct-2026-11-27`); links on the port's fallback road type differ too (no class:
  `unclassified` by speed; unknown class: `URB/Access/30`). The contrib part is pinned: the stage runs only on
  the jar whose `OsmHbefaMapping` is the proven one (A7). The eqasim part (`*_link` pre-rule,
  `SafeOsmHbefaMapping`) is recorded, not pinned (implementing session): no proof record of those class files
  exists, so the report holds the sha256 of the jar and of every class file of
  `org.eqasim.core.components.emissions`. Reverse by adding such a proof record and refusing other digests.
- **C4. How the events differ from the existing totals, stated in the stage report:** SAMPLE counts, not scaled
  by 1 / sample size; not cut at 24:00; the road types above; the pre-check of `braunschweig.emissions.inputs`
  covers the view's road types, not the tool's `unclassified` ramps, so a missing key on a ramp ends the tool
  inside the events. The size of the file on a 100 % archive and with 5.1 tables is not measured.
- **C4a. Settings the tool fixes in code (implementing session, review of #738).** `RunComputeEmissionsEvents`
  (eqasim-java-bs ae6a10a) sets the consistency level to `consistent` and the lookup to
  `tryDetailedThenTechnologyAverageThenAverageTable` (both detailed tables named) or `directlyTryAverageTable`,
  after reading the config. The stage refuses a configured `emissions_lookup_behavior` or
  `emissions_table_consistency_check` that differs, and a single detailed table, because the pre-check of
  `braunschweig.emissions.inputs` and the report would otherwise describe another lookup than the file holds.
  Reverse by recording the tool's values in the report instead of refusing.
- **C5. Stage name `braunschweig.emissions.vehicle_link_events` (implementing session):**
  `braunschweig.emissions.events` is taken by the MATSim tool. Reverse by renaming the module and its record.

## Amendment 2027-01-01: speeds and turn lanes of the run

Since OSM road enrichment (feature record `osm_road_enrichment`) a run has free speeds that change during the day and
links with turn lanes. The chain stopped on every such run. Causes, each read in the MATSim source and checked in the
pinned jar, measurements in run manifest `emissions-network-changes-1pct-2027-01-01`. All decisions below were set by the
implementing session; the owner's requirement was that emissions use the speeds of the run.

- **E1. Causes.** (a) The archived config names the run's INPUT files for change events and lanes; the view did not hold
  them, and MATSim loads a named lanes file even when lanes are switched off. (b) `AirPollutionAnalysis` overrides the
  network path with the first file, in directory order, whose name holds `_network` or `.network`
  (`ApplicationUtils.matchInput`); a change file named `<prefix>_network_changes.xml.gz` was read as the network. The
  simulation does not search by name, so it loads the same file without error. (c) The contrib divides the full link length
  by the time between two events. On a link with turn lanes a parking vehicle leaves the traffic at the end of the link's
  first lane, so the quotient exceeds the free speed and the tool aborts. The changed speeds did not cause that
  abort: in the measured run all of them lower the free speed.
- **E2. Every other speed of a link becomes a twin link in the view.** The contrib reads `Link.getFreespeed()` without a
  time, also with the change events loaded, so a car at 30 km/h in a 30 km/h period would silently count as held up by
  traffic. The twin has the free speed and the road type of the period; a drive belongs to it when the vehicle entered the
  link in the period, because the simulation fixes the travel time of a link without turn lanes at the entry. Results are
  added back to the link of the run. Consequence: for a run with speed changes the view holds a copy of the events instead
  of a link.
  **Limit, depending on the computation method (D8).** `StopAndGoFraction` measures a drive against the free speed of the
  twin, so it no longer counts as held up. `AverageSpeed` is handed the free speed but never reads it; it compares the
  average speed with the table speeds of the ROAD TYPE. The road type has a lowest speed per road class (D6: a secondary
  road at 30 km/h stays `URB/Distr/50`), so there the twin often changes nothing and the drive is still priced as on the
  faster road. For the same reason the free-flow factor under `StopAndGoFraction` stays that of the faster road. Both
  hold for every slow link of the network, not only for speed periods. The inputs stage counts such twins and the drives on them
  (run manifest: how many) and warns under `AverageSpeed`. Only another road-type method (open point 3) would remove it.
- **E3. A vehicle that parks on a link with turn lanes is priced at free flow on the whole link.** ASSUMPTION; it is what
  the tool's own cap computes. For a run with speed changes or turn lanes the stage compares every drive with its free
  speed before the Java run and switches the cap on for these arrivals and for one more expected case: on a link with
  turn lanes the simulation reads the free speed again at every lane, so a drive across a rise of the free speed may be
  faster than at its entry. It is accepted up to the highest free speed between entry and exit; ASSUMPTION: priced at free
  flow of the speed at the entry. The opposite case, a fall of the free speed during such a drive, gets a small
  stop-and-go share and is not counted. Any other excess stops the stage unless `emissions_handle_high_average_speeds` accepts it. This narrows D9: false still refuses every unexplained
  excess. A run with neither is not read in advance; there the tool itself stops, as before. The reports name the cap the
  tool used (`run_speeds.tool_caps_high_average_speeds`) beside the configured setting.

Rejected: switching speed changes and lanes off in the view (wrong speeds, no message); only adding the two files (the
tool then runs and ignores the changed speeds); `handleHighAverageSpeeds` for all drives (would hide events that do not
belong to the network); a contrib with time-dependent speeds (Java, rebuilds the pipeline jar, see "Rejected
alternatives"; upstream is the place for it, A7(b)).

## Evidence

- Run manifest `docs/runs/emissions-network-changes-1pct-2027-01-01.yml` (the chain on a run with speed changes, turn lanes
  and shared cars).
- Run manifest `docs/runs/emissions-road-type-parity-2026-11-26.yml` (port against the contrib's
  `OsmHbefaMapping` link by link; links on a pt2matsim class default).
- Run manifest `docs/runs/emissions-osm-maxspeed-2026-11-27.yml` (OSM `maxspeed` tag of the way behind each
  usable link of the 100 % network).

- Commits on `feature/i688-emissions`: e3349655, 65f817cc, efb51c91, ae15bc46, 7e81924d, ca9e53af, 1eaf4c47 and
  the two review and wiring fixes that follow them.
- Run manifest `docs/runs/emissions-wiring-1pct-2026-11-26.yml` (wiring proof on the sample tables; tool call,
  Java version, the 24:00 cut-off, grid memory, vehicle-km by vehicle type on three archives, road-type coverage
  of the 100 % network).
- Tests: `tests/test_emissions_*.py`, `tests/test_data_hbefa_stage.py`.
- Contrib behaviour: matsim-libs `main` source read on 2026-11-26; enum values and string constants compared with
  `javap` against the pinned `2026.0-2026w12` run jar. The upstream tag of that version is not on GitHub.
- Issue #688 and its comment of 2026-11-26 (wiring test and vehicle-km).
