# Отдельный тип нулевой точки внутри equilibrium. Разрешение на
# продолжение в поле по одному совпадению μ и профиля не выдаётся.
const _MATSUBARA_KEYS = ("matsubara_grid","bdd_periods","interface_count","matsubara_compress",
    "matsubara_contour","impurity_radial","bdd_refinement","bdd_quadrature","bdd_start","bdd_radial_order",
    "bdd_coordinates","bdd_interface","bdd_kernel_groups","bdd_kernel_reduced","bdd_contour_span")
_is_matsubara(cfg) = haskey(cfg,"matsubara_grid")

# На прежней связке не передаём новый ключ даже со значением по умолчанию.
function _bdd_contour_options(cfg)
    haskey(cfg,"bdd_contour_span") || return (;)
    span = cfg["bdd_contour_span"]
    span isa Int && span>=7 && get(cfg,"matsubara_contour",false)===true &&
        !haskey(cfg,"bdd_quadrature") && !haskey(cfg,"bdd_refinement") ||
        throw(ArgumentError("BDD contour span requires a fixed grid, both contours and an integer >= 7"))
    return (;contour_span=span)
end

function _equilibrium_matsubara_options(cfg)
    any(k->haskey(cfg,k),_MATSUBARA_KEYS) || return
    get(cfg,"matsubara_grid",nothing) in ("standard","refined") ||
        throw(ArgumentError("expected matsubara_grid = standard or refined"))
    get(cfg,"impurity_radial","node") in ("node","cell_pair") ||
        throw(ArgumentError("expected impurity_radial = node or cell_pair"))
    periods,count = get(cfg,"bdd_periods",nothing),get(cfg,"interface_count",nothing)
    periods isa Int && periods>=3 && isodd(periods) && count isa Int &&
        0<=count<=cfg["rank"]-cfg["modes"] && get(cfg,"matsubara_compress",false) isa Bool ||
        throw(ArgumentError("invalid BDD periods, interface directions or Matsubara compression"))
    if haskey(cfg,"bdd_kernel_groups") || haskey(cfg,"bdd_kernel_reduced")
        groups = get(cfg,"bdd_kernel_groups",nothing)
        reduced = get(cfg,"bdd_kernel_reduced",nothing)
        groups isa Int && 1<=groups<=cfg["rings"] && reduced isa Bool &&
            (!reduced || groups==1) && !haskey(cfg,"bdd_quadrature") &&
            !get(cfg,"matsubara_compress",false) && isdefined(LinkedCore,:group_radial_kernels!) ||
            throw(ArgumentError("BDD kernel requires 1:rings groups and explicit reduced flag, no adaptation or compression"))
    end
    coordinates = get(cfg,"bdd_coordinates",false)
    interface = get(cfg,"bdd_interface","amplitude")
    coordinates isa Bool && (!coordinates ||
        (count==0 && cfg["rank"]==sum(big,cfg["cells"]) && !haskey(cfg,"bdd_refinement"))) ||
        throw(ArgumentError("BDD coordinates require rank = cells and no added directions or refinement"))
    interface in ("amplitude","local_product") &&
        !(interface=="local_product" && haskey(cfg,"bdd_quadrature")) ||
        throw(ArgumentError("invalid or unsupported BDD interface model"))
    iszero(cfg["eta_meV"]) && iszero(cfg["phase"]) && cfg["poisson_steps"]>0 &&
        cfg["free_steps"]>=8 && cfg["dump_sources"] && cfg["dump_modes"] &&
        get(cfg,"acoustic_model","elastic")=="inelastic" && get(cfg,"la_algorithm","direct")=="direct" ||
        throw(ArgumentError("Matsubara equilibrium requires five channels, direct LA, both dumps, zero phase and eta, Poisson and eight free steps"))
    cfg["mix"]==0.5 && cfg["poisson_mix"]==1.0 ||
        throw(ArgumentError("Matsubara equilibrium uses mix=0.5 for a large charge error and poisson_mix=1.0"))
    !any(k->haskey(cfg,k),("angular_tolerance","longitudinal_tolerance")) ||
        throw(ArgumentError("Matsubara replay requires uniform angles and axis or continuum LO"))
    !any(k->get(cfg,k,false),("fft","spectral_scatter","packed_kinetics","packed_vertices")) &&
        get(cfg,"poisson_interval",0)==0 ||
        throw(ArgumentError("real-axis acceleration is unavailable for this equilibrium"))
    all(k->isdefined(LinkedCore,k),(:linked_bdd_chain,:linked_matsubara_equilibrium)) ||
        throw(ArgumentError("loaded Core lacks Matsubara equilibrium"))
    contour = get(cfg,"matsubara_contour",false)
    contour isa Bool && (!contour || isdefined(LinkedCore,:linked_contour_grid)) ||
        throw(ArgumentError("matsubara_contour requires a boolean and a solver supporting the contour check"))
    if !isempty(_bdd_contour_options(cfg))
        hasmethod(LinkedCore.linked_contour_grid,Tuple{Int,Float64,Float64},(:contour_span,)) &&
            hasmethod(LinkedCore.linked_matsubara_equilibrium,Tuple{LinkedCore.LinkedProblem,Any},
                (:contour_span,)) ||
            throw(ArgumentError("Solver lacks explicit BDD contour span"))
    end
    if haskey(cfg,"bdd_radial_order")
        order = cfg["bdd_radial_order"]
        order isa Int && 1<=order<=128 && haskey(cfg,"field_steps") &&
            isdefined(LinkedCore,:linked_matsubara_field) &&
            hasmethod(LinkedCore.linked_matsubara_field,Tuple{LinkedCore.LinkedProblem,Any,Any},
                (:radial_order,)) ||
            throw(ArgumentError("bdd_radial_order requires an integer in 1:128 and a compatible BDD field"))
    end
    if haskey(cfg,"bdd_start")
        cfg["bdd_start"]==_BDD_START_RULE && haskey(cfg,"field_steps") &&
            isdefined(LinkedCore,:linked_matsubara_field) &&
            hasmethod(LinkedCore.linked_matsubara_field,Tuple{LinkedCore.LinkedProblem,Any,Any},
                (:start_record,:zero_record)) ||
            throw(ArgumentError("bdd_start needs first-map-v2, a BDD field and a compatible solver"))
    end
    if haskey(cfg,"field_steps")
        contour && cfg["field_kinetics"]=="direct" && cfg["field_audit_period"]==1 &&
            !any(k->haskey(cfg,k),("field_phase_check","field_quadrature")) &&
            isdefined(LinkedCore,:linked_matsubara_field) ||
            throw(ArgumentError("BDD field requires both contours and direct scattering on every step"))
    end
    return
end

function _matsubara_storage(input,la_storage,contour_grid,threads=Threads.nthreads(:default))
    (;cfg,nz) = input
    r,k,l = big.((cfg["rank"],cfg["rings"],cfg["bdd_periods"]))
    n = nz*l
    w = min(k,threads)
    count = cfg["matsubara_grid"]=="standard" ? 106 : 160
    # Основная и дополнительная оси. Пять каналов входа и выхода,
    # две последовательные G и матрицы контрольного переноса.
    one = 16r^2*k*count
    sources = 10one
    dump = 2one + 8(nz*r+nz*k+nz-1+count)
    # Для собственной задачи нужна цепь всех периодов на каждом
    # активном потоке. В кэше остаются только строки центрального периода.
    bare = 8(5w*n^2+k*n*(nz+2))
    changes = 8(6nz^2 + 24nz*r*w + 32w*nz^2*k)
    axes = 16k*count*(2nz+6r^2)
    extra = big(0)
    if !isnothing(la_storage)
        # Вторая проверка знает фактическое число групп LA с нулевой.
        pairs = k*(k+1)÷2
        groups = div(la_storage.kernel,8nz^2*pairs)
        extra = 4big(la_storage.kernel) + 32nz^2*k^2 + 32big(count)^2*(3+groups)
        # Учебная матрица QR по всем сдвигам и её рабочие копии.
        if get(cfg,"matsubara_compress",false)
            extra += 32big(count)*551*groups
        end
    end
    history = big(cfg["max_dress"])*(4096+128nz)
    if !isnothing(contour_grid)
        # Первичный допуск проверяет построение модели. Полный допуск
        # после чтения температуры учитывает обе выгрузки и рабочую ось.
        n = big(contour_grid.length)
        full = n+2big(contour_grid.pad)
        channels = div(la_storage.kernel,8nz^2*(k*(k+1)÷2))+1
        pairs = big(nz)*(nz+1)÷2
        dump += 6*16r^2*k*n
        history += 2*(72*1024+64nz*k)
        extra += 16full*(pairs*k+k*(8r^2+2nz)+2count) +
            8pairs*k^2*channels + 16n*k*threads*(channels+1)
    end
    memory = bare+changes+axes+extra+4sources+4dump+2history+128big(2)^20
    return (;memory,dump,sources,history,bare,extra)
end

function _equilibrium_matsubara!(report,point,chain,thermal,directory,observe,restart;lower_only=false)
    cfg = report["configuration"]
    t = time()
    if !isnothing(restart)
        out,initial = _bdd_restore!(report,point,chain,thermal,directory,restart)
        return _bdd_continue!(report,point,chain,thermal,out,directory,observe,t,initial)
    end
    controls = get(cfg,"matsubara_contour",false) ?
        (;contour=true,observe_contour=row->observe((;stage=:contour,row...)),
            _bdd_contour_options(cfg)...) : (;)
    out = LinkedCore.linked_matsubara_equilibrium(thermal.problem,chain;
        thermal.thermal_energy,thermal.phonon_energy,
        electrostatics=(;profiles=point.profiles,grids=point.g,scales=point.s),
        grid=Symbol(cfg["matsubara_grid"]),max_dress=cfg["max_dress"],
        compress=get(cfg,"matsubara_compress",false),
        free_steps=cfg["free_steps"],poisson_steps=cfg["poisson_steps"],
        tolerance=cfg["tolerance"],poisson_tolerance=cfg["poisson_tolerance"],controls...,
        observe=row->observe((;stage=:matsubara,row.step,row.action,row.mu,
            row.number,row.r_sigma,row.r_green,row.free_count)))
    report["solve_seconds"] = time()-t
    _bdd_window!(report,thermal,out)
    scale = 1e3*thermal.energy_eV
    report["mu_meV"] = scale*out.mu
    report["mu_absolute_meV"] = scale*out.mu + 1e3*report["passport"]["Eref_eV"]
    report["hartree_meV"] = scale.*out.potential
    report["construction_converged"] = out.status===:converged
    report["discrete_stationary"] = false
    files = Dict{String,Any}()
    for (name,array) in (("bdd_frame",chain.frame),("bdd_diagonal",chain.diagonal),
            ("bdd_links",chain.links),("matsubara_moment",out.moment),("matsubara_G",out.G),
            ("matsubara_used",out.used),("matsubara_fresh",out.fresh),
            ("matsubara_previous_G",out.previous))
        isnothing(array) || (files[name] = _equilibrium_binary(directory,name,array))
    end
    report["mode_files"] = files
    report["mode_endian"] = Base.ENDIAN_BOM == 0x04030201 ? "little" : "big"
    report["matsubara"] = _equilibrium_plain((;grid=cfg["matsubara_grid"],
        interface_count=cfg["interface_count"],kT=thermal.thermal_energy,chain.periods,
        chain.hop,chain.left,chain.right,start="zero",out.indices,out.omega,out.bare_mu,
        out.profile,out.raw_profile,out.status,out.check,out.history,out.free_count,
        out.control,out.dyson_check,out.chain_check))
    if hasproperty(out,:contour)
        probe = out.contour
        for (i,rule) in enumerate(probe.rules), key in (:used,:fresh,:previous)
            name = "contour_$(i)_$(key)"
            files[name] = _equilibrium_binary(directory,name,getproperty(rule,key))
        end
        report["matsubara"]["contour"] = _equilibrium_plain((;probe.passed,
            probe.profile_L1,rules=[v.report for v in probe.rules]))
    end
    haskey(cfg,"field_steps") && _bdd_continue!(report,point,chain,thermal,out,directory,observe,t,nothing;lower_only)
    return
end
