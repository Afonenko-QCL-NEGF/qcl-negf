# Дополнительные измерения используют потенциал и μ самой опоры. При
# проверке виртуальных состояний заполнение задано только в нулевом поле.
function _bdd_audit_options(mode,control,report)
    mode in (:basis,:tails,:joint) || begin
        isempty(control) || throw(ArgumentError("unexpected BDD audit parameters"))
        return nothing
    end
    mode===:tails && haskey(report["configuration"],"bdd_kernel_groups") &&
        throw(ArgumentError("rebuild grouped kernels explicitly on changed tail axes"))
    raw = Dict(Symbol(k)=>v for (k,v) in pairs(control))
    keys_allowed = mode===:basis ? (:ring,:frequency) :
        mode===:joint ? (:order,:max_steps,:max_dress,:max_upper) :
        (:max_nodes,:lower,:upper,:k,:k_prime,:k_prime_subdivisions,:frequencies)
    all(k->k===:max_bytes || k in keys_allowed,keys(raw)) ||
        throw(ArgumentError("unsupported audit parameter"))
    env = report["environment"]
    max_bytes = get(raw,:max_bytes,nothing)
    max_bytes isa Int && 0<=max_bytes<=env["additional_safe_bytes"]-env["required_memory_bytes"] &&
        max_bytes<=env["available_disk_bytes"]-report["replay"]["required_disk_bytes"] ||
        throw(ArgumentError("specify max_bytes within available memory and disk"))
    if mode===:basis
        ring,frequency = get(raw,:ring,1),get(raw,:frequency,1)
        ring isa Int && 1<=ring<=report["dimensions"]["rings"] &&
            frequency isa Int && frequency>0 || throw(ArgumentError("invalid basis probe"))
        return (;max_bytes,ring,frequency)
    elseif mode===:joint
        order,max_steps = get(raw,:order,2),get(raw,:max_steps,8)
        max_dress = get(raw,:max_dress,report["configuration"]["max_dress"])
        max_upper = get(raw,:max_upper,72)
        order isa Int && 2<=order<=128 && max_steps isa Int && max_steps>=0 &&
            max_dress isa Int && max_dress>0 && max_upper isa Int && max_upper>0 ||
            throw(ArgumentError("invalid joint controls"))
        report["replay"]["energy_groups_version"] = 1
        return (;max_bytes,order,max_steps,max_dress,max_upper)
    end
    max_nodes = get(raw,:max_nodes,nothing)
    frequencies = get(raw,:frequencies,[1])
    max_nodes isa Int && max_nodes>0 && frequencies isa AbstractVector && !isempty(frequencies) &&
        all(i->i isa Int && i>0,frequencies) && allunique(frequencies) ||
        throw(ArgumentError("invalid tail controls"))
    function panels(k)
        return map(collect(get(raw,k,()))) do row
            (row isa AbstractVector || row isa Tuple) && length(row)==2 &&
                first(row) isa Real && !(first(row) isa Bool) && last(row) isa Int ||
                throw(ArgumentError("expected [edge,order]"))
            (Float64(first(row)),last(row))
        end
    end
    control = (;max_bytes,max_nodes,frequencies,lower=panels(:lower),upper=panels(:upper),
        k=panels(:k),k_prime=panels(:k_prime))
    subdivisions = get(raw,:k_prime_subdivisions,1)
    subdivisions isa Int && subdivisions>=1 || throw(ArgumentError("invalid k_prime_subdivisions"))
    subdivisions==1 && return control
    cfg,dim = report["configuration"],report["dimensions"]
    !haskey(cfg,"gauss_edges") && report["passport"]["radial_method"]=="annular" ||
        throw(ArgumentError("nested k_prime_subdivisions require the annular grid"))
    # Считаем до build_grids и до перевода в Int. Внешние узлы входят в тот же предел.
    inner = 1+big(subdivisions)*(dim["rings"]-1)
    all(row->2<=last(row)<=128,control.k_prime) ||
        throw(ArgumentError("invalid k_prime order"))
    nk = inner+sum(row->big(last(row)),control.k_prime;init=big(0))
    nk<=max_nodes || throw(ArgumentError("k_prime grid exceeds max_nodes"))
    # Резерв на вторую сетку Solver, грани и рабочие копии радиальных осей.
    # Основные ядра и матрицы Solver оценивает отдельно из остатка max_bytes.
    bytes = 16sizeof(Float64)*(nk+dim["cells"]+dim["energy_nodes"]+cfg["angles"]+cfg["qz_nodes"])
    bytes<=max_bytes || throw(ArgumentError("k_prime grid exceeds max_bytes"))
    report["replay"]["k_prime_grid"] = _equilibrium_plain((;source="Solver.build_grids",
        method=:annular,inner_nodes=Int(inner),reserved_bytes=Int(bytes)))
    return (;control...,k_prime_subdivisions=subdivisions)
end

function _bdd_auxiliary_output!(files,root,name,x)
    if x isa NamedTuple
        return Dict(string(k)=>(k===:energy_groups ? _equilibrium_plain(v) :
            _bdd_auxiliary_output!(files,root,name*"_"*string(k),v))
            for (k,v) in pairs(x) if !isnothing(v))
    elseif x isa AbstractArray && eltype(x) in (Float64,ComplexF64,Int) && !isempty(x)
        files[name] = _equilibrium_binary(root,name,Array(x))
        return Dict("array"=>name)
    elseif x isa AbstractVector || x isa Tuple
        return [_bdd_auxiliary_output!(files,root,name*"_"*string(i),v) for (i,v) in enumerate(x)]
    elseif x isa Complex
        return Dict("real"=>real(x),"imag"=>imag(x))
    end
    return _equilibrium_plain(x)
end

function _bdd_tail_operator(point,geo,problem,panels,report,max_bytes)
    g = panels.source_grids
    g.κ==point.g.κ && g.wᵏ==point.g.wᵏ && return (;kernel=problem.v,bytes=0)
    cfg = report["configuration"]
    a = _equilibrium_acoustic(cfg)
    grid = (;point...,g)
    workers = min(Threads.nthreads(:default),length(g.κ))
    base = _bdd_inelastic_base(point.scatter)
    # Отдельная сетка k′ требует новых пространственных ковариаций.
    options = (;rank=cfg["rank"],cutoff=a.cutoff_meV*u"meV",vertex=Symbol(a.vertex),
        a.nangle,a.order,a.phase_limit,workers,roughness=Symbol(cfg["roughness"]),
        lo_longitudinal=point.quadrature.lo_longitudinal,
        impurity_radial=Symbol(get(cfg,"impurity_radial","node")),grid=Symbol(cfg["matsubara_grid"]))
    plan = _bdd_quadrature_plan(cfg,grid,a,workers)
    size_plan = isnothing(plan) ?
        LinkedCore.linked_bdd_quadrature_plan(point.p,point.s,g,base;options...,max_depth=0) : plan
    bytes = size_plan.required_bytes
    bytes<=max_bytes || return (;kernel=nothing,status=:budget,bytes)
    if !isnothing(plan)
        build = LinkedCore.linked_bdd_quadrature(point.p,point.s,g,point.profiles,geo,base,plan)
        report["source_quadrature"] = _equilibrium_plain(build.report)
        build.accepted || return (;kernel=nothing,status=:unresolved,bytes)
        return (;build.kernel,bytes)
    end
    kernel = _linked_kernels(point.p,point.s,g,point.profiles,geo.local_frame,base,
        point.quadrature;options.roughness,options.impurity_radial,
        interface=Symbol(get(cfg,"bdd_interface","amplitude"))).kernel
    la = LinkedCore.linked_inelastic_la(point.p,point.s,g,geo.local_frame;
        max_bytes,options.cutoff,options.vertex,a.nangle,a.order,a.phase_limit,workers)
    return (;kernel=LinkedCore.with_inelastic_la(kernel,la),bytes)
end

function _bdd_tail_panels(point,report,control)
    w = report["bdd_applied"]["window"]["working"]
    line = (;nodes=w["nodes"],weights=w["weights"],edges=w["edges"])
    source = if hasproperty(control,:k_prime_subdivisions)
        # У Solver меняется только N_k. В linked_bdd_panels из source
        # переходят лишь радиусы и веса, в том числе при сгущении по z.
        n = point.n
        count = report["replay"]["k_prime_grid"]["inner_nodes"]
        refined = NumericalParameters(;
            (k=>(k===:N_k ? count : getproperty(n,k)) for k in fieldnames(NumericalParameters))...)
        build_grids(point.p,refined,point.s)
    else
        point.g
    end
    return LinkedCore.linked_bdd_panels(point.g;source,energy=line,control.max_nodes,
        control.lower,control.upper,control.k,control.k_prime)
end

function _bdd_auxiliary(mode,control,report,point,geo,chain,thermal,out,initial,X,observe,plans)
    (;problem,thermal_energy,phonon_energy) = thermal
    (;max_bytes) = control
    cfg = report["configuration"]
    if mode===:joint
        result = LinkedCore.linked_bdd_joint(problem,chain,out,initial.lower;
            thermal_energy,phonon_energy,grid=Symbol(cfg["matsubara_grid"]),
            electrostatics=(;profiles=point.profiles,grids=point.g,scales=point.s),
            state=X,stride=cfg["field_stride"],seed=cfg["seed_meV"]/(1e3*thermal.energy_eV),
            observe,control...)
        for row in result.rows
            a = row.axis
            _bdd_check_energy_groups(_equilibrium_plain(get(a,:energy_groups,nothing)),
                a.n,a.shift,a.offsets)
        end
        return result
    end
    function probe(i)
        checkbounds(Bool,out.omega,i) || throw(ArgumentError("unknown imaginary frequency"))
        return complex(out.mu,out.omega[i])
    end
    if mode===:basis
        return LinkedCore.linked_bdd_basis_audit(chain,geo;control.ring,
            energy=probe(control.frequency),potential=out.potential,max_bytes)
    end
    axes = (;plans.energy,plans.k,plans.k_prime,plans.indices)
    if hasproperty(control,:k_prime_subdivisions)
        max_bytes -= report["replay"]["k_prime_grid"]["reserved_bytes"]
    end
    op = _bdd_tail_operator(point,geo,problem,plans,report,max_bytes)
    isnothing(op.kernel) && return (;op.status,axes,operator_bytes=op.bytes)
    trial = LinkedCore.linked_bdd_tail_audit(chain,plans,op.kernel;potential=out.potential,
        out.mu,thermal_energy,phonon_energy,probes=probe.(control.frequencies),
        max_bytes=max_bytes-op.bytes)
    return (;trial...,axes,operator_bytes=op.bytes)
end
