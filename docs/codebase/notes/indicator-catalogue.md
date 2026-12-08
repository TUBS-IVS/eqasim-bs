# Indicator catalogue: package layout and maintainer rules

Package `braunschweig/indicators/`. Method: [`docs/features/indicator-catalogue.md`](../../features/indicator-catalogue.md).
Decisions: ADR-0221.

## Layout

| Module | Role |
|---|---|
| `catalogue.yml` | the single source of every indicator, hypothesis, output gap, setting reason, crosswalk and source |
| `catalogue.py` | load, validate, `check_coverage`, Excel view (`python -m braunschweig.indicators.catalogue --xlsx`) |
| `compute.py`, `climate.py` | synpp stages (own stage directory only; archive read-only) |
| `archive_tables.py` | readers of the archive files, with column checks |
| `zones.py`, `groups.py` | zone systems (incl. INSPIRE 1 km grid) and person groups |
| `aggregate.py` | the long table (`LONG_COLUMNS`) and the `Ratio` definition |
| `behaviour.py`, `structure.py`, `traffic.py`, `eu_umi.py` | indicator computations by group |
| `relations.py` | the MOB-06 gradient check |

## Rules

- **Add an indicator in the catalogue first**, with status; a `computed` id that no code produces,
  or a produced id that is not in the catalogue, stops the stage (`catalogue.check_coverage`).
- **Never edit the Excel view**; change `catalogue.yml` and render again.
- **Plain YAML scalars must not contain ` #` (starts a comment) or `: `**; flow mappings
  (`{...}`) must not contain `[`. Quote such values. The catalogue test loads the committed file.
- **No reference values in the catalogue.** Thresholds are settings with a reason; anything not
  traceable to a committed or cited source is marked ASSUMPTION.
- **The archive is read-only.** Like ADR-0209, no stage of this package writes into
  `<output_path>/matsim_output` or changes an upstream stage.
- Tests: `tests/test_indicators.py` on the synthetic archive of `tests/indicators_archive.py`
  (hand-computed values; extend the archive and the expectations together).
