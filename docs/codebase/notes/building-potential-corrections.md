# Offline building-potential candidates

Run in the locked eqasim environment. The command opens the input files offline and reads
the output through the regular building-potential loader before publishing a new directory.

```bash
python scripts/prepare_building_potentials_2025.py --as-of 2025-12-31 \
    --release-id 2025-retail-r01 \
    --out-dir eqasim-data/data/braunschweig/buildings/releases/2025-retail-r01
```

The default manifest is `eqasim-data/data/braunschweig/buildings/corrections_2025/manifest.json`,
a local untracked file with absolute paths. The tracked `manifest.portable.json` beside it holds
manifest-relative paths only; `localize_manifest` in the script turns it into a local one (see
"Cumulative evidence set"). Supply `--manifest PATH` for another input set. Paths inside the manifest are relative to its
directory. Existing output directories are rejected. Keep cumulative reviewed inputs under
version control where licensing permits. Retain the immutable supplier and effective files.

## Version 1 manifest

- `version` is the integer 1. `delivery` and `effective` each contain `path`, `vintage` and an
  optional expected `sha256`. The delivery contains `buildings`, `zones` and `pois`. The effective
  file is the release used by the comparison run.
- `sources`, `site_uses` and `site_buildings` are UTF-8 CSV paths. Optional `zone_references`
  and `transfers` point to reviewed tables. The CSV column names are declared in
  `braunschweig/data/building_potential_corrections.py`.
- `statistical_references` has `school`, `work` and `childcare` entries naming reference dates,
  units and sources relevant to the candidate. `--as-of` filters the site decisions by effective
  date. Supply reviewed school and childcare observations applicable to their declared
  reference dates.
- `workplace` supplies the existing calibration with `employees_workbook`, `suppressed_priors`,
  `pinned_sites`, `municipalities_zip` and `kreis_totals_table`. It can also override the workplace
  CLI's polygon archive member, layer, district control method and share bounds. When omitted,
  existing effective workplace weights are carried. Numerical work edits require calibration.
  Instead of a full `reviewed_pins` table it can name `pin_updates`: reviewed rows that
  `merge_pin_updates` applies to `pinned_sites` (a row replaces the one with its `site_id`, a new
  `site_id` is appended, a column outside the pinned-sites schema or a duplicate `site_id` raises).
  The build writes the merged table as `pinned_sites_reviewed.csv` into the candidate.
- Optional `footprints` points to a GeoPackage with a `buildings` layer matching the source schema
  and EPSG:25832. New IDs must be unique, with distinct valid polygons and supported dated site
  decisions. Set the twelve weight fields to zero in this layer. Review scope and quantities
  in `site_uses`. Existing delivered footprints are retained.

## Review tables

`sources.csv` records publisher, document or version, record or page, URL or licensed locator,
retrieval date and snapshot hash when available. `site_uses.csv` identifies the establishment,
branch and purpose by `site_id`, `branch_id` and the exact delivered field name. Give a unique
`decision_id` and pipe-separated `source_ids`. `valid_from` is inclusive and `valid_until`
exclusive. A blank end is open. Either endpoint can use `YYYY-MM` when its day is uncertain.
Within that month the decision remains unresolved when its status depends on the missing day.
Record the observation date separately in `observed_on`. Optional `evidence_scope`,
`eligibility_rule` and `uncertainty` retain the source's scope and precision and identify how
the establishment qualifies for the purpose.

Use `scope` values `building`, `tenant` or `site`. `coverage=complete` asserts a reviewed
building total or a complete set of independently scoped contributions for each linked
building and purpose. With `coverage=partial`, a reviewed contribution to a zero field is
an estimate. To edit a tenant component of a positive weight, supply a recoverable
`old_component` and its pipe-separated `old_component_source_ids`. Document the basis for this
recovery in `reason`. Overlapping accepted periods for one establishment, branch and purpose
are invalid. Duplicate observations for the same decision and footprint must be reconciled in
the review input.

`disposition` is `accepted`, `review` or `rejected`. Numeric replacement methods are
`measured`, `estimated` and `confirmed_zero`. The latter requires a quantity of zero.
`presence`, `lower_bound`, `upper_bound` and `change` retain evidence for review.
Store the original unit, including an incompatible one. A replacement has to match the
purpose's unit in `PURPOSE_UNITS`. For example, a certified sales floor is `sales_m2`, and an
extension area alone stays `change`. Where evidence establishes a new total after an
extension, cite the calculation and its inputs in a reviewed estimate.

`site_buildings.csv` uses stable string `building_id` values, including the `way/` prefix.
Give a `match_basis` and shares that add to one for any linked decision. For an unmatched
site leave the building ID and share blank and give the known zone in the optional
`zone_no` column. A blank unmatched zone denotes unknown location. Use `unzoned` for a
known site outside the zone system.

Optional `zone_references.csv` provides one reference per zone, purpose and date with
`reference_kind` of `complete`, `lower_bound`, `upper_bound`, `partial` or `none`.
Set `scope` to `traffic zone` only when the boundary matches. A complete quantity or
a directional bound can support a total verdict in the same unit on the candidate
date. Partial subtotals stay visible. `allocation_coverage` independently records
`complete`, `partial` or `none`. To establish complete allocation coverage, reconcile
each recipient and each excluded or omitted site individually.

Optional `transfers.csv` records independently evidenced donor and recipient fields
including any known zone, building, purpose, quantity and unit. Require an evidence
source and the observed or documented basis. Leave missing endpoints blank. The script
links each recorded transfer to its affected cells. The trace itself changes no weight.
Use dated site decisions for supported changes at each endpoint.

## Candidate output

- `building_potentials.gpkg` is model-readable. Its `buildings` layer retains the supplier's
  fields and the effective values where there is no applied change. The historical zones
  and POIs remain in the immutable delivery.
- `decisions.csv` links dated evidence to the exact decision and footprint.
  `building_purpose_review.csv` compares the raw, effective and candidate values for every
  field and footprint. It records coverage, source and model IDs, and where evidence is open.
- `zone_purpose_review.csv` includes every zone/purpose and twelve unzoned rows. It records
  both old and new sums, positive recipient counts, reviewed subtotals, and gross gains
  and losses. Total verdicts use comparable independent quantities. The allocation verdict
  uses the recipient comparison and evidence coverage in the same row.
- `allocation_review.csv` gives every positive recipient on either side, sites with zero
  weight or missing links that were supplied for review, and known donor and recipient
  cells. Old and new shares use the matching inventory's denominator. A share is blank
  for a zero denominator. `transfer_evidence.csv` preserves explicit trace records when
  supplied.
- `release.json` records actual file digests and a logical digest of the ordered building
  layer, geometry and review tables. GeoPackage metadata can have different write
  timestamps in identical logical builds. When calibration is run, its input and full
  workplace release ledger are also available in the candidate directory.

## Cumulative evidence set

`corrections_2025/` holds one cumulative set that rebuilds the reviewed release r06 of 2026-12-07
(the earlier local, regional, other, education and workplace waves, one folder each, are merged into
it; the branch history was squashed, so git holds neither the wave folders nor the four retired Codex records: their
material is in the research archive `building-potentials-2025-research-2026-12-11.zip`, see "Release 2025c"):

- `sources.csv`, `site_uses.csv` (one row per decision) and `site_buildings.csv` (their links).
  They hold every decision as assembled for r06: the old components filled in, the closed period of
  the INJOY site and its successor, the ten school rows `lsn-abs_*` and the Altewiek and Galeria
  edits. The decisions added after r06 (issue #748) are the mapped shops, the Edeka footprint, the ALDI
  Kastanienallee value and the removals of components received from another zone (sections below), with
  `footprints.gpkg` (one new building) and `ring_components_open.csv`.
- `zone_references.csv` and `transfers.csv`, the independent zone references and the recorded
  transfers that r06 used.
- `workplace-evidence/pin_updates.csv`, five reviewed rows on top of
  `svb/workplace_pinned_sites.csv`; the merge equals the pin table of r06.
- `manifest.portable.json`, the version 1 manifest with relative paths. The local `manifest.json`
  next to it is untracked.

Dropped from the r06 inputs, on purpose:

- The 8,246 rows with `disposition=review` and `method=presence`. They record that a mapped feature
  exists and change no value. The r06 build showed none of them blocking an accepted decision. They
  remain in the local, untracked r06 input folder `scratch/building-potentials-all-r06/` of the checkout
  that built r06. The three `rejected` presence rows stay.
- The 296 rows `regional-r05-*` of the r05 retail screen, except the 13 buildings with a site-specific
  estimate (below). The retail plausibility rule replaces them in code (next section). A build from this set
  without the rule differs from r06 only in those 296 building-purpose cells, in the cells of the decisions
  added after r06 and in the added building; every other cell, in all twelve fields, matches r06 within 1e-8
  (`test_committed_evidence_reproduces_r06_outside_the_rule_rows_and_later_decisions`).

Every source stays, including the two format sources only the dropped rule rows cited. No source locator
names a file outside the repository except `delivery-pois`, the registered supplier delivery. The three
sources whose files are not in the repository point to the next three sections.

To build from a checkout without the gitignored data, localize the manifest and build:

```python
manifest = localize_manifest("corrections_2025/manifest.portable.json",
                             evidence_dir="corrections_2025", data_checkout=MAIN_CHECKOUT)
```

The data-gated tests find the data in `EQASIM_BS_BUILDINGS_CHECKOUT`, this checkout or the main
checkout of the same repository, and skip with the missing path otherwise.

## Retail plausibility rule

The manifest entry `retail_rule` (`formats`: `retail_formats.csv`, `parameters`: `retail_rule_parameters.json`)
switches on the rule of [ADR-0231](../../decisions/ADR-0231-one-retail-plausibility-rule-for-every-building.md);
the committed `manifest.portable.json` carries it. The case order is in the docstring of
`braunschweig/data/retail_plausibility.py`, the parameter values and their sources in
`corrections_2025/retail_rule_parameters.json`. A build with the rule writes `retail_rule_review.csv`,
`retail_rule_large_changes.csv` and the `retail_rule` summary of `release.json`.

## Altewiek 7 components

Source `r04-manual`. Six shop components of the supplier's point-of-interest layer (four daily and two
non-daily) were replaced by manual year-end scenario estimates: the Magni kiosk, the bakery at
Kuhstrasse 32, the soap shop at Magnikirchstrasse 1 and the grocery at Am Magnitor 6 (daily), and the two
passage shops of the former Galeria building (non-daily, Bohlweg 72). Each decision row carries the estimate
(a sales area in m2), the recovered old component and the reasoning for its premises. The estimates are
ASSUMPTIONS within the published format scale (sources `r04-kiosk-format`, `r04-backshop-example`,
`r04-soap-example`), not measured sales areas. They exclude residences, storage, production and outdoor
seating, and infer nothing about the merchandise split of the former store. For the two Galeria shops the
supplier destination stays as proxy for the passage point. For the grocery at Am Magnitor the row allows
35 m2 of customer space within the supplier's 42.585 m2 modelled grocery component; a separate jeweller in
the same footprint is not counted.

## Site-specific retail estimates of r05

Source `regional-method`. The r05 retail screen reviewed every building of the delivery (39,786 rows in
its building screen). For 13 buildings it applied a site-specific estimate instead of its rule, and the rows of these 13 stay in `site_uses.csv`
(`regional-r05-<building>-<field>`); their reasoning is in the `reason` column. Figures of the screen that
the rows do not carry (areas in m2, rounded to 0.01; the weight is the value of the same field before r05):

| Building | Field | Floor area | Occupied area | Retail POI area | Weight before | Estimate |
|---|---|---:|---:|---:|---:|---:|
| DENIAL9100006RCF | daily | 1323.48 | 1323.48 | 0 | 7659.98 | 798 (tenant) |
| DENIAL8400001hS6 | daily | 303.79 | 303.79 | 0 | 0 | 185 (tenant) |
| DENIAL8400008moZ | daily | 222.11 | 222.11 | 0 | 0 | 110 (tenant) |
| way/1482351769 | daily | 1637.72 | 1637.72 | 0 | 0 | 1105 (tenant) |
| DENIAL0600001zjI | non-daily | 11461.95 | 11461.95 | 5530.18 | 4478.10 | 680 (tenant) |
| DENIAL9100002srE | daily | 10894.04 | 10894.04 | 10293.69 | 18832.05 | 6200 (tenant) |
| DENIAL6100001eAv | daily | 2926.06 | 2926.06 | 2926.06 | 8024.58 | 2150 |
| DENIAL6100001fhd | daily | 1195.06 | 1195.06 | 0 | 3277.39 | 860 |
| DENIAL0100005yjA | daily | 364.32 | 364.32 | 0 | 3532.73 | 400 |
| DENIAL0100004y2B | daily | 322.04 | 322.04 | 0 | 0 | 35 (tenant) |
| DENIAL9100005M8y | daily | 10407.80 | 10407.80 | 0 | 0 | 30 (tenant) |
| DENIAL8400001qvz | daily | 434.95 | 434.95 | 217.48 | 0 | 30 (tenant) |
| DENIAL0100005yio | non-daily | 838.24 | 419.12 | 0 | 0 | 45 (tenant) |

A tenant estimate replaces only the recovered old component (`old_component`, from the supplier POI
layer; zero where the layer had none) and keeps the rest of the weight; a whole-building estimate replaces the weight. All values are
estimates of sales area, labelled so in `uncertainty`; no tenant measurement exists. The source figures
and their publishers are in `sources.csv` (for example `kaufland-wmg`, `peine-stock`, `rossmann-post`).

## IGS Sassenburg campus recipients

Source `igs-campus`. The IGS reports 1,017 pupils for its campus at Hauptstrasse 110 in the register of
2025-08-28 (source `lsn-abs-20250828`). Five buildings of the campus carried 1,078.05 pupils of school
weight in release 2025b. The five `r06-*-assigned_School` rows allocate the register count over the five
buildings in proportion to their existing positive weights, a factor of 1017 / 1078.0515 = 0.9434. The
split between the buildings is an estimate: the register does not say which building teaches how many
pupils. The campus total is the reported figure. Recipients before and after (2025b to r06): 9.58 to 9.04,
189.80 to 179.05, 41.73 to 39.37, 749.41 to 706.97 and 87.53 to 82.58 pupils, in the order of the decision
rows.

## Components received from another zone

Sources `ring-trace-method`, `producer` and `delivery-pois`. The supplier's distribution pools the sales area of
a zone whose target is below its delivered total into the buildings of the touching zones (step 6, "touching-zone
pooled ring"). The 55 donor components of the ring pass 12,879 m2 of retail sales area (7,126 m2 daily, 5,753 m2
non-daily) to 1,443 recipient rows in neighbouring zones, 1,199 building and field pairs in 1,178 buildings. The
trace is a replay of the pooled weights with checked margins: per donor component, the received amounts add up to the
donor's source area (resolved for all 55 components). Owner decision 5 (2026-12-10) removes what a building received
from another zone.

- **One removal per recipient building and retail field** (`ring-removal-<building>-Daily` or `-Non_Daily`):
  `scope` `tenant`, `coverage` `partial`, `quantity` 0, `old_component` the traced amount summed over all donors of
  that building and field, valid on 2025-12-31 only. The build computes `max(0, delivered - component) + 0`: the building
  keeps its own delivered area and never goes below zero. Like every tenant-partial decision, a removal composes
  additively with another tenant-partial decision on the same building and field (each takes its old component off
  and adds its quantity; ALDI Kaestorf, `DENIAL9100008nWW` daily).
- **Pairs without a removal** are listed with building, field, component, delivered value and reason in
  `corrections_2025/ring_components_open.csv`: a pair whose value an accepted evidence decision replaces as a total
  (not tenant-partial), or whose component cannot be recovered (it exceeds the delivered value). Every other traced
  pair has a removal.
- **Composition with the retail plausibility rule.** A pure removal (`decision_id` prefix `ring-removal-`) protects
  nothing and the rule's value supersedes it where the rule decides the same building and field; the mechanism is owned by
  ADR-0231 ("Ring removals") and the module docstring of `braunschweig/data/retail_plausibility.py`, the counts by
  `retail_rule.ring_removals` of the release's `release.json`; superseded removals are listed in `retail_rule_review.csv`.
- The traced amounts per building come from the Codex ring trace files (`task3/regional_ring_recipients.csv` and
  `regional_ring_components.csv`, not committed); the committed removals carry them in `old_component`. For the 14
  Broitzem recipients `transfers.csv` owns the amounts (the audit trace of the supplier's move, kept as such): the
  `old_component` of their removals equals its `quantity` exactly, digit for digit (checked by
  `test_moved_zone_components_are_removed_once`); change an amount in `transfers.csv` first, then regenerate the
  removal. The removal rows were written by `regenerate_ring_removals.py`, kept in the research archive
  `building-potentials-2025-research-2026-12-11.zip` as `build-scripts/ring-removals-2026-12-10/regenerate_ring_removals.py`
  (not in the repository; it needs the Codex trace files).

Test: `test_moved_zone_components_are_removed_once` in `tests/test_year_end_2025_release.py` (data-gated).

## Mapped shops without weight

The input list of the second r06 review, `scratch/building-potentials-r06-second-review/mapped-shops-without-weight-r06.csv`
(local, not committed), holds 80 OSM shop features (state 2026-01-01) farther than 50 m from any building weighted for
the same purpose. Outcome: 27 decisions and 53 open rows (counted below).

- **Small daily formats (step 3), 26 decisions** `mapped-shop-<feature>-Daily`: `shop` kiosk, bakery or convenience whose point
  lies in a delivery building or within 25 m of exactly one (28 features; 2 listed below). `scope` `tenant`, `coverage`
  `partial`, old component 0 (the building carried no retail weight). The value is the format value of the building's
  format (kiosk, bakery counter or fuel shop) or, for a building without a small format, of the shop tag; values and
  sources are in `retail_rule_parameters.json`. As the rule does, the value is bounded by the share of the occupied
  area named there (`regional-method`); the bound applies to one building. ASSUMPTION: a convenience shop is valued with
  the kiosk format. A building the rule would change on its other retail field, or whose retail area plus the format
  value exceeds its occupied area, goes to the list instead, because a decision protects the building from the rule.
- **Edeka Kreiter, Brome (step 1), 1 decision** `mapped-shop-way/302287448-Daily`: planning-document figure with its
  page in source `bbe-brome-2022`, method `estimated`. The delivery holds no building within 44 m, so `footprints.gpkg`
  adds the OSM outline of way/302287448 as building `way/302287448` with zero weights (manifest entry `footprints`, as
  the 2025b OSM-only buildings). Operation on 2025-12-31 is inferred: the relocation was still planned in the
  municipal concept (`brome-nahversorgung`).
- **ALDI Kastanienallee (step 2), decision `aldi-kastanienallee-reopened`** replaces the review row
  `aldi-kastanienallee-review` on building DENIAL010000a0oQ (whole-building, measured, source `aldi-kastanienallee`).
  The published sales area exceeds the delivered footprint's floor area (one storey); no successor outline exists in
  the delivery or the frozen OSM data. The value is kept as published and flagged in `uncertainty`.
- **Marktkauf Nordsteimke** stays zero for 2025 (decision `evidence-9-Daily`, opens 2026-12-03).

Open list (every feature of the input list that has no decision, plus the one workplace item). Features of the
input list appear by their OSM id; `test_missing_mapped_shops_are_decided_or_listed` checks that each is decided or here.

| Feature | Shop | Name | Reason |
|---|---|---|---|
| `node/265588122` | supermarket | Lezzet Markt | step 1: operation in 2025 and sales area unconfirmed |
| `node/563046233` | convenience |  | no delivery building within 25 m (nearest 53 m) |
| `node/866898013` | seafood | Fisch Otto | daily shop type 'seafood' without a format value |
| `node/867531258` | butcher | Fleischerei Kropp | daily shop type 'butcher' without a format value |
| `node/1514198833` | beverages | Klosterladen - Nebenverkaufsstelle | daily shop type 'beverages' without a format value |
| `node/2211876340` | supermarket | Nahkauf | step 1: operating, no documented sales area |
| `node/2288516049` | kiosk |  | 2 delivery buildings within 25 m and none contains the point |
| `node/2393563797` | kiosk | Deutsche Postfiliale Godarzi | building's other retail value is changed by the retail rule (replaced_above_occupied); a decision would protect the building from the rule |
| `node/2460045115` | butcher | Landschlachterei Römmling | daily shop type 'butcher' without a format value |
| `node/2979841991` | bakery | Landbäckerei Isensee | building has no occupied area to bound the format value |
| `node/4043169833` | beverages | Rüter Fruchtsaft und Fruchtwein, Obst Annahmestelle, Dannenbüttel | daily shop type 'beverages' without a format value |
| `node/4782289177` | deli | Sühl`s Harzspezialitäten | daily shop type 'deli' without a format value |
| `node/6720753133` | seafood | Fütty's Fisch | daily shop type 'seafood' without a format value |
| `node/7254902295` | beverages | Altenauer Brauerei | daily shop type 'beverages' without a format value |
| `node/7737024175` | beverages | Braustättchen | daily shop type 'beverages' without a format value |
| `node/9091748909` | deli | Agentur für regionale Feinkost | daily shop type 'deli' without a format value |
| `node/9529634117` | deli | Simply British | daily shop type 'deli' without a format value |
| `node/9705534904` | beverages | Denver’s Brauerei | daily shop type 'beverages' without a format value |
| `node/10683584354` | butcher | DönerWelt | daily shop type 'butcher' without a format value |
| `node/11305460450` | bakery | Edeka Kreiter | inside the Edeka Kreiter outline decided in step 1; the in-store bakery is part of the 780 m2 |
| `node/11397271953` | supermarket | Netto Marken-Discount | step 1: operating, no documented sales area |
| `way/25454662` | supermarket | Marktkauf | decided elsewhere: confirmed zero for 2025 (opens 2026-12-03), decisions evidence-9-Daily and evidence-9-Non_Daily at DENIAL9100006RDd |
| `way/120287732` | beverages | Getränkemarkt Prinzler | daily shop type 'beverages' without a format value |
| `way/175718531` | greengrocer | Großmarkt Braunschweig | daily shop type 'greengrocer' without a format value |
| `way/228196391` | supermarket | WO-Markt | step 1: likely vacant former store (Salzgitter Leb 166 environmental report, no longer online); delivered value already zero |
| `way/407994903` | bakery |  | no delivery building within 25 m (nearest 43 m) |
| `way/583779394` | bakery | Brötchen-Schmiede | no delivery building within 25 m (nearest 44 m) |
| `way/1377052502` | beverages | Ostharinger Getränke- und Frisch-Ei GmbH | daily shop type 'beverages' without a format value |
| `node/1410053863` | florist | Claudi's Blumenscheune | non-daily shop type 'florist' without a format value |
| `node/1428086889` | clothes | Hannes' Jeans Ranch | non-daily shop type 'clothes' without a format value |
| `node/1654612374` | car | Reisemobilvermietung TT-Rent | car dealer: outdoor sales, the indoor area bounds nothing; no format value |
| `node/1818634169` | toys | Modellzentrum Braunschweig | non-daily shop type 'toys' without a format value |
| `node/2219139045` | electronics | SOS Sauke | non-daily shop type 'electronics' without a format value |
| `node/5198842571` | florist | Weihnachtsbaum Verkauf Schmidt | non-daily shop type 'florist' without a format value |
| `node/5576332163` | books | Bücherstube St. Christophorus | non-daily shop type 'books' without a format value |
| `node/6300634001` | car | autoWOBil.de Jahreswagenzentrale | car dealer: outdoor sales, the indoor area bounds nothing; no format value |
| `node/10674476520` | sports | Bogen Instinkt | non-daily shop type 'sports' without a format value |
| `node/11822733323` | bicycle | JOSA Bike | non-daily shop type 'bicycle' without a format value |
| `node/11865374912` | jewelry | Goldschmiede im Kastanienhof | non-daily shop type 'jewelry' without a format value |
| `node/12046094310` | clothes | KiK | non-daily shop type 'clothes' without a format value |
| `node/12985384228` | computer | PC Werkstatt | non-daily shop type 'computer' without a format value |
| `node/13087507103` | clothes | Hej Skat | non-daily shop type 'clothes' without a format value |
| `way/32539510` | bicycle | FahrradSelbsthilfeWerkstatt | non-daily shop type 'bicycle' without a format value |
| `way/33145204` | books | Lesefutter | non-daily shop type 'books' without a format value |
| `way/43230726` | car | Mercedes-Benz Niederlassung Braunschweig, Betrieb Wolfsburg | car dealer: outdoor sales, the indoor area bounds nothing; no format value |
| `way/44068956` | car | Auto-Galerie Braunschweig | car dealer: outdoor sales, the indoor area bounds nothing; no format value |
| `way/134200206` | car | Autoservice Brandes GmbH | car dealer: outdoor sales, the indoor area bounds nothing; no format value |
| `way/158030276` | car | Sielemann Automobile | car dealer: outdoor sales, the indoor area bounds nothing; no format value |
| `way/184483758` | car | Dekra | car dealer: outdoor sales, the indoor area bounds nothing; no format value |
| `way/261144347` | computer | PC-Teufel.de | non-daily shop type 'computer' without a format value |
| `way/289543488` | computer | ComputerSpinnt | non-daily shop type 'computer' without a format value |
| `way/377596292` | florist |  | non-daily shop type 'florist' without a format value |
| `way/1309372437` | car | Hirth Automobile | car dealer: outdoor sales, the indoor area bounds nothing; no format value |
| `agentur-wolfenbuettel` | office (workplace) | Agentur fuer Arbeit Wolfenbuettel | move of 2025-01-02 and 27 employees documented (arbeitsagentur.de press release 2024-41); premises and co-users at Halchtersche Strasse 18 unknown, so the count cannot replace the building's work weight; the old building DENIAL0600001Bm2 keeps its zero |

## Release 2025c

Built with the command above (`--release-id 2025c`, the local manifest localized from `manifest.portable.json`), then the
shift-place fit on `workplace/workplace_potentials.gpkg`; both go into `releases/2025c/` (the fit in `shift-fit/`). The
record `docs/registry/data/building_potentials_2025c.yml` owns the digests, the changes against 2025b by field and the open
counts; the evidence set and the rule parameters are owned by `docs/registry/data/building_potential_corrections_2025.yml`.
Production reads 2025c since the owner's decision of 11 December 2026 (issue #748; the switch fact is in the record above); 2025b stays as the previous release. `release.json` names its workplace
inputs by file name and SHA-256, never by local path (`test_release_json_names_no_absolute_local_path`). The input
digests of `release.json` (`input_sha256`) hash every CSV and JSON input as committed text, CRLF read as LF, so a Windows and
a Linux checkout of one commit record one digest; GeoPackages, workbooks and archives are hashed as raw bytes;
`input_sha256_basis` names the basis per input. The research material behind the reviews (reports, decision tables, build
scripts of r04 to r06, the ring-removal generator) is one local archive under `corrections_2025/research-archive/`
(gitignored; copies also sit in the server data folder under the same relative path and on the institute share; the file list is its `MANIFEST.txt`, the zip's name and SHA-256 are in the 2025c record). Its text copies have the user name and home paths replaced by `<user>` and
`<home>` (column `scrubbed` of its `MANIFEST.txt`; the source files are unchanged).
