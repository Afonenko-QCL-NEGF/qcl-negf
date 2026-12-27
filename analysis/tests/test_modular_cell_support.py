"""Журналы и подписанные файлы недостижимой массы на панелях."""
from bisect import bisect_left
from copy import deepcopy
import json
import math

import numpy as np
import pytest

from qcl_negf_results.equilibrium_matsubara import _poisson
from qcl_negf_results.modular import verify_modular
from qcl_negf_results.modular_cell_history import verify_cell_history
from qcl_negf_results.modular_cell_panels import panel_rules
from qcl_negf_results.modular_cell_support import _base_cost
from qcl_negf_results.modular_cells import verify_cell_plan
from qcl_negf_results.modular_history import solver_failures
from qcl_negf_results.modular_observables import _integrals
from test_modular import _publish, _read, _sha, _toml
from test_modular_cell_candidates import _point, _record
from test_modular_cell_consistency import _node
from test_modular_cell_moments import _summary
from test_modular_cell_panels import _synthetic
from test_modular_kernels import _raw, _sample
from test_modular_phase_transfer import _write_files

_EPS = math.ulp(1.)
_EXTREMA = ("high_min", "high_max", "union_min", "union_max")


def _support(t, cell, level=5, *, e=1, mass=1.):
    """На дугах один атом в центре. Вещественные отсчёты тождественно нулевые."""
    a, p = t["axes"], cell["panels"]
    n = (a["nz"]+1)*a["ne"]*a["nk"]
    rules = panel_rules(p["bounds"], p["orders"], level)
    high = cell["nodes"]
    union = sorted({0., *high, *(x for x, _ in rules.shifted)})
    supports = {}
    for key, nodes in (("high", high), ("combined", union)):
        j = bisect_left(nodes, 0.)
        x, y = nodes[j-1], nodes[j]
        gap = dict(e=1, k=1, component=1, left=x, right=y, flag=False, value=0., lower=0., uncertainty=512*_EPS)
        peak = dict(e=e, k=1, component=1, minimum=0., maximum=0., side="above", flag=True,
                    value=mass, uncertainty=128*_EPS, lower=mass-128*_EPS)
        supports[key] = dict(nodes=len(nodes), components=n, invalid_low=0, invalid_high=0, invalid_values=0,
                             gaps=0, unreachable=2, coverage_verified=False, mass=peak, gap=gap)
    return supports


def _budget(t):
    # 3 ячейки, 5 энергий и 2 кольца. Основная геометрия трёх периодов
    # для базиса, в БДД пять периодов. У родителя может быть другой pad.
    a, it, env = t["axes"], t["iteration"], t["environment"]
    free, shift = it["free"], t["shift"]
    pad, matrix = 2*abs(shift), 1440
    size = 19*matrix+288*(5+2*pad)+80*44
    # В БДД для длины n стоимость пространства равна 16*(549+528*n).
    # Две копии рабочих буферов и одна геометрия, две ковариации.
    kernel, chain = 12912, 268224 if shift else 163392
    t["storage"] = dict(matrix=matrix, kernel_bytes=1500, required_bytes=size+chain+1500, history=0)
    base = size+kernel+chain+16*9*9*12+64*3*3+2**20
    # Длина FFT при pad=0 равна 9, при pad=2 следующая после 13 равна 15.
    fft = 9 if not pad else 15
    contour = 16*(18*(10+2*pad)+15*fft+552)+3072
    moment = 28*matrix+320+1536+144
    candidate = 2**20+16*(64*9+512*3)+110*1024
    support = 2**20+64*40
    extra = contour+36*(144+32)*10+160+128*32**2+2**20+moment+candidate+support
    n = free+it["steps"]
    logs = n*(6*2**14+5*(4096+512)+32768+2**14)+free*31*(2**14+768)
    memory = base+extra+3*logs
    record = 7*matrix+320+96+65536
    copies = free if t["request"]["save_free"] else 1
    disk = copies*(2*record+10*matrix+160+2**14+32*40+2**14)+2*logs
    disk += kernel+2**24+2048*14+n*(2**15+128*3)
    env.update(required_memory_bytes=memory, required_disk_bytes=disk)
    cell = dict(level=5, guard_order=2, max_nodes=31, max_real=81, max_complex=12, rule="resonance",
                cell_moments=True, moment_bytes=moment, candidate_capacity=110, candidate_bytes=candidate,
                cell_support="audit", support_bytes=support, extra_bytes=extra, check="split_gauss_7_16")
    t["plan"] = dict(cell=cell, nz=3, ne=5, nk=2, shift=shift, voltage=t["voltage"], periods=5, step=a["step"],
                     classes=abs(shift) or 5, lengths=[5 if shift else 1], pad=pad, modes=0, history=0,
                     kernel_bytes=kernel, chain_bytes=chain, matrix=matrix, required_bytes=memory)


def _write_cell(folder, t, files, step):
    # Каждый сохранённый шаг имеет свою опору e.
    area = folder/"cell"
    centres = _write_files(area/"centres", files)
    high = np.zeros_like(files["G"])
    e = 1+step
    high[0, 0, e-1, 0] = 1.
    scale = math.sqrt(3.)
    moments = {f"{key}{j}": np.zeros_like(high)
               for key in ("real_L", "real_P", "low_m", "high_m") for j in (1, 2)}
    moments.update(low_edge=np.zeros((5, 2)), high_edge=np.zeros((5, 2)))
    point = _point(0., .5/scale, math.sqrt(384*_EPS*scale), e=e)
    p = _record((t, high, high, moments), [point])
    rules = panel_rules(p["bounds"], p["orders"], 5)
    record = dict(step=step, mode_files=centres, metrics=t["metrics"], channels=t["channels"], window=t["window"],
                  low=_raw(area/"low.bin", high), high=_raw(area/"high.bin", high),
                  moments={key: _raw(area/(key+".bin"), x) for key, x in moments.items()},
                  support={key: _raw(area/(key+".bin"), np.zeros((4, 5, 2))) for key in _EXTREMA})
    balance = dict.fromkeys(_node(0., 1., 0.)["balance"], 0.)
    powers = dict.fromkeys(t["channels"], 0.)
    rows = [dict(phase=x, weight=w, profile=[0.]*3, current=[0.]*4, balance=balance, powers=powers,
                 pair_error=0., dyson=0.) for x, w in rules.high]
    mass = dict(mass_error=1/scale, green_error=1/scale, peak=dict(e=e, k=1, value=1/scale))
    direct = dict.fromkeys(("L", "P", "wn", "wp", "width", "profile", "current", "power", "channel"), 0.)
    failures = ["empty_width", "weak_width", "kinetic_mass", "green_mass"]
    if p["reason"] != "planned":
        failures.append("panel_resolution")
    failures.append("support_mass")
    entry = dict(level=5, count=rules.max_real, change=direct, shifted=direct, mass=mass,
                 moments=_summary((t, files, high, high, moments), scale), failures=failures)
    guard = dict(dyson=0., scale=scale, points=12, empty_rings=2, weak=1, minimum_psd=0.,
                 guard_error=0., hermitian_error=0.)
    cell = dict(panels=p, level=5, compact=False, guard=guard, centre_mass=mass, count=rules.max_real,
                coverage_verified=False, history=[entry], reason="level_limit", gates=["quadrature"], direct=direct,
                rows=rows, nodes=[x for x, _ in rules.high], weights=[w for _, w in rules.high],
                energy=dict(balance=balance, powers=powers, pair_error=0., channel_gap=0.), roundoff=0.)
    cell["support"] = _support(t, cell, e=e, mass=1/scale)
    return cell, record


def _signed(tmp_path, *, shift=1, parent=None, free=2, save=True):
    card, root = _sample(tmp_path, model="M3", shift=shift, previous=parent, check=False)
    t = _read(root)
    base = tmp_path/"base/equilibrium.toml"
    base.write_bytes(base.read_bytes()+b"bdd_periods=5\n")
    t["configuration"]["bdd_periods"] = 5
    t["base_sha256"] = _sha(base.read_bytes())
    common = dict(quadrature="adaptive", cell_rule="resonance", cell_level=5, guard_order=2,
                  cell_moments=True, cell_support="audit")
    t["request"].update(common, free=free, save_free=save)
    t.update(iteration=dict(common, steps=0, prepare="none", free=free, blend=.5, check_pairs=False),
             operator=dict(common, phases=17, tails=0, dispersion="causal", periods=5, backend="band"),
             checks=[], cell_files=[], steps=free, projector_re=np.eye(3).ravel().tolist(), projector_im=[0.]*9,
             environment=dict(julia_threads=2, additional_safe_bytes=2**30, available_disk_bytes=2**30))
    _budget(t)
    if save:
        t["free_files"] = []
    card.write_bytes(_toml(t["request"]))
    t["input_sha256"] = _sha(card.read_bytes())
    files = {key: np.zeros((3, 3, 5, 2), complex) for key in ("L", "P", "G", "used_n", "used_p", "fresh_n", "fresh_p")}
    files.update(current=np.zeros(4), profile=np.zeros(3), face_current=np.zeros((4, 5, 2)), used_U=np.zeros(3))
    if parent is not None:
        files["used_U"] = np.fromfile(parent/"used_U.bin", "<f8")
    t["channels"] = {key: dict.fromkeys(v, 0.) for key, v in t["channels"].items()}
    for i in range(1, free+1):
        profile, flow, metrics, window = _integrals(t, files, np.eye(3))
        du, gauss = _poisson(t["passport"], files["used_U"], profile)
        files["fresh_U"] = files["used_U"]+du
        metrics.update(rP=gauss["r_P"], mean=gauss["mean"], dU=gauss["delta_U"], current_mean=0.,
                       dyson=0., continuity_max=0.)
        t.update(metrics=metrics, window=dict(by_ring=window, trace=3., variation=0.))
        folder = root if i == free else (root/f"free_{i}" if save else tmp_path/f"omitted_{shift}_{i}")
        cell, record = _write_cell(folder, t, files, i)
        t["checks"].append(dict(step=i, mu=t["mu"], mode="free", metrics=metrics, profile=profile,
                                current=flow["current"], cell=cell, tail=0,
                                failures=solver_failures(metrics, shift)+["quadrature"]))
        if i == free:
            t["mode_files"] = _write_files(folder, files)
        elif save:
            t["free_files"].append(_write_files(folder, files))
        if i == free or save:
            t["cell_files"].append(record)
        files["used_U"] = files["fresh_U"]
    _publish(root, t)
    return card, root


def test_signed_audit_all_saved_steps_and_field_change(tmp_path):
    card, root = _signed(tmp_path, shift=0)
    result = verify_modular(card, root)
    checks = [result["history"]["earlier_free"][0]["cell_replay"], result["cell_replay"]]
    for i, step in enumerate(checks, 1):
        assert step["checked_arrays"] == 28 and step["support_failures"] == ["support_mass"]
        assert step["support"]["verification"] and not step["support"]["coverage_verified"]
        assert step["support"]["combined"]["mass"]["e"] == i+1
        assert step["support"]["high"]["unreachable"] == 2
        assert step["support"]["observed"]["mean"]["actual"] == 0.
        assert step["support"]["observed"]["centre"]["actual"] == 0.
    assert "quadrature" in result["diagnostic_failures"] and "extrema_from_all_phases" in result["unverified"]
    card2, root2 = _signed(tmp_path, shift=1, parent=root)
    child = verify_modular(card2, root2, restart=root)
    assert child["restart"]["input_verified"] and not child["restart"]["same_bias"]
    assert [r["step"] for r in child["restart"]["parent_support"]] == [1, 2]
    json.dumps(child, allow_nan=False)


def _journal(*, free=True, compact=False):
    t, row, _, _ = _synthetic(exhausted=False)
    t["operator"].update(cell_support="audit")
    cell = row["cell"]
    cell["support"] = _support(t, cell, e=2)
    cell["reason"] = "level_limit"
    entry = cell["history"][0]
    entry["failures"] = ["support_mass"]
    if free:
        cell["gates"].insert(0, "quadrature")
    else:
        for key in ("rows", "nodes", "weights", "gates", "energy", "roundoff"):
            del cell[key]
    if compact:
        cell["compact"] = True
        for target in (cell["centre_mass"], entry["mass"]):
            del target["green_error"]
        for target in (cell["direct"], entry["change"], entry["shifted"]):
            for key in ("channel", "power", "current"):
                del target[key]
    return t["operator"], row


@pytest.mark.parametrize("free, compact", [(False, False), (False, True), (True, False)])
def test_support_failures_after_panel_and_absent_spectra(free, compact):
    op, row = _journal(free=free, compact=compact)
    cell = row["cell"]
    check = dict(free=free, compact=compact)
    assert verify_cell_history(op, row, **check) == cell.get("gates", [])
    cell["panels"]["summary"].update(status=2, ambiguous=1)
    for rec in cell["support"].values():
        rec.update(invalid_low=1, invalid_high=1, gaps=1)
        gap = rec["gap"]
        width = gap["right"]-gap["left"]
        gap.update(value=.01, flag=True, component=0, lower=(.01-gap["uncertainty"])/(width*width))
    entry = cell["history"][0]
    failures = ["panel_resolution", "support_invalid", "support_gap", "support_mass"]
    entry["failures"] = failures
    assert verify_cell_history(op, row, **check) == cell.get("gates", [])
    for replacement in (failures[1:], failures[:-1], failures[::-1], failures+["support_invalid"]):
        entry["failures"] = replacement
        with pytest.raises(ValueError, match="level failures"):
            verify_cell_history(op, row, **check)


def test_no_support_signal_is_not_coverage():
    op, row = _journal()
    cell = row["cell"]
    for rec in cell["support"].values():
        rec["unreachable"] = 0
        rec["mass"].update(e=1, flag=False, side="none", lower=0., maximum=1., value=-.2)
        rec["gap"]["value"] = -.1
    cell["history"][0]["failures"] = []
    cell["reason"] = "consistent"
    cell["gates"].remove("quadrature")
    assert verify_cell_history(op, row, free=True, compact=False) == cell["gates"]
    assert cell["coverage_verified"] is False
    cell["support"]["high"]["mass"]["value"] = .2
    with pytest.raises(ValueError, match="mass flag"):
        verify_cell_history(op, row, free=True, compact=False)


@pytest.mark.parametrize("name", [
    "missing", "extra", "type", "disabled", "hidden", "nodes", "components", "flag", "coverage", "low",
    "negative", "peak", "count", "zero", "left", "missing_centre", "side", "lower", "unsigned", "uncertainty",
    "value", "nested", "sign", "minimum", "growth", "trace", "bounds", "wrong_min", "reason", "gates", "suffix"])
def test_bad_short_witness(name):
    op, row = _journal()
    cell = row["cell"]
    s = cell["support"]
    hi, combined = s["high"], s["combined"]
    gap, mass = hi["gap"], hi["mass"]
    if name == "missing":
        del cell["support"]
    elif name == "extra":
        hi["unverified"] = []
    elif name == "type":
        hi["invalid_values"] = False
    elif name == "disabled":
        op["cell_support"] = "none"
    elif name == "hidden":
        del op["cell_support"]
    elif name in ("nodes", "components"):
        combined[name] += 1
    elif name == "flag":
        mass["flag"] = 1
    elif name == "coverage":
        combined["coverage_verified"] = True
    elif name == "low":
        hi["invalid_low"] = 1
    elif name == "negative":
        hi["invalid_high"] = -1
    elif name == "peak":
        mass["e"] = op["axes"]["ne"]+1
    elif name == "count":
        hi["unreachable"] = hi["components"]+1
    elif name == "zero":
        hi["unreachable"] = 0
    elif name == "left":
        gap["left"] -= .01
    elif name == "missing_centre":
        combined["gap"]["right"] = gap["right"]
    elif name == "side":
        mass["side"] = "none"
    elif name == "lower":
        mass["lower"] = math.nextafter(mass["lower"], math.inf)
    elif name == "unsigned":
        mass["value"] = -1.
    elif name == "uncertainty":
        gap["uncertainty"] = 0.
    elif name == "value":
        gap["value"] = math.nan
    elif name == "nested":
        mass["maximum"] = 1.
    elif name == "sign":
        mass["side"] = "below"
    elif name == "minimum":
        combined["mass"].update(value=.5, lower=.5-mass["uncertainty"])
    elif name == "growth":
        combined["mass"].update(maximum=.1, value=2., lower=2.-mass["uncertainty"])
    elif name == "trace":
        gap["component"] = 0
    elif name == "bounds":
        mass["component"] = op["axes"]["nz"]+1
    elif name == "wrong_min":
        mass["minimum"] = -.1
    elif name == "reason":
        cell["reason"] = "consistent"
    elif name == "gates":
        cell["gates"].remove("quadrature")
    else:
        cell["history"][0]["failures"] = []
    with pytest.raises(ValueError, match="modular cell"):
        verify_cell_history(op, row, free=True, compact=False)


def test_only_last_step_saved_but_all_summaries_checked(tmp_path):
    card, root = _signed(tmp_path, save=False)
    report = verify_modular(card, root)
    assert report["history"]["support"] == dict(preparation_rows=0, free_rows=2, saved_free_rows=1,
                                                coverage_verified=False, phase_matrices_saved=False)
    assert report["cell_replay"]["step"] == 2 and "intermediate_step_matrices" in report["unverified"]
    t = _read(root)
    t["checks"][0]["cell"]["support"]["combined"]["nodes"] += 1
    _publish(root, t)
    with pytest.raises(ValueError, match="support counts"):
        verify_modular(card, root)


def test_one_byte_budget_and_marker_changes(tmp_path):
    _, root = _signed(tmp_path)
    original = _read(root)
    verify_cell_plan(original)
    # Обе подписи бюджета на диске обязательны. Сверяем как недостаток,
    # так и увеличение объявленного резерва сверх плана Runner.
    for field in ("required_disk_bytes", "required_memory_bytes"):
        for delta in (-1, 1):
            t = deepcopy(original)
            t["environment"][field] += delta
            with pytest.raises(ValueError, match="support memory or disk"):
                verify_cell_plan(t)
    for name in ("support_bytes", "extra_bytes"):
        t = deepcopy(original)
        t["plan"]["cell"][name] -= 1
        with pytest.raises(ValueError, match="cell plan"):
            verify_cell_plan(t)
    for key in ("plan", "storage"):
        t = deepcopy(original)
        t[key]["required_bytes"] -= 1
        with pytest.raises(ValueError, match="support memory or disk"):
            verify_cell_plan(t)
    for name in ("request", "operator", "iteration", "plan"):
        t = deepcopy(original)
        obj = t[name] if name != "plan" else t["plan"]["cell"]
        del obj["cell_support"]
        with pytest.raises(ValueError, match="support markers"):
            verify_cell_plan(t)
    for field, value in (("cell_support", "none"), ("cell_support", True), ("quadrature", "centres"),
                         ("cell_level", 4), ("cell_moments", False), ("cell_rule", "fejer2")):
        t = deepcopy(original)
        t["request"][field] = value
        with pytest.raises(ValueError, match="support controls"):
            verify_cell_plan(t)
    t = deepcopy(original)
    t["request"]["start_fraction"] = .5
    with pytest.raises(ValueError, match="support memory or disk"):
        verify_cell_plan(t)
    fill = 2*1440+8*3
    t["environment"]["required_memory_bytes"] += fill
    t["environment"]["required_disk_bytes"] += fill+2**16
    verify_cell_plan(t)


def test_unrecorded_mode_and_resigned_peak(tmp_path):
    card, root = _signed(tmp_path, free=1)
    original = _read(root)
    t = deepcopy(original)
    del t["request"]
    _publish(root, t)
    with pytest.raises(ValueError, match="support request"):
        verify_modular(card, root)
    for field, value in (("unreachable", 1), ("invalid_low", 2)):
        t = deepcopy(original)
        t["checks"][-1]["cell"]["support"]["high"][field] = value
        _publish(root, t)
        with pytest.raises(ValueError, match="support"):
            verify_modular(card, root)
    for field, value in (("side", "below"), ("e", 1), ("component", 0)):
        t = deepcopy(original)
        t["checks"][-1]["cell"]["support"]["high"]["mass"][field] = value
        _publish(root, t)
        with pytest.raises(ValueError, match="support"):
            verify_modular(card, root)


def test_resigned_binary_axes_digest_and_fileset(tmp_path):
    card, root = _signed(tmp_path, free=1)
    original = _read(root)
    for field, value in (("element", "ComplexF64"), ("shape", [4, 2, 5]), ("sha256", "0"*64)):
        t = deepcopy(original)
        t["cell_files"][0]["support"]["high_min"][field] = value
        _publish(root, t)
        with pytest.raises(ValueError, match="support file|SHA|sha256"):
            verify_modular(card, root)
    for field in ("high_max", "union_max", "support"):
        t = deepcopy(original)
        record = t["cell_files"][0]
        if field == "support":
            del record[field]
        else:
            del record["support"][field]
        _publish(root, t)
        with pytest.raises(ValueError, match="support file|cell file record"):
            verify_modular(card, root)
    _publish(root, original)
    area = root/"cell"
    for src, dst in (("union_min.bin", "unregistered.bin"), ("high_max.bin", "high_min.bin")):
        path = area/dst
        if path.exists():
            path.unlink()
        path.symlink_to(area/src)
        with pytest.raises(ValueError, match="cell directory|support file"):
            verify_modular(card, root)
        path.unlink()


def test_resigned_earlier_extrema_detected_on_restart(tmp_path):
    _, parent = _signed(tmp_path, shift=0)
    card, root = _signed(tmp_path, parent=parent)
    first, child = _read(parent), _read(root)
    fake = np.zeros((4, 5, 2))
    fake[0, 0, 0] = 1.
    first["cell_files"][0]["support"]["high_max"] = _raw(parent/"free_1/cell/high_max.bin", fake)
    _publish(parent, first)
    child["previous_sha256"] = _sha((parent/"summary.toml").read_bytes())
    _publish(root, child)
    with pytest.raises(ValueError, match="cell support"):
        verify_modular(card, root, restart=parent)


def test_indeterminate_signal_kept_separate_from_solver_gates(tmp_path, monkeypatch):
    from qcl_negf_results import modular_cell_envelope

    _, parent = _signed(tmp_path, shift=0)
    card, root = _signed(tmp_path, parent=parent)
    replay = modular_cell_envelope.verify_cell_envelope

    def uncertain_first(*args):
        report = replay(*args)
        if report["high"]["mass"]["e"] == 2:
            report["verification"] = False
        return report

    monkeypatch.setattr(modular_cell_envelope, "verify_cell_envelope", uncertain_first)
    report = verify_modular(card, root, restart=parent)
    assert {"support_rounding", "parent_support_rounding"} <= set(report["diagnostic_failures"])
    assert "support_rounding" in report["history"]["earlier_free"][0]["diagnostic_failures"]
    assert report["cell_replay"]["support"]["verification"]
    assert report["cell_replay"]["gates"] == ["quadrature"]
    assert [r["verification"] for r in report["restart"]["parent_support"]] == [False, True]


@pytest.mark.parametrize("shift, modes, backend, chain", [
    (0, 0, "band", 49635696), (1, 0, "band", 965190000), (-1, 0, "band", 965190000),
    (0, 5, "band", 53121936), (0, 8, "band", 61038336),
    (0, 0, "direct", 59867456), (0, 5, "direct", 49447616), (0, 8, "direct", 53841056)])
def test_chain_cost_without_large_matrices(shift, modes, backend, chain):
    # Только размеры. Для 5 функций Ванье к 48383216 байтам старой
    # полосной схемы добавлены 5 буферов положительного переноса по 947744.
    p = dict(nz=11, ne=1793, nk=4, lengths=[1793 if shift else 1], classes=1 if shift else 1793,
             chain_bytes=chain, modes=modes, kernel_bytes=99968)
    op = dict(backend=backend, periods=9, phases=17, tails=1 if modes else 0)
    one = dict(covariance=dict(shape=[11, 1, 1, 1]))
    kernels = dict(acoustic=one, LO=one)
    t = dict(shift=shift, plan=p, storage=dict(kernel_bytes=16312), environment=dict(julia_threads=4),
             operator=op, kernel_witness=kernels)
    _base_cost(t)
    if modes:
        del kernels["LO"]
        p["kernel_bytes"] = 94072
        _base_cost(t)
    else:
        # M5 и M8 имеют одинаковую цепь и разные ядра.
        kernels.update(acoustic=dict(covariance=dict(shape=[11, 1, 35, 1])),
                       LO=dict(covariance=dict(shape=[11, 1, 1, 3])))
        p["kernel_bytes"] = 103136
        _base_cost(t)
        kernels.update(impurity=one, alloy=one, IFR=one)
        p["kernel_bytes"] = 103528
        _base_cost(t)
    for key in ("chain_bytes", "kernel_bytes", "classes"):
        p[key] += 1
        with pytest.raises(ValueError, match="support .* budget"):
            _base_cost(t)
        p[key] -= 1
    t["storage"]["kernel_bytes"] = 1
    with pytest.raises(ValueError, match="support kernel budget"):
        _base_cost(t)
