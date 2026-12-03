"""Rospatent annual document counts, with resumable facet cache. Python 3.12."""
import argparse, csv, json, os, time, urllib.request, urllib.error
from pathlib import Path
from parallel_requests import RateGate, batches
from datetime import datetime, timezone
URL='https://searchplatform.rospatent.gov.ru/patsearch/v0.2/search'
FIELDS={'filed':'application.filing_date','published':'date_published'}

def atomic(path,obj):
    tmp=path.with_suffix('.tmp'); tmp.write_text(json.dumps(obj,ensure_ascii=False),encoding='utf-8'); tmp.replace(path)

def body(name,field=None,year=None):
    b={'q':'"'+name.replace('\\','\\\\').replace('"','\\"')+'"','limit':0,'include_facets':1}
    if field: b['filter']={field:{'range':{'gte':f'{year}0101','lte':f'{year}1231'}}}
    return b

def compact(r):
    total=r['total']; facets=r.get('facets',{})
    if type(total) is not int or total<0: raise ValueError('Invalid total')
    countries=facets.get('country',{}).get('values',[])
    if sum(x['doc_count'] for x in countries)!=total: raise ValueError('Country facet incomplete; cannot infer RU count')
    if len({x['value'] for x in countries})!=len(countries): raise ValueError('Duplicate country facet')
    return {'total':total,'ru':next((x['doc_count'] for x in countries if x['value']=='RU'),0),'facets':facets,'retrieved_at':datetime.now(timezone.utc).isoformat()}

def request(b,token,gate):
    for i in range(4):
        gate.wait()
        try:
            req=urllib.request.Request(URL,data=json.dumps(b).encode(),headers={'Authorization':'Bearer '+token,'Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=90) as f: return compact(json.load(f))
        except urllib.error.HTTPError as e:
            if e.code not in (429,500,502,503,504) or i==3: raise
            ra=e.headers.get('Retry-After',''); gate.pause(max(2**(i+1),int(ra) if ra.isdigit() else 0))
        except OSError:
            if i==3: raise
            time.sleep(2**(i+1))

def key(b): return json.dumps(b,sort_keys=True,ensure_ascii=False)
def dates(r,field): return r.get('facets',{}).get(field,{}).get('range',{})
def write_csv(path,fields,rows):
    tmp=path.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)
    tmp.replace(path)

def export(folder,drugs,cache,start,end):
    annual=[]; summaries=[]; countries=[]; holders=[]; classes=[]; progress={}
    for d in drugs:
        name=d['drug_name']; s=cache.get(key(body(name))); complete=0
        if s is not None:
            row={**d,'total':s['total'],'ru':s['ru'],'retrieved_at':s['retrieved_at']}
            for m,field in FIELDS.items():
                for bound in ('min','max'): row[m+'_'+bound]=dates(s,field).get(bound,'')
            summaries.append(row)
            for facet,target in [('country',countries),('patent_holders',holders),('classification.ipc',classes),('classification.cpc',classes)]:
                for x in s['facets'].get(facet,{}).get('values',[]): target.append({**d,'facet':facet,'value':x['value'],'language':x.get('language',''),'doc_count':x['doc_count']})
        for y in range(start,end+1):
            row={**d,'year':y}
            for m,field in FIELDS.items():
                r=cache.get(key(body(name,field,y)),{})
                row[m+'_all']=r.get('total',''); row[m+'_ru']=r.get('ru','')
            row['status']='complete' if all(row[k]!='' for k in ('filed_all','filed_ru','published_all','published_ru')) else 'pending'
            complete+=row['status']=='complete'; annual.append(row)
        progress[d['drug_id']]={'summary':s is not None,'complete_years':complete,'expected_years':end-start+1}
    base=['drug_id','drug_name']; suffix=f'_v2_{start}_{end}.csv'
    write_csv(folder/('patent_dynamics'+suffix),base+['year','filed_all','filed_ru','published_all','published_ru','status'],annual)
    write_csv(folder/'patent_summary_v2.csv',base+['total','ru','retrieved_at','filed_min','filed_max','published_min','published_max'],summaries)
    for n,rows in [('countries',countries),('holders',holders),('classifications',classes)]: write_csv(folder/f'patent_{n}_v2.csv',base+['facet','value','language','doc_count'],rows)
    atomic(folder/'rospatent_progress_v2.json',progress)

def main():
    p=argparse.ArgumentParser(); p.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parent.parent/'data'); p.add_argument('--name'); p.add_argument('--limit',type=int); p.add_argument('--start',type=int,default=2010); p.add_argument('--end',type=int,default=2025); p.add_argument('--delay',type=float,default=1); p.add_argument('--max-requests',type=int,default=100); p.add_argument('--priority-only', action='store_true'); p.add_argument("--cache-dir",type=Path); p.add_argument("--offline",action="store_true"); p.add_argument("--workers",type=int,default=3); a=p.parse_args()
    if not 1<=a.workers<=8: p.error("workers must be 1..8")
    if not (1<=a.start<=a.end<=9999) or a.delay<0 or a.max_requests<1 or (a.limit is not None and a.limit<1): p.error('Invalid parameters')
    token=os.environ.get('ROSPATENT_API_TOKEN','').strip()
    if not token and not a.offline: p.error('Set ROSPATENT_API_TOKEN')
    with (a.data_dir/'drug_names_filtered_pubchem.csv').open(encoding='utf-8-sig',newline='') as f:
        drugs=[{'drug_id':r.get('drug_id') or r.get('ID'),'drug_name':(r.get('drug_name') or r.get('Название') or r.get('name') or '').strip()} for r in csv.DictReader(f)]
    if any(not d['drug_id'] or not d['drug_name'] for d in drugs) or len({d['drug_id'] for d in drugs})!=len(drugs): p.error('Invalid registry')
    selected=[d for d in drugs if not a.name or d['drug_name'].casefold()==a.name.casefold()]
    if a.priority_only:
        with (a.data_dir/'drug_names_priority.csv').open(encoding='utf-8-sig',newline='') as f:
            priority=list(csv.DictReader(f))
        registry={d['drug_id']:d['drug_name'] for d in drugs}
        if not priority or any(registry.get(d['drug_id'])!=d['drug_name'] for d in priority):
            p.error('Invalid priority list or registry mismatch')
        priority_ids={d['drug_id'] for d in priority}
        selected=[d for d in selected if d['drug_id'] in priority_ids]
    selected=selected[:a.limit]
    if not selected: p.error('No matching drugs')
    cp=(a.cache_dir or a.data_dir)/'rospatent_cache_v2.json'; cache=json.loads(cp.read_text(encoding='utf-8')) if cp.exists() else {}; n=0
    if a.offline:
        export(a.data_dir,drugs,cache,a.start,a.end); return
    gate=RateGate(max(1,a.delay))
    pending={}
    for d in selected:
        name=d['drug_name']
        for b in [body(name)]+[body(name,f,y) for y in range(a.start,a.end+1) for f in FIELDS.values()]:
            k=key(b)
            if k not in cache: pending[k]=b
    jobs=list(pending.items())[:a.max_requests]
    print('Missing:',len(pending),'workers:',a.workers,'scheduled:',len(jobs),flush=True)
    def fetch(job):
        k,b=job
        r=request(b,token,gate)
        if 'filter' in b: r.pop('facets',None)
        return k,r
    try:
        for k,r in batches(jobs,a.workers,fetch):
            cache[k]=r; n+=1
            if n%25==0: atomic(cp,cache)
            print('New queries:',n,'/',len(jobs),flush=True)
    except KeyboardInterrupt: print('Interrupted; saved cache retained')
    except Exception as e: print('Stopped:',type(e).__name__,str(e)); raise
    finally:
        atomic(cp,cache)
        export(a.data_dir,drugs,cache,a.start,a.end); print('New successful queries:',n,'CSV files saved in',a.data_dir)
if __name__=='__main__': main()
