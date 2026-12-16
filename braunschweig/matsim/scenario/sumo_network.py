"""Build the optional SUMO road graph before the shared speed cap and transit mapping."""

import csv
import gzip
import math
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

from braunschweig import synpp_tokens
from braunschweig.matsim.scenario import osm_road_attributes, osm_road_source


def source_token():
    """Track changes to the optional build only when it is selected."""
    from braunschweig.matsim.scenario import sumo_import

    modules = tuple(f"{__package__}.{name}" for name in (
        "sumo_source", "sumo_roads", "sumo_features", "sumo_turns", "sumo_restrictions",
        "sumo_params", "sumo_transit",
    ))
    token = synpp_tokens.source_token((sys.modules[__name__], sumo_import), modules, stage_label=__name__)
    token["java_converter"] = synpp_tokens.text_file_sha256(sumo_import.CONVERTER_SOURCE)
    token["java_cleaner"] = synpp_tokens.text_file_sha256(sumo_import.CLEANER_SOURCE)
    return token


def _wkt(link_id, geometry):
    """Convert MATSim's SUMO coordinate pairs to the pt2matsim export convention."""
    if geometry.startswith("(") and geometry.endswith(")"):
        pairs = geometry[1:-1].split("),(")
        if len(pairs) > 1:
            points = []
            for pair in pairs:
                coords = pair.split(",")
                if len(coords) != 2 or not all(math.isfinite(float(x)) for x in coords):
                    break
                points.append(" ".join(coords))
            else:
                return "LINESTRING(" + ",".join(points) + ")"
    raise ValueError(f"Invalid native geometry on SUMO link {link_id!r}")


def write_geometry(network, native_csv, detailed_csv):
    """Export exactly the combined links, using their own converter's geometry."""
    from braunschweig.matsim.scenario.sumo_transit import SUPPLEMENT_PREFIX

    missing = set()
    with gzip.open(network, "rb") as stream:
        for _, element in ET.iterparse(stream):
            if element.tag == "link":
                missing.add(element.attrib["id"])
            element.clear()

    output = detailed_csv.with_suffix(".combined.csv")
    with output.open("w", newline="", encoding="utf-8") as target:
        writer = csv.writer(target)
        writer.writerow(["LinkId", "Geometry"])
        for path, prefix in ((native_csv, ""), (detailed_csv, SUPPLEMENT_PREFIX)):
            with path.open(newline="", encoding="utf-8-sig") as source:
                for row in csv.DictReader(source):
                    link_id = prefix + row["LinkId"]
                    if link_id in missing:
                        shape = row["Geometry"]
                        writer.writerow([link_id, shape if prefix else _wkt(link_id, shape)])
                        missing.remove(link_id)
    if missing:
        raise ValueError(f"Detailed geometry missing for {len(missing)} links, including {min(missing)!r}")
    output.replace(detailed_csv)


def build(context, settings, osm_path, config_path, pt2matsim_path, cap_input, audit_path, cap_kmh, crs, *,
          run_pt=None):
    """Preserve native road IDs through modelling and publish a single multimodal network."""
    from braunschweig.matsim.scenario import sumo_import, sumo_params, sumo_roads, sumo_source, sumo_transit

    directory = Path(context.path()).resolve()
    report = {}
    report["conversion"] = sumo_import.convert(
        context, osm_path=osm_path, output_dir=directory, binary=settings.binary,
        type_files=settings.type_files, classpath=settings.classpath, crs=str(crs),
        fast_cleaner=settings.fast_cleaner, run_pt=run_pt,
    )
    features = directory / "sumo-model-ft.csv.gz"
    with tempfile.TemporaryDirectory(prefix="roads-", dir=directory) as tmp:
        work = Path(tmp)
        annotated = work / "directed.xml.gz"
        roads = work / "roads.xml.gz"
        draft = work / "draft.jsonl.gz"
        modelled = work / "modelled.xml.gz"
        pt = work / "pt.xml.gz"
        pt_audit = work / "pt.jsonl.gz"
        # Share only within this build. Release OSM objects before loading the model network.
        source = osm_road_source.read_osm_source(osm_path) if settings.optimize_io else None
        level = 1 if settings.optimize_io else 9
        report["source"] = sumo_source.annotate(
            osm_path=osm_path, sumo_path=directory / "sumo.net.xml",
            network_path=directory / "sumo-native.xml.gz", output_path=annotated,
            osm_source=source, compresslevel=level,
        )
        static = sumo_roads.prepare(
            osm_path=osm_path, config_path=config_path, network_path=annotated,
            features_path=directory / "sumo-native-ft.csv.gz", output_path=roads,
            output_features_path=features, audit_path=draft, osm_source=source, compresslevel=level,
            repair_curvature=settings.repair_curvature,
        )
        # Only tracks and dedicated PT access come from the supplemental converter.
        osm_road_attributes.enrich_network(osm_path, config_path, pt2matsim_path, pt, pt_audit, None,
                                           osm_source=source, compresslevel=level)
        del source
        report["parameters"] = sumo_params.apply(
            context, network_path=roads, features_path=features, output_path=modelled,
            classpath=settings.classpath, params=settings.params, hbs=settings.hbs, compresslevel=level,
        )
        removed_bike_links = set() if settings.drop_bike_only_links else None
        report["transit"] = sumo_transit.compose(
            road_path=modelled, pt_path=pt, output_path=cap_input, sumo_path=directory / "sumo.net.xml",
            removed_bike_links=removed_bike_links,
        )
        report["audit"] = sumo_roads.finalize(
            network_path=cap_input, draft_path=draft, pt_audit_path=pt_audit,
            audit_path=audit_path, cap_kmh=cap_kmh,
            removed_bike_links=removed_bike_links,
        )
    if context.config("export_detailed_network"):
        write_geometry(cap_input, directory / "sumo-native-linkGeometries.csv", directory / "detailed_network.csv")
    return {"osm_road_enrichment": static, "sumo": report}
