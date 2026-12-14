"""Read-only checks for the handoff to the HBEFA conversion owner."""

import json

import pytest

from tests.emissions_tables import write_tables


def test_original_report_detects_a_renamed_subsegment_even_at_the_same_count(tmp_path, capsys):
    from scripts import check_fleet_hbefa as check

    names = [f"PC LPG/petrol Euro-{stage}_({mode})" for stage in range(2, 7) for mode in ("P", "LPG")]
    names += [f"PC PHEV diesel Euro-{stage}_({mode})" for stage in ("5", "6abc", "6de") for mode in ("D", "El")]
    report = tmp_path / "report.json"
    field = "passenger_car_subsegments_in_no_fleet_key"
    report.write_text(json.dumps({field: names}))
    assert check.main(["--report", str(report)]) == 0
    report.write_text(json.dumps({field: ["renamed", *names[1:]]}))
    with pytest.raises(SystemExit) as exc:
        check.main(["--report", str(report)])
    assert exc.value.code != 0
    error = capsys.readouterr().err
    assert names[0] in error and "renamed" in error


def test_exact_check_rejects_a_cold_rewrite_and_missing_java_average_rows(tmp_path):
    from scripts import check_fleet_hbefa as check

    tables = write_tables(tmp_path)
    keys = [("petrol (4S)", "PC petrol Euro-6c")]
    for family in ("cold", "warm"):
        path = tables[family + "_detailed"]
        header, *source = path.read_text().splitlines()
        rows = [line for line in source if "PC P Euro-6" in line]
        output = [header]
        for size in ("small", "medium", "large"):
            output += [line.replace("not specified;PC P Euro-6", f"{size};PC petrol Euro-6c") for line in rows]
        output += [line.replace("not specified;PC P Euro-6", "not specified;average") for line in rows]
        if family == "warm":
            output += [line.replace("not specified;PC P Euro-6", "average;average") for line in rows]
        path.write_text("\n".join(output) + "\n")

    assert any("cold_detailed" in line and "average" in line for line in check.table_errors(tables, keys))
    cold = tables["cold_detailed"]
    lines = cold.read_text().splitlines()
    lines += [line.replace("not specified;average", "average;average") for line in lines if "not specified" in line]
    cold.write_text("\n".join(lines))
    assert not check.table_errors(tables, keys)
    # Delete one component at the last of the 26 cold patterns. A rewrite could still find it.
    lines = [line for line in lines if not ("NOx" in line and ">12h,1-2km" in line and "large;" in line)]
    cold.write_text("\n".join(lines))
    errors = check.table_errors(tables, keys)
    assert len(errors) == 1 and "cold" in errors[0] and "large" in errors[0] and "PC petrol Euro-6c" in errors[0]
