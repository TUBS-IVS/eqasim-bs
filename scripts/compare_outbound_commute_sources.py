"""Put the survey, the register and the model share of commuters who leave the study region side by side (#357).

The sheet lists, per home Kreis and for the region, the share of commuters whose workplace lies outside the
eight Kreise of the study region (``srv_distance_targets.ZGB_KREISE``) from three sources:

* survey: SrV 2023 (the committed table of ``srv_outbound_commute``), selection ``any_length`` beside
  ``gis_valid``, plain weight;
* register: own calculation from data of the Statistik der Bundesagentur fuer Arbeit (BA), employees subject to
  social insurance, counted at the place of residence (reference date read from the files): the flows that leave the
  region from the Kreis export, the denominators from the Gemeinde employees file;
* model: persons of one model run, read from its ``srv_distance_summary.md`` as reported, not re-run; the date of
  the model column is the ``Generated at:`` line of that summary.

Two denominators are given for each source: every commuter (survey: persons with a known destination,
register: employees living in the area) and those who leave their municipality. The sheet states the three
definitions of "who is counted"; it gives no recommendation and does not rank the sources.

Register construction: "leaving the municipality" is the sum over the municipalities of a Kreis of all
out-commuters across the municipality boundary (employees file); the flows that leave the region come from the
Kreis export. ``n_outside_named`` sums the flows to named Kreise (five-digit destination codes) outside the
region; ``n_outside_with_pooled`` is the total of the Kreis out-commuters minus the flows to the other Kreise of
the region, so it also holds the pooled small flows (destination rows with ``x`` codes), differences from the
rounding of the BA counts to tens and anything the export does not list.

Dots in the BA files are German thousands separators ("38.720" is 38,720), never decimals.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import logging
import re
import sys
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.calibration import srv_outbound_commute as O  # noqa: E402
from braunschweig.calibration.srv_distance_targets import WOLFSBURG_KREIS, ZGB_KREISE  # noqa: E402

logger = logging.getLogger("compare_outbound_commute_sources")
_LOG_TAG = "[compare_outbound_commute_sources]"

SCRIPT_NAME = "scripts/compare_outbound_commute_sources.py"
OUT_STEM = "outbound_commute_sources"
DEFAULT_ARTIFACT_DIR = REPO / "docs" / "runs" / "artifacts" / "srv-distance-reference-prep-2026-12-22"
DEFAULT_SRV_DIR = REPO / "eqasim-data" / "data" / "braunschweig" / "srv"
DEFAULT_BA_GEMEINDE = REPO / "eqasim-data" / "data" / "braunschweig" / "statistik_pendler_20261218152443.csv"
DEFAULT_MODEL_SUMMARY = (REPO / "docs" / "runs" / "artifacts" / "popsim-full-rerun-20261120" / "srv" / "new"
                         / "srv_distance_summary.md")
COVERED_FILE = "srv2023_covered_municipalities.csv"

BA_COLUMNS = 10                      # origin name, code, destination name, code, then six counts
BA_HEADER_FIRST_CELL = "Wohnort"
_COUNT = re.compile(r"\d{1,3}(\.\d{3})*")      # "640", "38.720", "1.234.567": dots are thousands separators
KREIS_CODE = re.compile(r"\d{5}")
AGS_CODE = re.compile(r"\d{8}")
POOLED_IN_KREIS_CODE = re.compile(r"\d{5}xxx")   # small flows pooled within one known Kreis
TOTAL_CODE = "0"                     # destination code of "Auspendler insgesamt"
SHEET_EMPLOYEES = "Gemeindedaten"
MAX_HEADER_ROWS = 30
MODEL_SCOPES = ("all", "inter", "inter_zgb")
_MONTHS = {"januar": 1, "februar": 2, "maerz": 3, "märz": 3, "april": 4, "mai": 5, "juni": 6, "juli": 7,
           "august": 8, "september": 9, "oktober": 10, "november": 11, "dezember": 12}
# English month names for the texts, spelled out because strftime("%B") follows the locale of the machine.
_ENGLISH_MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
                   "November", "December")

DENOMINATORS = O.DENOMINATORS        # all_commuters, leaving_municipality
SURVEY_SELECTIONS = ("any_length", "gis_valid")
SURVEY_WEIGHTING = "plain"
LEVEL_KREIS, LEVEL_REGION = "kreis", "region"
REGION_WITHOUT_WOLFSBURG = "zgb_without_wolfsburg"
REGION_WITH_WOLFSBURG = "zgb_with_wolfsburg"

SHEET_COLUMNS = (
    ["denominator", "level_geo", "code", "name"]
    + [f"survey_{sel}_{col}" for sel in SURVEY_SELECTIONS
       for col in ("n_persons", "n_destination_unknown", "share", "ci95_low", "ci95_high")]
    + ["register_n_denominator", "register_n_outside_named", "register_share_named",
       "register_n_outside_with_pooled", "register_share_with_pooled",
       "model_n_denominator", "model_n_outside", "model_share",
       "gemeinde_table_all_n_outside", "gemeinde_table_all_n_known_destination", "gemeinde_table_all_share",
       "gemeinde_table_all_n_without_destination", "gemeinde_table_all_share_without_destination",
       "gemeinde_table_surveyed_n_outside", "gemeinde_table_surveyed_n_known_destination",
       "gemeinde_table_surveyed_share", "gemeinde_table_surveyed_n_without_destination",
       "gemeinde_table_surveyed_share_without_destination"])


# --------------------------------------------------------------------------------------------- BA exports
def parse_count(value, where):
    """A BA count: digits with optional dot thousands separators. Anything else raises."""
    text = str(value).strip()
    if not _COUNT.fullmatch(text):
        raise ValueError(f"{where}: {value!r} is not a count (digits with optional dot thousands separators); "
                         "a suppressed or decimal value must be handled explicitly, not read as a number")
    return int(text.replace(".", ""))


def read_ba_export(path):
    """Read a BA commuter export (semicolon, UTF-8, metadata lines, header row, data, footer).

    The header row is found by its first cell (``Wohnort``) instead of a fixed number of lines. Returns
    ``origin_name, origin_code, dest_name, dest_code, total`` (``total`` as an integer; the other counts are
    not needed). ``attrs`` holds ``gebietsstand``, ``berichtsmonat`` and ``datenstand`` when the file names them.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"BA export missing: {path.name}")
    with open(path, encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle, delimiter=";"))
    meta = {row[0].strip().lower(): row[1] for row in rows if len(row) == 2 and row[0].strip()}
    header_at = [i for i, row in enumerate(rows) if len(row) == BA_COLUMNS and row[0] == BA_HEADER_FIRST_CELL]
    if len(header_at) != 1:
        raise ValueError(f"{path.name}: expected exactly one header row starting with {BA_HEADER_FIRST_CELL!r}, "
                         f"found {len(header_at)}")
    records = []
    after_header = rows[header_at[0] + 1:]
    for position, row in enumerate(after_header):
        if len(row) != BA_COLUMNS or not row[1].strip():
            # The first row that is no data row ends the data (blank separator line before the export footer). A
            # data row after it would be dropped without notice, so the file must not hold one.
            later = [r for r in after_header[position + 1:] if len(r) == BA_COLUMNS and r[1].strip()]
            if later:
                raise ValueError(f"{path.name}: {len(later)} data row(s) follow a row without {BA_COLUMNS} columns "
                                 f"or without a code (data row {position + 1} after the header); reading would "
                                 "silently drop them")
            break
        records.append((row[0], row[1], row[2], row[3], parse_count(row[4], f"{path.name} {row[1]}->{row[3]}")))
    frame = pd.DataFrame(records, columns=["origin_name", "origin_code", "dest_name", "dest_code", "total"])
    if frame.empty:
        raise ValueError(f"{path.name}: no data rows after the header")
    frame.attrs.update({key: meta.get(key) for key in ("gebietsstand", "berichtsmonat", "datenstand")})
    logger.info("%s read %s: %d rows, berichtsmonat %s", _LOG_TAG, path.name, len(frame), meta.get("berichtsmonat"))
    return frame


def _kreis_of(code):
    return code[:5]


def register_outbound(ba_kreis, employees, kreise=ZGB_KREISE):
    """Per Kreis of ``kreise``: the register counts of out-commuters who leave the region (see the module text).

    ``ba_kreis`` has ``origin_code``, ``dest_code``, ``total`` (see :func:`read_ba_export`); ``employees`` has
    ``kreis``, ``n_employed_residents``, ``n_out_commuters_municipality`` (see :func:`employees_by_kreis`).
    ``n_pooled_flows`` is the REMAINDER of the Kreis total after the named flows (inside and outside the region):
    the pooled rows (destination codes with ``x``, column ``n_pooled_rows``) plus differences from the BA rounding
    to tens plus anything the export does not list.
    The region is ``kreise``. Each flow is counted once: the total row (destination ``0``) is the Kreis total, a
    named destination is a five-digit code, every other destination row (state or district aggregates, pooled
    ``x`` codes) is ignored for the named count and counted in ``n_aggregate_rows_ignored``. Raises when a Kreis
    lacks its total row, has a flow to itself, or has named flows that exceed its total.
    """
    employees = employees.set_index("kreis")
    rows = []
    for kreis in kreise:
        own = ba_kreis[ba_kreis["origin_code"] == kreis]
        total_rows = own[own["dest_code"] == TOTAL_CODE]
        if len(total_rows) != 1:
            raise ValueError(f"Kreis {kreis}: expected exactly one total row (destination {TOTAL_CODE!r}), "
                             f"found {len(total_rows)}")
        total = int(total_rows["total"].iloc[0])
        named = own[own["dest_code"].str.fullmatch(KREIS_CODE)]
        if (named["dest_code"] == kreis).any():
            raise ValueError(f"Kreis {kreis}: a flow to the Kreis itself is listed; the export should not hold one")
        inside = int(named.loc[named["dest_code"].isin(kreise), "total"].sum())
        outside_named = int(named.loc[~named["dest_code"].isin(kreise), "total"].sum())
        pooled = total - inside - outside_named
        pooled_rows = int(own.loc[own["dest_code"].str.contains("x"), "total"].sum())
        if pooled < 0:
            raise ValueError(f"Kreis {kreis}: the named flows ({inside + outside_named}) exceed the total "
                             f"({total}); the rows are probably counted twice")
        if kreis not in employees.index:
            raise ValueError(f"Kreis {kreis}: no employees row")
        rows.append({"kreis": kreis, "n_leaving_kreis": total, "n_to_other_region_kreise": inside,
                     "n_outside_named": outside_named, "n_pooled_flows": pooled,
                     "n_pooled_rows": pooled_rows,
                     "n_outside_with_pooled": total - inside,
                     "n_leaving_municipality": int(employees.loc[kreis, "n_out_commuters_municipality"]),
                     "n_employed_residents": int(employees.loc[kreis, "n_employed_residents"]),
                     "n_municipalities_out_suppressed": int(employees.loc[kreis].get("n_municipalities_out_suppressed", 0)),
                     "n_aggregate_rows_ignored": int(len(own) - len(total_rows) - len(named))})
    result = pd.DataFrame(rows)
    logger.info("%s register: %d Kreise, named flows outside the region %d, pooled rows %d, remainder after the "
                "named flows (pooled rows, rounding, unlisted) %d, aggregate rows ignored %d", _LOG_TAG, len(result),
                result["n_outside_named"].sum(), result["n_pooled_rows"].sum(), result["n_pooled_flows"].sum(),
                result["n_aggregate_rows_ignored"].sum())
    return result


def gemeinde_table_shares(flows, covered_ags, kreise=ZGB_KREISE, surveyed_kreise=O.SURVEYED_KREISE):
    """Out-of-region counts of the committed Gemeinde table: origins in the surveyed Kreise, all and surveyed only.

    A destination row is KNOWN when its code is a municipality (eight digits) or the pool of small flows
    within a known Kreis (five digits plus ``xxx``, "Uebrige Gemeinden (Kreis)"): the Kreis, and so inside or
    outside the region, is known. ``n_outside`` sums the known flows to a Kreis outside ``kreise``;
    ``n_known_destination`` is the sum of all known flows (the denominator). The out-commuters of the total row
    that appear in no destination row (``n_without_destination``) are left out of numerator and denominator,
    as the survey does with an unknown destination, and are counted. Any other destination code raises.
    """
    scoped = flows[flows["origin_code"].str[:5].isin(surveyed_kreise)]
    totals = scoped[scoped["dest_code"] == TOTAL_CODE]
    if totals["origin_code"].duplicated().any() or set(totals["origin_code"]) != set(scoped["origin_code"]):
        raise ValueError("Gemeinde table: every origin municipality needs exactly one total row")
    destinations = scoped[scoped["dest_code"] != TOTAL_CODE]
    known_shape = destinations["dest_code"].str.fullmatch(AGS_CODE) | destinations["dest_code"].str.fullmatch(
        POOLED_IN_KREIS_CODE)
    if not known_shape.all():
        raise ValueError("Gemeinde table: destination codes of an unknown shape (expected eight digits or five "
                         f"digits plus 'xxx'): {sorted(set(destinations.loc[~known_shape, 'dest_code']))[:5]}")
    outside = ~destinations["dest_code"].str[:5].isin(kreise)
    result = {}
    for label, keep in (("all", None), ("surveyed_municipalities", set(covered_ags))):
        pick = (lambda f: f) if keep is None else (lambda f: f[f["origin_code"].isin(keep)])
        n_total = int(pick(totals)["total"].sum())
        n_known = int(pick(destinations)["total"].sum())
        if n_known > n_total:
            raise ValueError(f"Gemeinde table ({label}): the destination rows ({n_known}) exceed the total rows "
                             f"({n_total}); a flow is probably counted twice")
        result[label] = {"n_outside": int(pick(destinations[outside])["total"].sum()), "n_known_destination": n_known,
                         "n_without_destination": n_total - n_known}
    logger.info("%s Gemeinde table: known destination %d of %d out-commuters (%.1f%% without destination, left out "
                "of both sides)", _LOG_TAG, result["all"]["n_known_destination"],
                result["all"]["n_known_destination"] + result["all"]["n_without_destination"],
                100.0 * result["all"]["n_without_destination"]
                / (result["all"]["n_known_destination"] + result["all"]["n_without_destination"]))
    return result


# ------------------------------------------------------------------------------ employees file (Excel)
def _norm(cell):
    return " ".join(str(cell).split()).lower()


SUPPRESSED = "*"     # the BA masks a cell for data protection; it is a missing value, never a zero


def _count_cell(value, where, allow_suppressed=False):
    text = str(value).strip()
    if allow_suppressed and text == SUPPRESSED:
        return pd.NA
    if not re.fullmatch(r"\d+", text):
        raise ValueError(f"{where}: {value!r} is not an integer count")
    return int(text)


def read_employees(path, kreise=None):
    """Employees at the place of residence and out-commuters per municipality from the BA Gemeinde file.

    The columns are identified by the text of the header rows, not by position: the municipality key (cell
    starting ``Schl``), the employees at the place of residence (cell ``Wohnort``) and the out-commuters (cell
    ``Aus-``, over ``pendler``). Each must be found exactly once. Rows with an eight-digit key are municipalities;
    the sum of the municipalities of a Kreis must equal the Kreis row of the file. Returns ``ags``, ``kreis``,
    ``n_employed_residents``, ``n_out_commuters_municipality``; ``attrs["stichtag"]`` is the reference
    date named in the header. ``kreise`` limits the rows to the municipalities of these Kreise (the file holds all
    of Germany, and suppressed cells elsewhere are of no interest); ``None`` keeps every row.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"BA employees file missing: {path.name}")
    sheet = pd.read_excel(path, sheet_name=SHEET_EMPLOYEES, header=None, dtype=object)
    key_cells = [(r, c) for r in range(min(len(sheet), MAX_HEADER_ROWS)) for c in sheet.columns
                 if str(sheet.iat[r, c]) != "nan" and _norm(sheet.iat[r, c]).startswith("schl")]
    if len(key_cells) != 1:
        raise ValueError(f"{path.name}: the header cell of the municipality key ('Schl. Nr.') must occur exactly "
                         f"once in the first {MAX_HEADER_ROWS} rows, found {len(key_cells)}")
    key_col = key_cells[0][1]
    key = sheet[key_col].map(lambda cell: str(cell).strip())
    first_data = [i for i, cell in enumerate(key) if AGS_CODE.fullmatch(cell)]
    if not first_data:
        raise ValueError(f"{path.name}: no municipality rows (eight-digit keys) in sheet {SHEET_EMPLOYEES!r}")
    header = sheet.iloc[:first_data[0]]

    def find(label, test):
        found = [c for c in header.columns if any(test(_norm(v)) for v in header[c] if str(v) != "nan")]
        if len(found) != 1:
            raise ValueError(f"{path.name}: the header cell for {label} must occur in exactly one column, "
                             f"found {len(found)}")
        return found[0]

    residents_col = find("employees at the place of residence ('Wohnort')", lambda t: t == "wohnort")
    out_col = find("out-commuters ('Aus-')", lambda t: t == "aus-")
    dates = {m for v in header.to_numpy().ravel() if str(v) != "nan" for m in re.findall(r"\d{2}\.\d{2}\.\d{4}", str(v))}
    if len(dates) != 1:
        raise ValueError(f"{path.name}: expected one reference date in the header, found {sorted(dates)}")

    data = sheet.iloc[first_data[0]:]
    codes = data[key_col].map(lambda cell: str(cell).strip())
    in_scope = codes.map(lambda c: kreise is None or c[:5] in kreise)
    municipal = data[codes.map(lambda c: bool(AGS_CODE.fullmatch(c))) & in_scope]
    frame = pd.DataFrame({
        "ags": codes[municipal.index].to_numpy(),
        "n_employed_residents": [_count_cell(v, f"{path.name} residents") for v in municipal[residents_col]],
        "n_out_commuters_municipality": pd.array(
            [_count_cell(v, f"{path.name} out-commuters", allow_suppressed=True) for v in municipal[out_col]],
            dtype="Int64")})
    frame.insert(1, "kreis", frame["ags"].str[:5])
    if frame["ags"].duplicated().any():
        raise ValueError(f"{path.name}: duplicated municipality keys")
    kreis_rows = data[codes.map(lambda c: bool(KREIS_CODE.fullmatch(c))) & in_scope]
    for code, value in zip(codes[kreis_rows.index], kreis_rows[residents_col]):
        part = frame.loc[frame["kreis"] == code, "n_employed_residents"]
        if len(part) and int(part.sum()) != _count_cell(value, f"{path.name} Kreis {code}"):
            raise ValueError(f"{path.name}: the municipalities of Kreis {code} sum to {int(part.sum())} employees, "
                             f"its Kreis row says {value}")
    frame.attrs["stichtag"] = next(iter(dates))
    n_suppressed = int(frame["n_out_commuters_municipality"].isna().sum())
    if n_suppressed:
        logger.warning("%s employees %s: out-commuters suppressed ('*') for %d of %d municipalities (%d employees "
                       "live there); they are left out of the out-commuter sums, not counted as zero", _LOG_TAG,
                       path.name, n_suppressed, len(frame),
                       int(frame.loc[frame["n_out_commuters_municipality"].isna(), "n_employed_residents"].sum()))
    logger.info("%s employees %s: %d municipalities, reference date %s", _LOG_TAG, path.name, len(frame),
                frame.attrs["stichtag"])
    return frame


def employees_by_kreis(employees):
    """Sum the municipalities to Kreise: ``kreis``, ``n_employed_residents``, ``n_out_commuters_municipality``.

    A suppressed out-commuter count (missing) adds nothing to the sum, so the sum is a lower bound; the
    municipalities concerned are counted in ``n_municipalities_out_suppressed`` and their employees in
    ``n_employed_residents_out_suppressed``.
    """
    suppressed = employees["n_out_commuters_municipality"].isna()
    frame = employees.assign(n_municipalities_out_suppressed=suppressed.astype(int),
                             n_employed_residents_out_suppressed=employees["n_employed_residents"].where(suppressed, 0))
    grouped = frame.groupby("kreis", as_index=False).agg(
        n_employed_residents=("n_employed_residents", "sum"),
        n_out_commuters_municipality=("n_out_commuters_municipality", "sum"),
        n_municipalities_out_suppressed=("n_municipalities_out_suppressed", "sum"),
        n_employed_residents_out_suppressed=("n_employed_residents_out_suppressed", "sum"))
    return grouped.astype({"n_out_commuters_municipality": "int64"})


# ------------------------------------------------------------------------------------------------ model
_MODEL_LINE = re.compile(r"^\|\s*(\w+)\s*\|\s*(\w+)\s*\|\s*(\d+)\s*\|")


def model_outbound(summary_text):
    """Persons of the model who work outside the region: scope ``inter`` minus scope ``inter_zgb``, per code.

    ``inter`` are the workers who leave their municipality (at the workplace on the simulated day), ``inter_zgb``
    those of them whose workplace lies in the region, ``all`` every worker. Reads the table lines of the run
    summary as reported. Returns ``code``, ``n_outbound``, ``n_inter``, ``n_all``. Raises on a missing scope, a
    duplicated line, or codes that differ between the scopes.
    """
    found = {}
    for line in summary_text.splitlines():
        match = _MODEL_LINE.match(line)
        if match and match.group(1) in MODEL_SCOPES:
            key = (match.group(1), match.group(2))
            if key in found:
                raise ValueError(f"model summary: duplicated line for scope {key[0]!r}, code {key[1]!r}")
            found[key] = int(match.group(3))
    codes = {}
    for scope in MODEL_SCOPES:
        codes[scope] = [code for s, code in found if s == scope]
        if not codes[scope]:
            raise ValueError(f"model summary: no table line for scope {scope!r}")
    if not (set(codes["all"]) == set(codes["inter"]) == set(codes["inter_zgb"])):
        raise ValueError(f"model summary: the scopes list different codes ({ {s: sorted(c) for s, c in codes.items()} })")
    rows = [{"code": code, "n_outbound": found[("inter", code)] - found[("inter_zgb", code)],
             "n_inter": found[("inter", code)], "n_all": found[("all", code)]} for code in sorted(codes["inter"])]
    result = pd.DataFrame(rows)
    if (result["n_outbound"] < 0).any():
        raise ValueError("model summary: inter_zgb exceeds inter for some code")
    return result


_MODEL_UNIVERSE = re.compile(r"measured over the (\d+) of (\d+) workers with an assigned workplace")


def model_universe_text(summary_text, n_all_reported):
    """The model's denominator in words, read from the run summary: workers at the workplace on the simulated day.

    The summary names the workers of the work comparison ("N of M workers with an assigned workplace" whose drawn
    state on the reporting day is at_workplace). ``N`` must equal the count of scope ``all`` of the region row.
    """
    found = _MODEL_UNIVERSE.search(summary_text)
    if not found:
        raise ValueError("model summary: the sentence naming the worker universe of the work comparison "
                         "('measured over the N of M workers with an assigned workplace') is missing")
    n_at_workplace, n_assigned = int(found.group(1)), int(found.group(2))
    if n_at_workplace != int(n_all_reported):
        raise ValueError(f"model summary: the worker universe ({n_at_workplace}) differs from the count of scope "
                         f"'all' in the region row ({int(n_all_reported)})")
    return (f"workers at their workplace on the simulated day, {n_at_workplace:,} of the {n_assigned:,} workers with "
            "an assigned workplace")


_GENERATED_AT = re.compile(r"^Generated at:(.*)$", re.MULTILINE)


def model_date(summary_text):
    """The day the run summary was written, from its line ``Generated at: <ISO timestamp>`` (as written, UTC)."""
    found = _GENERATED_AT.findall(summary_text)
    if len(found) != 1:
        raise ValueError(f"model summary: expected exactly one line 'Generated at: <ISO timestamp>', found {len(found)}")
    try:
        return datetime.fromisoformat(found[0].strip()).date()
    except ValueError:
        raise ValueError(f"model summary: cannot read the date of the line 'Generated at:{found[0]}' "
                         "(expected an ISO timestamp)") from None


def region_row_note(model):
    """One sentence on the reported region row against the sum of the eight Kreis rows (workers, scope ``all``).

    ``model`` is the frame of :func:`model_outbound`. Raises when the region holds fewer workers than its Kreise."""
    counts = model.set_index("code")["n_all"]
    difference = int(counts[O.REGION_CODE]) - int(counts[list(ZGB_KREISE)].sum())
    if difference < 0:
        raise ValueError(f"model summary: the region row holds {-difference} workers fewer than its eight Kreis rows")
    if difference == 0:
        return "The reported region row (used for all eight Kreise) equals the sum of the eight Kreis rows."
    return (f"The reported region row (used for all eight Kreise) holds {difference:,} more "
            f"worker{'' if difference == 1 else 's'} than the sum of the eight Kreis rows: it also counts persons whose "
            "home Kreis could not be resolved (see the note in the run summary).")


def school_corrected_note(survey):
    """One sentence with the school-corrected region values of the committed survey table (read, not typed)."""
    def share(selection, weighting, denominator):
        row = survey[(survey["selection"] == selection) & (survey["weighting"] == weighting)
                     & (survey["denominator"] == denominator) & (survey["level_geo"] == O.LEVEL_REGION)
                     & (survey["code"] == O.REGION_CODE)]
        if len(row) != 1:
            raise ValueError(f"survey table: expected one region row for {selection}/{weighting}/{denominator}, "
                             f"found {len(row)}")
        return float(row["share_outside"].iloc[0])

    parts = []
    for selection in SURVEY_SELECTIONS:
        values = ", ".join(
            f"{_pct(share(selection, 'school_corrected', d))} ({label}; plain {_pct(share(selection, 'plain', d))})"
            for d, label in (("all_commuters", "all commuters"), ("leaving_municipality", "those who leave their "
                                                                                           "municipality")))
        parts.append(f"`{selection}`: {values}")
    return ("The survey columns of this sheet use the plain weight. The weight of the SrV distance targets since "
            "ADR-0285 is the school-corrected one (the plain weight times the school factor, ADR-0253); the region of "
            "the seven surveyed Kreise reads with it as follows, in percent of the persons with a known destination - " +
            "; ".join(parts) + ".")


# ------------------------------------------------------------------------------------------------ dates
def _month_key(text):
    """(year, month) of "Juni 2025" or "30.06.2025"; raises on anything else."""
    text = str(text).strip().lower()
    match = re.fullmatch(r"(\d{2})\.(\d{2})\.(\d{4})", text)
    if match:
        return int(match.group(3)), int(match.group(2))
    match = re.fullmatch(r"([a-zäöü]+)\s+(\d{4})", text)
    if match and match.group(1) in _MONTHS:
        return int(match.group(2)), _MONTHS[match.group(1)]
    raise ValueError(f"cannot read the reference date {text!r}")


def register_date(stichtag):
    """The reference date of the employees file (``attrs["stichtag"]``, "30.06.2025") as a date; raises if missing."""
    try:
        return datetime.strptime(str(stichtag).strip(), "%d.%m.%Y").date()
    except ValueError:
        raise ValueError(f"employees file: no readable reference date (got {stichtag!r}, expected dd.mm.yyyy)") from None


def _long_date(day):
    return f"{day.day} {_ENGLISH_MONTHS[day.month - 1]} {day.year}"


def _short_date(day):
    return f"{day.day} {_ENGLISH_MONTHS[day.month - 1][:3]} {day.year}"


def dates_statement(dates):
    """One sentence on the reference dates of the BA inputs; names every date if they differ."""
    listing = "; ".join(f"{label}: {value}" for label, value in dates.items())
    if len({_month_key(value) for value in dates.values()}) == 1:
        return f"The three BA inputs describe the same reference month ({listing})."
    return f"WARNING: the BA inputs describe different dates ({listing}); the shares mix reference dates."


# --------------------------------------------------------------------------------------------- the sheet
def _ratio(numerator, denominator):
    return float(numerator) / float(denominator) if denominator and denominator > 0 else float("nan")


def _survey_cells(survey, selection, denominator, level_geo, code):
    row = survey[(survey["selection"] == selection) & (survey["weighting"] == SURVEY_WEIGHTING)
                 & (survey["denominator"] == denominator) & (survey["level_geo"] == level_geo)
                 & (survey["code"] == code)]
    if len(row) != 1:
        raise ValueError(f"survey table: expected one row for {selection}/{denominator}/{level_geo}/{code}, "
                         f"found {len(row)}")
    row = row.iloc[0]
    if row["source"] != O.SOURCE_SURVEYED:                 # Wolfsburg: not surveyed, no value, never a 0 %
        return {f"survey_{selection}_{col}": (0 if col == "n_persons" else np.nan)
                for col in ("n_persons", "n_destination_unknown", "share", "ci95_low", "ci95_high")}
    return {f"survey_{selection}_n_persons": int(row["n_persons"]),
            f"survey_{selection}_n_destination_unknown": int(row["n_destination_unknown"]),
            f"survey_{selection}_share": float(row["share_outside"]),
            f"survey_{selection}_ci95_low": float(row["ci95_low"]),
            f"survey_{selection}_ci95_high": float(row["ci95_high"])}


def build_sheet(survey, register, model, gemeinde_shares, names, model_region_reported):
    """The comparison table: per denominator one row per Kreis, Wolfsburg, and the two regions.

    ``model_region_reported`` is the model row of the whole region as the summary reports it (eight Kreise);
    the region without Wolfsburg is the sum of the seven surveyed Kreise.
    """
    register = register.set_index("kreis")
    model = model.set_index("code")
    surveyed = [k for k in ZGB_KREISE if k != WOLFSBURG_KREIS]
    rows = []
    for denominator in DENOMINATORS:
        leaving = denominator == "leaving_municipality"
        reg_den_col = "n_leaving_municipality" if leaving else "n_employed_residents"
        mod_den_col = "n_inter" if leaving else "n_all"

        def cells(level_geo, code, name, areas, survey_level, survey_code, model_values):
            reg = register.loc[areas]
            row = {"denominator": denominator, "level_geo": level_geo, "code": code, "name": name}
            for selection in SURVEY_SELECTIONS:
                row.update(_survey_cells(survey, selection, denominator, survey_level, survey_code))
            den, named, pooled = (int(reg[reg_den_col].sum()), int(reg["n_outside_named"].sum()),
                                  int(reg["n_outside_with_pooled"].sum()))
            row.update({"register_n_denominator": den, "register_n_outside_named": named,
                        "register_share_named": _ratio(named, den), "register_n_outside_with_pooled": pooled,
                        "register_share_with_pooled": _ratio(pooled, den),
                        "model_n_denominator": int(model_values[mod_den_col]),
                        "model_n_outside": int(model_values["n_outbound"]),
                        "model_share": _ratio(model_values["n_outbound"], model_values[mod_den_col])})
            return row

        for kreis in ZGB_KREISE:
            rows.append(cells(LEVEL_KREIS, kreis, names.get(kreis, kreis), [kreis], O.LEVEL_KREIS, kreis,
                              model.loc[kreis]))
        seven = model.loc[surveyed, ["n_outbound", "n_inter", "n_all"]].sum()
        rows.append(cells(LEVEL_REGION, REGION_WITHOUT_WOLFSBURG, "Region, seven surveyed Kreise", surveyed,
                          O.LEVEL_REGION, O.REGION_CODE, seven))
        rows.append(cells(LEVEL_REGION, REGION_WITH_WOLFSBURG, "Region, all eight Kreise", list(ZGB_KREISE),
                          O.LEVEL_REGION, O.REGION_CODE, model_region_reported))
        # The survey has no value for the eight-Kreise region (Wolfsburg is not surveyed).
        for selection in SURVEY_SELECTIONS:
            for col in ("n_persons", "n_destination_unknown", "share", "ci95_low", "ci95_high"):
                rows[-1][f"survey_{selection}_{col}"] = 0 if col == "n_persons" else np.nan
    sheet = pd.DataFrame(rows).reindex(columns=SHEET_COLUMNS)
    target = (sheet["denominator"] == "leaving_municipality") & (sheet["code"] == REGION_WITHOUT_WOLFSBURG)
    for label, short in (("all", "all"), ("surveyed_municipalities", "surveyed")):
        counts = gemeinde_shares[label]
        sheet.loc[target, f"gemeinde_table_{short}_n_outside"] = counts["n_outside"]
        sheet.loc[target, f"gemeinde_table_{short}_n_known_destination"] = counts["n_known_destination"]
        sheet.loc[target, f"gemeinde_table_{short}_share"] = _ratio(counts["n_outside"],
                                                                    counts["n_known_destination"])
        sheet.loc[target, f"gemeinde_table_{short}_n_without_destination"] = counts["n_without_destination"]
        sheet.loc[target, f"gemeinde_table_{short}_share_without_destination"] = _ratio(
            counts["n_without_destination"], counts["n_known_destination"] + counts["n_without_destination"])
    return sheet


# ------------------------------------------------------------------------------------------ the output
def _sha256(path, text):
    """SHA256 of the file; text files are hashed with LF line endings (as the other records of this branch)."""
    data = Path(path).read_bytes()
    if text:
        data = data.replace(b"\r\n", b"\n")
    return hashlib.sha256(data).hexdigest()


def _pct(value):
    return "-" if value is None or pd.isna(value) else f"{100.0 * value:.1f}"


def _cell(share, n_out=None, n_den=None):
    if share is None or pd.isna(share):
        return "not surveyed" if n_out is None and n_den is None else "-"
    text = _pct(share)
    return f"{text} ({int(n_out):,} of {int(n_den):,})" if n_out is not None else text


def _markdown_tables(sheet, model_universe, model_day):
    """``model_universe`` is the sentence part that names the model's workers (see :func:`model_universe_text`);
    ``model_day`` is the date of the run summary (see :func:`model_date`)."""
    parts = []
    titles = {"all_commuters": "Denominator: every commuter (survey: persons with a known destination; register: "
                               f"employees living in the area; model: {model_universe})",
              "leaving_municipality": "Denominator: those who leave their municipality (survey: persons whose "
                                      "workplace is in another municipality; register: out-commuters across the "
                                      "municipality boundary; model: scope inter, the workers of that day whose "
                                      "workplace is in another municipality)"}
    for denominator in DENOMINATORS:
        part = sheet[sheet["denominator"] == denominator]
        lines = [f"### {titles[denominator]}", "",
                 "Share working outside the region, in percent (numerator and denominator in persons).", "",
                 "| area | survey, any length (persons) | survey, gis_valid (persons) | register, named "
                 f"destinations | register, incl. pooled flows | model of {_short_date(model_day)} |",
                 "|---|---|---|---|---|---|"]
        for r in part.itertuples(index=False):
            survey = []
            for selection in SURVEY_SELECTIONS:
                n = getattr(r, f"survey_{selection}_n_persons")
                share = getattr(r, f"survey_{selection}_share")
                if r.code in (WOLFSBURG_KREIS, REGION_WITH_WOLFSBURG):
                    survey.append("not surveyed")
                else:
                    lo, hi = getattr(r, f"survey_{selection}_ci95_low"), getattr(r, f"survey_{selection}_ci95_high")
                    survey.append(f"{_pct(share)} [{_pct(lo)}-{_pct(hi)}] ({int(n):,})")
            lines.append("| {} | {} | {} | {} | {} | {} |".format(
                r.name, survey[0], survey[1],
                _cell(r.register_share_named, r.register_n_outside_named, r.register_n_denominator),
                _cell(r.register_share_with_pooled, r.register_n_outside_with_pooled, r.register_n_denominator),
                _cell(r.model_share, r.model_n_outside, r.model_n_denominator)))
        parts.append("\n".join(lines))
    gem = sheet[(sheet["denominator"] == "leaving_municipality") & (sheet["code"] == REGION_WITHOUT_WOLFSBURG)].iloc[0]
    gem_lines = ["### Committed Gemeinde table (denominator: out-commuters with a known destination)", "",
                 "Known destination: a municipality or the pool of small flows within a known Kreis. Out-commuters "
                 "of the total row that appear in no destination row are left out of numerator and denominator.", "",
                 "| origins | share outside the region, percent (persons) | without destination, percent (persons) |",
                 "|---|---|---|"]
    for label, short in (("all municipalities of the seven surveyed Kreise", "all"),
                         ("the municipalities sampled by the survey", "surveyed")):
        gem_lines.append("| {} | {} | {} |".format(
            label,
            _cell(gem[f"gemeinde_table_{short}_share"], gem[f"gemeinde_table_{short}_n_outside"],
                  gem[f"gemeinde_table_{short}_n_known_destination"]),
            _cell(gem[f"gemeinde_table_{short}_share_without_destination"],
                  gem[f"gemeinde_table_{short}_n_without_destination"],
                  gem[f"gemeinde_table_{short}_n_known_destination"] + gem[f"gemeinde_table_{short}_n_without_destination"])))
    parts.append("\n".join(gem_lines))
    return "\n\n".join(parts)


def _provenance(inputs, run_date, stats, dates_text, model_day):
    lines = [f"Script: {SCRIPT_NAME}", f"Date: {run_date}",
             "Purpose: shares of commuters who leave the study region from survey, register and model side by "
             "side; a comparison of definitions and sources, not a validation and no recommendation of a source.",
             "Own calculations from data of the Statistik der Bundesagentur fuer Arbeit (https://statistik.arbeitsagentur.de; "
             "register columns) and from SrV 2023 (survey columns); the model column is read as reported in the run "
             f"summary of {_short_date(model_day)}.",
             f"Selection: survey {', '.join(SURVEY_SELECTIONS)}; register named destinations and incl. pooled "
             "flows; model scope inter minus inter_zgb.",
             f"Weight: survey {SURVEY_WEIGHTING} (GEWICHT_W_ZENSUS); register and model are counts of persons.",
             "Seed: none (no random draw in this script); the survey intervals are those of the committed survey "
             "table (household bootstrap).",
             f"Exclusion counts: {stats}", f"Dates: {dates_text}", "Inputs (file name, SHA256; local-only files "
             "are not committed):"]
    for label, name, digest in inputs:
        lines.append(f"  - {label}: {name}, {digest}")
    return lines


def _who_is_counted(register_day, model_day):
    return f"""\
- **Survey (SrV 2023):** persons who travel to their workplace on a reporting day (Tuesday to Thursday), all kinds \
of employment. Weekly commuters who are away from home on those days can be missing; this is an assumption, not \
measured. Persons without a destination municipality are left out of both sides of the share and counted in the CSV.
- **Register (BA):** employees subject to social insurance on {_long_date(register_day)}, by their registered workplace, whether \
or not they travel to work on a given day.
- **Model:** workers at their workplace on the simulated day, from the run summary of {_long_date(model_day)}."""


def _markdown(sheet, header_lines, dates_text, model_reported_note, model_universe, weight_note, register_day, model_day):
    survey_note = ("The main survey figure is `any_length`. `gis_valid` stands beside it for this reason: the "
                   "survey marks every trip above 100 km as invalid, so `gis_valid` drops commuters who travel "
                   "far, many of whom work outside the region; the counts are in the header of the survey table. "
                   + weight_note)
    return "\n".join([
        "# Share of commuters who leave the study region: survey, register and model", "",
        *[f"- {line}" for line in header_lines], "",
        "## Who is counted", "", _who_is_counted(register_day, model_day), "",
        "## How the register figures are built", "",
        "The register's \"leaving the municipality\" for a Kreis is the sum, over its municipalities, of all "
        "out-commuters across the municipality boundary (employees file). The flows that leave the region come "
        "from the Kreis export: *named destinations* sum the flows to Kreise outside the region; *incl. pooled "
        "flows* is the Kreis total of out-commuters minus the flows to the other Kreise of the region (total minus "
        "flows within the region), so it also holds the small flows the BA pools, differences from the rounding of "
        "the BA counts to tens and anything the export does not list. " + dates_text, "",
        "## Survey, model and the register", "", survey_note, "",
        "The model reads its commuting flows from the same BA source, so its closeness to the register follows from "
        "that construction and is no evidence for or against the register. " + model_reported_note, "",
        "## Shares", "", _markdown_tables(sheet, model_universe, model_day), "",
        "The sources answer different questions (see \"Who is counted\"). This sheet places the figures side by "
        "side and states no preference between them.", ""])


def run(ba_kreis_path, employees_path, ba_gemeinde_path, srv_dir, model_summary_path, out_dir, run_date):
    """Build the sheet, write ``outbound_commute_sources.csv`` and ``.md`` into ``out_dir``; return the sheet."""
    srv_dir, out_dir = Path(srv_dir), Path(out_dir)
    ba_kreis = read_ba_export(ba_kreis_path)
    employees = read_employees(employees_path, kreise=ZGB_KREISE)
    ba_gemeinde = read_ba_export(ba_gemeinde_path)
    covered = pd.read_csv(srv_dir / COVERED_FILE, comment="#", dtype=str)
    survey = O.load_outbound_shares(srv_dir)
    summary_text = Path(model_summary_path).read_text(encoding="utf-8")

    model_day, register_day = model_date(summary_text), register_date(employees.attrs.get("stichtag"))
    logger.info("%s model column: run summary of %s; register: reference date %s", _LOG_TAG, _short_date(model_day),
                _short_date(register_day))

    register = register_outbound(ba_kreis, employees_by_kreis(employees))
    model = model_outbound(summary_text)
    region = model[model["code"] == O.REGION_CODE]
    if len(region) != 1:
        raise ValueError("model summary: no single region (zgb) row")
    model_universe = model_universe_text(summary_text, region.iloc[0]["n_all"])
    weight_note = school_corrected_note(survey)
    shares = gemeinde_table_shares(ba_gemeinde, set(covered["ags"]))
    names = dict(zip(ba_kreis["origin_code"], ba_kreis["origin_name"]))
    sheet = build_sheet(survey, register, model.set_index("code").drop(index=O.REGION_CODE).reset_index(), shares,
                        names, region.iloc[0])

    dates = {"Kreis export (Berichtsmonat)": ba_kreis.attrs["berichtsmonat"],
             "Gemeinde table (Berichtsmonat)": ba_gemeinde.attrs["berichtsmonat"],
             "employees file (reference date)": employees.attrs["stichtag"]}
    dates_text = dates_statement(dates)
    pooled_in_state = int(ba_kreis[ba_kreis["origin_code"].isin(ZGB_KREISE)
                                   & ba_kreis["dest_code"].str.fullmatch(r"031x+")]["total"].sum())
    stats = (f"register rows read for the eight Kreise {int(ba_kreis['origin_code'].isin(ZGB_KREISE).sum())}, "
             f"state or district aggregate rows ignored {int(register['n_aggregate_rows_ignored'].sum())}, pooled "
             f"rows (destination codes with x) {int(register['n_pooled_rows'].sum())} persons (of which pooled rows "
             f"within the statistical region Braunschweig, which may partly be inside the region: {pooled_in_state}), "
             f"remainder of the Kreis totals after the named destinations {int(register['n_pooled_flows'].sum())} "
             "persons (the pooled rows, differences from the rounding of the BA counts to tens and anything the "
             "export does not list; the column incl. pooled flows exceeds the column named destinations by this "
             "remainder); survey persons with "
             "an unknown destination: see the survey_*_n_destination_unknown columns; Gemeinde table out-commuters "
             f"without a destination row (left out of both sides): {shares['all']['n_without_destination']:,} of "
             f"{shares['all']['n_known_destination'] + shares['all']['n_without_destination']:,} "
             f"({100.0 * shares['all']['n_without_destination'] / (shares['all']['n_known_destination'] + shares['all']['n_without_destination']):.1f}%), "
             f"surveyed municipalities {shares['surveyed_municipalities']['n_without_destination']:,}; employees "
             f"file: out-commuters suppressed ('*') in {int(employees['n_out_commuters_municipality'].isna().sum())} "
             "municipalities, left out of the sums, not counted as zero")
    inputs = []
    for label, path, local_only, text in (
            ("BA Kreis export (local-only)", ba_kreis_path, True, True),
            ("BA Gemeinde employees (local-only)", employees_path, True, False),
            ("BA Gemeinde commuter table", ba_gemeinde_path, False, True),
            ("covered municipalities", srv_dir / COVERED_FILE, False, True),
            ("survey table", srv_dir / O.OUTBOUND_TABLE, False, True),
            (f"model summary of {_short_date(model_day)}", model_summary_path, False, True)):
        inputs.append((label, Path(path).name, _sha256(path, text)))
    provenance = _provenance(inputs, run_date, stats, dates_text, model_day)
    note = (f"The model column is dated {_long_date(model_day)} (the run summary) and is compared as it was reported, "
            "not re-run. The region of the seven surveyed Kreise is the sum of their seven rows. " + region_row_note(model))

    out_dir.mkdir(parents=True, exist_ok=True)
    csv_path, md_path = out_dir / f"{OUT_STEM}.csv", out_dir / f"{OUT_STEM}.md"
    with open(csv_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("".join(f"# {line}\n" for line in provenance))
        sheet.to_csv(handle, index=False, lineterminator="\n", float_format="%.10g")
    md_path.write_text(_markdown(sheet, provenance, dates_text, note, model_universe, weight_note, register_day,
                                 model_day),
                       encoding="utf-8", newline="\n")
    logger.info("%s wrote %s and %s (%d rows)", _LOG_TAG, csv_path.name, md_path.name, len(sheet))
    return sheet


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--ba-kreis", required=True, help="BA Kreis export of the out-commuters (local-only)")
    parser.add_argument("--ba-gemeinde-employees", required=True,
                        help="BA Gemeinde file with employees at the place of residence and out-commuters (xlsx)")
    parser.add_argument("--ba-gemeinde", default=str(DEFAULT_BA_GEMEINDE), help="committed BA Gemeinde table")
    parser.add_argument("--srv-dir", default=str(DEFAULT_SRV_DIR), help="folder of the committed SrV tables")
    parser.add_argument("--model-summary", default=str(DEFAULT_MODEL_SUMMARY))
    parser.add_argument("--out-dir", default=str(DEFAULT_ARTIFACT_DIR))
    parser.add_argument("--generated-on", default=date.today().isoformat())
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    run(args.ba_kreis, args.ba_gemeinde_employees, args.ba_gemeinde, args.srv_dir, args.model_summary,
        args.out_dir, args.generated_on)


if __name__ == "__main__":
    main()
