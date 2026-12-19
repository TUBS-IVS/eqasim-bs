# ADR-0271 · 2026-12-18 · Draw out-commuters' destination Gemeinde from VerBindungen home-cell flows, with distance rank, in production

- **Status:** active
- **Who decided what:** the owner decided in chat on 2026-12-18 to measure the switch separately (it had been removed from PR #839), to add the distance rank after the first measurement ("Ja, mit Rang bauen") and to switch it on in production ("an und push + pr"). The code, the measurements and this record were written by Claude; the change reached main with PR #841.
- **Numbering:** ADR-0271 is the next free id; checked on 2026-12-18 across all remote and local branches and the open pull requests (the highest id taken is ADR-0270).
- **Issue:** #419.
- **Numbers:** every figure is a model output or a BA observation recorded in the two run manifests named under Evidence; none is stated here.

## Context

Out-commuters take their destination Kreis from the BA Pendleratlas. Inside that Kreis, production chose the Gemeinde in the ordinary primary-location assignment among the external Gemeinde workplaces of `braunschweig.data.external_workplaces`, whose sizes split the Kreis flow by population. Nothing observed placed a worker in a particular Gemeinde. #419 test state F carried an undeclared switch, `braunschweig.verbindungen.external_workplaces_by_home`, that redraws the Gemeinde from the VerBindungen 2019 flows out of the worker's home cell. It had never been measured and was removed from #839.

## Decision

Switch on `braunschweig.verbindungen.external_workplaces_by_home` in `configs/base_bs.yml`. The rule is described once in the module docstring of `braunschweig/locations/synthesis/external_destinations.py` and in the feature record `verbindungen_external_destinations`. In short: the Kreis stays, the Gemeinde is drawn from the home cell's VerBindungen flows into that Kreis, and the drawn Gemeinden of each (home cell, Kreis) group go to its workers by donor commute distance rank, as ADR-0164 does for production. Workers without a covered pair keep the production Gemeinde (counted fallback).

## Evidence

Both runs had their bounds pre-registered before any ON output existed and are compared with the BA out-commuter table by Gemeinde, June 2025 (committed; data record `ba_pendler_gemeinden_zgb_2025`):

- [`docs/runs/i419-verbindungen-external-destinations-100pct-2026-12-18.yml`](../runs/i419-verbindungen-external-destinations-100pct-2026-12-18.yml): the switch as in F, without rank. It fits the BA Gemeinde flows clearly better in every home Kreis and passes all guards, but narrowly fails the distance-matching follow-up.
- [`docs/runs/i419-verbindungen-external-destinations-rank-100pct-2026-12-18.yml`](../runs/i419-verbindungen-external-destinations-rank-100pct-2026-12-18.yml): the same draw with the distance rank. It fits the BA flows as well and passes the distance-matching bounds.

## Consequences and limits

- **Behaviour change in production:** a large share of out-commuters get another Gemeinde in the same Kreis, mostly nearer; every stage downstream of the primary locations recomputes, PopulationSim does not.
- **Not yet measured:** a full run with the switch on (day plans, MATSim); the evidence covers the workplace assignment only, one seed.
- **Reference limits:** the BA table counts sozialversicherungspflichtig Beschäftigte only, and VerBindungen is probably derived from BA records, so the result reads "closer to the BA 2025 Gemeinde flows", not a behavioural validation.
- **Assumption:** VerBindungen removes relations below 10 commuters, so small destination cells take no share inside a covered group (stated in the module docstring).

## Rejected options

- **Keep the production Gemeinde choice:** rejected; it ignores where the jobs are and fits the BA Gemeinde flows far worse (first run manifest, OFF arm).
- **The switch without the distance rank, as in state F:** rejected; it failed the pre-registered distance-matching bound (first run manifest, follow-up), while the ranked variant fits the BA flows equally well.
- **Keep it off until a full production run:** rejected by the owner, as for ADR-0270.
