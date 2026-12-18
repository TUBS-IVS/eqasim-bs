"""Own-workplace participation within the 14+ employment controls (#419). Synthetic inputs only."""

from dataclasses import replace
from hashlib import sha256

import pandas as pd
import pytest

from braunschweig.popsim import control_groups, control_spec, employment_level, stage
from braunschweig.popsim import kreis_attribute_control as kac
from braunschweig.popsim.input_consistency_guard import ConsistencyRecorder
from braunschweig.popsim.mid import batch_folders
from braunschweig.popsim.stage import controls_builder
from tests.stage_context import KreisToggleContext
from tests.test_popsim_employment_level import EMPLOYED, _cells, _controls_df, _UNEQUAL

NAME = "own_work_by_status"
KEY = "braunschweig.population.popsim.own_work_by_status_kreis_control"
SOURCE = ("full_time_own", "part_time_own", "marginal_own", "apprentice_own", "other")
BASE = ("full_time_own", "part_time_own", "marginal_core_own", "apprentice_own", "other")
LABELS = (*BASE, "marginal_edge_own", "marginal_core_other", "marginal_edge_other")
COLUMNS = [f"{NAME}_{label}_KREIS" for label in BASE]
FIELDS = [f"{NAME}_{label}_KREIS" for label in LABELS]
WORK = "work_by_employment_employed_work_KREIS"
STATUS_COLUMNS = [f"employment_status_{status}_KREIS" for status in
                  ("vollzeit", "teilzeit", "geringfuegig", "in_ausbildung")]


def test_production_runs_the_control_since_test_state_f_was_adopted():
    """ADR-0270: the owner adopted #419 test state F, this control included, despite the known adverse shifts of
    marginal employment and apprenticeship (own-work-by-status-100pct-2026-12-15). The code default stays off."""
    from pathlib import Path

    import yaml

    base = yaml.safe_load((Path(__file__).parents[1] / "configs/base_bs.yml").read_text(encoding="utf-8"))
    assert base["config"][KEY] == "on"
    production = {e.name for e in stage.active_kreis_entries(KreisToggleContext({KEY: "on"}), "mid")}
    assert NAME in production
    assert stage.active_kreis_entries(KreisToggleContext(), "mid") == stage.active_kreis_entries(
        KreisToggleContext({KEY: "off"}), "mid")


def test_soft_partition_on_eligible_persons_only():
    active = stage.active_kreis_entries(KreisToggleContext({KEY: "on"}), "mid")
    assert NAME in {e.name for e in active}
    spec = stage.build_controls_df(
        controls_source="catalog", seed="mid", tiers=("tier0", "tier3"),
        kreis_control_names=tuple(e.name for e in active))
    fields = spec.loc[spec.control_field.str.startswith(NAME + "_"), "control_field"]
    assert fields.tolist() == FIELDS
    assert {control_spec.importance_group_for_field(c) for c in fields} == {"kreis_soft"}
    group, = (g for g in control_groups.CONTROL_GROUPS if g.name == NAME)
    assert group.exhaustive
    seed = pd.DataFrame({"HP_ALTER": [13, 14, 30, 60, 25, 50, 25, 25, 25], NAME: ["other", *LABELS]})
    hits, eligible = control_groups.seed_group_hits(
        group, spec, seed, f"{control_spec.HH_TOTAL_CENSUS_COLUMN}_ZENSUS100m_target")
    assert hits.tolist() == [0] + [1] * 8
    assert eligible.tolist() == [False] + [True] * 8


def test_requires_broad_work_even_without_student_work():
    overrides = {KEY: "on", stage.KEY_WORK_BY_EMPLOYMENT_CONTROL: "off", stage.KEY_STUDENT_WORK_LEG_CONTROL: "off"}
    with pytest.raises(ValueError, match="own_work_by_status.*work_by_employment"):
        stage.active_kreis_entries(KreisToggleContext(overrides), "mid")


def test_invalid_switch_cannot_silently_disable_control():
    with pytest.raises(ValueError, match=KEY):
        stage.active_kreis_entries(KreisToggleContext({KEY: "typo"}), "mid")


def test_switch_and_expanded_partition_invalidate_completed_batches():
    from tests.test_popsim_work_dir_guard import _sig

    def signature(active):
        spec, _ = stage._build_control_frame(
            "catalog", None, "mid", ("tier0", "tier3"), False, active, "uniform")
        return _sig(controls_df=spec, active_entries=active)

    on = stage.active_kreis_entries(KreisToggleContext({KEY: "on"}), "mid")
    off = stage.active_kreis_entries(KreisToggleContext({KEY: "off"}), "mid")
    historical_labels = ("full_time_own", "part_time_own", "other")
    old_entry = replace(
        next(entry for entry in on if entry.name == NAME),
        categories=tuple((label, f"== '{label}'") for label in historical_labels),
        target_columns=historical_labels,
    )
    old_on = tuple(old_entry if entry.name == NAME else entry for entry in on)
    assert len({signature(entries) for entries in (off, old_on, on)}) == 3


def test_target_rounding_and_split(tmp_path):
    entry = next(e for e in kac.REGISTRY if e.name == NAME)
    path = tmp_path / "braunschweig/targets/target2026_own_work_by_status_by_kreis.csv"
    path.parent.mkdir(parents=True)
    path.write_text(f"ars5,{','.join(SOURCE)}\n03101,.378,.108,.045,.0225,.4465\n"
                    "Gesamt,.3,.1,.04,.02,.54\n")
    shares = kac.load_kreis_target(tmp_path, entry, expected_ars5=["03101"])
    counts = kac.attribute_kreis_count_table(entry, shares, {"03101": 100.5})
    assert counts.iloc[0, 1:].tolist() == [38, 11, 4, 2, 45, 0, 0, 0]
    settings = stage.KreisConsistencySettings("universe", True, "zensus", 0.05, 1000)
    cells = pd.DataFrame({f"{s}_AGE_{age}": [0., 0.] for s in "MF" for age in range(101)})
    cells["F_AGE_14"], cells["F_AGE_13"] = [25., 75.], [50., 0.]
    prepared = settings.prepare_cells(cells, [entry], [])
    for column in FIELDS:
        assert prepared[settings.apportion_map[column]].tolist() == [25., 75.]


@pytest.mark.parametrize("row", [".3,.1,,.02,.58", ".3,.1,.04,-.01,.57"])
def test_invalid_shares_cannot_become_a_regional_fallback_or_round_to_zero(tmp_path, row):
    entry = next(e for e in kac.REGISTRY if e.name == NAME)
    path = tmp_path / entry.target_csv_relpath
    path.parent.mkdir(parents=True)
    path.write_text(f"ars5,{','.join(SOURCE)}\n03101,{row}\nGesamt,.3,.1,.04,.02,.54\n")
    with pytest.raises(ValueError, match="03101"):
        kac.load_kreis_target(tmp_path, entry)


def _part():
    return pd.DataFrame({"KREIS": ["03101"], WORK: [50.],
                         **dict(zip(STATUS_COLUMNS, [40., 15., 8., 8.])),
                         **dict(zip(COLUMNS, [25., 10., 5., 5., 55.]))})


def test_each_split_part_follows_employed_work_once_without_rounding_again():
    first = _part()
    second = first.copy()
    second.iloc[:, 1:] *= 0.25
    empty = first.copy()
    empty.iloc[:, 1:] = 0.
    empty[COLUMNS[-1]] = 25.  # A nonempty age universe with no employed work.
    before = pd.concat([first, second, empty, first], ignore_index=True)
    after = before.copy()
    after[WORK] = [45., 13., 0., 0.]
    result = employment_level.follow_own_work_by_status(before, after)
    assert result.loc[0, COLUMNS].tolist() == pytest.approx([22.5, 9., 4.5, 4.5, 59.5])
    assert result.loc[1, COLUMNS].tolist() == pytest.approx([6.5, 2.6, 1.3, 1.3, 13.3])
    assert result.loc[2, COLUMNS].tolist() == [0., 0., 0., 0., 25.]
    assert result.loc[3, COLUMNS].tolist() == [0., 0., 0., 0., 100.]
    pd.testing.assert_frame_equal(result.drop(columns=COLUMNS), after.drop(columns=COLUMNS))


@pytest.mark.parametrize("column,value", [
    (WORK, 44.), (WORK, 0.), (STATUS_COLUMNS[0], 24.), (STATUS_COLUMNS[1], 9.),
    (STATUS_COLUMNS[2], 4.), (STATUS_COLUMNS[3], 4.), (COLUMNS[2], float("nan")), (COLUMNS[3], -1.),
])
def test_infeasible_target_names_the_district(column, value):
    before = _part()
    before[column] = value
    with pytest.raises(ValueError, match="03101"):
        employment_level.follow_own_work_by_status(before, before.copy())


@pytest.mark.parametrize("status, own", list(zip(STATUS_COLUMNS, COLUMNS[:-1])))
def test_reconciliation_cannot_overrun_any_final_status_margin(status, own):
    before = _part()
    after = before.copy()
    after[WORK] = 60.
    after[status] = before[own] * 1.1  # Fits the original, but not the scaled count.
    with pytest.raises(ValueError, match="03101"):
        employment_level.follow_own_work_by_status(before, after)


def test_zero_employed_work_base_cannot_be_scaled_up():
    before = _part()
    before[[WORK, *COLUMNS[:-1]]] = 0.
    after = before.assign(**{WORK: 5.})
    with pytest.raises(ValueError, match="zero employed_work base"):
        employment_level.follow_own_work_by_status(before, after)


def test_stale_three_cell_batch_is_rejected():
    stale = _part().drop(columns=COLUMNS[2:4])
    with pytest.raises(ValueError, match="marginal_core_own.*apprentice_own"):
        employment_level.follow_own_work_by_status(stale, stale)


def _batch(root, toggle, *, ineligible_label=None, bridge=0.8, labels=LABELS, recorder=None, stratum="all"):
    active = stage.active_kreis_entries(KreisToggleContext({KEY: toggle}), "mid")
    families = ("employment_status", "work_by_employment", "work_time_class", NAME)
    entries = [e for e in active if e.name in families]
    spec = _controls_df(families=[e.name for e in entries])
    controls = [c for c in control_spec.tier3_controls() if c.name == "employed"]
    controls += control_spec.attribute_kreis_controls(entries)
    mapping = controls_builder._kreis_controls_map(controls)
    values = {**_UNEQUAL, "employment_status_nicht_erwerbstaetig": 50.,
              "work_time_class_early": 5., "work_time_class_late": 4.,
              "work_time_class_evening": 2., "work_time_class_other": 189.}
    seed = pd.DataFrame({"H_ID": 1, "P_ID": range(1, len(labels) + 1),
                         "HP_ALTER": [13 if label == ineligible_label else 25 for label in labels]})
    if NAME in {e.name for e in entries}:
        values.update({f"{NAME}_{label}": n for label, n in zip(LABELS, [40., 10., 4., 3., 143., 0., 0., 0.])})
        seed[NAME] = labels
    table = pd.DataFrame({"ARS_kreis": ["03101", "03158"],
                          **{c: values.get(c, 100.) for cols in mapping.values() for c in cols}})
    batch_folders.assemble_batch_folder(
        root, _cells(), EMPLOYED, spec, pd.DataFrame({"H_ID": [1]}), seed,
        settings_yaml="x: 1\n", logging_yaml="version: 1\n", kreis_table=table,
        kreis_controls_map=mapping, employed_bridge=bridge, consistency_recorder=recorder, seed_stratum=stratum)
    return pd.read_csv(root / "data/control_totals_KREIS.csv")


def test_batch_preserves_existing_targets_after_final_reconciliation(tmp_path):
    off = _batch(tmp_path / "off", "off")
    on = _batch(tmp_path / "on", "on")
    # Employed levels of 100 become 24 and 40, including 60% with work.
    assert on.loc[0, FIELDS].tolist() == pytest.approx([9.6, 2.4, .48, .72, 184.88, .48, .72, .72])
    assert on.loc[1, FIELDS].tolist() == pytest.approx([16., 4., .8, 1.2, 174.8, .8, 1.2, 1.2])
    pd.testing.assert_frame_equal(off, on.drop(columns=FIELDS), check_exact=True)
    off_root, on_root = tmp_path / "off", tmp_path / "on"
    off_spec, on_spec = [pd.read_csv(root / "configs/controls.csv") for root in (off_root, on_root)]
    own_fields = on_spec["control_field"].isin(FIELDS)
    assert on_spec.loc[own_fields, "control_field"].tolist() == FIELDS
    pd.testing.assert_frame_equal(off_spec, on_spec.loc[~own_fields].reset_index(drop=True), check_exact=True)
    off_seed, on_seed = [pd.read_csv(root / "data/seed_persons.csv") for root in (off_root, on_root)]
    pd.testing.assert_frame_equal(off_seed, on_seed.drop(columns=NAME), check_exact=True)


def test_off_keeps_original_batch(tmp_path):
    _batch(tmp_path, "off", labels=SOURCE)
    # The same fixture run against b81686ebd. Normalise platform line endings only.
    baseline = {
        "configs/controls.csv": "2d90df47d07f4d7eb84d26e786b1eb3d128b20f4f2caffe7a587ec346c5a480e",
        "data/control_totals_KREIS.csv": "b2cd17557e52e6a3d499bcf11cf7fbcf6df7b1b29ffe89639d34c2aba1c742f3",
        "data/seed_persons.csv": "c19bea86ae651e55a34032c038d021dd27a7d915a26233b5d460e94993b65bb3",
    }
    for path, digest in baseline.items():
        actual = (tmp_path / path).read_bytes().replace(b"\r\n", b"\n")
        assert sha256(actual).hexdigest() == digest, path


@pytest.mark.parametrize("bridge", [None, 0.8])
@pytest.mark.parametrize("label", LABELS)
def test_positive_target_without_eligible_donor_aborts_before_writing(tmp_path, bridge, label):
    with pytest.raises(ValueError, match=f"{label}.*without an eligible donor"):
        _batch(tmp_path, "on", ineligible_label=label, bridge=bridge)
    assert not (tmp_path / "data/control_totals_KREIS.csv").exists()


def test_calendar_share_uses_all_marginal_diaries_and_preserves_the_original_totals(tmp_path):
    labels = (*LABELS, "marginal_core_other")
    row = _batch(tmp_path, "on", labels=labels).iloc[0]
    core, edge, core_other, edge_other = row[FIELDS].iloc[[2, 5, 6, 7]]
    assert core + edge == pytest.approx(.96)
    assert core + core_other == pytest.approx(.60 * row[STATUS_COLUMNS[2]])
    assert core / (core + core_other) == pytest.approx(edge / (edge + edge_other))
    assert row[FIELDS].sum() == pytest.approx(200.)


def test_own_work_report_counts_shared_seed_once_and_keeps_largest_change(tmp_path):
    recorder = ConsistencyRecorder(tmp_path / "consistency.csv", check_grid_pairs=False,
                                   check_age_pairs=False, age_tolerance=0.05, min_persons=1000)
    section = "own_work_follows_work_level"
    _batch(tmp_path / "off", "off", recorder=recorder)
    assert section not in recorder.report()

    # Each batch has two parts. Their employed levels change from 100 to
    # 24 and 40, then to 30 and 50. A second seed pool skips reconciliation.
    for i, bridge in enumerate((.8, 1.)):
        _batch(tmp_path / str(i), "on", bridge=bridge, labels=(*LABELS, "marginal_core_other"),
               recorder=recorder, stratum="71")
    _batch(tmp_path / "other", "on", bridge=None, recorder=recorder, stratum="72")
    stats = recorder.report()[section]
    assert stats["parts_rescaled"] == 4
    assert stats["largest_relative_change"] == pytest.approx(.76)
    assert stats["calendar_by_seed"] == {
        "71": {"core_diaries": 3, "edge_diaries": 2, "core_fraction": .6},
        "72": {"core_diaries": 2, "edge_diaries": 2, "core_fraction": .5},
    }
