# Legacy OSM road scenario

The synthetic network uses EPSG:4326 OSM coordinates. Way 201 travels both ways
and includes shape node 102. At node 103 its eastbound approach has a shared
`through;right` lane, a through continuation on way 202 and a one-way ramp on
way 203. Way 204 is a one-way continuation reserved for buses in the source.
In the legacy run it enters the converted network as `pt` and is dropped by
the mapper for this timetable. The resident and the bus use the retained
network. The 130 km/h cap is exercised on the eastbound approach.

Run from the repository root in the locked `eqasim` environment with JDK 25.
Set `PYTHONPATH` to the repository root (`$env:PYTHONPATH = (Get-Location).Path`
in PowerShell or `export PYTHONPATH=.` in a POSIX shell).
Use the two archived JARs identified in the [run manifest](../../../docs/runs/osm-road-baseline-prod100-it57-2026-12-12.yml).

```text
python tests/fixtures/osm_road_network/run_off.py --pt2matsim-jar PATH_TO_PT2MATSIM_JAR --eqasim-jar PATH_TO_BRAUNSCHWEIG_JAR --out NEW_DIRECTORY
```

Each run writes its own prepared scenario, gzip hashes, decompressed hashes
and relative config references. The script checks both runs against
`off_reference.json`. The comparison sorts only the modes in each network
link's XML attribute to account for the existing Java set iteration order.
The prepared scenarios remain available for the integration test. This fixture
starts with cleaned OSM and GTFS inputs, synthetic demand and synthetic fare
zones. Regional cordon, freight and QSim checks belong to the subsequent
scenario integration and replay.

The register check takes the unversioned CSV and matching network from the
locations in the run manifest.

```text
python scripts/verify_osm_road_baseline_register.py --register PATH_TO_REGISTER --network PATH_TO_OUTPUT_NETWORK
```
