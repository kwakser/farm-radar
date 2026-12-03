"""Count unique NCTs by start year, using status at extraction (not historical status)."""
import csv,json,re
from collections import defaultdict
STATUSES=('COMPLETED','RECRUITING','ACTIVE_NOT_RECRUITING','TERMINATED','WITHDRAWN','NOT_YET_RECRUITING','SUSPENDED','ENROLLING_BY_INVITATION','UNKNOWN')
HEADERS=['nct_total']+['nct_'+s.lower() for s in STATUSES]+[f'phase_{p}_{s.lower()}' for p in (1,2,3) for s in STATUSES]+['nct_status_missing','nct_status_conflict']
def build(path):
    trials=defaultdict(lambda:[set(),set()]); years={}
    with open(path,encoding='utf-8-sig',newline='') as f:
        for r in csv.DictReader(f):
            i,y,n=r['drug_id'],int(r['year']),r['nct_id']; key=i,n
            if key in years and years[key]!=y:raise ValueError(f'Conflicting year {key}')
            years[key]=y
            ph,st=trials[i,y,n];ph.update(re.findall(r'\bPHASE[123]\b',r.get('phases','')))
            sources=json.loads(r.get('source_rows') or '[]')
            for v in [r.get('status')]+[x.get('status') for x in sources]:
                if v and v.strip():st.add(v.strip().upper())
    counts=defaultdict(lambda:[0]*len(HEADERS))
    for (i,y,n),(ph,st) in trials.items():
        a=counts[i,y];a[0]+=1
        if len(st)!=1 or not st.issubset(STATUSES):
            a[-1 if len(st)>1 else -2]+=1;continue
        s=next(iter(st));j=STATUSES.index(s);a[1+j]+=1
        for p in ph:a[10+(int(p[-1])-1)*9+j]+=1
    return counts
