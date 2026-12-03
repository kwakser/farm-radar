import os,argparse,csv,json,time,urllib.request,urllib.parse,urllib.error
from pathlib import Path
from parallel_requests import RateGate, batches
import threading
CACHE_LOCK=threading.Lock()
GATE=RateGate(.3)
from datetime import datetime

def norm(s): return ' '.join(s.casefold().split())
def save(path,obj):
    tmp=path.with_suffix(path.suffix+'.tmp'); tmp.write_text(json.dumps(obj,ensure_ascii=False),encoding='utf-8'); tmp.replace(path)
def query(name,cache,path):
    key=norm(name)
    if key in cache:return cache[key]
    results=[]; skip=0
    while True:
        q='products.active_ingredients.name:"'+name.replace('"','')+'" OR products.brand_name:"'+name.replace('"','')+'"'
        url='https://api.fda.gov/drug/drugsfda.json?'+urllib.parse.urlencode(dict(search=q,limit=100,skip=skip,**({"api_key":os.environ["OPENFDA_API_KEY"]} if os.getenv("OPENFDA_API_KEY") else {})))
        for attempt in range(4):
            try:
                GATE.wait()
                with urllib.request.urlopen(url,timeout=45) as r: data=json.load(r)
                break
            except urllib.error.HTTPError as e:
                if e.code==404 and skip==0:
                    with CACHE_LOCK: cache[key]=[];save(path,cache)
                    return []
                if e.code not in (429,500,502,503,504) or attempt==3:raise
                GATE.pause(2**(attempt+1))
            except (TimeoutError,urllib.error.URLError):
                if attempt==3:raise
                GATE.pause(2**(attempt+1))
        results.extend(data['results']);skip+=len(data['results'])
        if skip>=data['meta']['results']['total']:break
        if not data['results'] or skip>25000:raise RuntimeError('Incomplete pagination')
    with CACHE_LOCK: cache[key]=results;save(path,cache)
    return results

def classify(name,apps):
    exact=[]; review=[]
    for a in apps:
        products=a.get('products',[])
        matching=[p for p in products if norm(p.get('brand_name',''))==norm(name) or any(norm(i.get('name',''))==norm(name) for i in p.get('active_ingredients',[]))]
        if matching and all(len(p.get('active_ingredients',[]))==1 for p in products) and len({norm(i.get('name','')) for p in products for i in p.get('active_ingredients',[])})==1:exact.append(a)
        else:review.append(a)
    return exact,review

def events_for(row,apps):
    out=[]
    for a in apps:
        num=a.get('application_number','')
        for s in a.get('submissions',[]):
            raw=s.get('submission_status_date','')
            try: date=datetime.strptime(raw,'%Y%m%d').date().isoformat()
            except (ValueError,TypeError):date=''
            out.append(dict(drug_id=row['drug_id'],drug_name=row['drug_name'],application_number=num,sponsor=a.get('sponsor_name',''),submission_type=s.get('submission_type',''),submission_number=s.get('submission_number',''),submission_status=s.get('submission_status',''),event_date=date,source_url='https://www.accessdata.fda.gov/scripts/cder/daf/index.cfm?event=overview.process&ApplNo='+num[-6:]))
    return out

def write(path,rows,fields):
    tmp=path.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
    tmp.replace(path)

def main():
    p=argparse.ArgumentParser();p.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parent.parent/'data');p.add_argument('--limit',type=int);p.add_argument('--name');p.add_argument("--cache-dir",type=Path);p.add_argument("--offline",action="store_true");p.add_argument("--workers",type=int,default=3);args=p.parse_args();d=args.data_dir
    if not 1<=args.workers<=8: p.error("workers must be 1..8")
    with (d/'drug_registry_filtered_pubchem.csv').open(encoding='utf-8-sig',newline='') as f: rows=list(csv.DictReader(f))
    cp=(args.cache_dir or d)/'fda_cache.json';cache=json.loads(cp.read_text(encoding='utf-8')) if cp.exists() else {}
    pp=d/'fda_progress.json';progress=json.loads(pp.read_text(encoding='utf-8')) if pp.exists() else {}
    count=0
    jobs=[]
    for row in rows:
        name=row['drug_name'];key=row['drug_id']
        if args.name and norm(args.name)!=norm(name):continue
        old=progress.get(key,{})
        if old.get('name')==name and old.get('status')!='api_error':continue
        if args.limit is not None and len(jobs)>=args.limit:break
        if args.offline and norm(name) not in cache:continue
        jobs.append(row)
    def process(row):
        name=row["drug_name"];key=row["drug_id"]
        try:
            apps=query(name,cache,cp);exact,review=classify(name,apps);ev=events_for(row,exact)
            dates=sorted(e['event_date'] for e in ev if e['submission_status']=='AP' and e['submission_type']=='ORIG' and e['event_date'])
            status='approved' if dates else 'review_required' if apps else 'not_found'
            result=dict(name=name,status=status,first_date=dates[0] if dates else '',events=ev,review_apps=[a.get('application_number','') for a in review],error='')
        except Exception as e:result=dict(name=name,status='api_error',first_date='',events=[],review_apps=[],error=str(e))
        return key,name,result
    for key,name,result in batches(jobs,args.workers,process):
        progress[key]=result;save(pp,progress);count+=1;print(key,name,result['status'],result['first_date'],flush=True)
    statuses=[];events=[];reviews=[]
    for row in rows:
        r=progress.get(row['drug_id'],{});r=r if r.get('name')==row['drug_name'] else {};status=r.get('status','pending')
        base={k:row[k] for k in ('drug_id','drug_name','pubchem_cid')}
        statuses.append(dict(**base,fda_status=status,fda_first_approval_date=r.get('first_date',''),prostate_cancer_status='unknown',prostate_cancer_approval_date=''))
        events.extend(r.get('events',[]))
        if status not in ('approved','pending') or r.get('review_apps'):reviews.append(dict(**base,status=status,review_applications=';'.join(r.get('review_apps',[])),error=r.get('error','')))
    write(d/'fda_status.csv',statuses,list(statuses[0]));write(d/'fda_events.csv',events,['drug_id','drug_name','application_number','sponsor','submission_type','submission_number','submission_status','event_date','source_url']);write(d/'fda_review.csv',reviews,['drug_id','drug_name','pubchem_cid','status','review_applications','error'])
    from collections import Counter
    print('Statuses:',dict(Counter(r['fda_status'] for r in statuses)));print('Newly processed:',count,'Events:',len(events))
if __name__=='__main__':main()
