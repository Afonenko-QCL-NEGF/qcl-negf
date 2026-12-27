# Один расчёт размеров для предварительной заявки и фактического запуска.
_equilibrium_threads(budget) = isnothing(budget) ? Threads.nthreads(:default) : budget.cpus

function _equilibrium_admission(input,destination; la_storage=nothing,la_guard_storage=nothing,
        contour_grid=nothing,budget=nothing,quadrature_plan=nothing,causal=nothing)
    (;cfg,nz,ne) = input
    r,np,nk,nb = big.((cfg["rank"],cfg["periods"],cfg["rings"],cfg["modes"]))
    modes = nb*np
    # Две пары L/U для каждого канала, суммарные поля, заполнения,
    # ковариации, матрицы PV, базис окна, рабочая память по потокам,
    # оси квадратуры, история и запас на JIT и временные объекты.
    threads = _equilibrium_threads(budget)
    # Одна общая H[:,:,k] типа ComplexF64 на каждое кольцо. LinkedProblem
    # сохраняет исходный массив геометрии, рабочие матрицы идут отдельно.
    hamiltonian = sizeof(ComplexF64)*modes^2*nk
    # Чувствительность к шагу. На последнем свободном проходе копятся
    # две знакопеременные суммы по кольцам, без оси энергии в памяти.
    resolution = 2hamiltonian + sizeof(ComplexF64)*(2modes^2 + (nz+2+2r)*modes + 3r^2)
    work = 36r^2*ne*nk + 4ne^2 + 5nz^2*nk^2 + 3nz*ne*nk + 16(nz*np)^2 +
        threads*(16nz^2*nk + 64modes^2 + 12r^2*ne)
    # Половина пар колец для каждой из двух взаимных ковариаций,
    # общий базис произведений и матрицы построения по потокам.
    vertices = input.options.packed_vertices ?
        8r^4*nk*(nk+1) + 16(nz*r^2 + threads*(nz^2+nz*r^2+r^4)) : 0
    quadrature = _linked_quadrature_bytes(nz,r,cfg["angles"],cfg["qz_nodes"],input.quadrature)
    dump = cfg["dump_modes"] ? 64modes^2*ne*nk + 16(nz*np*modes+nz*r+(nz+1)*nk+ne+nk) : 0
    history = big(cfg["max_dress"])*max(1,cfg["poisson_steps"])
    summary = 4big(2)^20 + 1024history + 128(ne+nz+nk+cfg["qz_nodes"]) +
        (16384 + 512nz + 512nk)*cfg["free_steps"]
    # Отдельная запись контроля LA для каждой итерации одевания.
    isnothing(la_guard_storage) || (summary += 512history)
    # Обе матрицы записываются при их использовании, без второй копии
    # по всем энергиям в памяти. В расчёте места на диске нужны обе.
    source_dump = cfg["dump_sources"] ? 2sizeof(Float64)*r^2*2ne*nk*length(COLLISION_CHANNELS) : 0
    # При продолжении в поле та же матрица уже входит в field_H0.
    h0_dump = cfg["dump_sources"] && !haskey(cfg,"field_steps") ? hamiltonian : 0
    matsubara = _is_matsubara(cfg) ? _matsubara_storage(input,la_storage,contour_grid,threads) : nothing
    if !isnothing(matsubara)
        dump,source_dump,h0_dump = matsubara.dump,matsubara.sources,0
        # Здесь max_dress ограничивает все шаги вместе с обновлениями U.
        # Узлы вещественной оси нужны только для построения модели сдвигов.
        summary = 4big(2)^20 + 128(ne+nz+nk+cfg["qz_nodes"]) + matsubara.history
        work = 5nz^2*nk^2 + 16(nz*np)^2 + threads*(16nz^2*nk+64modes^2) + 64ne
        resolution = 0
    end
    disk = dump + source_dump + h0_dump + 2summary
    memory = 512big(2)^20 + hamiltonian + resolution + 8work + dump + 2summary + quadrature + vertices
    if !isnothing(la_storage)
        # Два вектора весов и список активных сдвигов в сводке.
        memory += la_storage.peak + 256ne
        disk += 256ne
    end
    isnothing(la_guard_storage) || (memory += la_guard_storage.peak)
    field = if !isnothing(causal)
        _bdd_causal_storage(input,contour_grid,threads,la_storage,causal...)
    elseif isnothing(matsubara)
        _equilibrium_field_storage(input,la_storage)
    else
        _bdd_field_storage(input,contour_grid,threads;la_storage)
    end
    # Ядра, выгрузка и две сводки уже входят в общую часть. После
    # возврата из теплового решателя его рабочая цепь, QR и собственные
    # буферы контура освобождаются. Остаются десять источников, две G
    # и шесть линий (последние восемь входят в dump). Для поля строятся
    # новая ковариация и таблицы переноса, а исходная LA ещё нужна.
    carry = nothing
    if hasproperty(field,:original_band)
        ring_count = nk*(nk+1)÷2
        groups = div(la_storage.kernel,8nz^2*ring_count)
        poles = cfg["matsubara_grid"]=="standard" ? 106 : 160
        carry = matsubara.sources + 8nz^2*(groups+2)*ring_count + 32big(poles)^2*(3+groups)
        memory += max(matsubara.memory,field.memory+carry)
    else
        isnothing(matsubara) || (memory += matsubara.memory)
        memory += field.memory
    end
    if !isnothing(quadrature_plan)
        memory += quadrature_plan.required_bytes
        disk += 2big(quadrature_plan.required_bytes)
    end
    disk += field.disk
    max(memory,disk) <= typemax(Int) || throw(ArgumentError("equilibrium storage exceeds address space"))
    environment = if isnothing(budget)
        _admit_execution_resources(;memory_bytes=Int(memory),disk_bytes=Int(disk),
            directory=_linked_output_directory(destination))
    else
        # До построения осей защитить и машину, на которой составляется план.
        if isnothing(la_storage)
            axis_bytes = 256*(nz+ne+nk+cfg["angles"]+cfg["qz_nodes"])
            axis_bytes <= typemax(Int) || throw(ArgumentError("grid exceeds address space"))
            _admit_execution_resources(;memory_bytes=Int(axis_bytes))
        end
        _bdd_slot_estimate(budget,Int(memory),Int(disk))
    end
    isnothing(carry) || (environment["bdd_field_carry_bytes"] = Int(carry))
    environment["packed_vertices_bytes"] = Int(vertices)
    environment["resolution_bytes"] = Int(resolution)
    environment["source_dump_bytes"] = Int(source_dump)
    environment["thermal_hamiltonian_bytes"] = Int(h0_dump)
    if !isnothing(matsubara)
        environment["matsubara_storage"] = Dict(String(k)=>Int(v) for (k,v) in pairs(matsubara))
    end
    iszero(field.memory) || (environment["field_storage"] = _equilibrium_plain(field))
    for (name,storage) in (("la_storage",la_storage),("la_guard_storage",la_guard_storage))
        isnothing(storage) || (environment[name] = Dict(String(k)=>Int(v) for (k,v) in pairs(storage)))
    end
    return environment
end

# Разрешение устройства и осей уже покрыто первым допуском. До построения
# базиса и любых ковариаций проверяем полный бюджет по фактическому шагу.
function _equilibrium_la_passport!(input,point;budget=nothing)
    (;p,n,s,g,witness) = point
    a = input.acoustic
    step,stride = LinkedCore._thermal_spacing(g.ε,scaled_value(p.ħωᴸᴼ,s,:energy))
    tol = 32eps(Float64)*maximum(abs,g.ε)
    stride == input.cfg["lo_steps"] && length(g.ε) == n.N_E &&
        abs(first(g.ε)-scaled_value(n.E_min-p.E_ref,s,:energy)) <= tol &&
        abs(last(g.ε)-scaled_value(n.E_max-p.E_ref,s,:energy)) <= tol ||
        throw(ArgumentError("LA and LO energy axes differ"))
    kmax = input.cfg["kmax_nm_inv"] * (s.L₀_m*1e9)
    length(g.κ) == length(g.wᵏ) == n.N_k && all(isfinite,g.κ) &&
        0 <= first(g.κ) && all(>(0),diff(g.κ)) && last(g.κ) <= kmax*(1+32eps(Float64)) &&
        all(>(0),g.wᵏ) && isapprox(sum(g.wᵏ),kmax^2/(4π);rtol=128eps(Float64)*n.N_k) ||
        throw(ArgumentError("LA requires ordered radii and a positive radial measure"))
    cutoff = ustrip(u"J",a.cutoff_meV*u"meV")/s.E₀_J
    kT = ustrip(u"J",QCLDomain.CODATA.kᴮ*p.Tᴸ)/s.E₀_J
    all(x->isfinite(x) && x>0,(kT,ustrip(p.ρ_m),ustrip(p.v_s),abs(ustrip(p.Ξ)))) ||
        throw(ArgumentError("invalid LA material parameters or temperature"))
    0 < cutoff/step <= n.N_E-1 || throw(ArgumentError("LA cutoff outside represented energy band"))
    shifts = ceil(Int,cutoff/step)
    workers = min(_equilibrium_threads(budget),n.N_k)
    witness["acoustic"] = _equilibrium_plain((;model="inelastic",elastic=false,
        a...,workers,shifts,step,cutoff,kT,temperature_K=witness["lattice_K"]))
    return (;a,workers,shifts,kT,stride)
end

function _equilibrium_la_admission!(input,point,destination;budget=nothing,causal=nothing)
    (;p,n,s) = point
    (;a,workers,shifts,kT,stride) = _equilibrium_la_passport!(input,point;budget)
    axes = (n.N_z,input.cfg["rank"],n.N_k,n.N_E,shifts)
    la_storage = LinkedCore.la_storage(axes...,workers)
    la_guard_storage = a.algorithm == "guarded_local_fft" ?
        LinkedCore.la_guard_storage(axes...,min(workers,n.N_E)) : nothing
    contour_grid = get(input.cfg,"matsubara_contour",false) ?
        LinkedCore.linked_contour_grid(stride,scaled_value(p.ħωᴸᴼ,s,:energy),kT;
            _bdd_contour_options(input.cfg)...) : nothing
    quadrature_plan = _bdd_quadrature_plan(input.cfg,point,a,workers)
    environment = _equilibrium_admission(input,destination;la_storage,la_guard_storage,contour_grid,budget,quadrature_plan,causal)
    if !isnothing(quadrature_plan)
        environment["quadrature_memory_bytes"] = quadrature_plan.required_bytes
    end
    return environment
end
