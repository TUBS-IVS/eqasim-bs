"""Read-only: persons with a home activity left in the cut plans, by subpopulation and isOutside, and the residents'
trips in mode_share.csv beside those in output_trips. Argument: the output_path of the archive. As run on 2026-12-23
except for the last two lines, which count output_trips; the script as run printed two typed-in figures there."""
import sys, pandas as pd
m=sys.argv[1]+"/matsim_output/"
p=pd.read_csv(m+"output_persons.csv.gz",sep=";",usecols=["person","subpopulation","isOutside","first_act_type"],dtype=str,keep_default_na=False)
a=pd.read_csv(m+"output_activities.csv.gz",sep=";",usecols=["person","activity_type"],dtype=str)
home=set(a.loc[a.activity_type=="home","person"])
p["home"]=p.person.isin(home)|(p.first_act_type=="home")
print(p.groupby(["subpopulation","isOutside"]).home.agg(["size","sum"]).to_string())
f=pd.read_csv(m+"analysis/population/mode_share.csv"); print(list(f.columns))
c=[x for x in f.columns if x.lower().startswith("count")][0]
r=f[f.subpopulation.isna()|(f.subpopulation.astype(str).str.strip()=="")]
print("mode_share.csv residents: rows", int(r[c].sum()), "outside", int(r.loc[r.main_mode=="outside",c].sum()))
t=pd.read_csv(m+"output_trips.csv.gz",sep=";",usecols=["person","main_mode"],dtype=str); t=t[t.person.isin(set(p.loc[p.subpopulation=="","person"]))]
print("output_trips residents: rows", len(t), "of mode outside", int((t.main_mode=="outside").sum()))
