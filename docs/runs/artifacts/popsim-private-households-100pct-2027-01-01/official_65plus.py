"""Persons from 65 in private households per county, from census table 1000A-3082 (data record zensus2022_age_sex_size).

    python -B official_65plus.py TABLE_ZIP OUT.csv        (from an eqasim-bs checkout, PYTHONPATH=.)

Adds up the classes 65 to 74 and 75 and older over the municipalities of the eight counties. Read are the published totals over both
sexes and all household sizes: the single cells are altered slightly for confidentiality and show one or two persons as "-", so
adding them up gives another number (printed). The table is read and checked with the functions of
braunschweig.data.census.households_size_age; a value that is not shown (".") stops the script.
"""
import sys

from braunschweig.data.census import households_size_age as table

KREISE = ["03101", "03102", "03103", "03151", "03153", "03154", "03157", "03158"]
NAMES = {"1_variable_attribute_code": "commune_id", "2_variable_attribute_code": "altkl2", "3_variable_attribute_code": "gesch1",
         "4_variable_attribute_code": "hshgr2"}
OLDER = [code for code, (lower, _) in table.ALTKL2_AGE_BOUNDS.items() if lower >= 65]


def stop(message):
    raise SystemExit(f"official_65plus: STOP: {message}")


path, out = sys.argv[1:]
rows = table._read_csv_from_zip(path).rename(columns=NAMES)
rows = rows[rows.commune_id.str[:5].isin(KREISE)]
cells, totals, report = table._classified_cells(rows, table.KNOWN_CODES, table.TABLE, path)
table._require_cells_that_add_up_to_the_totals(cells, totals, table.TABLE, path)
older = rows[rows.altkl2.isin(OLDER) & rows.gesch1.isna() & rows.hshgr2.isna()].copy()
if older.duplicated(["commune_id", "altkl2"]).any() or len(older) != len(OLDER) * rows.commune_id.nunique():
    stop("a municipality has no total or two totals for an age class")
if older.value.isin([table.PUBLISHED_ZERO, table.NOT_PUBLISHED]).any():
    stop("a total is not shown or zero")
older["persons"] = table._parse_value(older["value"], older["value_q"], path)
result = older.groupby(older.commune_id.str[:5]).persons.sum().astype(int).rename_axis("county").rename("persons_65plus")
if sorted(result.index) != KREISE:
    stop(f"counties {sorted(result.index)}")
result.reset_index().to_csv(out, index=False, lineterminator="\n")
print(result.to_string(), "\nsum", result.sum(), "| municipalities", rows.commune_id.nunique(),
      "| single cells added up instead", int(cells[cells.altkl2.isin(OLDER)].weight.sum()))
