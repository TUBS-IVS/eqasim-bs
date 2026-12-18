# Four-variant OSM network pilot

The test uses the real production conversion, PT mapping and scenario preparation
stages with a fixture context. All four variants share one GTFS conversion for
2026-12-08, the same OSM input and the same resident, facilities, household and
vehicles from [the legacy road fixture](../osm_road_network/README.md). The OSM,
GTFS and demand records are synthetic. They exercise file formats and stage
interfaces and provide no observed benchmarks.

The pilot extends that fixture with bus and HGV restrictions on primary way 202,
bus restrictions on parallel ways 203 and 205, the dedicated tram ways 901 and
902, and a second GTFS service on the tram tracks. Two directions on residential
way 205 exercise HBS. The population makes one home-to-work round trip by car.

## Reproduce the comparison

Run from the root with the locked Python 3.10 environment and JDK 25 on `PATH`.
Create the parent `logs` directory first if it does not exist. Use the paired
[Java checkout and model build](../../../docs/codebase/notes/sumo-road-network.md).
Set these variables to the local artifacts used by the conversion and integration
tests.

| Variable | Value |
| --- | --- |
| `OSM_ROAD_TEST_PT2MATSIM_JAR` | pt2matsim 22.3 shaded JAR |
| `OSM_ROAD_TEST_PT2MATSIM_ROUTER` | Optional path to v22.3 `ScheduleRoutersStandard.java` for the accelerated mapper test in `test_sumo_transit.py`. The frozen four-variant comparison uses the unmodified mapper. |
| `OSM_ROAD_TEST_EQASIM_JAR` | Braunschweig 2.3.1 JAR |
| `OSM_ROAD_TEST_EQASIM_SOURCE` | eqasim-java-bs checkout with the directed OSM converter source |
| `SUMO_HOME` | SUMO installation containing the standard and UrbanDe typemaps in `data/typemap` |
| `SUMO_MATSIM_CLASSPATH` | MATSim application, SUMO contrib and core JARs, the Braunschweig JAR and the Berlin model JAR, joined with the platform classpath separator |
| `SUMO_BINARY` | Optional path to netconvert. Defaults to the binary in `SUMO_HOME/bin`. |
| `OSM_ROAD_TEST_JAVA` | Optional Java executable. Defaults to `java`. |

```text
python scripts/run_tests.py tests/test_sumo_comparison.py --basetemp=logs/sumo-comparison
```

Use a disposable `--basetemp` path since pytest clears it at startup. With
required variables missing, pytest skips these Java integration tests. Each
variant writes `comparison.json` with directed link rows, link counts by mode,
actual transit link sequences and artificial link IDs. After successful
preparation it adds the prepared network and the resident's routed car legs.
`inputs.json` records shared inputs and their hashes. The OSM stage validation
token records SUMO artifacts and the JAR classpath used by the builder.

See the [pilot run manifest](../../../docs/runs/sumo-road-variants-2026-12-15.yml)
for the tool versions, mapped networks, directed road parameters and routed times.

This case uses dedicated tram tracks. Shared tram lanes, freight injection,
the A39 junction and QSim are covered by separate integration cases. Regional
coverage and agreement with observed road and public transport behaviour
require different inputs.
