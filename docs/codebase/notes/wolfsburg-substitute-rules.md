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
| Home parking | (c): SrV has no observation for Wolfsburg city; the regional table applies without a local coefficient | `braunschweig.synthesis.vehicles.residential_parking` (log line `[home_parking] pooled SrV transfer to Wolfsburg`) | ADR-0240 | no |

## Reading the table

- Only `has_ebike` is moved by a MiD odds ratio. Every other SrV-anchored quantity is the plain region value, Wolfsburg's
  own data, or a recorded stand-in.
- A quantity with no backtest takes rule (c) or (d): a transfer needs evidence, a copy does not (ADR-0269 decision 1).
  A new backtest for the commute distance or the parking stand-ins is not part of ADR-0269.
- A row of rule (d) changes only by its own ADR.

## Possible cleanup, not done

The Wolfsburg Kreis code is defined more than once, among others: `WOLFSBURG_ARS5` in the three target builders,
`WOLFSBURG` in `scripts/build_work_time_class_target.py` and `scripts/backtest_wolfsburg_kreis_transfer.py`,
`WOLFSBURG_KREIS` in `braunschweig.calibration.srv_distance_targets` and in
`braunschweig.data.education.student_flows_inputs`, `WOLFSBURG_CODE` in `braunschweig.popsim.student_targets`,
`WOLFSBURG_AGS` in `braunschweig.calibration.srv_secondary_destinations`, `AREA_WOLFSBURG` in
`braunschweig.calibration.srv_student_reference`.
Merging them into one constant is an optional hygiene task; it changes no value and is outside ADR-0269.

## Maintenance

One line per quantity, in the quantity's row only. A new SrV-anchored target adds a row here and names its rule letter;
a changed rule changes its row and its ADR, never this note alone.
