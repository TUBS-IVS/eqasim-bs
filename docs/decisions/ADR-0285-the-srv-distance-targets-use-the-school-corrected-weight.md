# ADR-0285 · 2026-12-23 · The SrV distance targets use the school-corrected weight

- **Status:** accepted (owner's decision of 2026-12-23, issue #357).
- **Amends:** [ADR-0102](ADR-0102-srv-2023-as-regional-distance-reference-for-primary-activities.md) for the weight of the four target tables only; every other definition there stands. Extends [ADR-0253](ADR-0253-srv-weighted-references.md) to these tables and to the school distances by municipality type.
- **Numbering:** ADR-0285 was free on 2026-12-23 on all local and remote branches and in all open pull requests (ADR-0283 and ADR-0284 are taken).
- **Code:** commit 9bcfaec40, `scripts/extract_srv_primary_distance_targets.py` and `scripts/extract_srv_education_distance_by_municipality_type.py`.

## Context

The four committed SrV 2023 distance target tables (ADR-0102) carried the plain expansion weight `GEWICHT_W_ZENSUS`. ADR-0253
moved four other sets of SrV estimates to the weight multiplied by the respondent's school factor, because the survey
over-represents the higher school degrees (the factors rake the persons aged 20 to 69 to the Zensus 2022 share with a university
entrance qualification, data record [srv2023_school_weight_factors](../registry/data/srv2023_school_weight_factors.yml)). The distance
targets were left on the plain weight. The reference preparation of 2026-12-22 measured what the choice does to them and left it to the owner
([run manifest](../runs/srv-distance-reference-prep-2026-12-22.yml), evidence in
[weight_comparison.csv](../runs/artifacts/srv-distance-reference-prep-2026-12-22/weight_comparison.csv)).

## Decision

1. The four target tables and the table of school distances by municipality type are written with `GEWICHT_W_ZENSUS` times the
   respondent's school factor, applied once to every trip record before any selection. This is the default of both extractors, with the
   options of the other SrV extractors (`--school-weight-factors`, default the committed factor file; `--plain-weight`).
2. A `--plain-weight` run of the target extractor refuses the committed output folder, so that the plain tables cannot overwrite the
   corrected ones unnoticed.
3. The tables were regenerated on 2026-12-23. Person counts, sources and the rows of kindergarten and the school levels are unchanged
   (the factor is 1 below age 20); the work tables and the university rows move. The sizes are in the run manifest, not here.
4. The outbound-commuting table holds both weights side by side and does not change.

## Rejected alternative

**Keep the plain weight.** Its advantage: it is the survey's own published expansion weight without a further calibration (ADR-0253,
section "Scope of inference"), and every earlier measurement stays comparable with the targets. It lost because the survey
over-represents the higher school degrees and the other school-corrected SrV references of the model already use the corrected weight
(ADR-0253).

## Consequences

- Every measurement taken with the tables as they were before commit 9bcfaec40 of 2026-12-23 used the plain targets, among them the
  baseline measurements behind ADR-0103 ([2026-09-03](../runs/srv-primary-distance-baseline-2026-09-03.yml),
  [2026-09-04](../runs/srv-primary-distance-baseline-2026-09-04.yml)) and the two production
  runs of 5 and 11 December 2026 ([prod100_cold_20261205](../runs/prod100_cold_20261205.yml),
  [prod100_i748_joint_20261211b](../runs/prod100_i748_joint_20261211b.yml)). They are not strictly comparable with measurements against the
  new targets. This ADR does not re-read their verdicts.
- No synthesis or simulation stage reads the tables, so no model result changes. The analysis stage
  `braunschweig.analysis.reference.srv.commute_distance` loads them for the comparison report
  (`commute_distance_by_kreis`), whose targets move. The cache identity of that reference stage contains the source of the stage and of its
  helper modules and the content of the four tables (`validate()`, #357), so the stage is recomputed when they change.
- The old targets come back with `--plain-weight` and a separate `--out-dir`, or from the files at commit 942c885e6.
- The data records [srv2023_primary_distance_targets](../registry/data/srv2023_primary_distance_targets.yml) and
  [srv2023_education_distance_by_municipality_type](../registry/data/srv2023_education_distance_by_municipality_type.yml) state the
  weight, the regeneration command and the last writing commit.
- `srv2023_student_education_distance_by_kreis.csv` (data record [srv2023_student_reference](../registry/data/srv2023_student_reference.yml))
  stays on the plain trip weight, so its values and the university level of the education targets are weighted differently.
- **2026-12-23, maintainer's decision:** the distance values of all cells below ten households are removed from
  `srv2023_education_distance_by_kreis_level.csv` too; the person counts stay (commit c6191e7fe). A published row whose
  shrinkage pool is withheld loses its shrunk shares, in the comparable levels too (commit 040bc5341). Rule and scope: data record
  [srv2023_primary_distance_targets](../registry/data/srv2023_primary_distance_targets.yml). A `--plain-weight` run leaves such
  cells empty too, so it reproduces the earlier education table in the published cells only.
- Which source stands for commuting out of the region (survey, register or model) is a separate decision and stays open.

## Evidence

Run manifest `docs/runs/srv-distance-reference-prep-2026-12-22.yml` and its artifact `weight_comparison.csv` (the comparison
of the two weights, row by row); tests `tests/test_extract_srv_primary_distance_targets.py` (the default run reproduces the committed
tables byte for byte, a plain run reproduces the data rows of the tables at 942c885e6, the education table before its small cells
are withheld) and `tests/test_srv_distance_targets_pins.py`.
