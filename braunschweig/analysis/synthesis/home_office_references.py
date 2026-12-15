"""Published MiD margins and local paired SrV reporting-day references for #419."""

from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.calibration import srv_school_weight as school
from braunschweig.calibration import srv_work_participation as work
from braunschweig.calibration.srv_distance_targets import WOLFSBURG_KREIS, ZGB_KREISE, _ags8
from braunschweig.synpp_tokens import file_sha256

_PERSON_KEY = ["HHNR", "PNR"]
_TRIPS_FILE = "SrV2023_Wege.csv"
_SRV_KEYS = ["weight_variant", "geography", "age_band", "school_class", "measure"]
_SRV_MEASURES = {
    "share_home_office_day": "full_home",
    "share_work_trip": "own_trip",
    "share_neither": "neither",
}
_MID_COLUMNS = [
    "table_id", "pdf_page", "day_scope", "population", "measure", "share", "mean_days",
    "n_unweighted", "multiple_response", "role",
]


def read_mid_reference(path: Path) -> pd.DataFrame:
    """Load published proportions and weekly means with their original unweighted bases."""
    data = pd.read_csv(path, comment="#")
    if data.empty or list(data.columns) != _MID_COLUMNS:
        raise ValueError(f"{path}: expected non-empty MiD reference with columns {_MID_COLUMNS}")
    labels = ["table_id", "day_scope", "population", "measure", "role"]
    if data[labels].isna().any().any() or data.duplicated(labels[:-1]).any():
        raise ValueError(f"{path}: missing labels or duplicate MiD reference keys")
    for column in ["pdf_page", "n_unweighted"]:
        values = pd.to_numeric(data[column], errors="coerce")
        if not (np.isfinite(values) & values.gt(0) & values.mod(1).eq(0)).all():
            raise ValueError(f"{path}: {column} must contain positive integers")
        data[column] = values.astype(int)
    if not data["multiple_response"].isin([True, False]).all() or data["multiple_response"].dtype != bool:
        raise ValueError(f"{path}: multiple_response must contain true or false")
    if not data[["share", "mean_days"]].notna().sum(axis=1).eq(1).all():
        raise ValueError(f"{path}: expected exactly one of share and mean_days per row")
    for column, maximum in [("share", 1), ("mean_days", 7)]:
        present = data[column].notna()
        values = pd.to_numeric(data[column], errors="coerce")
        if not values[present].between(0, maximum).all():
            raise ValueError(f"{path}: {column} must be in [0, {maximum}]")
        data[column] = values
    return data


def _validate_person_keys(persons: pd.DataFrame) -> None:
    if persons[_PERSON_KEY].isna().any().any() or persons.duplicated(_PERSON_KEY).any():
        raise ValueError("SrV persons: missing or duplicate person key (HHNR, PNR)")


def read_srv_reference(raw_dir: Path, factors_path: Path, *, own_work_by_status=False) -> pd.DataFrame:
    """Build the paired SrV references from the local delivery and existing school factors.

    The aggregate frame carries local diagnostics, municipality coverage and input SHA-256
    hashes in attrs. Run output and any disclosure review are the caller's responsibility.
    """
    paths = {
        "persons": raw_dir / school.PERSONS_FILE,
        "trips": raw_dir / _TRIPS_FILE,
        "households": raw_dir / school.HOUSEHOLDS_FILE,
        "school_weight_factors": factors_path,
    }
    persons = school.read_srv_persons(raw_dir, factors_path)
    answer_columns = _PERSON_KEY + ["V_WOHNUNG_HO"]
    trip_columns = _PERSON_KEY + ["V_ZWECK"]
    if own_work_by_status:
        answer_columns.append("STICHTAG_WTAG")
        trip_columns.append("E_ZWECK_9")
    answers = pd.read_csv(paths["persons"], usecols=answer_columns, **school.CSV_READ_KWARGS)
    _validate_person_keys(answers)
    described = persons.merge(answers, on=_PERSON_KEY, how="left", validate="1:1", indicator=True)
    if not described["_merge"].eq("both").all():
        raise ValueError("SrV persons: school-weight reader keys failed to match full-home answers")
    trips = pd.read_csv(paths["trips"], usecols=trip_columns, **school.CSV_READ_KWARGS)
    households = pd.read_csv(paths["households"], usecols=["HHNR", "AGS"], **school.CSV_READ_KWARGS)
    result = summarise_srv(described, trips, households)
    result.attrs["input_sha256"] = {name: file_sha256(path) for name, path in paths.items()}
    result.attrs["person_reader_diagnostics"] = dict(persons.attrs)
    if own_work_by_status:
        from braunschweig.analysis.synthesis.home_office_own_work import summarise_own_work_srv

        result.attrs["own_work_by_status"] = summarise_own_work_srv(described, trips, households)
    return result


def _srv_groups(persons: pd.DataFrame):
    """Overall, 20–69, decade groups and the residual outside the age split."""
    bands = school.age_band(persons["age"])
    yield "all", "all", persons
    age_groups = [("20_69", bands.notna())]
    age_groups.extend((f"{low}_{high}", bands.eq(f"{low}_{high}"))
                      for low, high in school.AGE_BANDS)
    for band, mask in age_groups:
        group = persons[mask]
        yield band, "all", group
        for degree in (school.SCHOOL_WITH, school.SCHOOL_WITHOUT, school.SCHOOL_OTHER):
            yield band, degree, group[group["school_class"].eq(degree)]
    yield "outside_20_69", "all", persons[bands.isna()]


def summarise_srv(persons: pd.DataFrame, trips: pd.DataFrame, households: pd.DataFrame) -> pd.DataFrame:
    """Aggregate paired person weights using the historical SrV work-participation definitions.

    Persons carry the columns of the school-weight reader plus the V_WOHNUNG_HO answer.
    Geography is `zgb` or the five-digit household Kreis. The ZGB estimate represents surveyed
    municipalities only. The local group aggregates may contain small cells.
    """
    _validate_person_keys(persons)
    if households["HHNR"].isna().any() or households["HHNR"].duplicated().any():
        raise ValueError("SrV households: missing or duplicate household key (HHNR)")
    if not persons["school_class"].isin(school.V_SCHULAB_CLASSES.values()).all():
        raise ValueError("SrV persons: expected a school class of with, without or other")

    household_ags = _ags8(households["AGS"])
    household_kreis = household_ags.str[:5]
    kreis = persons["HHNR"].map(pd.Series(household_kreis.array, index=households["HHNR"]))
    plain = pd.to_numeric(persons["weight_plain"], errors="coerce")
    corrected = pd.to_numeric(persons["weight"], errors="coerce")
    covered_asked = (
        pd.to_numeric(persons["MITTL_WERKTAG"], errors="coerce").eq(work.AVERAGE_WEEKDAY)
        & pd.to_numeric(persons["V_WOHNUNG_HO"], errors="coerce").isin(work.V_WOHNUNG_HO_ASKED)
        & kreis.isin(ZGB_KREISE)
    )
    valid_plain = np.isfinite(plain) & plain.ge(0)
    valid_corrected = np.isfinite(corrected) & corrected.ge(0)
    if not valid_plain[covered_asked].equals(valid_corrected[covered_asked]):
        raise ValueError("SrV weight variants must retain identical eligible person keys")
    eligible = persons[covered_asked & valid_plain].assign(_kreis=kreis, weight_plain=plain, weight=corrected)
    if eligible["_kreis"].eq(WOLFSBURG_KREIS).any():
        raise ValueError("SrV work-participation coverage changed: eligible residents in Wolfsburg")

    rows = []
    diagnostics = {}
    builder_columns = _PERSON_KEY + ["V_WOHNUNG_HO", "MITTL_WERKTAG"]
    for variant, weight in [("plain", plain), ("school_corrected", corrected)]:
        projected = persons[builder_columns].assign(GEWICHT_P_ZENSUS=weight.where(np.isfinite(weight)))
        table, diag = work.build_srv_work_participation(projected, trips, households)
        if diag["n_universe"] != len(eligible):
            raise ValueError("SrV reference universe disagrees with the historical builder")
        diagnostics[variant] = diag
        weight_column = "weight_plain" if variant == "plain" else "weight"
        for age, degree, group in _srv_groups(eligible):
            if age == "all":
                group_table = table
            else:
                projected = group[builder_columns].assign(GEWICHT_P_ZENSUS=group[weight_column])
                group_table, _ = work.build_srv_work_participation(projected, trips, households)
            for record in group_table.to_dict("records"):
                geography = record["code"]
                residents = group if geography == "zgb" else group[group["_kreis"].eq(geography)]
                weights = residents[weight_column].astype(float)
                base = float(weights.sum())
                sum_squared = float(weights.pow(2).sum())
                common = {
                    "weight_variant": variant, "geography": geography, "age_band": age,
                    "school_class": degree, "n_persons": record["n_persons"],
                    "n_households": residents["HHNR"].nunique(), "weighted_base": base,
                    "kish_persons": base**2 / sum_squared if sum_squared else np.nan,
                }
                rows.extend({**common, "measure": measure, "share": record[column]}
                            for column, measure in _SRV_MEASURES.items())

    result = pd.DataFrame(rows)[_SRV_KEYS + [
        "n_persons", "n_households", "kish_persons", "weighted_base", "share",
    ]]
    result.attrs["diagnostics"] = diagnostics
    result.attrs["covered_municipalities"] = sorted(set(household_ags[household_kreis.isin(ZGB_KREISE)]))
    return result
