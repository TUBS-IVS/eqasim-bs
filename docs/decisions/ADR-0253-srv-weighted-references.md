# ADR-0253 · 2026-12-15 · Use school-corrected SrV weights for four sets of estimates

- **Amended by [ADR-0285](ADR-0285-the-srv-distance-targets-use-the-school-corrected-weight.md) (2026-12-23, issue #357):** the corrected weight also applies to the SrV distance targets (four tables) and to the school distances by municipality type. The four sets of this record are those of 2026-12-15.

## Decision

Use the respondent factors from ADR-0219 once, at extraction time. Join on the
household and person identifiers together. Keep the existing survey expansion
weight for the unit being estimated. The four extractors accept `--plain-weight`
for the previous estimator and `--school-weight-factors` for a different file.
The corrected headers name the scope and the LF-normalised SHA256 of the factor file.
A missing factor for a person in scope stops extraction.

| Estimates | Base | Population and use |
| --- | --- | --- |
| Work by employment | GEWICHT_P_ZENSUS | Residents aged 14+ at home or mobile. Keep the employment margin. Rebuild the work-level and dependent work-time targets. |
| Home office | GEWICHT_P_ZENSUS | Respondents answering the home-office question. Compare the three states with the model on the same denominator. |
| Mode by purpose and distance | GEWICHT_W_ZENSUS | GIS-valid trips. Retain the original pooling by unweighted trip counts. |
| Adult education, student work and education legs | GEWICHT_P_ZENSUS | Include role and student-status rates, area estimates and control-definition headers. The student mode reference retains its respondent-weighted definition. |

The factor is one for ages outside 20 to 69 and for unclassified degrees.
The production split of education rates for young adults uses the existing role
mix. The correction leaves that mix, child rates, student totals, ticket holdings,
daily distance and time means, and the school and daycare assignment rules intact.
The area decision uses the new estimates and reaches the same six decisions.
The home-office table is a measurement input. Applying its shares as individual
probabilities would require a separate behavioural decision.

## Plausibility of modes

In the *other* group three cells cross the 1% threshold. Removing one influential
respondent at a time, keeping factors fixed, can bring each below 1% again.

| Mode and distance | Trips in cell / band | Plain | Corrected | Lowest after dropping one respondent |
| --- | ---: | ---: | ---: | ---: |
| Walk 20 to 30 km | 3 / 603 | 0.981% | 1.158% | 0.096% |
| Walk 30 to 45 km | 1 / 330 | 0.643% | 1.178% | 0% |
| Bicycle 30 to 45 km | 4 / 330 | 0.948% | 1.028% | 0.700% |

Keep every measured cell. For outside tours assume that walking and cycling each
remain implausible once their share falls below the configured threshold in a
shorter band of that purpose. Apply this to both donor modes and substitutes.
This reproduces the former eligible set across all 135 cells at 1%. The
relative weights of eligible modes still change. The assumption could exclude
some genuine long leisure trips. Set
`braunschweig.outside_tour_modes.contiguous_active_modes: false` for independent
bands. The pooled portal group retains its original cutoff bands.

## Scope of inference

The published person and trip weights already incorporate survey adjustments.
This additional calibration targets the education mix of people with completed
qualifications. It does not reconstruct the sampling or response model. For the
438 adult students the Kish effective count for leg participation drops from
198.9 to 185.1. Interpret small cells cautiously. The missing Wolfsburg home
district and excluded GIS-invalid trips remain limitations. The work-time
classification, conditional shift shares, and external commuter volumes are
unchanged. A shift-day target can still move with the work participation level.
See [paired extraction](../runs/srv-reference-weight-2026-12-15.yml).
