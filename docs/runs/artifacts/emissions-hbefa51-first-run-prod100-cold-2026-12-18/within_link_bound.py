"""#688: upper bound of the driving of legs that start and end on the same link (full link length each)."""
import gzip, sys, xml.etree.ElementTree as ET
import pandas as pd
run = sys.argv[1]
length = {}
with gzip.open(f"{run}/output_network.xml.gz") as f:
    for ev, el in ET.iterparse(f):
        if el.tag == "link":
            length[el.attrib["id"]] = float(el.attrib["length"]); el.clear()
legs = pd.read_csv(f"{run}/output_legs.csv.gz", sep=";", usecols=["start_link", "end_link", "vehicle_id", "network_mode", "mode"],
                   dtype=str)
legs = legs[legs["network_mode"].notna() & legs["vehicle_id"].notna() & (legs["mode"] != "pt")]
same = legs[legs["start_link"] == legs["end_link"]].copy()
same["link_km"] = same["start_link"].map(length) / 1000.0
same["group"] = same["mode"].where(~same["vehicle_id"].str.startswith("freight"), "freight_truck")
print(same.groupby("group")["link_km"].agg(["size", "sum", "median"]).to_string())
print("unmapped", int(same["link_km"].isna().sum()))
