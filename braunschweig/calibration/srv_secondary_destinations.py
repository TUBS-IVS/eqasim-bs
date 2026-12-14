"""SrV 2023 destination shares of secondary activities: the observed anchor of the destination scorer (issue #748).

The destination scorer of the secondary locations trades the size of a place against the distance to
it, with one distance weight per activity group. This module measures, in the LOCAL-ONLY SrV 2023
"Braunschweig und RGB" scientific-use microdata, where the trips of each group go: the weighted share
that stays in the home municipality and the shares that go to Braunschweig, Wolfsburg, Salzgitter, the
rest of the model region and outside it, per home Kreis and for all residents together; and, for
residents of Braunschweig, the destination Oberbezirk per home Oberbezirk. The scorer calibration of
issue #748 is to run the SAME two functions on model legs and compare. The tables are observed survey
aggregates, a calibration target; they validate nothing by themselves.

Pure module, no file I/O: ``scripts/extract_srv_secondary_destinations.py`` reads the raw files,
applies the school-corrected weight and writes :data:`DESTINATION_SHARES_TABLE` and
:data:`DISTRICT_SHARES_TABLE`; the method record is ``docs/registry/data/srv2023_secondary_destination_shares.yml``.

Purpose mapping (:data:`ACTIVITY_GROUP_BY_V_ZWECK`, :data:`OUT_OF_SCOPE_V_ZWECK`): the trip purpose
``V_ZWECK`` of the SrV 2023 codebook ``SrV2023_Datenkodierung_SciUse.xlsx``; its value labels are the
transcription in :mod:`braunschweig.calibration.srv_fine_purpose` (``FINE_LABELS`` and
``OUT_OF_SCOPE_V_ZWECK`` there, each label with its codebook cell), imported as
:data:`V_ZWECK_LABELS`. Daily shopping (8) and other shopping (9) are separate codes, and a private
visit (15 "Privater Besuch (fremde Wohnung)") is a code of its own, so ``visit`` is a group of its own
on both sides. Every code of the codebook is either in a group or out of scope; a code in neither
raises, so a new code of a later delivery cannot fall into a silent bucket.

Universe and weight: trips on the survey's average weekday (``MITTL_WERKTAG == 1`` for every trip,
checked here; the extraction also runs the person file's Tuesday-to-Thursday guard of
:func:`braunschweig.calibration.srv_plan_structure.harmonise_srv`) of the delivered households, weighted with ``GEWICHT_W_ZENSUS`` times the school-degree factor of the person
(:func:`braunschweig.calibration.srv_school_weight.harmonise_srv_school_corrected`, ADR-0055 for the
Zensus weight, ADR-0219 decision 12 for the factor). A trip without a valid weight (negative or
missing, i.e. a missing code, or a person outside the weighted universe) is dropped and counted; a trip
without a destination municipality (``V_ZIEL_AGS`` -8 "Nicht erhoben") is dropped and counted and never
enters a share.

Destination categories (:data:`DESTINATION_CATEGORIES`, exclusive and exhaustive, assigned in this
order so the six shares of a row sum to one): ``own_municipality`` (destination AGS == home AGS);
``braunschweig`` (03101000), ``wolfsburg`` (03103000), ``salzgitter`` (03102000), each only when it is
not the home municipality (a Braunschweig resident's trip inside the city is ``own_municipality``);
``other_region`` (any other municipality of the eight Kreise of the model region,
:data:`braunschweig.calibration.srv_distance_targets.ZGB_KREISE`, the region the model covers, not only
the 44 SrV sample municipalities, because a model leg can end in any of them); ``outside_region`` (the
rest; a place abroad has no German AGS, so a trip abroad is among the dropped unknown destinations).

Home area: the home Kreis (first five digits of the household AGS,
:func:`braunschweig.calibration.srv_distance_targets.kreis_from_ags`), plus ``all``. Not the SrV
survey variables: ``TEILRAUM_AUSWERTUNG_PROP`` is set only for the households of three towns (9901
Gifhorn, 9902 Peine, 9903 Wolfenbuettel) and is -6 "not defined" for all other households, so it does
not partition the sample, and the design stratum ``ST_CODE`` groups municipalities of a type across
Kreise and has no counterpart on the model side. The home Kreis partitions the sample, is the area of the
per-Kreis SrV tables in the repository (e.g. ``srv_participation_universe``) and is known for every
synthetic resident. Wolfsburg households are not in the SrV sample, so Wolfsburg has no home-area row;
it appears only as a destination.

Small cells: a (group, home area) cell with fewer than ``min_cell_trips`` (default
:data:`DEFAULT_MIN_CELL_TRIPS`) unweighted trips keeps its row and its own ``n_trips`` but carries the
shares and standard errors of the group's ``all`` row, marked ``pooled``; a group whose ``all`` row
itself is below the floor raises (no target can be stated for it). A pooled row is NOT a share of its
Kreis: a consumer that compares the model with the SrV must leave out every row that is pooled on
either side, or pool the model side by the SrV flag; it must never read a pooled row as a Kreis share.
:func:`comparable_rows` does the first.

Zero shares: a named city's share is 0 by construction for the residents of that city, because
Braunschweig (03101), Salzgitter (03102) and Wolfsburg (03103) are Kreise of one municipality each,
so every trip of their residents that stays in the city is ``own_municipality``. Column
``structural_zero`` names that category on the city's own rows (``none`` elsewhere). Every other share
of 0 is a sampling zero: nobody in the sample reported such a trip, and its bootstrap standard error
is 0 because no replicate can draw an unreported trip, which says nothing about how small the true
share is; a comparison that uses the standard error must floor it for sampling zeros.

Standard errors: cluster bootstrap with the household as the cluster; households are drawn with
replacement within their home Kreis (each Kreis keeps its number of households), ``n_replicates``
(default :data:`DEFAULT_BOOTSTRAP_REPLICATES`) replicates from ``numpy.random.default_rng(seed)``
(default :data:`DEFAULT_BOOTSTRAP_SEED`). Households are ordered by their identifier before the draw,
so the result does not depend on the row order. ASSUMPTION: the Kreis as the resampling stratum
simplifies the SrV design (strata ``ST_CODE``, sample fixed per municipality); the standard error
describes the sampling noise of the share, not a design-exact variance.

District block (:func:`braunschweig_district_shares`): residents of Braunschweig only (home AGS
03101000); home Oberbezirk 1 to 6 (household ``OBERBEZIRK``) by destination Oberbezirk 1 to 6
(``V_ZIEL_OBERBEZIRK`` of a destination in Braunschweig) or ``outside_braunschweig`` (any known
destination municipality other than Braunschweig), per activity group and for ``all`` home districts.
The SrV numbers its Oberbezirke per survey area, so the district is read for Braunschweig homes and
destinations only (the same rule as :mod:`braunschweig.calibration.srv_parking`). A Braunschweig
destination whose district is a missing code (-7 "Berechnung nicht moeglich") is dropped from this
block and counted; it stays in the destination shares.

Shared trip contract (both sides, :data:`TRIP_CONTRACT_COLUMNS`), one row per trip or leg that ends in
a secondary activity:

* ``household_id``: the cluster of the bootstrap (SrV ``HHNR``; the model's household id).
* ``activity_group``: one of :data:`ACTIVITY_GROUPS` (model: the group of the leg's activity type).
* ``home_municipality``: 8-digit AGS string of the home (model: a 12-digit ARS ``commune_id`` must
  first be cut to the AGS, its first five plus its last three digits; anything that is not eight
  digits raises).
* ``destination_municipality``: 8-digit AGS string of the destination, NaN when unknown.
* ``home_district`` and ``destination_district``: Braunschweig Oberbezirk 1 to 6, NaN elsewhere or
  when unknown; read by :func:`braunschweig_district_shares` only. The model side needs the SrV
  Oberbezirk polygons of Braunschweig for them, which the repository does not hold yet.
* a weight column, named by the ``weight`` argument (model: the leg's expansion weight, e.g. 1).

The model side keeps only legs of synthetic residents of the SrV sample municipalities
(``srv2023_covered_municipalities.csv``), so both sides describe the same homes; the
``GEWICHT_*_ZENSUS`` weights expand each sample municipality to its own population (ADR-0055), so the
``all`` row weights the municipalities by their population, as the synthetic residents do.
"""
from __future__ import annotations

import logging
import re

import numpy as np
import pandas as pd

from braunschweig.calibration.srv_distance_targets import ZGB_KREISE, _ags8, kreis_from_ags
from braunschweig.calibration.srv_fine_purpose import FINE_LABELS
from braunschweig.calibration.srv_fine_purpose import OUT_OF_SCOPE_V_ZWECK as _FINE_PURPOSE_OUT_OF_SCOPE

logger = logging.getLogger(__name__)

_LOG_TAG = "[srv secondary destinations]"

DESTINATION_SHARES_TABLE = "srv2023_secondary_destination_shares.csv"
DISTRICT_SHARES_TABLE = "srv2023_secondary_district_shares_braunschweig.csv"

# --------------------------------------------------------------------------- purpose mapping
ACTIVITY_GROUPS = ("shop_daily", "shop_non_daily", "leisure", "visit", "errand", "escort")

#: Codebook value labels of every ``V_ZWECK`` code (SrV2023_Datenkodierung_SciUse.xlsx, variable
#: V_ZWECK); the transcription with the codebook cell of each label lives in srv_fine_purpose.
V_ZWECK_LABELS = dict(sorted({**FINE_LABELS, **_FINE_PURPOSE_OUT_OF_SCOPE}.items()))

#: ``V_ZWECK`` code -> activity group of the destination scorer (labels: :data:`V_ZWECK_LABELS`).
ACTIVITY_GROUP_BY_V_ZWECK = {
    8: "shop_daily",       # Einkauf taeglicher Bedarf
    9: "shop_non_daily",   # Sonstiger Einkauf
    10: "errand",          # Behoerdengang, Arztbesuch
    11: "errand",          # Dienstleistungseinrichtung (z. B. Post, Bank, Friseur, Apotheke)
    12: "escort",          # Bringen oder Holen von Personen
    13: "leisure",         # Kultur, Theater, Kino
    14: "leisure",         # Gaststaette/Kneipe
    15: "visit",           # Privater Besuch (fremde Wohnung)
    16: "leisure",         # Erholung/Sport im Freien
    17: "leisure",         # Sportstaette (allgemein)
    18: "leisure",         # Andere Freizeitaktivitaet
}

#: Delivered ``V_ZWECK`` codes that belong to no secondary activity group, with the reason.
OUT_OF_SCOPE_V_ZWECK = {
    -10: "implausible purpose (Unplausibel)",
    1: "work (Eigener Arbeitsplatz)",
    2: "work (Anderer Dienstort/-weg)",
    3: "education (Kinderkrippe/-garten)",
    4: "education (Grundschule)",
    5: "education (Weiterfuehrende Schule)",
    6: "education (Berufs-, Fach-, Hochschule)",
    7: "education (Andere Bildungseinrichtung)",
    19: "home (Eigene Wohnung)",
    70: "other (Sonstiges): no activity group of the scorer",
}

# --------------------------------------------------------------------------- geography
BRAUNSCHWEIG_AGS = "03101000"
SALZGITTER_AGS = "03102000"
WOLFSBURG_AGS = "03103000"
#: Exclusive destination categories, in the order they are assigned.
DESTINATION_CATEGORIES = ("own_municipality", "braunschweig", "wolfsburg", "salzgitter", "other_region",
                          "outside_region")
_NAMED_CITIES = {BRAUNSCHWEIG_AGS: "braunschweig", WOLFSBURG_AGS: "wolfsburg", SALZGITTER_AGS: "salzgitter"}
ALL_AREAS = "all"
#: The SrV Oberbezirke of Braunschweig (SrV2023_Teilraumkodierung: 1 Zentrum, 2 Innenbereich West,
#: 3 Innenbereich Ost, 4 Stadtteilring, 5 Aussenbereich Sued-Ost, 6 Aussenbereich Nord-West).
BRAUNSCHWEIG_DISTRICTS = (1, 2, 3, 4, 5, 6)
OUTSIDE_BRAUNSCHWEIG = "outside_braunschweig"
DISTRICT_DESTINATIONS = tuple(str(d) for d in BRAUNSCHWEIG_DISTRICTS) + (OUTSIDE_BRAUNSCHWEIG,)

# --------------------------------------------------------------------------- parameters
#: Unweighted trips a (group, home area) cell needs for its own shares; fewer -> pooled into ``all``.
DEFAULT_MIN_CELL_TRIPS = 30
DEFAULT_BOOTSTRAP_REPLICATES = 200
#: Seed of the bootstrap draws; any fixed value (the issue number), recorded in the table header.
DEFAULT_BOOTSTRAP_SEED = 748
#: Largest temporary array (elements, float64) of the replicate sums: the rows times the replicates
#: of one chunk. Bounds the memory of a large (model) trip table; chunking does not change a value,
#: because every replicate column sums the same rows in the same order.
BOOTSTRAP_CHUNK_ELEMENTS = 25_000_000

# --------------------------------------------------------------------------- columns
HOUSEHOLD_COLUMN = "household_id"
GROUP_COLUMN = "activity_group"
HOME_MUNICIPALITY_COLUMN = "home_municipality"
DESTINATION_MUNICIPALITY_COLUMN = "destination_municipality"
HOME_DISTRICT_COLUMN = "home_district"
DESTINATION_DISTRICT_COLUMN = "destination_district"
TRIP_CONTRACT_COLUMNS = [HOUSEHOLD_COLUMN, GROUP_COLUMN, HOME_MUNICIPALITY_COLUMN, DESTINATION_MUNICIPALITY_COLUMN,
                         HOME_DISTRICT_COLUMN, DESTINATION_DISTRICT_COLUMN]

SRV_TRIP_COLUMNS = ["HHNR", "PNR", "WNR", "V_ZWECK", "V_ZIEL_AGS", "V_ZIEL_OBERBEZIRK", "MITTL_WERKTAG"]
SRV_HOUSEHOLD_COLUMNS = ["HHNR", "AGS", "OBERBEZIRK"]
AVERAGE_WEEKDAY = 1  # MITTL_WERKTAG

#: Value of ``structural_zero`` on a row without a share that is 0 by construction.
NO_STRUCTURAL_ZERO = "none"
#: Home Kreis -> the destination category that is 0 by construction for its residents (module docstring).
STRUCTURAL_ZERO_BY_HOME_AREA = {ags[:5]: name for ags, name in _NAMED_CITIES.items()}

DESTINATION_SHARE_COLUMNS = ([GROUP_COLUMN, "home_area", "n_trips", "n_households", "pooled", "structural_zero"]
                             + ["share_%s" % c for c in DESTINATION_CATEGORIES]
                             + ["share_%s_se" % c for c in DESTINATION_CATEGORIES])
DISTRICT_SHARE_COLUMNS = [GROUP_COLUMN, "home_district", "destination_district", "n_trips", "n_households", "pooled",
                          "share", "share_se"]

_AGS8 = re.compile(r"^\d{8}$")


def _require_columns(frame: pd.DataFrame, required, name: str) -> None:
    missing = [c for c in required if c not in frame.columns]
    if missing:
        raise ValueError("%s: missing required column(s) %s" % (name, missing))


def _rate(part: int, total: int) -> float:
    return 100.0 * part / total if total else float("nan")


# --------------------------------------------------------------------------- SrV harmonisation
def activity_group_of(v_zweck: pd.Series) -> pd.Series:
    """Activity group of each ``V_ZWECK`` code; NaN for an out-of-scope code, ValueError for an unknown one."""
    codes = pd.to_numeric(v_zweck, errors="coerce")
    known = codes.isin(list(ACTIVITY_GROUP_BY_V_ZWECK) + list(OUT_OF_SCOPE_V_ZWECK))
    if not known.all():
        raise ValueError("V_ZWECK: codes %s are neither in an activity group nor out of scope; classify them "
                         "with the codebook first" % sorted(set(v_zweck[~known].astype(str))))
    return codes.astype(int).map(ACTIVITY_GROUP_BY_V_ZWECK)


def harmonise_srv_trips(raw_trips: pd.DataFrame, households: pd.DataFrame,
                        weighted_trips: pd.DataFrame) -> pd.DataFrame:
    """SrV trips of the six activity groups in the shared trip contract (module docstring).

    ``raw_trips`` carries :data:`SRV_TRIP_COLUMNS`, ``households`` :data:`SRV_HOUSEHOLD_COLUMNS` and
    ``weighted_trips`` the harmonised trips of ``srv_school_weight.harmonise_srv_school_corrected``
    (``pid`` = ``HHNR_PNR``, ``seq`` = ``WNR``, ``weight``). The weight column of the result is
    ``weight``: the corrected weight of the trip, NaN for a trip the weighted frame does not hold
    (dropped there for a missing weight or with its person). Out-of-scope purposes are dropped; the
    counts are in ``.attrs["diagnostics"]`` and logged. Raises when ``MITTL_WERKTAG`` is not 1 for every
    trip, a household is duplicated or has no valid AGS, a trip has no household, the weighted frame
    repeats a trip, or a Braunschweig home or destination carries an Oberbezirk outside 1 to 6.
    """
    _require_columns(raw_trips, SRV_TRIP_COLUMNS, "SrV trips")
    _require_columns(households, SRV_HOUSEHOLD_COLUMNS, "SrV households")
    _require_columns(weighted_trips, ["pid", "seq", "weight"], "weighted SrV trips")
    weekday = pd.to_numeric(raw_trips["MITTL_WERKTAG"], errors="coerce")
    if not (weekday == AVERAGE_WEEKDAY).all():
        raise ValueError("%s MITTL_WERKTAG is not %d for %d of %d trips; the table is defined on the average "
                         "weekday delivery only" % (_LOG_TAG, AVERAGE_WEEKDAY, int((weekday != AVERAGE_WEEKDAY).sum()),
                                                    len(raw_trips)))
    if households["HHNR"].duplicated().any():
        raise ValueError("SrV households: %d duplicated HHNR" % int(households["HHNR"].duplicated().sum()))
    if weighted_trips.duplicated(["pid", "seq"]).any():
        raise ValueError("weighted SrV trips: %d repeated (pid, seq) keys"
                         % int(weighted_trips.duplicated(["pid", "seq"]).sum()))

    n_raw = len(raw_trips)
    group = activity_group_of(raw_trips["V_ZWECK"])
    out_of_scope_codes = pd.to_numeric(raw_trips.loc[group.isna(), "V_ZWECK"]).astype(int).value_counts().sort_index()
    trips = raw_trips.loc[group.notna()].assign(activity_group=group[group.notna()]).reset_index(drop=True)

    home = households.set_index("HHNR")
    home_ags = _ags8(home["AGS"])
    if home_ags.isna().any():
        raise ValueError("SrV households: %d without a valid AGS" % int(home_ags.isna().sum()))
    without_household = ~trips["HHNR"].isin(home.index)
    if without_household.any():
        raise ValueError("SrV trips: %d trips have no household row" % int(without_household.sum()))
    home_municipality = trips["HHNR"].map(home_ags)
    home_oberbezirk = pd.to_numeric(trips["HHNR"].map(home["OBERBEZIRK"]), errors="coerce")
    braunschweig_home = home_municipality == BRAUNSCHWEIG_AGS
    bad_home = braunschweig_home & ~home_oberbezirk.isin(BRAUNSCHWEIG_DISTRICTS)
    if bad_home.any():
        raise ValueError("SrV households of Braunschweig: OBERBEZIRK %s outside 1 to 6"
                         % sorted(set(home_oberbezirk[bad_home].astype(str))))

    destination = _ags8(trips["V_ZIEL_AGS"])
    destination_oberbezirk = pd.to_numeric(trips["V_ZIEL_OBERBEZIRK"], errors="coerce")
    braunschweig_destination = destination == BRAUNSCHWEIG_AGS
    known_district = destination_oberbezirk > 0
    bad_destination = braunschweig_destination & known_district & ~destination_oberbezirk.isin(BRAUNSCHWEIG_DISTRICTS)
    if bad_destination.any():
        raise ValueError("SrV trips to Braunschweig: V_ZIEL_OBERBEZIRK %s outside 1 to 6"
                         % sorted(set(destination_oberbezirk[bad_destination].astype(str))))

    weights = weighted_trips.assign(pid=weighted_trips["pid"].astype(str),
                                    seq=pd.to_numeric(weighted_trips["seq"]).astype(int))
    keyed = pd.DataFrame({"pid": trips["HHNR"].astype(str) + "_" + trips["PNR"].astype(str),
                          "seq": pd.to_numeric(trips["WNR"]).astype(int)})
    weight = keyed.merge(weights[["pid", "seq", "weight"]], on=["pid", "seq"], how="left")["weight"]

    out = pd.DataFrame({
        HOUSEHOLD_COLUMN: trips["HHNR"].to_numpy(),
        GROUP_COLUMN: trips["activity_group"].to_numpy(),
        HOME_MUNICIPALITY_COLUMN: home_municipality.to_numpy(),
        DESTINATION_MUNICIPALITY_COLUMN: destination.to_numpy(),
        HOME_DISTRICT_COLUMN: home_oberbezirk.where(braunschweig_home).to_numpy(dtype=float),
        DESTINATION_DISTRICT_COLUMN: destination_oberbezirk.where(braunschweig_destination & known_district)
        .to_numpy(dtype=float),
        "weight": pd.to_numeric(weight, errors="coerce").to_numpy(dtype=float),
    })
    diagnostics = {
        "n_trips_raw": n_raw,
        "n_trips_out_of_scope": int(out_of_scope_codes.sum()),
        "n_trips_in_scope": len(out),
        "n_trips_without_weight": int(out["weight"].isna().sum()),
    }
    out.attrs["diagnostics"] = diagnostics
    logger.info("%s SrV trips: %d/%d (%.1f%%) in the six activity groups, %d out of scope by V_ZWECK %s; %d of "
                "the in-scope trips (%.2f%%) have no corrected weight", _LOG_TAG, len(out), n_raw,
                _rate(len(out), n_raw), diagnostics["n_trips_out_of_scope"], out_of_scope_codes.to_dict(),
                diagnostics["n_trips_without_weight"], _rate(diagnostics["n_trips_without_weight"], len(out)))
    return out


# --------------------------------------------------------------------------- shared computation
def _validate_contract(trips: pd.DataFrame, weight: str, required) -> None:
    _require_columns(trips, list(required) + [weight], "trips")
    unknown_groups = sorted(set(trips[GROUP_COLUMN].astype(str)) - set(ACTIVITY_GROUPS))
    if unknown_groups:
        raise ValueError("trips: activity groups %s are not in %s" % (unknown_groups, list(ACTIVITY_GROUPS)))
    if trips[HOUSEHOLD_COLUMN].isna().any():
        raise ValueError("trips: %d rows without a household id" % int(trips[HOUSEHOLD_COLUMN].isna().sum()))
    for column, allow_missing in ((HOME_MUNICIPALITY_COLUMN, False), (DESTINATION_MUNICIPALITY_COLUMN, True)):
        values = trips[column]
        present = values.notna()
        malformed = present & ~values.astype(str).str.fullmatch(_AGS8.pattern)
        if malformed.any() or (not allow_missing and not present.all()):
            raise ValueError("trips: column %s must hold 8-digit AGS strings%s; found %d malformed values such as "
                             "%s and %d missing" % (column, " or NaN" if allow_missing else "", int(malformed.sum()),
                                                    sorted(set(values[malformed].astype(str)))[:3],
                                                    int((~present).sum())))
    homes_per_household = trips.groupby(trips[HOUSEHOLD_COLUMN].astype(str))[HOME_MUNICIPALITY_COLUMN].nunique()
    if (homes_per_household > 1).any():
        raise ValueError("trips: %d households have more than one home municipality"
                         % int((homes_per_household > 1).sum()))


def _drop_unusable(trips: pd.DataFrame, weight: str, what: str) -> tuple[pd.DataFrame, dict]:
    """Drop trips without a valid weight or destination; count both and log them as rates."""
    values = pd.to_numeric(trips[weight], errors="coerce")
    invalid_weight = values.isna() | (values < 0)
    unknown_destination = ~invalid_weight & trips[DESTINATION_MUNICIPALITY_COLUMN].isna()
    kept = trips.loc[~invalid_weight & ~unknown_destination].copy()
    kept[weight] = values[kept.index].astype(float)
    n = len(trips)
    diagnostics = {"n_trips_input": n, "n_trips_invalid_weight": int(invalid_weight.sum()),
                   "n_trips_unknown_destination": int(unknown_destination.sum()), "n_trips_used": len(kept)}
    logger.info("%s %s: %d/%d trips used (%.2f%%); dropped %d without a valid weight (%.2f%%) and %d without a "
                "destination municipality (%.2f%%)", _LOG_TAG, what, len(kept), n, _rate(len(kept), n),
                diagnostics["n_trips_invalid_weight"], _rate(diagnostics["n_trips_invalid_weight"], n),
                diagnostics["n_trips_unknown_destination"], _rate(diagnostics["n_trips_unknown_destination"], n))
    if kept.empty:
        raise ValueError("%s: no trip with a valid weight and destination is left of %d" % (what, n))
    return kept, diagnostics


def _bootstrap_multiplicity(household: pd.Series, stratum: pd.Series, n_replicates: int,
                            seed: int) -> tuple[np.ndarray, np.ndarray]:
    """Draw counts of every household in every replicate, households drawn within their stratum.

    Returns ``(position, counts)``: ``position`` maps each row to its household (households sorted by
    identifier, so the draw does not depend on the row order), ``counts`` has one row per household
    and one column per replicate.
    """
    if n_replicates < 2:
        raise ValueError("n_replicates must be at least 2, got %d" % n_replicates)
    codes, uniques = pd.factorize(household.astype(str), sort=True)
    stratum_of_household = pd.Series(stratum.to_numpy()).groupby(codes).first().sort_index().to_numpy()
    counts = np.zeros((len(uniques), n_replicates), dtype=float)
    rng = np.random.default_rng(seed)
    for value in sorted(set(stratum_of_household)):
        members = np.flatnonzero(stratum_of_household == value)
        n = len(members)
        draws = rng.integers(0, n, size=(n_replicates, n))
        offsets = draws + (np.arange(n_replicates) * n)[:, None]
        counts[members, :] = np.bincount(offsets.ravel(), minlength=n * n_replicates).reshape(n_replicates, n).T
    return codes, counts


def _cell_shares(trips: pd.DataFrame, weight: str, area_column: str, category_column: str, categories,
                 min_cell_trips: int, n_replicates: int, seed: int) -> tuple[pd.DataFrame, int]:
    """Long table of weighted shares and bootstrap errors per (group, area, category), ``all`` areas added.

    A cell below ``min_cell_trips`` trips takes the shares and errors of its group's ``all`` row and is
    marked ``pooled``; returns the table and the number of pooled cells.
    """
    position, counts = _bootstrap_multiplicity(trips[HOUSEHOLD_COLUMN], kreis_from_ags(trips[HOME_MUNICIPALITY_COLUMN]),
                                               n_replicates, seed)
    rows = pd.DataFrame({GROUP_COLUMN: trips[GROUP_COLUMN].to_numpy(), "area": trips[area_column].astype(str).to_numpy(),
                         "category": trips[category_column].to_numpy(), "weight": trips[weight].to_numpy(dtype=float),
                         "household": position})
    rows = pd.concat([rows, rows.assign(area=ALL_AREAS)], ignore_index=True)
    groups = [g for g in ACTIVITY_GROUPS if g in set(rows[GROUP_COLUMN])]
    areas = [ALL_AREAS] + sorted(set(rows["area"]) - {ALL_AREAS})
    cells = pd.MultiIndex.from_product([groups, areas], names=[GROUP_COLUMN, "area"])
    cell_id = cells.get_indexer(pd.MultiIndex.from_frame(rows[[GROUP_COLUMN, "area"]]))
    category_id = pd.Categorical(rows["category"], categories=list(categories)).codes
    if (category_id < 0).any():
        raise ValueError("internal: destination categories %s outside %s"
                         % (sorted(set(rows.loc[category_id < 0, "category"].astype(str))), list(categories)))

    weights = rows["weight"].to_numpy()
    point = np.zeros((len(cells), len(categories)))
    np.add.at(point, (cell_id, category_id), weights)
    replicate = np.zeros((len(cells), len(categories), n_replicates))
    household = rows["household"].to_numpy()
    chunk = max(1, min(n_replicates, BOOTSTRAP_CHUNK_ELEMENTS // max(len(rows), 1)))
    logger.info("%s bootstrap: %d replicates over %d households and %d rows; household draws %.1f MB, replicate "
                "sums in chunks of %d replicates (%.1f MB each)", _LOG_TAG, n_replicates, counts.shape[0], len(rows),
                counts.nbytes / 1e6, chunk, 8.0 * len(rows) * chunk / 1e6)
    for start in range(0, n_replicates, chunk):
        stop = min(start + chunk, n_replicates)
        np.add.at(replicate[:, :, start:stop], (cell_id, category_id), weights[:, None] * counts[household, start:stop])
    with np.errstate(invalid="ignore", divide="ignore"):
        share = point / point.sum(axis=1, keepdims=True)
        replicate_share = replicate / replicate.sum(axis=1, keepdims=True)
    empty_replicates = np.isnan(replicate_share[:, 0, :]).sum(axis=1)
    se = np.nanstd(replicate_share, axis=2, ddof=1)

    n_trips = np.bincount(cell_id, minlength=len(cells))
    n_households = rows.assign(cell=cell_id).groupby("cell")["household"].nunique().reindex(range(len(cells)),
                                                                                            fill_value=0).to_numpy()
    pooled = np.zeros(len(cells), dtype=bool)
    for g_index, group in enumerate(groups):
        all_cell = g_index * len(areas)
        if n_trips[all_cell] < min_cell_trips:
            raise ValueError("activity group %s: only %d trips in all home areas together, below min_cell_trips=%d; "
                             "no share can be stated for it" % (group, n_trips[all_cell], min_cell_trips))
        for a_index in range(1, len(areas)):
            cell = all_cell + a_index
            # A cell without a trip is no table row (``keep`` below), so it is neither pooled nor counted.
            if 0 < n_trips[cell] < min_cell_trips:
                pooled[cell] = True
                share[cell], se[cell] = share[all_cell], se[all_cell]
    unpooled_with_empty = int(((empty_replicates > 0) & ~pooled & (n_trips > 0)).sum())
    if unpooled_with_empty:
        logger.warning("%s %d unpooled cells have bootstrap replicates without any trip; their errors leave those "
                       "replicates out", _LOG_TAG, unpooled_with_empty)

    keep = n_trips > 0
    long = pd.DataFrame({
        GROUP_COLUMN: np.repeat(cells.get_level_values(0)[keep], len(categories)),
        "area": np.repeat(cells.get_level_values(1)[keep], len(categories)),
        "category": np.tile(list(categories), int(keep.sum())),
        "n_trips": np.repeat(n_trips[keep], len(categories)),
        "n_households": np.repeat(n_households[keep], len(categories)),
        "pooled": np.repeat(pooled[keep], len(categories)),
        "share": share[keep].ravel(),
        "share_se": se[keep].ravel(),
    })
    return long, int(pooled.sum())


# --------------------------------------------------------------------------- public tables
def destination_category(home: pd.Series, destination: pd.Series) -> pd.Series:
    """Destination category of :data:`DESTINATION_CATEGORIES` per trip (rules in the module docstring).

    Both arguments are 8-digit AGS strings; the destination must be known.
    """
    kreis = destination.str[:5]
    named = destination.map(_NAMED_CITIES)
    category = np.where(destination == home, "own_municipality",
                        np.where(named.notna(), named,
                                 np.where(kreis.isin(ZGB_KREISE), "other_region", "outside_region")))
    return pd.Series(category, index=destination.index)


def destination_shares(trips: pd.DataFrame, weight: str, *, min_cell_trips: int = DEFAULT_MIN_CELL_TRIPS,
                       n_replicates: int = DEFAULT_BOOTSTRAP_REPLICATES,
                       seed: int = DEFAULT_BOOTSTRAP_SEED) -> pd.DataFrame:
    """Weighted destination shares per activity group and home area, with cluster-bootstrap errors.

    ``trips`` follows the shared trip contract (module docstring), ``weight`` names its weight column.
    One row per activity group present and home area (each home Kreis and ``all``) with
    :data:`DESTINATION_SHARE_COLUMNS`: ``n_trips`` and ``n_households`` (unweighted, after the drops),
    ``pooled`` (the row carries the shares of ``all``; never compare it as a Kreis share, see
    :func:`comparable_rows`), ``structural_zero`` (the category that is 0 by construction for the
    row's home area, else :data:`NO_STRUCTURAL_ZERO`; every other 0 is a sampling zero), the six shares
    (summing to one) and a bootstrap standard error per share. Trips without a valid weight or
    destination are dropped; the counts are in ``.attrs["diagnostics"]`` (with ``n_cells_pooled``) and
    logged.
    """
    _validate_contract(trips, weight, [HOUSEHOLD_COLUMN, GROUP_COLUMN, HOME_MUNICIPALITY_COLUMN,
                                       DESTINATION_MUNICIPALITY_COLUMN])
    kept, diagnostics = _drop_unusable(trips, weight, "destination shares")
    kept["home_area"] = kreis_from_ags(kept[HOME_MUNICIPALITY_COLUMN])
    kept["category"] = destination_category(kept[HOME_MUNICIPALITY_COLUMN], kept[DESTINATION_MUNICIPALITY_COLUMN])
    long, n_pooled = _cell_shares(kept, weight, "home_area", "category", DESTINATION_CATEGORIES, min_cell_trips,
                                  n_replicates, seed)

    keys = [GROUP_COLUMN, "area", "n_trips", "n_households", "pooled"]
    wide = long.pivot(index=keys, columns="category", values=["share", "share_se"])
    table = pd.DataFrame(wide.index.to_frame(index=False)).rename(columns={"area": "home_area"})
    for category in DESTINATION_CATEGORIES:
        table["share_%s" % category] = wide[("share", category)].to_numpy()
    for category in DESTINATION_CATEGORIES:
        table["share_%s_se" % category] = wide[("share_se", category)].to_numpy()
    order = {g: i for i, g in enumerate(ACTIVITY_GROUPS)}
    table = (table.assign(_g=table[GROUP_COLUMN].map(order), _a=table["home_area"] != ALL_AREAS)
             .sort_values(["_g", "_a", "home_area"]).drop(columns=["_g", "_a"]).reset_index(drop=True))
    table["structural_zero"] = table["home_area"].map(STRUCTURAL_ZERO_BY_HOME_AREA).fillna(NO_STRUCTURAL_ZERO)
    table = table[DESTINATION_SHARE_COLUMNS]
    table["pooled"] = table["pooled"].astype(bool)
    diagnostics["n_cells_pooled"] = n_pooled
    table.attrs["diagnostics"] = diagnostics
    logger.info("%s destination shares: %d rows, %d of them pooled into their group's all row (fewer than %d trips)",
                _LOG_TAG, len(table), n_pooled, min_cell_trips)
    return table


def comparable_rows(srv: pd.DataFrame, model: pd.DataFrame,
                    keys=(GROUP_COLUMN, "home_area")) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The rows of an SrV table and a model table of the same kind that may be compared, aligned.

    Keeps a key (by default (group, home area) of :func:`destination_shares`; pass the three keys of
    :func:`braunschweig_district_shares` for that table) only when both tables hold it and neither
    marks it ``pooled``, because a pooled row carries the shares of ``all``, not of its own cell.
    Returns both tables restricted to those keys, in the SrV table's row order; the left-out keys are
    counted by reason and logged.
    """
    keys = list(keys)
    for name, table in (("srv", srv), ("model", model)):
        _require_columns(table, keys + ["pooled"], "%s table" % name)
        if table.duplicated(keys).any():
            raise ValueError("%s table: %d repeated keys %s" % (name, int(table.duplicated(keys).sum()), keys))
    srv_key = pd.MultiIndex.from_frame(srv[keys])
    model_key = pd.MultiIndex.from_frame(model[keys])
    srv_pooled = srv["pooled"].astype(bool).to_numpy()
    model_pooled = pd.Series(model["pooled"].astype(bool).to_numpy(), index=model_key)
    in_model = srv_key.isin(model_key)
    pooled_in_model = np.zeros(len(srv), dtype=bool)
    pooled_in_model[in_model] = model_pooled.reindex(srv_key[in_model]).to_numpy()
    keep = in_model & ~srv_pooled & ~pooled_in_model
    logger.info("%s comparable rows: %d of %d SrV rows; left out %d pooled in the SrV, %d pooled in the model, %d "
                "without a model row; %d model rows without an SrV row", _LOG_TAG, int(keep.sum()), len(srv),
                int(srv_pooled.sum()), int((in_model & ~srv_pooled & pooled_in_model).sum()),
                int((~in_model & ~srv_pooled).sum()), int((~model_key.isin(srv_key)).sum()))
    srv_rows = srv.loc[keep].reset_index(drop=True)
    positions = model_key.get_indexer(srv_key[keep])
    return srv_rows, model.iloc[positions].reset_index(drop=True)


def braunschweig_district_shares(trips: pd.DataFrame, weight: str, *, min_cell_trips: int = DEFAULT_MIN_CELL_TRIPS,
                                 n_replicates: int = DEFAULT_BOOTSTRAP_REPLICATES,
                                 seed: int = DEFAULT_BOOTSTRAP_SEED) -> pd.DataFrame:
    """Destination Oberbezirk per home Oberbezirk and activity group, for residents of Braunschweig.

    ``trips`` follows the shared trip contract including the two district columns. Only trips of
    residents of Braunschweig enter (the others are counted); a resident without a home district 1 to 6
    raises. One row per (group, home district or ``all``, destination of :data:`DISTRICT_DESTINATIONS`)
    with :data:`DISTRICT_SHARE_COLUMNS`; the shares of a (group, home district) sum to one. A trip to
    Braunschweig with an unknown district is dropped and counted, like the drops of
    :func:`destination_shares`; the counts are in ``.attrs["diagnostics"]`` and logged.
    """
    _validate_contract(trips, weight, TRIP_CONTRACT_COLUMNS)
    resident = trips[HOME_MUNICIPALITY_COLUMN] == BRAUNSCHWEIG_AGS
    residents = trips.loc[resident]
    home_district = pd.to_numeric(residents[HOME_DISTRICT_COLUMN], errors="coerce")
    if not home_district.isin(BRAUNSCHWEIG_DISTRICTS).all():
        raise ValueError("trips of residents of Braunschweig: home_district %s outside 1 to 6"
                         % sorted(set(home_district[~home_district.isin(BRAUNSCHWEIG_DISTRICTS)].astype(str))))
    kept, diagnostics = _drop_unusable(residents, weight, "Braunschweig district shares")
    destination_district = pd.to_numeric(kept[DESTINATION_DISTRICT_COLUMN], errors="coerce")
    in_city = kept[DESTINATION_MUNICIPALITY_COLUMN] == BRAUNSCHWEIG_AGS
    bad = in_city & destination_district.notna() & ~destination_district.isin(BRAUNSCHWEIG_DISTRICTS)
    if bad.any():
        raise ValueError("trips to Braunschweig: destination_district %s outside 1 to 6"
                         % sorted(set(destination_district[bad].astype(str))))
    unknown_district = in_city & destination_district.isna()
    diagnostics.update(n_trips_not_braunschweig_resident=int((~resident).sum()),
                       n_trips_unknown_destination_district=int(unknown_district.sum()))
    kept = kept.loc[~unknown_district].copy()
    kept["home_district"] = pd.to_numeric(kept[HOME_DISTRICT_COLUMN]).astype(int).astype(str)
    kept["category"] = np.where(in_city[kept.index], destination_district[kept.index].fillna(0).astype(int).astype(str),
                                OUTSIDE_BRAUNSCHWEIG)
    logger.info("%s district shares: %d trips of non-residents of Braunschweig left out; %d of %d trips of residents "
                "to Braunschweig (%.2f%%) dropped for an unknown destination district", _LOG_TAG,
                diagnostics["n_trips_not_braunschweig_resident"], diagnostics["n_trips_unknown_destination_district"],
                int(in_city.sum()), _rate(diagnostics["n_trips_unknown_destination_district"], int(in_city.sum())))
    if kept.empty:
        raise ValueError("Braunschweig district shares: no usable trip of a resident of Braunschweig")
    long, n_pooled = _cell_shares(kept, weight, "home_district", "category", DISTRICT_DESTINATIONS, min_cell_trips,
                                  n_replicates, seed)
    table = long.rename(columns={"area": "home_district", "category": "destination_district"})
    order = {g: i for i, g in enumerate(ACTIVITY_GROUPS)}
    table = (table.assign(_g=table[GROUP_COLUMN].map(order), _a=table["home_district"] != ALL_AREAS)
             .sort_values(["_g", "_a", "home_district"], kind="mergesort").drop(columns=["_g", "_a"])
             .reset_index(drop=True))[DISTRICT_SHARE_COLUMNS]
    diagnostics["n_cells_pooled"] = int(n_pooled)
    table.attrs["diagnostics"] = diagnostics
    logger.info("%s district shares: %d rows, %d (group, home district) cells pooled into all (fewer than %d trips)",
                _LOG_TAG, len(table), n_pooled, min_cell_trips)
    return table
