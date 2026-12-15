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
