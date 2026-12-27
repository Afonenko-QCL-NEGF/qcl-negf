const _MODULAR_KEYS = ("schema","base","model","representation","shift","backend","dispersion",
    "phases","tails","history","prepare","steps","free","blend","check_pairs","seed_factor","save_free","offset",
    "accelerator","mass_order")

function _modular_request(card)
    isfile(card) && !islink(card) || throw(ArgumentError("missing modular card"))
    bytes = read(card)
    digest = bytes2hex(sha256(bytes))
    r = try
        TOML.parse(String(bytes))
    catch e
        e isa TOML.ParserError || rethrow()
        throw(ArgumentError("invalid modular TOML"))
    end
    get(r,"schema",nothing)=="qcl-modular-input/v1" && all(in(_MODULAR_KEYS),keys(r)) &&
        get(r,"base",nothing) isa String && !isempty(r["base"]) && !isabspath(r["base"]) &&
        get(r,"model",nothing) isa String && get(r,"shift",nothing) isa Int ||
        throw(ArgumentError("expected modular input, relative base, model and integer shift"))
    for name in ("backend","dispersion","representation","prepare","accelerator")
        get(r,name,"") isa String || throw(ArgumentError("expected a string for $name"))
    end
    rep = haskey(r,"representation") ? Symbol(r["representation"]) : nothing
    model = LinkedCore.linked_modular_model(r["model"];representation=rep)
    shift = r["shift"]
    phases,tails = get(r,"phases",17),get(r,"tails",model.representation===:bdd_coordinates ? 0 : 1)
    backend,dispersion = Symbol(get(r,"backend","band")),Symbol(get(r,"dispersion","causal"))
    history,prepare = get(r,"history",0),Symbol(get(r,"prepare","none"))
    accelerator = Symbol(get(r,"accelerator","none"))
    mass_order = get(r,"mass_order",0)
    mass_order isa Int && (iszero(mass_order) || (2<=mass_order<=64 && iszero(shift))) ||
        throw(ArgumentError("mass_order requires zero bias and order 2:64"))
    steps,free = get(r,"steps",0),get(r,"free",1)
    blend,check_pairs,factor = get(r,"blend",0.5),get(r,"check_pairs",true),get(r,"seed_factor",1.)
    save_free,offset = get(r,"save_free",false),get(r,"offset",false)
    save_free isa Bool && offset isa Bool || throw(ArgumentError("Boolean save_free and offset required"))
    finite(v) = v isa Union{Int,Float64} && isfinite(v)
    all(x->x isa Int,(steps,free,history,phases,tails)) && phases>=1 && isodd(phases) && tails>=0 &&
        (model.representation!==:bdd_coordinates || iszero(tails)) &&
        backend in (:band,:direct) && dispersion in (:causal,:truncated) &&
        (accelerator===:none || (backend===:band && model.representation===:bdd_coordinates &&
            ((accelerator===:diagonal && model.covariance===:D) ||
             (accelerator===:block && model.covariance===:full)))) &&
        prepare in (:none,:thermal,:damped,:charge,:transfer) && (prepare===:none)==iszero(steps) &&
        (prepare!==:thermal || iszero(shift)) && (!(prepare in (:charge,:transfer)) || !iszero(shift)) &&
        0<=steps<=1049 && 1<=free<=1050-steps && 0<=history<=24 &&
        finite(blend) && 0<blend<=1 && check_pairs isa Bool && finite(factor) && factor>0 ||
        throw(ArgumentError("incompatible modular geometry, preparation or free steps"))
    base = abspath(dirname(card),r["base"])
    islink(base) && throw(ArgumentError("unexpected base symlink"))
    input = _equilibrium_card(base)
    cfg = input.cfg
    get(cfg,"bdd_coordinates",false)===true && get(cfg,"bdd_interface","")=="local_product" &&
        cfg["roughness"]=="exponential" && get(cfg,"lo_longitudinal","axis")=="continuum" &&
        get(cfg,"impurity_radial","node")=="node" && iszero(cfg["eta_meV"]) &&
        !isnothing(input.acoustic) && input.acoustic.algorithm=="direct" &&
        !haskey(cfg,"bdd_quadrature") && -input.ne<shift<input.ne ||
        throw(ArgumentError("expected a full BDD material card and a shift inside the energy window"))
    # Старт задаёт только ширину начальной пары. Опции итератора и поля
    # старой карточки относятся к сопоставлению с исходным путём.
    width_meV = cfg["seed_meV"]*factor
    isfinite(width_meV) && width_meV>0 || throw(ArgumentError("invalid starting width"))
    a = input.acoustic
    la_options = (;cutoff=a.cutoff_meV*u"meV",vertex=Symbol(a.vertex),a.nangle,a.order,a.phase_limit)
    options = (;shift,periods=cfg["bdd_periods"],workers=Threads.nthreads(:default),backend,
        dispersion,phases,tails,history,roughness=Symbol(cfg["roughness"]),
        lo_longitudinal=Symbol(cfg["lo_longitudinal"]),la_options,projection_tolerance=cfg["projection_limit"])
    iteration = (;prepare,steps,free,blend=Float64(blend),check_pairs)
    haskey(r,"accelerator") && (iteration = (;iteration...,accelerator))
    return (;r,digest,base,input,model,width_meV,options,iteration,save_free,offset,mass_order)
end

function _modular_admission(request,output)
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
    copies = request.save_free ? request.iteration.free : 1
    record = 7big(plan.matrix)+8(nz+1)*ne*plan.nk+32nz+2^16
    disk = copies*record+plan.kernel_bytes+2^24+2048*(ne+nz^2)+
        (request.iteration.steps+request.iteration.free)*(2^15+128nz)
    memory = big(plan.required_bytes)
    if request.mass_order>0
        # Ограничиваем панели до уточнения радиуса по фактическим n,p.
        # Повторный допуск в Solver использует уже известную границу.
        slots = min(options.workers,plan.nk)
        order = 2request.mass_order
        capacity = (20+2ceil(Int,log2(plan.ne))+4*(6+1024))*order
        buffers = nz^2*(4plan.nk+1)+slots*(nz^2*(ne+plan.periods+40)+16ne)
        memory += 16buffers+256big(plan.nk)+192capacity+64order^2
        disk += 32big(nz)^2*(4plan.nk+1)+2^16*big(plan.nk)
    end
    max(memory,disk)<=typemax(Int) || throw(ArgumentError("modular data exceed address space"))
    environment = _admit_execution_resources(;memory_bytes=Int(memory),disk_bytes=Int(disk),directory)
    return (;point,plan,environment,max_bytes=min(max_bytes,Int(environment["additional_safe_bytes"])))
end
