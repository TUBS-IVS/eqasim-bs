"""Figures drawn from the committed registries: the production pipeline and the origin of its stages."""

from __future__ import annotations

import glob
import json
import os
from collections import Counter
from typing import Dict, List, Tuple

import numpy as np
import yaml

from braunschweig.analysis.readme_showcase import svgkit as kit

CYCLE_SECONDS = 12.0
# registry layer -> family shown in the figure
FAMILIES = [
    ("Population", kit.HOME, ("population", "attributes", "home", "fleet")),
    ("Locations", kit.WORK, ("spatial", "infrastructure", "work", "education", "secondary")),
    ("External traffic", kit.OUTSIDE, ("cordon", "freight")),
    ("Daily plans", kit.OUT, ("behavior",)),
    ("Simulation", "#ffffff", ("matsim",)),
    ("Evaluation", kit.EDUCATION, ("validation", "analysis")),
]
ORIGINS = [
    ("new", ("braunschweig_new",), kit.WORK),
    ("replaced or extended", ("overridden", "extended"), kit.HOME),
    ("used without changes", ("inherited", "configured", "upstream_port"), "#7f8bab"),
]


def load_registry(root: str) -> Dict[str, object]:
    """Production dependency graph and stage records as committed under docs/registry."""
    with open(os.path.join(root, "docs", "registry", "dag", "production.json"), encoding="utf-8") as handle:
        graph = json.load(handle)
    stages = {}
    for path in glob.glob(os.path.join(root, "docs", "registry", "stages", "*.yml")):
        with open(path, encoding="utf-8") as handle:
            record = yaml.safe_load(handle)
        stages[record["stage"]] = record
    missing = sorted(set(graph["nodes"]) - set(stages))
    if missing:
        raise ValueError(f"Stages of the production graph without a registry record: {missing}")
    return {"nodes": list(graph["nodes"]), "edges": [tuple(e) for e in graph["edges"]], "stages": stages}


def _layers(nodes: List[str], edges) -> Dict[str, int]:
    """Longest path from a source: a stage stands right of everything it needs."""
    needs = {n: [] for n in nodes}
    for a, b in edges:
        needs[b].append(a)
    depth: Dict[str, int] = {}

    def visit(node: str) -> int:
        if node not in depth:
            depth[node] = 1 + max((visit(p) for p in needs[node]), default=-1)
        return depth[node]

    for node in nodes:
        visit(node)
    return depth


def _placement(nodes: List[str], edges) -> Tuple[Dict[str, int], Dict[int, List[str]], Dict[str, List[str]]]:
    """Column per stage, order inside each column, neighbours per stage."""
    depth = _layers(nodes, edges)
    users: Dict[str, List[str]] = {n: [] for n in nodes}
    neighbours: Dict[str, List[str]] = {n: [] for n in nodes}
    for a, b in edges:
        users[a].append(b)
        neighbours[a].append(b)
        neighbours[b].append(a)
    # source stages without early use move right, next to their first user, so that the first column does not get crowded
    column = dict(depth)
    for n in sorted(nodes, key=lambda k: -depth[k]):
        if users[n] and depth[n] <= 1:
            column[n] = max(depth[n], min(column[u] for u in users[n]) - 1)
    order = {c: sorted(n for n in nodes if column[n] == c) for c in range(max(column.values()) + 1)}
    position = {n: (i + 0.5) / len(members) for members in order.values() for i, n in enumerate(members)}
    for _ in range(24):  # barycentre sweeps against crossings
        for members in order.values():
            members.sort(key=lambda n: (np.mean([position[m] for m in neighbours[n]]) if neighbours[n] else 0.5, n))
            for i, n in enumerate(members):
                position[n] = (i + 0.5) / len(members)
    return column, order, neighbours


def pipeline(registry, width: int = kit.WIDE) -> Tuple[str, Dict[str, float]]:
    """Every stage of a production run as a dot; light runs through the graph in the order of execution.

    The run goes from left to right on the wide figure and from top to bottom on a phone.
    """
    nodes, edges, stages = registry["nodes"], registry["edges"], registry["stages"]
    column, order, neighbours = _placement(nodes, edges)
    family = {n: next(i for i, (_, _, layers) in enumerate(FAMILIES) if stages[n]["layer"] in layers) for n in nodes}
    wide = width == kit.WIDE
    legend_rows = (6,) if wide else (3, 3)
    picture = 552 if wide else 1010
    height = picture + 68 + (len(legend_rows) - 1) * 48 + (0 if wide else 8)
    along = (64.0, width - 64.0) if wide else (44.0, picture - 40.0)  # first and last column
    across = (34.0, 522.0) if wide else (40.0, width - 40.0)
    pitch = 25.0 if wide else 34.0
    last = len(order) - 1
    # columns get wider where many stages stand
    count = np.array([len(order[c]) for c in range(last + 1)])
    step = 1.0 + 0.55 * np.sqrt(count / count.max())
    centre = np.cumsum(step) - step / 2
    forward = along[0] + (centre - centre[0]) / (centre[-1] - centre[0]) * (along[1] - along[0])
    middle, extent = (across[0] + across[1]) / 2, across[1] - across[0]
    xy = {}
    for c, members in order.items():
        spread = min(extent, pitch * len(members) + 60 * (len(members) > 1))
        for i, n in enumerate(members):
            offset = 0 if len(members) == 1 else (i / (len(members) - 1) - 0.5) * spread
            wave = 46 * np.sin(c * 1.05) if len(members) < 4 else 0
            xy[n] = (forward[c], middle + offset + wave) if wide else (middle + offset + wave, forward[c])
    css = (
        "@keyframes on{0%,3%{opacity:0}5%{opacity:1}55%{opacity:.55}100%{opacity:0}}"
        "@keyframes flow{0%,2%{stroke-dashoffset:100;opacity:0}3%{opacity:1}12%{stroke-dashoffset:0;opacity:1}"
        "22%,100%{stroke-dashoffset:-100;opacity:0}}"
        f".on{{animation:on {kit.num(CYCLE_SECONDS)}s linear infinite both}}"
        f".fl{{stroke-dasharray:100 100;animation:flow {kit.num(CYCLE_SECONDS)}s linear infinite both}}"
    )
    css += "".join(f".w{c}{{animation-delay:{kit.num(c / last * CYCLE_SECONDS * .62, 2)}s}}" for c in range(last + 1))
    quiet, moving = "", {}
    whole = lambda x, y: f"{kit.num(x, 0)} {kit.num(y, 0)}"
    for a, b in edges:
        (x0, y0), (x1, y1) = xy[a], xy[b]
        if wide:
            reach = max(18.0, (x1 - x0) * 0.5)
            bend = whole(x0 + reach, y0), whole(x1 - reach, y1)
        else:
            reach = max(18.0, (y1 - y0) * 0.5)
            bend = whole(x0, y0 + reach), whole(x1, y1 - reach)
        path = f"M{whole(x0, y0)}C{bend[0]} {bend[1]} {whole(x1, y1)}"
        quiet += path
        moving.setdefault((column[a], family[a]), []).append(path)
    body = [f'<path fill="none" stroke="{kit.LINE}" stroke-width="1.1" d="{quiet}"/>']
    for (c, f), paths in sorted(moving.items()):
        body.append(
            f'<g class="motion" fill="none" stroke="{FAMILIES[f][1]}" stroke-width="1.5" stroke-opacity=".75">'
            + "".join(f'<path class="fl w{c}" pathLength="100" d="{p}"/>' for p in paths)
            + "</g>"
        )
    for n in sorted(nodes, key=lambda k: (column[k], k)):
        x, y = xy[n]
        r = 4.2 + 1.05 * np.sqrt(len(neighbours[n]))
        colour = FAMILIES[family[n]][1]
        circle = lambda radius, extra: f'<circle cx="{kit.num(x)}" cy="{kit.num(y)}" r="{kit.num(radius)}" fill="{colour}"{extra}/>'
        body.append(
            circle(r, f' fill-opacity=".5" stroke="{kit.BACKGROUND}" stroke-width="2"')
            + f'<g class="on w{column[n]}">'
            + circle(r * 2.1, ' fill-opacity=".25"')
            + circle(r, "")
            + "</g>"
        )
    body.append(f'<rect y="{picture}" width="{width}" height="{height - picture}" fill="{kit.PANEL}"/>')
    k = 0
    for row, entries in enumerate(legend_rows):
        at, line = 48.0 if wide else 36.0, picture + 43 + row * 48
        for name, colour, _ in FAMILIES[k : k + entries]:
            body.append(
                f'<circle cx="{kit.num(at + 7)}" cy="{line - 9}" r="7" fill="{colour}"/>'
                + kit.text(name, at + 24, line, 26, kit.TEXT)
            )
            at += 24 + kit.text_width(name, 26) + 44
        k += entries
    description = (
        "The dependency graph of a production run. The stages of the population, the locations, the external traffic, the daily"
        " plans, the simulation and the evaluation light up in the order of their computation."
    )
    return kit.document(width, height, "Stages of a production run", description, css, body), {
        "stages": len(nodes),
        "links": len(edges),
        "longest_chain": last + 1,
    }


def origins(registry, width: int = kit.WIDE) -> Tuple[str, Dict[str, float]]:
    """One tile per stage of a production run, sorted by where the stage comes from."""
    nodes, stages = registry["nodes"], registry["stages"]
    kind = [stages[n]["lineage"]["type"] for n in nodes]
    counts = [sum(k in types for k in kind) for _, types, _ in ORIGINS]
    if sum(counts) != len(nodes):
        raise ValueError(f"Unknown lineage type in {sorted(set(kind))}")
    wide = width == kit.WIDE
    rows, pitch, size = (5, 52, 44) if wide else (9, 50, 42)
    columns = -(-len(nodes) // rows)
    x0, y0 = (width - columns * pitch + pitch - size) / 2, 40
    css = (
        "@keyframes"
        " tile{0%{opacity:0;transform:translateY(-26px)}4%,92%{opacity:1;transform:none}100%{opacity:0;transform:none}}@keyframes"
        " shine{0%,40%{opacity:0}43%{opacity:.75}50%,100%{opacity:0}}.tile{animation:tile 14s cubic-bezier(.2,.8,.3,1) infinite"
        " both}.shine{opacity:0;animation:shine 14s linear infinite both}"
    )
    body, i = [], 0
    from_eqasim_to_new = list(zip(ORIGINS, counts))[::-1]
    for (_, _, colour), number in from_eqasim_to_new:
        for _ in range(number):
            c, r = i // rows, i % rows
            place = f'x="{kit.num(x0 + c * pitch)}" y="{y0 + r * pitch}" width="{size}" height="{size}" rx="9"'
            body.append(
                f'<rect class="tile" style="animation-delay:{kit.num(c * .07 + r * .03, 2)}s" {place} fill="{colour}"/>'
                f'<rect class="shine" style="animation-delay:{kit.num((c + r * .6) * .05, 2)}s" {place} fill="#fff"/>'
            )
            i += 1
    at, line = x0, y0 + rows * pitch + (68 if wide else 58)
    for (label, _, colour), number in from_eqasim_to_new:
        body.append(
            f'<rect x="{kit.num(at)}" y="{line - 39}" width="9" height="42" rx="4.5" fill="{colour}"/>'
            + kit.text(str(number), at + 24, line, 48, kit.TEXT, 500)
        )
        w = kit.text_width(str(number), 48, 500)
        body.append(kit.text(label, at + 24 + w + 14, line - 2, 28, kit.MUTED))
        if wide:
            at += 24 + w + 14 + kit.text_width(label, 28) + 64
        else:
            line += 62
    height = 400 if wide else line - 62 + 38
    description = (
        f"{len(nodes)} tiles, one per stage of a production run: {counts[2]} stages of eqasim are used without changes, {counts[1]}"
        f" are replaced or extended and {counts[0]} are new."
    )
    return kit.document(width, height, "Origin of the stages", description, css, body), {
        "stages": len(nodes),
        "new": counts[0],
        "replaced_or_extended": counts[1],
        "used_as_it_is": counts[2],
        "lineage": dict(sorted(Counter(kind).items())),
    }
