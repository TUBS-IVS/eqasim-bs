# ADR-0225 · 2026-12-10 · Documented shift sites get a floor per class from public sector statistics

- **Status:** active (switch `braunschweig.shift_days.site_floors_enabled`, default ON). Owner's decisions of 10 December 2026 (round two of issue #709, part 2).
- **Numbering:** ADR-0225 is the id reserved for this part by the round-two plan of issue #709 (0222 is on main, 0223 and 0224 are reserved by sibling branches; checked free across all branches on 2026-12-10).
- **Issue:** #709 (umbrella: workplaces 2025 and shift days).
- **Amends:** [ADR-0219](ADR-0219-shift-days-come-from-a-work-time-class-control-and-a-workplace-exchange.md) decisions 9 and 10: the exchange draws the reserved slots of the floors before its weighted draw; the place weights stay as decided.
- **Numbers:** none from a probe. Values named here are committed table values or parameters set by this decision. The evidence is the run manifest of the full run of round two (pending, see "Evidence").

## Context

The workplace exchange of ADR-0219 moves persons with a shift day onto shift places by weights per place type. Weights alone cannot give a large plant the shift workers it has: the weight is one number per class and place type, not a statement about a site. Public statistics do say how common shift and night work are in a branch, and for a few sites the shift systems are documented.

## Decision

1. **A floor per site and class.** Every documented shift site (a large plant, a hospital) gets a minimum number of persons per shift class (early, late, evening). Share of the class at the site: evening = night share / 3; early and late each = (shift share - night share) / 2 + night share / 3. Floor persons = that share x the workers at the site who take part in the exchange and carry a class read from the trips.
2. **Where the shares come from.** From the WZ 2008 division of the site (`shift_site_sectors.csv`) and the national Mikrozensus 2023 shares of that division (`mikrozensus_shift_work_by_division.csv`); or, for three Salzgitter steel sites without a usable division row, from their own documented shift systems (`shift_site_shift_shares.csv`). A site is in one of the two, never in both.
3. **Reserved slots per home cell.** The floor of a site and class is split over the home cells of the exchange by a balancing step: in proportion to the slots of the site in each cell, limited by the persons of that class living in the cell.
4. **Whole persons.** The split is rounded to whole persons by the cumulative rounding of the running sum per site, with an offset (`site_floors.ROUNDING_OFFSET`, 1e-6), and a refill up to the cut floor (below). The balancing solves each site's factor by bisection until every site that can still rise is within `site_floors.FILL_TOLERANCE_PERSONS` (1e-7 persons) of its cut floor (the floor cut to the site's slots); after the rounding and the cell limit, a refill raises every site that is still below its cut floor, one person at a time, from the cells that still have a person of the class and a slot of the site, so a site ends below its cut floor only where no such cell is left. This is the rule that was built. The plan author also allowed the nearest whole site total with largest-remainder rounding; it was not chosen.
5. **The exchange draws the reserved slots first.** Only then does the weighted draw of ADR-0219 decision 10 run. In a cell with reservations, the reserved slots of all classes are picked before the weighted draw of any class, so an earlier class's draw cannot take a free site slot that a later class's reservation needs; a cell without any reservation draws exactly as without floors. Nobody's day is retimed: only workplaces are exchanged. Every flow between zones and every facility load stays as assigned (the runtime guards of ADR-0219 apply unchanged).
6. **Visible shortfalls.** A floor that slots or persons cannot reach is kept, and its shortfall is named per site and class with its cause: `slots` (not enough slots of the site in the cells), `supply` (not enough persons of the class in the cells) or `class_weight_zero` (the class has weight 0 at the shift places). Report `exchange_site_floors.csv`; the rates are logged.
7. **Comparison run.** A second run of the exchange without floors is computed but not applied; the sensitivity scenarios carry the same reservations.
8. **Switch.** `braunschweig.shift_days.site_floors_enabled` false reads none of the three tables and the exchange output is byte-identical to the one without floors (`tests/test_shift_workplace_exchange.py::test_floors_off_is_byte_identical`, against the frozen golden `tests/fixtures/shift_exchange_off_golden/`).

## Assumptions

- ASSUMPTION: the shift and night shares of a WZ division in Germany hold for a single site of that division in the region.
- ASSUMPTION: night workers are part of the shift workers. Workers in night work rotate through three equally staffed shifts, the other shift workers through two; shift workers are at work on the survey day as often as the site's other workers.
- ASSUMPTION: a floor is a minimum, not a count: early days by the clock also come from staff outside shift systems.
- Amazon Helmstedt is read as warehousing (WZ 52) and Bosch Salzgitter as vehicles (WZ 29); both readings were confirmed by the owner on 10 December 2026.
- The three Salzgitter sites (`flachstahl_huettenwerk_salzgitter`, `europlatinen_salzgitter`, `deumu_salzgitter`) take their shares from the shift systems of the application document of the NLWKN, Anlage 2.1, January 2020 (owner decision of 10 December 2026). The document is offline since December 2026; two independent extracts agree. 3-, 4- and 5-shift systems are read as shift work with night work, 2-shift systems as without. The Flachstahl share is taken over the whole company workforce of 2025 and is a lower bound; the Kokerei is left out. Details: data record `shift_site_shift_shares`.

## Rejected

- **A larger weight for all shift places:** it cannot reach the share of a large plant and would empty ordinary places.
- **A weight per site, fitted in expectation:** needs the same targets and still depends on the draw.
- **SrV shares per destination as allocation targets:** wide intervals; kept as a check.
- **A destination dimension in the PopulationSim control:** the seed has no workplace.
- **Letting a reserved swap cross distance bands inside the home municipality:** it would break the decided property that the commute-day states are identical with and without the exchange; deferred to the owner's gate after the run.
- **A sector value for steel from other surveys:** not comparable in its definition of shift work; not used.

## Consequences

- A floor needs persons with the class in the right home cells; other workplaces of the same cells give them up. Where the cells hold too few, the shortfall is named with its cause (decision 6).
- Sites left without a floor (other divisions without a statistics row, ambiguous activity) are listed in the data records `shift_site_sectors` and `shift_site_shift_shares`.
- PopulationSim is not re-solved by this part: it edits no file under `braunschweig/popsim/` and no input of the PopulationSim stage; the three new tables are read by the exchange stage only.
- The floors rest on national statistics and on counts of 2020, applied to single sites (ASSUMPTION); a floor is a minimum.

## Evidence

The run manifest of the full run of round two (Task 11 of the plan) is pending; no figures are stated here. Tests: `tests/test_shift_site_floors.py`, `tests/test_shift_site_floor_tables.py`, `tests/test_shift_workplace_exchange.py`.
