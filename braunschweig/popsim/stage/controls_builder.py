"""Control-frame assembly: the PopulationSim controls.csv frame plus the derived
per-control aggregation map, source-column list and per-Kreis census-column map.

- :func:`build_controls_df` -- the PopulationSim ``controls.csv`` frame, either
  read from the hand-edited CSV or rendered from the typed catalog
  (``braunschweig.popsim.control_spec``).
- :func:`_kreis_controls_map` -- maps each KREIS control to its census_source
  columns, keyed by the ``control_totals_KREIS.csv`` column name.
- :func:`person_band_census_columns` -- the 18 age-x-sex 100m band census-source
  column names (tier0 backbone), used to derive the per-Kreis PERSON total.
- :func:`person_total_by_kreis` -- per-Kreis PERSON total summed over the 18
  age-x-sex band columns.
- :func:`person_total_by_kreis_age_range` -- per-Kreis PERSON total for ages in
  ``[min_age, max_age]`` (inclusive), summed over the single-year age columns.
- :func:`person_total_by_kreis_min_age` -- per-Kreis PERSON total restricted to
  age >= ``min_age``; delegates to ``person_total_by_kreis_age_range``.
- :func:`universe_age_census_columns` -- the single-year age columns those two
  helpers need, derived from the ACTIVE registry entries' own age bounds; the
  stage adds them to the parquet load set.
- :func:`_grid_geography_controls` -- keep only controls sourced from the GRID
  parquet (ZENSUS100m / ZENSUS1km), excluding KREIS-geography Tier-3 controls.
- :func:`build_aggregation_map` -- the multi-column aggregation map for the
  active controls (catalog source only).
- :func:`build_source_columns` -- the raw census parquet columns to load for
  the active controls (catalog source only).
- :func:`surroundings_source_columns` -- the census columns behind the building-type and tenure
  targets by surroundings (issue #927).

Extracted verbatim from the stage module (``__init__``); see the package
docstring for the stage-level context.
"""

import pandas as pd

from braunschweig.popsim import school_age

# Inclusive upper bound of the single-year ``{M,F}_AGE_<year>`` census columns in the
# prepared-cell parquet (ages 0..100; the top column is the open 100+ class). Stated ONCE
# here because THREE places must agree on it or the loaded columns and the denominator
# they are summed into describe different universes: the load-set builder
# (:func:`universe_age_census_columns`), the min_age denominator
# (:func:`person_total_by_kreis_min_age`) and ``employment_grid.select_load_columns`` /
# ``per_cell_employment_targets`` (which carry the same 100 as their own default).
SINGLE_YEAR_MAX_AGE = 100


def build_controls_df(*, controls_source="csv", controls_path=None, seed="mid", tiers=("tier0",),
                      employment_grid=False, ownership_grid=False, kreis_control_names=(),
                      status_kreis=False, importance_profile="uniform",
                      fine_teen_age_bands=True, family_controls="zensus_family5",
                      building_type_control="own_dwelling", vocational_from_15=False):
    """Return the PopulationSim controls.csv frame.

    controls_source="csv": read the hand-edited file at controls_path (committed in
    environments/populationsim/configs/; byte-identical). controls_source="catalog": render the seed-filtered
    catalog via control_spec (the new source of truth).

    tiers: tuple of tier names to include when controls_source="catalog". Default
    ("tier0",) reproduces the pre-Task-7 baseline byte-identically.

    employment_grid: when True (catalog source only), append the age-group x
    sex-resolved 100m employment controls (EMPLOYED_{M,F}_{16_29,...,60plus}_agg) to the
    catalog. Default False = byte-identical to the pre-employment-grid catalog.

    ownership_grid: when True (catalog source only), append the nine ZENSUS1km car/bike
    ownership shape controls (OWN_CARS_{0,1,2,3plus}_agg + OWN_BIKES_{0,1,2,3,4plus}_agg,
    issue #240) to the catalog. Default False = byte-identical to the pre-#240 catalog.
    The hand-edited CSV source cannot express them, so csv + ownership_grid is a
    fail-fast error (a silently inert flag would ship a grid nobody constrains).

    kreis_control_names: names of the active KREIS attribute-control REGISTRY entries
    (kreis_attribute_control.REGISTRY), or the active entries themselves (a substituted variant
    keeps its own categories, ADR-0228), to render as GEO_KREIS controls (catalog
    source only), e.g. ("economic_status", "number_of_cars"). Default () = none appended
    (byte-identical). The hand-edited CSV source cannot express these controls, so a
    non-empty kreis_control_names with controls_source="csv" is a fail-fast error (no
    silent drop of a requested control).

    status_kreis: backward-compat alias for kreis_control_names=("economic_status",).
    Default False. Kept so existing callers/tests stay byte-identical.

    fine_teen_age_bands: when True (default, issue #320) the tier0 10-19 age x sex controls
    are replaced by 10-15 / 16-17 / 18-19. MUST carry the same value as the
    build_source_columns / build_aggregation_map calls in the same run, or the rendered
    controls.csv and the loaded/derived cell columns disagree.

    importance_profile: a key of control_spec.IMPORTANCE_PROFILES selecting per-group
    PopulationSim importance weights. Default "uniform" leaves every control's importance
    untouched (byte-identical). Applied to BOTH sources after the frame is built.

    family_controls: one of control_spec.FAMILY_CONTROLS_MODES (issue #659, config key
    family_controls). The default "zensus_family5" keeps the catalog unchanged; the other modes
    need the catalog source (the hand-edited CSV cannot drop or add the family controls, so
    csv + another mode is a fail-fast error).

    building_type_control: one of control_spec.BUILDING_TYPE_CONTROL_MODES (issue #927, config key
    building_type_control). The default "own_dwelling" keeps the catalog unchanged; "surroundings"
    needs the catalog source, as the other family_controls modes do.

    vocational_from_15: the three vocational degree controls count persons from 15 only (issue #927, config
    key seed_resolve_vocational_degree; control_spec.tier3_controls). Catalog only.
    """
    from braunschweig.popsim import control_spec as cs
    # status_kreis is the historical alias for the economic_status entry.
    effective_kreis_names = list(kreis_control_names)
    if status_kreis and "economic_status" not in {getattr(n, "name", n) for n in effective_kreis_names}:
        effective_kreis_names.append("economic_status")
    if controls_source == "csv":
        if effective_kreis_names:
            raise ValueError(
                "KREIS attribute controls require controls_source='catalog'; the hand-edited "
                f"controls.csv cannot express {[getattr(n, 'name', n) for n in effective_kreis_names]}.")
        if ownership_grid:
            raise ValueError(
                "ownership_grid_1km requires controls_source='catalog'; the hand-edited "
                "controls.csv cannot express the ZENSUS1km ownership controls.")
        if family_controls != cs.FAMILY_CONTROLS_ZENSUS_FAMILY5:
            raise ValueError(
                f"family_controls={family_controls!r} requires controls_source='catalog'; the "
                "hand-edited controls.csv cannot change its family controls.")
        if building_type_control != cs.BUILDING_TYPE_CONTROL_OWN_DWELLING:
            raise ValueError(
                f"building_type_control={building_type_control!r} requires controls_source='catalog'; "
                "the hand-edited controls.csv cannot change its building-type and tenure controls.")
        if vocational_from_15:
            raise ValueError(
                "vocational_from_15 requires controls_source='catalog'; the hand-edited controls.csv "
                "cannot change its vocational degree controls.")
        df = pd.read_csv(controls_path, sep=";")
    elif controls_source == "catalog":
        catalog = cs.full_catalog(include_tiers=tiers, include_employment_grid=employment_grid,
                                  include_ownership_grid=ownership_grid,
                                  kreis_control_names=effective_kreis_names,
                                  fine_teen_age_bands=fine_teen_age_bands,
                                  family_controls=family_controls,
                                  building_type_control=building_type_control,
                                  vocational_from_15=vocational_from_15)
        df = cs.render_catalog_csv(cs.controls_for_seed(catalog, seed), seed)
    else:
        raise ValueError(f"unknown controls_source {controls_source!r}")
    return cs.apply_importance_profile(df, importance_profile)


def _kreis_controls_map(controls):
    """Map each KREIS control to its census_source columns, keyed by the column name
    the control_totals_KREIS.csv must carry.

    The key is the control_field ``f"{name}_{geography}"`` (e.g. ``employed_KREIS``) --
    the SAME name render_catalog_csv writes into controls.csv, and what PopulationSim
    looks up in the control-totals table. The grid path achieves this via the geography
    column suffix (build_control_totals); the KREIS path must mirror it here, else
    PopulationSim errors ``<field> not in index``.
    """
    return {f"{c.name}_{c.geography}": tuple(c.census_source) for c in controls}


def person_band_census_columns(*, fine_teen_age_bands=True):
    """The age-x-sex 100m band census-source column names (tier0 backbone).

    Person-level KREIS attribute controls (e.g. ``trip_class``) partition the per-Kreis
    PERSON total, not the household total. That person total is the per-Kreis sum over ALL
    age-x-sex 100m band controls of the tier0 backbone, whose census-source column names are
    derived HERE from the backbone catalog rather than hardcoded, so a backbone change
    (renamed/added bands) propagates automatically instead of drifting out of sync.

    18 columns without the #320 fine teen bands (9 ten-year bands x 2 sexes, all
    precomputed ``_agg`` columns); 36 with them, because the three fine bands are sourced
    from single-year columns (6 + 2 + 2 per sex) instead of one ``_agg`` column. The SUM is
    the same population either way -- the single-year columns partition the ten-year band
    exactly -- but the column NAMES differ, so ``fine_teen_age_bands`` MUST match the value
    used to build the controls frame and the parquet column selection. Asking for the ON
    columns on a frame loaded for the OFF path raises in :func:`person_total_by_kreis`.
    """
    from braunschweig.popsim import control_spec as cs
    cols: list[str] = []
    for control in cs.tier0_backbone_catalog(fine_teen_age_bands=fine_teen_age_bands):
        if control.geography == cs.GEO_100M and control.seed_table == cs.SEED_TABLE_PERSONS:
            cols.extend(control.census_source)
    return tuple(cols)


def person_total_by_kreis(cells, kreis_by_row, *, fine_teen_age_bands=True):
    """Per-Kreis PERSON total = per-Kreis sum over the age-x-sex 100m band columns.

    Parameters
    ----------
    cells:
        The loaded (ZGB-filtered) cells frame; must carry all 18 band census-source
        columns (:func:`person_band_census_columns`).
    kreis_by_row:
        A Series aligned to ``cells`` giving the 5-digit Kreis code per row (e.g.
        ``cells[ARS][:5]``).

    Returns
    -------
    dict[str, float]
        ``{ars5: person_total}`` summed over the band columns per Kreis.

    Raises
    ------
    RuntimeError
        If any of the band columns is absent from ``cells`` (no silent fallback:
        a person-level control cannot be constrained without the person totals).
    """
    band_cols = list(person_band_census_columns(fine_teen_age_bands=fine_teen_age_bands))
    missing = [c for c in band_cols if c not in cells.columns]
    if missing:
        raise RuntimeError(
            "person_total_by_kreis: a person-level KREIS control is ON but the age-x-sex "
            f"band columns {missing} are absent from the cells frame (has "
            f"{[c for c in band_cols if c in cells.columns]} of {len(band_cols)}); cannot "
            "derive the per-Kreis PERSON total (no silent fallback). If the run has "
            "fine_teen_age_bands OFF, this helper must be called with the same value.")
    return cells.groupby(kreis_by_row)[band_cols].sum().sum(axis=1).to_dict()


def person_total_by_kreis_age_range(cells, kreis_by_row, min_age, max_age):
    """Per-Kreis PERSON total for ages in ``[min_age, max_age]`` (inclusive).

    Sums the single-year ``{M,F}_AGE_<year>`` cell columns (the same age-SHAPE columns
    ``employment_grid`` reads; see its ``_group_cell_pop``) for ``year`` in that inclusive
    range, grouped by Kreis. Unlike :func:`person_total_by_kreis` (which sums the 18
    ten-year age x sex BAND columns), this uses the finer single-year columns so the total
    can be restricted to an arbitrary age boundary that does not align with a ten-year band
    edge -- e.g. "age >= 14" or "6 <= age <= 17" cannot be expressed as a sum of whole
    ``AGE_0_9`` / ``AGE_10_19`` bands.

    Used for KREIS attribute controls whose committed target's shares are reported over an
    age-restricted base (e.g. ``employment_status``: MiD P9 / SrV 14+, feature #172 task 4;
    or an age-RANGE universe such as an education control, Plan B issue #368). Without this
    restriction, persons outside ``[min_age, max_age]`` would be counted into the per-Kreis
    total the category counts partition, silently distorting the target shares -- the same
    universe mismatch as the #97 bug.

    Parameters
    ----------
    cells:
        The loaded (ZGB-filtered) cells frame; expected to carry the single-year
        ``{M,F}_AGE_<year>`` columns.
    kreis_by_row:
        A Series aligned to ``cells`` giving the 5-digit Kreis code per row.
    min_age:
        Inclusive lower age bound in years.
    max_age:
        Inclusive upper age bound in years.

    Returns
    -------
    dict[str, float]
        ``{ars5: person_total}`` summed over the single-year columns with
        ``min_age <= year <= max_age`` per Kreis.

    Raises
    ------
    RuntimeError
        If ANY single-year ``{M,F}_AGE_<year>`` column of ``[min_age, max_age]`` is absent
        from ``cells`` -- a PARTIALLY covered band, not only an empty one (no silent
        fallback). A partial band is the more dangerous case: the sum still succeeds and
        looks plausible, but it is a denominator over a SHORTER universe than the control's
        target shares are reported on, so PopulationSim receives per-Kreis totals that
        contradict the tier-0 100 m age bands with nothing in the log saying so. The
        columns come from the parquet load set the stage resolves
        (:func:`universe_age_census_columns`), so a raise here means that load set and this
        universe have drifted apart, never a data defect the caller could work around.
    """
    expected = [
        f"{prefix}_AGE_{year}"
        for prefix in ("M", "F")
        for year in range(int(min_age), int(max_age) + 1)
    ]
    missing = [c for c in expected if c not in cells.columns]
    if missing:
        missing_years = sorted({int(c.rsplit("_", 1)[1]) for c in missing})
        shown = missing_years if len(missing_years) <= 20 else missing_years[:20] + ["..."]
        raise RuntimeError(
            "person_total_by_kreis_age_range: an age-range-restricted person-level KREIS "
            f"control is ON (ages {min_age}-{max_age}) but {len(missing)} of the "
            f"{len(expected)} single-year age columns {{M,F}}_AGE_<year> of that band are "
            f"absent from the cells frame (missing years: {shown}); cannot derive its "
            "per-Kreis PERSON total over the FULL universe (no silent fallback -- a total "
            "summed over the present years only would be a denominator for a different, "
            "shorter universe than the control's target shares).")
    return cells.groupby(kreis_by_row)[expected].sum().sum(axis=1).to_dict()


def person_total_by_kreis_min_age(cells, kreis_by_row, min_age, *,
                                  single_year_max=SINGLE_YEAR_MAX_AGE):
    """Per-Kreis PERSON total restricted to age >= ``min_age``.

    Delegates to :func:`person_total_by_kreis_age_range` with ``max_age=single_year_max``
    (byte-identical result to before that helper existed); the RuntimeError message is
    rewritten to keep THIS function's name, since it is what a caller of this entry point
    would recognise.

    Used for KREIS attribute controls whose committed target's shares are reported over
    an age-restricted base (e.g. ``employment_status``: MiD P9 / SrV 14+, feature #172
    task 4). Without this restriction, persons below ``min_age`` would be counted into
    the per-Kreis total the category counts partition, silently distorting the target
    shares -- the same universe mismatch as the #97 bug.

    Parameters
    ----------
    cells:
        The loaded (ZGB-filtered) cells frame; expected to carry the single-year
        ``{M,F}_AGE_<year>`` columns.
    kreis_by_row:
        A Series aligned to ``cells`` giving the 5-digit Kreis code per row.
    min_age:
        Inclusive lower age bound in years.
    single_year_max:
        Inclusive upper age bound in years. Default :data:`SINGLE_YEAR_MAX_AGE` (100),
        the same single-year cap ``employment_grid.per_cell_employment_targets`` uses.
        A caller whose frame deliberately carries a SHORTER single-year range (a unit-test
        fixture, say) must pass its own bound here rather than let the delegate raise on
        the columns it never had.

    Returns
    -------
    dict[str, float]
        ``{ars5: person_total}`` summed over the single-year columns with
        ``year >= min_age`` per Kreis.

    Raises
    ------
    RuntimeError
        If ANY single-year ``{M,F}_AGE_<year>`` column for
        ``min_age <= year <= single_year_max`` is absent from ``cells`` -- the delegate's
        complete-coverage guard, inherited unchanged (no silent fallback). This closes a
        latent hole in the ``employment_status`` denominator: its 14+ band was covered only
        by the COINCIDENCE that the fine teen bands supply 14-15 and the employment grid
        16+, so turning either flag off used to shorten the denominator silently.
    """
    try:
        return person_total_by_kreis_age_range(cells, kreis_by_row, min_age, single_year_max)
    except RuntimeError as exc:
        raise RuntimeError(
            str(exc).replace("person_total_by_kreis_age_range", "person_total_by_kreis_min_age")) from None


def age_universe_entries(active_entries, *, single_year_max=SINGLE_YEAR_MAX_AGE):
    """The ACTIVE entries that HAVE an age universe, each with the inclusive single-year
    band its per-Kreis denominator is summed over: ``((entry, lower, upper), ...)``.

    The single home of the "which entries have an age universe, and over which years"
    rule: :func:`universe_age_census_columns` (the parquet load set) and the stage's own
    log line both read it here, so the columns loaded and the entries reported can never
    describe different sets. An entry with no ``max_age`` is capped at ``single_year_max``,
    exactly as :func:`person_total_by_kreis_min_age` caps it.
    """
    entries = []
    for control in active_entries:
        if getattr(control, "level", None) != "person":
            continue
        min_age = getattr(control, "min_age", None)
        max_age = getattr(control, "max_age", None)
        if min_age is None and max_age is None:
            continue
        lower = 0 if min_age is None else int(min_age)
        upper = int(single_year_max) if max_age is None else int(max_age)
        entries.append((control, lower, upper))
    return tuple(entries)


def age_band_by_entry_name(active_entries, *, single_year_max=SINGLE_YEAR_MAX_AGE):
    """``{entry name: (lower, upper)}`` -- the inclusive single-year band each ACTIVE
    age-universe entry's per-Kreis denominator is summed over.

    A thin name-keyed view of :func:`age_universe_entries`, which is the single home of the
    "which entries have an age universe, and over which years" rule that
    :func:`universe_age_census_columns` (the parquet load set) reads too. The stage keys its
    per-Kreis denominator cache on the band returned here rather than on an entry's RAW
    ``(min_age, max_age)`` pair, which has two consequences:

    * the denominator is summed over exactly the years that were LOADED -- deriving the
      band a second time at the derivation site is how the load set and the denominator
      drifted apart before (``education_6_17`` silently computed over ages 10-17); and
    * entries whose universes COINCIDE share one cache entry, because the bounds are
      normalised here (an omitted ``min_age`` is age 0, an omitted ``max_age`` is
      ``single_year_max``) instead of appearing as two distinct raw keys for the same band.

    Entries with no age universe contribute no key; the caller falls back to the all-ages
    per-Kreis total for them (:func:`person_total_by_kreis`).
    """
    return {
        control.name: (lower, upper)
        for control, lower, upper in age_universe_entries(
            active_entries, single_year_max=single_year_max)
    }


def universe_age_census_columns(active_entries, *, single_year_max=SINGLE_YEAR_MAX_AGE):
    """The single-year ``{M,F}_AGE_<year>`` columns the ACTIVE age-restricted person-level
    KREIS attribute controls need as their per-Kreis denominator.

    One entry contributes the columns of its OWN inclusive ``[min_age, max_age]`` universe:
    the exact set :func:`person_total_by_kreis_age_range` (or, for an entry with no upper
    bound, :func:`person_total_by_kreis_min_age`) sums over. The bounds are read off the
    ``kreis_attribute_control.KreisAttributeControl`` entries themselves, never re-listed
    here, so a REGISTRY change (a new universe control, a moved band edge) propagates into
    the parquet load set automatically instead of drifting out of it.

    This exists because the load set the stage would otherwise build carries single-year
    age columns only INCIDENTALLY -- the fine teen bands (ages 10-19) and the employment
    grid (ages 16+) request them for their own reasons. Every universe outside that
    incidental union was therefore unloadable: ``education_0_5`` had NO column of its band
    and raised, and ``education_6_17`` silently lost ages 6-9. The denominator helpers'
    complete-coverage guard now fails loudly on such a gap, and this function is what keeps
    it from ever opening.

    Parameters
    ----------
    active_entries:
        The active REGISTRY entries (``source_resolution.active_kreis_entries``). Entries
        that are not person-level, or that set neither ``min_age`` nor ``max_age``, need no
        single-year column and contribute none.
    single_year_max:
        Inclusive upper bound used for an entry whose ``max_age`` is ``None``. Default
        :data:`SINGLE_YEAR_MAX_AGE`; MUST equal the ``single_year_max`` the matching
        :func:`person_total_by_kreis_min_age` call uses.

    Returns
    -------
    tuple[str, ...]
        The de-duplicated column names in a deterministic order (M before F, ascending
        year), possibly empty when no active entry has an age universe.
    """
    years: set[int] = set()
    for _control, lower, upper in age_universe_entries(
            active_entries, single_year_max=single_year_max):
        years.update(range(lower, upper + 1))
    return tuple(
        f"{prefix}_AGE_{year}" for prefix in ("M", "F") for year in sorted(years)
    )


def _universe_key(control):
    """``(lower, max_age)`` of an age-universe entry, as :func:`apportion_universes` keys it."""
    return (0 if control.min_age is None else int(control.min_age), control.max_age)


def apportion_universes(active_entries, tier3_control_names):
    """The distinct age universes ``(lower, upper | None)`` whose person totals the batch split needs.

    One per age-universe registry entry (:func:`age_universe_entries`) plus
    the age bands of the school-by-age controls and ``(TIER3_PERSON_MIN_AGE, None)``
    for the other Tier-3 controls, sorted.

    Kept for the stage wiring (Task A6): the stage passes this list to
    :func:`add_universe_weight_columns` (and to the parquet load set), then the result to
    :func:`apportion_weight_columns`, so the universes loaded and the universes mapped are one set.
    """
    from braunschweig.popsim import control_spec as cs
    universes = {_universe_key(c) for c, _lo, _hi in age_universe_entries(active_entries)}
    for name in tier3_control_names:
        universes.add(school_age.FIELD_BANDS.get(name, (cs.TIER3_PERSON_MIN_AGE, None)))
    return sorted(universes, key=lambda u: (u[0], 10 ** 6 if u[1] is None else u[1]))


def add_universe_weight_columns(cells, universes):
    """Add one float column ``_universe_persons_<lo>_<hi|plus>`` per distinct age universe.

    Each column is the per-cell sum of the single-year ``M_AGE_<y>`` / ``F_AGE_<y>`` columns of
    ``[lo, hi]`` (``hi=None`` -> up to :data:`SINGLE_YEAR_MAX_AGE`), the same years
    :func:`person_total_by_kreis_age_range` sums. It is the weight column from which a batch's
    share of the Kreis persons OF THAT UNIVERSE is computed.

    Returns ``(cells with the new columns (a copy), {universe: column name})``.

    Raises
    ------
    RuntimeError
        If a needed single-year column is absent (no silent fallback: a partial sum would be the
        share of a shorter universe).
    """
    out = cells.copy()
    column_of = {}
    new_columns = {}
    for lo, hi in universes:
        if (lo, hi) in column_of:
            continue
        upper = SINGLE_YEAR_MAX_AGE if hi is None else int(hi)
        expected = [f"{p}_AGE_{y}" for p in ("M", "F") for y in range(int(lo), upper + 1)]
        missing = [c for c in expected if c not in out.columns]
        if missing:
            raise RuntimeError(
                f"add_universe_weight_columns: age universe {lo}-{hi} needs {len(expected)} "
                f"single-year columns but {len(missing)} are absent ({missing[:4]}...); the "
                "batch share of this universe cannot be derived (no silent fallback).")
        name = f"_universe_persons_{lo}_{'plus' if hi is None else hi}"
        new_columns[name] = out[expected].astype(float).sum(axis=1)
        column_of[(lo, hi)] = name
    return out.assign(**new_columns), column_of


def apportion_weight_columns(active_entries, tier3_control_names, column_of_universe):
    """``{KREIS control name: weight column}`` for every person control with an age universe.

    Keys are control names as in the KREIS controls map (``<column>_KREIS``). Registry entries
    with ``min_age`` / ``max_age`` contribute the control columns of the entry; every name of
    ``tier3_control_names`` gets its school age band or the general Tier-3 universe. Controls without
    an age universe and household controls are NOT in the map: they keep the population or
    household share of the batch.
    """
    from braunschweig.popsim import control_spec as cs
    from braunschweig.popsim.kreis_attribute_control import control_columns
    mapping = {}
    for control, _lo, _hi in age_universe_entries(active_entries):
        column = column_of_universe[_universe_key(control)]
        for name in control_columns(control):
            mapping[f"{name}_{cs.GEO_KREIS}"] = column
    for name in tier3_control_names:
        universe = school_age.FIELD_BANDS.get(name, (cs.TIER3_PERSON_MIN_AGE, None))
        mapping[name] = column_of_universe[universe]
    return mapping


def _grid_geography_controls(controls, cs):
    """Keep only controls sourced from the GRID parquet (ZENSUS100m / ZENSUS1km).

    The grid column load + aggregation read columns from the prepared 100m parquet.
    KREIS-geography Tier-3 controls (employment/education) carry census_source columns
    that live in the imported kreis table, NOT the grid -- including them here would
    request Kreis-census columns from the grid (spurious WARNINGs + bogus all-zero
    columns). Their KREIS totals are built separately via folders.build_kreis_control_totals.
    """
    grid_geos = (cs.GEO_100M, cs.GEO_1KM)
    return [c for c in controls if c.geography in grid_geos]


def build_aggregation_map(*, controls_source="csv", controls_path=None, seed="mid", tiers=("tier0",),
                          fine_teen_age_bands=True, family_controls="zensus_family5",
                          building_type_control="own_dwelling"):
    """Return the multi-column aggregation map for the active controls.

    For ``controls_source="catalog"``: derives the aggregation map from the typed
    catalog -- maps ``{derived_name: source_cols}`` for controls whose name is NOT
    a raw parquet column (i.e. multi-source / derived names like
    ``building_type_ein_zweifamilienhaus``).  Empty dict for tier0-only (all controls
    are single-source identity -> no aggregation needed).

    For ``controls_source="csv"``: returns an empty dict (the CSV hand-edited file
    does not carry census_source metadata; caller handles no aggregation).

    The returned map is consumed by
    :func:`braunschweig.popsim.prepared_cells.add_aggregated_controls`.

    ``family_controls`` (#659): the family controls of the catalog, as in
    :func:`build_controls_df`; the default is the legacy set. ``building_type_control`` (#927)
    likewise: the "surroundings" columns are computed per cell and need no aggregation.
    """
    if controls_source != "catalog":
        return {}
    from braunschweig.popsim import control_spec as cs
    catalog = cs.full_catalog(include_tiers=tiers, fine_teen_age_bands=fine_teen_age_bands,
                              family_controls=family_controls,
                              building_type_control=building_type_control)
    active = _grid_geography_controls(cs.controls_for_seed(catalog, seed), cs)
    return cs.build_aggregation_map(active)


def build_source_columns(*, controls_source="csv", controls_df=None, seed="mid", tiers=("tier0",),
                         fine_teen_age_bands=True, family_controls="zensus_family5",
                         building_type_control="own_dwelling"):
    """Return the RAW census parquet columns to load for the active controls.

    For ``controls_source="catalog"``: returns the union of all census_source columns
    of the active seed-filtered controls.  For single-source identity controls
    (tier0) this equals the current ``control_base_columns`` output exactly.

    For ``controls_source="csv"``: returns None (caller uses control_base_columns as
    today).

    ``family_controls`` (#659): the family controls of the catalog, as in
    :func:`build_controls_df`. Outside the legacy set the four census family-type columns are not
    loaded; the minor-child targets are never loaded (the stage computes them per cell,
    ``stage._add_minor_child_targets``, they are not stored in the parquet).

    ``building_type_control`` (#927): the same for the six columns of the "surroundings" mode
    (``stage._add_surroundings_targets``); the census columns they are computed from are
    :func:`surroundings_source_columns`.
    """
    if controls_source != "catalog":
        return None
    from braunschweig.popsim import control_spec as cs
    catalog = cs.full_catalog(include_tiers=tiers, fine_teen_age_bands=fine_teen_age_bands,
                              family_controls=family_controls,
                              building_type_control=building_type_control)
    computed = {c.name for c in (*cs.minor_child_controls(), *cs.surroundings_controls())}
    active = [c for c in _grid_geography_controls(cs.controls_for_seed(catalog, seed), cs)
              if c.name not in computed]
    return cs.source_columns_union(active)


def surroundings_source_columns():
    """The census columns a "surroundings" run reads besides those of its controls (issue #927).

    The two tenure counts and the ten building counts give the six targets
    (``building_type_targets.add_surroundings_targets``); the ten dwelling counts describe the own
    buildings of the cell, which the household controls no longer carry in this mode.
    """
    from braunschweig.popsim import control_spec as cs
    from braunschweig.synthesis.locations.cell_building_signals import BUILDING_COUNT_COLS, DWELLING_COUNT_COLS

    return (*(name for name, _ in cs._TIER2_TENURE_ENTRIES),
            *(column for table in (BUILDING_COUNT_COLS, DWELLING_COUNT_COLS)
              for columns in table.values() for column in columns))
