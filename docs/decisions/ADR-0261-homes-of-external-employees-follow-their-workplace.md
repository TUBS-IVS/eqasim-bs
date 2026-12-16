# ADR-0261 · 2026-12-16 · Draw the homes of external employees from their workplace, and the entry gate from home and workplace

- **Status:** Active, local implementation. Measurement done ([run manifest](../runs/incommuter-homes-2026-12-16.yml));
  owner approved the gate slope correction on 2026-12-16; merge review open. Extends
  [ADR-0029](ADR-0029-incommuter-injection-with-mode-balancer.md) and
  [ADR-0256](ADR-0256-external-worker-reporting-days.md).
- **Scope:** Employees who work in the region and live outside it (worker in-commuters with a real home in the ring,
  `cordon_incommuter_real_origin`). Students from outside, out-commuters and weekly commuters are not touched.

The BA commuter table gives the home Kreis of an external employee, not the Gemeinde.
`braunschweig.data.cordon.incommuter_origins.incommuter_origin_homes` drew the Gemeinde inside that Kreis by population
alone and ignored the workplace, which is already known. A Gemeinde at the far end of the Kreis was as likely as one at
the region's border. The entry gate was drawn before the home, from the Kreis alone
(`braunschweig.data.cordon.gate_assignment.sample_gate_per_agent`), so gate and home did not know each other either.

## Decision

1. **Weight of a home Gemeinde for a workplace Gemeinde:** the official flow where the Pendlerrechnung lists one, else a
   fitted estimate (population x exp(-slope x km) x km^-exponent, straight line, floor 2 km) capped at the largest flow
   the published lists leave possible. The weights are shares within a pair of home Kreis and workplace Gemeinde. The BA
   Kreis totals stay the only volume control; official flows are weights, never counts.
2. **Outside the table:** a workplace Gemeinde or home Kreis without rows uses population times the fitted distance rule
   (fallback, counted and logged as a rate).
3. **Gate:** every external employee with a real home in the ring draws its gate by capacity^exponent x exp(slope x (km
   home-gate + km gate-workplace)), straight lines. The draw comes before the mode step, so it covers every such
   employee, not only the car commuters. The slope is the own key `braunschweig.incommuters.home_gate_work_slope_per_km`
   (value in `configs/base_bs.yml`). It is fitted to the fastest gate on the free-flow car network by
   [fit_gate_slope.py](../runs/artifacts/incommuter-homes-2026-12-16/scripts/fit_gate_slope.py)
   (maximum likelihood over the gates, rounded to two decimals); the target is a model quantity, not observed gate
   counts. The capacity exponent is still the `cordon_gravity_capacity_exponent` of the gate stage. The slope of that
   stage (`cordon_gravity_beta`) is an unfitted default and was never fitted to a two-part way. An agent without a
   Gemeinde in the ring keeps the gate drawn from its Kreis with the old slope (fallback, counted).
4. **One switch**, `braunschweig.incommuters.home_by_workplace_distance_enabled`. Off in code, on in
   `configs/base_bs.yml` (fixture configs use another ring width, and the stage refuses a table built for another ring).
   Off is byte-identical to the frames before the switch. Homes and gates use their own generator, so every draw made
   before the homes is unchanged; with the switch on, the main generator no longer draws the population-only homes, so
   its later draws differ.
5. **PopulationSim is not touched.** The change lives in the in-commuter stage alone.

## Evidence

Observed reference: Pendlerrechnung der Laender 2024, municipality flows of the Pendleratlas of the Statistische Aemter
der Laender, published 2025-10-23 ([data record](../registry/data/pendlerrechnung_2024_flows.yml)). Per Gemeinde it
lists the ten largest inbound and the ten largest outbound flows of at least 10 persons; it includes civil servants and
self-employed, the BA table does not. A pair without a listed flow is not zero but censored at the smaller of the two
bounds, and the fit uses a negative binomial likelihood with that censoring. Reproduce with
`scripts/build_incommuter_origin_weights.py` (the fit is logged as `[fit]` lines).

Negative log-likelihood on the full pair set of 43,312 pairs (the committed fit, parameters in the header of
[the weight table](../registry/data/incommuter_origin_weights.yml)); held out = one workplace Kreis at a time:

| Rule for the home Gemeinde | Negative log-likelihood | Held out |
| --- | ---: | ---: |
| population only (before) | 2,563.5 | 2,597.0 |
| population x exp(-slope km) x km^-exponent (chosen) | 1,857.5 | 1,934.8 |

The first measurement (21,305 pairs of 19 Kreise, archived run `prod100_cold_20261205`, same likelihood, straight-line
distances with floor 2 km) ranked four rules. It is the basis of the rejected options below and is not the committed
fit. Its design note is local (`docs/superpowers/specs/`, gitignored).

| First measurement | Negative log-likelihood | Held out |
| --- | ---: | ---: |
| population only | 2,550 | 2,584 |
| population x exp(-0.110 km) | 1,891 | 1,924 |
| population x km^-2.573 | 1,874 | 2,040 |
| population x exp(-0.050 km) x km^-1.599 | 1,829 | 1,914 |

The effect on commute length, attendance, the gate detour and the gate volumes is measured on the paired 100 % replay
of the stage: [run manifest](../runs/incommuter-homes-2026-12-16.yml), with the criteria, the first replay that failed
one of them and the second one after the gate slope correction. Figures live there, not here.

## Rejected options

- **Population only (before):** worst in both columns of the first measurement and of the committed fit.
- **Exponential decay only, or power law only:** both lose to the product in the first measurement, the exponential by
  35 (in sample) and 10 (held out), the power law by 45 and 126 (table above). The committed fit was run for the
  product only (and population only); the two single-form rows are not repeated on the full pair set.
- **The slope of the gate stage for the two-part way home - gate - workplace:** tried in the first replay and failed
  the detour criterion (see the manifest); that slope is an unfitted default for a different distance.
- **Always the fastest gate:** free flow ignores congestion, and one fixed best gate per pair of home and workplace leaves
  no spread over nearly equal ways. The fitted slope keeps that spread.
- **New homes with the old gate draw:** in the first measurement, among 42,601 cars with a real home, the way home -
  gate - workplace was more than 1.5 times the direct way for 37.7 % with today's homes and would be 52.0 % with new
  homes and today's gate draw. The gate must follow the home.

## Limits

- The ten-largest rule favours strong, mostly short flows. The censored likelihood accounts for the rest, but the split
  among unlisted Gemeinden is an estimate.
- An unlisted flow gets min(estimate, bound), not its conditional expected value. An independent check put the effect of
  this at about 4.8 % of persons living in another municipality and 0.1 km in the mean distance. It is not corrected.
- Using the official flows directly leaves no independent test of them. The held-out test covers the distance rule only.
- The slope and the exponent of the home distance rule (decision 1) trade off against each other; read them as one
  curve, not as two separate findings.
- The gate slope is fitted to free-flow times without congestion; no observed gate counts by home exist. Gates exist
  only on motorways, trunk roads and primary roads (`cordon_gate_road_classes`), so employees who cross the border on
  smaller roads are concentrated on the nearest federal road; the manifest names the gate that rises most and why its
  volume is unchecked.
- Persons without a home in the ring keep the Kreis gate and its old slope.
- `home_choice` counts in `incommuters_report.json` cover all registered employees, before the day rates keep part of
  them from travelling. The shares are therefore not shares of the persons simulated on the model day.
- A run on part of the region (`braunschweig.political_prefix`) has a smaller ring; table rows of workplaces outside the
  region or homes outside its ring are dropped (counted, logged), and the remaining weights keep their ratios.
- The table covers the Gemeinden inside the 45 km ring. Employees whose Kreis has no Gemeinde in the ring keep today's
  placement (the `far` count).
- Official flows without a partner in the pair table (in the first measurement twelve, most from abroad or of unknown
  origin, code 99) are not used.
- The Pendlerrechnung counts persons of 2024, the BA table those of June 2025 (SvB only): ASSUMPTION that the shares
  within a Kreis do not differ between the two.

## Consequences

- The new keys enter the config of the stage. The cache token of `braunschweig.synthesis.incommuters` changes, and that
  of `braunschweig.synthesis.student_incommuters`, which lists the new helper module as an unused deferred helper. The
  weight table is digested only with the switch on.
- Licence: attribution "Statistische Aemter der Laender, Pendlerrechnung 2024, dl-de/by-2-0". The weight table also uses
  BA Kreis totals and VG250-EW but contains shares only, no BA counts. The terms of the BA commuter workbook allow
  storing, passing on, reproducing and distributing it with the source, and own calculations if they are labelled as
  such; original contents must not be altered. The table holds shares we calculated, so committing it is within those
  terms; the data record and the label requirement are in
  [the data record](../registry/data/incommuter_origin_weights.yml).
- Validation: none. The fit measures how well the rule explains the official flows; nothing compares the model's
  commute lengths with an observed distribution. Convergence or a smoke is not validation. Feature record:
  [incommuter_home_choice](../registry/features/incommuter_home_choice.yml).
