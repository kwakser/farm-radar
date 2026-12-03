"""Conservative ChEMBL identity lookup; Python 3.10+, standard library."""
import argparse, csv, hashlib, json, os, time
from pathlib import Path
from collections import Counter
from urllib.request import urlopen, Request
from urllib.parse import urlencode

BASE = 'https://www.ebi.ac.uk/chembl/api/data/'
EXTRA = ['chembl_id','chembl_status','chembl_pref_name','chembl_molecule_type','chembl_first_approval','chembl_evidence','chembl_candidates']

def norm(s):
    return ' '.join((s or '').casefold().split())

def atomic(path, write):
    tmp = path.with_suffix(path.suffix + '.tmp')
    with tmp.open('w', encoding='utf-8-sig', newline='') as f:
        write(f)
    for i in range(6):
        try:
            os.replace(tmp, path); return
        except PermissionError:
            if i == 5: raise
            time.sleep(2 ** i)

def read(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))

class API:
    def __init__(self, path):
        self.path = path
        self.cache = json.loads(path.read_text(encoding='utf-8-sig')) if path.exists() else {}
    def get(self, params):
        key = urlencode(params)
        if key in self.cache: return self.cache[key]
        for i in range(4):
            try:
                time.sleep(.3)
                with urlopen(Request(BASE+'molecule.json?'+key, headers={'Accept':'application/json','User-Agent':'farm-radar/1.0'}), timeout=45) as f:
                    data = json.load(f)
                if not isinstance(data.get('molecules'), list) or 'page_meta' not in data: raise ValueError('Invalid API response')
                self.cache[key] = data
                atomic(self.path, lambda f: json.dump(self.cache,f,ensure_ascii=False))
                return data
            except (OSError, ValueError) as e:
                if i == 3: raise
                time.sleep(2**i)
    def search(self, name):
        found = {}
        for field in ('pref_name__iexact','molecule_synonyms__molecule_synonym__iexact'):
            offset = 0
            while True:
                data = self.get({field:name,'limit':100,'offset':offset})
                for m in data['molecules']:
                    aliases = [m.get('pref_name')] + [s.get('molecule_synonym') for s in (m.get('molecule_synonyms') or [])]
                    if norm(name) in {norm(a) for a in aliases} and m.get('molecule_chembl_id'):
                        found[m['molecule_chembl_id']] = m
                if not data['page_meta'].get('next'): break
                offset += 100
                if offset >= 1000: raise ValueError('Too many search results')
        return found

def resolve(row, api):
    out = dict.fromkeys(EXTRA,''); out['chembl_id']='nun'
    if norm(row['pubchem_cid']) not in ('','nun'):
        out['chembl_status']='skipped_pubchem'; return out
    name = row['drug_name'].strip()
    if not name:
        out['chembl_status']='unresolved_name'; return out
    try:
        originals = json.loads(row['original_names'])
        if not isinstance(originals,list): raise ValueError('Invalid original_names')
        # Only exact matches to the registry name; original names are used as corroboration.
        hits = api.search(name)
        out['chembl_candidates']=';'.join(sorted(hits))
        if len(hits)>1: out['chembl_status']='ambiguous'; return out
        if not hits: out['chembl_status']='not_found'; return out
        cid,m = next(iter(hits.items()))
        aliases = {norm(m.get('pref_name'))} | {norm(s.get('molecule_synonym')) for s in (m.get('molecule_synonyms') or [])}
        corroborated = any(norm(s) in aliases for s in originals if isinstance(s,str))
        out.update(chembl_status='matched' if corroborated else 'review_candidate',chembl_pref_name=m.get('pref_name') or '',chembl_molecule_type=m.get('molecule_type') or '',chembl_first_approval=str(m.get('first_approval') or ''),chembl_evidence=json.dumps({'query':name,'original_exact':corroborated},ensure_ascii=False))
        if corroborated: out['chembl_id']=cid
    except (OSError,ValueError,KeyError,TypeError) as e:
        out['chembl_status']='api_error'; out['chembl_evidence']=str(e)
    return out

def main():
    p=argparse.ArgumentParser(); p.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parent.parent/'data'); p.add_argument('--limit',type=int); a=p.parse_args()
    if a.limit is not None and a.limit<1: p.error('--limit must be positive')
    d=a.data_dir; source=d/'drug_registry_unique.csv'; output=d/'drug_registry_enriched.csv'; state=d/'chembl_progress.json'
    rows=read(source)
    if not rows or not {'drug_id','drug_name','pubchem_cid','original_names'} <= rows[0].keys(): raise ValueError('Unexpected input schema')
    if len({r['drug_id'] for r in rows})!=len(rows): raise ValueError('Duplicate drug_id')
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    saved=json.loads(state.read_text(encoding='utf-8-sig')) if state.exists() else {'input_sha256':digest,'results':{}}
    if saved['input_sha256']!=digest: raise ValueError('Input changed; archive chembl_progress.json before restarting')
    results=saved['results']; api=API(d/'chembl_cache.json'); count=0
    for r in rows:
        k=r['drug_id']
        if k in results and results[k]['chembl_status']!='api_error': continue
        if norm(r['pubchem_cid']) not in ('','nun'):
            results[k]=resolve(r,api); continue
        if a.limit is not None and count>=a.limit: continue
        results[k]=resolve(r,api); count+=1
        print(k,r['drug_name'],results[k]['chembl_status'],results[k]['chembl_id'],flush=True)
        atomic(state,lambda f:json.dump(saved,f,ensure_ascii=False))
    atomic(state,lambda f:json.dump(saved,f,ensure_ascii=False))
    fields=list(rows[0])+EXTRA
    enriched=[dict(r,**results.get(r['drug_id'],dict.fromkeys(EXTRA,'')|{'chembl_id':'nun','chembl_status':'pending'})) for r in rows]
    def export(path, data):
        def write(f):
            w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(data)
        atomic(path,write)
    export(output,enriched)
    export(d/'chembl_identity_review.csv',[r for r in enriched if r['chembl_status'] not in ('matched','skipped_pubchem')])
    print('Statuses:',dict(Counter(r['chembl_status'] for r in enriched))); print('Newly processed:',count); print('Output:',output)

if __name__=='__main__': main()
