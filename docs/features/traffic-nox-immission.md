# Traffic NOx concentration and home exposure (GRAL pilot)

What the `braunschweig.immission.*` stages compute, how, and what the result does not say. The decisions and their
reasons are in [ADR-0297](../decisions/ADR-0297-gral-pilot-for-traffic-nox-concentration-and-home-exposure.md)
(proposed); state and evidence are in `docs/registry/features/traffic_nox_immission.yml`.

## Quantity

The annual mean of the NOx concentration that the road traffic **inside the model domain** adds, in ug/m3 at 3 m
above ground, under working-day traffic on every day of the year. It is not a total concentration: background,
traffic outside the domain, buses and every other source are missing. It is NOx, not NO2, so no limit value applies.

## Method

1. **Emissions.** The daily NOx per link comes from the cordon-corrected per-link file of the emission chain
   ([post-run emissions](post-run-emissions.md)), its hourly shape from the per-vehicle emission events. Each hour of
   the day is one source group of GRAL.
2. **Weather.** Each hour of 2024 at the DWD station Braunschweig belongs to one situation: wind sector, speed class
   and stability class. GRAL computes one steady state per situation.
3. **Dispersion.** GRAL (Lagrangian particles; flow around buildings solved on a 4 m grid) gives a concentration field
   `C[s, g]` per situation `s` and hour group `g`. All flow fields are computed and stored first; every dispersion
   reads stored fields.
4. **Annual mean.** `sum over s, g of C[s, g] x w[s, g]`, where `w` counts the hours of the year in which situation
   `s` meets hour `g` of the local clock.
5. **Exposure.** Each resident gets the value at the home: homes are building centroids, so the nearest outdoor cell
   counts that has one free cell between itself and every wall.

## Running it

The stages are off unless requested. They need `immission_gral_path` (folder with `GRAL.dll` V26.01), the .NET 10
runtime, `immission_flow_field_store` (a folder outside the synpp cache), the three input data sets of the stage
records, and the emission chain with `braunschweig.emissions.vehicle_link_events` on the same archive. GRAL is started
as a separate program (GPL-3.0) and is not part of this repository.

The flow fields take days and need no emissions. `scripts/compute_immission_flow_fields.py --config <run config>
--work <folder>` computes them ahead with several GRAL processes; the number of processes and their threads can be
changed while it runs (its docstring describes the control files). The dispersion stage then finds the fields in the
store, because both take the flow problem from `dispersion.flow_catalogue`.

## Limits

- One pilot area, one weather year, one station outside the city; the transfer of its wind to the city rests on
  assumed roughness lengths, and GRAL's own inflow profile meets the assumed city profile at one height only.
- Flat terrain; links are straight lines, so some cross buildings (their share of the emission is reported).
- The flow fields stop after 2,000 iterations, above GRAL's own stop criterion; the residual of each is reported.
  GRAL's default of 500 is too few here. The basis is two situations on a part of the domain and one on all of it (ADR-0297 P5).
- Exposure is outdoor and at home only.
- No validation. Two stations allow an order-of-magnitude check.
