"""Shift-work floor at the documented shift sites (issue #709).

Pure rules, no file-system access beyond the three readers and no synpp dependency; the wiring into the workplace
exchange belongs to :mod:`braunschweig.synthesis.shift_days.workplace_exchange_stage`, the draw of the reserved slots
to :mod:`braunschweig.synthesis.shift_days.exchange`.

A documented shift site (a large plant, a hospital) gets at least a minimum number, its FLOOR, of workers with each
shift class of ``work_time_classes.SHIFT_CLASSES``. A site takes its shift and night share from one of two committed
tables, never from both:

* by its division: ``shift_site_sectors.csv`` (:func:`read_site_sectors`) names the WZ 2008 division of the site and
  ``mikrozensus_shift_work_by_division.csv`` (:func:`read_sector_shares`) gives the national shares of shift work and
  night work of the dependent employees of each division (Mikrozensus 2023);
* by its own counts: ``shift_site_shift_shares.csv`` (:func:`read_site_shift_shares`) gives the shares of a site whose
  division has no statistics row from documented counts of persons in shift systems (owner decision of 10 December
  2026; the reading rule and the sources are in the table's header).

1. :func:`floor_shares` turns the shift share ``s`` and the night share ``n`` of the site (fractions of 1) into a
   share per class: ``evening`` (the class of a night shift) ``n / 3``; ``late`` and ``early`` ``(s - n) / 2 + n / 3``
   each.
2. :func:`site_floors` applies the shares to the workers of the run at the site who take part in the exchange and
   carry a class read from the trip table: ``floor_persons = floor(floor_share * base_persons + 0.5)``.
3. :func:`allocate_site_floors` splits the floor of each site and class over the home cells of the exchange: it
   reserves slots at the site for persons of the class living in a cell that holds slots of the site. Nobody's day
   changes; the exchange later moves such persons onto the reserved slots.

Assumptions (explicit, not measured here)
-----------------------------------------
* ASSUMPTION: the national shares of a division hold for a single site of that division in the region. The site's
  own shift share is unknown, so every floor from a division rests on this assumption.
* ASSUMPTION: the documented counts of a site (``shift_site_shift_shares.csv``, of other years than the run) hold
  for the site's workers in the model.
* ASSUMPTION: night workers are part of the shift workers (``n <= s``; a share pair with night above shift is
  refused). Workers in night work rotate through three equally staffed shifts (early, late, night), the other shift
  workers through two (early, late); shift workers are at work on a given day as often as the site's other workers.
  This is what the two formulas of step 1 say.
* A floor is a minimum, not a count: early and late days by the clock also come from staff outside shift systems,
  and a site may hold more persons of a class than its floor.

Fallback transparency: nothing here is replaced by a default. A site of the table without any worker in the run (a
small sample) gets no floor and is counted and logged as a rate; a floor the slots or the persons of the cells cannot
reach is kept and its shortfall is named per site with its cause (``binding``) and logged as a rate per class; the
units the cell limit of the rounding takes back and the refill gives back are counted per class and logged as rates.
"""
from __future__ import annotations

import logging
import math
import os

import numpy as np
import pandas as pd

from braunschweig.calibration.work_time_classes import SHIFT_CLASSES

logger = logging.getLogger(__name__)

_LOG_TAG = "[site floors]"

#: Config keys and defaults of the three committed tables (paths below ``data_path``), declared by every stage that
#: reads them (the workplace exchange and the in-commuter stage), so the names and defaults have one owner.
KEY_SITE_SECTORS_PATH = "braunschweig.shift_days.site_sectors_path"
KEY_SECTOR_SHARES_PATH = "braunschweig.shift_days.sector_shift_shares_path"
KEY_SITE_SHIFT_SHARES_PATH = "braunschweig.shift_days.site_shift_shares_path"
DEFAULT_SITE_SECTORS_PATH = os.path.join("braunschweig", "svb", "shift_site_sectors.csv")
DEFAULT_SECTOR_SHARES_PATH = os.path.join("braunschweig", "svb", "mikrozensus_shift_work_by_division.csv")
DEFAULT_SITE_SHIFT_SHARES_PATH = os.path.join("braunschweig", "svb", "shift_site_shift_shares.csv")

SECTOR_SHARE_COLUMNS = ["wz_division", "label", "survey_year", "employees_thousand", "share_shift_work_percent",
                        "share_night_work_percent"]
SITE_SECTOR_COLUMNS = ["site_id", "wz_division", "sector_source"]
SITE_SHIFT_SHARE_COLUMNS = ["site_id", "persons_in_shift_systems", "persons_in_night_shift_systems",
                            "denominator_persons", "share_shift_work_percent", "share_night_work_percent",
                            "reference_year_shift_systems", "reference_year_denominator", "source"]
FLOOR_COLUMNS = ["site_id", "shift_class", "wz_division", "floor_share", "base_persons", "floor_persons",
                 "share_source"]
#: ``share_source`` of a floor row: the shares of the site's division (``wz_division`` names it).
SHARE_SOURCE_DIVISION = "division"
#: The site's own shares (``shift_site_shift_shares.csv``; ``wz_division`` is empty).
SHARE_SOURCE_SITE = "site"
#: Largest difference (percentage points) between a share of the site table and ``100 * persons / denominator``.
SITE_SHARE_TOLERANCE_PERCENT = 1e-3
RESERVATION_COLUMNS = ["cell", "shift_class", "site_id", "reserved"]
SITE_RESULT_COLUMNS = ["site_id", "shift_class", "floor_persons", "slots", "reserved", "shortfall", "binding",
                       "balanced_fill", "floor_cut"]

#: ``binding`` of a site and class: the floor is reached.
BINDING_NONE = "none"
#: The floor was above the slots of the site (cut to them, or the site has no slot) and every slot is reserved.
BINDING_SLOTS = "slots"
#: Every other shortfall: slots were left, but the cells holding them had too few persons of the class or gave them to
#: other sites. The refill (step 5 of :func:`allocate_site_floors`) brings every site up to its cut floor where a cell
#: still has a person of the class and a slot of the site, so ``supply`` remains only where no such cell is left. The
#: refill is greedy (sites in sorted order, one unit at a time), so in rare cases ``supply`` also holds a unit that
#: another allocation of the whole persons would have placed. When the floor was also above the slots, the column
#: ``floor_cut`` of the site table says so.
BINDING_SUPPLY = "supply"
BINDINGS = (BINDING_NONE, BINDING_SUPPLY, BINDING_SLOTS)

#: Added to the running sums before they are rounded down to whole persons, so that a running sum that should be an
#: integer but lies a rounding error below it (the balancing stops within its tolerance) still counts in full.
ROUNDING_OFFSET = 1e-6

#: Passes of the balancing (:func:`allocate_site_floors`, step 2). Sites that share short cells couple their factors
#: and can need somewhat more than 200 passes (seen in random cases of the branch review); 1000 leaves room for that.
#: ASSUMPTION: a limit set here, not measured on a full run.
DEFAULT_MAX_ITERATIONS = 1000
#: Default of ``fill_tolerance`` of :func:`allocate_site_floors` (persons): the balancing has settled when every
#: site that can still rise is at most this far below its cut floor. An order of magnitude below
#: :data:`ROUNDING_OFFSET`, and far above the floating-point error of a sum of a few thousand fills of persons.
FILL_TOLERANCE_PERSONS = 1e-7
#: Halvings of the bracket ``[lam_s, S_s / F_s]`` when the factor of a site is solved for (step 2 of
#: :func:`allocate_site_floors`): 2**-64 of the bracket is below the floating-point resolution of the factor.
BISECTION_STEPS = 64


def _rate(count: float, total: float) -> str:
    """``"x/N (p%)"`` for the fallback-transparency logs."""
    return "%d/%d (%.1f%%)" % (count, total, 100.0 * count / total) if total else "%d/0 (n/a)" % count


def _require_columns(frame: pd.DataFrame, columns, what: str) -> None:
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError("%s %s lacks the column(s) %s" % (_LOG_TAG, what, missing))


def _missing_text(values: pd.Series) -> pd.Series:
    """True where a text key is missing or blank (checked before any ``astype(str)``, which turns NaN into 'nan')."""
    return values.isna() | (values.astype(str).str.strip() == "")


def _read_table(path: str, columns: list, key: str, text_columns: list) -> pd.DataFrame:
    """The table at ``path`` (``#`` lines are comments), its ``columns`` in that order; raises ``ValueError`` naming
    the file on a missing column, a missing or blank key or text value and a duplicated ``key``."""
    frame = pd.read_csv(path, comment="#", dtype={column: str for column in text_columns})
    missing = [column for column in columns if column not in frame.columns]
    if missing:
        raise ValueError("%s %s lacks the column(s) %s" % (_LOG_TAG, path, missing))
    frame = frame[columns].reset_index(drop=True)
    for column in text_columns:
        blank = _missing_text(frame[column])
        if blank.any():
            raise ValueError("%s %s: column %s is missing in %d row(s) (first data row %d)"
                             % (_LOG_TAG, path, column, int(blank.sum()), int(np.flatnonzero(blank)[0]) + 1))
        frame[column] = frame[column].str.strip()
    duplicated = frame[key][frame[key].duplicated()]
    if len(duplicated):
        raise ValueError("%s %s: %s %s appear(s) more than once" % (_LOG_TAG, path, key, sorted(set(duplicated))))
    return frame


def read_sector_shares(path: str) -> pd.DataFrame:
    """The national shift and night work shares by WZ 2008 division (``mikrozensus_shift_work_by_division.csv``).

    Returns the columns :data:`SECTOR_SHARE_COLUMNS`, ``wz_division`` as text (``"29"``, ``"total"``). Raises
    ``ValueError`` naming the file on a missing column, a missing division or label, a duplicated division, a share
    that is missing or outside the open interval (0, 100) percent, and a night share above the shift share (the
    floor rule reads night workers as part of the shift workers).
    """
    frame = _read_table(path, SECTOR_SHARE_COLUMNS, "wz_division", ["wz_division", "label"])
    for column in ("share_shift_work_percent", "share_night_work_percent"):
        share = pd.to_numeric(frame[column], errors="coerce")
        outside = ~((share > 0) & (share < 100))
        if outside.any():
            raise ValueError("%s %s: %s must lie inside (0, 100) percent; division(s) %s do not"
                             % (_LOG_TAG, path, column, frame.loc[outside, "wz_division"].tolist()))
        frame[column] = share.astype(float)
    above = frame["share_night_work_percent"] > frame["share_shift_work_percent"]
    if above.any():
        raise ValueError("%s %s: the night share is above the shift share for division(s) %s; the floor rule reads "
                         "night workers as part of the shift workers" % (_LOG_TAG, path,
                                                                         frame.loc[above, "wz_division"].tolist()))
    return frame


def read_site_sectors(path: str) -> pd.DataFrame:
    """The WZ 2008 division of each documented shift site (``shift_site_sectors.csv``).

    Returns the columns :data:`SITE_SECTOR_COLUMNS`, all as text. Raises ``ValueError`` naming the file on a missing
    column, a missing site, division or source, and a duplicated site.
    """
    return _read_table(path, SITE_SECTOR_COLUMNS, "site_id", SITE_SECTOR_COLUMNS)


def read_site_shift_shares(path: str) -> pd.DataFrame:
    """The site-specific shift and night work shares of documented sites (``shift_site_shift_shares.csv``).

    Returns the columns :data:`SITE_SHIFT_SHARE_COLUMNS`; the three persons columns and the two years as int64, the
    shares as float, ``site_id`` and ``source`` as text. Raises ``ValueError`` naming the file on a missing column, a
    missing site or source, a duplicated site, persons or a year that are not a non-negative whole number, a
    denominator of 0, night persons above shift persons or shift persons above the denominator, a share that differs
    from ``100 * persons / denominator`` by more than :data:`SITE_SHARE_TOLERANCE_PERCENT`, a share outside
    (0, 100] percent (100 is allowed: every person of the site in a shift system), and a night share above the shift
    share.
    """
    frame = _read_table(path, SITE_SHIFT_SHARE_COLUMNS, "site_id", ["site_id", "source"])
    for column in ("persons_in_shift_systems", "persons_in_night_shift_systems", "denominator_persons",
                   "reference_year_shift_systems", "reference_year_denominator"):
        frame[column] = _whole_numbers(frame, column, path)  # its error names the file
    shift, night = frame["persons_in_shift_systems"], frame["persons_in_night_shift_systems"]
    denominator = frame["denominator_persons"]
    broken = (denominator <= 0) | (night > shift) | (shift > denominator)
    if broken.any():
        raise ValueError("%s %s: persons must satisfy night <= shift <= denominator > 0; site(s) %s do not"
                         % (_LOG_TAG, path, frame.loc[broken, "site_id"].tolist()))
    for column, persons in (("share_shift_work_percent", shift), ("share_night_work_percent", night)):
        share = pd.to_numeric(frame[column], errors="coerce").astype(float)
        outside = ~((share > 0) & (share <= 100))
        if outside.any():
            raise ValueError("%s %s: %s must lie in (0, 100] percent; site(s) %s do not"
                             % (_LOG_TAG, path, column, frame.loc[outside, "site_id"].tolist()))
        off = (share - 100.0 * persons / denominator).abs() > SITE_SHARE_TOLERANCE_PERCENT
        if off.any():
            raise ValueError("%s %s: %s is not 100 x persons / denominator (to %g) for site(s) %s"
                             % (_LOG_TAG, path, column, SITE_SHARE_TOLERANCE_PERCENT,
                                frame.loc[off, "site_id"].tolist()))
        frame[column] = share
    above = frame["share_night_work_percent"] > frame["share_shift_work_percent"]
    if above.any():
        raise ValueError("%s %s: the night share is above the shift share for site(s) %s"
                         % (_LOG_TAG, path, frame.loc[above, "site_id"].tolist()))
    return frame


def floor_shares(share_shift_work_percent: float, share_night_work_percent: float) -> dict:
    """Floor share of each class of ``SHIFT_CLASSES`` (fractions of 1) from a division's shift and night share.

    With ``s`` and ``n`` the shift and the night share as fractions: ``evening`` ``n / 3``, ``late`` and ``early``
    ``(s - n) / 2 + n / 3`` each (the rotation assumption of the module docstring). Raises ``ValueError`` for a share
    that is not finite or outside [0, 100] percent and for a night share above the shift share.
    """
    shift = float(share_shift_work_percent)
    night = float(share_night_work_percent)
    if not (math.isfinite(shift) and math.isfinite(night) and 0.0 <= shift <= 100.0 and 0.0 <= night <= 100.0):
        raise ValueError("%s shares must be finite percentages in [0, 100], got shift %r and night %r"
                         % (_LOG_TAG, share_shift_work_percent, share_night_work_percent))
    if night > shift:
        raise ValueError("%s the night share %r is above the shift share %r; night workers are read as part of the "
                         "shift workers" % (_LOG_TAG, share_night_work_percent, share_shift_work_percent))
    s, n = shift / 100.0, night / 100.0
    day_shift = (s - n) / 2.0 + n / 3.0
    return {"evening": n / 3.0, "late": day_shift, "early": day_shift}


def _share_of_site(site_sectors: pd.DataFrame, sector_shares: pd.DataFrame,
                   site_shift_shares: pd.DataFrame | None) -> dict:
    """``{site_id: (share_source, wz_division, shift share, night share)}`` (percent) from exactly one of the two
    tables per site, after the checks of :func:`site_floors` on the three tables (the one place of this rule, also
    behind :func:`site_floor_shares`)."""
    _require_columns(site_sectors, ("site_id", "wz_division"), "site sectors")
    _require_columns(sector_shares, ("wz_division", "share_shift_work_percent", "share_night_work_percent"),
                     "sector shares")
    for frame, what, columns in ((site_sectors, "site sectors", ("site_id", "wz_division")),
                                 (sector_shares, "sector shares", ("wz_division",))):
        for column in columns:
            if _missing_text(frame[column]).any():
                raise ValueError("%s %s: %s is missing in %d row(s)"
                                 % (_LOG_TAG, what, column, int(_missing_text(frame[column]).sum())))
    sectors = pd.DataFrame({"site_id": site_sectors["site_id"].astype(str).to_numpy(),
                            "wz_division": site_sectors["wz_division"].astype(str).to_numpy()})
    shares = sector_shares.assign(wz_division=sector_shares["wz_division"].astype(str))
    for frame, key, what in ((sectors, "site_id", "site sectors"), (shares, "wz_division", "sector shares")):
        if frame[key].duplicated().any():
            raise ValueError("%s %s: %s %s appear(s) more than once"
                             % (_LOG_TAG, what, key, sorted(set(frame[key][frame[key].duplicated()]))))
    shares = shares.set_index("wz_division")
    unknown = sectors[~sectors["wz_division"].isin(shares.index)]
    if len(unknown):
        raise ValueError("%s site(s) %s name division(s) %s without a row in the sector shares"
                         % (_LOG_TAG, unknown["site_id"].tolist(), sorted(set(unknown["wz_division"]))))
    # site -> (share_source, wz_division, shift share, night share), from exactly one of the two tables
    share_of_site = {site_id: (SHARE_SOURCE_DIVISION, division, float(shares.at[division, "share_shift_work_percent"]),
                               float(shares.at[division, "share_night_work_percent"]))
                     for site_id, division in zip(sectors["site_id"], sectors["wz_division"])}
    if site_shift_shares is not None:
        _require_columns(site_shift_shares, ("site_id", "share_shift_work_percent", "share_night_work_percent"),
                         "site shift shares")
        if _missing_text(site_shift_shares["site_id"]).any():
            raise ValueError("%s site shift shares: site_id is missing in %d row(s)"
                             % (_LOG_TAG, int(_missing_text(site_shift_shares["site_id"]).sum())))
        own = site_shift_shares["site_id"].astype(str)
        if own.duplicated().any():
            raise ValueError("%s site shift shares: site_id %s appear(s) more than once"
                             % (_LOG_TAG, sorted(set(own[own.duplicated()]))))
        both = sorted(set(own) & set(share_of_site))
        if both:
            raise ValueError("%s site(s) %s are in the site table of divisions and in the table of site shift shares; "
                             "a site takes its shares from one of them only" % (_LOG_TAG, both))
        for site_id, shift, night in zip(own, site_shift_shares["share_shift_work_percent"],
                                         site_shift_shares["share_night_work_percent"]):
            share_of_site[site_id] = (SHARE_SOURCE_SITE, "", float(shift), float(night))
    return share_of_site


def site_floor_shares(site_sectors: pd.DataFrame, sector_shares: pd.DataFrame,
                      site_shift_shares: pd.DataFrame | None = None) -> pd.DataFrame:
    """The floor share of every site of the two site tables and every class of ``SHIFT_CLASSES``.

    The shares are those of :func:`site_floors` (:func:`floor_shares` of the shift and night share of the site, taken
    from the site's own counts where ``site_shift_shares`` lists it, else from its division), for every site of the
    tables, with or without workers in a run. The same checks raise as in :func:`site_floors` (a missing column or
    value, a duplicated site or division, a division without a row in ``sector_shares``, a site in both share
    tables).

    Returns ``site_id, shift_class, floor_share`` (a fraction of 1), sorted by ``site_id`` and the order of
    ``SHIFT_CLASSES``; no rows when no site is listed.
    """
    rows = []
    for site_id, (_source, _division, shift, night) in sorted(
            _share_of_site(site_sectors, sector_shares, site_shift_shares).items()):
        share_of = floor_shares(shift, night)
        rows += [(site_id, name, share_of[name]) for name in SHIFT_CLASSES]
    return pd.DataFrame(rows, columns=["site_id", "shift_class", "floor_share"])


def site_floors(workers: pd.DataFrame, site_sectors: pd.DataFrame, sector_shares: pd.DataFrame,
                site_shift_shares: pd.DataFrame | None = None, *,
                warn_min_class_read_rate: float = 0.5) -> pd.DataFrame:
    """Floor persons per site of ``site_sectors`` and of ``site_shift_shares`` and class of ``SHIFT_CLASSES``.

    Parameters
    ----------
    workers : pandas.DataFrame
        The worker frame of the exchange stage, one row per person with a workplace: ``site_id`` (``places.NO_SITE``
        at no site), ``has_place`` (bool: the person takes part in the exchange) and ``class_from_trips`` (bool: the
        person's class is read from the trip table, not set to ``other`` for want of a classified stay).
    site_sectors, sector_shares : pandas.DataFrame
        :func:`read_site_sectors` and :func:`read_sector_shares` (or frames with the same columns).
    site_shift_shares : pandas.DataFrame, optional
        :func:`read_site_shift_shares` (at least ``site_id, share_shift_work_percent, share_night_work_percent``): a
        site listed here takes its shares from this table (``share_source`` ``site``, ``wz_division`` empty). A site
        in both this table and ``site_sectors`` raises (one fact, one place). ``None`` (the default) leaves every
        floor to the divisions.
    warn_min_class_read_rate : float
        Per site, the share of the workers in the exchange (``has_place``) that carry a class read from the trip
        table (the base) is logged; below this share the site is named in one warning. The others count as
        ``other`` and are not in the base, so a low share shrinks the floor. ASSUMPTION: a parameter set here
        (default 0.5), not a measured share; it flags a broken join of the trip table at the site.

    Returns
    -------
    pandas.DataFrame
        :data:`FLOOR_COLUMNS`, sorted by ``site_id`` and the order of ``SHIFT_CLASSES``. ``base_persons`` counts the
        workers with ``has_place`` and ``class_from_trips`` at the site; ``floor_persons`` is
        ``floor(floor_share * base_persons + 0.5)`` (:func:`floor_shares` of the site's shares); ``share_source``
        :data:`SHARE_SOURCE_DIVISION` or :data:`SHARE_SOURCE_SITE`. A site of either table that no row of
        ``workers`` names (a small sample run) gets no rows; ``attrs`` carry ``sites_without_workers`` (their number)
        and ``site_ids_without_workers`` (sorted).

    Raises
    ------
    ValueError
        A missing column or value, a flag column that is not boolean, a duplicated site or division, a site whose
        division has no row in ``sector_shares`` (checked for every site of the table, with workers or not), a site
        in both share tables, or a parameter outside [0, 1].
    """
    _require_columns(workers, ("site_id", "has_place", "class_from_trips"), "workers")
    _require_columns(site_sectors, ("site_id", "wz_division"), "site sectors")
    _require_columns(sector_shares, ("wz_division", "share_shift_work_percent", "share_night_work_percent"),
                     "sector shares")
    if not 0.0 <= warn_min_class_read_rate <= 1.0:
        raise ValueError("%s warn_min_class_read_rate must lie in [0, 1], got %r"
                         % (_LOG_TAG, warn_min_class_read_rate))
    for column in ("site_id", "has_place", "class_from_trips"):
        if workers[column].isna().any():
            raise ValueError("%s workers: %s is missing for %d row(s)"
                             % (_LOG_TAG, column, int(workers[column].isna().sum())))
    for column in ("has_place", "class_from_trips"):
        # 0/1 or text would pass astype(bool) silently (the text "False" is True)
        if not pd.api.types.is_bool_dtype(workers[column]):
            raise ValueError("%s workers: %s must be boolean, got dtype %s" % (_LOG_TAG, column, workers[column].dtype))
    share_of_site = _share_of_site(site_sectors, sector_shares, site_shift_shares)

    site_of_worker = workers["site_id"].astype(str)
    eligible = (workers["has_place"].astype(bool) & workers["class_from_trips"].astype(bool)).to_numpy()
    with_place = workers["has_place"].astype(bool).to_numpy()
    base_of = site_of_worker[eligible].value_counts()
    placed_of = site_of_worker[with_place].value_counts()
    present = set(site_of_worker)

    rows = []
    without_workers = []
    for site_id in sorted(share_of_site):
        if site_id not in present:
            without_workers.append(site_id)
            continue
        source, division, shift, night = share_of_site[site_id]
        base = int(base_of.get(site_id, 0))
        share_of = floor_shares(shift, night)
        for name in SHIFT_CLASSES:
            rows.append((site_id, name, division, share_of[name], base,
                         int(math.floor(share_of[name] * base + 0.5)), source))
    floors = pd.DataFrame(rows, columns=FLOOR_COLUMNS)
    floors["base_persons"] = floors["base_persons"].astype(np.int64)
    floors["floor_persons"] = floors["floor_persons"].astype(np.int64)
    floors.attrs["sites_without_workers"] = len(without_workers)
    floors.attrs["site_ids_without_workers"] = without_workers

    n_sites = len(share_of_site)
    log = logger.warning if n_sites and len(without_workers) == n_sites else logger.info
    log("%s sites of the site table without any worker in this run (no floor): %s%s", _LOG_TAG,
        _rate(len(without_workers), n_sites), (" %s" % without_workers) if without_workers else "")
    with_floor = sorted(set(floors["site_id"]))
    n_placed = int(sum(placed_of.get(site, 0) for site in with_floor))
    n_base = int(sum(base_of.get(site, 0) for site in with_floor))
    per_site_rate = {site: _rate(int(base_of.get(site, 0)), int(placed_of.get(site, 0))) for site in with_floor}
    logger.info("%s workers in the exchange that carry a class read from the trip table (the base of the floors; the "
                "others count as other): %s at the %d sites with workers; per site %s", _LOG_TAG,
                _rate(n_base, n_placed), len(with_floor), per_site_rate)
    # A site without any worker in the exchange has no base at all: named as well (rate n/a).
    low = [site for site in with_floor if int(base_of.get(site, 0)) < warn_min_class_read_rate
           * int(placed_of.get(site, 0)) or not int(placed_of.get(site, 0))]
    if low:
        logger.warning("%s at %d site(s) fewer than %.0f%% of the workers in the exchange carry a class read from the "
                       "trip table, so their floors rest on a small base: %s", _LOG_TAG, len(low),
                       100.0 * warn_min_class_read_rate, {site: per_site_rate[site] for site in low})
    by_source = floors.drop_duplicates("site_id")["share_source"].value_counts().to_dict()
    for name in SHIFT_CLASSES:
        logger.info("%s %s: floor persons %d over a base of %d at sites with shares by %s (ASSUMPTION: national "
                    "division shares or documented site counts applied to the site's workers)", _LOG_TAG, name,
                    int(floors.loc[floors["shift_class"] == name, "floor_persons"].sum()), n_base, by_source)
    return floors


def _whole_numbers(frame: pd.DataFrame, column: str, what: str) -> np.ndarray:
    """``frame[column]`` as int64; raises unless every value is a finite, non-negative whole number."""
    values = pd.to_numeric(frame[column], errors="coerce").to_numpy(dtype=float)
    bad = ~np.isfinite(values) | (values < 0) | (values != np.floor(values))
    if bad.any():
        raise ValueError("%s %s: %s must be a non-negative whole number; %d row(s) are not (first: %r)"
                         % (_LOG_TAG, what, column, int(bad.sum()), frame[column].iloc[int(np.flatnonzero(bad)[0])]))
    return values.astype(np.int64)


def _checked(frame: pd.DataFrame, keys: list, value: str, what: str) -> pd.DataFrame:
    """``frame[keys + [value]]`` with ``value`` as int64, after the checks of the input contract."""
    _require_columns(frame, keys + [value], what)
    for key in keys:
        if frame[key].isna().any():
            raise ValueError("%s %s: %s is missing in %d row(s)" % (_LOG_TAG, what, key, int(frame[key].isna().sum())))
    if "shift_class" in keys:
        unknown = sorted(set(frame["shift_class"].astype(str)) - set(SHIFT_CLASSES))
        if unknown:
            raise ValueError("%s %s: class(es) %s are not in %s" % (_LOG_TAG, what, unknown, SHIFT_CLASSES))
    duplicated = frame.duplicated(subset=keys, keep=False)
    if duplicated.any():
        raise ValueError("%s %s: the key %s appears more than once (first: %s)"
                         % (_LOG_TAG, what, keys, frame.loc[duplicated, keys].iloc[0].tolist()))
    out = frame[keys].reset_index(drop=True).copy()
    out[value] = _whole_numbers(frame, value, what)
    return out


def _balance(slots: np.ndarray, floor_cut: np.ndarray, persons: np.ndarray, *, max_iterations: int,
             tolerance: float, fill_tolerance: float, name: str, sites: list) -> tuple:
    """Fractional reservations ``x[k, s]`` of one class (step 2 of :func:`allocate_site_floors`).

    Returns ``(x, iterations, converged)``: ``x`` of the last pass, the passes run, and whether every site that can
    still rise came within ``fill_tolerance`` persons of its cut floor.
    """
    n_cells, n_sites = slots.shape
    supply = slots.sum(axis=0).astype(float)
    target = floor_cut.astype(float)
    active = (supply > 0) & (target > 0)
    x = np.zeros((n_cells, n_sites))
    if not active.any() or not n_cells:
        return x, 0, True
    # Inactive sites ask for nothing: their target is 0 (the divisor 1 only avoids 0 / 0).
    target = np.where(active, target, 0.0)
    divisor = np.where(active, supply, 1.0)
    cap = np.where(active, supply / np.where(active, target, 1.0), 1.0)
    slots_float = slots.astype(float)
    lam = np.ones(n_sites)
    for iteration in range(1, max_iterations + 1):
        ask = np.minimum(slots_float, (lam * target)[None, :] * slots_float / divisor[None, :])
        asked = ask.sum(axis=1)
        give = np.ones(n_cells)
        positive = asked > 0
        give[positive] = np.minimum(1.0, persons[positive] / asked[positive])
        x = give[:, None] * ask
        fill = x.sum(axis=0)
        rising = active & (fill < target - tolerance) & (lam < cap)
        # Settled when every site that can still rise is within fill_tolerance persons of its cut floor (see the
        # docstring of allocate_site_floors on why the gap is measured in persons, not as a factor change).
        open_gap = rising & (target - fill > fill_tolerance)
        if not open_gap.any():
            return x, iteration, True
        new_lam = _solve_factors(lam, rising, ask, asked, slots_float, target, divisor, cap, persons)
        if np.array_equal(new_lam, lam):
            break  # no factor moves any more in floating point: further passes cannot close the gap
        lam = new_lam
    gap = np.where(open_gap, target - fill, -np.inf)
    worst = int(np.argmax(gap))
    logger.warning("%s %s: the balancing did not settle within %d of at most %d iterations; %d site(s) still more "
                   "than %.1g persons below their cut floor, the largest gap is %.6g persons at site %s; the last "
                   "pass is rounded; the refill still raises each site to its cut floor where cells have persons of the "
                   "class and slots of the site left, so the floor is kept there and only the split over the cells "
                   "can differ from the balanced one", _LOG_TAG, name, iteration,
                   max_iterations, int(open_gap.sum()), fill_tolerance, gap[worst], sites[worst])
    return x, iteration, False


def _fill_with_others_fixed(lam: np.ndarray, slots: np.ndarray, target: np.ndarray, divisor: np.ndarray,
                            rest: np.ndarray, persons: np.ndarray) -> np.ndarray:
    """Fill of each given site at the factors ``lam`` while the asks of the other sites in every cell stay ``rest``:
    the rule of step 2 of :func:`allocate_site_floors` for one site, ``g_k = min(1, persons_k / (rest_k + ask_k))``."""
    ask = np.minimum(slots, (lam * target)[None, :] * slots / divisor[None, :])
    total = rest + ask
    give = np.where(total > 0, np.minimum(1.0, persons[:, None] / np.where(total > 0, total, 1.0)), 1.0)
    return (give * ask).sum(axis=0)


def _solve_factors(lam: np.ndarray, rising: np.ndarray, ask: np.ndarray, asked: np.ndarray, slots: np.ndarray,
                   target: np.ndarray, divisor: np.ndarray, cap: np.ndarray, persons: np.ndarray) -> np.ndarray:
    """The factors of the next pass: each rising site's factor solved by bisection with the other sites fixed.

    The fill of a site is continuous and non-decreasing in its own factor, so the largest factor in
    ``[lam_s, S_s / F_s]`` whose fill does not pass ``F_s`` is found by halving the bracket
    :data:`BISECTION_STEPS` times (a site whose fill stays at or below ``F_s`` even with every slot asked takes
    ``S_s / F_s``). All rising sites are solved at once against the asks of the current pass (a Jacobi step); as the
    other factors rise too, each site's fill can only fall, so no site passes its floor, and the next pass solves
    again. The factors only grow.
    """
    rows = np.flatnonzero(rising)
    rest = np.maximum(asked[:, None] - ask[:, rows], 0.0)
    args = (slots[:, rows], target[rows], divisor[rows], rest, persons)
    low, high = lam[rows].copy(), cap[rows].copy()
    solved = high.copy()
    reaches = _fill_with_others_fixed(high, *args) > target[rows]
    if reaches.any():
        args = (slots[:, rows][:, reaches], target[rows][reaches], divisor[rows][reaches], rest[:, reaches], persons)
        low, high = low[reaches], high[reaches]
        for _ in range(BISECTION_STEPS):
            middle = 0.5 * (low + high)
            within = _fill_with_others_fixed(middle, *args) <= args[1]
            low = np.where(within, middle, low)
            high = np.where(within, high, middle)
        solved[reaches] = low
    out = lam.copy()
    out[rows] = np.maximum(lam[rows], solved)
    return out


def _whole_persons(x: np.ndarray, persons: np.ndarray, slots: np.ndarray, floor_cut: np.ndarray, name: str,
                   cells: list, sites: list) -> tuple:
    """Whole persons from ``x`` (steps 3 to 5 of :func:`allocate_site_floors`): rounding, cell limit, refill up to
    the cut floor ``floor_cut``.

    Returns ``(reserved, rounded_total, taken_back, refilled)``: the int64 matrix, the sum of the rounded totals
    ``T_s`` over the sites, and the units the cell limit took back and the refill added.
    """
    if not x.size:
        return np.zeros(x.shape, dtype=np.int64), 0, 0, 0
    whole = np.floor(np.cumsum(x, axis=0) + ROUNDING_OFFSET)
    reserved = np.diff(whole, axis=0, prepend=np.zeros((1, x.shape[1]))).astype(np.int64)
    # The rounded total of each site before the cell limit (the last running sum, so exactly the sum of the rows).
    target = whole[-1].astype(np.int64)
    taken_back = 0
    for k in np.flatnonzero(reserved.sum(axis=1) > persons):
        while reserved[k].sum() > persons[k]:
            gain = np.where(reserved[k] > 0, reserved[k] - x[k], -np.inf)
            reserved[k, int(np.argmax(gain))] -= 1  # first maximum: the smaller site id on a tie (sorted sites)
            taken_back += 1
    # Refill every site below its cut floor (not only up to T_s after a take-back): a unit the rounding dropped, a gap
    # left by an unsettled balancing and a unit the cell limit took back are all placed where a cell still has a
    # person of the class and a slot of the site.
    refilled = 0
    spare_persons = persons - reserved.sum(axis=1)
    for s in range(x.shape[1]):
        total = int(reserved[:, s].sum())
        while total < floor_cut[s]:
            open_cells = (spare_persons > 0) & (slots[:, s] - reserved[:, s] > 0)
            if not open_cells.any():
                break  # no cell has both a person and a slot left: a real shortfall of persons
            k = int(np.argmax(np.where(open_cells, x[:, s] - reserved[:, s], -np.inf)))  # tie: smaller cell
            reserved[k, s] += 1
            spare_persons[k] -= 1
            total += 1
            refilled += 1
    over_slots = reserved > slots
    if (reserved < 0).any() or over_slots.any():
        k, s = (np.argwhere(over_slots)[0] if over_slots.any() else np.argwhere(reserved < 0)[0])
        raise AssertionError("%s %s: rounding gave %d reserved slots for %d slots in cell %s at site %s; the rule "
                             "cannot give that" % (_LOG_TAG, name, reserved[k, s], slots[k, s], cells[k], sites[s]))
    return reserved, int(target.sum()), taken_back, refilled


def allocate_site_floors(holders: pd.DataFrame, own_slots: pd.DataFrame, other_slots: pd.DataFrame,
                         floors: pd.DataFrame, *, max_iterations: int = DEFAULT_MAX_ITERATIONS, tolerance: float = 1e-9,
                         fill_tolerance: float = FILL_TOLERANCE_PERSONS,
                         warn_shortfall_rate: float = 0.5) -> pd.DataFrame:
    """Reserve slots at the floor sites for persons of each class, per home cell of the exchange.

    Parameters
    ----------
    holders : pandas.DataFrame
        ``cell, shift_class, persons``: persons of the class in the cell (a missing row is 0 persons).
    own_slots : pandas.DataFrame
        ``cell, shift_class, site_id, slots``: rows of the cell at the site whose occupant has the class (that slot
        can serve the class only, its occupant stays).
    other_slots : pandas.DataFrame
        ``cell, site_id, slots``: rows of the cell at the site whose occupant has the class ``other`` (a free slot;
        it can serve one class only).
    floors : pandas.DataFrame
        ``site_id, shift_class, floor_persons`` (for instance :func:`site_floors`; further columns are ignored).
        A site and class without a row has no floor; slots at a site without any floor row take no part.
    max_iterations : int
        Limit of the passes of the balancing (step 2); reaching it warns once (the refill of step 5 still closes the
        gap where cells have persons of the class and slots of the site left). Default
        :data:`DEFAULT_MAX_ITERATIONS`.
    tolerance : float
        Persons: a site whose fill is at most this far below its cut floor no longer raises its factor (step 2).
    fill_tolerance : float
        Persons: the balancing has settled when every site that can still rise is at most this far below its cut
        floor (step 2). Must be positive and below :data:`ROUNDING_OFFSET`, so that a settled site that reaches its
        cut floor is rounded to it (step 3).
    warn_shortfall_rate : float
        A class whose shortfall (``floor_persons - reserved`` over its sites) exceeds this share of its floor persons
        is logged as a warning; a class with floor persons but nothing reserved always is. ASSUMPTION: a parameter
        set here (default 0.5), not a measured share; it flags a broken input (empty cells, slots at the wrong
        sites) or floors far above what the home cells can give, which the per-site table then shows.

    Rule (classes in the order of ``SHIFT_CLASSES``, cells and sites sorted)
    -------------------------------------------------------------------------
    1. Slots of the class: ``slots[k, s] = own_slots[k, s] + other_left[k, s]``. ``other_left`` starts as
       ``other_slots`` and loses, after each class, ``max(0, reserved[k, s] - own_slots[k, s])``: a class fills its
       own slots first and a free slot serves one class only. ``S_s`` = the slots of site ``s`` over all cells;
       ``F_s = min(floor_persons_s, S_s)`` (a floor above the slots is cut). A site with ``S_s == 0`` or
       ``F_s == 0`` asks for nothing.
    2. Balancing with a factor ``lam_s`` per site, starting at 1. Repeat: every cell is asked
       ``ask[k, s] = min(slots[k, s], lam_s * F_s * slots[k, s] / S_s)``; a cell with fewer persons than all sites
       ask of it gives each site the same fraction ``g_k = min(1, persons_k / sum_s ask[k, s])`` (1 where nothing is
       asked), so ``x[k, s] = g_k * ask[k, s]`` and ``fill_s = sum_k x[k, s]``. Every site with ``fill_s`` more than
       ``tolerance`` below ``F_s`` and ``lam_s < S_s / F_s`` takes as its next factor the largest one in
       ``[lam_s, S_s / F_s]`` whose fill, with the asks of the other sites in each cell held as they are, does not
       pass ``F_s``, found by bisection (``_solve_factors``; ``S_s / F_s`` when even that fill stays at or below
       ``F_s``). Stop when every site that can still rise is at most ``fill_tolerance`` persons below ``F_s``; else
       after ``max_iterations`` passes or when no factor moves any more in floating point (then one warning naming
       the largest gap; step 5 closes the gap where it can). The factors only grow, and the fill of a site is
       non-decreasing in its own factor and only falls when other factors grow, so no site passes its floor.

       Why bisection and a gap in persons: the update ``lam_s * F_s / fill_s`` of the first version reaches the
       same factors, but only linearly, at a rate near the share of the floor that cells without persons left
       already give (0.99 for a floor of 10000 of which a short cell gives 9900): it did not settle in 200 passes,
       and a stop on a relative factor change of 1e-9 left floors in the thousands several 1e-6 persons short. The
       bisection solves a site's own share of the problem in one pass; only the coupling between sites that share
       short cells needs further passes. Both start below the factors that balance the floors and only rise, so
       they end at the same factors. A gap of at most ``fill_tolerance`` (below :data:`ROUNDING_OFFSET`) is rounded
       to the floor whatever its size.
    3. Whole persons, per site: with ``c_k`` the running sum of ``x[., s]`` over the sorted cells,
       ``reserved[k, s] = floor(c_k + ROUNDING_OFFSET) - floor(c_(k-1) + ROUNDING_OFFSET)``; the rounded total of
       the site is ``T_s = floor(c_last + ROUNDING_OFFSET)``, at most ``F_s``.
    4. Cell limit: while a cell reserves more than its persons, one is taken back from the site with the largest
       ``reserved[k, s] - x[k, s]`` (on a tie the smaller site id).
    5. Refill, sites in sorted order: while a site reserves fewer than its cut floor ``F_s``, one unit goes to the
       cell with the largest ``x[k, s] - reserved[k, s]`` among the cells with a person of the class left
       (``persons_k > sum_s reserved[k, s]``) and a slot of the site left (``slots[k, s] > reserved[k, s]``); on a
       tie the smaller cell. Without such a cell the site stops: the rest is a shortfall of persons. This places a
       unit the cell limit took back, a fraction the rounding dropped (for instance at a site whose fill is bound by
       the persons of short cells) and a gap left by an unsettled balancing alike, so a site ends below its cut
       floor only where no cell has both a person of the class and a slot of the site left. The refill is greedy:
       an earlier site may take the last spare person of a cell that a later site would also have used.

    The result is checked against the slots of every cell and site, the persons of every cell and the cut floor of
    every site; a breach raises ``AssertionError`` at run time and is never clipped. By the construction above it
    cannot happen (``x <= slots`` per cell and site, the cumulative rounding of values at most an integer gives at
    most that integer, the cell limit and the refill keep the persons); the check guards against floating-point
    surprises in the running sums and against a later change of the rule.

    Logged per class (INFO): the share of the persons of the class who live in a cell with a slot at a floor site
    (only they can be reserved), floor persons, reserved, shortfall, the units of steps 4 and 5 and the balancing;
    a warning per class as described for ``warn_shortfall_rate``.

    Returns
    -------
    pandas.DataFrame
        :data:`RESERVATION_COLUMNS`, the rows with ``reserved > 0``, sorted by the order of ``SHIFT_CLASSES``, then
        ``cell``, then ``site_id``. ``attrs``:

        * ``sites``: :data:`SITE_RESULT_COLUMNS`, one row per row of ``floors``, sorted by the order of
          ``SHIFT_CLASSES``, then ``site_id``. ``slots`` = ``S_s``; ``shortfall`` = ``floor_persons - reserved``;
          ``binding`` :data:`BINDING_NONE` when ``reserved >= floor_persons``, :data:`BINDING_SLOTS` when the floor
          was above the slots (a site without a slot included) and every slot is reserved, else
          :data:`BINDING_SUPPLY`; ``balanced_fill`` = ``fill_s`` of step 2 (fractional persons, at most ``F_s``);
          ``floor_cut`` True when the floor was above the slots (``floor_persons > S_s``), shown beside
          ``binding``, which says ``supply`` when even the cut floor is not reached.
        * ``taken_back_by_cell_limit`` and ``refilled_after_cell_limit``: units per class of step 4 and of step 5
          (the refill adds units for every gap to the cut floor, so it can add more than the cell limit took back).
        * ``iterations`` and ``converged``: the balancing per class.

    Raises
    ------
    ValueError
        A missing column or key, an unknown class, a duplicated key, a count that is not a non-negative whole
        number, or a parameter outside its range.
    AssertionError
        The run-time check of the whole persons above failed (cannot happen by construction).
    """
    holders = _checked(holders, ["cell", "shift_class"], "persons", "holders")
    own_slots = _checked(own_slots, ["cell", "shift_class", "site_id"], "slots", "own slots")
    other_slots = _checked(other_slots, ["cell", "site_id"], "slots", "other slots")
    floors = _checked(floors, ["site_id", "shift_class"], "floor_persons", "floors")
    if max_iterations < 1 or not tolerance > 0 or not 0 < fill_tolerance < ROUNDING_OFFSET:
        raise ValueError("%s max_iterations must be at least 1, tolerance positive and fill_tolerance in (0, %g), got "
                         "%r, %r and %r" % (_LOG_TAG, ROUNDING_OFFSET, max_iterations, tolerance, fill_tolerance))
    if not 0.0 <= warn_shortfall_rate <= 1.0:
        raise ValueError("%s warn_shortfall_rate must lie in [0, 1], got %r" % (_LOG_TAG, warn_shortfall_rate))

    sites = sorted(set(floors["site_id"]))
    own_slots = own_slots[own_slots["site_id"].isin(sites)]
    other_slots = other_slots[other_slots["site_id"].isin(sites)]
    cells = sorted(set(own_slots["cell"]) | set(other_slots["cell"]))
    cell_index = pd.Index(cells)
    site_index = pd.Index(sites)
    n_cells, n_sites = len(cells), len(sites)

    def matrix(frame: pd.DataFrame, value: str) -> np.ndarray:
        out = np.zeros((n_cells, n_sites), dtype=np.int64)
        out[cell_index.get_indexer(frame["cell"]), site_index.get_indexer(frame["site_id"])] = frame[value].to_numpy()
        return out

    other_left = matrix(other_slots, "slots")
    reservations = []
    site_rows = {}
    iterations, converged, taken_back, refilled = {}, {}, {}, {}
    for name in SHIFT_CLASSES:
        own = matrix(own_slots[own_slots["shift_class"] == name], "slots")
        slots = own + other_left
        in_class = holders[holders["shift_class"] == name]
        persons = np.zeros(n_cells, dtype=np.int64)
        known = cell_index.get_indexer(in_class["cell"])
        persons[known[known >= 0]] = in_class["persons"].to_numpy()[known >= 0]
        floor_rows = floors[floors["shift_class"] == name]
        floor_persons = np.zeros(n_sites, dtype=np.int64)
        floor_persons[site_index.get_indexer(floor_rows["site_id"])] = floor_rows["floor_persons"].to_numpy()
        supply = slots.sum(axis=0)
        floor_cut = np.minimum(floor_persons, supply)

        x, iterations[name], converged[name] = _balance(slots, floor_cut, persons.astype(float),
                                                        max_iterations=max_iterations, tolerance=tolerance,
                                                        fill_tolerance=fill_tolerance, name=name, sites=sites)
        reserved, rounded_total, taken_back[name], refilled[name] = _whole_persons(x, persons, slots, floor_cut, name,
                                                                                   cells, sites)
        per_site = reserved.sum(axis=0)
        fill = x.sum(axis=0)
        if (per_site > floor_cut).any() or (reserved.sum(axis=1) > persons).any():
            raise AssertionError("%s %s: a site above its floor or a cell above its persons after the rounding; the "
                                 "rule cannot give that" % (_LOG_TAG, name))
        other_left = other_left - np.maximum(0, reserved - own)

        for k, s in np.argwhere(reserved > 0):
            reservations.append((name, cells[k], sites[s], int(reserved[k, s])))
        for site_id in floor_rows["site_id"]:
            s = site_index.get_loc(site_id)
            site_rows[(site_id, name)] = (int(supply[s]), int(per_site[s]), float(fill[s]))
        positions = site_index.get_indexer(floor_rows["site_id"])
        holders_near = (int(persons[slots.sum(axis=1) > 0].sum()), int(in_class["persons"].sum()))
        _log_class(name, floor_persons[positions], floor_cut[positions], supply[positions], per_site[positions],
                   holders_near=holders_near, rounded_total=rounded_total, taken_back=taken_back[name],
                   refilled=refilled[name], iterations=iterations[name], converged=converged[name],
                   warn_shortfall_rate=warn_shortfall_rate)

    result = pd.DataFrame([(cell, name, site_id, value) for name, cell, site_id, value in reservations],
                          columns=RESERVATION_COLUMNS)
    result["reserved"] = result["reserved"].astype(np.int64)
    result.attrs["sites"] = _site_table(floors, site_rows)
    result.attrs["taken_back_by_cell_limit"] = taken_back
    result.attrs["refilled_after_cell_limit"] = refilled
    result.attrs["iterations"] = iterations
    result.attrs["converged"] = converged
    return result


def _binding(floor_persons: int, supply: int, reserved: int) -> str:
    if reserved >= floor_persons:
        return BINDING_NONE
    # The floor was cut to the slots (a site without a slot has floor > 0 = supply) and every slot is reserved.
    if floor_persons > supply and reserved >= supply:
        return BINDING_SLOTS
    return BINDING_SUPPLY


def _site_table(floors: pd.DataFrame, site_rows: dict) -> pd.DataFrame:
    """:data:`SITE_RESULT_COLUMNS` in the order of the classes, then of the sites."""
    rows = []
    for name in SHIFT_CLASSES:
        for row in floors[floors["shift_class"] == name].sort_values("site_id").itertuples(index=False):
            supply, reserved, fill = site_rows[(row.site_id, name)]
            floor_persons = int(row.floor_persons)
            rows.append((row.site_id, name, floor_persons, supply, reserved, floor_persons - reserved,
                         _binding(floor_persons, supply, reserved), fill, floor_persons > supply))
    table = pd.DataFrame(rows, columns=SITE_RESULT_COLUMNS)
    for column in ("floor_persons", "slots", "reserved", "shortfall"):
        table[column] = table[column].astype(np.int64)
    table["floor_cut"] = table["floor_cut"].astype(bool)
    return table


def _log_class(name: str, floor_persons: np.ndarray, floor_cut: np.ndarray, supply: np.ndarray,
               per_site: np.ndarray, *, holders_near: tuple, rounded_total: int, taken_back: int, refilled: int,
               iterations: int, converged: bool, warn_shortfall_rate: float) -> None:
    """One INFO line per class over the sites with a floor row of the class (the arrays are restricted to them): the
    persons of the class in cells with a slot of the class at a floor site (``holders_near``: that count and all
    persons of the class), floor persons, reserved, shortfall (rates of the floor persons), the units of the cell
    limit and the refill, the balancing and the sites per binding. Then at most one warning: nothing reserved for a
    class with floor persons (always), else a shortfall rate above ``warn_shortfall_rate``."""
    total_floor = int(floor_persons.sum())
    total_reserved = int(per_site.sum())
    shortfall = total_floor - total_reserved
    counts = {binding: 0 for binding in BINDINGS}
    for floor_s, supply_s, reserved_s in zip(floor_persons, supply, per_site):
        counts[_binding(int(floor_s), int(supply_s), int(reserved_s))] += 1
    logger.info("%s %s: persons of the class in cells with a slot of the class at a floor site %s; floor persons %d at "
                "%d site(s); reserved %s; shortfall %s, of which above the slots of the site %s; units taken back by "
                "the cell limit %s of the rounded totals; units added by the refill up to the cut floors %s of the cut "
                "floors; balancing %d iteration(s), converged %s; sites by binding %s", _LOG_TAG, name,
                _rate(*holders_near), total_floor, len(floor_persons), _rate(total_reserved, total_floor),
                _rate(shortfall, total_floor), _rate(int((floor_persons - floor_cut).sum()), total_floor),
                _rate(taken_back, rounded_total), _rate(refilled, int(floor_cut.sum())), iterations, converged,
                counts)
    if total_floor > 0 and total_reserved == 0:
        logger.warning("%s %s: floor persons %d at %d site(s) but nothing is reserved (slots of the class at the floor "
                       "sites %d; persons of the class in cells with such a slot %s); check the slots and the cells "
                       "of the floor sites", _LOG_TAG, name, total_floor, len(floor_persons), int(supply.sum()),
                       _rate(*holders_near))
    elif total_floor > 0 and shortfall > warn_shortfall_rate * total_floor:
        logger.warning("%s %s: shortfall %s of the floor persons is above the warning share %.2f (above the slots of "
                       "the site %s; sites by binding %s)", _LOG_TAG, name, _rate(shortfall, total_floor),
                       warn_shortfall_rate, _rate(int((floor_persons - floor_cut).sum()), total_floor), counts)
