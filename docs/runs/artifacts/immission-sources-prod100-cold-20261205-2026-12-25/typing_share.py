"""Share of the domain's NOx on links the two emission tools type differently (#760, ADR-0297 P2)."""
import gzip, json, sys
from collections import Counter
from pathlib import Path
FE = Path.home() / "felix_emissions"
sys.path.insert(0, str(FE / "gral/code"))
from braunschweig.emissions import road_types, view
from braunschweig.immission import domain, hourly_link_emissions, line_sources, sources
from braunschweig.indicators import archive_tables
class Defaults:
    values = {}
    def config(self, key, *default):
        if default: self.values.setdefault(key, default[0])
        return self.values[key]
c = Defaults(); domain.configure(c)
stages = FE / "events_prod100/AverageSpeed/stages/braunschweig.emissions.inputs"
archive = json.loads((stages / "emissions_inputs_report.json").read_text())["archive"]
clip = line_sources.clip_links(archive_tables.read_links(archive), domain.read(c), sources.DEFAULTS[sources.KEY_LANE_WIDTH])
wanted, differs, pairs, seen = set(clip.link_ids), set(), Counter(), 0
with gzip.open(stages / "view/output_network.xml.gz", "rt", encoding="utf-8") as reader:
    for inside, block in view._blocks(reader, "<link ", "</link>"):
        if not inside: continue
        link = view._link_record(block)
        lid = getattr(link, "link_id", None) or getattr(link, "id", None) or block.split(' id="', 1)[1].split('"', 1)[0]
        if lid not in wanted: continue
        seen += 1
        osm = (link.attributes.get(road_types.OSM_HIGHWAY_ATTRIBUTE) or "").strip()
        if osm and "_link" not in osm: continue
        allowed = link.attributes.get(road_types.ALLOWED_SPEED_ATTRIBUTE)
        speed = float(allowed) if allowed else link.freespeed_meters_per_second
        port = link.attributes.get("hbefa_road_type")
        tool = road_types.osm_hbefa_road_type("unclassified", speed)[0]
        if port != tool: differs.add(lid); pairs[f"{osm or 'none'}: {port} -> {tool}"] += 1
out = {"domain_links": len(wanted), "found_in_network": seen, "links_typed_differently": len(differs), "pairs": pairs}
mask = [i in differs for i in clip.link_ids]
for m in ("AverageSpeed", "StopAndGoFraction"):
    v = hourly_link_emissions.read_per_link(FE / "run_prod100_cold_hbefa51_v2" / m / "stages_cordon" / sources.SUMMARY_STAGE / "emissions_per_link_cordon_corrected.csv").reindex(clip.link_ids).fillna(0.0).to_numpy() * clip.inside_fraction
    out[m] = {"kg_nox_per_day_before_24h_inside_domain": v.sum() / 1000, "share_typed_differently": float(v[mask].sum() / v.sum())}
print(json.dumps(out, indent=1))
