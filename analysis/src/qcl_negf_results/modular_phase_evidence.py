"""Запас до порогов при изменении квадратуры на неизменных источниках."""
from __future__ import annotations

import numpy as np


_CURRENT = ("spread", "seam_L1", "continuity_L1", "collision_used", "collision_fresh")
_POWER = ("field_plus_used", "field_plus_fresh", "energy_continuity", "seam_power")


def _steps(sequence):
    return sum(abs(v-u) for u, v in zip(sequence, sequence[1:]))


def phase_error_budget(result, *, equilibrium=None):
    """Сложить модули изменений, не допуская компенсации знаков.

    Требуются узлы, сдвинутые середины и отдельный порядок Гаусса.
    Для нуля передают также результат equilibrium_profile. Хвосты массы
    и заполнения ограничены методом сравнения для той же цепи. Суммы
    изменений внутренних правил служат эмпирической оценкой. Обнаружение
    узких пиков, проверка источников и сходимости остаются отдельными.
    """
    trials, tails = result["trials"], result["tails"]
    orders = [t["order"] for t in trials]
    if (len(trials) < 3 or any(type(j) is not int or j == 0 for j in orders)
            or orders[0] != 1 or max(orders) < 2 or min(orders) > -2
            or len(orders) != len(set(orders))):
        raise ValueError("need distinct direct, shifted and Gauss rules")
    if not tails["available"]:
        raise ValueError("missing exterior bound")
    if any(type(t["limited"]) is not int or t["limited"] < 0 for t in trials):
        raise ValueError("invalid number of limited intervals")
    limited = max(t["limited"] for t in trials)
    direct = trials[0]
    n = len(direct["mass"])
    if [r["k"] for r in tails["rings"]] != list(range(1, n+1)) or not n:
        raise ValueError("inconsistent spectral rings")
    for t in trials:
        if len(t["mass"]) != n or any(not 0 <= x < np.inf for x in t["mass"]):
            raise ValueError("invalid spectral mass")
        if t is not direct and len(t["previous"]["mass"]) != n:
            raise ValueError("inconsistent spectral differences")
    profile = np.array([t["profile"] for t in trials])
    faces = np.array([t["faces"] for t in trials])
    if (profile.ndim != 3 or profile.shape[-1] != n or faces.shape != (len(trials), profile.shape[1]+1)
            or not np.isfinite(profile).all() or not np.isfinite(faces).all()):
        raise ValueError("invalid physical profile")
    numbers = np.array([t["number"] for t in trials])
    if not np.all(abs(numbers-profile.sum(axis=(1, 2))) <= 1.e-12):
        raise ValueError("profile and number disagree")
    measures = {}

    def add(name, value, error, tolerance):
        value, error = float(abs(value)), float(error)
        if not (np.isfinite(value+error) and error >= 0):
            raise ValueError("invalid error budget "+name)
        measures[name] = dict(value=value, uncertainty=error, limit=tolerance, left=tolerance-value-error)

    tail = tails["number_limit"]
    if not 0 <= tail < np.inf:
        raise ValueError("invalid exterior bound")
    profile_error = abs(np.diff(profile, axis=0)).sum()+tail
    number_error = _steps(numbers)+tail
    if equilibrium is not None:
        full = np.asarray([r["full"] for r in equilibrium["rings"]]).T
        fixed = np.asarray([r["direct"] for r in equilibrium["rings"]]).T
        if full.shape != profile[0].shape or fixed.shape != full.shape or not abs(fixed-profile[0]).sum() < 1.e-11:
            raise ValueError("different thermal measure")
        errors = [equilibrium[key] for key in ("truncation", "order_L1", "raw_L1")]
        if not all(0 <= v < np.inf for v in errors):
            raise ValueError("invalid thermal errors")
        integration = sum(errors)
        profile_error += abs(full-profile[0]).sum()+integration
        number_error += abs(full.sum()-numbers[0])+integration
        add("thermal_number", full.sum()-1, integration, 1.e-10)
    add("number", numbers[0]-1, number_error, 1.e-10)
    add("profile_L1", 0., profile_error, 1.e-10)
    add("integrals", 0., number_error, 1.e-10)
    for k, row in enumerate(tails["rings"]):
        # Норма разности матриц, не разность их норм.
        increments = [q["previous"]["mass"][k] for q in trials[1:]]
        if any(not x >= 0 for x in increments) or not row["matrix_limit"] >= 0:
            raise ValueError("invalid matrix difference")
        add(f"mass.{k+1}", direct["mass"][k], sum(increments)+row["matrix_limit"], .001)
    for key, limit in (("rP", 1.e-9), ("dU", 1.e-7)):
        add(key, direct[key], _steps([t[key] for t in trials]), limit)
    face_errors = abs(np.diff(faces, axis=0)).sum(axis=0)
    for z, error in enumerate(face_errors):
        add(f"face.{z}", faces[0, z] if equilibrium is not None else 0., error, .05)
    for label in ("mean_products", "phase_products"):
        b = [t[label] for t in trials]
        if any(entry.keys() != b[0].keys() for entry in b):
            raise ValueError("inconsistent channels or balances")
        for key in _CURRENT+_POWER:
            uncertainty = _steps([u[key] for u in b])
            if key == "spread":
                uncertainty = max(uncertainty, 2*max(face_errors))
            if key.startswith("field_plus_"):
                terms = [key.removeprefix("field_plus_")]
                components = _steps([u["field"] for u in b])
                if key == "field_plus_fresh":
                    channels = [k for k in b[0] if k.startswith("channel_")]
                    if channels:
                        terms = channels
                components += sum(_steps([u[name] for u in b]) for name in terms)
                uncertainty = max(uncertainty, components)
            add(label+"."+key, b[0][key], uncertainty, .05 if key in _CURRENT else 5.e-5)
    failed = [k for k, v in measures.items() if v["left"] < 0]
    budget = dict(orders=orders, failed=failed, measures=measures, diagnostic_only=True)
    if limited:
        # Изменение квадратуры при одном ограничителе не измеряет
        # неопределённость продолжения пары на спорных интервалах.
        budget["unresolved_pair_intervals"] = limited
    return budget

def phase_peak_screen(result, contour, *, equilibrium=None):
    """Сравнить локальные разности правил с оставшимся запасом по листу и A.

    На каждой панели и диагонали берутся модули изменений дуги, изменения
    вещественного правила и разности двух последних приближений. Множитель
    заполнения для возможной пропущенной положительной массы ограничен
    единицей. Норма такой добавки в каждом кольце не превышает её следа.
    Невязки правил — эмпирический индикатор, без гарантии оценки сверху.
    Поиск пропущенной массы не заменяет проверку обеих инжекций в поле.
    """
    parent = result.get("parent")
    index = result.get("index")
    if (not parent or parent != contour.get("parent") or type(index) is not int or index < 1
            or type(contour.get("index")) is not int or index != contour["index"]):
        raise ValueError("different phase source or step")
    for name in ("arcs", "real"):
        lo, hi = contour[name]
        if not 0 < lo < hi:
            raise ValueError("invalid contour orders")
    trials = result["trials"]
    rows = contour["rings"]
    n = len(trials[0]["mass"])
    if [r["k"] for r in rows] != list(range(1, n+1)) or not n:
        raise ValueError("incomplete spectral rings")
    if min(r["panels"] for r in rows) <= 0 or len({r["panels"] for r in rows}) != 1:
        raise ValueError("inconsistent panel count")
    budget = phase_error_budget(result, equilibrium=equilibrium)
    terms = ["arc_change", "real_change", "arc_vs_fine"]
    sheet, matrix = 0., {}
    nz = len(trials[0]["profile"])
    for row in rows:
        if (equilibrium is not None) != ("fermi_change" in row):
            raise ValueError("different contour equilibrium")
        data = np.array([[row[k]["sheet_L1"], row[k]["local_L1"]] for k in terms])
        fermi = row["fermi_change"]["sheet_L1"] if equilibrium is not None else 0.
        metrics = np.r_[data.ravel(), fermi, row["negative_mass"], row["sum_error"]]
        if not np.isfinite(metrics).all() or np.min(metrics) < 0:
            raise ValueError("invalid panel discrepancy")
        sheet += float(data[:, 0].sum())+fermi
        matrix["mass."+str(row["k"])] = float(data[:, 1].sum()/np.sqrt(nz))
    extra = {k: sheet for k in ("number", "profile_L1", "integrals")}
    extra.update(matrix)
    left = {k: budget["measures"][k]["left"]-v for k, v in extra.items()}
    unresolved = [k for k, v in left.items() if v < 0]
    return dict(sheet=sheet, matrix=matrix, left=left, unresolved=unresolved, diagnostic_only=True)


def phase_step_evidence(row, verified, change, refinement, *, source, at_zero, equilibrium=None, contour=None):
    """Сверить один свободный шаг с независимым чтением и уточнениями.

    row принадлежит checks, verified — steps из verify_modular_phases.
    Оба берутся из той же подписанной сводки. change возвращает
    phase_evolution. Номер шага отсчитывается от единицы в данном каталоге.
    Ни повтор, ни обмен на старте свободным шагом не считаются.
    """
    if (len(source) != 64 or any(c not in "0123456789abcdef" for c in source)
            or refinement.get("parent") != source or type(row["i"]) is not int or row["i"] < 1
            or type(refinement.get("index")) is not int or refinement["index"] != row["i"]):
        raise ValueError("unbound phase measurement")
    m, direct = row["metrics"], refinement["trials"][0]
    if (verified["failures"] != row["failures"] or bool(verified["kms"]) != at_zero
            or ("kms" in m) != at_zero or at_zero != (equilibrium is not None)):
        raise ValueError("phase verification or equilibrium mismatch")

    def check(a, b, tol):
        a, b = np.asarray(a), np.asarray(b)
        if a.shape != b.shape or not np.all(abs(a-b) <= tol):
            raise ValueError("phase measurements disagree")

    check([verified["number"], direct["number"]], [m["I"]]*2, 1.e-10)
    check([verified["current"], direct["mean"]], [m["current_mean"]]*2, 1.e-7)
    check(row["current"], direct["faces"], 1.e-7)
    if not abs(np.asarray(row["profile"])-np.asarray(direct["profile"]).sum(axis=1)).sum() <= 1.e-10:
        raise ValueError("phase profile mismatch")
    for key, name, reference in (("B0", "mean_products", m), ("Bphi", "phase_products", row["energy"]["balance"])):
        check(verified[key], reference["field_plus_fresh"], 1.e-9)
        for k in _CURRENT+_POWER:
            check(reference[k], direct[name][k], 1.e-7 if k in _CURRENT else 1.e-9)
    failed = list(row["failures"])
    pending = []
    # У прежних независимых чтений нет раздельной проверки порогов.
    # Исходный порядок отказов сохраняем, решения по разные стороны
    # одного порога показываем явно даже при закрытом интеграле.
    if "direct_checks" in verified:
        failed.extend(verified["direct_checks"]["failed"])
        pending.extend("direct."+k for k in verified["direct_checks"]["disagreements"])
        pending.extend("unchecked."+k for k in verified["direct_checks"].get("unchecked", ()))

    def test(name, x, limit):
        if not np.isfinite(x):
            raise ValueError("nonfinite phase metric "+name)
        if abs(x) > limit and name not in failed:
            failed.append(name)

    for k in ("wn", "wp"):
        test("phase_"+k, verified[k], 1.e-8)
    for k in ("wn", "wp", "width", "dyson"):
        test(k, m[k], 1.e-8)
    for k in ("jump", "mean"):
        test(k, m[k], 1.e-10)
    test("psd", min(m["psd_relative"], 0.), 1.e-10)
    test("continuity_max", m["continuity_max"], .05)
    if set(change["lines"]) != {"n", "p", "L", "P", "sigma"}:
        raise ValueError("incomplete phase evolution")
    worst = max(change["potential"], *(v["worst"] for v in change["lines"].values()))
    check(worst, change["maximum"], 0.)
    test("state", worst, 1.e-8)
    if at_zero:
        test("kms", m["kms"], 1.e-10)
        for k, v in verified["kms"].items():
            test("kms_"+k, v, 1.e-10)
    identities = direct["identities"]
    if set(identities) != {"sigma", "L", "P", "used_n", "used_p", "fresh_n", "fresh_p", "mass", "face_current"}:
        raise ValueError("incomplete direct phase checks")
    for k, v in identities.items():
        if k == "face_current":
            test("response_"+k, v["physical_L1"], 1.e-7)
        else:
            test("response_"+k, v["relative"], 1.e-8)

    # На узком окне метод сравнения может не дать границы для внешних полюсов.
    # В этом случае сохраняем известные отказы и отдельно отмечаем пробел.
    budget = peaks = None
    if not refinement["tails"]["available"]:
        pending.append("tail")
    else:
        budget = phase_error_budget(refinement, equilibrium=equilibrium)
        failed.extend(budget["failed"])
        if budget.get("unresolved_pair_intervals"):
            pending.append("pair_intervals")
    if contour is None:
        pending.append("peaks")
    elif budget is not None:
        peaks = phase_peak_screen(refinement, contour, equilibrium=equilibrium)
        pending.extend("peaks."+k for k in peaks["unresolved"])
    return dict(index=row["i"], source=source, failed=list(dict.fromkeys(failed)), pending=pending,
                errors=budget, peaks=peaks, changes=change, diagnostic_only=True)
