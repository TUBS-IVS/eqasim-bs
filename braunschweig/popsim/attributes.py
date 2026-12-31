"""Map MiD 2023 donor attributes to the eqasim schema (popsim_mid enrichment).

The synthetic popsim_mid persons/households carry their MiD donor columns; this
module maps them to the eqasim attribute schema. All code -> meaning mappings are
grounded in the MiD 2023 codebook (Codeplaene B1), documented inline, not invented.

Covered here (the simulation-relevant attributes available from the MiD
household/person tables): employment, driving licence, economic status, household
income (EUR), number of cars, PT subscription (``map_pt_subscription_type``,
``map_has_pt_subscription``), bicycles (``map_number_of_bicycles``, ``map_has_ebike``),
trip and participation classes, and the further ``map_*`` functions below.
"""

from __future__ import annotations

import logging
from typing import Optional

import numpy as np
import pandas as pd

from braunschweig.data.mid.reference_tables import PT_TICKET_CATEGORIES, PT_TICKET_FLATRATE
from braunschweig.population.socioprofessional_class import derive_socioprofessional_class
from braunschweig.popsim import missing

logger = logging.getLogger(__name__)

# NOTE (issue #167): there is NO occupation ("Berufskategorie") variable in the
# standard MiD respondent table. P_BKAT is "Umfang der Erwerbstaetigkeit"
# (employment EXTENT; see EMPLOYMENT_STATUS_BY_P_BKAT below), NOT an occupation
# code. The former SPC_BY_P_BKAT crosswalk mis-read P_BKAT as an occupation and is
# removed; socioprofessional_class is derived from broad activity status via
# braunschweig.population.socioprofessional_class.derive_socioprofessional_class (see
# map_socioprofessional_class), the rule the eqasim/IPF path applies too; it documents that no
# occupation data exists upstream of the HTS in this fork.

# MiD P_TAET (Taetigkeit der Person): MiD official `erwerb` definition (Erwerbstätigkeit
# ja/nein per MiD methodology). Source: MiD 2023 Codeplan B1 (Personen sheet, P_TAET):
#   1  Angestellte/r, Arbeiter/in (auch Zeit-/Berufssoldat/in)       -> employed
#   2  Beamtin/Beamter                                               -> employed
#   3  Selbststaendige/r, Freiberufler/in                            -> employed
#   4  geringfuegig erwerbstaetig (auch 520-Euro-Job)                -> employed
#   5  erwerbstaetig, aber momentan in Elternzeit/Pflegezeit/etc.    -> NOT employed (Elternzeit)
#   6  unbezahlt mithelfende/r Familienangehoerige/r im Betrieb      -> employed
#   7  freiwilliger Wehrdienst / Bundesfreiwilligendienst (FSJ/FOEJ) -> NOT employed (FSJ)
#   8  in Ausbildung (Auszubildende/r)                               -> employed (Azubi)
#   9  Schueler/in        10 Student/in                              -> not employed
#  11  Rentner/in/Pensionaer/in 12 arbeitslos         13 Hausfrau/-mann
#  14  dauerhaft erwerbsunfaehig 15 Kind (zu Hause)    16 Kind (Kindergarten/Tagesbetreuung)
#  17  sonstiges (other/miscellaneous activity)                      -> not employed
#  99  keine Angabe (item non-response)                              -> imputed
# MiD official `erwerb` = Erwerbstätigkeit ja/nein (inkl. Auszubildende). P_TAET 1,2,3,4,6,8.
# (5 Elternzeit and 7 FSJ/Wehrdienst are NOT erwerbstätig per the MiD `erwerb` variable.)
APPRENTICE_TAET = 8
PUPIL_TAET = 9
TAET_NO_ANSWER = 99
EMPLOYED_TAET = frozenset({1, 2, 3, 4, 6, APPRENTICE_TAET})

# MiD P_TAET 10 = Student/in (see the code list above): the status class the donor matches key on for
# student targets (A1 of the student design, ADR-0211). Owned here, next to EMPLOYED_TAET, so the
# hashed donor build and the calibration reference read ONE value.
STUDENT_TAET = 10

# MiD P_BKAT (Umfang der Erwerbstaetigkeit; MiD 2023 Codeplan B1, Personen col
# 121; VERIFIED against the raw MiD2023_Personen.csv cross-tab with `erwerb`:
# codes 1-6 all erwerb=1, code 7 erwerb=0). P9's seven reference columns are the
# P_BKAT value labels 1..7 verbatim, so this is an exact apples-to-apples match
# with NO P_TAET overlay needed -- code 6 IS in Ausbildung:
#   1 Vollzeit erwerbstaetig                      -> vollzeit
#   2 Teilzeit (18-<35 h/week)                    -> teilzeit
#   3 geringfuegig (11-<18 h/week)                -> geringfuegig
#   4 sonstiger Erwerbsumfang                     -> sonstiges
#   5 erwerbstaetig ohne Angabe zum Umfang        -> erwerbstaetig_unspec
#   6 in Ausbildung                               -> in_ausbildung
#   7 nicht erwerbstaetig                         -> nicht_erwerbstaetig
#   9 keine Angabe (item non-response)            -> imputed (missing policy)
EMPLOYMENT_STATUS_BY_P_BKAT = {
    1: "vollzeit", 2: "teilzeit", 3: "geringfuegig", 4: "sonstiges",
    5: "erwerbstaetig_unspec", 6: "in_ausbildung", 7: "nicht_erwerbstaetig",
}
# Derived from EMPLOYMENT_STATUS_BY_P_BKAT (not re-listed literally) so the two
# stay in sync by construction; dict insertion order (Python 3.7+) preserves the
# codebook code order 1..7 above.
EMPLOYMENT_STATUS_CATEGORIES = tuple(EMPLOYMENT_STATUS_BY_P_BKAT.values())

# The employment_status classes that count as EMPLOYED for the work_by_employment KREIS
# control (Plan B, issue #368, spec decision Q5): the SrV twin is V_ERW in {8, 9, 10, 11}.
# Apprentices are IN (MiD EMPLOYED_TAET includes P_TAET 8; ADR-0060 treats MiD
# in_ausbildung and SrV V_ERW 8 as apples-to-apples); sonstiges / erwerbstaetig_unspec /
# nicht_erwerbstaetig are OUT. Single source for the seed (mid.participation), the fit
# report (participation_fit) and the target margin
# (scripts/build_participation_universe_targets.py).
EMPLOYED_EMPLOYMENT_STATUS_CLASSES = ("vollzeit", "teilzeit", "geringfuegig", "in_ausbildung")
# Hand-listed labels must all EXIST in the seed column's value set (controller ruling R9):
# a typo would make derive_work_by_employment_seed's isin() all-False, silently labelling
# every person nonemployed_* behind a plausible-looking log line and no error -- a silent
# wrong result, which the no-silent-failure rule forbids regardless of severity label.
# An explicit raise, NOT an assert: assert statements are stripped under python -O, so the
# invariant -- and with it the guard against that failure mode -- would silently disappear
# on exactly the interpreter a long production run is most likely to use.
if not set(EMPLOYED_EMPLOYMENT_STATUS_CLASSES) <= set(EMPLOYMENT_STATUS_CATEGORIES):
    raise RuntimeError(
        f"EMPLOYED_EMPLOYMENT_STATUS_CLASSES {EMPLOYED_EMPLOYMENT_STATUS_CLASSES} must be a "
        f"subset of EMPLOYMENT_STATUS_CATEGORIES {EMPLOYMENT_STATUS_CATEGORIES}.")

# MiD P_TAET codes that indicate the person is in education (Ausbildung, Schueler,
# Student): 8 = in Ausbildung, 9 = Schueler/in (einschl. Vorschule), 10 = Student/in.
# These map to studies=True; all other codes (employment 1-7, Rentner/arbeitslos/
# Hausfrau 11-16, 17 sonstiges, 99 k.A.) map to studies=False (conservative: unknown
# treated as not in education). Source: MiD 2023 Codeplan B1 (Personen, P_TAET).
STUDIES_TAET = frozenset({APPRENTICE_TAET, PUPIL_TAET, STUDENT_TAET})

# MiD P_FSCHEIN (Fuehrerscheinbesitz ja/nein): 1 = ja, 2 = nein, 9 = keine Angabe.
LICENSE_YES = 1

# MiD oek_status (oekonomischer Status, 1..5) -> eqasim 5-class economic status.
ECONOMIC_STATUS_BY_OEK_STATUS = {
    1: "very_low",
    2: "low",
    3: "medium",
    4: "high",
    5: "very_high",
}

# MiD hheink_gr1 (monatliches HH-Nettoeinkommen, 15 Gruppen) -> EUR midpoint of the
# codebook range; the open-ended top group (>7000) uses a conservative estimate.
INCOME_GROUP_MIDPOINT_EUR = {
    1: 250.0,    # unter 500
    2: 700.0,    # 500 - 900
    3: 1200.0,   # 900 - 1500
    4: 1750.0,   # 1500 - 2000
    5: 2300.0,   # 2000 - 2600
    6: 2800.0,   # 2600 - 3000
    7: 3300.0,   # 3000 - 3600
    8: 3800.0,   # 3600 - 4000
    9: 4300.0,   # 4000 - 4600
    10: 4800.0,  # 4600 - 5000
    11: 5300.0,  # 5000 - 5600
    12: 5800.0,  # 5600 - 6000
    13: 6300.0,  # 6000 - 6600
    14: 6800.0,  # 6600 - 7000
    15: 8000.0,  # mehr als 7000 (open-ended estimate)
}

# MiD hheink_gr1 group -> a categorical household income class label (the codebook
# EUR range), so household_income (categorical) accompanies household_income_eur.
INCOME_CLASS_BY_GROUP = {
    1: "under_500", 2: "500_900", 3: "900_1500", 4: "1500_2000", 5: "2000_2600",
    6: "2600_3000", 7: "3000_3600", 8: "3600_4000", 9: "4000_4600", 10: "4600_5000",
    11: "5000_5600", 12: "5600_6000", 13: "6000_6600", 14: "6600_7000", 15: "over_7000",
}

# MiD H_ANZAUTO / H_ANZRAD missing code (keine Angabe) -> treated as 0.
CARS_MISSING_CODE = 99
BIKES_MISSING_CODE = 99

# MiD P_FKARTE (Fahrkartenart) codes that grant unlimited local PT rides during
# their validity (= eqasim flatrate / has_pt_subscription): 3 Deutschlandticket,
# 4 Wochen-/Monatskarte ohne Abo, 5 Monatskarte im Abo / Jahreskarte,
# 6 Jobticket / Firmenabo / Semesterticket. 1/2 single/multi-ride, 7 other, 8 never.
PT_SUBSCRIPTION_FKARTE = frozenset({3, 4, 5, 6})

# MiD P_FKARTE code -> categorical ticket-type string (matches PT_TICKET_CATEGORIES
# order in braunschweig.data.mid.reference_tables). Codes 1-8 are exhaustive;
# code 8 (fahre nie / never travels) is the never-travels category used for
# structural missings.
FKARTE_TO_CATEGORY: dict[int, str] = {
    1: "single_ticket",
    2: "multi_ride_ticket",
    3: "deutschlandticket",
    4: "weekly_monthly_no_subscription",
    5: "monthly_or_annual_subscription",
    6: "job_or_semester_ticket",
    7: "other_ticket",
    8: "never_pt",
}

# --- Issue #321: the three-group PT ticket control -------------------------------------
# The per-Kreis PT control steers THREE groups rather than the nine P24.1 categories.
# Rationale: org.eqasim.braunschweig.mode_choice.BraunschweigPtCostModel.calculateCost_MU
# returns 0.0 for every flatrate holder, so the four flatrate TYPES are simulation-
# equivalent and the split among the non-flatrate types has no simulation effect at all.
# Nine categories x 8 Kreise would be 72 control columns, most of them steering
# simulation-neutral structure; these three groups are 24 and keep the Deutschlandticket
# separately steerable -- it is the only flatrate category with a second committed survey
# (srv2023_dticket_by_kreis.csv) and the natural policy lever.
#
# The Deutschlandticket is named explicitly and the REST of PT_TICKET_FLATRATE is derived,
# so PT_TICKET_FLATRATE stays the single owner of "which ticket grants unlimited rides":
# deutschlandticket + other_flatrate is PT_TICKET_FLATRATE by construction, hence the
# control's flatrate mass equals has_pt_subscription and cannot drift from it (ADR-0087).
PT_TICKET_DEUTSCHLANDTICKET: str = "deutschlandticket"
PT_TICKET_OTHER_FLATRATE: frozenset[str] = frozenset(
    PT_TICKET_FLATRATE - {PT_TICKET_DEUTSCHLANDTICKET})
PT_TICKET_GROUPS: tuple[str, ...] = (
    PT_TICKET_DEUTSCHLANDTICKET, "other_flatrate", "not_flatrate")

# Four-group variant (issue #329): never_pt split out of not_flatrate so the
# balancer cannot trade never-PT persons into the city. occasional_ticket =
# single_ticket / multi_ride_ticket / other_ticket (has SOME ticket, no flatrate).
PT_TICKET_GROUPS4: tuple[str, ...] = (
    PT_TICKET_DEUTSCHLANDTICKET, "other_flatrate", "never_pt", "occasional_ticket")

# The never-travels category is used for the structural under-14 floor
# (code 402, children under the MiD PT-subscription basis age, not interviewed)
# and as the default for persons whose code cannot be resolved. Adult
# interview-mode / proxy coverage codes (202/206) are imputed, not forced here.
PT_TICKET_NEVER = "never_pt"

# P_FKARTE codes imputed from the valid pool in addition to the generic nonresponse codes
# (202 PAPI interview mode, 206 adult proxy); single owner for map_pt_subscription_type and
# scripts/count_mid_person_nonresponse.py.
PT_SUBSCRIPTION_IMPUTE_CODES = (202, 206)


def imputation_group_cols(
    frame: pd.DataFrame, base_col: str, *, rs7_conditioning: bool = True,
    rs7_col: str = "RegioStaR7",
) -> tuple:
    """Conditioning-group columns for item-nonresponse imputation (issue #131).

    Returns ``(base_col,)`` as before, extended by ``RegioStaR7`` when the frame
    carries it and ``rs7_conditioning`` is on (default, project rule): licence /
    PT subscription / cars / income of a rural household are then imputed from a
    pool of the SAME urban-rural region type instead of a national pool including
    big-city respondents. On donor household frames RS7 is the survey home
    region; on expanded synthetic persons it is the PLACED home cell's RS7
    (``stage.join_cell_attributes``). RS7 is only appended IN ADDITION to the
    base column -- frames without the base column keep the old empty grouping
    (minimal deviation from the previous per-mapper guards). Thin (base, RS7)
    cells fall back to the global pool inside ``missing.resolve``, which counts
    and logs that rate (``MissingReport.n_group_fallback``).
    """
    if base_col not in frame.columns:
        return ()
    cols = [base_col]
    if rs7_conditioning and rs7_col in frame.columns:
        cols.append(rs7_col)
    return tuple(cols)


def map_employed(
    persons: pd.DataFrame, *, taet_col: str = "P_TAET", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add a boolean ``employed`` from MiD ``P_TAET`` via the uniform missing policy.

    MiD `erwerb` definition (Erwerbstätigkeit ja/nein): codes {1, 2, 3, 4, 6, 8}
    (Angestellte/Arbeiter, Beamte, Selbststaendige, geringfuegig, mithelfende
    Angehoerige, Auszubildende) -> True. Codes 5 (Elternzeit) and 7 (FSJ/Wehrdienst)
    are NOT erwerbstätig per the MiD ``erwerb`` variable and map to False. Codes
    9..17 (Schueler, Student, Rentner, arbeitslos, Hausfrau/-mann, erwerbsunfaehig,
    Kind, sonstiges) -> False. The full substantive code range 1..17 is enumerated
    (the real MiD Personen table carries P_TAET=17 "sonstiges" for ~4,043 persons;
    MiD 2023 Codeplan B1, Personen, P_TAET).
    No structural design-missing codes apply (employment is asked of all respondents
    above interviewing age). 99 (keine Angabe, item non-response) -> imputed from the
    valid pool within the same age group (alter_gr1) when present, else global pool;
    ``default=False`` (conservative: unknown employment treated as not employed).

    ``rng`` defaults to ``np.random.RandomState(0)`` for backward compatibility;
    callers should pass the pipeline's seeded rng to ensure reproducibility.
    """
    rng = rng if rng is not None else np.random.RandomState(0)
    # Enumerate the full substantive P_TAET range 1..17 (range(1, 18)) so that code 17
    # "sonstiges" is mapped explicitly to False instead of raising as unenumerated.
    value_map = {code: (code in EMPLOYED_TAET) for code in range(1, 18)}
    spec = missing.AttributeSpec(
        name="employed",
        source_col=taet_col,
        value_map=value_map,
        structural={},
        group_cols=imputation_group_cols(persons, "alter_gr1", rs7_conditioning=rs7_conditioning),
        default=False,
    )
    out = persons.copy()
    out["employed"], _ = missing.resolve(out, spec, rng=rng)
    out["employed"] = out["employed"].astype(bool)
    return out


def map_employment_status(
    persons: pd.DataFrame, *, bkat_col: str = "P_BKAT", taet_col: str = "P_TAET",
    rng=None, rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add a categorical ``employment_status`` (P9 taxonomy) from MiD ``P_BKAT``.

    P_BKAT (Umfang der Erwerbstaetigkeit) maps 1:1 onto the P9 columns via
    ``EMPLOYMENT_STATUS_BY_P_BKAT`` -- code 6 IS ``in_ausbildung`` directly, no
    overlay from another column is needed (verified against the MiD 2023
    Codeplan B1 and the raw MiD2023_Personen.csv cross-tab with `erwerb`).
    Missing / code-9 P_BKAT (keine Angabe) is imputed from the valid pool within
    the same age group via the uniform missing policy (rate logged; no silent
    fallback). Additive: the boolean ``employed`` is untouched. This is now the
    seed column for the per-Kreis ``employment_status`` popsim control (issue
    #172), still also written for analysis/validation.
    """
    rng = rng if rng is not None else np.random.RandomState(0)
    value_map = dict(EMPLOYMENT_STATUS_BY_P_BKAT)
    spec = missing.AttributeSpec(
        name="employment_status",
        source_col=bkat_col,
        value_map=value_map,
        structural={},
        group_cols=imputation_group_cols(persons, "alter_gr1", rs7_conditioning=rs7_conditioning),
        default="nicht_erwerbstaetig",
    )
    out = persons.copy()
    # taet_col is kept only for API symmetry with map_employed; P_BKAT code 6 IS
    # in_ausbildung directly, so this function does not read P_TAET at all.
    out["employment_status"], _ = missing.resolve(out, spec, rng=rng)
    out["employment_status"] = out["employment_status"].astype(str)

    # Observability (no silent fallback): the boolean `employed` (from P_TAET)
    # and `employment_status` (from P_BKAT) are DISTINCT MiD variables; log how
    # often they agree so a low rate surfaces as a data-quality signal.
    if "employed" in out.columns:
        employed_side = out["employment_status"].isin(
            [c for c in EMPLOYMENT_STATUS_CATEGORIES if c != "nicht_erwerbstaetig"])
        agree = float((employed_side == out["employed"].astype(bool)).mean())
        _log = logger.warning if agree < 0.9 else logger.info
        _log("[attributes] employment_status vs employed agreement: %.1f%% "
             "(distinct MiD vars P_BKAT vs P_TAET)", 100.0 * agree)

    return out


def map_studies(
    persons: pd.DataFrame, *, taet_col: str = "P_TAET"
) -> pd.DataFrame:
    """Add a boolean ``studies`` column derived from MiD ``P_TAET``.

    MiD codebook mapping (P_TAET = Taetigkeit der Person):
      8  in Ausbildung               -> True
      9  Schueler/in (einschl. Vorschule) -> True
      10 Student/in                  -> True
      All other codes (1-7 employment, 11-16 Rentner/arbeitslos/Hausfrau/Kind,
      17 sonstiges, 99 k.A.) -> False.

    ``map_studies`` uses ``Series.isin(STUDIES_TAET)`` directly (not the
    ``missing.resolve`` policy), so unenumerated codes such as 17 "sonstiges"
    cannot raise here -- they simply evaluate to ``False``.

    99 (keine Angabe, item non-response) is conservatively treated as False
    (not in education). P_TAET has near-complete coverage in the MiD
    (structural design-missing codes apply only to children not interviewed,
    who are not in the MiD respondent table).

    The ``studies`` flag is used by ``map_socioprofessional_class`` as a
    secondary signal in the broad-activity fallback path
    (``derive_socioprofessional_class``). It must be derived before
    ``map_socioprofessional_class`` is called.

    Parameters
    ----------
    persons:
        DataFrame with a ``P_TAET`` column (MiD Taetigkeit der Person).
    taet_col:
        Name of the MiD P_TAET column (default ``P_TAET``).

    Returns
    -------
    pandas.DataFrame
        A copy of ``persons`` with a boolean ``studies`` column added.
    """
    out = persons.copy()
    taet = out[taet_col]
    out["studies"] = taet.isin(STUDIES_TAET).astype(bool)
    return out


# MiD's own structural basis for the licence question: P_FSCHEIN code 403 is labelled
# "Person unter 16 Jahren" (codebook MiD2023_Codeplaene_B1_Standard_v1.1.xlsx, sheet
# Personen). Persons below this age can carry the PAPI coverage code 202 instead of 403
# (PAPI households answer for their children on the paper form), and 202 is imputed for
# adults -- so without an AGE-based floor those children fell through to the imputation
# pool, which below 16 contains no valid codes at all and degraded to the global adult
# pool: 61.6% of 202-children received has_license=True (smoke 2026-08-19; 2.8-3.8% of
# every population since the #131 fix). A person under 16 cannot hold a Pkw licence
# regardless of WHY the item was not collected.
LICENSE_UNDER_AGE_YEARS: int = 16


# Right-closed bins shared with member completion and the legacy diary match (issue #386).
# The fine child bands distinguish primary school (6-9) from lower secondary (10-13).
FINE_CHILD_AGE_BAND_EDGES = (-1, 5, 9, 13, 17, 200)
_DIARY_AGE_BAND_EDGES = (*FINE_CHILD_AGE_BAND_EDGES[:-1], 19, FINE_CHILD_AGE_BAND_EDGES[-1])
_DIARY_AGE_BAND_LABELS = ("0-5", "6-9", "10-13", "14-17", "18-19", "20+")
_DIARY_ROLE_BY_STATUS = {
    APPRENTICE_TAET: "apprentice",
    PUPIL_TAET: "pupil",
    STUDENT_TAET: "student",
}


def _diary_match_age(age: pd.Series, *, allow_invalid: bool = False) -> pd.Series:
    years = pd.to_numeric(age, errors="coerce")
    valid = years.between(0, FINE_CHILD_AGE_BAND_EDGES[-1]) & years.mod(1).eq(0)
    if allow_invalid:
        return years.where(valid)
    n_invalid = int((~valid.fillna(False)).sum())
    if n_invalid:
        raise ValueError(f"Diary matching needs HP_ALTER in whole years: {n_invalid} invalid age(s)")
    return years


def diary_match_classes(
    main_status: pd.Series, age: pd.Series, *, allow_invalid_age: bool = False,
) -> pd.DataFrame:
    """Return MiD role, age band and employment, with an absent band for tolerated invalid ages."""
    status = pd.to_numeric(main_status, errors="coerce")
    # Keep the student layer's status_unknown semantics without pulling its input
    # readers into the PopulationSim stages' source hashes.
    unknown = status.isna() | status.eq(TAET_NO_ANSWER)
    role = status.map(_DIARY_ROLE_BY_STATUS).fillna("other").mask(unknown, "unknown")
    band = pd.cut(
        _diary_match_age(age, allow_invalid=allow_invalid_age), bins=_DIARY_AGE_BAND_EDGES, labels=_DIARY_AGE_BAND_LABELS,
    ).astype(object)
    return pd.DataFrame({
        "education_role": role,
        "education_age_band": band,
        "employed": status.isin(EMPLOYED_TAET),
    })


def requires_driver_free_diary(licence: pd.Series, age: pd.Series) -> pd.Series:
    """Identify recipients restricted by a raw negative licence answer or the age floor."""
    licence_code = pd.to_numeric(licence, errors="coerce")
    return (licence_code.isin({2, 403}) | _diary_match_age(age).lt(LICENSE_UNDER_AGE_YEARS)).astype(bool)


def map_has_license(
    persons: pd.DataFrame, *, license_col: str = "P_FSCHEIN", rng=None,
    rs7_conditioning: bool = True, age_col: str = "HP_ALTER",
) -> pd.DataFrame:
    """Add a boolean ``has_license`` from MiD ``P_FSCHEIN`` via the uniform missing policy.

    MiD codebook mapping: 1 = ja -> True, 2 = nein -> False. Only 403 (under legal
    driving age) is a legitimate deterministic structural False. The codes 202
    (Interviewart / interview mode) and 404 (coverage / non-applicable on adults)
    are NOT "no licence" -- they are coverage / interview-mode design-missings that
    must be IMPUTED from comparable adult respondents, not forced to False. Forcing
    them to False (the previous behaviour) put ~42.9 % of donor persons on the
    deterministic-False path and depressed the licence share to ~52 % vs the ~73 %
    P17.1 reference. They are therefore declared in ``impute_codes`` (treated as
    item non-response). 9 (keine Angabe, item non-response) and 202/404 are all
    imputed from the valid pool within the same age band (alter_gr1) when present,
    else from the global valid pool. The imputation is seeded via ``rng``.

    The under-16 floor is AGE-based, not code-based: 403 marks most under-16 persons, but
    PAPI children carry 202 instead, and 202 must stay imputable for adults. The floor is
    therefore applied AFTER the resolve (rows below :data:`LICENSE_UNDER_AGE_YEARS` are
    forced to False and counted), which also leaves the rng stream of every other row
    untouched. Requires ``age_col`` -- resolving without it would silently reintroduce the
    defect, so its absence raises.

    ``rng`` defaults to ``np.random.RandomState(0)`` for backward compatibility;
    callers should pass the pipeline's seeded rng to ensure reproducibility.
    """
    if age_col not in persons.columns:
        raise KeyError(
            f"[braunschweig.popsim.attributes] map_has_license: required column "
            f"{age_col!r} is absent. The under-16 structural floor (MiD 403 basis "
            f"'Person unter 16 Jahren') is age-based because PAPI children carry the "
            f"coverage code 202 instead of 403; without the age the floor cannot be "
            f"applied and 202-children would be imputed from the adult pool again.")
    rng = rng if rng is not None else np.random.RandomState(0)
    spec = missing.AttributeSpec(
        name="has_license",
        source_col=license_col,
        value_map={1: True, 2: False},
        structural={403: False},          # under legal age: deterministic False
        impute_codes=(202, 404),          # interview-mode / coverage on adults: impute
        group_cols=imputation_group_cols(persons, "alter_gr1", rs7_conditioning=rs7_conditioning),
        default=False,
    )
    out = persons.copy()
    out["has_license"], _ = missing.resolve(out, spec, rng=rng)
    # Under-16 floor (see LICENSE_UNDER_AGE_YEARS above). Applied post-resolve so adult
    # imputation draws are unchanged; the forced count is logged per the
    # fallback-transparency rule.
    underage = pd.to_numeric(out[age_col], errors="coerce") < LICENSE_UNDER_AGE_YEARS
    forced = int((underage & out["has_license"].astype(bool)).sum())
    if forced:
        logger.info(
            "[braunschweig.popsim.attributes] map_has_license: under-16 floor forced "
            "%d/%d under-16 persons from an imputed True to False (PAPI coverage code "
            "202 below the MiD 403 basis 'Person unter 16 Jahren')",
            forced, int(underage.sum()))
    out.loc[underage, "has_license"] = False
    out["has_license"] = out["has_license"].astype(bool)
    return out


def map_economic_status(
    households: pd.DataFrame, *, status_col: str = "oek_status", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add ``economic_status`` (very_low..very_high) from MiD ``oek_status`` via the uniform missing policy.

    MiD codebook: 1 very_low, 2 low, 3 medium, 4 high, 5 very_high. No structural
    design-missing codes apply to household economic status (it is derived by the MiD
    from household income, so it is always either valid or item-nonresponse). 9 (keine
    Angabe) -> imputed from the valid pool within the same household-size group
    (hhgr_gr) when present, else global pool; ``default=None`` (households that cannot
    be classified receive no status; downstream must handle None).

    ``rng`` defaults to ``np.random.RandomState(0)`` for backward compatibility;
    callers should pass the pipeline's seeded rng to ensure reproducibility.
    """
    rng = rng if rng is not None else np.random.RandomState(0)
    spec = missing.AttributeSpec(
        name="economic_status",
        source_col=status_col,
        value_map=ECONOMIC_STATUS_BY_OEK_STATUS,
        structural={},
        group_cols=imputation_group_cols(households, "hhgr_gr", rs7_conditioning=rs7_conditioning),
        default=None,
    )
    out = households.copy()
    out["economic_status"], _ = missing.resolve(out, spec, rng=rng)
    return out


def map_household_income(
    households: pd.DataFrame, *, group_col: str = "hheink_gr1", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add the categorical ``household_income`` class from the MiD income group via the uniform missing policy.

    MiD codebook: hheink_gr1 groups 1..15 map to income class labels (under_500 ..
    over_7000). 99 (keine Angabe) -> imputed from the valid pool within the same
    household-size group (hhgr_gr) when present, else global pool; ``default=None``
    (households that cannot be classified receive no income class).

    ``rng`` defaults to ``np.random.RandomState(0)`` for backward compatibility;
    callers should pass the pipeline's seeded rng to ensure reproducibility.
    """
    rng = rng if rng is not None else np.random.RandomState(0)
    spec = missing.AttributeSpec(
        name="household_income",
        source_col=group_col,
        value_map=INCOME_CLASS_BY_GROUP,
        structural={},
        group_cols=imputation_group_cols(households, "hhgr_gr", rs7_conditioning=rs7_conditioning),
        default=None,
    )
    out = households.copy()
    out["household_income"], _ = missing.resolve(out, spec, rng=rng)
    return out


def map_household_income_eur(
    households: pd.DataFrame, *, group_col: str = "hheink_gr1", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add ``household_income_eur`` from the MiD ``hheink_gr1`` group midpoints via the uniform missing policy.

    MiD codebook: hheink_gr1 groups 1..15 map to EUR midpoints of the codebook range;
    group 15 (>7000 EUR) uses a conservative estimate of 8000.0 EUR. 99 (keine Angabe)
    -> imputed from the valid pool within the same household-size group (hhgr_gr) when
    present, else global pool; ``default=None`` (households that cannot be classified
    receive no EUR value).

    ``rng`` defaults to ``np.random.RandomState(0)`` for backward compatibility;
    callers should pass the pipeline's seeded rng to ensure reproducibility.
    """
    rng = rng if rng is not None else np.random.RandomState(0)
    spec = missing.AttributeSpec(
        name="household_income_eur",
        source_col=group_col,
        value_map=INCOME_GROUP_MIDPOINT_EUR,
        structural={},
        group_cols=imputation_group_cols(households, "hhgr_gr", rs7_conditioning=rs7_conditioning),
        default=None,
    )
    out = households.copy()
    out["household_income_eur"], _ = missing.resolve(out, spec, rng=rng)
    # Cast to float only where non-None; None remains as NaN in the object series
    out["household_income_eur"] = pd.to_numeric(out["household_income_eur"], errors="coerce")
    return out


def map_number_of_cars(
    households: pd.DataFrame, *, cars_col: str = "H_ANZAUTO", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add ``number_of_cars`` from MiD ``H_ANZAUTO`` via the uniform missing policy.

    MiD codebook: 0..10 valid counts; 99 (keine Angabe, item non-response) ->
    imputed from the valid pool within the same household-size group (hhgr_gr) when
    present, else from the global valid pool. Previously, 99 was silently mapped to
    0 (``CARS_MISSING_CODE``); now it is imputed to avoid a systematic bias toward
    zero-car households. ``CARS_MISSING_CODE`` is retained as a module constant for
    any downstream code that may still reference it.

    ``rng`` defaults to ``np.random.RandomState(0)`` for backward compatibility;
    callers should pass the pipeline's seeded rng to ensure reproducibility.
    """
    rng = rng if rng is not None else np.random.RandomState(0)
    spec = missing.AttributeSpec(
        name="number_of_cars",
        source_col=cars_col,
        value_map={i: i for i in range(0, 11)},
        structural={},
        group_cols=imputation_group_cols(households, "hhgr_gr", rs7_conditioning=rs7_conditioning),
        default=0,
    )
    out = households.copy()
    out["number_of_cars"], _ = missing.resolve(out, spec, rng=rng)
    out["number_of_cars"] = out["number_of_cars"].astype(int)
    return out


def derive_car_availability(n_cars: int, n_adults: int) -> str:
    """Derive eqasim car availability {none, some, all} from cars vs. adults.

    No car -> ``none``; at least as many cars as adults -> ``all`` (every adult can
    drive); otherwise ``some``. With no adults a car still covers the household
    (``all``).
    """
    if n_cars <= 0:
        return "none"
    if n_adults <= 0 or n_cars >= n_adults:
        return "all"
    return "some"


def map_has_pt_subscription(
    persons: pd.DataFrame, *, type_col: str = "pt_subscription_type",
) -> pd.DataFrame:
    """Add the boolean ``has_pt_subscription`` by DERIVING it from the resolved ``pt_subscription_type``.

    Both attributes describe the same MiD answer (``P_FKARTE``), so they must be resolved
    ONCE. Until issue #319 each had its own ``missing.resolve`` call, which drew the
    imputed codes 99 / 202 / 206 independently: on the 100% population 9,723 persons
    (0.86%) ended up with a flatrate category but ``has_pt_subscription = False`` or vice
    versa, in both directions (measurement:
    ``docs/runs/i307-license-pt-measure-2026-08-18.yml``). That is not cosmetic --
    ``org.eqasim.braunschweig.mode_choice.BraunschweigPtCostModel.calculateCost_MU`` reads
    the BOOLEAN (holders pay zero fare on every PT trip) while the MiD P24.1 validation
    reads the CATEGORY, so a disagreement means the simulated and the validated
    population are not the same people.

    The draw therefore lives exclusively in :func:`map_pt_subscription_type`; this
    function is a pure, deterministic derivation over
    :data:`braunschweig.data.mid.reference_tables.PT_TICKET_FLATRATE`, which stays the
    single owner of "which ticket grants unlimited rides".

    Parameters
    ----------
    persons:
        Person frame that ALREADY carries ``type_col`` (see :func:`map_pt_subscription_type`).
    type_col:
        Name of the resolved categorical ticket-type column.

    Returns
    -------
    pandas.DataFrame
        Copy of ``persons`` with a boolean ``has_pt_subscription`` column.

    Raises
    ------
    KeyError
        If ``type_col`` is absent. Re-resolving ``P_FKARTE`` here would reintroduce the
        independent second draw, so this fails loudly instead of falling back to its own
        draw (CLAUDE.md: no silent fallbacks).
    """
    if type_col not in persons.columns:
        raise KeyError(
            f"[braunschweig.popsim.attributes] map_has_pt_subscription: required column "
            f"{type_col!r} is absent. Call map_pt_subscription_type first; the boolean is "
            f"derived from the resolved category so that the two cannot disagree (issue "
            f"#319). Resolving P_FKARTE a second time here would reintroduce exactly the "
            f"independent draw that caused the inconsistency."
        )
    out = persons.copy()
    out["has_pt_subscription"] = out[type_col].isin(PT_TICKET_FLATRATE).astype(bool)
    n = len(out)
    if n:
        n_flatrate = int(out["has_pt_subscription"].sum())
        logger.info(
            "[braunschweig.popsim.attributes] map_has_pt_subscription: derived from %r; "
            "flatrate %d/%d (%.2f%%)",
            type_col, n_flatrate, n, 100.0 * n_flatrate / n,
        )
    return out


def map_pt_subscription_type(
    persons: pd.DataFrame, *, fkarte_col: str = "P_FKARTE", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add a categorical ``pt_subscription_type`` from MiD ``P_FKARTE`` via the uniform missing policy.

    MiD codebook mapping (``FKARTE_TO_CATEGORY``):
    1 -> ``single_ticket``, 2 -> ``multi_ride_ticket``, 3 -> ``deutschlandticket``,
    4 -> ``weekly_monthly_no_subscription``, 5 -> ``monthly_or_annual_subscription``,
    6 -> ``job_or_semester_ticket``, 7 -> ``other_ticket``, 8 -> ``never_pt``.

    Structural design-missing codes: only 402 (Kind unter 14, nicht befragt) is the
    legitimate deterministic ``"never_pt"`` -- the under-14 / PT-subscription basis-age
    floor (mirrors the legacy ``braunschweig.minimum_age.pt_subscription`` rule).
    Children below the MiD PT-subscription basis age genuinely have no PT ticket of
    their own. The codes 202 (PAPI interview mode, form-dependent) and 206 (Erwachsener
    ab 14, Proxy/Stellvertreter) are first-digit-2 interview-mode / coverage
    design-missings on persons of subscription age; they are NOT "never travels" and
    must be IMPUTED from comparable adult respondents, not forced to ``"never_pt"``.
    They are therefore declared in ``impute_codes`` (treated as item non-response).

    99 (keine Angabe, item non-response) and 202/206 are all IMPUTED from the valid
    pool within the same age group (``alter_gr1``) when present, else the global valid
    pool across all ages. The categorical default ``PT_TICKET_NEVER`` = ``"never_pt"``
    is NOT the handler for 99/202/206 -- those always draw a donor value as long as
    any valid respondent exists anywhere in the frame. The default only fires if the
    global valid pool itself is empty (no respondent in the whole frame carries a
    resolvable ``P_FKARTE`` code), which should never happen on real MiD data; a
    non-zero default count there indicates a broken join or column, not real
    missingness (see the WARNING logged below).

    The output category is constrained to ``PT_TICKET_CATEGORIES`` from
    ``braunschweig.data.mid.reference_tables`` (import validated at module load).

    ``rng`` defaults to ``np.random.RandomState(0)`` for backward compatibility;
    callers should pass the pipeline's seeded rng to ensure reproducibility.
    """
    # Backward-compatibility default only. On the popsim SEED path it is now unreachable:
    # mid.seed_loading._classify_rng_style_kreis_entries lists both PT entries, so an active
    # PT control with kreis_seed_rng=None raises before this call instead of silently
    # imputing 99/202/206 with a hardcoded seed 0.
    # NOT closed for PT imputation generally: the post-expansion assembly path
    # (braunschweig.popsim.assembly.build_persons, which calls this function) applies the
    # SAME `rng if rng is not None else RandomState(0)` default before passing rng down, and
    # nothing guards that one -- an assembly caller omitting rng still imputes with seed 0.
    rng = rng if rng is not None else np.random.RandomState(0)
    spec = missing.AttributeSpec(
        name="pt_subscription_type",
        source_col=fkarte_col,
        value_map=FKARTE_TO_CATEGORY,
        structural={402: PT_TICKET_NEVER},   # Kind unter 14: deterministic under-14 floor
        impute_codes=PT_SUBSCRIPTION_IMPUTE_CODES,             # interview-mode / adult proxy coverage: impute
        group_cols=imputation_group_cols(persons, "alter_gr1", rs7_conditioning=rs7_conditioning),
        default=PT_TICKET_NEVER,
    )
    out = persons.copy()
    out["pt_subscription_type"], report = missing.resolve(out, spec, rng=rng)
    # never_pt is now BOTH a directly controlled category (#329's pt_ticket_group4) and the
    # fallback bucket for an empty imputation pool, so the split between "really imputed"
    # and "fell to the default" must be observable (CLAUDE.md fallback-transparency rule).
    # missing.resolve draws every nonresponse row from a donor pool (the group-specific pool
    # when the conditioning key has one, else the GLOBAL valid pool) and only falls through
    # to spec.default when that final pool is empty. Per its implementation, the
    # group-specific pool -- when found -- is never empty (grouped_pools only stores
    # non-empty groups), so the default can only fire when the global valid pool itself is
    # empty, i.e. report.n_valid == 0. MissingReport has no dedicated "n_default" field
    # (default-on-empty-pool is a corner case, not a per-attribute-configurable count), so
    # it is derived here from that invariant rather than guessed.
    n_default = report.n_nonresponse if report.n_valid == 0 else 0
    n_imputed = report.n_nonresponse - n_default
    n = max(len(out), 1)
    logger.info(
        "[braunschweig.popsim.attributes] map_pt_subscription_type: valid %d (%.2f%%), "
        "structural under-14 %d (%.2f%%), imputed nonresponse %d (%.2f%%), "
        "default(empty-pool) %d (%.4f%%)",
        report.n_valid, 100.0 * report.n_valid / n,
        report.n_structural, 100.0 * report.n_structural / n,
        n_imputed, 100.0 * n_imputed / n,
        n_default, 100.0 * n_default / n,
    )
    if n_default:
        logger.warning(
            "[braunschweig.popsim.attributes] map_pt_subscription_type: %d persons fell "
            "to the never_pt DEFAULT because the global P_FKARTE valid-value pool was "
            "empty; on real MiD data an empty pool indicates a broken join or column, "
            "not real missingness -- investigate before trusting the never_pt share.",
            n_default,
        )
    # Ensure the column contains only valid PT_TICKET_CATEGORIES values.
    invalid = ~out["pt_subscription_type"].isin(PT_TICKET_CATEGORIES)
    if invalid.any():
        n_invalid = int(invalid.sum())
        raise ValueError(
            f"[braunschweig.popsim.attributes] map_pt_subscription_type: "
            f"{n_invalid} persons have a pt_subscription_type not in PT_TICKET_CATEGORIES: "
            f"{sorted(out.loc[invalid, 'pt_subscription_type'].unique())}. "
            f"Check that FKARTE_TO_CATEGORY is consistent with PT_TICKET_CATEGORIES."
        )
    out["pt_subscription_type"] = out["pt_subscription_type"].astype("string")
    return out


def pt_ticket_group4_of(category: pd.Series) -> np.ndarray:
    """The :data:`PT_TICKET_GROUPS4` label of each resolved ticket category (pure, no logging).

    The one place the four-group collapse is written: :func:`map_pt_ticket_group` uses it for
    the ``pt_ticket_group4`` column, and a caller that needs the group labels of a set of
    categories (e.g. the flat-rate groups of ``PT_TICKET_FLATRATE``) calls it on that set
    instead of re-deriving them. ``category`` holds ``PT_TICKET_CATEGORIES`` strings.
    """
    return np.where(
        category == PT_TICKET_DEUTSCHLANDTICKET, PT_TICKET_DEUTSCHLANDTICKET,
        np.where(category.isin(PT_TICKET_OTHER_FLATRATE), "other_flatrate",
                 np.where(category == PT_TICKET_NEVER, PT_TICKET_NEVER,
                          "occasional_ticket")))


def map_pt_ticket_group(
    persons: pd.DataFrame, *, type_col: str = "pt_subscription_type",
) -> pd.DataFrame:
    """Add the ``pt_ticket_group`` (three-group) and ``pt_ticket_group4`` seed/control columns.

    Collapses the resolved :data:`braunschweig.data.mid.reference_tables.PT_TICKET_CATEGORIES`
    onto :data:`PT_TICKET_GROUPS` (issue #321): ``deutschlandticket`` stays its own group, the
    remaining flatrate categories become ``other_flatrate``, everything else ``not_flatrate``.

    The four-group variant :data:`PT_TICKET_GROUPS4` (issue #329) is emitted alongside it in
    the SAME pass: it splits ``not_flatrate`` into ``never_pt`` (the MiD "fahre nie" category
    plus the structural under-14 floor) and ``occasional_ticket`` (has some ticket, no
    flatrate). It exists because the balancer, free inside ``not_flatrate``, concentrated
    never-PT persons where PT supply is best (+16.17pp Braunschweig-Stadt in the 2026-08-20
    100% run). Emitting both columns unconditionally keeps them collapse-consistent by
    construction (``never_pt`` + ``occasional_ticket`` == ``not_flatrate``), so whichever
    control the config activates steers the same underlying quantity.

    Deriving BOTH groups from the already-resolved category (and NOT a second time from the raw
    ``P_FKARTE``) is what keeps them consistent with ``has_pt_subscription``: a second
    resolution of the imputed codes 99 / 202 / 206 is exactly the defect ADR-0087 removed.

    Raises
    ------
    KeyError
        If ``type_col`` is absent -- see :func:`map_pt_subscription_type` for the resolver.
    """
    if type_col not in persons.columns:
        raise KeyError(
            f"[braunschweig.popsim.attributes] map_pt_ticket_group: required column "
            f"{type_col!r} is absent. Call map_pt_subscription_type first; the group is "
            f"derived from the resolved category so that it cannot disagree with "
            f"has_pt_subscription (issue #319 / ADR-0087)."
        )
    out = persons.copy()
    category = out[type_col].astype(str)
    out["pt_ticket_group"] = np.where(
        category == PT_TICKET_DEUTSCHLANDTICKET, PT_TICKET_DEUTSCHLANDTICKET,
        np.where(category.isin(PT_TICKET_OTHER_FLATRATE), "other_flatrate",
                 "not_flatrate"))
    # Four-group variant (issue #329): the not_flatrate mass split into never_pt and
    # occasional_ticket. Derived from the SAME resolved category, so it collapses onto
    # pt_ticket_group exactly (ADR-0087's rule: never re-resolve the raw P_FKARTE).
    out["pt_ticket_group4"] = pt_ticket_group4_of(category)
    n = len(out)
    if n:
        counts = out["pt_ticket_group"].value_counts()
        counts4 = out["pt_ticket_group4"].value_counts()
        logger.info(
            "[braunschweig.popsim.attributes] map_pt_ticket_group: deutschlandticket "
            "%d (%.2f%%), other_flatrate %d (%.2f%%), not_flatrate %d (%.2f%%) "
            "[four-group split of not_flatrate, percentages of all persons: never_pt "
            "%d (%.2f%%), occasional_ticket %d (%.2f%%)]",
            int(counts.get(PT_TICKET_DEUTSCHLANDTICKET, 0)),
            100.0 * counts.get(PT_TICKET_DEUTSCHLANDTICKET, 0) / n,
            int(counts.get("other_flatrate", 0)),
            100.0 * counts.get("other_flatrate", 0) / n,
            int(counts.get("not_flatrate", 0)),
            100.0 * counts.get("not_flatrate", 0) / n,
            int(counts4.get(PT_TICKET_NEVER, 0)),
            100.0 * counts4.get(PT_TICKET_NEVER, 0) / n,
            int(counts4.get("occasional_ticket", 0)),
            100.0 * counts4.get("occasional_ticket", 0) / n,
        )
    return out


def map_number_of_bicycles(
    households: pd.DataFrame, *, bikes_col: str = "anzpedrad", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add ``number_of_bicycles`` from the MiD combined bicycle column via the uniform missing policy.

    CONSTRUCT (server-verified 2026-07-08 on the MiD B1 household microdata, 218,039
    valid rows): the committed target construct is bicycles INCLUDING pedelecs/e-bikes
    -- MiD codebook table H12.3 "Anzahl Fahrraeder/Pedelecs/E-Bikes im Haushalt", and the
    matching SrV side (``E_ANZ_RAD_ALLE_6``, "alle Raeder", table
    ``srv2023_bikes_incl_ebikes_by_kreis.csv``). The MiD household file provides this
    combined count directly as ``anzpedrad`` (default ``bikes_col``), verified to equal
    ``min(H_ANZRAD + H_ANZPED, 10)`` on ALL 218,039 valid rows (0 mismatches; the 99
    missing code propagates unchanged). DELIBERATE CONSTRUCT CHANGE: the previous default
    (``H_ANZRAD``, conventional bicycles EXCLUDING pedelecs) systematically understated
    household bicycle ownership against the incl-pedelec target (~31 % of households own
    >= 1 pedelec); this default now matches the popsim control, the written
    ``number_of_bicycles`` attribute, and the H12.3 reference to ONE construct.

    MiD codebook: 0..10 valid bicycle counts (``anzpedrad`` is top-coded at 10, same as
    the source columns; irrelevant for the 4+ control clip). 99 (keine Angabe, item
    non-response) -> imputed from the valid pool within the same household-size group
    (hhgr_gr) when present, else from the global valid pool. Previously, 99 was silently
    mapped to 0 (``BIKES_MISSING_CODE``); now it is imputed to avoid a systematic bias
    toward zero-bicycle households. ``BIKES_MISSING_CODE`` is retained as a module
    constant for any downstream code that may still reference it.

    ``rng`` defaults to ``np.random.RandomState(0)`` for backward compatibility;
    callers should pass the pipeline's seeded rng to ensure reproducibility.
    """
    rng = rng if rng is not None else np.random.RandomState(0)
    spec = missing.AttributeSpec(
        name="number_of_bicycles",
        source_col=bikes_col,
        value_map={i: i for i in range(0, 11)},
        structural={},
        group_cols=imputation_group_cols(households, "hhgr_gr", rs7_conditioning=rs7_conditioning),
        default=0,
    )
    out = households.copy()
    out["number_of_bicycles"], _ = missing.resolve(out, spec, rng=rng)
    out["number_of_bicycles"] = out["number_of_bicycles"].astype(int)
    return out


def map_has_ebike(
    households: pd.DataFrame, *, ebike_col: str = "H_ANZPED", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add a 0/1 ``has_ebike`` household flag from the MiD household e-bike column.

    VERIFIED (2026-07-08, MiD B1 household microdata, 218,039 rows): the household
    e-bike column is ``H_ANZPED`` (Anzahl Pedelecs; values 0..10, missing code 99, the
    same code schema as ``H_ANZAUTO`` / ``H_ANZRAD``). Any value >= 1 means the
    household owns at least one operational pedelec, which is treated as the
    ``has_ebike`` control per the SrV target construct (``V_ANZ_ERAD``, household owns
    >= 1 operational e-bike). Missing code 99 is imputed within ``hhgr_gr`` (else global
    pool) before binarisation. Raises KeyError if ``ebike_col`` is absent (no silent
    fallback).

    Remaining ASSUMPTION (documented, not server-verifiable from the MiD codebook
    alone): MiD "Pedelec" is treated as equivalent to SrV "E-Rad" for the purpose of
    this control; the SrV construct may additionally include S-Pedelecs (higher-power
    e-bikes classed as mofas), which MiD's Pedelec question may not capture. This is a
    minor construct edge case and is not expected to materially bias the control.

    ``rng`` defaults to ``np.random.RandomState(0)`` for backward compatibility;
    callers should pass the pipeline's seeded rng to ensure reproducibility.
    """
    if ebike_col not in households.columns:
        raise KeyError(
            f"map_has_ebike: source column {ebike_col!r} absent from the household frame "
            f"(has {list(households.columns)}); cannot seed the has_ebike control.")
    rng = rng if rng is not None else np.random.RandomState(0)
    spec = missing.AttributeSpec(
        name="_ebike_count", source_col=ebike_col,
        value_map={i: i for i in range(0, 11)}, structural={},
        group_cols=imputation_group_cols(households, "hhgr_gr", rs7_conditioning=rs7_conditioning), default=0)
    out = households.copy()
    counts, _ = missing.resolve(out, spec, rng=rng)
    out["has_ebike"] = (counts.astype(int) >= 1).astype(int)
    return out


HOUSEHOLD_COUNT_COLUMNS = ("number_of_cars", "number_of_bicycles", "has_ebike")


def map_household_bicycles_and_ebike(
    households: pd.DataFrame, *, bikes_col: str = "anzpedrad", ebike_col: str = "H_ANZPED",
    rng, rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add ``number_of_bicycles`` and ``has_ebike`` from ONE joint imputation (audit P3-F4).

    ``anzpedrad`` (bicycles incl. pedelecs, = ``min(H_ANZRAD + H_ANZPED, 10)``) and
    ``H_ANZPED`` (pedelecs) describe the same household. Imputing them independently
    (:func:`map_number_of_bicycles` + :func:`map_has_ebike`) could yield an e-bike in a
    household with zero bicycles. Here a household with a missing code in either column
    takes the missing component(s) from ONE drawn, fully valid donor household of the same
    imputation group, restricted to donors whose value equals the household's KNOWN
    component (both missing: any valid donor of the group). Consequently
    ``has_ebike == 1`` implies ``number_of_bicycles >= 1`` for imputed rows.

    Fallback tiers, each counted and logged (no silent fallback): (1) same group and same
    known value, (2) global pool with the same known value (counted as group fallback),
    (3) no such donor at all: the missing component is derived from the known one
    (e-bike count 0 / bicycles = pedelecs); counted as default. Valid rows pass through
    unchanged; valid rows with more pedelecs than bicycles are logged as inconsistent and excluded from
    the donor pools, so a drawn donor never yields an e-bike without a bicycle.

    ``rng`` is REQUIRED (seeded; no hidden ``RandomState(0)`` default). Raises KeyError if
    a source column is absent and ValueError on a code that is neither 0..10 nor a
    nonresponse code.
    """
    for col in (bikes_col, ebike_col):
        if col not in households.columns:
            raise KeyError(
                f"map_household_bicycles_and_ebike: source column {col!r} absent from the "
                f"household frame (has {list(households.columns)}); no silent fallback.")
    valid_codes = set(range(0, 11))
    nonresponse = set(missing.NONRESPONSE_CODES) - valid_codes
    b_src, p_src = households[bikes_col], households[ebike_col]
    for name, src in ((bikes_col, b_src), (ebike_col, p_src)):
        bad = src[~src.isin(valid_codes) & ~src.isin(nonresponse)]
        if len(bad):
            raise ValueError(
                f"map_household_bicycles_and_ebike: {name} carries unenumerated codes "
                f"{bad.value_counts().to_dict()} (neither 0..10 nor item nonresponse).")
    b_ok, p_ok = b_src.isin(valid_codes).to_numpy(), p_src.isin(valid_codes).to_numpy()
    b_arr = b_src.to_numpy()
    p_arr = p_src.to_numpy()

    gcols = list(imputation_group_cols(households, "hhgr_gr", rs7_conditioning=rs7_conditioning))
    n = len(households)
    keys = (list(households[gcols].itertuples(index=False, name=None)) if gcols else [()] * n)

    # Pools of fully valid donor households, indexed by group and by the known component.
    pool_all, pool_by_b, pool_by_p = {}, {}, {}
    glob_all, glob_by_b, glob_by_p = [], {}, {}
    both_ok = b_ok & p_ok
    # Donor pools only take CONSISTENT rows (pedelecs <= bicycles incl. pedelecs): a donor
    # with more pedelecs than bicycles would let a conditional draw yield has_ebike == 1
    # with number_of_bicycles == 0. Excluded rows are counted and logged below.
    consistent = both_ok & (p_arr.astype(float) <= b_arr.astype(float)) if n else both_ok
    for i in np.flatnonzero(consistent):
        b, p, k = int(b_arr[i]), int(p_arr[i]), keys[i]
        pair = (b, p)
        pool_all.setdefault(k, []).append(pair)
        pool_by_b.setdefault((k, b), []).append(pair)
        pool_by_p.setdefault((k, p), []).append(pair)
        glob_all.append(pair)
        glob_by_b.setdefault(b, []).append(pair)
        glob_by_p.setdefault(p, []).append(pair)
    n_inconsistent = int((both_ok & ~consistent).sum())

    out_b = np.zeros(n, dtype=int)
    out_p = np.zeros(n, dtype=int)
    n_primary = n_b_imputed = n_p_imputed = n_both = n_group_fb = n_default = 0
    for i in range(n):
        if both_ok[i]:
            out_b[i], out_p[i] = int(b_arr[i]), int(p_arr[i])
            n_primary += 1
            continue
        k = keys[i]
        if not b_ok[i] and not p_ok[i]:
            n_both += 1
            group, glob = pool_all.get(k), glob_all
        elif not p_ok[i]:  # bicycles known, pedelecs missing
            n_p_imputed += 1
            b = int(b_arr[i])
            group, glob = pool_by_b.get((k, b)), glob_by_b.get(b)
        else:  # pedelecs known, bicycles missing
            n_b_imputed += 1
            p = int(p_arr[i])
            group, glob = pool_by_p.get((k, p)), glob_by_p.get(p)
        pool = group
        if not pool:
            n_group_fb += 1
            pool = glob
        if pool:
            b, p = pool[rng.randint(len(pool))]
        else:
            n_default += 1
            if b_ok[i]:
                b, p = int(b_arr[i]), 0
            elif p_ok[i]:
                p = int(p_arr[i])
                b = p
            else:
                b = p = 0
        out_b[i], out_p[i] = b, p
    out = households.copy()
    out["number_of_bicycles"] = out_b
    out["has_ebike"] = (out_p >= 1).astype(int)
    n_imputed = n_b_imputed + n_p_imputed + n_both

    def pct(x, d):
        return 100.0 * x / d if d else 0.0

    logger.info(
        "[braunschweig.popsim.attributes] bicycles+e-bike joint resolution: primary %d/%d "
        "(%.1f%%), imputed %d (%.1f%%; bicycles only %d, e-bike only %d, both %d); of the "
        "imputed, fallback to the global pool %d (%.1f%%), no donor at all (derived default) "
        "%d (%.1f%%); valid rows with more pedelecs than bicycles (excluded from the donor pools): %d",
        n_primary, n, pct(n_primary, n), n_imputed, pct(n_imputed, n),
        n_b_imputed, n_p_imputed, n_both, n_group_fb, pct(n_group_fb, n_imputed),
        n_default, pct(n_default, n_imputed), n_inconsistent,
    )
    if n_inconsistent:
        logger.warning(
            "[braunschweig.popsim.attributes] %d valid households report more pedelecs than "
            "bicycles; passed through unchanged but excluded from the imputation donor pools.",
            n_inconsistent)
    return out


def resolve_household_counts(
    households: pd.DataFrame, *, rng, bikes_col: str = "anzpedrad",
    ebike_col: str = "H_ANZPED", cars_col: str = "H_ANZAUTO", rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Resolve ``number_of_cars``, ``number_of_bicycles`` and ``has_ebike`` ONCE (audit P3-F1).

    Called by the popsim stage on the donor household table with the run's seeded rng;
    the resulting columns are used verbatim by the PopulationSim seed derivation AND by
    the assembly of the cloned households (both skip their own imputation when the
    columns are present), so a donor carries the value it was balanced on.
    """
    out = map_number_of_cars(households, cars_col=cars_col, rng=rng,
                             rs7_conditioning=rs7_conditioning)
    return map_household_bicycles_and_ebike(
        out, bikes_col=bikes_col, ebike_col=ebike_col, rng=rng,
        rs7_conditioning=rs7_conditioning)


PERSON_RESOLVED_COLUMNS = ("employment_status", "pt_subscription_type")


# ASSUMPTION: above one percent the join is broken, as for the MiD
# household-income attachment. Completed households should all have a region.
DONOR_REGION_MISSING_RAISE_SHARE = 0.01


def _donor_text_key(value):
    """Match numeric 10.0 to text '10' without stripping leading zeros from text IDs."""
    if pd.isna(value):
        return None
    if isinstance(value, (float, np.floating)) and value.is_integer():
        return str(int(value))
    return str(value)


def resolve_person_attributes(
    persons: pd.DataFrame, *, rng, rs7_conditioning: bool = True,
    households: Optional[pd.DataFrame] = None, household_id_col: str = "H_ID",
    rs7_col: str = "RegioStaR7",
) -> pd.DataFrame:
    """Resolve ``employment_status`` and ``pt_subscription_type`` ONCE per donor person.

    Called by the popsim stage on the completed donor persons with the run's seeded rng.
    The seed derivations and ``assembly.map_mid_person_attributes`` reuse these columns
    verbatim, so a clone carries the value its donor person was balanced on (ADR-0192).
    ``has_pt_subscription`` is derived from the resolved type. Imputed codes (P_BKAT 9,
    P_FKARTE 99 / 202 / 206) are drawn conditioned on the donor's survey RegioStaR7.

    RegioStaR7 is a HOUSEHOLD column of MiD; the donor persons frame does not carry it.
    With ``rs7_conditioning`` the donor household's value is therefore joined onto a
    working copy (by ``household_id_col`` from ``households``) for the imputation pools
    only; the returned frame does NOT gain the column, because downstream the persons'
    RegioStaR7 is the PLACED home's (assembly's collision guard). Persons whose household
    has no RegioStaR7 (or whose key does not match) get NaN; ``missing.resolve`` builds no
    NaN-keyed pool, so their imputed codes come from the GLOBAL valid pool (all ages and
    all regions), counted there as group fallback. The fallback share is logged.
    A missing share above DONOR_REGION_MISSING_RAISE_SHARE stops the run before either draw.
    If no RegioStaR7 is available at all, a WARNING says so.
    """
    work = persons
    attached = False
    if rs7_conditioning and rs7_col not in persons.columns:
        if households is not None and rs7_col in households.columns:
            from braunschweig.popsim.fallback_rates import log_fallback_rate

            regions = households.dropna(subset=[household_id_col]).drop_duplicates(
                household_id_col
            ).set_index(household_id_col)[rs7_col]
            ids = persons[household_id_col]
            # Completion can promote integer person-side keys to floats.
            if not (pd.api.types.is_numeric_dtype(ids) and pd.api.types.is_numeric_dtype(regions.index)):
                ids = ids.map(_donor_text_key)
                regions.index = regions.index.map(_donor_text_key)
                if not regions.index.is_unique:
                    raise ValueError(f"Ambiguous {household_id_col} after donor key normalization")
            work = persons.copy()
            work[rs7_col] = ids.map(regions)
            attached = True
            absent = work[rs7_col].isna()
            n_missing = int(absent.sum())
            share = log_fallback_rate(
                logger, "popsim.donor_region", n_missing, len(work),
                what=f"donor {rs7_col} unavailable for the regional imputation pools",
                threshold=0.0,
            )
            if share > DONOR_REGION_MISSING_RAISE_SHARE:
                # Report positions instead of disclosing restricted donor identifiers.
                positions = np.flatnonzero(absent.to_numpy())[:5].tolist()
                raise ValueError(
                    f"Missing donor {rs7_col} for {n_missing}/{len(work)} persons, "
                    f"above {DONOR_REGION_MISSING_RAISE_SHARE:.0%}. Check {household_id_col} "
                    f"(persons {persons[household_id_col].dtype}, households "
                    f"{households[household_id_col].dtype}), first affected row positions {positions}"
                )
        else:
            logger.warning(
                "[braunschweig.popsim.attributes] person resolution: no RegioStaR7 on the "
                "persons or the donor households -- the imputation pools of employment_status "
                "and pt_subscription_type are NOT conditioned on RegioStaR7."
            )
    out = map_employment_status(work, rng=rng, rs7_conditioning=rs7_conditioning)
    out = map_pt_subscription_type(out, rng=rng, rs7_conditioning=rs7_conditioning)
    out = map_has_pt_subscription(out)
    if attached:
        out = out.drop(columns=[rs7_col])
    return out


def resolve_binary_sex(
    persons: pd.DataFrame, *, rng, sex_col: str = "HP_SEX", age_band_col: str = "alter_gr1",
) -> pd.DataFrame:
    """Resolve MiD sex codes 3 (diverse) and 9 (no entry) to male/female ONCE per donor person.

    PopulationSim counts only codes 1 and 2 in its sex controls, so a seed person with
    another code is in no control (issue #647). Called by the popsim stage on the completed
    donor persons (ADR-0192 pattern); the seed and every expanded clone reuse the result,
    so the clones carry the value the donor was balanced on (``expand.map_demographics``
    then finds nothing to impute). The original code is kept in ``f"{sex_col}_raw"``.

    Rule (shared with ``expand.map_demographics`` via ``missing.impute_binary_sex``): an
    unweighted draw from the observed male/female persons of the same ``age_band_col``,
    else from all observed persons (also for a NaN band); no observed person at all raises.
    Idempotent: a frame that already has ``f"{sex_col}_raw"`` is returned as an unchanged copy.

    Fallback transparency: reported (primary), band-pool and global-pool counts are logged
    with ``popsim.seed.sex`` tags.
    """
    from braunschweig.popsim.fallback_rates import log_fallback_rate

    raw_col = f"{sex_col}_raw"
    if raw_col in persons.columns:
        logger.info(
            "[popsim.seed.sex] %s already present: the persons were resolved before; "
            "returned unchanged (no draw).", raw_col)
        return persons.copy()
    out = persons.copy()
    out[raw_col] = out[sex_col]
    observed = out[sex_col].where(out[sex_col].isin([1, 2]))
    n_missing = int(observed.isna().sum())
    band = out[age_band_col] if age_band_col in out.columns else None
    filled, n_band, n_global, n_constant = missing.impute_binary_sex(observed, band, rng=rng)
    if n_constant or filled.isna().any():
        raise ValueError(
            f"[popsim.seed.sex] {n_missing} persons have no binary sex (codes other than 1/2) "
            f"and the donor persons hold no observed male/female person to draw from."
        )
    out[sex_col] = filled.astype("int64")
    n_total = len(out)
    log_fallback_rate(
        logger, "popsim.seed.sex", n_missing, n_total,
        what=f"persons with {sex_col} code 3 (diverse) / 9 (no entry), resolved to male/female",
    )
    if n_missing:
        logger.info(
            "[popsim.seed.sex] resolution tiers for %d persons: band pool %d, global pool %d "
            "(incl. persons without %s).", n_missing, n_band, n_global, age_band_col,
        )
        log_fallback_rate(
            logger, "popsim.seed.sex_global_pool", n_global, n_missing,
            what=f"resolved persons that found no same-{age_band_col} pool",
        )
    return out


# MiD H_MIETE codes (MiD 2023 Codeplan B1, Haushalte): 1 Miete, 2 Eigentum, 3 anderes,
# 9 keine Angabe, 309 kein Privat-HH (CATI/CAWI). Only 1 and 2 are counted by the tenure
# controls (control_spec._TIER2_TENURE_ENTRIES).
TENURE_REPORTED_CODES = (1, 2)
# 3 and 309 are re-coded to 1, the non-owner class, without a draw (owner decision
# 2026-11-17, issue #647). ASSUMPTION: "anderes" and "kein Privat-HH" are not owner
# occupation; the census renter target is household total minus owner households.
TENURE_RECODED_TO_NON_OWNER = (3, 309)
TENURE_NO_ANSWER_CODE = 9
# MiD haustyp codes 1-4 are building classes; 95 is "nicht zuzuordnen" (no block geocode).
HAUSTYP_REPORTED_CODES = (1, 2, 3, 4)
HAUSTYP_NOT_ASSIGNABLE_CODE = 95
# Hot-deck tiers for both household draws: same RegioStaR7 x household size group x
# household type, then coarser cells, then all households.
HOUSEHOLD_FILL_TIERS = (
    ("RegioStaR7", "hhgr_gr", "hh_type5"), ("RegioStaR7", "hhgr_gr"), ("RegioStaR7",), (),
)


def _log_household_fill(tag, column, n_total, n_reported, n_recoded, tier_counts):
    """Log one household fill: reported (primary) vs re-coded + drawn, and the draw tiers."""
    from braunschweig.popsim.fallback_rates import log_fallback_rate

    n_drawn = sum(tier_counts.values())
    log_fallback_rate(
        logger, tag, n_recoded + n_drawn, n_total,
        what=f"households whose {column} code is in no control: re-coded {n_recoded}, "
             f"drawn {n_drawn} (weighted hot deck)")
    if n_drawn:
        first_tier = next(iter(tier_counts))
        logger.info("[%s] draws per tier: %s (reported %d).", tag, tier_counts, n_reported)
        log_fallback_rate(
            logger, f"{tag}_coarse_tier", n_drawn - tier_counts[first_tier], n_drawn,
            what=f"drawn households that found no {first_tier} pool")


def resolve_tenure_and_building_type(
    households: pd.DataFrame, persons: pd.DataFrame, *, rng,
    household_id_col: str = "H_ID", person_household_id_col: str = "H_ID",
    age_col: str = "HP_ALTER", weight_col: str = "H_GEW",
) -> pd.DataFrame:
    """Resolve MiD tenure and building-type codes outside every control ONCE per donor household.

    PopulationSim counts ``H_MIETE`` 1 / 2 and ``haustyp`` 1-4 only, so a seed household
    with another code is in no tenure or building-type control (issue #647). Called by the
    popsim stage on the completed donor households (ADR-0192 pattern); the seed and every
    expanded clone reuse the result. The original codes stay in ``H_MIETE_raw`` and
    ``haustyp_raw``; ``map_housing_tenure`` / ``map_building_type_3class`` derive the
    ``*_imputed`` flags from them.

    Rules: ``H_MIETE`` 1 and 2 are reported; 3 and 309 are re-coded to 1 without a draw
    (``TENURE_RECODED_TO_NON_OWNER``); 9 is drawn. ``haustyp`` 95 is drawn (a raw code 1-4,
    so the detail survives). Both draws are a ``missing.weighted_hot_deck`` weighted by
    ``weight_col`` over ``HOUSEHOLD_FILL_TIERS``, tenure first, then building type, both
    from ``rng``; the donor pool of the tenure draw holds the reported AND the re-coded
    households (ASSUMPTION: a no-answer household is missing at random among all answers).
    ``hh_type5`` comes from ``seed.derive_hh_type5`` on a working copy; the returned frame
    does not gain it. Any other code (NaN included) raises.

    Fallback transparency: reported / re-coded / drawn counts and the draws per tier are
    logged with ``popsim.seed.tenure`` and ``popsim.seed.building_type`` tags.
    """
    from braunschweig.popsim import seed as seedmod

    out = households.copy()
    tenure_codes = (*TENURE_REPORTED_CODES, *TENURE_RECODED_TO_NON_OWNER, TENURE_NO_ANSWER_CODE)
    haustyp_codes = (*HAUSTYP_REPORTED_CODES, HAUSTYP_NOT_ASSIGNABLE_CODE)
    for column, codes in (("H_MIETE", tenure_codes), ("haustyp", haustyp_codes)):
        unknown = ~out[column].isin(codes)
        if unknown.any():
            bad = out.loc[unknown, column].value_counts(dropna=False).to_dict()
            raise ValueError(
                f"[popsim.seed] {int(unknown.sum())} households carry {column} codes outside "
                f"{list(codes)} (unenumerated): {bad}. Map them explicitly.")
    out["H_MIETE_raw"] = out["H_MIETE"]
    out["haustyp_raw"] = out["haustyp"]

    work = out.copy()
    hh_type5 = seedmod.derive_hh_type5(
        persons, household_id_col=person_household_id_col, age_col=age_col)
    work["hh_type5"] = work[household_id_col].map(hh_type5)
    n_total = len(out)

    recoded = out["H_MIETE_raw"].isin(TENURE_RECODED_TO_NON_OWNER)
    work.loc[recoded, "H_MIETE"] = TENURE_REPORTED_CODES[0]
    tenure, tenure_tiers = missing.weighted_hot_deck(
        work, value_col="H_MIETE", missing_mask=out["H_MIETE_raw"] == TENURE_NO_ANSWER_CODE,
        weight_col=weight_col, tiers=HOUSEHOLD_FILL_TIERS, rng=rng, name="popsim.seed.tenure")
    # int64 explicitly: a bare int is int32 on Windows (numpy 1.x) and int64 on Linux.
    out["H_MIETE"] = tenure.astype("int64").to_numpy()
    _log_household_fill(
        "popsim.seed.tenure", "H_MIETE", n_total,
        int(out["H_MIETE_raw"].isin(TENURE_REPORTED_CODES).sum()), int(recoded.sum()),
        tenure_tiers)

    building, building_tiers = missing.weighted_hot_deck(
        work, value_col="haustyp", missing_mask=out["haustyp_raw"] == HAUSTYP_NOT_ASSIGNABLE_CODE,
        weight_col=weight_col, tiers=HOUSEHOLD_FILL_TIERS, rng=rng,
        name="popsim.seed.building_type")
    out["haustyp"] = building.astype("int64").to_numpy()
    _log_household_fill(
        "popsim.seed.building_type", "haustyp", n_total,
        int(out["haustyp_raw"].isin(HAUSTYP_REPORTED_CODES).sum()), 0, building_tiers)
    return out


# MiD bildung2 codes of the vocational degree resolution (the meaning of every code is listed at
# BERUFABS_BY_BILDUNG2). ASSUMPTION: code 4 (another degree) counts as a vocational degree.
VOCATIONAL_DEGREE_REPORTED_CODES = (1, 2, 3, 5)
VOCATIONAL_DEGREE_OTHER_CODE = 4
VOCATIONAL_DEGREE_AS_VOCATIONAL_CODE = 1
# 9 no answer, 206 proxy interview, 402 "child, not asked". 402 contradicts an age of 15 or more, so such a
# person has no information either and is drawn like a non-answer (counted on its own and warned).
VOCATIONAL_DEGREE_NOT_ASKED_CODE = 402
VOCATIONAL_DEGREE_DRAWN_CODES = (9, 206, VOCATIONAL_DEGREE_NOT_ASKED_CODE)
# Age from which a person gets a class. Owner: ``control_spec.TIER3_PERSON_MIN_AGE``; not imported, because that
# would widen the synpp token closure of every stage that imports this module. A test ties this copy.
VOCATIONAL_DEGREE_MIN_AGE = 15
# Lower edges of the age bands above the first one (15-17, 18-19, 20-24, 25-29, 30-39, 40-59, 60+).
VOCATIONAL_AGE_BAND_LOWER_EDGES = (18, 20, 25, 30, 40, 60)
# Main activity from MiD P_TAET (code list above): every code not named here is "other".
VOCATIONAL_ACTIVITY_BY_TAET = {
    1: "working", 2: "working", 3: "working", 4: "working", 6: "working", 8: "apprentice",
    9: "pupil_or_student", 10: "pupil_or_student",
}
VOCATIONAL_DEGREE_TIERS = (("age_band", "bildung1", "activity"), ("age_band",), ())


def resolve_vocational_degree(
    persons: pd.DataFrame, households: pd.DataFrame, *, rng,
    household_id_col: str = "H_ID", age_col: str = "HP_ALTER", weight_col: str = "H_GEW",
) -> tuple[pd.DataFrame, dict]:
    """Give every donor person from 15 a vocational degree class ONCE (issue #927).

    PopulationSim counts ``bildung2`` 1, 2 / 3 and 5, while the census target counts every person from 15.
    Persons aged :data:`VOCATIONAL_DEGREE_MIN_AGE` or more: code 4 becomes 1; codes 9, 206 and 402 are
    drawn with ``missing.weighted_hot_deck`` from the persons from 15 with a class, weighted by the household
    weight, over the tiers (age band, ``bildung1``, activity from ``P_TAET``), (age band), (all).
    ASSUMPTION: missing degrees are missing at random within age, school degree and activity. Persons under
    15 are unchanged. The reported codes stay in ``bildung2_raw``.

    Returns:
        ``(persons, report)``: a copy of ``persons`` and the counts of persons (all, from 15, reported,
        re-coded from code 4, drawn by raw code and per tier).

    Raises:
        KeyError: ``bildung2``, ``bildung1`` or ``P_TAET`` is absent.
        ValueError: a ``bildung2`` code outside 1, 2, 3, 4, 5, 9, 206, 402 (NaN included), a person without a
            household row, or no donor pool.

    Fallback transparency: the rate of re-coded or drawn persons and of draws below the first tier is logged
    with the ``popsim.seed.vocational_degree`` tag.
    """
    from braunschweig.popsim.fallback_rates import log_fallback_rate

    tag = "popsim.seed.vocational_degree"
    absent = [c for c in ("bildung2", "bildung1", "P_TAET") if c not in persons.columns]
    if absent:
        raise KeyError(f"[{tag}] the person frame lacks the column(s) {absent}")
    codes = (*VOCATIONAL_DEGREE_REPORTED_CODES, VOCATIONAL_DEGREE_OTHER_CODE, *VOCATIONAL_DEGREE_DRAWN_CODES)
    unknown = ~persons["bildung2"].isin(codes)
    if unknown.any():
        bad = persons.loc[unknown, "bildung2"].value_counts(dropna=False).to_dict()
        raise ValueError(f"[{tag}] {int(unknown.sum())} persons carry bildung2 codes outside {list(codes)} "
                         f"(unenumerated): {bad}. Map them explicitly.")

    out = persons.copy()
    out["bildung2_raw"] = out["bildung2"]
    raw = out["bildung2_raw"].to_numpy()
    age = pd.to_numeric(out[age_col], errors="coerce").to_numpy(dtype=float)
    from_min_age = age >= VOCATIONAL_DEGREE_MIN_AGE
    positions = np.flatnonzero(from_min_age)

    weight_of_household = households.drop_duplicates(household_id_col).set_index(household_id_col)[weight_col]
    ids = out[household_id_col].iloc[positions]
    without_household = ~ids.isin(weight_of_household.index)
    if without_household.any():
        raise ValueError(f"[{tag}] {int(without_household.sum())} persons have no household row in the "
                         f"household frame ({household_id_col}), so their draw weight is unknown.")
    work = pd.DataFrame({
        "degree": np.where(raw[positions] == VOCATIONAL_DEGREE_OTHER_CODE,
                           VOCATIONAL_DEGREE_AS_VOCATIONAL_CODE, raw[positions]),
        "age_band": np.searchsorted(VOCATIONAL_AGE_BAND_LOWER_EDGES, age[positions], side="right"),
        "bildung1": out["bildung1"].to_numpy()[positions],
        "activity": out["P_TAET"].iloc[positions].map(VOCATIONAL_ACTIVITY_BY_TAET).fillna("other").to_numpy(),
        "weight": ids.map(weight_of_household).to_numpy(),
    })
    missing_mask = np.isin(raw[positions], VOCATIONAL_DEGREE_DRAWN_CODES)
    degree, tier_counts = missing.weighted_hot_deck(
        work, value_col="degree", missing_mask=missing_mask, weight_col="weight",
        tiers=VOCATIONAL_DEGREE_TIERS, rng=rng, name=tag)
    resolved = raw.copy()
    resolved[positions] = degree.to_numpy()
    out["bildung2"] = resolved.astype("int64")

    drawn_by_code = {str(code): int((raw[positions] == code).sum()) for code in VOCATIONAL_DEGREE_DRAWN_CODES}
    n_drawn = int(missing_mask.sum())
    n_recoded = int((raw[positions] == VOCATIONAL_DEGREE_OTHER_CODE).sum())
    report = {
        "persons_total": len(out), "persons_from_15": len(positions),
        "reported": len(positions) - n_drawn - n_recoded, "recoded_other_degree": n_recoded,
        "drawn": n_drawn, "drawn_by_raw_code": drawn_by_code, "drawn_per_tier": tier_counts,
    }
    log_fallback_rate(
        logger, tag, n_recoded + n_drawn, len(positions),
        what=f"persons from 15 without a reported degree class: re-coded {n_recoded}, drawn {n_drawn} "
             f"(weighted hot deck; raw codes {drawn_by_code})")
    if n_drawn:
        first_tier = next(iter(tier_counts))
        logger.info("[%s] draws per tier: %s.", tag, tier_counts)
        log_fallback_rate(
            logger, f"{tag}_coarse_tier", n_drawn - tier_counts[first_tier], n_drawn,
            what=f"drawn persons that found no {first_tier} pool")
    n_not_asked = drawn_by_code[str(VOCATIONAL_DEGREE_NOT_ASKED_CODE)]
    if n_not_asked:
        logger.warning("[%s] %d persons from 15 carry code %d (child, not asked); their class is drawn.",
                       tag, n_not_asked, VOCATIONAL_DEGREE_NOT_ASKED_CODE)
    return out, report


def carry_seed_household_counts(
    donor_households: pd.DataFrame, seed_households: pd.DataFrame, *, id_col: str, rng,
    ebike_col: str = "H_ANZPED",
) -> pd.DataFrame:
    """Copy the seed-resolved household count columns onto an independently loaded donor table.

    Legacy path (``complete_members=False``): ``load_mid_seed`` resolves the count
    columns on its own household frame while ``source.load_donor`` loads a separate donor
    table, so the clones would not carry the value their donor was balanced on (audit
    P3-F1). The seed columns are matched by ``id_col``; the match rate is logged.

    Returns: a copy of ``donor_households`` carrying all of ``HOUSEHOLD_COUNT_COLUMNS``.
    Donors absent from the seed (and columns the seed did not derive because their control
    is inactive) are resolved with ``rng`` and counted as FALLBACK in the log. If the seed
    carries none of the columns the table is returned unchanged: the assembly then resolves
    all of them itself and logs it (the unchanged pre-fix behaviour; no control was
    balanced on them).
    Mutates: nothing in place; draws from ``rng`` only when a gap has to be filled.
    """
    carried = [c for c in HOUSEHOLD_COUNT_COLUMNS if c in seed_households.columns]
    if not carried:
        logger.info("[popsim.donor] seed carries no household count column; "
                    "the assembly resolves them (no count control active).")
        return donor_households
    out = donor_households.copy()
    key = out[id_col].astype(str)
    seed_unique = seed_households.drop_duplicates(id_col)
    seed_idx = seed_unique.set_index(seed_unique[id_col].astype(str))
    in_seed = key.isin(seed_idx.index)
    gaps = len(carried) < len(HOUSEHOLD_COUNT_COLUMNS)
    n_from_seed = {c: 0 for c in HOUSEHOLD_COUNT_COLUMNS}
    for col in carried:
        out[col] = key.map(seed_idx[col])
        n_from_seed[col] = int(out[col].notna().sum())
        gaps = gaps or bool(out[col].isna().any())
    n = len(out)
    n_hit = int(in_seed.sum())
    if gaps:
        # When the seed carries only ONE of the two bicycle columns, the joint draw for the
        # other is made CONDITIONAL on the carried value (it becomes the known component of
        # map_household_bicycles_and_ebike), so an e-bike never meets zero bicycles. For a
        # carried has_ebike=1 with a missing pedelec count, one pedelec stands in for ">= 1"
        # (ASSUMPTION: the donor pool is then restricted to households with exactly one
        # pedelec; legacy path only, used by no config).
        work = donor_households.copy()
        bikes_col = "anzpedrad"
        if "number_of_bicycles" in carried and "has_ebike" not in carried:
            known = out["number_of_bicycles"].notna()
            work.loc[known, bikes_col] = out.loc[known, "number_of_bicycles"].astype(int)
        elif "has_ebike" in carried and "number_of_bicycles" not in carried:
            known = out["has_ebike"].notna()
            pedelecs_missing = ~work[ebike_col].between(0, 10)
            fill = known & pedelecs_missing
            work.loc[fill, ebike_col] = (out.loc[fill, "has_ebike"] >= 1).astype(int)
        fallback = resolve_household_counts(work, rng=rng, ebike_col=ebike_col)
        for col in HOUSEHOLD_COUNT_COLUMNS:
            if col not in out.columns:
                out[col] = fallback[col]
            else:
                out[col] = out[col].where(out[col].notna(), fallback[col])
            out[col] = out[col].astype(fallback[col].dtype)
    logger.info(
        "[popsim.donor] household counts carried from the seed for %d/%d donors (%.1f%%), "
        "fallback (resolved with the assembly rng) for %d (%.1f%%); columns from the seed: %s.",
        n_hit, n, 100.0 * n_hit / max(n, 1), n - n_hit, 100.0 * (n - n_hit) / max(n, 1), carried)
    for col in HOUSEHOLD_COUNT_COLUMNS:
        logger.info(
            "[popsim.donor] household count %s: from the seed %d/%d (%.1f%%), fallback %d (%.1f%%)"
            "%s.", col, n_from_seed[col], n, 100.0 * n_from_seed[col] / max(n, 1),
            n - n_from_seed[col], 100.0 * (n - n_from_seed[col]) / max(n, 1),
            "" if col in carried else " (column absent from the seed: 100% fallback)")
    # Guard: the conditional fallback above should make this impossible; counted, not hidden.
    n_ebike_without_bicycle = int(((out["has_ebike"] == 1) & (out["number_of_bicycles"] == 0)).sum())
    if n_ebike_without_bicycle:
        logger.warning(
            "[popsim.donor] %d/%d donors carry has_ebike=1 with number_of_bicycles=0 after the "
            "seed carry-over (ADR-0192, legacy path): the conditional fallback did not hold.",
            n_ebike_without_bicycle, n)
    return out


def map_trip_class(
    persons: pd.DataFrame, *, trips_col: str = "anzwege1", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add an int-coded ``trip_class`` (0..3) from MiD ``anzwege1`` via the uniform missing policy.

    Class scheme (matches the SrV 2023 trip-class target, ``target2026_trip_class_by_kreis.csv``,
    built by ``scripts/build_trip_class_target.py`` from ``E_ANZ_WEGE``): 0 trips -> class 0;
    1-2 trips -> class 1; 3-4 trips -> class 2; 5+ trips -> class 3.

    MiD codebook: ``anzwege1`` (Anzahl Wege am Stichtag) is valid over 0..50. The codes
    803 (30,041 weekday persons, server-verified 2026-07-08 on MiD B1) and 804 (2,714)
    mark persons whose trip module is not covered (no diary / rueckwirkende Wegeerhebung
    only) -- item non-response, NOT zero trips. Diary non-response correlates with
    mobility (persons who could not be surveyed on their trips are not a random subset
    of the mobile/immobile population), so these codes must never be dropped or forced to
    a class; they are declared in ``impute_codes`` and imputed from the valid pool within
    the same age band (``alter_gr1``) when present, else the global valid pool.
    ``default=1`` (the modal SrV class, 1-2 trips) is used only if the valid pool is empty.

    Raises ``KeyError`` if ``trips_col`` is absent (no silent fallback to a guessed
    column name).

    ``rng`` defaults to ``np.random.RandomState(0)`` for backward compatibility;
    callers should pass the pipeline's seeded rng to ensure reproducibility.
    """
    if trips_col not in persons.columns:
        raise KeyError(
            f"map_trip_class: source column {trips_col!r} absent from the person frame "
            f"(has {list(persons.columns)}); cannot seed the trip_class control.")
    rng = rng if rng is not None else np.random.RandomState(0)
    value_map = {n: (0 if n == 0 else 1 if n <= 2 else 2 if n <= 4 else 3) for n in range(0, 51)}
    spec = missing.AttributeSpec(
        name="trip_class",
        source_col=trips_col,
        value_map=value_map,
        structural={},
        impute_codes=(803, 804),          # trip module not covered (no diary): impute
        group_cols=imputation_group_cols(persons, "alter_gr1", rs7_conditioning=rs7_conditioning),
        default=1,
    )
    out = persons.copy()
    out["trip_class"], _ = missing.resolve(out, spec, rng=rng)
    out["trip_class"] = out["trip_class"].astype(int)
    return out


def map_participation(
    persons: pd.DataFrame, name: str, *, source_col: str, rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add an int-coded ``<name>`` (0/1) "participation" control from a per-person
    purpose-trip flag via the uniform missing policy (mirrors ``map_trip_class``
    precisely). Generic core behind ``map_work_participation`` / ``map_leisure_
    participation`` / ``map_education_participation`` (feature #224 task 5) --
    parametrized by ``name`` (the output column / ``missing.AttributeSpec`` name) rather
    than duplicated per purpose.

    ``source_col`` is expected to already carry the per-person purpose-trip flag {0, 1},
    or one of the MiD 803/804 diary non-response codes (trip module not covered -- see
    ``mid.compute_has_purpose_trip``, which derives this column from the person's Wege).
    As with ``trip_class``, 803/804 are item non-response, NOT "no trip" -- diary
    non-response correlates with mobility, so these codes must never be dropped or
    forced to 0; they are declared in ``impute_codes`` and imputed from the valid {0, 1}
    pool within the same age band (``alter_gr1``) when present, else the global valid
    pool. ``default=0`` (no trip) is used only if the valid pool is empty.

    Raises ``KeyError`` if ``source_col`` is absent (no silent fallback to a guessed
    column name).

    ``rng`` defaults to ``np.random.RandomState(0)`` for backward compatibility;
    callers should pass the pipeline's seeded rng to ensure reproducibility.
    """
    if source_col not in persons.columns:
        raise KeyError(
            f"map_participation: source column {source_col!r} absent from the person "
            f"frame (has {list(persons.columns)}); cannot seed the {name} control.")
    rng = rng if rng is not None else np.random.RandomState(0)
    spec = missing.AttributeSpec(
        name=name,
        source_col=source_col,
        value_map={0: 0, 1: 1},
        structural={},
        impute_codes=(803, 804),          # trip module not covered (no diary): impute
        group_cols=imputation_group_cols(persons, "alter_gr1", rs7_conditioning=rs7_conditioning),
        default=0,
    )
    out = persons.copy()
    out[name], _ = missing.resolve(out, spec, rng=rng)
    out[name] = out[name].astype(int)
    return out


def map_work_participation(
    persons: pd.DataFrame, *, source_col: str = "work_participation_src", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add an int-coded ``work_participation`` (0/1) from a per-person work-trip flag.

    Thin wrapper over :func:`map_participation` (name="work_participation"); kept as a
    named entry point so existing callers/tests stay unchanged. See that function's
    docstring for the full 803/804 non-response imputation policy.
    """
    return map_participation(
        persons, "work_participation", source_col=source_col, rng=rng,
        rs7_conditioning=rs7_conditioning)


def map_leisure_participation(
    persons: pd.DataFrame, *, source_col: str = "leisure_participation_src", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add an int-coded ``leisure_participation`` (0/1) from a per-person leisure-trip
    flag (the leisure W_ZWECK code set -- ``{7, 14, 15, 16}`` by default, plus ``10``
    under the ``w_zweck_10_as_leisure`` flag, issue #373 ADR-0111; see
    ``mid.PARTICIPATION_W_ZWECK`` / ``mid.participation_w_zweck`` /
    ``trips.leisure_w_zweck_codes``).

    Thin wrapper over :func:`map_participation` (name="leisure_participation"); mirrors
    ``map_work_participation`` exactly (feature #224 task 5).
    """
    return map_participation(
        persons, "leisure_participation", source_col=source_col, rng=rng,
        rs7_conditioning=rs7_conditioning)


def map_education_participation(
    persons: pd.DataFrame, *, source_col: str = "education_participation_src", rng=None,
    rs7_conditioning: bool = True,
) -> pd.DataFrame:
    """Add an int-coded ``education_participation`` (0/1) from a per-person
    education-trip flag (W_ZWECK in {3, 11, 12}; see ``mid.PARTICIPATION_W_ZWECK``).

    Thin wrapper over :func:`map_participation` (name="education_participation");
    mirrors ``map_work_participation`` exactly (feature #224 task 5).
    """
    return map_participation(
        persons, "education_participation", source_col=source_col, rng=rng,
        rs7_conditioning=rs7_conditioning)


def derive_bicycle_availability(n_bikes: int, n_persons: int) -> str:
    """Derive bicycle availability {none, some, all} from bikes vs. household size.

    No bike -> ``none``; at least one bike per person -> ``all``; otherwise
    ``some`` (bikes are shared by everyone in the household, children included).
    """
    if n_bikes <= 0:
        return "none"
    if n_persons <= 0 or n_bikes >= n_persons:
        return "all"
    return "some"


def map_housing_tenure(
    households: pd.DataFrame, *, miete_col: str = "H_MIETE"
) -> pd.DataFrame:
    """Add ``housing_tenure`` (owner/renter/unknown) from MiD ``H_MIETE``.

    MiD H_MIETE codebook (MiD 2023, Codeplan B1, Haushalte):
      1 -> Mieter   (Miete; renter, incl. Untermiete, genossenschaftliches Wohnen)
      2 -> Eigentuemer (Eigentum; owner-occupier)
      3 anderes, 9 keine Angabe, 309 kein Privat-HH -> "unknown" (not assigned to
                   either control; consistent with the Tier-2 control expressions
                   which match only H_MIETE == 1 and H_MIETE == 2)
    On the member-completion path ``resolve_tenure_and_building_type`` has already
    resolved 3 / 9 / 309 to 1 or 2, so no household is "unknown" there; the frame then
    carries ``H_MIETE_raw`` and this function adds ``housing_tenure_imputed`` (True where
    the raw code is not 1 or 2). Without ``H_MIETE_raw`` no flag is added.
    The column is absent for ENTD frames (no tenure flag); the function then
    skips derivation and returns the frame unchanged with no column added.
    Missing rate is logged for transparency (no silent fallback).

    Parameters
    ----------
    households:
        MiD donor households frame with at least ``miete_col`` when available.
    miete_col:
        Name of the MiD tenure column (default ``H_MIETE``).

    Returns
    -------
    pandas.DataFrame
        A copy with ``housing_tenure`` column added if ``miete_col`` is present.
        Absent column -> returned unchanged (ENTD path; no column added).
    """
    import logging
    logger = logging.getLogger(__name__)

    out = households.copy()
    if miete_col not in out.columns:
        logger.info(
            "[popsim.attributes] map_housing_tenure: %r absent from households "
            "(ENTD path?); housing_tenure not derived.", miete_col,
        )
        return out

    val = pd.to_numeric(out[miete_col], errors="coerce")
    tenure = pd.Series("unknown", index=out.index, dtype=object)
    tenure[val == 2] = "owner"
    tenure[val == 1] = "renter"
    out["housing_tenure"] = tenure
    raw_col = f"{miete_col}_raw"
    if raw_col in out.columns:
        out["housing_tenure_imputed"] = ~out[raw_col].isin(TENURE_REPORTED_CODES)

    n_unknown = int((tenure == "unknown").sum())
    n_total = len(out)
    if n_unknown:
        logger.info(
            "[popsim.attributes] map_housing_tenure: %d/%d households have "
            "housing_tenure='unknown' (H_MIETE not in {1, 2}; excluded from "
            "tenure control but present on frame for reference).",
            n_unknown, n_total,
        )
    return out


# MiD haustyp -> building_type_3class label.
# Coding (MiD 2023 Codeplan B1, Haushalte, haustyp):
#   1  Ein-/Zweifamilienhaus (EFH/ZFH, freistehend/DHH/Reihenhaus) -> ein_zweifamilienhaus
#   2  Mehrfamilienhaus (3-12 Wohnungen)                            -> mehrfamilienhaus
#   3  Geschosswohnungsbau (13+ Wohnungen, grouped with MFH)        -> mehrfamilienhaus
#   4  Sonstiges / gemischte Nutzung                                -> sonstiges
#  95  nicht zuzuordnen                                             -> None/NaN (excluded;
#      resolved to 1-4 first on the member-completion path, resolve_tenure_and_building_type)
BUILDING_TYPE_3CLASS_BY_HAUSTYP = {
    1: "ein_zweifamilienhaus",
    2: "mehrfamilienhaus",
    3: "mehrfamilienhaus",
    4: "sonstiges",
    # 95 intentionally absent -> NaN in map() -> excluded from all three classes
}


def map_building_type_3class(
    households: pd.DataFrame, *, haustyp_col: str = "haustyp"
) -> pd.DataFrame:
    """Add ``building_type_3class`` (3-class Zensus Gebaeudetyp) from MiD ``haustyp``.

    Collapses the MiD 4-code building-type flag to the 3 popsim control classes:
      ein_zweifamilienhaus, mehrfamilienhaus, sonstiges.
    Code 95 (nicht zuzuordnen) yields NaN and is excluded from all three classes
    (consistent with the Tier-2 control expressions: no haustyp==95 row matches
    any building_type expression). On the member-completion path
    ``resolve_tenure_and_building_type`` has already drawn a code 1-4 for it, so no
    household is NaN there; the frame then carries ``haustyp_raw`` and this function adds
    ``building_type_imputed`` (True where the raw code is 95). Without ``haustyp_raw`` no
    flag is added.
    Missing rate is logged for transparency (no silent fallback).
    The column is absent for ENTD frames; the function then returns the frame
    unchanged.

    Parameters
    ----------
    households:
        MiD donor households frame with at least ``haustyp_col`` when available.
    haustyp_col:
        Name of the MiD building-type column (default ``haustyp``).

    Returns
    -------
    pandas.DataFrame
        A copy with ``building_type_3class`` column added if ``haustyp_col`` is present.
        Absent column -> returned unchanged (ENTD path; no column added).
    """
    import logging
    logger = logging.getLogger(__name__)

    out = households.copy()
    if haustyp_col not in out.columns:
        logger.info(
            "[popsim.attributes] map_building_type_3class: %r absent from households "
            "(ENTD path?); building_type_3class not derived.", haustyp_col,
        )
        return out

    out["building_type_3class"] = out[haustyp_col].map(BUILDING_TYPE_3CLASS_BY_HAUSTYP)
    raw_col = f"{haustyp_col}_raw"
    if raw_col in out.columns:
        out["building_type_imputed"] = out[raw_col] == HAUSTYP_NOT_ASSIGNABLE_CODE
    n_nan = int(out["building_type_3class"].isna().sum())
    n_total = len(out)
    if n_nan:
        logger.info(
            "[popsim.attributes] map_building_type_3class: %d/%d households have "
            "building_type_3class=NaN (haustyp=95 'nicht zuzuordnen'; excluded from "
            "all three building_type control classes).",
            n_nan, n_total,
        )
    return out


# MiD bildung1 (Schulabschluss zusammengefasst) -> 3-class {low, mid, high}. Codes
# confirmed vs MiD 2023 Codeplan B1, sheet Personen: 1=(noch) ohne Abschluss,
# 2=niedrig, 3=mittel, 4=hoch, 5=anderer Abschluss, 9=k.A. Only the completed
# allgemeinbildender Abschluss levels map: 2->low, 3->mid, 4->high. Code 1
# ((noch) ohne; carries ALL <15 children + current pupils -- bildung1 has no 402
# structural code), code 5 (anderer Abschluss; no Zensus pendant) and 9 (k.A.)
# -> NaN (excluded, mirrors Zensus __1 sitting outside the 3 classes).
SCHULABS_BY_BILDUNG1 = {2: "low", 3: "mid", 4: "high"}


def map_schulabschluss(persons: pd.DataFrame) -> pd.DataFrame:
    """Add a 3-class ``schulabschluss`` {low, mid, high} from MiD ``bildung1``.

    bildung1 1 ((noch) ohne Abschluss), 5 (anderer Abschluss) and 9 (k.A.) -> NaN
    (excluded from the completed-qualification universe; floated/imputed downstream).
    """
    import logging
    logger = logging.getLogger(__name__)
    out = persons.copy()
    out["schulabschluss"] = out["bildung1"].map(SCHULABS_BY_BILDUNG1)
    n_unmapped = int(out["schulabschluss"].isna().sum())
    if n_unmapped:
        logger.info(
            "[popsim.attributes] schulabschluss: %d/%d persons unmapped (k.A.) -> imputed downstream",
            n_unmapped, len(out),
        )
    return out


# MiD bildung2 (Berufs- oder Hochschulabschluss) -> 3-class {none, vocational,
# tertiary}. Codes confirmed vs MiD 2023 Codeplan B1, sheet Personen: 1=ja Berufs-
# abschluss, 2=ja Hochschulabschluss, 3=ja Berufs- UND Hochschulabschluss, 4=ja
# anderer, 5=nein, 9=k.A., 206=Proxy, 402=Kind<14. 1 -> vocational; 2 and 3 (both
# carry a Hochschulabschluss) -> tertiary; 5 -> none. Code 4 (anderer; no Zensus
# pendant -- census berufl. partitions fully into __11-13/voc, __14-17/tert, __2/none)
# and 9/206/402 (k.A./structural) -> NaN (excluded / imputed downstream).
BERUFABS_BY_BILDUNG2 = {1: "vocational", 2: "tertiary", 3: "tertiary", 5: "none"}


def map_beruflabschluss(persons: pd.DataFrame) -> pd.DataFrame:
    """Add a 3-class ``beruflabschluss`` {none, vocational, tertiary} from MiD ``bildung2``.

    bildung2 4 (anderer), 9 (k.A.) and structural 206/402 -> NaN (excluded from the
    15+ control universe / imputed downstream).
    """
    import logging
    logger = logging.getLogger(__name__)
    out = persons.copy()
    out["beruflabschluss"] = out["bildung2"].map(BERUFABS_BY_BILDUNG2)
    n_unmapped = int(out["beruflabschluss"].isna().sum())
    if n_unmapped:
        logger.info(
            "[popsim.attributes] beruflabschluss: %d/%d unmapped (k.A./structural 206/402) -> excluded/imputed",
            n_unmapped, len(out),
        )
    return out


def map_socioprofessional_class(persons: pd.DataFrame) -> pd.DataFrame:
    """Add ``socioprofessional_class`` (eqasim/INSEE CS1 1-8) from broad activity status.

    There is NO occupation variable in the standard MiD respondent table, so CS1 is
    derived from the broad activity status the synthesis DOES carry --
    ``derive_socioprofessional_class(employed, age, studies)`` from
    ``braunschweig.population.socioprofessional_class`` -- the rule the eqasim/IPF path
    applies too, so the popsim and
    IPF populations share one CS1 code space. Age is a documented coarse seniority
    proxy for the active classes (NOT measured occupation).

    Issue #167: the former ``SPC_BY_P_BKAT`` primary path mis-read MiD ``P_BKAT``
    ("Umfang der Erwerbstaetigkeit" = employment EXTENT; see
    ``EMPLOYMENT_STATUS_BY_P_BKAT``) as an occupation "Berufskategorie" crosswalk. That
    crosswalk was semantically invalid and is removed; ``P_BKAT`` no longer influences
    ``socioprofessional_class`` at all (it feeds only ``map_employment_status``).

    Args:
        persons: DataFrame with at least ``employed`` (bool) and ``age`` (int).
            ``studies`` (bool) is used if present; defaults to False.

    Returns:
        A copy of ``persons`` with the integer ``socioprofessional_class`` column added.
    """
    out = persons.copy()
    studies = out["studies"] if "studies" in out.columns else pd.Series(False, index=out.index)

    # derive_socioprofessional_class resets the index to 0-based internally, so realign
    # the returned Series to out.index before assignment to avoid a misaligned join
    # when the input has a non-default index.
    spc = derive_socioprofessional_class(out["employed"], out["age"], studies)
    out["socioprofessional_class"] = pd.Series(spc.to_numpy(), index=out.index).astype(int)
    return out
