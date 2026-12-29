"""Полосы равной длины общей цепи и бюджет двух контуров при ненулевом поле."""
import math

import numpy as np

from .equilibrium import _EPS, _require
from .equilibrium_bdd_checkpoint import identical
from .modular_models import representation_modes


def _padding(ne, periods, stride):
    """Длина наименьшего дополнения 2ᵃ3ᵇ5ᶜ для свёртки без наложения краёв."""
    span = ne+(periods-1)*stride
    best, odd = 1 << (span-1).bit_length(), 1
    while odd < best:
        base = odd
        while base < best:
            best = min(best, base << ((span-1)//base).bit_length())
            base *= 5
        odd *= 3
    return best


def _convolution(ne, periods, stride):
    best = _padding(ne, periods, stride)
    return best if ne*periods > 8*best*math.ceil(math.log2(best)) else 0


def _panels(width, ratio=None):
    """Верхняя дуга и, только для фиксированной опоры, четыре внешних луча."""
    panels, y = 16, 0.
    while y < width/16:
        panels += 2
        y = .25 if not y else y*4
    if ratio is not None:
        panels += 4
        y = 0.
        while y < ratio:
            panels += 4
            y = .125 if not y else y*3
    return panels


def _bands(ne, shift, periods, order):
    # Оси в файлах начинаются с единицы. При V<0 периоды идут по убывающим E.
    d = abs(shift)
    count, remainder = divmod(ne, d)
    bands = []
    for first, last, size in ((1, remainder, count+1), (remainder+1, d, count)):
        if first > last:
            continue
        left = -(size//2)
        origin = first-left*shift+(size-1)*d*(shift < 0)
        length = periods+size-1
        method = "fft" if _convolution(ne, length, d) else "direct"
        bands.append({"first": first, "last": last, "count": size, "origin": origin,
                      "first_centre": left, "last_centre": left+size-1, "periods": length,
                      "method": method, "points": order*_panels(last-first+1)})
    return bands


def _fixed_bytes(t):
    """Дополнительная рама опорной цепи 2h+1 по плану Solver."""
    a, op = t["axes"], t["operator"]
    z, nk = a["nz"], a["nk"]
    p, modes, tails, phases = op["periods"], t["plan"]["modes"], op["tails"], op["phases"]
    w = modes or z
    rank = w*p
    if op["backend"] == "direct":
        n = z*p
        build = (3*z*w*phases+4*n*rank+8*rank**2+20*z*z) if modes else 0
        solve = 3*n*rank+14*rank**2+(12+6*p)*(z+2)**2
        return 16*(n*rank+z*(nk+12)+max(build, solve))
    span = 2*tails+1
    b = w*span
    packed = (3*rank-2*b)*b
    geometry = z*(nk+12)+z*w*span
    build = (3*z*w*phases+20*z*z) if modes else 0
    solve = 14*packed+40*b*b+10*b*z+(12+6*p)*(z+2)**2
    extra = 0
    if modes:
        # В полосной раме план резервирует также положительный возврат инжекций.
        cols = 2*b+2*span*z
        qr = 32*b*b+24*b*cols+8*(z+1)*cols+8*(z+1)**2+128*b
        extra = 16*(4*rank*b+2*p*z*z+2*(p+1)+qr)+512*p
    return 16*(geometry+max(build, solve))+extra


def _near_admission(t, order):
    """Стоимость двух порядков с новыми полосами, до оценки радиуса по Γ."""
    plan, env, req = t["plan"], t["environment"], t["request"]
    enabled = "mass_near" in req
    _require(enabled == ("mass_near" in plan) and (not enabled or req["mass_near"] is True),
             "modular field mass near request")
    if not enabled:
        return
    ne, nk, nz = plan["ne"], plan["nk"], plan["nz"]
    h, d = plan["periods"]//2, abs(t["shift"])
    threads, chain, kernel = env.get("julia_threads"), plan.get("chain_bytes"), plan.get("kernel_bytes")
    memory, disk = env.get("required_memory_bytes"), env.get("required_disk_bytes")
    safe, available = env.get("additional_safe_bytes"), env.get("available_disk_bytes", disk)
    original, storage = plan.get("required_bytes"), t["storage"].get("required_bytes")
    _require(all(type(x) is int and 0 < x < 2**63 for x in
                 (threads, storage, original, chain, kernel, memory, disk, safe, available))
             and original >= storage and identical(plan.get("matrix"), 16*nz**2*ne*nk),
             "modular field mass near resource counters")
    slots, z2 = min(threads, nk), nz*nz
    extra = 16*z2*(2*nk+2*h*slots+4)+512*nk
    output = 64*z2*nk
    _require(identical(plan["mass_near"], dict(extra_bytes=extra, disk_bytes=output)),
             "modular field mass near plan")
    # Runner резервирует верхний порядок и максимальное дополнение FFT
    # даже при последующем выборе прямой суммы. В plan.required_bytes
    # рабочая область массы не входит.
    p = (ne+d-1)//d+2*h
    longest = _padding(ne, p, d)
    work = z2*(2*ne+4*p+64)+(z2+4)*longest+40*ne
    high = 2*order
    capacity = (20+2*(ne-1).bit_length()+4*(6+1024))*high
    need = original+chain+16*(slots*work+z2*(6*nk+8))+512*(p+nk)+3*192*capacity+64*high**2+extra
    steps, free = req.get("steps", 0), req.get("free", 1)
    copies = free if req.get("save_free", False) else 1
    record = 7*plan["matrix"]+8*(nz+1)*ne*nk+32*nz+2**16
    write = copies*record+kernel+2**24+2048*(ne+z2)+(steps+free)*(2**15+128*nz)
    write += 32*z2*(5*nk+2)+2**17*nk+output
    write += 2*plan.get("anderson", {}).get("log_bytes", 0)+plan.get("history_window", {}).get("disk_bytes", 0)
    if "start_fraction" in req:
        fill = 2*plan["matrix"]+8*nz
        need += fill
        write += fill+2**16
    _require(need <= memory <= safe and write <= disk <= available, "modular field mass near admission")


def validate_field_input(t, files):
    a, req, op = t["axes"], t["request"], t["operator"]
    nz, ne, nk, step = a["nz"], a["ne"], a["nk"], a["step"]
    shift, order = t["shift"], req.get("mass_order")
    _require(type(order) is int and 2 <= order <= 64, "modular field mass order")
    _require(all(type(v) is int for v in (nz, ne, nk, shift)) and nz >= 3 and nk >= 2 and 0 < abs(shift) < ne
             and identical(req["shift"], shift) and type(step) is float and 0 < step < math.inf
             and identical(t["voltage"], shift*step) and "kms" not in t["metrics"], "modular field mass axes")
    en = a["en"]
    _require(type(en) is list and len(en) == ne and all(type(e) is float and math.isfinite(e) for e in en)
             and np.all(np.diff(en) > 0) and np.max(abs(np.diff(en)-step)) <= 128*_EPS*max(max(map(abs, en)), step),
             "modular field mass energy grid")
    lo = en[0]-step/2
    hi = lo+ne*step
    _require(-math.inf < lo < en[0] < en[-1] < hi < math.inf, "modular field mass edges")
    p, phases, tails = op["periods"], op["phases"], op["tails"]
    modes = representation_modes(t["model"]["representation"])
    _require(type(modes) is int and modes <= nz and type(p) is int and p >= 3 and p % 2 == 1
             and identical(p, t["configuration"]["bdd_periods"]) and op["quadrature"] == "centres"
             and op["dispersion"] == req.get("dispersion", "causal") == "causal"
             and op["backend"] == req.get("backend", "band") and op["backend"] in ("band", "direct")
             and type(phases) is int and phases >= 3 and phases % 2 == 1 and identical(phases, req.get("phases", 17))
             and type(tails) is int and 0 <= tails <= min(p//2, phases//2) and (modes or tails == 0)
             and identical(tails, req.get("tails", 1 if modes else 0)), "modular field mass operator")
    d = abs(shift)
    expected = {"nz": nz, "ne": ne, "nk": nk, "step": step, "shift": shift, "voltage": t["voltage"], "periods": p,
                "classes": d, "lengths": sorted({ne//d, (ne+d-1)//d}), "pad": (p//2)*d, "modes": modes}
    _require(all(identical(t["plan"].get(k), v) for k, v in expected.items()), "modular field mass plan")
    _near_admission(t, order)
    _require(all(files[k].shape == (nz, nz, ne, nk) and files[k].dtype == np.dtype("<c16")
                 for k in ("G", "used_n", "used_p")) and files["used_U"].shape == (nz,)
             and files["used_U"].dtype == np.dtype("<f8"), "modular field mass input shape or type")
    _require(type(t["window"]["by_ring"]) is list and len(t["window"]["by_ring"]) == nk,
             "modular field mass ring count")
    return order, lo, hi


def field_plan(t, order, bound):
    """Восстановить план для фактической границы носителя, включая выбор прямой суммы или БПФ."""
    a, env = t["axes"], t["environment"]
    nz, ne, nk, d = a["nz"], a["ne"], a["nk"], abs(t["shift"])
    periods = t["operator"]["periods"]
    threads, budget = env["julia_threads"], env["additional_safe_bytes"]
    storage = t["storage"]["required_bytes"]
    _require(all(type(v) is int and 0 < v <= 2**63-1 for v in (threads, storage, budget))
             and type(bound) is float and 0 < bound < math.inf, "modular field mass resources or bound")
    ratio = bound/a["step"]
    _require(1 < ratio < math.inf, "modular field mass bound ratio")
    bands = _bands(ne, t["shift"], periods, order)
    ref_size = _convolution(ne, periods, d)
    fixed = {"periods": periods, "method": "fft" if ref_size else "direct",
             "points": _panels(ne, ratio)*order}
    slots = min(threads, nk)
    p = max(b["periods"] for b in bands)
    longest = max(ref_size, *(_convolution(ne, b["periods"], d) for b in bands))
    working = nz**2*(2*ne+4*p+64)+(nz**2+4)*longest+40*ne
    base = storage+16*(slots*working+nz**2*(6*nk+8))+512*(p+nk)+_fixed_bytes(t)
    capacity = (20+2*math.ceil(math.log2(ne))+4*(6+math.ceil(math.log2(ratio))))*order
    required = base+192*capacity*(len(bands)+1)+64*order**2
    if "mass_near" in t["request"]:
        required += t["plan"]["mass_near"]["extra_bytes"]
        _require(required <= env["required_memory_bytes"], "modular field mass near memory budget")
    _require(required <= budget, "modular field mass memory budget")
    meta = {"domain": "shared_inner", "full_sum_rule": False, "inside": order, "outside": order,
            "points": sum(b["points"] for b in bands), "slots": slots, "required_bytes": required}
    return bands, meta, fixed
