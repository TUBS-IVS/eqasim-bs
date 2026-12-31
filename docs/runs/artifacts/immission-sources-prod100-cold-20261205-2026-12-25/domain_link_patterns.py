"""Fixed-string patterns for grep: every event line braunschweig.immission.sources uses for the domain (#760).

usage: domain_link_patterns.py <archive matsim output folder> <pattern file> [west south east north]
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path.home() / "felix_emissions/gral/code"))
from braunschweig.immission import domain, hourly_link_emissions, line_sources, sources
from braunschweig.indicators import archive_tables


class Defaults:
    values = {}

    def config(self, key, *default):
        if default:
            self.values.setdefault(key, default[0])
        return self.values[key]


context = Defaults()
domain.configure(context)
if len(sys.argv) > 3:
    context.values["immission_domain_bounds_meters"] = [float(value) for value in sys.argv[3:7]]
clipped = line_sources.clip_links(archive_tables.read_links(sys.argv[1]), domain.read(context),
                                  sources.DEFAULTS[sources.KEY_LANE_WIDTH])
lines = [b'type="vehicle leaves traffic"', b"</events>"]  # end of a first trip; closing tag proves completeness
for link in clipped.link_ids:
    lines += [name + hourly_link_emissions.escape_id(link) + b'"' for name in (b' link="', b' linkId="')]
Path(sys.argv[2]).write_bytes(b"\n".join(lines) + b"\n")
print(len(clipped.link_ids), "domain links")
