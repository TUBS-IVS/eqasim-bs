"""Side-by-side sheet of the share of commuters who leave the region (survey, register, model; #357).

Covers ``scripts/compare_outbound_commute_sources.py``: the reader of the BA exports (German thousands dots),
the register shares with and without pooled small flows, the employees file read by its header text, the model
shares from the run summary, and the Gemeinde-table check. Every expected value is computed by hand from the
tiny inputs below; the real BA files are local-only and are not read here.
"""
import importlib.util
from pathlib import Path

import pandas as pd
import pytest

REPO = Path(__file__).resolve().parents[1]
BA_HEADER = ('"Wohnort";"Regionalschlüssel";"Arbeitsort";"Regionalschlüssel";"Insgesamt";"Männer";"Frauen";'
             '"Deutsche";"Ausländer";"Auszubildende"')


def _load():
    spec = importlib.util.spec_from_file_location("compare_outbound_commute_sources",
                                                  REPO / "scripts" / "compare_outbound_commute_sources.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


C = _load()


def _write_ba(path, rows, extra_meta=()):
    lines = ['"Land";"Niedersachsen"', '"Gebietsstand";"Juni 2025"', '"Berichtsmonat";"Juni 2025"',
             '"Datenstand";"Januar 2026"', *extra_meta, '""', '"Thema:";"Auspendler Kreise"', BA_HEADER]
    for origin, code, dest, dest_code, total in rows:
        lines.append(f'"{origin}";"{code}";"{dest}";"{dest_code}";"{total}";"0";"0";"0";"0";"0"')
    lines += ['""', '"Exportdatum: ";"24.04.2026";"9:34:30"', '"© Statistik der Bundesagentur für Arbeit"']
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")


def test_ba_export_raises_on_a_data_row_after_a_row_that_ends_the_data(tmp_path):
    # A row without a code ends the data; the row after it would be dropped without notice.
    path = tmp_path / "ba.csv"
    _write_ba(path, [("Braunschweig", "03101", "Insgesamt", "0", "10"), ("", "", "", "", "0"),
                     ("Braunschweig", "03101", "Salzgitter", "03102", "7")])
    with pytest.raises(ValueError, match="follow a row"):
        C.read_ba_export(path)


def test_ba_export_reads_dots_as_thousands_separators(tmp_path):
    path = tmp_path / "ba.csv"
    _write_ba(path, [("Braunschweig, Stadt", "03101", "Auspendler insgesamt", "0", "38.720"),
                     ("Braunschweig, Stadt", "03101", "Hannover", "03241", "1.234.567"),
                     ("Braunschweig, Stadt", "03101", "Wolfsburg", "03103", "640")])
    frame = C.read_ba_export(path)
    assert frame["total"].tolist() == [38720, 1234567, 640]
    assert frame["dest_code"].tolist() == ["0", "03241", "03103"]
    assert frame.attrs["berichtsmonat"] == "Juni 2025"
    assert frame.attrs["datenstand"] == "Januar 2026"


@pytest.mark.parametrize("bad", ["3.8", "12.34", ".", "-", ""])
def test_ba_export_raises_on_a_value_that_is_no_count(tmp_path, bad):
    path = tmp_path / "ba.csv"
    _write_ba(path, [("Braunschweig, Stadt", "03101", "Auspendler insgesamt", "0", bad)])
    with pytest.raises(ValueError, match="not a count"):
        C.read_ba_export(path)


def _flows(rows):
    return pd.DataFrame(rows, columns=["origin_code", "dest_code", "total"])


REGION = ("03101", "03102", "03103")


def test_register_named_leaves_pooled_out_and_with_pooled_contains_it():
    flows = _flows([
        ("03101", "0", 100), ("03101", "03102", 30), ("03101", "03103", 10),   # inside the region
        ("03101", "09162", 40),                                                  # named, outside
        ("03101", "032xx", 15), ("03101", "00", 5),                              # pooled small flows
        ("03101", "031", 55),                                                    # state-level aggregate: ignored
        ("03102", "0", 50), ("03102", "03101", 20), ("03102", "09162", 25), ("03102", "053xx", 5),
        ("03103", "0", 20), ("03103", "03101", 20),
    ])
    employees = pd.DataFrame({"kreis": list(REGION), "n_employed_residents": [1000, 600, 300],
                              "n_out_commuters_municipality": [150, 80, 40]})
    out = C.register_outbound(flows, employees, kreise=REGION).set_index("kreis")
    assert out.loc["03101", "n_outside_named"] == 40
    assert out.loc["03101", "n_outside_with_pooled"] == 100 - 30 - 10      # total minus the other region Kreise
    assert out.loc["03102", "n_outside_named"] == 25
    assert out.loc["03102", "n_outside_with_pooled"] == 50 - 20
    assert out.loc["03103", "n_outside_named"] == 0 and out.loc["03103", "n_outside_with_pooled"] == 0
    assert out.loc["03101", "n_leaving_municipality"] == 150 and out.loc["03101", "n_employed_residents"] == 1000
    assert out.loc["03101", "n_pooled_flows"] == 20       # remainder after the named flows: 15 + 5
    assert out.loc["03101", "n_pooled_rows"] == 15        # only the destination row with an x code


def test_register_raises_when_flows_exceed_the_total():
    flows = _flows([("03101", "0", 10), ("03101", "09162", 40), ("03102", "0", 5), ("03103", "0", 5)])
    employees = pd.DataFrame({"kreis": list(REGION), "n_employed_residents": [1, 1, 1],
                              "n_out_commuters_municipality": [1, 1, 1]})
    with pytest.raises(ValueError, match="03101"):
        C.register_outbound(flows, employees, kreise=REGION)


MODEL_LINES = """
| scope | code | n_model | n_ref | EMD | noise floor | class |
|---|---|---|---|---|---|---|
| all | zgb | 381638 | 4543 | 0.035 | 0.012 | ok |
| inter | zgb | 197781 | 2593 | 0.064 | 0.013 | ok |
| inter_zgb | zgb | 155471 | 2301 | 0.040 | 0.014 | ok |
"""


def test_model_outbound_is_inter_minus_inter_zgb_and_a_missing_scope_raises():
    out = C.model_outbound(MODEL_LINES).set_index("code")
    assert out.loc["zgb", "n_outbound"] == 197781 - 155471 == 42310
    assert out.loc["zgb", "n_inter"] == 197781
    assert out.loc["zgb", "n_all"] == 381638
    without_scope = "\n".join(line for line in MODEL_LINES.splitlines() if not line.startswith("| inter_zgb"))
    with pytest.raises(ValueError, match="inter_zgb"):
        C.model_outbound(without_scope)


def test_employees_are_read_by_header_text_not_by_position(tmp_path):
    # Column order differs from the real file on purpose: out-commuters stand before in-commuters.
    header = [
        [None, None, "Sozialversicherungspflichtig Beschäftigte am 30.06.2025 mit Wohnort / Arbeitsort", None, None,
         None, None],
        ["Schl.\nNr.", "Gemeinde/Landkreis", "Wohnort", "Arbeitsort", "Wohnort\ngleich\nArbeitsort", "Aus-", "Ein-"],
        [None, None, None, None, None, "pendler 1)", "pendler 1)"],
        [None, None, "1", "9", "10", "12", "11"],
        [None] * 7,
    ]
    rows = [
        ["03101000", " Braunschweig, Stadt", 107, 136, 68, 39, 68],
        ["03101001", " Zweite Gemeinde", 20, 25, 10, 10, 15],
        ["03101002", " Dritte Gemeinde", 5, "*", "*", "*", "*"],       # suppressed by the BA: missing, not zero
        ["03102000", " Salzgitter, Stadt", 50, 60, 30, 20, 30],
        ["  ", " ", " ", " ", " ", " ", " "],
        ["03101", " Braunschweig, Stadt (Kreis)", 132, 161, 78, 49, 83],
        ["03102", " Salzgitter, Stadt (Kreis)", 50, 60, 30, 20, 30],
    ]
    path = tmp_path / "gemband.xlsx"
    with pd.ExcelWriter(path) as writer:
        pd.DataFrame(header + rows).to_excel(writer, sheet_name="Gemeindedaten", header=False, index=False)
    by_municipality = C.read_employees(path)
    assert by_municipality["ags"].tolist() == ["03101000", "03101001", "03101002", "03102000"]
    by_kreis = C.employees_by_kreis(by_municipality).set_index("kreis")
    assert by_kreis.loc["03101", "n_employed_residents"] == 132
    assert by_kreis.loc["03101", "n_municipalities_out_suppressed"] == 1       # counted, not read as zero
    assert by_kreis.loc["03101", "n_out_commuters_municipality"] == 49          # 39 + 10, not the in-commuters
    assert by_kreis.loc["03102", "n_out_commuters_municipality"] == 20
    assert by_municipality.attrs["stichtag"] == "30.06.2025"


# The committed run summary with another date; the run itself (persons per Kreis) stays the committed one.
SUMMARY_TEXT = C.DEFAULT_MODEL_SUMMARY.read_text(encoding="utf-8")


def _summary_with(generated_at_line):
    lines = SUMMARY_TEXT.splitlines()
    at = [i for i, line in enumerate(lines) if line.startswith("Generated at:")]
    assert len(at) == 1
    lines[at[0]] = generated_at_line
    return "\n".join(lines) + "\n"


def test_sheet_takes_every_date_from_its_inputs(tmp_path):
    # A typed date would survive another run summary or another employees file and misdate the columns.
    ba_kreis, employees, summary = tmp_path / "ba.csv", tmp_path / "gemband.xlsx", tmp_path / "summary.md"
    flows = []
    for kreis in C.ZGB_KREISE:
        flows += [(f"Kreis {kreis}", kreis, "Insgesamt", "0", "40"), (f"Kreis {kreis}", kreis, "Hannover", "03241", "30")]
    _write_ba(ba_kreis, flows)
    header = [[None, None, "Beschäftigte am 31.12.2024", None], ["Schl. Nr.", "Gemeinde", "Wohnort", "Aus-"]]
    rows = [[f"{kreis}000", "Gemeinde", 100, 50] for kreis in C.ZGB_KREISE]
    with pd.ExcelWriter(employees) as writer:
        pd.DataFrame(header + rows).to_excel(writer, sheet_name="Gemeindedaten", header=False, index=False)
    summary.write_text(_summary_with("Generated at: 2027-03-05T08:00:00+00:00"), encoding="utf-8")
    C.run(ba_kreis, employees, C.DEFAULT_BA_GEMEINDE, C.DEFAULT_SRV_DIR, summary, tmp_path / "out", "2027-04-01")

    markdown = (tmp_path / "out" / f"{C.OUT_STEM}.md").read_text(encoding="utf-8")
    table = (tmp_path / "out" / f"{C.OUT_STEM}.csv").read_text(encoding="utf-8")
    assert markdown.count("| model of 5 Mar 2027 |") == 2                      # the column of both share tables
    for section in ("- **Model:**", "The model column is dated", "model summary of"):
        line = next(line for line in markdown.splitlines() if section in line)
        assert "5 March 2027" in line or "5 Mar 2027" in line, section
    assert "5 Mar 2027" in table
    assert "social insurance on 31 December 2024" in markdown
    for text in (markdown, table):
        assert "20 Nov" not in text and "30 June 2025" not in text


@pytest.mark.parametrize("line", ["", "Generated at: yesterday", "Generated at:"])
def test_model_summary_without_a_readable_date_raises(line):
    with pytest.raises(ValueError, match="Generated at"):
        C.model_date(_summary_with(line))


def test_register_date_raises_when_missing():
    with pytest.raises(ValueError, match="reference date"):
        C.register_date(None)


def test_region_row_sentence_follows_the_counts():
    kreise = list(C.ZGB_KREISE)
    model = pd.DataFrame({"code": kreise + ["zgb"], "n_all": [100] * 8 + [800]})
    assert "equals the sum of the eight Kreis rows" in C.region_row_note(model)
    model.loc[8, "n_all"] = 803
    note = C.region_row_note(model)
    assert "3 more workers" in note and "equals" not in note
    model.loc[8, "n_all"] = 799                                    # a region smaller than its parts is a broken read
    with pytest.raises(ValueError, match="fewer"):
        C.region_row_note(model)


def test_gemeinde_table_counts_pooled_small_flows_of_a_known_kreis_and_leaves_the_unassigned_out():
    flows = _flows([
        ("03101000", "0", 100), ("03101000", "03102000", 60), ("03101000", "09162000", 20),
        ("03101000", "09162xxx", 5), ("03101000", "03102xxx", 5),       # pooled within a known Kreis: outside, inside
        ("03151002", "0", 50), ("03151002", "09162000", 5), ("03151002", "03101000", 30),   # 15 without destination
        ("03151003", "0", 50), ("03151003", "09162000", 10), ("03151003", "09162xxx", 10),  # 30 without destination
        ("03103001", "0", 80), ("03103001", "09162000", 80),     # Wolfsburg origin: not one of the surveyed Kreise
    ])
    kwargs = dict(kreise=("03101", "03102", "03103", "03151"), surveyed_kreise=("03101", "03102", "03151"))
    shares = C.gemeinde_table_shares(flows, covered_ags={"03101000", "03151002"}, **kwargs)
    # Known flows per origin: 90, 35, 20 (10, 15, 30 of the totals have no destination row); outside: 25, 5, 20.
    assert shares["all"] == {"n_outside": 50, "n_known_destination": 145, "n_without_destination": 55}
    assert shares["surveyed_municipalities"] == {"n_outside": 30, "n_known_destination": 125,
                                                 "n_without_destination": 25}
    bad = pd.concat([flows, _flows([("03101000", "09162", 1)])], ignore_index=True)
    with pytest.raises(ValueError, match="unknown shape"):
        C.gemeinde_table_shares(bad, covered_ags=set(), **kwargs)


def test_sheet_divides_each_source_by_its_own_denominator_for_both_denominators():
    # Per Kreis the denominators differ in every source, so a swap of the two changes every share below. All eight
    # Kreise carry the same hand-picked counts; the reported region row of the model is distinct again.
    kreise = list(C.ZGB_KREISE)
    register = pd.DataFrame({"kreis": kreise, "n_employed_residents": 1000, "n_leaving_municipality": 400,
                             "n_outside_named": 40, "n_outside_with_pooled": 60})
    model = pd.DataFrame({"code": kreise, "n_all": 800, "n_inter": 300, "n_outbound": 30})
    region_reported = pd.Series({"n_all": 7000, "n_inter": 2000, "n_outbound": 100})
    survey_rows = []
    for selection in C.SURVEY_SELECTIONS:
        for denominator, share in (("all_commuters", 0.05), ("leaving_municipality", 0.2)):
            for level_geo, code in [(C.O.LEVEL_KREIS, k) for k in kreise] + [(C.O.LEVEL_REGION, C.O.REGION_CODE)]:
                survey_rows.append({
                    "selection": selection, "weighting": C.SURVEY_WEIGHTING, "denominator": denominator,
                    "level_geo": level_geo, "code": code,
                    "source": C.O.SOURCE_SURVEYED if code != C.WOLFSBURG_KREIS else "not_surveyed", "n_persons": 50,
                    "n_destination_unknown": 1, "share_outside": share, "ci95_low": share / 2, "ci95_high": share * 2})
    gemeinde = {label: {"n_outside": 1, "n_known_destination": 10, "n_without_destination": 2}
                for label in ("all", "surveyed_municipalities")}
    sheet = C.build_sheet(pd.DataFrame(survey_rows), register, model, gemeinde, {}, region_reported)
    sheet = sheet.set_index(["denominator", "code"])

    first = kreise[0]
    all_row, leaving_row = sheet.loc[("all_commuters", first)], sheet.loc[("leaving_municipality", first)]
    assert (all_row["survey_any_length_share"], leaving_row["survey_any_length_share"]) == (0.05, 0.2)
    assert (all_row["register_share_named"], leaving_row["register_share_named"]) == (pytest.approx(40 / 1000),
                                                                                       pytest.approx(40 / 400))
    assert (all_row["register_share_with_pooled"], leaving_row["register_share_with_pooled"]) == (
        pytest.approx(60 / 1000), pytest.approx(60 / 400))
    assert (all_row["model_share"], leaving_row["model_share"]) == (pytest.approx(30 / 800), pytest.approx(30 / 300))
    # the two regions: the seven surveyed Kreise are sums of their rows, the eight-Kreise row is the reported one
    seven = "zgb_without_wolfsburg"
    assert sheet.loc[("all_commuters", seven), "register_n_denominator"] == 7 * 1000
    assert sheet.loc[("leaving_municipality", seven), "register_n_denominator"] == 7 * 400
    assert sheet.loc[("all_commuters", seven), "model_n_denominator"] == 7 * 800
    assert sheet.loc[("leaving_municipality", seven), "model_n_denominator"] == 7 * 300
    eight = "zgb_with_wolfsburg"
    assert sheet.loc[("all_commuters", eight), "model_share"] == pytest.approx(100 / 7000)
    assert sheet.loc[("leaving_municipality", eight), "model_share"] == pytest.approx(100 / 2000)
