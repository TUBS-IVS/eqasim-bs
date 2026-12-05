"""Pilot fit of the shift-place weights on the SrV destination shares (issue #709, shift days, ADR-0219).

Writes three tables into ``--out-dir``:

    shift_place_weights.csv                                early, late and evening: status, weight and
                                                           source, with the raw fit (slope, rate at
                                                           ordinary places, ...) beside them
    shift_place_weights_without_wolfsburg_salzgitter.csv   the same fit without the municipalities of
                                                           Wolfsburg and Salzgitter, which carry most
                                                           of the fit
    shift_place_weights_leave_one_out.csv                  each fitted class refitted once without each of
                                                           its units: which units carry the fit

The committed copies live in ``eqasim-data/data/braunschweig/svb/``. Every weight is an ASSUMPTION
informed by SrV, never an SrV estimate; all definitions and the rule are in
``braunschweig.synthesis.shift_days.place_fit``. Fitting by itself changes nothing in the model: the
workplace exchange reads the committed full table (``braunschweig.shift_days.place_weights_path``), and
the data record ``docs/registry/data/shift_place_weights.yml`` holds the owner's confirmation of the
weights (an owner's value would read ``owner, <date>`` in the source column).

The candidate building file is NAMED explicitly (the release the exchange will run on); the config's
building file is no default, because a fit on one building file must not steer an exchange on another.

Usage (eqasim env):
    python scripts/estimate_shift_place_weight.py --buildings <workplace_potentials.gpkg> \
        --building-municipalities <building_changes.csv of the same release> \
        --building-release-label "buildings release 2025b" --out-dir <dir>

Provenance: each header names the sha256 of the destination table, the building file, the
building-to-municipality table, this script and the module (raw bytes for the GeoPackage, text digest
with LF line endings for the building-to-municipality table, which the release script writes with the
platform's line ending and the exchange stage compares, and for committed text), not a commit.
"""
from __future__ import annotations

import argparse
import datetime as dt
import logging
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.generated_table_digest import generated_table_sha256  # noqa: E402
from braunschweig.synpp_tokens import file_sha256, text_file_sha256  # noqa: E402
from braunschweig.synthesis.shift_days import place_fit as F  # noqa: E402

logger = logging.getLogger(__name__)
SCRIPT_PATH = Path(__file__).resolve()
MODULE_PATH = Path(F.__file__).resolve()
SVB_DIR = REPO / "eqasim-data" / "data" / "braunschweig" / "svb"
DESTINATION_TABLE = REPO / "eqasim-data" / "data" / "braunschweig" / "srv" / "srv2023_work_time_class_by_destination.csv"
PLACE_TYPES = SVB_DIR / "shift_place_types.csv"
FULL_TABLE = "shift_place_weights.csv"
WITHOUT_TABLE = "shift_place_weights_without_wolfsburg_salzgitter.csv"
LEAVE_ONE_OUT_TABLE = "shift_place_weights_leave_one_out.csv"
#: municipalities of the two plant cities (Salzgitter, Wolfsburg)
PLANT_CITY_UNITS = ("03102000", "03103000")


def plant_city_exclusions(destination: pd.DataFrame, building_municipalities) -> tuple:
    """The unit ids to leave out of the sensitivity fit so that the plant cities are out wherever they sit.

    A city with a municipality row of the destination table is excluded by that row. With a high
    ``--min-municipality-workers`` the extractor folds a small municipality into its ``<district>_rest``
    row. Salzgitter (03102) and Wolfsburg (03103) are districts of ONE municipality each, so when the
    municipality table of the candidate building file (``building_municipalities``, 8-digit codes) names
    no other municipality of the district, the rest row is exactly the city and is excluded instead. The
    function raises, naming the case, when the rest row also holds another municipality (it cannot be
    split) or the city is missing from the destination table or from the building file, instead of
    reporting a fit "without" a city that is still in it. It runs before anything is written.
    """
    municipal = set(destination.loc[destination["unit_kind"] == "municipality", "unit_id"])
    rest = destination[destination["unit_kind"] == "district_rest"].set_index("unit_id")["n_effective"]
    known = {str(code) for code in building_municipalities if isinstance(code, str)}
    excluded, problems = [], []
    for city in PLANT_CITY_UNITS:
        if city in municipal:
            excluded.append(city)
            continue
        rest_id = "%s_rest" % city[:5]
        if not (rest_id in rest.index and rest[rest_id] > 0):
            problems.append("the city %s is missing from the destination table (no municipality row and no "
                            "respondents in district rest row %s); check the extraction" % (city, rest_id))
            continue
        others = sorted(code for code in known if code[:5] == city[:5] and code != city)
        if city not in known:
            problems.append("the city %s sits in district rest row %s but is not in the municipality table of the "
                            "building file, so the rest row cannot be shown to be the city alone" % (city, rest_id))
        elif others:
            problems.append("the city %s sits in district rest row %s, which also holds the municipalities %s and "
                            "cannot be split; extract the table with a lower --min-municipality-workers"
                            % (city, rest_id, others))
        else:
            logger.warning("[shift place fit] the city %s sits in district rest row %s, which holds no other "
                           "municipality of the building file: the rest row is excluded instead", city, rest_id)
            excluded.append(rest_id)
    if problems:
        raise ValueError("the sensitivity fit without Wolfsburg and Salzgitter is not possible, and no table was "
                         "written: " + "; ".join(problems))
    return tuple(excluded)


ASSUMPTIONS = (
    "ASSUMPTION 1: every value is an assumption informed by SrV, never an SrV estimate; SrV cannot observe the kind "
    "of workplace. ASSUMPTION 2: one weight per class for all three shift place types. ASSUMPTION 3: a unit's "
    "share of a class depends on its share of work weight at shift places as a straight line, rate at ordinary "
    "places = value at 0, rate at shift places = value at 1. ASSUMPTION 4 (status ordinary_rate_not_positive): "
    "practically no such days at ordinary places, weight = bound (fixed before these data were read). ASSUMPTION 5: evening takes the late weight.")
RULE = ("Rule in this order: fewer than three units or no variation: not_identified; slope - 1.96 se <= 0: "
        "no_evidence (no weight); rate at shift places outside 0..1: not_identified; rate at ordinary places > 0: "
        "ok, weight = ratio of the point values bounded to [1, %g]; otherwise ordinary_rate_not_positive, weight = "
        "bound. Units of municipality and district_rest rows only (no overlap), weighted with the Kish effective "
        "sample size n_effective, classical standard errors")
CROSS_CHECK = ("These destination shares are the ones the later cross-check of the modelled shift days against SrV "
               "(issue TUBS-IVS/eqasim-bs#709) looks at again, so that check is not independent of the weights")
HEADER_SAMPLE_LIMITS = F.SAMPLE_LIMITS + "; the leave-one-out table shows which units carry the fit"


def _write(path: Path, header: list, table: pd.DataFrame) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for line in header:
            handle.write("# %s\n" % line)
        table.to_csv(handle, index=False, lineterminator="\n")


def _units_line(frame: pd.DataFrame) -> str:
    """Header line: the units in the fit, the units left out with the reason, the units excluded on purpose."""
    return ("Units in the fit: %d (%s); left out, with the reason (and the classes when not all): %s; excluded on "
            "purpose: %s" % (frame["unit"].nunique(), ", ".join(sorted(frame["unit"].unique())),
                             F.describe_left_out(frame.attrs["left_out"]), ", ".join(frame.attrs["excluded"]) or "none"))


def _fit_table(destination, shares, *, exclude_units, max_weight):
    frame = F.fit_frame(destination, shares, exclude_units=exclude_units)
    weights = F.weights_table(F.fit_place_rates(frame, max_weight=max_weight))
    n_units = frame.groupby("shift_class")["unit"].nunique().to_dict()
    n_units["evening"] = n_units.get("late", 0)  # evening takes the late fit
    weights.insert(1, "n_units", weights["shift_class"].map(lambda c: n_units.get(c, 0)).astype(int))
    return weights, frame


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--buildings", type=Path, required=True,
                        help="candidate building file (workplace potentials gpkg), the release the exchange runs on")
    parser.add_argument("--building-municipalities", type=Path, required=True,
                        help="building-to-municipality table of the same release (columns building_id, ags)")
    parser.add_argument("--building-release-label", required=True,
                        help="how the header names the release, e.g. 'buildings release 2025b' (no local path)")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--destination-table", type=Path, default=DESTINATION_TABLE)
    parser.add_argument("--place-types", type=Path, default=PLACE_TYPES)
    parser.add_argument("--max-weight", type=float, default=F.DEFAULT_MAX_WEIGHT)
    parser.add_argument("--max-unmapped-rate", type=float, default=F.DEFAULT_MAX_UNMAPPED_RATE)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    for path in (args.buildings, args.building_municipalities, args.destination_table, args.place_types):
        if not path.is_file():
            raise FileNotFoundError("input file %s is missing" % path)

    destination = F.read_destination_table(args.destination_table)
    place_types = F.read_place_types(args.place_types)
    buildings = F.read_candidate_buildings(args.buildings, args.building_municipalities)
    plant_cities = plant_city_exclusions(destination, buildings["municipality"].dropna().unique())  # before any write
    shares = F.shift_weight_share_by_unit(buildings, place_types, destination, max_unmapped_rate=args.max_unmapped_rate)

    full, frame_full = _fit_table(destination, shares, exclude_units=(), max_weight=args.max_weight)
    without, frame_without = _fit_table(destination, shares, exclude_units=plant_cities,
                                        max_weight=args.max_weight)

    # The destination table is generated (dated header): its digest blanks only the build date
    # (braunschweig.generated_table_digest), so a rebuild on another day names the same digest.
    digests = ("destination table %s (sha256 with its build date blanked %s); %s, building file %s (sha256 %s); "
               "building-to-municipality table %s (text sha256 %s); place types %s (text sha256 %s)"
               % (args.destination_table.name, generated_table_sha256(args.destination_table),
                  args.building_release_label,
                  args.buildings.name, file_sha256(args.buildings), args.building_municipalities.name,
                  text_file_sha256(args.building_municipalities), args.place_types.name,
                  text_file_sha256(args.place_types)))
    built = ("Built %s by scripts/estimate_shift_place_weight.py (text sha256 %s) with "
             "braunschweig/synthesis/shift_days/place_fit.py (text sha256 %s)"
             % (dt.date.today().isoformat(), text_file_sha256(SCRIPT_PATH), text_file_sha256(MODULE_PATH)))
    counts = shares.attrs
    buildings_line = ("Buildings: %d read, %d without positive work weight (left out), %d with positive weight of which "
                      "%d without a municipality or district unit; weight share = positive work weight in shift place "
                      "types / positive work weight of the unit, from the work weight column of the stage reader"
                      % (counts["n_buildings"], counts["n_nonpositive"], counts["n_positive"], counts["n_unmapped"]))
    args.out_dir.mkdir(parents=True, exist_ok=True)

    for name, table, frame, title in ((FULL_TABLE, full, frame_full, "all units"),
                                      (WITHOUT_TABLE, without, frame_without,
                                       "without the municipalities of Wolfsburg and Salzgitter")):
        header = [
            "Pilot fit of the weight of shift places per work-time class (shift days, issue TUBS-IVS/eqasim-bs#709), %s; "
            "the owner's confirmation of the weights and their use in the model: data record "
            "docs/registry/data/shift_place_weights.yml" % title,
            "Inputs: " + digests,
            RULE % args.max_weight,
            ASSUMPTIONS,
            CROSS_CHECK,
            HEADER_SAMPLE_LIMITS,
            buildings_line,
            _units_line(frame),
            "The weights belong to the building file they were fitted on; the exchange refuses them for another",
            built,
        ]
        _write(args.out_dir / name, header, table)

    leave_one_out = F.leave_one_out(frame_full, max_weight=args.max_weight)
    _write(args.out_dir / LEAVE_ONE_OUT_TABLE, [
        "Leave-one-out check of the pilot fit of the weight of shift places (shift days, issue TUBS-IVS/eqasim-bs#709): "
        "each fitted class (early, late; evening copies late) refitted once without each of its units; one row per "
        "left-out unit and class, columns as in %s; a weight that moves far or a status that changes when one unit "
        "is out means that unit carries the fit" % FULL_TABLE,
        "Inputs: " + digests,
        RULE % args.max_weight,
        HEADER_SAMPLE_LIMITS,
        buildings_line,
        _units_line(frame_full),
        built,
    ], leave_one_out)

    pd.set_option("display.width", 250)
    print("Share of positive work weight in shift places per unit (units of the fit):")
    print(frame_full.pivot(index="unit", columns="shift_class", values="share")
          .join(frame_full.drop_duplicates("unit").set_index("unit")[["n_effective", "shift_weight_share"]])
          .to_string(float_format=lambda v: "%.4f" % v))
    for title, table in (("All units", full), ("Without Wolfsburg and Salzgitter", without),
                         ("Leave one out", leave_one_out)):
        print("\n%s:" % title)
        print(table.to_string(float_format=lambda v: "%.6g" % v))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
