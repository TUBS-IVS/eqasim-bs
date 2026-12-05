"""Tests for scripts/build_work_time_class_target.py (issue #709, shift days, Task 5).

The target of the work-time class control: per district the share with a work trip of the work
control's own target times the SrV share of the class among the persons with a work trip, the
early and late shares shrunk towards the region, the evening share regional, and Wolfsburg (not
surveyed) by one of three rules. Small synthetic tables; the committed build is read by the
data-registry checks, not here.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from scripts import build_work_time_class_target as B

_KREISE = ("03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158")


def test_shrinkage_pulls_a_small_district_further_than_a_large_one():
    raw = pd.Series({"a": 0.10, "b": 0.02})
    shrunk, strength = B.shrink_towards_region(raw, pd.Series({"a": 2000.0, "b": 50.0}), region_share=0.04)
    assert strength > 0
    assert abs(shrunk["b"] - 0.04) < abs(raw["b"] - 0.04) * 0.9
    assert abs(shrunk["a"] - raw["a"]) < abs(shrunk["b"] - raw["b"])


def test_the_shrinkage_formula_with_a_given_strength():
    assert B._shrunk(raw=0.10, n=300.0, region=0.04, strength=100.0) == pytest.approx(0.085)


def test_a_district_without_an_observed_late_day_gets_a_share_between_zero_and_the_regional_one():
    # Hand-computed: s2 = (1000 x 0.035^2 + 40 x 0.045^2 + 1000 x 0.035^2) / 2040 = 1.2407e-3,
    # v = 3 x 0.045 x 0.955 / 2040 = 6.320e-5, tau2 = 1.1775e-3, strength = 0.042975 / tau2 - 1 = 35.5.
    raw = pd.Series({"a": 0.08, "b": 0.0, "c": 0.01})
    n = pd.Series({"a": 1000.0, "b": 40.0, "c": 1000.0})
    shrunk, strength = B.shrink_towards_region(raw, n, region_share=0.045)
    assert strength == pytest.approx(35.5, abs=0.1)
    assert 0.0 < shrunk["b"] < 0.045
    # No spread between the districts: every district takes the region share itself.
    flat, flat_strength = B.shrink_towards_region(
        pd.Series({"a": 0.045, "b": 0.045, "c": 0.045}), n, region_share=0.045)
    assert (flat == 0.045).all()
    assert flat_strength == np.inf


def test_a_district_without_respondents_takes_the_regional_share():
    raw = pd.Series({"a": 0.08, "b": 0.0, "c": 0.01, "w": np.nan})
    n = pd.Series({"a": 1000.0, "b": 40.0, "c": 1000.0, "w": 0.0})
    shrunk, strength = B.shrink_towards_region(raw, n, region_share=0.045)
    _, strength_without = B.shrink_towards_region(raw.drop("w"), n.drop("w"), region_share=0.045)
    assert shrunk["w"] == 0.045
    # The district without respondents enters neither s2 nor v.
    assert strength == pytest.approx(strength_without)
    assert B._shrunk(raw=np.nan, n=0.0, region=0.045, strength=10.0) == 0.045


def test_wolfsburg_chains_school_mix_work_rate_and_class_share():
    inputs = pd.DataFrame({"school_class": ["with", "without"], "work_trip_rate_20_69": [0.50, 0.40],
                           "share_late": [0.02, 0.14], "share_early": [0.02, 0.18]})
    out = B.wolfsburg_conditional_shares(inputs, census_share_with=0.40)
    # working residents: with 0.4 x 0.5 = 0.20, without 0.6 x 0.4 = 0.24 -> 5/11 and 6/11
    assert out["late"] == pytest.approx((5 * 0.02 + 6 * 0.14) / 11)
    assert out["early"] == pytest.approx((5 * 0.02 + 6 * 0.18) / 11)


@pytest.mark.parametrize("damage, message", [
    # A school stratum with positive weight lost its class shares: pandas' sum() would skip it
    # and shrink the Wolfsburg target to the other stratum's small contribution.
    (lambda inputs: inputs.assign(share_late=[0.02, np.nan]), "share_late"),
    # No working resident in either stratum: the mixture has no weight to normalise by.
    (lambda inputs: inputs.assign(work_trip_rate_20_69=[0.0, 0.0]), "total"),
    (lambda inputs: inputs.assign(work_trip_rate_20_69=[0.5, np.nan]), "total"),
])
def test_an_undefined_wolfsburg_mixture_raises(damage, message):
    inputs = pd.DataFrame({"school_class": ["with", "without"], "work_trip_rate_20_69": [0.50, 0.40],
                           "share_late": [0.02, 0.14], "share_early": [0.02, 0.18]})
    with pytest.raises(ValueError, match=message):
        B.wolfsburg_conditional_shares(damage(inputs), census_share_with=0.40)


# --------------------------------------------------------------------------- build_target

def _work_target(region_label="Gesamt"):
    rows = []
    for i, code in enumerate(_KREISE):
        work = 0.30 + 0.01 * i
        rows.append({"ars5": code, "source": "x", "n_effective": 1000,
                     "employed_work": work - 0.02, "employed_nowork": 0.15,
                     "nonemployed_work": 0.02, "nonemployed_nowork": 1 - work - 0.15})
    rows.append({"ars5": region_label, "source": "x", "n_effective": 14000,
                 "employed_work": 0.33, "employed_nowork": 0.15, "nonemployed_work": 0.02,
                 "nonemployed_nowork": 0.50})
    return pd.DataFrame(rows)


def _by_home(region_label="03ZGB"):
    late = {"03101": 0.016, "03102": 0.055, "03151": 0.044, "03153": 0.036, "03154": 0.029,
            "03157": 0.023, "03158": 0.0}
    early = {"03101": 0.055, "03102": 0.165, "03151": 0.106, "03153": 0.131, "03154": 0.105,
             "03157": 0.097, "03158": 0.103}
    n_eff = {"03101": 573.0, "03102": 295.0, "03151": 352.0, "03153": 406.0, "03154": 227.0,
             "03157": 393.0, "03158": 40.0}
    rows = []
    for code in _KREISE:
        if code == "03103":
            rows.append({"code": code, "n_persons": 0, "n_effective": 0.0, "share_early": np.nan,
                         "share_late": np.nan, "share_evening": np.nan})
        else:
            rows.append({"code": code, "n_persons": int(n_eff[code] * 2), "n_effective": n_eff[code],
                         "share_early": early[code], "share_late": late[code], "share_evening": 0.02})
    rows.append({"code": region_label, "n_persons": 5800, "n_effective": 2340.0,
                 "share_early": 0.098, "share_late": 0.029, "share_evening": 0.0157})
    return pd.DataFrame(rows)


def _wolfsburg_inputs():
    return pd.DataFrame({"school_class": ["with", "without"], "work_trip_rate": [0.47, 0.39],
                         "work_trip_rate_20_69": [0.54, 0.50], "n_persons": [442, 258],
                         "n_effective": [108.6, 122.2], "share_early": [0.0196, 0.1847],
                         "share_late": [0.0191, 0.1280]})


def _census():
    # Wolfsburg has its own school mix and differing age bands: pooled share (400 + 4 x 250) / 5000 = 0.28.
    rows = []
    for code in _KREISE:
        for band in ("20_29", "30_39", "40_49", "50_59", "60_69"):
            n_with = (400.0 if band == "20_29" else 250.0) if code == "03103" else 500.0
            rows.append({"kreis": code, "age_band": band, "n_with": n_with, "n_completed": 1000.0})
    return pd.DataFrame(rows)


def test_the_destination_row_chains_wolfsburgs_census_mix(targets):
    # Hand-computed: weights with 0.28 x 0.54 = 0.1512, without 0.72 x 0.50 = 0.36; early
    # (0.1512 x 0.0196 + 0.36 x 0.1847) / 0.5112 = 0.135868, late 0.095790; work share 0.32.
    row = targets["destination"].set_index("ars5").loc["03103"]
    assert row["early"] == pytest.approx(0.0435, abs=1e-9)
    assert row["late"] == pytest.approx(0.0307, abs=1e-9)
    assert row["source"] == "srv_wolfsburg_workplace_by_school_class"


@pytest.fixture(scope="module")
def targets():
    return {rule: B.build_target(_work_target(), _by_home(), _wolfsburg_inputs(), _census(),
                                 wolfsburg_rule=rule)
            for rule in ("destination", "salzgitter", "region")}


def test_every_district_and_the_region_row_are_present(targets):
    table = targets["destination"]
    assert list(table.columns) == ["ars5", "source", "n_effective", "early", "late", "evening", "other"]
    assert sorted(table["ars5"]) == sorted(_KREISE + (B.REGION_ROW,))
    # Leading zeros survive.
    assert all(code.startswith("03") for code in table["ars5"] if code != B.REGION_ROW)


def test_class_shares_stay_inside_the_work_share(targets):
    work = _work_target().set_index("ars5")
    work_share = work["employed_work"] + work["nonemployed_work"]
    for table in targets.values():
        t = table.set_index("ars5")
        shifts = t["early"] + t["late"] + t["evening"]
        assert (shifts <= work_share.reindex(t.index) + 1e-4).all()
        assert ((t[["early", "late", "evening", "other"]].sum(axis=1) - 1).abs() <= 1e-3).all()
        assert (t[["early", "late", "evening", "other"]] >= 0).all().all()


def test_the_three_wolfsburg_rules_differ_only_in_the_wolfsburg_row(targets):
    base = targets["destination"].set_index("ars5")
    for rule in ("salzgitter", "region"):
        other = targets[rule].set_index("ars5")
        pd.testing.assert_frame_equal(base.drop(index="03103"), other.drop(index="03103"))
        assert not np.allclose(base.loc["03103", ["early", "late"]].astype(float),
                               other.loc["03103", ["early", "late"]].astype(float))
    # The salzgitter rule copies Salzgitter's conditional shares onto Wolfsburg's work share.
    work = _work_target().set_index("ars5")
    ratio = (work.loc["03103", "employed_work"] + work.loc["03103", "nonemployed_work"]) / (
        work.loc["03102", "employed_work"] + work.loc["03102", "nonemployed_work"])
    salzgitter = targets["salzgitter"].set_index("ars5")
    assert salzgitter.loc["03103", "late"] == pytest.approx(salzgitter.loc["03102", "late"] * ratio, abs=2e-4)


def test_the_evening_share_is_regional_in_every_wolfsburg_variant(targets):
    work = _work_target().set_index("ars5")
    for table in targets.values():
        t = table.set_index("ars5")
        for code in t.index:
            work_share = work.loc[code, "employed_work"] + work.loc[code, "nonemployed_work"]
            assert t.loc[code, "evening"] == pytest.approx(round(work_share * 0.0157, 4), abs=1e-9)


@pytest.mark.parametrize("work_label, srv_label", [("Gesamt", "03ZGB"), ("03ZGB", "03ZGB"),
                                                    ("Gesamt", "Gesamt"), ("03ZGB", "Gesamt")])
def test_the_region_row_survives_the_join_under_either_spelling(work_label, srv_label):
    table = B.build_target(_work_target(work_label), _by_home(srv_label), _wolfsburg_inputs(), _census())
    region = table.set_index("ars5").loc[B.REGION_ROW]
    assert region["late"] == pytest.approx(round((0.33 + 0.02) * 0.029, 4))
    assert len(table) == 9


def test_a_missing_district_row_raises():
    work = _work_target()
    with pytest.raises(ValueError, match="eight district rows"):
        B.build_target(work[work["ars5"] != "03158"], _by_home(), _wolfsburg_inputs(), _census())


def test_the_committed_target_is_the_build_of_the_committed_inputs(tmp_path):
    """A rule change without a rebuild (or a hand edit of the table) leaves a stale committed target.

    The ``Built`` line carries the build date and is the only line left out of the comparison.
    """
    from pathlib import Path
    data = Path(B.__file__).resolve().parents[1] / "eqasim-data" / "data" / "braunschweig"
    committed = data / "targets" / B.OUT_NAME
    inputs = {rel: data / rel for rel in (B.WORK_TARGET, B.BY_HOME, B.WOLFSBURG_INPUTS, B.CENSUS)}
    assert committed.is_file() and all(path.is_file() for path in inputs.values())  # all committed
    table = B.build_target(
        pd.read_csv(inputs[B.WORK_TARGET], comment="#", dtype={"ars5": str}),
        pd.read_csv(inputs[B.BY_HOME], comment="#", dtype={"code": str}),
        pd.read_csv(inputs[B.WOLFSBURG_INPUTS], comment="#"),
        pd.read_csv(inputs[B.CENSUS], comment="#", dtype={"kreis": str, "age_band": str}),
        wolfsburg_rule="destination")
    rebuilt = tmp_path / B.OUT_NAME
    B.write_target(table, rebuilt, B.header_lines(
        table, "destination", {Path(rel).name: B._input_sha256(path) for rel, path in inputs.items()}))

    def lines(path):
        return [line for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith("# Built ")]
    assert lines(committed) == lines(rebuilt)


# --------------------------------------------------------------------------- the CLI refuses an incomplete table

def _committed_inputs_copy(tmp_path):
    """A copy of the committed inputs of the builder under ``tmp_path/data`` (the CLI's ``--data``)."""
    import shutil
    from pathlib import Path
    data = Path(B.__file__).resolve().parents[1] / "eqasim-data" / "data" / "braunschweig"
    copy = tmp_path / "data"
    for rel in (B.WORK_TARGET, B.BY_HOME, B.WOLFSBURG_INPUTS, B.CENSUS):
        (copy / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(data / rel, copy / rel)
    return data, copy


def _edit_by_home(copy, edit, rel=None):
    """Rewrite the SrV table by home district of the copy (or the input ``rel``) through ``edit(frame)``, keeping its
    comment header."""
    path = copy / (rel or B.BY_HOME)
    text = path.read_text(encoding="utf-8")
    header = "".join(line + "\n" for line in text.splitlines() if line.startswith("#"))
    frame = edit(pd.read_csv(path, comment="#", dtype={"code": str}))
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(header)
        frame.to_csv(handle, index=False, lineterminator="\n")


def test_the_cli_rebuilds_the_committed_target_from_a_copy_of_the_inputs(tmp_path):
    """Positive control of the refusals below: the unchanged copy builds the committed table."""
    data, copy = _committed_inputs_copy(tmp_path)
    out = tmp_path / "out"
    assert B.main(["--data", str(copy), "--out-dir", str(out)]) == 0

    def lines(path):
        return [line for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith("# Built ")]
    assert lines(out / B.OUT_NAME) == lines(data / "targets" / B.OUT_NAME)


@pytest.mark.parametrize("column", ["share_late", "share_early"])
def test_the_cli_refuses_a_surveyed_district_with_a_sample_but_a_missing_share(tmp_path, column):
    _, copy = _committed_inputs_copy(tmp_path)
    _edit_by_home(copy, lambda frame: frame.assign(**{column: frame[column].where(frame["code"] != "03101")}))
    out = tmp_path / "out"
    with pytest.raises(ValueError, match=rf"03101.*{column}|{column}.*03101"):
        B.main(["--data", str(copy), "--out-dir", str(out)])
    assert not (out / B.OUT_NAME).exists()  # nothing published


def test_the_cli_refuses_a_missing_effective_sample_size(tmp_path):
    # a missing n would read as "no sample" (n > 0 is False for NaN) and silently give the region share
    _, copy = _committed_inputs_copy(tmp_path)
    _edit_by_home(copy, lambda frame: frame.assign(n_effective=frame["n_effective"].where(frame["code"] != "03102")))
    with pytest.raises(ValueError, match="03102.*n_effective|n_effective.*03102"):
        B.main(["--data", str(copy), "--out-dir", str(tmp_path / "out")])


def test_a_surveyed_district_without_a_sample_takes_the_region_share_through_the_cli(tmp_path):
    """The explicit zero-sample rule stays: n_effective 0 and no share give the region share."""
    _, copy = _committed_inputs_copy(tmp_path)
    _edit_by_home(copy, lambda frame: frame.assign(
        n_effective=frame["n_effective"].where(frame["code"] != "03158", 0.0),
        share_early=frame["share_early"].where(frame["code"] != "03158"),
        share_late=frame["share_late"].where(frame["code"] != "03158")))
    out = tmp_path / "out"
    assert B.main(["--data", str(copy), "--out-dir", str(out)]) == 0
    table = pd.read_csv(out / B.OUT_NAME, comment="#", dtype={"ars5": str}).set_index("ars5")
    by_home = pd.read_csv(copy / B.BY_HOME, comment="#", dtype={"code": str}).set_index("code")
    work = pd.read_csv(copy / B.WORK_TARGET, comment="#", dtype={"ars5": str}).set_index("ars5")
    work_share = work.loc["03158", "employed_work"] + work.loc["03158", "nonemployed_work"]
    assert table.loc["03158", "late"] == pytest.approx(round(work_share * by_home.loc["03ZGB", "share_late"], 4))


@pytest.mark.parametrize("damage, message", [
    (lambda t: t.assign(late=t["late"].where(t["ars5"] != "03101")), "finite"),
    (lambda t: t.assign(other=t["other"].where(t["ars5"] != "03101", -0.01)), "negative"),
    (lambda t: t.assign(other=t["other"].where(t["ars5"] != "03101", 0.5)), "sum"),
    # the row still sums to one, but more people have a shift day than a work trip at all
    (lambda t: t.assign(early=t["early"].where(t["ars5"] != "03101", t["early"] + 0.5),
                        other=t["other"].where(t["ars5"] != "03101", t["other"] - 0.5)), "work share"),
])
def test_the_share_check_before_writing_refuses_an_invalid_table(targets, tmp_path, damage, message):
    table = damage(targets["destination"])
    with pytest.raises(ValueError, match=message):
        B.validate_target_shares(table)
    with pytest.raises(ValueError, match=message):
        B.write_target(table, tmp_path / B.OUT_NAME, ["header"])
    assert not (tmp_path / B.OUT_NAME).exists()
    B.validate_target_shares(targets["destination"])  # the valid table passes


# --------------------------------------------------------------------------- the classes are mutually exclusive

def test_the_cli_refuses_shift_shares_that_sum_to_more_than_every_worker(tmp_path):
    """Each share inside [0, 1], but early + late + evening above one: the classes exclude each other, so such a
    district (or the region) would publish more shift workers than persons with a work trip."""
    _, copy = _committed_inputs_copy(tmp_path)
    _edit_by_home(copy, lambda frame: frame.assign(share_early=0.75, share_late=0.65, share_evening=0.10))
    out = tmp_path / "out"
    with pytest.raises(ValueError, match=r"early \+ late \+ evening") as error:
        B.main(["--data", str(copy), "--out-dir", str(out)])
    assert "03101" in str(error.value) and B.REGION_ROW in str(error.value)
    assert not (out / B.OUT_NAME).exists()  # nothing published


@pytest.mark.parametrize("column, value", [("share_late", 1.5), ("share_early", -0.1), ("share_late", 0.9)])
def test_the_cli_refuses_a_wolfsburg_school_stratum_with_an_impossible_share(tmp_path, column, value):
    """A share of a positive-weight school stratum outside [0, 1], or two shares summing above one (0.9 late
    beside the committed early share of the stratum), still gave a finite mixture: refused before aggregation."""
    _, copy = _committed_inputs_copy(tmp_path)
    _edit_by_home(copy, lambda frame: frame.assign(**{column: frame[column].where(frame["school_class"] != "without",
                                                                                 value)}), rel=B.WOLFSBURG_INPUTS)
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="without"):
        B.main(["--data", str(copy), "--out-dir", str(out)])
    assert not (out / B.OUT_NAME).exists()


# --------------------------------------------------------------------------- the work share is a population share

def _edit_work(frame, code, **values):
    """``frame`` (a work target) with ``values`` in the row of ``code``; ``None`` writes a missing value."""
    frame = frame.copy()
    for column, value in values.items():
        frame[column] = frame[column].astype(float)
        frame.loc[frame["ars5"] == code, column] = np.nan if value is None else value
    return frame


def test_the_cli_refuses_individually_plausible_but_jointly_impossible_work_shares(tmp_path):
    """0.90 employed with a work trip and 0.40 not employed with one: each inside [0, 1], together 130 % of the
    residents of 03101 with a work trip. The source row is refused before it multiplies or bounds any share."""
    _, copy = _committed_inputs_copy(tmp_path)
    _edit_by_home(copy, lambda frame: _edit_work(frame, "03101", employed_work=0.90, nonemployed_work=0.40),
                  rel=B.WORK_TARGET)
    out = tmp_path / "out"
    with pytest.raises(ValueError, match="03101") as error:
        B.main(["--data", str(copy), "--out-dir", str(out)])
    assert "work share" in str(error.value) and "row sum" in str(error.value)
    assert not (out / B.OUT_NAME).exists()  # nothing published


@pytest.mark.parametrize("damage, message", [
    # the four cells still sum to one, but a category share is negative: the work share is above one
    ({"employed_work": 0.90, "employed_nowork": -0.25, "nonemployed_work": 0.40, "nonemployed_nowork": -0.05},
     "negative"),
    ({"nonemployed_work": None}, "finite"),
    ({"employed_nowork": 0.2613}, "row sum"),  # 0.1 too much: beyond the rounding of four 4-decimal cells
])
def test_a_work_target_row_that_is_no_probability_row_is_refused(damage, message):
    work = _edit_work(_work_target(), "03101", **damage)
    with pytest.raises(ValueError, match=message) as error:
        B._work_share(work)
    assert "03101" in str(error.value)


def test_a_work_target_row_off_by_its_published_rounding_is_accepted():
    """Positive control: four cells rounded to 4 decimals can leave the row up to 2e-4 off one."""
    work = _work_target()
    work.loc[work["ars5"] == "03101", "employed_nowork"] += 1.9e-4
    share = B._work_share(work)
    assert share["03101"] == pytest.approx(0.30)
    assert ((share >= 0) & (share <= 1)).all()
