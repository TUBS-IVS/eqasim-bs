"""Rule arithmetic of the own-workplace target measurement (#419), on synthetic aggregates."""

import numpy as np
import pandas as pd
import pytest

from scripts.measure_own_work_target_transitions import (
    GROUPS, _clustered_share, check_unsplit_run, rules, weekday_factors)


def _row(universe, group, n, n_present, pre_own, day_own, transitions=None):
    return dict(universe=universe, group=group, n=n, n_present=n_present,
                shares_all={"pre_own": pre_own, "day_own": day_own},
                shares_present={"pre_own": pre_own, "day_own": day_own},
                transitions_from_own=transitions)


def _inputs():
    # Present persons only, so present and all-person shares coincide.
    own = {"kept": 660, "lost_to_absence": 0, "replaced_to_own": 0, "replaced_to_business_only": 0,
           "replaced_to_mobile_no_work": 30, "replaced_to_no_trip": 10}
    rows = []
    for group in GROUPS:
        rows += [
            _row("kreise8_mon_fri", group, 1000, 1000, 700, 660, own),
            _row("area44_tue_thu", group, 1000, 1000, 700, 660, own),
            _row("area44_mon_fri", group, 1500, 1500, 1000, 940),
            _row("area44_mon_fri_without_tue_thu", group, 500, 500, 300, 280),
        ]
    srv = {"rows": [dict(population="present", group=g, weight_variant="school_corrected",
                         own=0.68, own_se=0.01) for g in GROUPS]}
    return srv, {"rows": rows}


def test_rules_decompose_the_gap_and_hit_srv_by_construction():
    frame = rules(*_inputs()).set_index("group")
    ft = frame.loc["full_time"]
    assert ft.rho_tt == pytest.approx(40 / 700)
    assert ft.gap == pytest.approx(0.66 - 0.68)
    # Gap = head start minus replacement loss, nothing left over.
    assert ft.head_start_points - ft.replacement_loss_points == pytest.approx(ft.gap)
    assert ft.t_a == pytest.approx(0.7 / (1 - 40 / 700))
    assert ft.d_tt_a == pytest.approx(0.70)
    assert ft.d_tt_b == ft.d_tt_c == pytest.approx(0.68)
    assert ft.k == pytest.approx(0.68 / 0.66)
    assert ft.d_mf44_b == pytest.approx((1000 * 0.68 + 500 * 0.56) / 1500)


def test_rules_leave_groups_without_released_inputs_open():
    srv, model = _inputs()
    srv["rows"] = [r for r in srv["rows"] if r["group"] != "marginal"]
    frame = rules(srv, model).set_index("group")
    assert pd.isna(frame.loc["marginal"].get("k", np.nan))


def test_a_group_with_withheld_transitions_takes_the_net_drop():
    srv, model = _inputs()
    model["rows"].append(_row("kreise8_mon_fri_without_tue_thu", "full_time", 400, 400, 260, 250))
    model["rows"].append(_row("kreise8_mon_fri_without_tue_thu", "part_time", 400, 400, 260, 250))
    released = weekday_factors(srv, model).set_index("employment_status")
    assert set(released.replacement_loss_source) == {"transitions"}
    for row in model["rows"]:
        if row["group"] == "part_time":
            row["transitions_from_own"] = None
    withheld = weekday_factors(srv, model).set_index("employment_status")
    assert withheld.replacement_loss_source.to_dict() == {"vollzeit": "transitions", "teilzeit": "net_drop"}
    # 700 own visits of 1,000 present persons before, 660 after: the same loss as in the transitions.
    assert withheld.loc["teilzeit", "replacement_loss_tue_thu"] == pytest.approx(40 / 700)
    assert withheld.loc["teilzeit", "factor_tue_thu"] == pytest.approx(0.68 / (1 - 40 / 700) / 0.7)
    for row in model["rows"]:
        if row["group"] == "part_time" and row["universe"] == "area44_tue_thu":
            row["shares_present"] = None
    with pytest.raises(ValueError, match="part_time"):
        weekday_factors(srv, model)


def test_clustered_share_ignores_zero_weights_and_clusters_households():
    flag = pd.Series([1, 0, 1, 1])
    weight = pd.Series([1.0, 1.0, 0.0, 2.0])
    households = pd.Series([1, 1, 2, 3])
    rate, se = _clustered_share(flag, weight, households)
    assert rate == pytest.approx(3 / 4)
    assert se > 0


@pytest.mark.parametrize("switches", [{"own_work_weekday_loss_split": True},
                                      {"own_work_weekday_loss_split_apprentices": "true"}])
def test_factors_refuse_a_run_solved_with_the_weekday_split(switches):
    """The factors are defined against the unsplit target; a split run would make them drift."""
    base = {"own_work_weekday_loss_split": "absent", "own_work_weekday_loss_split_apprentices": "absent"}
    check_unsplit_run({"own_work_weekday_split": base})
    check_unsplit_run({"own_work_weekday_split": dict.fromkeys(base, False)})
    with pytest.raises(ValueError, match="switches off"):
        check_unsplit_run({"own_work_weekday_split": {**base, **switches}})
    with pytest.raises(ValueError, match="lacks the weekday-split switches"):
        check_unsplit_run({})
