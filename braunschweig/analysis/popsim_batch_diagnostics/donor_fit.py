"""How well the donor households of a finished PopulationSim run fit their cells (issue #927).

Every synthetic household is a copy of one seed (donor) household. Per scope (``region`` and each
Kreis) the table of :func:`donor_fit` holds: ``households`` (synthetic households),
``distinct_donors`` and ``effective_donors`` (Kish, ``reuse.reuse_summary``), and the shares (0..1)
of synthetic households

* ``share_from_donors_above_20_copies``: whose donor is copied more than
  :data:`MANY_COPIES_THRESHOLD` times within the scope;
* ``share_other_surroundings``: whose donor lives in other surroundings (MiD ``haustyp`` 1 = one/
  two-family houses, 2 to 4 = other) than the cell of the household
  (``building_type_targets.one_two_family_surroundings``);
* ``share_with_proxy_member``: whose donor has a member of at least :data:`PROXY_MIN_AGE` years
  with the reported ``bildung2`` code 206 (``bildung2_raw`` when the seed carries the vocational
  degree resolution, else ``bildung2``).

The donors are those of the stage output, not of the batch output: the stage may move donors
between slots after PopulationSim. All numbers are measured from the run; nothing is assumed
about a reference population.

Command line::

    python -m braunschweig.analysis.popsim_batch_diagnostics.donor_fit --stage-output <pickle> \\
        --batches <work dir> --cells-100m <parquet> --out <csv>
"""
from __future__ import annotations

import argparse
import hashlib
import logging
from pathlib import Path

import pandas as pd

from braunschweig.analysis.popsim_batch_diagnostics.batch_folder import list_batch_folders
from braunschweig.analysis.popsim_batch_diagnostics.reuse import reuse_summary, usage_counts

logger = logging.getLogger(__name__)
_TAG = "[popsim_donor_fit]"

#: A donor copied more often than this counts in ``share_from_donors_above_20_copies``.
MANY_COPIES_THRESHOLD = 20
#: MiD ``bildung2`` code of a person the degree question was not asked because of a proxy interview.
PROXY_VOCATIONAL_CODE = 206
PROXY_MIN_AGE = 15  # years
_ONE_TWO_FAMILY_HAUSTYP = 1
_HAUSTYP_CODES = (1, 2, 3, 4)
COLUMNS = ("scope", "households", "distinct_donors", "effective_donors", "share_from_donors_above_20_copies",
           "share_other_surroundings", "share_with_proxy_member")


def _ids(values: pd.Series, what: str) -> pd.Series:
    """Household ids as integers (the batch files carry the person's id as float text)."""
    numeric = pd.to_numeric(values, errors="coerce")
    if numeric.isna().any():
        raise ValueError(f"{_TAG} {int(numeric.isna().sum())} missing or non-numeric H_ID value(s) in {what}")
    return numeric.astype("int64")


def _proxy_donors(seed_persons: pd.DataFrame) -> pd.Index:
    """Ids of the seed households with a proxy member; raises when the seed holds no code 206 at all."""
    column = "bildung2_raw" if "bildung2_raw" in seed_persons.columns else "bildung2"
    missing = [c for c in ("H_ID", "HP_ALTER", column) if c not in seed_persons.columns]
    if missing:
        raise ValueError(f"{_TAG} seed persons lack column(s) {missing}")
    proxy = seed_persons[column] == PROXY_VOCATIONAL_CODE
    if not proxy.any():
        raise ValueError(f"{_TAG} no seed person carries {column} {PROXY_VOCATIONAL_CODE} (proxy interview); the "
                         "seed does not hold the reported codes, so the proxy share cannot be measured")
    logger.info("%s proxy members read from %s: %d of %d seed persons carry code %d", _TAG, column,
                int(proxy.sum()), len(seed_persons), PROXY_VOCATIONAL_CODE)
    member = proxy & (seed_persons["HP_ALTER"] >= PROXY_MIN_AGE)
    return pd.Index(_ids(seed_persons.loc[member, "H_ID"], "the seed persons").unique())


def donor_fit(households: pd.DataFrame, seed_households: pd.DataFrame, seed_persons: pd.DataFrame,
              one_two_family: pd.Series) -> pd.DataFrame:
    """Reuse and fit measures of the donors, one row for the region and one per Kreis.

    Args:
        households: one row per synthetic household with ``H_ID`` (donor) and ``KREIS``.
        seed_households: one row per seed household with ``H_ID`` and ``haustyp`` (codes 1 to 4).
        seed_persons: seed persons with ``H_ID``, ``HP_ALTER`` (years) and ``bildung2`` (and
            ``bildung2_raw`` with the vocational degree resolution).
        one_two_family: bool on the index of ``households``: the surroundings of the household's
            cell are one/two-family houses.

    Returns:
        Columns :data:`COLUMNS`; ``scope`` is ``region`` or the 5-digit Kreis code.

    Raises:
        ValueError: a column is absent, a donor id is missing in the seed households, a seed
            household id is duplicated, a used donor has a ``haustyp`` outside 1 to 4, a household
            has no surroundings, or the seed persons hold no code 206.
    """
    for name, frame, required in (("households", households, ("H_ID", "KREIS")),
                                  ("seed households", seed_households, ("H_ID", "haustyp"))):
        missing = [c for c in required if c not in frame.columns]
        if missing:
            raise ValueError(f"{_TAG} {name} lack column(s) {missing}")
    if households.empty:
        raise ValueError(f"{_TAG} no synthetic households")
    seed_ids = _ids(seed_households["H_ID"], "the seed households")
    if seed_ids.duplicated().any():
        raise ValueError(f"{_TAG} duplicated H_ID in the seed households: "
                         f"{seed_ids[seed_ids.duplicated()].unique()[:10].tolist()}")
    donors = _ids(households["H_ID"], "the synthetic households")
    unknown = donors[~donors.isin(seed_ids)].unique()
    if len(unknown):
        raise ValueError(f"{_TAG} {len(unknown)} donor id(s) are not in the seed households, e.g. "
                         f"{unknown[:10].tolist()}; pass the batches of the run that wrote the stage output")
    haustyp = donors.map(pd.Series(seed_households["haustyp"].to_numpy(), index=seed_ids.to_numpy()))
    if not haustyp.isin(_HAUSTYP_CODES).all():
        raise ValueError(f"{_TAG} donor haustyp outside {list(_HAUSTYP_CODES)}: "
                         f"{haustyp[~haustyp.isin(_HAUSTYP_CODES)].value_counts(dropna=False).to_dict()}")
    cell_side = one_two_family.reindex(households.index)
    if cell_side.isna().any():
        raise ValueError(f"{_TAG} {int(cell_side.isna().sum())} household(s) have no surroundings of their cell")
    other = (haustyp == _ONE_TWO_FAMILY_HAUSTYP) != cell_side.astype(bool)
    proxy = donors.isin(_proxy_donors(seed_persons))
    kreis = households["KREIS"].map(lambda code: str(code).zfill(5))

    scopes = [("region", pd.Series(True, index=households.index))]
    scopes += [(code, kreis == code) for code in sorted(kreis.unique())]
    rows = []
    for scope, member in scopes:
        usage = usage_counts(pd.DataFrame({"H_ID": donors[member]}))
        summary = reuse_summary(usage, len(seed_households))
        number = summary["n_synthetic_households"]
        rows.append({
            "scope": scope,
            "households": number,
            "distinct_donors": summary["n_distinct_used"],
            "effective_donors": summary["kish_n_eff"],
            "share_from_donors_above_20_copies": float(usage[usage > MANY_COPIES_THRESHOLD].sum()) / number,
            "share_other_surroundings": float(other[member].mean()),
            "share_with_proxy_member": float(proxy[member].mean()),
        })
    return pd.DataFrame(rows, columns=list(COLUMNS))


def _read_seeds(work_dir) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Seed households and persons of all batches; identical files (by content) are read once."""
    tables = []
    batches = list_batch_folders(work_dir)
    if not batches:
        raise FileNotFoundError(f"{_TAG} no batch_* folder in {work_dir}")
    for file_name, key, columns in (
            ("seed_households.csv", ["H_ID"], ("H_ID", "haustyp")),
            ("seed_persons.csv", ["H_ID", "P_ID"], ("H_ID", "P_ID", "HP_ALTER", "bildung2", "bildung2_raw"))):
        distinct = {}
        for batch in batches:
            path = batch / "data" / file_name
            if not path.is_file():
                raise FileNotFoundError(f"{_TAG} batch {batch.name}: {path} is missing")
            distinct.setdefault(hashlib.sha256(path.read_bytes()).hexdigest(), path)
        frame = pd.concat([pd.read_csv(path, usecols=lambda c: c in columns) for path in distinct.values()],
                          ignore_index=True).drop_duplicates()
        present = [c for c in key if c in frame.columns]
        if len(distinct) > 1 and frame.duplicated(present).any():
            raise ValueError(f"{_TAG} the {file_name} files of the batches disagree on the same {present}")
        logger.info("%s %s: %d distinct file(s) in %d batches, %d rows", _TAG, file_name, len(distinct),
                    len(batches), len(frame))
        tables.append(frame)
    return tables[0], tables[1]


def _households_of_stage_output(path) -> pd.DataFrame:
    """One row per synthetic household (H_ID, KREIS, ZENSUS100m) from the stage's persons pickle."""
    persons = pd.read_pickle(path)
    columns = ["household_id", "H_ID", "KREIS", "ZENSUS100m"]
    missing = [c for c in columns if c not in persons.columns]
    if missing:
        raise ValueError(f"{_TAG} stage output {path} lacks column(s) {missing}")
    households = persons[columns].drop_duplicates(ignore_index=True)
    if households["household_id"].duplicated().any():
        raise ValueError(f"{_TAG} stage output {path}: persons of one household disagree on donor, Kreis or cell")
    return households


def _surroundings_of_households(households: pd.DataFrame, cells_path) -> pd.Series:
    """Surroundings flag of each household's cell, with the rule and fallback levels of the stage."""
    from braunschweig.popsim import building_type_targets as btt
    from braunschweig.popsim import control_spec, folders
    from braunschweig.popsim.mid import control_cells
    from braunschweig.popsim.stage.cell_attributes import derive_geo_kreis_from_ars
    from braunschweig.synthesis.locations.cell_building_signals import BUILDING_COUNT_COLS

    columns = [control_spec.HH_TOTAL_CENSUS_COLUMN,
               *(column for group in BUILDING_COUNT_COLS.values() for column in group)]
    cells = control_cells.load_control_cells(cells_path, columns)
    kreise = sorted({str(code).zfill(5) for code in households["KREIS"].unique()})
    cells, _ = control_cells.filter_zgb_cells_with_report(cells, kreise)
    cells = cells.assign(**{folders.GEO_KREIS: derive_geo_kreis_from_ars(cells["RegionalSchlussel_ARS"])})
    flags, _ = btt.one_two_family_surroundings(cells)
    by_cell = pd.Series(flags.to_numpy(), index=cells["ZENSUS100m"].to_numpy())
    result = households["ZENSUS100m"].map(by_cell)
    if result.isna().any():
        raise ValueError(f"{_TAG} {int(result.isna().sum())} household(s) lie in a cell that {cells_path} does "
                         "not hold for their Kreise; pass the cell file of the run")
    return result.astype(bool)


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s :: %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stage-output", required=True, type=Path, help="persons pickle of the PopulationSim stage")
    parser.add_argument("--batches", required=True, type=Path, help="work directory with the batch_* folders")
    parser.add_argument("--cells-100m", required=True, type=Path, help="prepared 100 m cell parquet of the run")
    parser.add_argument("--out", required=True, type=Path, help="CSV to write")
    args = parser.parse_args(argv)

    households = _households_of_stage_output(args.stage_output)
    seed_households, seed_persons = _read_seeds(args.batches)
    table = donor_fit(households, seed_households, seed_persons,
                      _surroundings_of_households(households, args.cells_100m))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    table.to_csv(args.out, index=False)
    logger.info("%s stage output %s, batches %s, cells %s -> %s\n%s", _TAG, args.stage_output, args.batches,
                args.cells_100m, args.out, table.to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
