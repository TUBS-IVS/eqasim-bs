"""Pre-registration of the control run of the tolerance variant, with the rule of 2026-12-30 quoted verbatim.

    python -I make_preregistration.py PREREGISTRATION_OF_2026-12-30 OUT.yml

The rule (everything of status.notes before "CHANCE:") is copied from the file of the run
popsim-cell-file-v10-100pct-2026-12-30 character by character; the script stops if it cannot find it.
"""
import sys

import yaml

old = yaml.safe_load(open(sys.argv[1], encoding="utf-8"))
notes = " ".join(old["status"]["notes"].split())
rule, found, _ = notes.partition(" CHANCE:")
assert found and rule.startswith("Rule, fixed before the run.") and rule.endswith("production stays on v8 and the owner decides."), rule[-80:]
assert all(f"({n})" in rule for n in range(1, 11))

new = {
    "id": "popsim-cell-file-tolerance-100pct-2026-12-31",
    "date": "2026-12-31",
    "repository": {
        "commit": old["repository"]["commit"],
        "branch": old["repository"]["branch"],
        "notes": (
            "PRE-REGISTRATION: this file, with the rule below, and the evaluation scripts were written before any batch of "
            "the new arm was solved; the queue logs their checksums before the start. The commit is the one of the "
            "reference run popsim-bs4-v8-2026-12-28 and of the control run popsim-cell-file-v10-100pct-2026-12-30, and part "
            "of main. The evaluation scripts are byte-identical to those of the run of 2026-12-30 (cmp in lauf_anlegen.sh), "
            "apart from one printed sentence in judge.py; script_differences.txt lists every changed line of the shell "
            "scripts (new paths and arm names, and a guard for the disk)."),
    },
    "configuration": {
        "base": old["configuration"]["base"],
        "overlays": old["configuration"]["overlays"],
        "notes": (
            "Reference arm: run popsim-bs4-v8-2026-12-28 (cell file v8, production), as in the run of 2026-12-30. New arm: "
            "the same commit, seed 1234, donor pool (cache of the reference run), PopulationSim 0.10.0+bs.4, 750 cells per "
            "batch, household swap and preserved household counts; only cells_100m_path points to the candidate. "
            "CANDIDATE: the 43,660 cells of the region, cut from the national 100 m file of CleanCensus v10 (the file of "
            "the run of 2026-12-30), with the 21 household columns (six sizes, seven living arrangements, five family types, "
            "three seniors classes) replaced by the comparison variant of the pre-test of 2026-12-31. That variant is the "
            "household step of v10, started from v8, with two changes: every published size count is an anchor (a blank "
            "class of a published row counts as zero; a published count may not end further than 4 from its value, or than "
            "v8 already lies), and shortfalls of persons up to 1.41 per cell are left alone. Full strength, no mixture with "
            "v8. Residents, ages, buildings and all other 558 columns are those of v10; the households per cell and all "
            "sums per municipality part of a 1 km square are those of v10 and v8 (build_candidate.log). Against v10, "
            "21,049 households lie in another size class of their cell. The 1 km file is the one of the run of 2026-12-30 "
            "(byte-identical to v8). "
            "REGIONAL FILE: the run of 2026-12-30 read a national file. The disk of the run server has no room for a second "
            "national copy today, so this run reads a regional file. Checked before the start (compare_targets.log): the "
            "exact targets that the stage builds from the regional cut of v10 are byte-identical to those it built from the "
            "national v10 file on 2026-12-30 (43,598 cells in the same order, 248 columns), and the candidate changes only "
            "the six size targets, with unchanged sums. The inputs of the 60 batches are compared with those of the run of "
            "2026-12-30 as soon as they are written, before a batch is solved (compare_batch_inputs.py); they may differ "
            "only in the six size columns of the 100 m controls, otherwise the run is stopped."),
    },
    "sampling": old["sampling"],
    "pipeline": old["pipeline"],
    "classification": ["ab_test"],
    "status": {
        "execution": "running",
        "notes": (
            "RULE OF 2026-12-30, VERBATIM. Where it says v10, read the candidate of this run; what passing means here is "
            "stated after the quotation. >>> " + rule + " <<< "
            "WHAT PASSING MEANS: the candidate passes the control run only if ALL ten conditions hold. Passing does not "
            "switch production. The candidate exists for the region only, and it misses the acceptance rule of CleanCensus "
            "(persons short against the private residents at most 45 % of v8; the candidate has 57.4 %, pre-test): it "
            "leaves the gaps inside the noise alone on purpose. A nationwide file and an acceptance rule that measures the "
            "shortfall above the tolerance are a separate step, which the owner decides. If a condition of (1) to (9) is "
            "missed, or (10) is not shown, the attempt for a new method at the census date ends and production stays on v8. "
            "ORIGIN OF THE CANDIDATE: the plan of 2026-12-31 named another variant as the candidate (anchors without the "
            "tolerance). It missed one of the five pre-test criteria fixed in advance, the age signal, and was not run. "
            "The owner admitted the comparison variant for one control run after its five pre-test measures were known: it "
            "passed four of them and missed the acceptance rule of CleanCensus. So the candidate was chosen after seeing "
            "measures on the cell files of the region, and this run is its first test on a finished population. One run, "
            "no second one with other settings. "
            "CHANCE: as on 2026-12-30 (rehearsal on known data, evaluation scripts unchanged since). Standard errors of "
            "the change in percent of v8: (10) 0.26, (7) 0.16, (1) region 0.4 and ladder 1.5, (2) region 0.5 and ladder "
            "1.8. A harmless file misses (1) or (2) on the ladder by chance in roughly 7 % of the cases; it still counts "
            "as missed. The 3 % and the factor behind (4) and (5) are ASSUMPTIONS taken over from the last control runs. "
            "REPORTED, NOT JUDGED: deviations from the arm's own size targets, single size classes, city and surroundings, "
            "all measures after the home placement, the rest of the tables of evaluate_arms.py and "
            "small_cells_population.py, and the same measures of the v10 arm of 2026-12-30 next to the candidate. "
            "SHARED SERVER: another control run (popsim-cell-file-2022-100pct-2026-12-31, another session, another "
            "candidate) and a nationwide CleanCensus build use the server at the same time. This changes the run time "
            "only. The queue starts the run with at least 34 GB of free memory and 16 GB of free disk and stops its own "
            "run below 8 GB of memory (to go on later) or 5 GB of disk (for good)."),
    },
    "environment": old["environment"],
    "source": (
        "lauf_anlegen.sh, build_candidate.py, setup_run.sh, targets.sh, targets_both.sh, compare_targets.py and run_tol.sh "
        "on the run server; evaluation by evaluate_arms.py and small_cells_population.py, make_off_arm.py, "
        "compare_cell_files.py, districts_large_households.py and judge.py, unchanged from "
        "popsim-cell-file-v10-100pct-2026-12-30 apart from one printed sentence in judge.py"),
    "issues": old["issues"],
    "decisions": old["decisions"],
}
with open(sys.argv[2], "w", encoding="utf-8") as handle:
    yaml.safe_dump(new, handle, sort_keys=False, allow_unicode=True, width=126)
back = yaml.safe_load(open(sys.argv[2], encoding="utf-8"))
assert rule in back["status"]["notes"], "the quoted rule changed when written"
print("rule quoted:", len(rule), "characters; conditions (1) to (10) present; written", sys.argv[2])
