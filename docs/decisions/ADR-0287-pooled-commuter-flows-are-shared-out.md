# ADR-0287 · 2026-12-23 · The small commuter flows the BA register pools are shared out among the unnamed districts

- **Status:** accepted (owner decision of 2026-12-23). Unvalidated.
- **Related:** [ADR-0104](ADR-0104-register-vs-reporting-day-universe-of-out-commuters.md) (register against the simulated day; decides who of the far commuters travels). Figures: run manifests [pendler-pooled-flows-2026-12-23](../runs/pendler-pooled-flows-2026-12-23.yml) and, for the comparison of the methods, [pendler-hold-out-all-unnamed-2026-12-24](../runs/pendler-hold-out-all-unnamed-2026-12-24.yml). Code: `braunschweig.data.census.pendler_pooled`, `braunschweig.data.census.pendler`, `braunschweig.data.external_workplaces`.

## Context

The BA Pendleratlas names a flow between two districts from 10 persons on. Smaller flows are pooled as "Übrige" into the next higher level, as the header of the export states. The reader kept only rows with two district codes and treated all others as repeated totals. That is right for the totals of states and regions and wrong for the pooled remainders, whose persons stand in no other row.

A second part was invisible: if ALL districts of a region are below 10, the export prints the region total only, without any "Übrige" row.

Effects in the model:

- People working in their own district are computed as employed residents minus out-commuters (`_synthesise_intra_kreis`). Every lost out-commuter became one of them.
- In-commuters are expanded one by one from the flows (`braunschweig.synthesis.incommuters`), so the lost ones did not exist.
- `braunschweig.data.external_workplaces` dropped every external district with fewer than 50 out-commuters of the region. The commuters stayed in the model, but the gravity stage had no destination for them and spread them over the others. This threshold would have undone most of the repair.

## Decision

1. **Share out the pooled persons** (`braunschweig.pendler_share_out_pooled_flows`, default `true`) for every pair with one side in the region. The amounts are the remainders per own district and region, from the pooled row or, where there is none, from the region total minus the named flows; the two higher levels likewise.
2. **Use both exports.** An unnamed pair is unnamed in both. The out-commuter export limits it from the home side, the in-commuter export from the workplace side. Iterative proportional fitting (IPF) fits both, with at most 9 persons per pair. It cannot meet both exactly, because the exports state different remainders for the same pair of home and work region (12,420 persons over all German pairs, of about 320,000); the reader reports this and what the fit misses. Rounding to whole persons keeps the remainder of the side that lies in the region.
3. **Every external district is a destination** (`braunschweig.external_work_min_flow` 1 instead of 50). Who does not travel on the simulated day is decided by the commute-day step (ADR-0104), not by the size of a destination.
4. **Exports of single districts are refused** while the switch is on: they do not say which districts are unnamed.

## Assumptions and limits

- ASSUMPTION: within both remainders, no further preference between unnamed districts (IPF starts from equal values). A single shared-out flow is an estimate; the sums per district are register figures.
- The methods were compared on published flows that were hidden for the test. The first comparison (2026-12-23) told every method which pairs hold commuters, which the model does not know. It was repeated on 2026-12-24 with all unnamed pairs as candidates: the errors of the fit and of equal shares are larger, that of the size of the work district is about the same, and the fit stays first. The hidden flows are larger than the pooled ones, so this supports the choice of the method, not the single flows.
- Where several regions or states are pooled together, their persons are split evenly over them before the fit. This concerns few persons (manifest).
- The BA rounds every row to tens by itself. The sum of the rows therefore differs slightly from the stated total. It is not forced to it.
- The in-commuter export has one row that mixes small German states and small countries. It is not shared out and is reported. In-commuters from abroad were never read; that is unchanged.
- At a sampling rate below 1, `expand_to_agents` rounds every in-commuter flow on its own, so most small flows vanish again. A 100 % population keeps them.

## Rejected

1. **Share out by the size of the work district.** Clearly larger error in the hold-out comparison, and pairs above the publication limit.
2. **Share out equally.** Simple, but ignores what the in-commuter export says about the same people; larger error as well, the largest once all unnamed pairs are candidates.
3. **Keep the threshold of 50.** Shorter list of workplaces, but it does not remove far commuters, it sends them to nearer places every day.
4. **Drop far commuters in the reader**, because many probably have a second home. The register does not state second homes, and the number of employed residents would no longer add up. The place for this is the commute-day step.

## Consequences

- More out-commuters and in-commuters, fewer people working in their own district. Many added destinations are far away, so work distances rise. The share of commuters leaving the region moves further from the SrV 2023 survey; this is expected and no reason to undo the change.
- More far commuters also reserve more slots in the general day absence (feature `commute_day_day_preferences`); only a population run shows by how much.
- `work_participation_by_kreis` compares against a register flow that is an estimate below 10 persons, and marks it (`ba_flow_is_estimate`). The pairs inside the region are all named, so `verbindungen_validation` does not change. The cordon check compares the in-commuters with the flows they are made from and stays a consistency check.
- `braunschweig.data.ba.pendler_detailed` (parked) applies the same five-digit filter (`keep_valid_kreis5`) to another export; not changed. The other user of that guard reads no commuter flows.
