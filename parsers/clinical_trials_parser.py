"""Build a disease-specific drug registry. Python 3.10+, requests."""
import argparse
import csv
import json
import re
import time
import unicodedata
from pathlib import Path
from datetime import date
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parent.parent
URL = 'https://clinicaltrials.gov/api/v2/studies'
FIELDS = ['drug_id', 'canonical_name', 'original_names', 'pubchem_cid', 'chembl_id', 'mesh_id', 'identity_status', 'first_trial_date', 'last_trial_date', 'study_count']
LINK_FIELDS = ['drug_id', 'canonical_name', 'nct_id', 'start_date', 'year', 'phases', 'status', 'intervention_type', 'original_name', 'arm_labels']

def normalize(name):
    # Conservative: do not merge salts, combinations, doses or aliases blindly.
    return ' '.join(unicodedata.normalize('NFKC', name).casefold().split())

def atomic_write(path, writer):
    tmp = path.with_suffix(path.suffix + '.tmp')
    with tmp.open('w', encoding='utf-8-sig' if path.suffix == '.csv' else 'utf-8', newline='') as f:
        writer(f)
    tmp.replace(path)

def write_csv(path, fields, rows):
    def write(f):
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader(); w.writerows(rows)
    atomic_write(path, write)

def fetch(page_size, condition, start_year, end_year):
    session = requests.Session()
    session.mount('https://', HTTPAdapter(max_retries=Retry(total=5, backoff_factor=1, status_forcelist=[429,500,502,503,504], allowed_methods=['GET'], respect_retry_after_header=True)))
    params = {'query.cond': condition, 'filter.advanced': f'AREA[StartDate]RANGE[01/01/{start_year}, 12/31/{end_year}]', 'pageSize': page_size, 'countTotal': 'true', 'format': 'json', 'fields': 'NCTId,BriefTitle,Condition,StartDate,StartDateType,OverallStatus,Phase,StudyType,InterventionType,InterventionName,InterventionOtherName,InterventionArmGroupLabel'}
    studies = {}; tokens = set(); page = 0
    while True:
        r = session.get(URL, params=params, timeout=(15,120)); r.raise_for_status()
        data = r.json(); page += 1
        for study in data['studies']:
            nct = study['protocolSection']['identificationModule']['nctId']
            studies[nct] = study
        print(f'Страница {page}: уникальных NCT {len(studies)} / {data.get("totalCount", "?")}', flush=True)
        token = data.get('nextPageToken')
        if not token: break
        if token in tokens: raise RuntimeError('Повтор page token')
        tokens.add(token); params['pageToken'] = token; time.sleep(.25)
    return list(studies.values())

def build(studies, previous, start_year, end_year):
    registry = {}; ids = set()
    for row in previous:
        key = normalize(row['canonical_name']); number = int(row['drug_id'])
        if not key or key in registry or number in ids: raise ValueError('Дубликат имени или ID в существующем реестре')
        registry[key] = dict(row); ids.add(number)
    next_id = max(ids, default=0)+1
    names = {}; links = {}; excluded = 0
    for study in studies:
        p = study['protocolSection']; nct = p['identificationModule']['nctId']
        status = p.get('statusModule', {}); start = status.get('startDateStruct', {}).get('date', '')
        if not re.fullmatch(r'\d{4}(?:-\d{2}(?:-\d{2})?)?', start) or not start_year <= int(start[:4]) <= end_year:
            excluded += 1; continue
        for intervention in p.get('armsInterventionsModule', {}).get('interventions', []):
            kind = intervention.get('type'); raw = intervention.get('name', '').strip()
            if kind not in {'DRUG','BIOLOGICAL'} or not raw: continue
            key = normalize(raw)
            item = names.setdefault(key, {'names': set(), 'dates': set(), 'ids': set()})
            item['names'].add(raw); item['dates'].add(start); item['ids'].add(nct)
            link = links.setdefault((key,nct,kind,raw), {'canonical_name':key,'nct_id':nct,'start_date':start,'year':start[:4],'phases':';'.join(p.get('designModule', {}).get('phases', [])), 'status':status.get('overallStatus',''), 'intervention_type':kind,'original_name':raw,'arm_labels':set()})
            link['arm_labels'].update(intervention.get('armGroupLabels', []))
    for key in sorted(names):
        item = names[key]
        if key not in registry:
            registry[key] = {'drug_id':next_id,'canonical_name':key,'pubchem_cid':'nun','chembl_id':'nun','mesh_id':'nun','identity_status':'pending'}; next_id += 1
        registry[key].update(original_names=json.dumps(sorted(item['names']),ensure_ascii=False),first_trial_date=min(item['dates']),last_trial_date=max(item['dates']),study_count=len(item['ids']))
    for key in registry.keys()-names.keys():
        registry[key].update(study_count=0,first_trial_date='',last_trial_date='')
    rows = []
    for (key,*_), link in links.items():
        rows.append(dict(link, drug_id=registry[key]['drug_id'], arm_labels=json.dumps(sorted(link['arm_labels']),ensure_ascii=False)))
    return sorted(registry.values(),key=lambda r:int(r['drug_id'])), sorted(rows,key=lambda r:(int(r['drug_id']),r['start_date'],r['nct_id'],r['original_name'])), excluded

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--condition', required=True)
    ap.add_argument('--start', type=int, required=True)
    ap.add_argument('--end', type=int, required=True)
    ap.add_argument('--output-dir', type=Path, required=True)
    ap.add_argument('--previous-registry', type=Path)
    ap.add_argument('--page-size',type=int,default=500,choices=range(1,1001),metavar='1-1000')
    ap.add_argument('--offline',action='store_true',help='Rebuild from previously saved JSON')
    args = ap.parse_args()
    if not args.condition.strip() or not 1900 <= args.start <= args.end <= 2100: ap.error('Invalid condition or year range')
    out=args.output_dir.resolve()
    if out == (ROOT/'data').resolve(): ap.error('Use a separate output directory')
    out.mkdir(parents=True,exist_ok=True)
    config = {'condition':args.condition,'start':args.start,'end':args.end}
    manifest=out/'clinical_trials_config.json'
    if manifest.exists():
        if json.loads(manifest.read_text(encoding='utf-8')) != config: ap.error('Output directory belongs to another query')
    elif any(out.iterdir()): ap.error('Use an empty output directory for the first run')
    source=out/f'clinical_trials_{args.start}_{args.end}.json'; reg=out/'drug_registry.csv'
    previous=[]
    seed = reg if reg.exists() else args.previous_registry
    if seed is not None:
        with seed.open(encoding='utf-8-sig',newline='') as f: previous=list(csv.DictReader(f))
    if args.offline:
        studies=json.loads(source.read_text(encoding='utf-8'))
    else:
        studies=fetch(args.page_size,args.condition,args.start,args.end)
    rows, links, excluded=build(studies,previous,args.start,args.end)
    if not studies or not links: raise RuntimeError('Нет исследований или лекарственных вмешательств; файлы не заменены')
    atomic_write(manifest,lambda f:json.dump(config,f,ensure_ascii=False,indent=2))
    if not args.offline: atomic_write(source,lambda f:json.dump(studies,f,ensure_ascii=False,indent=2))
    write_csv(reg,FIELDS,rows); write_csv(out/'drug_trial_links.csv',LINK_FIELDS,links)
    print(f'Исследований получено: {len(studies)}\nИсключено по дате: {excluded}\nИсследований с препаратами: {len({r["nct_id"] for r in links})}\nУникальных названий в текущей выборке: {sum(int(r["study_count"])>0 for r in rows)}\nСвязей название–исследование: {len(links)}\nРеестр: {reg}\nЭтап 1 выполнен. Внешние ID пока не проверены (pending).')

if __name__=='__main__': main()
