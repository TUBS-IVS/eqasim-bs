"""Donor-source resolution and KREIS attribute-control activation for popsim_mid.

- :func:`_resolve_source` -- thin factory wrapper around
  :func:`braunschweig.popsim.sources.get_source`, factored out of ``execute``
  so the donor-source lookup can be called and tested independently of
  running PopulationSim.
- :func:`active_kreis_entries` -- return the KREIS attribute-control REGISTRY
  entries (``braunschweig.popsim.kreis_attribute_control.REGISTRY``) active
  for a given run: an entry is active when its per-attribute config toggle
  resolves to "on" AND the donor source is MiD (all KREIS attribute controls
  are MiD-only).

``_KREIS_CONTROL_TOGGLE_KEY`` (the per-entry config-key lookup table
``active_kreis_entries`` reads) lives in the sibling leaf submodule
``braunschweig.popsim.stage.config_keys`` alongside every ``KEY_*`` config-key
constant ``configure`` reads directly; this module imports it from there.

Extracted verbatim from the stage module (``__init__``); see the package
docstring for the stage-level context.
"""

from braunschweig.popsim import sources

from .config_keys import (
    _KREIS_CONTROL_TOGGLE_KEY,
    KEY_EDUCATION_BY_AGE_CONTROL,
    KEY_EDUCATION_PARTICIPATION_CONTROL,
    KEY_EMPLOYMENT_STATUS_KREIS_CONTROL,
    KEY_OWN_WORK_BY_STATUS_CONTROL,
    KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT,
    KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES,
    KEY_PT_TICKET_NEVER_GROUP,
    KEY_STUDENT_EDUCATION_CONTROL,
    KEY_STUDENT_EDUCATION_ROLE_SPLIT,
    KEY_STUDENT_SEASON_TICKET_CONTROL,
    KEY_STUDENT_WORK_LEG_CONTROL,
    KEY_WORK_BY_EMPLOYMENT_CONTROL,
)


def _resolve_source(source_name: str) -> sources.PopsimSource:
    """Return a PopsimSource adapter for the given source name.

    This thin helper is factored out of ``execute`` so it can be called and
    tested independently without running PopulationSim.

    Parameters
    ----------
    source_name:
        Short lowercase source identifier, e.g. ``"mid"``.  Passed through to
        :func:`braunschweig.popsim.sources.get_source`.

    Returns
    -------
    PopsimSource
        A fresh adapter instance for ``source_name``.

    Raises
    ------
    NotImplementedError
        If ``source_name`` is planned-but-not-yet-implemented (e.g. ``"entd"``).
    ValueError
        If ``source_name`` is not a known or planned source name.
    """
    return sources.get_source(source_name)


def active_kreis_entries(context, source_name):
    """Return the KREIS attribute-control REGISTRY entries active for this run.

    An entry is active when its per-attribute toggle resolves to "on" AND the donor
    source is MiD. All KREIS attribute controls are MiD-only (their seed columns have no
    ENTD pendant), so the list is empty for any non-"mid" source. Each toggle defaults per
    ``_KREIS_CONTROL_DEFAULT`` (project rule: new features default on) -- economic_status,
    number_of_cars, number_of_bicycles, has_ebike, trip_class, employment_status,
    leisure_participation and escort_participation default "on". work_participation and
    education_participation now default "off" (Plan B, issue #368, ADR-0109; see the
    REPLACEMENTS paragraph below) -- their replacements work_by_employment and
    education_by_age default "on" in their place. The has_ebike source column (H_ANZPED)
    was server-verified 2026-07-08 (issue #116). trip_class (2026-07-08 follow-on),
    employment_status (feature #172 task 4), and work_participation / leisure_participation
    / education_participation (feature #224 tasks 4-5) are PERSON-level entries; each is
    wired on both seed paths (its per-Kreis target partitions the PERSON total, not the
    household total -- see the KREIS block in execute()). employment_status additionally
    restricts that PERSON total to age >= 14 (its REGISTRY entry's min_age), see
    person_total_by_kreis_min_age.

    Called at EXECUTE time: synpp's ``ExecuteContext.config(key)`` takes NO default
    argument (a positional default raises ``TypeError``; the same pitfall was fixed for
    home_cell's ``KEY_HOME_MATCHING`` before). The per-entry defaults are therefore
    declared once in :func:`configure` (``context.config(KEY, default)`` on the
    ConfigContext) and this function reads the RESOLVED value by key only.

    One entry SUBSTITUTES another (issue #329): ``pt_ticket_group4`` is the four-group
    refinement of ``pt_ticket_group`` (never_pt split out of not_flatrate). Both steer the
    same PT-ticket marginal at different resolutions, so they must never run together -- when
    both toggles are on, the three-group entry is dropped and only the four-group one stays
    active. Its toggle being on while the base ``pt_ticket_kreis_control`` is off is a config
    contradiction and raises (no silent activation of a refinement whose base is disabled).

    Two more REPLACEMENTS (Plan B, issue #368, ADR-0109), defaulting the other way around --
    the REPLACEMENT defaults "on" and the entry it replaces defaults "off" -- so both must be
    explicitly re-enabled/disabled to reach the legacy configuration: ``work_by_employment``
    replaces the all-persons ``work_participation``, and the three ``education_by_age``
    entries (one shared toggle, ``education_by_age_kreis_control``) replace the all-persons
    ``education_participation``. Turning a replacement on while its legacy counterpart is
    also on is a config contradiction and raises. ``work_by_employment`` additionally
    requires ``employment_status`` to be active (its seed derivation reads the
    ``employment_status`` column, which ``attributes.map_employment_status`` only assigns
    when that entry is on) -- without this check the config would resolve silently and abort
    deep inside the popsim stage with a ``KeyError`` instead of failing at config time.

    The four student entries (A3 of the student design, ADR-0211) follow
    :func:`_apply_student_entry_rules`: with the student education switch on, the two hard
    entries replace ``education_18plus`` by name; contradictory combinations raise. With the
    student education entry active and ``KEY_STUDENT_EDUCATION_ROLE_SPLIT`` true (ADR-0228), the
    registered ``student_education_18_29`` is replaced IN PLACE by
    ``kreis_attribute_control.STUDENT_EDUCATION_18_29_ROLE_ENTRY`` (same name, the eight role
    categories); every consumer reads the categories of the returned entry.

    Returns the entries in REGISTRY order (economic_status first), so downstream
    catalog rendering and count-table merges are deterministic.
    """
    from braunschweig.popsim import kreis_attribute_control as _kac
    if source_name != "mid":
        return []
    active = []
    for entry in _kac.REGISTRY:
        toggle_key = _KREIS_CONTROL_TOGGLE_KEY.get(entry.name)
        if toggle_key is None:
            raise ValueError(
                f"active_kreis_entries: no config toggle registered for REGISTRY entry "
                f"{entry.name!r}; add it to _KREIS_CONTROL_TOGGLE_KEY.")
        value = str(context.config(toggle_key)).strip().lower()
        if toggle_key == KEY_OWN_WORK_BY_STATUS_CONTROL and value not in ("on", "off"):
            raise ValueError(f"{toggle_key} must be 'on' or 'off', got {value!r}")
        if value == "on":
            active.append(entry)
    # pt_ticket_group4 REPLACES pt_ticket_group (issue #329): same marginal, finer
    # resolution. Never both -- two controls on the same mass would double-constrain the
    # flatrate total; and the refinement without its base is a config contradiction.
    names = {e.name for e in active}
    if "pt_ticket_group4" in names:
        if "pt_ticket_group" not in names:
            raise ValueError(
                "active_kreis_entries: braunschweig.population.popsim."
                "pt_ticket_never_group is 'on' but the base pt_ticket_kreis_control "
                "is 'off'. The four-group control refines the three-group one; "
                "either enable pt_ticket_kreis_control or turn "
                "pt_ticket_never_group off.")
        active = [e for e in active if e.name != "pt_ticket_group"]
    # work_by_employment / education_by_age REPLACE work_participation /
    # education_participation by default (Plan B, issue #368, ADR-0109): both members of a
    # pair steering the same universe would double-constrain it, and the new controls'
    # seed derivation depends on employment_status being active. Fail at CONFIG time --
    # not hours into a run -- when a contradictory combination is requested.
    if "work_by_employment" in names:
        if "work_participation" in names:
            raise ValueError(
                "active_kreis_entries: braunschweig.population.popsim.work_by_employment_kreis_control "
                "and braunschweig.population.popsim.work_participation_kreis_control are both 'on'. The "
                "employment-conditional control REPLACES the all-persons one (issue #368, ADR-0109); turn "
                "braunschweig.population.popsim.work_participation_kreis_control off.")
        if "employment_status" not in names:
            raise ValueError(
                "active_kreis_entries: braunschweig.population.popsim.work_by_employment_kreis_control is "
                "'on' but braunschweig.population.popsim.employment_status_kreis_control is 'off'. The new "
                "control's seed and target margin are the employment_status column and target; enable "
                "braunschweig.population.popsim.employment_status_kreis_control.")
    if names & set(_kac.EDUCATION_BY_AGE_ENTRY_NAMES) and "education_participation" in names:
        raise ValueError(
            "active_kreis_entries: braunschweig.population.popsim.education_by_age_kreis_control and "
            "braunschweig.population.popsim.education_participation_kreis_control are both 'on'. The "
            "age-range controls REPLACE the all-persons one (issue #368, ADR-0109); turn "
            "braunschweig.population.popsim.education_participation_kreis_control off.")
    active = _apply_student_entry_rules(active, {e.name for e in active}, _kac)
    # work_by_employment already requires employment_status above.
    if "own_work_by_status" in names and "work_by_employment" not in names:
        raise ValueError(f"{KEY_OWN_WORK_BY_STATUS_CONTROL} requires {KEY_WORK_BY_EMPLOYMENT_CONTROL} "
                         f"and {KEY_EMPLOYMENT_STATUS_KREIS_CONTROL} to be 'on'.")
    active = _apply_student_education_role_split(context, active, _kac)
    return _apply_own_work_weekday_split(context, active, _kac)


def _switch_on(raw, key) -> bool:
    """A boolean switch given as bool or as "on" / "true" / "off" / "false"; anything else raises."""
    if isinstance(raw, bool):
        return raw
    text = raw.strip().lower() if isinstance(raw, str) else None
    if text in ("on", "true"):
        return True
    if text in ("off", "false"):
        return False
    raise ValueError(f"{key} must be true or false, got {raw!r}")


def own_work_weekday_split_on(context) -> bool:
    """True when the own-workplace entry is on (MiD) and ``KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT`` is true.

    The switch is read only while ``KEY_OWN_WORK_BY_STATUS_CONTROL`` is "on" (#419 rule b).
    """
    if str(context.config(KEY_OWN_WORK_BY_STATUS_CONTROL)).strip().lower() != "on":
        return False
    return _switch_on(context.config(KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT), KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT)


def own_work_apprentice_weekday_split_on(context) -> bool:
    """True when the weekday split is in force and ``KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES`` is
    true; the apprentice key is read only in that case."""
    return own_work_weekday_split_on(context) and _switch_on(
        context.config(KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES), KEY_OWN_WORK_WEEKDAY_LOSS_SPLIT_APPRENTICES)


def _apply_own_work_weekday_split(context, active, kac):
    """``active`` with ``own_work_by_status`` replaced by its weekday variant while the switch is on
    (by the apprentice extension while its switch is on too)."""
    if not any(entry.name == "own_work_by_status" for entry in active):
        return active
    if not own_work_weekday_split_on(context):
        return active
    variant = (kac.OWN_WORK_APPRENTICE_WEEKDAY_ENTRY if own_work_apprentice_weekday_split_on(context)
               else kac.OWN_WORK_MAIN_WEEKDAY_ENTRY)
    return [variant if entry.name == "own_work_by_status" else entry for entry in active]


def _apply_student_education_role_split(context, active, kac):
    """``active`` with ``student_education_18_29`` replaced by its role variant while
    ``KEY_STUDENT_EDUCATION_ROLE_SPLIT`` is on (ADR-0228); ``active`` unchanged when the entry is not
    active, in which case the key is not read. The value is a boolean or one of the texts "on" /
    "true" / "off" / "false" (the toggle vocabulary of config views that turn YAML booleans into text,
    e.g. scripts/evaluate_work_time_class_runs.py); anything else raises ``ValueError`` naming the key,
    so a text is never read by its truthiness ("false" would be true)."""
    if not any(entry.name == kac.STUDENT_EDUCATION_18_29 for entry in active):
        return active
    raw = context.config(KEY_STUDENT_EDUCATION_ROLE_SPLIT)
    text = raw.strip().lower() if isinstance(raw, str) else None
    if isinstance(raw, bool):
        role_split = raw
    elif text in ("on", "true"):
        role_split = True
    elif text in ("off", "false"):
        role_split = False
    else:
        raise ValueError(f"{KEY_STUDENT_EDUCATION_ROLE_SPLIT} must be true or false, got {raw!r}")
    if not role_split:
        return active
    return [kac.STUDENT_EDUCATION_18_29_ROLE_ENTRY if entry.name == kac.STUDENT_EDUCATION_18_29 else entry
            for entry in active]


def _apply_student_entry_rules(active, names, kac):
    """The A3 rules of the student entries (ADR-0211); returns ``active`` without ``education_18plus``
    when the two hard student entries are on, ``active`` unchanged when no student entry is.

    Refusals (``ValueError`` naming the student switch and the key in conflict), at config time:
    any student entry without ``employment_status`` (the student seed derivation checks every adult
    student against it); the hard entries with ``education_participation`` on (the legacy all-ages
    entry would steer the same persons) or with the education-by-age family off (the hard entries
    replace only its 18-plus band, the ages 0 to 17 would lose their control); the work-leg entry
    without ``work_by_employment`` (its seed reads that work flag); the season-ticket entry without
    ``pt_ticket_group4`` (its seed reads those flat-rate groups). The batch split by the population
    share is refused in ``stage.KreisConsistencySettings.require_run_support``.
    """
    students = names & kac.STUDENT_ENTRY_NAMES
    if not students:
        return active
    switch_of = {name: _KREIS_CONTROL_TOGGLE_KEY[name] for name in sorted(students)}
    switches = ", ".join(sorted(set(switch_of.values())))
    if "employment_status" not in names:
        raise ValueError(
            f"active_kreis_entries: {switches} 'on' but {KEY_EMPLOYMENT_STATUS_KREIS_CONTROL} is 'off'. "
            "The student seed derivation checks every adult student against the employment_status "
            f"column (ADR-0211); enable {KEY_EMPLOYMENT_STATUS_KREIS_CONTROL} or switch the student "
            "entries off.")
    education = {kac.STUDENT_EDUCATION_18_29, kac.STUDENT_EDUCATION_30PLUS} & students
    if education:
        if "education_participation" in names:
            raise ValueError(
                f"active_kreis_entries: {KEY_STUDENT_EDUCATION_CONTROL} and "
                f"{KEY_EDUCATION_PARTICIPATION_CONTROL} are both 'on'. The student education entries "
                "replace the adult band of the education-by-age family, which replaces the all-ages "
                f"entry (ADR-0211, ADR-0109); turn {KEY_EDUCATION_PARTICIPATION_CONTROL} off.")
        family = set(kac.EDUCATION_BY_AGE_ENTRY_NAMES) - {"education_18plus"}
        if not family <= names:
            raise ValueError(
                f"active_kreis_entries: {KEY_STUDENT_EDUCATION_CONTROL} is 'on' but "
                f"{KEY_EDUCATION_BY_AGE_CONTROL} is 'off'. The student education entries replace only "
                f"the 18-plus band of that family; the persons aged 0 to 17 would lose their education "
                f"control (ADR-0211). Enable {KEY_EDUCATION_BY_AGE_CONTROL} or turn "
                f"{KEY_STUDENT_EDUCATION_CONTROL} off.")
    if kac.STUDENT_WORK_LEG in students and "work_by_employment" not in names:
        raise ValueError(
            f"active_kreis_entries: {KEY_STUDENT_WORK_LEG_CONTROL} is 'on' but "
            f"{KEY_WORK_BY_EMPLOYMENT_CONTROL} is 'off'. The student work leg is the direct-work-leg "
            f"flag of that entry (ADR-0211); enable {KEY_WORK_BY_EMPLOYMENT_CONTROL} or turn "
            f"{KEY_STUDENT_WORK_LEG_CONTROL} off.")
    if kac.STUDENT_SEASON_TICKET in students and "pt_ticket_group4" not in names:
        raise ValueError(
            f"active_kreis_entries: {KEY_STUDENT_SEASON_TICKET_CONTROL} is 'on' but the four-group "
            f"PT-ticket entry ({KEY_PT_TICKET_NEVER_GROUP}) is not active. The student season ticket "
            f"reads its flat-rate groups (ADR-0211); enable {KEY_PT_TICKET_NEVER_GROUP} or turn "
            f"{KEY_STUDENT_SEASON_TICKET_CONTROL} off.")
    if education:
        # The hard entries REPLACE education_18plus (one switch, design A3): the number of adults
        # with an education leg is the sum of the students' and the other adults' targets.
        return [entry for entry in active if entry.name != "education_18plus"]
    return active
