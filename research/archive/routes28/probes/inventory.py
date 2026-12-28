"""Перечень имён методов и перекрёстных ссылок. Синтаксические подсказки для чтения."""
from collections import Counter, defaultdict, deque
from pathlib import Path
import re, subprocess

d=Path(__file__).parent
def table(key):
    return [s.split('\t') for s in (d/f'{key}.tsv').read_text().splitlines()]

def write(key, rows):
    (d/f'{key}.tsv').write_text(''.join('\t'.join(map(str,row))+'\n' for row in rows))

sol='.build/next/QCLNEGF.jl'
names={r[0] for r in table('files')}
def tracked(repo,prefix):
    return {str(Path(repo)/x) for x in subprocess.check_output(['git','-C',repo,'ls-files',prefix+'/*.jl'],text=True).splitlines()}
assert names==tracked('.', 'runner/src') | tracked(sol,'src')
args=table('arguments')
kw=[r for r in args if r[3].startswith('kw')]
print("Файлы, строки, определения",len(names),sum(int(n) for f,n in table('files')),len(table('calls')))
print("Формальные имена, ключевые, позиционные с умолчанием",len(args),len(kw),sum(r[3]=='posd' for r in args))
print("Ключевые без чтения",len([r for r in kw if r[-2:]==['0','0']]))
signs=[r for r in args if r[3]!='pos' and r[-2]=='0']
print("Только в защитных условиях или нет чтений",len(signs))
write('guards', signs)
solnames={r[-1] for r in table('public') if not r[0].startswith('runner/')}
defs=defaultdict(set)
edges=defaultdict(set)
invoked=set()
for file,ln,fn,callees in table('calls'):
    calls=callees.split()
    if file.startswith('runner/'):
        invoked.update(calls)
    else:
        defs[fn].add((file,ln))
        edges[fn.split('/')[0]].update(calls)
def wordcounts(paths):
    c=Counter()
    for path in paths:
        c.update(re.findall(r'[\w\u2070-\u209f∞]+!?',Path(path).read_text()))
    return c
runner=wordcounts(f for f in names if f.startswith('runner/'))
solver=wordcounts(f for f in names if not f.startswith('runner/'))
ex=wordcounts(Path('runner/examples').rglob('*.jl'))
# Пути по именам, без разрешения множественной диспетчеризации.
reach={}
queue=deque((t,[t]) for t in sorted(defs) if runner[t])
while queue:
    fn,path=queue.popleft()
    if fn in reach: continue
    reach[fn]=path
    for q in sorted(edges[fn]&defs.keys()): queue.append((q,path+[q]))
out=[]
for k in sorted(solnames & defs.keys()):
    file,ln=sorted(defs[k])[0]
    state='call' if k in invoked else 'mention' if runner[k] else 'possible' if k in reach else 'not_found'
    out.append([k,state,file,ln,runner[k],ex[k],'>'.join(reach.get(k,[]))])
write('coverage',out)
print("Экспортированные имена с найденным телом в Solver",len(out),dict(Counter(r[1] for r in out)))
pol=[]
for file,ln,st,fld in table('fields'):
    if not re.search('Options|Parameters|Config|Policy|Refinement|Quadrature|Tolerance|Limits',st): continue
    pol.append((st,fld,solver[fld],runner[fld],file,ln))
write('policy',sorted(pol))
print("Поля структур символьных настроек",len(pol))
print("Поля с максимум одним упоминанием", [(x[0],x[1]) for x in pol if x[2]+x[3]<=1])
