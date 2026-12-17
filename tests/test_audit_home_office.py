"""Cross-environment and disclosure contract for the offline #419 audit."""
import json

import pandas as pd
import pytest

from scripts import audit_home_office as cli


def test_reference_transfer_restricts_rows_and_rejects_stale_factors(tmp_path):
    factors = tmp_path / "weights.csv"
    factors.write_text("test\n", encoding="utf-8")
    fields = ["weight_variant", "geography", "age_band", "school_class", "measure",
              "n_persons", "n_households", "kish_persons", "weighted_base", "share"]
    rows = [[weight, area, "all", "all", measure, 250, 170, 140, 400, share]
            for weight in ["plain", "school_corrected"] for area in ["03101", "zgb"]
            for measure, share in zip(["full_home", "own_trip", "neither"], [.15, .60, .25])]
    srv = pd.DataFrame(rows, columns=fields)
    srv["HHNR"] = 1234567
    srv.attrs["input_sha256"] = {"persons": "a" * 64}
    srv.attrs["covered_municipalities"] = ["03101000"]
    package = cli.regional_reference(srv, factors)
    assert "HHNR" not in json.dumps(package)
    result = cli.checked_reference(package, factors)
    assert set(result.geography) == {"zgb"}
    assert len(result) == 6
    factors.write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError, match="factor"):
        cli.checked_reference(package, factors)


def test_writer_rejects_identifier_columns_and_does_not_partially_export(tmp_path):
    frames = {name: pd.DataFrame({"n": [100]}) for name in cli.OUTPUTS}
    frames["behaviour"]["effective_H_ID"] = 100
    with pytest.raises(ValueError, match="identifier"):
        cli.write_report(tmp_path, frames, {})
    assert not list(tmp_path.iterdir())


def test_published_table_number_is_not_a_personal_identifier(tmp_path):
    frames = {name: pd.DataFrame({"n": [100]}) for name in cli.OUTPUTS}
    frames["survey_comparison"]["table_id"] = "P35"
    cli.write_report(tmp_path, frames, {"run": "fixture"})
    assert len(list(tmp_path.glob("*.csv"))) == 4
    assert (tmp_path / "provenance.json").is_file()


def test_reference_trusts_only_matched_samples_and_valid_input_hashes(tmp_path):
    factors = tmp_path / "weights.csv"
    factors.write_text("test\n", encoding="utf-8")
    frame = pd.DataFrame([
        [weight, "zgb", "all", "all", measure, 250, 170, 140, 400, share]
        for weight in ["plain", "school_corrected"]
        for measure, share in zip(["full_home", "own_trip", "neither"], [.15, .60, .25])
    ], columns=cli.FIELDS)
    frame.attrs.update(input_sha256={"persons": "a" * 64}, covered_municipalities=["03101000"])
    package = cli.regional_reference(frame, factors)
    with pytest.raises(ValueError, match="provenance"):
        cli.checked_reference({**package, "input_sha256": {"person_id": "unexpected"}}, factors)
    package["rows"][0]["n_persons"] += 1
    with pytest.raises(ValueError, match="respondent"):
        cli.checked_reference(package, factors)


@pytest.fixture
def own_work_package():
    rows = [
        {"population": population, "status": status, "weight_variant": weight, "n_persons": 60,
         "own_share": .55, "business_only_share": None, "reference_state": "available"}
        for population in ("employment_status_14plus", "employment_status_14plus_day", "employed_809")
        for status in ("employed", "full_time", "part_time", "marginal", "apprentice")
        if not (population == "employed_809" and status == "apprentice")
        for weight in ("plain", "school_corrected")
    ]
    for row in rows:
        if row["population"] == "employment_status_14plus" and row["status"] in ("apprentice", "marginal"):
            row.update(reference_state="suppressed", n_persons=None, own_share=None)
        elif row["status"] == "employed":
            row["n_persons"] = 180 if row["population"] == "employed_809" else 240
    srv = pd.DataFrame([
        [weight, "zgb", "all", "all", measure, 180, 170, 140, 400, share]
        for weight in ("plain", "school_corrected")
        for measure, share in zip(("full_home", "own_trip", "neither"), (.15, .60, .25))
    ], columns=cli.FIELDS)
    hashes = {key: "a" * 64 for key in ("persons", "households", "trips", "school_weight_factors")}
    srv.attrs.update(input_sha256=hashes, covered_municipalities=["03101000"],
                     own_work_by_status=pd.DataFrame(rows))
    return cli.regional_reference(srv, cli.FACTORS)


def test_own_work_package_needs_all_source_hashes(own_work_package):
    del own_work_package["input_sha256"]["trips"]
    with pytest.raises(ValueError, match="provenance"):
        cli.checked_own_work_reference(own_work_package, require_available=True)


@pytest.mark.parametrize("status", ["marginal", "apprentice"])
def test_v3_rejects_released_pre_day_pool_members(own_work_package, status):
    for row in own_work_package["own_work_by_status"]:
        if row["population"] == "employment_status_14plus" and row["status"] == status:
            row.update(reference_state="available", n_persons=60, own_share=.55)
    with pytest.raises(ValueError, match="suppressed"):
        cli.checked_own_work_reference(own_work_package, require_available=True)


@pytest.mark.parametrize("status", ["employed", "apprentice"])
def test_v3_rejects_nonadditive_matched_day_counts_under_both_weights(own_work_package, status):
    for row in own_work_package["own_work_by_status"]:
        if row["population"] == "employment_status_14plus_day" and row["status"] == status:
            row["n_persons"] += 1
    with pytest.raises(ValueError, match="denominator"):
        cli.checked_own_work_reference(own_work_package)


def test_own_work_reference_requires_both_primary_populations_and_statuses(own_work_package):
    own_work_package["own_work_by_status"] = [
        row for row in own_work_package["own_work_by_status"]
        if row["population"] == "employment_status_14plus" and row["status"] == "full_time"
    ]
    with pytest.raises(ValueError, match="primary"):
        cli.checked_own_work_reference(own_work_package)


@pytest.mark.parametrize(("population", "status"), [
    ("employment_status_14plus", "part_time"),
    ("employment_status_14plus_day", "employed"),
    ("employment_status_14plus_day", "marginal"),
    ("employment_status_14plus_day", "apprentice"),
])
def test_own_work_pair_requires_available_primary_rates(own_work_package, population, status):
    for row in own_work_package["own_work_by_status"]:
        if row["population"] == population and row["status"] == status:
            row.update(reference_state="suppressed", n_persons=None, own_share=None)
    assert len(cli.checked_own_work_reference(own_work_package)) == 28
    with pytest.raises(ValueError, match="primary"):
        cli.checked_own_work_reference(own_work_package, require_available=True)


def test_protected_pre_day_pair_and_historical_details_do_not_replace_day_comparisons(own_work_package):
    for row in own_work_package["own_work_by_status"]:
        if row["population"] == "employed_809" and row["status"] != "employed":
            row.update(reference_state="suppressed", n_persons=None, own_share=None)
    cli.checked_own_work_reference(own_work_package, require_available=True)
    own_work_package["own_work_by_status"] = [
        row for row in own_work_package["own_work_by_status"]
        if not (row["population"] == "employment_status_14plus_day" and row["status"] == "apprentice")]
    with pytest.raises(ValueError, match="primary"):
        cli.checked_own_work_reference(own_work_package)


def test_v2_cannot_enter_three_arm_comparison(own_work_package):
    own_work_package["own_work_disclosure_version"] = 2
    with pytest.raises(ValueError, match="Rebuild"):
        cli.checked_own_work_reference(own_work_package, require_available=True)


def test_single_archive_rejects_missing_day_support_before_read(tmp_path, own_work_package, monkeypatch):
    for row in own_work_package["own_work_by_status"]:
        if row["population"] == "employment_status_14plus_day" and row["status"] == "apprentice":
            row.update(reference_state="suppressed", n_persons=None, own_share=None)
    reference = tmp_path / "srv.json"
    reference.write_text(json.dumps(own_work_package), encoding="utf-8")
    monkeypatch.setattr(cli, "audit_run", lambda *args, **kwargs: pytest.fail("Archive read before support check"))
    with pytest.raises(SystemExit, match="2"):
        cli.main(["--output", str(tmp_path / "out"), "--own-work-by-status", "--srv-reference",
                  str(reference), "--run-root", str(tmp_path / "arm")])


def test_own_work_reference_requires_the_revised_disclosure_rules(own_work_package):
    del own_work_package["own_work_disclosure_version"]
    with pytest.raises(ValueError, match="Rebuild the SrV reference"):
        cli.checked_own_work_reference(own_work_package)


@pytest.mark.parametrize(("selection", "expected"), [
    (("old",), ("old",)),
    (("off", "on"), ("off", "on")),
    (("off", "off"), ()),
    (("off", "other/on"), ()),
    (("on", "off"), ()),
    (("old", "on"), ()),
    (("off", "on", "old"), ()),
])
def test_own_work_audit_preflights_only_multi_archive_requests(
    tmp_path, monkeypatch, own_work_package, selection, expected,
):
    reference = tmp_path / "srv.json"
    reference.write_text(json.dumps(own_work_package), encoding="utf-8")
    flag = "braunschweig.population.popsim.own_work_by_status_kreis_control"
    for name, state in {"off": "off", "on": "on", "old": None, "other/on": "off"}.items():
        cache = tmp_path / name / "cache"
        cache.mkdir(parents=True)
        config = {flag: state} if state is not None else {}
        (cache / "pipeline.json").write_text(json.dumps({"braunschweig.popsim.stage__run": {"config": config}}),
                                             encoding="utf-8")
    files = []

    def fake_audit(path, output, *args, **kwargs):
        assert path.name == output.name
        files.append(path.relative_to(tmp_path).as_posix())

    monkeypatch.setattr(cli, "audit_run", fake_audit)
    args = ["--output", str(tmp_path / "output"), "--own-work-by-status", "--srv-reference", str(reference)]
    for name in selection:
        args.extend(("--run-root", str(tmp_path / name)))
    if expected:
        cli.main(args)
    else:
        with pytest.raises(SystemExit, match="2"):
            cli.main(args)
    assert tuple(files) == expected


def test_own_work_pair_rejects_output_collision_despite_opposite_flags(tmp_path, own_work_package, monkeypatch):
    reference = tmp_path / "srv.json"
    reference.write_text(json.dumps(own_work_package), encoding="utf-8")
    flag = "braunschweig.population.popsim.own_work_by_status_kreis_control"
    args = ["--output", str(tmp_path / "output"), "--own-work-by-status", "--srv-reference", str(reference)]
    for state in ("off", "on"):
        run = tmp_path / state / "same_name"
        cache = run / "cache"
        cache.mkdir(parents=True)
        (cache / "pipeline.json").write_text(json.dumps({"braunschweig.popsim.stage": {"config": {flag: state}}}),
                                             encoding="utf-8")
        args.extend(("--run-root", str(run)))
    monkeypatch.setattr(cli, "audit_run", lambda *args, **kwargs: pytest.fail("The pair may overwrite a report"))
    with pytest.raises(SystemExit, match="2"):
        cli.main(args)
