# ADR-0284 · 2026-12-22 · The README shows pictures drawn by code from one finished run

- **Status:** active
- **Who decided what:** the owner asked on 2026-12-22 for an animated README that impresses at first sight. The implementing
  session (Claude) chose the pictures, the formats and the rules below. On 2026-12-23 the owner chose the dark neon style, kept
  all animations and asked for texts in the style of scientific papers.
- **Amended on 2026-12-24** (owner's request, #869): rule 2 allows the figures of the household cars to come from a later draw of
  the fleet. See the end of rule 2.
- **Amended on 2026-12-30** (owner's request): the remark at these figures that their population differs, which rule 2 asked for
  until then, was deleted. The data sources at the end of the page name the run record of these figures instead.
- **Amended on 2027-01-02** (owner's request: the README should follow one thread like the one of cleancensus, i.e. what the model is, how it
  works and how to run it, and the maps of the census should contain the year 2025 with the neural network). Rule 2 allows the maps to come
  from a run up to the home, and rule 6 was replaced. See the ends of both rules.
- **Numbering:** ADR-0284 is the next free id. Checked on 2026-12-22 across all local and remote branches: `main` ends at
  ADR-0282, a local branch holds ADR-0283.
- **Related:** [ADR-0077](ADR-0077-model-registry-and-documentation-system.md) (one owner per fact),
  [ADR-0168](ADR-0168-only-main-commits-the-generated-views.md) (why branches do not redraw shared files).

## Context

The README described the model in text and tables only. A visitor could not see what the model computes. GitHub sets the limits
for anything better: it shows an SVG as a locked image (no scripts, fonts, linked files or embedded photos) and removes a
`<video>` that points into the repository.

## Decision

1. **All pictures come from code.** `braunschweig/analysis/readme_showcase` draws them into `docs/assets/readme/`. Its
   [README](../../braunschweig/analysis/readme_showcase/README.md) says what is data, what is drawn for the eye, and how to draw
   them again.
2. **One run at a time.** Every simulated number on the page comes from the run that `facts.json` names. Numbers of different
   runs are never mixed.
   *Exception since 2026-12-24:* the figures of the household cars and their sentences may come from a draw of the fleet
   alone, which has a section and a run manifest of its own (`fleet` in `facts.json`). The fleet model can be replayed without a
   simulation, so an improved fleet need not wait for the next reference run. The data sources of the page say which figures are
   based on this record, no figure combines numbers of both, and the next reference run draws all figures again.
   *Second exception since 2027-01-02:* the maps from the census to the synthetic population of 2025 come from runs that end at the home
   (`population` in `facts.json`), since the year 2025 has no simulation run yet. The README says below this figure that all other figures
   refer to the census date. The two separate figures of 2025 were removed, because the maps show their content.
3. **Two formats.** Charts are SVG files animated with CSS. The city film is an animated AVIF with a WebP still. Every picture
   has a phone layout, and a complete still for visitors who switch motion off.
4. **The text cannot drift away from the pictures.** `facts.json` records the numbers shown, except for the running counters,
   and `tests/test_readme_showcase.py` compares the sentences of the README with it.
5. **A changed production graph only warns.** Documentation check D8 reports that the two pictures drawn from the registry are
   out of date. It never fails a branch.
6. **The reference part stays.** The setup and configuration tables remain in the README, word for word, inside collapsible
   sections.
   *Replaced on 2027-01-02:* the README had grown to about 8,000 words, half of them on settings and the cache. These sections moved word for word to
   [`docs/USAGE.md`](../USAGE.md), and the detailed sections on single parts of the model with their figures to
   [`docs/HOW_IT_WORKS.md`](../HOW_IT_WORKS.md). Both pages have the names of their counterparts in cleancensus. The README keeps the short way
   and marks the old section names, so that links from outside still arrive. This short way was extended on the same day, at the owner's request,
   to a guide in six steps with an animated figure, because putting the model into operation is what a visitor needs most.

## Rejected

- **The house colours of TU Braunschweig on the background of the page:** drawn for comparison; the owner preferred the dark
  neon style.
- **Animated GIF:** 256 colours are too few for the lit city.
- **A video uploaded to GitHub:** it needs a click to play, a person has to upload it by hand, and it is not versioned with the
  code that made it.
- **Drawing the pictures in CI:** they need the output of a full run, which exists only where the run was computed.
- **Failing a branch with outdated registry pictures:** two branches that add a stage would then conflict in the same files.

## Consequences

- The pictures are simulated output of a run that is not validated. The README says so above the first picture that shows
  numbers.
- Every new version of the film stays in the git history, so it is rendered only for a new reference run or a visible
  improvement.
- The film command needs a Pillow build that writes AVIF. The locked `eqasim` environment has none.
- `.gitattributes` keeps the path data of the SVG files out of diffs and reviews.
