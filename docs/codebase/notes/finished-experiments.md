# Finished experiments

The working tree holds what production needs. What an experiment left behind is kept as a record, and its tools
can be taken from git.

**What stays when an experiment is decided:** its run record below `docs/runs/` with its artifacts (preregistration,
result tables, the scripts that made them) and the ADR that decided it. ADRs and registry records cite these files as
evidence.

**What goes:** the overlay that only started the experiment, tests that only run the scripts of its artifacts, and
one-off scripts. Before removing something, check that no open issue, document, test or committed table still needs it.
A script that built a committed table stays, because the table names it as its origin.

The run record names the commit of the run. A removed file is in the commit of the table below:

```bash
git show 4fc692ab6:configs/overlays/own419_rule_b.yml
```

| Removed on 2027-01-01, last in `4fc692ab6` | Served | Decided by |
|---|---|---|
| `configs/overlays/own419_rule_b.yml`, `own419_rule_b_apprentices.yml` | Runs of the own-workplace targets by weekday (#419) | ADR-0272, on in production |
| `configs/overlays/escort_reuse_5pct.yml` | Comparison of the escort trips (#201, #256, #257) | ADR-0072, ADR-0073, on in production |
| `configs/overlays/srv_location_reuse_5pct.yml` | Comparison of the destination types from SrV (#262) | ADR-0075, on in production |
| `tests/test_popsim_tenure_arm_scripts.py` | Scripts of the test run on tenure (#657), `popsim-ladder-tenure-2026-11-18` | ADR-0202, off in production since ADR-0293, because the cell file carries the correction |
| `tests/test_popsim_input_arm_scripts.py` | Scripts of the test run on consistent district targets (#658), `popsim-ladder-inputs-a-2026-11-18` | ADR-0203, on in production |
| `tests/test_popsim_household_arm_scripts.py` | Scripts of the test run on family targets (#659), `popsim-ladder-inputs-b-2026-11-19` | ADR-0204, on in production |
| `tests/test_popsim_method_arm_scripts.py` | Scripts of the test run on ages per square kilometer and unrounded targets (#660), `popsim-ladder-inputs-c-2026-11-19` | ADR-0204, rejected |
| `scripts/analyze_calibration.py`, `scripts/compare_25pct_vs_baseline.py`, `scripts/inspect_zensus_hh.py` | One-off comparisons of April 2026 with fixed paths | No decision, no run record |

Both 5 % overlays reused solved batches in a folder that no longer exists on the run server, so they could not run as
they were.

The attempts on the census cells are in CleanCensus,
[`docs/EARLIER_ATTEMPTS.md`](https://github.com/TUBS-IVS/cleancensus/blob/160bac4/docs/EARLIER_ATTEMPTS.md). Their runs
with PopulationSim are recorded here, in the run records `popsim-cell-file-*`, `popsim-bs4-v8-2026-12-28`,
`popsim-household-margins-v8` and `popsim-v8-probes-2026-12-27`.
