# ADR-0224 · 2026-12-10 · The first-departure model keeps the work-time class

- **Status:** active (the switch defaults ON; production evidence: see "Evidence")
- **Numbering:** checked on 2026-12-10 across the branches: ADR-0222 is the highest id on main, ADR-0223 is reserved by a parallel session (issue #203), so ADR-0224 is the next free number. The round-two plan did not reserve it.
- **Issue:** #709. **Feature records:** `departure_time_model`, `shift_days`.
- **Amends:** [ADR-0114](ADR-0114-srv-mapped-first-departures-replace-the-eqasim-jitter.md) (the mapping gets a class guard) and decision 12 of [ADR-0219](ADR-0219-shift-days-come-from-a-work-time-class-control-and-a-workplace-exchange.md) (the corrected SrV weight alone did not keep the class).
- **Who decided what:** the owner accepted on 2026-12-10 that PopulationSim solves again because of this change (cause: see "Consequences"). The guard itself was set by the implementing session (Claude); reverse it with the config key below.
- **Numbers:** none. Values named here are parameters or committed names, not probe results.

## Context

- The work-time class of a day (early, late, evening, other; `braunschweig.calibration.work_time_classes`) is a PopulationSim-controlled attribute (ADR-0219). Every later step has to preserve it, or the control is undone downstream.
- ADR-0219 decision 12 rebuilt the SrV first-departure reference with the corrected person weight, hoping the mapping would then stop moving shift persons across class windows. It did not achieve that: an uncommitted probe on the caches of the first full shift-day run pointed at the first-departure model as the step where classes were lost. No committed run manifest holds that finding and no figure is quoted here; the committed measurement is `changed_by_unguarded_offset` of the guard (persisted as stage info `trips_departure_time_diagnostics` of the trip stage) in the pending second-round run.
- The mapping works on cells of (first purpose x group) and knows nothing about class windows, so a rank-preserving shift can move a person's work stay into or out of a window.

## Decision

- **Rule, with the switch on** (config key `departure_time_keep_work_time_class`, declared default `true`, `configs/base_bs.yml` `true`; the module docstring of `braunschweig.popsim.departure_time_model` is the authoritative description):
  - a person whose diary gives a shift class (early, late, evening) keeps the diary's times and is only de-rounded: the de-rounding draw, else its mirror, else no shift;
  - a person of class `other` takes today's mapped offset unless it would make them a shift person, then the same fallback order;
  - nobody enters or leaves a class; any change raises.
- Shift persons stay in the ranking base, so everybody else's mapping is unchanged. No extra random numbers are drawn.
- The switch is read at both call sites (the trip stage `synthesis.population.trips` and the reporting-day stage `braunschweig.synthesis.commute_day.trips_day_stage`) and must resolve to the same value. It acts for `derounded` and `srv_mapped` and is inert for `eqasim_uniform` only; with `false` the model is byte-identical to the build before the guard.
- **ASSUMPTION 1:** inside a class window the diary's reported time stands. SrV does not calibrate the start time of persons with a shift class.

## Rejected

- **The class as a third dimension of the mapping cells, with an SrV reference per class:** needs a new reference table and a deeper coarsening ladder on small SrV counts.
- **Clamping an offset to the window edge:** heaps persons on one minute.
- **Rebuilding the reference once more:** decision 12 of ADR-0219 tried exactly that.

## Consequences

- PopulationSim solves again: the branch edits `braunschweig/popsim/stage/config_keys.py` and the donor adapters `braunschweig/popsim/sources/{base,mid,entd}.py`, which the PopulationSim stage hashes (accepted by the owner, 2026-12-10). The trip stage token changes too, but `work_time_classes` was already part of it before this branch (it only moved from the deferred helper names to `_HELPER_MODULES`), and the PopulationSim token stops at the trip stage (`_TOKEN_CLOSURE_BOUNDARIES` in `braunschweig/popsim/stage/__init__.py`).
- The first-departure fit of cells with shift persons can move away from the SrV curve. The SrV first-departure distribution remains a calibration target for the other persons only.
- Persons who share a diary keep its times within the de-rounding width; how many diaries stand behind the shift classes is bounded for the early and late classes by the acceptance point of ADR-0219 decision 11 (at least 30 effective diaries each); the evening class has no such bound.
- Runtime: the guard costs one extra stay-reading pass per candidate.

## Evidence

- Tests: the class-guard tests of `tests/test_departure_time_model.py` (off path: `test_guard_off_is_byte_identical`; inert for `eqasim_uniform`: `test_eqasim_uniform_ignores_the_guard`); `tests/test_popsim_trips_stage.py::test_run_keeps_every_work_time_class`; `tests/test_commute_day_plan_replacement.py::test_replaced_chains_keep_their_class`.
- Production: the [run manifest](../runs/shift-days-round-two-prod100-2026-12-11.yml) of the second-round full run records how many persons the guard keeps in their class.
