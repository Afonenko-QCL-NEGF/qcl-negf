"""Полная оценка полевой пробы Ньютона. Искусственные журналы и малая цепь БДД."""
from copy import deepcopy
import json
import math
import shutil

import numpy as np
import pytest

from qcl_negf_results.modular import verify_modular
from qcl_negf_results.modular_groups import _direct, _errors, _support, _transfers
from qcl_negf_results.modular_history import solver_failures
from qcl_negf_results.modular_kernels import read_kernels
from qcl_negf_results.modular_newton import verify_newton
from qcl_negf_results.modular_newton_score import direct_improved
from test_modular import _publish, _read, _sha, _toml
from test_modular_fill_start import _get
from test_modular_kernels import _raw
from test_modular_newton import _metric, _number, _sample, _trial
from test_modular_phase_transfer import _write_files
from test_modular_resolved_la import _step, _write_kernel


def _direct_record(m, *, window=.002, **more):
    # Отдельная шкала копирует только заданные значения физических
    # допусков. Знаки полей сохраняются в сырой записи.
    limits = dict(rP=1.e-9, mean=1.e-10, dU=1.e-7, wn=1.e-8, wp=1.e-8, width=1.e-8, dyson=1.e-8,
                  jump=1.e-10, spread=.05, seam_L1=.05, continuity_L1=.05, collision_used=.05,
                  collision_fresh=.05, continuity_max=.05, field_plus_used=5.e-5, field_plus_fresh=5.e-5,
                  energy_continuity=5.e-5, seam_power=5.e-5)
    x = {key: float(m.get(key, 0.)) for key in limits}
    x.update(I=float(m["I"]), psd_relative=float(m.get("psd_relative", 1.e-9)), window=window, **more)
    values = {key if key != "rP" else "poisson": abs(x[key])/limit for key, limit in limits.items()}
    values.update(direct_number=abs(x["I"]-1.)/1.e-10, psd=max(-x["psd_relative"], 0.)/1.e-10)
    return dict(metrics=x, ratios=values, R=max(values.values()), W=window/1.e-3,
                failures=solver_failures(x, 1))


def _plan(t, steps):
    """Три координаты, пять энергий, два кольца, один класс из девяти периодов."""
    t["request"].update(newton_acceptance="direct", save_free=True, steps=steps, free=8)
    t["iteration"].update(newton_acceptance="direct", steps=steps)
    t["operator"] = dict(backend="band", periods=5, phases=17, tails=0, dispersion="causal", quadrature="centres")
    chain = 2*84816+3888+6000
    model = t["model"]
    extra = sum(model[k] for k in ("impurity", "ifr", "alloy"))
    kernels = 6768+24*extra+32*int(model["ifr"])
    size = (19+2*extra)*1440+2592+3520+chain
    required = size+kernels+16128+2**20
    t["storage"] = dict(history=0, matrix=1440, kernel_bytes=1800, required_bytes=size+1800)
    t["plan"] = dict(nz=3, ne=5, nk=2, shift=t["shift"], periods=5, pad=2, history=0, modes=0,
                     step=t["axes"]["step"], voltage=t["voltage"], matrix=1440, kernel_bytes=kernels,
                     classes=1, lengths=[5], chain_bytes=chain, required_bytes=required,
                     newton_acceptance=dict(extra_bytes=16777216, disk_bytes=16777216))
    dim = max(0, min(63, steps-226))
    memory = required+16777216+8*63*(dim+16)+8*(dim+2)*(6*dim+16)
    disk = 8*76032+kernels+2*16777216+2048*14+(steps+8)*(32768+384)
    t["environment"] = dict(julia_threads=1, required_memory_bytes=memory, required_disk_bytes=disk,
                            available_disk_bytes=2**29, additional_safe_bytes=2**29)


def _journal(tmp_path):
    _, _, t = _sample(tmp_path)
    _plan(t, 1042)
    t.update(kernel_witness={}, free_files=[{} for _ in range(7)])
    n = t["newton"]
    a, b = n["history"]
    n["acceptance"] = "direct"
    n["initial_direct"] = _direct_record(n["initial"])
    # Максимум семи сырых уменьшился, а ошибка мощности выросла.
    trial = _trial(4, n["initial"], _metric(.1), accepted=False)
    trial.update(clipped=1, amount=.2, clip_max=.2, clip_relative=.1,
                 direct=_direct_record(trial["metrics"], energy_continuity=-1.e5))
    a["trials"][0] = trial
    for row in (a, b):
        row["direct"] = _direct_record(row["metrics"])
        row["trials"][-1]["direct"] = deepcopy(row["direct"])
    n["direct"] = deepcopy(b["direct"])
    first = t["checks"][0]
    first.update(metrics=deepcopy(n["direct"]["metrics"]), failures=list(n["direct"]["failures"]))
    return t


def test_both_scores_and_each_rejected_or_shortened_trial(tmp_path):
    t = _journal(tmp_path)
    x = t["newton"]["history"][0]["trials"][0]
    report = verify_newton(t)
    assert x["merit"] < .2 and x["direct"]["R"] > report["initial_R"]
    assert report["calls"] == 7 and report["accepted"] == 2 and report["invalid"] == 1
    assert report["R"] < 1 and report["W"] == 2. and report["status"] == "prepared"
    assert report["free_scores"][0]["failures"] == ["window"] and report["R8"] > 1.
    assert report["first_free_identical"] and not report["intermediate_matrices_replayed"]
    assert report["free_unverified_metrics"] == ["dyson", "continuity_max"]
    json.dumps(report, allow_nan=False)


def test_wrong_decision_and_lost_window(tmp_path):
    t = _journal(tmp_path)
    n = t["newton"]
    a, b = n["history"]
    rejected, accepted = a["trials"]
    rejected["accepted"] = True
    with pytest.raises(ValueError, match="trial decision"):
        verify_newton(t)
    rejected["accepted"] = False
    # Прежняя неудача окна не мешает R уменьшаться. Уже прошедшее
    # окно нельзя испортить даже при большом улучшении остальных строк.
    n["initial_direct"] = _direct_record(n["initial"], window=.001)
    with pytest.raises(ValueError, match="trial decision"):
        verify_newton(t)
    a["direct"] = _direct_record(a["metrics"], window=.0002)
    accepted["direct"] = deepcopy(a["direct"])
    with pytest.raises(ValueError, match="trial decision"):
        verify_newton(t)
    # Не пропускаем подготовку по одной сырой невязке при R > 1.
    n["initial_direct"] = _direct_record(n["initial"])
    x = _direct_record(n["metrics"], window=.0002, seam_power=.0001)
    n["direct"] = b["direct"] = b["trials"][-1]["direct"] = x
    with pytest.raises(ValueError, match="early stop"):
        verify_newton(t)


def test_nested_score_and_budget_edits(tmp_path):
    original = _journal(tmp_path)
    cases = [
        ("newton.acceptance", "raw"), ("iteration.newton_acceptance", True),
        ("request.newton_acceptance", "raw"), ("operator.newton_acceptance", "direct"),
        ("request.save_free", False), ("request.check_pairs", False), ("request.anderson", "joint"),
        ("request.save_history", False), ("request.start_fraction", 1.), ("request.offset", True),
        ("request.mass_order", 4), ("request.dispersion", "truncated"),
        ("plan.newton_acceptance.extra_bytes", 0), ("plan.newton_acceptance.disk_bytes", 16777215),
        ("environment.required_memory_bytes", original["environment"]["required_memory_bytes"]-1),
        ("environment.required_disk_bytes", original["environment"]["required_disk_bytes"]-1),
        ("environment.additional_safe_bytes", 100), ("environment.available_disk_bytes", 100),
        ("newton.initial_direct.ratios.poisson", 0.), ("newton.initial_direct.ratios.psd", 5.),
        ("newton.initial_direct.ratios.window", 2.), ("newton.initial_direct.R", 0.),
        ("newton.initial_direct.W", 0.), ("newton.initial_direct.metrics.kms", 0.),
        ("newton.initial_direct.metrics.wn", True), ("newton.initial_direct.metrics.I", float("inf")),
        ("newton.initial_direct.metrics.mean", abs(original["newton"]["initial"]["mean"])),
        ("newton.initial_direct.metrics.spread", -1.),
        ("newton.history.0.previous", math.nextafter(.2, 0.)),
        ("newton.history.1.trials.1.merit", math.nextafter(1.e-13, 0.)),
        ("newton.history.0.trials.0.direct.metrics.energy_continuity", -1.),
        ("newton.history.0.trials.0.direct.failures", []),
        ("newton.history.0.direct.W", 0.), ("newton.history.1.trials.0.direct", {}),
        ("newton.direct.W", 3.), ("checks.0.metrics.collision_fresh", -1.e-12),
        ("checks.0.metrics.window", math.nextafter(.002, 0.)), ("checks.0.failures", []),
    ]
    for path, value in cases:
        t = deepcopy(original)
        row = t
        *parents, field = path.split(".")
        for key in parents:
            row = row[int(key) if key.isdigit() else key]
        row[field] = value
        with pytest.raises(ValueError, match="Newton"):
            verify_newton(t)


def test_failed_line_search_and_last_retained_score(tmp_path):
    t = _journal(tmp_path)
    n = t["newton"]
    a, b = n["history"]
    # Последнее действие — явный отказ из-за большего R. Возврат
    # однозначно задаётся первой принятой пробой, включая оба знака.
    _plan(t, 231)
    retained = a["metrics"]
    failed = _trial(7, retained, _metric(.01), accepted=False)
    failed["direct"] = _direct_record(failed["metrics"], field_plus_fresh=-2.e5)
    b.update(accepted=False, alpha=0., trials=[failed], metrics=retained, merit=a["merit"],
             number_growth=0., direct=deepcopy(a["direct"]))
    n.update(status="budget", accepted=1, budget=7, metrics=retained, merit=a["merit"],
             direct=deepcopy(a["direct"]))
    t["checks"][0].update(metrics=deepcopy(n["direct"]["metrics"]), failures=list(n["direct"]["failures"]))
    r = verify_newton(t)
    assert r["status"] == "budget" and r["accepted"] == 1 and r["R"] == a["direct"]["R"]
    n["direct"] = failed["direct"]
    with pytest.raises(ValueError, match="rollback"):
        verify_newton(t)
    n["direct"] = a["direct"]
    b["direct"] = failed["direct"]
    with pytest.raises(ValueError, match="retained direct"):
        verify_newton(t)


def _signed(tmp_path, *, shift=1, ready=True, model="M5"):
    """На малых матрицах подписываем реальную цепочку из восьми входов."""
    card, root, t = _sample(tmp_path, model=model, shift=shift)
    _plan(t, 225)
    cfg = tmp_path/"base/equilibrium.toml"
    cfg.write_bytes(cfg.read_bytes()+b"bdd_periods=5\n")
    t["configuration"]["bdd_periods"] = 5
    t["passport"]["resolved_physics"]["physical"]["position_origin"] = "0.3e-9 m"
    t["base_sha256"] = _sha(cfg.read_bytes())
    t["channels"] = {"LO": {}, "acoustic": {}}
    if model == "M8":
        t["channels"].update(impurity={}, alloy={}, IFR={})
    area = dict(t, plan=dict(offgrid={"step": t["axes"]["step"]}))
    c = .005*(1+np.arange(6)).reshape(3, 1, 2, 1)
    t["kernel_witness"] = _write_kernel(root, area, 1, c, False)
    kernels = read_kernels(root, t)
    t.update(checks=[], free_files=[])
    if ready:
        t["preparation"] = t["preparation"][:1]
        t["preparation"][0]["metrics"].update(_metric(1.e-14), amount=0.)
    # Только маленькие 27x27 для прямых обращений первой и последней
    # матриц. Остальные проходы проверяют чтение, рассеяние и стыки.
    unit = np.eye(3, dtype=complex)[:, :, None, None]*np.ones((5, 2))
    used = dict(used_n=.2*unit, used_p=.3*unit, used_U=np.zeros(3))
    for i in range(1, 9):
        # У перечислителя событий указываем единственную фазу сетки.
        point = dict(t, request=dict(t["request"], offgrid=1))
        files = _step(point, used, kernels, dense=i in (1, 8))
        t.update({key: point[key] for key in ("metrics", "channels", "window")})
        records = _write_files(root if i == 8 else root/f"free_{i}", files)
        if i == 8:
            t["mode_files"] = records
        else:
            t["free_files"].append(records)
        m = t["metrics"]
        t["checks"].append(dict(mode="free", metrics=m, failures=solver_failures(m, shift), tail=0,
                                mu=t["mu"], profile=files["profile"], current=files["current"]))
        used = {"used_"+key: files["fresh_"+key] for key in ("n", "p", "U")}
    # Задаём совместимое свидетельство для отдельного контроля связности.
    graph, _, labels, rings, support = _support(t, kernels)
    bins, _, rows, moments = _direct(t, files, labels, rings)
    channels, transfers, exchange, events = _transfers(t, files, labels, support)
    errors = _errors(t, bins, channels, rows, moments, events, labels, None)
    t["groups"] = dict(graph, channels=channels, transfers=transfers, exchange=exchange, errors=errors, **bins)
    first = t["checks"][0]["metrics"]
    direct = _direct_record(first, window=float(first["window"]))
    m = {key: first[key] for key in _metric(0.)}
    merit = max(abs(v-int(k == "I")) for k, v in m.items())
    t["newton"].update(acceptance="direct", initial_direct=deepcopy(direct), direct=direct,
                       initial=deepcopy(m), metrics=m, merit=merit, status="budget", reason="one F",
                       history=[], accepted=0, warmup=len(t["preparation"]), budget=1,
                       calls=1, f_calls=1, jv_calls=0)
    _number(t)
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    _publish(root, t)
    return card, root


@pytest.mark.parametrize("shift,ready,model", [(1, True, "M5"), (-1, False, "M8")])
def test_signed_first_free_with_both_warmup_lengths(tmp_path, shift, ready, model):
    card, root = _signed(tmp_path, shift=shift, ready=ready, model=model)
    report = verify_modular(card, root, green=True)
    h = report["history"]
    n = h["newton"]
    assert n["warmup"] == (1 if ready else 224) and n["budget"] == n["f_calls"] == 1
    assert h["prepared"] == n["warmup"]+1 and h["matrix_steps_checked"] == 8
    first = n["first_free_replay"]
    assert first["checked_arrays"] == 12 and first["checked_readings"] == 19 and first["checked_ratios"] == 18
    assert first["unverified_metrics"] == ["dyson", "continuity_max"] and first["diagonal_nonnegative"]
    assert first["R"] == first["recorded_R_same_subset"] and first["W"] == n["W"]
    assert not first["threshold_changes"]
    assert h["earlier_free"][0]["green_samples"]["max_error"] < 1.e-10
    assert {"newton_trial_matrices", "newton_jacobian_actions"} <= set(report["unverified"])
    json.dumps(report, allow_nan=False)
    t = _read(root)
    t["newton"].update(calls=0, f_calls=0, status="warmup_ready")
    _number(t)
    _publish(root, t)
    with pytest.raises(ValueError, match="Newton counters"):
        verify_modular(card, root)


def test_signed_matrix_and_first_window_substitution(tmp_path):
    card, root = _signed(tmp_path)
    original = _read(root)
    t = deepcopy(original)
    # Правдоподобно изменённое окно одновременно в обеих оценках
    # и первой строке журнала. Матрицы всё ещё указывают старое окно.
    m = t["checks"][0]["metrics"]
    m["window"] += .001
    direct = _direct_record(m, window=m["window"])
    t["newton"].update(direct=direct, initial_direct=deepcopy(direct))
    _publish(root, t)
    with pytest.raises(ValueError, match="modular window"):
        verify_modular(card, root)
    t = deepcopy(original)
    row = t["free_files"][0]
    folder = root/"free_1"
    n = _get(folder, row, "used_n")
    n[0, 1, 0, 0] = 1.e-300
    row["used_n"] = _raw(folder/"used_n.bin", n)
    _publish(root, t)
    with pytest.raises(ValueError, match="Newton direct sign"):
        verify_modular(card, root)


def test_signature_and_attachment_to_real_request(tmp_path):
    card, root = _signed(tmp_path)
    original = _read(root)
    for name in ("request", "iteration", "plan"):
        t = deepcopy(original)
        del t[name]["newton_acceptance"]
        _publish(root, t)
        with pytest.raises(ValueError, match="request|markers"):
            verify_modular(card, root)
    t = deepcopy(original)
    del t["request"]
    _publish(root, t)
    with pytest.raises(ValueError, match="Newton direct request"):
        verify_modular(card, root)
    t = deepcopy(original)
    t["plan"]["chain_bytes"] -= 1
    _publish(root, t)
    with pytest.raises(ValueError, match="chain budget"):
        verify_modular(card, root)


def test_boundary_disagreements_and_missing_dyson_are_explicit(tmp_path):
    card, root = _signed(tmp_path)
    t = _read(root)
    first = t["checks"][0]
    m = first["metrics"]
    # Изменение меньше допуска повторного чтения. Тем не менее меняется
    # строгий знак неравенства допуска прямой постановки.
    jump = m["jump"]
    assert 0. < jump < 1.e-10
    m.update(jump=1.e-10+.5*jump, dyson=1.e6)
    d = _direct_record(m, window=m["window"])
    first["failures"] = d["failures"]
    t["newton"].update(direct=d, initial_direct=d)
    _publish(root, t)
    report = verify_modular(card, root)
    n = report["history"]["newton"]
    replay = n["first_free_replay"]
    assert replay["R"] == replay["recorded_R_same_subset"] < n["R"]
    assert len(replay["threshold_changes"]) == 1
    change = replay["threshold_changes"][0]
    assert change["criterion"] == "jump" and change["recorded_failed"] and not change["replay_failed"]
    assert change["recorded_ratio"] > 1. > change["replay_ratio"]
    assert "newton_first_free_threshold" in report["diagnostic_failures"]


def test_signed_parent_replays_its_own_first_step(tmp_path):
    card, root = _signed(tmp_path)
    parent = shutil.copytree(root, tmp_path/"prior")
    saved, t = _read(parent), _read(root)
    t.update(previous_sha256=_sha((parent/"summary.toml").read_bytes()), restart_mode="used")
    _publish(root, t)
    report = verify_modular(card, root, restart=parent)
    assert report["restart"]["parent_direct_input"]["checked_readings"] == 19
    assert not report["restart"]["input_verified"]  # Матрицы разогрева не записаны.
    row = saved["free_files"][0]
    folder = parent/"free_1"
    p = _get(folder, row, "used_p")
    p[1, 0, 0, 0] = 1.e-300
    row["used_p"] = _raw(folder/"used_p.bin", p)
    _publish(parent, saved)
    t["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    _publish(root, t)
    with pytest.raises(ValueError, match="Newton direct sign"):
        verify_modular(card, root, restart=parent)


def test_exact_armijo_boundary_and_already_small_R():
    before = dict(R=2., W=1.)
    after = dict(R=1.9999, W=1.)
    assert direct_improved(before, after, .5)
    assert not direct_improved(before, dict(after, R=math.nextafter(1.9999, 2.)), .5)
    assert not direct_improved(before, dict(after, W=math.nextafter(1., 2.)), .5)
    assert direct_improved(dict(R=1., W=2.), dict(R=math.nextafter(1., 0.), W=3.), 1.)
    assert not direct_improved(dict(R=1., W=2.), dict(R=1., W=0.), 1.)
