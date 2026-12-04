"""SrV 2023 person weight corrected for the school degree (issue #709, shift days, part 1).

The SrV person weight ``GEWICHT_P_ZENSUS`` expands the sample to the Zensus 2022 population by
district, age and sex, but not by school degree, and persons with a university entrance
qualification are over-represented among the respondents. This module rakes the weight, per home
district (Kreis) and ten-year age band from 20 to 69, so that the weighted share of persons with a
university entrance qualification among the persons with a completed school degree equals the
census 2022 share on the same base, while the weighted totals by sex of the original weight stay
as they are. The method and its two assumptions are recorded in the data record
``docs/registry/data/srv2023_school_weight_factors.yml``.

School class of SrV, from ``V_SCHULAB`` "Hoechster Schulabschluss" of the SrV 2023 codebook
``SrV2023_Datenkodierung_SciUse.xlsx`` (table P), each code with its codebook label:

* ``3`` "Allgemeine oder fachgebundene Hochschulreife (Abitur)" -> ``with``;
* ``1`` "Haupt- oder Volksschulabschluss, POS 8. Klasse" and
  ``2`` "Realschulabschluss/Mittlere Reife, POS 10. Klasse" -> ``without`` (a completed lower
  degree);
* ``4`` "(Noch) ohne Schulabschluss", ``-9`` "Keine Angabe" and ``-10`` "Unplausibel" ->
  ``other``: no completed or no known degree, outside the raking (factor 1).

Any other code raises: a new code in a later delivery must be classified by a person, never by
default.

Census side: table 2000S-2038 of the Zensus 2022 database ("Personen ab 15 Jahren: Alter -
Hoechster Schulabschluss"), delivered as one JSON document with two datasets, the detailed degree
``BILSA4`` and the coarse degree ``BILSA3``, each over ``ALTGR2`` (ten-year age bands) and
``GEOLK4`` (districts). ``n_with`` is the ``BILSA4`` cell ``ABSCH-FHRABI`` (Fachhochschul- or
Hochschulreife); ``n_completed`` is the ``BILSA3`` cell ``ABSCH-ALLG`` ("Mit allgemeinbildendem
Schulabschluss"), which by the table's own rule (``rules.BILSA3-R1`` of the structure document)
is the sum of the four ``BILSA4`` completed degrees (Haupt-/Volksschule, Realschule, POS,
Fachhochschul- or Hochschulreife). Pupils (``ABSCH-X-02``) and persons without a degree
(``ABSCH-SCHUL-X``) are in neither count. The coarse cell is read instead of summing the four
detailed ones because the publisher withholds the POS cell (status ``/``) for the younger bands of
the western districts, where the degree barely exists; the published parts sum to the coarse cell
up to the publisher's rounding. A withheld cell that this module needs raises and names itself.
The JSON is UTF-8; some category codes contain the section sign (``ABSCH-X-02\\u00a72``), so it is
read with an explicit ``encoding="utf-8"`` by the caller.

The module is pure apart from :func:`read_srv_persons`, the one reader of SrV persons for this
feature, which every SrV script of the shift-days feature uses so that each reads the same
persons with the same weight.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Sequence

import numpy as np
import pandas as pd

from braunschweig.calibration import srv_participation_universe as U
from braunschweig.calibration import srv_plan_structure as SRV
from braunschweig.calibration.srv_distance_targets import kreis_from_ags

logger = logging.getLogger(__name__)

_LOG_TAG = "[srv school weight]"

SCHOOL_WITH, SCHOOL_WITHOUT, SCHOOL_OTHER = "with", "without", "other"
AGE_BANDS = ((20, 29), (30, 39), (40, 49), (50, 59), (60, 69))

# V_SCHULAB code -> school class, with the codebook label of each code (see module docstring).
V_SCHULAB_CLASSES = {
    3: SCHOOL_WITH,       # Allgemeine oder fachgebundene Hochschulreife (Abitur)
    1: SCHOOL_WITHOUT,    # Haupt- oder Volksschulabschluss, POS 8. Klasse
    2: SCHOOL_WITHOUT,    # Realschulabschluss/Mittlere Reife, POS 10. Klasse
    4: SCHOOL_OTHER,      # (Noch) ohne Schulabschluss
    -9: SCHOOL_OTHER,     # Keine Angabe
    -10: SCHOOL_OTHER,    # Unplausibel
}

# V_GESCHLECHT code -> sex label. The census weight of SrV and the Zensus know two sexes; codes 3
# "Divers" and 4 "Keine Angabe im Geburtenregister" (a few dozen persons) form their own group "d",
# whose weighted total is kept like the other two.
V_GESCHLECHT_SEX = {1: "m", 2: "f", 3: "d", 4: "d"}

# Smallest share of eligible persons (aged 20 to 69 with class with or without) that
# school_weight_factor accepts before it raises: below it most persons would quietly keep factor 1,
# which points to a broken age or school-class column rather than to the survey. The full SrV 2023
# delivery has about 63 % eligible persons, so 0.5 leaves a clear margin.
DEFAULT_MIN_ELIGIBLE_SHARE = 0.5

CENSUS_PUBLISHED = "e"
CENSUS_WITH = ("BILSA4", "ABSCH-FHRABI")
CENSUS_COMPLETED = ("BILSA3", "ABSCH-ALLG")

# Raw person column the school class is read from (the harmonised SrV frames do not carry it).
SCHOOL_DEGREE_COLUMN = "V_SCHULAB"

PERSONS_FILE = "SrV2023_Personen.csv"
HOUSEHOLDS_FILE = "SrV2023_Haushalte.csv"
CSV_READ_KWARGS = dict(sep=";", decimal=",", encoding="cp1252", low_memory=False)

CENSUS_COLUMNS = ["kreis", "age_band", "n_with", "n_completed", "share_with"]
FACTOR_COLUMNS = ["kreis", "age_band", "sex", "school_class", "factor", "n_persons"]
_CELL = ["kreis", "age_band"]
_SUBCELL = ["kreis", "age_band", "sex", "school_class"]


# --------------------------------------------------------------------------- classes and bands
def srv_school_class(v_schulab: pd.Series) -> pd.Series:
    """School class (``with``, ``without``, ``other``) of each SrV ``V_SCHULAB`` code.

    Raises ``ValueError`` for a code that is not in the codebook list :data:`V_SCHULAB_CLASSES`,
    a missing code included.
    """
    codes = pd.to_numeric(v_schulab, errors="coerce")
    unknown = codes[~codes.isin(list(V_SCHULAB_CLASSES))]
    if len(unknown):
        raise ValueError("V_SCHULAB: %d persons carry a code outside the codebook list %s (found %s); "
                         "classify the new code in srv_school_weight.V_SCHULAB_CLASSES"
                         % (len(unknown), sorted(V_SCHULAB_CLASSES), sorted(set(unknown.astype(str)))))
    return codes.map(V_SCHULAB_CLASSES).astype(object)


def _band_label(low: int, high: int) -> str:
    return "%d_%d" % (low, high)


def age_band(age: pd.Series) -> pd.Series:
    """Age band label (``"20_29"`` ... ``"60_69"``) of each age; ``None`` outside the bands or missing."""
    age = pd.to_numeric(age, errors="coerce")
    labels = pd.Series([None] * len(age), index=age.index, dtype=object)
    for low, high in AGE_BANDS:
        labels[(age >= low) & (age <= high)] = _band_label(low, high)
    return labels


def _eligible(persons: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """(age band, eligibility mask): eligible = inside an age band and of class with or without."""
    bands = age_band(persons["age"])
    eligible = bands.notna() & persons["school_class"].isin([SCHOOL_WITH, SCHOOL_WITHOUT])
    return bands, eligible


# --------------------------------------------------------------------------- census
def _dataset_with(document: dict, variable: str) -> dict:
    found = [ds for ds in document["data"] if variable in ds["id"]]
    if len(found) != 1:
        raise ValueError("census table 2000S-2038: %d datasets carry variable %s, expected one"
                         % (len(found), variable))
    return found[0]


def _census_cell(dataset: dict, wanted: dict, band: str) -> float:
    """Published count of one cell; raises naming the cell and its age band when absent or withheld."""
    position = 0
    for name, size in zip(dataset["id"], dataset["size"]):
        index = dataset["dimension"][name]["category"]["index"]
        if name in wanted:
            if wanted[name] not in index:
                raise ValueError("census table 2000S-2038: cell %s (age band %s) is absent (category %r of "
                                 "%s); the table layout or the district list changed"
                                 % (wanted, band, wanted[name], name))
            step = index[wanted[name]]
        else:
            if size != 1:
                raise ValueError("census table 2000S-2038: dimension %s has %d categories, expected 1"
                                 % (name, size))
            step = 0
        position = position * size + step
    value, flag = dataset["value"][position], dataset["status"][position]
    if flag != CENSUS_PUBLISHED or not isinstance(value, (int, float)) or value < 0:
        raise ValueError("census table 2000S-2038: cell %s (age band %s) is %r with status flag %r, not a "
                         "published count" % (wanted, band, value, flag))
    return float(value)


def census_school_shares(document: dict, kreise: Sequence[str]) -> pd.DataFrame:
    """Census 2022 share with a university entrance qualification per district and age band.

    ``document`` is the parsed JSON of table 2000S-2038 over ``ALTGR2`` and ``GEOLK4``. Returns
    :data:`CENSUS_COLUMNS`, one row per district of ``kreise`` and band of :data:`AGE_BANDS`:
    ``n_with`` (Fachhochschul- or Hochschulreife), ``n_completed`` (completed general school degree,
    the base) and ``share_with = n_with / n_completed``. A share over several bands must be
    computed from the summed counts (:func:`pooled_share_with`), never as a mean of shares.
    """
    with_ds = _dataset_with(document, CENSUS_WITH[0])
    completed_ds = _dataset_with(document, CENSUS_COMPLETED[0])
    rows = []
    for kreis in kreise:
        for low, high in AGE_BANDS:
            age_code, band = "ALT%03dB%03d" % (low, high), _band_label(low, high)
            n_with = _census_cell(with_ds, {CENSUS_WITH[0]: CENSUS_WITH[1], "ALTGR2": age_code, "GEOLK4": kreis},
                                  band)
            n_completed = _census_cell(completed_ds, {CENSUS_COMPLETED[0]: CENSUS_COMPLETED[1],
                                                      "ALTGR2": age_code, "GEOLK4": kreis}, band)
            if n_completed <= 0 or n_with > n_completed:
                raise ValueError("census table 2000S-2038: district %s, age band %s (%s): n_with=%s and "
                                 "n_completed=%s give no share" % (kreis, band, age_code, n_with, n_completed))
            rows.append({"kreis": kreis, "age_band": band, "n_with": n_with,
                         "n_completed": n_completed, "share_with": n_with / n_completed})
    shares = pd.DataFrame(rows, columns=CENSUS_COLUMNS)
    logger.info("%s census shares: %d districts x %d age bands, share_with %.4f to %.4f", _LOG_TAG,
                len(kreise), len(AGE_BANDS), shares["share_with"].min(), shares["share_with"].max())
    return shares


def pooled_share_with(census: pd.DataFrame, kreis: str, age_bands: Sequence[str]) -> float:
    """Share with the qualification over several age bands of one district, from summed counts."""
    rows = census[(census["kreis"] == kreis) & census["age_band"].isin(list(age_bands))]
    missing = sorted(set(age_bands) - set(rows["age_band"]))
    if missing:
        raise ValueError("census shares: district %s has no row for age bands %s" % (kreis, missing))
    return float(rows["n_with"].sum() / rows["n_completed"].sum())


# --------------------------------------------------------------------------- raking
def _rake_cell(cell: tuple, weights: pd.DataFrame, share: float, max_iter: int, tol: float) -> pd.Series:
    """Factors per (sex, school class) of one district-band cell; raises when the margins cannot be met.

    ``weights`` is a sex x school-class table of summed original weights (columns ``with`` and
    ``without``). Sex totals are kept; the column totals are set to ``share`` and ``1 - share`` of
    the cell total. Residuals are measured relative to the cell total.
    """
    base = weights.to_numpy(dtype=float)
    total = base.sum()
    row_target = base.sum(axis=1)
    col_target = np.array([share, 1.0 - share]) * total
    factor = np.ones_like(base)

    def residual(f):
        fitted = f * base
        return max(np.abs(fitted.sum(axis=1) - row_target).max(),
                   np.abs(fitted.sum(axis=0) - col_target).max()) / total

    for _ in range(max_iter):
        col_sum = (factor * base).sum(axis=0)
        factor = factor * (col_target / col_sum)[None, :]
        row_sum = (factor * base).sum(axis=1)
        scale = np.divide(row_target, row_sum, out=np.ones_like(row_target), where=row_sum > 0)
        factor = factor * scale[:, None]
        if residual(factor) <= tol:
            break
    remaining = residual(factor)
    if remaining > tol:
        raise ValueError("school-weight raking: cell district %s, ages %s cannot meet both margins (sex totals "
                         "and census share %.4f): largest remaining difference %.3g of the cell total after %d "
                         "iterations exceeds tol %.3g; the sex groups and the school classes nearly coincide"
                         % (cell[0], cell[1], share, remaining, max_iter, tol))
    return pd.DataFrame(factor, index=weights.index, columns=weights.columns).stack()


def rake_school_weight(persons: pd.DataFrame, census: pd.DataFrame, *, max_iter: int = 200,
                       tol: float = 1e-9) -> pd.DataFrame:
    """Raking factors of the SrV person weight per district, age band, sex and school class.

    ``persons`` has ``kreis, age, sex, school_class, weight``; ``census`` has at least
    ``kreis, age_band, share_with``. Inside each district and age band of :data:`AGE_BANDS`,
    iterative proportional fitting over the persons of class ``with`` and ``without`` keeps the
    weighted totals by sex and sets the weighted share of ``with`` to the census share. Persons of
    class ``other`` and persons outside the bands keep factor 1 and get no row.

    Returns :data:`FACTOR_COLUMNS`. Raises ``ValueError`` naming the cell when a cell has persons of
    only one school class, when its census row is missing, or when the fit leaves a margin
    difference above ``tol`` (relative to the cell total). Also raises on a negative weight
    (:func:`read_srv_persons` drops those; any other caller must too) and when no cell is raked at
    all. ``.attrs`` holds ``n_persons``, ``n_eligible``, ``n_other_class``, ``n_outside_bands`` and
    ``n_missing_or_zero_weight``.
    """
    bands, eligible = _eligible(persons)
    weight = pd.to_numeric(persons["weight"], errors="coerce")
    n_negative = int((weight < 0).sum())
    if n_negative:
        raise ValueError("school-weight raking: %d of %d persons have a negative weight; drop them first "
                         "(read_srv_persons does)" % (n_negative, len(persons)))
    n_missing_or_zero = int((weight.isna() | (weight == 0)).sum())
    frame = persons.loc[eligible, ["kreis", "sex", "school_class"]].assign(
        age_band=bands[eligible], weight=weight[eligible].fillna(0.0))

    census_share = census.set_index(_CELL)["share_with"]
    pieces = []
    for cell, group in frame.groupby(_CELL, sort=True):
        classes = set(group["school_class"])
        sums = group.groupby("school_class")["weight"].sum()
        if classes != {SCHOOL_WITH, SCHOOL_WITHOUT} or (sums <= 0).any():
            raise ValueError("school-weight raking: cell district %s, ages %s has persons (with a positive "
                             "weight) of only one school class (%s); the census share cannot be met"
                             % (cell[0], cell[1], sorted(classes)))
        if cell not in census_share.index:
            raise ValueError("school-weight raking: cell district %s, ages %s has no census row" % cell)
        share = float(census_share.loc[cell])
        if not 0.0 < share < 1.0:
            raise ValueError("school-weight raking: cell district %s, ages %s: census share %r is not inside (0, 1)"
                             % (cell[0], cell[1], share))
        table = group.pivot_table(index="sex", columns="school_class", values="weight", aggfunc="sum",
                                  fill_value=0.0)[[SCHOOL_WITH, SCHOOL_WITHOUT]]
        factor = _rake_cell(cell, table, share, max_iter, tol).rename("factor").reset_index()
        counts = group.groupby(["sex", "school_class"]).size().rename("n_persons").reset_index()
        factor = factor.merge(counts, on=["sex", "school_class"], how="inner")
        pieces.append(factor.assign(kreis=cell[0], age_band=cell[1]))

    if not pieces:
        raise ValueError("school-weight raking: no cell to rake; none of the %d persons is aged %d to %d with "
                         "school class with or without" % (len(persons), AGE_BANDS[0][0], AGE_BANDS[-1][1]))
    factors = pd.concat(pieces, ignore_index=True)[FACTOR_COLUMNS]
    factors["n_persons"] = factors["n_persons"].astype(int)
    n_persons = len(persons)
    n_eligible = int(eligible.sum())
    n_outside = int(bands.isna().sum())
    n_other = int((bands.notna() & ~eligible).sum())
    factors.attrs.update(n_persons=n_persons, n_eligible=n_eligible, n_other_class=n_other,
                         n_outside_bands=n_outside, n_missing_or_zero_weight=n_missing_or_zero)
    logger.info("%s raked %d cells: %d/%d persons (%.1f%%) eligible; factor 1 for %d outside the age bands "
                "(incl. missing age) and %d of class other; %d with a missing or zero weight",
                _LOG_TAG, factors.groupby(_CELL).ngroups, n_eligible, n_persons,
                100.0 * n_eligible / n_persons if n_persons else float("nan"), n_outside, n_other,
                n_missing_or_zero)
    return factors


def school_weight_factor(persons: pd.DataFrame, factors: pd.DataFrame, *,
                         min_eligible_share: float = DEFAULT_MIN_ELIGIBLE_SHARE) -> pd.Series:
    """Dimensionless school-degree factor of each person (index of ``persons``).

    The factor of the person's cell; 1.0 outside the age bands or for class ``other``. The eligible
    persons and the factor-1 persons by reason are logged as a rate. Raises ``ValueError`` when an
    eligible person's cell has no row in ``factors`` (naming the cell), when no person is eligible,
    or when the eligible share of ``persons`` is below ``min_eligible_share`` (fraction in [0, 1],
    default :data:`DEFAULT_MIN_ELIGIBLE_SHARE`), which points to a broken age or class column.
    """
    bands, eligible = _eligible(persons)
    n_persons, n_eligible = len(persons), int(eligible.sum())
    n_outside = int(bands.isna().sum())
    n_missing_age = int(pd.to_numeric(persons["age"], errors="coerce").isna().sum())
    n_other = int((bands.notna() & ~eligible).sum())
    share = n_eligible / n_persons if n_persons else 0.0
    logger.info("%s factor lookup: eligible %d/%d (%.1f%%); factor 1 for %d outside ages %d-%d (%d of them "
                "without an age) and %d of class other", _LOG_TAG, n_eligible, n_persons, 100.0 * share,
                n_outside, AGE_BANDS[0][0], AGE_BANDS[-1][1], n_missing_age, n_other)
    if n_eligible == 0:
        raise ValueError("school-weight factors: none of the %d persons is eligible (aged %d to %d with school "
                         "class with or without)" % (n_persons, AGE_BANDS[0][0], AGE_BANDS[-1][1]))
    if share < min_eligible_share:
        raise ValueError("school-weight factors: only %d/%d persons (%.1f%%) are eligible, below the floor "
                         "min_eligible_share=%.2f; %d are outside the age bands (%d without an age) and %d of "
                         "class other; check the age and school-class columns"
                         % (n_eligible, n_persons, 100.0 * share, min_eligible_share, n_outside, n_missing_age,
                            n_other))
    keys = persons[["kreis", "sex", "school_class"]].assign(age_band=bands)[_SUBCELL]
    lookup = factors.set_index(_SUBCELL)["factor"]
    if lookup.index.duplicated().any():
        raise ValueError("school-weight factors: duplicated cells %s"
                         % lookup.index[lookup.index.duplicated()].tolist()[:5])
    factor = pd.Series(1.0, index=persons.index)
    if eligible.any():
        index = pd.MultiIndex.from_frame(keys[eligible])
        found = lookup.reindex(index)
        if found.isna().any():
            missing = sorted(set(index[found.isna().to_numpy()]))
            raise ValueError("school-weight factors: %d eligible persons have no factor row; cells "
                             "(district, ages, sex, class) %s" % (int(found.isna().sum()), missing[:5]))
        factor[eligible] = found.to_numpy()
    return factor


def apply_school_weight(persons: pd.DataFrame, factors: pd.DataFrame, *,
                        min_eligible_share: float = DEFAULT_MIN_ELIGIBLE_SHARE) -> pd.Series:
    """Corrected weight: the original ``weight`` times :func:`school_weight_factor`."""
    factor = school_weight_factor(persons, factors, min_eligible_share=min_eligible_share)
    return pd.to_numeric(persons["weight"], errors="coerce") * factor


def harmonise_srv_school_corrected(persons: pd.DataFrame, trips: pd.DataFrame, households: pd.DataFrame,
                                   factors: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """:func:`srv_plan_structure.harmonise_srv` with the school-corrected weight (ADR-0219 decision 12).

    The frames of ``harmonise_srv`` (same guards, exclusions and columns), with the person weight and the
    weight of every trip of a person multiplied by the person's dimensionless factor of
    :func:`school_weight_factor` (1.0 outside the raking, an error for an eligible person whose cell has
    no row in ``factors``). ``persons`` must carry the columns of ``harmonise_srv`` and
    :data:`SCHOOL_DEGREE_COLUMN`. The correction lives here and not in ``harmonise_srv`` because the cached
    synthesis stages hash ``srv_plan_structure`` and never pass factors: an import from there to this
    module would put this module and the work-control universe into their cache tokens for nothing.
    """
    U._require_columns(persons, [SCHOOL_DEGREE_COLUMN], "persons (school-corrected weight)")
    out_persons, out_trips = SRV.harmonise_srv(persons, trips, households)

    kreis_by_household = households.assign(kreis=kreis_from_ags(households["AGS"]))[["HHNR", "kreis"]]
    described_raw = persons.merge(kreis_by_household, on="HHNR", how="left")
    described_raw["pid"] = described_raw["HHNR"].astype(str) + "_" + described_raw["PNR"].astype(str)
    kept = described_raw[described_raw["pid"].isin(set(out_persons["pid"]))].reset_index(drop=True)
    n_duplicated = int(kept["pid"].duplicated().sum())
    n_without_row = len(set(out_persons["pid"]) - set(kept["pid"]))
    if n_duplicated or n_without_row:
        raise ValueError("SrV persons: the school factor is looked up per person, but %d harmonised persons "
                         "meet %d raw rows with %d distinct person ids: %d duplicated person ids (a repeated "
                         "HHNR_PNR or household number) and %d harmonised persons without a raw row"
                         % (len(out_persons), len(kept), kept["pid"].nunique(), n_duplicated, n_without_row))
    sex_code = pd.to_numeric(kept["V_GESCHLECHT"], errors="coerce")
    unknown_sex = sorted(set(sex_code[~sex_code.isin(list(V_GESCHLECHT_SEX))].astype(str)))
    if unknown_sex:
        raise ValueError("V_GESCHLECHT: codes %s are outside the codebook list %s"
                         % (unknown_sex, sorted(V_GESCHLECHT_SEX)))
    age = pd.to_numeric(kept["V_ALTER"], errors="coerce")
    described = pd.DataFrame({"kreis": kept["kreis"], "age": age.where(age >= 0), "sex": sex_code.map(V_GESCHLECHT_SEX),
                              "school_class": srv_school_class(kept[SCHOOL_DEGREE_COLUMN])})
    factor = pd.Series(school_weight_factor(described, factors).to_numpy(dtype=float), index=kept["pid"].to_numpy())
    outside_raking = ~_eligible(described)[1].to_numpy()

    corrected_persons = out_persons.copy()
    corrected_persons["weight"] = corrected_persons["weight"] * corrected_persons["pid"].map(factor).to_numpy(float)
    corrected_trips = out_trips.copy()
    corrected_trips["weight"] = corrected_trips["weight"] * corrected_trips["pid"].map(factor).to_numpy(float)
    logger.info("%s school-corrected weight: persons %.1f -> %.1f (%+.3f%%), trips %.1f -> %.1f (%+.3f%%); factor "
                "%.3f to %.3f, 1 for %d of %d persons outside the raking, exactly 1 for %d raked persons", _LOG_TAG,
                out_persons["weight"].sum(), corrected_persons["weight"].sum(),
                100.0 * (corrected_persons["weight"].sum() / out_persons["weight"].sum() - 1.0),
                out_trips["weight"].sum(), corrected_trips["weight"].sum(),
                100.0 * (corrected_trips["weight"].sum() / out_trips["weight"].sum() - 1.0),
                factor.min(), factor.max(), int((factor.to_numpy()[outside_raking] == 1.0).sum()),
                int(outside_raking.sum()), int((factor.to_numpy()[~outside_raking] == 1.0).sum()))
    return corrected_persons, corrected_trips


def read_school_weight_factors(path: Path) -> pd.DataFrame:
    """Read the committed factor table (comment header lines start with ``#``)."""
    factors = pd.read_csv(path, comment="#", dtype={"kreis": str, "age_band": str, "sex": str,
                                                     "school_class": str})
    U._require_columns(factors, FACTOR_COLUMNS, str(path))
    return factors


# --------------------------------------------------------------------------- SrV reader
def read_srv_persons(raw_dir: Path, factors_path: Path | None = None) -> pd.DataFrame:
    """SrV 2023 persons with district, age, sex, school class and the (corrected) weight.

    ``raw_dir`` holds the local-only scientific-use files ``SrV2023_Personen.csv`` and
    ``SrV2023_Haushalte.csv``. Columns: ``HHNR, PNR, kreis`` (first five digits of the household
    AGS), ``age`` (``V_ALTER``, NaN for a negative code), ``sex`` (:data:`V_GESCHLECHT_SEX`),
    ``school_class`` (:func:`srv_school_class`), ``weight_plain`` (``GEWICHT_P_ZENSUS``) and
    ``weight`` (corrected with the factor table at ``factors_path`` when given, else equal to
    ``weight_plain``), plus the raw columns the person universe of the work control reads
    (:data:`srv_participation_universe.PERSON_COLUMNS`). Persons with a negative weight are
    dropped and counted in ``.attrs["n_negative_weight"]``; a person without a district or with an
    unknown sex code raises.
    """
    raw_dir = Path(raw_dir)
    for name in (PERSONS_FILE, HOUSEHOLDS_FILE):
        if not (raw_dir / name).is_file():
            raise FileNotFoundError("SrV file %s is missing in the raw directory %s" % (name, raw_dir))
    columns = list(dict.fromkeys(list(U.PERSON_COLUMNS) + ["V_GESCHLECHT", "V_SCHULAB"]))
    raw = pd.read_csv(raw_dir / PERSONS_FILE, usecols=columns, **CSV_READ_KWARGS)
    households = pd.read_csv(raw_dir / HOUSEHOLDS_FILE, usecols=U.HOUSEHOLD_COLUMNS, **CSV_READ_KWARGS)
    n_total = len(raw)

    weight = pd.to_numeric(raw["GEWICHT_P_ZENSUS"], errors="coerce")
    negative = weight < 0
    n_negative = int(negative.sum())
    n_missing = int(weight.isna().sum())
    raw = raw[~negative].reset_index(drop=True)
    logger.info("%s persons: %d/%d kept, %d dropped for a negative GEWICHT_P_ZENSUS (%.2f%%), %d with a "
                "missing weight kept", _LOG_TAG, len(raw), n_total, n_negative,
                100.0 * n_negative / n_total if n_total else float("nan"), n_missing)

    kreis_by_household = pd.Series(kreis_from_ags(households["AGS"]).to_numpy(), index=households["HHNR"].to_numpy())
    if kreis_by_household.index.duplicated().any():
        raise ValueError("SrV households: duplicated HHNR")
    kreis = raw["HHNR"].map(kreis_by_household)
    if kreis.isna().any():
        raise ValueError("SrV persons: %d of %d persons have no household with a valid AGS"
                         % (int(kreis.isna().sum()), len(raw)))
    sex_code = pd.to_numeric(raw["V_GESCHLECHT"], errors="coerce")
    unknown_sex = sorted(set(sex_code[~sex_code.isin(list(V_GESCHLECHT_SEX))].astype(str)))
    if unknown_sex:
        raise ValueError("V_GESCHLECHT: codes %s are outside the codebook list %s"
                         % (unknown_sex, sorted(V_GESCHLECHT_SEX)))
    age = pd.to_numeric(raw["V_ALTER"], errors="coerce")

    persons = pd.DataFrame({
        "kreis": kreis.to_numpy(),
        "age": age.where(age >= 0).to_numpy(),
        "sex": sex_code.map(V_GESCHLECHT_SEX).to_numpy(),
        "school_class": srv_school_class(raw["V_SCHULAB"]).to_numpy(),
        "weight_plain": pd.to_numeric(raw["GEWICHT_P_ZENSUS"], errors="coerce").to_numpy(),
    })
    persons = pd.concat([raw[columns].reset_index(drop=True), persons], axis=1)
    persons = persons[["HHNR", "PNR", "kreis", "age", "sex", "school_class", "weight_plain"]
                      + [c for c in columns if c not in ("HHNR", "PNR")]]
    if factors_path is None:
        persons["weight"] = persons["weight_plain"]
    else:
        factors = read_school_weight_factors(Path(factors_path))
        persons["weight"] = apply_school_weight(persons.assign(weight=persons["weight_plain"]), factors)
    persons.attrs.update(n_persons_total=n_total, n_negative_weight=n_negative, n_missing_weight=n_missing,
                         weight_corrected=factors_path is not None)
    return persons
