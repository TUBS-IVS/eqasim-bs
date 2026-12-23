"""Replay the far commuter rule (ADR-0292, issue #357) on the cached stages of a finished population run.

Runs the real code of three stages -- the far draw of ``braunschweig.locations.synthesis.initial_primary``, the
general day absence and the commute-day state -- on the inputs the finished run left in its synpp cache. No
PopulationSim, no location choice, no MATSim. The cache is only read.

Arms:

- ``archived``: rule off, settings of the archived run. Its far set, absence and states must equal the archived
  outputs row by row, otherwise the script stops: a replay that cannot reproduce the run proves nothing about it.
- ``rule_off`` and ``rule_on``: the settings of the archived run plus ``--set``, with the rule off and on. Without
  ``--set``, ``rule_off`` is the archived arm.

Limits: the workplaces are the archived ones after the shift workplace exchange, and the university assignment is not
repeated. The absence of the far persons changes both slightly in a full run.

Outputs in ``--out-dir`` (aggregates only, no person records): ``day_by_distance.csv``, ``absence_by_cell.csv``,
``donors_without_work_leg.csv`` and ``summary.json``. Distances are routed kilometres.
"""
from __future__ import annotations

import argparse
import json
import logging
import pickle
from pathlib import Path

import pandas as pd
import yaml

from braunschweig.calibration.srv_absence import ADULT_MIN_AGE
from braunschweig.locations.synthesis import initial_primary
from braunschweig.synthesis.commute_day import state, state_stage
from braunschweig.synthesis.day_absence import absence as absence_rules
from braunschweig.synthesis.day_absence import absence_stage

logger = logging.getLogger("replay_far_commuter_day_rule")

DONORS_STAGE = "braunschweig.synthesis.commute_day.home_office_donors_stage"
#: Stage name the code asks for -> module of the archived output behind that alias.
INPUT_MODULES = {
    "synthesis.population.trips": "braunschweig.popsim.trips_stage",
    "synthesis.population.enriched": "braunschweig.popsim.enriched_adapter",
    "synthesis.population.spatial.home.locations": "braunschweig.synthesis.locations.home_cell",
    "synthesis.population.spatial.primary.locations": "braunschweig.synthesis.shift_days.workplace_exchange_stage",
    absence_stage.HOME_ZONES_STAGE: "braunschweig.synthesis.spatial.home_zones",
    DONORS_STAGE: DONORS_STAGE,
    state_stage.PLACES_STAGE: state_stage.PLACES_STAGE,
}
#: The replayed stages; their archived outputs are what the ``archived`` arm is compared with.
REPLAYED = {
    absence_stage.INITIAL_PRIMARY: initial_primary,
    state_stage.ABSENCE_STAGE: absence_stage,
    "braunschweig.synthesis.commute_day.state_stage": state_stage,
}
STATE_MODULE = "braunschweig.synthesis.commute_day.state_stage"
#: Lower bounds (km) of the reported shares, as in the MiD table W12.
SHARE_BOUNDS_KM = (50, 100, 200)


class Context:
    """synpp's configure and execute context over loaded frames.

    A key takes, in this order, the arm's value, the archived value or the default ``configure`` declares; a key
    without an archived value is collected in ``defaulted``, because the archived run may have behaved differently.
    """

    def __init__(self, stages, archived_config, overrides, path):
        self._stages, self._archived, self._overrides, self._path = stages, archived_config, overrides, Path(path)
        self._declared, self.defaulted, self.info = {}, {}, {}

    def stage(self, name, **_kwargs):
        return self._stages.get(name)

    def config(self, name, *default, **_kwargs):
        if name not in self._declared:
            if name in self._overrides:
                value = self._overrides[name]
            elif name in self._archived:
                value = self._archived[name]
            elif default:
                value = self.defaulted[name] = default[0]
            else:
                raise KeyError(f"The archived run has no value for {name}; pass it with --set")
            self._declared[name] = value
        return self._declared[name]

    def path(self):
        self._path.mkdir(parents=True, exist_ok=True)
        return str(self._path)

    def set_info(self, name, value):
        self.info[name] = value


def archived_stage(meta, module, within=None):
    """The one cache key of ``module``, searched in the dependencies of ``within`` if given."""
    keys = [key for key in (meta if within is None else within) if key.split("__")[0] == module]
    if len(keys) != 1:
        raise ValueError(f"Expected one archived output of {module}, found {len(keys)}")
    return keys[0]


def load_archive(cache):
    """``(inputs, archived outputs, archived config, cache keys)`` of the run in ``cache``."""
    meta = json.loads((cache / "pipeline.json").read_text(encoding="utf-8"))
    state_key = archived_stage(meta, STATE_MODULE)
    dependencies = set(meta[state_key]["dependencies"])
    absence_key = archived_stage(meta, state_stage.ABSENCE_STAGE, dependencies)
    dependencies |= set(meta[absence_key]["dependencies"])
    initial_key = archived_stage(meta, absence_stage.INITIAL_PRIMARY, dependencies)
    keys = {name: archived_stage(meta, module, dependencies) for name, module in INPUT_MODULES.items()}
    outputs = {absence_stage.INITIAL_PRIMARY: initial_key, state_stage.ABSENCE_STAGE: absence_key,
               STATE_MODULE: state_key}
    config = {}
    for key in outputs.values():
        for name, value in meta[key]["config"].items():
            if config.setdefault(name, value) != value:
                raise ValueError(f"The archived stages disagree about {name}")

    def load(key):
        with open(cache / f"{key}.p", "rb") as file:
            return pickle.load(file)

    return ({name: load(key) for name, key in keys.items()}, {name: load(key) for name, key in outputs.items()},
            config, {**keys, **outputs})


def run_arm(stages, initial_work, config, overrides, path):
    """Run the three stages; returns ``(outputs by stage name, settings that took a default)``."""
    results, defaulted, frames = {}, {}, dict(stages)
    for name, module in REPLAYED.items():
        context = Context(frames, config, overrides, Path(path) / name.rsplit(".", 1)[-1])
        module.configure(context)
        if module is initial_primary:
            results[name] = {"far_ids": initial_primary.far_commuters(context, initial_work)}
        else:
            results[name] = module.execute(context)
        frames[name] = results[name]
        defaulted.update(context.defaulted)
    return results, defaulted


def assert_reproduced(results, archived):
    """Stop unless the replay with the rule off equals the archived run row by row."""
    if set(results[absence_stage.INITIAL_PRIMARY]["far_ids"]) != set(archived[absence_stage.INITIAL_PRIMARY]["far_ids"]):
        raise RuntimeError("The replay draws another far set than the archived run")
    for name, part in ((state_stage.ABSENCE_STAGE, "absence"), (STATE_MODULE, "states")):
        new = results[name][part].sort_values("person_id", ignore_index=True)
        old = archived[name][part].sort_values("person_id", ignore_index=True)
        if len(new) != len(old):
            raise RuntimeError(f"{part}: {len(new)} rows in the replay, {len(old)} in the archived run")
        differing = {}
        for column in old.columns:
            same = new[column].eq(old[column]) | (new[column].isna() & old[column].isna())
            if not same.all():
                differing[column] = int((~same).sum())
        if differing:
            raise RuntimeError(f"{part}: the replay differs from the archived run, rows per column: {differing}")


def person_day(results, persons):
    """One row per person with a workplace: distance, employment and the day after both absences (``day``)."""
    frame = results[STATE_MODULE]["states"][["person_id", "commute_day_state", "reason", "assigned_distance_class",
                                             "distance_km"]]
    frame = frame.merge(results[state_stage.ABSENCE_STAGE]["absence"][["person_id", "day_absence_state"]],
                        on="person_id", validate="1:1")
    frame = frame.merge(persons[["person_id", "employment_status"]], on="person_id", validate="1:1")
    general = frame.day_absence_state.ne(absence_rules.STATE_PRESENT)
    return frame.assign(day=frame.commute_day_state.where(~general, "absent"))


def children_alone(persons, absence, far_absent):
    """Children under the age limit who are present in a household without a present adult."""
    frame = persons[["person_id", "household_id", "age"]].merge(absence[["person_id", "day_absence_state"]],
                                                              on="person_id", validate="1:1")
    present = frame.day_absence_state.eq(absence_rules.STATE_PRESENT) & ~frame.person_id.isin(far_absent)
    guarded = frame.household_id[present & (frame.age >= ADULT_MIN_AGE)]
    child = present & (frame.age < absence_rules.UNATTENDED_CHILD_AGE_LIMIT_YEARS)
    return int((child & ~frame.household_id.isin(guarded)).sum())


def summarise(results, persons, far_threshold_km):
    """Aggregates of one arm; ``far`` are the persons with a workplace beyond the threshold."""
    day = person_day(results, persons)
    absence = results[state_stage.ABSENCE_STAGE]
    travels = day[day.day.eq("at_workplace")]
    far = day[state.is_far_commute(day.distance_km, far_threshold_km)]
    far_absent = far.person_id[far.commute_day_state.eq("absent")]
    full_time = day[day.employment_status.eq("vollzeit")]
    employed = int(persons.employed.sum())
    rule = results[STATE_MODULE]["diagnostics"].get("far_no_travel")
    if rule is not None:
        # No survey counts per matching cell: some cells hold only a few MiD persons.
        matching = {key: value for key, value in rule["matching"].items() if key != "donor_pool_size_by_hard_cell"}
        uses = results[STATE_MODULE]["states"].loc[lambda s: s.person_id.isin(far.person_id), "donor_id"].value_counts()
        rule = {**rule, "matching": matching, "distinct_donors": len(uses), "most_uses_of_a_donor": int(uses.max())}
    return {
        "persons_with_workplace": len(day), "employed_residents": employed, "travellers": len(travels),
        "share_of_travellers_from_km": {str(km): float((travels.distance_km >= km).mean()) for km in SHARE_BOUNDS_KM},
        "far": {"persons": len(far), "travel": int(far.day.eq("at_workplace").sum()),
                "home": int(far.day.eq("home").sum()), "absent": int(far.day.eq("absent").sum()),
                "absent_for_distance": len(far_absent), "absent_for_distance_share": len(far_absent) / max(len(far), 1),
                "absent_for_distance_share_of_employed": len(far_absent) / employed},
        "children_without_present_adult": children_alone(persons, absence["absence"], far_absent),
        "children_without_present_adult_ignoring_far_absences": children_alone(persons, absence["absence"], []),
        "full_time_not_at_workplace_share": float(full_time.day.ne("at_workplace").mean()),
        "far_no_travel": rule,
        "absence_joint": absence["diagnostics"].get("joint"),
    }


def day_by_distance(results, persons, arm):
    day = person_day(results, persons)
    counts = pd.crosstab(day.assigned_distance_class.fillna("unknown"), day.day).reindex(
        columns=["at_workplace", "home", "absent"], fill_value=0)
    counts["persons"] = counts.sum(axis=1)
    return counts.rename_axis(columns=None).reset_index().assign(arm=arm)


def absence_by_cell(results, arm):
    diagnostics = results[state_stage.ABSENCE_STAGE]["diagnostics"]
    rows = []
    for cell, entry in (diagnostics.get("by_cell") or diagnostics["by_band"]).items():
        target = entry["reference_rate"] * entry["n"]
        households = entry["realised_household_rate"] * entry["n"]
        rows.append({"arm": arm, "cell": cell, "persons": entry["n"], "srv_rate": entry["reference_rate"],
                     "combined_rate": entry["combined_rate"], "absent_target": round(target, 1),
                     "absent_whole_households": round(households), "absent_far": entry["additional_far"],
                     "absent_left_for_others": round(target - households - entry["additional_far"], 1)})
    return pd.DataFrame(rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cache", type=Path, required=True, help="synpp cache of the finished run (read only)")
    parser.add_argument("--data-path", type=Path, required=True, help="data_path with the committed reference tables")
    parser.add_argument("--mid-dir", type=Path, required=True, help="folder with the raw MiD 2023 files")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path, required=True, help="folder for the stages' own reports")
    parser.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                        help="setting of the arms rule_off and rule_on that differs from the archived run")
    arguments = parser.parse_args(argv)
    if arguments.cache.resolve() in (arguments.out_dir.resolve(), arguments.work_dir.resolve(),
                                     *arguments.out_dir.resolve().parents, *arguments.work_dir.resolve().parents):
        raise ValueError("The output folders must lie outside the archived cache")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    changed = {key: yaml.safe_load(value) for key, value in (item.split("=", 1) for item in arguments.set)}

    stages, archived, config, keys = load_archive(arguments.cache)
    config = {**config, "data_path": str(arguments.data_path), state_stage.MID_DIR: str(arguments.mid_dir)}
    config.pop(state.KEY_FAR_NO_TRAVEL, None)
    persons = stages["synthesis.population.enriched"]
    initial_work = archived[absence_stage.INITIAL_PRIMARY]["locations"][0]
    far_threshold_km = float(config["commute_day_far_threshold_km"])

    def replay(arm, overrides):
        logger.info("Arm %s: %s", arm, overrides)
        return run_arm(stages, initial_work, config, overrides, arguments.work_dir / arm)

    # The employment cells are newer than some archived runs and on by default; such a run drew without them.
    old = {absence_stage.KEY_EMPLOYMENT_CELLS: False} if absence_stage.KEY_EMPLOYMENT_CELLS not in config else {}
    off = {state.KEY_FAR_NO_TRAVEL: False, **old}
    results, defaulted = replay("archived", off)
    assert_reproduced(results, archived)
    logger.info("The replay equals the archived run: far set, %d absence rows, %d state rows",
                len(archived[state_stage.ABSENCE_STAGE]["absence"]), len(archived[STATE_MODULE]["states"]))
    arms = {"archived": results}
    if changed:
        arms["rule_off"], _ = replay("rule_off", {**off, **changed})
    arms["rule_on"], defaulted_on = replay("rule_on", {**off, **changed, state.KEY_FAR_NO_TRAVEL: True})

    donors = stages[DONORS_STAGE][0]
    cells = ["has_active_escort", "has_children_u14", "has_car"]
    arguments.out_dir.mkdir(parents=True, exist_ok=True)
    donors[~donors.has_work_leg.fillna(True).astype(bool)].groupby(cells).size().rename("donors").reset_index().to_csv(
        arguments.out_dir / "donors_without_work_leg.csv", index=False)
    pd.concat([day_by_distance(result, persons, arm) for arm, result in arms.items()]).to_csv(
        arguments.out_dir / "day_by_distance.csv", index=False)
    pd.concat([absence_by_cell(result, arm) for arm, result in arms.items()]).to_csv(
        arguments.out_dir / "absence_by_cell.csv", index=False)
    reproduced = {part: len(archived[name][part]) for name, part in
                  ((state_stage.ABSENCE_STAGE, "absence"), (STATE_MODULE, "states"))}
    summary = {"archived_stages": keys, "rows_equal_to_archived_run": reproduced, "settings_changed": changed, "settings_not_archived": {**defaulted, **defaulted_on},
               "arms": {arm: summarise(result, persons, far_threshold_km) for arm, result in arms.items()}}
    (arguments.out_dir / "summary.json").write_text(json.dumps(summary, indent=2, default=str) + "\n", encoding="utf-8")
    logger.info("Wrote %s", arguments.out_dir)


if __name__ == "__main__":
    main()
