"""Build the home-Gemeinde weights of external employees from the municipality flows of the Pendlerrechnung 2024.

The BA commuter table names only the home Kreis of an employee who lives outside the region. This script weights the
Gemeinden of that Kreis per workplace Gemeinde: the official flow where the Pendlerrechnung lists one, else a fitted
estimate (population x exp(-slope * km) * km^-exponent), capped at the largest flow the lists leave possible.

The lists name the ten largest inbound and the ten largest outbound flows of a Gemeinde. A pair without a listed flow is
therefore not zero but censored at the smaller of the two bounds (:func:`upper_bounds`); the fit uses a negative binomial
likelihood with that censoring. The BA table stays the only source of volumes: the weights are shares within a Kreis.

ASSUMPTION: within a pair of Kreise, the flow to a workplace Gemeinde is proportional to all its inbound commuters, and
the flow from a home Gemeinde to its population. ASSUMPTION: straight-line distances between representative points
(EPSG:25832) stand for the way to work; below ``FLOOR_KM`` the distance has no further effect.

Outputs (``--out-dir``): ``pendlerrechnung2024_external_flows.csv`` (the published flows into the region) and
``incommuter_origin_weights_2024.csv`` (weights per workplace Gemeinde and home Kreis, summing to 1, for the Gemeinden
inside the source ring only).

Usage:
    python scripts/build_incommuter_origin_weights.py --source-dir <dir of the three source CSV> \
        --published <release date> --retrieved <download date> \
        --data-path <eqasim-data/data> --out-dir eqasim-data/data/braunschweig/pendler
The dates (YYYY-MM-DD) of the committed tables are in docs/registry/data/pendlerrechnung_2024_flows.yml.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import sys
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.stats import nbinom

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from braunschweig.calibration.srv_distance_targets import ZGB_KREISE  # noqa: E402
from braunschweig.data.census.pendler import _read_one  # noqa: E402
from braunschweig.data.external_workplaces import _load_gemeinden  # noqa: E402
from eqasim_common.data.population import raw as population_raw  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("build_incommuter_origin_weights")

FLOWS_FILE = "pendlerrechnung2024_external_flows.csv"
WEIGHTS_FILE = "incommuter_origin_weights_2024.csv"
FLOW_LISTS = ("2024_Verfl_L03.csv", "2024_Verfl_L15.csv")
MUNICIPALITY_TOTALS = "2024_EZ_L03.csv"
SOURCE_URL = "https://pendleratlas.statistikportal.de/data/csv/2024/"
BA_INBOUND = "braunschweig/statistik_pendler_2026042493412.csv"
VG250_ARCHIVE = "germany/vg250-ew_12-31.utm32s.gpkg.ebenen.zip"
VG250_SOURCE = "vg250-ew_12-31.utm32s.gpkg.ebenen/vg250-ew_ebenen_1231/DE_VG250.gpkg"

BA_SOURCES = ("Statistik der Bundesagentur fuer Arbeit, commuters June 2025 (volumes per Kreis pair); "
              "scale is the fitted level of the estimates against these BA persons; "
              "own calculation: the weights are shares, no BA figure is contained",
              "VG250-EW, Bundesamt fuer Kartographie und Geodaesie (Gemeinde areas, population, representative points)")

CRS_METRIC = "EPSG:25832"
DEFAULT_SOURCE_BUFFER_M = 45000.0   # cordon_network_source_buffer_m of configs/base_bs.yml
FLOOR_KM = 2.0                      # ASSUMPTION, see the module docstring
LIST_LENGTH = 10                    # flows a municipality lists per direction
LARGEST_UNPUBLISHED_FLOW = 9        # flows below 10 persons are not published


def ars_to_ags(ars: pd.Series) -> pd.Series:
    """8-digit Gemeinde key (Kreis + Gemeinde) of a 12-digit ARS, the key of ``_load_gemeinden``."""
    valid = ars.str.fullmatch(r"\d{12}", na=False)
    if not valid.all():
        raise ValueError("ARS codes that are not 12 digits: %s" % ars[~valid].unique()[:5])
    return ars.str[:5] + ars.str[-3:]


def read_flow_lists(paths) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Inbound and outbound lists as ``[o, d, f]`` (home AGS, workplace AGS, persons), one row per listed flow.

    A source row belongs to the municipality ``ARS``: ``ARS_WO``/``EIP_WO`` is one of its inbound flows (home
    municipality, persons), ``ARS_AO``/``AUSP_AO`` one of its outbound flows (workplace municipality, persons).
    """
    rows = pd.concat([pd.read_csv(path, sep=";", dtype=str) for path in paths], ignore_index=True)
    own = ars_to_ags(rows["ARS"])

    def listed(partner_column, persons_column, own_name, partner_name):
        present = rows[partner_column].notna()
        persons = pd.to_numeric(rows.loc[present, persons_column])   # raises on a listed flow without a count
        if persons.isna().any() or rows.loc[~present, persons_column].notna().any():
            raise ValueError("%s and %s are not filled together" % (partner_column, persons_column))
        logger.info("[flow lists] %s: %d of %d list places filled (%.1f %%), the others are unpublished", persons_column,
                    present.sum(), len(rows), 100 * present.mean())
        return pd.DataFrame({own_name: own[present], partner_name: ars_to_ags(rows.loc[present, partner_column]),
                             "f": persons.astype(float)})[["o", "d", "f"]].reset_index(drop=True)

    return listed("ARS_WO", "EIP_WO", "d", "o"), listed("ARS_AO", "AUSP_AO", "o", "d")


def upper_bounds(inbound: pd.DataFrame, outbound: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """Largest possible unlisted flow per workplace (``d``, inbound lists) and per home (``o``, outbound lists).

    A full list bounds an unlisted flow by its smallest entry, a shorter list by the disclosure limit. Municipalities
    without any listed flow are absent; their bound is the disclosure limit as well.
    """
    def bound(flows, key):
        lists = flows.groupby(key)["f"].agg(["size", "min"])
        return lists["min"].where(lists["size"] >= LIST_LENGTH, LARGEST_UNPUBLISHED_FLOW)

    return bound(inbound, "d"), bound(outbound, "o")


def published_flows(inbound: pd.DataFrame, outbound: pd.DataFrame) -> pd.DataFrame:
    """Published flows from outside into the region, one row per pair ``[origin_ags, dest_ags, persons]``."""
    flows = pd.concat([inbound, outbound], ignore_index=True)
    flows = flows[flows["d"].str[:5].isin(ZGB_KREISE) & ~flows["o"].str[:5].isin(ZGB_KREISE)]
    if (flows.groupby(["o", "d"])["f"].nunique() > 1).any():
        raise ValueError("the inbound and the outbound list disagree on the same flow")
    unique = flows.drop_duplicates(["o", "d"])
    logger.info("[published flows] %d flows into the region with %d persons, %d of them in both lists", len(unique),
                unique["f"].sum(), len(flows) - len(unique))
    return (unique.rename(columns={"o": "origin_ags", "d": "dest_ags", "f": "persons"})
            .astype({"persons": int}).sort_values(["dest_ags", "origin_ags"]).reset_index(drop=True))


def build_pairs(gemeinden, region, flows, bounds, listed_ags, inbound_totals, kreis_flows, source_buffer_m):
    """All pairs of an external home Gemeinde and a workplace Gemeinde of the region, with what is known about the flow.

    Home Kreise are those of the covered Laender with at least one Gemeinde in the source ring; all their Gemeinden
    enter the fit, ``in_ring`` marks those that can be drawn. The ring rule is that of
    ``braunschweig/data/cordon/incommuter_origins.py::incommuter_origin_homes``.
    """
    gem = gemeinden.to_crs(CRS_METRIC)
    points = gem.geometry.representative_point()
    gem = pd.DataFrame({"ags": gem["gem_ags"], "kreis": gem["ars5"], "population": gem["ewz"], "x": points.x,
                        "y": points.y, "in_ring": points.within(region.buffer(source_buffer_m))})
    inside = gem["kreis"].isin(ZGB_KREISE)
    ring_kreise = set(gem.loc[gem["in_ring"] & ~inside, "kreis"])
    covered = {kreis for kreis in ring_kreise if kreis[:2] in set(listed_ags.str[:2])}
    by_kreis = kreis_flows.groupby("orig_ars")["flow"].sum()
    total = by_kreis.sum()
    for label, kreise in (("weight table (primary)", covered),
                          ("no flow list, distance rule only (fallback)", ring_kreise - covered),
                          ("no Gemeinde in the ring, no home drawn", set(by_kreis.index) - ring_kreise)):
        persons = by_kreis.reindex(sorted(kreise)).fillna(0).sum()
        logger.info("[home Kreise] %s: %d Kreise, %d of %d BA commuters (%.1f %%)", label, len(kreise), persons, total,
                    100 * persons / total)

    origins = gem[gem["kreis"].isin(covered)].rename(columns={"ags": "origin_ags"})
    unlisted = origins.loc[~origins["origin_ags"].isin(listed_ags), "origin_ags"]
    logger.info("[join] home Gemeinden with a row in the flow lists %d of %d, without %d %s", len(origins) - len(unlisted),
                len(origins), len(unlisted), unlisted.tolist())
    destinations = gem[inside].rename(columns={"ags": "dest_ags", "kreis": "dest_kreis", "x": "dest_x", "y": "dest_y"})
    destinations = destinations[["dest_ags", "dest_kreis", "dest_x", "dest_y"]]
    destinations["inbound_total"] = destinations["dest_ags"].map(inbound_totals)
    if destinations["inbound_total"].isna().any() or len(destinations) != len(inbound_totals):
        raise ValueError("workplace Gemeinden of VG250 (%d) and of the totals table (%d) differ"
                         % (len(destinations), len(inbound_totals)))
    empty = destinations["inbound_total"] <= 0
    logger.info("[join] workplace Gemeinden with inbound commuters %d of %d", (~empty).sum(), len(destinations))

    pairs = origins.merge(destinations[~empty], how="cross")
    pairs["km"] = np.hypot(pairs["x"] - pairs["dest_x"], pairs["y"] - pairs["dest_y"]) / 1000.0
    totals = kreis_flows.rename(columns={"orig_ars": "kreis", "dest_ars": "dest_kreis", "flow": "pair_total"})
    pairs = pairs.merge(totals[["kreis", "dest_kreis", "pair_total"]], on=["kreis", "dest_kreis"], how="left",
                        validate="many_to_one")
    no_total = ~(pairs["pair_total"] > 0)
    logger.info("[join] pairs with a BA Kreis total %d of %d, dropped without one %d (Kreis pairs: %s)", (~no_total).sum(),
                len(pairs), no_total.sum(), pairs.loc[no_total, ["kreis", "dest_kreis"]].drop_duplicates().values.tolist())
    pairs = pairs[~no_total].merge(flows.rename(columns={"persons": "official"}), on=["origin_ags", "dest_ags"],
                                   how="left", validate="one_to_one")
    # A municipality that is in the lists without a single listed flow has none of 10 persons or more. A home Gemeinde
    # outside the lists has no bound of its own.
    bound_in, bound_out = bounds
    own_bound = pairs["origin_ags"].map(bound_out).fillna(
        pairs["origin_ags"].isin(listed_ags).map({True: LARGEST_UNPUBLISHED_FLOW, False: np.inf}))
    pairs["bound"] = np.minimum(pairs["dest_ags"].map(bound_in).fillna(LARGEST_UNPUBLISHED_FLOW), own_bound)
    return pairs.drop(columns=["x", "y", "dest_x", "dest_y"])


def report_unmatched(flows: pd.DataFrame, pairs: pd.DataFrame) -> pd.DataFrame:
    """Log matched and unmatched published flows; return the unmatched ones."""
    partner = flows.merge(pairs[["origin_ags", "dest_ags"]], how="left", indicator=True)["_merge"].eq("both").to_numpy()
    unmatched = flows[~partner]
    persons = flows["persons"].sum()
    logger.info("[join] published flows matched to a pair %d of %d (%d persons, %.1f %%), unmatched %d (%d persons, %.1f %%)",
                partner.sum(), len(flows), flows.loc[partner, "persons"].sum(),
                100 * flows.loc[partner, "persons"].sum() / persons, len(unmatched), unmatched["persons"].sum(),
                100 * unmatched["persons"].sum() / persons)
    for row in unmatched.itertuples():
        logger.info("[join] unmatched: home %s, workplace %s, %d persons", row.origin_ags, row.dest_ags, row.persons)
    return unmatched


def expected_flows(pairs: pd.DataFrame, rule: dict) -> np.ndarray:
    """Expected persons per pair: the BA Kreis total, scaled, split by inbound total x population x distance rule."""
    km = np.maximum(pairs["km"].to_numpy(float), FLOOR_KM)
    size = (pairs["inbound_total"].to_numpy(float) * pairs["population"].to_numpy(float)
            * np.exp(-rule["exp_slope_per_km"] * km) * km ** -rule["power_exponent"])
    kreis_pair = pairs.groupby(["kreis", "dest_kreis"]).ngroup().to_numpy()
    return rule["scale"] * pairs["pair_total"].to_numpy(float) * size / np.bincount(kreis_pair, size)[kreis_pair]


def negative_log_likelihood(pairs: pd.DataFrame, rule: dict) -> float:
    """Negative binomial: density of the listed flows, probability of at most ``bound`` persons for the others."""
    size = rule["dispersion"]
    probability = size / (size + np.maximum(expected_flows(pairs, rule), 1e-6))
    listed = pairs["official"].notna().to_numpy()
    return -(nbinom.logpmf(pairs["official"].to_numpy(float)[listed].round(), size, probability[listed]).sum()
             + nbinom.logcdf(pairs["bound"].to_numpy(float)[~listed], size, probability[~listed]).sum())


def fit_rule(pairs: pd.DataFrame, distance_decay: bool = True) -> dict:
    """Maximum likelihood fit of slope, exponent, scale and dispersion; ``distance_decay=False`` is population only."""
    def as_rule(theta):
        slope, exponent = theta[:2] if distance_decay else (0.0, 0.0)
        return {"exp_slope_per_km": float(slope), "power_exponent": float(exponent), "scale": float(np.exp(theta[-2])),
                "dispersion": float(np.exp(theta[-1]))}

    start = [0.06, 1.2, 0.2, 0.0] if distance_decay else [0.0, 0.0]
    result = minimize(lambda theta: negative_log_likelihood(pairs, as_rule(theta)), start, method="Nelder-Mead",
                      options={"maxiter": 4000})
    if not result.success:
        raise RuntimeError("the distance rule did not converge: %s" % result.message)
    return {**as_rule(result.x), "negative_log_likelihood": float(result.fun)}


def held_out_likelihood(pairs: pd.DataFrame, distance_decay: bool = True) -> float:
    """Sum over the workplace Kreise of the likelihood of each, under the rule fitted on the other seven."""
    return sum(negative_log_likelihood(pairs[pairs["dest_kreis"] == kreis],
                                       fit_rule(pairs[pairs["dest_kreis"] != kreis], distance_decay))
               for kreis in sorted(pairs["dest_kreis"].unique()))


def combine(pairs: pd.DataFrame, rule: dict | None) -> pd.DataFrame:
    """Weights ``[dest_ags, origin_ags, weight, source]``, summing to 1 per workplace Gemeinde and home Kreis.

    The official flow where listed (``official``), else the estimate capped at ``bound`` (``fitted``). ``rule`` gives
    the estimate; with ``None`` the pairs carry it in ``estimate``. The estimate splits a Kreis total over all its
    Gemeinden, the weights cover only those inside the ring (column ``in_ring``; without it, all).
    """
    table = pairs.assign(estimate=pairs["estimate"] if rule is None else expected_flows(pairs, rule))
    if "in_ring" in table:
        table = table[table["in_ring"]]
    official = table["official"].notna()
    value = table["official"].where(official, np.minimum(table["estimate"], table["bound"]))
    weight = value / value.groupby([table["dest_ags"], table["kreis"]]).transform("sum")
    logger.info("[weights] official flow (primary) %d of %d rows (%.1f %%) with %.1f %% of the flow, fitted (fallback) %d "
                "rows (%.1f %%), %d of them capped at the bound", official.sum(), len(table), 100 * official.mean(),
                100 * value[official].sum() / value.sum(), (~official).sum(), 100 * (~official).mean(),
                (table["estimate"] > table["bound"])[~official].sum())
    return pd.DataFrame({"dest_ags": table["dest_ags"], "origin_ags": table["origin_ags"], "weight": weight,
                         "source": np.where(official, "official", "fitted")}
                        ).sort_values(["dest_ags", "origin_ags"]).reset_index(drop=True)


def write_table(path: Path, title: str, inputs: list[Path], facts: dict, table: pd.DataFrame, published: date,
                retrieved: date, extra_sources: tuple[str, ...] = ()) -> None:
    """Write ``table`` below ``#`` lines with licence, source dates, input digests and ``key=value`` facts. The ring
    width keeps every digit, because the stage compares it with its config value exactly; the others are rounded."""
    lines = ["# " + title,
             "# Source: Statistische Aemter der Laender, Pendlerrechnung der Laender 2024 (Pendleratlas), " + SOURCE_URL,
             "# Licence: Datenlizenz Deutschland Namensnennung 2.0 (https://www.govdata.de/dl-de/by-2-0), data changed",
             f"# Published {published} (release date stated by the Pendleratlas application; retrieved {retrieved}), "
             "generated by scripts/build_incommuter_origin_weights.py"]
    lines += ["# Source: " + text for text in extra_sources]
    lines += ["# Input %s sha256 %s" % (item.name, hashlib.sha256(item.read_bytes()).hexdigest()) for item in inputs]
    lines += [("# %s=%.17g" if key == "source_buffer_m" else "# %s=%.6g") % (key, value) for key, value in facts.items()]
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
        table.to_csv(handle, index=False, lineterminator="\n", float_format="%.9g")   # relative digits keep tiny weights
    logger.info("[output] wrote %d rows to %s (%.1f MB)", len(table), path, path.stat().st_size / 1e6)


def load_pairs(source_dir: Path, data_path: Path, source_buffer_m: float) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The published flows into the region and all pairs of the fit, from the source files."""
    inbound, outbound = read_flow_lists([source_dir / name for name in FLOW_LISTS])
    listed_ags = ars_to_ags(pd.concat([pd.read_csv(source_dir / name, sep=";", dtype=str, usecols=["ARS"])["ARS"]
                                       for name in FLOW_LISTS]).drop_duplicates())
    flows = published_flows(inbound, outbound)
    totals = pd.read_csv(source_dir / MUNICIPALITY_TOTALS, sep=";", dtype=str)
    totals = pd.Series(pd.to_numeric(totals["EIP"]).to_numpy(), index=ars_to_ags(totals["ARS"]))
    totals = totals[totals.index.str[:5].isin(ZGB_KREISE)]
    kreis_flows = _read_one(str(data_path / BA_INBOUND), "ein")
    kreis_flows = kreis_flows[kreis_flows["dest_ars"].isin(ZGB_KREISE) & ~kreis_flows["orig_ars"].isin(ZGB_KREISE)]

    context = SimpleNamespace(config={"data_path": str(data_path), "germany.population_path": VG250_ARCHIVE,
                                      "germany.population_source": VG250_SOURCE,
                                      "braunschweig.political_prefix": list(ZGB_KREISE)}.__getitem__)
    # The region comes from the stage behind data.spatial.municipalities, the polygon the pipeline buffers. The
    # Gemeinden of _load_gemeinden are not enough: they lack the unpopulated areas (the Harz among them), and without
    # those the ring loses Gemeinden.
    region = population_raw.execute(context).to_crs(CRS_METRIC).geometry.union_all()
    pairs = build_pairs(_load_gemeinden(context), region, flows, upper_bounds(inbound, outbound), listed_ags, totals,
                        kreis_flows, source_buffer_m)
    return flows, pairs


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--source-dir", type=Path, required=True, help="directory of the three source CSV")
    parser.add_argument("--published", type=date.fromisoformat, required=True,
                        help="release date the Pendleratlas application states for the source CSV, YYYY-MM-DD")
    parser.add_argument("--retrieved", type=date.fromisoformat, required=True,
                        help="date the source CSV were downloaded, YYYY-MM-DD")
    parser.add_argument("--data-path", type=Path, required=True, help="eqasim-data/data with the BA table and VG250")
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--source-buffer-m", type=float, default=DEFAULT_SOURCE_BUFFER_M,
                        help="ring around the region in metres (cordon_network_source_buffer_m)")
    args = parser.parse_args(argv)
    sources = [args.source_dir / name for name in (*FLOW_LISTS, MUNICIPALITY_TOTALS)]
    inputs = sources + [args.data_path / BA_INBOUND, args.data_path / VG250_ARCHIVE]
    missing = [str(path) for path in inputs if not path.is_file()]
    if missing:
        raise FileNotFoundError("missing input files: %s" % missing)

    flows, pairs = load_pairs(args.source_dir, args.data_path, args.source_buffer_m)
    report_unmatched(flows, pairs)
    logger.info("[fit] %d pairs, %d Gemeinden in %d home Kreise, %d workplaces, %d listed flows with %d persons", len(pairs),
                pairs["origin_ags"].nunique(), pairs["kreis"].nunique(), pairs["dest_ags"].nunique(),
                pairs["official"].notna().sum(), pairs["official"].sum())
    distance_rule = None   # the rule of the table, kept apart from the loop so that its order cannot change the table
    for label, distance_decay in (("population only", False), ("distance rule", True)):
        rule = fit_rule(pairs, distance_decay)
        if distance_decay:
            distance_rule = rule
        logger.info("[fit] %s: %s, held out %.1f", label, {key: round(value, 4) for key, value in rule.items()},
                    held_out_likelihood(pairs, distance_decay))

    args.out_dir.mkdir(parents=True, exist_ok=True)
    write_table(args.out_dir / FLOWS_FILE, "Commuter flows from outside into the eight Kreise of the Braunschweig region "
                "(persons, flows of 10 or more that a ten-largest list names; homes 99000xxx are states abroad)",
                sources[:2], {}, flows, args.published, args.retrieved)
    write_table(args.out_dir / WEIGHTS_FILE, "Weights of the home Gemeinden of external employees, sum 1 per workplace "
                "Gemeinde and home Kreis", inputs,
                {"exp_slope_per_km": distance_rule["exp_slope_per_km"],
                 "power_exponent": distance_rule["power_exponent"], "scale": distance_rule["scale"],
                 "floor_km": FLOOR_KM, "source_buffer_m": args.source_buffer_m}, combine(pairs, distance_rule),
                args.published, args.retrieved, extra_sources=BA_SOURCES)


if __name__ == "__main__":
    main()
