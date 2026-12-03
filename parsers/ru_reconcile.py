"""Compare observed registration certificates; never sum the two sources."""
import argparse,csv,unicodedata
from pathlib import Path
from collections import defaultdict

def read(p):
    with p.open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
def key(s):
    return ''.join(unicodedata.normalize('NFKC',s).casefold().translate(str.maketrans({'p':'р','n':'н','c':'с'})).split())
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--geotar-dir',type=Path,required=True);p.add_argument('--brandquad-dir',type=Path,required=True);p.add_argument('--output',type=Path,required=True);a=p.parse_args()
    sources=[]; statuses=[]
    for folder,prefix in [(a.geotar_dir,'geotar'),(a.brandquad_dir,'brandquad')]:
        d=defaultdict(list)
        for r in read(folder/(prefix+'_events.csv')):
            if r['registration_number']: d[(r['drug_id'],key(r['registration_number']))].append(r)
        sources.append(d);statuses.append({r['drug_id']:r['collection_status'] for r in read(folder/(prefix+'_status.csv'))})
    fields=['drug_id','drug_name','normalized_ru','geotar_ru','brandquad_ru','geotar_dates','brandquad_dates','brandquad_type','geotar_status','brandquad_status','comparison']
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with a.output.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for k in sorted(set(sources[0])|set(sources[1])):
            g,b=[d.get(k,[]) for d in sources]; vals=lambda rows,col:'; '.join(sorted({r.get(col,'') for r in rows}))
            gd,bd=vals(g,'registration_date'),vals(b,'registration_date'); gs,bs=[d.get(k[0],'missing') for d in statuses]
            comparison='geotar_only' if not b else 'brandquad_only' if not g else 'date_match' if gd==bd and gd else 'date_difference'
            w.writerow(dict(drug_id=k[0],drug_name=(g or b)[0]['drug_name'],normalized_ru=k[1],geotar_ru=vals(g,'registration_number'),brandquad_ru=vals(b,'registration_number'),geotar_dates=gd,brandquad_dates=bd,brandquad_type=vals(b,'certificate_type'),geotar_status=gs,brandquad_status=bs,comparison=comparison))
if __name__=='__main__':main()
