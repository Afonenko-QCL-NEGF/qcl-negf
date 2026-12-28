"""Проверка коротких сводок. Запуск из корня qcl-negf. Матрицы не открываются."""
import hashlib
import json
import tomllib
from pathlib import Path
from collections import Counter


def read(file):
    return json.loads(file.read_text())


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def verified(file):
    folder = file.parent
    receipt = folder / 'verified.sha256'
    if not receipt.exists():
        receipt = folder / 'receipt'
    hashes = {line.split()[1]: line.split()[0] for line in receipt.read_text().splitlines() if line.strip()}
    assert hashes[file.name] == sha(file)
    return read(file)


root = Path('.build/next')
eve = root / 'shift28/evening'
pin = tomllib.loads(Path('runner/Manifest.toml').read_text())['deps']['QCLNEGF'][0]
assert pin['repo-rev'] == '2b7c2ae2b7e6bab07a5eb4a435c6b4fcc5029c84'
assert pin['git-tree-sha1'] == '2d4b902a8aafb0b146649667ff51326c94d31220'
print('Solver', pin['repo-rev'], pin['git-tree-sha1'])
suite = read(root/'tan28/b4-verified.json')['b4sg']['suite']
assert suite['versions']['tree_verified'] and suite['revision'] == pin['repo-rev']
assert 'linked_modular_phase' in suite['seconds']
counts = Counter()
base = eve/'data5'
sample = eve/'data8'
for old in list(base.glob('*/point*.json')) + list(base.glob('*/map.json')):
    assert sha(old) == sha(sample/old.relative_to(base))
print('data5 ⊆ data8, общие карты и точки побитово совпадают')
errors = Counter()
additional = []
seen = set()
keys = {'continuity_L1','field_plus_used','field_plus_fresh','energy_continuity'}
bounds = []
runs = {}

print("Каталог Модель k Старт Первый_отказ B₀_fresh_мВт/см² Bφ_fresh_мВт/см² L¹₀_А/см² L¹φ_А/см²")
for f in sorted(sample.glob('*/map.json')):
    folder = f.parent
    assert (folder/'app.rev').read_text().strip() == '8f8db9f453908031b3e0833de7234c7b23fc11e0'
    chart = verified(f)
    counts['карт'] += 1
    for item in chart['points']:
        point = folder/item['path']
        assert sha(point) == item['sha256']
        x = verified(point)
        a = x['identity']
        assert a == item['identity']
        assert x['verified'] and not x['accepted'] and x['diagnostic_only']
        assert set(x['pending']) == {'full_mass', 'peaks', 'refinement', 'grid_convergence'}
        v = a['versions']
        assert v['tree_verified'] and v['core_revision'] == pin['repo-rev']
        assert v['core_git_tree_sha1'] == pin['git-tree-sha1']
        assert (a['lo_steps'],a['offgrid'],a['temperature_K']) == (64,3,140)
        for key in (('phase_rule','field_rule') if x['h'] else ('phase_rule',)):
            r = a[key]
            assert r['nodes'] == [-.25,.25] and r['weights'] == [.5,.5]
            assert r['transfer'] == 'resolved' and r['gamma_degree'] == 7
        counts['записей'] += 1
        if not x['h']:
            continue
        counts['полевых записей'] += 1
        assert (a['variant'],x['h']) not in seen
        seen.add((a['variant'],x['h']))
        runs[(a['variant'],x['h'])] = x
        for start in ('H','C'):
            trajectory = x['stages'][start]
            assert len(trajectory['steps']) == 8
            i, reason = trajectory['first_failure']
            assert i == 1
            counts[reason] += 1
            for n, s in enumerate(trajectory['steps'],1):
                assert n == s['i'] and not s['independent']['disagreements']
                assert 'continuity_L1' in s['independent']['unchecked']
                assert 'field_plus_fresh' in s['independent']['failed']
                counts['шагов'] += 1
                counts['выше допуска по B₀ на свежих источниках'] += abs(s['B0']) > 5e-5
                counts['в допуске по Bφ на свежих источниках'] += abs(s['Bphi']) <= 5e-5
                assert 'phase_continuity' in s['independent']['unchecked']
                assert ('phase_field_plus_fresh' in s['independent']['failed']) == (abs(s['Bphi']) > 5e-5)
                counts['L¹₀ выше допуска'] += s['continuity'] > .05
                counts['L¹φ в допуске'] += s['phase_continuity'] <= .05
                if n == 8:
                    assert keys <= set(s['failures'])
                    more = tuple(sorted(set(s['failures']) - keys))
                    errors[more] += 1
                    if more:
                        additional.append((a['variant'],x['h'],start,more))
                    bounds.append([abs(s['B0'])*1000, abs(s['Bphi'])*1000, s['continuity'], s['phase_continuity']])
                    counts['траекторий'] += 1
                    counts['B₀ выше допуска на шаге 8'] += abs(s['B0']) > 5e-5
                    counts['Bφ в допуске на шаге 8'] += abs(s['Bphi']) <= 5e-5
                    counts['L¹₀ выше допуска на шаге 8'] += s['continuity'] > .05
                    counts['L¹φ в допуске на шаге 8'] += s['phase_continuity'] <= .05
                    print(folder.name,a['variant'],x['h'],start,reason,
                          *(f'{z:.9g}' for z in (1000*s['B0'],1000*s['Bphi'],s['continuity'],s['phase_continuity'])))
print(dict(counts))
assert counts['траекторий'] == 56
print("8-й шаг, диапазоны модуля B₀, Bφ, L¹₀, L¹φ",[(min(a),max(a)) for a in zip(*bounds)])
print('Дополнительные коды 8-го шага',errors,additional)
print('J8, разность overlap − aligned, А/см²')
for name in ['S3','M6','M8']:
    for h in [27,35]:
        u,v = (runs[(name+suffix,h)] for suffix in ('','+LA-overlap-v1'))
        ua,va = u['identity'],v['identity']
        assert {k for k in ua if ua[k]!=va[k]} == {'variant','field_rule','phase_rule'}
        for key in ['field_rule','phase_rule']:
            assert ua[key]['phase_la']=='aligned' and dict(ua[key],phase_la='overlap')==va[key]
        for start in ('H','C'):
            i,j = (d['stages'][start]['steps'][-1]['J'] for d in (u,v))
            print(name,h,start,i,j,j-i)
print('Контроль 10290, B₀ на использованных источниках, мВт/см² и L¹, А/см², по 5 и 3')
for key, result in verified(eve/'group-return/result.json')['records'].items():
    print(key, result['source']['job'], [(g, 1000*result['groups'][g]['used']['B0'],result['groups'][g]['mean_L1']) for g in ('5','3')])
print('c28, первый шаг, N/N₀ − 1 по узлам и независимым правилам')
for name in ('S3','M6'):
    data = read(root/f'c28/pause/{name}-pair.json')
    for key, meta in data['files'].items():
        output = root/f'c28/reports/{key}/output.json'
        assert sha(output) == meta['hashes']['output.json']
    for case in data['fields']:
        row = case['steps'][0]
        print(name,case['job'],row['delta_number'],row['quadrature']['delta'])
        assert min(abs(t) for t in [row['delta_number'], *row['quadrature']['delta']]) > 1e-10
for name in ('a85h','a85c'):
    data = verified(root/f'c28/reports/{name}/output.json')
    print('S1', name, len(data['steps']), min(s['lower'] for s in data['steps'].values())-1)
ii = verified(root/'s28/reports/ii2donor/output.json')
print('II',ii['versions']['core_revision'],ii['differences'])
