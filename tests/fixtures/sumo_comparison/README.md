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

## Measured pilot results

SUMO 1.24.0, MATSim 2026.0-2026w12, pt2matsim 22.3 and Braunschweig 2.3.1 were
used. The Berlin classes are from revision
`a6e466c68f94cceb0a1e4f6bc2a7f798233e69b2`.

| Variant | Converted nodes / links | Mapped nodes / links | Mapped car / truck / bus / bike links | Bus route by OSM way | Tram route by OSM way | Artificial links |
| --- | ---: | ---: | ---: | --- | --- | ---: |
| pt2matsim, corrections on (default) | 6 / 12 | 5 / 11 | 7 / 5 / 3 / 0 | 201 → 204 | artificial | 3 |
| pt2matsim, corrections off | 6 / 12 | 5 / 10 | 7 / 0 / 4 / 0 | 201 → 202 | artificial | 3 |
| SUMO native | 6 / 12 | 6 / 12 | 7 / 5 / 3 / 7 | 201 → 204 | 901 → 902 | 0 |
| SUMO Berlin + HBS | 6 / 12 | 6 / 12 | 7 / 5 / 3 / 7 | 201 → 204 | 901 → 902 | 0 |

Both corrected builders preserve bus access on way 204 and exclude cars and
trucks. In the control the mapper drops way 204 and routes the bus over way 202.
Both pt2matsim variants use two artificial stop links and one artificial
connection for the tram. Both SUMO variants use the source tracks. Link mode
counts overlap when a link permits multiple modes.

Each cell below gives usable lanes, capacity in vehicles/hour and link free-flow
time in seconds after PT mapping. Link free-flow time is length divided by free
speed, independently of the timetable and demand.

| OSM way and directed endpoints | pt2matsim corrected | pt2matsim control | SUMO native | SUMO Berlin + HBS |
| --- | ---: | ---: | ---: | ---: |
| 201 east, 101 → 103 | 2 / 3000 / 7.59 | 2 / 3000 / 7.59 | 2 / 3000 / 7.59 | 2 / 4211 / 10.80 |
| 201 west, 103 → 101 | 1 / 1500 / 19.73 | 1 / 1500 / 19.73 | 1 / 1500 / 21.92 | 1 / 2047 / 26.33 |
| 202 east, 103 → 104 | 1 / 1500 / 19.66 | 1 / 1500 / 19.66 | 2 / 3000 / 21.02 | 2 / 3380 / 23.09 |
| 202 west, 104 → 103 | 1 / 1500 / 19.66 | 1 / 1500 / 19.66 | 2 / 3000 / 21.02 | 2 / 3380 / 27.97 |
| 204 east, 103 → 104 | 1 / 9999 / 27.27 | — | 1 / 450 / 74.50 | 1 / 450 / 74.50 |
| 205 east, 103 → 104 | 1 / 600 / 86.54 | 1 / 600 / 86.54 | 1 / 600 / 96.13 | 1 / 529 / 92.22 |
| 205 west, 104 → 103 | 1 / 600 / 86.54 | 1 / 600 / 86.54 | 1 / 600 / 96.13 | 1 / 529 / 103.13 |

Way 202 has no explicit lane count. The two builders supply different defaults.
In Berlin + HBS, Berlin changes free speeds on seven eligible links and HBS
lowers capacity in both eligible residential directions. The combined variant
reports three Berlin and two HBS applications of a lower capacity bound. HBS
changes capacity only. The native/combined difference includes both model steps.

All four variants prepared and routed the same resident. The prepared scenarios
retain the mapped link counts and PT link sequences. In SUMO, preparation keeps
all link speeds, lane counts and capacities and raises both directions of way
202 from 262.76 m to 273.10 m, the distance between their end nodes. The SUMO
configurations declare EPSG:25832. The two pt2matsim configurations retain the
legacy `Atlantis` value despite routing successfully.

| Variant | Routed outbound / inbound car time (s) |
| --- | ---: |
| pt2matsim, corrections on | 19 / 46 |
| pt2matsim, corrections off | 19 / 46 |
| SUMO native | 51 / 21 |
| SUMO Berlin + HBS | 63 / 26 |

The pt2matsim runs attach the activities to the eastbound links on ways 201
and 202. The SUMO runs attach them to the westbound links on the same ways.
The preparation therefore produces different directed paths at the ends of the
trips. The routed times reflect attachment and network parameters together.

This case uses dedicated tram tracks. Shared tram lanes, freight injection,
the A39 junction and QSim are covered by separate integration cases. Regional
coverage and agreement with observed road and public transport behaviour
require different inputs.
