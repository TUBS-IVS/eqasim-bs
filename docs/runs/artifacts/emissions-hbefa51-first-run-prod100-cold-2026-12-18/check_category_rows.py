"""#688: the reconversion with category-average rows only adds rows, and each added row equals its
average-table row. Usage: check_category_rows.py <old tables dir> <new tables dir>. Prints counts only."""
import csv, hashlib, sys
from pathlib import Path
old, new = Path(sys.argv[1]), Path(sys.argv[2])
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
for name in ("EFA_ColdStart_vehcat_hbefa51_2024_average.csv", "EFA_HOT_vehcat_hbefa51_2024_average.csv"):
    print(name, "identical" if sha(old / name) == sha(new / name) else "DIFFERENT", sha(new / name)[:8])
for name, avg, sit in (("EFA_ColdStart_subsegm_hbefa51_2024_detailed.csv", "EFA_ColdStart_vehcat_hbefa51_2024_average.csv", "AmbientCondPattern"),
                       ("EFA_HOT_subsegm_hbefa51_2024_detailed.csv", "EFA_HOT_vehcat_hbefa51_2024_average.csv", "TrafficSit")):
    lines = (new / name).read_text(encoding="utf-8").splitlines(keepends=True)
    header = lines[0].rstrip("\r\n").split(";"); vc = header.index("VehCat")
    kept = [lines[0]] + [l for l in lines[1:] if l.split(";")[vc] == "pass. car"]
    same = "".join(kept) == (old / name).read_text(encoding="utf-8")
    added = [dict(zip(header, l.rstrip("\r\n").split(";"))) for l in lines[1:] if l.split(";")[vc] != "pass. car"]
    with (new / avg).open(encoding="utf-8") as h:
        twin = {(r["VehCat"], r["Component"], r[sit]): r for r in csv.DictReader(h, delimiter=";")}
    mismatch = sum(1 for r in added if r["EFA"] != twin[(r["VehCat"], r["Component"], r[sit])]["EFA_weighted"]
                   or ("V" in r and r["V"] != twin[(r["VehCat"], r["Component"], r[sit])]["V_weighted"])
                   or (r["Technology"], r["SizeClasse"], r["EmConcept"]) != ("average",) * 3)
    noncar_avg = sum(1 for k in twin if k[0] != "pass. car")
    print(name, "without added rows identical to old:", same, "| added", len(added), "| average-table non-car rows", noncar_avg,
          "| added rows differing from their average row:", mismatch, "| new sha", sha(new / name)[:8])
