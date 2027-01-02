# Text and figure style

The rules for every text and figure that the README and the model handbook show to readers. Everything in the
repository is in English.

## Text

- Order: what is built and where; purpose and method; results; conclusion with its condition.
- Complete, connected sentences of about 18 words on average (10 to 27). Typical connectors: However, Therefore, Thus,
  In addition, Since, As a result, Due to, Subsequently, In total, Consequently, whereas.
- "We" in the past tense (we carried out, assumed, developed, used) or the passive (were modeled as, are based on).
- Careful verbs for results: indicate, show, could be reduced. Limits are stated openly.
- US spelling: modeling, center, kilometers, traveling.
- Headings are short noun phrases: "Commuting between municipalities", not "Wolfsburg pulls the commuters".
- Captions are noun phrases, plus an optional reading aid: "Figure 5. Battery-electric cars at the homes of their owners.
  The larger the dot, the more of these cars per square kilometer." The text refers to the figure: "Figure 4 shows ...".
- Numbers: "60 %" with a space, "1 - 5 %", "around 22,000 km", "in total".
- Terms: agent-based transport model, synthetic population, travel survey, household cars, trip purpose, in-commuters.
- Never: slogans, one-line punches, advertising words, direct address of the reader, rhetorical contrasts ("not X, but Y").
- A number is never typed into a text of the handbook; it is bound to its source (`docs/codebase/notes/model-handbook.md`,
  "A number").

## Figures

The drawing kit is `braunschweig/analysis/readme_showcase/svgkit.py`. Colors by meaning:

| Name | Value | Meaning |
|---|---|---|
| BACKGROUND, PANEL, LINE | #070b16, #0e1630, #27335a | panel, strip under a figure or land on a map, hairlines |
| TEXT, MUTED | #eef1f8, #98a3bd | values and names; axes and notes |
| HOME, WORK, EDUCATION, OUT | #ffab3d, #3fb2ff, #7dea7a, #ff5fa8 | at home, at work, in education, other activity |
| DRIVING, OUTSIDE | #f4f1e6, #8b7dff | traffic; everything outside the region (external traffic, residents who are out of the region) |
| CENSUS, NETWORK | #22ebff, #8b7dff | census cells; the neural network of cleancensus and its estimate for 2025, in the violet of the figures there. NETWORK and OUTSIDE never stand in one figure |

- Typeface Barlow (weights 300 to 500), text as outlines. 24 units for axes and notes, 28 for values, at a width of 1280 units.
- Words in all figures: At home, At work, In education, Other activity, Out of region, Traveling.
- Every person belongs to one group: if a figure leaves a group out, the text says so and gives its share.
- Trips are counted without the records of the mode `outside` (written by the scenario cutter for the way beyond the border),
  as in the dashboard.
- Labels are short noun phrases, units in brackets ("Share of household cars [%]"), maps with scale bar, north arrow and
  place names.
- Two layouts per figure (wide, phone). With `prefers-reduced-motion` a figure shows one complete still. A browser starts the
  animation of an SVG image when the reader scrolls to it, so a loop may start empty.
- The design guide used for the revision of the figures is [unslop](https://github.com/heydamir/unslop) (Damir Sokolovsky,
  CC BY 4.0). It is named where it was used.

## Embedding

The handbook embeds the files in `docs/assets/readme/` without a copy. The numbers they show are in
`docs/assets/readme/facts.json`.
