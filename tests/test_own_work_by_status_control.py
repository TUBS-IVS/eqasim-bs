"""Own-workplace participation within the 14+ employment controls (#419). Synthetic inputs only."""

import pandas as pd
import pytest

from braunschweig.popsim import control_groups, control_spec, employment_level, stage
from braunschweig.popsim import kreis_attribute_control as kac
from braunschweig.popsim.mid import batch_folders
from braunschweig.popsim.stage import controls_builder
from tests.stage_context import KreisToggleContext
from tests.test_popsim_employment_level import EMPLOYED, _cells, _controls_df, _UNEQUAL

NAME = "own_work_by_status"
KEY = "braunschweig.population.popsim.own_work_by_status_kreis_control"
LABELS = ("full_time_own", "part_time_own", "other")
COLUMNS = [f"{NAME}_{label}_KREIS" for label in LABELS]
WORK = "work_by_employment_employed_work_KREIS"


def test_unresolved_spillover_keeps_the_production_control_set():
    from pathlib import Path

    import yaml

    base = yaml.safe_load((Path(__file__).parents[1] / "configs/base_bs.yml").read_text(encoding="utf-8"))
    assert base["config"][KEY] == "off"
    assert stage.active_kreis_entries(KreisToggleContext(), "mid") == stage.active_kreis_entries(
        KreisToggleContext({KEY: "off"}), "mid")


def test_soft_partition_on_eligible_persons_only():
    active = stage.active_kreis_entries(KreisToggleContext({KEY: "on"}), "mid")
    assert NAME in {e.name for e in active}
    spec = stage.build_controls_df(
        controls_source="catalog", seed="mid", tiers=("tier0", "tier3"),
        kreis_control_names=tuple(e.name for e in active))
    fields = spec.loc[spec.control_field.str.startswith(NAME + "_"), "control_field"]
    assert fields.tolist() == COLUMNS
    assert {control_spec.importance_group_for_field(c) for c in fields} == {"kreis_soft"}
    group, = (g for g in control_groups.CONTROL_GROUPS if g.name == NAME)
    assert group.exhaustive
    seed = pd.DataFrame({"HP_ALTER": [13, 14, 30, 60], NAME: ["other", *LABELS]})
    hits, eligible = control_groups.seed_group_hits(
        group, spec, seed, f"{control_spec.HH_TOTAL_CENSUS_COLUMN}_ZENSUS100m_target")
    assert hits.tolist() == [0, 1, 1, 1]
    assert eligible.tolist() == [False, True, True, True]


def test_requires_broad_work_even_without_student_work():
    overrides = {KEY: "on", stage.KEY_WORK_BY_EMPLOYMENT_CONTROL: "off", stage.KEY_STUDENT_WORK_LEG_CONTROL: "off"}
    with pytest.raises(ValueError, match="own_work_by_status.*work_by_employment"):
        stage.active_kreis_entries(KreisToggleContext(overrides), "mid")


def test_invalid_switch_cannot_silently_disable_control():
    with pytest.raises(ValueError, match=KEY):
        stage.active_kreis_entries(KreisToggleContext({KEY: "typo"}), "mid")


def test_switch_invalidates_completed_batches():
    from tests.test_popsim_work_dir_guard import _sig

    def signature(toggle):
        active = stage.active_kreis_entries(KreisToggleContext({KEY: toggle}), "mid")
        spec, _ = stage._build_control_frame(
            "catalog", None, "mid", ("tier0", "tier3"), False, active, "uniform")
        return _sig(controls_df=spec, active_entries=active)

    assert signature("on") != signature("off")


def test_target_rounding_and_split(tmp_path):
    entry = next(e for e in kac.REGISTRY if e.name == NAME)
    path = tmp_path / "braunschweig/targets/target2026_own_work_by_status_by_kreis.csv"
    path.parent.mkdir(parents=True)
    path.write_text("ars5,full_time_own,part_time_own,other\n03101,.378,.108,.514\nGesamt,.3,.1,.6\n")
    shares = kac.load_kreis_target(tmp_path, entry, expected_ars5=["03101"])
    counts = kac.attribute_kreis_count_table(entry, shares, {"03101": 100.5})
    assert counts.iloc[0, 1:].tolist() == [38, 11, 51]
    settings = stage.KreisConsistencySettings("universe", True, "zensus", 0.05, 1000)
    cells = pd.DataFrame({f"{s}_AGE_{age}": [0., 0.] for s in "MF" for age in range(101)})
    cells["F_AGE_14"], cells["F_AGE_13"] = [25., 75.], [50., 0.]
    prepared = settings.prepare_cells(cells, [entry], [])
    for column in COLUMNS:
        assert prepared[settings.apportion_map[column]].tolist() == [25., 75.]


@pytest.mark.parametrize("row", ["0.3,,0.7", "-0.01,0.11,0.9"])
def test_invalid_shares_cannot_become_a_regional_fallback_or_round_to_zero(tmp_path, row):
    entry = next(e for e in kac.REGISTRY if e.name == NAME)
    path = tmp_path / entry.target_csv_relpath
    path.parent.mkdir(parents=True)
    path.write_text(f"ars5,full_time_own,part_time_own,other\n03101,{row}\nGesamt,.3,.1,.6\n")
    with pytest.raises(ValueError, match="03101"):
        kac.load_kreis_target(tmp_path, entry)


def _part():
    return pd.DataFrame({"KREIS": ["03101"], WORK: [50.],
                         "employment_status_vollzeit_KREIS": [40.],
                         "employment_status_teilzeit_KREIS": [15.],
                         **dict(zip(COLUMNS, [30., 10., 60.]))})


def test_each_split_part_follows_only_employed_work_without_rounding_again():
    first = _part()
    second = first.copy()
    second.iloc[:, 1:] *= 0.25
    empty = first.copy()
    empty.iloc[:, 1:] = 0.
    before = pd.concat([first, second, empty], ignore_index=True)
    after = before.copy()
    after[WORK] = [45., 13., 0.]
    result = employment_level.follow_own_work_by_status(before, after)
    assert result.loc[0, COLUMNS].tolist() == pytest.approx([27., 9., 64.])
    assert result.loc[1, COLUMNS].tolist() == pytest.approx([7.8, 2.6, 14.6])
    assert result.loc[2, COLUMNS].tolist() == [0., 0., 0.]
    pd.testing.assert_frame_equal(result.drop(columns=COLUMNS), after.drop(columns=COLUMNS))


@pytest.mark.parametrize("column,value", [
    (WORK, 39.), (WORK, 0.), ("employment_status_vollzeit_KREIS", 29.),
    ("employment_status_teilzeit_KREIS", 9.), (COLUMNS[0], float("nan")), (COLUMNS[1], -1.),
])
def test_infeasible_target_names_the_district(column, value):
    before = _part()
    before[column] = value
    with pytest.raises(ValueError, match="03101"):
        employment_level.follow_own_work_by_status(before, before.copy())


def test_reconciliation_cannot_overrun_the_final_status_margin():
    before = _part()
    after = before.copy()
    after[WORK] = 60.
    after["employment_status_teilzeit_KREIS"] = 11.  # The scaled own count would be 12.
    with pytest.raises(ValueError, match="03101"):
        employment_level.follow_own_work_by_status(before, after)


def _batch(root, toggle, *, part_age=25, bridge=0.8):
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
    seed = pd.DataFrame({"H_ID": 1, "P_ID": [1, 2, 3], "HP_ALTER": [30, part_age, 50]})
    if NAME in {e.name for e in entries}:
        values.update({f"{NAME}_{label}": n for label, n in zip(LABELS, [40., 10., 150.])})
        seed[NAME] = LABELS
    table = pd.DataFrame({"ARS_kreis": ["03101", "03158"],
                          **{c: values.get(c, 100.) for cols in mapping.values() for c in cols}})
    batch_folders.assemble_batch_folder(
        root, _cells(), EMPLOYED, spec, pd.DataFrame({"H_ID": [1]}), seed,
        settings_yaml="x: 1\n", logging_yaml="version: 1\n", kreis_table=table,
        kreis_controls_map=mapping, employed_bridge=bridge)
    return pd.read_csv(root / "data/control_totals_KREIS.csv")


def test_batch_preserves_existing_targets_after_final_reconciliation(tmp_path):
    off = _batch(tmp_path / "off", "off")
    on = _batch(tmp_path / "on", "on")
    # Employed levels of 100 become 24 and 40, including 60% with work.
    assert on.loc[0, COLUMNS].tolist() == pytest.approx([9.6, 2.4, 188.])
    assert on.loc[1, COLUMNS].tolist() == pytest.approx([16., 4., 180.])
    pd.testing.assert_frame_equal(off, on.drop(columns=COLUMNS))


@pytest.mark.parametrize("bridge", [None, 0.8])
def test_positive_target_without_eligible_donor_aborts_before_writing(tmp_path, bridge):
    with pytest.raises(ValueError, match="part_time_own"):
        _batch(tmp_path, "on", part_age=13, bridge=bridge)
    assert not (tmp_path / "data/control_totals_KREIS.csv").exists()
