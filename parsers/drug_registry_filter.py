import argparse, csv, json
from pathlib import Path
from collections import Counter, defaultdict

ALLOWED = {'EARLY_PHASE1','PHASE1','PHASE2','PHASE3'}
def read(p):
    with p.open(encoding='utf-8-sig', newline='') as f: return list(csv.DictReader(f))
def write(p, rows, fields):
    with p.open('w', encoding='utf-8-sig', newline='') as f:
        w=csv.DictWriter(f, fieldnames=fields); w.writeheader(); w.writerows(rows)
def main():
    p=argparse.ArgumentParser(); p.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parent.parent/'data'); p.add_argument('--pubchem-only',action='store_true'); p.add_argument('--trials-file',type=Path); p.add_argument('--exclude-female',action='store_true'); p.add_argument('--legacy-female-text',action='store_true'); p.add_argument('--all-phases',action='store_true'); a=p.parse_args(); d=a.data_dir
    candidates=sorted(d.glob('clinical_trials_[0-9]*.json'))+sorted(d.glob('prostate_trials_[0-9]*.json'))
    if a.trials_file is None and len(candidates)!=1: p.error('Specify --trials-file: expected exactly one trials JSON')
    trials_file=a.trials_file or candidates[0]
    reg=read(d/'drug_registry_unique.csv'); links=read(d/'drug_trial_links_unique.csv'); trials=json.loads(trials_file.read_text(encoding='utf-8-sig'))
    index={s['protocolSection']['identificationModule']['nctId']:s['protocolSection'] for s in trials}; ids={r['drug_id'] for r in reg}
    if len(ids)!=len(reg) or any(l['drug_id'] not in ids or l['nct_id'] not in index for l in links): raise ValueError('Invalid registry or missing NCT')
    counts=Counter(); good=defaultdict(list)
    for l in links:
        s=index[l['nct_id']]; phases=set(s.get('designModule',{}).get('phases',[])); sex=s.get('eligibilityModule',{}).get('sex','').upper()
        if not a.all_phases and (not phases or not phases<=ALLOWED): counts['phase_excluded_links']+=1; continue
        if (a.exclude_female and sex=='FEMALE') or (a.legacy_female_text and any('female' in v.casefold() for v in l.values())): counts['female_excluded_links']+=1; continue
        good[l['drug_id']].append(dict(l,phases=';'.join(sorted(phases))))
    kept=[]; rejected=[]; outlinks=[]
    for r in reg:
        i=r['drug_id']; name=r['drug_name'].strip(); cid=r['pubchem_cid'].strip(); reason=''
        if a.legacy_female_text and any('female' in v.casefold() for v in r.values()): reason='female_in_registry_row'
        elif not name: reason='empty_name'
        elif not good[i]: reason='no_eligible_trials'
        elif a.pubchem_only and not cid.isdecimal(): reason='no_pubchem_cid'
        if reason: rejected.append(dict(r,reason=reason)); counts[reason]+=1; continue
        dates=sorted(l['start_date'] for l in good[i] if l['start_date']); kept.append(dict(r,study_count=len({l['nct_id'] for l in good[i]}),first_trial_date=dates[0] if dates else '',last_trial_date=dates[-1] if dates else '')); outlinks.extend(good[i])
    kept.sort(key=lambda r:(r['drug_name'].casefold(),int(r['drug_id'])))
    suffix='_pubchem' if a.pubchem_only else ''
    write(d/f'drug_registry_filtered{suffix}.csv',kept,list(reg[0])); write(d/f'drug_names_filtered{suffix}.csv',[{k:r[k] for k in ('drug_id','drug_name')} for r in kept],['drug_id','drug_name']); write(d/f'drug_trial_links_filtered{suffix}.csv',outlinks,list(links[0])+['phases']); write(d/f'drug_filter_excluded{suffix}.csv',rejected,list(reg[0])+['reason'])
    print('Input:',len(reg),'Kept:',len(kept),'Excluded:',len(rejected),'Links:',len(outlinks),'NCT:',len({l['nct_id'] for l in outlinks}),'With CID:',sum(r['pubchem_cid'].isdecimal() for r in kept)); print(dict(counts)); print('Sex field present:',sum('sex' in s.get('eligibilityModule',{}) for s in index.values()))
if __name__=='__main__': main()
