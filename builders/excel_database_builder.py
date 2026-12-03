"""Build an independent Excel report from parser CSV exports. Requires openpyxl."""
import argparse,csv,json,collections,os
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font,PatternFill,Alignment
from openpyxl.utils import get_column_letter
from openpyxl.chart import LineChart,BarChart,Reference
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.chart.axis import ChartLines
from openpyxl.workbook.properties import CalcProperties
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.workbook.defined_name import DefinedName

def main():
 p=argparse.ArgumentParser();p.add_argument('--data-dir',type=Path,required=True);p.add_argument('--output',type=Path);p.add_argument('--ru-dir',type=Path,action='append',default=[]); p.add_argument('--trials-json',type=Path,action='append',default=[]); a=p.parse_args();d=a.data_dir
 out=a.output or d/'drug_research_database.xlsx'
 cfg=json.loads((d/'clinical_trials_config.json').read_text(encoding='utf-8-sig'));start=int(cfg['start']);end=int(cfg['end']);condition=cfg['condition']
 def read(name,required=False):
  f=d/name
  if not f.exists():
   if required: raise FileNotFoundError(f)
   return [],[]
  with f.open(encoding='utf-8-sig',newline='') as h:
   r=csv.DictReader(h);return r.fieldnames,list(r)
 rh,reg=read('drug_registry_filtered_pubchem.csv',True);lh,links=read('drug_trial_links_filtered_pubchem.csv',True)
 ids={r['drug_id'] for r in reg};assert len(ids)==len(reg) and ids,'Invalid registry';assert all(r['drug_id'] in ids for r in links),'Orphan links'
 ru_metrics=['geotar_ru_registration_count','geotar_ru_reregistration_count','brandquad_drug_registration_count','brandquad_substance_registration_count','brandquad_intermediate_registration_count']
 ru_status=['geotar_status','brandquad_status']
 ru_dirs=a.ru_dir or ([d/'ru_final_v6'] if (d/'ru_final_v6').is_dir() else [])
 ru={}; ru_details=collections.defaultdict(list); ru_progress=[]
 names={r['drug_id']:r['drug_name'].strip().casefold() for r in reg}
 for rd in ru_dirs:
  files=sorted(rd.glob('ru_dynamics_*.csv'))
  if len(files)!=1:raise ValueError(f'Expected one ru_dynamics CSV in {rd}')
  seen=set()
  with files[0].open(encoding='utf-8-sig',newline='') as h:
   reader=csv.DictReader(h)
   if not set(['drug_id','drug_name','year']+ru_metrics+ru_status)<=set(reader.fieldnames or []):raise ValueError(f'Invalid RU schema: {files[0]}')
   for r in reader:
    i=r['drug_id']; y=int(r['year']); key=(i,y)
    if key in seen:raise ValueError(f'Duplicate RU key {key}')
    seen.add(key)
    if i not in ids or not start<=y<=end:continue
    if r['drug_name'].strip().casefold()!=names[i]:raise ValueError(f'RU name mismatch {key}')
    for k in ru_metrics:
     status=r['geotar_status' if k.startswith('geotar') else 'brandquad_status']
     if status not in ('complete','complete_with_warnings'):r[k]=''
     if r[k] and not r[k].isdigit():raise ValueError(f'Invalid RU count {key}: {k}')
    ru[key]=r
  ru_progress.append(dict(source='Российские регистрации',file=str(files[0]),rows=str(len(seen)),state='available'))
  for filename,title in [('ru_reconciliation_v6.csv','Сверка РУ'),('ru_registration_review.csv','Проверка РУ'),('ru_mapping_unresolved.csv','Проверка МНН')]:
   f=rd/filename
   if f.exists():
    with f.open(encoding='utf-8-sig',newline='') as h:
     for r in csv.DictReader(h):
      if r.get('drug_id') in ids:ru_details[title].append(dict(r,source_snapshot=rd.name))
 w=Workbook();dash=w.active;dash.title='Аналитика'
 def cellval(k,v):
  if v is None or v=='':return None
  if (k in ru_metrics or k in {'drug_id','pubchem_cid','year','study_count','total','ru','efficacy','clinical_benefit','improved_perfusion','cardioprotection','psa_response','condition_response','filed_all','filed_ru','published_all','published_ru','doc_count','pubmed_years','patent_years','expected_years','nct_count','nct_total','phase1','phase2','phase3','phase4'}) and str(v).isdigit():return int(v)
  return "'"+v if isinstance(v,str) and v.startswith(('=','+','@')) else v
 def sheet(title,headers,rows):
  s=w.create_sheet(title);s.append(headers)
  for r in rows:s.append([cellval(k,r.get(k)) for k in headers])
  s.freeze_panes='C2';s.auto_filter.ref=s.dimensions
  for c in s[1]:c.fill=PatternFill('solid',fgColor='183B56');c.font=Font(color='FFFFFF',bold=True);c.alignment=Alignment(wrap_text=True)
  s.row_dimensions[1].height=30
  for i,k in enumerate(headers,1):s.column_dimensions[get_column_letter(i)].width=min(42,max(14,len(k)+3))
  return s
 # Conditions are study-level labels, not approved indications.
 files=a.trials_json or sorted(set(d.glob('clinical_trials_*.json')) | set(d.glob('prostate_trials_*.json')))
 files=[f for f in files if f.name!='clinical_trials_config.json']
 ct={}
 for f in files:
  raw=json.loads(f.read_text(encoding='utf-8-sig'))
  studies=raw if isinstance(raw,list) else raw['studies']
  for study in studies:
   ps=study['protocolSection']; n=ps['identificationModule']['nctId']
   vals=ps.get('conditionsModule',{}).get('conditions',[])
   ct[n]=sorted({v.strip() for v in vals if isinstance(v,str) and v.strip()},key=str.casefold)
 by_drug=collections.defaultdict(set); by_year=collections.defaultdict(set); pairs=collections.defaultdict(set); missing=set(); detail=[]; seen=set()
 for r in links:
  i,n,y=r['drug_id'],r['nct_id'],int(r['year'])
  if not start<=y<=end:continue
  vals=ct.get(n,[]);r['conditions']='; '.join(vals) or None;r['conditions_status']='available' if vals else 'missing'
  if not vals:missing.add(n)
  for v in vals:
   by_drug[i].add(v);by_year[i,y].add(v);pairs[i,v].add(n)
   key=(i,n,v)
   if key not in seen:
    seen.add(key);detail.append(dict(drug_id=i,drug_name=names[i],nct_id=n,year=y,condition=v))
 for r in reg:r['conditions']='; '.join(sorted(by_drug[r['drug_id']],key=str.casefold)) or None
 def append_fields(h,fields):return list(dict.fromkeys(h+fields))
 rh=append_fields(rh,['conditions']);lh=append_fields(lh,['conditions','conditions_status'])
 drug_sheet=sheet('Препараты',rh,reg);sheet('Исследования',[k for k in lh if k!='source_rows'],links)
 sheet('Патологические состояния',['drug_id','drug_name','nct_id','year','condition'],detail)
 sheet('Молекулы и состояния',['drug_id','drug_name','condition','nct_count'],[dict(drug_id=i,drug_name=names[i],condition=v,nct_count=len(ns)) for (i,v),ns in sorted(pairs.items())])
 print(f'Conditions: {len(detail)} drug-NCT-condition rows; missing NCT={len(missing)}; JSON files={len(files)}')
 specs=[('FDA','fda_status.csv'),('FDA события','fda_events.csv'),('FDA проверка','fda_review.csv'),('Патенты','patent_summary_v2.csv'),('Динамика патентов',f'patent_dynamics_v2_{start}_{end}.csv'),('Патенты страны','patent_countries_v2.csv'),('Патентообладатели','patent_holders_v2.csv'),('Патенты IPC CPC','patent_classifications_v2.csv'),('Динамика PubMed',f'pubmed_dynamics_{start}_{end}.csv')]
 datasets={};progress=[dict(source='ClinicalTrials Conditions',file='; '.join(map(str,files)),rows=str(len(detail)),state='partial' if missing else 'available' if files else 'missing')]
 for title,file in specs:
  h,rows=read(file);datasets[title]=rows
  if h:sheet(title,h,rows)
  progress.append({'source':title,'file':file,'rows':str(len(rows)),'state':'available' if h else 'missing'})
 def index(rows,annual=False):
  out={}
  for r in rows:
   key=(r['drug_id'],int(r['year'])) if annual else r['drug_id']
   if key in out:raise ValueError(f'Duplicate key: {key}')
   if r['drug_id'] not in ids:raise ValueError(f'Orphan ID: {key}')
   out[key]=r
  return out
 pub=index(datasets['Динамика PubMed'],True);pat=index(datasets['Динамика патентов'],True);fda=index(datasets['FDA']);summary=index(datasets['Патенты'])
 _, clinical_coverage=read('clinical_coverage.csv')
 known={(r['drug_id'],int(r['year'])) for r in clinical_coverage} if clinical_coverage else None
 ncts=collections.defaultdict(set);phases=collections.defaultdict(set)
 for r in links:
  key=(r['drug_id'],int(r['year']));ncts[key].add(r['nct_id'])
  for phase in ('PHASE1','PHASE2','PHASE3','PHASE4'):
   if phase in r['phases'].replace('EARLY_PHASE1',''):phases[key,phase].add(r['nct_id'])
 totals=collections.defaultdict(set)
 for r in links:
  if start<=int(r['year'])<=end:totals[r['drug_id']].add(r['nct_id'])
 extra=['fda_status','fda_first_approval_date','nct_total']
 def relevance(i):
  f=fda.get(i,{})
  return dict(fda_status=f.get('fda_status') or 'pending',fda_first_approval_date=f.get('fda_first_approval_date'),nct_total=str(len(totals[i])))
 for k in extra:
  if k not in rh:rh.append(k)
 for j,k in enumerate(rh,1):
  if k not in extra:continue
  c=drug_sheet.cell(1,j,k);c.fill=PatternFill('solid',fgColor='183B56');c.font=Font(color='FFFFFF',bold=True);c.alignment=Alignment(wrap_text=True)
  drug_sheet.column_dimensions[get_column_letter(j)].width=max(18,len(k)+3)
  for row,r in enumerate(reg,2):drug_sheet.cell(row,j,cellval(k,relevance(r['drug_id'])[k]))
 drug_sheet.auto_filter.ref=drug_sheet.dimensions
 ihd=condition.strip().lower()=='ischemic heart disease'
 third='improved_perfusion' if ihd else 'clinical_benefit'
 fourth=next((k for k in (next(iter(pub.values()),{})) if k not in {'drug_id','drug_name','year','total','efficacy','clinical_benefit','status'}),'psa_response')
 if ihd:
  fourth='cardioprotection'
  for u in pub.values():
   if not {third,fourth}.issubset(u):u['status']='partial' if u.get('total') or u.get('efficacy') else 'pending'
 metrics=['nct_count','phase1','phase2','phase3','phase4','total','efficacy',third,fourth,'filed_all','filed_ru','published_all','published_ru'];annual=[];coverage=[]
 for r in reg:
  i=r['drug_id'];pc=rc=0
  for y in range(start,end+1):
   key=(i,y);u=pub.get(key,{});v=pat.get(key,{});pc+=u.get('status')=='complete';rc+=v.get('status')=='complete'
   annual.append(dict(drug_id=i,drug_name=r['drug_name'],year=str(y),nct_count=str(len(ncts[key])) if known is None or key in known else None,**{f'phase{j}':(str(len(phases[key,f'PHASE{j}'])) if known is None or key in known else None) for j in range(1,5)},**{k:u.get(k) for k in metrics[5:9]},**{k:v.get(k) for k in metrics[9:]}))
  coverage.append(dict(drug_id=i,drug_name=r['drug_name'],pubmed_years=str(pc),patent_years=str(rc),expected_years=str(end-start+1),fda_status=fda.get(i,{}).get('fda_status','pending'),patent_summary='available' if i in summary else 'missing'))
 
 for r in annual:
  r.update(relevance(r['drug_id']))
  z=ru.get((r['drug_id'],int(r['year'])),{})
  r.update({k:z.get(k) for k in ru_metrics});r.update({k:z.get(k) or 'missing' for k in ru_status})
 for title,rows in ru_details.items():
  if rows:sheet(title,list(dict.fromkeys(k for r in rows for k in r)),rows)
 progress.extend(ru_progress or [dict(source='Российские регистрации',file='',rows='0',state='missing')])
 for r in annual:r['conditions']='; '.join(sorted(by_year[r['drug_id'],int(r['year'])],key=str.casefold)) or None
 s=sheet('Динамика',['drug_id','drug_name','year']+metrics+extra+ru_metrics+ru_status+['conditions'],annual);sheet('Прогресс сбора',list(coverage[0]),coverage);sheet('Источники',list(progress[0]),progress)
 dash.append([f'Радар | {condition}']);dash.append(['Период данных',f'{start}–{end}']);dash.append(['ID препарата',int(max(reg,key=lambda r: int(r['study_count']))['drug_id'])]);dash.append(['Начальный год',start]);dash.append(['Конечный год',end]);dash.append(['Название',f'=IFERROR(VLOOKUP(B3,Препараты!A2:B{len(reg)+1},2,FALSE),"Не найден")']);dash.append(['Примечание','Текущий год неполный. Фазы могут пересекаться. #Н/Д — нет данных или вне периода.']);labels=['Исследования','Фаза I','Фаза II','Фаза III','Фаза IV','Все публикации','Efficacy','Improved perfusion' if ihd else 'Clinical benefit','Cardioprotection' if ihd else 'PSA response' if fourth=='psa_response' else 'Condition response','Заявки: мир','Заявки: РФ','Публикации: мир','Публикации: РФ']
 dash.append(['Год']+labels+['ГЭОТАР: регистрации','ГЭОТАР: перерегистрации','Brandquad: препараты','Brandquad: субстанции','Brandquad: полуфабрикаты'])
 w.defined_names.add(DefinedName('DrugIDs',attr_text=f"'Препараты'!$A$2:$A${len(reg)+1}"));dv=DataValidation(type='list',formula1='DrugIDs');dv.showErrorMessage=True;dash.add_data_validation(dv);dv.add(dash['B3'])
 yr=DataValidation(type='whole',operator='between',formula1=start,formula2=end);yr.showErrorMessage=True;dash.add_data_validation(yr);yr.add('B4:B5')
 last=len(annual)+1
 for row,y in enumerate(range(start,end+1),9):
  dash.cell(row,1,f'=IF(AND({y}>=$B$4,{y}<=$B$5),{y},"")')
  for j,k in enumerate(metrics+ru_metrics,2):
   col=get_column_letter(j+2+(len(extra) if k in ru_metrics else 0));rng=f"'Динамика'!${col}$2:${col}${last}";criteria=f"'Динамика'!$A$2:$A${last},$B$3,'Динамика'!$C$2:$C${last},$A{row}"
   dash.cell(row,j,f'=IF(OR(A{row}="",A{row}<$B$4,A{row}>$B$5),NA(),IF(COUNTIFS({criteria},{rng},"<>")=0,NA(),SUMIFS({rng},{criteria})))')
 # Totals are shown only when every selected year has a numeric value.
 totalrow=10+end-start
 dash.cell(totalrow,1,'Итого за период')
 for j in range(2,20):
  col=get_column_letter(j);rng=f'{col}9:{col}{9+end-start}'
  dash.cell(totalrow,j,f'=IF(OR($B$4>$B$5,COUNT({rng})<>$B$5-$B$4+1),"",SUMIF({rng},">=0",{rng}))')
 for cell in dash[totalrow]:
  cell.fill=PatternFill('solid',fgColor='DCEEF9');cell.font=Font(bold=True,color='183B56')
 dash.cell(totalrow+1,1,'Итого: пусто при неполном покрытии; #Н/Д — вне периода или нет данных.')
 dash.cell(totalrow+2,1,'ГЭОТАР и Brandquad не суммировать: пересечение РУ; ГЭОТАР включает комбинации.')
 base=totalrow+4
 charts=[('Клинические исследования',[2],True),('Фазы исследований',[3,4,5],False),('Публикационная активность',[7],False),('Ключевые слова PubMed',[8,9,10],False),('Патентная динамика: мир',[11,13],False),('Патентная динамика: РФ',[12,14],True),('ГЭОТАР: регистрации',[15],True),('Brandquad: готовые препараты',[17],True),('Brandquad: субстанции',[18],True)]
 # Workbook-level dynamic chart ranges: Excel resolves these on recalculation.
 # Keep chart references independent of the fixed-size visible table.
 firstrow=9; finalrow=9+end-start
 for col in range(1,20):
  letter=get_column_letter(col); ref=f"'Аналитика'!${letter}${firstrow}:${letter}${finalrow}"
  lo=f"MAX(1,MIN({end-start+1},'Аналитика'!$B$4-{start}+1))"
  hi=f"MAX({lo},MIN({end-start+1},'Аналитика'!$B$5-{start}+1))"
  w.defined_names.add(DefinedName(f'RadarChart{letter}',attr_text=f'INDEX({ref},{lo}):INDEX({ref},{hi})'))
 chartbook="'"+out.name.replace("'","''")+"'!"
 colors=['176B87','D97706','39845A','7657A8']
 for idx,(title,cols,bar) in enumerate(charts):
  bar=True
  c=BarChart();c.title=title
  if bar:c.type='col';c.grouping='clustered';c.overlap=0
  else:c.smooth=False
  for col in cols:c.add_data(Reference(dash,min_col=col,min_row=8,max_row=9+end-start),titles_from_data=True,from_rows=False)
  c.set_categories(Reference(dash,min_col=1,min_row=9,max_row=9+end-start))
  for series,col in zip(c.series,cols):
   series.val.numRef.f=chartbook+'RadarChart'+get_column_letter(col)
   series.cat.numRef.f=chartbook+'RadarChartA'
  c.x_axis.axPos='b';c.y_axis.axPos='l';c.x_axis.title='Год';c.y_axis.title=None;c.x_axis.delete=False;c.y_axis.delete=False
  c.x_axis.tickLblPos='low';c.y_axis.tickLblPos='nextTo';c.y_axis.scaling.min=0;c.y_axis.numFmt='0.##'
  if idx==5:c.y_axis.numFmt="0.##"
  c.y_axis.majorGridlines=ChartLines(spPr=GraphicalProperties(ln=__import__('openpyxl.drawing.line',fromlist=['LineProperties']).LineProperties(solidFill='DDE4EA')))
  c.display_blanks='gap';c.visible_cells_only=False
  if len(cols)==1:c.legend=None
  else:c.legend.position='b';c.legend.overlay=False
  for k,series in enumerate(c.series):
   color=colors[k%len(colors)]
   if bar:series.graphicalProperties.solidFill=color;series.graphicalProperties.line.noFill=True
   else:
    series.smooth=False;series.graphicalProperties.line.solidFill=color;series.graphicalProperties.line.width=24000
    series.marker.symbol='circle';series.marker.size=5;series.marker.graphicalProperties.solidFill=color;series.marker.graphicalProperties.line.solidFill=color
  c.width=18;c.height=9
  dash.add_chart(c,f'{"A" if idx%2==0 else "H"}{base+(idx//2)*19}')
 dash.sheet_view.showGridLines=False
 w.calculation=CalcProperties(calcMode='auto',fullCalcOnLoad=True,forceFullCalc=True)
 for c in dash[8]:c.fill=PatternFill('solid',fgColor='183B56');c.font=Font(color='FFFFFF',bold=True);c.alignment=Alignment(wrap_text=True)
 dash.row_dimensions[8].height=32;dash.column_dimensions['A'].width=27
 for j in range(2,20):dash.column_dimensions[get_column_letter(j)].width=17
 for r in (3,4,5):dash.cell(r,2).fill=PatternFill('solid',fgColor='DCEEF9');dash.cell(r,2).font=Font(color='005A9C',bold=True)
 dash['A1'].font=Font(size=18,bold=True,color='183B56');dash.freeze_panes='A8';dash.sheet_view.zoomScale=85
 out=a.output or d/'drug_research_database.xlsx';out.parent.mkdir(parents=True,exist_ok=True);tmp=out.with_suffix('.tmp.xlsx');w.save(tmp);os.replace(tmp,out);print(f'Excel: {out}; drugs={len(reg)}; annual={len(annual)}; sheets={len(w.sheetnames)}')
if __name__=='__main__':main()
