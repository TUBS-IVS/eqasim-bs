"""The checks of ``compare_incommuter_fleet.py`` on synthetic arms: they pass on cars that keep the rules, and each broken rule
fails its own check. All persons, cars and shares are made up."""

import copy
import importlib.util
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

SPEC = importlib.util.spec_from_file_location("compare_incommuter_fleet",
                                              Path(__file__).with_name("compare_incommuter_fleet.py"))
compare = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(compare)

SITE, N = "plant", 4000
RULE = {"definition": {"towns": {"03103": "wob"}},
        "terms": {"intercept": -2.0, "status": {"medium": 0.0, "high": 0.5}, "group": {"wob": 0.4, "other": 0.0}}}
LENGTH = {"length_from_km": {"near": 0, "far": 30}, "length": {"near": 0.0, "far": 1.0}}


def agents():
    """Half of the drivers come from each of two districts; status, workplace and length vary against each other."""
    n = np.arange(N)
    return pd.DataFrame({
        "person_id": n, "mode": "car", "orig_ars": np.where(n % 2, "01001", "01002"), "age": 40.0,
        "economic_status": np.where(n // 2 % 2, "high", "medium"), "work_district": np.where(n // 4 % 2, "03103", "05000"),
        "commute_km": np.where(n // 8 % 2, 50.0, 10.0), "work_site_id": np.where(n // 4 % 2, SITE, "")})


def probability(people):
    """2 + 2 + 2 cells, by hand: 0 or 0.5 for the status, 0 or 0.4 for the town, 0 or 1 for the length."""
    log_odds = (-2.0 + 0.5 * people["economic_status"].eq("high") + 0.4 * people["work_district"].eq("03103")
                + 1.0 * people["commute_km"].eq(50.0))
    return 1 / (1 + np.exp(-log_odds))


def fleet(people, holder_first: bool):
    """In every cell of 16 rules times origins the first cars are company cars: diesel, of the listed marque at the site."""
    cars = pd.DataFrame({"owner_id": people["person_id"], "type_id": "car", "powertrain": "petrol", "segment": "suv",
                         "model": "OPEL CORSA", "age": 12, "euro_class": "euro5"})
    if not holder_first:
        return cars
    rank = people.groupby(["orig_ars", "economic_status", "work_district", "commute_km"]).cumcount() / (N / 16)
    company = rank.lt(probability(people).to_numpy()).to_numpy()
    cars.loc[company, "powertrain"] = "diesel"
    cars.loc[company & people["work_site_id"].eq(SITE).to_numpy(), "model"] = "VW GOLF"
    cars["holder_type"] = np.where(company, "company", "private")
    return cars


def parts():
    people = agents()
    report = {"holder_first": {"draws": {"company": {"model_series": {"cars_without_a_series_of_the_marques": 0}}}}}
    arms = {name: compare.arm_of(fleet(people, name.startswith("on")), pd.DataFrame({"type_id": ["car"]}), people,
                                 copy.deepcopy(report), {"generator_after": "1"}) for name in (*compare.ARMS, "on_again")}
    again = arms.pop("on_again")
    tables = {holder: pd.DataFrame(0.0, index=["01001", "01002"], columns=compare.DRIVE_TYPES).assign(**{drive: 1.0})
              for holder, drive in (("private", "petrol"), ("company", "diesel"))}
    terms = {"length_from_km": LENGTH["length_from_km"], "terms": {"length": LENGTH["length"]},
             "sensitivity": {"one_class": {"length_from_km": {"any": 0}, "length": {"any": 0.5}}}}
    sizes = pd.Series({("private", "suv"): 0.3, ("company", "suv"): 0.5})
    return arms, again, dict(rule=RULE, terms=terms, fuel=tables, sites={SITE: ["VW", "AUDI"]}, sizes=sizes)


def failed(arms, again, reference, out):
    return {row["check"] for row in compare.compare(arms, again, reference, out).rows if not row["passed"]}


def test_cars_that_keep_the_rules_pass_every_check_and_the_reports_have_the_shares_of_the_rule(tmp_path):
    arms, again, reference = parts()
    checks = compare.compare(arms, again, reference, tmp_path)
    assert {row["check"] for row in checks.rows} == {1, 2, 3, 4, 5, 6}
    assert [row for row in checks.rows if not row["passed"]] == []
    compare.report_length_terms(checks, arms["on"]["cars"], reference)
    compare.report_cars(checks, arms, reference)
    share = pd.read_csv(tmp_path / "check_2_company_share.csv").set_index(["by", "category"])
    terms = pd.read_csv(tmp_path / "report_company_share_by_length_term.csv").set_index("length_term")
    assert share.at[("all", "all"), "rule_pct"] == pytest.approx(100 * probability(agents()).mean(), abs=1e-3)
    assert terms.at["as built", "all_pct"] == pytest.approx(share.at[("all", "all"), "rule_pct"], abs=1e-3)
    assert terms.at["no length", "all_pct"] < terms.at["one_class", "all_pct"] < terms.at["as built", "all_pct"]


def other_off(arms, again):
    arms["off"]["vehicles"].loc[0, "powertrain"] = "diesel"


def other_generator(arms, again):
    arms["on"]["meta"]["generator_after"] = "2"


def length_ignored(arms, again):
    cars = arms["on"]["cars"]
    cars.loc[cars["commute_km"].eq(50.0) & (cars["owner_id"] % 3 == 0), "holder_type"] = "private"


def private_diesel(arms, again):
    cars = arms["on"]["cars"]
    cars.loc[cars["holder_type"].eq("private") & (cars["owner_id"] % 10 == 0), "powertrain"] = "diesel"


def other_marque(arms, again):
    cars = arms["on"]["cars"]
    cars.loc[cars["model"].eq("VW GOLF").idxmax(), "model"] = "OPEL CORSA"


def more_counted_without_a_series_than_found(arms, again):
    series = arms["on"]["report"]["holder_first"]["draws"]["company"]["model_series"]
    series["cars_without_a_series_of_the_marques"] = 1


def lost_age(arms, again):
    arms["on"]["cars"].loc[0, "age"] = 2


def not_repeatable(arms, again):
    again["vehicles"].loc[0, "segment"] = "minis"


@pytest.mark.parametrize("broken, check", [(other_off, 1), (other_generator, 1), (length_ignored, 2), (private_diesel, 3),
                                           (other_marque, 4), (more_counted_without_a_series_than_found, 4), (lost_age, 5),
                                           (not_repeatable, 6)])
def test_a_broken_rule_fails_its_check(broken, check, tmp_path):
    arms, again, reference = parts()
    broken(arms, again)
    assert check in failed(arms, again, reference, tmp_path)


def test_cars_of_other_agents_are_refused():
    people = agents()
    with pytest.raises(ValueError, match="not the ones of the agents"):
        compare.arm_of(fleet(people, True).iloc[1:], pd.DataFrame(), people, {}, {})
