"""Distance limits of the plan check for walking and cycling: config keys, defaults and mode names.

A leaf module, so a stage that needs only the limits (the secondary destinations count repaired legs
beyond them, eqasim-bs#818) hashes these constants and not the whole plan check with its imports.
``plan_check`` re-exports every name; both limits are straight-line metres.
"""
from __future__ import annotations

WALK_MODE = "walk"
BICYCLE_MODE = "bicycle"
#: ASSUMPTION (ADR-0146): count walks beyond 5 km. The corrected SrV walk shares in the work
#: and education bands beyond this distance remain below 1 %. The other-purpose group contains
#: rare long walks above that threshold (see ADR-0253). This limit only counts legs.
KEY_WALK_MAX_DISTANCE_M = "braunschweig.plan_check.walk_max_distance_m"
DEFAULT_WALK_MAX_DISTANCE_M = 5000.0
#: ASSUMPTION (ADR-0146): rests on thin SrV evidence. The work bicycle share at 30-45 km is 0.042 %, which is
#: ONE unweighted trip (n_cell = 1 of 666); ``other`` at 20-30 km is 0.53 % (7 of 603 trips). 30 km is a choice
#: that counts legs, not a measured limit.
KEY_BICYCLE_MAX_DISTANCE_M = "braunschweig.plan_check.bicycle_max_distance_m"
DEFAULT_BICYCLE_MAX_DISTANCE_M = 30000.0
