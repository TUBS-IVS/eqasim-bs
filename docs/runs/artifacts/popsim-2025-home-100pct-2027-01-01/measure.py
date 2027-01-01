"""Measure one finished run up to the home cell. Writes sums only.   PYTHONPATH=. python -B measure.py 2022|2025 ROOT   (in the checkout of the run)

The measures are those of the accepted run of 2022 (measure_run.py beside it), applied the same way to both years.
"""
from pathlib import Path
import hashlib
import json
import os
import re
import sys
import numpy as np
import pandas as pd
import yaml

here=Path(sys.argv[2]).resolve()
reference=Path.home()/"runs/popsim_private_households_20270101"
tag=(here/"tag.txt").read_text().strip()
# The reference script has already been checked against the archived run.
sys.path.insert(0,str(reference))
import measure_run as m
from braunschweig import config_compose

year=int(sys.argv[1])
assert year in (2022,2025)
run=reference/"b" if year==2022 else here/os.environ.get("RUN_NAME","bs25_final")
exact=reference/"exact_targets_b.parquet" if year==2022 else here/"exact_targets_2025.parquet"
repo=run/"eqasim-bs"
cfg=config_compose.compose(str(repo/"configs/base_bs.yml"),str(run/"run.yml"))["config"]
k="braunschweig.population.popsim."
for key, wanted in [('private_households_only',year==2022),('building_type_control','surroundings'),
                    ('seed_resolve_vocational_degree',True),('lone_parent_further_adult_share',.27),
                    ('max_cells',750),('enforce_household_margins',True)]:
    assert cfg[k+key]==wanted,(key,cfg.get(k+key))
assert cfg['sampling_rate']==1 and cfg['random_seed']==1234
assert year==2022 or cfg[k+'regional_release']=='bs-2025-'+tag
assert not cfg["cache_share_enabled"] and not cfg["cache_share_export"]
assert yaml.safe_load((run/'run.yml').read_bytes())['run']==['braunschweig.synthesis.locations.home_cell']
m.WORK=repo/cfg[k+"work_dir"]
solver=m.Solver(run)
walk=solver.walk
if year==2022:
    cells,_=m.read_cells(repo/cfg[k+'cells_100m_path'], reference/"published_targets.parquet")
else:
    grid=pd.read_parquet(repo/cfg[k+'cells_100m_path'],columns=['GITTER_ID_100m','RegionalSchlüssel_ARS','POP_TOTAL_100m_adj'])
    cells=grid.rename(columns={'RegionalSchlüssel_ARS':'ars','POP_TOTAL_100m_adj':'private'}).set_index('GITTER_ID_100m',verify_integrity=True)
    cells["batch_id"]=walk.area.reindex(cells.index)
assert not cells[['batch_id','private','ars']].isna().any().any()
assert set(cells.index)==set(walk.index)
# A single solver parent is assigned to its population-dominant county.
# The actual municipality is checked per household below, without this substitution.
geo=walk.assign(ars_county=cells.ars.str[:5],people=cells.private)
by_county=geo.groupby(['ZENSUS1km','ars_county']).people.sum().reset_index()
dominant=by_county.sort_values(['people','ars_county']).drop_duplicates('ZENSUS1km',keep='last')
bad=(walk.KREIS!=walk.ZENSUS1km.map(dominant.set_index('ZENSUS1km').ars_county))
assert not bad.any(),geo.loc[bad].head()
assert cells.ars.nunique()==(120 if year==2022 else 113)
special=cells.ars.str[5:7]=='95'
assert set(cells.ars[special])==({'031519501501','031539504504','031549502502',
        '031549503503','031549504504','031549506506','031589501501'} if year==2022 else set())
own=m.read_targets(exact,cells,{},'own')
assert np.isfinite(own.to_numpy()).all()
before,npersons=solver.households()
people,links=m.follow_households(run,len(before),npersons)
if year==2025:
    # Rule 3, version 6: in the reviewed cells, whose municipality in 2025 is not the one of the census, the home is held against its cell.
    rule=yaml.safe_load((here/"rules.yml").read_bytes())["pair"]["rules"][3]
    raw=(here/"reviewed_cells.csv").read_bytes()
    assert hashlib.sha256(raw).hexdigest()==rule["reviewed_cells_sha256"]
    reviewed=pd.read_csv(here/"reviewed_cells.csv",dtype=str).set_index("cell_id",verify_integrity=True)
    assert len(reviewed)==106 and (cells.ars.reindex(reviewed.index)==reviewed.ars_2025).all()
    sample=m.load(run,"synthesis.population.sampled")[["census_household_id","household_id"]].drop_duplicates()
    homes=m.load(run,"braunschweig.synthesis.locations.home_cell").set_index("household_id",verify_integrity=True)
    points=homes.geometry.reindex(sample.set_index("census_household_id",verify_integrity=True).household_id.reindex(people.index))
    zones=m.load(run,"data.spatial.municipalities")
    town=zones.set_index(zones.commune_id.astype(str)).geometry.reindex(people.commune_id.astype(str))
    outside=town.reset_index(drop=True).distance(points.to_crs(zones.crs).reset_index(drop=True),align=False).to_numpy()
    wrong=links["households_in_another_municipality"]
    assert np.isfinite(outside).all() and int((outside>100).sum())==wrong["home_points_more_than_100_m_outside"]
    place=points.to_crs(3035)
    corner=people.ZENSUS100m.str.extract(r"N(\d+)E(\d+)$").astype(float).to_numpy()
    away=np.hypot(*(np.maximum(0,np.abs(xy.to_numpy()-low-50)-50) for xy,low in ((place.x,corner[:,1]),(place.y,corner[:,0]))))
    there=people.ZENSUS100m.isin(reviewed.index).to_numpy()
    links["homes_in_reviewed_cells"]=dict(cells=len(reviewed),households=int(there.sum()),persons=int(people.persons[there].sum()),
        more_than_100_m_outside_the_municipality=int((there&(outside>100)).sum()),more_than_100_m_from_their_cell=int((there&(away>100)).sum()),
        largest_distance_from_their_cell_m=float(away[there].max()))
    links["home_points_more_than_100_m_outside_any_cell"]=wrong["home_points_more_than_100_m_outside"]
    wrong["home_points_more_than_100_m_outside"]=int((~there&(outside>100)).sum())+int((there&(away>100)).sum())
assert (people.area==walk.area.reindex(people.ZENSUS100m).to_numpy()).all()
assert (people.commune_id.astype(str)==cells.ars.reindex(people.ZENSUS100m).to_numpy()).all()
checks=m.solver_checks(solver,cells)
checks['additional_ars_cells']=int(special.sum())
checks['additional_ars_residents']=float(cells.private[special].sum())
checks['cross_border_children']=int((geo.KREIS!=geo.ars_county).sum())
checks.update(links)
checks.update(m.swap_checks(solver,before,people))
checks["areas"]=int(cells.batch_id.nunique())
checks["cells"]=len(cells)
rounded=m.without_suffix(solver.targets("ZENSUS100m"),"ZENSUS100m").droplevel(0).reindex(cells.index)
size,persons,_=m.by_cell(people,people.ZENSUS100m,cells)
checks['household_cells_changed']=int((size.sum(1)!=rounded[m.HOUSEHOLDS]).sum())
checks['rounded_households']=int(rounded[m.HOUSEHOLDS].sum())
checks['rounded_persons']=float(m.both_sexes(rounded)[m.AGE_BANDS].to_numpy().sum())
checks['unrounded_private']=float(cells.private.sum())
checks['large']={str(n):[int((people.persons>=n).sum()),int(people.persons[people.persons>=n].sum())] for n in (4,5,6)}
raw=m.without_suffix(solver.counts(people,solver.fields('ZENSUS100m'),['ZENSUS100m']),'ZENSUS100m')
counts=m.both_sexes(m.fold_tenure(raw.reindex(cells.index).fillna(0)))
def wape(x,y):
    x,y=np.asarray(x,float),np.asarray(y,float)
    assert x.shape==y.shape and np.isfinite(x).all() and np.isfinite(y).all() and y.sum()>0
    return float(100*np.abs(x-y).sum()/y.sum())
values={'household_size':wape(size,own[m.SIZES]),'persons':wape(persons,own[m.AGE_BANDS].sum(axis=1))}
for name,cols in [('age',m.AGE_BANDS),('tenure',list(m.PLAIN_TENURE)),('employed',list(m.EMPLOYED))]:
    values[name]=wape(counts[cols],own[cols])
checks['cell_wape']=values
target=solver.targets('KREIS')
actual=solver.counts(before,solver.fields('KREIS'),['area','KREIS'])
assert actual.index.isin(target.index).all()
actual=actual.reindex(target.index).fillna(0)
fields=pd.Series({col:m.family_of(col) for col in target.columns})
checks['county_wape']={}
for code in m.KREISE:
    idx=target.index.get_level_values(1)==code
    assert idx.any()
    checks['county_wape'][code]={name:wape(actual.loc[idx,group.index],target.loc[idx,group.index])
                                 for name,group in fields.groupby(fields)}
matches=[]
for log in (run/"logs").glob("run_*.log"):
    matches+=re.findall(r'\[home_typed\] (\d+) HH:.*?\((\d+) snapped to nearest neighbour-cell building\).*?(\d+) zero-building emitted, (\d+) empty-slots emitted',log.read_text(errors='replace'))
assert len(matches)==1,matches
total,near,zero,empty=map(int,matches[0])
assert total==len(people)
checks.update(neighbour=near,without_building=zero+empty)
if year==2025:
    district=pd.read_parquet(here/"districts.parquet")
    assert set(district.ars)=={"031010000000","031030000000"}
    assert district.groupby("ars").district.nunique().tolist()==[74,41]
    assert district[['cell_id','ars','district']].duplicated().sum()==0
    assert np.isfinite(district.weight).all() and (district.weight>0).all()
    np.testing.assert_allclose(district.groupby("cell_id").weight.sum(),1,atol=1e-6,rtol=0)
    for name,keys in [('synthesis',people.ZENSUS100m),('homes',people.home)]:
        bycell=pd.DataFrame({'single':people.persons.eq(1).astype(int).groupby(keys).sum(),
                             'hh':keys.value_counts()})
        joined=district.join(bycell,on="cell_id")
        if name=='synthesis':
            assert not set(keys[people.commune_id.astype(str).isin(district.ars.unique())])-set(district.cell_id)
        keys=['ars','district']
        for field in ('single','hh'):
            joined[field]=joined[field].fillna(0)*joined.weight
        grouped=joined.groupby(keys).agg({'single':'sum','hh':'sum','single_pct':'first'})
        assert (grouped.hh>0).all() and grouped.single_pct.notna().all()
        checks['single_pp_'+name]=float((100*grouped.single/grouped.hh-grouped.single_pct).abs().mean())
out=here/f"metrics-{year}.json"
out.write_text(json.dumps(checks,indent=2,allow_nan=False,default=int))
print('Checked',year,checks['cells'],checks['areas'],checks['cell_wape'],len(checks['county_wape']))
