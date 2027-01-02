"""The one rule for business trips between two stays at work (issue #901, ADR-0316).

These trips are commercial traffic inside the work activity. The MiD trip table of the model
(``braunschweig.popsim.mid.leg_repairs``) and the SrV target of the number of trips per day
(``scripts/extract_srv_trip_classes_kreis.py``) leave them out by this rule, so both count the same day.
Both surveys use the same two codes: MiD ``W_ZWECK``, SrV ``V_ZWECK`` and ``E_START_ZWECK``.
"""
from __future__ import annotations

import pandas as pd

OWN_WORKPLACE_CODE = 1      # MiD "Erreichen der Arbeitsstaette", SrV "Eigener Arbeitsplatz"
BUSINESS_CODE = 2           # MiD "dienstlich/geschaeftlich", SrV "Anderer Dienstort/-weg"


def business_trip_between_work_stays(origin: pd.Series, destination: pd.Series) -> pd.Series:
    """True where a trip leads from work to work and at least one end is a business trip's place (code 2).

    ``origin`` and ``destination`` are the purpose codes of the two ends; a missing or other code is not work.
    """
    at_work = [OWN_WORKPLACE_CODE, BUSINESS_CODE]
    return (origin.isin(at_work) & destination.isin(at_work)
            & (origin.eq(BUSINESS_CODE) | destination.eq(BUSINESS_CODE)))
