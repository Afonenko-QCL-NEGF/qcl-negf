"""Контрасты между независимо проверенными scan.json. Неполные серии сохраняются."""

import itertools
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from verify import AT, NAMES, check_frames, compare_scan, read, reference, require, software, verify

Z = (576, 1152)
PHASES = (19, 39)
TAILS = (1, 4, 8)
PANELS = range(5)
CASES = tuple(itertools.product(Z, PHASES, TAILS, PANELS))
TOL = reference()["tolerance_meV"]


def validate(doc, sw):
    case = tuple(doc[key] for key in ("nz", "phases", "tails", "panel"))
    require(doc["schema"] == "ms30-spectrum-verified/v1" and
            all(doc[k] == value for k, value in sw.items()) and case in CASES and
            doc["diagnostic_only"] is True and doc["transport"] is False and
            re.fullmatch("[0-9a-f]{64}", doc["sha256"]) and doc["tolerance_meV"] == TOL,
            "схема, мера или версия")
    check_frames(doc["frames"], *case[:3])
    require(doc["sequential_nested"] is all(f["previous_loss"] <= 1.e-9 for f in doc["frames"]),
            "вложенность")
    first = max(0, case[-1] - 1)*4 + 1
    for ring, index in zip(doc["rings"], range(first, first+4), strict=True):
        require(ring["index"] == index and 0 < ring["k_nm_inv"] < .6 and
                math.isfinite(ring["weight"]) and ring["weight"] > 0, "кольцо")
        for row, h in zip(ring["rows"], range(44, 77), strict=True):
            require(row["mV"] == h*.5734375/2, "поле")
            for name in NAMES:
                p = row[name]
                require(type(p["isolated"]) is bool and p["gap_meV"] >= 0 and
                        math.isfinite(p["gap_meV"]) and math.isfinite(p["detuning_meV"]) and
                        ("vertex" in p) == (h in AT), "пара")
                if h in AT:
                    require(all(0 <= p["vertex"][k] < math.inf for k in ("diagonal", "full")),
                            "вершина LO")
        require(ring["summary"] == {n: compare_scan(ring["rows"], n, TOL) for n in NAMES},
                "сводка пары")
    return case


def averaged(rings, name, j):
    # Моменты по площади одной и той же панели без предположения,
    # что её узлы при GL1 и GL4 совпадают.
    selected = [r["rows"][j][name] for r in rings]
    if not all(p["isolated"] for p in selected):
        return None
    total = math.fsum(r["weight"] for r in rings)

    def mean(get):
        return math.fsum(r["weight"]*get(p) for r, p in zip(rings, selected, strict=True))/total

    result = {k: mean(lambda p: p[k]) for k in ("gap_meV", "detuning_meV")}
    if j+44 in AT:
        for k in ("diagonal", "full"):
            result[k] = mean(lambda p: p["vertex"][k])
    return result


def differences(a, b, left, right, *, by_area=False):
    """Максимальные модули различий и место экстремума без подбора полей."""
    pairs = [([r], [s]) for r, s in zip(a, b, strict=True)] if not by_area else [(a, b)]
    worst, ambiguous = {}, 0
    for small, large in pairs:
        for j in range(33):
            x, y = averaged(small, left, j), averaged(large, right, j)
            if x is None or y is None:
                ambiguous += 1
                continue
            for key, value in x.items():
                delta = y[key]-value
                if key not in worst or abs(delta) > abs(worst[key]["delta"]):
                    worst[key] = dict(delta=delta, half_index=j+44, index=small[0]["index"])
    agreement = not ambiguous and max(abs(worst[k]["delta"]) for k in
                                     ("gap_meV", "detuning_meV")) <= TOL
    return dict(max_abs_at=worst, ambiguous=ambiguous, within_pair_tolerance=agreement)


def spatial(rings, name):
    """Контроль эффекта зануления корреляций на одной выбранной паре."""
    worst, ambiguous = None, 0
    for r in rings:
        for h in AT:
            p = r["rows"][h-44][name]
            if not p["isolated"]:
                ambiguous += 1
                continue
            v = p["vertex"]
            delta = v["full"] - v["diagonal"]
            if worst is None or abs(delta) > abs(worst["delta"]):
                worst = dict(**v, delta=delta, half_index=h, index=r["index"])
    return dict(max_abs_at=worst, ambiguous=ambiguous)


def contrasts(jobs):
    for case, doc in sorted(jobs.items()):
        nz, phases, tails, panel = case
        rings = doc["rings"]
        for left, right in [*itertools.pairwise(NAMES[1:]), *(("BDD", n) for n in NAMES[1:])]:
            yield dict(axis="rank", case=case, left=left, right=right,
                       **differences(rings, rings, left, right))
        for name in NAMES:
            yield dict(axis="LO_full_minus_diagonal", case=case, basis=name,
                       **spatial(rings, name))
        for index, (axis, values) in enumerate((("z", Z), ("phases", PHASES), ("tails", TAILS))):
            current = values.index(case[index])
            if current + 1 >= len(values):
                continue
            other = (*case[:index], values[current+1], *case[index+1:])
            if other not in jobs:
                continue
            for name in NAMES:
                yield dict(axis=axis, case=case, other=other, basis=name,
                           **differences(rings, jobs[other]["rings"], name, name))
        coarse = (nz, phases, tails, 0)
        if panel and coarse in jobs:
            for name in NAMES:
                yield dict(axis="k_area", case=coarse, other=case, basis=name,
                           **differences([jobs[coarse]["rings"][panel-1]], rings, name, name,
                                         by_area=True))


def collect(directory, sw):
    require(directory.is_dir(), "каталог спектров")
    jobs, invalid, duplicates = {}, [], set()
    for path in sorted(directory.rglob("scan.json")):
        try:
            doc = json.loads(path.read_bytes())
            case = validate(doc, sw)
            if path.parent.name.startswith("w"):
                require(path.parent.name == "w{}-f{}-t{}-k{}".format(*case), "назначение задания")
            # В FINAL допускаем только пару файлов. Поле sha256 в JSON
            # удостоверяет исходный TOML, но само по себе не проверяет
            # выбранные уровни, вершины и разности из этой сводки.
            raw, sha = read(path.with_suffix(".toml"))
            require(doc["sha256"] == sha, "хеш TOML")
            checked = dict(sha256=sha, **verify(raw, sw["application"], *case))
            del raw
            require(checked == doc, "сводка отличается от повторного чтения TOML")
            if case in jobs or case in duplicates:
                jobs.pop(case, None)
                duplicates.add(case)
                raise ValueError(f"повтор задания {case}")
            jobs[case] = checked
        except (ValueError, KeyError, TypeError, OSError, IndexError, ArithmeticError, AttributeError) as exc:
            invalid.append(dict(path=str(path.relative_to(directory)), error=str(exc)))
    missing = [c for c in CASES if c not in jobs]
    frames = [dict(case=k, sha256=v["sha256"], sequential_nested=v["sequential_nested"],
                   previous_loss=[f["previous_loss"] for f in v["frames"]],
                   inconsistent={n: [r["index"] for r in v["rings"]
                                     if not r["summary"][n]["consistent"]] for n in NAMES})
              for k, v in sorted(jobs.items())]
    return dict(schema="ms30-spectrum-summary/v1", **sw, diagnostic_only=True, transport=False,
                complete=not (missing or invalid), received=len(jobs), expected=len(CASES),
                missing=missing, invalid=invalid, cases=frames, tolerance_meV=TOL,
                contrasts=list(contrasts(jobs)))


if __name__ == "__main__":
    app, folder = sys.argv[1:]
    print(json.dumps(collect(Path(folder), software(app)), allow_nan=False, separators=(",", ":")))
