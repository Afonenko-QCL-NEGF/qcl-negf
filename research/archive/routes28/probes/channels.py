"""Разность мощностей на свежей паре. Проверка data8 только по сводкам."""
from pathlib import Path
from contextlib import redirect_stdout
import io, runpy, math, csv
from collections import Counter
with redirect_stdout(io.StringIO()):
    data = runpy.run_path(str(Path(__file__).with_name('expanded.py')))
rows=[]
for (name,h),point in sorted(data['runs'].items()):
    for arm in ['H','C']:
        for s in point['stages'][arm]['steps']:
            v={key:1000*(b0-bp) for key,(b0,bp) in s['channels'].items()}
            b=1000*(s['B0']-s['Bphi'])
            closure=abs(math.fsum(v.values())-b)
            assert closure<1e-8
            others=sum(abs(x) for k,x in v.items() if k not in ('LO','acoustic'))
            lo,la=v['LO'],v['acoustic']
            rows.append(dict(model=name,h=h,arm=arm,step=s['i'],J=s["J"],N_minus_1=s["N"]-1,rP=s["rP"],L1=s["continuity"],L1_phi=s["phase_continuity"],B0=1000*s['B0'],Bphi=1000*s['Bphi'],
                delta=b,LO=lo,LA=la,elastic_l1=others,error=closure,
                larger='LO' if abs(lo)>abs(la) else 'LA',opposite=lo*la<0,ratio=abs(lo)/(abs(lo)+abs(la)+others)))
with Path(__file__).with_name('channels.csv').open('w',newline='') as f:
    writer=csv.DictWriter(f,fieldnames=rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
for z in [rows,[x for x in rows if x['step']==8]]:
    print('Всего',len(z), Counter(x['larger'] for x in z),'противоположные знаки',sum(x['opposite'] for x in z))
    print('Модуль вкладов LO / сумма модулей (мин, макс)',min(x['ratio'] for x in z),max(x['ratio'] for x in z))
    print('макс сумма модулей упругих вкладов, макс ошибка суммы',max(x['elastic_l1'] for x in z),max(x['error'] for x in z))
print('Шаг 8 H. Модель, h, J в А/см², B0-Bφ, LO, LA в мВт/см²')
for x in z:
    if x['arm']=='H':
        print(x['model'],x['h'],*(round(x[k],7) for k in ('J','delta','LO','LA')))
print('Где абсолютная добавка LA крупнее (все шаги)')
print(Counter((x['model'],x['h'],x['arm']) for x in rows if x["larger"]=="LA"))

bad=[x for x in rows if abs(x['Bphi'])>.05]
assert len(bad)==8 and all((x['model'],x['h'],x['arm'])==('M8',-1,'C') for x in bad)
print("Все выходы Bφ за предел 0.05 мВт/см². M8 −1 C, исходный LA")
for x in bad:
    print(x['step'],x['J'],x['N_minus_1'],x['rP'],x['Bphi'])
