# ADR-0274 · 2026-12-21 · GRAL pilot: traffic NOx concentration and home exposure by person group, post-run

- **Status:** proposed (draft, not in force). Waits for three owner decisions: the priority of #760, the
  model choice (with Lasse), and P1 below. Nothing of it is built. The status vocabulary of
  `docs/decisions/README.md` has no "proposed": the record stays on its branch until the owner decides, then
  becomes active or rejected.
- **Who decided what:** written by Claude from the GRAL trial (2026-12-14 to 2026-12-21) and the emission
  chain (#688). Every item marked **OWNER** is open. Items marked **PROPOSED** are the author's
  recommendation; each says how to reverse it.
- **Numbering:** ADR-0274 is the next free id; checked on 2026-12-21 across all remote and local branches
  (the highest id taken is ADR-0273 on a branch).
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

## Decision (proposed)

A pilot on a city-core domain, post-run and read-only on the archive, requested explicitly and off by
default (same contract as ADR-0209 and ADR-0221). Python stages only; no Java. GRAL is an external program
behind one interface: line sources in, concentration field out.

### Owner decisions this record needs

- **O1. Priority of #760 (OWNER).** The pilot is post-simulation work (Felix's side) and takes about two to
  three weeks of session time plus run-server time (ASSUMED). It competes with the open
  post-sim work (AUSWERTUNG #842, MS2.1 indicators).
- **O2. Model (OWNER, with Lasse).** Recommendation: GRAL. It is the only open, maintained,
  building-resolving model with a published city-wide evaluation (Berchet et al. 2017, Zurich) and it ran
  scripted in the trial. Alternatives: SIRANE (eqasim precedent, Tirico et al. 2026 in Lyon; closed, licence
  on request), MUNICH (no licence file in its repository), a Gaussian line-source screening (no street
  canyons, where the highest concentrations are), PALM-4U (a reference model, not a pipeline stage).
- **O3. Emission computation method (OWNER, ADR-0209 D8). Proposed: does not block the pilot.** Both
  methods are computed. The pilot runs both emission sets on the same stored flow fields (dispersion cost
  only) and reports the difference as method uncertainty. Reverse: name one method.

### Pilot design (PROPOSED)

- **P1. Domain and buildings (OWNER to confirm the domain).** About 3 km x 3 km over the city core,
  containing DENI075 (Altewiekring) and the inner ring; one projected system for all files,
  EPSG:25832 (the network's system). Buildings from LGLN LoD2 (data record `lod2_heights`, licence
  dl-de/zero-2-0), rasterised by us to a 4 m flow grid; 2 m as a sensitivity on a subset of situations.
  Flat terrain, no GRAMM (the trial ran flat terrain without it; whether Braunschweig's terrain matters is
  stated as an assumption). DENI011 lies outside the core: a no-building run of the whole study area is the
  later second depth, not part of the pilot. Reverse: other extent or grid in config.
- **P2. Hourly emissions per link: level from the corrected file, time shape from the emission events.**
  For link l, pollutant p and simulated hour h:
  `E(l,p,h) = k(l,p) x (T(l,p,h) - S(l,p,h))`, where T is the eqasim tool's emission events binned per hour
  and scaled by 1 / sample size, S the cordon cold-start subtraction of
  `braunschweig.emissions.cordon_cold_starts` binned by the time of its two parts, and
  `k(l,p) = corrected per-link value / sum over h < 24 of (T - S)`. So the sum over the hours before 24:00
  equals the corrected per-link file exactly. The two tools' road-type difference (only on `*_link` and
  unknown classes) is removed in level; in shape only approximately, because under StopAndGoFraction the
  ratio of two road types' factors can change with the hourly speed. Hours from 24:00 on are folded onto the
  morning of the same representative day (h mod 24); their share is reported. The shape keeps
  congestion-dependent factors and the timing of cold starts, which a pure vehicle-km profile would lose.
  Two timing limits are stated, not hidden: part 1 of a cordon cold start is binned at its departure time
  (in the events); the time of part 2 is in no output file and is the module's approximation from the leg's
  travel time (`cordon_cold_starts`), so the report counts the part-2 amounts whose approximated hour
  differs from the departure hour.
  Fallback: a link whose denominator is zero, negative or below a configured share of its corrected value,
  or whose corrected value is negative (the corrected file holds a few negative links, run manifest above),
  gets the hourly vehicle-km profile of the link from the run's events instead of k. Its count and share by
  emission are logged and written to the report, with a raise above a configured bound. The road-type
  difference is quantified once on the pilot domain: the share of the domain's emission on links whose two
  typings differ. Needs one run of `vehicle_link_events` per method on the 100 % archive (run server;
  the events stage took 3 to 4.6 h per method, run manifest above). Reverse: daily-mean emissions with a
  city-wide diurnal profile (Berchet style).
- **P3. Source groups: exact hourly groups, and a test of the cheap approximation.** The pilot writes every
  link once per hour of day (source group = hour + 1, 24 groups), with particles raised until GRAL's
  estimated statistical error at the receptors is below a configured bound. On the same `.gff` it also runs
  the approximation: daily-mean emission per link, links clustered into a few shared diurnal profiles.
  The difference between the two annual-mean fields decides the city-scale shape, since the approximation
  needs about 1/24 of the particles. Reverse: run only one of the two.
- **P4. Meteorology.** One reference year of hourly DWD data for the Braunschweig station (wind speed,
  direction, cloud cover), stability class by the Klug/Manier scheme as used in TA Luft dispersion
  modelling (six classes), mapped onto GRAL's seven stability classes by a rule recorded in the data record,
  classified into GRAL's `meteopgt.all` (sectors x speed classes x stability classes) and matched back per
  hour with `mettimeseries.dat`; the report counts the hours matched only by GRAL's nearest-wind-vector rule. Reference year proposed: 2024 (the HBEFA reference year of the
  emission run). The station id, its cloud-cover coverage and the classification rule are checked and
  recorded in a new Data Registry record before use. If cloud cover is missing, a ready AKTerm from DWD is
  the alternative (cost: OWNER). Reverse: other year or station in config.
- **P5. Flow-field iterations: the authors' default 500 (PROPOSED).** It is the validated setting.
  Convergence is reported per situation (residual at the cap). A convergence run on a sample of situations
  measures how much the annual-mean field moves. Reverse: `Integrationtime.txt` with a higher cap; cost
  2 to 5x the flow time (MEASURED at 5 m), paid once because the `.gff` are reused.
- **P6. Output quantity: NOx traffic increment only.** Annual mean of the domain's road traffic at about
  3 m above ground, under working-day traffic on every day of the year (the model day is an average
  working day; stated in every result). No NO2 (needs a cited NOx-to-NO2 conversion), no total
  concentration (needs a background choice that may count the city's own traffic twice), no PM. Traffic
  from outside the domain is missing from the increment; the domain border is drawn with a source buffer
  and the size of what is missing is stated. Public transport emits nothing (ADR-0209 D4): diesel buses
  are a named gap of every NOx field; the optional bus source (owner 2026-12-11, "optional, an/aus") is not
  part of the pilot.
- **P7. Exposure: static at home, by person group.** For residents whose home lies in the domain: the
  annual-mean increment at the home coordinate (`braunschweig.indicators.groups.home_locations`), as mean
  and distribution per group of `GROUP_DIMENSIONS` (income quintile, age band, sex, employment, car
  availability, PT subscription). Outdoor concentration at the address, no infiltration factor. Dynamic
  exposure along the day (activities and trips) is the next step after the pilot, not part of it
  (OWNER may pull it in).
- **P8. Comparison at the stations: plausibility, never calibration.** The modelled increment at DENI075 is
  set beside the observed traffic increment (DENI075 minus DENI011), only after the observed annual means
  are committed with a Data Registry record. The text says "plausibility check against two stations", never
  "validated".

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
  stated in the feature doc). Running it on the run server needs the .NET 10 runtime there and a test on
  Linux (`dotnet GRAL.dll`), both untested.
- **No silent failure.** A GRAL run counts as done only with the expected number of `.con` files and no
  `Problemreport_GRAL.txt`; the exit code is never trusted. Reported and bounded: segments GRAL drops (an
  end point outside the domain, shorter than 1 mm), the automatic particle raise (the manual tolerates
  20 %), hours matched to a situation by the nearest wind vector instead of exactly, the residual per flow
  field, the hourly-shape fallback of P2.
- **A stored flow field is reused only when it is the same one.** GRAL keys a `.gff` by situation number
  and checks only the grid. The stage writes beside each `.gff` the hash of its `meteopgt.all` line, the
  building raster and the grid, and refuses a mismatch.
- **Reproducible mode** (`in.dat` line 22 = 1) for every result that is reported; its extra cost is
  measured in the pilot.

## Rationale

- Read-only post-run stages keep the simulation untouched and fit the post-sim division of labour.
- P2 is the only option that is exact in level against the corrected per-link file the indicators read,
  and still carries the real hourly shape. Using the eqasim events alone would mix two road typings and the
  uncorrected cold starts; a vehicle-km profile alone would lose the peak-hour emission factors.
- P3 answers the cost question with the pilot's own data: the exact form is 24x the particles, and only
  its comparison with the approximation can say whether the city-scale run can afford to drop it.
- P5 follows the model authors; the convergence sample makes its effect visible instead of assumed.
- P6 to P8 keep model output, assumption and observation apart (CLAUDE.md "No invented reference values").

## Consequences

- **Cost (ASSUMED, extrapolated from the trial).** About 9 km2 at a 4 m grid, flow fields once per
  situation; a catalogue of several hundred situations is a run-server job of days for the flow fields,
  then hours per emission set. The pilot measures the real figure on the run server; it gives the
  numbers for a city-scale decision.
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
- **Own Java in the emissions contrib to write per-link hourly files:** rejected for the reasons of
  ADR-0209 A6 (no Java on either CI platform); P2 gets the same in Python.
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
