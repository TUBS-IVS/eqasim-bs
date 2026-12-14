"""Build the restricted local ADAC fact snapshot. No HTTP during synthesis."""

import argparse
import csv
from datetime import date
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import time
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import requests

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
ROOT = "https://www.adac.de/rund-ums-fahrzeug/autokatalog/marken-modelle/"
PAGE = re.compile(re.escape(ROOT) + r"[\w-]+/[\w-]+/[\w-]+/(?:(\d+)/)?")
AGENT = "eqasim-bs/316 (university vehicle fleet research)"


class Tables(HTMLParser):
    """Read visible table cells and model links, ignoring scripts and embedded app state."""

    def __init__(self, html):
        super().__init__()
        self.rows = []
        self.table = 0
        self.cell = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.table += 1
        elif tag == "tr":
            self.fields, self.href = [], None
        elif tag == "td":
            self.cell = []
        elif tag == "a" and self.cell is not None and not self.href:
            self.href = dict(attrs).get("href")

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None:
            self.fields.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.fields:
            self.rows.append((self.table, self.fields, self.href))


def month(value):
    match = re.fullmatch(r"(0[1-9]|1[0-2])/(\d\d)", value)
    if not match:
        raise ValueError(f"Unknown ADAC model month {value!r}")
    year = int(match[2])
    return f"{(1900 if year >= 30 else 2000) + year}-{match[1]}"


def discover(html, base, year):
    """Sample listings before the reference date, without guessing keys from titles."""
    longest = {}
    seen = 0
    for _, cells, href in Tables(html).rows:
        if not href or len(cells) < 3:
            continue
        url = urljoin(base, href)
        if not re.fullmatch(re.escape(base) + r"\d+/", url):
            continue
        match = re.search(r"\((?:ab )?(\d\d/\d\d)(?: - (\d\d/\d\d))?\)", cells[0])
        power = re.search(r"(\d+) kW", cells[2])
        if not match or not power:
            continue
        seen += 1
        start = month(match[1])
        stop = min(month(match[2]) if match[2] else f"{year}-12", f"{year}-12")
        if start > stop:
            continue
        duration = (int(stop[:4]) - int(start[:4])) * 12 + int(stop[-2:]) - int(start[-2:])
        key = cells[1], power[1]
        longest[key] = max(longest.get(key, (-1, "")), (duration, url))
    if not seen:
        raise ValueError(f"No ADAC model listing rows at {base}")
    return sorted(url for _, url in longest.values())


def parse_detail(html):
    """Extract the vehicle's own specifications, retaining multiple type keys."""
    tables = {}
    for i, cells, _ in Tables(html).rows:
        if len(cells) == 2:
            tables.setdefault(i, {})[cells[0]] = cells[1]
    general = next((t for t in tables.values() if "Marke" in t and "Modell" in t), None)
    motor = next((t for t in tables.values() if "Motorart" in t), None)
    if not general or not motor:
        raise ValueError("Missing ADAC model or engine table")
    keys = next((v for k, v in general.items() if k.startswith("HSN/TSN")), "")
    start = month(general["Modellstart"])
    end = month(general["Modellende"]) if general.get("Modellende") else None
    if end and end < start:
        raise ValueError("ADAC model end precedes start")
    engine = motor["Motorart"].lower()
    if "hybrid" in engine:
        drive = "phev" if "plug" in engine else "hybrid"
    else:
        drive = {"elektro": "bev", "otto": "petrol", "diesel": "diesel"}.get(engine)
    maximum = motor.get("Leistung maximal in kW (Systemleistung)", "")
    rated = motor.get("Nennleistung in kW", "")
    combustion = re.match(r"(\d+) kW", motor.get("Leistung / Drehmoment (Verbrennungsmotor)", ""))
    if drive in ("petrol", "diesel"):
        rated = maximum
    elif drive in ("phev", "hybrid") and combustion:
        if rated.isdigit() and int(rated) != int(combustion[1]):
            return {"skip": "inconsistent_rating"}
        rated = combustion[1]
    codes = sorted(set(re.findall(r"\b\d{4}/[A-Z0-9]{3}\b", keys)))
    if not codes or not drive or not rated.isdigit() or not int(rated):
        return {"skip": "missing_key" if not codes else "unsupported_engine_or_rating"}
    capacity = re.match(r"(\d+) ccm", motor.get("Hubraum (Verbrennungsmotor)", ""))
    return dict(keys=codes, brand=general["Marke"], model=general["Modell"], drive=drive,
                start=start, end=end, rated=int(rated), ccm=int(capacity[1]) if capacity else None,
                maximum=int(maximum) if maximum.isdigit() and int(maximum) >= int(rated) else None)


def fetch(url, session):
    response = session.get(url, allow_redirects=False, timeout=30)
    response.raise_for_status()
    if response.status_code != 200 or response.headers.get("TDM-Reservation") == "1":
        raise ValueError(f"ADAC page unavailable or reserved: {response.status_code} {url}")
    if re.search(r'<meta[^>]*tdm-reservation[^>]*content=["\']1', response.text, re.I):
        raise ValueError(f"ADAC page reserved: {url}")
    return response.text


def main():
    from braunschweig.synthesis.vehicles.fleet_sampling_de import REGISTER_YEAR
    from braunschweig.synthesis.vehicles.power import PLUG_IN_POWER_FILE, PLUG_IN_SUPPLEMENT

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sources", type=Path, default=Path(__file__).with_name("adac_sources.txt"))
    parser.add_argument("--derived", type=Path, default=REPO / "eqasim-data/data/braunschweig/kba/derived")
    parser.add_argument("--delay", type=float, default=1.5)
    parser.add_argument("--refresh", action="store_true", help="Replace cached facts for this snapshot")
    args = parser.parse_args()
    if args.delay < 1:
        parser.error("Use a delay of at least one second between requests")
    output = args.derived / "adac_catalogue.json"
    cache = args.derived / "adac_pages.jsonl"
    pages = {}
    if cache.exists() and not args.refresh:
        for line in cache.read_text(encoding="utf-8").splitlines():
            item = json.loads(line)
            pages[item["url"]] = item
    urls = {line.strip() for line in args.sources.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.startswith("#")}
    for file in (PLUG_IN_POWER_FILE, PLUG_IN_SUPPLEMENT):
        with (args.derived / file).open(encoding="utf-8") as reader:
            urls.update(r["source_url"] for r in csv.DictReader(l for l in reader if not l.startswith("#"))
                        if r["source_url"].startswith(ROOT))
    session = requests.Session()
    session.headers.update({"User-Agent": AGENT, "Accept-Encoding": "gzip, deflate"})
    robots = RobotFileParser()
    visited = set()
    with cache.open("w" if args.refresh else "a", encoding="utf-8") as saved:
        while urls:
            url = min(urls)
            urls.remove(url)
            if url in visited:
                continue
            visited.add(url)
            match = PAGE.fullmatch(url)
            if not match:
                raise ValueError(f"Expected a public ADAC catalogue detail or generation URL: {url}")
            if url not in pages:
                if not robots.mtime():
                    robots.parse(fetch("https://www.adac.de/robots.txt", session).splitlines())
                if not robots.can_fetch(AGENT, url):
                    raise ValueError(f"Disallowed ADAC catalogue page: {url}")
                time.sleep(args.delay)
                html = fetch(url, session)
                row = parse_detail(html) if match[1] else {"links": discover(html, url, REGISTER_YEAR)}
                pages[url] = dict(url=url, accessed=date.today().isoformat(),
                                  sha256=sha256(html.encode()).hexdigest(), **row)
                print(json.dumps(pages[url]), file=saved, flush=True)
                print(len(visited), url, row.get("skip", "ok"), flush=True)
            urls.update(pages[url].get("links", []))
    result = dict(schema=1, year=REGISTER_YEAR, pages=[pages[u] for u in sorted(visited)])
    if not any("keys" in row for row in result["pages"]):
        raise ValueError("No ADAC pages with usable keys")
    temp = output.with_suffix(".tmp")
    temp.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    temp.replace(output)
    print(f"{output.name}: pages={len(visited)}")


if __name__ == "__main__":
    main()
