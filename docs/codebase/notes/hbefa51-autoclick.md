# HBEFA 5.1 auto-clicker: an ad-hoc export helper

`scripts/hbefa51_autoclick/` (issue #688). **Ad-hoc tool, not part of the model.** It replays the
clicks a person makes in the licensed HBEFA 5.1 desktop client (fill the emission-factor query
form, start it, save the CSV) from recipe files, so repeated exports need no hand work. No stage
calls it, no run depends on it, and no test drives the real client; it is kept in the repository
so the recipes behind an export are traceable and the tool is not lost with one laptop.

Why a clicker: HBEFA has no official API (help file 3.7: GUI plus CSV/Excel export only; the
client is a PySide6 front end to the INFRAS server). Scripting the server directly was not wanted.

## What it guarantees and what not

- **Checked:** before the client is touched, every recipe of a batch is validated
  (`validate_recipe`: known keys, plain output name, a check for every selection dialog; a
  dialog set with ALL or through filters needs its read-back stated in `expect_counts` or
  `expect`), and no existing export is in the way unless `--overwrite`. After
  filling, the form's own read-back ("Show EFA query inputs") must match the recipe
  (`check_inputs`): years and pollutants as sets, id counts of the selection dialogs, every
  `expect` / `expect_counts` entry. Nothing starts on a mismatch.
- **Recorded:** `<name>.query.json` next to each CSV: recipe, the read-back, the result header
  (HBEFA version, calculation parameters), timings, repository commit. File names only, no local
  paths or user names.
- **Not guaranteed:** that the client still has the same labels and layout. A new client version
  can break it; it then stops with a message, it does not guess. Compare a new export against a
  known one before relying on it. Checked once on 2026-12-18: the clicker reproduced two manual
  exports value for value (cold vehcat, 3,120 rows; hot vehcat urban, 49,350 rows; only the row
  order differs).
- **Unverified dialogs:** "Fleet filters" and "Age class fliter" (the client's own spelling) were
  never run. They are accepted only with `--dry-run`; confirm their read-back key there, then add
  them to `DIALOG_READBACK`. Excel export is not supported (the converter
  `braunschweig/emissions/hbefa51.py` reads CSV).

## Running it

Windows, HBEFA client installed and logged in (default `eqasim-data/hbefa51/client/HBEFA.exe`,
started if not running), emission-factor query form open, screen unlocked. Usage lines are in the
script's docstring; `--check` validates recipes without the client. Hands off mouse and keyboard
while the log says HANDS OFF (form filling, 1-3 min per recipe); free while it says MOUSE FREE
(server calculation, 1.5-4 min for the committed recipes).

Exports go to `eqasim-data/hbefa51/exports/` (gitignored). They are licensed HBEFA content: never
commit or pass them on (Data Registry `hbefa_emission_factors`, licensing).

## Traps the code handles (keep when changing it)

- Virtualised Qt tables also expose rows cut off at the edge; a click there can miss. Only fully
  visible rows are clicked (`_fully_visible`), one wheel notch per step.
- The "Save as CSV" dialog is a native `#32770` nested under the result window, not a top-level
  window; its file-name box is automation id 1001, never another edit field.
- Check boxes are clicked with the mouse: the UIA toggle does not fire the form's handler (hot
  emissions then never add the traffic-situation rows).
- The form is a scroll area: every control is scrolled into view before the click, and a dialog's
  title must match the button that opened it.
- A filter goes to the table with the fewest columns: the main table repeats the filter columns.
- The form keeps its state between recipes: a recipe pins every option it depends on.
- Result windows of earlier queries float over the form and catch clicks: they are minimised
  before each step. Only the window of the query just exported is closed by the tool.
- `--overwrite` sets the old CSV and `.query.json` aside as `*.previous` once the form is verified
  and puts them back if the new export fails; a failed export without an old one is deleted. A run
  killed by the watchdog cannot restore: it leaves `*.previous`, and the next run refuses to start
  until a person has restored or deleted it.
- A UIA call can block without a timeout; `--stall-seconds` ends such a run with a stack dump that
  names the step (a first batch run hung after one recipe with no clue where).
