# ADR-0275 · 2026-12-21 · Recover a missing apartment block from residential evidence

**Status** Enabled in the production configuration for the project owner's
pilot. The implementation uses the assumptions below. Final acceptance is
subject to review of PR #857.

## Context

The prepared dwelling counts can include apartments in a cell whose separate
building counts yield no apartment block. The slot split then reallocates the
entire apartment weight to other classes, even for tall residential buildings.
Fractional dwelling weights occur throughout the grid. A positive weight alone
can represent much less than one dwelling.

## Decision

Keep the first assignment of ADR-0008 and ADR-0009. With
`braunschweig.home_recover_mfh` enabled, consider the largest modelled floor
area only when the cell has no MFH and at least two EFH/ZFH buildings.
Leave every other represented class in place. Use only buildings centred in
the cell, all from one municipality. For homes this must also be the
municipality of all the households in the group. The visit weights know no
household, so they do recover such a block. The home report counts these blocks
(`n_mfh_other_municipality`).

* Require at least three MFH dwelling equivalents, the lower edge of the
  first MFH class in `cell_building_signals.DWELLING_COUNT_COLS`. Apply the
  same minimum to the number of proposed MFH slots.
* Require ALKIS residential use and the existing four-storey LoD2 threshold.
  Link the activity inventory by source OI. A nursing home or a classified
  site without a housing label rules out recovery. Missing activity coverage
  alone is no evidence against ALKIS housing.
* Estimate the cell mean dwelling area from the prepared size histogram.
  Require the footprint area times modelled storeys to cover that mean times
  the larger of reported MFH weight and proposed MFH slots. Without the
  histogram, keep the original assignment. ASSUMPTION: gross floor area can
  screen out implausibly large loads even though it includes circulation and
  other space unavailable to residents.
* Reject a split that would remove the last slot of a previously represented
  building. An occupied slot and an available slot are distinct. The set of
  buildings actually chosen by households can change.

Decide eligibility and slot coverage using census occupancy. Only after
this decision can extra household demand enlarge the home capacity. The
larger split can again pass over a building that had a slot before. It then
takes one from the building with the most slots in its class, else in the
cell (`building_typing.recovered_slots`).

The home match validation applies the same rule. It derives the eligible
building IDs from the run's ALKIS and building potentials files (`--alkis`,
`--building-potentials`) and warns when it runs without them.

Use the ordinary slot split and household matcher. The same rule applies to
the census-scale visit weights of ADR-0230. Switching the correction off
retains the original typing, capacities and draws. The rule does not use a
household's preferred type to select a building and does not change any
PopulationSim control.

## Interaction with residual moves

The [paired check](../runs/home-mfh-lod2-2026-12-21.yml) showed that a change
of address inside a cell can change the nearest donor household for ADR-0278.
For recovered cells only, retain the original household points for planning
residual moves. Use the revised building assignments for occupancy and final
addresses. The extra match is deterministic. The open and two MiD fixtures
disable recovery because they omit the classified inventory.
