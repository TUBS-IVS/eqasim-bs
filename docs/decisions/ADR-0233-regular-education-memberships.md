# ADR-0233 · 2026-12-12 · Keep regular education memberships independently of the modelled day

- **Status:** Active, local implementation. Issue #203, extending ADR-0223.
- **Scope:** Resident Kita, school, vocational and university memberships, and modelled university in-commuters.

MiD activity status identifies a membership. Ages 6–15 inclusive identify pupils when status alone does not.
Apprentices may have both a workplace and a school. Keep an existing institutional day assignment with its actual
level, recording conflicts. Adult-learning visits supply no evidence of a regular membership.

Draw missing Kita and school places within the existing distance limits and residual facility quotas. The capacity
weights are assumed to describe relative places for the whole cohort. Retained assignments can exceed a quota.
Both vocational routes share one physical capacity. A seeded permutation within each route sets the order
in which people can claim scarce places. When the weighted draw blocks, maximum flow can move earlier
assignments within their allowed destinations. This repair enforces feasibility without distance weights.
Report separately who needed a first place through repair and who changed sites during repair.
For universities fit the resident stock table to the sampled
membership population, retain day buildings and assign the residual within the home Kreis using home distance.
Count unsupported origins and unavailable buildings explicitly. These balances check allocation against its own
input. They do not measure agreement with an independent survey. Report modelled external students separately.

The existing output sink writes schema 2 with both purposes. Work coverage keeps its original resident and employed
in-commuter populations. The education switch defaults on under the register switch. Legacy day configurations
without routed levels and university site metadata (education gravity or student flows off) use schema 1. This avoids
inferring membership from ambiguous building IDs. The sink uses independent seeded draws and consumes the day
frames read-only. Population export and allocation share no mutable random stream.
