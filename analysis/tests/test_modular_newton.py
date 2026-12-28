"""Бюджет подготовки и свободный хвост на искусственном журнале без вызова решателя."""
from copy import deepcopy
import math

import pytest
from test_modular import _point, _publish, _series, _sha, _toml

from qcl_negf_results.modular import _arrays, verify_modular
from qcl_negf_results.modular_history import history, solver_failures


def _metric(error, number=1.):
    return dict(I=number, wn=error, wp=error/2, width=error/4, mean=-error/32, rP=error/8, dU=error/16)


def _trial(calls, old, new, *, cut=0, accepted=True):
    trial = dict(alpha=2.**(-cut), calls=calls, accepted=accepted, valid=new is not None, clipped=0, amount=0.,
                 clip_max=0., clip_relative=0.)
    if new is None:
        return dict(trial, reason="invalid potential")
    return dict(trial, metrics=new, measurable=new["I"] > 0, merit=max(new["wn"], abs(1.-new["I"])),
                number_growth=abs(new["I"]-1.)-abs(old["I"]-1.))


def _newton():
    # Первый вызов F. Два Jv и две прямые пробы. Ещё один Jv, затем
    # отказ до вызова F и успешное сокращение шага. Итого 4 F + 3 Jv.
    initial, middle, final = _metric(.2, .875), _metric(.02, .99), _metric(1.e-13)
    reject = _trial(4, initial, _metric(.3), accepted=False)
    reject.update(clipped=1, amount=.2, clip_max=.2, clip_relative=.1)
    scales = dict(n=.125, p=.25, U=.5)
    gmres = dict(iterations=2, base=.25, ratio=.02, raw=.005, number=0., bordered=.005, stop="linear_tolerance")
    a = dict(outer=1, step=229, accepted=True, alpha=.5, previous=.2, merit=.02, metrics=middle,
             number_growth=abs(middle["I"]-1.)-.125, clip_max=.2, scales=scales, gmres=gmres,
             trials=[reject, _trial(5, initial, middle, cut=1)], f_calls=3, jv_calls=2, calls=5)
    b = dict(outer=2, step=231, accepted=True, alpha=.5, previous=.02, merit=1.e-13, metrics=final,
             number_growth=-abs(middle["I"]-1.), clip_max=0., scales=scales,
             gmres=dict(gmres, iterations=1, base=.025, raw=.0005, bordered=.0005),
             trials=[_trial(6, middle, None, accepted=False), _trial(7, middle, final, cut=1)],
             f_calls=4, jv_calls=3, calls=7)
    return dict(initial=initial, metrics=final, merit=1.e-13, history=[a, b], warmup=224, budget=818,
                f_calls=4, jv_calls=3, calls=7, accepted=2, status="prepared", reason="small raw residual",
                outer=32, krylov=128, linear_rtol=.03, backtracks=12)


def _sample(tmp_path, model="M5", shift=1):
    card, root = _point(tmp_path, shift, model=model)
    t = _series(card, root, free=8)
    request = t["request"]
    request.update(prepare="transfer_newton", steps=1042, accelerator="diagonal")
    t["iteration"] = dict(prepare="transfer_newton", accelerator="diagonal", steps=1042, free=8,
                          blend=.5, check_pairs=True)
    m = dict(_metric(.25, .75), after=1., amount=-.25, extension=0.)
    t["preparation"] = [dict(step=i, mode="transfer", mu=t["mu"], metrics=m.copy(),
                             mixing=dict(coeff=[1.], peak=1., amount=0., clipped=0)) for i in range(1, 225)]
    t.update(newton=_newton(), groups=dict(groups=1, rings=dict(groups=1, split=False)))
    first = t["checks"][0]
    first["metrics"].update(t["newton"]["metrics"])
    first.update(profile=[1., 0., 0.], failures=solver_failures(first["metrics"], shift))
    _number(t)
    card.write_bytes(_toml(request))
    t["input_sha256"] = _sha(card.read_bytes())
    return card, root, t


def _number(t):
    first = len(t["preparation"])+t["newton"]["calls"]+1
    for i, row in enumerate(t["checks"], first):
        row["step"] = i
    t["steps"] = t["checks"][-1]["step"]


def test_arnoldi_closure_uses_one_action(tmp_path):
    _, root, t = _sample(tmp_path)
    row = t["newton"]["history"][0]
    # Одно действие строит базис, второе прямо проверяет собранный шаг.
    row["gmres"].update(iterations=1, verified=True)
    assert history(t, _arrays(root, t))["newton"]["jv_calls"] == 3
    row["gmres"].pop("verified")
    with pytest.raises(ValueError):
        history(t, _arrays(root, t))


def test_closure_at_budget_limit():
    from qcl_negf_results.modular_newton import _gmres

    record = _newton()
    gmres = record["history"][0]["gmres"]
    gmres["stop"] = "unchecked_closure"
    assert _gmres(gmres, record["initial"], 2) == (2, None)
    with pytest.raises(ValueError):
        _gmres(gmres, record["initial"], 3)
    gmres.update(stop="linear_tolerance", verified=True)
    with pytest.raises(ValueError):
        _gmres(gmres, record["initial"], 2)


def test_complete_read_and_absolute_steps(tmp_path):
    card, root, t = _sample(tmp_path)
    _publish(root, t)
    report = verify_modular(card, root)
    h = report["history"]
    assert h["prepared"] == 231 and h["free"] == 8 and t["steps"] == 239
    n = h["newton"]
    assert n["status"] == "prepared" and n["calls"] == 7 and n["f_calls"] == 4 and n["jv_calls"] == 3
    assert n["outer"] == n["accepted"] == 2 and n["invalid"] == 1 and n["rejected"] == 2
    assert n["first_free_error"] == 0. and not n["first_free_mismatches"]
    assert "intermediate_step_matrices" in report["unverified"] and not n["intermediate_matrices_replayed"]
    t["checks"][0]["metrics"]["wn"] += 1.e-6
    t["checks"][0]["failures"] = solver_failures(t["checks"][0]["metrics"], 1)
    _publish(root, t)
    report = verify_modular(card, root)
    assert "newton_first_free" in report["diagnostic_failures"]
    assert report["history"]["newton"]["first_free_mismatches"] == {"wn": pytest.approx(1.e-6)}


@pytest.mark.parametrize("model,parts,total", [("M8", (62, 62, 62), 422), ("M6", (60, 60, 60, 53), 470)])
def test_joint_budget_and_transfer_depth(tmp_path, model, parts, total):
    # Счётчики F и Jv в сумме соответствуют контрольным сериям.
    # Распределение Jv по итерациям и сами невязки здесь искусственные.
    _, root, t = _sample(tmp_path, model)
    t["request"]["history"] = 10
    for row in t["preparation"]:
        count = min(row["step"], 10)
        row["mixing"]["coeff"] = [1./count]*count
        row["mixing"]["peak"] = 1./count
    t["preparation"][-1]["mixing"].update(peak=51., coeff=[0.]*9+[1.])
    n = t["newton"]
    previous, final = n["initial"], n["metrics"]
    log = []
    for i, it in enumerate(parts, 1):
        y = final if i == len(parts) else _metric(.2/10**i)
        jv, calls = sum(parts[:i]), sum(parts[:i])+i+1
        trial = _trial(calls, previous, y)
        gmres = dict(iterations=it, base=previous["wn"]*1.5, ratio=.01, raw=.015*previous["wn"],
                     number=0., bordered=0., stop="linear_tolerance")
        log.append(dict(outer=i, step=224+calls, accepted=True, alpha=1., previous=previous["wn"],
                        metrics=y, merit=y["wn"], number_growth=trial["number_growth"], clip_max=0.,
                        scales=dict(n=.1, p=.2, U=.5), gmres=gmres, trials=[trial],
                        calls=calls, f_calls=i+1, jv_calls=jv))
        previous = y
    n.update(history=log, accepted=len(parts), f_calls=1+len(parts), jv_calls=sum(parts), calls=calls)
    _number(t)
    h = history(t, _arrays(root, t))
    assert h["newton"]["jv_calls"] == sum(parts)
    assert h["prepared"]+h["free"] == t["steps"] == total


@pytest.mark.parametrize("steps,length,ready", [(1042, 1, True), (2, 2, False), (224, 224, False), (224, 224, True)])
def test_skipped_newton_has_no_hidden_call(tmp_path, steps, length, ready):
    _, root, t = _sample(tmp_path)
    t["iteration"]["steps"] = t["request"]["steps"] = steps
    t["preparation"] = t["preparation"][:length]
    m = t["preparation"][-1]["metrics"]
    if ready:
        m.update(_metric(1.e-14), amount=0.)
    n = t["newton"]
    n.update(status="warmup_ready" if ready else "warmup_only", initial=m, metrics=m, merit=m["wn"],
             warmup=length, budget=steps-length, calls=0, f_calls=0, jv_calls=0, accepted=0, history=[])
    _number(t)
    files = _arrays(root, t)
    log = history(t, files)
    assert log["prepared"] == length and log["newton"]["first_free_error"] is None
    n["f_calls"] = 1
    with pytest.raises(ValueError, match="Newton counters"):
        history(t, files)


@pytest.mark.parametrize("budget,status", [(1, "budget"), (2, "budget"), (1, "prepared"), (7, "zero_number")])
def test_initial_call_is_always_charged(tmp_path, budget, status):
    _, root, t = _sample(tmp_path, "M8", -1)
    t["iteration"]["steps"] = t["request"]["steps"] = 224+budget
    n = t["newton"]
    m = _metric(.2)
    if status == "prepared":
        m = _metric(0.)
    if status == "zero_number":
        m = _metric(.2, 0.)
    n.update(initial=m, metrics=m, merit=max(m["wn"], abs(1.-m["I"])), budget=budget, accepted=0, history=[],
             status=status, calls=1, f_calls=1, jv_calls=0)
    _number(t)
    h = history(t, _arrays(root, t))
    assert h["prepared"] == 225 and h["newton"]["status"] == status


@pytest.mark.parametrize("stop", ["border_cancelled", "linear_failure", "budget", "line_search_failed"])
def test_failed_newton_keeps_last_accepted_state(tmp_path, stop):
    _, root, t = _sample(tmp_path, "M6")
    n = t["newton"]
    previous, row = n["history"]
    m = previous["metrics"]
    if stop == "linear_failure":
        info = dict(iterations=0, stop=stop)
    elif stop == "border_cancelled":
        c = 1.-m["I"]
        info = dict(iterations=0, stop=stop, number=c, ratio=1., base=math.hypot(.02, c), raw=.02, bordered=0.)
    else:
        info = dict(iterations=1, base=.02, raw=.01, number=.0, ratio=.5, bordered=.01,
                    stop="krylov_limit" if stop == "budget" else "invariant_space")
    if stop == "budget":
        t["iteration"]["steps"] = t["request"]["steps"] = 231
        n["budget"] = 7
    count = {"budget": 1, "line_search_failed": 13}.get(stop, 0)
    trials = [_trial(7+i, m, _metric(.1), cut=i, accepted=False) for i in range(count)]
    calls = 5+info["iterations"]+count
    row.update(step=224+calls, accepted=False, alpha=0., metrics=m, merit=.02, number_growth=0.,
               gmres=info, trials=trials, f_calls=3+count, jv_calls=2+info["iterations"], calls=calls)
    n.update(status=stop, accepted=1, calls=calls, f_calls=row["f_calls"], jv_calls=row["jv_calls"],
             metrics=m, merit=.02)
    _number(t)
    h = history(t, _arrays(root, t))
    assert h["prepared"] == 224+calls and h["newton"]["accepted"] == 1
    assert h["newton"]["status"] == stop and h["newton"]["diagnostic_failures"] == ["newton_first_free"]


@pytest.mark.parametrize("path,value", [
    ("newton.warmup", 223), ("newton.budget", 817), ("newton.krylov", 64),
    ("newton.linear_rtol", .04), ("newton.backtracks", 11), ("newton.outer", 33),
    ("newton.calls", 8), ("newton.f_calls", 3), ("newton.jv_calls", 4), ("newton.accepted", 1),
    ("newton.status", "budget"), ("newton.merit", 1.e-12),
    ("newton.history.0.step", 1), ("newton.history.1.outer", 1), ("newton.history.0.gmres.iterations", True),
    ("newton.history.0.gmres.base", .125), ("newton.history.1.gmres.stop", "krylov_limit"),
    ("newton.history.0.trials.0.accepted", True), ("newton.history.0.trials.1.alpha", .25),
    ("newton.history.0.trials.0.calls", 3), ("newton.history.0.trials.1.number_growth", 0.),
    ("newton.history.1.trials.0.calls", 8), ("newton.history.1.trials.0.reason", ""),
    ("newton.history.1.trials.1.measurable", False), ("newton.history.1.trials.1.merit", 0.),
    ("newton.history.0.clip_max", 0.), ("newton.history.0.scales.U", 0.),
    ("newton.history.1.previous", .2), ("newton.history.1.merit", 1.e-6),
    ("preparation.0.mode", "transfer_newton"), ("preparation.1.mu", .001), ("preparation.0.metrics.after", .4),
    ("preparation.2.metrics.extension", .4), ("preparation.0.mixing.coeff", [1., 0.]),
    ("groups.groups", 2), ("groups.rings.groups", 2), ("groups.rings.split", True),
    ("steps", 232), ("checks.0.step", 225), ("checks.7.step", 246),
])
def test_reject_edited_history(tmp_path, path, value):
    _, root, original = _sample(tmp_path)
    t = deepcopy(original)
    node = t
    *parents, field = path.split(".")
    for key in parents:
        node = node[int(key) if key.isdigit() else key]
    node[field] = value
    with pytest.raises(ValueError, match="modular"):
        history(t, _arrays(root, t))


@pytest.mark.parametrize("model,shift", [("M3", 1), ("M4", 1), ("M5", 0)])
def test_domain(tmp_path, model, shift):
    _, root, t = _sample(tmp_path, model, shift)
    with pytest.raises(ValueError, match="Newton model"):
        history(t, _arrays(root, t))


def test_presence_and_accelerator_are_bound_to_request(tmp_path):
    _, root, t = _sample(tmp_path)
    files = _arrays(root, t)
    t["request"]["accelerator"] = t["iteration"]["accelerator"] = "none"
    with pytest.raises(ValueError, match="Newton model"):
        history(t, files)
    t["request"]["prepare"] = "transfer"
    with pytest.raises(ValueError, match="Newton presence"):
        history(t, files)
    t["request"]["prepare"] = "transfer_newton"
    del t["newton"]
    with pytest.raises(ValueError, match="Newton presence"):
        history(t, files)
