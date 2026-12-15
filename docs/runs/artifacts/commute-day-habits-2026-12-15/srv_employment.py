"""Reproduce the #419 aggregate comparators on the host licensed for SrV 2023."""
import hashlib
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from braunschweig.analysis.synthesis.home_office_report import _counts
from braunschweig.calibration import srv_school_weight as school
from braunschweig.calibration import srv_work_participation as work
from braunschweig.calibration.srv_distance_targets import ZGB_KREISE
from braunschweig.synpp_tokens import file_sha256

KEY = ["HHNR", "PNR"]
FACTORS = Path("eqasim-data/data/braunschweig/srv/srv2023_school_weight_factors.csv")


def employment_table(raw):
    persons = school.read_srv_persons(raw, FACTORS)
    answers = pd.read_csv(raw / school.PERSONS_FILE, **school.CSV_READ_KWARGS,
                          usecols=KEY + ["V_WOHNUNG_HO", "STICHTAG_WTAG"])
    people = persons.merge(answers, on=KEY, validate="1:1")
    weights = people[["weight_plain", "weight"]]
    people = people.loc[
        people.kreis.isin(ZGB_KREISE) & people.MITTL_WERKTAG.eq(work.AVERAGE_WEEKDAY)
        & people.STICHTAG_WTAG.isin([2, 3, 4]) & people.V_WOHNUNG_HO.isin(work.V_WOHNUNG_HO_ASKED)
        & (np.isfinite(weights) & weights.ge(0)).all(axis=1)
    ].copy()
    part = people.V_ERW.eq(10)
    full = people.V_ERW.eq(9)
    if (len(people), part.sum(), full.sum()) != (8016, 1988, 5667):
        raise ValueError("The SrV employment groups differ from the frozen #419 study")

    trips = pd.read_csv(raw / "SrV2023_Wege.csv", usecols=KEY + ["V_ZWECK"], **school.CSV_READ_KWARGS)
    workplace = trips.loc[trips.V_ZWECK.eq(work.WORK_TRIP_PURPOSE), KEY]
    people["full_home"] = people.V_WOHNUNG_HO.eq(work.HOME_OFFICE_DAY)
    people["own_trip"] = ~people.full_home & pd.MultiIndex.from_frame(people[KEY]).isin(
        pd.MultiIndex.from_frame(workplace))
    people["absent"] = people.E_ANZ_WEGE.eq(-7)

    rows = []

    def checked_sample(group, selected, measures):
        cells = {name: selected & people[name] for name in measures}
        if "full_home" in measures:
            cells["neither"] = selected & ~(people.own_trip | people.full_home)
        counts = _counts(selected, cells, people.HHNR)
        if None in counts.values():
            raise ValueError(f"Insufficient respondent or household support for {group}")
        return people.loc[selected]

    def add(group, selected, measures=("own_trip",)):
        sample = checked_sample(group, selected, measures)
        for name in measures:
            rows.append(dict(group=group, measure=name, n_persons=len(sample),
                             n_households=sample.HHNR.nunique(),
                             share_plain=np.average(sample[name], weights=sample.weight_plain),
                             share_school_corrected=np.average(sample[name], weights=sample.weight)))

    main = ("own_trip", "full_home", "absent")
    # Also check the residual implied by the published regional totals.
    checked_sample("remainder", ~(part | full), main)
    add("part_time", part, main)
    add("full_time", full, main)
    women = people.sex.eq("f")
    add("part_time_women", part & women)
    add("part_time_others", part & ~women)
    for day in (2, 3, 4):
        add(f"part_time_day_{day}", part & people.STICHTAG_WTAG.eq(day))
    return pd.DataFrame(rows)


if __name__ == "__main__":
    raw = Path(sys.argv[1])
    table = employment_table(raw)
    for filename in (school.PERSONS_FILE, school.HOUSEHOLDS_FILE, "SrV2023_Wege.csv"):
        print(f"# SHA256 {filename} {file_sha256(raw / filename)}")
    factors = FACTORS.read_bytes().replace(b"\r\n", b"\n")
    print(f"# SHA256 (LF) {FACTORS.name} {hashlib.sha256(factors).hexdigest()}")
    table.to_csv(sys.stdout, index=False, float_format="%.8f", lineterminator="\n")
