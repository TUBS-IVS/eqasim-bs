# ADR-0251 · 2026-12-14 · Prepare household HBEFA keys before factor activation

## Decision

[Issue #316](https://github.com/TUBS-IVS/eqasim-bs/issues/316) prepares the
vehicle side. [Issue #688](https://github.com/TUBS-IVS/eqasim-bs/issues/688)
owns the licensed exports, conversion and activation. Missing cold coverage
and the existing use of a pooled 6ab key prevent a safe in-place replacement.

On the strict B29 path, `fleet_hbefa_detail_enabled` adds three inventory
columns after the final audit. Disabling it restores the prior schema.
Historical comparisons in `scripts/replay_fleet_variant_power.py` keep it off.

| Field | Meaning |
| --- | --- |
| `hbefa_target_tech` | Proposed archive technology. Translate through `resolve_vehicle_type` before matching the table. |
| `hbefa_target_emission` | Proposed fleet concept. Keep the existing category and size. |
| `hbefa_target_proxy` | Approximation used for the proposed key. An empty value gives no guarantee of factor availability. |

Routing defaults have blank targets. Other cars start with their current
attributes. The active type ID, XML, `hbefa_proxy` and all calibrated labels
remain unchanged. Fuel comes from the corrected final engine. Retain
`kba_fuel_source` and `hsn_tsn_match_tier` for catalogue and weak matches.

- For conventional cars, separate 6c from 6ab only when the audited stages
  agree and the assigned group is compatible. The new `6ab only` alias
  excludes 6c. The old 6ab mixture remains available for ambiguous cars and
  old archives. Keep the HBEFA diesel software-update mixtures.
- For plug-ins, separate petrol and diesel. Distinguish Euro 5, 6abc and 6de
  when supported. Keep mixed or unplaced 6d-TEMP evidence in the fuel-specific
  Euro 6 pool. Use the same fuel across all available stages for conflicting
  or unknown headlines. Retain both operating modes with their original
  HBEFA vehicle-km weights. Home charging adds no second electric share.
- Ordinary hybrids use an explicitly marked combustion proxy by fuel and
  supported Euro group. A conflict or missing headline gets a fuel-specific
  mixture. LPG uses the LPG/petrol pair, pooled across its available stages
  if necessary. Single-fuel LPG would be marked as a bifuel proxy.
- Never adjust consumption or emission factors using engine power or mass.

## Handoff for #688

The [candidate table](../../braunschweig/emissions/hbefa51_fleet_candidates.csv)
has the same columns as the [active table](../../braunschweig/emissions/hbefa51_crosswalk.csv).
Only the latter is loaded. Each candidate lists its original subsegments.
Calculate each group directly from them, never by summing overlapping groups.
A fleet concept can be an internal alias. Only the subsegment names need
to match the licensed hot export.

The [previous conversion](../runs/emissions-hbefa51-warm-conversion-2026-12-08.yml)
reported six unused diesel plug-in and ten unused bifuel LPG subsegments.
[INFRAS 5.1.002, Table 2](https://download.hbefa.net/reports/hb51/HBEFA5.1.002_Update_Dec2025.pdf#page=3)
confirms the two Euro 6 LPG names and the diesel modes of 6abc and 6de.
The remaining spellings are provisional, informed by the
[earlier HBEFA nomenclature](https://sumo.dlr.de/userdoc/Models/Emissions/HBEFA4-based.html)
and the existing petrol pairs. Confirm all pairs locally. Check 6d-TEMP
separately in the HBEFA vehicle definitions.

To compare the proposed names with the original conversion report, run this
from the repository root with `report_path` set to the local path of
`hbefa51_warm_conversion_2024_report.json`. No factor rows are needed.

```python
import csv
import json
from pathlib import Path
from braunschweig.emissions import hbefa51

active = {s for e in hbefa51.load_crosswalk() for s in e.hbefa51_subsegments}
path = Path(hbefa51.__file__).with_name("hbefa51_fleet_candidates.csv")
with path.open(encoding="utf-8") as handle:
    proposed = {s for row in csv.DictReader(handle) for s in row["hbefa51_subsegments"].split("|")}
report = json.loads(Path(report_path).read_text(encoding="utf-8"))
unused = set(report["passenger_car_subsegments_in_no_fleet_key"])
print("Missing in report", sorted(proposed - active - unused))
print("Unmapped in proposal", sorted(unused - proposed))
```

Before activation, check positive group weights and complete components
for every relevant traffic situation. Rebuild the per-car type ID and
type table together. In MATSim 2026.0-2026w12 the default consistency
checker requires `average` in the concept and size columns of both detailed
tables. Check exact warm and cold matches including all 26 parking/distance
pairs. The old HBEFA 3 rewrite can return `not specified / average` and
pass the current zero-fallback threshold. A successful pre-check alone
therefore cannot establish coverage. Keep the checker enabled.
