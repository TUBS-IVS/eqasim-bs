"""Draw the separate household input balance from an annual import report."""
from __future__ import annotations

import json
from pathlib import Path
import sys

from . import svgkit as kit


def balance(report, width):
    """Show both population universes. Ribbon width is proportional to residents."""
    wide = width == kit.WIDE
    x, stop, top = (317, 812, 148) if wide else (56, 277, 246)
    height = 516 if wide else 630
    data = report["population"]
    total, private, outside = (round(data[key]) for key in ("residents", "private_estimate", "outside_estimate"))
    if private + outside != total or total <= 0:
        raise ValueError("The rounded population balance does not close")
    body = [kit.text("Greater Braunschweig", 34, 55, 33, weight=500),
            kit.text(f"31 Dec {report['year']}", width - 34, 54, 27, kit.MUTED, anchor="end"),
            kit.text("All residents", 34, top + (41 if wide else -115), 29),
            kit.text(f"{total:,}", 34, top + (101 if wide else -58), 48, kit.CENSUS, 500),
            f'<rect x="{x-9}" y="{top}" width="10" height="164" rx="4" fill="{kit.CENSUS}"/>']
    rules = ("@keyframes travel{to{stroke-dashoffset:-120}}"
             ".travel{stroke-dasharray:1.6 18.4;animation:travel 8s linear infinite}")
    start = top
    for i, (number, color, label) in enumerate([(private, kit.EDUCATION, "In private households"),
                                               (outside, kit.HOME, "Outside households")]):
        thickness = number * 164 / total
        y = top + (-36 if i == 0 else 208)
        a, b = x + (stop-x)*.47, x + (stop-x)*.53
        curve = f"M{x} {start:.2f}C{a} {start:.2f} {b} {y} {stop} {y}"
        body += [f'<path fill="{color}" opacity=".21" d="{curve}v{thickness:.2f}'
                 f'C{b} {y+thickness:.2f} {a} {start+thickness:.2f} {x} {start+thickness:.2f}Z"/>',
                 f'<path d="{curve}" transform="translate(0 {thickness/2:.2f})" pathLength="100" '
                 f'fill="none" stroke="{color}" stroke-width="3" stroke-linecap="round" class="travel motion"/>',
                 f'<rect x="{stop}" y="{y}" width="10" height="{thickness:.2f}" fill="{color}"/>',
                 kit.text(label, stop+34, y+(51 if i == 0 else -9), 28),
                 kit.text(f"{number:,}", stop+34, y+(111 if i == 0 else 44), 47, color, 500)]
        start += thickness
    body += [f'<rect y="{height-76}" width="{width}" height="76" fill="{kit.PANEL}"/>',
             kit.text("Household targets for MiD", 34, height-28, 27),
             kit.text(f"{data['households']:,.0f}", width-34, height-25, 38, kit.EDUCATION, 500, "end")]
    return kit.document(width, height, "The household input", "Only the private population enters the household targets.",
                        rules, body)


if __name__ == "__main__":
    report = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    for name, width in [("annual", kit.WIDE), ("annual-phone", kit.PHONE)]:
        path = Path("docs/assets/readme") / f"{name}.svg"
        path.write_text(balance(report, width), encoding="utf-8", newline="\n")
