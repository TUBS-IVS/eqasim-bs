# /// script
# requires-python = ">=3.10"
# dependencies = ["pywinauto>=0.6.8", "pyyaml>=6"]
# ///
"""Drive the HBEFA 5.1 desktop client from recipe files: fill the EF query form, run it, export the CSV.

AD-HOC TOOL. It saves clicking when HBEFA exports are repeated; it is not a pipeline stage, has no
CI test against the real client (only its pure logic is tested) and breaks whenever INFRAS changes
the client's labels or layout. Its output is checked by its own read-back (below), not trusted
blindly: compare a new export against a known one before relying on it. Status, traps and how to
extend it: docs/codebase/notes/hbefa51-autoclick.md.

This is a GUI auto-clicker for the licence holder's own client session. It does not talk to the
HBEFA server itself; it clicks exactly what a person would click, through Windows UI Automation
(the client is a PySide6 application, so every control is addressed by its visible label, never
by screen position). Windows only; the client must be installed and logged in by the user.

Usage (uv installs the two dependencies on the fly):

    uv run scripts/hbefa51_autoclick/hbefa51_autoclick.py scripts/hbefa51_autoclick/recipes/x.yml
    uv run scripts/hbefa51_autoclick/hbefa51_autoclick.py scripts/hbefa51_autoclick/recipes/*.yml
    uv run scripts/hbefa51_autoclick/hbefa51_autoclick.py <recipe> --dry-run   # fill + verify only
    uv run scripts/hbefa51_autoclick/hbefa51_autoclick.py <recipe> --check     # validate recipe, no GUI

Defaults: client eqasim-data/hbefa51/client/HBEFA.exe, output eqasim-data/hbefa51/exports/ (both
gitignored: exports are licensed HBEFA content and are never committed).

Per recipe the tool:
  0. validates every recipe of the batch before it touches the client (keys, types, a check for
     every selection dialog);
  1. sets the form (country, check boxes, drop-downs, selection dialogs) in UI order, re-reading
     the form after every check box because the form changes with them;
  2. reads back "Show EFA query inputs" and refuses to start if a check fails (years, pollutants,
     id counts of the selection dialogs, plus any `expect:` entries of the recipe);
  3. presses "Start calculation", waits for the "Query results" window (or the server's error box);
  4. presses "Export to csv", saves to <out-dir>/<name>.csv and writes <name>.query.json next to it
     (recipe, the query inputs HBEFA reported, the result header text, timestamps, repository
     commit; file names only, no local paths).

A step that hangs (an unresponsive client, a control that never appears) ends the run after
--stall-seconds with a stack dump that names the step, instead of waiting forever.

Recipe format (YAML), keys are the labels shown in the client:

    name: hbefa51_2024_cold_vehcat          # output file stem
    country: Germany
    checkboxes:
      "Select vehicle categories:": [pass. car, LCV, HGV, coach, urban bus, motorcycle]
      "Select emission categories to calculate:": [start em. (excess emissions)]
    combos:                                  # drop-downs by row label; rows of "Advanced calculation
      "Calculate using a weighted fleet composition?": "True"     # options" are expanded on demand
      "Include all aggregation columns in results:": "False"
    dialogs:                                 # button name -> what to select
      Select pollutants: ALL                 #   ALL = the dialog's select-all button
      Years: ["2024"]                        #   list = exactly these rows
      Individual traffic situations:         #   mapping = filter tables (by column), rows, a button
        filters: {area: [Urban]}
        button: Select all filtered TS
      Fleet aggregation levels: [vehcat]
    expect_counts:                           # number of ids in a read-back field; required for a
      pollutant: 47                          #   dialog set with ALL or through filters (no row
      idts: 175                              #   list in the recipe to count)
    expect:                                  # optional: exact values of the read-back query inputs
      emcat: start

The form keeps its state between recipes: pin every option a recipe depends on (check boxes,
combos incl. advanced ones), never rely on what the previous query left behind.

Selection dialogs the tool has verified end to end are listed in DIALOG_READBACK. "Fleet filters"
and "Age class fliter" (sic, the client's own spelling) were never run: they are accepted only
with --dry-run, which prints the read-back so their key can be confirmed before adding them.
Excel export is not supported (the converter reads CSV).

Mouse and keyboard: hands off while the log says HANDS OFF (form filling, 1-3 min per recipe);
free while it says MOUSE FREE (server calculation). Keep the HBEFA window open and the screen
unlocked throughout: clicks do not reach a locked desktop.
"""
from __future__ import annotations

import argparse
import ast
import datetime as dt
import faulthandler
import json
import logging
import re
import subprocess
import sys
import time
from pathlib import Path

import yaml

# pywinauto is imported where the client is first touched (Client.__init__), so the recipe
# logic can be imported and tested on any platform.

LOG = logging.getLogger("hbefa51_autoclick")
MAIN_TITLE = "HBEFA - [Query emission factors]"
FORM_CLASS = "EFQuery_SubW"
RESULT_CLASS = "QueryResult_SubW"
# Selection dialogs verified end to end -> key of their read-back in "Show EFA query inputs".
# A list spec is checked by count against this key (Years and pollutants by exact set); a
# mapping spec (filters/button) has no row list, so the recipe must state the count itself
# in expect_counts or the value in expect.
DIALOG_READBACK = {
    "Select pollutants": "pollutant",
    "Years": "yearref",
    "Individual traffic situations": "idts",
    "Gradients": "idgrad",
    "Ambient condition patterns": "idpatternambientcond",
    "Fleet aggregation levels": "agglevel_fleet",
}
# Dialogs present in the client but never run by this tool (labels as the client spells them).
UNVERIFIED_DIALOGS = ("Fleet filters", "Age class fliter")
DIALOG_LOAD_SECONDS = 600  # longest wait for a selection dialog to open (select_in_dialog)
RECIPE_KEYS = {"name", "country", "checkboxes", "combos", "dialogs", "expect_counts", "expect"}
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CLIENT = REPO_ROOT / "eqasim-data" / "hbefa51" / "client" / "HBEFA.exe"
DEFAULT_OUT_DIR = REPO_ROOT / "eqasim-data" / "hbefa51" / "exports"


class AutoclickError(RuntimeError):
    """A step could not be completed; the message says which and what the client showed."""


# --------------------------------------------------------------------------- session


class Client:
    """One running HBEFA client process and its EF query form."""

    def __init__(self, pid: int):
        from pywinauto import Desktop  # Windows only; see the import note at the top

        self.pid = pid
        self.desk = Desktop(backend="uia")

    # windows -----------------------------------------------------------------
    def top_windows(self):
        return self.desk.windows(process=self.pid)

    def main(self):
        win = self.desk.window(title=MAIN_TITLE, process=self.pid)
        if not win.exists(timeout=5):
            raise AutoclickError(
                f"No window titled {MAIN_TITLE!r}: open 'Emission factors > Query emission factors' in the client first."
            )
        return win

    def form(self):
        forms = [w for w in self.main().wrapper_object().descendants(control_type="Window")
                 if w.element_info.class_name == FORM_CLASS]
        if not forms:
            raise AutoclickError("The EF query form is not open in the client.")
        return forms[0]

    def wait_new_top_window(self, before: set, timeout: float, classes: tuple | None = None):
        t0 = time.time()
        while time.time() - t0 < timeout:
            for w in self.top_windows():
                if w.handle in before:
                    continue
                if classes is None or w.element_info.class_name in classes:
                    return w
            time.sleep(0.25)
        return None

    def close_message_boxes(self) -> list[str]:
        texts = []
        for w in self.top_windows():
            if w.element_info.class_name == "MessageBox":
                texts.append(_message_text(w))
                _button(w, "OK").click_input()
        return texts

    # form controls -----------------------------------------------------------
    def labelled_group(self, label: str):
        """The form row (group) whose QLabel reads `label`; re-resolved on every call."""
        for text in self.form().descendants(control_type="Text"):
            if text.element_info.name == label:
                return text.parent()
        raise AutoclickError(f"Form has no row labelled {label!r} (the form changes with the check boxes).")

    def click_form(self, ctrl) -> None:
        """Click a form control after scrolling it fully into the form's visible area.

        The form is a scroll area; when it grows (advanced options expanded, traffic-situation
        rows added) controls move out of view, and a click at their reported position lands on
        whatever is there instead (seen: 'Select pollutants' opened 'Additional units')."""
        viewports = [g for g in self.form().descendants(control_type="Group")
                     if g.element_info.automation_id.endswith("qt_scrollarea_viewport")]
        if viewports:
            viewport = viewports[0]
            for _ in range(60):
                r, v = ctrl.rectangle(), viewport.rectangle()
                if r.top >= v.top and r.bottom <= v.bottom:
                    break
                viewport.wheel_mouse_input(wheel_dist=2 if r.top < v.top else -2)
                time.sleep(0.2)
            else:
                raise AutoclickError(f"Could not scroll {ctrl.element_info.name!r} into view.")
        ctrl.click_input()

    def form_button(self, name: str):
        for b in self.form().descendants(control_type="Button"):
            if b.element_info.name == name:
                return b
        raise AutoclickError(f"Form has no button {name!r} (the form changes with the check boxes).")


def _button(win, name: str):
    for b in win.descendants(control_type="Button"):
        if b.element_info.name == name:
            return b
    raise AutoclickError(f"Window {win.window_text()!r} has no button {name!r}.")


def _message_text(win) -> str:
    texts = [t.element_info.name for t in win.descendants(control_type="Text")]
    return "\n".join(t for t in texts if t)


def find_pid() -> int | None:
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq HBEFA.exe", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True).stdout
    for line in out.splitlines():
        parts = [p.strip('"') for p in line.split('","')]
        if len(parts) > 1 and parts[0].lower() == "hbefa.exe":
            return int(parts[1])
    return None


def get_client(exe: Path, login_timeout: float) -> Client:
    pid = find_pid()
    if pid is None:
        if not exe.exists():
            raise AutoclickError(f"HBEFA client not running and not found at {exe}.")
        LOG.info("Starting %s (login uses the client's own hbuser.txt)", exe)
        subprocess.Popen([str(exe)], cwd=str(exe.parent))
        t0 = time.time()
        while time.time() - t0 < login_timeout and pid is None:
            time.sleep(2)
            pid = find_pid()
    if pid is None:
        raise AutoclickError("HBEFA client did not start.")
    client = Client(pid)
    t0 = time.time()
    while time.time() - t0 < login_timeout:
        if client.desk.window(title=MAIN_TITLE, process=pid).exists(timeout=1):
            return client
        # The client opens on its start page; open the EF query form via the menu.
        main = client.desk.window(title_re=r"HBEFA.*", class_name="HBMainWindow", process=pid)
        if main.exists(timeout=1):
            try:
                main.child_window(title="Emission factors", control_type="MenuItem").click_input()
                time.sleep(1)
                item = client.desk.window(process=pid, control_type="Menu").child_window(
                    title_re=r"Query emission factors.*", control_type="MenuItem")
                item.click_input()
            except Exception:  # menu not ready yet (login still running)
                pass
        time.sleep(2)
    raise AutoclickError("The EF query form did not open; open it by hand and rerun.")


# --------------------------------------------------------------------------- form steps


def set_country(client: Client, country: str) -> None:
    combo = [c for c in client.labelled_group("Select country:").children() if c.element_info.control_type == "ComboBox"][0]
    set_combo(combo, country)


def set_combo(combo, value: str) -> None:
    if combo.selected_text() == value:
        return
    try:
        combo.select(value)
    except Exception as exc:
        raise AutoclickError(f"Drop-down has no entry {value!r} ({exc}).") from exc
    time.sleep(0.5)
    if combo.selected_text() != value:
        raise AutoclickError(f"Drop-down shows {combo.selected_text()!r} after selecting {value!r}.")


def set_checkboxes(client: Client, label: str, wanted: list[str]) -> None:
    group = client.labelled_group(label)
    boxes = {c.element_info.name: c for c in group.children() if c.element_info.control_type == "CheckBox"}
    unknown = set(wanted) - set(boxes)
    if unknown:
        raise AutoclickError(f"{label} has no check box {sorted(unknown)}; available: {sorted(boxes)}")
    # 'all' is a convenience toggle; set it first, then each box explicitly.
    order = (["all"] if "all" in boxes else []) + [n for n in boxes if n != "all"]
    for name in order:
        box = client.labelled_group(label)  # re-resolve: toggling can rebuild the row
        box = {c.element_info.name: c for c in box.children() if c.element_info.control_type == "CheckBox"}[name]
        want = name in wanted
        if bool(box.get_toggle_state()) != want:
            # A real mouse click, not the UIA toggle pattern: the form adds/removes rows
            # (e.g. traffic situations for hot emissions) only on a click, and a toggled box
            # leaves the form in a state the user never sees.
            client.click_form(box)
            time.sleep(1.0)
    group = client.labelled_group(label)
    state = {c.element_info.name: bool(c.get_toggle_state()) for c in group.children()
             if c.element_info.control_type == "CheckBox"}
    wrong = [n for n, on in state.items() if n != "all" and on != (n in wanted)]
    if wrong:
        raise AutoclickError(f"{label}: check boxes {wrong} did not take the wanted state.")


def expand_advanced_options(client: Client) -> bool:
    """Open the collapsible 'Advanced calculation options' section; True if it was closed.

    Its toggle state is inverted (1 = collapsed), so the section is detected by its rows, not
    by the toggle state."""
    toggles = [c for c in client.form().descendants(control_type="CheckBox")
               if c.element_info.name.startswith("Advanced calculation options")]
    if not toggles:
        return False
    client.click_form(toggles[0])
    time.sleep(1.0)
    return True


def set_form_combo(client: Client, label: str, value: str) -> None:
    try:
        group = client.labelled_group(label)
    except AutoclickError:
        # Rows of the advanced section exist only while it is expanded.
        if not expand_advanced_options(client):
            raise
        try:
            group = client.labelled_group(label)
        except AutoclickError:
            expand_advanced_options(client)  # it was open and the click closed it: reopen
            group = client.labelled_group(label)
    combos = [c for c in group.children() if c.element_info.control_type == "ComboBox"]
    if not combos:
        raise AutoclickError(f"Row {label!r} has no drop-down.")
    set_combo(combos[0], value)


def select_in_dialog(client: Client, button: str, spec) -> None:
    """Open the selection dialog behind `button`, apply `spec`, accept.

    `spec` is one of
      "ALL"                       -> press the dialog's select-all button;
      [row, row, ...]             -> select exactly these rows (in any table of the dialog);
      {filters: {header: [rows]},  -> e.g. the individual-traffic-situation dialog: select rows in
       rows: [...],                   the filter table that has column `header`, then optionally
       button: "..."}                 rows of the main table, then press a named button
                                      ("Select all filtered TS").
    """
    before = {w.handle for w in client.top_windows()}
    clear_the_view(client)
    client.click_form(client.form_button(button))
    # Large dialogs (individual traffic situations) take more than a minute to load.
    dlg = client.wait_new_top_window(before, timeout=DIALOG_LOAD_SECONDS, classes=("Dialog", "QDialog"))
    if dlg is None:
        raise AutoclickError(f"Dialog behind {button!r} did not open.")
    if not _dialog_matches(button, dlg.window_text()):
        title = dlg.window_text()
        _button(dlg, "Close window").click_input()
        raise AutoclickError(f"Clicking {button!r} opened {title!r}: the click hit another control.")
    time.sleep(1.0)
    try:
        _apply_dialog_spec(dlg, button, spec)
    except AutoclickError:
        _button(dlg, "Close window").click_input()
        raise
    _button(dlg, "Accept selection and close window").click_input()
    time.sleep(1.0)
    for text in client.close_message_boxes():
        raise AutoclickError(f"Dialog {button!r} answered: {text}")


def _dialog_matches(button: str, title: str) -> bool:
    """True if the dialog title names what the button is about ('Years' -> 'Select years',
    'Fleet aggregation levels' -> 'Select fleet aggregation level of results')."""
    words = [w.lower().rstrip("s") for w in button.split() if len(w) > 3 and w.lower() != "select"]
    return any(w in title.lower() for w in words)


def _apply_dialog_spec(dlg, button: str, spec) -> None:
    buttons = [b.element_info.name for b in dlg.descendants(control_type="Button")]
    tables = [t for t in dlg.descendants() if t.element_info.class_name == "HBDataFrameView"]
    if spec == "ALL":
        name = next((b for b in buttons if b.startswith("Select all") and "within" not in b
                     and "filtered" not in b), None)
        if name is None:
            raise AutoclickError(f"Dialog {button!r} has no select-all button.")
        _button(dlg, name).click_input()
        return
    if isinstance(spec, list):
        spec = {"rows": spec}
    if not isinstance(spec, dict) or set(spec) - {"filters", "rows", "button"}:
        raise AutoclickError(f"Dialog {button!r}: recipe value must be ALL, a list or a mapping "
                             f"with filters/rows/button, got {spec!r}.")
    if "Clear filters" in buttons:
        _button(dlg, "Clear filters").click_input()
        time.sleep(0.5)
    deselect = next((b for b in buttons if b.startswith("Deselect all")), None)
    if deselect:
        _button(dlg, deselect).click_input()
        time.sleep(0.5)
    for header, values in (spec.get("filters") or {}).items():
        table = _table_with_header(tables, header)
        if table is None:
            raise AutoclickError(f"Dialog {button!r} has no table with column {header!r}.")
        _select_rows(button, [table], [str(v) for v in values])
        time.sleep(1.0)  # the dialog refilters the main table
    if spec.get("rows"):
        _select_rows(button, tables, [str(v) for v in spec["rows"]])
    if spec.get("button"):
        if spec["button"] not in buttons:
            raise AutoclickError(f"Dialog {button!r} has no button {spec['button']!r}; it has {buttons}.")
        _button(dlg, spec["button"]).click_input()
        time.sleep(1.0)


def _table_with_header(tables, header: str):
    """The filter table with column `header`: the one with the FEWEST columns, because the main
    table repeats the filter columns (the TS table also has 'area', 'roadtype', ...)."""
    matches = []
    for t in tables:
        names = [h.element_info.name for h in t.children(control_type="Header")]
        if header in names:
            matches.append((len(names), t))
    return min(matches, key=lambda m: m[0])[1] if matches else None


def _select_rows(button: str, tables, values: list[str]) -> None:
    """Click the first row, ctrl-click the rest (per table), scrolling each into full view."""
    clicked_in: set = set()
    for value in values:
        table, cell = _scroll_to(tables, value)
        if cell is None:
            raise AutoclickError(f"Dialog {button!r}: no row {value!r}.")
        key = table.element_info.runtime_id
        cell.click_input(pressed="control" if key in clicked_in else "")
        clicked_in.add(key)
        time.sleep(0.25)


def _cells(table) -> dict:
    return {c.element_info.name: c for c in table.children(control_type="DataItem")}


def _fully_visible(table, cell) -> bool:
    """True if the cell lies inside the table's viewport below the header row.

    A virtualised Qt table also exposes rows that are cut off at the bottom edge; a click
    there can miss the row (seen: one of 26 ambient patterns silently not selected).
    """
    t, c = table.rectangle(), cell.rectangle()
    # Only the horizontal header row counts; some tables also have a vertical row header
    # spanning the full height, which must not be read as "header ends at the bottom".
    headers = [h.rectangle().bottom for h in table.children(control_type="Header")
               if h.rectangle().top <= t.top + 5 and h.rectangle().height() < t.height() / 2]
    top = max(headers) if headers else t.top
    return c.top >= top and c.bottom <= t.bottom - 2 and c.height() > 0


def _scroll_to(tables, value: str):
    """Find the cell `value` in one of the (virtualised) tables, scrolling until it is fully visible."""
    for table in tables:
        table.wheel_mouse_input(wheel_dist=200)  # to the top
        time.sleep(0.3)
        last = None
        for _ in range(400):
            cells = _cells(table)
            if value in cells and _fully_visible(table, cells[value]):
                return table, cells[value]
            names = tuple(cells)
            if names == last:  # bottom reached
                break
            last = names
            # One notch (Qt: 3 rows) per step: tables with tall rows show only ~3 rows,
            # a larger step would skip rows.
            table.wheel_mouse_input(wheel_dist=-1)
            time.sleep(0.15)
    return None, None


# --------------------------------------------------------------------------- run


def validate_recipe(recipe, dry_run: bool = False) -> list[str]:
    """Problems that make a recipe unsafe to run, found before the client is touched.

    A recipe passes if every key is known, the name is a plain file stem, and every selection
    dialog it sets is checked after filling: through DIALOG_READBACK (a list spec) or through an
    expect/expect_counts entry on the dialog's read-back key (a filter spec). Unverified dialogs
    pass only in a dry run, whose printed read-back is how they get verified."""
    if not isinstance(recipe, dict):
        return [f"recipe must be a mapping, got {type(recipe).__name__}"]
    problems = []
    unknown = set(recipe) - RECIPE_KEYS
    if unknown:
        problems.append(f"unknown keys {sorted(unknown)} (allowed: {sorted(RECIPE_KEYS)})")
    name = recipe.get("name")
    if not isinstance(name, str) or not NAME_PATTERN.match(name):
        problems.append(f"name {name!r} must be a plain file stem (letters, digits, _ . -)")
    for key in ("checkboxes", "combos", "dialogs", "expect_counts", "expect"):
        if key in recipe and not isinstance(recipe[key], dict):
            problems.append(f"{key} must be a mapping")
    if problems:
        return problems
    for label, wanted in (recipe.get("checkboxes") or {}).items():
        if not isinstance(wanted, list) or not wanted:
            problems.append(f"check boxes {label!r} must be a non-empty list")
    if "country" in recipe and not isinstance(recipe["country"], str):
        problems.append(f"country must be a text, got {recipe['country']!r}")
    for label, value in (recipe.get("combos") or {}).items():
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            problems.append(f"drop-down {label!r} must be a quoted text, got {value!r}")
    checked_keys = set(recipe.get("expect_counts") or {}) | set(recipe.get("expect") or {})
    for button, spec in (recipe.get("dialogs") or {}).items():
        if button in UNVERIFIED_DIALOGS:
            if not dry_run:
                problems.append(f"dialog {button!r} was never verified: run --dry-run, confirm its key in "
                                f"the printed query inputs, then add it to DIALOG_READBACK")
            continue
        if button not in DIALOG_READBACK:
            problems.append(f"unknown dialog {button!r} (known: {sorted(DIALOG_READBACK)})")
            continue
        if isinstance(spec, list):
            if not spec:
                problems.append(f"dialog {button!r}: empty list (a zero read-back would pass unnoticed)")
            continue
        if spec == "ALL" or (isinstance(spec, dict) and not set(spec) - {"filters", "rows", "button"}):
            # No row list to count: the recipe states what the selection must read back.
            if DIALOG_READBACK[button] not in checked_keys:
                problems.append(f"dialog {button!r} is set through ALL or filters: state the result in "
                                f"expect_counts or expect under {DIALOG_READBACK[button]!r}")
            continue
        problems.append(f"dialog {button!r}: value must be ALL, a list or a mapping with "
                        f"filters/rows/button, got {spec!r}")
    for key, count in (recipe.get("expect_counts") or {}).items():
        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            problems.append(f"expect_counts {key!r} must be a positive integer, got {count!r}")
    return problems


def export_metadata(recipe_path: Path, recipe: dict, inputs: dict, info: dict, target: Path) -> dict:
    """What <name>.query.json records: file names relative to the repository, never local paths,
    so the file can travel with the export without carrying user or machine names."""
    recipe_path = recipe_path.resolve()
    try:
        recipe_file = recipe_path.relative_to(REPO_ROOT).as_posix()
    except ValueError:
        recipe_file = recipe_path.name
    return {"tool": f"scripts/hbefa51_autoclick/{Path(__file__).name}", "repository_commit": _git_commit(),
            "recipe_file": recipe_file, "recipe": recipe, "query_inputs": inputs, **info,
            "exported": dt.datetime.now().isoformat(timespec="seconds"), "csv": target.name}


def _git_commit() -> str:
    """Commit of the repository the tool runs from, with '+dirty' for local changes; 'unknown' without git."""
    try:
        commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True,
                                text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "--", "scripts/hbefa51_autoclick"],
                               cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return commit + ("+dirty" if dirty else "")


def arm_watchdog(seconds: float, step: str) -> None:
    """End the process with a stack dump if `step` is not done within `seconds`.

    UI Automation calls can block without a timeout when the client stops responding (one batch
    run hung after its first recipe and gave no clue where). The dump names the blocking call."""
    LOG.info("  step: %s", step)
    faulthandler.cancel_dump_traceback_later()
    faulthandler.dump_traceback_later(seconds, exit=True)


def disarm_watchdog() -> None:
    faulthandler.cancel_dump_traceback_later()


def read_query_inputs(client: Client) -> dict:
    client.close_message_boxes()
    before = {w.handle for w in client.top_windows()}
    client.click_form(client.form_button("Show EFA query inputs"))
    box = client.wait_new_top_window(before, timeout=30, classes=("MessageBox",))
    if box is None:
        raise AutoclickError("'Show EFA query inputs' showed nothing.")
    text = _message_text(box)
    _button(box, "OK").click_input()
    if not text.startswith("{"):
        raise AutoclickError(f"Form is not complete: {text}")
    return ast.literal_eval(text)


def check_inputs(recipe: dict, inputs: dict) -> list[str]:
    problems = []
    dialogs = recipe.get("dialogs", {})
    if isinstance(dialogs.get("Years"), list):
        want = {str(y) for y in dialogs["Years"]}
        got = set(_as_set(inputs.get("yearref", "")))
        if want != got:
            problems.append(f"yearref {sorted(got)} != recipe {sorted(want)}")
    if isinstance(dialogs.get("Select pollutants"), list):
        want = {str(p) for p in dialogs["Select pollutants"]}
        got = set(_as_set(inputs.get("pollutant", "")))
        if want != got:
            problems.append(f"pollutant {sorted(got)} != recipe {sorted(want)}")
    # Dialogs whose read-back is a list of ids: at least the count must match the recipe.
    for button, key in DIALOG_READBACK.items():
        values = dialogs.get(button)
        if button not in ("Years", "Select pollutants") and isinstance(values, list):
            got = [v for v in str(inputs.get(key, "")).split(",") if v]
            if len(got) != len(values):
                problems.append(f"{key} has {len(got)} entries, recipe selects {len(values)} in {button!r}")
    # Selections made through filters have no row list in the recipe: state their size.
    for key, count in (recipe.get("expect_counts") or {}).items():
        got = [v for v in str(inputs.get(key, "")).split(",") if v]
        if len(got) != int(count):
            problems.append(f"{key} has {len(got)} entries, recipe expects {count}")
    for key, value in (recipe.get("expect") or {}).items():
        if _as_set(inputs.get(key)) != _as_set(value):
            problems.append(f"{key} = {inputs.get(key)!r}, recipe expects {value!r}")
    return problems


def _as_set(value) -> frozenset:
    """A read-back value as a set of its comma-separated items: id lists may come in any order."""
    return frozenset(v.strip() for v in str(value).split(","))


def clear_the_view(client: Client) -> None:
    """Minimise open result windows: they float over the form and would catch the clicks."""
    for w in client.top_windows():
        if w.element_info.class_name == RESULT_CLASS:
            w.minimize()
    main = client.main().wrapper_object()
    if main.is_minimized():  # never un-maximise a window the user arranged
        main.restore()
    main.set_focus()
    time.sleep(0.5)


def fill_form(client: Client, recipe: dict, stall_seconds: float) -> dict:
    LOG.warning("  HANDS OFF mouse and keyboard: filling the form")
    arm_watchdog(stall_seconds, "clear the view")
    client.close_message_boxes()
    clear_the_view(client)
    if "country" in recipe:
        arm_watchdog(stall_seconds, f"country {recipe['country']}")
        set_country(client, recipe["country"])
    for label, wanted in (recipe.get("checkboxes") or {}).items():
        arm_watchdog(stall_seconds, f"check boxes {label}")
        set_checkboxes(client, label, list(wanted))
    for label, value in (recipe.get("combos") or {}).items():
        arm_watchdog(stall_seconds, f"drop-down {label} = {value}")
        set_form_combo(client, label, str(value))
    for button, values in (recipe.get("dialogs") or {}).items():
        arm_watchdog(stall_seconds, f"dialog {button} -> "
                     + (f"{len(values)} rows" if isinstance(values, list) else str(values)))
        select_in_dialog(client, button, values)
    arm_watchdog(stall_seconds, "calculation name and read-back")
    name_box = [c for c in client.labelled_group("Enter (optional) calculation name:").children()
                if c.element_info.control_type == "Edit"]
    if name_box:
        name_box[0].set_edit_text(recipe["name"])
    inputs = read_query_inputs(client)
    problems = check_inputs(recipe, inputs)
    if problems:
        raise AutoclickError("Query inputs do not match the recipe: " + "; ".join(problems))
    return inputs


def wait_save_dialog(result, timeout: float = 120):
    """The 'Save as CSV' dialog: a native #32770 window nested UNDER the result window in UIA,
    not a top-level window of the process (searching top-level windows misses it)."""
    t0 = time.time()
    while time.time() - t0 < timeout:
        for w in result.descendants(control_type="Window"):
            if w.element_info.class_name == "#32770":
                return w
        time.sleep(0.5)
    raise AutoclickError("Save dialog did not open.")


def save_via_dialog(dlg, target: Path) -> None:
    """Fill the Windows save dialog's file-name box with `target` and press Save.

    The dialog builds its controls after its window appears, so wait for the file-name box
    (automation id 1001) itself; never fall back to another edit field (the search box would
    take the path and Save would store the file under a default name somewhere else).
    """
    box = None
    for _ in range(60):
        boxes = [e for e in dlg.descendants(control_type="Edit") if e.element_info.automation_id == "1001"]
        if boxes:
            box = boxes[0]
            break
        time.sleep(0.5)
    if box is None:
        raise AutoclickError("Save dialog has no file-name box (automation id 1001); nothing saved.")
    for _ in range(3):
        box.set_edit_text(str(target))
        time.sleep(0.4)
        if box.get_value() == str(target):
            break
    else:
        raise AutoclickError(f"File-name box reads {box.get_value()!r}, not {str(target)!r}; nothing saved.")
    save = [b for b in dlg.descendants(control_type="Button") if b.element_info.automation_id == "1"]
    if not save:
        raise AutoclickError("Save dialog has no Save button (automation id 1).")
    save[0].invoke()


def run_and_export(client: Client, recipe: dict, target: Path, timeout: float, stall_seconds: float) -> dict:
    # The calculation wait has its own timeout; the watchdog only catches a blocked call in it.
    arm_watchdog(timeout + stall_seconds, "start calculation and wait for the result")
    before = {w.handle for w in client.top_windows()}
    started = dt.datetime.now().isoformat(timespec="seconds")
    client.click_form(client.form_button("Start calculation"))
    LOG.warning("  MOUSE FREE: server is calculating (keep the HBEFA window open, screen unlocked)")
    t0 = time.time()
    result = None
    while time.time() - t0 < timeout:
        for w in client.top_windows():
            if w.handle in before:
                continue
            cls = w.element_info.class_name
            if cls == RESULT_CLASS:
                result = w
            elif cls == "MessageBox":
                text = _message_text(w)
                _button(w, "OK").click_input()
                raise AutoclickError(f"Server answered: {text}")
        if result is not None:
            break
        time.sleep(2)
    if result is None:
        raise AutoclickError(f"No result after {timeout:.0f} s.")
    seconds = round(time.time() - t0)
    LOG.info("  result after %d s", seconds)
    time.sleep(2)
    header = [t.element_info.name for t in result.descendants(control_type="Text") if t.element_info.name]

    arm_watchdog(stall_seconds, "export to csv")
    _button(result, "Export to csv").invoke()
    save_via_dialog(wait_save_dialog(result), target)
    t1 = time.time()
    while not (target.exists() and target.stat().st_size > 0):
        if time.time() - t1 > 120:
            raise AutoclickError(f"Save was pressed but {target} did not appear within 120 s.")
        time.sleep(0.5)
    size = -1
    while target.stat().st_size != size:  # wait until the client stops writing
        size = target.stat().st_size
        time.sleep(2)
    arm_watchdog(stall_seconds, "close the result window")
    result.close()
    return {"started": started, "seconds_to_result": seconds, "result_header": header, "bytes": size}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("recipes", nargs="+", type=Path)
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="default: eqasim-data/hbefa51/exports/ (gitignored)")
    ap.add_argument("--client", type=Path, default=DEFAULT_CLIENT, help="HBEFA.exe, started if not running")
    ap.add_argument("--dry-run", action="store_true", help="fill the form and verify, do not start")
    ap.add_argument("--check", action="store_true", help="only validate the recipes; never touches the client")
    ap.add_argument("--overwrite", action="store_true",
                    help="replace an existing <name>.csv (removed only once the form is verified)")
    ap.add_argument("--timeout", type=float, default=3600, help="seconds to wait for one result")
    ap.add_argument("--stall-seconds", type=float, default=900,
                    help="end the run with a stack dump if one step blocks this long (default 900: "
                         "a selection dialog can take over 60 s to load, waits for it are capped at 600 s)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")

    # Validate the whole batch first: a broken third recipe must not surface after an hour of clicking.
    recipes, invalid = [], 0
    for path in args.recipes:
        try:
            recipe = yaml.safe_load(path.read_text(encoding="utf-8"))
        except (OSError, yaml.YAMLError) as exc:
            recipe, problems = None, [f"cannot read: {exc}"]
        else:
            problems = validate_recipe(recipe, dry_run=args.dry_run)
        for problem in problems:
            LOG.error("%s: %s", path.name, problem)
        invalid += bool(problems)
        recipes.append((path, recipe))
    names = [r["name"] for _, r in recipes if isinstance(r, dict) and "name" in r]
    if len(names) != len(set(names)):
        LOG.error("Two recipes share an output name: %s", sorted(n for n in set(names) if names.count(n) > 1))
        invalid += 1
    if args.stall_seconds <= DIALOG_LOAD_SECONDS:
        LOG.error("--stall-seconds must exceed %d s (a selection dialog may take that long to load).",
                  DIALOG_LOAD_SECONDS)
        invalid += 1
    for _, recipe in recipes:
        if args.dry_run or not isinstance(recipe, dict):
            continue
        csv = args.out_dir / f"{recipe.get('name')}.csv"
        if csv.exists() and not args.overwrite:
            LOG.error("%s exists in the output folder (use --overwrite).", csv.name)
            invalid += 1
        # Left by a run that was killed (watchdog, Ctrl+C) after setting the old export aside:
        # a new set-aside would overwrite it, so a person decides first.
        for leftover in (csv.with_name(csv.name + ".previous"), csv.with_name(csv.stem + ".query.json.previous")):
            if leftover.exists():
                LOG.error("%s is left from an aborted run: restore it or delete it, then rerun.", leftover.name)
                invalid += 1
    if invalid:
        LOG.error("%d problems in %d recipes; nothing was run.", invalid, len(recipes))
        return 2
    if args.check:
        LOG.info("%d recipes valid.", len(recipes))
        return 0

    arm_watchdog(args.stall_seconds + 180, "start the client and open the query form")
    try:
        client = get_client(args.client, login_timeout=180)
    finally:
        disarm_watchdog()
    args.out_dir.mkdir(parents=True, exist_ok=True)
    failures = 0
    for path, recipe in recipes:
        target = (args.out_dir / f"{recipe['name']}.csv").resolve()
        LOG.info("%s -> %s", path.name, target.name)
        previous, exporting, done = [], False, False
        try:
            inputs = fill_form(client, recipe, args.stall_seconds)
            LOG.info("  query inputs verified (%d pollutants, years %s, emcat %s)",
                     len(str(inputs.get("pollutant", "")).split(",")), inputs.get("yearref"), inputs.get("emcat"))
            if args.dry_run:
                print(json.dumps(inputs, indent=1, ensure_ascii=False))
                continue
            # --overwrite: set the old export aside only now (a failed form leaves it untouched),
            # and restore it below if the new one does not arrive.
            previous = _set_aside(target)
            exporting = True
            info = run_and_export(client, recipe, target, args.timeout, args.stall_seconds)
            meta = export_metadata(path, recipe, inputs, info, target)
            target.with_suffix(".query.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
            done = True
            while previous:
                previous.pop().unlink(missing_ok=True)
            LOG.info("  wrote %s (%d bytes)", target.name, info["bytes"])
        except AutoclickError as exc:
            failures += 1
            LOG.error("  FAILED: %s", exc)
        except Exception:
            # An unexpected error (UI Automation, file system) leaves the client in an unknown
            # state: stop the batch instead of clicking on into it.
            failures += 1
            LOG.exception("  FAILED with an unexpected error; batch stopped")
            break
        finally:
            disarm_watchdog()
            if exporting and not done:
                # Per file: what this run wrote is deleted unless an old version waits to be put back.
                for written in (target, target.with_suffix(".query.json")):
                    if written.with_name(written.name + ".previous") not in previous:
                        _discard_partial(written)
            _restore(previous, target)
    LOG.info("%d of %d recipes done", len(recipes) - failures, len(recipes))
    return 1 if failures else 0


def _set_aside(target: Path) -> list[Path]:
    """Rename an existing <name>.csv and <name>.query.json to *.previous; returns the renamed files."""
    moved = []
    for path in (target, target.with_suffix(".query.json")):
        if path.exists():
            aside = path.with_name(path.name + ".previous")
            path.replace(aside)
            moved.append(aside)
    if moved:
        LOG.info("  old export set aside as %s", ", ".join(m.name for m in moved))
    return moved


def _discard_partial(target: Path) -> None:
    """Delete a file a failed export of this run wrote, so no consumer takes it for a finished one
    (any older file of that name was set aside first, so nothing else is lost)."""
    if target.exists():
        try:
            target.unlink()
            LOG.warning("  incomplete export %s deleted", target.name)
        except OSError as exc:  # e.g. the client still holds the file open
            LOG.error("  incomplete export %s could not be deleted (%s): delete it by hand", target.name, exc)


def _restore(moved: list[Path], target: Path) -> None:
    """Put a set-aside export back after a failed run; a file that cannot be moved is reported
    and left as *.previous (the next run refuses to start until a person has decided)."""
    for aside in moved:
        original = aside.with_name(aside.name.removesuffix(".previous"))
        try:
            aside.replace(original)
            LOG.warning("  old export restored: %s", original.name)
        except OSError as exc:
            LOG.error("  could not restore %s (%s): it is still %s", original.name, exc, aside.name)


if __name__ == "__main__":
    sys.exit(main())
