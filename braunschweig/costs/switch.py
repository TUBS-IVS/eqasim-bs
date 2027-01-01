"""The switch of the driving cost per car (issue #930), read by the two writer stages and the prepare stage.

Its own module, so that the prepare stage does not load what computes the costs (``braunschweig.costs.attach``).
"""

#: The switch of the costs per car. Off (the code default): no attribute, no module, no further key or stage.
KEY_ENABLED = "driving_cost_per_car_enabled"
DEFAULT_ENABLED = False


def configure_switch(context) -> bool:
    """Declare and validate :data:`KEY_ENABLED` in a stage's ``configure``; return its value."""
    enabled = context.config(KEY_ENABLED, DEFAULT_ENABLED)
    if not isinstance(enabled, bool):
        raise ValueError(f"[driving_costs] {KEY_ENABLED} must be a boolean, got {enabled!r}")
    return enabled
