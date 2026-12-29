const _MODULAR_KEYS = ("schema","base","model","representation","shift","backend","dispersion",
    "impurity_angular_order","impurity_pair_order",
    "phases","tails","history","anderson","save_history","prepare","steps","free","blend","check_pairs","seed_factor","save_free","offset",
    "accelerator","mass_order","mass_near","start_fraction","start_exchange","group_start","quadrature","cell_level","guard_order","cell_rule","cell_moments","cell_support","cell_candidate_limit",
    "radial_rule","radial_order","radial_nodes","radial_rank","radial_inertia","offgrid","phase_power","phase_start","la_sampling","newton_acceptance")

# Восстановление по исходному запросу, в том числе при проверке
# сохранённой точки без построения численной задачи.
function _modular_model(r)
    get(r,"model",nothing) isa String && get(r,"representation","") isa String ||
        throw(ArgumentError("invalid modular model or representation"))
    rep = haskey(r,"representation") ? Symbol(r["representation"]) : nothing
    orders = (;)
    for k in ("impurity_angular_order","impurity_pair_order")
        haskey(r,k) || continue
        # Допустимые сочетания имени модели, порядка и меры задаёт Solver.
        r[k] isa Int || throw(ArgumentError("expected an integer for $k"))
        orders = (;orders...,Symbol(k)=>r[k])
    end
    return LinkedCore.linked_modular_model(r["model"];representation=rep,orders...)
end

function _modular_group_options(r,model,backend,dispersion,accelerator,prepare,quadrature,check_pairs,shift)
    haskey(r,"group_start") || return nothing
    g = r["group_start"]
    g isa AbstractDict && keys(g)==Set(("a","b","sign","fraction")) ||
        throw(ArgumentError("group_start requires exactly a, b, sign and fraction"))
    a,b,sign,f = g["a"],g["b"],g["sign"],g["fraction"]
    a isa Int && b isa Int && min(a,b)>0 && a!=b &&
        sign isa Int && sign in (-1,0,1) && f isa Union{Int,Float64} && 0<f<=1 ||
        throw(ArgumentError("expected distinct positive group indices, sign in -1:1 and fraction in (0,1]"))
    LinkedCore._modular_diagonal_profile(model) &&
        !iszero(shift) && backend===:band && dispersion===:causal && quadrature===:centres &&
        check_pairs===true && accelerator in (:none,:diagonal) && prepare!==:transfer_newton &&
        !any(k->haskey(r,k),("start_fraction","save_history","radial_rule")) &&
        get(r,"offset",false)===false && get(r,"mass_order",0)===0 ||
        throw(ArgumentError("group_start requires the paired causal BDD field step of M3…M8 or S0…S5 on the original rings"))
    return (;a,b,sign,fraction=Float64(f))
end

# TOML в Julia может вернуть Int128 даже для typemax(Int).
function _modular_candidate_limit(value)
    value isa Signed && 0 < value <= typemax(Int) ||
        throw(ArgumentError("cell_candidate_limit must be a positive machine integer"))
    return Int(value)
end

function _modular_request(card;phase_card=false)
    isfile(card) && !islink(card) || throw(ArgumentError("missing modular card"))
    bytes = read(card)
    digest = bytes2hex(sha256(bytes))
    r = try
        TOML.parse(String(bytes))
    catch e
        e isa TOML.ParserError || rethrow()
        throw(ArgumentError("invalid modular TOML"))
    end
    schema = phase_card ? "qcl-modular-phase-input/v1" : "qcl-modular-input/v1"
    allowed = phase_card ? (_MODULAR_KEYS...,"phase_rule","series_stage") : _MODULAR_KEYS
    get(r,"schema",nothing)==schema && all(in(allowed),keys(r)) &&
        (!phase_card || get(r,"phase_rule",nothing) isa AbstractDict) &&
        get(r,"base",nothing) isa String && !isempty(r["base"]) && !isabspath(r["base"]) &&
        get(r,"model",nothing) isa String && get(r,"shift",nothing) isa Int ||
        throw(ArgumentError("expected modular input, relative base, model and integer shift"))
    for name in ("backend","dispersion","representation","prepare","accelerator","quadrature","cell_rule","cell_support","radial_rule","anderson")
        get(r,name,"") isa String || throw(ArgumentError("expected a string for $name"))
    end
    model = _modular_model(r)
    shift = r["shift"]
    phases,tails = get(r,"phases",17),get(r,"tails",model.representation===:bdd_coordinates ? 0 : 1)
    backend,dispersion = Symbol(get(r,"backend","band")),Symbol(get(r,"dispersion","causal"))
    history,prepare = get(r,"history",0),Symbol(get(r,"prepare","none"))
    accelerator = Symbol(get(r,"accelerator","none"))
    mass_order = get(r,"mass_order",0)
    mass_order isa Int &&
        (iszero(mass_order) || (2<=mass_order<=64 && (iszero(shift) || dispersion===:causal))) ||
        throw(ArgumentError("mass_order requires order 2:64 and causal dispersion in a field"))
    if haskey(r,"mass_near")
        r["mass_near"]===true && !iszero(shift) && mass_order>0 ||
            throw(ArgumentError("mass_near requires a nonzero shift, mass_order and true or omission"))
    end
    steps,free = get(r,"steps",0),get(r,"free",1)
    blend,check_pairs,factor = get(r,"blend",0.5),get(r,"check_pairs",true),get(r,"seed_factor",1.)
    save_free,offset = get(r,"save_free",false),get(r,"offset",false)
    save_free isa Bool && offset isa Bool || throw(ArgumentError("Boolean save_free and offset required"))
    quadrature = Symbol(get(r,"quadrature","centres"))
    cell_level,guard_order = get(r,"cell_level",4),get(r,"guard_order",8)
    cell_rule = Symbol(get(r,"cell_rule","fejer2"))
    if haskey(r,"cell_candidate_limit")
        r["cell_candidate_limit"] = _modular_candidate_limit(r["cell_candidate_limit"])
        quadrature===:adaptive && cell_rule===:resonance &&
            get(r,"cell_moments",false)===true ||
            throw(ArgumentError("cell_candidate_limit requires a positive integer, adaptive resonance and cell moments"))
    end
    if haskey(r,"cell_support")
        r["cell_support"] in ("audit","refine") && quadrature===:adaptive && cell_rule===:resonance &&
            get(r,"cell_moments",false)===true ||
            throw(ArgumentError("cell_support requires audit or refine, resonance and cell moments"))
    end
    if haskey(r,"cell_moments")
        quadrature===:adaptive && r["cell_moments"]===true ||
            throw(ArgumentError("cell_moments requires adaptive quadrature and true or omission"))
    end
    if quadrature===:adaptive
        cell_rule in (:fejer2,:edge_cubic,:resonance) ||
            throw(ArgumentError("expected fejer2, edge_cubic or resonance"))
        cell_rule!==:resonance || (get(r,"cell_moments",false)===true && cell_level isa Int && cell_level>=5) ||
            throw(ArgumentError("resonance requires cell_moments=true and level 5:8"))
        cell_level isa Int && 2<=cell_level<=8 && guard_order isa Int && 2<=guard_order<=64 &&
            accelerator in (:none,:diagonal) && prepare!==:transfer_newton && dispersion===:causal &&
            !offset && iszero(mass_order) ||
            throw(ArgumentError("adaptive needs causal dispersion, level 2:8, guard 2:64, none or diagonal, no Newton or centre-only diagnostics"))
    elseif quadrature!==:centres || haskey(r,"cell_level") || haskey(r,"guard_order") || haskey(r,"cell_rule")
        throw(ArgumentError("unknown quadrature or cell options on centre grid"))
    end
    radial = _modular_radial_options(r)
    if haskey(r,"offgrid")
        r["offgrid"] isa Int && r["offgrid"] in 3:2:15 &&
            check_pairs===true && dispersion===:causal && prepare!==:transfer_newton &&
            isnothing(radial) && !offset && iszero(mass_order) ||
            throw(ArgumentError("offgrid needs odd subdivision 3:15, causal dispersion, direct pairs and the original radii"))
        quadrature===:adaptive && _modular_subcell_options(r,model)
    end
    if !isnothing(radial)
        quadrature===:centres && accelerator===:none && prepare!==:transfer_newton &&
            !offset && iszero(mass_order) ||
            throw(ArgumentError("radial comparison needs full centre solutions without Newton, offset or post hoc masses"))
    end
    finite(v) = v isa Union{Int,Float64} && isfinite(v)
    if haskey(r,"start_fraction")
        f = r["start_fraction"]
        finite(f) && 0<f<=1 && !iszero(shift) ||
            throw(ArgumentError("start_fraction needs a field and a fraction in (0,1]"))
    end
    all(x->x isa Int,(steps,free,history,phases,tails)) && phases>=1 && isodd(phases) && tails>=0 &&
        (model.representation!==:bdd_coordinates || iszero(tails)) &&
        backend in (:band,:direct) && dispersion in (:causal,:truncated) &&
        (accelerator===:none || (backend===:band &&
            (model.representation===:bdd_coordinates ?
                accelerator===(model.covariance===:D ? :diagonal : :block) :
                accelerator===:wannier))) &&
        prepare in (:none,:thermal,:damped,:charge,:transfer,:transfer_newton) &&
        (prepare===:none)==iszero(steps) &&
        (prepare!==:transfer_newton || (!iszero(shift) && accelerator===:diagonal &&
            LinkedCore._modular_la_profile(model))) &&
        (prepare!==:thermal || iszero(shift)) && (!(prepare in (:charge,:transfer)) || !iszero(shift)) &&
        0<=steps<=1049 && 1<=free<=1050-steps && 0<=history<=24 &&
        finite(blend) && 0<blend<=1 && check_pairs isa Bool && finite(factor) && factor>0 ||
        throw(ArgumentError("incompatible modular geometry, preparation or free steps"))
    if haskey(r,"save_history")
        r["save_history"]===true && steps>=1 && history>=2 && prepare!==:transfer_newton &&
            (free==1 || save_free) ||
            throw(ArgumentError("save_history requires true, Anderson preparation without Newton and a saved first free step"))
    end
    group_start = _modular_group_options(r,model,backend,dispersion,accelerator,prepare,
        quadrature,check_pairs,shift)
    _modular_phase_options(r,model)
    _modular_la_sampling(r,model)
    _modular_exchange_options(r,model)
    _modular_direct_options(r)
    base = abspath(dirname(card),r["base"])
    islink(base) && throw(ArgumentError("unexpected base symlink"))
    input = _equilibrium_card(base)
    cfg = input.cfg
    any(k->haskey(cfg,k),("bdd_kernel_groups","bdd_kernel_reduced")) &&
        throw(ArgumentError("modular kernel groups belong to the model profile, remove bdd_kernel_groups and bdd_kernel_reduced from base"))
    get(cfg,"bdd_coordinates",false)===true && get(cfg,"bdd_interface","")=="local_product" &&
        cfg["roughness"]=="exponential" && get(cfg,"lo_longitudinal","axis")=="continuum" &&
        get(cfg,"impurity_radial","node")=="node" && iszero(cfg["eta_meV"]) &&
        !isnothing(input.acoustic) && input.acoustic.algorithm=="direct" &&
        !haskey(cfg,"bdd_quadrature") && -input.ne<shift<input.ne ||
        throw(ArgumentError("expected a full BDD material card and a shift inside the energy window"))
    # Старт задаёт только ширину начальной пары. Опции итератора и поля
    # старой карточки относятся к сопоставлению с исходным путём.
    width_meV = Float64(cfg["seed_meV"])*Float64(factor)
    isfinite(width_meV) && width_meV>0 || throw(ArgumentError("invalid starting width"))
    a = input.acoustic
    la_options = (;cutoff=a.cutoff_meV*u"meV",vertex=Symbol(a.vertex),a.nangle,a.order,a.phase_limit)
    options = (;shift,periods=cfg["bdd_periods"],workers=Threads.nthreads(:default),backend,
        dispersion,phases,tails,history,roughness=Symbol(cfg["roughness"]),
        lo_longitudinal=Symbol(cfg["lo_longitudinal"]),la_options,projection_tolerance=cfg["projection_limit"])
    iteration = (;prepare,steps,free,blend=Float64(blend),check_pairs)
    haskey(r,"accelerator") && (iteration = (;iteration...,accelerator))
    haskey(r,"newton_acceptance") && (iteration = (;iteration...,newton_acceptance=:direct))
    if haskey(r,"anderson")
        r["anderson"] in ("joint","joint_floor") && history>=2 ||
            throw(ArgumentError("anderson requires joint or joint_floor and history >= 2"))
        iteration = (;iteration...,anderson=Symbol(r["anderson"]))
    end
    if quadrature===:adaptive
        iteration = (;iteration...,quadrature,cell_level,guard_order)
        haskey(r,"cell_rule") && (iteration = (;iteration...,cell_rule))
        haskey(r,"cell_moments") && (iteration = (;iteration...,cell_moments=true))
        haskey(r,"cell_support") && (iteration = (;iteration...,cell_support=Symbol(r["cell_support"])))
        haskey(r,"cell_candidate_limit") && (iteration = (;iteration...,cell_candidate_limit=r["cell_candidate_limit"]))
    end
    isnothing(radial) || (iteration = (;iteration...,radial...))
    return (;card,r,digest,base,input,model,width_meV,options,iteration,save_free,offset,mass_order,group_start)
end

# Физический паспорт и настройки старого итератора сохраняются в configuration.
# В execution_route видны выбор модульного Solver и происхождение старта.
function _modular_route!(t,request,old;exchange=nothing,phase_la=nothing)
    (;r,model,options,iteration) = request
    phase = haskey(t,"phase_budget")
    factor = Float64(get(r,"seed_factor",1.))
    if !isnothing(old)
        previous = get(old,"execution_route",nothing)
        inherited = isnothing(previous) ? Float64(get(old["request"],"seed_factor",1.)) :
            previous["origin_seed_factor"]
        inherited isa Float64 && isfinite(inherited) && inherited>0 &&
            (!haskey(r,"seed_factor") || factor==inherited) ||
            throw(ArgumentError("seed_factor cannot change a restart, use a new seed"))
        factor = inherited
    end
    route = _equilibrium_plain((;start=isnothing(old) ? "seed" : t["restart_mode"],
        origin_seed_factor=factor,seed_meV=isnothing(old) ? Float64(request.width_meV) : nothing,
        model=model.id,model.representation,model.la,model.groups,options.periods,
        shift=t["shift"],iteration.prepare,iteration.steps,iteration.free,iteration.check_pairs,
        history=iszero(iteration.steps) ? 0 : options.history,
        accelerator=phase ? :diagonal : get(iteration,:accelerator,:none)))
    if phase
        rule = t["operator"]["rule"]
        route["phase_la"] = String(phase_la)
        route["free_transfer"] = rule["transfer"]
        route["flux_steps"] = get(t,"flux_steps",0)
        iteration.prepare===:transfer && (route["charge_method"]=get(t,"charge_method","legacy"))
        isnothing(exchange) || (route["exchange_fraction"]=exchange)
    end
    t["execution_route"] = route
    if haskey(t,"plan")
        route["discretization_version"] = 1
        _modular_route_matches(t,route) || throw(ArgumentError("inconsistent modular execution route"))
        t["discretization"] = _modular_discretization(t,model)
    end
    return nothing
end

function _modular_unchanged(request,t,parent)
    isfile(request.card) && !islink(request.card) && _linked_file_digest(request.card)==request.digest &&
        !islink(request.base) && _linked_file_digest(request.base)==request.input.digest &&
        _linked_file_digest(request.input.study)==t["passport"]["study_sha256"] &&
        (isnothing(parent) || _linked_file_digest(parent.summary)==parent.digest) ||
        throw(ArgumentError("modular input changed during execution"))
    return nothing
end

# Один расчёт объёма для плана точки и рестарта из сохранённого TOML.
_modular_disk_field(p,k) = p isa NamedTuple ? getproperty(p,k) : p[String(k)]
function _modular_record_bytes(plan)
    nz,ne,nk,matrix = map(k->_modular_disk_field(plan,k),(:nz,:ne,:nk,:matrix))
    return 7big(matrix)+8(big(nz)+1)*ne*nk+32big(nz)+2^16
end

function _modular_base_disk(plan,steps,free,save_free;full_matrices=true)
    nz,ne,nk,kernels = map(k->_modular_disk_field(plan,k),(:nz,:ne,:nk,:kernel_bytes))
    record = _modular_record_bytes(plan)
    copies = save_free ? free : 1
    disk = (full_matrices ? copies*record : 0)+kernels+2^24+2048*(ne+big(nz)^2)+
        (big(steps)+free)*(2^15+128big(nz))
    if plan isa NamedTuple ? hasproperty(plan,:offgrid) : haskey(plan,"offgrid")
        parent = _modular_disk_field(plan,:offgrid)
        matrix = _modular_disk_field(parent,:matrix)
        old_ne = _modular_disk_field(parent,:ne)
        disk += 2^20
        full_matrices && (disk += record+_modular_record_bytes((;nz,ne=old_ne,nk,matrix)))
    end
    return disk
end

# Тот же расчёт для исходного плана и восстановленного шага. Контуры и
# контроль по центрам сохраняются на каждом записываемом свободном шаге.
function _modular_cell_cost(plan,cell,steps,free,save)
    nz,ne,nk,matrix = map(k->big(_modular_disk_field(plan,k)),(:nz,:ne,:nk,:matrix))
    copies = save ? free : 1
    disk = copies*(_modular_record_bytes(plan)+2matrix)
    # Обе сводки TOML содержат моменты и результаты проверки носителя.
    logs = (steps+free)*(2^14+big(cell.level)*2^14)+free*big(cell.max_nodes)*(2^14+256nz)
    if hasproperty(cell,:moment_bytes)
        disk += copies*(8matrix+16ne*nk+2^14)
        logs += (steps+free)*big(cell.level)*(4096+256nk)
    end
    cell.rule===:resonance && (logs+=(steps+free)*big(32768))
    if hasproperty(cell,:cell_support)
        disk += copies*(32*(nz+1)*ne*nk+2^14)
        logs += (steps+free)*big(2^14)
    end
    if hasproperty(cell,:pilot_nodes)
        # Диагонали и след каждой пробной фазы, шесть полей метки.
        disk += copies*(8*(nz+1)*ne*nk*cell.pilot_nodes+48big(cell.candidate_capacity)+2^14)
        logs += (steps+free)*(2^14+512big(cell.pilot_nodes))
    end
    return (;disk=disk+2logs,memory=cell.extra_bytes+3logs)
end

function _modular_admission(request,output;full_matrices=true)
    (;input,options,model) = request
    directory = _linked_output_directory(output)
    (;nz,ne,cfg) = input
    # Первый допуск действует до разрешения осей и планов.
    axes = 512*(nz+ne+cfg["rings"]+cfg["qz_nodes"]+cfg["angles"]+nz*big(cfg["periods"]))
    axes<=typemax(Int) || throw(ArgumentError("modular axes exceed address space"))
    env = _admit_execution_resources(;directory,memory_bytes=Int(axes))
    point = _equilibrium_point(input)
    _equilibrium_la_passport!(input,point)
    (;p,n,s,g) = point
    max_bytes = Int(env["additional_safe_bytes"])
    plan = LinkedCore.linked_modular_plan(p,n,s,g,model;options...,max_bytes)
    if haskey(request.r,"offgrid")
        plan = LinkedCore.linked_modular_offgrid_plan(plan,model,request.r["offgrid"];max_bytes)
        ne = plan.ne
    end
    copies = request.save_free ? request.iteration.free : 1
    record = _modular_record_bytes(plan)
    disk = _modular_base_disk(plan,request.iteration.steps,request.iteration.free,request.save_free;
        full_matrices)
    memory = big(plan.required_bytes)
    if hasproperty(request.iteration,:anderson)
        anderson = LinkedCore.linked_modular_anderson_plan(plan.nz,plan.ne,plan.nk,options.history,
            request.iteration.steps,request.iteration.anderson)
        memory += anderson.extra_bytes
        disk += 2big(anderson.log_bytes)
        memory<=typemax(Int) || throw(ArgumentError("Anderson plan exceeds address space"))
        plan = (;plan...,anderson,required_bytes=Int(memory))
    end
    if haskey(request.r,"save_history")
        compact = get(request.iteration,:accelerator,:none)===:diagonal
        history_window = LinkedCore.linked_modular_window_plan(plan.nz,plan.ne,plan.nk,options.history,
            request.iteration.steps,compact)
        memory += history_window.extra_bytes
        disk += history_window.disk_bytes
        memory<=typemax(Int) || throw(ArgumentError("history window exceeds address space"))
        plan = (;plan...,history_window,required_bytes=Int(memory))
    end
    if hasproperty(request.iteration,:quadrature)
        (;cell_level,guard_order,steps,free) = request.iteration
        cell = LinkedCore.linked_modular_cell_plan(plan.nz,plan.ne,plan.nk,plan.pad,options.workers;
            level=cell_level,guard_order,cell_rule=get(request.iteration,:cell_rule,:fejer2),
            cell_moments=get(request.iteration,:cell_moments,false),
            cell_support=get(request.iteration,:cell_support,:none),
            cell_candidate_limit=get(request.iteration,:cell_candidate_limit,4096))
        cell_cost = _modular_cell_cost(plan,cell,steps,free,request.save_free)
        disk += cell_cost.disk
        memory += cell_cost.memory
        memory<=typemax(Int) || throw(ArgumentError("adaptive plan exceeds address space"))
        plan = (;plan...,cell,required_bytes=Int(memory))
    end
    if hasproperty(request.iteration,:radial_rule)
        (;steps,free) = request.iteration
        radial = LinkedCore.linked_modular_radial_plan(plan.nz,plan.ne,plan.nk,plan.modes,
            plan.periods,plan.shift;_modular_radial_options(request.r)...)
        # На каждом сохранённом шаге исходные радиусы и удвоенный
        # прямой порядок. Опись панелей и полюсов входит в оба TOML.
        logs = copies*big(plan.nk)*(2^14+1024big(radial.max_real))+(steps+free)*2^14
        if get(radial,:radial_inertia,false)
            logs += copies*big(plan.nk)*radial.classes*256
            disk += copies*record
        end
        disk += 2copies*record+2logs
        memory += radial.extra_bytes+3logs
        memory<=typemax(Int) || throw(ArgumentError("radial plan exceeds address space"))
        plan = (;plan...,radial,required_bytes=Int(memory))
    end
    if request.mass_order>0
        # Ограничиваем панели до уточнения радиуса по фактическим n,p.
        # Повторный допуск в Solver использует уже известную границу.
        slots = min(options.workers,plan.nk)
        order = 2request.mass_order
        capacity = (20+2ceil(Int,log2(plan.ne))+4*(6+1024))*order
        z2 = big(nz)^2
        if iszero(plan.shift)
            buffers = z2*(4plan.nk+1)+slots*(z2*(ne+plan.periods+40)+16ne)
            memory += 16buffers+256big(plan.nk)+192capacity+64order^2
            disk += 32z2*(4plan.nk+1)+2^16*big(plan.nk)
        else
            d = abs(plan.shift)
            periods = Base.checked_add(cld(plan.ne,d),plan.periods-1)
            longest = nextprod((2,3,5),Base.checked_add(plan.ne,Base.checked_mul(periods-1,d)))
            working = z2*(2big(ne)+4big(periods)+64)+(z2+4)*longest+40big(ne)
            memory += plan.chain_bytes+16*(slots*working+z2*(6big(plan.nk)+8))+
                512(big(periods)+plan.nk)+3*192big(capacity)+64big(order)^2
            disk += 32z2*(5plan.nk+2)+2^17*big(plan.nk)
            if get(request.r,"mass_near",false)
                near = LinkedCore.linked_modular_field_near_plan(plan.nz,plan.nk,plan.periods÷2,options.workers)
                memory += near.extra_bytes
                disk += near.disk_bytes
                plan = (;plan...,mass_near=near)
            end
        end
    end
    if request.iteration.prepare===:transfer_newton
        # Подготовка и спектральная квадратура выполняются последовательно.
        extra = LinkedCore._modular_transfer_newton_bytes(nz,ne,plan.nk,request.iteration.steps)
        memory = max(memory,big(plan.required_bytes)+extra)
        if haskey(request.r,"newton_acceptance")
            cost = LinkedCore.linked_modular_direct_plan()
            plan = (;plan...,newton_acceptance=cost)
            memory += cost.extra_bytes
            disk += cost.disk_bytes
        end
    end
    if haskey(request.r,"start_fraction")
        extra = LinkedCore._modular_fill_start_bytes(plan.nz,plan.ne,plan.nk)
        memory += extra
        disk += extra+2^16
    end
    if !isnothing(request.group_start)
        # Окончательные метки требуют фактической опоры всех ядер и колец.
        max(request.group_start.a,request.group_start.b)<=plan.ne ||
            throw(ArgumentError("group index outside the energy grid"))
        extra_bytes = LinkedCore.linked_modular_fill_group_bytes(plan.nz,plan.ne,plan.nk)
        data = 2big(plan.matrix)+8big(plan.nz)+2^17+1024big(plan.ne)
        memory += extra_bytes
        disk += data
        data<=typemax(Int) || throw(ArgumentError("group start exceeds address space"))
        plan = (;plan...,group_start=(;extra_bytes,disk_bytes=Int(data)))
    end
    if haskey(request.r,"la_sampling")
        cost = LinkedCore.linked_modular_resolved_la_plan(plan,model,p,s,g;
            options.la_options,options.workers,max_bytes)
        memory += cost.extra_bytes
        disk += (full_matrices ? 2record : 0)+big(cost.disk_bytes)
        plan = (;plan...,la_sampling=cost)
        if hasproperty(plan,:cell)
            joint_la = LinkedCore.linked_modular_joint_plan(plan;max_bytes)
            memory += joint_la.extra_bytes
            disk += record+2^20
            plan = (;plan...,joint_la)
        end
    end
    if haskey(request.r,"start_exchange")
        exchange_start = LinkedCore.linked_modular_exchange_plan(plan.nz,plan.ne,plan.nk)
        memory += exchange_start.extra_bytes
        disk += exchange_start.disk_bytes
        plan = (;plan...,exchange_start)
    end
    if haskey(request.r,"phase_power")
        cost = LinkedCore.linked_modular_phase_plan(plan.nz,plan.ne,plan.nk,plan.offgrid.factor)
        memory += cost.extra_bytes
        disk += cost.disk_bytes
        plan = (;plan...,phase_power=cost)
    end
    max(memory,disk)<=typemax(Int) || throw(ArgumentError("modular data exceed address space"))
    environment = _admit_execution_resources(;memory_bytes=Int(memory),disk_bytes=Int(disk),directory)
    la_input = hasproperty(plan,:la_sampling) ? (;p,s,g,options.la_options) : nothing
    return (;point,plan,environment,la_input,max_bytes=min(max_bytes,Int(environment["additional_safe_bytes"])))
end
