# ADR-0261 · 2026-12-16 · Draw the homes of external employees from their workplace, and the entry gate from home and workplace

- **Status:** Active. Measurement done ([run manifest](../runs/incommuter-homes-2026-12-16.yml));
  owner approved the gate slope correction on 2026-12-16; merge review open. Extends
  [ADR-0029](ADR-0029-incommuter-injection-with-mode-balancer.md) and
  [ADR-0256](ADR-0256-external-worker-reporting-days.md).
- **Amended by [ADR-0322](ADR-0322-the-gate-of-long-trips-is-the-fastest-one-on-the-nationwide-network.md) (2027-01-02, issue #829):**
  an employee without a Gemeinde in the ring takes the gate with the shortest car time. The gate drawn from its Kreis
  (decision 3, Limits) is only the fallback.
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
   (fallback). Its share among the persons with a Gemeinde in the ring is logged as a rate, warns above 5 % and stops
   the stage above `braunschweig.incommuters.home_rule_only_max_share` (value in `configs/base_bs.yml`, ASSUMPTION:
   chosen, not sourced), so that a changed key format cannot send the workplaces silently to the rule. Two exceptions:
   the limit does not apply for fewer than 100 such persons (the warning stays), and home Kreise that are workplace
   Kreise of the table are left out of the share the limit is compared with, not out of the log. The table has no rows
   for homes inside its own region; this matters only for a run on part of the region.
3. **Gate:** every external employee with a real home in the ring draws its gate by capacity^exponent x exp(slope x (km
   home-gate + km gate-workplace)), straight lines. The draw comes before the mode step, so it covers every such
   employee, not only the car commuters. The slope is the own key `braunschweig.incommuters.home_gate_work_slope_per_km`
   (value in `configs/base_bs.yml`). It is fitted to the fastest gate on the free-flow car network by
   [fit_gate_slope.py](../runs/artifacts/incommuter-homes-2026-12-16/scripts/fit_gate_slope.py)
   (maximum likelihood over the gates, rounded to two decimals); the target is a model quantity, not observed gate
   counts. The capacity exponent is still the `cordon_gravity_capacity_exponent` of the gate stage. The slope of that
   stage (`cordon_gravity_beta`) is an unfitted default and was never fitted to a two-part way. An agent without a
   Gemeinde in the ring keeps the gate drawn from its Kreis with the old slope (fallback, counted).
4. **One switch**, `braunschweig.incommuters.home_by_workplace_distance_enabled`, on by default in code and in
   `configs/base_bs.yml`. The two fixture configurations with a 30 km ring (`configs/fixtures/config_popsim_mid_braunschweig.yml`
   and `config_popsim_open_braunschweig.yml`) switch it off by name, because the table is built for the 45 km ring and
   the stage refuses a table built for another ring. Off is byte-identical to the frames before the switch. Homes and gates use their own generator, so every draw made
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

Four rules are compared by their negative log-likelihood on the full pair set of the weight build: every Gemeinde (446) of the
19 home Kreise that have a Gemeinde in the ring against each workplace Gemeinde of the region that has a BA Kreis total.
The committed weight table keeps only the homes in the ring (294 home Gemeinden, 29,217 rows), so these pairs are more
than its rows. Figures: [home_rules.csv](../runs/artifacts/incommuter-homes-2026-12-16/home_rules.csv), made by
[compare_home_rules.py](../runs/artifacts/incommuter-homes-2026-12-16/scripts/compare_home_rules.py); the parameters of
the chosen rule are in the header of [the weight table](../registry/data/incommuter_origin_weights.yml). Held out = one
workplace Kreis at a time. Result: the chosen rule, population x exp(-slope x km) x km^-exponent, has the lowest (best)
value both in sample and held out; population only, the rule before, has the highest in both.

The effect on commute length, attendance, the gate detour and the gate volumes is measured on the paired 100 % replay
of the stage: [run manifest](../runs/incommuter-homes-2026-12-16.yml), with the criteria, the first replay that failed
one of them and the second one after the gate slope correction. Figures live there, not here.

## Rejected options

- **Population only (before):** worst in sample and held out
  ([home_rules.csv](../runs/artifacts/incommuter-homes-2026-12-16/home_rules.csv)).
- **Exponential decay only, or power law only:** both lose to the product in sample and held out (same file). Between
  the two, the power law is better in sample and the exponential held out.
- **The slope of the gate stage for the two-part way home - gate - workplace:** tried in the first replay and failed
  the detour criterion (see the manifest); that slope is an unfitted default for a different distance.
- **Always the fastest gate:** free flow ignores congestion, and one fixed best gate per pair of home and workplace leaves
  no spread over nearly equal ways. The fitted slope keeps a spread, which reflects how well straight line and capacity
  predict the fastest gate; it is not a measured behaviour.
- **New homes with the gate drawn from the Kreis:** the way home - gate - workplace is more than 1.5 times the direct
  way for far more drivers than with the gate drawn from home and workplace
  ([manifest](../runs/incommuter-homes-2026-12-16.yml); the figures cover the drivers who visit in both arms). The gate
  must follow the home.

## Limits

- The ten-largest rule favours strong, mostly short flows. The censored likelihood accounts for the rest, but the split
  among unlisted Gemeinden is an estimate.
- An unlisted flow gets min(estimate, bound), not its conditional expected value. The size of this effect is not
  measured in the repository; it is not corrected.
- Using the official flows directly leaves no independent test of them. The held-out test covers the distance rule only.
- The slope and the exponent of the home distance rule (decision 1) trade off against each other; read them as one
  curve, not as two separate findings.
- The gate slope is fitted to free-flow times without congestion; no observed gate counts by home exist. The fit uses
  the visiting drivers with a real home and is applied to all persons with a home in the ring, transit users included.
- The simulation routes a person with a real home from that home to the workplace: `build_incommuter_frames` hands the
  real home point to the trips and activities, and the gate is no location of the plan. Since
  [ADR-0262](ADR-0262-drivers-from-outside-depart-by-the-direct-way.md) a driver with a real home departs by the direct
  network time home - workplace; for these drivers the gate now sets only the mode band (the distance gate - workplace)
  and the fallback when no direct time exists. Transit users keep the straight-line rule (ADR-0217, decision 9). Gate
  counts are no road volumes and are not compared with traffic counts. The measurement behind the change (departure over
  the gate against the direct way, drivers only, by home inside or outside the cordon) is in the
  [manifest](../runs/incommuter-homes-2026-12-16.yml).
- Persons without a home in the ring keep the Kreis gate and its old slope.
- `home_choice` counts in `incommuters_report.json` cover all registered employees, before the day rates keep part of
  them from travelling. The shares are therefore not shares of the persons simulated on the model day.
- A run on part of the region (`braunschweig.political_prefix`) has a smaller ring; table rows of workplaces outside the
  region or homes outside its ring are dropped (counted, logged), and the remaining weights keep their ratios.
- The table covers the Gemeinden inside the 45 km ring. Employees whose Kreis has no Gemeinde in the ring keep today's
  placement (the `far` count).
- Of the 323 published flows into the region, 10 (600 persons) have no partner in the pair table and are not used;
  five of them (435 persons) come from a home code 99 (abroad or unknown). The other 313 flows (36,573 persons) enter
  the fit. The committed table has 312 official rows: one fitted flow (home 15090535, workplace Kreis 03103, 200
  persons) has its home outside the ring, so it informs the fit but has no table row. Source: the log of a rebuild with `scripts/build_incommuter_origin_weights.py` (`[join]` and `[fit]` lines),
  which gives both committed CSV files byte for byte.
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
