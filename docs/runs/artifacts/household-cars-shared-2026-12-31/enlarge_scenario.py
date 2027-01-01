"""Copies the residents of the 1 % scenario with their households and cars, to measure the car allocation at a larger size.

    python enlarge_scenario.py SCENARIO_FOLDER COPIES

Every copy gets ids of its own, so the random utilities differ and with them the choices. Everybody else stays as it is.
"""
import gzip
import re
import sys

folder, copies = sys.argv[1], int(sys.argv[2])
STEP = 10_000_000


def read(name):
    with gzip.open(f"{folder}/{name}", "rt") as handle:
        return handle.read()


def shift(block, offset, patterns):
    for pattern in patterns:
        block = pattern.sub(lambda m: m.group(1) + str(int(m.group(2)) + offset) + m.group(3), block)
    return block


def write(name, text, tag, patterns, wanted):
    start = text.index(f"<{tag} ")
    blocks = re.findall(rf"<{tag} .*?</{tag}>|<{tag} [^>]*/>", text[start:], re.S)
    end = text[text.rindex("</"):]
    count = 0
    with gzip.open(f"{folder}/{name}", "wt", compresslevel=1) as handle:
        handle.write(text[:start])
        for number in range(copies):
            for block in blocks:
                if number and not wanted(block):
                    continue
                handle.write(shift(block, number * STEP, patterns) if number else block)
                handle.write("\n")
                count += 1
        handle.write(end)
    print(name, len(blocks), "->", count)


numeric_owner = re.compile(r'<vehicle id="(\d+):')
residents = set()
plans = read("output_plans.xml.gz")
for block in re.findall(r"<person .*?</attributes>", plans, re.S):
    if 'name="subpopulation"' not in block:
        residents.add(re.search(r'id="([^"]+)"', block).group(1))
write(f"big{copies}_plans.xml.gz", plans, "person", [
    re.compile(r'(<person id=")(\d+)(")'), re.compile(r'(name="householdId" class="java.lang.Integer">)(\d+)(<)'),
    re.compile(r'(vehicleRefId=")(\d+)(:)'), re.compile(r'(":")(\d+)(:)')], lambda b: 'name="subpopulation"' not in b)
write(f"big{copies}_households.xml.gz", read("i846_1pct_households.xml.gz"), "household", [
    re.compile(r'(<household id=")(\d+)(")'), re.compile(r'(<personId refId=")(\d+)(")'),
    re.compile(r'(<vehicleDefinitionId refId=")(\d+)(:)')],
    lambda b: any(p in residents for p in re.findall(r'<personId refId="([^"]+)"', b)))
write(f"big{copies}_vehicles.xml.gz", read("i846_1pct_vehicles.xml.gz"), "vehicle", [re.compile(r'(<vehicle id=")(\d+)(:)')],
      lambda b: (m := numeric_owner.match(b)) is not None and m.group(1) in residents)
