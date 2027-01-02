"""Last lane of the car and of the truck in each pass that Gap.java lists. Usage: gzip -cd EVENTS | python pass_lanes.py PASSES OUT.csv"""
import re
import sys

passes = [line.split() for line in open(sys.argv[1]) if line.strip()]  # link truck car "car in" t "car out" t
links = {row[0] for row in passes}
lanes = {}
pattern = re.compile(r'time="([^"]+)" type="entered lane" vehicle="([^"]+)" link="([^"]+)" lane="([^"]+)"')
for line in sys.stdin:
    found = pattern.search(line) if '"entered lane"' in line else None
    if found and found[3] in links:
        lanes.setdefault((found[2], found[3]), []).append((float(found[1]), found[4]))
with open(sys.argv[2], "w") as out:
    out.write("link,car_enters_s,car_leaves_s,car_lane,truck_lane,different_lane\n")
    for link, truck, car, _, _, start, _, _, end in passes:
        last = [next((lane for time, lane in reversed(lanes.get((vehicle, link), [])) if low <= time <= float(end)), "none")
                for vehicle, low in ((car, float(start)), (truck, 0.0))]
        out.write(f"{link},{start},{end},{last[0]},{last[1]},{last[0] != last[1]}\n")
