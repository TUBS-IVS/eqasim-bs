# ADR-0321 · 2027-01-02 · Production builds its roads with SUMO and the Berlin models

- **Status:** accepted (owner's decision of 2027-01-02). No traffic run with these roads has finished yet.
- **Changes:** the production default of [ADR-0258](ADR-0258-select-sumo-roads-with-mapped-transit.md). Its rules for the import, the models and the limits stand.
- **Related:** [ADR-0320](ADR-0320-planned-car-times-contain-the-time-lost-at-crossings.md) (crossing penalty), issue [#23](https://github.com/TUBS-IVS/eqasim-bs/issues/23) (calibration).

## Context

The SUMO roads were an option since 17 December 2026. The Berlin models derive speed and capacity of a link from its junction, for example a traffic light or a right of way. With the roads of pt2matsim every road class has one speed and one capacity, and the delay at junctions is one penalty for all crossings.

The option stayed off because the full run that should have used it stopped in the road import with SUMO 1.24.0 ([prod100-sumo-20261219](../runs/prod100-sumo-20261219.yml)). Version 1.25.0 built the full network ([sumo-full-network-2026-12-16](../runs/sumo-full-network-2026-12-16.yml)), and older versions are refused at the start of a run since then.

## Decision

1. `configs/base_bs.yml` sets `road_network_builder: sumo` with `sumo_network_params: berlin` and the HBS reduction.
2. Every part of the model that uses roads reads the one network that `matsim.scenario.supply.processed` writes: routing, first mode choice, simulation, commuters from outside, freight and the entries of the region. Plans and simulation therefore have the same speeds without a correction.
3. `crossing_penalty_s` is 0, because the speeds contain the delay at junctions. The preparation and the stages of the commuters from outside refuse a run in which the delay is counted twice, and one in which it is missing.
4. The paths of the SUMO type files and of the JAR files differ between machines, so they stay in a local overlay. A run without them stops before its first stage.

## Rejected

1. **Keep pt2matsim until a run has shown that SUMO is better.** The calibration would then start on roads that are to be replaced, and would have to be repeated.
2. **A separate run at 1 % first.** The owner chose to test the roads in the full run.

## Consequences

- Everything after the road network is computed again. PopulationSim is not affected.
- Mean capacity and free speed of the links change strongly, see the record of the full network. ASSUMPTION: the Berlin models hold for this region. They were not compared with counts or measured speeds here, and the comparison with the count stations after the full run is the first test.
- Two parameters of the commuters from outside were set on the former roads and are not fitted again: the slope of the entry gates
  (`braunschweig.incommuters.home_gate_work_slope_per_km`, ADR-0261, with the gate capacity as the attraction) and the smallest capacity of a gate link
  (`cordon_gate_facility_link_minimum_capacity_veh_per_h`, ADR-0167). A deviation at count stations near the border can come from them.
- The SUMO roads have prohibited turns, which the roads of pt2matsim lack. The routes of eqasim-java-bs respect them, the departure times of the commuters from
  outside (`network_times.py`) do not and can be too short. How much is not measured.
- The network has more links, so the simulation needs more memory than before. How much is not measured.
- The road import takes longer, see the same record.
- Without SUMO, `road_network_builder: pt2matsim` and a copy of `configs/model_parameters.yml` with a penalty above 0 give the former roads.
