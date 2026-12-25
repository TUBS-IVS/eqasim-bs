# ADR-0297 · 2026-12-21 · GRAL pilot: traffic NOx concentration and home exposure by person group, post-run

- **Status:** active (owner decision of 2026-12-25: go ahead as recommended). No run on real emissions exists yet.
- **Who decided what:** written by Claude from the GRAL trial (2026-12-14 to 2026-12-21) and the emission
  chain (#688). Felix Petre accepted the recommendations on 2026-12-25: priority of #760 (O1), GRAL (O2), the
  domain (P1), the flow-field cap (P5) and the run server for the computation. Lasse Bienzeisler has not been
  asked about the model; the pull request puts it before him. Items marked **PROPOSED** below were accepted with
  the record as a whole, not one by one; each says how to reverse it.
- **Numbering:** drafted as ADR-0274, then ADR-0288, then ADR-0293; renumbered each time that id was taken on `main`.
  ADR-0297 was free on 2026-12-25 on all branches and open pull requests (0295 and 0296 are taken by #890 and #892).
- **Issue:** #760. Builds on ADR-0209 (post-run emissions) and ADR-0221 (indicator catalogue, CI09).
- **Numbers:** runtimes and sizes are MEASURED in the trial on a laptop with synthetic inputs and
  placeholder emissions, or ASSUMED extrapolations, as marked. No concentration from the trial is stated:
  its emissions were placeholders.

## Context

- The emission chain is done (#688 closed, #850 merged): HBEFA 5.1 on the 100 % archive
  `prod100_cold_20261205`, both computation methods (StopAndGoFraction and AverageSpeed; ADR-0209 D8 is
  open). Run manifest `emissions-hbefa51-first-run-prod100-cold-2026-12-18`.
- Emissions are not concentrations. Catalogue entry CI09 (traffic NO2/PM2.5 concentration) is
  `not_in_phase_1` until this issue's ADR fixes the model.
- **What the chain hands over.** The corrected per-link file of `braunschweig.emissions.summary`
  (`files["per_link"]`) holds one value per link and pollutant for the day up to 24:00. Only this file and
  the per-vehicle-type file carry the cordon cold-start correction (ADR-0209 B9). The events stage's grids,
  per-metre and per-mode files are uncorrected (NOx -3.1 % on the 100 % run) and must not be used.
  MATSim's `AirPollutionAnalysis` resolves time only on its raster, never per link (READ, matsim-libs
  source of the class, 2026-12-21). The optional stage `braunschweig.emissions.vehicle_link_events`
  (ADR-0209 C1) writes one emission event per vehicle, link and time, but runs eqasim's own tool: it types
  `*_link` roads as `unclassified` and unknown classes as `URB/Access/30`, and it applies no cordon
  correction. Per-link HOURLY emissions therefore exist in no file yet.
- **What the GRAL trial showed** (local note `notes_E2_gral_trial.md`, comments on #760 of 2026-12-14 and
  2026-12-21):
  - GRAL V26.01 (GPL-3.0, .NET) runs headless from plain text files. It exits with code 0 after a fatal
    input error and waits for a key unless `nokeystroke` is given.
  - Emission rates are constant per source within a run; time variation exists per source group only, at
    most 99 groups (MEASURED: 120 abort). Exact per-link hourly emissions = 24 source groups (one per hour of
    day), at about 24 times the particles for the same statistical error.
  - Cost per weather situation on 4 km2, 8 laptop threads (MEASURED, machine idle): no buildings 25 to 44 s;
    6 buildings at a 5 m flow grid 65 to 124 s; at 2 m 372 s and 3.8 GB.
  - Stored flow fields (`.gff`) cut the flow time from 93 to 427 s to 1 to 2.5 s per situation. Every
    further emission set on the same weather catalogue pays the dispersion only.
  - At the default cap of 500 iterations no building flow field met GRAL's own stop criterion. The authors
    recommend that cap and state that the model was validated with it (Recommendation guide 21.09; GUI
    manual V26.01). Their VDI 3783-9 compliance cases ran to convergence.
- Observed context, not a reference: Braunschweig has two continuous stations (DENI075 traffic,
  DENI011 background). Their annual means are in the LÜN annual report 2024, which is not committed.

## Decision

A pilot on a city-core domain, post-run and read-only on the archive, requested explicitly and off by
default (same contract as ADR-0209 and ADR-0221). Python stages only; no Java. GRAL is an external program
behind one interface: line sources in, concentration field out.

### Owner decisions

- **O1. Priority of #760 (decided 2026-12-25: go).** The pilot is post-simulation work (Felix's side) and takes about two to
  three weeks of session time plus run-server time (ASSUMED). It competes with the open
  post-sim work (AUSWERTUNG #842, MS2.1 indicators).
- **O2. Model (decided 2026-12-25: GRAL).** It is the only open, maintained,
  building-resolving model with a published city-wide evaluation (Berchet et al. 2017, Zurich) and it ran
  scripted in the trial. Alternatives: SIRANE (eqasim precedent, Tirico et al. 2026 in Lyon; closed, licence
  on request), MUNICH (no licence file in its repository), a Gaussian line-source screening (no street
  canyons, where the highest concentrations are), PALM-4U (a reference model, not a pipeline stage).
- **O3. Emission computation method (OWNER, ADR-0209 D8). Proposed: does not block the pilot.** Both
  methods are computed. The pilot runs both emission sets on the same stored flow fields (dispersion cost
  only) and reports the difference as a method sensitivity (neither method is validated, so it is not an
  uncertainty range). Reverse: name one method.

### Pilot design (PROPOSED)

- **P0. First step: the emission events at 100 %, measured.** `braunschweig.emissions.vehicle_link_events`
  has run only on the 1 % archive (run manifest `emissions-events-tool-wiring-1pct-2026-11-27`): never at
  100 %, never on the HBEFA 5.1 tables, never under AverageSpeed. Its output was extrapolated to about 50 GB
  per run, on a tight server disk, and a missing table key on a ramp the tool types `unclassified` ends it
  after hours (the pre-check of `braunschweig.emissions.inputs` does not cover those keys). The pilot
  therefore starts with: a pre-check of the tool's own ramp keys, then one 100 % run per method with size,
  runtime and disk measured, written into a run manifest. No runtime is assumed for it until then. If the
  file does not fit, P2 streams the events into hourly link sums during the run instead of keeping the file.
- **P1. Domain and buildings (domain confirmed 2026-12-25).** About 3 km x 3 km over the city core,
  containing DENI075 (Altewiekring) and the inner ring; one projected system for all files,
  EPSG:25832 (the network's system). Buildings from LGLN LoD2 (data record `lod2_buildings_core`, licence
  CC BY 4.0), rasterised by us to a 4 m flow grid; 2 m as a sensitivity on a subset of situations.
  Default domain in the code: 602600, 5789900 to 605600, 5792900 (3 km x 3 km, `braunschweig/immission/domain.py`);
  results are read only 200 m inside it (ASSUMPTION), because traffic beyond the border is missing. Obstacles
  within 10 flow cells of the border are cleared, as the GRAL authors recommend (Recommendation guide 21.09,
  section 3.3.1).
  Flat terrain, no GRAMM (the trial ran flat terrain without it; whether Braunschweig's terrain matters is
  stated as an assumption). Concentration grid and slice are fixed in config (proposed: 4 m cells, one slice
  centred at 3 m). Plus one coarse run WITHOUT buildings over a domain that holds both stations (DENI075 and
  DENI011), for P8 only (no buildings costs 25 to 44 s per situation on 4 km2, MEASURED). Reverse: other
  extent or grid in config; drop the coarse run.
- **P2. Hourly emissions per link: level from the corrected file, time shape from the emission events.**
  For link l, pollutant p and simulated hour h: `E(l,p,h) = k(l,p) x T(l,p,h)`, where T is the eqasim tool's
  emission events binned per hour and scaled by 1 / sample size, with the cold events of the cordon
  vehicles' first departures removed (they carry exact time and link, and the vehicle ids of the cordon
  departures are those of `braunschweig.emissions.cordon_cold_starts`), and
  `k(l,p) = corrected per-link value / sum over h < 24 of T(l,p,h)`. So the sum over the hours before 24:00
  equals the corrected per-link file. The cordon correction itself has no hourly values (its per-link sums
  stop at 24:00, `cordon_cold_starts.compute_subtraction`) and is not changed. On the first 100 % run every
  link it lowers lies outside the municipality union (run manifest
  `emissions-hbefa51-first-run-prod100-cold-2026-12-18`), so it should not touch the core domain: the stage
  checks that and raises if a domain link is among the corrected links.
  The two tools' road-type difference (only on `*_link` and unknown classes) is removed in level; in shape
  only approximately, because under StopAndGoFraction the ratio of two road types' factors can change with
  the hourly speed. Its size is quantified once: the share of the domain's emission on links whose two
  typings differ. Hours from 24:00 on are folded onto the morning of the same representative day
  (h mod 24) with the same k, so the GRAL day exceeds the corrected file by exactly the after-24:00 share,
  which is reported. The shape keeps congestion-dependent factors and the timing of cold starts, which a
  pure vehicle-km profile would lose.
  Fallback: a link whose denominator is zero, negative, below a configured share of its corrected value or above the
  inverse of that share (both say that events and file do not fit),
  or whose corrected value is negative (the corrected file holds a few negative links), gets the hourly
  vehicle-km profile of the link from the run's events instead of k. Negative link-hour values (the HBEFA
  cold excess can be negative, ADR-0209 B7) are clipped to zero before GRAL, which allocates particles by
  emission rate. Counts, shares by emission and the clipped mass are logged and written to the report,
  each with a raise above a configured bound.
  Later route, outside this pilot: MATSim's `EmissionsOnLinkEventHandler` already keeps emissions per link
  AND hour (`getTimeBins()`); `AirPollutionAnalysis` only writes the per-link day sum and drops events from
  24:00 on (READ, matsim-libs main 2026-12-21; the per-link output and the handler are unchanged since 2024
  and 2022, so the pinned `2026w12` behaves the same). An upstream change that writes
  `emissions_per_link_per_hour.csv.gz` is prepared (owner yes 2026-12-21 to prepare it; local clone, not
  opened; tested on the matsim-libs emissions sample scenario). It would give P2's quantity from the primary
  tool with the view's road types, without k, but still without the hours from 24:00 on. It reaches this
  pipeline only with a MATSim version step of the pipeline jar (simulation side, new road-type proof, new
  emission run). Found while preparing it: `AirPollutionAnalysis` on matsim-libs main (after May 2026)
  crashes when a pollutant is absent from the tables, which with HBEFA 5.1 includes `CO2e`; the same
  upstream change fixes it, and a jar step past that version needs the fix first.
  Reverse of P2: daily-mean emissions with a city-wide diurnal profile (Berchet style).
- **P3. Source groups: exact hourly groups, and a test of the cheap approximation.** The pilot writes every
  link once per hour of day (source group = hour + 1, 24 groups). GRAL estimates its statistical error only
  at receptor points, so receptors are placed at a sample of home locations; particles are raised until the
  estimated error of the ANNUAL MEAN at those receptors (not of each hour group, whose night groups get few
  particles) is below a configured bound. On the same `.gff` it also runs the approximation: daily-mean
  emission per link, links clustered into a few shared diurnal profiles. The acceptance threshold for the
  approximation (largest tolerated difference of the annual-mean field, at the home receptors and in the
  grid) is fixed in the config before the run. Then the comparison decides the city-scale shape, since the
  approximation needs about 1/24 of the particles. Reverse: run only one of the two.
- **P4. Meteorology.** One reference year of hourly DWD data of station Braunschweig (id 00662, Climate Data
  Center open data): wind speed and direction, global radiation, cloud cover. Stability class by the method
  the GRAL authors recommend (Recommendation guide 21.09, section 3.1.2: a slightly modified solar
  radiation / delta-T method after US-EPA-454/R-99-005, classes A to G = 1 to 7): by wind speed and global
  radiation in the daytime (at least 20 W/m2). The station measures radiation, so the daytime rule applies as
  written. It measures no low-level temperature gradient, which the night-time rule needs. ASSUMPTION: cloud
  cover replaces it at night, at least 4/8 taken as the column "gradient below 0" and at most 3/8 as "above
  0", the split of the Pasquill night-time categories. The share of night hours, and a run with the other
  column for all nights, are reported as the sensitivity of this assumption. This replaces the drafted
  Klug/Manier route, whose six classes would have needed a mapping onto GRAL's seven.
  The hours are classified into GRAL's `meteopgt.all` (sectors x speed classes x stability classes). DWD
  hours are UTC and MATSim hours local time: the stage converts them (with daylight saving time), since a
  shift would pair traffic peaks with the wrong weather. Matching each hour of the year to its situation is
  our own code (GRAL reads `mettimeseries.dat` only in transient mode); the report counts and bounds the
  hours that are missing, calm, without radiation or cloud cover, or matched to a situation other than their
  own class. On 2024 the stage matches 8,677 of 8,784 hours (98.8 %) in 734 situations; night hours are 53.6 %.
  The 107 excluded hours (radiation 62, wind speed 36, cloud cover 9; the first missing input counts) are not
  spread evenly: up to 10 fall on one local hour around midday, 1 to 2 on a night hour. With the night-time
  gradient set to the other column, 1,313 hours change between classes G and F and 1,211 between F and E. Reference year proposed: 2024 (the HBEFA reference year of the emission run). Reverse: other
  year or station in config, or a ready AKTerm of the DWD (Klug/Manier; cost: OWNER).
  **Wind transfer to the city (added 2026-12-23, PROPOSED).** The station stands on open land north-west of the
  city; its 10 m wind is not the wind 10 m above a city. Using it unchanged would make the wind too strong and the
  concentrations too low. The stage therefore hands GRAL the height at which the city profile has the measured
  speed: neutral logarithmic profiles matched at a blending height of 60 m (Wieringa 1986, Q. J. R. Meteorol.
  Soc., "Roughness-dependent geographical interpolation of surface wind speed averages"; used by KNMI),
  station roughness 0.05 m, domain roughness 0.5 m (ASSUMPTIONS inside the ranges of the guide's table 1), which
  gives 17.9 m instead of 10 m. Neglected: stability in the transfer. **Limit (READ, `MicroscaleFlat.cs`; corrected after the final review):**
  GRAL uses the roughness for turbulence and friction velocity, but builds the inflow wind as a power law through
  the given height, with an exponent from the Obukhov length, that is from the stability class and, except in
  class D, the roughness (READ, `Input_pgt.cs`). The inflow therefore meets the logarithmic city
  profile exactly at 17.9 m and not elsewhere. In the neutral class D (exponent 0.20) it is 5 % too slow at the
  blending height of 60 m; with the unchanged 10 m it would be 7 % too fast there. No height fits all stability
  classes, because GRAL takes one per catalogue, so both variants are run as a sensitivity. Reverse:
  `immission_anemometer_height_method: measured`.
  **Direction (added 2026-12-23).** `meteopgt.all` is written with the flag "not classified", so GRAL takes the
  sector centre as given; with the other flag it draws a random direction inside the sector (READ,
  `Input_pgt.cs`). The DWD reports directions in 10-degree steps, which is the sector width.
- **P5. Flow-field iterations: at most 2,000 (MEASURED basis, changed on 2026-12-24 from the authors' default of
  500).** The authors recommend 500 and state that the model was validated with it (GUI manual V26.01), while their
  VDI 3783-9 compliance cases ran to convergence with a cap of 10,000. With the real buildings of the pilot, 500
  iterations give concentrations about 14 % too low, 2,000 differ by less than 1 % from 4,000 (area means of two
  situations on 0.64 km2 and one on 9 km2, tables in "Findings while building"). GRAL's stop criterion (0.012) is not met with either cap: the
  residual stays at about 0.02 from 1,700 iterations on, so a higher cap costs time and changes little. The
  residual is reported per situation. Still due before a result is reported: a comparison on a sample of
  situations of the whole domain. **Its rule was fixed on 2026-12-25, before any field of the sample and any
  concentration from real emissions existed (ASSUMPTIONS, no published tolerance is used):**
  - *Sample:* 12 of the 734 situations, drawn in proportion to their hours: sort by stability class, wind speed and
    wind direction, add up the hours, take the situations at 12 equidistant points, the first half a step in. Every
    situation then carries the same weight and the sample mean estimates the annual mean.
  - *Comparison:* 2,000 against 4,000 iterations, same NOx sources of the StopAndGoFraction run, same particles.
    4,000 is the longer run, not a converged truth.
  - *Passed when both hold:* the resident-weighted mean over the homes in the evaluation area changes by at most
    2 %, and the ratio of every income quintile's mean to the mean of all residents changes by at most 0.01.
  - *Reported, without a limit:* the distribution of the change over single homes, beside the same distribution for
    two runs on the SAME fields with different particle numbers, because the cell values hold particle noise.
  - *If it fails:* no concentration is reported from the 2,000 fields; the cap goes up and the sample is repeated.
  Reverse: `immission_flow_maximum_iterations: 500`; the flow time grows with the iterations, paid once because
  the `.gff` are reused.
- **P6. Output quantity: NOx traffic increment only.** Annual mean of the domain's road traffic at about
  3 m above ground, under working-day traffic on every day of the year (the model day is an average
  working day; stated in every result). No NO2 (needs a cited NOx-to-NO2 conversion), no total
  concentration (needs a background choice that may count the city's own traffic twice), no PM. Traffic
  from outside the domain is missing from the increment; the domain border is drawn with a source buffer
  and the size of what is missing is stated. Public transport emits nothing (ADR-0209 D4): diesel buses
  are a named gap of every NOx field; the optional bus source (owner 2026-12-11, "optional, an/aus") is not
  part of the pilot.
- **P7. Exposure: static at home, by person group.** For residents whose home lies in the domain: the
  annual-mean increment at the home (`braunschweig.indicators.groups.home_locations`), as mean and
  distribution per group of `GROUP_DIMENSIONS` (income quintile, age band, sex, employment, car
  availability, PT subscription). Homes are building centroids (`braunschweig.data.buildings`), so they lie
  inside building cells, where GRAL holds no outdoor concentration: the value is taken at the nearest
  outdoor cell (façade rule) within a configured distance, with one free cell between it and any wall, because the
  authors advise against concentrations directly at a wall (Recommendation guide 21.09, section 2); homes that need the rule and homes beyond the
  distance are counted, logged and bounded, by group, because the shift depends on building size (bounded are the homes without a value; shifted homes are the normal case and are
  counted; the bound holds for all residents and for every group that is large enough to be compared). Income
  quintiles keep the study-area limits, so the domain residents are a named, selected subset of each
  quintile. Outdoor concentration at the address, no infiltration factor. Dynamic exposure along the day
  (activities and trips) is the next step after the pilot, not part of it (OWNER may pull it in).
- **P8. Comparison at the stations: order of magnitude, never calibration.** Only after the observed NOx
  annual means of both stations are committed with a Data Registry record (NOx, same mass convention as the
  model). Like is compared with like: modelled DENI075 minus modelled DENI011 (coarse run of P1) against
  observed DENI075 minus DENI011; the building-resolving value at DENI075 is shown beside it. The known
  biases are listed with their direction: missing buses and outside traffic (model low), working-day traffic
  on every day (model high), city traffic inside the observed background (observed difference low). The
  text says "order-of-magnitude check against two stations", never "validated".

### Stages (PROPOSED shape)

```
braunschweig.emissions.summary + emissions.vehicle_link_events (+ the run's events)
  -> braunschweig.immission.sources       hourly line sources per link, clipped to the domain
  -> braunschweig.immission.meteorology   DWD hours -> stability class -> catalogue + hour matching
  -> braunschweig.immission.buildings     LoD2 -> flow-grid raster
  -> braunschweig.immission.dispersion    GRAL run per situation, .gff stored and keyed
  -> braunschweig.immission.concentration annual-mean NOx increment field (our own hour matching)
  -> braunschweig.immission.exposure      residents' home exposure by person group
```

- **GRAL is pinned and never committed.** A config key names the GRAL directory; the stage checks the
  sha256 of the binary against a committed value (as the jar proof of ADR-0209) and records it in the run
  manifest. GRAL is called as a separate program, so its GPL does not extend to this code (ASSUMED; to be
  stated in the feature doc). It runs on the run server too (Linux, .NET 10 runtime): the test
  with the real GRAL passed there on 2026-12-25 with the exit-code rule below.
- **No silent failure.** A GRAL run counts as done only with the expected number of `.con` files and no
  `Problemreport_GRAL.txt` (one exception: "Findings while building", convergence); exit code 0 is
  never taken as success, and any other code stops the run (added 2026-12-25). Our segment count, total emission and number of building cells are checked against GRAL's log. Reported and bounded: segments GRAL drops (an
  end point outside the domain, shorter than 1 mm), the automatic particle raise (the manual tolerates
  20 %), the meteorology hours of P4, the residual per flow field, the fallback and clipping of P2, the
  façade rule of P7.
- **A stored flow field is reused only when it is the same one.** GRAL keys a `.gff` by situation number
  and checks only the grid. The store therefore names the folder of each field by a hash of the GRAL binary and of the
  input files the field is computed from (weather line, buildings, grids, flow settings), so another flow problem never
  finds it. The sha256 of the field itself lies beside it and is checked when a dispersion reads it. A checkpoint of the
  dispersion names the sha256 of its fields too and is computed again when the store holds another field by now.
- **Fields are added up during the run (added 2026-12-23).** One situation holds 24 fields of 562,500 cells; kept
  for several hundred situations they would fill on the order of 100 GB (extrapolated from 12 bytes per cell). The
  annual mean is a weighted sum over situations and source groups, so the dispersion stage runs GRAL in chunks of
  situations, adds each chunk to the sum, deletes its files and keeps a checkpoint. The concentration stage reads
  the sum. Reverse: `immission_keep_situation_fields: true`.
- **Links through buildings are reported (added 2026-12-23).** MATSim links are straight lines between nodes, so
  some cross a building of the LoD2 raster. GRAL starts particles of such a piece on the ROOF of the building
  (READ, `Anfangko.cs`), which lowers the street-level concentration. The share of the domain's emission released
  that way is reported with every run. Whether it needs real road geometry is decided on that number.
- **Reproducible mode** (`in.dat` line 22 = 1) for every dispersion; not for the flow pass (next section).

### Findings while building (added 2026-12-23, PROPOSED)

READ = read in the GRAL V26.01 source, MEASURED = in a run of this code; no concentration from placeholder
emissions is stated.

- **Two passes: first every flow field, then every dispersion.** A stored `.gff` holds the wind in steps of
  0.01 m/s, so a dispersion on the field GRAL has just computed differs from one on the same field read back
  (MEASURED: 1.2 % mean cell difference, 0.04 % in the area mean, one situation). Mixed into O3, that would look
  like an effect of the emission method. The stage therefore computes missing fields first, with one 10 m
  source and few particles, and every dispersion reads stored fields; a stored field GRAL refuses stops the run.
  Doubled emissions then give doubled concentrations within 1e-5 (MEASURED). The sources do not influence the
  flow: its sub-domain depends on the buildings only (READ, `ReadGeometryAndDomains.cs`).
- **The flow pass uses all threads.** In reproducible mode GRAL solves the wind on one thread (READ,
  `PrognosticFlowfield.cs`). The parallel solver does not repeat a field bit by bit, but the differences are of the
  size of the storage step (MEASURED on 0.64 km2 after 500 iterations, one situation, lowest three layers, mean speed
  1.22 m/s: mean 0.004 m/s between two parallel runs and 0.005 m/s, at most 0.04 m/s, against one thread). The stored field is the fixed input of all later runs: its sha256 is checked every time it is used.
  Reverse: `immission_flow_reproducible: true`.
- **Convergence is recorded and bounded, it does not stop a run of days.** GRAL writes "Convergence not
  fullfilled" when the residual after the last iteration is ABOVE the one after iteration 100 (READ,
  `PrognosticFlowfield.cs`), a worse sign than missing the stop criterion of 0.012. The stage lists these
  situations and stops when they hold more than 5 % of the hours (ASSUMPTION,
  `immission_maximum_unconverged_hour_share`), after the flow pass and before any dispersion. Every other
  problem report, unrealistic wind speeds included, still stops the run at once.
- **500 iterations are not enough here, 2,000 are (MEASURED 2026-12-24, basis of P5).** Two weather situations on
  0.64 km2 with the real LoD2 buildings (4 m grid, 100 m border left out, placeholder emissions, so only relative
  differences), each cap against 4,000 iterations; first value situation 1, second situation 2:

  | cap | residual | wind, lowest 3 layers: mean difference (mean speed) | concentration, area mean | mean cell difference |
  |---|---|---|---|---|
  | 500 | 0.223 / 0.204 | 0.51 (0.81) / 0.23 (0.40) m/s | -13.8 % / -14.7 % | 32 % / 28 % |
  | 1,000 | 0.050 / 0.047 | 0.15 / 0.07 m/s | -5.8 % / -6.0 % | 16 % / 14 % |
  | 2,000 | 0.021 / 0.020 | 0.02 / 0.01 m/s | -0.5 % / -0.8 % | 8 % / 7 % |
  | 4,000 | 0.019 / 0.019 | reference of this table | | |

  After 500 iterations the wind near the ground is still too fast, so the concentration is too low. The cell
  differences include the statistical noise of the particles (its share was not measured), the area means hardly do.
  From about 1,700 iterations on the residual stays near 0.02, above the criterion of 0.012: 4,000 iterations are the
  longest run, not a converged one. GRAL's own message shows none of this, no field was reported as not converged.
  The whole pilot area shows the same for one situation (9 km2, 200 m border left out), against 4,000 iterations:

  | cap | residual | wind, lowest 3 layers: mean difference (mean speed) | concentration, area mean | mean cell difference |
  |---|---|---|---|---|
  | 500 | 0.330 | 0.65 (0.81) m/s | -14.7 % | 32 % |
  | 2,000 | 0.025 | 0.03 m/s | -0.9 % | 13 % |
  | 4,000 | 0.024 | reference of this table | | |

  All of this is a look, not the convergence sample of P5.
- **Particles with an invalid position (MEASURED 2026-12-24, 6 of the first 96 files and 2 of the next 24 on 9 km2, none on 0.64 km2).** GRAL
  never tests a particle position for NaN, and the cast to a cell index turns such a position into 0 (READ,
  `Zeitschleife.cs`). The particle then adds to the south-west corner cell of the domain until GRAL removes it: of the 96, one
  file held NaN there, five held finite values of 9 to 170 ug/m3 where the highest of the surrounding cells had 2 to 5
  (placeholder emissions); the other three corners show nothing like it. A finite value cannot be told from a real
  one, so the stage never uses that cell and gives it the mean of its three neighbours in every file. Files that look
  spoilt are logged and counted (`concentration_files_with_lost_particles`), a lower bound. The lost particles are
  missing elsewhere; how many there are GRAL does not report. NaN in any other cell, and every negative value, stops
  the run. Why the position becomes invalid is not known.
- **Buildings go in as `buildings.dat` only.** GRAL reads `BuildingsRaster.dat` and logs its cells, but then
  computes without buildings, with no message (READ and MEASURED).
- **Vertical extent.** The solver covers 40 layers above the local surface (READ): about 98 m over ground, and 40
  layers above a roof on a built cell. Of the 139,667 built cells of the domain 0.27 % are higher than half of
  that and 7 cells higher than 80 m (highest building 94.5 m), so only the air around single towers is cut short.
  The default of 40 stays.
- **Particles.** GRAL gives every segment at least 16, 8 or 5 particles (below 2,000, below 10,000, from 10,000
  segments; READ, `TeilchenAufteilung.cs`). With 24 hourly groups the number of segments sets the smallest
  sensible particle number, not the wanted precision. More than 20 % automatic raise stops the run before the flow
  pass.
- **What a code change costs.** A stored flow field is keyed by the content of the files GRAL computes it from, a
  dispersion checkpoint also by the code (without comments) of the two modules that write and read those files, as
  loaded by the run. A code fix therefore repeats the dispersion and keeps the flow fields. So does another
  concentration grid, which the flow solver does not read (READ).
- **Grid limits.** The domain border must be whole metres and a concentration cell at least 2 m, because GRAL
  truncates and rounds coordinates to metres (READ). The stage refuses anything else.
- **Statistical error at the receptors.** GRAL gives one value per process and group. Chunks are combined as a
  mean weighted with their concentration (ASSUMPTION: as if their errors did not cancel). The report states the
  error of the annual mean twice: with independent groups, and as an upper bound. Above 10 % (ASSUMPTION,
  `immission_target_receptor_error_share`) the stage warns and does not stop, because the fields stay usable.
  Receptors for which GRAL gave no estimate for a part of the concentration are listed separately as unknown.
- **Sources.** Links that emit only after 24:00 have no value in the corrected file, hence no k: they are left
  out and counted. The stage also reads the uncorrected per-link file of `braunschweig.emissions.events`, to
  check that the cordon correction changes no link of the domain. The share of the emission on links that the two
  tools type differently (P2) is NOT computed yet.

## Rationale

- Read-only post-run stages keep the simulation untouched and fit the post-sim division of labour.
- P2 is the only option available today that matches the corrected per-link file the indicators read
  (before 24:00) and still carries the real hourly shape. Using the eqasim events alone would mix two road
  typings and the cordon cold starts; a vehicle-km profile alone would lose the peak-hour emission factors.
- P3 answers the cost question with the pilot's own data: the exact form is 24x the particles, and only
  its comparison with the approximation can say whether the city-scale run can afford to drop it.
- P5 leaves the authors' default because its effect was measured; the convergence sample still has to confirm the cap.
- P6 to P8 keep model output, assumption and observation apart (CLAUDE.md "No invented reference values").

## Consequences

- **Cost, small area (MEASURED 2026-12-23/24, 0.64 km2, 200 x 200 cells, 8 threads, laptop loaded by other jobs, so
  times are upper bounds and scatter by a factor of 3).** Flow field: 75 to 229 s at 500 iterations, 539 s on one
  thread, 306 to 421 s at 2,000 and 462 to 665 s at 4,000; dispersion of 24 groups (360,000 particles, 17,664 segments)
  28 to 61 s per situation; at most 0.32 GB memory; 5.9 MB per stored field.
- **Cost, pilot area (MEASURED 2026-12-24, 9 km2, 750 x 750 cells, three situations, 500 iterations, 8 threads, laptop
  loaded, placeholder emissions).** Flow field 766 to 1,306 s (GRAL's own time, four fields); dispersion of 24 groups
  (2.7 million particles, 197,232 segments) 617 to 882 s per situation; at most 3.5 GB memory; 55 to 87 MB per stored
  field depending on the weather, not on the iterations,
  38 MB per checkpoint of two situations and 21 MB of one. Residual after 500 iterations 0.225 to 0.330, higher than on the small area. The
  automatic particle raise is 13.7 %, below the bound of 20 %; the error GRAL states for one single hourly group at
  DENI075 reaches 51 % (three situations only, not the error of an annual mean).
- **Cost of a full year (EXTRAPOLATED, 734 situations, one emission set, this laptop under load).**

  | part | 500 iterations | 2,000 iterations (P5) | paid |
  |---|---|---|---|
  | flow fields | 6.5 to 11 days | 26 to 44 days | once per area and weather year |
  | dispersion, 24 hourly groups | 3.5 to 8 days | the same | per emission set |
  | stored fields | 40 to 64 GB | the same | kept |

  The step from 500 to 2,000 takes the time as proportional to the iterations. One situation was also measured at 2,000
  (4,803 s) and 4,000 (8,999 s) against 1,306 s at 500; at the rate of 2,000 the fields take 41 days. Its dispersion took
  913 s in one run and 399 s in the other, which shows how much the load of the machine matters. Fields and situations are independent, so several GRAL
  processes can share the work on a larger machine (measured below).
- **Cost on the run server (MEASURED 2026-12-25, 9 km2, 2,000 iterations; server fully loaded by other jobs, GRAL at the
  lowest priority).** With six GRAL processes of 8 threads each, the 40 fields started and finished in that setting took
  3,112 to 3,556 s, mean 3,268 s; one process holds about 3.4 GB memory. The first field of the year took 6,173 s on 4
  threads. All 59 fields finished by 20:31 on that day meet the convergence flag, residual 0.023 to 0.027, and take 77 MB
  each on average. All 734 fields would take 4.6 days and 56 GB at these means (EXTRAPOLATED; the most frequent weather
  is computed first, rarer weather may take another time). The fields are computed ahead of the emissions with
  `scripts/compute_immission_flow_fields.py`; it finds all 59 fields that the driver of the year's run had stored.
- **Road types of the two emission tools in the domain (P2, computed 2026-12-25 on the archive prod100_cold_20261205).**
  205 of the 3,212 links in the domain get another road type from the events tool than from the view; they hold 0.65 % of
  the NOx emitted in the domain before 24:00, under both computation methods (model output, cordon-corrected per-link
  file). Only the time shape of these links is affected, their level is not. The replay takes the allowed speed where a
  link has one and the free speed otherwise. No link of the domain has a negative NOx value, and the cordon correction
  changes none (checked by the source stage).
- **Time limit per situation.** 2,000 iterations on 9 km2 took 4,803 s, above the former limit of 3,600 s; `immission_situation_timeout_seconds` is now 14,400.
- **New data.** A Data Registry record for the DWD hours (and AKTerm if needed), one for the observed
  station means, the LoD2 tiles of the domain. GRAL itself is a pinned external tool, like the HBEFA tables.
- **Catalogue.** CI09 stays `not_in_phase_1` until the pilot result exists; then it is split into a
  concentration and an exposure entry (ADR-0221 owns that change).
- **Not answered by the pilot:** NO2, PM, the total concentration, dynamic exposure, the whole study area,
  buses, a validation. Each is a later step with its own decision.

## Rejected alternatives

- **Daily per-link emissions with one city-wide diurnal profile** as the only form: cheapest, but assumes
  that every link has the same time shape; kept as the approximation tested in P3.
- **The events stage's hourly raster as source:** uncorrected for cordon cold starts and a smoothing of
  link emissions on a grid, not line sources.
- **Own Java in this project to write per-link hourly files:** rejected for the reasons of ADR-0209 A6 (no
  Java on either CI platform). An upstream change in MATSim is a different route (P2, "Later route").
- **Transient GRAL mode:** 8,760 dispersion hours per year instead of a catalogue; not needed for annual
  means, kept for a later episode study.
- **Changing GRAL's relaxation factors:** the authors advise against it (numerical instability).

## Evidence

- Issue #760 and its comments of 2026-12-14 (trial, stored flow fields) and 2026-12-21 (iteration guidance,
  2 m over five situations, consumer note of the emission chain).
- [`docs/runs/emissions-hbefa51-first-run-prod100-cold-2026-12-18.yml`](../runs/emissions-hbefa51-first-run-prod100-cold-2026-12-18.yml):
  the emission input, both methods, cordon correction, runtimes.
- ADR-0209 (B9 cordon correction, C1 events stage, D4 public transport, D8 method), ADR-0221 (CI09),
  `docs/features/post-run-emissions.md`.
- `braunschweig/emissions/summary.py`, `braunschweig/emissions/cordon_cold_starts.py`,
  `braunschweig/emissions/vehicle_link_events.py` (what each file holds); `braunschweig/indicators/groups.py`
  (residents, homes, person groups).
- Trial note and run logs (gitignored, local): `notes_E2_gral_trial.md`,
  `research/E_dispersion_exposure/gral_trial_{runs,scripts}/`. They become a run manifest when the pilot
  produces a real run.
