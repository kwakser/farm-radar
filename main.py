"""Radar pipeline. Run from any directory; data paths default to project/data."""
import argparse, csv, json, os, re, shutil, subprocess, sys
from pathlib import Path
from datetime import datetime
ROOT=Path(__file__).resolve().parent
HISTORY=('drug_registry.csv','drug_registry_verified_v2.csv','drug_registry_unique.csv','drug_id_mapping_final.csv')
def rows(p):
    with p.open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cache-dir',type=Path,default=ROOT/'data'); p.add_argument('--condition',required=True); p.add_argument('--start',type=int,required=True); p.add_argument('--end',type=int,required=True)
    p.add_argument('--data-root',type=Path,default=ROOT/'data'); p.add_argument('--previous-dir',type=Path)
    p.add_argument('--resume',action='store_true'); p.add_argument('--offline',action='store_true'); p.add_argument('--export-only',action='store_true')
    p.add_argument('--source',choices=['fda','pubmed','rospatent']); p.add_argument('--fourth-keyword'); p.add_argument('--max-requests',type=int,default=1000000); p.add_argument('--dry-run',action='store_true')
    a=p.parse_args(); condition=a.condition.strip(); slug=re.sub(r'[^a-z0-9]+','_',condition.lower()).strip('_')
    if not slug or not 1900<=a.start<=a.end<=2100 or a.max_requests<1: p.error('Invalid parameters')
    if a.source and a.export_only: p.error('Choose source or export-only')
    root=a.data_root.resolve(); cache=a.cache_dir.resolve(); d=root/slug/f'{a.start}_{a.end}'; prostate=condition.lower()=='prostate cancer'; years=['--start',str(a.start),'--end',str(a.end)]
    cfg={'condition':condition,'start':a.start,'end':a.end}; manifest=d/'clinical_trials_config.json'; raw=d/f'clinical_trials_{a.start}_{a.end}.json'
    keyword=a.fourth_keyword or ('cardioprotection' if condition.lower()=='ischemic heart disease' else None)
    if not prostate and not keyword and not a.export_only and a.source in (None,'pubmed'): p.error('Specify --fourth-keyword')
    if manifest.exists() and json.loads(manifest.read_text(encoding='utf-8-sig'))!=cfg: p.error('Existing dataset configuration differs')
    if (a.source or a.export_only) and not manifest.exists() and not a.dry_run: p.error('Dataset does not exist')
    keyword_file=d/'pipeline_pubmed_keyword.json'
    ihd=condition.lower()=='ischemic heart disease'
    if ihd and keyword.casefold()!='cardioprotection': p.error('IHD requires cardioprotection')
    if not ihd and keyword_file.exists() and not a.export_only and a.source in (None,'pubmed') and json.loads(keyword_file.read_text(encoding='utf-8'))!=keyword: p.error('PubMed keyword differs from previous pipeline run')
    log=ROOT/'logs'/f'{slug}_{a.start}_{a.end}_{datetime.now():%Y%m%d_%H%M%S}.log'
    def run(script,args):
        cmd=[sys.executable,'-u',str(ROOT/script),*map(str,args)]; print(subprocess.list2cmdline(cmd),flush=True)
        if a.dry_run:return True
        log.parent.mkdir(parents=True,exist_ok=True)
        with log.open('a',encoding='utf-8') as f:
            f.write('\n'+subprocess.list2cmdline(cmd)+'\n'); f.flush()
            proc=subprocess.Popen(cmd,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True,encoding='utf-8',errors='replace',env={**os.environ,'PYTHONIOENCODING':'utf-8'})
            try:
                for line in proc.stdout: print(line,end='',flush=True); f.write(line); f.flush()
                return proc.wait()==0
            except KeyboardInterrupt:
                proc.terminate(); proc.wait(); raise
    def required(script,args):
        if not run(script,args): raise RuntimeError('Stage failed: '+script)
    common=['--data-dir',d]; shared=common+['--cache-dir',cache]; off=['--offline'] if a.offline else []
    if not a.source and not a.export_only:
        if prostate and (a.start,a.end)==(2010,2026): p.error('Merged dataset: use merge_periods and --export-only')
        # Freeze the previous mapping before any stage rewrites the current registry.
        snap=root/'.pipeline_history'/slug/f'{a.start}_{a.end}'
        previous=a.previous_dir.resolve() if a.previous_dir else (root/'prostate_cancer/2010_2025' if prostate and all((root/'prostate_cancer/2010_2025'/x).exists() for x in HISTORY) else None)
        if all((d/x).exists() for x in HISTORY): previous=d
        if snap.exists():
            if not all((snap/x).exists() for x in HISTORY): raise RuntimeError('Incomplete history snapshot: '+str(snap))
            previous=snap
        elif previous and not a.dry_run:
            if not all((previous/x).exists() for x in HISTORY): raise RuntimeError('Incomplete previous registry')
            snap.mkdir(parents=True); [shutil.copy2(previous/x,snap/x) for x in HISTORY]; previous=snap
        seed=['--previous-registry',previous/HISTORY[0]] if previous else []
        if not (a.resume and raw.exists() and (d/'drug_registry.csv').exists() and (d/'drug_trial_links.csv').exists()):
            required('parsers/clinical_trials_parser.py',['--condition',condition,*years,'--output-dir',d,*seed,*off])
        if a.offline and not a.dry_run:
            verified=d/HISTORY[1]
            if not verified.exists() or any(r['identity_status'] in ('pending','api_error') for r in rows(verified)) or {(r['drug_id'],r['canonical_name']) for r in rows(verified)}!={(r['drug_id'],r['canonical_name']) for r in rows(d/HISTORY[0])}: raise RuntimeError('Offline identity requires complete existing verified registry')
        else:
            required('parsers/drug_identity_parser_v2.py',common+['--trials-file',raw,'--cache',cache/'identity_cache.json']+(['--previous-verified',previous/HISTORY[1]] if previous else []))
        required('parsers/drug_registry_builder.py',common+(['--previous-dir',previous] if previous else []))
        flags=['--exclude-female','--legacy-female-text'] if prostate else []
        for extra in (['--pubchem-only'],[]): required('parsers/drug_registry_filter.py',common+['--trials-file',raw]+flags+extra)
        if not a.dry_run and snap.exists(): shutil.rmtree(snap)
    failures=[]
    if not a.dry_run: cache.mkdir(parents=True,exist_ok=True)
    if not a.export_only and not a.dry_run and a.source in (None,'pubmed'):
        keyword_file.write_text(json.dumps(keyword,ensure_ascii=False),encoding='utf-8')
    if not a.export_only:
        sources={'fda':('parsers/fda_status_parser.py',shared+off),'pubmed':('parsers/pubmed/pubmed_dynamics_parser.py',shared+years+['--condition',condition,'--max-requests',a.max_requests]+(['--fourth-keyword',keyword] if keyword else [])+off),'rospatent':('parsers/rospatent_parser_v2.py',shared+years+['--max-requests',a.max_requests]+off)}
        for name,(script,args) in sources.items():
            if a.source and name!=a.source: continue
            if not run(script,args): failures.append(name)
    # Rebuild source exports from cache after a full run, avoiding stale rows from old selection.
    if not a.source and not a.export_only and not a.dry_run:
        for name,(script,args) in sources.items():
            if '--offline' not in args and not run(script,args+['--offline']): failures.append(name+' offline export')
    report=ROOT/'reports'/slug/f'Analytics1_{a.start}_{a.end}.xlsx'
    build=common+['--output',report]
    if prostate:
        hist=root/'prostate_cancer/2010_2025'; ru=hist/'ru_final_v6'
        if ru.is_dir(): build+=['--ru-dir',ru]
        if (a.start,a.end)==(2010,2026):
            for f in (hist/'prostate_trials_2010_2025.json',root/'prostate_cancer/2023_2026/clinical_trials_2023_2026.json'):
                if f.exists(): build+=['--trials-json',f]
    required('builders/excel_database_builder.py',build)
    if not a.dry_run:
        ids={r['drug_id'] for r in rows(d/'drug_registry_filtered_pubchem.csv')}; expected={(i,str(y)) for i in ids for y in range(a.start,a.end+1)}
        for name,file in [('pubmed',f'pubmed_dynamics_{a.start}_{a.end}.csv'),('rospatent',f'patent_dynamics_v2_{a.start}_{a.end}.csv')]:
            rr=rows(d/file) if (d/file).exists() else []; rr=[] if ihd and name=='pubmed' and rr and not {'improved_perfusion','cardioprotection'}.issubset(rr[0]) else rr; complete={(r['drug_id'],r['year']) for r in rr if r['status']=='complete'}&expected; print(name,len(complete),'/',len(expected));
            if complete!=expected: failures.append(name+' incomplete')
        rr=rows(d/'fda_status.csv') if (d/'fda_status.csv').exists() else []; complete={r['drug_id'] for r in rr if r['fda_status'] in ('approved','not_found','review_required')}&ids; print('FDA',len(complete),'/',len(ids))
        if complete!=ids: failures.append('FDA incomplete')
        print('Report:',report); print('Log:',log)
    if failures: print('Incomplete:',', '.join(dict.fromkeys(failures))); return 2
    return 0
if __name__=='__main__':
    try: sys.exit(main())
    except KeyboardInterrupt: sys.exit(130)
    except Exception as e: print('ERROR:',e,file=sys.stderr); sys.exit(1)
