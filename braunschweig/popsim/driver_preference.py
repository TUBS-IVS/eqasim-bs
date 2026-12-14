"""Restricted comparison of original MiD respondents' usual car use (M7 B4)."""

import logging

import pandas as pd

from braunschweig.popsim.passenger_availability import (
    ATTRIBUTE_SOURCE_HOUSEHOLD_COLUMN as ORIGINAL_HH,
    ATTRIBUTE_SOURCE_PERSON_COLUMN as ORIGINAL_PERSON,
)

logger = logging.getLogger(__name__)

_RESIDENT = ["household_id", "person_id", "age", "has_license", "car_availability", "number_of_cars"]
_ORIGIN = ["H_ID", "P_ID", ORIGINAL_HH, ORIGINAL_PERSON, "HP_ALTER", "_driver_license",
           "_driver_use_band", "_driver_one_car_size"]


def _eligible(persons):
    return (persons["age"].ge(18) & persons["has_license"].eq(True)
            & persons["car_availability"].isin(["some", "all"])).fillna(False)


def ranked_pairs(sampled: pd.DataFrame, enriched: pd.DataFrame) -> dict[int, tuple[int, int]]:
    """Return synthetic IDs in higher/lower use order for intact one-car households.

    Call only on the restricted path, with the full sampled and retained resident
    rosters. A different diary is diagnostic only. No ranking confers access.
    """
    if not set(_RESIDENT + _ORIGIN).issubset(sampled) or not set(_RESIDENT).issubset(enriched):
        logger.warning("[driver_preference] No verifiable MiD comparison, all households neutral")
        return {}
    # Pre-sampling PopulationSim strings embed raw respondent IDs.
    if not all(pd.api.types.is_integer_dtype(sampled[key]) for key in ("household_id", "person_id")):
        logger.warning("[driver_preference] Missing synthetic integer IDs, all households neutral")
        return {}

    # Sampling can preserve duplicate row indices. Align only by synthetic ID,
    # rejecting ambiguous identities and changed household membership.
    s = sampled[_RESIDENT + _ORIGIN].reset_index(drop=True)
    hh = s["household_id"]
    retained = enriched[_RESIDENT].drop_duplicates("person_id", keep=False).set_index("person_id")
    current = retained.reindex(s["person_id"]).reset_index(drop=True)
    sizes = hh.value_counts(sort=False)
    intact = (s["person_id"].notna() & ~s["person_id"].duplicated(keep=False)
              & current["household_id"].eq(hh)
              & s[ORIGINAL_HH].eq(s["H_ID"]) & s["H_ID"].gt(0)
              & s[ORIGINAL_PERSON].eq(s["P_ID"]) & s["P_ID"].gt(0)
              & ~s.duplicated(["household_id", ORIGINAL_PERSON]))
    if "member_imputed" in sampled:
        intact &= sampled["member_imputed"].reset_index(drop=True).eq(False)
    original = s["HP_ALTER"].ge(18) & s["_driver_license"].eq(True)
    known = s["HP_ALTER"].lt(18) | s["_driver_license"].notna()
    unchanged = (known & s["HP_ALTER"].notna() & original.eq(_eligible(s))
                 & original.eq(_eligible(current)))
    one_car = (s["_driver_one_car_size"].eq(hh.map(sizes)) & s["number_of_cars"].eq(1)
               & current["number_of_cars"].eq(1))

    # Each household receives one local reason, including ties and missing
    # answers among the eligible pair only. Nothing is joined back to residents.
    eligible = original.fillna(False)
    checks = pd.DataFrame({
        "intact": intact.fillna(False), "origin": s[ORIGINAL_HH],
        "unchanged": unchanged.fillna(False), "eligible": eligible,
        "one_car": one_car.fillna(False), "band": s["_driver_use_band"].where(eligible),
    }).groupby(hh, sort=False)
    reason = pd.Series("ranked", index=sizes.index)
    reason.loc[checks.band.nunique().lt(2)] = "tie"
    reason.loc[checks.band.count().lt(2)] = "missing_response"
    reason.loc[~checks.unchanged.all() | checks.eligible.sum().ne(2)] = "eligibility"
    reason.loc[~checks.one_car.all()] = "stock_or_size"
    same_size = sizes.eq(enriched["household_id"].value_counts().reindex(sizes.index))
    reason.loc[~checks.intact.all() | checks.origin.nunique().ne(1) | ~same_size] = "roster"

    ranked = reason.index[reason.eq("ranked")]
    paired = eligible & hh.isin(ranked)
    members = s.loc[paired, ["household_id", "person_id", "_driver_use_band"]]
    # Lower MiD codes denote more frequent use.
    ordered = (members.sort_values("_driver_use_band")
               .groupby("household_id")["person_id"].agg(["first", "last"]))
    pairs = {key: (higher, lower) for key, higher, lower in ordered.itertuples(name=None)}
    log = logger.warning if not pairs and len(reason) else logger.info
    log("[driver_preference] ranked %d/%d (%.2f%%), neutral %d (%.2f%%), reasons %s",
        len(pairs), len(reason), 100 * len(pairs) / max(len(reason), 1),
        len(reason) - len(pairs), 100 * (len(reason) - len(pairs)) / max(len(reason), 1),
        reason.value_counts().to_dict())
    if {"source_H_ID", "source_P_ID"}.issubset(sampled):
        substituted = (sampled["source_H_ID"].ne(sampled[ORIGINAL_HH])
                       | sampled["source_P_ID"].ne(sampled[ORIGINAL_PERSON]))
        changed = substituted.fillna(False).reset_index(drop=True)
        logger.info("[driver_preference] ranked households with substituted diaries: %d",
                    hh[paired & changed].nunique())
    return pairs
