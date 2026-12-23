"""Type and capacitate a cell's ALKIS footprints, census-calibrated."""
from __future__ import annotations
import logging
from dataclasses import dataclass
import numpy as np, pandas as pd
from braunschweig.popsim.cells import derive_1km_parent_id, parse_inspire_id
from braunschweig.synthesis.locations.cell_building_signals import THREE_CLASSES
from braunschweig.synthesis.locations.university_assignment import controlled_round

logger = logging.getLogger(__name__)

FLOOR_HEIGHT_M = 3.0
# In cells with NO census building-type counts (suppression), a footprint of at
# least this many floors is typed MFH from its LoD2 height alone. =4 floors (~10.5 m)
# is the classic MFH-block cutoff; it was the single-peaked optimum (type-fidelity max,
# over-capacity min) in the Salzgitter real-population sweep (scripts/lod2_height_sweep.py),
# beating both lower thresholds (which mislabel 2-storey EFH as MFH) and higher ones.
MFH_MIN_FLOORS = 4
# Lower edge of the first MFH dwelling class (3-6), in dwelling equivalents.
MFH_MIN_DWELLINGS = 3


def building_volume(area_m2, height_m, floor_height=FLOOR_HEIGHT_M):
    a = float(area_m2) if area_m2 == area_m2 else 0.0
    floors = 1
    if height_m is not None and height_m == height_m and height_m > 0:   # not None, not NaN, positive
        floors = max(1, int(round(float(height_m) / floor_height)))
    return a * floors


def assign_building_types(footprints: pd.DataFrame, geb_counts: dict, rng) -> pd.DataFrame:
    out = footprints.copy().reset_index(drop=True)
    k = len(out)
    if k == 0:
        out["btype"] = pd.Series(dtype=object)
        return out
    total = sum(max(0.0, float(geb_counts.get(c, 0.0))) for c in THREE_CLASSES)
    if total <= 0:
        # No census building-type counts for this cell (suppression). Fall back to
        # LoD2 height as the sole typing signal: a footprint of >= MFH_MIN_FLOORS
        # floors is typed MFH, everything else EFH. `sonst` is intentionally NOT
        # produced here -- without census signal there is nothing to distinguish a
        # "sonstiges" building from an MFH by geometry alone. When height is absent
        # (no column) or entirely missing (all-NaN), this reduces to the original
        # byte-identical all-EFH fallback, since building_volume(1.0, NaN/None) == 1.
        if "height_m" in out.columns and out["height_m"].notna().any():
            floors = np.array([building_volume(1.0, h) for h in out["height_m"].to_numpy()])
            out["btype"] = np.where(floors >= MFH_MIN_FLOORS, "mfh", "efh_zfh").astype(object)
        else:
            out["btype"] = "efh_zfh"
        return out
    n_mfh = int(round(k * max(0.0, geb_counts.get("mfh", 0.0)) / total))
    n_sonst = int(round(k * max(0.0, geb_counts.get("sonst", 0.0)) / total))
    n_mfh = min(n_mfh, k)
    n_sonst = min(n_sonst, k - n_mfh)
    if "area_m2" in out.columns and "height_m" in out.columns:
        key = np.array([building_volume(a, h) for a, h in zip(out["area_m2"].to_numpy(), out["height_m"].to_numpy())], float)
    else:
        key = out["area_m2"].fillna(0).to_numpy()
    order = key.argsort()[::-1]   # largest volume first -> MFH
    btype = np.array(["efh_zfh"] * k, dtype=object)
    btype[order[:n_mfh]] = "mfh"                 # largest -> MFH
    btype[order[k - n_sonst:]] = "sonst"         # smallest -> sonstiges
    out["btype"] = btype
    return out


def round_types_by_square(cells: pd.DataFrame, n_buildings: pd.Series, seed: int) -> pd.DataFrame:
    """Whole buildings per type for every cell, keeping the buildings per type of every 1 km square.

    :func:`assign_building_types` rounds ``k * share`` in every cell on its own, which loses the fractions of
    a census table with harmonized (fractional) counts. This function rounds the cells of one 1 km square
    together with :func:`university_assignment.controlled_round` (Cox 1987): one row per cell, one column per
    type, value ``k * share``. Afterwards

    - every value is its floor or ceiling, without a systematic shift (the mean over seeds is the value),
    - the types of a cell add up to exactly ``k``, so ``assign_building_types`` gives exactly these numbers,
    - the buildings of a type in a square are the floor or the ceiling of their real sum.

    Pass ALL cells of a square, also those without a household. Otherwise the type of a building depends on
    which cells the calling stage has loaded.

    No production stage calls this function yet.

    Args:
        cells: one row per 100 m cell with ``ZENSUS100m``, ``geb_efh_zfh``, ``geb_mfh`` and ``geb_sonst``
            (census buildings per type, as ``cell_building_signals.cell_signals`` returns them). Only the
            shares count. Negative counts are read as 0, as in ``assign_building_types``.
        n_buildings: whole number ``k`` of buildings whose centroid lies in the cell, by cell id. A cell that
            is missing here has none.
        seed: general random seed (>= 0). Every square draws from its own stream, made of the seed and the
            position of the square, so other squares and the order of the rows have no influence.

    Returns:
        A copy of ``cells`` with whole numbers (float64) in the three type columns. Cells without a building
        centroid or without any type keep their counts.

    Raises:
        ValueError: on a duplicate cell, a missing or infinite count, or a ``k`` that is not a whole number >= 0.
        RuntimeError: if the types of a cell do not add up to ``k`` (an implementation error, never expected).
    """
    columns = [f"geb_{kind}" for kind in THREE_CLASSES]
    ids = cells["ZENSUS100m"]
    if ids.duplicated().any() or n_buildings.index.duplicated().any():
        raise ValueError("[building_typing] a cell is given more than once")
    known = n_buildings.to_numpy(dtype=float)
    if not (np.isfinite(known) & (known >= 0) & (known == np.rint(known))).all():
        raise ValueError("[building_typing] the number of buildings of a cell must be a whole number >= 0")
    # float64 before any sum: the census columns are float32, and a float32 sum would miss k by more than the
    # tolerance of controlled_round, which could then give a cell one building too many or too few.
    counts = np.array(cells[columns], dtype=np.float64)
    if not np.isfinite(counts).all():
        raise ValueError("[building_typing] the building counts per type must be finite")
    weights = np.maximum(counts, 0.0)
    totals = weights.sum(axis=1)
    k = ids.map(n_buildings).fillna(0).to_numpy(dtype=np.float64)

    chosen = np.flatnonzero((k > 0) & (totals > 0))
    table = pd.DataFrame(weights[chosen] * k[chosen, None] / totals[chosen, None],
                         index=ids.to_numpy()[chosen], columns=columns).sort_index()
    # An array: pandas 2 gives a tuple as group name when the list has one entry.
    squares = np.array([derive_1km_parent_id(cell) for cell in table.index])
    parts = []
    for square, part in table.groupby(squares, sort=False):
        _, north_m, east_m = parse_inspire_id(square)
        parts.append(controlled_round(part, np.random.default_rng([seed, north_m, east_m])))

    out = cells.copy()
    if parts:
        counts[chosen] = pd.concat(parts).loc[ids.to_numpy()[chosen]].to_numpy()
        if not np.array_equal(counts[chosen].sum(axis=1), k[chosen]):
            raise RuntimeError("[building_typing] the rounded types of a cell do not add up to its buildings")
    out[columns] = counts
    with_buildings = k > 0
    logger.info(
        "[building_typing] types rounded by 1 km square: %d of %d cells with buildings (%d of %d buildings) in %d "
        "squares; %d cells without a census type keep the height rule, %d cells hold no building",
        len(chosen), with_buildings.sum(), k[chosen].sum(), k.sum(), len(parts),
        (with_buildings & (totals <= 0)).sum(), (~with_buildings).sum())
    return out


def residential_candidates(buildings, alkis, classified):
    """Residential OIs only. A classified care or non-housing site vetoes recovery."""
    residential = alkis.loc[alkis.activity.eq("residential"), "OI"].dropna()
    housing = classified.label_en.str.contains(r"\bresidential\b|\bwith housing\b", case=False, na=False)
    excluded = classified.loc[~housing | classified.bosserhof_class_clean.eq("nursing homes"),
                              "source_building_id"]
    eligible = buildings.OI.isin(residential) & ~buildings.OI.isin(excluded)
    return set(buildings.loc[eligible, "building_id"])


def recover_mfh(typed, whg, size_hist, candidates, occupied, original_slots=None):
    """Return revised typing, split and slots for one supported block, or None.

    The cell mean dwelling area is a plausibility check on the whole proposed
    load. A housing label alone says nothing about the number of dwellings.
    """
    types = typed["btype"].to_numpy()
    if ("height_m" not in typed or "mfh" in types or (types == "efh_zfh").sum() < 2
            or whg["mfh"] < MFH_MIN_DWELLINGS or not size_hist):
        return None
    volumes = [building_volume(a, h) for a, h in zip(typed.area_m2, typed.height_m)]
    i = int(np.argsort(volumes)[-1])
    if (typed.at[i, "btype"] != "efh_zfh" or typed.at[i, "building_id"] not in candidates
            or building_volume(1., typed.at[i, "height_m"]) < MFH_MIN_FLOORS):
        return None
    mean_m2 = sum(mid * n for mid, n in size_hist) / sum(n for _, n in size_hist)
    if original_slots is None:
        original_slots = build_slots_arrays(typed, whg, occupied, [], None)
    typed = typed.copy()
    typed.at[i, "btype"] = "mfh"
    split = slot_apportionment(typed, whg, occupied)
    count = split.type_slots[SLOT_CLASSES.index("mfh")]
    if count < MFH_MIN_DWELLINGS or volumes[i] < mean_m2 * max(count, whg["mfh"]):
        return None
    slots = build_slots_arrays(typed, whg, occupied, size_hist, None, apportionment=split)
    # A large apartment share must not strip smaller buildings of all slots.
    if not set(original_slots.building_id).issubset(slots.building_id):
        return None
    return typed, split, slots


def recovered_slots(revised, whg, capacity, size_hist, original_slots):
    """Slot split and slots of a cell retyped by :func:`recover_mfh`, at ``capacity``.

    ``original_slots`` are the slots of the first typing at the same ``capacity``.
    Every building in them keeps one. At the census capacity ``recover_mfh`` has
    checked that. With more households than census dwellings the larger split can
    still pass a small building over, which then takes a slot from the building with
    the most slots in its own class, else in the cell. The slot total never changes.
    """
    split = slot_apportionment(revised, whg, capacity)
    slots = build_slots_arrays(revised, whg, capacity, size_hist, None, apportionment=split)
    kinds = revised.set_index("building_id").btype
    required = dict.fromkeys(original_slots.building_id)
    for bid in required:
        held = slots.building_id.value_counts().sort_index()
        if bid in held.index:
            continue
        # Never empty: there are at least as many slots as required buildings.
        spare = held[(held > 1) | ~held.index.isin(list(required))]
        same_class = spare[(kinds.loc[spare.index] == kinds.at[bid]).to_numpy()]
        donor = (same_class if len(same_class) else spare).idxmax()
        row = slots.index[slots.building_id.eq(donor)][-1]
        slots.at[row, "building_id"] = bid
        slots.at[row, "btype"] = kinds.at[bid]
    return split, slots


def _expand_sizes(size_hist):
    sizes = []
    for mid, cnt in sorted(size_hist, reverse=True):  # largest first
        sizes.extend([float(mid)] * int(round(cnt)))
    return sizes


SLOT_CLASSES = ("efh_zfh", "mfh", "sonst")


@dataclass(frozen=True)
class SlotApportionment:
    """Per-class slot counts of one cell plus the fallback flags that explain them.

    ``reapportioned``: the census reports dwellings for a class that has NO typed
    footprint in the cell, so that class's share was redistributed over the classes
    that do have footprints (dwelling shares renormalised, or footprint-count shares
    when none of the available classes carries dwelling weight).
    ``dwellings_zero``: all three census dwelling counts are zero, so the shares come
    from the typed footprint counts.
    """

    total: int
    type_slots: tuple
    reapportioned: bool
    dwellings_zero: bool


def slot_apportionment(typed, whg_by_type, occupied) -> SlotApportionment:
    """Hamilton (largest-remainder) split of the cell's slot total over its typed classes.

    The total ``T = round(occupied)`` (the dwelling total when ``occupied`` is not
    positive) is apportioned ONLY over classes that have at least one typed footprint:
    a class without a footprint cannot host a slot, and skipping it afterwards used to
    drop its share of ``T`` (the surplus households became over-capacity in one
    building). Shares are the census dwelling shares renormalised over those classes;
    if they carry no dwelling weight, the typed footprint-count shares are used.
    ``sum(type_slots) == T`` whenever at least one class has a footprint.
    """
    btypes = typed["btype"].to_numpy(dtype=object)
    counts = [int((btypes == c).sum()) for c in SLOT_CLASSES]
    whg = [max(0.0, float(whg_by_type.get(c, 0.0))) for c in SLOT_CLASSES]
    tot_whg = sum(whg)
    occ = float(occupied) if occupied and occupied > 0 else tot_whg
    total = int(round(occ))
    available = [i for i, n in enumerate(counts) if n > 0]
    reapportioned = any(whg[i] > 0 and counts[i] == 0 for i in range(len(SLOT_CLASSES)))
    shares = [0.0] * len(SLOT_CLASSES)
    avail_whg = sum(whg[i] for i in available)
    if avail_whg > 0:
        for i in available:
            shares[i] = whg[i] / avail_whg
    elif available:
        n_typed = sum(counts)
        for i in available:
            shares[i] = counts[i] / n_typed
    exacts = [occ * sh for sh in shares]
    floors = [int(e) for e in exacts]
    remainders = [e - f for e, f in zip(exacts, floors)]
    ns = list(floors)
    if available:
        order_rem = sorted(available, key=lambda i: remainders[i], reverse=True)
        for k in range(total - sum(floors)):
            ns[order_rem[k % len(order_rem)]] += 1
    return SlotApportionment(total=total, type_slots=tuple(ns), reapportioned=reapportioned,
                             dwellings_zero=tot_whg <= 0)


def build_slots(typed, whg_by_type, occupied, size_hist, rng, apportionment=None):
    """Capacitated dwelling slots of one cell.

    ``apportionment`` is the cell's :func:`slot_apportionment`; pass it when the caller
    already computed it (same ``typed``/``whg_by_type``/``occupied``), else it is computed here.
    """
    rows = []
    CLASSES = SLOT_CLASSES
    if apportionment is None:
        apportionment = slot_apportionment(typed, whg_by_type, occupied)
    type_n = dict(zip(CLASSES, apportionment.type_slots))
    for cls in CLASSES:
        n = type_n[cls]
        b = typed[typed["btype"] == cls]
        if n <= 0 or len(b) == 0:
            continue
        if "height_m" in b.columns:
            w = np.array([building_volume(ar, hm) for ar, hm in zip(b["area_m2"].to_numpy(), b["height_m"].to_numpy())], float)
        else:
            w = b["area_m2"].fillna(0).to_numpy().astype(float)
        w = w / w.sum() if w.sum() > 0 else np.ones(len(b)) / len(b)
        caps = np.maximum(1, np.round(w * n)).astype(int)
        # trim/extend caps to exactly n (largest-volume/area buildings absorb the remainder)
        order = w.argsort()[::-1]
        bid = b["building_id"].to_numpy()
        slot_bids = []
        for j in order:
            slot_bids.extend([bid[j]] * caps[j])
        slot_bids = slot_bids[:n] if len(slot_bids) >= n else slot_bids + [bid[order[0]]] * (n - len(slot_bids))
        for sb in slot_bids:
            rows.append({"building_id": sb, "btype": cls})
    slots = pd.DataFrame(rows)
    if slots.empty:
        return pd.DataFrame(columns=["slot_id", "building_id", "btype", "size"])
    # assortative size: largest dwellings -> EFH, then MFH, then sonst
    sizes = _expand_sizes(size_hist)
    order_cls = {"efh_zfh": 0, "mfh": 1, "sonst": 2}
    slots = slots.sort_values("btype", key=lambda s: s.map(order_cls)).reset_index(drop=True)
    if len(sizes) >= len(slots):
        slots["size"] = sizes[:len(slots)]
    else:
        slots["size"] = (sizes + [sizes[-1]] * (len(slots) - len(sizes))) if sizes else 0.0
    slots["slot_id"] = np.arange(len(slots))
    return slots[["slot_id", "building_id", "btype", "size"]]


def build_slots_arrays(typed, whg_by_type, occupied, size_hist, rng, apportionment=None):
    """Array-backed equivalent of :func:`build_slots` for the default-ON path.

    It preserves the three-class Hamilton allocation (:func:`slot_apportionment`) and slot order exactly while
    avoiding a DataFrame filter and sort for every building class.
    """
    classes = SLOT_CLASSES
    if apportionment is None:
        apportionment = slot_apportionment(typed, whg_by_type, occupied)
    type_slots = apportionment.type_slots
    building_types = typed["btype"].to_numpy(dtype=object)
    positions_by_type = {kind: np.flatnonzero(building_types == kind) for kind in classes}

    building_ids = typed["building_id"].to_numpy()
    areas = typed["area_m2"].to_numpy()
    heights = typed["height_m"].to_numpy() if "height_m" in typed.columns else None
    rows = []
    for class_index, kind in enumerate(classes):
        n_slots = type_slots[class_index]
        positions = positions_by_type[kind]
        if n_slots <= 0 or len(positions) == 0:
            continue
        if heights is not None:
            weights = np.array(
                [building_volume(areas[position], heights[position]) for position in positions], float
            )
        else:
            weights = pd.Series(areas[positions]).fillna(0).to_numpy().astype(float)
        weight_sum = weights.sum()
        weights = weights / weight_sum if weight_sum > 0 else np.ones(len(positions)) / len(positions)
        capacities = np.maximum(1, np.round(weights * n_slots)).astype(int)
        largest_first = weights.argsort()[::-1]
        ordered_buildings = []
        for relative_position in largest_first:
            ordered_buildings.extend(
                [building_ids[positions[relative_position]]] * capacities[relative_position]
            )
        if len(ordered_buildings) >= n_slots:
            ordered_buildings = ordered_buildings[:n_slots]
        else:
            ordered_buildings.extend(
                [building_ids[positions[largest_first[0]]]] * (n_slots - len(ordered_buildings))
            )
        rows.extend((building_id, kind) for building_id in ordered_buildings)

    slots = pd.DataFrame(rows, columns=["building_id", "btype"])
    if slots.empty:
        return pd.DataFrame(columns=["slot_id", "building_id", "btype", "size"])
    # Keep the legacy pandas quicksort permutation observable for equal mapped
    # class keys. Although rows are already grouped by class, omitting this sort
    # changes within-class slot order for larger frames and therefore assignments.
    class_order = {"efh_zfh": 0, "mfh": 1, "sonst": 2}
    slots = slots.sort_values(
        "btype", key=lambda series: series.map(class_order)
    ).reset_index(drop=True)
    sizes = _expand_sizes(size_hist)
    if len(sizes) >= len(slots):
        slot_sizes = sizes[:len(slots)]
    else:
        slot_sizes = sizes + [sizes[-1]] * (len(slots) - len(sizes)) if sizes else 0.0
    slots["size"] = slot_sizes
    slots["slot_id"] = np.arange(len(slots))
    return slots[["slot_id", "building_id", "btype", "size"]]
