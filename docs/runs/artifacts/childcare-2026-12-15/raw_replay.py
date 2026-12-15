"""Replay only education reads in the archived OSM chunks and check the legacy columns."""

import pandas as pd
from child_archive import Context, cfg, root

from eqasim_common.data.osm import locations
from eqasim_common.locations import education

ctx = Context()
locations.configure(ctx)
education.configure(ctx)
ctx.configured = True
cfg["kita_service_areas"] = True
locations.OSM_FILTERS = [item for item in locations.OSM_FILTERS if item["location_type"] == "education"]
ctx.overrides[locations.__name__] = locations.execute(ctx)
new = education.execute(ctx)
previous = ctx.stage(education.__name__)
pd.testing.assert_frame_equal(previous, new[previous.columns], check_exact=True)
new.to_pickle(root / "education_sites.p")
print("Confirmed old sites", len(new), new.kita_source.notna().sum())
