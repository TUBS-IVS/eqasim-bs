# ADR-0216 · 2026-12-02 · The 2025 work potentials are written by a standalone release script

- **Status:** active (branch `feature/i709-workplaces-2025`). Part B of umbrella issue #709. A tool, not a model change: the model reads a release only when the owner points `building_potentials_path` at it; nothing in any config does so yet.
- **Numbering:** ADR-0216 is the next free id; checked on 2026-12-02 in `docs/decisions`, all local and remote branches, the history of `docs/decisions` on all refs and the files of the open pull requests (none open; highest id taken: ADR-0215).
- **Issue:** #709. Builds on [ADR-0215](ADR-0215-suppressed-municipal-workplace-cells-are-estimated-from-the-district-residual.md) (the municipal employee counts it distributes by).
- **Numbers:** none are copied here. Pinned sites: `docs/registry/data/workplace_pinned_sites.yml`; district totals: `docs/registry/data/etr2025_employed_by_kreis.yml`; the totals before and after of each release are in its local `release.json` and `HANDOVER.md`.

## Context

The delivered building potentials (`08_redistribution.gpkg`, record `building_potentials_redistribution`) carry the work weights of the TUBS-IVS potentials pipeline. The owner wants the municipal weights to follow the 2025 employee counts and a few evidenced sites to carry their reported headcount. The rules will later be handed to the author of the pipeline, who should deliver them himself.

## Decision

1. **A standalone script, run by hand before the model**, `scripts/prepare_workplace_potentials.py` with the rules in `braunschweig/data/building_potentials_release.py`. It writes a **release** (new directory, never overwritten: GeoPackage with only `assigned_Workers` changed, ledgers, hash manifest, a generated `HANDOVER.md`). It is an interim layer until the pipeline delivers the rules itself; `HANDOVER.md` says so.
2. **Municipal targets:** a district total is split over its municipalities in proportion to the 2025 municipal employees at the workplace (with the ADR-0215 estimates). Municipalities without a municipal value keep their weight and their weight is taken off the district total first (`no_total`); a municipality with a target but no weighted building leaves its target unplaced (`no_building`), and more than 1 % of a district total unplaced raises.
3. **District totals:** by default the ETR 2025 employed persons per Kreis (`--kreis-totals etr2025`), switchable to the sums of the delivered weights (`delivered`). ASSUMPTION: the delivered weights count all employed persons (not only employees subject to social insurance), hence ETR. The delivered file does not state its universe, so this stays open; the switch keeps both readings one flag apart. District totals do not change model results by themselves: the attraction vector splits each municipality's employee total by the potential share inside the municipality (`braunschweig.gravity.taz_margins.build_dest_attraction_per_taz`), and the candidates carry the weights keyed by municipality (`braunschweig.locations.work`), so only the relative weights inside a municipality or a district count. Read from the code; not measured.
4. **Pinned sites:** a hand-edited table (`workplace_pinned_sites.csv`); only rows with `status = apply` act. A site gets `min(headcount, max_site_share x municipal target)` with `max_site_share = 0.9` (an ASSUMPTION: a bound that leaves the rest of the municipality some weight, not a literature value), split over its buildings by previous weight; the rest of the municipality is scaled to the target. ASSUMPTION: a reported headcount (persons, full-time equivalents, lower bounds as stated in the table) is comparable with the municipal target (employees at the workplace). Sites whose evidence does not establish a 2025 headcount stay `review`.

## Rejected options

- **An in-model weight layer** (a stage that rescales the weights on every run). It would put the interim rules into the model's hash and caches and hide them from the pipeline author; a release file is inspectable (its ledgers and `HANDOVER.md`), comparable with the delivered file row by row and reversible by one config path. A reasoning-based choice, not measured.
- **Zone-level transfer ledgers** (moving weight between source zones with a ledger per donor zone). The evidence names municipalities and sites, not donor zones; a ledger would invent a donor allocation that no source establishes (audit of 2 December 2026: transfers need an evidenced donor pool). Not measured.

## Consequences

- **No model result changes** until the owner approves a release and sets `building_potentials_path` (feature record `workplace_weights_2025`, production not enabled).
- The ETR table holds the values at the precision the publisher allows to pass on (one decimal of thousands); the publisher's imprint is paraphrased in its record.
- Not covered: the temporal (shift-day) part of #709 and any change of the delivered zone targets; the zones with a delivered target of zero are listed in each `HANDOVER.md` for the pipeline author.

## Evidence

Tests `tests/test_building_potentials_release.py`, `tests/test_prepare_workplace_potentials.py`. The first release `2025a` is a local data product (record `building_potentials_workplaces_2025`); no run manifest: no model run was made.
