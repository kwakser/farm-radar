"""Offline conservative audit of V5/V6 exports; never changes source files."""
import argparse,csv,json,unicodedata,re
from pathlib import Path
from collections import Counter

def read(p):
    with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def write(p,rows,fields):
    with p.open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader();w.writerows(rows)
def key(r):return r['drug_id'],re.sub(r'\s+','',unicodedata.normalize('NFKC',r['registration_number']).casefold()).translate(str.maketrans({'n':'н','p':'р'}))
def unique(rows,k):
    d={k(r):r for r in rows}
    if len(d)!=len(rows):raise ValueError('Duplicate key')
    return d

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--geotar-dir',type=Path,required=True);p.add_argument('--brandquad-dir',type=Path,required=True);p.add_argument('--output-dir',type=Path,required=True);p.add_argument('--start',type=int,default=2010);p.add_argument('--end',type=int,default=2025);a=p.parse_args();o=a.output_dir;o.mkdir(parents=True,exist_ok=True)
    if o.resolve() in (a.geotar_dir.resolve(),a.brandquad_dir.resolve()):raise ValueError('Separate output required')
    gs,bs=[unique(read(d/f'{s}_status.csv'),lambda r:r['drug_id']) for d,s in [(a.geotar_dir,'geotar'),(a.brandquad_dir,'brandquad')]]
    if gs.keys()!=bs.keys():raise ValueError('Different molecule sets')
    ge,be=[unique(read(d/f'{s}_events.csv'),key) for d,s in [(a.geotar_dir,'geotar'),(a.brandquad_dir,'brandquad')]]
    rows=[]
    for k in sorted(ge.keys()|be.keys()):
        g,b=ge.get(k,{}),be.get(k,{});i=k[0];gd=g.get('registration_date','');bd=b.get('registration_date','');obs=b.get('observed_registration_dates','');kind=b.get('certificate_type','');comp=json.loads(g.get('active_ingredients') or '[]');scope='combination' if len(comp)>1 else 'single_component' if len(comp)==1 else 'unknown';quality='date_match' if gd and gd==bd else 'date_difference' if gd and bd else 'geotar_only' if g and not b else 'brandquad_only' if b and not g else 'missing_date';rows.append(dict(drug_id=i,drug_name=gs[i]['drug_name'],normalized_ru=k[1],geotar_ru=g.get('registration_number',''),brandquad_ru=b.get('registration_number',''),geotar_date=gd,brandquad_date=bd,brandquad_observed_dates=obs,brandquad_date_quality=b.get('date_quality',''),brandquad_type=kind,geotar_scope=scope,geotar_status=gs[i]['collection_status'],brandquad_status=bs[i]['collection_status'],comparison=quality,type_review='yes' if kind=='unknown' else 'no'))
    fields=list(rows[0]);write(o/'ru_reconciliation_v6.csv',rows,fields);issues=[r for r in rows if r['comparison']!='date_match' or r['type_review']=='yes' or r['brandquad_date_quality'] not in ('','consistent')];write(o/'ru_registration_review.csv',issues,fields)
    dyn=[]
    gd,bd=[unique(read(d/f'{s}_dynamics_{a.start}_{a.end}.csv'),lambda r:(r['drug_id'],int(r['year']))) for d,s in [(a.geotar_dir,'geotar'),(a.brandquad_dir,'brandquad')]]
    expected={(i,y) for i in gs for y in range(a.start,a.end+1)}
    if gd.keys()!=expected or bd.keys()!=expected:raise ValueError('Incomplete annual grid')
    for k in sorted(expected):
        g,b=gd[k],bd[k];r=dict(drug_id=k[0],drug_name=gs[k[0]]['drug_name'],year=k[1],geotar_status=g['collection_status'],brandquad_status=b['collection_status']);
        for prefix,source,cols in [('geotar',g,['ru_registration_count','ru_reregistration_count']),('brandquad',b,['drug_registration_count','substance_registration_count','intermediate_registration_count'])]:
            for col in cols:r[prefix+'_'+col]=source[col] if source['collection_status'] in ('complete','complete_with_warnings') else ''
        dyn.append(r)
    write(o/f'ru_dynamics_{a.start}_{a.end}.csv',dyn,list(dyn[0]));print('Molecules:',len(gs),'Annual rows:',len(dyn),'Reconciliation:',dict(Counter(r['comparison'] for r in rows)),'Review rows:',len(issues),'Unknown types:',sum(r['type_review']=='yes' for r in rows))
if __name__=='__main__':main()
