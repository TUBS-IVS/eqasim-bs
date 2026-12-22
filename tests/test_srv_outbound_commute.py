"""SrV 2023 share of commuters whose workplace lies outside the study region (issue #357, #245).

Covers ``braunschweig/calibration/srv_outbound_commute.py`` (the work selection with and without the
GIS-length filter, the weighted shares, the unknown-destination treatment, the household bootstrap, the
Wolfsburg row) and ``scripts/extract_srv_outbound_commute_share.py``. Every expected share below is
computed by hand from the tiny frames. The raw SrV files are local-only, so the regeneration test skips
in CI and in a fresh worktree; ``EQASIM_BS_SHIFT_DAYS_DATA_DIR`` may name another
``eqasim-data/data/braunschweig`` folder that holds them (the variable the other data-gated SrV tests read).
"""
import importlib.util
import os
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from braunschweig.calibration import srv_outbound_commute as O

REPO = Path(__file__).resolve().parents[1]
DATA = Path(os.environ.get("EQASIM_BS_SHIFT_DAYS_DATA_DIR", str(REPO / "eqasim-data" / "data" / "braunschweig")))
RAW_SRV = DATA / "srv" / "srv2023_raw"
RAW_FILES = ("SrV2023_Personen.csv", "SrV2023_Wege.csv", "SrV2023_Haushalte.csv")
COMMITTED = REPO / "eqasim-data" / "data" / "braunschweig" / "srv"

GIFHORN = "03151"
GIFHORN_MUNICIPALITY = 3151009
OUTSIDE_REGION = "03241001"      # Region Hannover: not one of the eight Kreise
BRAUNSCHWEIG = "03101000"
WOLFSBURG = "03103000"           # a destination inside the region: Wolfsburg is one of the eight Kreise
OTHER_GIFHORN_MUNICIPALITY = "03151002"
OWN_MUNICIPALITY = "03151009"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, REPO / "scripts" / ("%s.py" % name))
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _obs(rows, kreis=GIFHORN):
    """Observation frame of ``select_person_observations`` from (household, weight, destination AGS or NaN)."""
    return pd.DataFrame({"hhnr": [r[0] for r in rows], "pnr": 1, "kreis": kreis,
                         "weight": [float(r[1]) for r in rows], "dest_ags8": [r[2] for r in rows]})


def _household_ags(obs):
    return pd.Series(GIFHORN_MUNICIPALITY, index=sorted(set(obs["hhnr"])))


def _table(obs, **kwargs):
    kwargs.setdefault("n_bootstrap", 50)
    return O.build_outbound_table({("gis_valid", "plain"): obs}, _household_ags(obs), **kwargs)


def _row(table, denominator, code):
    selected = table[(table["denominator"] == denominator) & (table["code"] == code)]
    assert len(selected) == 1
    return selected.iloc[0]


# Weight 3 leaves the region, 1 goes to Wolfsburg and 2 to Braunschweig (both inside the region, other
# municipality), 4 stays in the home municipality: 3 of 10 work outside, 3 of the 6 who leave the municipality.
BASE_ROWS = [(1, 3, OUTSIDE_REGION), (2, 1, WOLFSBURG), (3, 2, BRAUNSCHWEIG), (4, 4, OWN_MUNICIPALITY)]


def test_shares_are_weighted_and_use_the_right_denominator():
    table = _table(_obs(BASE_ROWS))

    everyone, leaving = _row(table, "all_commuters", GIFHORN), _row(table, "leaving_municipality", GIFHORN)
    assert everyone["share_outside"] == pytest.approx(3 / 10) and leaving["share_outside"] == pytest.approx(3 / 6)
    assert (everyone["n_persons"], everyone["n_outside"]) == (4, 1)
    assert (leaving["n_persons"], leaving["n_outside"]) == (3, 1)
    assert everyone["n_effective_kish"] == pytest.approx(100 / 30)  # (3+1+2+4)^2 / (9+1+4+16)
    assert everyone["n_destination_unknown"] == 0
    # nothing is unknown: the upper value is the share itself
    assert everyone["share_outside_if_unknown_outside"] == pytest.approx(3 / 10)
    assert leaving["share_outside_if_unknown_outside"] == pytest.approx(3 / 6)


def test_unknown_destination_leaves_both_sides_and_is_counted():
    table = _table(_obs(BASE_ROWS + [(5, 2, np.nan)]))

    everyone, leaving = _row(table, "all_commuters", GIFHORN), _row(table, "leaving_municipality", GIFHORN)
    # the unknown person is in neither the numerator nor the denominator of the share ...
    assert everyone["share_outside"] == pytest.approx(0.3) and leaving["share_outside"] == pytest.approx(0.5)
    assert (everyone["n_persons"], leaving["n_persons"]) == (4, 3)
    assert everyone["n_destination_unknown"] == 1 and leaving["n_destination_unknown"] == 1
    # ... and the upper value counts the person as working outside, so as leaving the municipality too
    assert everyone["share_outside_if_unknown_outside"] == pytest.approx(5 / 12)
    assert leaving["share_outside_if_unknown_outside"] == pytest.approx(5 / 8)


def test_wolfsburg_is_marked_not_surveyed():
    table = _table(_obs(BASE_ROWS))

    wolfsburg = table[table["code"] == "03103"]
    assert wolfsburg["denominator"].tolist() == ["all_commuters", "leaving_municipality"]
    assert (wolfsburg["source"] == "not_surveyed").all() and (wolfsburg["level_geo"] == "kreis").all()
    assert (wolfsburg[["n_persons", "n_households", "n_municipalities"]] == 0).all().all()
    empty = ["n_outside", "n_destination_unknown", "n_effective_kish", "share_outside", "ci95_low", "ci95_high",
             "share_outside_if_unknown_outside"]
    assert wolfsburg[empty].isna().all().all()  # never an observed 0 %
    # the region row is the surveyed Kreise only: here Gifhorn alone
    for denominator in O.DENOMINATORS:
        region = _row(table, denominator, "zgb")
        assert region["source"] == "srv" and region["n_persons"] == _row(table, denominator, GIFHORN)["n_persons"]
        assert region["share_outside"] == pytest.approx(_row(table, denominator, GIFHORN)["share_outside"])


def _work_trips(rows):
    """Raw trip frame from (household, person, destination AGS, GIS length valid, weight): home -> work."""
    return pd.DataFrame([{
        "HHNR": h, "PNR": 1, "WNR": 1, "V_ZWECK": 1, "E_START_ZWECK": 6, "V_START_LAGE": 1, "V_ZIEL_LAGE": 2,
        "V_START_AGS": GIFHORN_MUNICIPALITY, "V_ZIEL_AGS": dest, "V_LAENGE": 5.0,
        "GIS_LAENGE": 12.0 if valid else -1.0, "GIS_LAENGE_GUELTIG": int(valid), "GEWICHT_W_ZENSUS": w,
        "REGIOSTAR7": 74} for h, dest, valid, w in rows])


def test_invalid_length_counts_only_in_any_length():
    # household 1: the only work trip has no routed length; household 2: a normal one
    trips = _work_trips([(1, 3101000, False, 2.0), (2, 3241001, True, 3.0)])
    persons = pd.DataFrame({"HHNR": [1, 2], "PNR": [1, 1], "V_ALTER": [40, 41]})
    households = pd.DataFrame({"HHNR": [1, 2], "AGS": [GIFHORN_MUNICIPALITY] * 2})

    strict, strict_log = O.select_work_observations(trips, persons, households, "gis_valid")
    loose, loose_log = O.select_work_observations(trips, persons, households, "any_length")

    assert strict["hhnr"].tolist() == [2]
    assert sorted(loose["hhnr"]) == [1, 2]
    assert loose.set_index("hhnr").loc[1, "dest_ags8"] == BRAUNSCHWEIG
    # the length is ignored there, so the placeholder that lets the trip pass must not look like a distance
    assert loose["distance_km"].isna().all() and strict["distance_km"].notna().all()
    assert strict_log["n_persons_selected"] == 1 and loose_log["n_persons_selected"] == 2
    with pytest.raises(ValueError, match="selection"):
        O.select_work_observations(trips, persons, households, "everything")


def _household_rows(n_households, persons_per_household):
    """Households alternate between working outside the region and in another Gifhorn municipality."""
    return [(h, 1, OUTSIDE_REGION if h % 2 else OTHER_GIFHORN_MUNICIPALITY)
            for h in range(n_households) for _ in range(persons_per_household)]


def test_interval_is_seeded_and_draws_households():
    def interval(rows, seed):
        obs = _obs(rows)
        obs["pnr"] = obs.groupby("hhnr").cumcount() + 1
        row = _row(O.build_outbound_table({("gis_valid", "plain"): obs}, _household_ags(obs), n_bootstrap=400,
                                          seed=seed), "all_commuters", GIFHORN)
        return row["ci95_low"], row["ci95_high"]

    single = interval(_household_rows(40, 1), seed=7)
    assert interval(_household_rows(40, 1), seed=7) == single
    assert interval(_household_rows(40, 1), seed=8) != single
    # Half of 40 households work outside: the household bootstrap error is sqrt(0.25 / 40) = 0.079, so the
    # 95 % interval is about 0.35 to 0.65. Resampling the persons of the doubled frame instead (80 draws)
    # would narrow it to about 0.39 to 0.61 and break the equality below.
    assert 0.30 < single[0] < 0.45 and 0.55 < single[1] < 0.70
    doubled = interval(_household_rows(40, 2), seed=7)
    assert doubled == pytest.approx(single, rel=1e-12)


def test_unexpected_input_raises():
    obs = _obs(BASE_ROWS)
    with pytest.raises(ValueError, match="03103"):  # Wolfsburg is not surveyed: a Wolfsburg household is a data error
        O.build_outbound_table({("gis_valid", "plain"): obs.assign(kreis="03103")}, _household_ags(obs))
    with pytest.raises(ValueError, match="household"):
        O.build_outbound_table({("gis_valid", "plain"): obs}, _household_ags(obs).iloc[:2])
    with pytest.raises(ValueError, match="weighting"):
        O.build_outbound_table({("gis_valid", "unweighted"): obs}, _household_ags(obs))
    # a destination field that is mostly unreadable means a broken read, not a result
    broken = _obs([(1, 1, np.nan), (2, 1, np.nan), (3, 1, OWN_MUNICIPALITY)])
    with pytest.raises(ValueError, match="unknown"):
        _table(broken, max_unknown_share=0.5)
    # the survey must cover exactly the seven surveyed Kreise
    O.check_surveyed_kreise(pd.DataFrame({"kreis": list(O.SURVEYED_KREISE)}), "gis_valid/plain")
    with pytest.raises(ValueError, match="03158"):
        O.check_surveyed_kreise(pd.DataFrame({"kreis": list(O.SURVEYED_KREISE[:-1])}), "gis_valid/plain")


def test_committed_table_is_consistent():
    table = O.load_outbound_shares(COMMITTED)

    assert list(table.columns) == O.COLUMNS
    assert (table.groupby(["selection", "weighting", "denominator"]).size() == 9).all()  # 8 Kreise + region
    surveyed = table[(table["source"] == "srv") & (table["level_geo"] == "kreis")]
    assert sorted(set(surveyed["code"])) == sorted(O.SURVEYED_KREISE)  # codes keep their leading zero
    wolfsburg = table[table["code"] == "03103"]
    assert (wolfsburg["source"] == "not_surveyed").all() and wolfsburg["share_outside"].isna().all()
    assert (wolfsburg["n_persons"] == 0).all()
    measured = table[table["source"] == "srv"]
    assert measured["n_persons"].gt(0).all() and measured["share_outside"].between(0, 1).all()
    assert (measured["ci95_low"] <= measured["ci95_high"]).all()
    assert (measured["share_outside_if_unknown_outside"] >= measured["share_outside"] - 1e-12).all()
    # the region row adds up the seven Kreise
    keys = ["selection", "weighting", "denominator"]
    kreis_total = surveyed.groupby(keys)["n_persons"].sum()
    region = measured[measured["level_geo"] == "zgb"].set_index(keys)["n_persons"]
    assert region.sort_index().tolist() == kreis_total.sort_index().tolist()


def _header_date(path):
    """The ISO date of the ``generated by ... on <date>.`` header line."""
    text = Path(path).read_text(encoding="utf-8")
    found = re.search(r"generated by\s+#\s+scripts/extract_srv_outbound_commute_share\.py on (\d{4}-\d{2}-\d{2})\.",
                      text)
    assert found, "the header names no generation date"
    return found.group(1)


@pytest.mark.skipif(not all((RAW_SRV / name).is_file() for name in RAW_FILES),
                    reason="the SrV raw microdata is local-only (set EQASIM_BS_SHIFT_DAYS_DATA_DIR)")
def test_committed_table_is_reproduced(tmp_path):
    # Reads the full raw SrV files, builds the school-corrected weights and bootstraps 2,000 replicates for
    # four observation sets (about seven seconds); no fixture can show that the committed table is what the
    # committed code makes of the raw data. The date is the committed header's, so the bytes can match.
    extract = _load("extract_srv_outbound_commute_share")
    assert extract.main(["--raw", str(RAW_SRV), "--out-dir", str(tmp_path),
                         "--generated-on", _header_date(COMMITTED / O.OUTBOUND_TABLE)]) == 0
    # a Windows checkout with core.autocrlf turns the committed file's LF into CRLF; the index holds LF
    committed = (COMMITTED / O.OUTBOUND_TABLE).read_bytes().replace(b"\r\n", b"\n")
    assert (tmp_path / O.OUTBOUND_TABLE).read_bytes() == committed
