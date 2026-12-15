# ADR-0254 · 2026-12-15 · Operational shift sites and matching within commute bands

## Scope

For #709 keep release 2025c reproducible. Its pinned sites distribute employment
weights. A building on a hospital parcel can instead host a separate childcare
provider. The former site boundary also affects resident reservations, external
shift floors and the comparison between buildings at the same site.

## Decisions

1. Remove four supplier IDs from the operational hospital sites. Retain all
   original employment inputs, ordinary workplace candidates, municipalities,
   use classes and childcare destinations. The address and operator evidence is
   separate from the supplier's classification. Only these IDs are excluded.

   | Operational site | Childcare building | Evidence |
   | --- | --- | --- |
   | Peine | `DENIAL6100001eLb` | [Municipal directory](https://www.peine.de/de-wAssets/docs/mediadaten_stadt/eigene_daten/Bildung-Kultur/Kitas-401/Uebersicht-Kontaktdaten-Kitas-im-Stadtgebiet.pdf#page=2) and [local reporting](https://epaper.hallowochenende.de/epaper/article/14/46185) locate Sikida's Trollwald nursery on the hospital grounds. It is the only supplier kindergarten there. |
   | Braunschweig | `DENIAL01000051ld` | [AWO](https://awo-bs.de/kinderbetreuung/betriebskindertagesstaetten/awo-betriebskindertagesstaette-staedtisches-klinikum/) operates Fichtengrund 4. The archived OpenStreetMap way 26643336 contains the building centroid at this address. |
   | Wolfsburg | `DENIAL9100005Na5`, `DENIAL9100005LI9` | [The city](https://kitas.stadt.wolfsburg.de/Wolfsburg/Staedtische-Kindertagesstaette-am-Klinikum) operates the facility at Sauerbruchstrasse 7c. The centroids fall in archived OpenStreetMap ways 148932367 (K1) and 148932377 (K2) at the same address. |

   Geometry source [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
   in the December 11 extract. The two buildings in Wolfsburg remain two child
   destination points. An empty `braunschweig.shift_days.excluded_site_buildings`
   list restores the release's original perimeter. Unknown exclusions raise.
   Review the list on release changes.
2. Keep the existing acceptance tests. Without an ordinary comparison building
   the internal comparison is inapplicable. Continue evaluating the site against
   ordinary workplaces outside it where the existing rules allow it.
3. Within each existing origin, distance band, far-side group and class, optimise
   feasible pairs after the weighted draw. Lexicographically maximise the count
   of filled reservations, the number of pairs and agreement with the sequential
   assignment. For at most L pairs, each valid edge scores 1, plus L+1 for a
   reservation and 1/(L+1) for an original pair. Infeasible edges score zero
   and are discarded. Keep own-class stays, both commute bounds, class order
   and day plans. Later classes see the actually remaining slots. A tie across
   sites can redistribute unfilled reservations. There is no global optimum
   across classes or sites. The matrix is local to the current cell and class.
   `braunschweig.shift_days.optimize_reservations: false` restores the sequential
   pass. Both settings live in the production base configuration.
4. The destination survey is a diagnostic. No quota, educational preference or
   change to the regional number of shift days follows from the survey. Report
   the seven covered home districts, residents of Wolfsburg and external workers
   separately. The historical nursery experiment does not add a closed childcare
   destination to production.

## Evidence

See the [controlled replay and input audit](../runs/shift-site-matching-2026-12-15.yml).
