# Cross-check of childcare destinations and overlapping sites

The archived December 11 run at 100% assigns 43,519 children aged 0–5 to 767
Kita points. A day assignment is a synthetic trip destination. A provider's
published maximum and a fitted relative weight measure different things.
The web references below were checked on 2026-12-15. They do not establish
historical headcounts. Match the identifiers against [age counts](childcare_screen.csv)
and [area weights](examples_weights.csv). Building and address checks use the
archived regional extract from [OpenStreetMap contributors](https://www.openstreetmap.org/copyright)
and the release 2025c building uses. See ADR-0254 for the hospital evidence.

## University and workplace childcare

| Point | Provider evidence | Archived day assignments |
| --- | --- | --- |
| kita_2 | [TU Braunschweig](https://www.tu-braunschweig.de/chancengleichheit/familienbuero/kinderbetreuung) and [Zwerge](https://stw-on.de/braunschweig/kinder/kita-zwerge/), Fallersleber-Tor-Wall 10. Two nursery groups, up to 15 children each. | 44, including 21 aged 4–5. The OSM object is tagged as a university building with kindergarten use. The resulting target is childcare only. |
| kita_6 | [Spatzennest](https://stw-on.de/braunschweig/kinder/kita-spatzennest), Konstantin-Uhde-Strasse 20. The TU lists the same two-group rule. | 9, including 5 aged 4–5. |
| kita_31 | [AWO Kinder-Werk](https://awo-bs.de/kinderbetreuung/betriebskindertagesstaetten/betriebskita-kinderwerk/), Kramerstrasse 10. Multiple employers participate. A mixed-age group is offered. | 23, including 12 aged 4–5. Do not infer universal nursery-only eligibility from an employer's reservation of some places. |
| kita_682 | [Zwergenbutze](https://stw-on.de/wolfenb%C3%BCttel/kinder), Am Exer 23, on the Ostfalia campus. The [provider](https://stw-on.de/wolfenb%C3%BCttel/kinder/kita-zwergenbutze) describes mixed ages. | 14, including 9 aged 4–5. The point is inside the university grounds but has its own kindergarten building. |
| kita_162 | [Till Eulenspiegel](https://tilleulenspiegelbs-ev.de/standort/kindergarten-krippe-hopfengarten/), Hopfengarten 20b, publishes 84 children across nursery and kindergarten. | 1. The supplier class is universities, but no university destination is inside this building. A point with no polygon area receives weight 40 and a model share of only 1.78 places despite a building potential of 43.38. |

The age test above excludes all three-year-olds from the count of clearly older
children. The two TU facilities together have 19 children under three, 8 aged
three and 26 aged four or five. No parental affiliation was inferred. The
[Uni-Luchse](https://stw-on.de/clausthal-zellerfeld/kinder) in Clausthal are
a different service (large-group childminding). No matching OSM name was
established in the extract. This is insufficient to classify a missing Kita.

The business or campus boundary does not identify a shift employer. The archive
includes one Kita on the Thuenen-BVL research campus, three in industrial
polygons and nine in commercial polygons. None is a member of an operational
shift site after the four exclusions. No school or university point intersects
a pinned workplace footprint. Seven supplier buildings contain both a school
and a Kita target. A shared building can be valid. The 469 local university rows
use 290 distinct points because TU Braunschweig and HBK each receive the same
179 locations by municipality under ADR-0213. No separate attribution of those
buildings to the correct institution was verified.

## Other high-priority cases

| Point | Independent evidence | Finding |
| --- | --- | --- |
| kita_601 | [City of Peine](https://www.peine.de/de/stadtleben/bildung-und-kultur/kindertagesstaetten/15-Kindertagesstaette-Hort-Sonnenblume.php), Hort Sonnenblume, Hainwaldweg 7A, primary school children only | 54 children under six, including 18 under three, plus a target of 53 in the separate regular register before accounting for local feasibility. |
| kita_507 | The AWO lists [residential youth services](https://awo-bs.de/jugend-erziehungshilfen/teil-stationare-angebote/wohngruppen-wolfshagen-und-goslar/) and a [special school](https://awo-bs.de/jugend-erziehungshilfen/foerderschulen/) at An der Knokewiese 11, Wolfshagen. | 8 children under six. Check service eligibility before using this OSM childcare feature. |
| kita_3 | [City of Braunschweig](https://www.braunschweig.de/politik_verwaltung/stellen_praktikum/anerkennungspraktikum/Kita_Schuntersiedlung.php), Schuntersiedlung, up to 78 children | 689 day assignments. The archived area is 11,266 square metres with a multiplier of two. This yields 7.66% of the city's weight and 1,004.29 model places. The raw polygon intersects just 825 square metres of the two identified childcare footprints. |
| kita_600 | [City of Peine](https://www.peine.de/de/stadtleben/bildung-und-kultur/kindertagesstaetten/04-Kindertagesstaette-Loewenzahn.php), Loewenzahn, Hainwaldweg 10 | 306 assignments vs 165 places summed from published groups. Counting morning and afternoon places separately gives an upper comparison. |

The area rule is selected per LSN unit by `pick_unit_weights`. Even a single
missing or nonpositive building potential selects the area weights for all its
OSM destinations. The day draw then treats these weights as relative attraction
and imposes no integer cap. The separate register keeps role holders' existing
institutional locations and fills residual quotas within the permitted radius.
Consequently unrealistic day assignments can also determine which places
remain available in the register. The archive is an input to this check, not
evidence of a successful run of the later register.

## Scope of the review

The geometric checks cover all modelled targets. Name screening is a triage
step. The 91 flagged rows include geographic overlaps, names to review and
selected controls. Several reasons can apply to the same point. Names such as
Krippe and Hort do not establish the age range of a whole complex. Review
service type, reference year, operator and age-specific capacity before changing
child destinations. Keep separate buildings of one provider linked to one
documented capacity. None of the childcare input weights or age rules was
changed by this audit.
