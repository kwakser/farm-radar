import argparse, csv
from pathlib import Path
from collections import defaultdict, Counter
from datetime import date

def read(p):
    with p.open(encoding='utf-8-sig', newline='') as f: return list(csv.DictReader(f))
def write(p, rows, fields):
    tmp=p.with_suffix('.tmp')
    with tmp.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields); w.writeheader(); w.writerows(rows)
    tmp.replace(p)
def main():
    p=argparse.ArgumentParser(); p.add_argument('--data-dir',type=Path,default=Path(__file__).resolve().parent.parent/'data'); a=p.parse_args(); d=a.data_dir
    reg=read(d/'drug_registry_filtered_pubchem.csv'); fda=read(d/'fda_status.csv'); links=read(d/'drug_trial_links_filtered_pubchem.csv')
    ids={r['drug_id'] for r in reg}; fm={r['drug_id']:r for r in fda}
    if len(ids)!=len(reg) or len(fm)!=len(fda) or set(fm)!=ids: raise ValueError('Registry/FDA ID mismatch or duplicates')
    groups=defaultdict(set); prev=defaultdict(set); recent=defaultdict(set)
    for r in links:
        i,n,y=r['drug_id'],r['nct_id'],int(r['year'])
        if i not in ids or not n: raise ValueError('Invalid trial link')
        if 2010<=y<=2025: groups[i].add(n)
        if 2020<=y<=2022: prev[i].add(n)
        if 2023<=y<=2025: recent[i].add(n)
    report=[]; counts=Counter()
    for r in reg:
        i=r['drug_id']; f=fm[i]; dt=f['fda_first_approval_date']; status=f['fda_status']
        ap=status=='approved' and bool(dt) and date.fromisoformat(dt)<=date(2025,12,31)
        n,b,c=map(len,(groups[i],prev[i],recent[i])); many=n>=10; growth=c>=3 and c>b
        reasons=[k for k,v in [('fda_ap',ap),('nct_ge_10',many),('growth',growth)] if v]; counts.update(reasons)
        report.append(dict(drug_id=i,drug_name=r['drug_name'],fda_status=status,fda_first_approval_date=dt,nct_count=n,nct_2020_2022=b,nct_2023_2025=c,priority=int(bool(reasons)),reasons=';'.join(reasons)))
    fields=['drug_id','drug_name']; selected=[{k:r[k] for k in fields} for r in report if r['priority']]; deferred=[{k:r[k] for k in fields} for r in report if not r['priority']]
    write(d/'drug_names_priority.csv',selected,fields); write(d/'drug_names_deferred.csv',deferred,fields); write(d/'drug_priority_report.csv',report,list(report[0])); print('Total:',len(reg),'Priority:',len(selected),'Deferred:',len(deferred),'Criteria:',dict(counts))
if __name__=='__main__': main()
