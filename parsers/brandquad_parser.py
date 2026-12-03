"""Brandquad registration snapshot collector. Online use requires permission."""
import argparse, csv, json, os, time, unicodedata
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
import requests

URL = 'https://pharm.brandquad.ru/api/grls'
def norm(s): return ' '.join(unicodedata.normalize('NFKC', str(s or '')).casefold().split())
def now(): return datetime.now(timezone.utc).isoformat()
def read_csv(p):
    with p.open(encoding='utf-8-sig', newline='') as f: return list(csv.DictReader(f))
def atomic(p, fn):
    t = p.with_suffix(p.suffix+'.tmp')
    with t.open('w', encoding='utf-8-sig' if p.suffix=='.csv' else 'utf-8', newline='') as f: fn(f)
    for attempt in range(12):
        try:
            os.replace(t,p)
            return
        except PermissionError:
            if attempt == 11:
                raise PermissionError(f"Cannot replace {p}; close readers. New data retained in {t}")
            time.sleep(min(0.25 * 2**attempt, 5))
def save(p,d): atomic(p,lambda f: json.dump(d,f,ensure_ascii=False))
def table(p,rows,fields):
    def write(f):
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore'); w.writeheader(); w.writerows(rows)
    atomic(p,write)
class Stop(Exception): pass
class Client:
    def __init__(self,p,a):
        self.p=p; self.a=a; self.n=0; self.session=requests.Session(); self.cache=json.loads(p.read_text(encoding='utf-8-sig')) if p.exists() else {}
    def collect(self,inn):
        key=norm(inn)
        if key in self.cache and (not self.a.refresh or self.a.offline): return self.cache[key]
        if self.a.offline: raise ValueError('offline_cache_miss')
        rows=[]; ids=set(); total=None; page=1
        while True:
            if self.n>=self.a.max_requests: raise Stop('request_budget_exhausted')
            time.sleep(self.a.delay); self.n+=1
            try:
                r=self.session.post(URL,json={'page_size':50,'page':page,'order_by':'','filters':[{'field':'inn','exp':'term','value':[inn]}]},timeout=60)
                r.raise_for_status(); d=r.json()
            except requests.RequestException as e: raise Stop(str(e)) from e
            if type(d.get('count')) is not int or d['count']<0 or d.get('page')!=page or d.get('page_size')!=50 or not isinstance(d.get('result'),list): raise Stop('Unexpected response schema')
            if total is None: total=d['count']
            if d['count']!=total: raise Stop('Changing total')
            batch=d['result']
            if len(batch)!=min(50,total-len(rows)): raise Stop('Incomplete page')
            for i in batch:
                if i.get('id') is None or i['id'] in ids: raise Stop('Duplicate or missing row ID')
                ids.add(i['id']); rows.append(i)
            if len(rows)==total: break
            page+=1
        entry={'inn':inn,'collected_at_utc':now(),'rows':rows}; self.cache[key]=entry; save(self.p,self.cache); return entry

def classify(cert,rows):
    forms={norm(f.get('dosage_form')) for r in rows for f in (r.get('manufacturing_form') or []) if f.get('dosage_form')}
    if forms and all('полуфабрикат' in f for f in forms): return 'intermediate'
    if any('полуфабрикат' in f for f in forms): return 'unknown'
    sub=any('субстанц' in f for f in forms)
    if forms and all('субстанц' in f for f in forms): return 'substance'
    if cert.startswith('фс') and not forms: return 'substance'
    if cert.startswith('фс'): return 'unknown'
    if forms and not sub and any(f.startswith(('таблет','капсул','раствор','концентрат','лиофилизат','порошок для','мазь','крем','гель','суспенз','суппозитор','капли','аэрозол','спрей','эмульси','сироп','гранул','пластыр','имплант')) for f in forms): return 'drug'
    return 'unknown'
def aggregate(base,entry):
    groups=defaultdict(list); raw=[]; issues=[]; warnings=[]; events=[]
    for r in entry['rows']:
        exact=norm(r.get('inn'))==norm(base['inn_ru'])
        raw.append({**base,**r,'exact_inn':int(exact),'raw_json':json.dumps(r,ensure_ascii=False),'collected_at_utc':entry['collected_at_utc']})
        if not exact: continue
        cert=norm(r.get('cert_num')).replace(' ','')
        if not cert: issues.append('Missing certificate: '+str(r.get('id'))); continue
        groups[cert].append(r)
    for cert,rs in groups.items():
        dates={r.get('reg_date') for r in rs if r.get('reg_date')}; dt=''
        try:
            if not dates: raise ValueError()
            dt=min(date.fromisoformat(v) for v in dates).isoformat()
            if len(dates)>1 or any(not r.get('reg_date') for r in rs):
                warnings.append('Earliest observed date used: '+cert)
        except (ValueError,TypeError): issues.append('Missing/conflicting registration date: '+cert)
        kind=classify(cert,rs)
        if kind=='unknown': issues.append('Unknown certificate type: '+cert)
        def vals(k): return ' | '.join(sorted({str(r[k]) for r in rs if r.get(k)}))
        events.append({**base,'registration_number':rs[0]['cert_num'],'registration_date':dt,'observed_registration_dates':vals('reg_date'),'date_quality':'provisional' if dt and (len(dates)>1 or any(not r.get('reg_date') for r in rs)) else 'consistent' if dt else 'unknown','certificate_type':kind,'states':vals('state'),'trade_names':vals('name'),'holders':vals('holder_name'),'holder_countries':vals('holder_country'),'manufacturers':vals('manufacturing_info_manufacturer'),'manufacturer_countries':vals('manufacturing_info_country'),'expiration_dates':vals('exp_date'),'cancellation_dates':vals('cancel_date'),'source_ids':vals('id'),'raw_count':len(rs),'collected_at_utc':entry['collected_at_utc']})
    status='partial' if issues and any(e['registration_date'] and e['certificate_type']!='unknown' for e in events) else 'review_required' if issues else 'complete_with_warnings' if warnings else 'complete' if groups else 'not_found'
    return raw,events,status,'; '.join(issues+warnings) or ('No exact INN records' if not groups else '')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('data-dir','cache-dir','output-dir','geotar-status','inn-map'): p.add_argument('--'+k,type=Path,default=Path('data') if k=='data-dir' else None)
    p.add_argument('--start',type=int,default=2010); p.add_argument('--end',type=int,default=2025); p.add_argument('--name',action='append'); p.add_argument('--limit',type=int); p.add_argument('--delay',type=float,default=2); p.add_argument('--max-requests',type=int,default=30)
    for k in ('authorized','offline','refresh'): p.add_argument('--'+k,action='store_true')
    a=p.parse_args(); d=a.data_dir; out=a.output_dir or d; cache=a.cache_dir or d
    if not a.offline and not a.authorized: p.error('Permission required for online collection')
    if not 1<=a.start<=a.end<=9999 or a.delay<1 or a.max_requests<1 or (a.limit is not None and a.limit<1): p.error('Invalid parameters')
    if (a.name or a.limit) and out.resolve()==d.resolve(): p.error('Use separate --output-dir for tests')
    rows=read_csv(d/'drug_registry_filtered_pubchem.csv')
    if a.name:
        names={norm(n) for n in a.name}; rows=[r for r in rows if norm(r['drug_name']) in names]; print('Names absent:',names-{norm(r['drug_name']) for r in rows})
    if a.limit: rows=rows[:a.limit]
    if not rows or len({r['drug_id'] for r in rows})!=len(rows): p.error('Empty selection or duplicate IDs')
    mapping=defaultdict(set)
    gp=a.geotar_status or d/'geotar_status.csv'
    if gp.exists():
        for r in read_csv(gp):
            if r.get('collection_status')=='complete' and r.get('inn_ru'): mapping[(r['drug_id'],norm(r['drug_name']))].add(r['inn_ru'].strip())
    elif a.geotar_status: p.error('GEOTAR status file missing')
    manual=defaultdict(set); unverified=set()
    if a.inn_map:
        for r in read_csv(a.inn_map):
            if r.get('inn_ru'):
                manual[norm(r['drug_name'])].add(r['inn_ru'].strip())
                if r.get('mapping_source') in ('manual_candidate_v4','manual_candidate_v5'): unverified.add(norm(r['drug_name']))
    out.mkdir(parents=True,exist_ok=True); cache.mkdir(parents=True,exist_ok=True); c=Client(cache/'brandquad_cache.json',a)
    statuses=[]; events=[]; raw=[]; dynamics=[]; stopped=''
    bf=['drug_id','drug_name','inn_ru']; sf=bf+['collection_status','raw_count','unique_certificates','drug_registration_total','substance_registration_total','intermediate_registration_total','error']; ef=bf+['registration_number','registration_date','observed_registration_dates','date_quality','certificate_type','states','trade_names','holders','holder_countries','manufacturers','manufacturer_countries','expiration_dates','cancellation_dates','source_ids','raw_count','collected_at_utc']; rf=bf+['id','name','inn','state','cert_num','reg_date','exp_date','cancel_date','exact_inn','collected_at_utc','raw_json']; df=bf+['year','drug_registration_count','substance_registration_count','intermediate_registration_count','collection_status']
    def export():
        for filename,rs,fields in [('status',statuses,sf),('events',events,ef),('raw',raw,rf),('review',[s for s in statuses if s['collection_status']!='complete'],sf),(f'dynamics_{a.start}_{a.end}',dynamics,df)]: table(out/f'brandquad_{filename}.csv',rs,fields)
        save(out/'brandquad_progress.json',{'updated_at_utc':now(),'selected':len(rows),'requests':c.n,'statuses':dict(Counter(s['collection_status'] for s in statuses)),'stop_reason':stopped})
    for r in rows:
        b={k:r[k] for k in ('drug_id','drug_name')}; choices=manual.get(norm(r['drug_name'])) or mapping.get((r['drug_id'],norm(r['drug_name'])),set()); b['inn_ru']=next(iter(choices)) if len(choices)==1 else ''
        rr=[]; ee=[]; status='mapping_missing'; error='No verified Russian INN'
        if len(choices)>1: status='review_required'; error='Conflicting Russian INN mapping'
        elif b['inn_ru']:
            try:
                entry=c.collect(b['inn_ru']); rr,ee,status,error=aggregate(b,entry)
                if norm(b['drug_name']) in unverified and status!='not_found': status='review_required'; error='Unverified V4 alias; '+error
            except Stop as e: stopped=str(e); status='pending'; error=stopped
            except (ValueError,KeyError,TypeError) as e: status='pending' if str(e)=='offline_cache_miss' else 'api_error'; error=str(e)
        raw.extend(rr); events.extend(ee)
        counts=Counter((e['certificate_type'],int(e['registration_date'][:4])) for e in ee if e['registration_date'])
        s={**b,'collection_status':status,'error':error,'raw_count':len(rr) if rr or status=='complete' else '', 'unique_certificates':len(ee) if ee or status=='complete' else ''}
        for kind in ('drug','substance','intermediate'): s[kind+'_registration_total']=sum(counts[kind,y] for y in range(a.start,a.end+1)) if status in ('complete','complete_with_warnings','partial') else ''
        statuses.append(s)
        for y in range(a.start,a.end+1): dynamics.append({**b,'year':y,'collection_status':status,**{k+'_registration_count':counts[k,y] if status in ('complete','complete_with_warnings','partial') else '' for k in ('drug','substance','intermediate')}})
        print(b['drug_id'],b['drug_name'],status,len(ee),error,flush=True)
        if len(statuses)%25==0 or stopped: export()
        if stopped: break
    export()
    print('Requests:',c.n,'Statuses:',dict(Counter(s['collection_status'] for s in statuses)))
    if stopped: print('Stopped:',stopped); return 1
    return 0
if __name__=='__main__': raise SystemExit(main())
