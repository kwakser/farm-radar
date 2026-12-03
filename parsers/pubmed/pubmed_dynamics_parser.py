#!/usr/bin/env python3
"""Annual PubMed counts; Python 3.10+, standard library only."""
import argparse
import csv
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import xml.etree.ElementTree as ET

URL = 'https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi'
METRICS = {'total': '', 'efficacy': 'efficacy', 'clinical_benefit': 'clinical benefit', 'psa_response': 'PSA response'}

def query(name, year, keyword, condition="prostate cancer"):
    if any(c in name+condition for c in '\"\n\r'):
        raise ValueError('Unsupported quote or newline in drug name')
    q = f'("{condition}"[Title/Abstract]) AND ("{name}"[Title/Abstract])'
    if keyword:
        q += f' AND ("{keyword}"[Title/Abstract])'
    return q + f' AND ("{year}/01/01"[dp] : "{year}/12/31"[dp])'

def parse_count(raw):
    root = ET.fromstring(raw)
    if root.tag != 'eSearchResult' or root.find('.//ERROR') is not None or root.find('ErrorList') is not None:
        raise ValueError('Unexpected ESearch response or query error')
    count = int(root.findtext('Count', ''))
    if count < 0:
        raise ValueError('Negative count')
    return count, ET.tostring(root.find('WarningList'), encoding='unicode') if root.find('WarningList') is not None else ''

def fetch(q, email, key, pause):
    params = dict(db='pubmed', term=q, retmode='xml', retmax=0, rettype='count', tool='RadarDrugMoleculeParser', email=email)
    if key:
        params['api_key'] = key
    for attempt in range(4):
        try:
            with urlopen(Request(URL, data=urlencode(params).encode(), headers={'User-Agent':'RadarDrugMoleculeParser/2.0'}), timeout=45) as r:
                count, warning = parse_count(r.read())
            return {'count':count, 'warning':warning, 'collected_at_utc':datetime.now(timezone.utc).isoformat()}
        except Exception as exc:
            if attempt == 3 or isinstance(exc, HTTPError) and exc.code not in (429,500,502,503,504):
                raise RuntimeError(f'ESearch failed: {type(exc).__name__} {getattr(exc,"code", "")}') from None
            time.sleep(max(2**attempt, float(exc.headers.get('Retry-After','0')) if isinstance(exc, HTTPError) and exc.headers.get('Retry-After','').isdigit() else 0))
        finally:
            time.sleep(pause)

def save_json(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
    tmp.replace(path)

def export(path, drugs, years, cache, condition):
    tmp = path.with_suffix('.tmp')
    with tmp.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['drug_id','drug_name','year',*METRICS,'status'])
        for d in drugs:
            for y in years:
                vals = [cache.get(query(d['drug_name'],y,k,condition),{}).get('count','') for k in METRICS.values()]
                n = sum(v != '' for v in vals)
                w.writerow([d['drug_id'],d['drug_name'],y,*vals,'complete' if n==4 else 'partial' if n else 'pending'])
    tmp.replace(path)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-dir',type=Path,default=Path('data'))
    p.add_argument('--name'); p.add_argument('--condition',default='prostate cancer'); p.add_argument('--fourth-keyword',default=None)
    p.add_argument('--start',type=int,default=2010)
    p.add_argument('--end',type=int,default=2025)
    p.add_argument('--max-requests',type=int,default=100)
    p.add_argument('--email',default=os.getenv('PUBMED_EMAIL'))
    p.add_argument('--pause',type=float,default=0.4)
    p.add_argument('--priority-only', action='store_true'); p.add_argument("--cache-dir",type=Path); p.add_argument("--offline",action="store_true"); a=p.parse_args()
    if (not a.email and not a.offline) or not 1900<=a.start<=a.end<=2100 or a.max_requests<1 or a.pause<0.4:
        p.error('Set PUBMED_EMAIL; valid years, positive budget and pause >= 0.4 required')
    condition=a.condition.strip().lower()
    if condition=='ischemic heart disease':
        if a.fourth_keyword and a.fourth_keyword.casefold()!='cardioprotection': p.error('IHD requires cardioprotection')
        METRICS.clear(); METRICS.update(total='', efficacy='efficacy', improved_perfusion='improved perfusion', cardioprotection='cardioprotection')
    elif condition!='prostate cancer':
        if not a.fourth_keyword: p.error('Specify --fourth-keyword for other conditions')
        METRICS.pop('psa_response'); METRICS['condition_response']=a.fourth_keyword
    with (a.data_dir/'drug_names_filtered_pubchem.csv').open(encoding='utf-8-sig',newline='') as f:
        drugs=list(csv.DictReader(f))
    if not drugs or not all(d.get('drug_id') and d.get('drug_name') for d in drugs):
        p.error('Input must contain drug_id and drug_name')
    if len({d['drug_id'] for d in drugs})!=len(drugs):
        p.error('Duplicate drug_id')
    years=range(a.start,a.end+1)
    selected=[d for d in drugs if not a.name or d['drug_name'].casefold()==a.name.casefold()]
    if a.priority_only:
        with (a.data_dir/'drug_names_priority.csv').open(encoding='utf-8-sig',newline='') as f:
            priority=list(csv.DictReader(f))
        registry={d['drug_id']:d['drug_name'] for d in drugs}
        if not priority or any(registry.get(d['drug_id'])!=d['drug_name'] for d in priority):
            p.error('Invalid priority list or registry mismatch')
        priority_ids={d['drug_id'] for d in priority}
        selected=[d for d in selected if d['drug_id'] in priority_ids]
    if not selected:
        p.error('Drug not found')
    cp=(a.cache_dir or a.data_dir)/'pubmed_counts_cache.json'
    cache=json.loads(cp.read_text(encoding='utf-8')) if cp.exists() else {}
    out=a.data_dir/f'pubmed_dynamics_{a.start}_{a.end}.csv'
    n=0
    if a.offline:
        export(out,drugs,years,cache,condition); return 0
    try:
        for d in selected:
            for y in years:
                vals=[]
                for k in METRICS.values():
                    q=query(d['drug_name'],y,k,condition)
                    if q not in cache:
                        if n>=a.max_requests:
                            print('Request budget reached; rerun to resume')
                            return 0
                        cache[q]=fetch(q,a.email,os.getenv('NCBI_API_KEY'),a.pause)
                        save_json(cp,cache)
                        n+=1
                    vals.append(cache[q]['count'])
                print(d['drug_id'],d['drug_name'],y,*vals,flush=True)
    except KeyboardInterrupt:
        print('Interrupted; cached results retained')
        return 130
    except Exception as exc:
        print(f'Stopped: {exc}')
        return 1
    finally:
        export(out,drugs,years,cache,condition)
        print(f'New successful queries: {n}; CSV: {out.resolve()}')
    return 0

if __name__=='__main__':
    raise SystemExit(main())
