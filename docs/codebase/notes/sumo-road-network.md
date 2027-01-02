# Building SUMO roads with mapped transit

The [base configuration](../../../configs/base_bs.yml) builds the roads with SUMO and the Berlin models
([ADR-0321](../../decisions/ADR-0321-production-builds-its-roads-with-sumo-and-the-berlin-models.md)), with directed OSM
corrections enabled. Every run needs the tools of this note and a local overlay that names them. `road_network_builder:
pt2matsim` works without SUMO. It needs a copy of `configs/model_parameters.yml` with `crossing_penalty_s` above 0.
Both paths use pt2matsim to map the timetable onto one MATSim network in EPSG:25832.
The simulation and its schedule-based transit engine remain in MATSim.

| Road builder | OSM enrichment | SUMO parameters | HBS | Use |
|---|---|---|---|---|
| `pt2matsim` | true | ignored | ignored | Roads without SUMO, production until 2 January 2027 |
| `pt2matsim` | false | ignored | ignored | Legacy control |
| `sumo` | true | `native` | false | Isolate the import and rule changes |
| `sumo` | true | `berlin` | true | Production |

The Berlin speeds contain the delay at junctions, so `crossing_penalty_s` of `configs/model_parameters.yml` is 0. The
other rows of the table need a copy of that file with a penalty above 0, named by `model_parameters_path`. The
preparation and the stages of the commuters from outside stop when the delay would count twice or not at all
([ADR-0320](../../decisions/ADR-0320-planned-car-times-contain-the-time-lost-at-crossings.md)). A build of the network
alone needs neither.

HBS can be toggled independently for either SUMO option. SUMO without enrichment is
rejected because directed access, movements and speed changes depend on that evidence.

### Map transit on either network

`pt2matsim_bus_precheck: true` skips bus route searches proved impossible by
directed connectivity. Starting at a single hub, mark nodes reachable from
the hub and nodes able to reach it, using only links allowed by the mapping
profile. If the hub reaches A but cannot reach B, a path from A to B cannot
exist. The reverse search gives the symmetric test. All other queries go
to the original router. The mapper logs the number skipped as `BUS_UNREACHABLE`.
This counts candidate searches, not cancelled services.

The mapping stage checks the stock v22.3 router source, applies the patch to
a temporary copy and compiles it with the configured JDK. It updates a private
copy of the shaded JAR for this invocation only. The original entry point and
single-JAR classpath matter because alternative launchers changed tied routes
in the regional replay. The shared runtime checkout and JAR remain unchanged.
Set the switch to `false` for the upstream mapper, including when using a frozen
JAR without its source checkout. Both the patch and Java source participate
in cache validation only when enabled.

### Connectivity during SUMO import

`sumo_fast_network_cleaner: true` (default) uses iterative Kosaraju traversals for
the largest strongly connected component of each mode graph. MATSim expands the
graph for turn restrictions and restores it afterwards. A link counts only when
its endpoints are in the same component and its modes match. The component with
the most links wins. Equal sizes keep the first component encountered in MATSim
link order. One-way connections between components cannot belong to a cycle.

The MATSim 2026.0-2026w12 converter constructs its cleaner directly. The configured
JDK therefore compiles a compatible `MultimodalNetworkCleaner` and the exporter
into a temporary directory. Only the SUMO converter JVM puts that directory first
on its classpath. Shared JARs, Berlin and HBS, transit mapping and later stages keep
their original classpaths. The OSM stage hashes both Java sources. A compiler failure
or a missing cleaner report fails the import. Each `SUMO_SCC` line in
`sumo-matsim.log` records the modes, input link count, retained component size
and elapsed milliseconds. The conversion report counts these passes.

Set `sumo_fast_network_cleaner: false` for the original converter invocation. When
changing MATSim versions, compare the two paths with the same small OSM extract
and run the differential test in `tests/test_sumo_import.py` with
`SUMO_MATSIM_CLASSPATH` set to the converter classpath. Check all native and final
link records, turn sequences, geometry, feature rows and the directed audit.

### OSM import and temporary files

`sumo_optimize_io: true` (default) starts netconvert alongside the directed
pt2matsim converter. Each reads the same cleaned OSM and writes separate files.
Both must finish before the SUMO-to-MATSim JVM starts. The Python steps share
one parsed OSM snapshot within the build and release it before running Berlin
and HBS. The road pass associates links with OSM evidence in one XML traversal.
The order of the two models and all turn checks stays the same.

The temporary annotation, draft audit, PT supplement and model scratch files
use gzip level 1. The hashed road input to the predictors and the published
outputs keep their original compression. Set `sumo_optimize_io: false` for
serial converters, separate OSM reads and standard compression. This setting
is independent of the connectivity algorithm. When comparing performance,
use elapsed time for the whole OSM stage. The parallel converter times overlap.

### Curvature in the model feature table

The pinned MATSim extractor computes absolute changes of direction in gon per
kilometre. At collinear shape segments, rounding can put the normalised dot
product just outside the domain of `acos`. The extractor then writes `NaN`.
With `sumo_repair_curvature: true`, the model table recomputes only these
missing values using the original SUMO edge shape and the extractor's length.
Clamp a cosine to its signed endpoint only if the excursion is at most four
floating-point spacings at one. Reject a missing or degenerate shape, an
unexplained NaN or a larger excursion. Keep finite values and the native CSV
unchanged. The stage records the number of replacements under
`osm_road_enrichment.feature_changes.curvature` and logs the source row count.
Setting the option to `false` preserves the old model table and strict HBS
input validation, including failures on unusable curvature values.

### Bike-only links

For either SUMO option, `sumo_drop_bike_only_links: true` (default) omits links whose
only remaining mode is `bike` and nodes orphaned by that removal. Set it to `false`
to export the full graph. The filter runs after parameter prediction and transit
composition. Shared streets keep all their modes, including cycling. Bus prohibitions
still apply during composition and a link that gains tram access stays in the network.
The native converter files, junction features and model inputs remain intact. This
reduces the graph passed to the mapper without shortening the initial SUMO conversion.
The SUMO transit report counts removed links and nodes. The directed road audit records
`removal_reason: bike_only` on filtered road links. pt2matsim ignores this option.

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

Physical links from the transit supplement use `supplement_<link ID>`. Their
dedicated rail nodes use `supplement_rail_<node ID>`. pt2matsim 22.3 reserves
`pt_<stop ID>` for artificial stop links and returns an existing link with
that ID even if it is an unrelated track. Keep physical IDs distinct in the
network, road audit and optional geometry export. Rebuild the OSM stage and
downstream mapping when switching from a build that used the old prefix.

The transit mapper preserves the typed turn rules on surviving links. The Java
preparation and cutter derive accessible links from the corresponding filtered MATSim
routing graphs. A prohibited turn can disconnect a branch that still looks connected
by node alone. Check the remaining component after the cut before comparing routes.

## Prepare the tools

Use the project Python environment, JDK 25 and `netconvert` from SUMO 1.25.0. Version 1.24.0
converts small extracts but crashed with a segmentation fault on the full cordon OSM, on
15 December and in the [full run of 19 December 2026](../../runs/prod100-sumo-20261219.yml).
Version 1.25.0 converted the same file (SHA-256 in the
[full-network manifest](../../runs/sumo-full-network-2026-12-16.yml)). `sumo_minimum_version`
(default `"1.25.0"`) refuses an older `netconvert` before the first stage runs. Lower it only
for small extracts. Newer versions are accepted but were not tested on the full network.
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

Copy `configs/overlays/network_only.yml` for a supply-only build, or the desired
scale overlay for a full scenario. See [Running the model](../../USAGE.md#running-the-model)
for how the overlay and base configuration combine.
Add these entries under the copy's existing `config`
mapping and adapt the file locations to the installation. Paths are resolved from the
launch directory. Give the run its own working directory and output location.

```yaml
config:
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

The network-only overlay already targets `matsim.scenario.supply.processed`. Launch with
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
  [ADR-0258](../../decisions/ADR-0258-select-sumo-roads-with-mapped-transit.md#model-assumptions)
  for the regional transfer assumptions and the treatment of temporary speed limits.
- Check the mapped routes on the combined network, including bus-only approaches,
  shared tram roads and separate tracks. Inspect artificial links. After the final
  cut and freight injection, check vehicle permissions, lane capacity totals,
  time-dependent speed restoration and connectivity again. Use directed OSM sections
  to compare variants, since the two builders split roads differently.
