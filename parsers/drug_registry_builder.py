"""Offline incremental registry builder; preserves historical IDs and search names."""
import argparse, csv, json
from collections import defaultdict, Counter
from pathlib import Path

def read(p):
    with p.open(encoding='utf-8-sig', newline='') as f: return list(csv.DictReader(f))
def write(p, rows, fields):
    t=p.with_suffix('.tmp')
    with t.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)
    t.replace(p)
def index(rows,key):
    d={r[key]:r for r in rows}
    if len(d)!=len(rows): raise ValueError('Duplicate '+key)
    return d

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--data-dir',type=Path,required=True)
    p.add_argument('--previous-dir',type=Path)
    p.add_argument('--output-dir',type=Path)
    a=p.parse_args(); d=a.data_dir; old=a.previous_dir; out=a.output_dir or d
    if old and out.resolve()==old.resolve(): raise ValueError('Refusing to overwrite historical data')
    rows=index(read(d/'drug_registry_verified_v2.csv'),'drug_id')
    prior=index(read(old/'drug_registry_unique.csv'),'drug_id') if old else {}
    prevmap=index(read(old/'drug_id_mapping_final.csv'),'source_id') if old else {}
    oldverified=index(read(old/'drug_registry_verified_v2.csv'),'drug_id') if old else {}
    if set(prevmap)!=set(oldverified) or not set(prevmap)<=set(rows): raise ValueError('Historical source IDs missing')
    for i,r in oldverified.items():
        if any(r[k]!=rows[i][k] for k in ('canonical_name','pubchem_cid','identity_status')): raise ValueError('Historical identity changed: '+i)
    if any(r['identity_status'] in ('pending','api_error') for r in rows.values()): raise ValueError('Incomplete identification')
    vmap=index(read(d/'drug_id_mapping_v2.csv'),'original_drug_id')
    if set(vmap)!=set(rows) or any(i!=r['verified_drug_id'] for i,r in vmap.items()): raise ValueError('Unexpected V2 mapping')
    cidmap={r['pubchem_cid']:i for i,r in prior.items() if r['pubchem_cid'].isdigit()}
    if len(cidmap)!=sum(r['pubchem_cid'].isdigit() for r in prior.values()): raise ValueError('Duplicate historical CID')
    mapping={i:r['drug_id'] for i,r in prevmap.items() if r['status']!='excluded'}
    if not set(mapping.values())<=set(prior): raise ValueError('Invalid historical mapping')
    groups=defaultdict(list); newgroups=0
    for i in sorted(rows,key=int):
        r=rows[i]
        if i not in prevmap and r['identity_status']!='not_a_drug':
            c=r['pubchem_cid'] if r['identity_status']=='matched' and r['pubchem_cid'].isdigit() else None
            target=cidmap.get(c) if c else None
            if target is None:
                target=i; newgroups+=1
                if c: cidmap[c]=i
            mapping[i]=target
        if i in mapping: groups[mapping[i]].append(i)
    pairs=defaultdict(list)
    for l in read(d/'drug_trial_links_verified_v2.csv'):
        i=l['drug_id']
        if i not in rows: raise ValueError('Orphan link '+i)
        if i in mapping: pairs[mapping[i],l['nct_id']].append(l)
    stats=defaultdict(list); links=[]
    for (i,nct),ls in sorted(pairs.items(),key=lambda x:(int(x[0][0]),x[0][1])):
        dates={l['start_date'] for l in ls if l['start_date']}
        if len(dates)>1: raise ValueError('Conflicting dates '+nct)
        date=next(iter(dates),''); stats[i].append(date)
        links.append(dict(drug_id=i,nct_id=nct,start_date=date,year=date[:4],source_ids=';'.join(sorted({l['drug_id'] for l in ls},key=int)),source_rows=json.dumps(ls,ensure_ascii=False)))
    registry=[]; report=[]; review=[]
    for i,ids in sorted(groups.items(),key=lambda x:int(x[0])):
        r=rows[i]; c=r['pubchem_cid'] if r['identity_status']=='matched' and r['pubchem_cid'].isdigit() else 'nun'
        name=r['candidate_name'] or r['canonical_name']
        base=prior.get(i,dict(drug_id=i,drug_name=name,search_query=name,pubchem_cid=c,identity_status='matched' if c!='nun' else 'needs_review')).copy()
        aliases={s for j in ids for s in json.loads(rows[j]['original_names'])}
        if i in prior: aliases.update(json.loads(prior[i]['original_names']))
        dates=sorted(x for x in stats[i] if x)
        base.update(source_ids=';'.join(ids),original_names=json.dumps(sorted(aliases),ensure_ascii=False),study_count=len(stats[i]),first_trial_date=dates[0] if dates else '',last_trial_date=dates[-1] if dates else '')
        registry.append(base)
        if len(ids)>1: report.append(dict(drug_id=i,drug_name=base['drug_name'],source_ids=';'.join(ids),reason='historical_mapping_or_same_cid'))
        for j in ids:
            if base['pubchem_cid']=='nun': review.append(dict(drug_id=j,original_name=rows[j]['canonical_name'],normalized_name=rows[j]['candidate_name'],identity_status=rows[j]['identity_status'],possible_cids='',reason='no_confirmed_cid'))
    assert all(mapping.get(i,'')==r['drug_id'] for i,r in prevmap.items())
    assert sum(r['study_count'] for r in registry)==len(links)
    out.mkdir(parents=True,exist_ok=True)
    write(out/'drug_registry_unique.csv',registry,['drug_id','drug_name','search_query','pubchem_cid','source_ids','original_names','identity_status','study_count','first_trial_date','last_trial_date'])
    write(out/'drug_trial_links_unique.csv',links,['drug_id','nct_id','start_date','year','source_ids','source_rows'])
    write(out/'drug_id_mapping_final.csv',[dict(source_id=i,drug_id=mapping.get(i,''),status='retained' if i in mapping else 'excluded') for i in sorted(rows,key=int)],['source_id','drug_id','status'])
    write(out/'drug_merge_report.csv',report,['drug_id','drug_name','source_ids','reason'])
    write(out/'drug_identity_unresolved.csv',review,['drug_id','original_name','normalized_name','identity_status','possible_cids','reason'])
    print('Input:',len(rows),'Unique:',len(registry),'New groups:',newgroups,'CID groups:',len(cidmap),'Active groups:',sum(bool(r['study_count']) for r in registry),'Unique drug-NCT pairs:',len(links),'Historical mappings preserved:',len(prevmap))
if __name__=='__main__': main()
