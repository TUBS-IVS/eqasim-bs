# ADR-0241 · 2026-12-13 · Keep real resident vehicles in the household

## Status

Amended by [ADR-0311](ADR-0311-household-cars-are-shared-in-production.md) (2026-12-31): the regional run has passed the
checks, and sharing is on in the base configuration.

Experimental extension to [#316](https://github.com/TUBS-IVS/eqasim-bs/issues/316).
The four survey enrichments run independently. When this was written, sharing was to stay off in the base
configuration until the paired Java build and a regional run have passed the physical checks.

## Decision

Use native MATSim household vehicle references as the inventory. Check each technical owner,
the unique vehicle IDs and the stock count against the resident roster before adding commuters.
The integer attribute `householdVehicleCountV1` identifies resident households, including those
with zero cars, and checks the expected count on reload. Placeholder and passenger vehicles
stay outside the inventory. Keep one personal routing entry per mode. The cutter preserves
the union of surviving household and personal references.

Use the same optional Java module during initial choice and before each QSim pass. Keep
the normal individual modes if the routed day can be scheduled with the correct parking
price. Otherwise compare feasible full-day DMC alternatives, preserving protected trips.
Require one vehicle throughout each absence, including the intervening parking time.
Allow reuse after return at the same link. The QSim handover must wait for actual availability.
Vehicle identity carries the engine and HBEFA attributes across drivers. The synthetic owner
has no priority. No frequency preference is fitted in the absence of a frozen comparison.

## Restricted evidence for usual use

`household_driver_preference_enabled` requires C1. Enable it only in a restricted
MiD comparison. Use the original household members' usual-use bands, independent
of a replacement diary. Require an intact one-car household with two eligible
adults and distinct verified answers. Only their ordered synthetic person IDs
enter the local household attribute `usualCarUsePair`. Treat that XML, the
resulting run and all linked snapshots as restricted. Missing or tied responses
give no comparison. Recheck membership after cutting.

The normal C1 comparison uses the whole-day utility of feasible alternatives.
At a single binding overlap, record `c1SwitchThreshold` on the in-memory
household only if the lower-use member wins alone and the higher-use member
could lawfully drive alone. Switching requires a coefficient strictly above
that utility gap. The scenario pipeline keeps the Java default of zero. It
provides no positive coefficient or automatic fitting. The offline
`scripts/estimate_household_driver_preference.py` describes its two restricted
input tables. They require a separate frozen neutral run and survey preparation,
with common coverage, clone-safe splits and independent SrV assessment.
The threshold alone cannot reconstruct these tables. Require independent
transfer and paired simulation evidence before changing the default.

For event checks, match the resident roster to the native inventory even if a
trip crosses the cordon. Read the actual driver and the same vehicle across
handovers. A C1 archive must contain its inventory. A time waiting to acquire
a shared car is reported separately from the interval between vehicle uses.

## Reproduction and limits

Use matching Python and eqasim-java-bs source trees as siblings. In the Python checkout run

```bash
python scripts/run_synpp.py configs/base_bs.yml configs/overlays/test_household_sharing.yml
```

The 1% overlay uses its own cache and output directories, disables shared cache export
and requests iterations 0 through 2. A stale jar is an
error. The released regional inputs include the local MiD power table, the HSN/TSN catalogue,
network, timetables, tariff zones and PopulationSim preparation files. The focused tests
cover mechanics. Regional feasibility, wall time, memory, actual household wait distributions
and the transfer of survey relationships are still open. Do not treat warm-only results
as full emissions or charge a separate cost for the same wait twice.
