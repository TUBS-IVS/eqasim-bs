# Building SUMO roads with mapped transit

The [base configuration](../../../configs/base_bs.yml) uses pt2matsim for road construction,
with directed OSM corrections enabled. This works without SUMO. To use SUMO for roads,
keep the existing GTFS inputs, service date, eqasim-java-bs checkout and pt2matsim 22.3.
Both paths use pt2matsim to map the timetable onto one MATSim network in EPSG:25832.
The simulation and its schedule-based transit engine remain in MATSim.

| Road builder | OSM enrichment | SUMO parameters | HBS | Use |
|---|---|---|---|---|
| `pt2matsim` | true | ignored | ignored | Production default |
| `pt2matsim` | false | ignored | ignored | Legacy control |
| `sumo` | true | `native` | false | Isolate the import and rule changes |
| `sumo` | true | `berlin` | true | Apply the Berlin predictors and the HBS reduction |

HBS can be toggled independently for either SUMO option. SUMO without enrichment is
rejected because directed access, movements and speed changes depend on that evidence.

## Match the Java checkout

Use the turn-aware `RoadModeConnectivity` from eqasim-java-bs revision
`8442b1c7a32677a2b74445841126c36e6142089e` or a version containing that change.
The module version alone does not identify this behavior. The OSM inputs from Java PR
68 by themselves predate it. Use this checkout for both `eqasim_source_path` and the
Braunschweig dependency below. From the Java repository, build the standalone JAR with
`mvn -pl braunschweig -am -Pstandalone package`.

The SUMO option records a status per OSM relation under `turn_relations` in the road
enrichment report. A match describes the directed topology. A new prohibition is added
only for a mode allowed on the entire sequence. Car, car passenger and truck restrictions
are kept separate. An exception limited to cycling or public service vehicles does not
exempt general car traffic. Unknown motor-mode exemptions, conditional turns and
incomplete relations remain visible in the report.

At a joined junction, follow the original directed sections to distinguish prohibited
exits from paths that bypass the restricted movement. Keep unresolved alternatives
visible. A uniquely assigned no-entry rule applies only to its listed approaches.
For a prohibited turn across one intermediate way, keep the full sequence of links.
A direct ban requires a proven contraction of the connecting section and no remaining
directed route between its ends after removing the prohibited section. The
importer does not generalize an unresolved sequence to all trips on the last link.

Bus and shared-track coverage can span a junction contracted by SUMO. Check directed
continuity, original ends, membership of both sides of any gap in the same junction
and access rights. Inspect `bus_connectors_blocked` separately from the geometric
coverage count. Mode-specific timed access changes and timed lane reservations remain
audit-only.

The transit mapper preserves the typed turn rules on surviving links. The Java
preparation and cutter derive accessible links from the corresponding filtered MATSim
routing graphs. A prohibited turn can disconnect a branch that still looks connected
by node alone. Check the remaining component after the cut before comparing routes.

## Prepare the optional tools

Use the project Python environment, JDK 25 and `netconvert` (tested with SUMO 1.24.0).
Use the base and urban German typemaps from the same SUMO installation. Provide actual
JAR paths in loading order. The tested MATSim set is application, SUMO and core from
2026.0-2026w12, followed by the shaded Braunschweig 2.3.1 JAR for dependencies. Use
compatible versions together. The Java converter is run from source. No installation of
the Berlin scenario or Berlin demand data is required.

For the Berlin option, build the small model JAR once. From the repository root with
the MATSim JARs in the Maven cache and a built sibling eqasim-java-bs checkout, run

```powershell
$repo = "$env:USERPROFILE\.m2\repository\org\matsim"
$v = "2026.0-2026w12"
$jars = @(
    "$repo\contrib\application\$v\application-$v.jar"
    "$repo\contrib\sumo\$v\sumo-$v.jar"
    "$repo\matsim\$v\matsim-$v.jar"
    "../eqasim-java-bs/braunschweig/target/braunschweig-2.3.1.jar"
)
python -m scripts.build_berlin_network_model --classpath ($jars -join [IO.Path]::PathSeparator) --output output/berlin-network-params.jar
```

The [build script](../../../scripts/build_berlin_network_model.py) checks seven source
digests from [Berlin v7.1.1](https://github.com/matsim-scenarios/matsim-berlin/tree/a6e466c68f94cceb0a1e4f6bc2a7f798233e69b2/src/main/java/org/matsim/prepare/network).
Use `--source-dir` to supply those Java files locally. The Berlin JAR can be omitted from
a native run. HBS is provided by the MATSim application.

## Select the builder

Copy the desired scale overlay locally. Add these entries under its existing `config`
mapping and adapt the file locations to the installation. Paths are resolved from the
launch directory. Give the run its own working directory and output location.

```yaml
config:
  road_network_builder: sumo
  osm_road_enrichment: true
  sumo_network_params: berlin
  sumo_hbs_capacity: true
  sumo_binary: netconvert
  sumo_type_files:
    - /opt/sumo/data/typemap/osmNetconvert.typ.xml
    - /opt/sumo/data/typemap/osmNetconvertUrbanDe.typ.xml
  sumo_matsim_classpath:
    - ~/.m2/repository/org/matsim/contrib/application/2026.0-2026w12/application-2026.0-2026w12.jar
    - ~/.m2/repository/org/matsim/contrib/sumo/2026.0-2026w12/sumo-2026.0-2026w12.jar
    - ~/.m2/repository/org/matsim/matsim/2026.0-2026w12/matsim-2026.0-2026w12.jar
    - ../eqasim-java-bs/braunschweig/target/braunschweig-2.3.1.jar
    - output/berlin-network-params.jar
```

For a supply-only check, set the overlay's top-level `run` list to
`[matsim.scenario.supply.processed]`. Launch with
`python scripts/run_synpp.py configs/base_bs.yml path/to/local-overlay.yml`.
Use the regular run targets to cover scenario preparation, freight and QSim.
The selected executable, typemaps, JARs and Java source contribute to the stage's cache key.

## Inspect the result

- In the OSM stage, compare `sumo.net.xml`, `sumo-junction-joins.nod.xml`,
  `sumo-native.xml.gz`, the native feature table and `sumo-model-ft.csv.gz`.
  Unlike the Berlin import, this path retains separate OSM ways and isolated edges
  until their access and transit use are known. Additional bus lanes and joined
  junctions can make the result differ from pt2matsim. The converter uses a supported
  capacity class for busways, low-priority paths and tracks shared with buses.
  It restores the original type. Access follows source evidence.
- Inspect `supply_osm_report.json`, `supply_osm_links.jsonl.gz` and the two SUMO logs.
  Check missing source positions, unsupported junctions, changes at the model bounds,
  and unresolved restrictions. A warning about a dropped connection merits checking
  that movement in the prepared network. The feature table updates junction movements,
  conflicts and priorities for removed edges. It uses the SUMO lane connections,
  so it does not simulate a new lane assignment for every mode-specific access change.
- The Berlin pass applies predicted speed and capacity once. HBS can only lower
  capacity on residential and living streets. The common free-speed cap follows
  both passes. Use `network.xml.gz` for the final supply values. See
  [ADR-0258](../../decisions/ADR-0258-select-sumo-roads-with-mapped-transit.md)
  for transfer assumptions and interpretation.
- Check the mapped routes on the combined network, including bus-only approaches,
  shared tram roads and separate tracks. Inspect artificial links. After the final
  cut and freight injection, check vehicle permissions, lane capacity totals,
  time-dependent speed restoration and connectivity again. Use directed OSM sections
  to compare variants, since the two builders split roads differently.
