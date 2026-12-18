"""Build the native SUMO road graph and its MATSim feature and geometry tables."""

import csv
import gzip
import logging
import os
import subprocess
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from xml import sax
from xml.sax.saxutils import XMLGenerator
from xml.sax.xmlreader import AttributesImpl

from braunschweig.matsim.scenario.osm_road_source import _xml_records
from matsim.runtime import java

logger = logging.getLogger(__name__)

CONVERTER_SOURCE = Path(__file__).resolve().with_name("ConvertSumoNetwork.java")
CLEANER_SOURCE = CONVERTER_SOURCE.with_name("MultimodalNetworkCleaner.java")
_CRS = "EPSG:25832"
_PROJECTION = "+proj=utm +zone=32 +ellps=GRS80 +towgs84=0,0,0,0,0,0,0 +units=m +no_defs"
_FILES = {
    "sumo_network": "sumo.net.xml",
    "native_network": "sumo-native.xml.gz",
    "features": "sumo-native-ft.csv.gz",
    "link_geometries": "sumo-native-linkGeometries.csv",
    "junction_joins": "sumo-junction-joins.nod.xml",
}
_TYPE_ALIAS_MARKER = "|eqasim-source:"
# The MATSim SUMO converter has no capacity defaults for these SUMO classes.
# Use the existing pt2matsim assumption of unclassified for bus-only streets
# and the MATSim service-road default for low-priority streets and paths.
# Paths can carry explicit bus or bicycle access. Only the capacity lookup
# changes here. SUMO lane permissions and original road types are preserved.
_CAPACITY_CLASSES = {
    # MATSim ignores non-highway types, including dedicated tracks shared
    # with buses. Only shared tracks pass the netconvert vClass filter.
    "railway.tram": "highway.unclassified",
    "highway.busway": "highway.unclassified",
    "highway.bus_guideway": "highway.unclassified",
    "highway.pedestrian": "highway.service",
    "highway.footway": "highway.service",
    "highway.track": "highway.service",
    "highway.unsurfaced": "highway.service",
}

# Adapt the Berlin v7.1.1 Makefile (a6e466c68f94cceb0a1e4f6bc2a7f798233e69b2).
# Geometry removal would merge consecutive OSM ways; joining nearby junctions
# instead retains the original incident endpoints in origFrom and origTo.
_NETCONVERT_OPTIONS = (
    "--geometry.remove", "false",
    "--ramps.guess",
    "--ramps.no-split",
    "--tls.guess-signals",
    "--tls.discard-simple",
    "--tls.join",
    "--tls.default-type", "actuated",
    "--junctions.join",
    "--junctions.corner-detail", "5",
    "--roundabouts.guess",
    "--no-internal-links",
    "--keep-edges.by-vclass", "passenger,truck,bicycle,bus",
    "--output.original-names",
    "--output.street-names",
    "--osm.lane-access", "true",
    "--osm.bike-access", "false",
    "--osm.turn-lanes", "true",
    "--osm.all-attributes", "true",
    "--osm.extra-attributes",
    "smoothness,surface,crossing,tunnel,traffic_sign,bus:lanes,bus:lanes:forward,"
    "bus:lanes:backward,cycleway,cycleway:right,cycleway:left,bicycle",
    "--proj", _PROJECTION,
)


def convert(context, *, osm_path: Path, output_dir: Path, binary: str,
            type_files: tuple[str, str], classpath: str, crs: str, fast_cleaner: bool = True,
            run_pt=None) -> dict:
    """Run netconvert and MATSim and verify a row for every directed SUMO edge.

    The SUMO XML is the source handoff. Edge and lane origId record OSM ways;
    edge origFrom/origTo record incident OSM nodes before a join. Junction origId
    and the join file record cluster membership. Lane allow/disallow and connection
    elements retain the evidence for downstream access and movement decisions.
    The native MATSim files retain upstream parameters and unadjusted lane counts.
    """
    if not isinstance(crs, str) or crs.upper() != _CRS:
        raise ValueError(f"SUMO import requires {_CRS}, got {crs!r}")
    if not isinstance(classpath, str) or not classpath:
        raise ValueError("SUMO import requires a non-empty MATSim classpath string")
    if len(type_files) != 2:
        raise ValueError("SUMO import requires the base and urban netconvert type files")
    osm_path = osm_path.resolve()
    types = tuple(Path(path).resolve() for path in type_files)
    if not osm_path.is_file():
        raise FileNotFoundError(f"SUMO OSM input is missing: {osm_path}")
    for path in types:
        if not path.is_file():
            raise FileNotFoundError(f"SUMO type file is missing: {path}")
    if any("," in str(path) for path in (osm_path, *types)):
        raise ValueError("SUMO OSM and type-file paths cannot contain commas")

    output_dir = output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    sumo_log = output_dir / "sumo-netconvert.log"
    matsim_log = output_dir / "sumo-matsim.log"
    with TemporaryDirectory(prefix=".sumo-import-", dir=output_dir) as work_dir:
        files = {key: Path(work_dir) / name for key, name in _FILES.items()}
        cmd = [
            binary, "--osm-files", str(osm_path), "--type-files", ",".join(map(str, types)),
            *_NETCONVERT_OPTIONS,
            "--junctions.join-output", str(files["junction_joins"]),
            "--output-file", str(files["sumo_network"]),
        ]
        with sumo_log.open("wb") as stream:
            # Overlap only the two independent OSM readers. Finish the PT JVM
            # before starting the MATSim importer so their heaps never overlap.
            with subprocess.Popen(cmd, cwd=output_dir, stdout=stream, stderr=subprocess.STDOUT) as process:
                try:
                    if run_pt is not None:
                        run_pt()
                    code = process.wait()
                except BaseException:
                    process.kill()
                    raise
                if code:
                    raise RuntimeError(f"netconvert exited with code {code}; see {sumo_log}")

        edges, fallback_types, counts = _read_sumo_edges(files["sumo_network"])
        counts["joined_junctions"] = sum(
            1 for _ in _xml_records(files["junction_joins"], "nodes", {1: {"join"}})
        )
        matsim_input = files["sumo_network"]
        if fallback_types:
            matsim_input = Path(work_dir) / "sumo-for-matsim.net.xml"
            with matsim_input.open("wb") as stream:
                sax.parse(str(files["sumo_network"]), _CapacityTypeAliases(stream, fallback_types))
        with matsim_log.open("wb") as stream:
            try:
                entry_point = str(CONVERTER_SOURCE)
                if fast_cleaner:
                    # The converter instantiates MATSim's cleaner directly. Compile a private
                    # implementation for this JVM only, using the configured JDK and watchdog.
                    classes = Path(work_dir) / "classes"
                    classes.mkdir()
                    java.run(context, "-m", arguments=[
                        "jdk.compiler/com.sun.tools.javac.Main", "-proc:none", "-cp", classpath,
                        "-d", classes, CLEANER_SOURCE, CONVERTER_SOURCE,
                    ], class_path=classpath, cwd=output_dir, stdout=stream)
                    classpath = os.pathsep.join((str(classes), classpath))
                    entry_point = "ConvertSumoNetwork"
                java.run(
                    context, entry_point,
                    arguments=[files["sumo_network"], matsim_input, files["native_network"], files["features"],
                               files["link_geometries"], _CRS],
                    class_path=classpath, cwd=output_dir, stdout=stream,
                )
            except subprocess.CalledProcessError as error:
                raise RuntimeError(
                    f"SUMO to MATSim conversion exited with code {error.returncode}; see {matsim_log} and JVM stderr"
                ) from error

        counts.update(_verify_native_outputs(files, edges))
        counts.update(_read_logs(sumo_log, matsim_log, fast_cleaner))
        for key, path in files.items():
            path.replace(output_dir / _FILES[key])

    logger.info(
        "SUMO import retained %d directed links, including %d removed by MATSim's component cleaning",
        counts["matsim_links"], counts["matsim_cleaner_removed_links"],
    )
    if fallback_types:
        logger.warning(
            "MATSim capacity-class defaults used for %d of %d SUMO links: %s",
            sum(fallback_types.values()), counts["sumo_edges"], counts["matsim_capacity_class_fallbacks"],
        )
    if counts["netconvert_warnings"] or counts["sumo_edges_without_orig_id"]:
        logger.warning(
            "netconvert emitted %d warnings (%d about restrictions); %d of %d edges lack origId. See %s",
            counts["netconvert_warnings"], counts["netconvert_restriction_warnings"],
            counts["sumo_edges_without_orig_id"], counts["sumo_edges"], sumo_log,
        )
    return {
        "crs": _CRS,
        "osm_file": str(osm_path),
        "type_files": list(map(str, types)),
        "counts": counts,
        "files": {**_FILES, "netconvert_log": sumo_log.name, "matsim_log": matsim_log.name},
    }


def _read_sumo_edges(path):
    edges = {}
    fallback_types = Counter()
    fallbacks_by_class = Counter()
    counts = {
        "sumo_edges_without_orig_id": 0,
        "sumo_edges_with_multiple_orig_ids": 0,
        "sumo_edges_with_original_endpoints": 0,
        "sumo_lane_connections": 0,
    }
    for record in _xml_records(path, "net", {1: {"edge", "connection"}}):
        if record.tag == "connection":
            counts["sumo_lane_connections"] += 1
            continue
        edge_id = record.attrib["id"]
        if edge_id in edges:
            raise ValueError(f"Duplicate SUMO edge {edge_id!r} in {path}")
        endpoints = (record.get("from"), record.get("to"))
        if not all(endpoints):
            raise ValueError(f"SUMO edge {edge_id!r} in {path} lacks directed endpoints")
        edges[edge_id] = endpoints
        edge_type = record.get("type", "")
        highway = edge_type.split("|", 1)[0]
        if highway in _CAPACITY_CLASSES:
            fallback_types[edge_type] += 1
            fallbacks_by_class[highway] += 1
        origins = {
            origin
            for pattern in ("param[@key='origId']", "lane/param[@key='origId']")
            for param in record.iterfind(pattern)
            for origin in param.attrib["value"].split()
        }
        counts["sumo_edges_without_orig_id"] += not origins
        counts["sumo_edges_with_multiple_orig_ids"] += len(origins) > 1
        counts["sumo_edges_with_original_endpoints"] += (
            record.find("param[@key='origFrom']") is not None
            or record.find("param[@key='origTo']") is not None
        )
    if not edges:
        raise ValueError(f"SUMO road graph is empty: {path}")
    counts["sumo_edges"] = len(edges)
    counts["matsim_capacity_class_fallbacks"] = dict(fallbacks_by_class)
    return edges, fallback_types, counts


class _CapacityTypeAliases(XMLGenerator):
    """Keep distinct SUMO type definitions while selecting MATSim capacity classes."""

    def __init__(self, stream, edge_types):
        super().__init__(stream, encoding="utf-8")
        self.aliases = {
            edge_type: _CAPACITY_CLASSES[edge_type.split("|", 1)[0]] + _TYPE_ALIAS_MARKER + edge_type
            for edge_type in edge_types
        }

    def startElement(self, name, attrs):
        field = {"edge": "type", "type": "id"}.get(name)
        if field and attrs.get(field) in self.aliases:
            attrs = AttributesImpl({**dict(attrs.items()), field: self.aliases[attrs[field]]})
        super().startElement(name, attrs)


def _verify_native_outputs(files, edges):
    network = files["native_network"]
    link_ids = set()
    crs = None
    counts = {"matsim_links_without_modes": 0, "matsim_links_with_turn_restrictions": 0}
    for record in _xml_records(network, "network", {1: {"attributes"}, 2: {"link"}}):
        if record.tag == "attributes":
            crs = record.findtext("attribute[@name='coordinateReferenceSystem']")
            continue
        link_id = record.attrib["id"]
        if link_id in link_ids:
            raise ValueError(f"Duplicate native MATSim link {link_id!r} in {network}")
        if edges.get(link_id) != (record.attrib["from"], record.attrib["to"]):
            raise ValueError(f"Native MATSim link {link_id!r} has no SUMO edge with the same directed endpoints")
        link_ids.add(link_id)
        counts["matsim_links_without_modes"] += not record.get("modes")
        counts["matsim_links_with_turn_restrictions"] += (
            record.find("./attributes/attribute[@name='disallowedNextLinks']") is not None
        )
    if crs != _CRS:
        raise ValueError(f"Native MATSim network {network} has CRS {crs!r}, expected {_CRS}")
    _require_matching_ids(link_ids, edges, network)
    counts["matsim_links"] = len(link_ids)
    for table, column in (("features", "linkId"), ("link_geometries", "LinkId")):
        path = files[table]
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            if column not in (reader.fieldnames or ()):
                raise ValueError(f"Missing column {column!r} in {path}")
            ids = set()
            for row in reader:
                link_id = row[column]
                if not link_id or link_id in ids:
                    raise ValueError(f"Empty or duplicate link ID {link_id!r} in {path}, line {reader.line_num}")
                ids.add(link_id)
        _require_matching_ids(ids, edges, path)
        counts[f"{table}_rows"] = len(ids)
    return counts


def _require_matching_ids(ids, edges, path):
    missing = edges.keys() - ids
    extra = ids - edges.keys()
    if missing or extra:
        raise ValueError(
            f"{path} differs from SUMO edge IDs: {len(missing)} missing {sorted(missing)[:5]}, "
            f"{len(extra)} unexpected {sorted(extra)[:5]}"
        )


def _read_logs(sumo_log, matsim_log, fast_cleaner=False):
    warnings = restriction_warnings = 0
    with sumo_log.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if line.startswith("Warning:"):
                warnings += 1
                restriction_warnings += "restriction" in line.casefold()
    fast_passes = 0
    with matsim_log.open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if line.startswith("SUMO_SCC "):
                fast_passes += 1
            if line.startswith("SUMO_IMPORT_CLEANER "):
                if bool(fast_passes) != fast_cleaner:
                    raise ValueError(f"Unexpected SUMO network cleaner; see {matsim_log}")
                removed, changed_modes = map(int, line.split()[1:])
                return {
                    **({"fast_cleaner_passes": fast_passes} if fast_cleaner else {}),
                    "netconvert_warnings": warnings,
                    "netconvert_restriction_warnings": restriction_warnings,
                    "matsim_cleaner_removed_links": removed,
                    "matsim_cleaner_changed_link_modes": changed_modes,
                }
    raise ValueError(f"MATSim converter did not report component cleaning; see {matsim_log}")
