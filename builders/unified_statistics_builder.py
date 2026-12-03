"""Flat annual statistics; missing values stay blank. No network requests."""
import argparse,csv,json,re,collections,os
from pathlib import Path
from clinical_status_counts import HEADERS, build

def read(p):
    with p.open(encoding='utf-8-sig',newline='') as f: return list(csv.DictReader(f))
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--data-dir',type=Path,required=True);p.add_argument('--ru-dir',type=Path);p.add_argument('--output',type=Path,required=True);a=p.parse_args();d=a.data_dir
    cfg=json.loads((d/'clinical_trials_config.json').read_text(encoding='utf-8-sig'));s,e=int(cfg['start']),int(cfg['end'])
    reg=read(d/'drug_registry_filtered_pubchem.csv'); names={r['drug_id']:r['drug_name'] for r in reg}
    if len(names)!=len(reg):raise ValueError('Duplicate registry IDs')
    def idx(path,annual=True,external=False):
        if not path.exists(): print('Missing:',path);return {}
        result={}
        for r in read(path):
            i=r['drug_id'];k=(i,int(r['year'])) if annual else i
            if i not in names:
                if external:continue
                raise ValueError(f'Orphan ID {i}: {path}')
            if r.get('drug_name',names[i]).strip().casefold()!=names[i].strip().casefold():raise ValueError(f'Name mismatch {i}: {path}')
            if k in result:raise ValueError(f'Duplicate {k}: {path}')
            result[k]=r
        return result
    pub=idx(d/f'pubmed_dynamics_{s}_{e}.csv');pat=idx(d/f'patent_dynamics_v2_{s}_{e}.csv');fda=idx(d/'fda_status.csv',False)
    rd=a.ru_dir or d/'ru_final_v6'; files=list(rd.glob('ru_dynamics_*.csv'))
    if len(files)>1:raise ValueError('Specify RU directory with one annual CSV')
    ru=idx(files[0],external=True) if files else {}
    if not files:print('Missing RU annual data:',rd)
    phases=collections.defaultdict(set)
    for r in read(d/'drug_trial_links_filtered_pubchem.csv'):
        i=r['drug_id'];y=int(r['year'])
        if i not in names:raise ValueError(f'Orphan clinical ID {i}')
        for ph in re.findall(r'\bPHASE[123]\b',r['phases']):phases[i,y,ph].add(r['nct_id'])
    cp=d/'clinical_coverage.csv';known={(r['drug_id'],int(r['year'])) for r in read(cp)} if cp.exists() else None
    ihd='ischemic' in cfg['condition'].casefold();kw=['efficacy','improved_perfusion','cardioprotection'] if ihd else ['efficacy','clinical_benefit','psa_response']
    headers=['drug_id','drug_name','fda_approval_year','year','phase_1','phase_2','phase_3','world_patents_filed','ru_patents_filed','world_patents_published','ru_patents_published','total_pubmed_mentions',*kw,'grls_registrations','geotar_registrations','geotar_reregistrations','grls_substance_registrations','fda_status','pubmed_status','patent_status','brandquad_status','geotar_status']
    def count(r,k):
        v=r.get(k,'');return int(v) if v!='' else None
    status_counts=build(d/'drug_trial_links_filtered_pubchem.csv')
    headers.extend(HEADERS)
    rows=[]
    for i,name in names.items():
        f=fda.get(i,{});date=f.get('fda_first_approval_date','');fy=int(date[:4]) if f.get('fda_status')=='approved' and re.match(r'^\d{4}',date) else None
        for y in range(s,e+1):
            k=i,y;u=pub.get(k,{});t=pat.get(k,{});r=ru.get(k,{})
            b=r.get('brandquad_status') in ('complete','complete_with_warnings');g=r.get('geotar_status') in ('complete','complete_with_warnings')
            rows.append([int(i),name,fy,y,*[len(phases[i,y,f'PHASE{n}']) if known is None or k in known else None for n in (1,2,3)],*[count(t,c) for c in ('filed_all','filed_ru','published_all','published_ru')],*[count(u,c) for c in ('total',*kw)],count(r,'brandquad_drug_registration_count') if b else None,count(r,'geotar_ru_registration_count') if g else None,count(r,'geotar_ru_reregistration_count') if g else None,count(r,'brandquad_substance_registration_count') if b else None,f.get('fda_status','missing'),u.get('status','missing'),t.get('status','missing'),r.get('brandquad_status','missing'),r.get('geotar_status','missing')])
            rows[-1].extend(status_counts[k] if known is None or k in known else [None]*len(HEADERS))
    a.output.parent.mkdir(parents=True,exist_ok=True);tmp=a.output.with_name(a.output.stem+'.tmp'+a.output.suffix)
    if a.output.suffix.lower()=='.csv':
        with tmp.open('w',encoding='utf-8-sig',newline='') as f:w=csv.writer(f);w.writerow(headers);w.writerows(rows)
    elif a.output.suffix.lower()=='.xlsx':
        from openpyxl import Workbook
        from openpyxl.styles import Font,PatternFill,Alignment
        from openpyxl.utils import get_column_letter
        w=Workbook();sh=w.active;sh.title='Annual statistics';sh.append(headers)
        for row in rows:sh.append(row)
        sh.freeze_panes='C2';sh.auto_filter.ref=sh.dimensions;sh.row_dimensions[1].height=42
        for c in sh[1]:c.font=Font(bold=True,color='FFFFFF');c.fill=PatternFill('solid',fgColor='183B56');c.alignment=Alignment(wrap_text=True)
        for j,h in enumerate(headers,1):sh.column_dimensions[get_column_letter(j)].width=36 if h=='drug_name' else max(14,min(25,len(h)+2))
        notes=w.create_sheet('Definitions');notes.append(['Field','Definition']);
        for item in [('Trial status','Unique NCT by start year; snapshot status, not status in that year. Missing or conflicting statuses separately counted.'),('Phase','Unique NCT by study start year; combined phases count in each relevant phase; EARLY_PHASE1 excluded.'),('FDA','First observed FDA approval of molecule, not disease-specific.'),('Patents','Published documents, not grants; filed counts are document hits.'),('PubMed','Publication counts, not literal word mentions.'),('GRLS','Brandquad exact INN drug registrations only; Geotar and substances separate; no sum across sources.'),('Missing','Blank means unavailable or unconfirmed; zero is observed zero.'),('Coverage',f'{cfg["condition"]}, {s}-{e}; current year may be incomplete.')]:notes.append(item)
        notes.column_dimensions['A'].width=24;notes.column_dimensions['B'].width=110;w.save(tmp)
    else:raise ValueError('Output must be .csv or .xlsx')
    os.replace(tmp,a.output);print(f'{a.output}: {len(names)} drugs, {len(rows)} annual rows')
if __name__=='__main__':main()
