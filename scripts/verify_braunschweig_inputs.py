"""Verify the input files required to run the Braunschweig pipeline.

Two modes over the same ``INPUTS`` catalog:

*File presence* (default) --
    ``python scripts/verify_braunschweig_inputs.py [--data-path eqasim-data/data] [--matsim]``

    Prints a checklist of expected files with status (OK/MISSING) and download
    source URLs for each missing dataset. The grouping mirrors
    the data records in ``docs/registry/data/``: federal datasets (A),
    Lower-Saxony statistical inputs (B), preprocessed ALKIS/OSM (C), and
    MATSim-only inputs (D, optional).

*Source reachability* (``--check-urls``) --
    ``python scripts/verify_braunschweig_inputs.py --check-urls``

    Checks whether the documented DOWNLOAD SOURCE URLs are still reachable, and
    touches no local data at all. This is the CI-shaped question: file presence
    cannot be asked on a runner that has no data, but "did a portal move or rename
    our source" can. See ``docs/codebase/notes/ci-data-availability-checks.md``.

*What a run needs* (from the registries and the stage graphs in ``docs/registry/``) --
    ``--config`` (the config files of the run) resolves the stages of that config and asks only for what they read;
    ``scripts/run_pipeline.sh`` and ``scripts/isolated_run.py gate`` pass it. ``--pipeline`` does the same for the full
    configuration of a workflow (``popsim_mid`` is production) from the stored graphs, without synpp. A missing file
    that is not read is ``[NOT NEEDED]``. Without an option, or if the stages cannot be resolved, everything counts
    that is not optional or that some workflow needs. Without the registries only "not optional" is left, and one
    line says so. A setting that makes a stage read another file without another stage is not covered; the stage
    itself then names the missing file.

*Routes and versions* (from the data records in ``docs/registry/data/``) --
    A missing entry names the route and the steps of its record (``distribution`` block); an entry whose record
    holds no block prints its own ``source`` text only. If the records cannot be read (no folder, no PyYAML, a broken
    record), one line says that the routes cannot be named; the check runs on and its result is unchanged.
    ``--versions`` additionally compares every present file with ``distribution.version_used.files`` of its record
    (``[SAME VERSION]``, ``[OTHER VERSION]``, ``[NO RECORDED VERSION]``). It hashes the files, which takes time for
    large ones, so it is off by default; it never changes the exit code.

What OK means for an entry: the file exists and is not zero bytes (a glob entry's required_files likewise), a
``.gz`` file starts with the gzip magic bytes, and where columns are required (``required_columns`` plus
``column_source()``) the parquet footer or the CSV header holds them and the file has at least one row. A column
source that fails (any import or attribute error) makes the entry MISSING with the reason, never OK.

Always update this file *and* the data record (``docs/registry/data/``) together when
adding or replacing pipeline inputs.
"""

import argparse
import contextlib
import io
import os
from pathlib import Path
import sys
from dataclasses import dataclass, field, replace
from typing import Callable, List, Optional, Sequence


@dataclass
class Input:
    name: str
    rel_path: str
    #: Where the file comes from, for an entry whose data record does not hold it. Empty where the record's
    #: ``distribution.steps`` say it (the checklist then prints route and steps from the record).
    source: str = ""
    notes: str = ""
    matsim_only: bool = False
    glob: bool = False
    optional: bool = False
    #: The dataset is a restricted/non-public delivery (never redistributed);
    #: a missing file is reported as [RESTRICTED] so the fix is "obtain via the
    #: usage agreement", not "download".
    restricted: bool = False
    #: The file is generated locally from raw inputs by the listed script; a
    #: missing file is reported as [GENERATED] so the fix is "run the script".
    generated: bool = False
    required_files: List[str] = field(default_factory=list)
    alt_paths: List[str] = field(default_factory=list)
    #: Files that must lie beside ``rel_path`` for the entry to be usable (a single-file entry only): a present
    #: file with one of them absent is MISSING, and the detail names the absent one(s).
    companion_files: List[str] = field(default_factory=list)
    #: Columns a parquet entry must hold (a single-file entry only). An older build of a file can lack a column that
    #: a stage only warns about; such a file is MISSING, and the detail names the absent column(s).
    #: A file without any row is MISSING too.
    required_columns: List[str] = field(default_factory=list)
    #: Extra required columns, resolved lazily when the entry is checked (so a stage module is imported only then).
    #: Checked together with ``required_columns``; if it raises, the entry is MISSING with the reason.
    column_source: Optional[Callable[[], Sequence[str]]] = None
    #: Compare the column names of the file after ``braunschweig.popsim.prepared_cells.clean_col_name`` (parquet and CSV).
    clean_names: bool = False
    #: Columns a stage reads by their exact name in the file, compared without the cleaning of ``clean_names``.
    raw_columns: List[str] = field(default_factory=list)
    #: Suffixes of columns the file must hold, one column per suffix (a CSV or parquet entry): for a file whose id
    #: column is named differently per delivery (``*_verb_zell_id``).
    required_column_suffixes: List[str] = field(default_factory=list)
    #: Members a zip file must hold, resolved lazily like ``column_source``. A present file that is no zip, or lacks
    #: one of them, is MISSING.
    zip_members: Optional[Callable[[], Sequence[str]]] = None
    #: A directory entry (``glob=True``) is OK only if it holds a non-empty file with one of these name endings.
    file_suffixes: List[str] = field(default_factory=list)


#: The request route of the three parking files that rest on sources not cleared for redistribution (data records
#: parking_zones_2026, parking_resident_districts_2026, parking_garages_2026; ADR-0140, issue #436).
RESTRICTED_PARKING_SOURCE = (
    "Not distributed in the repository (restricted source licences, data record {record}); available on request: open "
    "an issue in TUBS-IVS/eqasim-bs. Verify a received copy against the SHA-256 in the record (storage.notes); "
    "nothing to download."
)


# --------------------------------------------------------------------------- #
# Column sources of the census cell files (H1a, H1b) and the Kreis control tables (H2a-c)
#
# Lazy imports of the consuming modules (the --check-urls mode needs none of them); a failing import makes the
# entry MISSING with the reason. Which columns production reads depends on popsim switches, kept in
# production_popsim_flags(); tests/test_verify_braunschweig_inputs.py compares them with the composed config.
# A column that is computed at run time (EMPLOYED_*_agg, OWN_*_agg, HH_MINOR_*_agg, the derived building_type_*)
# is never required. Readers of the files that only diagnose (analysis.popsim_validation, control_fit_smoke,
# population_validation) are not covered: the analysis suite records a failed sub-analysis and goes on.
# --------------------------------------------------------------------------- #

#: Columns ``braunschweig.synthesis.locations.home_residuals.read_grid`` reads by their exact name in the file: a file
#: with already cleaned names would serve the popsim stage and fail there. The function names them inside its body, so
#: they cannot be imported; a test records its request and compares.
HOME_RESIDUAL_GRID_COLUMNS = (
    "Insgesamt_Wohnungen_Wohnungen_nach_Zahl_der_Raeume_100m-Gitter",
    "GITTER_ID_100m",
    "RegionalSchl\u00fcssel_ARS",
    "POP_TOTAL_100m_adj",
    "Insgesamt_Haushalte_Groesse_des_privaten_Haushalts_100m-Gitter_adj",
)

#: Key column of the Kreis control tables (``mid.kreis_controls.merge_kreis_control_tables``, parameter ``key``).
KREIS_KEY_COLUMN = "ARS_kreis"

#: The 100 m cell id: the loaders take the first column of the file (``mid.control_cells.load_control_cells``,
#: ``home_cell.load_home_signal_cells``), ``home_residuals.read_grid`` and the validation read it by this name.
CELL_ID_COLUMN = "GITTER_ID_100m"

#: Topic prefix of the census columns in each Kreis table (cleancensus naming; control_spec tier 3 and the
#: employment level of the grid use ERWERBSTAT_, SCHULABS_ and BERUFABS_ columns of exactly one table each).
_KREIS_TABLE_PREFIX = {
    "kreis_erwerbsstatus": "ERWERBSTAT_",
    "kreis_schulabschluss": "SCHULABS_",
    "kreis_berufl_abschluss": "BERUFABS_",
}


def production_popsim_flags() -> dict:
    """The popsim settings of the production run that choose which census columns are read.

    Production is ``configs/base_bs.yml`` composed with ``configs/overlays/test_100pct.yml``. A toggle of a KREIS
    attribute control that is not listed here is unset in that config and takes its code default
    (``config_keys._KREIS_CONTROL_DEFAULT``), as in the stage. The donor source is the stage default ``"mid"``.
    """
    add_repo_root_to_path()
    from braunschweig.popsim.stage import config_keys as ck

    return {
        ck.KEY_CONTROLS_SOURCE: "catalog",
        ck.KEY_CONTROL_TIERS: "tier0,tier1,tier2,tier3",
        ck.KEY_EMPLOYMENT_GRID: "on",
        ck.KEY_OWNERSHIP_GRID: "on",
        ck.KEY_FINE_TEEN_AGE_BANDS: "on",
        ck.KEY_FAMILY_CONTROLS: "minor_child_1km",
        ck.KEY_BUILDING_TYPE_CONTROL: "surroundings",
        ck.KEY_KREIS_BATCH_APPORTIONMENT: "universe",
        ck.KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS: False,
        ck.KEY_SCHOOL_AGE: True,
        ck.KEY_PRIVATE_HOUSEHOLDS_ONLY: True,
        ck.KEY_PLACEMENT_INCOME: True,
        ck.KEY_INCOME_TILT: True,
        ck.KEY_PT_TICKET_KREIS_CONTROL: "on",
        ck.KEY_PT_TICKET_NEVER_GROUP: "on",
        ck.KEY_WORK_BY_EMPLOYMENT_CONTROL: "on",
        ck.KEY_WORK_PARTICIPATION_CONTROL: "off",
        ck.KEY_OWN_WORK_BY_STATUS_CONTROL: "on",
        ck.KEY_WORK_TIME_CLASS_CONTROL: "on",
        ck.KEY_EDUCATION_BY_AGE_CONTROL: "on",
        ck.KEY_EDUCATION_PARTICIPATION_CONTROL: "off",
        ck.KEY_STUDENT_EDUCATION_CONTROL: "on",
        ck.KEY_STUDENT_WORK_LEG_CONTROL: "on",
        ck.KEY_STUDENT_SEASON_TICKET_CONTROL: "on",
        ck.KEY_STUDENT_EDUCATION_ROLE_SPLIT: True,
        ck.KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT: True,
        ck.KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES: True,
    }


class _PopsimFlags:
    """``context.config(key)`` of the stage helpers, answered from ``flags``, else by the toggle's code default.

    An unknown key raises, so a setting the helpers start to read shows as a MISSING entry, never as a guess.
    """

    def __init__(self, flags: dict):
        from braunschweig.popsim.stage import config_keys as ck

        self._values = {ck._KREIS_CONTROL_TOGGLE_KEY[name]: default
                        for name, default in ck._KREIS_CONTROL_DEFAULT.items()}
        self._values.update(flags)

    def config(self, key):
        if key not in self._values:
            raise KeyError(f"popsim setting {key!r} is not among production_popsim_flags() of the preflight")
        return self._values[key]


def census_cell_columns(flags: Optional[dict] = None) -> List[str]:
    """Cleaned names of the columns production reads from the prepared 100 m cell file (H1a).

    The union of what ``popsim.stage._resolve_cell_load_columns`` requests with the production arguments and what
    the other readers take from the file: ``mid.control_cells._EXTRA_CELL_COLUMNS``, the home matching signals,
    the residual-correction grid, the cell id. The income-tilt columns count only while the tilt is effective
    (placement_income overrides it). ``flags`` replaces ``production_popsim_flags()`` (tests).
    """
    add_repo_root_to_path()
    from braunschweig.popsim import control_spec, employment_grid, ownership_grid, private_households, school_age
    from braunschweig.popsim.mid import control_cells
    from braunschweig.popsim.stage import _tenure_control_active, controls_builder, tilt_columns
    from braunschweig.popsim.stage import config_keys as ck
    from braunschweig.popsim.stage.source_resolution import active_kreis_entries
    from braunschweig.synthesis.locations import cell_building_signals

    flags = production_popsim_flags() if flags is None else flags
    source = "mid"
    controls_source = flags[ck.KEY_CONTROLS_SOURCE]
    tiers = tuple(tier.strip() for tier in flags[ck.KEY_CONTROL_TIERS].split(",") if tier.strip())
    active = active_kreis_entries(_PopsimFlags(flags), source)

    columns = list(controls_builder.build_source_columns(
        controls_source=controls_source, seed=source, tiers=tiers,
        fine_teen_age_bands=flags[ck.KEY_FINE_TEEN_AGE_BANDS] == "on", family_controls=flags[ck.KEY_FAMILY_CONTROLS],
        building_type_control=flags[ck.KEY_BUILDING_TYPE_CONTROL]))
    if flags[ck.KEY_BUILDING_TYPE_CONTROL] != ck.BUILDING_TYPE_CONTROL_DEFAULT:
        columns += controls_builder.surroundings_source_columns()
    if flags[ck.KEY_EMPLOYMENT_GRID] == "on":
        # the grid sums single-year ages from MIN_EMPLOYMENT_AGE up; the loader skips an absent year without a word
        columns += [f"{sex}_AGE_{year}" for sex in "MF"
                    for year in range(employment_grid.MIN_EMPLOYMENT_AGE, controls_builder.SINGLE_YEAR_MAX_AGE + 1)]
    if flags[ck.KEY_OWNERSHIP_GRID] == "on":
        columns += ownership_grid.DWELLING_INPUT_COLUMNS
    columns += controls_builder.universe_age_census_columns(active)
    if flags[ck.KEY_KREIS_BATCH_APPORTIONMENT] == "universe":
        tier3 = [c for c in control_spec.tier3_controls() if c.expression_for(source) is not None]
        names = list(controls_builder._kreis_controls_map(tier3))
        if flags[ck.KEY_SCHOOL_AGE]:
            names += list(controls_builder._kreis_controls_map(school_age.controls()))
        years = sorted({
            year for lower, upper in controls_builder.apportion_universes(active, names)
            for year in range(int(lower), (controls_builder.SINGLE_YEAR_MAX_AGE if upper is None else int(upper)) + 1)})
        columns += [f"{sex}_AGE_{year}" for sex in "MF" for year in years]
    if flags[ck.KEY_TENURE_OWNER_LIMITED_TO_DWELLINGS] and _tenure_control_active(controls_source, source, tiers):
        columns.append(control_spec.OWNER_QUOTE_DWELLING_COLUMN)
    if flags[ck.KEY_PRIVATE_HOUSEHOLDS_ONLY]:
        columns.append(private_households.OUTSIDE_COLUMN)
    if flags[ck.KEY_INCOME_TILT] and not flags[ck.KEY_PLACEMENT_INCOME]:
        columns += [tilt_columns._TILT_RENT_COL, tilt_columns._TILT_QUOTE_COL, tilt_columns._TILT_HH_COL]
    columns += [*control_cells._EXTRA_CELL_COLUMNS, *cell_building_signals.HOME_SIGNAL_COLUMNS, CELL_ID_COLUMN]
    return list(dict.fromkeys(columns))


def minor_child_square_columns() -> List[str]:
    """Cleaned names of the columns of the 1 km square file that ``stage._add_minor_child_targets`` reads (H1b)."""
    add_repo_root_to_path()
    from braunschweig.popsim import minor_child_targets
    from braunschweig.popsim.stage import config_keys as ck

    if production_popsim_flags()[ck.KEY_FAMILY_CONTROLS] != "minor_child_1km":
        return []
    return list(minor_child_targets.SQUARE_COLUMNS)


def kreis_table_columns(table: str, *, annual: bool = False) -> List[str]:
    """Columns production reads from one cleancensus Kreis table (H2a-c): the Kreis key and its topic's sources.

    The sources are the census columns of the tier-3 controls (``control_spec.tier3_controls``), plus, for the
    employment table while the employment grid is on, the per-sex employed level the grid is rescaled to.
    A source of a topic prefix that no table owns raises: the assignment would otherwise drop it silently.
    """
    add_repo_root_to_path()
    from braunschweig.popsim import control_spec, employment_grid, school_age
    from braunschweig.popsim.mid import kreis_controls
    from braunschweig.popsim.stage import config_keys as ck

    stems = [name[: -len(".parquet")] for name in kreis_controls._KREIS_CONTROL_FILES]
    if sorted(stems) != sorted(_KREIS_TABLE_PREFIX):
        raise ValueError(f"the Kreis control files are {stems}, the preflight knows {sorted(_KREIS_TABLE_PREFIX)}")
    flags = production_popsim_flags()
    tiers = flags[ck.KEY_CONTROL_TIERS].split(",")
    sources = [column for control in (control_spec.tier3_controls() if "tier3" in tiers else [])
               if control.expression_for("mid") is not None for column in control.census_source]
    unowned = [c for c in sources if not c.startswith(tuple(_KREIS_TABLE_PREFIX.values()))]
    if unowned:
        raise ValueError(f"tier-3 census column(s) {unowned} belong to no known Kreis table")
    columns = [KREIS_KEY_COLUMN, *(c for c in sources if c.startswith(_KREIS_TABLE_PREFIX[table]))]
    if table == "kreis_erwerbsstatus" and flags[ck.KEY_EMPLOYMENT_GRID] == "on":
        columns += [level_column for _sex, level_column in employment_grid._SEX]
    if annual and table == "kreis_erwerbsstatus":
        columns.append("annual_target_year")
        columns.extend(f"annual_share_{sex}_{band}" for sex, _ in employment_grid._SEX
                       for band, _, _ in employment_grid.AGE_GROUPS)
    if annual and table == "kreis_schulabschluss":
        columns.extend(control.name for control in school_age.controls())
    return list(dict.fromkeys(columns))


# --------------------------------------------------------------------------- #
# Column sources of the raw MiD 2023 delivery (H3a-c)
#
# The constants of the readers are imported; a column a reader names only inside a function is listed here with the
# reader. A test records and compares the request of home_targets.read_answers only: whoever adds a raw MiD column to
# another reader adds it here too. A column is
# required only while the production switch that makes a stage read it is on (production_mid_flags()); a column that
# the loader renames or derives after reading is not a raw column and never required. Columns that the readers load
# only "when present" (M_HOFF in the donor stage) are not required, except where a stage reads them by name
# (home_targets.read_answers). bildung1 and bildung2 follow the tier-3 control flag (control_tiers).
# --------------------------------------------------------------------------- #

def production_mid_flags() -> dict:
    """The switches of the production run (``configs/base_bs.yml`` composed with ``configs/overlays/test_100pct.yml``)
    that choose which raw MiD columns are read. A key that is unset in that config takes its code default, listed in
    ``mid_flags_at_code_default()``; tests compare both with the composed config."""
    add_repo_root_to_path()
    from braunschweig.popsim.stage import config_keys as ck

    return {
        ck.KEY_DIARY_PLAN_MATCH: True,
        ck.KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES: True,
        ck.KEY_MID_PASSENGER_AVAILABILITY: True,
        ck.KEY_HOUSEHOLD_DRIVER_PREFERENCE: False,
        ck.KEY_KEEP_OVERNIGHT_OPEN_ENDS: True,
        ck.KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY: True,
        ck.KEY_SECONDARY_DISTANCE_REGION_FACTORS: True,
        "secondary_shop_daily_split": True,
        "commute_day_state_enabled": True,
        "commute_day_home_habits_enabled": True,
        "commute_day_prefer_day_profile": True,
        "braunschweig.regular_locations.enabled": True,
        "braunschweig.regular_locations.fixed_workplace_source": "mid",
        "cordon_enabled": True,
        **{key: True for key in ck.MID_LEG_REPAIR_SWITCHES},
        # unset in the config: the code default
        **mid_flags_at_code_default(),
    }


def mid_flags_at_code_default() -> dict:
    """The switches of ``production_mid_flags`` that the production config leaves unset, with their code default."""
    add_repo_root_to_path()
    from braunschweig.popsim.stage import config_keys as ck

    return {ck.KEY_DONOR_MATCH_EDUCATION_ROLE: ck.DEFAULT_DONOR_MATCH_EDUCATION_ROLE}


def mid_household_columns() -> List[str]:
    """Columns of ``MiD2023_Haushalte.csv`` (H3a)."""
    add_repo_root_to_path()
    from braunschweig.popsim.mid import donor

    flags = production_mid_flags()
    columns = list(donor.MID_HOUSEHOLD_ATTR_COLS)
    if flags["cordon_enabled"]:
        # data.hts.mid_donor (in-commuter donor of the cordon stages): household income inputs and the member ages
        from braunschweig.data.hts import mid_donor
        columns += mid_donor.DONOR_HOUSEHOLD_INCOME_COLUMNS
    return list(dict.fromkeys(columns))


def mid_person_columns() -> List[str]:
    """Columns of ``MiD2023_Personen.csv`` (H3b)."""
    add_repo_root_to_path()
    from braunschweig.popsim.mid import donor
    from braunschweig.popsim.stage import config_keys as ck
    from braunschweig.synthesis.commute_day import home_office_donors_stage as donors_stage
    from braunschweig.synthesis.regular_locations import fixed_workplace

    flags = production_mid_flags()
    columns = list(donor.MID_PERSON_ATTR_COLS)
    tiers = production_popsim_flags()[ck.KEY_CONTROL_TIERS].split(",")
    if "tier3" in tiers:
        columns += ["bildung1", "bildung2"]  # control_spec._TIER3_ENTRIES evaluate them on the seed persons
    if flags[ck.KEY_MID_PASSENGER_AVAILABILITY]:
        columns.append("P_VAUTO")  # donor.load_mid_attributes raises without it
    if flags[ck.KEY_HOUSEHOLD_DRIVER_PREFERENCE]:
        columns += ["P_NUTZ_AUTO", "P_FS_PKW"]
    if flags[ck.KEY_DIARY_PLAN_MATCH]:
        columns.append("mobil")  # completed_donor: required whenever the diary plan match runs
        if flags[ck.KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES]:
            columns.append("feiertag")
    if flags[ck.KEY_KEEP_OVERNIGHT_OPEN_ENDS]:
        columns.append("P_STREISE")  # overnight_open_end.load_overnight_answers
    if flags["commute_day_state_enabled"]:
        active = {"exclude_no_diary": flags[ck.KEY_DIARY_PLAN_MATCH],
                  "exclude_holidays": flags[ck.KEY_DIARY_PLAN_MATCH] and flags[ck.KEY_EXCLUDE_HOLIDAY_PLAN_SOURCES]}
        columns += donors_stage.PERSON_REQUIRED_COLUMNS
        columns += [c for name, needed in donors_stage.DONOR_FILTER_REQUIRED_COLUMNS if active.get(name) for c in needed]
        # synthesis.commute_day.home_targets.read_answers names its columns inside the function
        columns += ["P_ARB_ENTF", "arbwo", "M_HOFF", "P_STARB1", "starb2"]
        if flags["commute_day_home_habits_enabled"]:
            columns.append("hoff1_diff")
        if flags["commute_day_prefer_day_profile"]:
            columns += ["ST_WOTAG", "P_BKAT"]
    if flags["braunschweig.regular_locations.enabled"] and \
            flags["braunschweig.regular_locations.fixed_workplace_source"] == "mid":
        columns += fixed_workplace.MID_PERSON_COLUMNS
    return list(dict.fromkeys(columns))


def mid_wege_columns() -> List[str]:
    """Columns of ``MiD2023_Wege.csv`` (H3c)."""
    add_repo_root_to_path()
    from braunschweig.popsim import distance_distributions
    from braunschweig.popsim.mid import donor
    from braunschweig.popsim.stage import config_keys as ck

    flags = production_mid_flags()
    columns = list(donor.MID_WEGE_REQUIRED_COLS) + list(distance_distributions.REQUIRED_COLUMNS)
    if any(flags[key] for key in ck.MID_LEG_REPAIR_SWITCHES):
        columns += ["MODE", "W_SO2"]  # mid.leg_repairs._require and the repairs' own reads
    if flags[ck.KEY_DONOR_MATCH_EDUCATION_ROLE]:
        columns += ["P_TAET", "pkw_fmf"]  # popsim.trips: diary compatibility (education role, private-car driver)
    if flags["commute_day_state_enabled"]:
        columns.append("wegkm")  # home_office_donors_stage.WEGE_COLUMNS
    if flags[ck.KEY_SECONDARY_MID_WEEKDAY_LEGS_ONLY]:
        columns.append("kernwo")  # popsim.trips._weekday_and_rbw_masks
    if flags[ck.KEY_SECONDARY_DISTANCE_REGION_FACTORS]:
        columns.append(distance_distributions.REGION_TYPE_COLUMN)
    if flags["secondary_shop_daily_split"]:
        columns.append("W_ZWD")  # secondary_chainsolvers.deciders indexes it for the shop subtype estimate
    return list(dict.fromkeys(columns))


INPUTS: List[Input] = [
    Input(
        name="B10w MiD external employee reporting-day reference",
        rel_path="braunschweig/mid/mid2023_external_worker_days.csv",
        source="Versioned aggregate derived with scripts/extract_external_worker_days.py.",
    ),
    # --- A: Federal / shared datasets -------------------------------------
    Input(
        name="A1  VG250-EW administrative boundaries",
        rel_path="germany/vg250-ew_12-31.utm32s.gpkg.ebenen.zip",
        source="https://gdz.bkg.bund.de/index.php/default/digitale-geodaten/verwaltungsgebiete/verwaltungsgebiete-1-250-000-mit-einwohnerzahlen-stand-31-12-vg250-ew-31-12.html",
        notes="dl-de/by-2-0 (BKG). Required for VG250 zones and landuse clipping.",
    ),
    Input(
        name="A2  KBA Fahrerlaubnisbestand FE4 2024",
        rel_path="germany/fe4_2024.xlsx",
        source="https://www.kba.de/DE/Statistik/Kraftfahrer/Fahrerlaubnisse/Fahrerlaubnisbestand/fahrerlaubnisbestand_node.html",
        notes="Sheets FE4.2 / FE4.3 / FE4.4 - Niedersachsen filter applied in code.",
    ),
    *[
        Input(
            name=f"A3  ENTD 2008 - {fname}",
            rel_path=f"entd_2008/{fname}",
            source="https://www.statistiques.developpement-durable.gouv.fr/enquete-nationale-transports-et-deplacements-entd-2008",
            notes="French HTS reused as travel-pattern donor (shared with Bavaria).",
        )
        for fname in (
            "Q_individu.csv",
            "Q_tcm_individu.csv",
            "Q_menage.csv",
            "Q_tcm_menage_0.csv",
            "K_deploc.csv",
        )
    ],

    # --- B: Lower-Saxony statistical inputs (synthesis.output) ------------
    Input(
        name="B1  DESTATIS 12411-0018 population (Kreis x sex x age class)",
        rel_path="braunschweig/12411-0018_de.csv",
        source="https://www-genesis.destatis.de/genesis/online?operation=statistic&code=12411",
        notes="dl-de/by-2-0. Read by braunschweig.data.census.population (braunschweig.destatis_population_path).",
    ),
    Input(
        name="B1b urbistat Gemeinde-level population shares (CSV)",
        rel_path="braunschweig/urbistat_age_gemeinden.csv",
        source="https://urbistat.com (Gemeinde-level age scrape, 11 classes; project archive).",
        notes="Read via braunschweig.urbistat_gemeinden_path. Provides Gemeinde-level shares disaggregating B1.",
        restricted=True,
    ),
    Input(
        name="B2  GENESIS 13111-06-02-4 employees by residence",
        rel_path="braunschweig/13111-06-02-4.xlsx",
        source="https://www.regionalstatistik.de/genesis/online?operation=statistic&code=13111",
        notes="Wohnort x age x sex. Read via braunschweig.employment_path.",
    ),
    Input(
        name="B3  GENESIS 13111-01-03-5 employees at workplace (Gemeinde)",
        rel_path="braunschweig/13111-01-03-5.xlsx",
        source="https://www.regionalstatistik.de/genesis/online?operation=statistic&code=13111",
        notes="SvB Arbeitsort, Gemeindeebene. Read via braunschweig.employees_path.",
    ),
    Input(
        name="B4  BA Beschaeftigungsstatistik gemband-dlk",
        rel_path="braunschweig/gemband-dlk-0-202506-xlsx.xlsx",
        source="https://statistik.arbeitsagentur.de (Beschaeftigung -> sozialversicherungspflichtig -> Gemeindeband)",
        notes="Employees by Wirtschaftsabteilung x Gemeinde. Read via braunschweig.employment_gemband_path.",
    ),
    Input(
        name="B5a BA Pendleratlas - Einpendler, all German Kreise (CSV)",
        rel_path="braunschweig/statistik_pendler_2026042493412.csv",
        source="https://statistik.arbeitsagentur.de/SiteGlobals/Forms/Suche/Einzelheftsuche_Formular.html?topic_f=beschaeftigung-sozbe-krpend",
        notes="Request for ALL German Kreise (ADR-0287). Read via braunschweig.pendler_ein_path. Filename contains export timestamp - rename in config if re-exported.",
    ),
    Input(
        name="B5b BA Pendleratlas - Auspendler, all German Kreise (CSV)",
        rel_path="braunschweig/statistik_pendler_2026042493430.csv",
        source="https://statistik.arbeitsagentur.de/SiteGlobals/Forms/Suche/Einzelheftsuche_Formular.html?topic_f=beschaeftigung-sozbe-krpend",
        notes="Request for ALL German Kreise (ADR-0287). Read via braunschweig.pendler_aus_path.",
    ),
    # B6 removed: braunschweig.work_flow_path is dead config on the BS DAG
    # (the upstream eqasim census-employees stage is replaced by braunschweig.data.census.employees).
    Input(
        name="B7  Zensus 2022 households 5000H-2001 flat-CSV",
        rel_path="braunschweig/5000H-2001_de_flat.csv",
        source="https://ergebnisse.zensus2022.de (Tabelle 5000H-2001, Flat-File)",
        notes="dl-de/by-2-0. Required by household_size / households_size_age / households_type stages.",
    ),
    # B38 and B39: read by the stages of the simple IPF workflow only (data records zensus2022_age_sex_size and
    # zensus2022_households_type: required for pipeline simple_ipf_open, not needed by the production popsim run), so
    # a missing file is listed as optional here and never blocks a production launch.
    Input(
        name="B38 Zensus 2022 1000A-3082 persons by age, sex and household size (simple IPF workflow)",
        rel_path="braunschweig/1000A-3082_de_flat.zip",
        source="https://ergebnisse.zensus2022.de (Tabelle 1000A-3082, Flat-File)",
        notes="dl-de/by-2-0. Read by braunschweig.data.census.households_size_age (config key "
              "braunschweig.households_size_age_path); the stage raises without it. Needed only by the simple IPF "
              "workflow (joint age x household-size margin, Gemeinde shares), not by the production popsim run.",
        optional=True,
    ),
    Input(
        name="B39 Zensus 2022 1000A-2081 persons by household size and type (simple IPF workflow)",
        rel_path="braunschweig/1000A-2081_de_flat.zip",
        source="https://ergebnisse.zensus2022.de (Tabelle 1000A-2081, Flat-File)",
        notes="dl-de/by-2-0. Read by braunschweig.data.census.households_type (config key "
              "braunschweig.households_type_path); the stage raises without it. Needed only by the simple IPF "
              "workflow (household-size margin, incl. the small README example) and the population validation, "
              "not by the production popsim run.",
        optional=True,
    ),
    Input(
        name="B8  BBSR INKAR household income (E_Haushaltseinkommen.xls)",
        rel_path="braunschweig/E_Haushaltseinkommen.xls",
        source="https://www.inkar.de (Indikatorenexport)",
        notes="dl-de/by-2-0. Read via braunschweig.inkar_household_income_path.",
    ),
    Input(
        name="B9  BBSR INKAR full panel (optional)",
        rel_path="braunschweig",
        source="https://www.inkar.de",
        notes="Optional: E_Bevoelkerungsdichte.xls, E_Arbeitslosenquote.xls, E_HochschulabsolventenQuote.xls, E_AerzteJeEinwohner.xls (used by braunschweig.data.inkar.full_panel).",
        glob=True,
        optional=True,
        required_files=[
            "E_Bevoelkerungsdichte.xls",
            "E_Arbeitslosenquote.xls",
            "E_HochschulabsolventenQuote.xls",
            "E_AerzteJeEinwohner.xls",
        ],
    ),
    Input(
        name="B10 MiD 2023 Grossraum Braunschweig (infas 7555 PDF)",
        rel_path="braunschweig/Ergebnistabellen_MiD2023_Version2_infas_7555_Gro\u00dfraum_Braunschweig.pdf",
        source="infas mobility report - provided by ZGB / BMDV (non-commercial).",
        notes="Source for BS commute-distance CDFs (P13). Process with scripts/extract_mid_tables.py.",
        optional=True,
        restricted=True,
    ),
    Input(
        name="B10a MiD 2023 extracted CSVs (P9 / P12_1 / P13 / P17_1)",
        rel_path="braunschweig/mid",
        source="Generated locally by scripts/extract_mid_tables.py from B10.",
        notes="Required by braunschweig.data.mid.references and synthesis.spatial.commute_distance.",
        generated=True,
        glob=True,
        required_files=[
            "mid2023_P9.csv",
            "mid2023_P12_1.csv",
            "mid2023_P13.csv",
            "mid2023_P17_1.csv",
        ],
    ),
    Input(
        name="B10b Regional MiD 2023 work and home-office margins (offline audit)",
        rel_path="braunschweig/mid/mid2023_regional_home_office.csv",
        source="Committed regional MiD V2 aggregate (mid2023_regional_home_office.yml).",
        notes="Used only by scripts/audit_home_office.py for the reporting-day comparison.",
        optional=True,
    ),
    Input(
        name="B11 BMV RegioStaR-7 reference (auto-download)",
        rel_path="regiostar/regiostar_referenzdateien_2024.xlsx",
        source="https://mobilithek.info/mdp-api/files/aux/689522949364838400/2024%20RegioStaR-Referenzdateien_Mobilthek.xlsx (run python scripts/download_regiostar.py)",
        notes="dl-de/by-2-0 (BMV).",
    ),
    Input(
        name="B12 Zensus 2022 100 m grid parquet (auto-download)",
        rel_path="zensus_grid",
        source="https://github.com/JsLth/z22data (run python scripts/download_zensus_grid.py)",
        notes="dl-de/by-2-0. Provides population_100m.parquet and grid_100m.parquet.",
        glob=True,
        required_files=["population_100m.parquet", "grid_100m.parquet"],
        optional=True,
    ),
    Input(
        name="B13 Zensus 2022 employed by age x sex per Kreis (employment-grid age shape)",
        generated=True,
        rel_path="braunschweig/popsim/zensus2022_employed_by_age_kreis.csv",
        source="Run python scripts/extract_zensus2022_employed_by_age.py --regionaltabelle "
               "<Regionaltabelle_Bildung_Erwerbstaetigkeit.xlsx> --out <this path> (raw input: the "
               "Zensus 2022 Regionaltabelle 'Bildung und Erwerbstaetigkeit' from https://www.zensus2022.de; "
               "the cleancensus repo keeps a copy under data/raw/regionaltabellen/)",
        notes="dl-de/by-2-0 (Statistische Aemter). Read by the popsim employment grid "
              "(ADR-0137) while employment_grid_age_shape_source is zensus2022_kreis_by_sex.",
    ),
    Input(
        name="B14 LSN university students per institution and site commune (K3100101)",
        generated=True,
        rel_path="braunschweig/schools/lsn_university_sites.csv",
        source="Run python scripts/seed_lsn_university_sites.py (values pinned in SITE_ROWS, "
               "hand-read from LSN-Online table K3100101); it writes this file (WS 2025/26) and "
               "braunschweig/schools/lsn_university_sites_ws2022_23.csv (WS 2022/23, census year)",
        notes="dl-de/by-2-0 (LSN). Student in-commuter site table of #140 (two files, one per semester); "
              "not read by a stage yet. "
              "nds_hochschulen.csv stays the file the OFF path reads.",
        optional=True,
    ),

    Input(
        name="B15 Zensus 2022 pupils and students without paid work, age 20-29, per Kreis/Land/Germany",
        generated=True,
        rel_path="braunschweig/popsim/zensus2022_students_20_29_kreis.csv",
        source="Run python scripts/extract_zensus2022_students_by_age.py --source-dir <folder with the "
               "four 2000S-2001 JSON files> --out <this path> (raw input: Zensus 2022 table 2000S-2001 "
               "from https://ergebnisse.zensus2022.de, the three region levels plus the structure file)",
        notes="dl-de/by-2-0 (Statistische Aemter). Student in-commuter reference of #140 (a pattern, "
              "not a level); not read by a stage yet.",
        optional=True,
    ),
    Input(
        name="B16 Kita site supplements (researched nursery establishments of three LSN units)",
        rel_path="braunschweig/schools/kita_site_supplements.csv",
        source="Committed with the repository (docs/registry/data/kita_site_supplements.yml); nothing to "
               "download. Sources per row: kita_site_supplements_sources.csv in the same folder.",
        notes="Facts from public municipal and operator web pages (retrieved 2026-12-10). Read by "
              "braunschweig.data.schools.kita_facilities (config key kita_site_supplements_path); the "
              "stage raises if it is missing.",
    ),
    Input(
        name="B16a Kita capacity evidence (provider limits and establishment groups)",
        rel_path="braunschweig/schools/kita_capacity_evidence.csv",
        source="Committed with the repository. See docs/registry/data/kita_capacity_evidence.yml.",
        notes="Used by kita_facilities with kita_service_areas and kita_capacity_limits.",
    ),
    Input(
        name="B16b Kita planning places per group (Braunschweig)",
        rel_path="braunschweig/schools/kita_group_sizes.csv",
        source="Committed with the repository. See docs/registry/data/kita_group_sizes.yml.",
        notes="Used by kita_facilities for group estimates when capacity limits are active.",
    ),
    Input(
        name="B17 SrV 2023 escort split between primary and other schools (committed)",
        rel_path="braunschweig/srv/srv2023_escort_school_level_shares.csv",
        source=(
            "Committed with the repository (docs/registry/data/srv2023_escort_school_level_shares.yml); "
            "regenerate with python scripts/derive_escort_location_weights.py from the local SrV Wege file."
        ),
        notes=(
            "Config key secondary_escort_school_level_shares_path. Read by "
            "braunschweig.synthesis.locations.secondary_candidates while escort_purpose is on, the education "
            "escort comes from the facilities and a school escort can be drawn (issue #748)."
        ),
    ),
    Input(
        name="B18 Adult learning venues (reduced table of adult education teaching places)",
        rel_path="braunschweig/adult_education/adult_education_venues.csv",
        source="Committed with the repository (docs/registry/data/adult_education_venues.yml); nothing to "
               "download. Sources per row: adult_education_venue_sources.csv in the same folder.",
        notes="ODbL 1.0 for OSM-based points; other rows are facts from cited operator pages. Read by "
              "braunschweig.data.schools.adult_learning_venues (config key education_adult_venues_path); the "
              "stage raises if it is missing while education_adult_venues_enabled is true.",
    ),
    Input(
        name="B19 SrV 2023 destination shares of secondary activities (committed)",
        rel_path="braunschweig/srv/srv2023_secondary_destination_shares.csv",
        source=(
            "Committed with the repository (docs/registry/data/srv2023_secondary_destination_shares.yml); "
            "regenerate with python scripts/extract_srv_secondary_destinations.py from the local SrV raw files."
        ),
        notes=(
            "Observed target of the per-group distance weights of the secondary destination scorer (issue #748); "
            "read by the scorer calibration, not by a pipeline stage. The district block of residents of "
            "Braunschweig is written beside it by the same run."
        ),
        optional=True,
        companion_files=["srv2023_secondary_district_shares_braunschweig.csv"],
    ),

    Input(
        name="B20 MiD 2023 engine power for weak HSN/TSN matches",
        rel_path="braunschweig/kba/derived/mid2023_power.csv",
        source="Run python scripts/build_mid_power.py --mid-path <MiD B1 CSV directory> locally.",
        notes="Required for the production household fleet when power conditioning and HSN/TSN are enabled.",
        generated=True,
    ),

    Input(
        name="B21 Regional MiD residential parking and charging margins",
        rel_path="braunschweig/kba/derived/mid2023_regional_parking_charging.csv",
        source="Committed regional MiD V2 aggregate (mid2023_regional_parking_charging.yml).",
        notes="Required when household parking and regional margins are enabled.",
        optional=True,
    ),

    Input(
        name="B22 Regional MiD district parking and vehicle holders (A8 and A6)",
        rel_path="braunschweig/kba/derived/mid2023_regional_district_cars.csv",
        source="Committed published MiD 2023 aggregate (mid2023_regional_district_cars.yml).",
        notes="Required when regional district parking and household parking are enabled.",
        optional=True,
    ),

    Input(
        name="B23 Regional and national MiD engine power contrast (A7.2)",
        rel_path="braunschweig/kba/derived/mid2023_regional_power.csv",
        source="Committed published MiD 2023 aggregate (mid2023_regional_power.yml).",
        notes="Required when regional power conditioning and HSN/TSN matching are enabled.",
        optional=True,
    ),

    Input(
        name="B24 Plug-in catalogue power examples",
        rel_path="braunschweig/kba/derived/plug_in_power_examples.csv",
        source="Committed catalogue references with per-variant URLs (plug_in_power_examples.yml).",
        notes="Required for strict HSN/TSN matching, independent of survey power conditioning.",
        optional=True,
    ),

    Input(
        name="B25 KBA type-code stock and periods with MiD age-specific power classes",
        rel_path="braunschweig/kba/derived/fleet_variant_power.json",
        source="Run python scripts/build_fleet_variant_power.py --mid-path PATH --fz6 XLSX --sv42 PDF.",
        notes="Legacy age-specific strict matches when fleet_model_age_matching_enabled is off.",
        optional=True,
    ),

    Input(
        name="B26 Age-compatible model choice with KBA fuel codes and reviewed periods",
        rel_path="braunschweig/kba/derived/fleet_model_age.json",
        source="Run python scripts/build_fleet_variant_power.py --mid-path PATH --fz6 XLSX --sv42 PDF.",
        notes="Replaces B25 when fleet_model_age_matching_enabled is on. "
              "Rebuild older files to include the drive and age margins.",
    ),

    Input(
        name="B27 Additional electric and hybrid catalogue power examples",
        rel_path="braunschweig/kba/derived/plug_in_power_supplement.csv",
        source="Committed catalogue references with per-variant URLs (plug_in_power_supplement.yml).",
        notes="Extends B24 only for age-compatible model choice.",
        optional=True,
    ),

    Input(
        name="B28 Local ADAC offering dates and system power by rated type key",
        rel_path="braunschweig/kba/derived/adac_catalogue.json",
        source="Run python scripts/build_adac_catalogue.py using the public source list.",
        notes="Required when fleet_adac_catalogue_enabled and age-aware model matching are active.",
    ),

    Input(
        name="B29 KBA fuel and emission codes by type key and rated power",
        rel_path="braunschweig/kba/derived/fleet_emissions.json",
        source="Run python scripts/build_fleet_emissions.py with the reviewed KBA SV 2.2.1 and SV 1 PDFs.",
        notes="Required when fleet_kba_emissions_enabled and age-aware model matching are active.",
    ),

    Input(
        name="B30 Home-Gemeinde weights of external employees (Pendlerrechnung 2024)",
        rel_path="braunschweig/pendler/incommuter_origin_weights_2024.csv",
        source="Committed with the repository. See docs/registry/data/incommuter_origin_weights.yml; regenerate "
               "with python scripts/build_incommuter_origin_weights.py.",
        notes="dl-de/by-2-0 (Statistische Aemter der Laender), shares only. Read by braunschweig.synthesis.incommuters "
              "while braunschweig.incommuters.home_by_workplace_distance_enabled is on; the stage raises if it is "
              "missing or was built for another ring width.",
    ),
    Input(
        name="B31 SrV 2023 share of commuters working outside the study region (committed)",
        rel_path="braunschweig/srv/srv2023_outbound_commute_share_by_kreis.csv",
        source=(
            "Committed with the repository (docs/registry/data/srv2023_outbound_commute_share.yml); "
            "regenerate with python scripts/extract_srv_outbound_commute_share.py from the local SrV raw files."
        ),
        notes=(
            "Measured survey aggregate for the comparison with the register and the model (issues #357, #245); "
            "read by no pipeline stage."
        ),
        optional=True,
    ),
    Input(
        name="B32 SrV 2023 school distances by RegioStaR-7 municipality type (committed)",
        rel_path="braunschweig/srv/srv2023_education_distance_by_municipality_type.csv",
        source=(
            "Committed with the repository (docs/registry/data/srv2023_education_distance_by_municipality_type.yml); "
            "regenerate with python scripts/extract_srv_education_distance_by_municipality_type.py from the local "
            "SrV raw files."
        ),
        notes=(
            "Measured survey aggregate with the support of each cell (issue #279); read by no pipeline stage."
        ),
        optional=True,
    ),

    Input(
        name="B33 Household cars per district by drive type and by Euro class",
        rel_path="braunschweig/kba/derived/kba_kreis_fuel_household.csv",
        source="Committed with the repository (docs/registry/data/kba_household_fleet_margins.yml); regenerate with "
               "python scripts/build_household_fleet_margins.py (committed inputs only).",
        notes="Required when fleet_household_margins_enabled is on (ADR-0290): the fleet stage and the in-commuter "
              "stage raise if one of the two household tables is missing. The two private tables are required with "
              "fleet_holder_first_enabled (ADR-0303).",
        optional=True,
        companion_files=["kba_kreis_euro_household.csv", "kba_kreis_fuel_private.csv", "kba_kreis_euro_private.csv"],
    ),
    Input(
        name="B34 National cars per model series by segment and by drive type",
        rel_path="braunschweig/kba/derived/kba_model_fuel.csv",
        source="Committed with the repository (docs/registry/data/kba_fleet_derived.yml); regenerate with "
               "python scripts/extract_kba_fleet.py from the local KBA raw files.",
        notes="Required when fleet_powertrain_first_enabled is on (ADR-0291): the fleet stage and the in-commuter "
              "stage raise if one of the two tables is missing.",
        optional=True,
        companion_files=["kba_segment_model.csv"],
    ),
    Input(
        name="B35 Vehicle types and displacements looked up by hand",
        rel_path="braunschweig/kba/derived/type_catalogue_supplement.csv",
        source="Committed with the repository, one public source per row (type_catalogue_supplement.yml).",
        notes="Required when fleet_powertrain_first_enabled is on together with strict engine matching (ADR-0295): the "
              "fleet stage raises if one of the two tables is missing.",
        optional=True,
        companion_files=["type_displacement_supplement.csv"],
    ),
    Input(
        name="B36 Registered vehicle types that the HSN/TSN lookup lacks, with their model series",
        rel_path="braunschweig/kba/derived/kba_vehicle_types.csv",
        source="Committed with the repository (docs/registry/data/kba_vehicle_types.yml); regenerate with "
               "python scripts/build_kba_vehicle_types.py from the KBA list FZ 6 and the local type data.",
        notes="Required under the same settings as B35: the fleet stage raises if it is missing.",
        optional=True,
    ),
    Input(
        name="B37 National gas and hydrogen cars per model series",
        rel_path="braunschweig/kba/derived/kba_model_gas_hydrogen.csv",
        source="Committed with the repository (docs/registry/data/kba_model_gas_hydrogen.yml); regenerate with "
               "python scripts/build_kba_model_gas_hydrogen.py after a change of B34 or B36.",
        notes="Required under the same setting as B34: the fleet stage and the in-commuter stage raise if it is missing.",
        optional=True,
    ),
    Input(
        name="B40 Year and displacement by type code",
        rel_path="braunschweig/kba/derived/fleet_type_codes.json",
        notes="Required under the same settings as B35 when B29 is read, too: the fleet stage raises if it is missing.",
    ),
    Input(
        name="B41 Ages of the registered cars per segment and drive type",
        rel_path="braunschweig/kba/derived/kba_segment_age.csv",
        source="Committed with the repository (docs/registry/data/kba_segment_age.yml); regenerate with "
               "python scripts/build_kba_segment_age.py after a change of B34 to B37, B40 or the local type data.",
        notes="Required when fleet_registered_proportions_enabled is on (ADR-0300): the fleet stage and the in-commuter "
              "stage raise if it is missing.",
        optional=True,
    ),

    Input(
        name="B42 Rule for company cars from SrV 2023",
        rel_path="braunschweig/kba/derived/srv2023_company_car_rule.json",
        source="Committed with the repository (docs/registry/data/srv2023_company_car_rule.yml); regenerate with "
               "python scripts/build_srv_company_car_rule.py from the local SrV raw files.",
        notes="Required when fleet_holder_first_enabled (ADR-0303) or fleet_holder_first_incommuters_enabled (ADR-0306) is "
              "on: the stage of the switch raises if it is missing.",
        optional=True,
    ),
    Input(
        name="B43 Sizes of private and company cars from MiD 2023",
        rel_path="braunschweig/kba/derived/mid2023_segment_by_holder.csv",
        source="Committed with the repository (docs/registry/data/mid2023_segment_by_holder.yml); regenerate with "
               "python scripts/build_mid_segment_by_holder.py from the local MiD B1 files.",
        notes="Required under the same settings as B42.",
        optional=True,
    ),
    Input(
        name="B44 Marques of company cars per pinned work site",
        rel_path="braunschweig/kba/derived/fleet_site_marques.csv",
        source="Committed with the repository (docs/registry/data/fleet_site_marques.yml), written by hand.",
        notes="Required when fleet_site_marques_enabled is on (ADR-0303): the fleet stage raises if it is missing.",
        optional=True,
    ),
    Input(
        name="B45 Company cars by the length of the way to work from MiD 2023",
        rel_path="braunschweig/kba/derived/mid2023_company_car_commute_terms.json",
        source="Committed with the repository (docs/registry/data/mid2023_company_car_commute_terms.yml); regenerate with "
               "python scripts/build_mid_commute_company_car_terms.py from the local MiD B1 and SrV raw files.",
        notes="Required when fleet_holder_first_incommuters_enabled is on (ADR-0306): the in-commuter stage raises if it "
              "is missing.",
        optional=True,
    ),
    Input(
        name="B47 Kinds of cars by day, house and size of the household from MiD 2023",
        rel_path="braunschweig/kba/derived/mid2023_car_household_factors.csv",
        source="Committed with the repository (docs/registry/data/mid2023_car_household_factors.yml); regenerate with "
               "python scripts/build_mid_car_household_factors.py from the local MiD B1 files.",
        notes="Read for the exchange of finished cars between households, the file beside it for the cars of commuters from "
              "outside (#929).",
        optional=True,
        companion_files=["mid2023_cars_driven_to_work.csv"],
    ),

    # --- C: Preprocessed ALKIS / OSM parquets ---------------------
    Input(
        name="B46 Household profile by building type, Zensus 2022 (committed)",
        rel_path="braunschweig/calibration/zensus2022_household_profile_by_building_type.csv",
        source="Committed with the repository (docs/registry/data/zensus2022_household_profile_by_building_type.yml); "
               "nothing to download.",
        notes="Read by braunschweig.popsim.own_building_type while building_type_control is surroundings. Regenerate "
              "with scripts/extract_zensus2022_household_profile_by_building_type.py from the national 100 m cell file.",
        required_columns=["building_type", "attribute", "category", "share", "households", "cells"],
    ),
    Input(
        name="C1  ALKIS buildings preprocessed parquet",
        generated=True,
        rel_path="braunschweig/preprocessed/alkis_buildings.parquet",
        source="Run python scripts/preprocess_alkis_landuse.py (raw input: ALKIS Hausumringe, braunschweig/buildings/gebaeude-ni.zip from https://ni-lgln-opengeodata.hub.arcgis.com/pages/alkis-hausumringe)",
        notes="CC BY 4.0 (LGLN). Read by braunschweig/data/alkis.py. OI is the key of the LoD2 height join; "
              "builds before OI was kept lack it and must be rebuilt.",
        required_columns=["AGS", "GFK", "OI", "geometry", "area_m2", "activity"],
    ),
    Input(
        name="C2  ALKIS land use preprocessed parquet",
        generated=True,
        rel_path="braunschweig/preprocessed/landuse.parquet",
        source="Run python scripts/preprocess_alkis_landuse.py (raw input: ALKIS Landnutzung, braunschweig/landuse/FS_LN_03_NI_*.zip from https://ni-lgln-opengeodata.hub.arcgis.com/pages/alkis-landnutzung)",
        notes="CC BY 4.0 (LGLN). Read by braunschweig/data/landuse.py.",
    ),
    Input(
        name="C3  OSM POIs preprocessed parquet",
        generated=True,
        rel_path="braunschweig/preprocessed/osm_pois.parquet",
        source="Run python scripts/preprocess_osm_pois.py (raw input: osm/niedersachsen-latest.osm.pbf from https://download.geofabrik.de)",
        notes="ODbL 1.0 (OSM contributors). Read by braunschweig/data/osm.py.",
    ),
    Input(
        name="C4  LoD2 building heights preprocessed parquet",
        generated=True,
        rel_path="braunschweig/preprocessed/lod2_heights.parquet",
        source="Run python scripts/preprocess_lod2_heights.py (downloads the LoD2 tiles from https://opengeodata.lgln.niedersachsen.de)",
        notes="CC BY 4.0 (LGLN). Read by braunschweig/data/buildings.py, which only warns without it: every "
              "building then has no height for the building typing and the home placement. Needs the OI column in C1.",
        required_columns=["OI", "height_m"],
    ),

    # --- F: Derived TUBS-IVS deliveries -------------------------------------
    Input(
        name="F4  Building activity potentials, redistribution release 08",
        restricted=True,
        rel_path="braunschweig/buildings/08_redistribution.gpkg",
        notes="Input of the release script scripts/prepare_workplace_potentials.py (ADR-0216); layer buildings (ADR-0190).",
    ),
    Input(
        name="F5  Building work potentials, release 2025c",
        restricted=True,
        generated=True,
        rel_path="braunschweig/buildings/releases/2025c/workplace/workplace_potentials.gpkg",
        notes="Read by braunschweig.data.building_potentials (config building_potentials_path). The shift-days "
              "workplace exchange refuses it without its release.json and building_changes.csv beside it.",
        companion_files=["release.json", "building_changes.csv"],
    ),
    # F6, F7 and F8: the three committed tables of the shift-work floor at documented sites (issue #709); force-added
    # past the eqasim-data/* rule like the other committed svb tables.
    Input(
        name="F6  Mikrozensus 2023 shift and night work by WZ 2008 division (committed)",
        rel_path="braunschweig/svb/mikrozensus_shift_work_by_division.csv",
        source="Committed with the repository (docs/registry/data/mikrozensus_shift_work_by_division.yml); "
               "hand-read from Bundestag Drucksache 20/14004, annex tables 52 and 53; nothing to download.",
        notes="Read by the shift-work floor at documented sites (braunschweig.synthesis.shift_days.site_floors, "
              "issue #709).",
    ),
    Input(
        name="F7  Shift site sectors (committed)",
        rel_path="braunschweig/svb/shift_site_sectors.csv",
        source="Committed with the repository (docs/registry/data/shift_site_sectors.yml); one public source per "
               "row; nothing to download.",
        notes="Division of 15 applied pinned sites; read by the shift-work floor at documented sites "
              "(braunschweig.synthesis.shift_days.site_floors, issue #709).",
    ),
    Input(
        name="F8  Shift site shift shares (committed)",
        rel_path="braunschweig/svb/shift_site_shift_shares.csv",
        source="Committed with the repository (docs/registry/data/shift_site_shift_shares.yml); counts of persons "
               "in shift systems of three Salzgitter steel sites, source offline; nothing to download.",
        notes="Own shift and night shares of sites whose division has no statistics row; read by the shift-work "
              "floor at documented sites (braunschweig.synthesis.shift_days.site_floors, issue #709).",
    ),
    Input(
        name="F9  Building-potential corrections, cumulative evidence set 2025",
        rel_path="braunschweig/buildings/corrections_2025/manifest.portable.json",
        source="Committed with the checkout (data record building_potential_corrections_2025); nothing to download.",
        notes="Input of scripts/prepare_building_potentials_2025.py (ADR-0231): evidence tables, retail format table "
              "and retail rule parameters. The release built from it (2025c) is input F5.",
        companion_files=["sources.csv", "site_uses.csv", "site_buildings.csv", "zone_references.csv",
                         "transfers.csv", "footprints.gpkg", "retail_formats.csv", "retail_formats.json",
                         "retail_rule_parameters.json", "ring_components_open.csv",
                         "workplace-evidence/pin_updates.csv"],
    ),

    # --- D: MATSim-only inputs --------------------------------------------
    Input(
        name="D1  OSM Niedersachsen PBF",
        rel_path="osm/niedersachsen-latest.osm.pbf",
        source="https://download.geofabrik.de/europe/germany/niedersachsen-latest.osm.pbf",
        notes="ODbL 1.0. Required for matsim.output and the C3 OSM POI preprocessor.",
        matsim_only=True,
    ),
    Input(
        name="D2  GTFS feed of Germany (gtfs.de)",
        rel_path="gtfs_cordon",
        source="https://gtfs.de/de/feeds/de_full/",
        notes="Config key gtfs_path (gtfs_cordon in configs/base_bs.yml). data.gtfs.cleaned.get_input_files reads every "
              ".zip of the folder.",
        matsim_only=True,
        glob=True,
        file_suffixes=[".zip"],
    ),
    Input(
        name="D4  VRB tariff zone polygons (Regionalverband Grossraum Braunschweig ArcGIS REST)",
        rel_path="vrb/vrb_tarifzonen_rgb_25832.geojson",
        source="https://webgis.regionalverband-braunschweig.de/server/rest/services/Verkehr/Tarifzonen/MapServer/0",
        notes=(
            "Official VRB zones 10..90 as 46 polygons, EPSG:25832, zone id in field 'Tarifzone'; "
            "export the layer with the REST 'query' endpoint (where=1=1, outFields=*, outSR=25832, "
            "f=geojson), exact curl in docs/registry/data/vrb_tariff_zone_polygons.yml. Zones 55/56 "
            "(Haemelerwald, Dedenhausen) are not in the layer. Licence unconfirmed: keep local-only. "
            "Required since vrb_zone_fares_enabled is on in configs/base_bs.yml."
        ),
        matsim_only=True,
        optional=False,
    ),
    # D5-D8 and D10: the release of the zone-based parking costs (ADR-0139); required because
    # parking_zones_enabled is on in configs/base_bs.yml, and braunschweig.parking.zones_stage raises
    # naming the config key when a file is missing. D6-D8 are committed with the repository (force-added per
    # the .gitignore allowlist). D5, D10 and D11 are NOT (owner decision 2026-10-08, issue #436): their sources
    # are not cleared for redistribution, so they stay local like the other raw data and are available on
    # request (RESTRICTED_PARKING_SOURCE; D5, D10 and D11 keep no source text: their records
    # hold the request steps). The sources are prose on purpose: --check-urls skips them, since a
    # moved municipal page does not break a local file.
    Input(
        name="D5  Parking cost zone polygons 2026 (restricted, local)",
        rel_path="braunschweig/parking/parking_zones_2026.geojson",
        notes=(
            "Config key parking_zones_path. OSM-derived polygons (also the OSM campus grounds of the TU zones): "
            "ODbL 1.0, (c) OpenStreetMap contributors; Braunschweig 1a/1b and the BgA car parks, the TU detection "
            "zones, the Goslar and Braunlage car parks and the Wolfsburg zones: their own terms, see the data record "
            "parking_zones_2026; the outlines of the three Braunschweig Hauptbahnhof car parks (spec Amendment G1) are "
            "OpenStreetMap ways, ODbL 1.0. Cross-check the release with python scripts/validate_parking_zones.py "
            "--data-path eqasim-data/data."
        ),
        matsim_only=True,
        restricted=True,
    ),
    Input(
        name="D6  Parking tariffs 2026 (committed)",
        rel_path="braunschweig/parking/parking_tariffs_2026.csv",
        source="Committed with the repository (docs/registry/data/parking_tariffs_2026.yml); nothing to download.",
        notes="Config key parking_tariffs_path. One sourced tariff row per zone of D5.",
        matsim_only=True,
    ),
    Input(
        name="D7  Parking coverage register 2026 (committed)",
        rel_path="braunschweig/parking/parking_coverage_register_2026.csv",
        source=(
            "Committed with the repository (docs/registry/data/parking_coverage_register_2026.yml); "
            "nothing to download."
        ),
        notes="Config key parking_coverage_register_path. Status of every ZGB municipality.",
        matsim_only=True,
    ),
    Input(
        name="D8  SrV 2023 commute parking by workplace class (committed)",
        rel_path="braunschweig/srv/srv2023_commute_parking_by_workplace_class.csv",
        source=(
            "Committed with the repository (docs/registry/data/srv2023_commute_parking_by_workplace_class.yml); "
            "regenerate with python scripts/extract_srv_commute_parking.py from the local SrV add-on files."
        ),
        notes=(
            "Config key parking_workplace_shares_path. share_free_total per workplace class is "
            "P(free | workplace class) of the free-parking draw (assumption A1)."
        ),
        matsim_only=True,
    ),
    # D9: the classified cells of the majority rule over the parking supply (parking cost zones v2, spec
    # Amendment B7). Committed like D5-D8 but read by no stage yet (preparation of a probabilistic variant),
    # hence optional.
    Input(
        name="D9  Paid-parking share per 25 m cell 2026 (committed)",
        rel_path="braunschweig/parking/parking_paid_share_2026.csv.gz",
        source="Committed with the repository (docs/registry/data/parking_paid_share_2026.yml); nothing to download.",
        notes=(
            "No stage reads it yet. ODbL 1.0 (derived from OpenStreetMap), (c) OpenStreetMap contributors. "
            "Check it with python scripts/validate_parking_zones.py --data-path eqasim-data/data."
        ),
        matsim_only=True,
        optional=True,
    ),
    # D10: the resident parking districts (parking cost zones v2, spec Amendment C3), the fifth input of the release
    # of braunschweig.parking.zones_stage; restricted like D5 and required for the same reason, listed after the
    # optional D9 because it was added after it.
    Input(
        name="D10 Parking resident districts 2026 (restricted, local)",
        rel_path="braunschweig/parking/parking_resident_districts_2026.geojson",
        notes=(
            "Config key parking_resident_districts_path. Resident parking districts of Braunschweig (A, B, C), "
            "Goslar (A, B, C, F, G, H, J), Wolfsburg (A-G, K, VO, FA), Peine (A-G), Helmstedt (HE_RING) and "
            "Wolfenbuettel (WF_CENTRE), a second layer next to the fee zones (rule R2). Licence per source: "
            "Braunschweig districts with an Open GeoData dl-de/by-2-0 base map, Goslar districts with the open reuse "
            "licence not verified (used by owner decision), the four towns of spec v3 B3 from city lists and maps with "
            "OpenStreetMap street geometry (ODbL 1.0), see the data record parking_resident_districts_2026. "
            "Cross-check with python scripts/validate_parking_zones.py --data-path eqasim-data/data."
        ),
        matsim_only=True,
        restricted=True,
    ),
    # D11: the garage dataset (parking cost zones v2, spec Amendment E1): garages as points with their own tariff where one
    # is published, the sixth input of the release of braunschweig.parking.zones_stage (the distance-weighted garage options
    # of spec Amendment E, Task 4d); restricted like D5 and required for the same reason.
    Input(
        name="D11 Parking garages 2026 (restricted, local)",
        rel_path="braunschweig/parking/parking_garages_2026.geojson",
        notes=(
            "Config key parking_garages_path. The garages and the large public surface lots of eight ZGB towns with their "
            "own tariff, every row priced (column facility_kind): where the published structure maps exactly to the garage "
            "columns, to time-of-day tiers or to duration bands, otherwise under named assumptions (grace period, best "
            "secondary evidence, the imputed median tariff of a lot); monthly product published or imputed per garage "
            "(column monthly_imputed_eur, ASSUMPTION P13, spec Amendment F: the median of the published products of the "
            "same municipality); the counts, the assumptions and the monthly products are stated in the data record "
            "parking_garages_2026; the QA table parking_garages_2026_qa.csv "
            "lies next to it. Licence per source (facts of public pages, licences not verified; six OpenStreetMap "
            "positions of garages and the lot positions inside OpenStreetMap parking areas under the ODbL 1.0, (c) "
            "OpenStreetMap contributors), see the data record parking_garages_2026. "
            "Check it with python scripts/validate_parking_zones.py --data-path eqasim-data/data."
        ),
        matsim_only=True,
        restricted=True,
    ),
    # D12-D15: the owner's raw research packages (D12-D14, spec v3 B6) and the owner's transcription of the city page of Seesen
    # (D15, spec v3 B7) behind the parking v3 data (issue #436); D16-D19: the owner's earlier delivery folders of 2026-10-01, -07,
    # -08 and -13 (Part C final fix), one entry per folder naming the package the curation reads first. Only the curation chain (scripts/curation/parking_zones_2026/)
    # reads them; no stage and no run needs them, hence optional. Restricted and local like D5, D10 and D11 (the archived originals
    # are third-party documents); each has a data record of its own.
    Input(
        name="D12 Parking research package Nachrecherche 2026-10-14 (curation only, restricted, local)",
        rel_path="braunschweig/parking/raw_sources/municipal_2026-10-14/Parkdaten_Nachrecherche_2026-10-14.zip",
        source=RESTRICTED_PARKING_SOURCE.format(
            record="parking_package_nachrecherche_2026_10_14, docs/registry/data/parking_package_nachrecherche_2026_10_14.yml"),
        notes=(
            "Curation input only: rebuilding the resident districts of Wolfsburg, Peine, Helmstedt and Wolfenbuettel "
            "(resident_districts.py --research-package) and re-checking the v3 tariff corrections need it; the pipeline "
            "and the runs do not. Never extracted; the curation code checks its SHA-256."
        ),
        matsim_only=True,
        optional=True,
        restricted=True,
    ),
    Input(
        name="D13 Parking research package Restluecken 2026-10-14 (curation only, restricted, local)",
        rel_path="braunschweig/parking/raw_sources/municipal_2026-10-14/Parkdaten_Restluecken_2026-10-14.zip",
        source=RESTRICTED_PARKING_SOURCE.format(
            record="parking_package_restluecken_2026_10_14, docs/registry/data/parking_package_restluecken_2026_10_14.yml"),
        notes=(
            "Curation input only: regional_garages.py --wob-evidence-zip reads the archived pages of the free Wolfsburg "
            "car parks from it in place; the pipeline and the runs do not need it. Never extracted; the curation code "
            "checks its SHA-256."
        ),
        matsim_only=True,
        optional=True,
        restricted=True,
    ),
    Input(
        name="D14 Parking research package Wolfsburg_Parkdaten 2026-10-01 (curation only, restricted, local)",
        rel_path="braunschweig/parking/raw_sources/municipal_2026-10-01/Wolfsburg_Parkdaten.zip",
        source=RESTRICTED_PARKING_SOURCE.format(
            record="parking_package_wolfsburg_parkdaten_2026_10_01, "
                   "docs/registry/data/parking_package_wolfsburg_parkdaten_2026_10_01.yml"),
        notes=(
            "Curation input only: assemble_parking_zones.py --municipal-dir and wolfsburg_area_release.py read the layer "
            "mobile_parking_areas (73 areas, 15 with a recorded maximum stay) from it; the pipeline and the runs do not "
            "need it. Never extracted; the curation code checks its SHA-256."
        ),
        matsim_only=True,
        optional=True,
        restricted=True,
    ),
    Input(
        name="D15 Parking owner transcription Seesen city page 2026-10-15 (curation only, restricted, local)",
        rel_path="braunschweig/parking/raw_sources/municipal_2026-10-15/seesen_parken_in_seesen_city_page.txt",
        source=RESTRICTED_PARKING_SOURCE.format(
            record="parking_owner_transcriptions_2026_10_15, docs/registry/data/parking_owner_transcriptions_2026_10_15.yml"),
        notes=(
            "Curation input only: regional_garages.py --owner-transcriptions-dir reads this one transcription of the city page "
            "'Parken in Seesen' (the free garage Bahnhofstrasse, spec v3 B7); the pipeline and the runs do not need it. The "
            "folder holds two more transcriptions (the Goslar GALERIA directory entry, cited only, and the Northeim Q-Park "
            "tariff, unused), which the data record lists. The curation code checks the SHA-256."
        ),
        matsim_only=True,
        optional=True,
        restricted=True,
    ),
    Input(
        name="D16 Parking municipal packages 2026-10-01 (curation only, restricted, local)",
        rel_path="braunschweig/parking/raw_sources/municipal_2026-10-01/Braunschweig_Parkzonen.zip",
        source=RESTRICTED_PARKING_SOURCE.format(
            record="parking_packages_municipal_2026_10_01, docs/registry/data/parking_packages_municipal_2026_10_01.yml"),
        notes=(
            "Curation input only: assemble_parking_zones.py --municipal-dir and resident_districts.py read the fee zones and the "
            "resident districts of Braunschweig from this package and the Goslar districts from Goslar_Parkdaten.zip in the same "
            "folder (Wolfsburg_Parkdaten.zip is D14); the pipeline and the runs do not need them. Never extracted; the curation "
            "code checks the SHA-256."
        ),
        matsim_only=True,
        optional=True,
        restricted=True,
    ),
    Input(
        name="D17 Parking regional packages 2026-10-07 (curation only, restricted, local)",
        rel_path="braunschweig/parking/raw_sources/municipal_2026-10-07/Regional_Parkdaten_Belege_2026-10-07.zip",
        source=RESTRICTED_PARKING_SOURCE.format(
            record="parking_packages_municipal_2026_10_07, docs/registry/data/parking_packages_municipal_2026_10_07.yml"),
        notes=(
            "Curation input only: regional_zones.py and regional_garages.py read the layers and the tariff rules of this "
            "consolidated package, garage_supplement.py the two supplement zips of the same folder; the pipeline and the runs do "
            "not need them. Never extracted; the curation code checks the SHA-256."
        ),
        matsim_only=True,
        optional=True,
        restricted=True,
    ),
    Input(
        name="D18 Parking monthly products package 2026-10-08 (curation only, restricted, local)",
        rel_path="braunschweig/parking/raw_sources/municipal_2026-10-08/Braunschweig_Monatstarife_2026-10-08.zip",
        source=RESTRICTED_PARKING_SOURCE.format(
            record="parking_packages_municipal_2026_10_08, docs/registry/data/parking_packages_municipal_2026_10_08.yml"),
        notes=(
            "Curation input only: regional_garages.py --bs-monthly-zip (the monthly products of the Braunschweig garages) and "
            "station_lots.py (the three station car park zones) read it, with the Contipark evidence directory and the "
            "Overpass response of the same folder; the pipeline and the runs do not need them. Never extracted; the curation "
            "code checks the SHA-256."
        ),
        matsim_only=True,
        optional=True,
        restricted=True,
    ),
    Input(
        name="D19 Parking large-lot package 2026-10-13 (curation only, restricted, local)",
        rel_path="braunschweig/parking/raw_sources/municipal_2026-10-13/Grossparkplaetze_ZGB8_2026-10-12.zip",
        source=RESTRICTED_PARKING_SOURCE.format(
            record="parking_packages_municipal_2026_10_13, docs/registry/data/parking_packages_municipal_2026_10_13.yml"),
        notes=(
            "Curation input only: regional_garages.py --large-lots-zip reads the 152 reviewed surface lots from it (the source of "
            "every surface-lot row of the garage dataset); the pipeline and the runs do not need it. Never extracted; the "
            "curation code checks the SHA-256."
        ),
        matsim_only=True,
        optional=True,
        restricted=True,
    ),
    # D20: the parking lots of the model region (issue #465, ADR-0169), read by matsim.simulation.prepare for the
    # large-site access step; required because large_facility_access_enabled is on (its code default).
    Input(
        name="D20 Parking lots of the region from OSM 2026 (committed)",
        rel_path="braunschweig/parking/parking_lots_osm_2026.csv",
        source="Committed with the repository (docs/registry/data/parking_lots_osm_2026.yml); nothing to download.",
        notes=(
            "Config key large_facility_access_lots_path. ODbL 1.0 (derived from OpenStreetMap), (c) OpenStreetMap "
            "contributors. Regenerate with python scripts/build_parking_lots_from_osm.py from the pinned extract."
        ),
        matsim_only=True,
    ),
    Input(
        name="D21 Prices, consumption and upkeep of a car 2025 (committed)",
        rel_path="braunschweig/costs/driving_costs_2025.csv",
        source="Committed with the repository (docs/registry/data/driving_costs_2025.yml); nothing to download.",
        notes=(
            "Cost of a car kilometre per car (braunschweig.costs.driving_costs, issue #930); read by the MATSim "
            "vehicles and population writers when driving_cost_per_car_enabled is true."
        ),
        matsim_only=True,
        optional=True,
    ),
    # --- H: prepared census cell files and Kreis control tables (cleancensus), issue #686 --------------------
    # One entry per physical file. The columns are the ones production reads (column sources above); the files
    # are replaced from time to time, so a launch must refuse a missing, empty or incomplete one.
    Input(
        name="H1a CleanCensus 2022, 100 m cell file",
        rel_path="braunschweig/popsim/cells/cleancensus_2022_100m.parquet",
        source="Generated by the cleancensus repository (https://github.com/TUBS-IVS/cleancensus); see the data "
               "record zensus2022_grid_cells. Copy the file unchanged to this path.",
        notes="Config key braunschweig.population.popsim.cells_100m_path. Read by braunschweig.popsim.stage "
              "(control cells), the home matching and the residual correction (home_cell, dwelling_slots, "
              "home_residuals); columns: census_cell_columns() in this script.",
        generated=True,
        clean_names=True,
        raw_columns=list(HOME_RESIDUAL_GRID_COLUMNS),
        column_source=census_cell_columns,
    ),
    Input(
        name="H1b CleanCensus 2022, 1 km square file",
        rel_path="braunschweig/popsim/cells/cleancensus_2022_1km.parquet",
        source="Generated by the cleancensus repository (https://github.com/TUBS-IVS/cleancensus); see the data "
               "record zensus2022_grid_cells. Copy the file unchanged to this path.",
        notes="Config key braunschweig.population.popsim.cells_1km_path. Read by braunschweig.popsim.stage "
              "(_add_minor_child_targets) while family_controls is minor_child_1km; columns: "
              "minor_child_targets.SQUARE_COLUMNS.",
        generated=True,
        clean_names=True,
        column_source=minor_child_square_columns,
    ),
    *[
        Input(
            name=f"H2{letter} cleancensus Kreis control table {table}",
            rel_path=f"braunschweig/popsim/kreis_controls/{table}.parquet",
            source="Generated by the cleancensus repository (https://github.com/TUBS-IVS/cleancensus); see the data "
                   "record cleancensus_kreis_controls. Copy the file unchanged to this path.",
            notes="Config key braunschweig.population.popsim.kreis_controls_dir. Read by "
                  "braunschweig.popsim.mid.kreis_controls.load_kreis_control_table (tier-3 controls)"
                  + (" and by the employment grid (per-sex employed level)." if table == "kreis_erwerbsstatus" else "."),
            generated=True,
            column_source=lambda table=table: kreis_table_columns(table),
        )
        for letter, table in (("a", "kreis_erwerbsstatus"), ("b", "kreis_schulabschluss"),
                              ("c", "kreis_berufl_abschluss"))
    ],
    # --- H3-H12: the remaining production datasets, issue #686 ----------------------------------------------
    *[
        Input(
            name=f"H3{letter} MiD 2023 B1 raw delivery {table} (restricted)",
            rel_path=f"braunschweig/popsim/mid2023_raw/MiD2023_{table}.csv",
            source="Restricted scientific-use delivery of MiD 2023 (data record mid2023_b1); not redistributed. "
                   "Obtain it under the usage agreement and copy the file unchanged to this path.",
            notes="Config keys braunschweig.population.popsim.mid_dir and mid_raw_path. Columns: "
                  f"{columns.__name__}() in this script (the constants of popsim.mid.donor plus the columns of "
                  "the production switches).",
            restricted=True,
            column_source=columns,
        )
        for letter, table, columns in (("a", "Haushalte", mid_household_columns), ("b", "Personen", mid_person_columns),
                                       ("c", "Wege", mid_wege_columns))
    ],
    Input(
        name="H4a VerBindungen Verkehrszellen shapefile zip",
        rel_path="verbindungen/Shapefiles_VerBindungen_Zellen.zip",
        source="https://mobilithek.info (fetch with python scripts/download_verbindungen.py)",
        notes="Read by braunschweig.data.verbindungen.zones (config key braunschweig.verbindungen_path); the zip "
              "must hold the layer file that zones.LAYER names.",
        zip_members=lambda: _verbindungen_zip_members(),
    ),
    Input(
        name="H4b VerBindungen commuter relations between Verkehrszellen",
        rel_path="verbindungen/QZM-Berufspendler-VerBindungen-Verkehrszellen.csv",
        source="https://mobilithek.info (fetch with python scripts/download_verbindungen.py)",
        notes="Read by braunschweig.data.verbindungen.work_od.read_qzm_csv.",
        required_columns=["wo_zell_id", "ao_zell_id", "gesamtpendler"],
    ),
    *[
        Input(
            name=f"H4{letter} VerBindungen workers {what} per Verkehrszelle",
            rel_path=f"verbindungen/SvBaGeB_Statisch_{code}_Verkehrszellen.csv",
            source="https://mobilithek.info (fetch with python scripts/download_verbindungen.py)",
            notes="Read by braunschweig.data.verbindungen.margins.read_statisch_csv; the id column is the one "
                  "column ending in _verb_zell_id (its prefix differs per file).",
            required_columns=["SvB_aGeB"],
            required_column_suffixes=["_verb_zell_id"],
        )
        for letter, what, code in (("c", "at home", "WO"), ("d", "at the workplace", "AO"))
    ],
    # Columns of the extract: the reader build_facilities_frame names them inside the function.
    Input(
        name="H5  NDS schools of the ZGB (generated)",
        rel_path="braunschweig/schools/nds_schools_zgb.csv",
        source="Run python scripts/extract_nds_schools.py; it writes this file.",
        notes="Config key nds_schools_path. Read by braunschweig.data.schools.facilities (build_facilities_frame).",
        generated=True,
        required_columns=["school_id", "level", "capacity", "ags8", "x", "y"],
    ),
    # Columns of the extract: kita_facilities reads lsn_code and plaetze, and _check_supplements raises without
    # einrichtungen (the committed supplement table always has rows).
    Input(
        name="H6  NDS kindergartens of the ZGB (generated)",
        rel_path="braunschweig/schools/nds_kitas_zgb.csv",
        source="Run python scripts/extract_nds_kitas.py; it writes this file.",
        notes="Config key nds_kitas_path. Read by braunschweig.data.schools.kita_facilities.",
        generated=True,
        required_columns=["lsn_code", "plaetze", "einrichtungen"],
    ),
    Input(
        name="H7  KBA HSN/TSN lookup (generated)",
        rel_path="braunschweig/kba/hsn_tsn_lookup.csv",
        source="Run python scripts/scrape_hsn_tsn.py; it writes this file.",
        notes="Read by braunschweig.data.kba.hsn_tsn; columns: hsn_tsn.REQUIRED_COLUMNS.",
        generated=True,
        column_source=lambda: _hsn_tsn_columns(),
    ),
    Input(
        name="H8a OSM road ring of the cordon region, config osm_network_path (generated)",
        rel_path="osm/germany-latest.zgb_ring.osm.pbf",
        source="Run python scripts/clip_osm_to_cordon_ring.py; it writes this file (and the one of H8b).",
        notes="Config key osm_network_path. ODbL 1.0 (OpenStreetMap contributors).",
        generated=True,
        matsim_only=True,
    ),
    Input(
        name="H8b OSM road ring in the cordon folder, config osm_path (generated)",
        rel_path="osm/cordon",
        source="Run python scripts/clip_osm_to_cordon_ring.py --out osm/cordon/germany-latest.zgb_ring.osm.pbf.",
        notes="Config key osm_path. data.osm.cleaned.get_input_files reads every *.osm.pbf and *.osm.xml of the "
              "folder, so one non-empty file of that kind suffices. ODbL 1.0 (OpenStreetMap contributors).",
        generated=True,
        matsim_only=True,
        glob=True,
        file_suffixes=[".osm.pbf", ".osm.xml"],
    ),
    *[
        Input(
            name=f"H9{letter} german-wide-freight v3 {what}",
            rel_path=f"braunschweig/freight/german-wide-freight-v3/{file}",
            source="https://svn.vsp.tu-berlin.de/repos/public-svn/matsim/scenarios/countries/de/german-wide-freight/v3/ "
                   "(fetch with python scripts/download_german_wide_freight.py)",
            notes=f"Config key {key}; read by braunschweig.data.freight.german_wide. Several hundred MB.",
            matsim_only=True,
        )
        for letter, what, file, key in (
            ("a", "plans", "german_freight.100pct.plans.xml.gz", "freight_plans_path"),
            ("b", "network", "germany-europe-network.xml.gz", "freight_network_path"))
    ],
    Input(
        name="H10 Buildings with households of the ZGB (optional)",
        rel_path="braunschweig/popsim/buildings/buildings_with_households_zgb.parquet",
        source="Preprocessing step 5 of the separate popsimprep repository; see the data record "
               "buildings_with_households.",
        notes="No stage reads this file.",
        optional=True,
    ),
    Input(
        name="H11 NDS universities and colleges (optional)",
        rel_path="braunschweig/schools/nds_hochschulen.csv",
        source="Run python scripts/seed_nds_hochschulen.py; it writes this file.",
        notes="Read only with braunschweig.students.flows_enabled false (the production config sets it true).",
        optional=True,
    ),
    # Committed tables, read by braunschweig.data.mikrozensus.reference; columns as that module names them.
    *[
        Input(
            name=f"H12{letter} Mikrozensus/MiD commuter reference {file}",
            rel_path=f"braunschweig/mikrozensus/{file}",
            source="Committed with the repository (docs/registry/data/mikrozensus_pendler_modes.yml); "
                   "nothing to download.",
            notes="Read by braunschweig.data.mikrozensus.reference for the in-commuter mode reference.",
            required_columns=columns,
        )
        for letter, file, columns in (
            ("a", "mid2023_commute_mode_by_distance_de.csv", ["distance_band", "mode", "probability"]),
            ("b", "mid2023_commute_distance_de.csv", ["distance_band", "share"]),
            ("c", "mid_mode_margin_by_bundesland.csv", ["bundesland", "mode", "share"]),
            ("d", "mid_distance_margin_by_bundesland.csv", ["bundesland", "coarse_band", "share"]))
    ],
]


def _verbindungen_zip_members() -> List[str]:
    """The layer ``data.verbindungen.zones`` reads from the zip: geometry, index, attributes and the checked CRS."""
    add_repo_root_to_path()
    from braunschweig.data.verbindungen import zones

    return [f"{zones.LAYER}.{suffix}" for suffix in ("shp", "shx", "dbf", "prj")]


def _hsn_tsn_columns() -> List[str]:
    add_repo_root_to_path()
    from braunschweig.data.kba import hsn_tsn

    return list(hsn_tsn.REQUIRED_COLUMNS)


def _check_glob(inp: Input, full: str) -> dict:
    if not os.path.isdir(full):
        return {"input": inp, "status": "MISSING", "size_mb": 0.0, "detail": "directory missing"}
    if inp.required_files:
        missing = [f for f in inp.required_files if not os.path.isfile(os.path.join(full, f))]
        if missing:
            return {"input": inp, "status": "MISSING", "size_mb": 0.0, "detail": "missing: " + ", ".join(missing)}
        empty = [f for f in inp.required_files if os.path.getsize(os.path.join(full, f)) == 0]
        if empty:
            return {"input": inp, "status": "MISSING", "size_mb": 0.0, "detail": "file empty: " + ", ".join(empty)}
        size_mb = sum(os.path.getsize(os.path.join(full, f)) for f in inp.required_files) / 1e6
        return {"input": inp, "status": "OK", "size_mb": size_mb, "detail": f"{len(inp.required_files)} file(s)"}
    entries = [f for f in os.listdir(full) if not f.startswith(".")]
    if not entries:
        return {"input": inp, "status": "MISSING", "size_mb": 0.0, "detail": "directory empty"}
    if inp.file_suffixes:
        usable = [f for f in entries if f.endswith(tuple(inp.file_suffixes))
                  and os.path.isfile(os.path.join(full, f)) and os.path.getsize(os.path.join(full, f)) > 0]
        if not usable:
            return {"input": inp, "status": "MISSING", "size_mb": 0.0,
                    "detail": "no non-empty file ending in " + " or ".join(inp.file_suffixes)}
        size_mb = sum(os.path.getsize(os.path.join(full, f)) for f in usable) / 1e6
        return {"input": inp, "status": "OK", "size_mb": size_mb, "detail": f"{len(usable)} file(s)"}
    size_mb = sum(
        os.path.getsize(os.path.join(full, f))
        for f in entries
        if os.path.isfile(os.path.join(full, f))
    ) / 1e6
    return {"input": inp, "status": "OK", "size_mb": size_mb, "detail": f"{len(entries)} file(s)"}


def add_repo_root_to_path() -> str:
    """Put the repository root on ``sys.path`` (idempotent) and return it.

    For column sources that import ``braunschweig...`` when this script is run as a file, where only ``scripts/``
    is on the path.
    """
    root = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir))
    if root not in sys.path:
        sys.path.insert(0, root)
    return root


def _column_problem(names: Sequence[str], inp: Input) -> str:
    """"missing column(s): ..." when a required column is absent from ``names``, else "". Raises if the source does."""
    required = list(inp.required_columns) + (list(inp.column_source()) if inp.column_source else [])
    raw_names = set(names)
    if inp.clean_names:
        add_repo_root_to_path()
        from braunschweig.popsim.prepared_cells import clean_col_name
        names = [clean_col_name(n) for n in names]
    present = set(names)
    absent = [column for column in required if column not in present]
    absent += [f"{column} (exact name)" for column in inp.raw_columns if column not in raw_names]
    absent += [f"*{suffix}" for suffix in inp.required_column_suffixes
               if not any(name.endswith(suffix) for name in names)]
    return "missing column(s): " + ", ".join(absent) if absent else ""


def _parquet_problem(path: str, inp: Input) -> str:
    """Why a parquet cannot serve its stage (unreadable, columns absent, or no rows), or "" when it can.

    Reads the footer only. pyarrow is imported here because the CI job of ``--check-urls`` does not install it.
    """
    import pyarrow.parquet as pq

    try:
        metadata = pq.read_metadata(path)
        names = list(metadata.schema.to_arrow_schema().names)
    except (OSError, ValueError) as error:  # pyarrow's ArrowInvalid is a ValueError
        return f"unreadable parquet: {str(error).splitlines()[0]}"
    return _column_problem(names, inp) or ("" if metadata.num_rows else "no rows")


def _csv_problem(path: str, inp: Input) -> str:
    """Header and one data row of a CSV (``,`` or ``;`` from the header line; ``#`` comment lines skipped)."""
    import gzip

    opener = gzip.open if path.endswith(".gz") else open
    try:
        with opener(path, "rt", encoding="utf-8-sig", newline="") as handle:
            lines = (line.rstrip("\r\n") for line in handle)
            lines = (line for line in lines if line.strip() and not line.startswith("#"))
            header = next(lines, None)
            if header is None:
                return "no rows"
            delimiter = ";" if header.count(";") > header.count(",") else ","
            names = [n.strip().strip('"') for n in header.split(delimiter)]
            problem = _column_problem(names, inp)
            if problem:
                return problem
            return "" if next(lines, None) is not None else "no rows"
    except (OSError, ValueError, EOFError) as error:  # UnicodeDecodeError and gzip.BadGzipFile are covered
        return f"unreadable csv: {str(error).splitlines()[0] if str(error) else type(error).__name__}"


def _zip_problem(path: str, inp: Input) -> str:
    """"unreadable zip" or the members of ``inp.zip_members`` that the archive lacks, "" when it holds them all."""
    import zipfile

    try:
        with zipfile.ZipFile(path) as archive:
            present = set(archive.namelist())
    except (OSError, zipfile.BadZipFile) as error:
        return f"unreadable zip: {str(error).splitlines()[0] if str(error) else type(error).__name__}"
    absent = [member for member in inp.zip_members() if member not in present]
    return "missing in the zip: " + ", ".join(absent) if absent else ""


def _file_problem(path: str, inp: Input) -> str:
    """Zero bytes, a bad gzip header, then the column/row check of a parquet or CSV; "" when the file is usable."""
    if os.path.getsize(path) == 0:
        return "file empty"
    if path.endswith(".gz"):
        with open(path, "rb") as handle:
            if handle.read(2) != b"\x1f\x8b":
                return "unreadable gzip: bad magic bytes"
    try:
        if inp.zip_members:
            return _zip_problem(path, inp)
        if not (inp.required_columns or inp.column_source or inp.required_column_suffixes or inp.raw_columns):
            return ""
        if path.endswith((".csv", ".csv.gz")):
            return _csv_problem(path, inp)
        return _parquet_problem(path, inp)
    except Exception as error:  # a failing column source must never read as OK
        return f"column check failed: {type(error).__name__}: {error}"


def check(inp: Input, data_path: str) -> dict:
    full = os.path.join(data_path, inp.rel_path)
    if inp.glob:
        return _check_glob(inp, full)

    for rp in [inp.rel_path, *inp.alt_paths]:
        p = os.path.join(data_path, rp)
        if os.path.isfile(p):
            absent = [f for f in inp.companion_files if not os.path.isfile(os.path.join(os.path.dirname(p), f))]
            if absent:
                return {"input": inp, "status": "MISSING", "size_mb": 0.0,
                        "detail": "missing beside the file: " + ", ".join(absent)}
            problem = _file_problem(p, inp)
            if problem:
                return {"input": inp, "status": "MISSING", "size_mb": 0.0, "detail": problem}
            detail = "" if rp == inp.rel_path else f"(as {os.path.basename(rp)})"
            return {"input": inp, "status": "OK", "size_mb": os.path.getsize(p) / 1e6, "detail": detail}
    return {"input": inp, "status": "MISSING", "size_mb": 0.0, "detail": "file missing"}


# --------------------------------------------------------------------------- #
# Routes and versions from the data records (download guide, ``distribution`` block)
# --------------------------------------------------------------------------- #

RECORDS_DIRECTORY = os.path.join("docs", "registry", "data")
#: What a recorded path starts with (``braunschweig.documentation.schema.DISTRIBUTION_PATH_PREFIX``).
RECORDED_PATH_PREFIX = "eqasim-data/data/"


def entry_key(inp: Input) -> str:
    """The first word of the entry name: the value of ``verification.verifier_entry`` of its record(s)."""
    return inp.name.split()[0]


def _check_block(record) -> None:
    """Raise when a record or its ``distribution`` block lacks the shape the functions below rely on."""
    def expect(value, kind, what):
        if value is not None and not isinstance(value, kind):
            raise ValueError(f"{what} is no {kind.__name__}")
        return value or kind()
    if not isinstance(record, dict):
        raise ValueError("the record is no dict")
    expect(record.get("verification"), dict, "verification")
    expect(record.get("acquisition"), dict, "acquisition")
    block = expect(record.get("distribution"), dict, "distribution")
    for step in expect(block.get("steps"), list, "steps"):
        expect(step, dict, "a step")
    for entry in expect(expect(block.get("version_used"), dict, "version_used").get("files"), list, "files"):
        if not all(expect(entry, dict, "a file").get(key) for key in ("path", "sha256", "bytes")):
            raise ValueError("a file lacks path, sha256 or bytes")


def load_records(records_dir: Optional[str] = None):
    """``(records, problem)`` from the YAML files of the data registry.

    ``problem`` is "" when every record was read, else a short reason (no folder, no PyYAML, the names of the
    records that failed). A record that fails never stops the others; the caller says the problem once. The
    records are read with ``yaml`` alone (no schema check): the check must run in a fresh clone and on a machine
    that has nothing but PyYAML.
    """
    folder = records_dir if records_dir is not None else os.path.join(add_repo_root_to_path(), RECORDS_DIRECTORY)
    try:
        import yaml
    except ImportError:
        return [], "PyYAML is not installed"
    if not os.path.isdir(folder):
        return [], f"no data records folder at {folder}"
    records: List[dict] = []
    unreadable: List[str] = []
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".yml"):
            continue
        try:
            with open(os.path.join(folder, name), encoding="utf-8") as handle:
                record = yaml.safe_load(handle)
            _check_block(record)
        except Exception:  # noqa: BLE001 - any broken record is reported by name, never stops the check
            unreadable.append(name)
            continue
        records.append(record)
    return records, (f"unreadable record(s): {', '.join(unreadable)}" if unreadable else "")


def _recorded_files(record: dict) -> List[dict]:
    return ((record.get("distribution") or {}).get("version_used") or {}).get("files") or []


def _is_file_of(inp: Input, recorded_path: str) -> bool:
    """Whether a path of a record (below ``eqasim-data/data/``) is the file of the entry or lies in its folder."""
    if os.path.isabs(inp.rel_path):
        return os.path.normcase(inp.rel_path) == os.path.normcase(os.path.abspath(recorded_path))
    path = recorded_path.removeprefix(RECORDED_PATH_PREFIX)
    if inp.glob:
        folder = inp.rel_path.rstrip("/") + "/"
        return path.startswith(folder) and (not inp.required_files or path[len(folder):] in inp.required_files)
    return path in (inp.rel_path, *inp.alt_paths)


def records_of(inp: Input, records: List[dict]) -> List[dict]:
    """The records that list the file of the entry in ``version_used.files``, else those that name the entry.

    The path comes first: a record can name the entry of another file that it is computed from.
    """
    by_path = [record for record in records
               if any(_is_file_of(inp, str(entry["path"])) for entry in _recorded_files(record))]
    if os.path.isabs(inp.rel_path):
        # A custom annual bundle must never inherit the census download instructions.
        return by_path
    return by_path or [record for record in records
                       if str((record.get("verification") or {}).get("verifier_entry")) == entry_key(inp)]


PRODUCTION = "popsim_mid"
WORKFLOWS = (PRODUCTION, "popsim_open", "simple_ipf_open")
#: Reader name of the run config given with ``--config``.
RUN = "run"


def load_ways(pipeline: Optional[str] = None, run_nodes: Optional[set] = None):
    """``({dataset: readers}, problem)`` from the registries and the stage graphs of this checkout.

    The readers are the workflows whose stored graph reads the dataset, and ``RUN`` when a stage in ``run_nodes``
    (the stages of a run config of ``pipeline``) does.
    """
    try:
        root = add_repo_root_to_path()
        from braunschweig.documentation import distribution
        context = distribution.load_facts(root)
        empty = [name for name, nodes in context.pipeline_nodes.items() if not nodes]
        if empty:
            return {}, f"no stage graph for {', '.join(empty)}"
        ways = {}
        for record in context.datasets:
            dataset = record["dataset"]
            ways[dataset] = distribution.pipelines_needing(dataset, context, build_sources=False)
            if run_nodes and distribution.needed_in_graph(dataset, pipeline, run_nodes, context, build_sources=False):
                ways[dataset] += (RUN,)
        return ways, ""
    except Exception as error:  # noqa: BLE001 - the check must run without the registries; the caller says it
        return {}, f"{type(error).__name__}: {error}"


def run_config(config_paths: List[str]) -> dict:
    """Read the run settings from one complete file or a base and an overlay."""
    import yaml
    add_repo_root_to_path()
    from braunschweig.config_compose import deep_merge
    merged: dict = {}
    for path in config_paths:
        with open(path, encoding="utf-8") as handle:
            merged, _ = deep_merge(merged, yaml.safe_load(handle) or {})
    return merged.get("config") or {}


def pipeline_of(config: dict) -> str:
    from braunschweig.population.methods import DEFAULT_POPULATION_METHOD, is_valid_method
    method = config.get("braunschweig.population.method", DEFAULT_POPULATION_METHOD)
    if not is_valid_method(method):
        raise ValueError(f"unknown braunschweig.population.method {method!r}")
    return method


def configured_cell_columns(config: dict) -> List[str]:
    """``census_cell_columns`` with the run's own ``private_households_only``.

    The 2025 grid holds residents of private households only and has no column of the persons outside them, which
    the census runs need (ADR-0312).
    """
    add_repo_root_to_path()
    from braunschweig.popsim.stage import config_keys as ck

    key = ck.KEY_PRIVATE_HOUSEHOLDS_ONLY
    return census_cell_columns({**production_popsim_flags(), key: config.get(key, ck.PRIVATE_HOUSEHOLDS_ONLY_DEFAULT)})


def configured_input(inp: Input, config: dict) -> Input:
    """Use the same prepared tables as the run, retaining the catalog's column checks."""
    key = entry_key(inp)
    prefix = "braunschweig.population.popsim."
    if key in ("H1a", "H1b"):
        path = config.get(prefix + ("cells_100m_path" if key == "H1a" else "cells_1km_path"))
        if key == "H1a":
            inp = replace(inp, column_source=lambda: configured_cell_columns(config))
    elif key in ("H2a", "H2b", "H2c"):
        directory = config.get(prefix + "kreis_controls_dir")
        filename = os.path.basename(inp.rel_path)
        path = directory and os.path.join(directory, filename)
        if config.get(prefix + "regional_release"):
            table = filename.removesuffix(".parquet")
            inp = replace(inp, column_source=lambda: kreis_table_columns(table, annual=True))
    else:
        return inp
    if not path or os.path.normpath(path) == os.path.normpath(os.path.join("eqasim-data/data", inp.rel_path)):
        return inp
    # These settings are relative to the run directory, not to --data-path.
    return replace(inp, rel_path=os.path.abspath(path), name=inp.name.replace("CleanCensus 2022,", "Configured"),
                   source="Install the prepared census bundle specified by this run configuration. "
                          "See docs/population/DATA_LAYOUT.md#optional-annual-estimates.")


def stages_of(config_paths: List[str]) -> set:
    """The stages this run config resolves to (needs synpp, takes about half a minute, runs no stage)."""
    root = add_repo_root_to_path()
    from braunschweig.documentation import dag
    if len(config_paths) > 2:
        raise ValueError("at most a base and an overlay")
    with contextlib.redirect_stdout(io.StringIO()):  # synpp prints its own progress
        return set(dag.extract(root, *[os.path.abspath(path) for path in config_paths])["nodes"])


def is_required(inp: Input, records: List[dict], ways: dict, pipeline: Optional[str], *, run: bool = False) -> bool:
    """Whether the full configuration of ``pipeline`` needs the entry, or with ``run`` the run config behind ``RUN``.

    Without a pipeline every entry counts that is not optional or that one of the three workflows needs.
    ``Input.optional`` states it for production, the registries correct it. An entry that is read is required, except
    an optional one that production reads without its record saying ``production: required``. An entry that is not
    read is not required, except for ``popsim_mid`` when its record says ``production: required`` and no stage record
    of production names it: the stage records have a gap then. An entry without a record keeps what
    ``Input.optional`` says.
    """
    own = [record for record in records_of(inp, records) if record.get("dataset") in ways]
    if not own:
        return not inp.optional
    if pipeline is None:
        return not inp.optional or any(is_required(inp, records, ways, way) for way in WORKFLOWS)
    readers = {way for record in own for way in ways[record["dataset"]]}
    in_production = any((record.get("requirements") or {}).get("production") == "required" for record in own)
    if (RUN if run else pipeline) in readers:
        return not inp.optional or in_production or PRODUCTION not in readers
    return not inp.optional and pipeline == PRODUCTION and in_production and PRODUCTION not in readers


def route_lines(inp: Input, records: List[dict]) -> List[str]:
    """Checklist lines from the ``distribution`` blocks of the records of ``inp``: route, then the steps.

    A record without a block adds nothing. A record without steps adds its recorded source, but only for an entry
    that keeps no ``source`` text of its own.
    """
    lines: List[str] = []
    for record in records_of(inp, records):
        block = record.get("distribution") or {}
        if not block.get("route"):
            continue
        lines.append(f"    Route:  {block['route']} (data record {record.get('dataset')})")
        steps = block.get("steps") or []
        for number, step in enumerate(steps, start=1):
            where = step.get("page") or step.get("file")
            lines.append(f"    Step {number}: {' '.join(str(step.get('action', '')).split())}"
                         + (f" ({where})" if where else ""))
        if not steps and not inp.source:
            recorded = (record.get("acquisition") or {}).get("source")
            if recorded:
                lines.append(f"    Recorded source: {' '.join(str(recorded).split())}")
    return lines


def version_rows(results: list, records: List[dict], data_path: str) -> List[str]:
    """One line per recorded file of every OK entry, or one that says why there is nothing to compare.

    A file belongs to an entry by its path, because several entries can share one key and one record.
    ``version_status`` reads the size first and hashes only when the size matches.
    """
    add_repo_root_to_path()
    from braunschweig.documentation import distribution

    rows: List[str] = []
    for inp in (result["input"] for result in results if result["status"] == "OK"):
        own = records_of(inp, records)
        files = [entry for record in own for entry in _recorded_files(record) if _is_file_of(inp, str(entry["path"]))]
        if not files:
            reason = "its data record holds no hash of this file" if own else "no data record names this entry"
            rows.append(f"  [NO RECORDED VERSION] {inp.name:<55} -> {inp.rel_path}  ({reason})")
        for entry in files:
            path = (Path(inp.rel_path) if os.path.isabs(inp.rel_path)
                    else distribution.local_path(str(entry["path"]), data_path))
            status = distribution.version_status(path, entry)
            tag = {"same": "[SAME VERSION]", "other_version": "[OTHER VERSION]",
                   "missing": "[NOT AT RECORDED PATH]"}[status]
            rows.append(f"  {tag} {inp.name:<55} -> {entry['path']}")
    return rows


# --------------------------------------------------------------------------- #
# --check-urls mode: is each documented DOWNLOAD SOURCE still reachable?
#
# Deliberately separate from the file-presence mode above: it touches no local
# data, so it is the only one of the two questions a CI runner can answer.
# --------------------------------------------------------------------------- #

#: Several statistical portals reject the default python-requests agent outright.
#: A browser agent is not evasion here -- these are public download pages whose
#: files we are documented to fetch by hand.
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0 Safari/537.36"
)
_URL_TIMEOUT_SECONDS = 30
#: Attempts per HTTP method (so 2 = one retry). Kept small: the run is a weekly
#: cron over ~20 hosts, and a source that needs more than one retry to answer is
#: itself worth reporting.
_URL_ATTEMPTS = 2


def url_from_source(source: str) -> Optional[str]:
    """Extract the download URL from an :class:`Input`'s ``source`` field, if any.

    ``source`` is documentation prose in the general case. Three shapes occur:
    a bare URL; a URL followed by a parenthesised hint (e.g. B11's
    ``"https://... (run python scripts/download_regiostar.py)"``); and pure prose
    with no URL at all (e.g. B10's ``"infas mobility report - provided by ZGB"``).

    The first whitespace-delimited token is therefore tested rather than the whole
    string: taking the whole string would classify every URL-plus-hint entry as
    prose and silently shrink the check to a third of the catalog. Trailing
    punctuation is stripped so a URL ending a sentence or a list item
    (``"https://x.de, alternatively ..."``) still resolves. Returns ``None`` when
    the leading token is not an ``http(s)`` URL, which the caller reports as an
    explicit SKIPPED line (no silent omissions). A URL that merely appears LATER in
    the prose (``"see https://x.de"``) is deliberately not extracted: the leading
    token is the documented convention, and scanning prose for URLs would start
    fetching whatever an unrelated sentence happens to mention.
    """
    tokens = source.split()
    leading = tokens[0].rstrip(",;.") if tokens else ""
    if leading.startswith("http://") or leading.startswith("https://"):
        return leading
    return None


def probe_url(url: str, cache: dict) -> dict:
    """Probe ONE distinct URL for reachability, memoised in ``cache`` by URL.

    Deduplication is not an optimisation: several inputs legitimately share a
    source page (the six A3 ENTD files, both regionalstatistik tables, both
    Pendleratlas exports, both INKAR entries), so probing per INPUT would hit one
    host up to six times with up to four requests each and turn a single outage
    into six identical failure lines. The catalog stays one entry per FILE (the
    file-presence mode needs that); only the network work is shared.

    A non-2xx/3xx HEAD is never sufficient to declare a source dead: several
    statistical portals answer GET but not HEAD (or rate-limit HEAD), so the check
    retries and then falls back to a RANGED GET (one byte) before failing.

    Returns ``{"ok", "detail", "saw_http_status"}``. ``saw_http_status`` is False
    when NO attempt ever reached HTTP -- a TLS / DNS / timeout transport failure,
    whose remediation is not "fix the URL" (see the caller).
    """
    if url in cache:
        cached = dict(cache[url])
        cached["detail"] = f"{cached['detail']} [reused for this URL]"
        return cached

    import requests   # imported lazily so the file-presence mode needs no dependency

    session = requests.Session()
    session.headers.update({"User-Agent": _USER_AGENT})
    attempts: List[str] = []
    saw_http_status = False

    def _try(method: str, **kwargs) -> bool:
        """Run one method up to ``_URL_ATTEMPTS`` times; return True on success."""
        nonlocal saw_http_status
        for attempt in range(1, _URL_ATTEMPTS + 1):
            try:
                response = session.request(
                    method, url, timeout=_URL_TIMEOUT_SECONDS,
                    allow_redirects=True, **kwargs
                )
                saw_http_status = True
                note = f"{method} {response.status_code}"
                attempts.append(f"{note} (attempt {attempt})")
                if response.status_code < 400:
                    return True
            except Exception as exc:                      # noqa: BLE001 - any transport error
                # Keep the message, not just the class: SSLError(ASN1: NOT_ENOUGH_DATA)
                # and SSLError(CERTIFICATE_VERIFY_FAILED) are different diagnoses, and
                # the class name alone hides which one happened.
                message = " ".join(str(exc).split())[:160]
                attempts.append(f"{method} {type(exc).__name__}: {message} (attempt {attempt})")
        return False

    ok = _try("HEAD")
    if not ok:
        # Ranged GET: ask for a single byte so a large file is not downloaded just
        # to prove the URL resolves.
        ok = _try("GET", headers={"Range": "bytes=0-0"}, stream=True)
    session.close()

    result = {"ok": ok, "detail": "; ".join(attempts), "saw_http_status": saw_http_status}
    cache[url] = result
    return dict(result)


def check_url(inp: Input, cache: Optional[dict] = None) -> dict:
    """Resolve one input's download source to a reachability status.

    Statuses: ``OK`` (the source answered), ``UNREACHABLE`` (it did not), or
    ``SKIPPED`` (there is no public URL to check -- restricted delivery, locally
    generated file, or a prose-only source). Every skip and every retry carries
    its reason into ``detail`` so the run's output explains itself.
    """
    if inp.restricted:
        return {"input": inp, "status": "SKIPPED", "url": "", "saw_http_status": False,
                "detail": "restricted delivery (obtain via the usage agreement, no public URL)"}
    if inp.generated:
        return {"input": inp, "status": "SKIPPED", "url": "", "saw_http_status": False,
                "detail": "generated locally by the listed script (no public URL)"}

    url = url_from_source(inp.source)
    if url is None:
        return {"input": inp, "status": "SKIPPED", "url": "", "saw_http_status": False,
                "detail": "not-a-URL (prose source; acquire by hand per the data record in docs/registry/data/)"}

    probe = probe_url(url, cache if cache is not None else {})
    return {
        "input": inp, "status": "OK" if probe["ok"] else "UNREACHABLE", "url": url,
        "detail": probe["detail"], "saw_http_status": probe["saw_http_status"],
    }


def run_url_check() -> int:
    """Check every input's download source and return the process exit code.

    Exit 1 when any NON-optional public source is unreachable; an ``optional=True``
    input's failure is a warning that does not fail the run (the pipeline runs
    without it). MATSim-only sources are included unconditionally -- unlike the
    file-presence mode, where group D is gated behind ``--matsim`` because the data
    may legitimately be absent, an unreachable source URL is a documentation defect
    at any scale.
    """
    print("Checking reachability of the documented Braunschweig download sources.")
    print(f"(HEAD then ranged GET, {_URL_ATTEMPTS} attempts each, "
          f"{_URL_TIMEOUT_SECONDS}s timeout, browser User-Agent)\n")

    # One shared cache so a source page used by several inputs is probed ONCE.
    cache: dict = {}
    results = [check_url(inp, cache) for inp in INPUTS]
    for r in results:
        inp = r["input"]
        tag = {"OK": "[OK]         ", "UNREACHABLE": "[UNREACHABLE]",
               "SKIPPED": "[SKIPPED]    "}[r["status"]]
        optional = " (optional)" if inp.optional else ""
        print(f"  {tag} {inp.name:<55}{optional}")
        if r["url"]:
            print(f"                {r['url']}")
        print(f"                {r['detail']}")

    ok = [r for r in results if r["status"] == "OK"]
    skipped = [r for r in results if r["status"] == "SKIPPED"]
    dead_required = [r for r in results
                     if r["status"] == "UNREACHABLE" and not r["input"].optional]
    dead_optional = [r for r in results
                     if r["status"] == "UNREACHABLE" and r["input"].optional]
    # Both counts are reported: the catalog is one entry per FILE, so "18 reachable"
    # over 13 distinct sources would otherwise overstate how much was actually probed.
    n_distinct = len({r["url"] for r in results if r["url"]})

    print(f"\nSummary: {len(results)} inputs over {n_distinct} distinct sources -- "
          f"{len(ok)} reachable, "
          f"{len(dead_required)} unreachable (required), "
          f"{len(dead_optional)} unreachable (optional, warning only), "
          f"{len(skipped)} skipped (no public URL).")

    for r in dead_optional:
        print(f"WARNING: optional source unreachable: {r['input'].name} -> {r['url']}")
    if dead_required:
        print("\n=== Unreachable REQUIRED sources ===")
        for r in dead_required:
            inp = r["input"]
            print(f"\n[!] {inp.name}")
            print(f"    URL:      {r['url']}")
            print(f"    Attempts: {r['detail']}")
            if inp.notes:
                print(f"    Note:     {inp.notes}")
        print(f"\nExit 1: {len(dead_required)} required download source(s) unreachable.")
        # A moved/renamed source and a blocked/broken transport need OPPOSITE actions,
        # and only the exception shape distinguishes them. Prescribing "fix the URL" for
        # a TLS-intercepting proxy sends the reader to edit a URL that is perfectly fine.
        if any(r["saw_http_status"] for r in dead_required):
            print("Some failures returned an HTTP status: for those, the source likely moved "
                  "or was renamed -- fix the URL here AND in "
                  "docs/registry/data/<dataset>.yml.")
        if any(not r["saw_http_status"] for r in dead_required):
            print("Some failures produced NO HTTP status at all: transport error "
                  "(TLS/DNS/timeout), not an HTTP 4xx/5xx -- see "
                  "docs/codebase/notes/ci-data-availability-checks.md.")
        return 1
    print("Exit 0: every required Braunschweig download source is reachable.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-path", default="eqasim-data/data")
    parser.add_argument("--matsim", action="store_true", help="Also check MATSim-only inputs (group D)")
    parser.add_argument(
        "--check-urls", action="store_true",
        help="Instead of local file presence, check that the documented download source "
             "URLs are still reachable (needs network, touches no data; used by CI).",
    )
    parser.add_argument(
        "--versions", action="store_true",
        help="Also compare every present file with the version the data record says the reference run read "
             "(distribution.version_used.files): [SAME VERSION], [OTHER VERSION] or [NO RECORDED VERSION]. Reads "
             "and hashes the files, which takes time for large ones; never changes the exit code.",
    )
    workflow = parser.add_mutually_exclusive_group()
    workflow.add_argument(
        "--pipeline", default=None, choices=WORKFLOWS,
        help="Ask only for what the full configuration of this workflow reads (popsim_mid is production). A missing "
             "file that no stage of it reads is listed as [NOT NEEDED] and does not stop a run. Without --pipeline "
             "and --config everything counts that some workflow needs.",
    )
    workflow.add_argument(
        "--config", nargs="+", default=None, metavar="YML",
        help="Ask only for what the stages of this run config read (one complete file, or a base and an overlay). "
             "Needs synpp and about half a minute; if the stages cannot be resolved, the strict list counts.",
    )
    parser.add_argument(
        "--records-dir", default=None,
        help="Folder of the data records that name routes and versions (default: docs/registry/data of this checkout).",
    )
    args = parser.parse_args()

    if args.check_urls:
        return run_url_check()

    data_path = os.path.abspath(args.data_path)
    print(f"Checking Braunschweig inputs in: {data_path}\n")
    records, records_problem = load_records(args.records_dir)
    if records_problem:
        print(f"Note: cannot name the routes of the missing inputs ({records_problem}); "
              "the checklist shows the source texts only.\n")

    pipeline, run_nodes = args.pipeline, None
    config = {}
    what = f"the workflow {pipeline} reads" if pipeline else "some workflow needs"
    if args.config:
        config_name = " + ".join(args.config)
        try:
            config = run_config(args.config)
            pipeline = pipeline_of(config)
            run_nodes = stages_of(args.config)
            what = f"the stages of {config_name} read ({pipeline})"
        except Exception as error:  # noqa: BLE001 - the strict list is the safe answer, and the line names it
            pipeline = None
            print(f"Note: cannot resolve the stages of {config_name} ({type(error).__name__}: {error}).\n")
    ways, ways_problem = load_ways(pipeline, run_nodes)
    if ways_problem:
        print(f"Note: cannot read which inputs a workflow needs ({ways_problem}); every entry that is not "
              "optional counts as required.\n")
    else:
        print(f"Required is what {what}.\n")

    def required(inp: Input) -> bool:
        return is_required(inp, records, ways, pipeline, run=run_nodes is not None)

    syn_results, matsim_results = [], []
    for inp in INPUTS:
        r = check(configured_input(inp, config), data_path)
        (matsim_results if inp.matsim_only else syn_results).append(r)

    def render(title: str, rows):
        print(f"=== {title} ===")
        for r in rows:
            inp = r["input"]
            if r["status"] == "OK":
                tag = "[OK]        "
            elif not inp.optional and not required(inp):
                tag = "[NOT NEEDED]"
            elif inp.restricted:
                tag = "[RESTRICTED]"
            elif inp.generated:
                tag = "[GENERATED] "
            elif not required(inp):
                tag = "[OPTIONAL]  "
            else:
                tag = "[MISSING]   "
            detail = f"{r['size_mb']:.1f} MB" if r["status"] == "OK" else r["detail"]
            print(f"  {tag} {inp.name:<55} -> {inp.rel_path}  ({detail})")
        print()

    render("synthesis.output (required + optional)", syn_results)
    if args.matsim:
        render("matsim.output (optional)", matsim_results)

    missing_required = [
        r for r in syn_results if r["status"] != "OK" and required(r["input"])
    ]
    if args.matsim:
        missing_required += [
            r for r in matsim_results if r["status"] != "OK" and required(r["input"])
        ]

    missing_optional = [
        r
        for r in syn_results + (matsim_results if args.matsim else [])
        if r["status"] != "OK" and r["input"].optional and not required(r["input"])
    ]

    if missing_required or missing_optional:
        print("=== Download checklist (missing inputs) ===")
        for r in missing_required:
            inp = r["input"]
            print(f"\n[ ] {inp.name}")
            print(f"    Target: {os.path.join(data_path, inp.rel_path)}")
            if inp.source:
                print(f"    Source: {inp.source}")
            for line in route_lines(inp, records):
                print(line)
            if inp.notes:
                print(f"    Note:   {inp.notes}")
        if missing_optional:
            print("\n--- optional ---")
            for r in missing_optional:
                inp = r["input"]
                print(f"\n[?] {inp.name}")
                print(f"    Target: {os.path.join(data_path, inp.rel_path)}")
                if inp.source:
                    print(f"    Source: {inp.source}")
                for line in route_lines(inp, records):
                    print(line)
                if inp.notes:
                    print(f"    Note:   {inp.notes}")

    if args.versions:
        print("\n=== Versions of the present files (--versions) ===")
        print("Note: hashing large files takes time (a file is read only when its size matches the record).")
        try:
            for row in version_rows(syn_results + (matsim_results if args.matsim else []), records, data_path):
                print(row)
        except ImportError as error:
            print(f"Cannot compare versions: the documentation package cannot be imported ({error}).")
        print()

    if missing_required:
        return 1
    print("All required Braunschweig inputs are present.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
