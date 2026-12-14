"""Public ADAC detail tables and strict household-engine joins."""

import json
import sys

import pandas as pd
import pytest


def _table(rows):
    return "<table>" + "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in rows) + "</table>"


def test_two_keys_model_dates_and_combined_rating_do_not_use_neighbour_tables():
    from scripts.build_adac_catalogue import parse_detail

    html = _table([("Marke", "VW"), ("Modell", "Tiguan 1.4"), ("Modellstart", "11/20"),
                   ("Modellende", "09/22"), ("Baureihenende", "12/23"),
                   ("HSN/TSN Schlüsselnummern", "0603/CNC, 0603/XYZ")])
    html += _table([("Motorart", "PlugIn-Hybrid"), ("Nennleistung in kW", "110"),
                    ("Leistung maximal in kW (Systemleistung)", "180"),
                    ("Leistung / Drehmoment (Verbrennungsmotor)", "110 kW / 250 Nm")])
    html += _table([("Motorart", "Diesel"), ("Nennleistung in kW", "120")])
    row = parse_detail(html)
    assert row["keys"] == ["0603/CNC", "0603/XYZ"]
    assert row["start"] == "2020-11" and row["end"] == "2022-09"
    assert row["rated"] == 110 and row["maximum"] == 180 and row["drive"] == "phev"
    assert parse_detail(html.replace("11/20", "01/99"))["start"] == "1999-01"
    with pytest.raises(ValueError):
        parse_detail(html.replace("11/20", "13/20"))
    with pytest.raises(ValueError):
        parse_detail("<html><h1>Access denied</h1></html>")


def test_discovery_prefers_longest_offering_per_fuel_and_output():
    from scripts.build_adac_catalogue import discover, ROOT

    base = ROOT + "vw/golf/vii/"
    def item(code, months, kw):
        return (f'<tr><td><a href="{base}{code}/">Golf ({months})</a></td>'
                f'<td>Super</td><td>{kw}&nbsp;kW</td></tr>')

    rows = item(111111, "04/14 - 08/14", 81) + item(222222, "09/14 - 07/17", 81)
    rows += item(333333, "ab 09/25", 90) + item(444444, "08/15 - 10/19", 77)
    assert sorted(discover(rows, base, 2024)) == [base + "222222/", base + "444444/"]


def _adac_row(**changes):
    row = dict(keys=["8212/AFG"], brand="Dacia", model="Spring electric", drive="bev",
               rated=19, maximum=33, start="2021-01", end="2021-12", ccm=None,
               url="https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/dacia/spring/i/123456/",
               sha256="a" * 64, accessed="2026-12-13")
    return {**row, **changes}


def _lookup():
    return pd.DataFrame(dict(hsn=["8212"], tsn=["AFG"], brand=["Dacia"], model=["Dacia Spring"],
                             power_kw=[19], fuel=["Elektro"], displacement_ccm=[0]))


def test_distinct_maxima_block_power_but_keep_supported_years_and_no_gap_filling():
    from braunschweig.synthesis.vehicles.adac import match_pages

    refs = match_pages([_adac_row(), _adac_row(maximum=48, start="2024-01", end=None)],
                       _lookup(), 2024)
    key = ("8212", "AFG", 19)
    assert refs.years == {key: {2021, 2024}}
    assert refs.blocked == {(*key, "bev")}
    assert not refs.maxima


def test_facelift_reveals_ambiguous_peak_even_if_new_displacement_differs():
    from braunschweig.synthesis.vehicles.adac import match_pages

    cars = _lookup().assign(fuel="Benzin/Elektro", displacement_ccm=1497)
    pages = [_adac_row(drive="hybrid", ccm=1497),
             _adac_row(drive="hybrid", ccm=1498, maximum=48, start="2026-02", end=None)]
    refs = match_pages(pages, cars, 2024)
    assert refs.years == {("8212", "AFG", 19): {2021}}
    assert not refs.maxima


@pytest.mark.parametrize("changes", [dict(brand="Fiat"), dict(model="Logan"), dict(drive="phev"),
                                     dict(rated=21), dict(keys=["8212/AAA"])])
def test_type_key_is_insufficient_without_matching_engine(changes):
    from braunschweig.synthesis.vehicles.adac import match_pages

    refs = match_pages([_adac_row(**changes)], _lookup(), 2024)
    assert not refs.years and not refs.maxima


def test_partial_trim_periods_extend_only_assignment_proxies_and_preserve_existing_support():
    from types import SimpleNamespace
    from braunschweig.synthesis.vehicles.variant_power import Period, VariantTargets

    key = ("8212", "AFG", 19)
    pool = SimpleNamespace(hsn=["8212"], tsn=["AFG"], power_kw=[19])
    for source in ("engine", "generation", "assignment"):
        targets = VariantTargets({key: Period(10, 2014, 2018, source)}, {},
                                 adac_years={key: {2021}})
        assert targets.prior(pool, "10_to_14")[0] is not None
        assert (targets.prior(pool, "under_5")[0] is not None) == (source == "assignment")


def test_exact_age_supported_peak_and_conflict_with_manual_reference(tmp_path):
    from braunschweig.synthesis.vehicles.adac import match_pages
    from braunschweig.synthesis.vehicles.power import attach_plug_in_power

    frame = pd.DataFrame(dict(hsn="8212", tsn="AFG", powertrain="bev", engine_power_kw=19,
                              age_band=["under_5", "5_to_9", "under_5"],
                              hsn_tsn_match_tier=["exact", "exact", "brand"]))
    path = tmp_path / "references.csv"
    header = "hsn,tsn,powertrain,engine_power_kw,peak_power_kw,source_url\n"
    path.write_text(header + "8212,AAA,bev,19,48,https://example.org/a\n")
    refs = match_pages([_adac_row()], _lookup(), 2024)
    result = attach_plug_in_power(frame, path, adac=refs)
    assert result.peak_power_kw.notna().tolist() == [True, False, False]
    assert result.peak_power_kw.iloc[0] == 33 and result.peak_power_source.iloc[0] == _adac_row()["url"]
    path.write_text(header + "8212,AFG,bev,19,48,https://example.org/a\n")
    assert attach_plug_in_power(frame, path, adac=refs).peak_power_kw.isna().all()


def test_cached_import_does_not_contact_site_and_preserves_output_on_error(tmp_path, monkeypatch):
    from braunschweig.synthesis.vehicles import adac, power
    from scripts import build_adac_catalogue as builder

    url = _adac_row()["url"]
    sources = tmp_path / "sources.txt"
    sources.write_text(url + "\n")
    for name in (power.PLUG_IN_POWER_FILE, power.PLUG_IN_SUPPLEMENT):
        (tmp_path / name).write_text("source_url\n" + url + "\n")
    (tmp_path / "adac_pages.jsonl").write_text(json.dumps(_adac_row()) + "\n")
    monkeypatch.setattr(sys, "argv", ["build", "--sources", str(sources), "--derived", str(tmp_path)])
    monkeypatch.setattr(builder, "fetch", lambda *_: pytest.fail("unexpected network request"))
    builder.main()
    path = tmp_path / adac.TABLE
    assert adac.read(path, _lookup(), {}).years == {("8212", "AFG", 19): {2021}}
    original = path.read_bytes()
    sources.write_text("https://www.adac.de/suche/?query=8212\n")
    with pytest.raises(ValueError, match="catalogue"):
        builder.main()
    assert path.read_bytes() == original


def test_unobserved_proxy_years_remain_distinguishable():
    from braunschweig.synthesis.vehicles.variant_power import Period, VariantTargets

    key = ("8212", "AFG", 19)
    target = VariantTargets({key: Period(10, 2016, 2020, "assignment")}, {}, adac_years={key: {2021}})
    modes = ["stock_only", "stock_only"]
    target.label_periods(modes, ["exact"] * 2, ["8212"] * 2, ["AFG"] * 2, [19] * 2,
                         [{"age_band": "5_to_9"}, {"age_band": "under_5"}])
    assert modes == ["stock_only_assignment", "stock_only_adac"]
