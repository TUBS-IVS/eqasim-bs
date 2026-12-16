from pathlib import Path

import pyogrio

src = Path("eqasim-data/data/osm/cordon/germany-latest.zgb_ring.osm.pbf")
import os

for layer in ("multipolygons", "points"):
    q = (
        "amenity IN ('university','college','hospital','school','kindergarten','childcare','research_institute','clinic','social_facility') OR building IN ('kindergarten','school','university','college','hospital','childcare') OR landuse IN ('industrial','education','institutional','commercial')"
        if layer == "multipolygons"
        else "(other_tags like '%kindergarten%' OR other_tags like '%childcare%' OR name LIKE '%Kita%' OR name LIKE '%Kinder%' OR name LIKE '%Krippe%' OR name LIKE '%Betriebs%')"
    )
    raw = pyogrio.read_dataframe(src, layer=layer, where=q, on_invalid="warn")
    print(
        "unreadable geometries",
        raw.geometry.isna().sum(),
        raw[raw.geometry.isna()].head(6).to_string(index=False)[:1200],
        flush=True,
    )
    raw = raw[raw.geometry.notna()].to_crs(25832)
    print(layer, raw.shape, raw.columns, flush=True)
    raw.to_pickle(Path(os.environ["RUN"]) / ("campus_" + layer + ".p"))
