# ADR-0263 · 2026-12-17 · Secondary chains are repaired until their desired distances can connect their fixed ends

- **Status:** active
- **Amended by [ADR-0267](ADR-0267-mixed-secondary-chains-are-repaired-on-their-motorised-legs-only.md)** (2026-12-17, issue #818): a mixed chain (motorised legs next to walk or bicycle legs) is repaired on its motorised legs only, behind the key `secondary_chain_repair_mixed_chains` (default `motorised_legs`, OFF value `all_legs`); every other chain keeps the two phases of this record.
- **Who decided what:** the programme owner asked for chains that can connect their ends (goal G1 of the design spec of
  16 December 2026, issue #818). The choice of the two-phase rule and of the default was made by the session that
  wrote this ADR and its code (Claude) from the replay below. The programme plan fixes the pass criteria before the run.

## Context

A secondary chain runs between two fixed ends (home, work, education or a portal) over one or more free stops. The stage draws a
desired Euclidean length for every leg, independently of the other legs and of the distance between the ends (ADR-0026,
ADR-0260). Such a set of lengths can be impossible: a leg longer than the others plus the gap between the ends, or legs that
together are shorter than the gap. The solver then cannot close the chain, and the placed legs follow the anchors instead of the
desired lengths. The replay of ADR-0260 had shown this for chains between two different places, most of all-walk chains among them
([run manifest](../runs/secondary-distance-layers-2026-12-16.yml)). Chains with a direct round trip are never touched: with the
shared distance of the production configuration they are feasible by construction (ADR-0026); without it they keep their two
independent draws as before.

**What upstream does.** In eqasim-org/eqasim-france at commit `8120f90` (the state of 14 December 2026), `rda.py` in
`synthesis/population/spatial/secondary/` holds the class `FeasibleDistanceSampler` (`maximum_iterations = 1000`). It redraws
all legs of a bounded chain, keeps the draw with the smallest `calculate_feasibility` and stops at 0. Our solver path had no such
step: the first draw went to the solver whatever its feasibility. Feasibility itself is upstream's own
`calculate_feasibility`, which the repair imports instead of re-implementing.

## Decision

- **D1. Two phases, in `braunschweig/synthesis/locations/secondary_chainsolvers/chain_repair.py`.**
  1. Phase one is upstream's rule. A redraw repeats the leg's own draw (same layer, mode, travel-time band and region factor;
     the subtype is not drawn again). The first feasible draw wins; otherwise the least infeasible one is kept.
  2. Phase two, only for what phase one leaves: the longest leg of the kept draw is drawn once from the values of its own layer
     cell that make the chain feasible, with the cell's own weights. A cell without such a value sets the leg to the nearest
     bound of the admissible interval; the chain is counted as clamped. The result is feasible.
- **D2. Phase two draws from the admissible values and does not redraw.** A number of failed redraws would not show that no
  admissible value exists, and a redraw loop has no end that is certain. The interval is computed exactly from the other legs
  and the gap (`feasible_interval_m`), so the draw is one step and its outcome is one of two counted cases.
- **D3. The default is `redraw_then_longest_leg`.** `secondary_chain_repair` takes `off`, `redraw` or this value;
  `secondary_chain_repair_max_draws` (default 1,000, as upstream) and `secondary_chain_repair_warn_share` (default 0.05) are
  configurable, in `configs/base_bs.yml` and in the stage's `configure()`. `off` is byte-identical to the state before this
  record (plan frame, distance bytes and the state of the shared random stream; pinned on the branch's own code by
  `test_off_and_none_give_the_same_frame_bytes_and_random_state` in `tests/test_secondary_chain_repair_stage.py`; the proof
  against `main` is the base arm of the replay, criterion 1 of the [run manifest](../runs/secondary-chain-repair-2026-12-16.yml)).
- **D4. A generator per chain.** Redraws use their own `RandomState`, seeded from the run seed, a fixed offset, the person and
  the chain's first activity index (`chain_generator`). The shared random stream is consumed by the first draw exactly as
  before. So a chain that is feasible at the first draw keeps its distances, the solver seed is the same as with the repair
  off, and the result does not depend on the order in which chains are processed. In two-pass mode the fallback for chains the
  solver failed on in pass 1 draws from the shared stream, so a repair that changes which chains fail shifts the first draws and
  the seed of pass 2 by design; the replay covers pass 1 (0 failed chains there).
- **D5. A chain is feasible up to `FEASIBILITY_TOLERANCE_M` (1e-6 m).** A chain whose longest leg equals the sum of the others
  (a clamp result, or a coincidence of a same-point chain) leaves a rounding remainder of about 1e-12 m. Without the tolerance
  such a chain counts as infeasible and is redrawn, and the criterion "feasible chains are unchanged" fails
  ([run manifest](../runs/secondary-chain-repair-2026-12-16.yml), first run).
- **D6. Reporting.** The stage logs and writes to `secondary_locations_report.json` the five outcomes (feasible at the first draw,
  repaired by redraw, by the longest leg, clamped, left), overall, by chain type and by mode class, and for the changed legs by
  mode the implied speed and the number beyond the plan-check limits for walking and cycling
  (`braunschweig/matsim/simulation/plan_check_limits.py`). Clamped plus left above the warn share is a warning, overall and for
  each mode class with at least 100 chains.

## Rejected options

An exploratory probe during the design, not committed and not part of the replay, informed the first two options; the committed
replay ran only `off`, `redraw` and the hybrid.

- **Close what is left proportionally** (scale all legs of the chain until it connects): the probe showed no measurable gain
  over the upstream rule.
- **The longest-leg rule alone, without phase one.** It repairs every chain, including those between two different places, but
  it changes the longest leg of every infeasible chain, and in chains back to the same point it cuts the long excursions (the
  probe showed a worse leisure fit). The upstream redraw repairs most chains by drawing complete sets, so the rule runs only
  for the rest.
- **`redraw` alone as the default.** It leaves chains infeasible, so it breaks G1 by construction; the decision row of the design
  spec says it is never adopted by rule. It stays as a mode for comparison and diagnosis.
- **Relative deviation in the solver score:** needs a solver change and rescales the distance weight; out of scope here.

## Evidence

All figures, the criteria table and the arms are in the [run manifest](../runs/secondary-chain-repair-2026-12-16.yml); its
committed tables are the owner of every number. The replay compares three arms on the archived 100 % run with the code under
test (`off`, `redraw`, `redraw_then_longest_leg`), without MATSim.

## Consequences

- The secondary location stage recomputes (new config keys, new code path). No PopulationSim stage changes.
- The walk and bicycle limits moved from `plan_check.py` to `plan_check_limits.py`, which changes `plan_check.py`. The stages that
  hash it get a new cache token and rerun once: analysis_suite, simwrapper_export, cut_schedule, supply_gtfs, simulation/prepare,
  incommuters, student_incommuters, portal_trips/stage and outside_tour_modes/stage.
- **Limit.** The repair changes the desired lengths, not the places the ends are in. The share of walk legs whose desired length
  lies beyond the plan-check limit for walking does not fall but rises; the manifest states the figures and splits them by chain
  type. Most of these legs are in chains between two different fixed ends. That count is an upper bound for what the fixed ends
  cause, since the other two mechanisms act there too; the group mixes work ends (#359) and education ends (#279). The rest are
  in chains that return to their start point, where the long lengths come from the distance layer's own tail and from walk legs
  that bridge the difference of motorised legs. That part stays with this programme (#818). This ADR does not solve either.
- ASSUMPTION: a feasible set of desired lengths is the better input for the solver, even where the repaired length is no draw of
  the leg's original cell (clamped chains). The replay measures the fit to MiD W12 and the share leaving the home municipality
  against SrV 2023; it does not validate the repaired lengths against observed chains.
- Open: the walk-leg limit (#359, #279, #818) and the distance weight of the scorer (ADR-0230, issue #78).
