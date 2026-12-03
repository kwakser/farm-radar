"""GEOTAR registration snapshot collector. Use online only with permission."""
import argparse, csv, json, time, unicodedata, os
from pathlib import Path
from datetime import date, datetime, timezone
from collections import Counter
import requests
BASE='https://www.lsgeotar.ru'
def norm(s): return ' '.join(unicodedata.normalize('NFKC',str(s or '')).casefold().split())
def now(): return datetime.now(timezone.utc).isoformat()
def atomic(path, writer):
    tmp=path.with_suffix(path.suffix+'.tmp')
    with tmp.open('w',encoding='utf-8-sig' if path.suffix=='.csv' else 'utf-8',newline='') as f: writer(f)
    for attempt in range(12):
        try:
            os.replace(tmp,path)
            return
        except PermissionError:
            if attempt == 11:
                raise PermissionError(f"Cannot replace {path}; close readers. New data retained in {tmp}")
            time.sleep(min(0.25 * 2**attempt, 5))
def save(path,obj): atomic(path,lambda f:json.dump(obj,f,ensure_ascii=False,indent=2))
def table(path,rows,fields):
    def write(f):
        w=csv.DictWriter(f,fieldnames=fields,extrasaction='ignore'); w.writeheader(); w.writerows(rows)
    atomic(path,write)
def decode(raw, search_only=False):
    a=json.loads(raw); memo={}; active=set()
    if not isinstance(a,list): raise ValueError('Unexpected Remix format')
    def ref(i):
        if i is None or type(i) is bool: return i
        if type(i)!=int: raise ValueError('Invalid reference')
        if i==-5: return None
        if i<0 or i>=len(a) or i in active: raise ValueError('Unsupported reference')
        if i in memo: return memo[i]
        active.add(i); v=a[i]
        if isinstance(v,dict): v={ref(int(k[1:])):ref(x) for k,x in v.items() if k.startswith('_')}
        elif isinstance(v,list): v=[ref(x) for x in v]
        active.remove(i); memo[i]=v; return v
    if search_only:
        # Decode only the search branch, not unrelated app configuration.
        if not isinstance(a[0],dict): raise ValueError('Unexpected root')
        keys=[v for k,v in a[0].items() if k.startswith('_') and ref(int(k[1:]))=='searchResultsInn']
        if len(keys)!=1: raise ValueError('Missing INN search branch')
        return {'searchResultsInn':ref(keys[0])}
    return ref(0)
class SearchRedirect(ValueError): pass

def redirect_target(raw):
    a=json.loads(raw)
    if isinstance(a,list) and a and isinstance(a[0],list) and a[0][0]=='SingleFetchRedirect':
        i=a[0][1]; obj=a[i]
        fields={a[int(k[1:])]:a[v] for k,v in obj.items() if k.startswith('_') and type(v)==int and 0<=v<len(a)}
        target=fields.get('redirect')
        if isinstance(target,str) and target.startswith('/search/results/'):
            return target
        raise ValueError('Unexpected redirect target')
    return None

def search_items(raw):
    target=redirect_target(raw)
    if target: raise SearchRedirect(target)

    d=decode(raw, search_only=True)['searchResultsInn']['data']; result=d[0] if isinstance(d,list) else d
    items=result['items']; total=result['total']
    if type(total)!=int or total!=len(items): raise ValueError('INN search incomplete; manual review required')
    return items
class Client:
    def __init__(self,path,args):
        self.path=path; self.a=args; self.cache=json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}; self.s=requests.Session(); self.n=0
    def get(self,kind,payload):
        key=json.dumps([kind,payload],ensure_ascii=False,sort_keys=True)
        if key in self.cache and (not self.a.refresh or self.a.offline): return self.cache[key]['body']
        if kind=='inn' and not self.a.refresh:
            import hashlib
            failed=self.path.parent/'geotar_failed_responses'/(hashlib.sha256(key.encode()).hexdigest()+'.json')
            if failed.exists():
                entry=json.loads(failed.read_text(encoding='utf-8-sig'))
                if entry.get('request')==payload and redirect_target(entry['body']): return entry['body']
        if self.a.offline: raise RuntimeError('offline_cache_miss')
        if self.n>=self.a.max_requests: raise RuntimeError('request_budget_exhausted')
        time.sleep(self.a.delay); self.n+=1
        if kind=='inn': r=self.s.get(BASE+'/search/results/inn.data',params=payload,timeout=40)
        else: r=self.s.post(BASE+'/api/search/drugs',json=payload,timeout=40)
        r.raise_for_status(); body=r.text if kind=='inn' else r.json()
        if kind=='inn':
            try: search_items(body)
            except SearchRedirect: pass
            except Exception:
                import hashlib
                folder=self.path.parent/'geotar_failed_responses'; folder.mkdir(exist_ok=True)
                save(folder/(hashlib.sha256(key.encode()).hexdigest()+'.json'),{'request':payload,'body':body,'collected_at_utc':now()})
                raise
        else:
            if not isinstance(body.get('items'),list) or type(body.get('total'))!=int: raise ValueError('Unexpected product response')
        self.cache[key]={'body':body,'collected_at_utc':now()}; save(self.path,self.cache); return body
    def products(self,inn):
        out=[]; ids=set(); total=None; page=0
        while True:
            d=self.get('drugs',{'page':page,'pageSize':25,'query':'','filters':[{'type':'drugINNAtomic','values':[inn]}]})
            if total is None: total=d['total']
            if total!=d['total'] or total<0: raise ValueError('Changing total')
            for i in d['items']:
                if not i.get('id') or i['id'] in ids: raise ValueError('Duplicate product ID')
                if not any(c.get('id')==inn for c in i.get('components',[])): raise ValueError('Component mismatch')
                ids.add(i['id']); out.append(i)
            if len(out)==total: return out
            if len(out)>total or not d['items']: raise ValueError('Incomplete pagination')
            page+=1

def events_for(row,inn,items):
    events={}; issues=[]
    for i in items:
        number=i.get('regNumber'); dt=i.get('regDate'); rd=i.get('reRegDate')
        if not number or not dt:
            issues.append('Missing registration number/date: '+str(i.get('id'))); continue
        for v in (dt,rd,i.get('expDate')):
            if v:
                try: date.fromisoformat(v)
                except (ValueError,TypeError): issues.append('Invalid date: '+str(i.get('id'))); break
        else: v=None
        if v is not None: continue
        e={'drug_id':row['drug_id'],'drug_name':row['drug_name'],'geotar_inn_id':inn['id'],'inn_ru':inn.get('name'),'geotar_product_id':i['id'],'trade_name':i.get('name'),'registration_number':number,'registration_date':dt,'reregistration_date':rd,'expiration_date':i.get('expDate'),'registration_status':(i.get('regStatus') or {}).get('name'),'drug_type':i.get('tnType'),'registration_holder':(i.get('holder') or {}).get('name'),'manufacturers':json.dumps(i.get('manufacturers',[]),ensure_ascii=False),'active_ingredients':json.dumps(i.get('components',[]),ensure_ascii=False)}
        k=norm(number).replace(' ','')
        if k in events:
            old=events[k]
            if any(old[f]!=e[f] for f in ('registration_date','reregistration_date','registration_status','expiration_date')): issues.append('Conflicting duplicate RU: '+number); events[k]=min((old,e),key=lambda x:x['registration_date'])
            continue
        events[k]=e
    return list(events.values()),issues

def main():
    p=argparse.ArgumentParser(description=__doc__); p.add_argument('--inn-map',type=Path); p.add_argument('--data-dir',type=Path,default=Path('data')); p.add_argument('--cache-dir',type=Path); p.add_argument('--output-dir',type=Path); p.add_argument('--start',type=int,default=2010); p.add_argument('--end',type=int,default=2025); p.add_argument('--name',action='append'); p.add_argument('--limit',type=int); p.add_argument('--delay',type=float,default=2); p.add_argument('--max-requests',type=int,default=30); p.add_argument('--offline',action='store_true'); p.add_argument('--refresh',action='store_true'); p.add_argument('--authorized',action='store_true',help='Confirm permission for automated access'); a=p.parse_args()
    if not a.offline and not a.authorized: p.error('Online access requires --authorized after obtaining permission')
    if a.start>a.end or a.delay<1 or a.max_requests<1 or (a.limit is not None and a.limit<1): p.error('Invalid range, delay or limit')
    d=a.data_dir; out=a.output_dir or d; cache=a.cache_dir or d; out.mkdir(parents=True,exist_ok=True); cache.mkdir(parents=True,exist_ok=True)
    if (a.name or a.limit) and out.resolve()==d.resolve(): p.error('Use separate --output-dir for tests')
    with (d/'drug_registry_filtered_pubchem.csv').open(encoding='utf-8-sig',newline='') as f: rows=list(csv.DictReader(f))
    if a.name:
        names={norm(n) for n in a.name}; rows=[r for r in rows if norm(r['drug_name']) in names]; print('Names absent from registry:',names-{norm(r['drug_name']) for r in rows})
    if a.limit: rows=rows[:a.limit]
    if not rows: p.error('No selected molecules')
    if len({r['drug_id'] for r in rows})!=len(rows): p.error('Duplicate drug_id')
    mapping={}
    if a.inn_map:
        with a.inn_map.open(encoding='utf-8-sig',newline='') as f:
            mapping={(r['drug_id'],norm(r['drug_name'])):r for r in csv.DictReader(f) if r.get('inn_ru')}
    c=Client(cache/'geotar_cache.json',a); statuses=[]; events=[]; dynamics=[]; review=[]; stopped=False
    sf=['drug_id','drug_name','geotar_inn_id','inn_ru','collection_status','ru_registration_total','ru_first_registration_date','ru_active_registration_count','error']
    ef=['drug_id','drug_name','geotar_inn_id','inn_ru','geotar_product_id','trade_name','registration_number','registration_date','reregistration_date','expiration_date','registration_status','drug_type','registration_holder','manufacturers','active_ingredients']
    df=['drug_id','drug_name','year','ru_registration_count','ru_reregistration_count','collection_status']
    def export():
        table(out/'geotar_status.csv',statuses,sf); table(out/'geotar_events.csv',events,ef); table(out/f'geotar_dynamics_{a.start}_{a.end}.csv',dynamics,df); table(out/'geotar_review.csv',review,sf); save(out/'geotar_progress.json',{'updated_at_utc':now(),'processed':len(statuses),'selected':len(rows),'requests':c.n,'statuses':dict(Counter(s['collection_status'] for s in statuses))})
    for r in rows:
        s={k:r[k] for k in ('drug_id','drug_name')}; es=[]; status='pending'
        try:
            if stopped: raise RuntimeError('pending_after_stop')
            alias_used=False; q=r['drug_name']; redirects=[]; incomplete=[]
            def lookup(query):
                try: return search_items(c.get('inn',{'query':query,'category':'all'}))
                except SearchRedirect as exc: redirects.append(str(exc)); return []
                except ValueError as exc:
                    if str(exc)!='INN search incomplete; manual review required': raise
                    incomplete.append(query); return []
            items=lookup(q); exact=[i for i in items if i.get('type')=='DrugINN' and norm(q) in (norm(i.get('internationalName')),norm(i.get('name')))]
            if not exact:
                mapped=mapping.get((r['drug_id'],norm(q)),{}); alias=mapped.get('inn_ru'); alias_used=False
                if alias and norm(alias)!=norm(q):
                    items2=lookup(alias); exact=[i for i in items2 if i.get('type')=='DrugINN' and norm(alias) in (norm(i.get('internationalName')),norm(i.get('name')))]; items=items+items2; alias_used=bool(exact) and mapped.get('mapping_status') not in ('source_matched','observed_in_test','curated_equivalent')
            exact=list({i['id']:i for i in exact}.values())
            if len(exact)!=1:
                status='ambiguous_match' if len(exact)>1 else 'no_exact_match' if items else 'not_found'; s['error']='No unique exact INN'
                if redirects or incomplete: status='review_required'; s['error']='; '.join(['Search redirected: '+x for x in redirects]+['Incomplete INN search: '+x for x in incomplete])
            else:
                inn=exact[0]; s.update(geotar_inn_id=inn['id'],inn_ru=inn.get('name')); es,issues=events_for(r,inn,c.products(inn['id'])); status='review_required' if alias_used else 'partial' if issues else 'complete'; s['error']='; '.join(issues+(['Unverified dictionary alias'] if alias_used else [])); s.update(ru_registration_total=sum(a.start<=int(e['registration_date'][:4])<=a.end for e in es),ru_first_registration_date=min((e['registration_date'] for e in es),default=''),ru_active_registration_count=sum(e['registration_status']=='Действующий' for e in es))
        except Exception as exc:
            s['error']=str(exc); status='review_required' if str(exc)=='INN search incomplete; manual review required' else 'pending' if str(exc) in ('pending_after_stop','request_budget_exhausted','offline_cache_miss') else 'api_error'; stopped=stopped or isinstance(exc,requests.RequestException) or str(exc)=='request_budget_exhausted'
        s['collection_status']=status; statuses.append(s); events.extend(es)
        if status!='complete': review.append(s)
        for y in range(a.start,a.end+1):
            dynamics.append({'drug_id':r['drug_id'],'drug_name':r['drug_name'],'year':y,'collection_status':status,'ru_registration_count':sum(e['registration_date'][:4]==str(y) for e in es) if status in ('complete','partial') else '', 'ru_reregistration_count':sum((e['reregistration_date'] or '')[:4]==str(y) for e in es) if status in ('complete','partial') else ''})
        print(r['drug_id'],r['drug_name'],status,len(es),s.get('error',''),flush=True)
        if len(statuses)%25==0: export()
    export()
    print('Requests:',c.n,'Statuses:',dict(Counter(s['collection_status'] for s in statuses)))
if __name__=='__main__': main()
