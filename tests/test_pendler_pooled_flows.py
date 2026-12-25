"""Small commuter flows the BA register pools ("Uebrige") reach the model (ADR-0287).

The register is rendered from a known commuter matrix by the BA's own rule: a district below 10 commuters is
pooled into its region, a region below 10 into its state, a state below 10 into "Uebrige Bundeslaender"; where
nothing below a level is named, only that level's total is printed. The matrix is the ground truth of the test.
"""
from __future__ import annotations

import json

import pandas as pd
import pytest

from braunschweig.data.census import pendler

SCOPE = ["03101", "03102"]
#: district -> (region code of the BA, state). Saxony's districts do not start with their region code (140).
REGION = {"03101": "031", "03102": "031", "03159": "031", "03241": "032", "03251": "032", "03252": "032",
          "14511": "140", "14521": "140"}
TRUTH = {
    ("03101", "03102"): 500, ("03101", "03159"): 12, ("03101", "03241"): 1300, ("03101", "03251"): 6,
    ("03101", "03252"): 3, ("03101", "14511"): 8, ("03101", "14521"): 8,       # Saxony: 16, no district named
    ("03102", "03101"): 400, ("03102", "03159"): 4, ("03102", "03241"): 50, ("03102", "03251"): 2,
    ("03102", "03252"): 7, ("03102", "14511"): 3, ("03102", "14521"): 2,       # Saxony: 5, "Uebrige Bundeslaender"
    ("03159", "03101"): 20, ("03159", "03251"): 2, ("03241", "03101"): 30, ("03241", "03102"): 9, ("03251", "03101"): 5,
    ("03252", "03101"): 4, ("14511", "03101"): 6, ("14521", "03101"): 6, ("14511", "03102"): 2,
}


def _number(value):
    return f"{value:,}".replace(",", ".")


def _render(path, truth, own_side, abroad=0):
    """Write one export; ``own_side`` 0 = out-commuters (own district is the home), 1 = in-commuters."""
    rows = []
    for own in sorted(REGION):
        flows = {pair[1 - own_side]: n for pair, n in truth.items() if pair[own_side] == own}
        total = sum(flows.values())
        extra = abroad if own in SCOPE else 0
        lines = [("insgesamt", "0", total + extra), ("Bundesgebiet", "00", total)]
        other_states = extra
        for state in ("03", "14"):
            regions = {r: {d: n for d, n in flows.items() if REGION[d] == r}
                       for r in sorted(set(REGION.values())) if r.startswith(state)}
            state_total = sum(sum(f.values()) for f in regions.values())
            if state_total < 10:
                other_states += state_total
                continue
            lines.append(("Land", state, state_total))
            shown = {r: f for r, f in regions.items() if sum(f.values()) >= 10}
            rest = state_total - sum(sum(f.values()) for f in shown.values())
            if shown and rest:
                lines.append(("Uebrige Regierungsbezirke (Bundesland)", state + "x", rest))
            for region, members in shown.items():
                lines.append(("Region", region, sum(members.values())))
                named = {d: n for d, n in members.items() if n >= 10}
                pooled = sum(members.values()) - sum(named.values())
                if named and pooled:
                    lines.append(("Uebrige Kreise (Regierungsbezirk)", region + "xx", pooled))
                lines += [("Kreis", d, n) for d, n in named.items()]
        if other_states:
            name = "\u00dcbrige Bundesl\u00e4nder" + (" / Staaten" if own_side else "")
            lines.append((name, "00", other_states))
        rows += [f'"{own}";"{own}";"{name}";"{code}";"{_number(n)}";"1";"1";"1";"1";"1"' for name, code, n in lines]
    header = "Ort;RS;Ort;RS;Insgesamt;Maenner;Frauen;Deutsche;Auslaender;Azubis"
    path.write_text("\n".join(["preamble"] * 10 + [header] + rows + ['""', '"Exportdatum: ";"x"']) + "\n",
                    encoding="utf-8")


class _Context:
    def __init__(self, directory, share_out):
        self.directory = directory
        self.values = {"data_path": str(directory), "braunschweig.pendler_ein_path": "ein.csv",
                       "braunschweig.pendler_aus_path": "aus.csv", "braunschweig.political_prefix": SCOPE,
                       "braunschweig.pendler_share_out_pooled_flows": share_out}

    def config(self, key):
        return self.values[key]

    def path(self):
        return str(self.directory)


def _run(directory, share_out=True, truth=None, abroad=0):
    _render(directory / "aus.csv", truth or TRUTH, 0)
    _render(directory / "ein.csv", truth or TRUTH, 1, abroad=abroad)
    out = pendler.execute(_Context(directory, share_out))
    report = json.loads((directory / pendler.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    return out.set_index(["orig_ars", "dest_ars"])["flow"], report


def test_pooled_flows_reach_the_model_and_match_the_register_totals(tmp_path, capsys):
    flows, report = _run(tmp_path, abroad=40)
    truth = pd.Series(TRUTH)
    named = truth[truth >= 10]

    # Nobody who leaves a district of the region is lost, at any pooling level of the register.
    for home in SCOPE:
        assert flows[home].sum() == truth[home].sum()
    # In-commuters: complete, except the 2 persons in the row that mixes other states with other countries.
    for work, missing in (("03101", 0), ("03102", 2)):
        assert flows.xs(work, level=1).sum() == truth.xs(work, level=1).sum() - missing
    # The published flows are untouched and no other flow reaches the publication limit of the register.
    pd.testing.assert_series_equal(flows.reindex(named.index), named, check_names=False)
    shared = flows[~flows.index.isin(named.index)]
    assert shared.between(1, 9).all()
    assert (shared.index.get_level_values(0) != shared.index.get_level_values(1)).all()
    assert flows.index.is_unique
    # A pooled row with a single unnamed district is no estimate at all.
    assert flows[("03102", "03159")] == 4

    out = report["outbound"]
    assert (out["persons_stated"], out["persons_named"], out["persons_shared_out"], out["persons_not_shared_out"]) \
        == (2305, 2262, 43, 0)
    # The fit itself places everybody; its fallback (pairs both exports leave at zero) stays unused.
    assert out["persons_placed_without_ipf_support"] == 0
    assert report["inbound"]["persons_placed_without_ipf_support"] == 0
    assert report["inbound"]["persons_other_states_or_countries"] == 2 * 40 + 2
    assert "WARNING" not in capsys.readouterr().out


def test_both_exports_together_locate_the_pooled_persons(tmp_path):
    """The other export says which unnamed district the persons belong to; an equal split would give 8 and 8."""
    truth = dict(TRUTH)
    truth.update({("03101", "14511"): 9, ("03101", "14521"): 2, ("03102", "14511"): 9, ("03102", "14521"): 2,
                  ("03159", "14511"): 9, ("03159", "14521"): 2})
    flows, _ = _run(tmp_path, truth=truth)
    assert flows[("03101", "14511")] >= 7
    assert flows[("03101", "14521")] <= 4
    assert flows[("03101", "14511")] + flows[("03101", "14521")] == 11


def test_a_fit_that_stands_still_but_misses_an_export_says_so(tmp_path, capsys):
    """The in-commuter export of one unnamed district states 7 persons more than the homes have for it."""
    _, consistent = _run(tmp_path)
    _render(tmp_path / "aus.csv", TRUTH, 0)
    _render(tmp_path / "ein.csv", {**TRUTH, ("03101", "14511"): 9, ("03102", "14511"): 9}, 1)
    pendler.execute(_Context(tmp_path, True))
    ipf = json.loads((tmp_path / pendler.REPORT_FILE_NAME).read_text(encoding="utf-8"))["ipf"]
    assert ipf["ipf_stands_still"]
    totals = [ipf[f"ipf_persons_{name}_commuter_export"] for name in ("out", "in")]
    missed = [ipf[f"ipf_persons_missed_{name}_commuter_export"] for name in ("out", "in")]
    assert totals[1] == consistent["ipf"]["ipf_persons_in_commuter_export"] + 7
    # No fit can meet exports that contradict each other per pair of regions, which is more than their totals show.
    assert ipf["ipf_persons_exports_contradict"] >= abs(totals[0] - totals[1]) > 0
    assert sum(missed) >= ipf["ipf_persons_exports_contradict"] - 1e-6
    assert missed[1] > consistent["ipf"]["ipf_persons_missed_in_commuter_export"]
    assert "misses the remainders of the in-commuter export by" in capsys.readouterr().out


def test_switch_off_keeps_only_the_named_flows(tmp_path):
    flows, report = _run(tmp_path, share_out=False)
    truth = pd.Series(TRUTH).sort_index()
    pd.testing.assert_series_equal(flows, truth[truth >= 10], check_names=False, check_dtype=False)
    assert report["outbound"]["persons_not_shared_out"] == 43


def _replace(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert text.count(old) == 1
    path.write_text(text.replace(old, new), encoding="utf-8")


def test_a_failed_fit_stops_the_run(tmp_path):
    """The in-commuter export knows no pooled person, as after a broken join: only the equal split would be left."""
    _render(tmp_path / "aus.csv", TRUTH, 0)
    _render(tmp_path / "ein.csv", {pair: n for pair, n in TRUTH.items() if n >= 10}, 1)
    with pytest.raises(RuntimeError, match="IPF"):
        pendler.execute(_Context(tmp_path, True))
    report = json.loads((tmp_path / pendler.REPORT_FILE_NAME).read_text(encoding="utf-8"))
    assert report["outbound"]["persons_placed_without_ipf_support"] == 43


def test_more_pooled_persons_than_the_unnamed_districts_can_hold_stop_the_run(tmp_path):
    _render(tmp_path / "aus.csv", TRUTH, 0)
    _render(tmp_path / "ein.csv", TRUTH, 1)
    row = '"03101";"03101";"Uebrige Kreise (Regierungsbezirk)";"032xx";'
    _replace(tmp_path / "aus.csv", row + '"9"', row + '"60"')   # two unnamed districts hold at most 18
    with pytest.raises(RuntimeError, match="pooling rule"):
        pendler.execute(_Context(tmp_path, True))


def test_pooled_persons_missing_from_their_row_are_warned_about(tmp_path, capsys):
    """6 of 43 pooled persons get lost: a tiny share of all commuters, a large one of what the method places."""
    _render(tmp_path / "aus.csv", TRUTH, 0)
    _render(tmp_path / "ein.csv", TRUTH, 1)
    row = '"03101";"03101";"Region";"140";'
    _replace(tmp_path / "aus.csv", row + '"16"', row + '"10"')
    pendler.execute(_Context(tmp_path, True))
    warnings = [line for line in capsys.readouterr().out.splitlines() if "WARNING" in line]
    assert len(warnings) == 1 and "outbound" in warnings[0]


def test_an_export_of_single_districts_is_refused(tmp_path):
    """Without every German district the unnamed districts are unknown, so sharing out would invent destinations."""
    _render(tmp_path / "aus.csv", TRUTH, 0)
    _render(tmp_path / "ein.csv", TRUTH, 1)
    for name in ("aus.csv", "ein.csv"):
        lines = (tmp_path / name).read_text(encoding="utf-8").splitlines()
        kept = lines[:11] + [line for line in lines[11:] if line.startswith(('"03101"', '"03102"'))]
        (tmp_path / name).write_text("\n".join(kept) + "\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="all German districts"):
        pendler.execute(_Context(tmp_path, True))
