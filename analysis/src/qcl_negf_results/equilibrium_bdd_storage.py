"""Память операторов БДД и место под последовательную пару с выгрузкой свободных шагов."""
from __future__ import annotations

from .equilibrium import _require
from .equilibrium_bdd_checkpoint import _digest, identical
from .equilibrium_bdd_floor import FLOOR_METRICS
from .equilibrium_matsubara import _GRIDS


def _la_storage(z, r, k, ne, groups, workers):
    kernel = 8*z*z*groups*(k*(k+1)//2)
    workspace = workers*(16*z*z+16*z*r*r+24*r**4+16*r*r*ne)
    metadata = 16*z*r+8*(2*k+ne+2*groups+2*z)
    peak = kernel+metadata+max(8*z*256*workers, 16*z*r*r+workspace)
    return dict(kernel=kernel, workspace=workspace, peak=peak)


def operator_storage(z, r, k, ne, groups, workers, interfaces, qz, angles, n, grid):
    """Банк LA и добавка на адаптацию пяти каналов для заданного числа колец."""
    la = _la_storage(z, r, k, ne, groups, workers)
    static = 4*(24*z*z*k**2+8*k**2+16*interfaces*r)+64*z*qz+256*z*z+64*angles**2
    acoustic = la["peak"]+la["kernel"]+8*z*z*(groups+2)*(k*(k+1)//2)
    m = _GRIDS[grid][-1]+1
    imaginary = (16*n*n*(groups+1)+8*n*(32*m+16384+8*n)
                 +64*r*r*k+32*z*z*k+64*z*r+32*interfaces*k)
    return la, dict(static=static, acoustic=acoustic, imaginary=imaginary,
                    required_bytes=static+acoustic+imaginary)


def _operators(t, dim, workers, poles):
    cfg, p, env = t["configuration"], t["passport"], t["environment"]
    a = p["acoustic"]
    _require(a["algorithm"] == "direct" and identical(a["workers"], workers)
             and "la_guard_storage" not in env and cfg.get("packed_vertices", False) is False,
             "BDD operator workers or algorithm")
    args = (dim["cells"], dim["rank"], dim["rings"], dim["energy_nodes"], a["shifts"]+1, workers)
    if "bdd_quadrature" in cfg:
        plan = t["bdd_layout"]["quadrature"]
        rules = plan["controls"]
        angles = max(v["maximum"] for name, v in rules.items() if name != "lo_qz")
        la, sizes = operator_storage(*args, len(p["interfaces_nm"]), rules["lo_qz"]["maximum"],
                                     angles, poles, cfg["matsubara_grid"])
        extra = sizes["required_bytes"]
        _require(identical(plan["bytes"], sizes) and identical(plan["required_bytes"], extra)
                 and identical(env["quadrature_memory_bytes"], extra), "BDD quadrature storage")
    else:
        _require("quadrature_memory_bytes" not in env, "unexpected BDD quadrature storage")
        la, extra = _la_storage(*args), 0
    _require(identical(env["la_storage"], la), "BDD LA storage")
    return la, extra


def _thermal(t, layout, la, poles, workers, threads):
    """Цепь, два банка по пяти каналам и дополнительная пара линий при включённом контуре."""
    cfg, d = t["configuration"], layout["dimensions"]
    z, r, k, chain = d["cells"], d["rank"], d["rings"], d["chain_cells"]
    groups = t["passport"]["acoustic"]["shifts"]+1
    matrix = 16*r*r*k*poles
    sources = 10*matrix
    dump = 2*matrix+8*(z*r+z*k+z-1+poles)
    bare = 8*(5*workers*chain**2+k*chain*(z+2))
    changes = 8*(6*z*z+24*z*r*workers+32*workers*z*z*k)
    axes = 16*k*poles*(2*z+6*r*r)
    extra = 4*la["kernel"]+32*z*z*k*k+32*poles*poles*(3+groups)
    if cfg.get("matsubara_compress", False):
        extra += 32*poles*551*groups
    history = cfg["max_dress"]*(4096+128*z)
    n = layout["working_nodes"]
    if n:
        pairs = z*(z+1)//2
        full = n+2*layout["pad"]
        dump += 6*16*r*r*k*n
        history += 2*(72*1024+64*z*k)
        extra += (16*full*(pairs*k+k*(8*r*r+2*z)+2*poles)
                  +8*pairs*k*k*(groups+1)+16*n*k*threads*(groups+2))
    memory = bare+changes+axes+extra+4*sources+4*dump+2*history+128*2**20
    return dict(memory=memory, dump=dump, sources=sources, history=history, bare=bare, extra=extra)


def _causal_storage(t, layout, m, threads):
    """Ядра Коши или БПФ, две кинетики, участок свёртки и записи одной подстановки."""
    d = layout["dimensions"]
    z, r, k = d["cells"], d["rank"], d["rings"]
    n, pad = layout["working_nodes"]*m, layout["pad"]*m
    tile = min(n, max(256, 2*pad))+2*pad
    pairs = z*(z+1)//2
    groups = t["passport"]["acoustic"]["shifts"]+2
    matrix = 16*r*r*n*k
    kernels = 32*n*n
    smooth = {}
    if t.get("causal", {}).get("interpolation") == "hermite5":
        seed = 32*n*layout["working_nodes"]
        per_worker = 16*(6*n+3*r*r*n+2*r*r)
        buffers = 16*14*n+8*n*k+min(k, threads)*per_worker
        kernels = max(seed, buffers)
        smooth = dict(seed_kernels=seed, smooth_buffers=buffers)
    work = 16*k*(pairs*(2*tile+k*groups)+(n+2*pad)*(24*r*r+10*z))
    contacts = 16*(n+2*pad)*(r+2)**2*min(k, threads)+512*z*z*threads
    if t.get("causal", {}).get("mode") == "driven":
        reach = abs(t["causal"]["drive_shift"])*(t["configuration"]["bdd_periods"]//2)
        contacts += 64*reach*(r+2)*k
        boundary = t["causal"].get("drive_boundary")
        if boundary in ("shared", "shared_paired"):
            channels = 4 if t["causal"].get("prepare_charge") or t["causal"].get("prepare_constrained") else 2
            contacts += (n+2*pad)*k*(32+16*channels)+threads*(16*r+8*channels)
        if boundary in ("window_paired", "shared_paired"):
            contacts += 32*(n+2*pad)*k*r*r
    q, extra = 1, 0
    if "area_order" in t.get("causal", {}):
        q = 2*t["causal"]["area_order"]
        slots = min(threads, (r*(r+1)//2+15)//16)
        lattice = 16*(18*n*q*q+(7*q+2)*r*r*n+96*n*q*(1+2*slots)+r*r)+8*n*q
        root = 8*n*q*(z+4)
        extra = 2*matrix
        kernels = max(buffers, lattice, root)
        smooth = dict(smooth_buffers=buffers, area_positions=q, lattice_buffers=lattice,
                      root_buffers=root, retained_inputs=extra)
        if "bdd_radial_order" in t.get("configuration", {}):
            order = t["configuration"]["bdd_radial_order"]
            _require(type(order) is int and 1 <= order <= 128, "BDD causal radial order")
            radial = 8*k*(z+2+z*threads)*order
            if order > 1:
                radial += 16*(n+2*pad)*k*(4*r*r+6*z+1)
            smooth["radial_buffers"] = radial
            extra += radial
    if t.get("causal", {}).get("thermal_scattering") == "real":
        buffers = 8*k*(pairs*tile+2*r*r*(n+pad))+48*n*groups+512*threads*(k+1)
        work += buffers-32*k*tile*pairs
        smooth["real_buffers"] = buffers
    if "flow_buffers" in t.get("environment", {}).get("field_storage", {}):
        smooth["flow_buffers"] = 8*(z*k*threads+12*n+64*z+128)
        extra += smooth["flow_buffers"]
    disk = 6*q*matrix+16*z+32*z*k
    if t.get("causal", {}).get("area_format") == "hermitian-v1":
        smooth["packing"] = 8*r*r*min(n, 64)
        extra += smooth["packing"]
        disk -= 5*q*matrix//2
    if t.get("causal", {}).get("verify_transfer"):
        smooth["transfer"] = 4*matrix+4096*q
        extra += smooth["transfer"]
        disk += 4096*q
    if t.get("causal", {}).get("prepare_charge"):
        copies = 1+int(t["configuration"].get("bdd_radial_order", 0) > 1)
        smooth["charge"] = 2*copies*(n+2*pad)*k*(16*r*r+8*(2*z+1))+2*matrix
        extra += smooth["charge"]
    if t.get("causal", {}).get("prepare_constrained"):
        copies = 1+int(t["configuration"].get("bdd_radial_order", 0) > 1)
        channels = 2*copies*(n+2*pad)*k*(16*r*r+8*(2*z+1))
        live = 8*q*(n*k+4*z*k+64*z+128)
        smooth["constrained_buffers"] = channels+8*matrix+live
        smooth["constrained_log"] = 2*(8192+1024*q)
        extra += smooth["constrained_buffers"]
        disk += smooth["constrained_log"]
    if "source_steps" in t.get("causal", {}):
        steps, depth = (t["causal"][key] for key in ("source_steps", "source_history"))
        block = q*matrix
        log = 2*steps*(8192+256*z+64*depth)
        buffers = (34+4*depth)*block+8*(depth**2+(2*depth+10)*z)+log
        smooth.update(source_buffers=buffers, source_input=2*block, source_log=log)
        extra += buffers
        disk += 2*block+log
    if t.get("causal", {}).get("prepare_kinetic"):
        size = n*k
        depth = (n-1)//abs(t["causal"]["drive_shift"])
        vertices = pairs+z
        band = 8*(size**2+size+(3*size-2)*size)
        columns = 8*(n+2*pad)*k*(6*r*r+6*vertices+3+2*depth)+8*vertices*k*k*groups
        work_rows = 8*threads*(depth+2*size+6*vertices+8*z*z)
        live = 8*q*(24*size+4*z*k+64*z)
        log = 8192+q*(32*size+4096)
        buffers = band+columns+work_rows+live+8*size*(20*r*r+32)+2*log
        smooth.update(kinetic_band=band, kinetic_buffers=buffers, kinetic_log=log)
        extra += buffers
        disk += log
    if "prepare_steps" in t.get("causal", {}):
        depth, steps = t["causal"]["prepare_history"], t["causal"]["prepare_steps"]
        b = r*(r+1)//2
        triangle = 8*n*q*b*k
        states = (2+int(depth > 0)+depth)*triangle+8*depth*(z+4*depth)
        derivatives = 8*min(threads, k)*(n*q*(2*b+6)+4+r*r)
        transform = 8*n*q*(z+24)
        floor = t["causal"].get("prepare_metric") in FLOOR_METRICS
        log = 2*steps*(4096+128*z+64*depth+1024*floor)
        buffers = states+derivatives+transform+log
        smooth.update(prepare_triangle=triangle, prepare_log=log, prepare_buffers=buffers)
        extra += buffers
        disk += triangle+log
    if t.get("causal", {}).get("contour_charge"):
        workers = min(threads, k)
        reserve = (8*n*q*(160+8*workers)+16*k*(n+32)*(2*r*r+6*z+8)
                   + 4096*(r*r+z)*workers)
        smooth["contour_buffers"] = reserve
        extra += reserve
    return dict(memory=kernels+work+contacts+extra, disk=disk, single_matrix=matrix,
                kernels=kernels, work=work, thread_contacts=contacts, tile_rows=tile, **smooth)


def _run_storage(t, layout, *, causal=None):
    from .equilibrium_bdd_field import _storage

    cfg, env, d = t["configuration"], t["environment"], layout["dimensions"]
    z, k, ne, modes = d["cells"], d["rings"], d["energy_nodes"], d["window_modes"]
    _require(cfg["dump_modes"] is True and cfg["dump_sources"] is True
             and type(cfg.get("matsubara_compress", False)) is bool and cfg["max_dress"] > 0
             and cfg["free_steps"] >= 8, "BDD storage options")
    threads = env["julia_threads"]
    _require(type(threads) is int and 0 < threads < 2**63, "BDD worker count")
    workers = min(threads, k)
    poles = len(t["bdd_layout"]["axes"]["imaginary"]["indices"])
    la, adaptive = _operators(t, d, workers, poles)
    thermal = _thermal(t, layout, la, poles, workers, threads)
    _require(identical(env["matsubara_storage"], thermal)
             and identical(env["source_dump_bytes"], thermal["sources"])
             and all(identical(env[key], 0) for key in ("packed_vertices_bytes", "resolution_bytes",
                                                         "thermal_hamiltonian_bytes")), "BDD thermal storage")

    # Общий допуск распространяется на одну роль, включая обе копии сводки.
    hamiltonian = 16*modes*modes*k
    work = 5*z*z*k*k+16*d["window_cells"]**2+threads*(16*z*z*k+64*modes*modes)+64*ne
    summary = 4*2**20+128*(ne+z+k+cfg["qz_nodes"])+thermal["history"]
    common = thermal["dump"]+2*summary+256*ne
    memory = (512*2**20+hamiltonian+8*work+common+64*z*cfg["qz_nodes"]+32*cfg["angles"]
              +la["peak"]+thermal["memory"]+adaptive)
    disk = common+thermal["sources"]+2*adaptive
    out = dict(julia_threads=threads, quadrature_memory_bytes=adaptive)
    _require(("field_steps" in cfg) == ("field_storage" in env), "BDD field storage presence")
    if causal is not None:
        field = _causal_storage(t, layout, causal, threads)
        _require(identical(env["field_storage"], field) and "bdd_field_carry_bytes" not in env,
                 "BDD causal storage")
        out["field_storage"] = field
        memory += field["memory"]
        disk += field["disk"]
    elif "field_steps" in cfg:
        # В check.toml ещё нет continuation. В v2 действуют все три добавки к расходам.
        rules = dict(zero_rule="free-zero-v1", window_rule="vertex-window-v1", mass_rule="extended-line-v1")
        if "bdd_start" in cfg or "start_work" in env["field_storage"]:
            rules["start_rule"] = "first-map-v2"
        _storage(env, cfg, layout["working_nodes"], layout["pad"], z, layout["shift"], rules, detailed=True)
        field = out["field_storage"] = env["field_storage"]
        if "original_band" in field:
            groups = t["passport"]["acoustic"]["shifts"]+1
            carry = thermal["sources"]+8*z*z*(groups+2)*(k*(k+1)//2)+32*poles*poles*(3+groups)
            _require(identical(env.get("bdd_field_carry_bytes"), carry), "BDD radial retained storage")
            memory += max(0, field["memory"]+carry-thermal["memory"])
        else:
            _require("bdd_field_carry_bytes" not in env, "unexpected BDD retained storage")
            memory += field["memory"]
        disk += field["disk"]
    _require(identical(env["required_memory_bytes"], memory) and identical(env["required_disk_bytes"], disk)
             and 0 < min(memory, disk) <= max(memory, disk) < 2**63, "BDD single run storage")
    return dict(out, required_memory_bytes=memory, required_disk_bytes=disk)


def _trajectory(cfg, matrix, cells):
    # В основном каталоге уже есть used и fresh последнего шага. В выгрузку
    # попадают обе пятёрки предшествующих шагов и G, Y, L, P каждого шага.
    steps = min(cfg["free_steps"], cfg["field_steps"])
    _require(steps > 0, "BDD free steps")
    states = 2*(steps-1)
    arrays = 5*states+4*steps
    payload = states*(4*matrix+8*cells)+steps*4*matrix
    # По блоку на файл, описание каждой группы и общий указатель.
    metadata = 4096*(arrays+states+steps+1)
    return dict(steps=steps, arrays=arrays, payload_bytes=payload, metadata_bytes=metadata,
                required_bytes=payload+metadata)


def _pair(t, layout, out):
    _require("field_storage" in out and type(t["free_evidence"]) is bool, "BDD pair evidence option")
    fresh = "restart_sha256" not in t
    disk = out["required_disk_bytes"]
    evidence = t["free_evidence"]
    extra = 0
    if evidence:
        trajectory = _trajectory(t["configuration"], out["field_storage"]["single_matrix"],
                                 layout["dimensions"]["cells"])
        out["evidence_per_role"] = trajectory
        extra = trajectory["required_bytes"]*(2 if fresh else 1)
    pair = dict(primary_bytes=disk if fresh else 0, replay_bytes=disk, evidence_bytes=extra,
                memory_bytes=out["required_memory_bytes"], concurrent_runs=1)
    total = pair["primary_bytes"]+pair["replay_bytes"]+extra
    _require(identical(t["evidence_disk_bytes"], extra), "BDD evidence storage")
    _require(identical(t["pair_storage"], pair) and identical(t["pair_disk_bytes"], total), "BDD pair storage")
    out.update(pair_storage=pair, pair_disk_bytes=total, free_evidence=evidence, evidence_disk_bytes=extra)


def verify_plan_storage(t, layout, *, causal=None):
    """Сверить резерв плана v2. Состояние машины при запуске проверяет Runner."""
    env = t["environment"]
    out = _run_storage(t, layout, causal=causal)
    if "restart_sha256" in t:
        _digest(t["restart_sha256"])
    planned = env.get("source") == "planned_slot"
    keys = {"pair_storage", "pair_disk_bytes", "free_evidence", "evidence_disk_bytes"}
    if causal is not None:
        _require(not planned and "zero" not in t and not keys & t.keys(), "BDD causal capacity source")
    elif "zero" in t:
        from .equilibrium_bdd_causal_zero import zero_storage

        _require(not keys & t.keys() and "restart_sha256" not in t and "causal" not in t,
                 "BDD zero storage fields")
        out["zero"] = zero_storage(t, layout, out)
    elif planned or "versions" in t or keys & t.keys():
        _require(keys <= t.keys() and not (planned and "restart_sha256" in t), "BDD pair storage fields")
        _pair(t, layout, out)

    # У удалённой заявки свои потоки и запас. Профиль локальной Julia в
    # toolchain относится к процессу, который составил план.
    capacity = env["memory_budget_bytes" if planned else "effective_memory_bytes"]
    available = capacity if planned else env["available_memory_bytes"]
    space = env["available_disk_bytes"]
    _require(all(type(v) is int and 0 < v < 2**63 for v in (capacity, available, space))
             and available <= capacity, "BDD plan capacity")
    if not planned:
        _require(identical(t["toolchain"]["julia_threads"], out["julia_threads"]), "BDD local threads")
    margin = max(256*2**20, capacity//20)
    safe = max(0, available-margin)
    _require(identical(env["safety_margin_bytes"], margin) and out["required_memory_bytes"] <= safe
             and (planned or identical(env["additional_safe_bytes"], safe)), "BDD plan memory")
    _require(out.get("pair_disk_bytes", out["required_disk_bytes"]) <= space, "BDD plan disk")
    if "zero" in out:
        _require(out["zero"]["required_memory_bytes"] <= safe, "BDD zero plan memory")
        _require(out["zero"]["required_disk_bytes"] <= space, "BDD zero plan disk")
    return out
