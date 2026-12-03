"""Merge two prostate snapshots, retaining historical-only drugs and explicit coverage."""
import argparse,csv,json,collections
from pathlib import Path

def read(d,n):
 p=d/n
 if not p.exists(): return []
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write(d,n,rows):
 if not rows:return
 fields=list(dict.fromkeys(k for r in rows for k in r))
 with (d/n).open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
def main():
 p=argparse.ArgumentParser();p.add_argument('--historical-dir',type=Path,required=True);p.add_argument('--recent-dir',type=Path,required=True);p.add_argument('--output-dir',type=Path,required=True);a=p.parse_args();h,r,o=a.historical_dir,a.recent_dir,a.output_dir
 if o.resolve() in (h.resolve(),r.resolve()):raise ValueError('Output must be separate')
 if o.exists() and any(o.iterdir()):raise ValueError('Output directory must be empty')
 o.mkdir(parents=True,exist_ok=True)
 rn='drug_registry_filtered_pubchem.csv';ln='drug_trial_links_filtered_pubchem.csv'
 old,new=read(h,rn),read(r,rn)
 if not old or not new:raise ValueError('Missing registries')
 oi={x['drug_id']:x for x in old};ni={x['drug_id']:x for x in new}
 if len(oi)!=len(old) or len(ni)!=len(new):raise ValueError('Duplicate ID')
 for i in oi.keys()&ni.keys():
  if oi[i]['pubchem_cid']!=ni[i]['pubchem_cid']:raise ValueError('CID conflict '+i)
 reg={**oi,**ni};links=[x for x in read(h,ln) if 2010<=int(x['year'])<=2022]+[x for x in read(r,ln) if 2023<=int(x['year'])<=2026]
 if not links:raise ValueError('Missing clinical links')
 by=collections.defaultdict(list)
 for x in links:by[x['drug_id']].append(x)
 for i,x in reg.items():
  z=by[i];x['study_count']=str(len({v['nct_id'] for v in z}));x['first_trial_date']=min((v['start_date'] for v in z),default='');x['last_trial_date']=max((v['start_date'] for v in z),default='')
 write(o,rn,list(reg.values()));write(o,ln,links)
 write(o,'clinical_coverage.csv',[{'drug_id':i,'year':y} for ids,years in [(oi,range(2010,2023)),(ni,range(2023,2027))] for i in ids for y in years])
 for prefix in ['pubmed_dynamics','patent_dynamics_v2']:
  # Recent snapshot wins on overlap when present; historical-only drugs retain older measurements through 2025.
  rows={}
  for d,s,e in [(h,2010,2025),(r,2023,2026)]:
   for x in read(d,f'{prefix}_{s}_{e}.csv'):
    if x['drug_id'] in reg:rows[x['drug_id'],x['year']]=x
  write(o,f'{prefix}_2010_2026.csv',list(rows.values()))
 for n in ['fda_status.csv','fda_events.csv','fda_review.csv','patent_summary_v2.csv','patent_countries_v2.csv','patent_holders_v2.csv','patent_classifications_v2.csv']:
  older,newer=read(h,n),read(r,n);replaced={x['drug_id'] for x in newer};write(o,n,[x for x in older if x['drug_id'] in reg and x['drug_id'] not in replaced]+[x for x in newer if x['drug_id'] in reg])
 (o/'clinical_trials_config.json').write_text(json.dumps({'condition':'Prostate Cancer','start':2010,'end':2026}),encoding='utf-8')
 print('Merged drugs:',len(reg),'clinical links:',len(links),'common IDs:',len(oi.keys()&ni.keys()))
if __name__=='__main__':main()
