# Share of commuters who leave the study region: survey, register and model

- Script: scripts/compare_outbound_commute_sources.py
- Date: 2026-12-22
- Purpose: shares of commuters who leave the study region from survey, register and model side by side; a comparison of definitions and sources, not a validation and no recommendation of a source.
- Own calculations from data of the Statistik der Bundesagentur fuer Arbeit (https://statistik.arbeitsagentur.de; register columns) and from SrV 2023 (survey columns); the model column is read as reported in the run summary of 20 Nov 2026.
- Selection: survey any_length, gis_valid; register named destinations and incl. pooled flows; model scope inter minus inter_zgb.
- Weight: survey plain (GEWICHT_W_ZENSUS); register and model are counts of persons.
- Seed: none (no random draw in this script); the survey intervals are those of the committed survey table (household bootstrap).
- Exclusion counts: register rows read for the eight Kreise 1416, state or district aggregate rows ignored 596, pooled rows (destination codes with x) 5150 persons (of which pooled rows within the statistical region Braunschweig, which may partly be inside the region: 10), remainder of the Kreis totals after the named destinations 6100 persons (the pooled rows, differences from the rounding of the BA counts to tens and anything the export does not list; the column incl. pooled flows exceeds the column named destinations by this remainder); survey persons with an unknown destination: see the survey_*_n_destination_unknown columns; Gemeinde table out-commuters without a destination row (left out of both sides): 18,240 of 257,600 (7.1%), surveyed municipalities 11,320; employees file: out-commuters suppressed ('*') in 2 municipalities, left out of the sums, not counted as zero
- Dates: The three BA inputs describe the same reference month (Kreis export (Berichtsmonat): Juni 2025; Gemeinde table (Berichtsmonat): Juni 2025; employees file (reference date): 30.06.2025).
- Inputs (file name, SHA256; local-only files are not committed):
-   - BA Kreis export (local-only): statistik_pendler_2026042493430.csv, 3baeda5663d2272e7d9b84e9e6afa0a6e8e2132eab0ba9244a6ab1840b931347
-   - BA Gemeinde employees (local-only): gemband-dlk-0-202506-xlsx.xlsx, 76201dd9124e9c0e45ca180aa7b3c2de1dbc423618ab7cd94802be70f5d54081
-   - BA Gemeinde commuter table: statistik_pendler_20261218152443.csv, c39aca696f2c202d47264aef6fcedf9f9abccec3cdb3cfd8c9e1f2b26a23f7ae
-   - covered municipalities: srv2023_covered_municipalities.csv, 1abc45da7f3172767461a973f042054cb2d828e54beb9d55faa22535c9d8cdf1
-   - survey table: srv2023_outbound_commute_share_by_kreis.csv, 002da4d33f89bdacc940b992fec7f6f0f756671f40f338534785da58762967c0
-   - model summary of 20 Nov 2026: srv_distance_summary.md, 6a2989017789babde442d6cd35d4495fc7b1559ad989449a736f96510d6c32c9

## Who is counted

- **Survey (SrV 2023):** persons who travel to their workplace on a reporting day (Tuesday to Thursday), all kinds of employment. Weekly commuters who are away from home on those days can be missing; this is an assumption, not measured. Persons without a destination municipality are left out of both sides of the share and counted in the CSV.
- **Register (BA):** employees subject to social insurance on 30 June 2025, by their registered workplace, whether or not they travel to work on a given day.
- **Model:** workers at their workplace on the simulated day, from the run summary of 20 November 2026.

## How the register figures are built

The register's "leaving the municipality" for a Kreis is the sum, over its municipalities, of all out-commuters across the municipality boundary (employees file). The flows that leave the region come from the Kreis export: *named destinations* sum the flows to Kreise outside the region; *incl. pooled flows* is the Kreis total of out-commuters minus the flows to the other Kreise of the region (total minus flows within the region), so it also holds the small flows the BA pools, differences from the rounding of the BA counts to tens and anything the export does not list. The three BA inputs describe the same reference month (Kreis export (Berichtsmonat): Juni 2025; Gemeinde table (Berichtsmonat): Juni 2025; employees file (reference date): 30.06.2025).

## Survey, model and the register

The main survey figure is `any_length`. `gis_valid` stands beside it for this reason: the survey marks every trip above 100 km as invalid, so `gis_valid` drops commuters who travel far, many of whom work outside the region; the counts are in the header of the survey table. The survey columns of this sheet use the plain weight. The weight of the SrV distance targets since ADR-0285 is the school-corrected one (the plain weight times the school factor, ADR-0253); the region of the seven surveyed Kreise reads with it as follows, in percent of the persons with a known destination - `any_length`: 7.0 (all commuters; plain 7.0), 14.3 (those who leave their municipality; plain 14.0); `gis_valid`: 6.7 (all commuters; plain 6.6), 13.6 (those who leave their municipality; plain 13.2).

The model reads its commuting flows from the same BA source, so its closeness to the register follows from that construction and is no evidence for or against the register. The model column is dated 20 November 2026 (the run summary) and is compared as it was reported, not re-run. The region of the seven surveyed Kreise is the sum of their seven rows. The reported region row (used for all eight Kreise) holds 1 more worker than the sum of the eight Kreis rows: it also counts persons whose home Kreis could not be resolved (see the note in the run summary).

## Shares

### Denominator: every commuter (survey: persons with a known destination; register: employees living in the area; model: workers at their workplace on the simulated day, 381,638 of the 394,425 workers with an assigned workplace)

Share working outside the region, in percent (numerator and denominator in persons).

| area | survey, any length (persons) | survey, gis_valid (persons) | register, named destinations | register, incl. pooled flows | model of 20 Nov 2026 |
|---|---|---|---|---|---|
| Braunschweig, Stadt | 3.5 [2.4-4.6] (1,485) | 3.0 [2.0-4.3] (1,272) | 11.1 (11,900 of 107,031) | 11.7 (12,560 of 107,031) | 8.6 (7,764 of 90,757) |
| Salzgitter, Stadt | 7.0 [3.7-10.9] (489) | 8.0 [3.8-12.7] (387) | 10.5 (4,190 of 39,721) | 12.2 (4,850 of 39,721) | 9.1 (3,018 of 33,186) |
| Wolfsburg, Stadt | not surveyed | not surveyed | 7.5 (4,000 of 53,015) | 8.9 (4,710 of 53,015) | 6.0 (2,547 of 42,665) |
| Gifhorn | 8.2 [5.3-11.9] (986) | 7.4 [4.3-11.6] (848) | 11.2 (8,280 of 73,883) | 12.3 (9,100 of 73,883) | 9.6 (5,577 of 58,181) |
| Goslar | 7.7 [5.5-10.2] (649) | 7.3 [5.0-9.8] (570) | 19.8 (9,910 of 50,003) | 21.6 (10,790 of 50,003) | 16.8 (7,008 of 41,764) |
| Helmstedt | 6.9 [3.8-10.4] (506) | 4.4 [1.5-8.2] (430) | 9.7 (3,660 of 37,748) | 11.6 (4,390 of 37,748) | 8.2 (2,425 of 29,720) |
| Peine | 16.4 [13.2-20.0] (694) | 16.8 [13.4-20.7] (581) | 25.9 (14,760 of 56,933) | 27.4 (15,600 of 56,933) | 24.0 (10,576 of 44,114) |
| Wolfenbüttel | 3.5 [1.2-6.5] (535) | 3.9 [1.1-7.3] (454) | 9.3 (4,460 of 47,842) | 11.0 (5,260 of 47,842) | 8.2 (3,394 of 41,250) |
| Region, seven surveyed Kreise | 7.0 [6.0-8.0] (5,344) | 6.6 [5.6-7.7] (4,542) | 13.8 (57,160 of 413,161) | 15.1 (62,550 of 413,161) | 11.7 (39,762 of 338,972) |
| Region, all eight Kreise | not surveyed | not surveyed | 13.1 (61,160 of 466,176) | 14.4 (67,260 of 466,176) | 11.1 (42,310 of 381,638) |

### Denominator: those who leave their municipality (survey: persons whose workplace is in another municipality; register: out-commuters across the municipality boundary; model: scope inter, the workers of that day whose workplace is in another municipality)

Share working outside the region, in percent (numerator and denominator in persons).

| area | survey, any length (persons) | survey, gis_valid (persons) | register, named destinations | register, incl. pooled flows | model of 20 Nov 2026 |
|---|---|---|---|---|---|
| Braunschweig, Stadt | 12.9 [9.1-17.1] (414) | 11.2 [7.3-15.6] (353) | 30.7 (11,900 of 38,723) | 32.4 (12,560 of 38,723) | 25.9 (7,764 of 29,987) |
| Salzgitter, Stadt | 17.0 [9.4-25.0] (190) | 18.7 [9.6-27.7] (156) | 24.8 (4,190 of 16,875) | 28.7 (4,850 of 16,875) | 22.8 (3,018 of 13,220) |
| Wolfsburg, Stadt | not surveyed | not surveyed | 32.6 (4,000 of 12,259) | 38.4 (4,710 of 12,259) | 29.5 (2,547 of 8,637) |
| Gifhorn | 10.9 [7.1-15.9] (776) | 9.8 [5.7-15.3] (669) | 13.6 (8,280 of 60,852) | 15.0 (9,100 of 60,852) | 13.0 (5,577 of 42,763) |
| Goslar | 15.1 [10.9-19.8] (333) | 14.1 [9.8-19.0] (295) | 34.3 (9,910 of 28,922) | 37.3 (10,790 of 28,922) | 33.7 (7,008 of 20,795) |
| Helmstedt | 9.8 [5.4-14.9] (406) | 6.2 [2.1-11.4] (348) | 12.4 (3,660 of 29,608) | 14.8 (4,390 of 29,608) | 11.5 (2,425 of 21,154) |
| Peine | 23.7 [19.3-28.5] (512) | 24.4 [19.5-29.8] (430) | 33.8 (14,760 of 43,723) | 35.7 (15,600 of 43,723) | 33.9 (10,576 of 31,171) |
| Wolfenbüttel | 5.4 [1.8-9.8] (402) | 6.0 [1.7-11.1] (341) | 11.6 (4,460 of 38,417) | 13.7 (5,260 of 38,417) | 11.3 (3,394 of 30,053) |
| Region, seven surveyed Kreise | 14.0 [12.0-15.9] (3,033) | 13.2 [11.1-15.4] (2,592) | 22.2 (57,160 of 257,120) | 24.3 (62,550 of 257,120) | 21.0 (39,762 of 189,143) |
| Region, all eight Kreise | not surveyed | not surveyed | 22.7 (61,160 of 269,379) | 25.0 (67,260 of 269,379) | 21.4 (42,310 of 197,781) |

### Committed Gemeinde table (denominator: out-commuters with a known destination)

Known destination: a municipality or the pool of small flows within a known Kreis. Out-commuters of the total row that appear in no destination row are left out of numerator and denominator.

| origins | share outside the region, percent (persons) | without destination, percent (persons) |
|---|---|---|
| all municipalities of the seven surveyed Kreise | 19.2 (45,860 of 239,360) | 7.1 (18,240 of 257,600) |
| the municipalities sampled by the survey | 20.8 (34,970 of 167,950) | 6.3 (11,320 of 179,270) |

The sources answer different questions (see "Who is counted"). This sheet places the figures side by side and states no preference between them.
