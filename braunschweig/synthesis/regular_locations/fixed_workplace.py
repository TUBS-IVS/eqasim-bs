"""Fixed-workplace state of synthetic residents, taken from the MiD 2023 (issue #203).

Every employed resident either has ONE fixed workplace (and later gets one regular work location in
the register) or has NO fixed workplace (changing places: craft trades, field service, drivers, ...)
and keeps that state without a site. This module derives that state per resident from the answer of
the resident's MiD donor, without changing PopulationSim.

Source variable
---------------
``P_ARB_ENTF`` of the MiD 2023 person table ("Entfernung zur Arbeitsstaette [km]", CATI/CAWI,
MiD 2023 codeplan B1, sheet Personen): a metric distance 0 to 200 km for a person with a fixed
workplace, code ``996`` "keine feste Arbeitsstaette", ``999`` no answer, and the design codes
``1110`` (home-office / job-related mobility module not received), ``2202`` (not collected in PAPI),
``2206`` (proxy interview), ``4402`` (child under 14), ``4404`` (not employed) and ``4407`` (no
information on the activity). Only persons inside the home-office module answer it; ``P_TAET`` 5
(parental or care leave) and 7 (voluntary service) are never asked the module.

Why ``P_ARB_ENTF`` and not the commute-mode item
------------------------------------------------
``P_ARB_VM2_G`` (the item "keine feste Arbeitsstaette" of the commute-mode multiple choice) is NOT
the source: a person with changing places can tick the modes they use and leave this item empty, so
it under-reports the state. ``P_ARB_ENTF`` asks for the distance to THE workplace and offers
"no fixed workplace" as an explicit answer, so it is the direct question. The mode item is read only
for one consistency count in the log (answering donors where the two disagree).

Imputation (ASSUMPTION)
-----------------------
A donor outside the module (``not_asked``) or without an answer (``no_answer``) has no reported
state. Such a resident draws the state from a Bernoulli trial with the ``P_GEW``-weighted share of
"no fixed workplace" among the ANSWERING donors of the resident's CELL: its own ``P_TAET`` code
crossed with its own-workplace day (``own_workplace_day``: the day holds at least one trip to the own
workplace). The assumption is that, within such a cell, the donors not asked have the share of the
answering ones. This deliberately transfers an answer of the home-office module population-wide;
the owner decided it on 10 December 2026 (argued in ADR-0223).

Why the own-workplace day: a person without a fixed workplace rarely reports a trip to "the" own
workplace, so the share differs sharply between the two day classes (the owner's check of the 100 %
production run on 10 December 2026). A share per
``P_TAET`` alone gave the imputed persons without such a trip a share between the two.

* Donor side: ``own_workplace_day`` is True for a MiD person with at least one leg ``W_ZWECK`` 1
  (``braunschweig.popsim.trips.own_workplace_marker``) in the MiD trip table (:data:`MID_TRIPS_FILE`,
  :func:`load_mid_own_workplace_days`); a person without legs has none. Only donors whose reporting
  day is a weekday in the sense of the model's weekday diary universe count for the shares:
  ``kernwo`` in ``braunschweig.popsim.trips.WEEKDAY_DIARY_KERNWO`` (the seed's day filter, Monday to
  Friday), because the residents' trips come from weekday diaries. The rbW summary legs, which the
  trip build drops, are not told apart here (``W_RBW`` is not read).
* Resident side: ``own_workplace_day`` is True for a resident whose synthetic trips hold one with the
  own-workplace marker (the register stage derives it as rule R1 of ``roles`` does).

Fallback chain, each level counted and logged (CLAUDE.md "Fallback transparency"): a cell with fewer
than ``min_group_respondents`` answering weekday donors takes the share of its ``P_TAET`` code over
both day classes (``group``); a code with fewer than ``min_group_respondents`` such donors, a code
outside ``EMPLOYED_TAET`` (5, 7, 99, ...) and a missing code take the overall share of all answering
employed weekday donors (``overall``). ``imputation_share_source`` names the level per resident
(:data:`IMPUTATION_SHARE_SOURCES`).

Donor key
---------
A resident's donor is the ATTRIBUTE donor: the MiD person whose answers the resident's attributes
(``P_TAET`` included) were copied from. Its key is ``(attribute_source_H_ID, attribute_source_P_ID)``
(``braunschweig.popsim.passenger_availability.ATTRIBUTE_SOURCE_HOUSEHOLD_COLUMN`` /
``ATTRIBUTE_SOURCE_PERSON_COLUMN``) where both columns exist and are not null for that resident, and
otherwise its own ``(H_ID, P_ID)``. These protected keys equal ``(H_ID, P_ID)`` for a real donor person
and the MIRROR donor's keys for a member-completion filler, whose own ``(H_ID, P_ID)`` (host household,
fresh ``P_ID``) belongs to no MiD respondent.

``(source_H_ID, source_P_ID)`` is deliberately NOT used: it is the PLAN donor. After member completion,
``braunschweig.popsim.weekend_plan_match.reassign_weekend_plan_sources`` and
``braunschweig.popsim.diary_plan_match.reassign_diaryless_plan_sources`` overwrite it with another
respondent whose diary the resident follows (weekend households, persons without a usable weekday
diary). That respondent's workplace answer is not the resident's: taking it would pair the plan
donor's answer with the attribute donor's ``P_TAET``.

Every resident of the MiD producer has a donor, so a key missing from the MiD table raises; that also
catches a filler when the attribute keys are absent.

Randomness: one ``numpy.random.default_rng(random_seed + FIXED_WORKPLACE_SEED_OFFSET)`` stream, one
uniform per resident over the residents sorted by ``person_id`` (reported residents draw too and
discard it), so neither the input row order nor the reported state of another resident changes a
resident's draw. No global or shared stream is used.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.popsim.attributes import EMPLOYED_TAET
from braunschweig.popsim.passenger_availability import (ATTRIBUTE_SOURCE_HOUSEHOLD_COLUMN,
                                                        ATTRIBUTE_SOURCE_PERSON_COLUMN)
from braunschweig.popsim.trips import WEEKDAY_DIARY_KERNWO, own_workplace_marker

logger = logging.getLogger(__name__)

LOG_PREFIX = "[regular fixed workplace]"

# ----------------------------------------------------------------------------- MiD source codes

#: MiD 2023 person column "Entfernung zur Arbeitsstaette [km] (CATI/CAWI)".
MID_WORKPLACE_DISTANCE_COLUMN = "P_ARB_ENTF"
#: Answer "keine feste Arbeitsstaette" of ``P_ARB_ENTF``.
MID_NO_FIXED_WORKPLACE_CODE = 996
#: Metric answer range of ``P_ARB_ENTF`` in km (both ends inclusive): a person with a fixed workplace.
MID_WORKPLACE_DISTANCE_RANGE_KM = (0.0, 200.0)
#: "keine Angabe" of ``P_ARB_ENTF``.
MID_NO_ANSWER_CODE = 999
#: Design codes of ``P_ARB_ENTF``: the question was not put to the person.
MID_MODULE_NOT_RECEIVED_CODE = 1110  # home-office / job-related mobility module not received
MID_NOT_COLLECTED_PAPI_CODE = 2202  # not collected in the paper (PAPI) questionnaire
MID_PROXY_INTERVIEW_CODE = 2206  # proxy interview
MID_CHILD_UNDER_14_CODE = 4402  # child under 14
MID_NOT_EMPLOYED_CODE = 4404  # not employed
MID_NO_ACTIVITY_INFO_CODE = 4407  # no information on the activity
MID_DESIGN_CODES = (
    MID_MODULE_NOT_RECEIVED_CODE,
    MID_NOT_COLLECTED_PAPI_CODE,
    MID_PROXY_INTERVIEW_CODE,
    MID_CHILD_UNDER_14_CODE,
    MID_NOT_EMPLOYED_CODE,
    MID_NO_ACTIVITY_INFO_CODE,
)
#: Commute-mode multiple-choice item "keine feste Arbeitsstaette" (0/1 plus design codes); used only for
#: the consistency count in the log, never as the source (see the module docstring).
MID_MODE_ITEM_NO_FIXED_WORKPLACE = "P_ARB_VM2_G"
#: The two substantive values of the mode item: not ticked / ticked.
_MODE_ITEM_ANSWER_VALUES = (0, 1)

#: MiD 2023 person column of the reporting day ("Kernwoche"); the weekday codes are
#: ``braunschweig.popsim.trips.WEEKDAY_DIARY_KERNWO``.
MID_REPORTING_DAY_COLUMN = "kernwo"

#: The MiD person columns this module reads.
MID_PERSON_COLUMNS = ("H_ID", "P_ID", "P_TAET", "P_GEW", MID_WORKPLACE_DISTANCE_COLUMN,
                      MID_MODE_ITEM_NO_FIXED_WORKPLACE, MID_REPORTING_DAY_COLUMN)

#: File name of the MiD 2023 trip table. The repository has no shared constant for it (the donor loader
#: ``braunschweig.popsim.mid.donor.load_mid_wege`` spells it inline, behind the heavy ``popsim.mid``
#: package); same spelling.
MID_TRIPS_FILE = "MiD2023_Wege.csv"
#: The MiD trip columns this module reads.
MID_TRIP_COLUMNS = ("H_ID", "P_ID", "W_ZWECK")

# ----------------------------------------------------------------------------- states and parameters

#: Seed offset of the fixed-workplace draw; verified unused by every other ``*SEED_OFFSET`` in the repo.
FIXED_WORKPLACE_SEED_OFFSET = 90432

#: Classified answer of a MiD donor to ``P_ARB_ENTF``.
ANSWER_STATES = ("fixed", "no_fixed_workplace", "not_asked", "no_answer")
_REPORTED_STATES = ("fixed", "no_fixed_workplace")
#: How a resident's state was obtained: the donor's own answer, or the Bernoulli imputation.
EVIDENCE = ("reported", "imputed")
#: ``share_source`` values of :func:`no_fixed_workplace_shares`.
SHARE_SOURCE_GROUP = "group"
SHARE_SOURCE_FALLBACK = "all_employed_fallback"
#: ``imputation_share_source`` of a resident and ``share_source`` of a cell of
#: :func:`no_fixed_workplace_cell_shares`: the cell's own share, its ``P_TAET`` share, the overall share.
IMPUTATION_SHARE_SOURCES = ("group_and_day", "group", "overall")
SOURCE_GROUP_AND_DAY, SOURCE_GROUP, SOURCE_OVERALL = IMPUTATION_SHARE_SOURCES

#: ASSUMPTION: minimum number of answering donors a cell (``P_TAET`` x own-workplace day), and then a
#: ``P_TAET`` code, needs for its own share. With 30
#: respondents the standard error of a share around 0.1 is already about 0.055 (sqrt(0.1 * 0.9 / 30)),
#: i.e. half the share itself; a smaller cell or group's share is mostly noise, so it falls back one level.
DEFAULT_MIN_GROUP_RESPONDENTS = 30

#: Above this share of imputed residents drawn with the overall (fallback) share, a warning is logged:
#: most imputations then rest on the pooled share, not on the resident's own activity group.
FALLBACK_WARN_SHARE = 0.5

OUTPUT_COLUMNS = ("person_id", "no_fixed_workplace", "fixed_workplace_evidence")
#: Extra columns of :func:`assign_fixed_workplace_detailed`: which share an imputed resident was drawn with
#: (:data:`IMPUTATION_SHARE_SOURCES`, null for a reported state) and whether the resident's ``P_TAET`` is a
#: code of ``EMPLOYED_TAET``.
DETAIL_COLUMNS = ("imputation_share_source", "employed_code")
#: Columns of the cell table of :func:`no_fixed_workplace_cell_shares`.
CELL_COLUMNS = ("P_TAET", "own_workplace_day", "respondents", "share", "share_source")


# ----------------------------------------------------------------------------- loading


def load_mid_person_answers(mid_dir: str) -> pd.DataFrame:
    """Read ``H_ID, P_ID, P_TAET, P_GEW, P_ARB_ENTF, P_ARB_VM2_G, kernwo`` from the MiD 2023 person table.

    ``mid_dir`` is the raw MiD directory (config key ``braunschweig.population.popsim.mid_raw_path``);
    the person file is ``mid_dir / MID_PERSONS_FILE`` and its separator is detected from the header, as
    every other reader of the person table does (``braunschweig.popsim.mid.csv_format``).

    Raises ``FileNotFoundError`` when the file is missing and ``KeyError`` naming every missing column.
    """
    # Imported here, not at module level (the pattern of ``popsim.overnight_open_end``): importing
    # ``csv_format`` runs the ``popsim.mid`` package ``__init__``, which would pull the whole MiD seed
    # build into the import closure of every stage that reaches this module.
    from braunschweig.popsim.mid.csv_format import MID_PERSONS_FILE, detect_csv_separator

    persons_path = Path(mid_dir) / MID_PERSONS_FILE
    if not persons_path.is_file():
        raise FileNotFoundError(f"{LOG_PREFIX} MiD persons file not found: {persons_path}")
    separator = detect_csv_separator(persons_path)
    header = pd.read_csv(persons_path, sep=separator, nrows=0).columns
    missing = [column for column in MID_PERSON_COLUMNS if column not in header]
    if missing:
        raise KeyError(f"{LOG_PREFIX} {persons_path.name} lacks required column(s) {missing}")
    persons = pd.read_csv(persons_path, sep=separator, usecols=list(MID_PERSON_COLUMNS))
    logger.info("%s read %d MiD persons from %s", LOG_PREFIX, len(persons), persons_path)
    return persons[list(MID_PERSON_COLUMNS)]


def mid_trips_path(mid_dir: str) -> Path:
    """Path of the MiD 2023 trip table in the raw MiD directory."""
    return Path(mid_dir) / MID_TRIPS_FILE


def load_mid_own_workplace_days(mid_dir: str) -> pd.DataFrame:
    """Per MiD person in the trip table: ``[H_ID, P_ID, own_workplace_day]`` (one row per person).

    Reads ``H_ID, P_ID, W_ZWECK`` of :data:`MID_TRIPS_FILE` (separator detected from the header, as the
    person loader does); ``own_workplace_day`` is True when at least one leg has ``W_ZWECK`` 1
    (``braunschweig.popsim.trips.own_workplace_marker``). A person without a leg has no row (no
    own-workplace day). Raises ``FileNotFoundError`` for a missing file, ``KeyError`` naming missing
    columns and ``ValueError`` for a leg without a donor key or a readable ``W_ZWECK``.
    """
    from braunschweig.popsim.mid.csv_format import detect_csv_separator

    trips_path = mid_trips_path(mid_dir)
    if not trips_path.is_file():
        raise FileNotFoundError(f"{LOG_PREFIX} MiD trip file not found: {trips_path}")
    separator = detect_csv_separator(trips_path)
    header = pd.read_csv(trips_path, sep=separator, nrows=0).columns
    missing = [column for column in MID_TRIP_COLUMNS if column not in header]
    if missing:
        raise KeyError(f"{LOG_PREFIX} {trips_path.name} lacks required column(s) {missing}")
    legs = pd.read_csv(trips_path, sep=separator, usecols=list(MID_TRIP_COLUMNS))
    if legs[["H_ID", "P_ID"]].isna().any().any():
        raise ValueError(f"{LOG_PREFIX} {trips_path.name} has legs without H_ID / P_ID")
    legs = legs.assign(own_workplace_day=own_workplace_marker(legs).to_numpy(),
                       H_ID=legs["H_ID"].astype("int64"), P_ID=legs["P_ID"].astype("int64"))
    days = legs.groupby(["H_ID", "P_ID"], sort=True)["own_workplace_day"].any().reset_index()
    logger.info("%s read %d MiD legs of %d persons from %s; persons with an own-workplace leg %d (%s)",
                LOG_PREFIX, len(legs), len(days), trips_path, int(days["own_workplace_day"].sum()),
                _percent(int(days["own_workplace_day"].sum()), len(days)))
    return days


# ----------------------------------------------------------------------------- classification


def classify_mid_answers(mid_persons: pd.DataFrame, own_workplace_days: pd.DataFrame) -> pd.DataFrame:
    """Classify each MiD person's ``P_ARB_ENTF`` into one of :data:`ANSWER_STATES`.

    ``own_workplace_days`` is the frame of :func:`load_mid_own_workplace_days`. Returns ``[H_ID, P_ID,
    P_TAET, P_GEW, answer, mode_item_disagrees, weekday_reporter, own_workplace_day]``: ``answer`` is
    ``fixed`` (0 to 200 km), ``no_fixed_workplace`` (996), ``not_asked`` (a design code) or ``no_answer``
    (999); ``mode_item_disagrees`` is True for an answering donor whose mode item ``P_ARB_VM2_G`` (0/1)
    says the opposite; ``weekday_reporter`` is ``kernwo`` in ``WEEKDAY_DIARY_KERNWO``;
    ``own_workplace_day`` is True for a person with an own-workplace leg (False without a row in
    ``own_workplace_days``). Any other ``P_ARB_ENTF`` value (also a missing one) raises ``ValueError``
    naming it, and so does a missing or duplicated donor key in either frame.
    """
    missing = [column for column in MID_PERSON_COLUMNS if column not in mid_persons.columns]
    if missing:
        raise KeyError(f"{LOG_PREFIX} MiD person frame lacks required column(s) {missing}")
    if mid_persons[["H_ID", "P_ID"]].isna().any().any():
        raise ValueError(f"{LOG_PREFIX} MiD person frame has missing H_ID / P_ID values")
    duplicated = mid_persons.duplicated(subset=["H_ID", "P_ID"], keep=False)
    if duplicated.any():
        raise ValueError(f"{LOG_PREFIX} {int(duplicated.sum())} MiD person rows share a duplicated (H_ID, P_ID) key")

    distance = pd.to_numeric(mid_persons[MID_WORKPLACE_DISTANCE_COLUMN], errors="coerce")
    low, high = MID_WORKPLACE_DISTANCE_RANGE_KM
    is_fixed = distance.between(low, high, inclusive="both")
    is_none = distance == MID_NO_FIXED_WORKPLACE_CODE
    is_not_asked = distance.isin(MID_DESIGN_CODES)
    is_no_answer = distance == MID_NO_ANSWER_CODE
    unknown = ~(is_fixed | is_none | is_not_asked | is_no_answer)
    if unknown.any():
        values = sorted(mid_persons.loc[unknown, MID_WORKPLACE_DISTANCE_COLUMN].astype(str).unique())
        raise ValueError(
            f"{LOG_PREFIX} {int(unknown.sum())} MiD persons have a {MID_WORKPLACE_DISTANCE_COLUMN} value that is "
            f"neither a distance in {MID_WORKPLACE_DISTANCE_RANGE_KM} km nor a known code: {values[:10]}"
        )
    answer = np.select(
        [is_fixed, is_none, is_not_asked, is_no_answer],
        list(ANSWER_STATES),
        default="",
    )

    mode_item = pd.to_numeric(mid_persons[MID_MODE_ITEM_NO_FIXED_WORKPLACE], errors="coerce")
    mode_item_answered = mode_item.isin(_MODE_ITEM_ANSWER_VALUES)
    mode_item_disagrees = (is_fixed | is_none) & mode_item_answered & ((mode_item == 1) != is_none)

    for column in ("H_ID", "P_ID", "own_workplace_day"):
        if column not in own_workplace_days.columns:
            raise KeyError(f"{LOG_PREFIX} the own-workplace days lack the column {column!r}")
    if own_workplace_days.duplicated(subset=["H_ID", "P_ID"]).any():
        raise ValueError(f"{LOG_PREFIX} the own-workplace days hold a duplicated (H_ID, P_ID) key")
    keys = pd.MultiIndex.from_arrays([mid_persons["H_ID"].astype("int64"), mid_persons["P_ID"].astype("int64")])
    day_keys = pd.MultiIndex.from_arrays([own_workplace_days["H_ID"].astype("int64"),
                                          own_workplace_days["P_ID"].astype("int64")])
    position = day_keys.get_indexer(keys)
    own_day = np.zeros(len(mid_persons), dtype=bool)
    own_day[position >= 0] = own_workplace_days["own_workplace_day"].astype(bool).to_numpy()[position[position >= 0]]
    n_unmatched = int((~day_keys.isin(keys)).sum())
    if n_unmatched:
        logger.warning("%s %d person(s) of the MiD trip table are not in the person table; their legs are ignored",
                       LOG_PREFIX, n_unmatched)
    weekday = pd.to_numeric(mid_persons[MID_REPORTING_DAY_COLUMN], errors="coerce").isin(WEEKDAY_DIARY_KERNWO)

    out = pd.DataFrame({
        "H_ID": mid_persons["H_ID"].astype("int64").to_numpy(),
        "P_ID": mid_persons["P_ID"].astype("int64").to_numpy(),
        "P_TAET": mid_persons["P_TAET"].to_numpy(),
        "P_GEW": mid_persons["P_GEW"].to_numpy(),
        "answer": answer,
        "mode_item_disagrees": mode_item_disagrees.to_numpy(dtype=bool),
        "weekday_reporter": weekday.to_numpy(dtype=bool),
        "own_workplace_day": own_day,
    })
    return out


# ----------------------------------------------------------------------------- shares


def _answering_weekday_donors(answers: pd.DataFrame) -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """``(answering employed weekday donors, P_GEW, P_GEW of the "no fixed workplace" answers)``.

    Raises ``ValueError`` when no such donor exists or one has a missing or non-positive weight.
    """
    answering = answers[answers["answer"].isin(_REPORTED_STATES) & answers["P_TAET"].isin(EMPLOYED_TAET)
                        & answers["weekday_reporter"].astype(bool)]
    if answering.empty:
        raise ValueError(f"{LOG_PREFIX} no employed MiD donor with a weekday reporting day answered "
                         f"{MID_WORKPLACE_DISTANCE_COLUMN}; the no-fixed-workplace share is undefined")
    weight = pd.to_numeric(answering["P_GEW"], errors="coerce")
    bad_weight = ~(weight > 0) | ~np.isfinite(weight)
    if bad_weight.any():
        raise ValueError(f"{LOG_PREFIX} {int(bad_weight.sum())} answering MiD donors have a missing or "
                         "non-positive P_GEW")
    return answering, weight, weight.where(answering["answer"] == "no_fixed_workplace", 0.0)


def no_fixed_workplace_shares(answers: pd.DataFrame, *, min_group_respondents: int) -> tuple[pd.DataFrame, float]:
    """Weighted share of "no fixed workplace" per employed ``P_TAET`` code, and over all employed donors.

    ``answers`` is the frame of :func:`classify_mid_answers`. Only ANSWERING donors (``fixed`` or
    ``no_fixed_workplace``) of a ``P_TAET`` code in ``EMPLOYED_TAET`` with a weekday reporting day
    (``weekday_reporter``) count; each is weighted with ``P_GEW``. Returns ``(shares, overall_share)``:
    ``shares`` has one row per code in ``EMPLOYED_TAET`` with ``P_TAET, respondents, share, share_source``;
    ``share_source`` is ``group`` (the code's own share) or ``all_employed_fallback`` when fewer than
    ``min_group_respondents`` donors answered, in which case ``share`` holds the overall share that is used
    instead.

    Raises ``ValueError`` when no such donor answered or an answering donor has a missing or
    non-positive weight.
    """
    if int(min_group_respondents) < 1:
        raise ValueError(f"{LOG_PREFIX} min_group_respondents must be >= 1, got {min_group_respondents}")
    answering, weight, weight_none = _answering_weekday_donors(answers)
    overall_share = float(weight_none.sum() / weight.sum())

    taet = answering["P_TAET"].astype("int64")
    respondents = taet.value_counts()
    weight_by_taet = weight.groupby(taet).sum()
    weight_none_by_taet = weight_none.groupby(taet).sum()

    rows = []
    for code in sorted(EMPLOYED_TAET):
        n = int(respondents.get(code, 0))
        if n >= int(min_group_respondents):
            share = float(weight_none_by_taet[code] / weight_by_taet[code])
            source = SHARE_SOURCE_GROUP
        else:
            share = overall_share
            source = SHARE_SOURCE_FALLBACK
        rows.append({"P_TAET": code, "respondents": n, "share": share, "share_source": source})
    shares = pd.DataFrame(rows, columns=["P_TAET", "respondents", "share", "share_source"])

    n_fallback = int((shares["share_source"] == SHARE_SOURCE_FALLBACK).sum())
    n_reported_employed = int((answers["answer"].isin(_REPORTED_STATES) & answers["P_TAET"].isin(EMPLOYED_TAET)).sum())
    logger.info(
        "%s no-fixed-workplace share over %d answering employed weekday donors %.1f%% (%d answering employed donors "
        "outside the weekday universe left out); employed P_TAET codes with their own share %d, with the overall "
        "share (fewer than %d respondents, fallback) %d: %s",
        LOG_PREFIX, len(answering), 100.0 * overall_share, n_reported_employed - len(answering),
        len(shares) - n_fallback, int(min_group_respondents), n_fallback,
        ", ".join(f"{r.P_TAET}: {100.0 * r.share:.1f}% (n={r.respondents}, {r.share_source})"
                  for r in shares.itertuples()),
    )
    return shares, overall_share


def no_fixed_workplace_cell_shares(answers: pd.DataFrame, *, min_group_respondents: int) -> tuple[pd.DataFrame, float]:
    """The share applied per (employed ``P_TAET`` code, own-workplace day) cell, and the overall share.

    The donors are those of :func:`no_fixed_workplace_shares`. Returns ``(cells, overall_share)``:
    ``cells`` has :data:`CELL_COLUMNS`, one row per code in ``EMPLOYED_TAET`` and ``own_workplace_day``
    (False, True); ``respondents`` counts the answering donors of the cell; ``share`` is the share an
    imputed resident of the cell draws with and ``share_source`` its level: ``group_and_day`` (the cell's
    own share, at least ``min_group_respondents`` respondents), else ``group`` (the code's share over both
    day classes, :func:`no_fixed_workplace_shares`), else ``overall``.
    """
    shares, overall_share = no_fixed_workplace_shares(answers, min_group_respondents=min_group_respondents)
    answering, weight, weight_none = _answering_weekday_donors(answers)
    key = [answering["P_TAET"].astype("int64").to_numpy(), answering["own_workplace_day"].astype(bool).to_numpy()]
    respondents = answering.groupby(key).size()
    weight_by_cell = weight.groupby(key).sum()
    weight_none_by_cell = weight_none.groupby(key).sum()
    by_code = shares.set_index("P_TAET")

    rows = []
    for code in sorted(EMPLOYED_TAET):
        for own_day in (False, True):
            n = int(respondents.get((code, own_day), 0))
            if n >= int(min_group_respondents):
                share = float(weight_none_by_cell[(code, own_day)] / weight_by_cell[(code, own_day)])
                source = SOURCE_GROUP_AND_DAY
            elif by_code.loc[code, "share_source"] == SHARE_SOURCE_GROUP:
                share, source = float(by_code.loc[code, "share"]), SOURCE_GROUP
            else:
                share, source = overall_share, SOURCE_OVERALL
            rows.append({"P_TAET": code, "own_workplace_day": own_day, "respondents": n, "share": share,
                         "share_source": source})
    cells = pd.DataFrame(rows, columns=list(CELL_COLUMNS))
    counts = cells["share_source"].value_counts()
    logger.info(
        "%s cells (employed P_TAET x own-workplace day) %d: own share %d, P_TAET share (fewer than %d respondents, "
        "first fallback) %d, overall share (second fallback) %d: %s",
        LOG_PREFIX, len(cells), int(counts.get(SOURCE_GROUP_AND_DAY, 0)), int(min_group_respondents),
        int(counts.get(SOURCE_GROUP, 0)), int(counts.get(SOURCE_OVERALL, 0)),
        ", ".join(f"{r.P_TAET}/{'own day' if r.own_workplace_day else 'other day'}: {100.0 * r.share:.1f}% "
                  f"(n={r.respondents}, {r.share_source})" for r in cells.itertuples()),
    )
    return cells, overall_share


# ----------------------------------------------------------------------------- assignment


def _donor_keys(persons: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Donor ``(H_ID, P_ID)`` per resident: the attribute donor where both keys are set, else its own ids.

    Never ``source_H_ID`` / ``source_P_ID`` (the plan donor; see the module docstring). Logs how many
    residents used which key.
    """
    donor_h = persons["H_ID"]
    donor_p = persons["P_ID"]
    has_attribute_key = pd.Series(False, index=persons.index)
    if ATTRIBUTE_SOURCE_HOUSEHOLD_COLUMN in persons.columns and ATTRIBUTE_SOURCE_PERSON_COLUMN in persons.columns:
        has_attribute_key = (persons[ATTRIBUTE_SOURCE_HOUSEHOLD_COLUMN].notna()
                             & persons[ATTRIBUTE_SOURCE_PERSON_COLUMN].notna())
        donor_h = persons[ATTRIBUTE_SOURCE_HOUSEHOLD_COLUMN].where(has_attribute_key, donor_h)
        donor_p = persons[ATTRIBUTE_SOURCE_PERSON_COLUMN].where(has_attribute_key, donor_p)
    n = len(persons)
    n_attribute = int(has_attribute_key.sum())
    logger.info(
        "%s donor key: attribute donor (%s, %s) %d of %d residents (%s), own (H_ID, P_ID) %d (%s)",
        LOG_PREFIX, ATTRIBUTE_SOURCE_HOUSEHOLD_COLUMN, ATTRIBUTE_SOURCE_PERSON_COLUMN,
        n_attribute, n, _percent(n_attribute, n), n - n_attribute, _percent(n - n_attribute, n),
    )
    if donor_h.isna().any() or donor_p.isna().any():
        n_missing = int((donor_h.isna() | donor_p.isna()).sum())
        raise ValueError(f"{LOG_PREFIX} {n_missing} residents have no donor key (H_ID / P_ID missing)")
    return donor_h.astype("int64"), donor_p.astype("int64")


def _percent(part: int, whole: int) -> str:
    return f"{100.0 * part / whole:.1f}%" if whole else "n/a"


def assign_fixed_workplace(
    persons: pd.DataFrame,
    answers: pd.DataFrame,
    *,
    random_seed: int,
    min_group_respondents: int,
) -> pd.DataFrame:
    """Assign each resident the fixed-workplace state of its MiD donor, imputed where not reported.

    The frame ``[person_id, no_fixed_workplace, fixed_workplace_evidence]`` of
    :func:`assign_fixed_workplace_detailed` (see there for the inputs, the rule and the errors).
    """
    frame, _summary = assign_fixed_workplace_detailed(persons, answers, random_seed=random_seed,
                                                      min_group_respondents=min_group_respondents)
    return frame[list(OUTPUT_COLUMNS)]


def assign_fixed_workplace_detailed(
    persons: pd.DataFrame,
    answers: pd.DataFrame,
    *,
    random_seed: int,
    min_group_respondents: int,
) -> tuple[pd.DataFrame, dict]:
    """Assign each resident the fixed-workplace state of its MiD donor, imputed where not reported.

    ``persons`` has ``person_id, H_ID, P_ID, P_TAET, own_workplace_day`` (bool: the resident's model day
    holds a trip to the own workplace) and optionally ``attribute_source_H_ID, attribute_source_P_ID``
    (the attribute donor; a filler's mirror donor); ``source_H_ID`` / ``source_P_ID`` are ignored (the
    plan donor); ``answers`` is the frame of :func:`classify_mid_answers`.

    Returns ``(frame, summary)``. ``frame`` is ``[person_id, no_fixed_workplace (bool),
    fixed_workplace_evidence, imputation_share_source, employed_code (bool)]`` sorted by ``person_id``; the
    evidence is ``reported`` for a donor answer and ``imputed`` for a Bernoulli draw with the share of the
    resident's cell (``P_TAET`` x ``own_workplace_day``, :func:`no_fixed_workplace_cell_shares`; see the
    module docstring), and ``imputation_share_source`` names the level of that share for an imputed
    resident (:data:`IMPUTATION_SHARE_SOURCES`; null for a reported one). ``summary`` holds what the draw
    applied: ``cells`` (the rows of the cell table as dicts), ``shares`` (the rows of
    :func:`no_fixed_workplace_shares`), ``overall_share``, ``min_group_respondents``, ``answering_donors``
    (MiD persons with a reported answer), ``answering_employed_weekday_donors`` (the ones the shares rest
    on) and ``mode_item_disagreements`` (answering donors whose mode item says the opposite).

    The counts logged here run over ALL residents given, role holders or not; the register stage counts
    the role holders, whose state is the one it keeps.

    Raises ``KeyError`` for a missing column and ``ValueError`` on a duplicated ``person_id``, an
    ``own_workplace_day`` that is not a bool column without missing values, and when residents' donor
    keys are missing from the MiD table (with their count).
    """
    required = ["person_id", "H_ID", "P_ID", "P_TAET", "own_workplace_day"]
    missing = [column for column in required if column not in persons.columns]
    if missing:
        raise KeyError(f"{LOG_PREFIX} persons frame lacks required column(s) {missing}")
    duplicated = persons["person_id"].duplicated(keep=False)
    if duplicated.any():
        raise ValueError(f"{LOG_PREFIX} {int(duplicated.sum())} persons rows share a duplicated person_id")
    if not pd.api.types.is_bool_dtype(persons["own_workplace_day"].dtype) or persons["own_workplace_day"].isna().any():
        raise ValueError(f"{LOG_PREFIX} persons['own_workplace_day'] must be a bool column without missing values, "
                         f"got dtype {persons['own_workplace_day'].dtype}")

    persons = persons.sort_values("person_id", kind="mergesort").reset_index(drop=True)
    donor_h, donor_p = _donor_keys(persons)

    answer_by_key = answers.set_index(["H_ID", "P_ID"])["answer"]
    donor_index = pd.MultiIndex.from_arrays([donor_h, donor_p], names=["H_ID", "P_ID"])
    position = answer_by_key.index.get_indexer(donor_index)
    unknown = position < 0
    if unknown.any():
        examples = [tuple(int(v) for v in key) for key in donor_index[unknown][:5]]
        raise ValueError(
            f"{LOG_PREFIX} {int(unknown.sum())} residents have a donor key (H_ID, P_ID) that is not in the MiD "
            f"person table, e.g. {examples}; every resident of the MiD producer must have a donor"
        )
    donor_answer = answer_by_key.to_numpy()[position]

    shares, _ = no_fixed_workplace_shares(answers, min_group_respondents=min_group_respondents)
    cells, overall_share = no_fixed_workplace_cell_shares(answers, min_group_respondents=min_group_respondents)
    cell_index = pd.MultiIndex.from_frame(cells[["P_TAET", "own_workplace_day"]].astype({"P_TAET": float}))
    taet = pd.to_numeric(persons["P_TAET"], errors="coerce").astype(float)
    own_day = persons["own_workplace_day"].astype(bool)
    cell_position = cell_index.get_indexer(pd.MultiIndex.from_arrays([taet, own_day]))
    in_cell = cell_position >= 0  # an employed code; every other code (and a missing one) takes the overall share
    share = np.full(len(persons), overall_share, dtype=float)
    share[in_cell] = cells["share"].to_numpy(dtype=float)[cell_position[in_cell]]
    source = np.full(len(persons), SOURCE_OVERALL, dtype=object)
    source[in_cell] = cells["share_source"].to_numpy(dtype=object)[cell_position[in_cell]]

    reported = np.isin(donor_answer, _REPORTED_STATES)
    imputed = ~reported
    rng = np.random.default_rng(int(random_seed) + FIXED_WORKPLACE_SEED_OFFSET)
    uniform = rng.random(len(persons))
    no_fixed = np.where(reported, donor_answer == "no_fixed_workplace", uniform < share)

    # The overall share is the designed value for codes without a cell of their own (5, 7, 99, missing,
    # non-employed codes, whose state matters only for an own-workplace trip). The failure signal is an
    # EMPLOYED code that falls back to it: its code should normally carry its own share.
    employed_code = in_cell
    out = pd.DataFrame({
        "person_id": persons["person_id"].to_numpy(),
        "no_fixed_workplace": no_fixed.astype(bool),
        "fixed_workplace_evidence": np.where(reported, EVIDENCE[0], EVIDENCE[1]),
        "imputation_share_source": pd.Series(np.where(reported, None, source), dtype="string"),
        "employed_code": employed_code.astype(bool),
    })

    n = len(out)
    n_reported_fixed = int((reported & ~no_fixed).sum())
    n_reported_none = int((reported & no_fixed).sum())
    n_imputed_fixed = int((imputed & ~no_fixed).sum())
    n_imputed_none = int((imputed & no_fixed).sum())
    n_imputed = n_imputed_fixed + n_imputed_none
    n_by_source = {level: int((imputed & (source == level)).sum()) for level in IMPUTATION_SHARE_SOURCES}
    n_imputed_employed = int((imputed & employed_code).sum())
    n_fallback_employed = int((imputed & employed_code & (source == SOURCE_OVERALL)).sum())
    n_answering = int(answers["answer"].isin(_REPORTED_STATES).sum())
    n_answering_weekday = int(sum(row["respondents"] for row in shares.to_dict("records")))
    n_disagree = int(answers["mode_item_disagrees"].sum())
    logger.info(
        "%s all residents (role or not) %d: reported fixed %d (%s), reported none %d (%s); imputed fixed %d (%s), "
        "imputed none %d (%s); imputed with the cell share (P_TAET x own-workplace day) %d (%s), the P_TAET share "
        "(first fallback) %d (%s), the overall share (second fallback) %d (%s); answering donors whose mode item "
        "disagrees %d of %d (%s)",
        LOG_PREFIX, n,
        n_reported_fixed, _percent(n_reported_fixed, n), n_reported_none, _percent(n_reported_none, n),
        n_imputed_fixed, _percent(n_imputed_fixed, n), n_imputed_none, _percent(n_imputed_none, n),
        n_by_source[SOURCE_GROUP_AND_DAY], _percent(n_by_source[SOURCE_GROUP_AND_DAY], n_imputed),
        n_by_source[SOURCE_GROUP], _percent(n_by_source[SOURCE_GROUP], n_imputed),
        n_by_source[SOURCE_OVERALL], _percent(n_by_source[SOURCE_OVERALL], n_imputed),
        n_disagree, n_answering, _percent(n_disagree, n_answering),
    )
    logger.info(
        "%s imputed residents with an employed P_TAET code %d: with the overall share (fallback) %d (%s)",
        LOG_PREFIX, n_imputed_employed, n_fallback_employed, _percent(n_fallback_employed, n_imputed_employed),
    )
    if n_imputed_employed and n_fallback_employed > FALLBACK_WARN_SHARE * n_imputed_employed:
        logger.warning(
            "%s %d of %d imputed residents with an employed P_TAET code (%s) used the overall share instead "
            "of their own group share (more than %.0f%%): check the P_TAET codes of the residents and the "
            "group sizes",
            LOG_PREFIX, n_fallback_employed, n_imputed_employed,
            _percent(n_fallback_employed, n_imputed_employed), 100.0 * FALLBACK_WARN_SHARE,
        )
    # First fallback: a cell without enough donors takes its P_TAET share and so loses the own-workplace-day
    # stratification. Many employed residents on it means the donors' own-workplace day is broken (for example a
    # recoded W_ZWECK in the trip table): warn, since the counts alone would stay silent.
    n_first_fallback_employed = int((imputed & employed_code & (source == SOURCE_GROUP)).sum())
    if n_imputed_employed and n_first_fallback_employed > FALLBACK_WARN_SHARE * n_imputed_employed:
        logger.warning(
            "%s %d of %d imputed residents with an employed P_TAET code (%s) used their P_TAET share instead of "
            "their cell share (P_TAET x own-workplace day, more than %.0f%%): check the donors' own-workplace "
            "legs in the MiD trip table",
            LOG_PREFIX, n_first_fallback_employed, n_imputed_employed,
            _percent(n_first_fallback_employed, n_imputed_employed), 100.0 * FALLBACK_WARN_SHARE,
        )
    summary = {
        "cells": [{"P_TAET": int(r.P_TAET), "own_workplace_day": bool(r.own_workplace_day),
                   "respondents": int(r.respondents), "share": float(r.share), "share_source": str(r.share_source)}
                  for r in cells.itertuples(index=False)],
        "shares": [{"P_TAET": int(r.P_TAET), "respondents": int(r.respondents), "share": float(r.share),
                    "share_source": str(r.share_source)} for r in shares.itertuples(index=False)],
        "overall_share": float(overall_share),
        "min_group_respondents": int(min_group_respondents),
        "answering_donors": n_answering,
        "answering_employed_weekday_donors": n_answering_weekday,
        "mode_item_disagreements": n_disagree,
    }
    return out, summary
