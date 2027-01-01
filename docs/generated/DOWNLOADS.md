<!-- THIS FILE IS GENERATED. DO NOT EDIT MANUALLY.
     Rebuild: python -m braunschweig.documentation build
     Sources: docs/registry/** + docs/decisions/ + docs/runs/ -->

# Downloads: what you need to run the model (generated)

Pick the way you want to run the model and see which inputs it reads.

| Way | Download | Apply | Request | Generate | Already in the repository |
|---|---|---|---|---|---|
| Production (MiD) (id `popsim_mid`) | 20 | 1 | 6 | 9 | 81 |
| PopulationSim with open data (id `popsim_open`) | 20 | 1 | 3 | 9 | 66 |
| Simple IPF with open data (id `simple_ipf_open`) | 20 | 1 | 0 | 7 | 25 |

The counts are for the full configuration of each way. The two open ways also need the tables that are built from the MiD package, so "open data" does not mean that no application is needed. With open data alone you can run the two small examples; they need no application and no request. The one of the simple IPF way is described in the [quick start](../../README.md#quick-start). The one of the PopulationSim way also needs the prepared census cells (section Generate) and the open 100 m population grid (section Download); its configuration is `configs/fixtures/config_smoke_popsim_open_mini.yml`.

This page holds no data. It says where each input comes from and how to get it.

## Download

You fetch these from the provider yourself.

### BBSR INKAR

#### BBSR INKAR average household income per Kreis

**These steps are not tested yet.** the portal could not be opened on 2026-12-24 (certificate error) Source as recorded: https://www.inkar.de

- **Needed for:** all three ways
- **Account:** None expected: INKAR of the BBSR is free to use. The portal could not be opened on 2026-12-24 (certificate error), so this was not checked.
- **Licence:** dl-de/by-2-0

Steps:

1. Open the INKAR online application of the BBSR (address in the source of this record). No address was opened for this guide. Page: <https://www.inkar.de>.
2. Select the indicator 'Haushaltseinkommen' ('Durchschnittliches Haushaltseinkommen in Euro je Einwohner'), the spatial level 'Kreise', all Kreise and all years offered. The recorded file is from the edition INKAR 2024 and holds the years 2000 to 2021 for 400 Kreise.
3. Export the selection as an Excel 97-2003 file (xls). It has the sheets 'Daten', 'Metadaten' and 'Quellangabe'; 'Daten' has the columns Kennziffer, Raumeinheit, Aggregat and one column per year. Save it as E_Haushaltseinkommen.xls. The pipeline takes the newest year unless braunschweig.inkar_year is set. Place: `eqasim-data/data/braunschweig/E_Haushaltseinkommen.xls`.

- **Version used:** INKAR household income table; file dated 2026-06-06. The edition is not stated in the file name or the record.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/braunschweig/E_Haushaltseinkommen.xls`, 196.5 KiB, SHA-256 `7c2892666bac21662e1eb62d6899178af6c24c7437066b9c2ee43c3a5b59a518`

[Record](../registry/data/inkar_household_income.yml)

### BKG

#### VG250-EW administrative boundaries with population (BKG)

- **Needed for:** all three ways
- **Licence:** dl-de/by-2-0

Steps:

1. Open the product page Verwaltungsgebiete 1:250 000 mit Einwohnerzahlen, Stand 31.12. (VG250-EW) of the Federal Agency for Cartography and Geodesy (BKG). Free of charge, licence dl-de/by-2-0, no account. The section Direktdownload lists one file per format; the one needed is Stand 31.12., UTM32s, format geopackage, Ebenen. Page: <https://gdz.bkg.bund.de/index.php/default/digitale-geodaten/verwaltungsgebiete/verwaltungsgebiete-1-250-000-mit-einwohnerzahlen-stand-31-12-vg250-ew-31-12.html>.
2. Download the GeoPackage archive of the edition 31 December 2024 (about 72 MB, the same size as the recorded file). Keep it zipped and under this name; the name does not contain the year. The link on the product page (folder aktuell) always gives the newest edition, at the time of writing 31 December 2025 (about 71 MB). A newer edition has other Gemeinde populations and may have other boundaries, so take the folder of the year 2024 for the recorded edition. The pipeline reads the inner path vg250-ew_12-31.utm32s.gpkg.ebenen/vg250-ew_ebenen_1231/DE_VG250.gpkg; it was not checked for the newer edition. File: <https://daten.gdz.bkg.bund.de/produkte/vg/vg250-ew_ebenen_1231/2024/vg250-ew_12-31.utm32s.gpkg.ebenen.zip>. Place: `eqasim-data/data/germany/vg250-ew_12-31.utm32s.gpkg.ebenen.zip`.

- **Version used:** BKG VG250-EW administrative boundaries with population, edition of 31 December 2024 (the file of the provider's folder 2024 is byte-identical); file dated 2026-06-06, the year is not part of the file name.
  - `eqasim-data/data/germany/vg250-ew_12-31.utm32s.gpkg.ebenen.zip`, 68.9 MiB, SHA-256 `51a31279653edc1488c98484ddbc346dcd9f77cf0b1d6a75cd2179da57ed962f`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/vg250_ew.yml)

### BMDV / DESTATIS via mobilithek.info

#### VerBindungen traffic cells + commuter OD (BMDV research project)

- **Needed for:** all three ways
- **Licence:** LICENSE_FREE_USE_OPEN_DATA

Steps:

1. Open the offer VerBindungen - vollstaendige Datensaetze (Stand: 2019) on the Mobilithek of the federal ministry (BMV, formerly BMDV). Licence free use open data, no account. Since 2026-11-12 the offer is one zip archive. Do not take the second offer VerBindungen - Update Datensaetze der Bundesagentur fuer Arbeit (Stand: 2026): it is another data version. Page: <https://mobilithek.info/offers/1056921728466194432>.
2. Download the zip archive of the offer (630 850 029 bytes, the name has an umlaut) into the folder and leave it packed. The prepare command also downloads it when it is missing. File: <https://mobilithek.info/mdp-api/files/aux/1056921728466194432/VerBindungen_Datens%C3%A4tze_2019.zip>. Place: `eqasim-data/data/verbindungen/VerBindungen_Datensätze_2019.zip`.
3. Run the prepare command. It checks the archive, unpacks the five tables and packs the loose files of the zone geometry into Shapefiles_VerBindungen_Zellen.zip. Compared on 2026-12-24: the tables and the files inside that zip are byte-identical to the recorded ones; the zip itself is packed differently (SHA-256 763a5c75...). The archive may be deleted afterwards.

Then run: `python scripts/download_verbindungen.py`

- **Version used:** VerBindungen project result, Gebietsstand 2019-12-31: zones, commuter OD table and margins; files dated 2026-07-16.
  - `eqasim-data/data/verbindungen/QZM-Berufspendler-VerBindungen-Verkehrszellen.csv`, 5.2 MiB, SHA-256 `272ff63c97877e06c318a71c249a59ff6846e80d20d295f6187ca065c59c6995`
  - `eqasim-data/data/verbindungen/QZM-Berufspendler-VerBindungen-Verkehrszellen-Einpendler-Ausland.csv`, 51.4 KiB, SHA-256 `7727a2f7223d880d417d95d8620ef8e791acaf763983b716d5ff1235c8bfe6db`
  - `eqasim-data/data/verbindungen/Shapefiles_VerBindungen_Zellen.zip`, 14.6 MiB, SHA-256 `b106a53e39987de27535e23b6fe009762b2b242555e7f8d473b20309991a56a5`
  - `eqasim-data/data/verbindungen/SvBaGeB_Relationen_WO_AO_Verkehrszellen.csv`, 107.2 MiB, SHA-256 `24c61007037bc77bdc93f08785c403929d7f4ea3147ec3f00e56d975f5784dd9`
  - `eqasim-data/data/verbindungen/SvBaGeB_Statisch_AO_Verkehrszellen.csv`, 340.0 KiB, SHA-256 `4e1a0b5e1de208315a5bc6ee61ceb7f5d45d7c12f03d7f95cc822da84ed74d07`
  - `eqasim-data/data/verbindungen/SvBaGeB_Statisch_WO_Verkehrszellen.csv`, 258.1 KiB, SHA-256 `90c531e8d237f529779a164bc53b0d400c0ddc01ffd0b6796f60350496c7a60f`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/verbindungen.yml)

### BMV / BBSR

#### RegioStaR regional-statistical typology reference file (BMV/BBSR)

- **Needed for:** all three ways
- **Account:** None.
- **Licence:** dl-de/by-2-0

Steps:

1. Download the RegioStaR reference workbook 2024 of the BMV (Mobilithek offer 689522949364838400). The address returns the file under the name '2024 RegioStaR-Referenzdateien_Mobilthek.xlsx' (12 358 872 bytes). Rename it as given in 'save as'. The pipeline reads the sheet ReferenzGebietsstand2023. File: <https://mobilithek.info/mdp-api/files/aux/689522949364838400/2024%20RegioStaR-Referenzdateien_Mobilthek.xlsx>. Place: `eqasim-data/data/regiostar/regiostar_referenzdateien_2024.xlsx`.
2. Or let the committed script do both: it downloads the file to eqasim-data/data/regiostar and checks the pinned SHA-256.

Then run: `python scripts/download_regiostar.py`

- **Version used:** RegioStaR reference workbook 2024, Gebietsstand 2023 (sheet ReferenzGebietsstand2023); file dated 2026-11-05.
  - `eqasim-data/data/regiostar/regiostar_referenzdateien_2024.xlsx`, 11.8 MiB, SHA-256 `a55b217b3b5b8723bf970e4d89b7df6ea80b9c75846fc626de97320326b4990d`
- **Steps checked on:** 2026-12-25

[Record](../registry/data/regiostar.yml)

### Bundesagentur fuer Arbeit

#### BA Pendleratlas commuter flows (Ein-/Auspendler, Kreis OD)

- **Needed for:** all three ways
- **Account:** None. The statistics site of the Bundesagentur fuer Arbeit is free and needs no account.
- **Licence:** BA terms

Steps:

1. Open the BA page 'Pendler'. Decline the optional cookies. Two tabs offer the commuter query: one for employees who do not live where they work, counted at the workplace (Einpendler), one for those who do not work where they live (Auspendler). Keep the switch on 'Kreispendler', not 'Gemeindependler'. You need one export per tab. Page: <https://statistik.arbeitsagentur.de/DE/Navigation/Statistiken/Interaktive-Statistiken/Pendler/Pendler-Nav.html>.
2. Einpendler tab: Jahr 2025, Land: open the list and click 'Alles auswaehlen' (16), Kreis: the same (400), Regionale Ebene 'Alles'. Check the three fields, then click 'Abfrage ausfuehren'.
3. Below the result click 'Download als CSV'. The file (6.5 MB) starts with the lines Land, Kreis, Regionale Ebene, Gebietsstand, Berichtsmonat, Datenstand, Hinweise and the line 'Thema: Einpendler Kreise'. The site names it statistik_pendler_<date and time>.csv. Keep that name and save it. Place: `eqasim-data/data/braunschweig`.
4. Click the tab Auspendler; the settings stay. Click 'Abfrage ausfuehren' and 'Download als CSV' again, topic line 'Auspendler Kreise'. Save it the same way. Both exports of 2026-12-25 equal the recorded files in every row; only the line Exportdatum at the end differs.
5. Tell the pipeline your two file names: set braunschweig.pendler_ein_path (Einpendler file) and braunschweig.pendler_aus_path (Auspendler file) to them, relative to eqasim-data/data. The defaults are the two recorded names statistik_pendler_2026042493412.csv (Einpendler) and statistik_pendler_2026042493430.csv (Auspendler). Both exports must cover all German Kreise.

- **Version used:** Pendleratlas exports with Gebietsstand 06/2025 and data of 01/2026 (record vintage), both files dated 2026-06-06.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/braunschweig/statistik_pendler_2026042493412.csv`, 6.2 MiB, SHA-256 `e755253f9599d9ae97363f22ecb72bb102f19273017d48ce67eb8e0e3ba6f176`
  - `eqasim-data/data/braunschweig/statistik_pendler_2026042493430.csv`, 6.1 MiB, SHA-256 `3baeda5663d2272e7d9b84e9e6afa0a6e8e2132eab0ba9244a6ab1840b931347`
- **Steps checked on:** 2026-12-25

[Record](../registry/data/ba_pendleratlas.yml)

### INSEE / SDES

#### ENTD 2008 French national household travel survey

- **Needed for:** PopulationSim with open data, Simple IPF with open data
- **Account:** None. The page of the French ministry states no licence and no registration for the files.
- **Licence:** INSEE/SDES open data

Steps:

1. Open the page of the survey. Section 'TABLES DES DONNEES' lists the CSV tables. You need five of them. Each address below returns exactly one file with the name shown (sizes match the recorded files byte for byte). Page: <https://www.statistiques.developpement-durable.gouv.fr/enquete-nationale-transports-et-deplacements-entd-2008>.
2. Q_individu.csv (page title: trajets domicile-travail, domicile-etude, accidents; 17 131 412 bytes). File: <https://www.statistiques.developpement-durable.gouv.fr/media/2565/download?inline>. Place: `eqasim-data/data/entd_2008/Q_individu.csv`.
3. Q_tcm_individu.csv (page title: donnees socio-demographiques des individus; 18 777 924 bytes). File: <https://www.statistiques.developpement-durable.gouv.fr/media/2555/download?inline>. Place: `eqasim-data/data/entd_2008/Q_tcm_individu.csv`.
4. Q_menage.csv (page title: logement, stationnement, vehicules a disposition des menages; 8 437 575 bytes). File: <https://www.statistiques.developpement-durable.gouv.fr/media/2556/download?inline>. Place: `eqasim-data/data/entd_2008/Q_menage.csv`.
5. Q_tcm_menage_0.csv (page title: donnees socio-demographiques des menages; 10 098 320 bytes). File: <https://www.statistiques.developpement-durable.gouv.fr/media/2339/download?inline>. Place: `eqasim-data/data/entd_2008/Q_tcm_menage_0.csv`.
6. K_deploc.csv (page title: mobilite, deplacements locaux; 64 258 806 bytes, the largest file). File: <https://www.statistiques.developpement-durable.gouv.fr/media/2568/download?inline>. Place: `eqasim-data/data/entd_2008/K_deploc.csv`.

- **Version used:** ENTD 2008 survey as published by the French transport ministry, the five tables the pipeline reads, files dated 2026-06-06. Only the open workflows read them.
  - `eqasim-data/data/entd_2008/Q_individu.csv`, 16.3 MiB, SHA-256 `de04b838f2029d59e96c3bd07c2576514ff68d20d155b3fcd5d1e707d73572d3`
  - `eqasim-data/data/entd_2008/Q_tcm_individu.csv`, 17.9 MiB, SHA-256 `e9e1e31e00a1af5e641b44720c63aaa90e8ecbcdd83d08c0da87216f10ca8bfa`
  - `eqasim-data/data/entd_2008/Q_menage.csv`, 8.0 MiB, SHA-256 `8b9890b48e54baa7ddc735ee11cdd6a4e23eae84f4670af69fba7af83bb6faae`
  - `eqasim-data/data/entd_2008/Q_tcm_menage_0.csv`, 9.6 MiB, SHA-256 `7b98db94dbf230e982a864fdf45aebf6ed1b546b3c80d90c9bb5a230256abfe5`
  - `eqasim-data/data/entd_2008/K_deploc.csv`, 61.3 MiB, SHA-256 `c59f4f85fbb0dabee707abb9adbcf76e12686fae9ad48306902f76039814920e`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/entd_2008.yml)

### Kraftfahrt-Bundesamt

#### KBA FE4 driving-licence stock (Bundesland)

- **Needed for:** Simple IPF with open data
- **Account:** None.
- **Licence:** KBA terms

Steps:

1. Download the KBA table FE 4 (Bestand an allgemeinen Fahrerlaubnissen) of the edition 2024. The address returns the spreadsheet; keep the name fe4_2024.xlsx, the pipeline default. The pipeline reads the sheets FE4.2, FE4.3 and FE4.4. The KBA page for the table now lists only the edition 2026 (fe4_2026.xlsx, 136 KB). The address of the edition 2024 returned exactly the recorded file on 2026-12-24. KBA sometimes answers a program with a web page instead of the file; then try again later or use a browser. If it stops, use a newer edition under the name fe4_2024.xlsx or set bavaria.licenses_path, and check that the sheet layout is unchanged. Page: <https://www.kba.de/DE/Statistik/Kraftfahrer/Fahrerlaubnisse/Fahrerlaubnisbestand/fahrerlaubnisbestand_node.html>. File: <https://www.kba.de/SharedDocs/Downloads/DE/Statistik/Kraftfahrer/FE4/fe4_2024.xlsx?__blob=publicationFile>. Place: `eqasim-data/data/germany/fe4_2024.xlsx`.

- **Version used:** KBA table FE4 on driving licences, edition 2024; file dated 2026-06-06.
  - `eqasim-data/data/germany/fe4_2024.xlsx`, 123.5 KiB, SHA-256 `9547ad02cdaac332da124d42c593798f95fcbf30969930ebe12b59f38b4ab568`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/kba_fe4_licences.yml)

### LGLN

#### ALKIS Hausumringe Niedersachsen (official building footprints)

- **Needed for:** all three ways
- **Licence:** CC BY 4.0

Steps:

1. Open the product page ALKIS Hausumringe of the Niedersachsen geodata portal (LGLN OpenGeoData.NI). The data are the official building outlines of the whole state, free of charge, licence CC BY 4.0. The provider updates them every quarter. Page: <https://ni-lgln-opengeodata.hub.arcgis.com/pages/alkis-hausumringe>.
2. Download the Shapefile archive of the whole state (link Shapefile in the section Download, file name gebaeude-ni.zip, about 0.7 GB; the text of the page names a larger size, but the file served is smaller). Keep it zipped and keep the name: the script reads gebaeude-ni.shp inside the archive. Create the folder first if it is missing. The provider replaces this file under the same address with every quarterly update, so a later download holds other buildings than the recorded one: the file of 2026-12-24 (691 430 741 bytes) gives 947 791 buildings in the eight districts, the recorded one 943 668. Note the download day in your run record. File: <https://hausumringe-nie.s3.eu-de.cloud-object-storage.appdomain.cloud/gebaeude-ni.zip>. Place: `eqasim-data/data/braunschweig/buildings/gebaeude-ni.zip`.
3. Run the prepare command. It keeps the buildings of the eight study districts (columns AGS, OI, GFK) and writes eqasim-data/data/braunschweig/preprocessed/alkis_buildings.parquet, the compact file that the pipeline reads; the archive itself is not read by the pipeline. For a smaller test area pass --prefix with fewer 5-digit district keys; the archive of the whole state is needed in any case. The run needs the project Python environment (geopandas, pyogrio), took about 10 minutes and used up to 9 GB of memory.

Then run: `python scripts/preprocess_alkis_landuse.py --skip-landuse`

- **Version used:** Hausumringe Niedersachsen (LGLN building outlines), archive dated 2026-06-06. The compact parquet that the pipeline reads was rebuilt from it on 2026-12-21, after the reference run started; the parquet of the run is no longer kept, so only the archive carries a hash.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/braunschweig/buildings/gebaeude-ni.zip`, 654.0 MiB, SHA-256 `14305b630f8cee0b06b64bf18c49cceb881e8fd6ebf4e4871c74751c946bd2e3`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/alkis_buildings.yml)

#### ALKIS land use of Niedersachsen (FS_LN_03)

- **Needed for:** all three ways
- **Licence:** CC BY 4.0

Steps:

1. Open the product page ALKIS Landnutzung of the Niedersachsen geodata portal (LGLN OpenGeoData.NI). The land-use data of the whole state are derived from ALKIS, free of charge, licence CC BY 4.0, updated once a year. The file FS_LN_03 of this record is offered on this page, not on the page of the Basis-DLM. Page: <https://ni-lgln-opengeodata.hub.arcgis.com/pages/alkis-landnutzung>.
2. Download the GeoPackage archive of the edition 2026-01-01 (link GeoPackage, Aktueller Datensatz at the time of writing). About 1.2 GB zipped (the page names a larger size). Plan for about 5 GB of free disk space, because the script unpacks a GeoPackage of about 3 GB next to the archive; when an unpacked older edition still lies there, about 3 GB more. Keep the name FS_LN_03_NI_260101.zip. The provider keeps the earlier editions 250101 and 240101 on the same page. A newer edition has another name, but the name FS_LN_03_NI_260101.zip is fixed in scripts/preprocess_alkis_landuse.py (function preprocess_landuse), so rename the new file or change the script. The script unpacks the archive again when it is newer than the unpacked GeoPackage or holds one of another size. File: <https://landnutzung.s3.eu-de.cloud-object-storage.appdomain.cloud/FS_LN_03_NI_260101.zip>. Place: `eqasim-data/data/braunschweig/landuse/FS_LN_03_NI_260101.zip`.
3. Get the file of the record vg250_ew first: the script clips the land use to the study districts with it.
4. Run the prepare command. It keeps the polygons that touch the eight study districts and writes eqasim-data/data/braunschweig/preprocessed/landuse.parquet, the compact file that the pipeline reads. For a smaller test area pass --prefix with fewer 5-digit district keys; the archive of the whole state is needed in any case. The run took about 10 minutes; on 2026-12-25 it gave the same 470 458 areas as the recorded file, value by value, with the columns in another order.

Then run: `python scripts/preprocess_alkis_landuse.py --skip-alkis`

- **Version used:** ALKIS land use of Niedersachsen, edition of 2026-01-01 (from the file name FS_LN_03_NI_260101). Archive and compact parquet are dated 2026-06-06 and are the files the reference run read.
  - `eqasim-data/data/braunschweig/landuse/FS_LN_03_NI_260101.zip`, 1.1 GiB, SHA-256 `d47408ac474c78bc97ba47b9ebfc5d8727052304475ba595f915ba3f9f3ef702`
  - `eqasim-data/data/braunschweig/preprocessed/landuse.parquet`, 127.5 MiB, SHA-256 `3fb29ed6888b35280a9db02e1452f09e889aa636689f062108e3d839540a3d12`
- **Steps checked on:** 2026-12-25

[Record](../registry/data/atkis_landuse.yml)

#### LGLN LoD2 3D building model (heights)

**These steps are not tested yet.** the address of the tile index works (2026-12-25, about 5 200 tiles in the study area), but the tiles were not downloaded Source as recorded: https://opengeodata.lgln.niedersachsen.de (LoD2 tiles)

- **Needed for:** all three ways
- **Licence:** CC BY 4.0

Steps:

1. Build the ALKIS parquet first (record alkis_buildings): the script takes the area to fetch from its extent, and the heights are joined to the buildings by its column OI.
2. Open the product page 3D-Gebaeudemodell (LoD2) of the Niedersachsen geodata portal (LGLN OpenGeoData.NI), free of charge, licence CC BY 4.0. The data come as one zip archive (3D-Shape) per 1 km square. Nothing is downloaded by hand: the script reads the tile index of the provider (the link GeoJSON in the section Massendownload, about 23 MB) and fetches the tiles that touch the area itself. Page: <https://ni-lgln-opengeodata.hub.arcgis.com/pages/3d-geb-udemodell-lod2>.
3. Run the prepare command. It needs an internet connection and downloads one archive for every 1 km square of the study area (many thousand; the script logs the number) into eqasim-data/data/braunschweig/lod2/tiles. The provider does not state the size of a tile. Existing tiles are skipped, so an interrupted run can be repeated. The script writes lod2_heights.meta.json next to the parquet with the number of tiles that could not be downloaded or read (n_failed; a damaged archive is deleted, so the next run fetches it again) and ends with an error as long as there are any; repeat the run until it is 0. While tiles fail, a parquet that is already there is kept. The pipeline reads only eqasim-data/data/braunschweig/preprocessed/lod2_heights.parquet, so the tile folder can be deleted afterwards. The provider corrects the building data from time to time, so a later run can give other heights than the recorded one.

Then run: `python scripts/preprocess_lod2_heights.py`

- **Version used:** LoD2 building heights from the LGLN tiles, as a compact parquet. The parquet was rebuilt on 2026-12-21, after the reference run started; the file of the reference run is no longer kept, so no hash is given.
  The provider replaces this file, so this version can no longer be downloaded.

[Record](../registry/data/lod2_heights.yml)

### LSN

#### LSN Kindertageseinrichtungen (staff and places, K2300112)

- **Needed for:** Production (MiD), PopulationSim with open data
- **Account:** None. LSN-Online is free. The start page says that logging in is not needed: press 'WEITER'.
- **Licence:** dl-de/by-2-0

Steps:

1. Open LSN-Online and press 'WEITER' (no log-in). In the tree, open the EVAS group '22544 - Statistik der Plaetze in Tageseinrichtungen und Kindertagespflege' and choose the table K2300112, 'Anzahl der Einrichtungen nach Gruppenstruktur; Plaetze; taetige Personen (Verwaltungseinheit)'. Page: <https://www1.nls.niedersachsen.de/statistik/>.
2. On the selection page click 'Einheits/Samtgemeinde' (this list also holds the Kreise), tick 'alle auswaehlen' and click 'OK'. Then choose the year 2025; every change of the region list sets the year back to the newest one. The extraction keeps the kreisfreie Staedte 101, 102, 103 and the Einheits- and Samtgemeinden of the Kreise 151, 153, 154, 157 and 158.
3. Click 'Tabelle erstellen', then 'gezippte Excel-Datei herunterladen'. The ZIP holds an XML file (Excel 2003 SpreadsheetML). Unpack it. The file is the input of the 'prepare' command; it is not read by the pipeline. Save it as K2300112_Kindertageseinrichtungen_Plaetze_2025.xml, any name works. Place: `eqasim-data/data/braunschweig/schools/source/K2300112_Kindertageseinrichtungen_Plaetze_2025.xml`.
4. Run the command in 'prepare'. It writes 42 units with 832 facilities and 56 084 places, byte-identical to the recorded file.

Then run: `python scripts/extract_nds_kitas.py --xml eqasim-data/data/braunschweig/schools/source/K2300112_Kindertageseinrichtungen_Plaetze_2025.xml --out eqasim-data/data/braunschweig/schools/nds_kitas_zgb.csv`

- **Version used:** Kindergarten table of Niedersachsen for the study region, year 2025 (Stichtag 2025-03-01); file dated 2026-06-06.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/braunschweig/schools/nds_kitas_zgb.csv`, 1.5 KiB, SHA-256 `45e589922fcfea9a601a8be3e6abce81ee00dda8e7e6cc0ca27f707e137acf02`
- **Steps checked on:** 2026-12-25

[Record](../registry/data/lsn_kitas.yml)

#### LSN Schulverzeichnis ABS + BBS (school registers)

**These steps are not tested yet.** both directories were downloaded and are read by the script (2026-12-25); the geocoding of the addresses was not run Source as recorded: https://www.statistik.niedersachsen.de (Schulverzeichnis_ABS_2025.xlsx, Verzeichnis_der_BBS_2024.xlsx)

- **Needed for:** Production (MiD), PopulationSim with open data
- **Account:** None. The Statistics Office of Niedersachsen (LSN) publishes both directories free of charge.
- **Licence:** dl-de/by-2-0

Steps:

1. Open the LSN page 'Verzeichnisse fuer Niedersachsen'. It lists the directory of the general schools and the directory of the vocational schools (BBS) as Excel files. Page: <https://www.statistik.niedersachsen.de/startseite/veroffentlichungen/sonstige_veroffentlichungen/verzeichnisse/verzeichnisse-fur-niedersachsen-87729.html>.
2. Download the directory of the general schools. The address returns Schulverzeichnis_ABS_2025.xlsx (540 577 bytes, Stichtag 28.08.2025). File: <https://www.statistik.niedersachsen.de/download/167132>. Place: `eqasim-data/data/braunschweig/schools/source/Schulverzeichnis_ABS_2025.xlsx`.
3. Download the directory of the vocational schools. The recorded extraction used Verzeichnis_der_BBS_2024.xlsx. The address returns the newest edition: on 2026-12-24 it was Verzeichnis_der_BBS_2025.xlsx (66 323 bytes), not the 2024 file. The 2024 edition was not found under an address. The script reads both editions; the 2025 file lists 214 schools, 34 of them in the eight districts. File: <https://www.statistik.niedersachsen.de/download/169155>. Place: `eqasim-data/data/braunschweig/schools/source/Verzeichnis_der_BBS_2025.xlsx`.
4. Run the command in 'prepare'. It needs internet: every address is geocoded with OpenStreetMap Nominatim, one request per second, cached on disk. It also needs eqasim-data/data/braunschweig/preprocessed/osm_pois.parquet, the file that the prepare command of the record osm_niedersachsen writes.

Then run: `python scripts/extract_nds_schools.py --abs eqasim-data/data/braunschweig/schools/source/Schulverzeichnis_ABS_2025.xlsx --bbs eqasim-data/data/braunschweig/schools/source/Verzeichnis_der_BBS_2025.xlsx --osm-pois eqasim-data/data/braunschweig/preprocessed/osm_pois.parquet --out-dir eqasim-data/data/braunschweig/schools`

- **Version used:** School directories of Niedersachsen, general schools 2025 and vocational schools 2024 (record vintage); file dated 2026-06-06.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/braunschweig/schools/nds_schools_zgb.csv`, 62.7 KiB, SHA-256 `3a68a7a2fc84d4cc827a15c745f42a0d19593751de30e9e200a428199a0dbe8d`

[Record](../registry/data/lsn_schools.yml)

### OpenStreetMap / Geofabrik

#### OpenStreetMap Niedersachsen extract (Geofabrik)

- **Needed for:** all three ways
- **Licence:** ODbL 1.0

Steps:

1. Open the Geofabrik page of Niedersachsen. OpenStreetMap data, licence ODbL 1.0, free of charge, no account. The page shows the date of the data. Page: <https://download.geofabrik.de/europe/germany/niedersachsen.html>.
2. Download niedersachsen-latest.osm.pbf (about 0.5 GB). The address redirects to a file with the day in its name; save it under the name niedersachsen-latest.osm.pbf. Geofabrik replaces this file every day and offers no fixed older version, so a download of another day holds other roads and places than the recorded file. Note the data date of your file in your run record. The older address europe/germany/niedersachsen-latest.osm.pbf redirects to this one. File: <https://download.geofabrik.de/europe/germany/niedersachsen/niedersachsen-latest.osm.pbf>. Place: `eqasim-data/data/osm/niedersachsen-latest.osm.pbf`.
3. Get the file of the record vg250_ew first (the script uses it to find the study area), then run the prepare command. It writes eqasim-data/data/braunschweig/preprocessed/osm_pois.parquet, the places of interest that the pipeline reads. Install the program osmconvert (https://wiki.openstreetmap.org/wiki/Osmconvert) and pass its path with --osmconvert: the script then cuts the file to the study area first and takes about 4 minutes. The cut file niedersachsen-latest.osm.zgb.osm.pbf stays in the folder osm and is used again by a later run; a configuration with osm_path set to osm reads it too (data/osm/cleaned.py reads every .osm.pbf and .osm.xml there), so delete it or move it away before such a run. Without osmconvert it reads the whole state, which took more than 36 GB of memory on 2026-12-24. The file of that day gives 22 921 places, the recorded one 22 011.

Then run: `python scripts/preprocess_osm_pois.py`

- **Version used:** Geofabrik extract of Niedersachsen (file niedersachsen-latest), dated 2026-06-06, and the POI parquet built from it on the same day.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/osm/niedersachsen-latest.osm.pbf`, 469.1 MiB, SHA-256 `fdfacc8a563444df15f865705e0afe64c1be1de81b6e94c934842eda12942675`
  - `eqasim-data/data/braunschweig/preprocessed/osm_pois.parquet`, 479.3 KiB, SHA-256 `9da740ab122f6ed625e0f904a0fda2587a7873791d8936aacb9aed409771f123`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/osm_niedersachsen.yml)

### OpenStreetMap / Geofabrik (clipped in-repo)

#### OSM Germany ring extract for the cordon network

**These steps are not tested yet.** the Germany file (4.9 GB) was not downloaded Source as recorded: clipped from the Germany extract

- **Needed for:** Production (MiD), PopulationSim with open data
- **Licence:** ODbL 1.0

Steps:

1. Open the Geofabrik page of Germany. OpenStreetMap data, licence ODbL 1.0, free of charge, no account. The ring cannot be cut from the extract of Niedersachsen, because that one ends at the state border. Page: <https://download.geofabrik.de/europe/germany.html>.
2. Download germany-latest.osm.pbf. This file is large, about 4.9 GB; plan for at least 6 GB of free disk space (this file plus the two copies of the ring of about 0.4 GB each). The address redirects to a mirror; save the file under the name germany-latest.osm.pbf in the folder osm_source, not in osm (see the last step). Geofabrik replaces it every day and offers no fixed older version, so another day gives another ring than the recorded one. Note the data date of your file in your run record. File: <https://download.geofabrik.de/europe/germany/germany-latest.osm.pbf>. Place: `eqasim-data/data/osm_source/germany-latest.osm.pbf`.
3. Get the file of the record vg250_ew first (it defines the ring), and install the program osmosis, which needs Java (free; releases at https://github.com/openstreetmap/osmosis/releases). The script calls it by the name osmosis; pass --osmosis-binary with a full path otherwise.
4. Run the prepare command. The distance of the ring must be the same as cordon_network_source_buffer_m of the configuration (45000 m in configs/base_bs.yml, also the default of the script); the pipeline refuses a ring that was cut with another distance. Besides the pbf, the script writes a file .poly and a file .clip_signature into the folder eqasim-data/data/osm/cordon, and that folder must hold no other pbf file.
5. Copy the written pbf file to eqasim-data/data/osm/germany-latest.zgb_ring.osm.pbf as well. The configuration names two places for the same ring: osm_path is the folder osm/cordon, osm_network_path is the file in the folder osm.
6. Mind what lies in the folder osm when a configuration sets osm_path to it (for example configs/fixtures/config_popsim_open_braunschweig.yml): data/osm/cleaned.py then reads every .osm.pbf and .osm.xml of that folder into the network, the copy of the ring and the cut file of scripts/preprocess_osm_pois.py (record osm_niedersachsen) included. For such a run keep there only the extracts the network is to be built from; the Germany file belongs in osm_source.

Then run: `python scripts/clip_osm_to_cordon_ring.py --germany-pbf eqasim-data/data/osm_source/germany-latest.osm.pbf --out eqasim-data/data/osm/cordon/germany-latest.zgb_ring.osm.pbf`

- **Version used:** OSM data of 2026-06-07T20:21:20Z (replication timestamp of the PBF header): Geofabrik Germany extract, clipped to the ring around the study area (the file header names osmconvert 0.8.10; the committed script uses osmosis). The file is dated 2026-06-22.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/osm/germany-latest.zgb_ring.osm.pbf`, 377.9 MiB, SHA-256 `8ab89fd03e2b486fb4469eab09821b92f649b22dbb2f584132557a43220f4fd9`

[Record](../registry/data/osm_cordon_ring.yml)

### Regionalstatistik / BA

#### GENESIS 13111-01-03-5 SvB at workplace (Gemeinde)

**These steps are not tested yet.** the portal did not answer on 2026-12-24 Source as recorded: https://www.regionalstatistik.de/genesis/online (code 13111)

- **Needed for:** all three ways
- **Account:** None expected: GENESIS-Online of the statistical offices is free. The portal did not answer on 2026-12-24, so this was not checked.
- **Licence:** dl-de/by-2-0

Steps:

1. Open the table 13111-01-03-5 in the Regionalstatistik GENESIS-Online (statistics 13111, see the source of this record). No address was opened for this guide: the portal did not answer from the machine that wrote it. Page: <https://www.regionalstatistik.de/genesis/online>.
2. Choose the Stichtag 30.06.2025 (the recorded file) and keep all Gemeinden, nationality (insgesamt, auslaendisch) and sex (insgesamt, maennlich, weiblich).
3. Download the table as Excel (xlsx), the classic table layout with the title in the first row, not the flat file. Save it as 13111-01-03-5.xlsx. The year is not part of the name. Place: `eqasim-data/data/braunschweig/13111-01-03-5.xlsx`.

- **Version used:** GENESIS table 13111-01-03-5 (employees at workplace by municipality, reference day 30 June); file dated 2026-06-06, the year is not part of the file name.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/braunschweig/13111-01-03-5.xlsx`, 658.1 KiB, SHA-256 `045932305a5d58492a5b777b2db16559849e6600ccfd93bcad45954853598076`

[Record](../registry/data/genesis_svb_workplace.yml)

#### GENESIS 13111-06-02-4 SvB at residence (Kreis x sex x age)

**These steps are not tested yet.** the portal did not answer on 2026-12-24 Source as recorded: https://www.regionalstatistik.de/genesis/online (code 13111)

- **Needed for:** all three ways
- **Account:** None expected: GENESIS-Online of the statistical offices is free. The portal did not answer on 2026-12-24, so this was not checked.
- **Licence:** dl-de/by-2-0

Steps:

1. Open the table 13111-06-02-4 in the Regionalstatistik GENESIS-Online (statistics 13111, see the source of this record). No address was opened for this guide: the portal did not answer from the machine that wrote it. Page: <https://www.regionalstatistik.de/genesis/online>.
2. Choose the Stichtag 30.06.2025 (the recorded file) and keep all Kreise and kreisfreie Staedte, all age groups (unter 20 to 65 und aelter), nationality (insgesamt, auslaendisch) and sex (insgesamt, maennlich, weiblich).
3. Download the table as Excel (xlsx), the classic table layout with the title in the first row, not the flat file. Save it as 13111-06-02-4.xlsx. The year is not part of the name. Place: `eqasim-data/data/braunschweig/13111-06-02-4.xlsx`.

- **Version used:** GENESIS table 13111-06-02-4 (employees at residence, reference day 30 June); file dated 2026-06-06, the year is not part of the file name.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/braunschweig/13111-06-02-4.xlsx`, 171.1 KiB, SHA-256 `8f92958c0446be84d60d00831d814c2aa1837b96b5b60c33d88246cd2dc501ea`

[Record](../registry/data/genesis_svb_residence.yml)

### Regionalverband Grossraum Braunschweig (RGB), ArcGIS Enterprise REST service Verkehr/Tarifzonen

#### Official VRB tariff zone polygons (Regionalverband Grossraum Braunschweig ArcGIS)

- **Needed for:** all three ways
- **Licence:** unknown

Steps:

1. Open the layer Tarifzonen of the web service of the Regionalverband Grossraum Braunschweig (ArcGIS REST). It is open to anonymous queries and holds the 46 polygons of the official VRB zones. The licence is not stated by the provider (see the field licensing of this record): keep the file local. Page: <https://webgis.regionalverband-braunschweig.de/server/rest/services/Verkehr/Tarifzonen/MapServer/0>.
2. Save the answer of this query as GeoJSON (about 3.4 MB; the query asks for all objects, all fields and the coordinate system EPSG:25832). In a browser use Save as, or use curl. The service is a live layer and the provider gives no version, so a later download can differ from the recorded file (on 2026-12-24 it was byte-identical); check that the layer still holds 46 features. File: <https://webgis.regionalverband-braunschweig.de/server/rest/services/Verkehr/Tarifzonen/MapServer/0/query?where=1%3D1&outFields=*&outSR=25832&f=geojson>. Place: `eqasim-data/data/vrb/vrb_tarifzonen_rgb_25832.geojson`.

- **Version used:** VRB tariff-zone polygons from the regional web service (portal item of 2023-11 and 2023-12), retrieved 2026-09-24.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/vrb/vrb_tarifzonen_rgb_25832.geojson`, 3.2 MiB, SHA-256 `75765a03fa9235b40e7df2f3ee29889257c3d9e8cbbb3036cbde452b9206aa4a`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/vrb_tariff_zone_polygons.yml)

### Statistische Aemter

#### Zensus 2022 1000A-2081 persons by size and type of the household

- **Needed for:** Simple IPF with open data
- **Account:** None. The Zensus 2022 database is free and needs no account.
- **Licence:** dl-de/by-2-0

Steps:

1. Open table 1000A-2081, 'Personen: Groesse des privaten Haushalts - Typ des privaten Haushalts (Familien)', census day 2022-05-15. It opens at Germany level. Page: <https://ergebnisse.zensus2022.de/datenbank/online/table/1000A-2081>.
2. Click 'Anpassen'. Under 'Kopfzeile' click 'Merkmal: Deutschland', then 'Anderes Merkmal auswaehlen', pick 'Gemeinden (Gebietsstand 15.05.2022)' and click 'Anwenden'. All 10 786 Gemeinden are then selected. Leave every other attribute as it is.
3. Click 'Download' in the bar above the table (in a narrow window it is in the menu with the three dots), keep 'Qualitaetskennzeichen einbeziehen' ticked (the pipeline reads the column value_q) and click 'CSV (Flat)'. The recorded file is a ZIP of 9.6 MB that holds one CSV (1000A-2081_de_flat.csv, 144 MB). Save the ZIP as 1000A-2081_de_flat.zip and do not unpack it: the pipeline reads the ZIP. The page itself may show only a part of the columns, the download holds all. Place: `eqasim-data/data/braunschweig/1000A-2081_de_flat.zip`.

- **Version used:** Zensus 2022 table 1000A-2081 (census day 2022-05-15); file dated 2026-06-06.
  - `eqasim-data/data/braunschweig/1000A-2081_de_flat.zip`, 9.2 MiB, SHA-256 `de8aa0a92eaaa972ffe58f6161b248e8c159f500b69958dfe00a811e00aafe9b`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/zensus2022_households_type.yml)

#### Zensus 2022 1000A-3082 persons by age, sex, household size

- **Needed for:** Simple IPF with open data
- **Account:** None. The Zensus 2022 database is free and needs no account.
- **Licence:** dl-de/by-2-0

Steps:

1. Open table 1000A-3082, 'Personen: Alter (11 Altersklassen) - Geschlecht - Groesse des privaten Haushalts', census day 2022-05-15. It opens at Germany level. Page: <https://ergebnisse.zensus2022.de/datenbank/online/table/1000A-3082>.
2. Click 'Anpassen'. Under 'Kopfzeile' click 'Merkmal: Deutschland', then 'Anderes Merkmal auswaehlen', pick 'Gemeinden (Gebietsstand 15.05.2022)' and click 'Anwenden'. All 10 786 Gemeinden are then selected. Leave every other attribute as it is.
3. Click 'Download' in the bar above the table (in a narrow window it is in the menu with the three dots), keep 'Qualitaetskennzeichen einbeziehen' ticked (the pipeline reads the column value_q) and click 'CSV (Flat)'. The recorded file is a ZIP of 61 MB that holds one CSV (1000A-3082_de_flat.csv, 877 MB). Save the ZIP as 1000A-3082_de_flat.zip and do not unpack it: the pipeline reads the ZIP. The site builds the file for about a minute; the page itself shows only 60 columns, the download holds all. Place: `eqasim-data/data/braunschweig/1000A-3082_de_flat.zip`.

- **Version used:** Zensus 2022 table 1000A-3082 (census day 2022-05-15); file dated 2026-06-06.
  - `eqasim-data/data/braunschweig/1000A-3082_de_flat.zip`, 58.6 MiB, SHA-256 `bd83417fe79389054046a9dddf073626ae3e9d30e77e2cf91832fe2a5298bcf9`
- **Steps checked on:** 2026-12-25

[Record](../registry/data/zensus2022_age_sex_size.yml)

#### Zensus 2022 5000H-2001 households by size (Gemeinde)

- **Needed for:** all three ways
- **Account:** None. The Zensus 2022 database is free and needs no account.
- **Licence:** dl-de/by-2-0

Steps:

1. Open table 5000H-2001, 'Haushalte: Groesse des privaten Haushalts - Typ des privaten Haushalts (nach Familien)', census day 2022-05-15. It opens at Germany level. Page: <https://ergebnisse.zensus2022.de/datenbank/online/table/5000H-2001>.
2. Click 'Anpassen'. Under 'Kopfzeile' click 'Merkmal: Deutschland', then 'Anderes Merkmal auswaehlen', pick 'Gemeinden (Gebietsstand 15.05.2022)' and click 'Anwenden'. All 10 786 Gemeinden are then selected. Leave every other attribute as it is.
3. Click 'Download' in the bar above the table (in a narrow window it is in the menu with the three dots), keep 'Qualitaetskennzeichen einbeziehen' ticked (the pipeline reads the column value_q) and click 'CSV (Flat)'. The flat file has 22 columns and about 139 MB. The site delivers it in a ZIP of about 9 MB: unpack it and save the CSV as 5000H-2001_de_flat.csv, because this table is read as CSV, not as ZIP. Place: `eqasim-data/data/braunschweig/5000H-2001_de_flat.csv`.

- **Version used:** Zensus 2022 table 5000H-2001 (census day 2022-05-15); file dated 2026-06-06.
  - `eqasim-data/data/braunschweig/5000H-2001_de_flat.csv`, 132.9 MiB, SHA-256 `385e06e1f583acec82f81b968b05debf7779c1726316eafa66e6f8504de0dc3f`
- **Steps checked on:** 2026-12-25

[Record](../registry/data/zensus2022_households_size.yml)

### Statistische Aemter / z22data mirror

#### Zensus 2022 open 100 m population grid (INSPIRE)

- **Needed for:** Simple IPF with open data
- **Account:** None.
- **Licence:** dl-de/by-2-0

Steps:

1. Download the 100 m population grid from the public z22data mirror on GitHub. The address returns exactly the file (a parquet file, about 9 MB). The mirror serves the newest file of its main branch. The mirror packed the file again: it now has 9 112 876 bytes (SHA-256 3a1ca5cb...), the recorded one 9 883 794. The content is the same: 3 088 037 cells and 82 570 995 persons, compared cell by cell on 2026-12-24. The script of the 'prepare' command accepts both files and stops at any other. File: <https://raw.githubusercontent.com/JsLth/z22data/main/z22_data_100m/population_0.parquet>. Place: `eqasim-data/data/zensus_grid/population_100m.parquet`.
2. Run the prepare command. The input check (entry B12) also wants eqasim-data/data/zensus_grid/grid_100m.parquet, which the download above does not save; the prepare command fetches it.

Then run: `python scripts/download_zensus_grid.py`

- **Version used:** Open Zensus 2022 100 m population grid (census day 2022-05-15); file dated 2026-06-06.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/zensus_grid/population_100m.parquet`, 9.4 MiB, SHA-256 `5b3a350ee85e454ae487a4e233acf5310964586fc175fdff6a98f616b6cc0a03`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/zensus2022_grid_open.yml)

### Statistische Aemter des Bundes und der Laender

#### Zensus 2022 employed persons by age class and sex per Kreis (Regionaltabelle Bildung und Erwerbstaetigkeit)

- **Needed for:** Production (MiD), PopulationSim with open data
- **Account:** None. The Destatis page is free and needs no account.
- **Licence:** dl-de/by-2-0

Steps:

1. Download the Excel workbook 'Regionaltabelle Bildung und Erwerbstaetigkeit' of the Zensus 2022. The address returns the file. It holds the sheets CSV-ET_Alter and 'ET Alter' that the extraction reads. Destatis may replace the workbook under the same address. The recorded table was made from a copy with SHA-256 aad34940d33fa984e900ee18f732b53e60c6b6cb20da4d1305073d016c6a0a12; the extraction checks the age classes and stops when they changed. Page: <https://www.destatis.de/DE/Themen/Gesellschaft-Umwelt/Bevoelkerung/Zensus2022/Publikationen/publikationen-akkordeon-regionaltabellen.html>. File: <https://www.destatis.de/static/DE/zensus/gitterdaten/Regionaltabelle_Bildung_Erwerbstaetigkeit.xlsx>. Place: `eqasim-data/data/braunschweig/popsim/Regionaltabelle_Bildung_Erwerbstaetigkeit.xlsx`.
2. Run the command in 'prepare'. It writes the 126-row table of the eight Kreise and Germany. With the workbook of 2026-12-24 the table is byte-identical to the recorded one.

Then run: `python scripts/extract_zensus2022_employed_by_age.py --regionaltabelle eqasim-data/data/braunschweig/popsim/Regionaltabelle_Bildung_Erwerbstaetigkeit.xlsx --out eqasim-data/data/braunschweig/popsim/zensus2022_employed_by_age_kreis.csv`

- **Version used:** Zensus 2022 employed persons by age and sex per district (census day 2022-05-15), extracted table dated 2026-10-15.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/braunschweig/popsim/zensus2022_employed_by_age_kreis.csv`, 4.6 KiB, SHA-256 `43d64e5d0f8bfb417385290dcb96ed94b1b1992dcd550afd82235b2c70ebb586`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/zensus2022_employed_by_age_kreis.yml)

### Statistisches Bundesamt (GENESIS)

#### DESTATIS 12411-0018 population by Kreis, sex, age

- **Needed for:** all three ways
- **Account:** None. GENESIS-Online of Destatis shows and exports this table without an account.
- **Licence:** dl-de/by-2-0

Steps:

1. Open table 12411-0018, 'Bevoelkerung: Kreise, Stichtag, Geschlecht, Altersgruppen'. The record named www-genesis.destatis.de; that host now forwards to genesis.destatis.de. Page: <https://genesis.destatis.de/datenbank/online/table/12411-0018>.
2. Click 'Anpassen' and choose exactly one Stichtag: 31.12.2024. The table opens at 31.12.2025 and also offers the years back to 1995. The pipeline refuses a file with more than one. Keep all Kreise, both sexes and the 17 age groups.
3. Open the menu with the three dots, choose 'Download', keep 'Qualitaetskennzeichen einbeziehen' ticked (the pipeline expects a flag column after every value) and click 'CSV', not 'CSV (Flat)'. The site delivers a ZIP: unpack it and save the CSV as 12411-0018_de.csv. Since the portal was renewed, the Stichtag is the first column of every row; the recorded file has it once above the rows. The pipeline reads both layouts, and all values of the recorded file are the same in the export of 2026-12-24 (which has one more row, 06415 Hanau, without values). Place: `eqasim-data/data/braunschweig/12411-0018_de.csv`.

- **Version used:** Destatis table 12411-0018, population on 2024-12-31 (record vintage); file dated 2026-06-06.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/braunschweig/12411-0018_de.csv`, 118.4 KiB, SHA-256 `d54f734a9c1ad04788de918254c62061482cdadd0301054edd8743617a0923f9`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/destatis_population_kreis.yml)

### TU Berlin VSP

#### VSP german-wide-freight v3 (plans + DE/EU routing network)

- **Needed for:** Production (MiD)
- **Licence:** VSP/MATSim open data (CC BY-NC-ND publication)

Steps:

1. Open the folder v3 of the german-wide-freight scenario in the public repository of the TU Berlin transport group (VSP). Free, no account. The scenario is described in Lu, Martins-Turner and Nagel (2022). The file updates.txt in the folder lists changes; the departure times were changed in place on 2026-05-21, so a later download can differ from the recorded files. Page: <https://svn.vsp.tu-berlin.de/repos/public-svn/matsim/scenarios/countries/de/german-wide-freight/v3/>.
2. Download the freight plans (about 72 MB). Keep the name. File: <https://svn.vsp.tu-berlin.de/repos/public-svn/matsim/scenarios/countries/de/german-wide-freight/v3/german_freight.100pct.plans.xml.gz>. Place: `eqasim-data/data/braunschweig/freight/german-wide-freight-v3/german_freight.100pct.plans.xml.gz`.
3. Download the Germany and Europe network (about 63 MB). Keep the name. Alternatively run python scripts/download_german_wide_freight.py: it fetches both files and updates.txt into the same folder and writes a checksum list sha256.txt there. File: <https://svn.vsp.tu-berlin.de/repos/public-svn/matsim/scenarios/countries/de/german-wide-freight/v3/germany-europe-network.xml.gz>. Place: `eqasim-data/data/braunschweig/freight/german-wide-freight-v3/germany-europe-network.xml.gz`.

- **Version used:** German-wide freight scenario v3 (Lu et al. 2022): plans and network, files dated 2026-06-22.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/braunschweig/freight/german-wide-freight-v3/german_freight.100pct.plans.xml.gz`, 69.1 MiB, SHA-256 `66677aaacc0916cf0d027c81aa1f049650dda24dcb796255edb1465cba02f3aa`
  - `eqasim-data/data/braunschweig/freight/german-wide-freight-v3/germany-europe-network.xml.gz`, 60.3 MiB, SHA-256 `3bf148f1b63543bfa688b8677d31edbb83f5e5bef1ead24e539a30988924173f`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/german_wide_freight_v3.yml)

### gtfs.de, from data of DELFI e.V.

#### GTFS feed of Germany (gtfs.de, built from the DELFI data)

- **Needed for:** all three ways
- **Licence:** DELFI / CC-BY terms

Steps:

1. Open the page of the feed Deutschland komplett (de_full) on gtfs.de. The feed is built from the DELFI national timetable data (NeTEx), licence Creative Commons 4.0, free of charge, no account. The page shows the date of the last update. Page: <https://gtfs.de/de/feeds/de_full/>.
2. Download the feed (link Download, file latest.zip, about 0.3 GB). The address always gives the newest feed; gtfs.de offers no dated older files there. Save it in the folder gtfs_cordon and note the day of the download; you can put it into the file name (the recorded file is de_full_2026-06-02.zip; the feed of 2026-12-19 has 300 536 238 bytes). The pipeline reads every zip in that folder (config key gtfs_path), so keep exactly one zip there. Use the file as it is; the recorded one is the whole feed of Germany too (688 005 stops). File: <https://download.gtfs.de/germany/free/latest.zip>. Place: `eqasim-data/data/gtfs_cordon/de_full.zip`.
3. Which day to take: the newest feed. A feed covers a limited period ahead (the DELFI portal states the end of the period on its page), so the date of the download decides which days of the timetable you get. The configuration does not set gtfs_date, so the model day is the day with the most services in the feed (pt2matsim dayWithMostServices). A newer feed therefore has another timetable and possibly another model day than the recorded run, and the public transport results differ. To fix the day, set gtfs_date to a day inside the feed in the form YYYYMMDD.
4. Alternative source of the same national data in the layout of DELFI: the DELFI data portal, dataset Deutschlandweite Sollfahrplandaten (GTFS), licence CC BY. Its download button needs a registration on the portal (the steps here create none). Dated weekly feeds, for example 20260601_fahrplaene_gesamtdeutschland_gtfs.zip (about 0.4 GB), are also listed without a log-in in the open archive of the portal. These files differ in name and size from the recorded one and were not run through the pipeline. Page: <https://www.opendata-oepnv.de/ht/de/organisation/delfi/startseite>.

- **Version used:** Feed of Germany by gtfs.de (feed_info.txt names gtfs.de and DELFI e.V.), downloaded 2026-06-02 according to the file name.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/gtfs_cordon/de_full_2026-06-02.zip`, 242.5 MiB, SHA-256 `dc6a1bcca1d1983584bc1d0b504064e89dcd19b78013f610e08cb109bb613a4d`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/gtfs_feed.yml)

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
- **Licence:** Derived from supplier release 08 (ALKIS, LGLN, CC BY 4.0, and OpenStreetMap, ODbL), subject to supplier redistribution terms.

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
- **Licence:** derived from CC BY 4.0 (ALKIS, LGLN) + ODbL (OpenStreetMap)

Steps:

1. The building potentials are built by the public pipeline; the files used here can be requested. Page: <https://github.com/TUBS-IVS/Activities-and-Potentials-Calculation-Pipeline>.
2. Open the issue form Data request. Name the file 08_redistribution.gpkg (record building_potentials_redistribution), the purpose, your institution and whether you will publish results. Do not post an e-mail address or personal data in the public issue. Page: <https://github.com/TUBS-IVS/eqasim-bs/issues/new?template=data-request.yml>.
3. Save the delivered file at this place; the pipeline reads it from there. Place: `eqasim-data/data/braunschweig/buildings/08_redistribution.gpkg`.

- **Version used:** Delivered layers written on 2026-10-20 (record vintage); the file on the server is dated 2026-11-11 and is the one the reference run read.
  - `eqasim-data/data/braunschweig/buildings/08_redistribution.gpkg`, 25.7 MiB, SHA-256 `84af5b19bb36646923c08d4fc98b92215cc189b920874c182e3cbcbfdbc0e67f`

[Record](../registry/data/building_potentials_redistribution.yml)

#### Greater Braunschweig 2025 private household grids and county targets

- **Needed for:** Production (MiD)
- **Licence:** several terms, one per source; read them in the record linked below

Steps:

1. Only for configs/overlays/bs_2025.yml; the census configurations do not read it. Request bs_2025_private_households, bundle 9b502313fc9a, from TUBS-IVS. State your institution, purpose and publication plans without posting personal contact details. Availability is subject to rights clearance. Page: <https://github.com/TUBS-IVS/eqasim-bs/issues/new?template=data-request.yml>.
2. Keep the two grids and the three files under kreis_controls together without re-encoding. Place: `eqasim-data/data/annual/bs-2025-9b502313fc9a`.

- **Version used:** Private households on 31 December 2025, CleanCensus 2022 bundle 9b502313fc9a
  - `eqasim-data/data/annual/bs-2025-9b502313fc9a/families_1km.parquet`, 126.8 KiB, SHA-256 `b33e623b0335158911cbc9955732ac2b30db33800129a4c101666fb45d89f7c2`
  - `eqasim-data/data/annual/bs-2025-9b502313fc9a/kreis_controls/kreis_berufl_abschluss.parquet`, 7.7 KiB, SHA-256 `e2263db7c47b23a480cf62dc7f9718aa291624c2472746d6dda98f4c071b6c2c`
  - `eqasim-data/data/annual/bs-2025-9b502313fc9a/kreis_controls/kreis_erwerbsstatus.parquet`, 13.3 KiB, SHA-256 `22cf42b59d6305a1f343053016853ddde452a983c4af00a83d5404d715a3bb1d`
  - `eqasim-data/data/annual/bs-2025-9b502313fc9a/kreis_controls/kreis_schulabschluss.parquet`, 12.9 KiB, SHA-256 `40d294cb821459e788bff185f550e8b52ac335896c8364213d5b641859ef52ed`
  - `eqasim-data/data/annual/bs-2025-9b502313fc9a/private_100m.parquet`, 162.4 MiB, SHA-256 `5637cd6233f1c5bfeb537fceea9f1d343860f58ff1f575918526e06808d93963`

[Record](../registry/data/bs_2025_private_households.yml)

## Generate

A script or a public pipeline builds these from other inputs.

#### ADAC model offering intervals and documented system ratings by type code

**These steps are not tested yet.** not run: the script asks the public pages of a third party one by one, and the run has no recorded result to compare with Source as recorded: https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/ Run python scripts/build_adac_catalogue.py with the committed source list scripts/adac_sources.txt and the ADAC links from B24 and B27. Supply --sources FILE to replace the list with one public ADAC vehicle or generation URL per line. A generation URL discovers representative variants through the visible model table. The tool writes extracted facts and individual source URLs, dates and response text SHA-256 digests. Use the same snapshot for all runs in a comparison. The adjacent local adac_pages.jsonl cache permits resuming without refetching completed records. Use --refresh to create a new sample. A change to a page or the generation listing can change the sample. Preserve previous snapshots separately for reproduction.

- **Needed for:** all three ways
- **Licence:** ADAC website terms and database rights

Steps:

1. Build hsn_tsn_lookup first. The script also reads the committed plug-in power tables in eqasim-data/data/braunschweig/kba/derived (they come with the checkout).
2. Run the command in 'prepare'. It reads public ADAC Autokatalog pages: the 58 addresses of the committed list scripts/adac_sources.txt, the ADAC links of the two plug-in tables, and the variants it finds on generation pages. It asks the site at most once per 1.5 seconds (a delay under 1 second is refused), checks robots.txt, and skips pages that reserve text and data mining. The record and the script give no run time. The result is eqasim-data/data/braunschweig/kba/derived/adac_catalogue.json with the facts, the page addresses, dates and SHA-256 digests of the page texts; the cache adac_pages.jsonl lets a run resume. Use --sources FILE for your own list (one ADAC address per line) and --refresh for a new snapshot. Keep every snapshot you compare against, because a page change can change the sample.
3. Terms of the site, as the record says: 'ADAC website terms and database rights'. 'Keep the cache and snapshot local to authorised research use. No website content or vehicle data export is bundled. See https://www.adac.de/impressum/ and https://www.adac.de/robots.txt. Check the applicable permissions before expanding collection or sharing data.'

Then run: `python scripts/build_adac_catalogue.py`

- **Version used:** Catalogue built from public ADAC pages on 2026-12-13 (record vintage). The file was rebuilt on 2026-12-14, after the reference run started; the file of the reference run is no longer kept, so no hash is given.

[Record](../registry/data/adac_catalogue.yml)

#### Household model and engine periods, electrified fuel codes and MiD engine classes

**These steps are not tested yet.** only the archived SV 4.2 list was downloaded (2026-12-24, SHA-256 cebc6729...); FZ 6 sits behind a captcha and MiD 2023 needs its contract Source as recorded: Build hsn_tsn_lookup first. Run python scripts/build_fleet_variant_power.py --mid-path PATH --fz6 XLSX --sv42 PDF. PATH is the MiD B1 Autos CSV or its directory. The JSON includes SHA-256 digests of the four local inputs, coverage counts, HSN, TSN, kW, stock, interval and evidence type, plus household-supported survey shares and SV 4.2 fuel codes by type and kW. Rows with segment "all" contain petrol and diesel power classes by age pooled across segments before applying the same household screens. Supported segment, drive and age rows include the weighted mean in kW of all valid responses in the cell, including thin power classes. Rebuild older B26 files for fleet_power_age_margins_enabled. See ADR-0242, ADR-0243 and ADR-0245 for assumptions. KBA FZ 6.1, worksheet FZ 6.1, columns B, D and F https://www.govdata.de/suche/daten/fz-6-2026-bestand-an-kraftfahrzeugen-und-kraftfahrzeuganhangern-nach-hersteller-und-typen-am-1- KBA SV 4.2, German passenger cars, archived copy https://www.trabantteam-freital.de/extra/schluesselnummern/pdfs/kba_sv42_20250815.pdf VW and Opel generation and engine profiles are linked from the builder. Fuel key definitions in KBA SV 1, pp. 82-83 https://impostosobreveiculos.info/ficheiros/2021/Especificacoes_Livrete_Alemao.pdf#page=82

- **Needed for:** all three ways
- **Built from:** [HSN/TSN type-key lookup with technical vehicle data (scrape)](#hsntsn-type-key-lookup-with-technical-vehicle-data-scrape), [MiD 2023 B1 microdata package (households, persons, trips, cars, ...)](#mid-2023-b1-microdata-package-households-persons-trips-cars-)
- **Licence:** Restricted MiD scientific-use agreement and individual source terms

Steps:

1. Needs the table hsn_tsn_lookup (built first) and the MiD 2023 B1 file MiD2023_Autos.csv (record mid2023_b1, scientific-use agreement; see built_from).
2. Download the KBA table FZ 6 of 1 January 2026 (Bestand an Kraftfahrzeugen nach Hersteller und Typen, workbook fz6_2026.xlsx, worksheet FZ 6.1). The GovData entry points to the KBA file. The KBA site answered a script with a bot check (captcha) on 2026-12-24; if your browser shows one, solve it yourself. Page: <https://www.govdata.de/suche/daten/fz-6-2026-bestand-an-kraftfahrzeugen-und-kraftfahrzeuganhangern-nach-hersteller-und-typen-am-1->. Place: `eqasim-data/data/braunschweig/kba/raw/kba_fz6_typen_bestand_20260101.xlsx`.
3. Download the archived copy of the KBA list SV 4.2 of 15 August 2025 (PDF, 4 223 607 bytes). The address returns the file. File: <https://www.trabantteam-freital.de/extra/schluesselnummern/pdfs/kba_sv42_20250815.pdf>. Place: `eqasim-data/data/braunschweig/kba/raw/kba_sv42_20250815.pdf`.
4. Run the command in 'prepare'. The Volkswagen and Opel engine periods are written into the script and are not downloaded. The JSON records the SHA-256 digests of the four inputs.

Then run: `python scripts/build_fleet_variant_power.py --mid-path eqasim-data/data/braunschweig/popsim/mid2023_raw --fz6 eqasim-data/data/braunschweig/kba/raw/kba_fz6_typen_bestand_20260101.xlsx --sv42 eqasim-data/data/braunschweig/kba/raw/kba_sv42_20250815.pdf`

- **Version used:** Model-age table from KBA FZ 6.1 (2026-01-01), SV 4.2 (2025-08-15) and MiD 2023 B1. The file was rebuilt on 2026-12-14, after the reference run started; the file of the reference run is no longer kept, so no hash is given.

[Record](../registry/data/fleet_model_age.yml)

#### KBA fuel and emission codes for household engine variants

**These steps are not tested yet.** KBA asks a program for a captcha, so the two PDFs were not downloaded; the pinned editions may no longer be served Source as recorded: Download the reviewed editions from the Kraftfahrt-Bundesamt. https://www.kba.de/SharedDocs/Downloads/DE/SV/sv221_m1_schad_pdf.pdf?__blob=publicationFile https://www.kba.de/SharedDocs/Downloads/DE/Statistik/SV/sv1_2025_03_pdf.pdf?__blob=publicationFile Run python scripts/build_fleet_emissions.py --sv221 SV221.pdf --sv1 SV1.pdf --output eqasim-data/data/braunschweig/kba/derived/fleet_emissions.json with pypdfium2. Keep the two original PDFs for reproduction, as kba_sv221_20260915.pdf and kba_sv1_202503.pdf in eqasim-data/data/braunschweig/kba/raw. Both SHA-256 digests, the source editions and reviewed registration limits are pinned in braunschweig/data/kba/vehicle_emissions.py. The URLs may change content. Review new editions before rebuilding. No network or PDF reader is needed at synthesis time.

- **Needed for:** all three ways
- **Licence:** KBA source terms for the two published registers

Steps:

1. Download the two KBA lists as PDF: SV 2.2.1 (Schadstoff-Typpruefwerte, class M1, edition of 15 September 2026) and SV 1 (edition of March 2025). The addresses are in the source of this record and in braunschweig/data/kba/vehicle_emissions.py. KBA sends a script to a bot check (captcha) on its site; if your browser shows one, solve it yourself. KBA replaces the file under the same address: search results show SV 2.2.1 editions of September 2025, June 2026, September 2026 and December 2026. The build script checks both PDFs against SHA-256 values pinned in that module and refuses another edition, so you need exactly the pinned ones (78de1cdd... for SV 2.2.1, 38927f1c... for SV 1). Keep the original PDFs.
2. Save the two files as eqasim-data/data/braunschweig/kba/raw/kba_sv221_20260915.pdf and eqasim-data/data/braunschweig/kba/raw/kba_sv1_202503.pdf, and run the command in 'prepare'. It needs the Python package pypdfium2. No network is needed for the run.

Then run: `python scripts/build_fleet_emissions.py --sv221 eqasim-data/data/braunschweig/kba/raw/kba_sv221_20260915.pdf --sv1 eqasim-data/data/braunschweig/kba/raw/kba_sv1_202503.pdf --output eqasim-data/data/braunschweig/kba/derived/fleet_emissions.json`

- **Version used:** Emission tables from the KBA documents SV 2.2.1 (2026-09-15) and SV 1 (2025-03). The file was rebuilt on 2026-12-14, after the reference run started; the file of the reference run is no longer kept, so no hash is given.
  The provider replaces this file, so this version can no longer be downloaded.

[Record](../registry/data/fleet_emissions.yml)

#### Year and displacement per type code of the KBA

- **Needed for:** all three ways
- **Licence:** KBA source terms of the published list

Steps:

1. Save the KBA list SV 4.2, edition of 15 August 2025. File: <https://www.trabantteam-freital.de/extra/schluesselnummern/pdfs/kba_sv42_20250815.pdf>. Place: `eqasim-data/data/braunschweig/kba/raw/kba_sv42_20250815.pdf`.

Then run: `python scripts/build_fleet_type_codes.py`

- **Version used:** Built from the KBA list SV 4.2, edition of 15 August 2025.
  - `eqasim-data/data/braunschweig/kba/derived/fleet_type_codes.json`, 912.6 KiB, SHA-256 `49ebd2e2445cd25afe15628e0ae084fd906ff793735b2026f944f0eda58f4506`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/fleet_type_codes.yml)

#### CleanCensus 2022: prepared Zensus 2022 grid, denoised (100 m + 1 km controls)

**These steps are not tested yet.** the build needs a large machine and the table 1000A-2027, which needs a log-in according to the cleancensus README Source as recorded: https://github.com/TUBS-IVS/cleancensus

- **Needed for:** Production (MiD), PopulationSim with open data
- **Account:** A user account of the census database of the statistical offices (ergebnisse.zensus2022.de). The cleancensus README says that the export of table 1000A-2027 needs a log-in; whether the account is free was not checked. Other municipality-level tables of the same database were exported without an account on 2026-12-25 (records zensus2022_age_sex_size and zensus2022_households_size), so try the export without an account first; whether table 1000A-2027 works that way was not tried. All other inputs of the build are anonymous. The steps here create no account.
- **Licence:** dl-de/by-2-0 (source data)

Steps:

1. The files are not offered for download: the releases of the repository are empty and the README offers only the build. A person builds them with the public repository cleancensus. The build needs a large machine (tens of GB of memory and of disk; see the section Run time and memory of the README). Clone the repository and check out the commit of the recorded build, git checkout 6372e5590d5f4b3d034e264125108b1b55e41b38. The main branch can move on and write other values. Page: <https://github.com/TUBS-IVS/cleancensus>.
2. Install uv (https://docs.astral.sh/uv/getting-started/installation/) and run uv sync in the repository (Python 3.13 or newer).
3. Run bash tools/download_raw_data.sh (anonymous, about 0.6 GB: census archives of Destatis, municipal boundaries, RegioStaR), then python tools/verify_raw_data.py. The first stage also downloads the 480 grid tables from the z22data repository by itself.
4. Export the table 1000A-2027 by hand: open it in the census database (log in only if the export is not offered without an account, see the field account), choose Anpassen, set the regional level to Gemeinden and download the CSV. The default export is by state and does not work. Save it in the cleancensus folder as data/raw/genesis/1000A-2027_bevoelkerung_alter_geschlecht_gemeinden.csv. Page: <https://ergebnisse.zensus2022.de/datenbank/online/table/1000A-2027>.
5. The build has two runs. First run uv run cleancensus --config config_v8.toml, which writes the reference with the version tag v8_midctrl_dn (add --dry-run to see the plan). Then run uv run cleancensus --config config_denoise.toml in the same folder, which writes the version tag v12_midctrl_dn. The files appear in data/outputs/ of the cleancensus folder as zensus2022_grid_100m_de_v12_midctrl_dn.parquet and zensus2022_grid_1km_de_v12_midctrl_dn.parquet. The recorded build read the v8 files of commit 7541e8e as its reference. These are the names of the recorded commit. On the main branch the profiles are called config_base_grids.toml and config_cleancensus_2022.toml, and the second run writes the names of the next step itself.
6. Copy the two files into the cells folder and rename them: the 100 m file to cleancensus_2022_100m.parquet and the 1 km file to cleancensus_2022_1km.parquet. The pipeline reads these names. Compare size and checksum with the recorded version. Place: `eqasim-data/data/braunschweig/popsim/cells`.

- **Version used:** CleanCensus 2022 (upstream version v12), 100 m and 1 km, built on 2026-12-31 (census day 2022-05-15). The census scale overlays use them since ADR-0308, the reference run read the earlier build of 2026-06-16.
  - `eqasim-data/data/braunschweig/popsim/cells/cleancensus_2022_100m.parquet`, 11.9 GiB, SHA-256 `00ee7b9cdf7fc4423ee058755be0c12bef6b3878ced6b8d045a31cc130129194`
  - `eqasim-data/data/braunschweig/popsim/cells/cleancensus_2022_1km.parquet`, 399.0 MiB, SHA-256 `7797abef6a2e4f8e6c0d3c0264240b340ed413955ac88d0c9db2a1ddc10aff05`

[Record](../registry/data/zensus2022_grid_cells.yml)

#### cleancensus Kreis control tables (employment, degrees)

- **Needed for:** Production (MiD), PopulationSim with open data
- **Licence:** dl-de/by-2-0 (source data)

Steps:

1. The tables are not offered for download: the releases of the repository cleancensus are empty. A person builds them with its district-table command (called Gemeinde controls in the README). It reads one census workbook and needs no raw grid data, so it is small compared with the cell files. Clone the repository and run uv sync in it (install uv from https://docs.astral.sh/uv/getting-started/installation/; Python 3.13 or newer). The district rows are copied from the published tables without change, so the version of the repository does not matter here; the same checkout as for the cell files is fine. Page: <https://github.com/TUBS-IVS/cleancensus>.
2. Download the regional table Bildung und Erwerbstaetigkeit of the census 2022 from https://www.destatis.de/static/DE/zensus/gitterdaten/Regionaltabelle_Bildung_Erwerbstaetigkeit.xlsx (Destatis, about 28 MB, licence dl-de/by-2-0, no account; the page at the right describes it). The script tools/download_raw_data.sh does not fetch it. Save it in the cleancensus folder as data/raw/regionaltabellen/Regionaltabelle_Bildung_Erwerbstaetigkeit.xlsx; keep the name. Page: <https://github.com/TUBS-IVS/cleancensus/blob/main/docs/GEMEINDE_CONTROLS.md>.
3. In the cleancensus folder, run uv run cleancensus --config config_denoise.toml --gemeinde-controls if it is on the commit of the cell files (6372e55), or uv run cleancensus --config config_cleancensus_2022.toml --gemeinde-controls on the main branch, where the profile has this name. The flag skips all grid stages; the config only gives the folders. It writes six files to data/outputs/gemeinde_controls/: three tables for the municipalities and the three kreis_* tables for the districts. Without --fill the district tables are exact. Run on 2026-12-25 with the main branch of that day: the three files are byte-identical to the recorded ones.
4. Copy the three files kreis_erwerbsstatus.parquet, kreis_schulabschluss.parquet and kreis_berufl_abschluss.parquet unchanged into the folder of this record. The municipality files are not needed. Place: `eqasim-data/data/braunschweig/popsim/kreis_controls`.

- **Version used:** CleanCensus district controls (census day 2022-05-15): the three parquet tables, dated 2026-06-22.
  - `eqasim-data/data/braunschweig/popsim/kreis_controls/kreis_berufl_abschluss.parquet`, 85.4 KiB, SHA-256 `775f68f7036354fd4b69d3c05fca1fb3469ce1d290af3ad98e14f5ae109a1357`
  - `eqasim-data/data/braunschweig/popsim/kreis_controls/kreis_erwerbsstatus.parquet`, 52.4 KiB, SHA-256 `434af57bd192994e6b497478f73b3df75a3ac617b6090c751bc26dc681703cbf`
  - `eqasim-data/data/braunschweig/popsim/kreis_controls/kreis_schulabschluss.parquet`, 73.5 KiB, SHA-256 `581d0d48e55a651ddfdba3469f6729cb9afa3dbae2edf72cb98fd132f0df5f61`
- **Steps checked on:** 2026-12-25

[Record](../registry/data/cleancensus_kreis_controls.yml)

#### VRB tariff zones (Verkehrsverbund Region Braunschweig)

- **Needed for:** PopulationSim with open data, Simple IPF with open data
- **Built from:** [GTFS feed of Germany (gtfs.de, built from the DELFI data)](#gtfs-feed-of-germany-gtfsde-built-from-the-delfi-data), [Official VRB tariff zone polygons (Regionalverband Grossraum Braunschweig ArcGIS)](#official-vrb-tariff-zone-polygons-regionalverband-grossraum-braunschweig-arcgis)
- **Licence:** VRB terms

Steps:

1. Get the GTFS feed (record gtfs_feed) and the official zone polygons (record vrb_tariff_zone_polygons) first: the stops of the feed are matched to the zones.
2. Save the page with the tariff zones of the VRB as a raw HTML file, for example with curl -L -o eqasim-data/data/vrb/tarifzonen.html followed by the address (about 0.24 MB). Only the second way of the script reads it (see the last step), from the place list in the drop-down menu of this page. The page changes from time to time, so a later copy can give other zones for a place: with the page and the feed of 2026-12-24, 4 of the 19 646 stops that both lists hold have another zone (one place). Create the folder first if it is missing. Page: <https://www.vrb-online.de/de/tickets/tarifzonen-preisstufen>. File: <https://www.vrb-online.de/de/tickets/tarifzonen-preisstufen>. Place: `eqasim-data/data/vrb/tarifzonen.html`.
3. Run the prepare command; it writes eqasim-data/data/vrb/stations.json. It names the feed eqasim-data/data/gtfs_cordon/de_full.zip, the name under which the record gtfs_feed saves it; adapt the name if your feed has another one. The command assigns the zones by a spatial join with the official polygons, the way the limitations of this record ask for, and so avoids five wrong place entries of the web page. The recorded station list was built the other way, from the place names of the saved page, so the file you get differs from the recorded one. To build it that way, replace --waben and --waben-zone-column with their values by --vrb-html eqasim-data/data/vrb/tarifzonen.html.

Then run: `python scripts/build_vrb_stations_json.py --waben eqasim-data/data/vrb/vrb_tarifzonen_rgb_25832.geojson --waben-zone-column Tarifzone --gtfs eqasim-data/data/gtfs_cordon/de_full.zip --out eqasim-data/data/vrb/stations.json`

- **Version used:** VRB tariff-zone page and the station list built from it, both dated 2026-06-06.
  The provider replaces this file, so this version can no longer be downloaded.
  - `eqasim-data/data/vrb/tarifzonen.html`, 235.1 KiB, SHA-256 `700c8b7c4cb4e8d97328a4ec65b82417998e3ce7ab9060fc7bbaccc844242827`
  - `eqasim-data/data/vrb/stations.json`, 6.3 MiB, SHA-256 `6689afea1fa59a20be210af6b988f7388d7af1aa0e1b54dc8ddfa231ca93673d`
- **Steps checked on:** 2026-12-24

[Record](../registry/data/vrb_tariff_zones.yml)

#### MiD home-office-day donor pool (run-time attributes + trip chains)

**These steps are not tested yet.** there is nothing to carry out, the pipeline builds the pool during every run Source as recorded: Built at every pipeline run by braunschweig.synthesis.commute_day.home_office_donors_stage (braunschweig/synthesis/commute_day/donor_pool.py) from the SAME raw MiD 2023 delivery the popsim_mid donor path reads (MiD2023_Personen.csv, MiD2023_Wege.csv, MiD2023_Haushalte.csv under braunschweig.population.popsim.mid_dir; see the mid2023_b1 data record). Universe: MiD persons with arbwo == weekday, P_STARB1 == worked, starb2 == at_home (a full home-office reporting day). Trips are built with braunschweig.popsim.trips.build_validated_trip_table using the IDENTICAL keyword arguments (resample=True, escort_purpose, escort_passive_education, explicit_round_trip_purposes, random_seed) that braunschweig.popsim.trips_stage.run passes for the synthetic population, minus the per-person departure-time jitter (applied once, later, by plan_replacement, keyed by the RECEIVING person, never by the donor).

- **Needed for:** Production (MiD)
- **Built from:** [MiD 2023 B1 microdata package (households, persons, trips, cars, ...)](#mid-2023-b1-microdata-package-households-persons-trips-cars-)
- **Licence:** derived from restricted scientific-use microdata (MiD 2023 B1)

Steps:

1. Nothing to download and nothing to run by hand. The pipeline builds this donor pool in memory during every run, from the MiD 2023 files of the record mid2023_b1 (apply for them there). The pool is not written to a file.

- **Version used:** Donor pool built at every pipeline run from the MiD 2023 B1 files (record mid2023_b1). No file is stored, so no hash is given.

[Record](../registry/data/mid2023_home_office_day_donors.yml)

#### MiD 2023 B1 reported engine-power distributions for household cars

**These steps are not tested yet.** needs the MiD 2023 files, which only a contract holder has Source as recorded: Run python scripts/build_mid_power.py [--mid-path PATH] [--data-path PATH]. PATH of --mid-path is MiD2023_Autos.csv or its folder (record mid2023_b1). The builder uses A_KW, A_PS, A_GEW, seg_kba and A_ANTRIEB with H_ID and A_ID for screening, household support and the household holdout. The CSV and adjacent mid2023_power.audit.json record the release and source SHA-256. The audit also records exclusions, coverage and household-clustered holdout comparisons.

- **Needed for:** all three ways
- **Built from:** [MiD 2023 B1 microdata package (households, persons, trips, cars, ...)](#mid-2023-b1-microdata-package-households-persons-trips-cars-)
- **Licence:** Aggregate of restricted scientific-use data (MiD usage agreement)

Steps:

1. Needs the MiD 2023 B1 file MiD2023_Autos.csv (record mid2023_b1, scientific-use agreement; see built_from). Nothing else is downloaded.
2. Run the command in 'prepare'. It writes mid2023_power.csv and mid2023_power.audit.json (release, source SHA-256, exclusions, coverage, household-clustered holdout) to eqasim-data/data/braunschweig/kba/derived.

Then run: `python scripts/build_mid_power.py --mid-path eqasim-data/data/braunschweig/popsim/mid2023_raw`

- **Version used:** Power table built from the MiD 2023 B1 car file (codebook v1.1). The file is not committed and was rebuilt on 2026-12-19, after the reference run started; the file of the reference run is no longer kept, so no hash is given.

[Record](../registry/data/mid2023_power.yml)

#### HSN/TSN type-key lookup with technical vehicle data (scrape)

**These steps are not tested yet.** not run: the script asks the public pages of a third party, whose terms are unclear Source as recorded: https://www.hsn-tsn.de

- **Needed for:** all three ways
- **Licence:** website terms (unclear)

Steps:

1. Run the command in 'prepare'. It reads the public HSN/TSN directory hsn-tsn.de (plain HTTP, the site has no valid HTTPS certificate): one page per make, about 37 requests with a pause of 1.5 seconds, so the run takes about a minute of waiting plus transfer. The script caches every page; a repeat run does not ask the site again unless you add --refresh. The result is eqasim-data/data/braunschweig/kba/hsn_tsn_lookup.csv (brand, hsn, tsn, model, power_ps, power_kw, displacement_ccm, fuel).
2. Terms of the site: the record says 'website terms (unclear)' and 'Redistribution is forbidden'. Keep the file and the cache local. Do not run the script more often than needed.

Then run: `python scripts/scrape_hsn_tsn.py --delay 1.5`

- **Version used:** HSN/TSN lookup scraped from the public lookup site; file dated 2026-06-23.
  - `eqasim-data/data/braunschweig/kba/hsn_tsn_lookup.csv`, 1.9 MiB, SHA-256 `dcf59da5a7e5965ae8e7f94a2500048388f20356ae62b5e8b10739f3def6f5a1`

[Record](../registry/data/hsn_tsn_lookup.yml)

## Already in the repository, provided by TUBS-IVS

These files are committed. Nothing has to be downloaded.

| Input | Needed for | Rests on | Recompute |
|---|---|---|---|
| [Additional documented BEV maximum and hybrid system power examples](../registry/data/plug_in_power_supplement.yml) | all three ways | ADAC Autokatalog and manufacturer specifications | compiled from public sources |
| [Documented BEV maximum and PHEV system power examples](../registry/data/plug_in_power_examples.yml) | all three ways | ADAC Autokatalog and manufacturer specifications | compiled from public sources |
| [Company cars by the length of the way to work from MiD 2023](../registry/data/mid2023_company_car_commute_terms.yml) | Production (MiD), PopulationSim with open data | BMDV / infas and TU Dresden / Stadt Braunschweig / RGB, derived in-repo | cannot be recomputed |
| [MiD 2023 B1 household car age contrasts by area and holder](../registry/data/mid2023_age_by_area_holder.yml) | all three ways | BMDV / infas, derived from mid2023_b1 | can be recomputed from your own MiD data |
| [MiD household access to residential charging](../registry/data/mid2023_home_charging.yml) | all three ways | BMDV / infas, derived from mid2023_b1 | cannot be recomputed |
| [MiD usual parking at home per household vehicle](../registry/data/mid2023_residential_parking.yml) | all three ways | BMDV / infas, derived from mid2023_b1 | cannot be recomputed |
| [Kinds of cars by day distance, house and size of the household from MiD 2023](../registry/data/mid2023_car_household_factors.yml) | Production (MiD), PopulationSim with open data | BMDV / infas, derived in-repo | cannot be recomputed |
| [MiD household car holder probabilities](../registry/data/mid2023_holder.yml) | all three ways | BMDV / infas, derived in-repo | cannot be recomputed |
| [Sizes of private and company cars from MiD 2023](../registry/data/mid2023_segment_by_holder.yml) | Production (MiD), PopulationSim with open data | BMDV / infas, derived in-repo | can be recomputed from your own MiD data |
| [Planning places and group equivalents for under-six childcare](../registry/data/kita_group_sizes.yml) | Production (MiD), PopulationSim with open data | City of Braunschweig | compiled from public sources |
| [Childcare establishment identities, limits and group equivalents](../registry/data/kita_capacity_evidence.yml) | Production (MiD), PopulationSim with open data | City of Braunschweig, local municipalities and providers, OpenStreetMap contributors | compiled from public sources |
| [External employee reporting-day reference by residence Land and commute length](../registry/data/mid2023_external_worker_days.yml) | Production (MiD), PopulationSim with open data | Derived from MiD 2023 SUF B1 | can be recomputed from your own MiD data |
| [KBA wohnmobile stock by holder age (hand-transcribed, Stichtag 2025-04-01)](../registry/data/kba_wohnmobile_holder_age.yml) | all three ways | Kraftfahrt-Bundesamt (infographic "Eine Million Wohnmobile" + PM 23/2025) | compiled from public sources |
| [Registered vehicle types that the scraped type catalogue lacks or cannot place, with their KBA model series](../registry/data/kba_vehicle_types.yml) | all three ways | Kraftfahrt-Bundesamt, Flensburg (type codes, trade names and cars); own assignment to the model series | compiled from public sources |
| [Own shares of shift work and night work of three Salzgitter steel sites, from documented counts of persons in shift systems](../registry/data/shift_site_shift_shares.yml) | Production (MiD), PopulationSim with open data | NLWKN (Niedersaechsischer Landesbetrieb fuer Wasserwirtschaft, Kuesten- und Naturschutz), application document of Salzgitter Flachstahl ... | compiled from public sources |
| [Niedersachsentarif and Deutschlandtarif second-class single fares by tariff distance (valid from 2025-12-14)](../registry/data/external_regional_rail_single_fares_2026.yml) | all three ways | Niedersachsentarif GmbH; Deutschlandtarifverbund GmbH | compiled from public sources |
| [Coverage register of the ZGB parking cost zones (status of every municipality, excluded areas)](../registry/data/parking_coverage_register_2026.yml) | Production (MiD), PopulationSim with open data | Own compilation (issue #249); municipality universe from the pipeline's data.spatial.municipalities (VG250, BKG), names from the BA ... | compiled from public sources |
| [Prices, consumption and upkeep of a car in 2025, the inputs of the cost of a car kilometre](../registry/data/driving_costs_2025.yml) | Production (MiD), PopulationSim with open data | Own compilation (issue #930) of published figures: BMWE price list (Pkw-EnVKV), BDEW, Cirrantic (reported by ecomento), Destatis, German ... | compiled from public sources |
| [Off-street parking lots of the model region with estimated spaces, one point per lot (OSM, September 2026)](../registry/data/parking_lots_osm_2026.yml) | all three ways | Own derivation (issue #465, ADR-0169) from OpenStreetMap data: the pinned Geofabrik extract niedersachsen-260929.osm.pbf (SHA-256 ... | compiled from public sources |
| [Parking tariffs of the ZGB parking cost zones, one sourced row per zone (September 2026)](../registry/data/parking_tariffs_2026.yml) | Production (MiD), PopulationSim with open data | Own transcription (issue #249) of public tariff publications: Stadt Braunschweig (ParkGO 2022 as amended 2025-11-04, BgA Entgeltordnung ... | compiled from public sources |
| [Vehicle types and displacements looked up by hand](../registry/data/type_catalogue_supplement.yml) | all three ways | Public vehicle pages (mostly ADAC and the type classes of the insurers), checked against KBA SV 2.2.1 | compiled from public sources |
| [Zensus 2022 2000S-2001 employed persons by age group](../registry/data/zensus2022_employment_age.yml) | Production (MiD), PopulationSim with open data | Statistische Aemter | compiled from public sources |
| [Zensus 2022 persons with a university entrance qualification and with a completed school degree, per Kreis and ten-year age band 20 to 69 (table 2000S-2038)](../registry/data/zensus2022_school_degree_by_kreis_age.yml) | Production (MiD), PopulationSim with open data | Statistische Aemter des Bundes und der Laender | compiled from public sources |
| [Shift work and night work among dependent employees by WZ 2008 division, Germany, Mikrozensus 2023 (first results, selected divisions)](../registry/data/mikrozensus_shift_work_by_division.yml) | Production (MiD), PopulationSim with open data | Statistisches Bundesamt (Mikrozensus 2023), as printed in the annex of Deutscher Bundestag Drucksache 20/14004 (2 December 2024), Antwort ... | compiled from public sources |
| [SrV parking pairs and predominant charging location](../registry/data/srv2023_residential_parking.yml) | all three ways | TU Dresden / Stadt Braunschweig / RGB, derived from srv2023_raw | cannot be recomputed |
| [Rule for company cars from SrV 2023](../registry/data/srv2023_company_car_rule.yml) | Production (MiD), PopulationSim with open data | TU Dresden / Stadt Braunschweig / RGB, derived in-repo | cannot be recomputed |
| [SrV company car contrasts and registration exposure](../registry/data/srv2023_holder.yml) | all three ways | TU Dresden / Stadt Braunschweig / RGB, derived in-repo | cannot be recomputed |
| [SrV 2023 parking place and payment of car commuters by workplace class (committed aggregate)](../registry/data/srv2023_commute_parking_by_workplace_class.yml) | Production (MiD), PopulationSim with open data | TU Dresden, SrV 2023 Braunschweig + RGB scientific-use file SciUse_v4 (the two P2 add-on person modules, the person file and the trip ... | cannot be recomputed |
| [VRB price-stage matrix (48 x 48, printed Stand 01.01.2022)](../registry/data/vrb_price_stage_matrix_2022.yml) | all three ways | Verkehrsverbund Region Braunschweig GmbH | compiled from public sources |
| [VRB ticket prices per price class, snapshot 2026-06-20](../registry/data/vrb_dated_price_inputs_2026.yml) | all three ways | Verkehrsverbund Region Braunschweig GmbH (Tarifflyer 2026, Preistafel 2026) | compiled from public sources |
| [Weights of the home Gemeinden of external employees per workplace Gemeinde and home Kreis](../registry/data/incommuter_origin_weights.yml) | Production (MiD), PopulationSim with open data | derived by scripts/build_incommuter_origin_weights.py from the Statistische Aemter der Laender, the Bundesagentur fuer Arbeit and the BKG | compiled from public sources |
| [Bosserhof building-class mappings (purpose / location category)](../registry/data/bosserhof_mappings.yml) | Production (MiD) | derived in-repo | compiled from public sources |
| [Commuter mode and distance reference tables (MiD 2023 and Mikrozensus 2024)](../registry/data/mikrozensus_pendler_modes.yml) | Production (MiD), PopulationSim with open data | derived in-repo from DESTATIS (Mikrozensus) and MiD 2023 | compiled from public sources |
| [Committed KBA/MiD fleet reference tables (kba/derived)](../registry/data/kba_fleet_derived.yml) | all three ways | derived in-repo from KBA / Destatis / MiD sources | can be recomputed from your own MiD data |
| [Household cars per district by drive type and Euro class (kba/derived)](../registry/data/kba_household_fleet_margins.yml) | all three ways | derived in-repo from KBA FZ 27 and Regionalstatistik 46251, SrV 2023 and MiD 2023 company shares | compiled from public sources |
| [Gas and hydrogen cars per KBA model series](../registry/data/kba_model_gas_hydrogen.yml) | all three ways | derived in-repo from KBA FZ 6.1, FZ 27.10, FZ 27.11 and the KBA table of model series | compiled from public sources |
| [Ages of the registered cars per segment and drive type](../registry/data/kba_segment_age.yml) | all three ways | derived in-repo from KBA FZ 6.1, SV 4.2 and the KBA table of model series | compiled from public sources |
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
| [Student share by age (committed table of pinned bands)](../registry/data/student_share_by_age.yml) | Simple IPF with open data | derived in-repo from pinned shares (Destatis Bildungsbeteiligung / Mikrozensus 2023, per the seed script) | compiled from public sources |
| [Student origin-destination table T(home Kreis, university site) and its balance (four committed tables)](../registry/data/student_od_balance.yml) | Production (MiD), PopulationSim with open data | derived in-repo from the CHE origin table, the LSN site enrollment and the VG250 geometry | compiled from public sources |
| [SrV 2023 split of the escort legs to a school between primary and other schools (committed aggregate)](../registry/data/srv2023_escort_school_level_shares.yml) | Production (MiD) | derived in-repo from the SrV 2023 Braunschweig + RGB scientific-use file (TU Dresden), trip table | cannot be recomputed |
| [Pilot fit of the weight of shift places per work-time class (early, late, evening), with and without Wolfsburg and Salzgitter](../registry/data/shift_place_weights.yml) | Production (MiD) | derived in-repo from the SrV 2023 destination shares and the building potentials of release 2025c, the release production reads (since ... | cannot be recomputed |
| [Tenure and household size of households in one/two-family houses and in apartment buildings (Zensus 2022)](../registry/data/zensus2022_household_profile_by_building_type.yml) | Production (MiD), PopulationSim with open data | derived in-repo from the Zensus 2022 100 m grid | compiled from public sources |
| [Per-Kreis FINAL targets for the three education-by-age controls (0-5, 6-17, 18+), straight SrV conditional shares](../registry/data/target2026_education_by_age_by_kreis.yml) | Production (MiD), PopulationSim with open data | derived in-repo from the committed SrV 2023 education-by-age aggregate | cannot be recomputed |
| [Blended per-Kreis FINAL target for the work_by_employment control (employment_status margin x SrV conditional work-trip rate, 14+)](../registry/data/target2026_work_by_employment_by_kreis.yml) | Production (MiD), PopulationSim with open data | derived in-repo from the committed blended employment_status target x the committed SrV 2023 work-by-employment aggregate | cannot be recomputed |
| [Student level by home Kreis, sex and age group, with the share counted as employed](../registry/data/student_level_table.yml) | Production (MiD), PopulationSim with open data | derived in-repo from the student balance (student_od_balance), MiD 2023 age and sex cells, LSN-Online population aged 20 to 29 and Zensus ... | can be recomputed from your own MiD data |
| [Destination points of the student origin-destination table](../registry/data/student_destination_points.yml) | Production (MiD), PopulationSim with open data | derived in-repo from the student balance builder (student_od_balance), VG250 commune centroids and the curated institution list of ... | compiled from public sources |
| [Pinned workplace sites (evidenced headcounts) for the 2025 work-potential release](../registry/data/workplace_pinned_sites.yml) | Production (MiD) | hand-assembled in-repo from public employer, authority and press sources (one cited source per row) and from the building ids of the ... | compiled from public sources |
| [WZ 2008 division of the pinned workplace sites whose activity is plain from a public statement and whose division has a Mikrozensus shift-work row](../registry/data/shift_site_sectors.yml) | Production (MiD), PopulationSim with open data | hand-assembled in-repo from public operator, municipal and company pages (one cited source per row, column sector_source) | compiled from public sources |
| [Priors for the suppressed municipal cells of the SvB-at-workplace workbook](../registry/data/svb_workplace_suppressed_cell_priors.yml) | all three ways | hand-assembled in-repo from the BA Beschaeftigtenstatistik Gemeindeband (published counts) and one stated assumption | compiled from public sources |
| [Researched nursery establishments of three LSN units (Liebenburg, Hohenhameln, Schladen-Werla)](../registry/data/kita_site_supplements.yml) | Production (MiD), PopulationSim with open data | hand-researched from public municipal, operator and district web pages (one source row per page in kita_site_supplements_sources.csv) | compiled from public sources |
| [Place type of every building use class of the workplace potentials (production, logistics, care, other)](../registry/data/shift_place_types.yml) | Production (MiD) | in-repo table, hand-written for the shift days of issue TUBS-IVS/eqasim-bs#709 from the official shift-work statistics | compiled from public sources |
| [Regional MiD district parking and vehicle holders (A8 and A6)](../registry/data/mid2023_regional_district_cars.yml) | all three ways | infas / BMDV, regional evaluation 7555 | compiled from public sources |
| [Regional and national MiD engine power contrast (A7.2)](../registry/data/mid2023_regional_power.yml) | all three ways | infas / BMDV, regional evaluation 7555 | compiled from public sources |
| [Regional residential parking and charging access margins (MiD A8, A9, H10)](../registry/data/mid2023_regional_parking_charging.yml) | all three ways | infas / BMDV, regional evaluation 7555 | compiled from public sources |
| [Role mix of the non-students aged 18 to 29 per Kreis (apprentices and pupils), measured on a recorded run](../registry/data/education_role_mix.yml) | Production (MiD), PopulationSim with open data | measured in-repo from the sampled synthetic population of the new-rule arm of run mid-diary-compatibility-2026-12-07 (model output) | can be recomputed from your own MiD data |
| [Weekday factors of the apprentice own-workplace targets (#419 rule b, apprentice extension)](../registry/data/own_work_weekday_loss_factors_apprentices.yml) | Production (MiD), PopulationSim with open data | measured in-repo with scripts/measure_own_work_target_transitions.py (factors --apprentices) on the archived 100 % resident run ... | cannot be recomputed |
| [Weekday factors of the full-time and part-time own-workplace targets (#419 rule b)](../registry/data/own_work_weekday_loss_factors.yml) | Production (MiD), PopulationSim with open data | measured in-repo with scripts/measure_own_work_target_transitions.py (factors sub-command) on the archived 100 % resident run ... | cannot be recomputed |
| [Adult learning venues of the Braunschweig study area](../registry/data/adult_education_venues.yml) | Production (MiD), PopulationSim with open data | own review of public sources (venue operators' pages, OpenStreetMap, the 2025 building release); the full review table stays local and is ... | compiled from public sources |
| [Marques of company cars per pinned work site](../registry/data/fleet_site_marques.yml) | Production (MiD), PopulationSim with open data | written in-repo by hand | cannot be recomputed |
