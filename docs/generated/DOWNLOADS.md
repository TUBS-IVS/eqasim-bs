<!-- THIS FILE IS GENERATED. DO NOT EDIT MANUALLY.
     Rebuild: python -m braunschweig.documentation build
     Sources: docs/registry/** + docs/decisions/ + docs/runs/ -->

# Downloads: what you need to run the model (generated)

Pick the way you want to run the model and see which inputs it reads.

| Way | Download | Apply | Request | Generate | Already in the repository |
|---|---|---|---|---|---|
| Production (MiD) (id `popsim_mid`) | 20 | 1 | 5 | 8 | 69 |
| PopulationSim with open data (id `popsim_open`) | 19 | 1 | 3 | 8 | 54 |
| Simple IPF with open data (id `simple_ipf_open`) | 19 | 1 | 0 | 6 | 20 |

The counts are for the full configuration of each way. The two open ways also need the tables that are built from the MiD package, so "open data" does not mean that no application is needed. With open data alone you can run the two small examples; they need no application and no request. The one of the simple IPF way is described in the [quick start](../../README.md#quick-start). The one of the PopulationSim way also needs the prepared census cells (section Generate) and the open 100 m population grid (section Download); its configuration is `configs/fixtures/config_smoke_popsim_open_mini.yml`.

This page holds no data. It says where each input comes from and how to get it.

## Download

You fetch these from the provider yourself.

### BBSR INKAR

#### BBSR INKAR average household income per Kreis

**These steps are not tested yet.** Source as recorded: https://www.inkar.de

- **Needed for:** all three ways
- **Licence:** dl-de/by-2-0
- **Version used:** INKAR household income table; file dated 2026-06-06. The edition is not stated in the file name or the record.
  - `eqasim-data/data/braunschweig/E_Haushaltseinkommen.xls`, 196.5 KiB, SHA-256 `7c2892666bac21662e1eb62d6899178af6c24c7437066b9c2ee43c3a5b59a518`

[Record](../registry/data/inkar_household_income.yml)

### BKG

#### VG250-EW administrative boundaries with population (BKG)

**These steps are not tested yet.** Source as recorded: https://gdz.bkg.bund.de/index.php/default/digitale-geodaten/verwaltungsgebiete/

- **Needed for:** all three ways
- **Licence:** dl-de/by-2-0
- **Version used:** BKG VG250-EW administrative boundaries with population, edition of 31 December; file dated 2026-06-06, the year is not part of the file name.
  - `eqasim-data/data/germany/vg250-ew_12-31.utm32s.gpkg.ebenen.zip`, 68.9 MiB, SHA-256 `51a31279653edc1488c98484ddbc346dcd9f77cf0b1d6a75cd2179da57ed962f`

[Record](../registry/data/vg250_ew.yml)

### BMDV / DESTATIS via mobilithek.info

#### VerBindungen traffic cells + commuter OD (BMDV research project)

**These steps are not tested yet.** Source as recorded: https://mobilithek.info (offer 'VerBindungen')

- **Needed for:** all three ways
- **Licence:** LICENSE_FREE_USE_OPEN_DATA
- **Version used:** VerBindungen project result, Gebietsstand 2019-12-31: zones, commuter OD table and margins; files dated 2026-07-16.
  - `eqasim-data/data/verbindungen/QZM-Berufspendler-VerBindungen-Verkehrszellen.csv`, 5.2 MiB, SHA-256 `272ff63c97877e06c318a71c249a59ff6846e80d20d295f6187ca065c59c6995`
  - `eqasim-data/data/verbindungen/QZM-Berufspendler-VerBindungen-Verkehrszellen-Einpendler-Ausland.csv`, 51.4 KiB, SHA-256 `7727a2f7223d880d417d95d8620ef8e791acaf763983b716d5ff1235c8bfe6db`
  - `eqasim-data/data/verbindungen/Shapefiles_VerBindungen_Zellen.zip`, 14.6 MiB, SHA-256 `b106a53e39987de27535e23b6fe009762b2b242555e7f8d473b20309991a56a5`
  - `eqasim-data/data/verbindungen/SvBaGeB_Relationen_WO_AO_Verkehrszellen.csv`, 107.2 MiB, SHA-256 `24c61007037bc77bdc93f08785c403929d7f4ea3147ec3f00e56d975f5784dd9`
  - `eqasim-data/data/verbindungen/SvBaGeB_Statisch_AO_Verkehrszellen.csv`, 340.0 KiB, SHA-256 `4e1a0b5e1de208315a5bc6ee61ceb7f5d45d7c12f03d7f95cc822da84ed74d07`
  - `eqasim-data/data/verbindungen/SvBaGeB_Statisch_WO_Verkehrszellen.csv`, 258.1 KiB, SHA-256 `90c531e8d237f529779a164bc53b0d400c0ddc01ffd0b6796f60350496c7a60f`

[Record](../registry/data/verbindungen.yml)

### BMV / BBSR

#### RegioStaR regional-statistical typology reference file (BMV/BBSR)

**These steps are not tested yet.** Source as recorded: https://mobilithek.info/mdp-api/files/aux/689522949364838400/2024%20RegioStaR-Referenzdateien_Mobilthek.xlsx

- **Needed for:** all three ways
- **Licence:** dl-de/by-2-0
- **Version used:** RegioStaR reference workbook 2024, Gebietsstand 2023 (sheet ReferenzGebietsstand2023); file dated 2026-11-05.
  - `eqasim-data/data/regiostar/regiostar_referenzdateien_2024.xlsx`, 11.8 MiB, SHA-256 `a55b217b3b5b8723bf970e4d89b7df6ea80b9c75846fc626de97320326b4990d`

[Record](../registry/data/regiostar.yml)

### Bundesagentur fuer Arbeit

#### BA Pendleratlas commuter flows (Ein-/Auspendler, Kreis OD)

**These steps are not tested yet.** Source as recorded: https://statistik.arbeitsagentur.de (Pendleratlas, krpend)

- **Needed for:** all three ways
- **Licence:** BA terms
- **Version used:** Pendleratlas exports with Gebietsstand 06/2025 and data of 01/2026 (record vintage), both files dated 2026-06-06.
  - `eqasim-data/data/braunschweig/statistik_pendler_2026042493412.csv`, 6.2 MiB, SHA-256 `e755253f9599d9ae97363f22ecb72bb102f19273017d48ce67eb8e0e3ba6f176`
  - `eqasim-data/data/braunschweig/statistik_pendler_2026042493430.csv`, 6.1 MiB, SHA-256 `3baeda5663d2272e7d9b84e9e6afa0a6e8e2132eab0ba9244a6ab1840b931347`

[Record](../registry/data/ba_pendleratlas.yml)

### DELFI / opendata-oepnv.de

#### GTFS Germany (DELFI) or regional ZGB feed

**These steps are not tested yet.** Source as recorded: https://www.opendata-oepnv.de (registration)

- **Needed for:** all three ways
- **Licence:** DELFI / CC-BY terms
- **Version used:** DELFI GTFS feed for Germany of 2026-06-02 (from the file name), clipped to the cordon extent.
  - `eqasim-data/data/gtfs_cordon/de_full_2026-06-02.zip`, 242.5 MiB, SHA-256 `dc6a1bcca1d1983584bc1d0b504064e89dcd19b78013f610e08cb109bb613a4d`

[Record](../registry/data/gtfs_feed.yml)

### INSEE / SDES

#### ENTD 2008 French national household travel survey

**These steps are not tested yet.** Source as recorded: https://www.statistiques.developpement-durable.gouv.fr/enquete-nationale-transports-et-deplacements-entd-2008

- **Needed for:** PopulationSim with open data, Simple IPF with open data
- **Licence:** INSEE/SDES open data
- **Version used:** ENTD 2008 survey as published by the French transport ministry, the five tables the pipeline reads, files dated 2026-06-06. Only the open workflows read them.
  - `eqasim-data/data/entd_2008/Q_individu.csv`, 16.3 MiB, SHA-256 `de04b838f2029d59e96c3bd07c2576514ff68d20d155b3fcd5d1e707d73572d3`
  - `eqasim-data/data/entd_2008/Q_tcm_individu.csv`, 17.9 MiB, SHA-256 `e9e1e31e00a1af5e641b44720c63aaa90e8ecbcdd83d08c0da87216f10ca8bfa`
  - `eqasim-data/data/entd_2008/Q_menage.csv`, 8.0 MiB, SHA-256 `8b9890b48e54baa7ddc735ee11cdd6a4e23eae84f4670af69fba7af83bb6faae`
  - `eqasim-data/data/entd_2008/Q_tcm_menage_0.csv`, 9.6 MiB, SHA-256 `7b98db94dbf230e982a864fdf45aebf6ed1b546b3c80d90c9bb5a230256abfe5`
  - `eqasim-data/data/entd_2008/K_deploc.csv`, 61.3 MiB, SHA-256 `c59f4f85fbb0dabee707abb9adbcf76e12686fae9ad48306902f76039814920e`

[Record](../registry/data/entd_2008.yml)

### Kraftfahrt-Bundesamt

#### KBA FE4 driving-licence stock (Bundesland)

**These steps are not tested yet.** Source as recorded: https://www.kba.de (Fahrerlaubnisbestand FE4)

- **Needed for:** Simple IPF with open data
- **Licence:** KBA terms
- **Version used:** KBA table FE4 on driving licences, edition 2024; file dated 2026-06-06.
  - `eqasim-data/data/germany/fe4_2024.xlsx`, 123.5 KiB, SHA-256 `9547ad02cdaac332da124d42c593798f95fcbf30969930ebe12b59f38b4ab568`

[Record](../registry/data/kba_fe4_licences.yml)

### LGLN

#### ALKIS Hausumringe Niedersachsen (official building footprints)

**These steps are not tested yet.** Source as recorded: https://opengeodata.lgln.niedersachsen.de ('Hausumringe Niedersachsen')

- **Needed for:** all three ways
- **Licence:** dl-de/zero-2-0
- **Version used:** Hausumringe Niedersachsen (LGLN building outlines), archive dated 2026-06-06. The compact parquet that the pipeline reads was rebuilt from it on 2026-12-21, after the reference run started; the parquet of the run is no longer kept, so only the archive carries a hash.
  - `eqasim-data/data/braunschweig/buildings/gebaeude-ni.zip`, 654.0 MiB, SHA-256 `14305b630f8cee0b06b64bf18c49cceb881e8fd6ebf4e4871c74751c946bd2e3`

[Record](../registry/data/alkis_buildings.yml)

#### ATKIS Basis-DLM landuse (FS_LN_03)

**These steps are not tested yet.** Source as recorded: https://opengeodata.lgln.niedersachsen.de ('ATKIS Basis-DLM')

- **Needed for:** all three ways
- **Licence:** dl-de/zero-2-0
- **Version used:** ATKIS Basis-DLM land-use layer for Niedersachsen, edition of 2026-01-01 (from the file name FS_LN_03_NI_260101). Archive and compact parquet are dated 2026-06-06 and are the files the reference run read.
  - `eqasim-data/data/braunschweig/landuse/FS_LN_03_NI_260101.zip`, 1.1 GiB, SHA-256 `d47408ac474c78bc97ba47b9ebfc5d8727052304475ba595f915ba3f9f3ef702`
  - `eqasim-data/data/braunschweig/preprocessed/landuse.parquet`, 127.5 MiB, SHA-256 `3fb29ed6888b35280a9db02e1452f09e889aa636689f062108e3d839540a3d12`

[Record](../registry/data/atkis_landuse.yml)

#### LGLN LoD2 3D building model (heights)

**These steps are not tested yet.** Source as recorded: https://opengeodata.lgln.niedersachsen.de (LoD2 tiles)

- **Needed for:** all three ways
- **Licence:** dl-de/zero-2-0
- **Version used:** LoD2 building heights from the LGLN tiles, as a compact parquet. The parquet was rebuilt on 2026-12-21, after the reference run started; the file of the reference run is no longer kept, so no hash is given.

[Record](../registry/data/lod2_heights.yml)

### LSN

#### LSN Kindertageseinrichtungen (staff and places, K2300112)

**These steps are not tested yet.** Source as recorded: https://www1.nls.niedersachsen.de/statistik/

- **Needed for:** Production (MiD), PopulationSim with open data
- **Licence:** dl-de/by-2-0
- **Version used:** Kindergarten table of Niedersachsen for the study region, file dated 2026-06-06. The record names no edition.
  - `eqasim-data/data/braunschweig/schools/nds_kitas_zgb.csv`, 1.5 KiB, SHA-256 `45e589922fcfea9a601a8be3e6abce81ee00dda8e7e6cc0ca27f707e137acf02`

[Record](../registry/data/lsn_kitas.yml)

#### LSN Schulverzeichnis ABS + BBS (school registers)

**These steps are not tested yet.** Source as recorded: https://www.statistik.niedersachsen.de (Schulverzeichnis_ABS_2025.xlsx, Verzeichnis_der_BBS_2024.xlsx)

- **Needed for:** Production (MiD), PopulationSim with open data
- **Licence:** dl-de/by-2-0
- **Version used:** School directories of Niedersachsen, general schools 2025 and vocational schools 2024 (record vintage); file dated 2026-06-06.
  - `eqasim-data/data/braunschweig/schools/nds_schools_zgb.csv`, 62.7 KiB, SHA-256 `3a68a7a2fc84d4cc827a15c745f42a0d19593751de30e9e200a428199a0dbe8d`

[Record](../registry/data/lsn_schools.yml)

### OpenStreetMap / Geofabrik

#### OpenStreetMap Niedersachsen extract (Geofabrik)

**These steps are not tested yet.** Source as recorded: https://download.geofabrik.de/europe/germany/niedersachsen-latest.osm.pbf

- **Needed for:** all three ways
- **Licence:** ODbL 1.0
- **Version used:** Geofabrik extract of Niedersachsen (file niedersachsen-latest), dated 2026-06-06, and the POI parquet built from it on the same day.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/osm/niedersachsen-latest.osm.pbf`, 469.1 MiB, SHA-256 `fdfacc8a563444df15f865705e0afe64c1be1de81b6e94c934842eda12942675`
  - `eqasim-data/data/braunschweig/preprocessed/osm_pois.parquet`, 479.3 KiB, SHA-256 `9da740ab122f6ed625e0f904a0fda2587a7873791d8936aacb9aed409771f123`

[Record](../registry/data/osm_niedersachsen.yml)

### OpenStreetMap / Geofabrik (clipped in-repo)

#### OSM Germany ring extract for the cordon network

**These steps are not tested yet.** Source as recorded: clipped from the Germany extract

- **Needed for:** Production (MiD), PopulationSim with open data
- **Licence:** ODbL 1.0
- **Version used:** OSM data of 2026-06-07T20:21:20Z (replication timestamp of the PBF header): Geofabrik Germany extract, clipped to the ring around the study area with osmconvert 0.8.10. The file is dated 2026-06-22.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/osm/germany-latest.zgb_ring.osm.pbf`, 377.9 MiB, SHA-256 `8ab89fd03e2b486fb4469eab09821b92f649b22dbb2f584132557a43220f4fd9`

[Record](../registry/data/osm_cordon_ring.yml)

### Regionalstatistik / BA

#### GENESIS 13111-01-03-5 SvB at workplace (Gemeinde)

**These steps are not tested yet.** Source as recorded: https://www.regionalstatistik.de/genesis/online (code 13111)

- **Needed for:** all three ways
- **Licence:** dl-de/by-2-0
- **Version used:** GENESIS table 13111-01-03-5 (employees at workplace by municipality, reference day 30 June); file dated 2026-06-06, the year is not part of the file name.
  - `eqasim-data/data/braunschweig/13111-01-03-5.xlsx`, 658.1 KiB, SHA-256 `045932305a5d58492a5b777b2db16559849e6600ccfd93bcad45954853598076`

[Record](../registry/data/genesis_svb_workplace.yml)

#### GENESIS 13111-06-02-4 SvB at residence (Kreis x sex x age)

**These steps are not tested yet.** Source as recorded: https://www.regionalstatistik.de/genesis/online (code 13111)

- **Needed for:** all three ways
- **Licence:** dl-de/by-2-0
- **Version used:** GENESIS table 13111-06-02-4 (employees at residence, reference day 30 June); file dated 2026-06-06, the year is not part of the file name.
  - `eqasim-data/data/braunschweig/13111-06-02-4.xlsx`, 171.1 KiB, SHA-256 `8f92958c0446be84d60d00831d814c2aa1837b96b5b60c33d88246cd2dc501ea`

[Record](../registry/data/genesis_svb_residence.yml)

### Regionalverband Grossraum Braunschweig (RGB), ArcGIS Enterprise REST service Verkehr/Tarifzonen

#### Official VRB tariff zone polygons (Regionalverband Grossraum Braunschweig ArcGIS)

**These steps are not tested yet.** Source as recorded: https://webgis.regionalverband-braunschweig.de/server/rest/services/Verkehr/Tarifzonen/MapServer/0

- **Needed for:** Production (MiD)
- **Licence:** unknown
- **Version used:** VRB tariff-zone polygons from the regional web service (portal item of 2023-11 and 2023-12), retrieved 2026-09-24.
  - `eqasim-data/data/vrb/vrb_tarifzonen_rgb_25832.geojson`, 3.2 MiB, SHA-256 `75765a03fa9235b40e7df2f3ee29889257c3d9e8cbbb3036cbde452b9206aa4a`

[Record](../registry/data/vrb_tariff_zone_polygons.yml)

### Statistische Aemter

#### Zensus 2022 1000A-2081 persons by size and type of the household

**These steps are not tested yet.** Source as recorded: https://ergebnisse.zensus2022.de (flat-file export)

- **Needed for:** Simple IPF with open data
- **Licence:** dl-de/by-2-0
- **Version used:** Zensus 2022 table 1000A-2081 (census day 2022-05-15); file dated 2026-06-06.
  - `eqasim-data/data/braunschweig/1000A-2081_de_flat.zip`, 9.2 MiB, SHA-256 `de8aa0a92eaaa972ffe58f6161b248e8c159f500b69958dfe00a811e00aafe9b`

[Record](../registry/data/zensus2022_households_type.yml)

#### Zensus 2022 1000A-3082 persons by age, sex, household size

**These steps are not tested yet.** Source as recorded: https://ergebnisse.zensus2022.de (flat-file export)

- **Needed for:** Simple IPF with open data
- **Licence:** dl-de/by-2-0
- **Version used:** Zensus 2022 table 1000A-3082 (census day 2022-05-15); file dated 2026-06-06.
  - `eqasim-data/data/braunschweig/1000A-3082_de_flat.zip`, 58.6 MiB, SHA-256 `bd83417fe79389054046a9dddf073626ae3e9d30e77e2cf91832fe2a5298bcf9`

[Record](../registry/data/zensus2022_age_sex_size.yml)

#### Zensus 2022 5000H-2001 households by size (Gemeinde)

**These steps are not tested yet.** Source as recorded: https://ergebnisse.zensus2022.de (flat-file export)

- **Needed for:** all three ways
- **Licence:** dl-de/by-2-0
- **Version used:** Zensus 2022 table 5000H-2001 (census day 2022-05-15); file dated 2026-06-06.
  - `eqasim-data/data/braunschweig/5000H-2001_de_flat.csv`, 132.9 MiB, SHA-256 `385e06e1f583acec82f81b968b05debf7779c1726316eafa66e6f8504de0dc3f`

[Record](../registry/data/zensus2022_households_size.yml)

### Statistische Aemter / z22data mirror

#### Zensus 2022 open 100 m population grid (INSPIRE)

**These steps are not tested yet.** Source as recorded: https://github.com/JsLth/z22data

- **Needed for:** Simple IPF with open data
- **Licence:** dl-de/by-2-0
- **Version used:** Open Zensus 2022 100 m population grid (census day 2022-05-15); file dated 2026-06-06.
  - `eqasim-data/data/zensus_grid/population_100m.parquet`, 9.4 MiB, SHA-256 `5b3a350ee85e454ae487a4e233acf5310964586fc175fdff6a98f616b6cc0a03`

[Record](../registry/data/zensus2022_grid_open.yml)

### Statistische Aemter des Bundes und der Laender

#### Zensus 2022 employed persons by age class and sex per Kreis (Regionaltabelle Bildung und Erwerbstaetigkeit)

**These steps are not tested yet.** Source as recorded: Zensus 2022 Regionaltabelle "Bildung und Erwerbstaetigkeit" (https://www.zensus2022.de, Regionaltabelle_Bildung_Erwerbstaetigkeit.xlsx), sheet CSV-ET_Alter (columns ET_ALTER_ERW__<class>_<M\|W>), the class order checked against sheet ET Alter; the cleancensus repository keeps the copy this table was written from under data/raw/regionaltabellen/ (sha256 aad34940d33fa984e900ee18f732b53e60c6b6cb20da4d1305073d016c6a0a12, recorded in the CSV header).

- **Needed for:** Production (MiD), PopulationSim with open data
- **Licence:** dl-de/by-2-0
- **Version used:** Zensus 2022 employed persons by age and sex per district (census day 2022-05-15), extracted table dated 2026-10-15.
  - `eqasim-data/data/braunschweig/popsim/zensus2022_employed_by_age_kreis.csv`, 4.6 KiB, SHA-256 `43d64e5d0f8bfb417385290dcb96ed94b1b1992dcd550afd82235b2c70ebb586`

[Record](../registry/data/zensus2022_employed_by_age_kreis.yml)

### Statistisches Bundesamt (GENESIS)

#### DESTATIS 12411-0018 population by Kreis, sex, age

**These steps are not tested yet.** Source as recorded: https://www-genesis.destatis.de/genesis/online (code 12411, flat CSV)

- **Needed for:** all three ways
- **Licence:** dl-de/by-2-0
- **Version used:** Destatis table 12411-0018, population on 2024-12-31 (record vintage); file dated 2026-06-06.
  - `eqasim-data/data/braunschweig/12411-0018_de.csv`, 118.4 KiB, SHA-256 `d54f734a9c1ad04788de918254c62061482cdadd0301054edd8743617a0923f9`

[Record](../registry/data/destatis_population_kreis.yml)

### TU Berlin VSP

#### VSP german-wide-freight v3 (plans + DE/EU routing network)

**These steps are not tested yet.** Source as recorded: https://svn.vsp.tu-berlin.de/repos/public-svn/matsim/scenarios/countries/de/german-wide-freight/v3/

- **Needed for:** Production (MiD)
- **Licence:** VSP/MATSim open data (CC BY-NC-ND publication)
- **Version used:** German-wide freight scenario v3 (Lu et al. 2022): plans and network, files dated 2026-06-22.
  - `eqasim-data/data/braunschweig/freight/german-wide-freight-v3/german_freight.100pct.plans.xml.gz`, 69.1 MiB, SHA-256 `66677aaacc0916cf0d027c81aa1f049650dda24dcb796255edb1465cba02f3aa`
  - `eqasim-data/data/braunschweig/freight/german-wide-freight-v3/germany-europe-network.xml.gz`, 60.3 MiB, SHA-256 `3bf148f1b63543bfa688b8677d31edbb83f5e5bef1ead24e539a30988924173f`

[Record](../registry/data/german_wide_freight_v3.yml)

## Apply

Access has to be applied for with the data owner.

#### MiD 2023 B1 microdata package (households, persons, trips, cars, ...)

- **Needed for:** all three ways
- **Account:** An application to the BASt MobilityData-Campus with a signed usage agreement for the scientific-use file.
- **Licence:** restricted scientific use

Steps:

1. Check whether you need the package at all. Production needs it. The full configurations of the two open workflows need it as well: for the engine power of the cars (the tables mid2023_power and fleet_model_age, fleet_power_conditioning_enabled) and, in the PopulationSim workflow, for the commuters from outside (cordon_enabled). Both small examples run without it; then skip the other steps.
2. Apply for the MiD 2023 scientific-use data, package B1, and sign the usage agreement. Page: <https://www.bast.de/DE/Publikationen/Daten/VerhaltenundSicherheit/MDC/MobilityData-Campus_node.html>.
3. Save MiD2023_Haushalte.csv, MiD2023_Personen.csv, MiD2023_Wege.csv and MiD2023_Autos.csv of the delivery in this folder. The pipeline reads the first three; the Autos file is only needed to build the engine power tables of the cars. The folder is not part of the repository and the files must never be committed. Place: `eqasim-data/data/braunschweig/popsim/mid2023_raw`.

- **Version used:** MiD 2023, package B1 (survey year 2023): the three files the popsim donor path reads, dated 2026-06-16. The Autos file is not in this list.
  - `eqasim-data/data/braunschweig/popsim/mid2023_raw/MiD2023_Haushalte.csv`, 52.4 MiB, SHA-256 `a40b41b26654831b4296d8f34c709bda40f8a7d323fcf4e25106be6acde0f3c3`
  - `eqasim-data/data/braunschweig/popsim/mid2023_raw/MiD2023_Personen.csv`, 333.1 MiB, SHA-256 `fcb458bf720a0686aa63a5a00e36f489e23b42b6c4b02a7210636da58dc4a0cb`
  - `eqasim-data/data/braunschweig/popsim/mid2023_raw/MiD2023_Wege.csv`, 670.3 MiB, SHA-256 `78be5d58354cb88b04906a03856a7c1df9745fd67036abb3c4f5e83e4e5fa0b6`

[Record](../registry/data/mid2023_b1.yml)

## Request

TUBS-IVS sends these after a request.

#### Building potentials, release 2025c (retail rule, corrected evidence set, refitted shift-place weights)

- **Needed for:** Production (MiD)
- **Licence:** Derived from supplier release 08 (ALKIS and OpenStreetMap), subject to supplier redistribution terms.

Steps:

1. The building potentials are built by the public pipeline; the files used here can be requested. Page: <https://github.com/TUBS-IVS/Activities-and-Potentials-Calculation-Pipeline>.
2. Open the issue form Data request. Name the files workplace_potentials.gpkg, release.json and building_changes.csv in the folder workplace of release 2025c (record building_potentials_2025c), the purpose, your institution and whether you will publish results. Do not post an e-mail address or personal data in the public issue. Page: <https://github.com/TUBS-IVS/eqasim-bs/issues/new?template=data-request.yml>.
3. Save the potentials at this place and the two other files beside them; the pipeline reads them from there. Place: `eqasim-data/data/braunschweig/buildings/releases/2025c/workplace/workplace_potentials.gpkg`.

- **Version used:** Building release 2025c (candidate dated 2025-12-31), file dated 2026-12-11. Production reads it since that day; the reference run, which started on 2026-12-05, read release 2025b instead (record building_potentials_workplaces_2025).
  - `eqasim-data/data/braunschweig/buildings/releases/2025c/workplace/workplace_potentials.gpkg`, 22.5 MiB, SHA-256 `615e2762bb9ac4f3239b5a30857bc64fa9e6d75f45d43e2228cecd452cc87468`

[Record](../registry/data/building_potentials_2025c.yml)

#### Parking garages and surface lots of eight ZGB towns with their own tariff, one point per facility (October 2026)

- **Needed for:** Production (MiD), PopulationSim with open data
- **Licence:** several terms, one per source; read them in the record linked below

Steps:

1. The layer is compiled from OpenStreetMap and own internet research; it is not distributed in the repository.
2. Open the issue form Data request. Name the file parking_garages_2026.geojson (record parking_garages_2026), the purpose, your institution and whether you will publish results. Do not post an e-mail address or personal data in the public issue. Page: <https://github.com/TUBS-IVS/eqasim-bs/issues/new?template=data-request.yml>.
3. Save the delivered file at this place; the pipeline reads it from there. Place: `eqasim-data/data/braunschweig/parking/parking_garages_2026.geojson`.

- **Version used:** Garage and car-park layer, package of 2026-10-07 (tariffs retrieved 2026-10-02 to 2026-10-07) with the large-lot package of 2026-10-13; file dated 2026-10-19.
  - `eqasim-data/data/braunschweig/parking/parking_garages_2026.geojson`, 355.6 KiB, SHA-256 `e6a8768c5b5a223ca415eebc29bd01c7ef203f110e73c212a8704a8377ab0ca4`

[Record](../registry/data/parking_garages_2026.yml)

#### Parking cost zone polygons of the ZGB (55 zones in eleven municipalities)

- **Needed for:** Production (MiD), PopulationSim with open data
- **Licence:** several terms, one per source; read them in the record linked below

Steps:

1. The layer is compiled from OpenStreetMap and own internet research; it is not distributed in the repository.
2. Open the issue form Data request. Name the file parking_zones_2026.geojson (record parking_zones_2026), the purpose, your institution and whether you will publish results. Do not post an e-mail address or personal data in the public issue. Page: <https://github.com/TUBS-IVS/eqasim-bs/issues/new?template=data-request.yml>.
3. Save the delivered file at this place; the pipeline reads it from there. Place: `eqasim-data/data/braunschweig/parking/parking_zones_2026.geojson`.

- **Version used:** Parking zones digitised on 2026-09-29, municipal and regional packages added up to 2026-10-08; file dated 2026-10-15.
  - `eqasim-data/data/braunschweig/parking/parking_zones_2026.geojson`, 216.8 KiB, SHA-256 `7b200b87963e59c365c257591c92e7cea938e5ed3ccbb90f63c7970a45567504`

[Record](../registry/data/parking_zones_2026.yml)

#### Resident parking districts of Braunschweig (A, B, C), Goslar (A, B, C, F, G, H, J), Wolfsburg (A-G, K, VO, FA), Peine (A-G), Helmstedt (HE_RING) and Wolfenbuettel (WF_CENTRE), a second layer next to the parking cost zones

- **Needed for:** Production (MiD), PopulationSim with open data
- **Licence:** several terms, one per source; read them in the record linked below

Steps:

1. The layer is compiled from OpenStreetMap and own internet research; it is not distributed in the repository.
2. Open the issue form Data request. Name the file parking_resident_districts_2026.geojson (record parking_resident_districts_2026), the purpose, your institution and whether you will publish results. Do not post an e-mail address or personal data in the public issue. Page: <https://github.com/TUBS-IVS/eqasim-bs/issues/new?template=data-request.yml>.
3. Save the delivered file at this place; the pipeline reads it from there. Place: `eqasim-data/data/braunschweig/parking/parking_resident_districts_2026.geojson`.

- **Version used:** Resident-parking districts built 2026-10-01, extended on 2026-10-14; file dated 2026-10-15.
  - `eqasim-data/data/braunschweig/parking/parking_resident_districts_2026.geojson`, 363.0 KiB, SHA-256 `5cc8d31d6b78285adf8d5c7c990cf29f00b5e1fa88f0b7c74eab6aa0ef807dda`

[Record](../registry/data/parking_resident_districts_2026.yml)

#### Building-level activity potentials, redistribution release 08 (TUBS-IVS pipeline, October 2026)

- **Needed for:** Production (MiD)
- **Licence:** derived from dl-de/zero-2-0 (ALKIS, LGLN) + ODbL (OpenStreetMap)

Steps:

1. The building potentials are built by the public pipeline; the files used here can be requested. Page: <https://github.com/TUBS-IVS/Activities-and-Potentials-Calculation-Pipeline>.
2. Open the issue form Data request. Name the file 08_redistribution.gpkg (record building_potentials_redistribution), the purpose, your institution and whether you will publish results. Do not post an e-mail address or personal data in the public issue. Page: <https://github.com/TUBS-IVS/eqasim-bs/issues/new?template=data-request.yml>.
3. Save the delivered file at this place; the pipeline reads it from there. Place: `eqasim-data/data/braunschweig/buildings/08_redistribution.gpkg`.

- **Version used:** Delivered layers written on 2026-10-20 (record vintage); the file on the server is dated 2026-11-11 and is the one the reference run read.
  - `eqasim-data/data/braunschweig/buildings/08_redistribution.gpkg`, 25.7 MiB, SHA-256 `84af5b19bb36646923c08d4fc98b92215cc189b920874c182e3cbcbfdbc0e67f`

[Record](../registry/data/building_potentials_redistribution.yml)

## Generate

A script or a public pipeline builds these from other inputs.

#### ADAC model offering intervals and documented system ratings by type code

**These steps are not tested yet.** Source as recorded: https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/ Run python scripts/build_adac_catalogue.py with the committed source list scripts/adac_sources.txt and the ADAC links from B24 and B27. Supply --sources FILE to replace the list with one public ADAC vehicle or generation URL per line. A generation URL discovers representative variants through the visible model table. The tool writes extracted facts and individual source URLs, dates and response text SHA-256 digests. Use the same snapshot for all runs in a comparison. The adjacent local adac_pages.jsonl cache permits resuming without refetching completed records. Use --refresh to create a new sample. A change to a page or the generation listing can change the sample. Preserve previous snapshots separately for reproduction.

- **Needed for:** all three ways
- **Licence:** ADAC website terms and database rights
- **Version used:** Catalogue built from public ADAC pages on 2026-12-13 (record vintage). The file was rebuilt on 2026-12-14, after the reference run started; the file of the reference run is no longer kept, so no hash is given.

[Record](../registry/data/adac_catalogue.yml)

#### Household model and engine periods, electrified fuel codes and MiD engine classes

**These steps are not tested yet.** Source as recorded: Build hsn_tsn_lookup first. Run python scripts/build_fleet_variant_power.py --mid-path PATH --fz6 XLSX --sv42 PDF. PATH is the MiD B1 Autos CSV or its directory. The JSON includes SHA-256 digests of the four local inputs, coverage counts, HSN, TSN, kW, stock, interval and evidence type, plus household-supported survey shares and SV 4.2 fuel codes by type and kW. Rows with segment "all" contain petrol and diesel power classes by age pooled across segments before applying the same household screens. Supported segment, drive and age rows include the weighted mean in kW of all valid responses in the cell, including thin power classes. Rebuild older B26 files for fleet_power_age_margins_enabled. See ADR-0242, ADR-0243 and ADR-0245 for assumptions. KBA FZ 6.1, worksheet FZ 6.1, columns B, D and F https://www.govdata.de/suche/daten/fz-6-2026-bestand-an-kraftfahrzeugen-und-kraftfahrzeuganhangern-nach-hersteller-und-typen-am-1- KBA SV 4.2, German passenger cars, archived copy https://www.trabantteam-freital.de/extra/schluesselnummern/pdfs/kba_sv42_20250815.pdf VW and Opel generation and engine profiles are linked from the builder. Fuel key definitions in KBA SV 1, pp. 82-83 https://impostosobreveiculos.info/ficheiros/2021/Especificacoes_Livrete_Alemao.pdf#page=82

- **Needed for:** all three ways
- **Built from:** [HSN/TSN type-key lookup with technical vehicle data (scrape)](#hsntsn-type-key-lookup-with-technical-vehicle-data-scrape), [MiD 2023 B1 microdata package (households, persons, trips, cars, ...)](#mid-2023-b1-microdata-package-households-persons-trips-cars-)
- **Licence:** Restricted MiD scientific-use agreement and individual source terms
- **Version used:** Model-age table from KBA FZ 6.1 (2026-01-01), SV 4.2 (2025-08-15) and MiD 2023 B1. The file was rebuilt on 2026-12-14, after the reference run started; the file of the reference run is no longer kept, so no hash is given.

[Record](../registry/data/fleet_model_age.yml)

#### KBA fuel and emission codes for household engine variants

**These steps are not tested yet.** Source as recorded: Download the reviewed editions from the Kraftfahrt-Bundesamt. https://www.kba.de/SharedDocs/Downloads/DE/SV/sv221_m1_schad_pdf.pdf?__blob=publicationFile https://www.kba.de/SharedDocs/Downloads/DE/Statistik/SV/sv1_2025_03_pdf.pdf?__blob=publicationFile Run python scripts/build_fleet_emissions.py --sv221 SV221.pdf --sv1 SV1.pdf --output eqasim-data/data/braunschweig/kba/derived/fleet_emissions.json with pypdfium2. Keep the two original PDFs for reproduction. Both SHA-256 digests, the source editions and reviewed registration limits are pinned in braunschweig/data/kba/vehicle_emissions.py. The URLs may change content. Review new editions before rebuilding. No network or PDF reader is needed at synthesis time.

- **Needed for:** all three ways
- **Licence:** KBA source terms for the two published registers
- **Version used:** Emission tables from the KBA documents SV 2.2.1 (2026-09-15) and SV 1 (2025-03). The file was rebuilt on 2026-12-14, after the reference run started; the file of the reference run is no longer kept, so no hash is given.

[Record](../registry/data/fleet_emissions.yml)

#### cleancensus Kreis control tables (employment, degrees)

**These steps are not tested yet.** Source as recorded: https://github.com/TUBS-IVS/cleancensus

- **Needed for:** Production (MiD), PopulationSim with open data
- **Licence:** dl-de/by-2-0 (source data)
- **Version used:** CleanCensus district controls (census day 2022-05-15): the three parquet tables, dated 2026-06-22.
  - `eqasim-data/data/braunschweig/popsim/kreis_controls/kreis_berufl_abschluss.parquet`, 85.4 KiB, SHA-256 `775f68f7036354fd4b69d3c05fca1fb3469ce1d290af3ad98e14f5ae109a1357`
  - `eqasim-data/data/braunschweig/popsim/kreis_controls/kreis_erwerbsstatus.parquet`, 52.4 KiB, SHA-256 `434af57bd192994e6b497478f73b3df75a3ac617b6090c751bc26dc681703cbf`
  - `eqasim-data/data/braunschweig/popsim/kreis_controls/kreis_schulabschluss.parquet`, 73.5 KiB, SHA-256 `581d0d48e55a651ddfdba3469f6729cb9afa3dbae2edf72cb98fd132f0df5f61`

[Record](../registry/data/cleancensus_kreis_controls.yml)

#### cleancensus prepared Zensus 2022 grid, denoised (100 m + 1 km controls)

**These steps are not tested yet.** Source as recorded: https://github.com/TUBS-IVS/cleancensus

- **Needed for:** Production (MiD), PopulationSim with open data
- **Licence:** dl-de/by-2-0 (source data)
- **Version used:** CleanCensus cell grids version 8 (denoised), 100 m and 1 km, built on 2026-12-25 (census day 2022-05-15). Production reads them since ADR-0298; the reference run read the earlier build of 2026-06-16.
  - `eqasim-data/data/braunschweig/popsim/cells/zensus2022_grid_100m_de_v8_denoised.parquet`, 8.6 GiB, SHA-256 `b8136e6130fc22eaed1bc3ccb992728a6d6303a21ce1d8fbae11f5cf29d9d111`
  - `eqasim-data/data/braunschweig/popsim/cells/zensus2022_grid_1km_de_v8_denoised.parquet`, 399.0 MiB, SHA-256 `7797abef6a2e4f8e6c0d3c0264240b340ed413955ac88d0c9db2a1ddc10aff05`

[Record](../registry/data/zensus2022_grid_cells.yml)

#### VRB tariff zones (Verkehrsverbund Region Braunschweig)

**These steps are not tested yet.** Source as recorded: https://www.vrb-online.de/de/tickets/tarifzonen-preisstufen

- **Needed for:** PopulationSim with open data, Simple IPF with open data
- **Licence:** VRB terms
- **Version used:** VRB tariff-zone page and the station list built from it, both dated 2026-06-06.
  - `eqasim-data/data/vrb/tarifzonen.html`, 235.1 KiB, SHA-256 `700c8b7c4cb4e8d97328a4ec65b82417998e3ce7ab9060fc7bbaccc844242827`
  - `eqasim-data/data/vrb/stations.json`, 6.3 MiB, SHA-256 `6689afea1fa59a20be210af6b988f7388d7af1aa0e1b54dc8ddfa231ca93673d`

[Record](../registry/data/vrb_tariff_zones.yml)

#### MiD home-office-day donor pool (run-time attributes + trip chains)

**These steps are not tested yet.** Source as recorded: Built at every pipeline run by braunschweig.synthesis.commute_day.home_office_donors_stage (braunschweig/synthesis/commute_day/donor_pool.py) from the SAME raw MiD 2023 delivery the popsim_mid donor path reads (MiD2023_Personen.csv, MiD2023_Wege.csv, MiD2023_Haushalte.csv under braunschweig.population.popsim.mid_dir; see the mid2023_b1 data record). Universe: MiD persons with arbwo == weekday, P_STARB1 == worked, starb2 == at_home (a full home-office reporting day). Trips are built with braunschweig.popsim.trips.build_validated_trip_table using the IDENTICAL keyword arguments (resample=True, escort_purpose, escort_passive_education, explicit_round_trip_purposes, random_seed) that braunschweig.popsim.trips_stage.run passes for the synthetic population, minus the per-person departure-time jitter (applied once, later, by plan_replacement, keyed by the RECEIVING person, never by the donor).

- **Needed for:** Production (MiD)
- **Built from:** [MiD 2023 B1 microdata package (households, persons, trips, cars, ...)](#mid-2023-b1-microdata-package-households-persons-trips-cars-)
- **Licence:** derived from restricted scientific-use microdata (MiD 2023 B1)
- **Version used:** Donor pool built at every pipeline run from the MiD 2023 B1 files (record mid2023_b1). No file is stored, so no hash is given.

[Record](../registry/data/mid2023_home_office_day_donors.yml)

#### MiD 2023 B1 reported engine-power distributions for household cars

**These steps are not tested yet.** Source as recorded: Run python scripts/build_mid_power.py [--mid-path PATH] [--data-path PATH]. PATH of --mid-path is MiD2023_Autos.csv or its folder (record mid2023_b1). The builder uses A_KW, A_PS, A_GEW, seg_kba and A_ANTRIEB with H_ID and A_ID for screening, household support and the household holdout. The CSV and adjacent mid2023_power.audit.json record the release and source SHA-256. The audit also records exclusions, coverage and household-clustered holdout comparisons.

- **Needed for:** all three ways
- **Built from:** [MiD 2023 B1 microdata package (households, persons, trips, cars, ...)](#mid-2023-b1-microdata-package-households-persons-trips-cars-)
- **Licence:** Aggregate of restricted scientific-use data (MiD usage agreement)
- **Version used:** Power table built from the MiD 2023 B1 car file (codebook v1.1). The file is not committed and was rebuilt on 2026-12-19, after the reference run started; the file of the reference run is no longer kept, so no hash is given.

[Record](../registry/data/mid2023_power.yml)

#### HSN/TSN type-key lookup with technical vehicle data (scrape)

**These steps are not tested yet.** Source as recorded: https://www.hsn-tsn.de

- **Needed for:** all three ways
- **Licence:** website terms (unclear)
- **Version used:** HSN/TSN lookup scraped from the public lookup site; file dated 2026-06-23.
  - `eqasim-data/data/braunschweig/kba/hsn_tsn_lookup.csv`, 1.9 MiB, SHA-256 `dcf59da5a7e5965ae8e7f94a2500048388f20356ae62b5e8b10739f3def6f5a1`

[Record](../registry/data/hsn_tsn_lookup.yml)

## Already in the repository, provided by TUBS-IVS

These files are committed. Nothing has to be downloaded.

| Input | Needed for | Rests on | Recompute |
|---|---|---|---|
| [Additional documented BEV maximum and hybrid system power examples](../registry/data/plug_in_power_supplement.yml) | all three ways | ADAC Autokatalog and manufacturer specifications | compiled from public sources |
| [Documented BEV maximum and PHEV system power examples](../registry/data/plug_in_power_examples.yml) | all three ways | ADAC Autokatalog and manufacturer specifications | compiled from public sources |
| [MiD 2023 B1 household car age contrasts by area and holder](../registry/data/mid2023_age_by_area_holder.yml) | all three ways | BMDV / infas, derived from mid2023_b1 | can be recomputed from your own MiD data |
| [MiD household access to residential charging](../registry/data/mid2023_home_charging.yml) | all three ways | BMDV / infas, derived from mid2023_b1 | cannot be recomputed |
| [MiD usual parking at home per household vehicle](../registry/data/mid2023_residential_parking.yml) | all three ways | BMDV / infas, derived from mid2023_b1 | cannot be recomputed |
| [MiD household car holder probabilities](../registry/data/mid2023_holder.yml) | all three ways | BMDV / infas, derived in-repo | cannot be recomputed |
| [Planning places and group equivalents for under-six childcare](../registry/data/kita_group_sizes.yml) | Production (MiD), PopulationSim with open data | City of Braunschweig | compiled from public sources |
| [Childcare establishment identities, limits and group equivalents](../registry/data/kita_capacity_evidence.yml) | Production (MiD), PopulationSim with open data | City of Braunschweig, local municipalities and providers, OpenStreetMap contributors | compiled from public sources |
| [External employee reporting-day reference by residence Land and commute length](../registry/data/mid2023_external_worker_days.yml) | Production (MiD), PopulationSim with open data | Derived from MiD 2023 SUF B1 | can be recomputed from your own MiD data |
| [KBA wohnmobile stock by holder age (hand-transcribed, Stichtag 2025-04-01)](../registry/data/kba_wohnmobile_holder_age.yml) | all three ways | Kraftfahrt-Bundesamt (infographic "Eine Million Wohnmobile" + PM 23/2025) | compiled from public sources |
| [Own shares of shift work and night work of three Salzgitter steel sites, from documented counts of persons in shift systems](../registry/data/shift_site_shift_shares.yml) | Production (MiD), PopulationSim with open data | NLWKN (Niedersaechsischer Landesbetrieb fuer Wasserwirtschaft, Kuesten- und Naturschutz), application document of Salzgitter Flachstahl ... | compiled from public sources |
| [Niedersachsentarif and Deutschlandtarif second-class single fares by tariff distance (valid from 2025-12-14)](../registry/data/external_regional_rail_single_fares_2026.yml) | all three ways | Niedersachsentarif GmbH; Deutschlandtarifverbund GmbH | compiled from public sources |
| [Coverage register of the ZGB parking cost zones (status of every municipality, excluded areas)](../registry/data/parking_coverage_register_2026.yml) | Production (MiD), PopulationSim with open data | Own compilation (issue #249); municipality universe from the pipeline's data.spatial.municipalities (VG250, BKG), names from the BA ... | compiled from public sources |
| [Off-street parking lots of the model region with estimated spaces, one point per lot (OSM, September 2026)](../registry/data/parking_lots_osm_2026.yml) | all three ways | Own derivation (issue #465, ADR-0169) from OpenStreetMap data: the pinned Geofabrik extract niedersachsen-260929.osm.pbf (SHA-256 ... | compiled from public sources |
| [Parking tariffs of the ZGB parking cost zones, one sourced row per zone (September 2026)](../registry/data/parking_tariffs_2026.yml) | Production (MiD), PopulationSim with open data | Own transcription (issue #249) of public tariff publications: Stadt Braunschweig (ParkGO 2022 as amended 2025-11-04, BgA Entgeltordnung ... | compiled from public sources |
| [Zensus 2022 2000S-2001 employed persons by age group](../registry/data/zensus2022_employment_age.yml) | Production (MiD), PopulationSim with open data | Statistische Aemter | compiled from public sources |
| [Zensus 2022 persons with a university entrance qualification and with a completed school degree, per Kreis and ten-year age band 20 to 69 (table 2000S-2038)](../registry/data/zensus2022_school_degree_by_kreis_age.yml) | Production (MiD), PopulationSim with open data | Statistische Aemter des Bundes und der Laender | compiled from public sources |
| [Shift work and night work among dependent employees by WZ 2008 division, Germany, Mikrozensus 2023 (first results, selected divisions)](../registry/data/mikrozensus_shift_work_by_division.yml) | Production (MiD), PopulationSim with open data | Statistisches Bundesamt (Mikrozensus 2023), as printed in the annex of Deutscher Bundestag Drucksache 20/14004 (2 December 2024), Antwort ... | compiled from public sources |
| [SrV parking pairs and predominant charging location](../registry/data/srv2023_residential_parking.yml) | all three ways | TU Dresden / Stadt Braunschweig / RGB, derived from srv2023_raw | cannot be recomputed |
| [SrV company car contrasts and registration exposure](../registry/data/srv2023_holder.yml) | all three ways | TU Dresden / Stadt Braunschweig / RGB, derived in-repo | cannot be recomputed |
| [SrV 2023 parking place and payment of car commuters by workplace class (committed aggregate)](../registry/data/srv2023_commute_parking_by_workplace_class.yml) | Production (MiD), PopulationSim with open data | TU Dresden, SrV 2023 Braunschweig + RGB scientific-use file SciUse_v4 (the two P2 add-on person modules, the person file and the trip ... | cannot be recomputed |
| [VRB price-stage matrix (48 x 48, printed Stand 01.01.2022)](../registry/data/vrb_price_stage_matrix_2022.yml) | all three ways | Verkehrsverbund Region Braunschweig GmbH | compiled from public sources |
| [VRB ticket prices per price class, snapshot 2026-06-20](../registry/data/vrb_dated_price_inputs_2026.yml) | all three ways | Verkehrsverbund Region Braunschweig GmbH (Tarifflyer 2026, Preistafel 2026) | compiled from public sources |
| [Weights of the home Gemeinden of external employees per workplace Gemeinde and home Kreis](../registry/data/incommuter_origin_weights.yml) | Production (MiD), PopulationSim with open data | derived by scripts/build_incommuter_origin_weights.py from the Statistische Aemter der Laender, the Bundesagentur fuer Arbeit and the BKG | compiled from public sources |
| [Bosserhof building-class mappings (purpose / location category)](../registry/data/bosserhof_mappings.yml) | Production (MiD) | derived in-repo | compiled from public sources |
| [Commuter mode and distance reference tables (MiD 2023 and Mikrozensus 2024)](../registry/data/mikrozensus_pendler_modes.yml) | Production (MiD), PopulationSim with open data | derived in-repo from DESTATIS (Mikrozensus) and MiD 2023 | compiled from public sources |
| [Committed KBA/MiD fleet reference tables (kba/derived)](../registry/data/kba_fleet_derived.yml) | all three ways | derived in-repo from KBA / Destatis / MiD sources | can be recomputed from your own MiD data |
| [MiD 2023 B1 bicycle-ownership conditional by RegioStaR7 x haustyp (committed aggregate)](../registry/data/mid2023_bikes_by_rs7_haustyp.yml) | Production (MiD), PopulationSim with open data | derived in-repo from MiD 2023 B1 household microdata (BMDV / infas) | can be recomputed from your own MiD data |
| [MiD 2023 B1 car-ownership conditional by RegioStaR7 x haustyp (committed aggregate)](../registry/data/mid2023_cars_by_rs7_haustyp.yml) | Production (MiD), PopulationSim with open data | derived in-repo from MiD 2023 B1 household microdata (BMDV / infas) | can be recomputed from your own MiD data |
| [MiD 2023 reporting-day work-location and home-office donor-pool references (committed aggregates)](../registry/data/mid2023_workday_location.yml) | Production (MiD) | derived in-repo from MiD 2023 scientific-use microdata (SUF B1, infas/DLR/IVT/infas 360) | can be recomputed from your own MiD data |
| [MiD 2023 university-student aggregates (education-trip status by age, distance band x main mode, pupil and student share of the 20-29 year olds per Land, seed-side behaviour cells, sex x age group of the adult students; five committed tables)](../registry/data/mid2023_student_reference.yml) | Production (MiD), PopulationSim with open data | derived in-repo from MiD 2023 scientific-use microdata (SUF B1, infas/DLR/IVT/infas 360) | can be recomputed from your own MiD data |
| [Committed MiD 2023 aggregate reference tables](../registry/data/mid2023_reference_tables.yml) | all three ways | derived in-repo from MiD 2023 sources | can be recomputed from your own MiD data |
| [Blended per-Kreis target tables (target2026_*)](../registry/data/blended_kreis_targets.yml) | Production (MiD), PopulationSim with open data | derived in-repo from MiD x SrV x LSN; cars in three districts also from KBA registrations (kba_private_cars_per_household) | cannot be recomputed |
| [Committed SrV 2023 aggregate reference tables](../registry/data/srv2023_reference_tables.yml) | Production (MiD), PopulationSim with open data | derived in-repo from SrV 2023 BS+RGB | cannot be recomputed |
| [SrV 2023 activity-duration bands by segment and purpose (committed aggregate, HOLD-OUT reference of the departure-time model)](../registry/data/srv2023_activity_duration_reference.yml) | Production (MiD) | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 daily plan-structure reference per person segment (committed aggregate)](../registry/data/srv2023_plan_structure_reference.yml) | Production (MiD) | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 departure-time distribution, de-rounded and as reported (committed aggregate, departure-time model target and comparison reference)](../registry/data/srv2023_departure_time_reference.yml) | Production (MiD), PopulationSim with open data | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 distribution of morning departures from the own workplace, quarter-hour bins 05:00 to 07:30](../registry/data/srv2023_morning_departure_from_workplace.yml) | Production (MiD), PopulationSim with open data | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 mode shares by straight-line distance band and purpose group (committed aggregate)](../registry/data/srv2023_mode_by_distance_band.yml) | Production (MiD) | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 primary-activity distance-distribution targets per home Kreis (committed aggregates)](../registry/data/srv2023_primary_distance_targets.yml) | Production (MiD) | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 university-student aggregates (share, presence, education status, distance bands, behaviour cells, car, licence and season-ticket availability comparison, plus the Phase 1 parameter cells, young-adult status, post-MATSim values and education destinations, and the Phase 3 parameter cells by home area, education leg by student status and area rule; thirteen committed tables, the last one the education leg by role of ADR-0228)](../registry/data/srv2023_student_reference.yml) | Production (MiD), PopulationSim with open data | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 whole-day absence share by age band (committed aggregate, general day-absence draw reference)](../registry/data/srv2023_absence_by_age_band.yml) | Production (MiD) | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 whole-day absence share of adults by employment status (committed aggregate, employment cells of the day-absence draw)](../registry/data/srv2023_absence_by_employment.yml) | Production (MiD) | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 whole-household absence share by household size (committed aggregate, general day-absence draw reference)](../registry/data/srv2023_absence_household_by_size.yml) | Production (MiD) | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 work-participation shares per Kreis (home office / work trip / neither, committed aggregate)](../registry/data/srv2023_work_participation.yml) | Production (MiD), PopulationSim with open data | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 work-time class shares per home Kreis and for the region, among the persons of the district work control](../registry/data/srv2023_work_time_class_by_home_kreis.yml) | Production (MiD) | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [SrV 2023 work-time class shares per work-destination unit, with the morning-start and evening-arrival counts of the night balance](../registry/data/srv2023_work_time_class_by_destination.yml) | Production (MiD) | derived in-repo from SrV 2023 Braunschweig + RGB scientific-use microdata | cannot be recomputed |
| [Blended per-Kreis FINAL target for the four-group PT-ticket control (MiD P24.1 x SrV, 14+)](../registry/data/target2026_pt_ticket_group4_by_kreis.yml) | Production (MiD), PopulationSim with open data | derived in-repo from committed MiD P24.1 x SrV 2023 reference tables | cannot be recomputed |
| [Own-workplace participation target by employment status for residents aged 14+](../registry/data/target2026_own_work_by_status_by_kreis.yml) | Production (MiD), PopulationSim with open data | derived in-repo from committed employment-status, employed-work and SrV reference tables | cannot be recomputed |
| [Per-Kreis FINAL target for the work_time_class control (work share of the work control x SrV work-time class shares by home district, 14+)](../registry/data/target2026_work_time_class_by_kreis.yml) | Production (MiD), PopulationSim with open data | derived in-repo from committed tables (the work_by_employment target, two SrV 2023 work-time class aggregates, the Zensus 2022 ... | cannot be recomputed |
| [Student share by age (committed table of pinned bands)](../registry/data/student_share_by_age.yml) | Simple IPF with open data | derived in-repo from pinned shares (Destatis Bildungsbeteiligung / Mikrozensus 2023, per the seed script) |  |
| [Student origin-destination table T(home Kreis, university site) and its balance (four committed tables)](../registry/data/student_od_balance.yml) | Production (MiD), PopulationSim with open data | derived in-repo from the CHE origin table, the LSN site enrollment and the VG250 geometry |  |
| [SrV 2023 split of the escort legs to a school between primary and other schools (committed aggregate)](../registry/data/srv2023_escort_school_level_shares.yml) | Production (MiD) | derived in-repo from the SrV 2023 Braunschweig + RGB scientific-use file (TU Dresden), trip table | cannot be recomputed |
| [Pilot fit of the weight of shift places per work-time class (early, late, evening), with and without Wolfsburg and Salzgitter](../registry/data/shift_place_weights.yml) | Production (MiD) | derived in-repo from the SrV 2023 destination shares and the building potentials of release 2025c, the release production reads (since ... | cannot be recomputed |
| [Per-Kreis FINAL targets for the three education-by-age controls (0-5, 6-17, 18+), straight SrV conditional shares](../registry/data/target2026_education_by_age_by_kreis.yml) | Production (MiD), PopulationSim with open data | derived in-repo from the committed SrV 2023 education-by-age aggregate | cannot be recomputed |
| [Blended per-Kreis FINAL target for the work_by_employment control (employment_status margin x SrV conditional work-trip rate, 14+)](../registry/data/target2026_work_by_employment_by_kreis.yml) | Production (MiD), PopulationSim with open data | derived in-repo from the committed blended employment_status target x the committed SrV 2023 work-by-employment aggregate | cannot be recomputed |
| [Student level by home Kreis, sex and age group, with the share counted as employed](../registry/data/student_level_table.yml) | Production (MiD), PopulationSim with open data | derived in-repo from the student balance (student_od_balance), MiD 2023 age and sex cells, LSN-Online population aged 20 to 29 and Zensus ... |  |
| [Destination points of the student origin-destination table](../registry/data/student_destination_points.yml) | Production (MiD), PopulationSim with open data | derived in-repo from the student balance builder (student_od_balance), VG250 commune centroids and the curated institution list of ... |  |
| [Pinned workplace sites (evidenced headcounts) for the 2025 work-potential release](../registry/data/workplace_pinned_sites.yml) | Production (MiD) | hand-assembled in-repo from public employer, authority and press sources (one cited source per row) and from the building ids of the ... | compiled from public sources |
| [WZ 2008 division of the pinned workplace sites whose activity is plain from a public statement and whose division has a Mikrozensus shift-work row](../registry/data/shift_site_sectors.yml) | Production (MiD), PopulationSim with open data | hand-assembled in-repo from public operator, municipal and company pages (one cited source per row, column sector_source) | compiled from public sources |
| [Priors for the suppressed municipal cells of the SvB-at-workplace workbook](../registry/data/svb_workplace_suppressed_cell_priors.yml) | all three ways | hand-assembled in-repo from the BA Beschaeftigtenstatistik Gemeindeband (published counts) and one stated assumption | compiled from public sources |
| [Researched nursery establishments of three LSN units (Liebenburg, Hohenhameln, Schladen-Werla)](../registry/data/kita_site_supplements.yml) | Production (MiD), PopulationSim with open data | hand-researched from public municipal, operator and district web pages (one source row per page in kita_site_supplements_sources.csv) | compiled from public sources |
| [Place type of every building use class of the workplace potentials (production, logistics, care, other)](../registry/data/shift_place_types.yml) | Production (MiD) | in-repo table, hand-written for the shift days of issue TUBS-IVS/eqasim-bs#709 from the official shift-work statistics | compiled from public sources |
| [Regional MiD district parking and vehicle holders (A8 and A6)](../registry/data/mid2023_regional_district_cars.yml) | all three ways | infas / BMDV, regional evaluation 7555 | compiled from public sources |
| [Regional and national MiD engine power contrast (A7.2)](../registry/data/mid2023_regional_power.yml) | all three ways | infas / BMDV, regional evaluation 7555 | compiled from public sources |
| [Regional residential parking and charging access margins (MiD A8, A9, H10)](../registry/data/mid2023_regional_parking_charging.yml) | all three ways | infas / BMDV, regional evaluation 7555 | compiled from public sources |
| [Role mix of the non-students aged 18 to 29 per Kreis (apprentices and pupils), measured on a recorded run](../registry/data/education_role_mix.yml) | Production (MiD), PopulationSim with open data | measured in-repo from the sampled synthetic population of the new-rule arm of run mid-diary-compatibility-2026-12-07 (model output) |  |
| [Weekday factors of the apprentice own-workplace targets (#419 rule b, apprentice extension)](../registry/data/own_work_weekday_loss_factors_apprentices.yml) | Production (MiD), PopulationSim with open data | measured in-repo with scripts/measure_own_work_target_transitions.py (factors --apprentices) on the archived 100 % resident run ... | cannot be recomputed |
| [Weekday factors of the full-time and part-time own-workplace targets (#419 rule b)](../registry/data/own_work_weekday_loss_factors.yml) | Production (MiD), PopulationSim with open data | measured in-repo with scripts/measure_own_work_target_transitions.py (factors sub-command) on the archived 100 % resident run ... | cannot be recomputed |
| [Adult learning venues of the Braunschweig study area](../registry/data/adult_education_venues.yml) | Production (MiD), PopulationSim with open data | own review of public sources (venue operators' pages, OpenStreetMap, the 2025 building release); the full review table stays local and is ... | compiled from public sources |
