"""Suppressed municipal workplace counts estimated from the district residual (#709).

The pure estimator is tested on small hand-computed groups; the reader tests drive
``employees.execute`` end to end on a synthetic workbook frame.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pandas as pd
import pytest

from braunschweig.data.census import employees
from braunschweig.data.census import suppressed_cells as S

REPO_ROOT = Path(__file__).resolve().parents[1]


def _municipal(rows):
    return pd.DataFrame(rows, columns=["ags", "value", "suppressed"])


def _priors(mapping):
    return pd.DataFrame({"ags": list(mapping), "prior_value": list(mapping.values())})


def _values(frame):
    return {ags: int(value) for ags, value in zip(frame["ags"], frame["value"])}


def test_residual_is_split_by_prior_shares_and_sums_exactly():
    municipal = _municipal([["03154001", 900.0, False], ["03154004", float("nan"), True],
                            ["03154015", float("nan"), True], ["03154016", float("nan"), True]])
    filled, ledger = S.estimate_suppressed_cells(
        municipal, pd.Series({"03154": 1000}),
        _priors({"03154004": 1.0, "03154015": 7.0, "03154016": 2.0}))
    assert _values(filled) == {"03154001": 900, "03154004": 10, "03154015": 70, "03154016": 20}
    assert filled["estimated"].tolist() == [False, True, True, True]
    assert ledger["estimate"].sum() == 100 and set(ledger["residual"]) == {100}


def test_largest_remainder_gives_the_extra_unit_to_the_lower_ags():
    municipal = _municipal([["03151030", float("nan"), True], ["03151035", float("nan"), True],
                            ["03151036", float("nan"), True]])
    filled, _ = S.estimate_suppressed_cells(
        municipal, pd.Series({"03151": 10}),
        _priors({"03151030": 1.0, "03151035": 1.0, "03151036": 1.0}))
    assert _values(filled) == {"03151030": 4, "03151035": 3, "03151036": 3}


def test_helmstedt_2025_group_with_the_2024_priors():
    municipal = _municipal([["03154004", float("nan"), True], ["03154015", float("nan"), True],
                            ["03154016", float("nan"), True], ["03154999", 24204.0, False]])
    filled, _ = S.estimate_suppressed_cells(
        municipal, pd.Series({"03154": 25686}),
        _priors({"03154004": 17.0, "03154015": 1455.0, "03154016": 12.0}))
    assert _values(filled) == {"03154004": 17, "03154015": 1453, "03154016": 12, "03154999": 24204}


def test_district_without_suppressed_cells_is_untouched():
    municipal = _municipal([["03157001", 40.0, False], ["03157002", 60.0, False]])
    filled, ledger = S.estimate_suppressed_cells(municipal, pd.Series({"03157": 100}), _priors({}))
    assert _values(filled) == {"03157001": 40, "03157002": 60} and ledger.empty


def test_suppressed_cell_without_prior_raises_and_names_the_ags():
    municipal = _municipal([["03151030", float("nan"), True], ["03151001", 5.0, False]])
    with pytest.raises(RuntimeError, match="03151030"):
        S.estimate_suppressed_cells(municipal, pd.Series({"03151": 9}), _priors({}))


def test_negative_residual_raises():
    municipal = _municipal([["03151030", float("nan"), True], ["03151001", 12.0, False]])
    with pytest.raises(RuntimeError, match="negative residual"):
        S.estimate_suppressed_cells(municipal, pd.Series({"03151": 9}), _priors({"03151030": 1.0}))


# ---------------------------------------------------------------------------
# Reader: employees.execute
# ---------------------------------------------------------------------------

LOG_PREFIX = "[braunschweig.employees] suppressed municipal cells:"


class _FakeContext:
    """Minimal synpp-context stand-in; config() takes no default, like synpp at execute time."""

    def __init__(self, config: dict, stages: dict, path: Path) -> None:
        self._config = config
        self._stages = stages
        self._path = path

    def config(self, key):
        return self._config[key]

    def stage(self, name):
        return self._stages[name]

    def path(self):
        return str(self._path)


def _raw(rows):
    return pd.DataFrame(rows, columns=employees.COLUMN_NAMES)


def _codes(ags_list):
    return pd.DataFrame({
        "ags": ags_list,
        "commune_id": [f"{a}0000" for a in ags_list],
        "departement_id": [a[:5] for a in ags_list],
    })


def _context(tmp_path, mode="district_residual", limit=0.02, codes=None, unexplained=0.01):
    priors_path = tmp_path / "priors.csv"
    pd.DataFrame({
        "ags": ["03151030"], "name": ["Dot"], "prior_value": [1.0], "prior_year": [2024],
        "prior_basis": ["published"], "source": ["test"],
    }).to_csv(priors_path, index=False)
    (tmp_path / "employees.xlsx").touch()
    codes = _codes(codes or ["03151001", "03151030", "03151040"])
    return _FakeContext(
        {"data_path": str(tmp_path), "braunschweig.employees_path": "employees.xlsx",
         "braunschweig.employees_suppressed_cells": mode,
         "braunschweig.employees_suppressed_priors_path": "priors.csv",
         "braunschweig.employees_max_estimated_weight_share": limit,
         "braunschweig.employees_max_unexplained_residual_share": unexplained},
        {"eqasim_common.spatial.codes": codes}, tmp_path)


def _rows(district_total):
    return [
        ["03151", "Kreis", district_total, 0, 0, 0, 0, 0],
        ["03151001", "Numeric", 900, 0, 0, 0, 0, 0],
        ["03151030", "Dot", ".", 0, 0, 0, 0, 0],
        ["03151040", "Dash", "-", 0, 0, 0, 0, 0],
    ]


def test_execute_estimates_dot_cells_and_keeps_dash_cells_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(_rows(910)))
    out = employees.execute(_context(tmp_path, limit=0.5))
    weights = dict(zip(out["commune_id"], out["weight"]))
    assert weights == {"031510010000": 900.0, "031510300000": 10.0, "031510400000": 0.0}
    assert out["weight"].sum() == 910
    assert (tmp_path / "suppressed_cells_ledger.csv").exists()


@pytest.mark.parametrize("mode", ["district_residual", "zero"])
def test_execute_writes_the_counts_of_every_dropping_step_to_a_report(tmp_path, monkeypatch, mode):
    # Fixture rows: the Landkreis total, a numeric municipality, a "." cell, a "-" cell; one row has no
    # AGS and one lies in a Kreis outside the scope.
    rows = _rows(910) + [[None, "Footnote", 0, 0, 0, 0, 0, 0], ["03999001", "Elsewhere", 5, 0, 0, 0, 0, 0]]
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(rows))
    employees.execute(_context(tmp_path, mode=mode, limit=0.5))
    report = json.loads((tmp_path / "employees_report.json").read_text(encoding="utf-8"))
    assert report["mode"] == mode and report["completed"] is True
    assert (report["rows_read"], report["rows_without_ags_dropped"]) == (6, 1)
    assert (report["landkreis_aggregate_rows_excluded"], report["rows_outside_scope_dropped"]) == (1, 1)
    assert (report["municipal_rows"], report["dash_rows_kept_as_zero"], report["dot_cells_found"]) == (3, 1, 1)
    assert report["coerce_int"]["marker_dot_coerced_to_zero"] == 1
    assert report["coerce_int"]["marker_dash_coerced_to_zero"] == 1
    assert report["coerce_int"]["unexplained_non_numeric_coerced_to_zero"] == 0
    assert report["ags_merge"]["rows_matched"] == 3 and report["ags_merge"]["ags_unmatched"] == 0
    if mode == "district_residual":
        assert report["suppressed_cells"]["cells_estimated"] == 1
        assert report["suppressed_cells"]["estimated_weight"] == 10
        assert report["output"]["total_weight"] == 910
    else:
        assert report["suppressed_cells"] == {"cells_estimated": 0, "cells_coerced_to_zero": 1}
        assert report["output"]["total_weight"] == 900


def test_a_failed_report_write_does_not_replace_the_failure_of_the_stage(tmp_path, monkeypatch):
    def unreadable(*args, **kwargs):
        raise RuntimeError("workbook unreadable")

    monkeypatch.setattr(employees.pd, "read_excel", unreadable)
    context = _context(tmp_path)
    context._path = tmp_path / "missing_stage_directory"
    with pytest.raises(RuntimeError, match="workbook unreadable"):
        employees.execute(context)


def test_zero_mode_does_not_raise_on_landkreis_rows_and_gives_the_same_output(tmp_path, monkeypatch):
    # The previous reader ignored the Landkreis rows: a duplicated total and a non-numeric total are
    # no reason to stop in the mode that is documented as that reader.
    clean = _rows(910)
    broken = clean + [clean[0], ["03154", "Kreis without a number", "x", 0, 0, 0, 0, 0]]
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(clean))
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    expected = employees.execute(_context(tmp_path / "a", mode="zero"))
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(broken))
    out = employees.execute(_context(tmp_path / "b", mode="zero"))
    pd.testing.assert_frame_equal(out, expected)


def test_execute_zero_mode_is_byte_identical_to_the_previous_reader(tmp_path, monkeypatch):
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(_rows(910)))
    ctx = _context(tmp_path, mode="zero")
    (tmp_path / "priors.csv").unlink()  # the priors file must never be opened in zero mode
    out = employees.execute(ctx)
    expected = pd.DataFrame({
        "commune_id": ["031510010000", "031510300000", "031510400000"],
        "weight": [900.0, 0.0, 0.0],
    })
    pd.testing.assert_frame_equal(out, expected)


def test_execute_raises_when_the_estimated_share_exceeds_the_limit(tmp_path, monkeypatch):
    # residual 100 of a district total of 1000 = 10 % estimated weight share > 2 %
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(_rows(1000)))
    with pytest.raises(RuntimeError, match=r"10\.0\s*%"):
        employees.execute(_context(tmp_path, limit=0.02))


def test_execute_logs_the_estimated_rate(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(_rows(910)))
    employees.execute(_context(tmp_path, limit=0.5))
    lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.startswith(LOG_PREFIX)]
    assert len(lines) == 1
    # one of the three municipal rows is estimated; its 10 of 910 employees are 1.10 % of the total
    assert "1/3 rows estimated" in lines[0]
    assert "estimated weight 10 of 910" in lines[0] and "(1.10%" in lines[0]


def test_execute_raises_for_a_dot_cell_in_a_kreisfreie_stadt_and_names_the_way_out(
        tmp_path, monkeypatch):
    # A kreisfreie Stadt is its own district: there is no Landkreis total to take a residual from.
    # Zero mode would count the cell as 0; the default mode must fail loudly instead.
    raw = _raw([["03101", "Braunschweig, krfr. Stadt", ".", 0, 0, 0, 0, 0]] + _rows(910))
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: raw)
    ctx = _context(tmp_path, limit=0.5, codes=["03101000", "03151001", "03151030", "03151040"])
    with pytest.raises(RuntimeError, match="03101000") as error:
        employees.execute(ctx)
    assert "no district total" in str(error.value) and "employees_suppressed_cells = zero" in str(error.value)


def _plain_kreis_rows(district_total, municipal_values):
    rows = [["03151", "Kreis", district_total, 0, 0, 0, 0, 0]]
    for number, value in enumerate(municipal_values, start=1):
        rows.append([f"0315100{number}", f"Gemeinde {number}", value, 0, 0, 0, 0, 0])
    return rows


def test_positive_residual_without_a_suppressed_cell_warns_below_one_percent(
        tmp_path, monkeypatch, capsys):
    # 5 of 1000 = 0.5 % of the district total is unexplained: warning, no raise.
    monkeypatch.setattr(employees.pd, "read_excel",
                        lambda *a, **k: _raw(_plain_kreis_rows(1000, [600, 395])))
    out = employees.execute(_context(tmp_path, codes=["03151001", "03151002"]))
    assert out["weight"].sum() == 995
    assert "WARNING" in capsys.readouterr().out


def test_positive_residual_without_a_suppressed_cell_raises_above_one_percent(
        tmp_path, monkeypatch):
    # 20 of 1000 = 2 % of the district total is unexplained: the disclosed cells do not add up.
    monkeypatch.setattr(employees.pd, "read_excel",
                        lambda *a, **k: _raw(_plain_kreis_rows(1000, [600, 380])))
    with pytest.raises(RuntimeError, match=r"positive residual 20 \(2\.00%"):
        employees.execute(_context(tmp_path, codes=["03151001", "03151002"]))


def test_the_unexplained_residual_bound_is_a_config_key(tmp_path, monkeypatch):
    # 5 of 1000 = 0.5 % is below the default bound (warning only) and above a bound of 0.1 %.
    monkeypatch.setattr(employees.pd, "read_excel",
                        lambda *a, **k: _raw(_plain_kreis_rows(1000, [600, 395])))
    with pytest.raises(RuntimeError, match="employees_max_unexplained_residual_share"):
        employees.execute(_context(tmp_path, codes=["03151001", "03151002"], unexplained=0.001))


def test_execute_raises_on_a_negative_residual(tmp_path, monkeypatch):
    # The disclosed municipal values (900) already exceed the district total (800).
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(_rows(800)))
    with pytest.raises(RuntimeError, match="negative residual"):
        employees.execute(_context(tmp_path, limit=0.5))


def test_execute_rejects_an_unknown_mode(tmp_path, monkeypatch):
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(_rows(910)))
    with pytest.raises(ValueError, match="employees_suppressed_cells"):
        employees.execute(_context(tmp_path, mode="interpolate"))


def test_execute_raises_when_the_priors_file_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(_rows(910)))
    ctx = _context(tmp_path, limit=0.5)
    (tmp_path / "priors.csv").unlink()
    with pytest.raises(RuntimeError, match="priors table missing"):
        employees.execute(ctx)


def test_duplicate_landkreis_total_rows_raise_and_name_the_kreis(tmp_path, monkeypatch):
    rows = _rows(910)
    monkeypatch.setattr(employees.pd, "read_excel",
                        lambda *a, **k: _raw(rows + [rows[0]]))
    with pytest.raises(RuntimeError, match="Duplicate Landkreis total rows.*03151"):
        employees.execute(_context(tmp_path, limit=0.5))


@pytest.mark.parametrize("cell", [None, "x"])
def test_an_empty_or_unparseable_count_raises_in_residual_mode_and_stays_zero_in_zero_mode(
        tmp_path, monkeypatch, cell):
    # District 1000, disclosed 980, one "." cell and one cell that is neither a number nor the zero
    # marker "-". Read as 0 it would push its own share into the residual of the "." cell (estimate 20
    # instead of an unknown split); the residual estimator must refuse it and name the district.
    rows = [["03151", "Kreis", 1000, 0, 0, 0, 0, 0], ["03151001", "Numeric", 980, 0, 0, 0, 0, 0],
            ["03151030", "Dot", ".", 0, 0, 0, 0, 0], ["03151040", "Blank", cell, 0, 0, 0, 0, 0]]
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(rows))
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    with pytest.raises(RuntimeError, match=r"03151\b.*03151040"):
        employees.execute(_context(tmp_path / "a", limit=0.5))
    # Mode zero keeps the legacy reading: the cell counts as 0, like the "." cell.
    out = employees.execute(_context(tmp_path / "b", mode="zero"))
    assert dict(zip(out["commune_id"], out["weight"])) == {
        "031510010000": 980.0, "031510300000": 0.0, "031510400000": 0.0}


def test_a_duplicated_municipal_row_raises_and_names_the_ags(tmp_path, monkeypatch):
    # Summed, the duplicated 3 would give the "." cell 920 - 906 = 14 instead of 920 - 903 = 17.
    rows = [["03151", "Kreis", 920, 0, 0, 0, 0, 0], ["03151001", "Numeric", 900, 0, 0, 0, 0, 0],
            ["03151040", "Small", 3, 0, 0, 0, 0, 0], ["03151030", "Dot", ".", 0, 0, 0, 0, 0],
            ["03151040", "Small", 3, 0, 0, 0, 0, 0]]
    monkeypatch.setattr(employees.pd, "read_excel", lambda *a, **k: _raw(rows))
    with pytest.raises(RuntimeError, match="Duplicate municipal AGS.*03151040"):
        employees.execute(_context(tmp_path, limit=0.5))


def _validate_context(tmp_path, mode):
    return _FakeContext(
        {"data_path": str(tmp_path), "braunschweig.employees_path": "employees.xlsx",
         "braunschweig.employees_suppressed_cells": mode,
         "braunschweig.employees_suppressed_priors_path": "priors.csv"},
        {}, tmp_path)


def _write_priors(path, prior_value):
    path.write_text(f"ags,prior_value\n03151030,{prior_value}\n", encoding="utf-8")


def test_validate_token_follows_the_content_of_the_inputs_not_their_size(tmp_path):
    # A size-based token keeps the cache valid when a prior is changed to a value of the same
    # length (2077 -> 2078), and when a workbook cell changes without changing the file size.
    (tmp_path / "employees.xlsx").write_bytes(b"workbook-A")
    priors = tmp_path / "priors.csv"
    _write_priors(priors, 2077)
    ctx = _validate_context(tmp_path, "district_residual")
    token_before = employees.validate(ctx)

    _write_priors(priors, 2078)
    assert employees.validate(ctx) != token_before
    _write_priors(priors, 2077)
    assert employees.validate(ctx) == token_before

    (tmp_path / "employees.xlsx").write_bytes(b"workbook-B")
    assert employees.validate(ctx) != token_before


def test_validate_token_in_zero_mode_does_not_depend_on_the_priors_table(tmp_path):
    (tmp_path / "employees.xlsx").write_bytes(b"workbook-A")
    ctx = _validate_context(tmp_path, "zero")
    token_without_priors = employees.validate(ctx)  # no priors file exists: must not raise
    _write_priors(tmp_path / "priors.csv", 2077)
    assert employees.validate(ctx) == token_without_priors


# The residuals below belong to this vintage of the workbook (GENESIS 13111-01-03-5, 30 June 2025).
_PINNED_WORKBOOK_SHA256 = "045932305a5d58492a5b777b2db16559849e6600ccfd93bcad45954853598076"


def test_real_2025_workbook_residuals(tmp_path):
    data_path = REPO_ROOT / "eqasim-data" / "data"
    workbook = data_path / "braunschweig" / "13111-01-03-5.xlsx"
    priors = data_path / "braunschweig" / "svb" / "svb_workplace_suppressed_cell_priors.csv"
    if not workbook.exists() or not priors.exists():
        pytest.skip("real workbook or priors table not present in this checkout")
    if hashlib.sha256(workbook.read_bytes()).hexdigest() != _PINNED_WORKBOOK_SHA256:
        pytest.skip("the local workbook is another vintage than the one whose residuals this test pins "
                    "(SHA-256 differs from _PINNED_WORKBOOK_SHA256); re-pin the values for the new vintage")
    _assert_real_workbook(data_path, tmp_path)


# The study scope of the work gravity model: five Landkreise and three kreisfreie Staedte.
_SCOPE_LANDKREISE = {"03151", "03153", "03154", "03157", "03158"}
_SCOPE_KREISFREI = {"03101", "03102", "03103"}


def _assert_real_workbook(data_path, out_dir):
    """Drive ``employees.execute`` on the real workbook, in district_residual mode, with the
    committed priors; the codes frame is built from the workbook's own in-scope rows."""
    raw = pd.read_excel(data_path / "braunschweig" / "13111-01-03-5.xlsx", header=None,
                        skiprows=8, names=employees.COLUMN_NAMES)
    ags = raw["ags"].dropna().astype(str).str.strip()
    in_scope = sorted(
        {a for a in ags if len(a) == 8 and a[:5] in _SCOPE_LANDKREISE | _SCOPE_KREISFREI}
        | {a + "000" for a in ags if a in _SCOPE_KREISFREI})
    context = _FakeContext(
        {"data_path": str(data_path),
         "braunschweig.employees_path": "braunschweig/13111-01-03-5.xlsx",
         "braunschweig.employees_suppressed_cells": "district_residual",
         "braunschweig.employees_suppressed_priors_path":
             "braunschweig/svb/svb_workplace_suppressed_cell_priors.csv",
         "braunschweig.employees_max_estimated_weight_share": 0.02,
         "braunschweig.employees_max_unexplained_residual_share": 0.01},
        {"eqasim_common.spatial.codes": _codes(in_scope)}, out_dir)
    out = employees.execute(context)
    ledger = pd.read_csv(Path(out_dir) / "suppressed_cells_ledger.csv", dtype={"kreis": str, "ags": str})
    assert {k: int(v) for k, v in zip(ledger["kreis"], ledger["residual"])} == {
        "03151": 1689, "03154": 1482}
    assert int(ledger["estimate"].sum()) == 3171
    assert out["weight"].sum() == 474370.0
