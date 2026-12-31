# Wolfsburg substitute rules (inventory)

SrV 2023 does not survey Wolfsburg (`03103`), so every SrV-anchored value needs a substitute. This note lists each
quantity once: the kind of substitute, the owning symbol, the deciding ADR and whether a leave-one-Kreis-out backtest
exists. The decision order that sorts them is [ADR-0269](../../decisions/ADR-0269-wolfsburg-substitute-rules-follow-one-decision-order.md);
the evidence for its two backtested quantities is the committed bundle named there. This note holds no figures.

Rule letters are the order of ADR-0269 decision 1: **(a)** Wolfsburg's own data on the anchor's own basis (census, registers, the MiD Wolfsburg row of the blended targets), **(b)** SrV region value moved by the
MiD odds ratio (only where the backtest beats copying), **(c)** plain SrV region value, **(d)** a stand-in area kept as
an ASSUMPTION under its own ADR.

| Quantity | Rule | Owning symbol | Deciding ADR | Backtest |
|---|---|---|---|---|
| Five household income bands, all soft goals (the district mean is only reported against its own INKAR factor) | (c) | `braunschweig.popsim.income_balance` reads the SrV region total for 03103 | ADR-0269, ADR-0277 | no |
| `has_ebike` (households with an e-bike) | (b) | `scripts/build_blended_kreis_targets.py` `build_has_ebike`; formula `braunschweig.popsim.blended_targets.odds_transfer` | ADR-0205 decision 1 | yes (rows `has_ebike`) |
| `trip_class` (persons by trips per day; hard control, also the mobility reference of the participation check) | (c) | `scripts/build_trip_class_target.py` `build_trip_class_target` | ADR-0269 (amends ADR-0205 decision 2) | yes (rows `trip_class_p36_1`) |
| Leisure and escort participation | (c) | `scripts/build_participation_target.py` `build_participation_target` | ADR-0205 decision 3 | yes (bridging the MiD purpose shares does not help) |
| Work and education participation | (c) | same builder | ADR-0205 decision 3 | no |
| Education by age | (c) | `scripts/build_participation_universe_targets.py` `build_education_by_age_target` | ADR-0205 decision 3 | no |
| Work by employment status | (a) + (c): Wolfsburg's own employment margin times the region's conditional rates | same file, `build_work_by_employment_target` | ADR-0205 decision 3 | no |
| Own-workplace visit by status | (a) + (c): Wolfsburg's margins times regional rates, `source` = `srv_region_unsurveyed` | same file, `build_own_work_by_status_target` | none names this control; the Feature Registry record `participation_universe_controls` does | no |
| Economic status, cars, bicycles, employment status, public-transport ticket groups | (a): the MiD Wolfsburg row of the blended targets (their blend falls back to MiD) | `braunschweig.popsim.blended_targets.blend_kreis_target`; builder `scripts/build_blended_kreis_targets.py` | ADR-0205 decision 3 | not needed, own data |
| Work-time class (early and late shares) | (d): SrV workers with a Wolfsburg workplace, weighted by Wolfsburg's census school mix; the region value is the alternative | `scripts/build_work_time_class_target.py` (`wolfsburg_rule` variants) | ADR-0219 decision 6 | no |
| Student targets and student absence | (c): the regional SrV value (rule "A21" in the code); the student mix itself is a model measurement with an own Wolfsburg row | `braunschweig.popsim.student_targets` (`WOLFSBURG_CODE`), `braunschweig.data.education.student_flows_inputs` (`AREA_WOLFSBURG`) | ADR-0211, ADR-0212, ADR-0228 | no |
| Commute and education distance reference | (d): the SrV pool of RegioStaR-7 type 72 (Braunschweig plus Salzgitter) | `braunschweig.calibration.srv_distance_targets` (`WOLFSBURG_KREIS`, `PROXY_RS7`) | ADR-0102 | no |
| Free workplace parking (share of free places) | (d): the Braunschweig-centre class (`bs_zentrum`) instead of Wolfsburg's own in-commuter share | `parking_free_share_proxy_classes` in `configs/base_bs.yml` | ADR-0140 (assumption A1-b) | no |
| Secondary-destination references (SrV shares by home Kreis) | no substitute: Wolfsburg households are not in the sample, so there is no Wolfsburg home-area row; the scorer comparison leaves such a home area out when a side has no comparable row, and the scorer's distance weights are one per activity group, region-wide | `braunschweig.calibration.srv_secondary_destinations` (module docstring, `comparable_rows`) | none; a calibration comparison, not a target | no |
| Company-held share of household cars by drive type | (c) for the holder step with `fleet_holder_first_enabled` on, none of the letters otherwise. Margins, and the holder step with the switch off: the base of this quantity is MiD 2023 (Germany), SrV adjusts it only where it surveyed (ADR-0250), so Wolfsburg keeps the MiD value. Holder step with the switch on (production): the rule of the regional survey applies without a home-district term (the mean district effect, ADR-0303), which is rule (c), while the margins stay on MiD, so the two shares differ. Private and company cars are then drawn from tables of their own, so the private cars are not the rest that a differing share leaves behind, as with the switch off; the difference is stated as a limit ([ADR-0303](../../decisions/ADR-0303-the-holder-of-a-household-car-is-drawn-before-the-car.md), "Limits", "The margins of Wolfsburg keep the company shares of MiD") | `scripts/build_household_fleet_margins.py` `company_shares`, `braunschweig/synthesis/vehicles/holder.py`, `braunschweig/synthesis/vehicles/holder_first.py` `draw_holders` | ADR-0250, ADR-0290, ADR-0303 | no |
| Home parking | (c): SrV has no observation for Wolfsburg city; the regional table applies without a local coefficient | `braunschweig.synthesis.vehicles.residential_parking` (log line `[home_parking] pooled SrV transfer to Wolfsburg`) | ADR-0240 | no |

The drive type split and the Euro classes of Wolfsburg's household cars replace the city's own register values because of its company fleet; that is no SrV substitute, see ADR-0290. For the same reason homes in Wolfsburg get no factor of the 5 km electric grid, see ADR-0304.

## Reading the table

- Only `has_ebike` is moved by a MiD odds ratio. Every other SrV-anchored quantity is the plain region value, Wolfsburg's
  own data, a recorded stand-in, or (secondary-destination references) has no Wolfsburg value at all.
- A quantity with no backtest takes rule (c), unless it has a recorded stand-in area, which is rule (d) and stands ahead of (b) and (c): a transfer needs evidence, a copy does not (ADR-0269 decision 1).
  A new backtest for the commute distance or the parking stand-ins is not part of ADR-0269.
- An SrV value without a Kreis dimension (for example the day-absence cells of other adults by age band, ADR-0212) reaches every Kreis, Wolfsburg included, as the region value by construction. No Wolfsburg rule exists for it, so it has no row.
- The distance level of secondary legs (ADR-0260) follows the RegioStaR-7 type of the home municipality and is MiD-based, not SrV-anchored; it is no Wolfsburg substitute and has no row.
- A row of rule (d) changes only by its own ADR.

## Maintenance

One line per quantity, in the quantity's row only. A new SrV-anchored target adds a row here and names its rule letter;
a changed rule changes its row and its ADR, never this note alone.
