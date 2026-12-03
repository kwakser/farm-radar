import argparse,csv,json
from datetime import date
from openpyxl.formatting.rule import FormulaRule
from collections import defaultdict
from pathlib import Path
from openpyxl import Workbook,load_workbook
from openpyxl.styles import Font,PatternFill,Alignment
from openpyxl.chart import BarChart,Reference
from openpyxl.worksheet.datavalidation import DataValidation
from openpyxl.utils import get_column_letter as L
from openpyxl.workbook.properties import CalcProperties
PH=['PHASE3','PHASE2','PHASE1']; ST=['COMPLETED','ACTIVE_NOT_RECRUITING','RECRUITING','TERMINATED','WITHDRAWN']
MET=['total','efficacy','clinical_benefit','psa_response','filed_all','published_all','filed_ru','published_ru']
def read(p):
 with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def collect(d,a,b):
 reg=read(d/'drug_registry_filtered_pubchem.csv'); counts=defaultdict(set)
 for r in read(d/'drug_trial_links_filtered_pubchem.csv'):
  for s in json.loads(r['source_rows']):
   for ph in s['phases'].split(';'):
    if ph in PH and s['status'] in ST:counts[(int(r['drug_id']),int(r['year']),ph,s['status'])].add(r['nct_id'])
 pub={(int(r['drug_id']),int(r['year'])):r for r in read(d/f'pubmed_dynamics_{a}_{b}.csv')}; pat={(int(r['drug_id']),int(r['year'])):r for r in read(d/f'patent_dynamics_v2_{a}_{b}.csv')}
 rows=[]
 for r in reg:
  i=int(r['drug_id'])
  for y in range(a,b+1):
   p=pub.get((i,y),{}); q=pat.get((i,y),{})
   rows.append([f'{a}-{b}|{i}|{y}',f'{a}-{b}',i,r['drug_name'],y]+[len(counts[i,y,ph,s]) for ph in PH for s in ST]+[int(v) if (v:=(p|q).get(k,''))!='' else None for k in MET])
 return rows

def fda_data(d):
 return {int(x['drug_id']): (x['drug_name'],x['fda_status'],x['fda_first_approval_date']) for x in read(d/'fda_status.csv')}
def build(h,r,out):
 w=Workbook(); s=w.active;s.title='Аналитика 2'; raw=w.create_sheet('Годовые данные'); notes=w.create_sheet('Методика'); hist=w.create_sheet('Исторические препараты'); recent=w.create_sheet('Актуальные препараты')
 rows=collect(h,2010,2025)+collect(r,2023,2026); raw.append(['Ключ','База','ID','Название','Год']+[f'{p}_{t}' for p in PH for t in ST]+MET)
 for row in rows:raw.append(row)
 fda=w.create_sheet('FDA данные'); fda.append(['Ключ','Статус FDA','Дата первого одобрения'])
 maps={'2010-2025':fda_data(h),'2023-2026':fda_data(r)}; seen=set()
 for row in rows:
  base,i,name=row[1:4]; k=f'{base}|{i}'
  if k in seen:continue
  seen.add(k); nm,st,dt=maps[base].get(i,(name,'missing',''))
  if nm.casefold()!=name.casefold():raise ValueError(f'FDA name mismatch: {k}: {nm} != {name}')
  fda.append([k,st,date.fromisoformat(dt) if dt else None]);fda.cell(fda.max_row,3).number_format='dd.mm.yyyy'
 fe=fda.max_row; fk=f"'FDA данные'!$A$2:$A${fe}"; fr=f"'FDA данные'!$A$2:$C${fe}"
 end=raw.max_row; rr=f"'Годовые данные'!$A$2:$AB${end}"; key=f"'Годовые данные'!$A$2:$A${end}"
 s.append(['АНАЛИТИКА 2 — рак простаты']);s.append(['База','2023-2026','ID',957,'Начало',2023,'Конец','=F2+2']);s.append(['Название',f'=IFERROR(INDEX(\'Годовые данные\'!$D$2:$D${end},MATCH(B2&"|"&D2&"|"&F2,{key},0)),"Нет данных")']);s.append(['Вес фазы III',5,'Вес фазы II',3,'Вес фазы I',3]);s.append(['Вес года 1',1,'Вес года 2',2,'Вес года 3',3]);s.append(['Год','Активность','Группа P','Группа N',None,'Efficacy','Clinical benefit','PSA response','Подачи мир','Публикации мир','Подачи РФ','Публикации РФ'])
 s.merge_cells('F29:L29');s['F29']='FDA — регуляторный статус'
 s.merge_cells('F30:H30');s['F30']='Статус источника';s.merge_cells('I30:L30');s['I30']=f'=IFERROR(INDEX({fr},MATCH($B$2&"|"&$D$2,{fk},0),2),"missing")'
 s.merge_cells('F31:H31');s['F31']='Первое одобрение';s.merge_cells('I31:L31');expr=f'INDEX({fr},MATCH($B$2&"|"&$D$2,{fk},0),3)';s['I31']=f'=IFERROR(IF({expr}>0,{expr},""),"")';s['I31'].number_format='dd.mm.yyyy'
 s.merge_cells('F32:H32');s['F32']='Одобрен в периоде?';s.merge_cells('I32:L32');s['I32']='=IF(AND(ISNUMBER(I31),I30="approved"),IF(AND(YEAR(I31)>=F2,YEAR(I31)<=H2),"Да","Нет"),IF(I30="not_found","Не найдено","Нет данных"))'
 for c in s[29][5:12]:c.fill=PatternFill('solid',fgColor='176B87');c.font=Font(color='FFFFFF',bold=True)
 for row in range(30,33):
  for c in s[row][5:12]:c.fill=PatternFill('solid',fgColor='EDF4F7')
 def cf(sh,rg,cell):
  for text,color in [('Да','C6EFCE'),('Нет','E7E6E6'),('Нет данных','FFEB9C'),('Не найдено','E7E6E6')]:sh.conditional_formatting.add(rg,FormulaRule(formula=[f'{cell}="{text}"'],fill=PatternFill('solid',fgColor=color)))
 cf(s,'I32:L32','$I$32');fda.sheet_state='hidden'
 dv=DataValidation(type='list',formula1='"2010-2025,2023-2026"');s.add_data_validation(dv);dv.add(s['B2'])
 s.merge_cells('A11:E11');s['A11']='Клинические исследования — исходные показатели'
 s.cell(12,1,'Фаза');s.cell(12,2,'Статус')
 for k in range(15):
  s.cell(13+k,1,PH[k//5]);s.cell(13+k,2,ST[k%5])
 for j in range(3):
  y=7+j;s.cell(y,1,f'=$F$2+{j}'); lookup=f'$B$2&"|"&$D$2&"|"&A{y}'
  s.cell(12,3+j,f'=A{y}')
  for k in range(15):s.cell(13+k,3+j,f'=IFERROR(INDEX({rr},MATCH({lookup},{key},0),{6+k}),"")')
  refs=[f'{L(3+j)}{13+k}' for k in range(15)]; p=[refs[k] for k in [0,1,5,6,10,11]]; n=[refs[k] for k in [3,4,8,9,13,14]]; weights=['B','D','F']; a=f'${weights[j]}$5'; score='+'.join(f'${weights[k]}$4*SUM({p[k*2]},{p[k*2+1]})' for k in range(3)); guard=f'COUNT({refs[0]})=0'
  for k,f in enumerate([f'{a}*({score})',f'SUM({",".join(p)})',f'SUM({",".join(n)})']):
   s.cell(y,2+k,f'=IF({guard},NA(),{f})')
  for k in range(1,8):
   expr=f'INDEX({rr},MATCH({lookup},{key},0),{21+k})';s.cell(y,5+k,f'=IFERROR(IF(ISNUMBER({expr}),{expr},NA()),NA())')
 for title,cols,anchor,colors in [('F1 — клиническая активность',[2,3,4],'F11',['C7A66B','39845A','C75B5B']),('F2 — PubMed',[6,7,8],'A33',['176B87','D97706','39845A']),('F3 — патенты мира',[9,10],'A53',['176B87','D97706']),('F4 — патенты РФ',[11,12],'H53',['176B87','D97706']),('Сводная — исходные масштабы',[2,6,7,8,9,11],'A73',['C7A66B','176B87','D97706','39845A','7657A8','C75B5B'])]:
  c=BarChart();c.type='col';c.grouping='clustered';c.overlap=0;c.title=title;c.width=17;c.height=8;c.legend.position='b';c.legend.overlay=False;c.title.overlay=False;c.x_axis.axPos='b';c.y_axis.axPos='l';c.x_axis.delete=False;c.y_axis.delete=False;c.x_axis.tickLblPos='low';c.y_axis.tickLblPos='nextTo';c.y_axis.numFmt='0';c.x_axis.title='Год';c.y_axis.title='Количество' if not title.startswith(('F1','Сводная')) else 'Значение показателя';c.gapWidth=70
  for col,color in zip(cols,colors):
   c.add_data(Reference(s,min_col=col,min_row=6,max_row=9),titles_from_data=True);c.series[-1].graphicalProperties.solidFill=color
  c.set_categories(Reference(s,min_col=1,min_row=7,max_row=9))
  if title.startswith('Сводная'):c.width=26;c.height=9
  s.add_chart(c,anchor)
 for sheet,base in [(hist,'2010-2025'),(recent,'2023-2026')]:
  sheet.append(['ID','Название','Начало','Конец','F1','P','N','Выбран (1/0)']+MET[1:]+['Статус FDA','Первое одобрение FDA','Одобрен в периоде'])
  grouped=defaultdict(list)
  for row in rows:
   if row[1]==base:grouped[row[2]].append(row)
  for i,rs in grouped.items():
   for j in range(len(rs)-2):
    win=rs[j:j+3]; idx=sheet.max_row+1; vals=[sum(x[5+k] for k in [0,1,5,6,10,11]) for x in win]; neg=[sum(x[5+k] for k in [3,4,8,9,13,14]) for x in win]; scores=[sum(x[5+k]*([5,3,3][k//5]) for k in [0,1,5,6,10,11]) for x in win]; sheet.append([i,win[0][3],win[0][4],win[-1][4],sum((k+1)*v for k,v in enumerate(scores)),sum(vals),sum(neg),0 if base=='2010-2025' else 1]+[sum(x[20+k] for x in win) if all(x[20+k] is not None for x in win) else None for k in range(1,8)])
  for idx in range(2,sheet.max_row+1):
   i=sheet.cell(idx,1).value; nm,st,dt=maps[base].get(i,('', 'missing',''));sheet.cell(idx,16,st);sheet.cell(idx,17,date.fromisoformat(dt) if dt else None).number_format='dd.mm.yyyy';sheet.cell(idx,18,f'=IF(AND(P{idx}="approved",ISNUMBER(Q{idx})),IF(AND(YEAR(Q{idx})>=C{idx},YEAR(Q{idx})<=D{idx}),"Да","Нет"),IF(P{idx}="not_found","Не найдено","Нет данных"))')
  cf(sheet,f'R2:R{sheet.max_row}','R2')
 notes.append(['Методика и ограничения']);
 for line in ['Источники: отдельные CSV 2010–2025 и 2023–2026; без объединения.','Год начала NCT, статус на момент сбора, не исторический статус.','Комбинированные фазы учитываются в каждой указанной фазе; P/N — суммы по фазам, не уникальные NCT.','P/N — группы статусов, не доказанные клинические результаты.','Веса 1/2/3 по возрастанию года; 5/3/3 по фазам. RECRUITING не входит в F1.','Исторические/актуальные препараты — предварительные снимки при исходных весах; исторический выбор пока не задан.','F2–F4: исходные показатели, функции не согласованы. Общая диаграмма не рейтинг. PubMed total сохранён только в годовых данных.','Пропуски PubMed/патентов не заменяются нулями; #N/A на панели означает отсутствие данных.','FDA: первое одобрение по любому показанию; review_required — проверка сопоставления, не рассмотрение FDA.','2026 неполный год. Выбирайте начало трёхлетнего окна в пределах базы.']:notes.append([line])
 for sh in w:
  sh.freeze_panes='A2';sh.sheet_view.showGridLines=False
  for cell in sh[1]:cell.fill=PatternFill('solid',fgColor='176B87');cell.font=Font(color='FFFFFF',bold=True);cell.alignment=Alignment(wrap_text=True)
  sh.row_dimensions[1].height=32
  for col in range(1,sh.max_column+1):sh.column_dimensions[L(col)].width=19 if sh is raw else 16
  if sh in [raw,hist,recent]:sh.auto_filter.ref=sh.dimensions
 for c in s[6]:c.fill=PatternFill('solid',fgColor='176B87');c.font=Font(color='FFFFFF',bold=True);c.alignment=Alignment(wrap_text=True)
 s.row_dimensions[6].height=32;s.column_dimensions['B'].width=30
 for coord in ['B2','D2','F2','B4','D4','F4','B5','D5','F5']:s[coord].fill=PatternFill('solid',fgColor='DCEAF5');s[coord].font=Font(color='176B87',bold=True)
 for row in range(7,10):
  for col in range(2,5):s.cell(row,col).fill=PatternFill('solid',fgColor=['E8D5B5','A9D6AD','E6AAAA'][col-2])
 for row in [11,12]:
  for cell in s[row][:5]:cell.fill=PatternFill('solid',fgColor='176B87');cell.font=Font(color='FFFFFF',bold=True)
 for row in range(13,28):
  for col in range(1,6):s.cell(row,col).fill=PatternFill('solid',fgColor='EDF4F7' if (row-13)//5%2==0 else 'FFFFFF')
 # Local source tables for the three remaining blocks, with formula links to summary.
 for title, row, col, fields in [('PubMed',29,1,[6,7,8]),('Патенты мира',49,1,[9,10]),('Патенты РФ',49,8,[11,12])]:
  s.cell(row-2,col,title)
  for offset,src in enumerate([1]+fields):
   s.cell(row-1,col+offset,s.cell(6,src).value)
   for j in range(3):s.cell(row+j,col+offset,f'={L(src)}{7+j}')
  for cell in s[row-1][col-1:col+len(fields)]:cell.fill=PatternFill('solid',fgColor='176B87');cell.font=Font(color='FFFFFF',bold=True);cell.alignment=Alignment(wrap_text=True)
  s.row_dimensions[row-1].height=32
 raw.sheet_state='hidden'
 for sh in (hist,recent):
  for col in ('P','Q','R'):sh.column_dimensions[col].width=24
  sh.row_dimensions[1].height=42
 s.freeze_panes='A6' 
 notes.column_dimensions['A'].width=125;w.calculation=CalcProperties(calcMode='auto',fullCalcOnLoad=True);out.parent.mkdir(parents=True,exist_ok=True);w.save(out);print(len(rows),hist.max_row-1,recent.max_row-1,out)
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--historical-dir',type=Path,required=True);p.add_argument('--recent-dir',type=Path,required=True);p.add_argument('--output',type=Path,default=Path('analytics_2.xlsx'));a=p.parse_args();build(a.historical_dir,a.recent_dir,a.output)
