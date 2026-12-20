"""Проверка отдельной нулевой задачи, включая внешнюю смету трёх траекторий."""
from __future__ import annotations

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import identical
from .equilibrium_bdd_identity import _digest
from .equilibrium_bdd_storage import _la_storage, _thermal


def limits(q):
    keys = {"max_rings", "max_phases", "max_bytes", "max_rounds", "max_shifts", "max_rules", "max_fits"}
    _require(isinstance(q, dict) and q.keys() == keys
             and all(type(v) is int and 0 < v < 2**63 for v in q.values())
             and q["max_rings"] >= 4 and 8 <= q["max_phases"] <= 255 and q["max_shifts"] >= 16,
             "adaptive zero limits")
    return q


def zero_layout(t):
    cfg, env = t["configuration"], t["environment"]
    q = cfg["zero_quadrature"].copy()
    _require(q.pop("method") == "adaptive" and cfg["matsubara_contour"] is True
             and cfg["acoustic_model"] == "inelastic" and cfg.get("la_algorithm", "direct") == "direct"
             and cfg["phase"] == cfg["eta_meV"] == 0 and cfg["poisson_steps"] > 0
             and cfg["mix"] == .5 and cfg["poisson_mix"] == 1 and cfg["seed_meV"] > 0
             and not any(k.startswith("field_") for k in cfg)
             and not {"gauss_edges", "gauss_orders", "bdd_quadrature"} & cfg.keys()
             and not any(cfg.get(k, False) for k in ("fft", "spectral_scatter", "packed_kinetics",
                                                      "packed_vertices", "poisson_interval")),
             "adaptive zero controls")
    _require(env["blas_threads"] == env["fftw_threads"] == 1 and t["versions"]["tree_verified"] is True,
             "adaptive zero threads and revision")
    if env.get("source") == "planned_slot":
        _require(t["plan_sha256"] == _digest({k: v for k, v in t.items() if k != "plan_sha256"}),
                 "frozen adaptive zero SHA-256")
    return dict(limits(q), method="adaptive", stride=0, steps=5, workers=env["julia_threads"], blas_threads=1)


def zero_storage(t, layout, threads, poles):
    cfg, d = t["configuration"], layout["dimensions"]
    q = cfg["zero_quadrature"]
    z, r, ne, modes = (d[k] for k in ("cells", "rank", "energy_nodes", "window_modes"))
    groups = t["passport"]["acoustic"]["shifts"]+1
    n, h = q["max_phases"], q["max_rounds"]
    panels = min(q["max_rings"]//4, h)
    rings = dict(coarse=2*panels, fine=4*panels, check=3*panels)
    m, full = layout["working_nodes"], layout["working_nodes"]+2*layout["pad"]
    minimum = sum(8*(16*k*full*16*r*r + 16*full*32 + 48*(24*z*k+16*z+1024)) for k in (2, 4, 3))
    minimum += 256*8*10*m + 64*(125*12+32)*9 + 512*9**2 + 2**20
    _require(minimum <= q["max_bytes"], "adaptive zero minimum storage")
    support = 0
    for k in rings.values():
        workers = min(threads, k)
        la = _la_storage(z, r, k, ne, groups, workers)
        thermal = _thermal(t, dict(layout, dimensions=dict(d, rings=k)), la, poles, workers, threads)
        work = 5*z*z*k*k + 16*d["window_cells"]**2 + threads*(16*z*z*k+64*modes*modes) + 64*ne
        support += thermal["memory"] + la["peak"] + 16*modes*modes*k + 8*work
    total = sum(rings.values())
    seeds = 16*r*r*m*total*n
    state = (6*n+2)*16*r*r*full*total + 24*z + 48*n
    level = seeds + 2*state + 3*4096*(32+14*n)
    journal = 6*h*(6*n*8192+3*65536+256*z*total+128*n*n)
    expected = dict(memory=q["max_bytes"]+support+2*level+2*journal, disk=4*level+2*journal, rings=rings,
                    workers=threads, blas_threads=1, solver_bytes=q["max_bytes"], minimum_bytes=minimum,
                    support_bytes=support, state_bytes=state, initial_sigma_bytes=seeds, level_bytes=level,
                    journal_bytes=journal, levels=2, copies=2)
    _require(identical(t["environment"]["zero_storage"], expected), "adaptive zero storage")
    return expected
