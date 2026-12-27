# Один альтернативный старт C на том же входе F.used. Из результата F
# используются оба интеграла, а прежние n,p остаются в собственной описи.
const _MODULAR_EXCHANGE_ARRAYS = ("used_n","used_p","L","P")

function _modular_exchange_options(r,model)
    haskey(r,"start_exchange") || return nothing
    f = r["start_exchange"]
    f isa Float64 && 0. < f < 1. && LinkedCore._modular_la_profile(model) &&
        r["shift"] isa Int && !iszero(r["shift"]) &&
        get(r,"quadrature","centres")=="adaptive" && get(r,"la_sampling","")=="resolved" &&
        get(r,"prepare","none")=="none" && get(r,"steps",0)===0 &&
        get(r,"save_free",false)===true && get(r,"check_pairs",true)===true &&
        get(r,"history",0)===0 &&
        !any(k->haskey(r,k),("seed_factor","start_fraction","group_start","phase_start")) ||
        throw(ArgumentError("start_exchange requires a fraction in (0,1), joint BDD field and saved free steps without preparation"))
    _modular_subcell_options(r,model)
    _modular_la_sampling(r,model)
    return nothing
end

function _modular_exchange_parent(request,parent,plan)
    haskey(request.r,"start_exchange") || return nothing
    !isnothing(parent) && parent.from===:used && parent.t["shift"]===plan.shift ||
        throw(ArgumentError("start_exchange requires the used input at the same nonzero bias"))
    (;t) = parent
    r,it = t["request"],t["iteration"]
    it["free"]===1 && it["steps"]===0 && it["prepare"]=="none" &&
        get(r,"save_free",false)===true && !haskey(r,"start_exchange") &&
        get(request.r,"accelerator","none")==get(r,"accelerator","none") &&
        length(t["checks"])==1 && isempty(t["preparation"]) ||
        throw(ArgumentError("start_exchange requires one saved ordinary response without preparation"))
    return nothing
end

# При проверке родителя его способ старта может отличаться от нового.
function _modular_exchange_cost(t)
    p = t["plan"]
    active = haskey(t["request"],"start_exchange")
    active==haskey(p,"exchange_start")==haskey(t,"exchange_start") &&
        !haskey(t["request"],"exchange_start") && !haskey(t,"start_exchange") &&
        !haskey(p,"start_exchange") &&
        all(k->!haskey(t[k],"start_exchange") && !haskey(t[k],"exchange_start"),
            ("operator","iteration","storage")) ||
        throw(ArgumentError("inconsistent exchange start markers"))
    active || return (;extra_bytes=0,disk_bytes=0)
    cost = LinkedCore.linked_modular_exchange_plan(p["nz"],p["ne"],p["nk"])
    _modular_pair_identical(p["exchange_start"],_equilibrium_plain(cost)) ||
        throw(ArgumentError("changed exchange start resource plan"))
    return cost
end

function _modular_exchange_begin!(directory,t,parent,q,start)
    source = parent.t["mode_files"]
    read_response(k) = _modular_group_start_read(joinpath(parent.directory,k*".bin"),
        source[k],parent.shapes[k]...)
    L,P = read_response("L"),read_response("P")
    fraction = t["request"]["start_exchange"]
    result = LinkedCore.linked_modular_exchange_start(q,start,L,P;fraction)
    root = mkdir(joinpath(directory,"exchange_start"))
    files = Dict(k=>_equilibrium_binary(root,k,x) for (k,x) in
        zip(_MODULAR_EXCHANGE_ARRAYS,(start.n,start.p,L,P)))
    all(k->_modular_pair_identical(files[k],source[k]),_MODULAR_EXCHANGE_ARRAYS) &&
        _linked_file_digest(parent.summary)==parent.digest ||
        throw(ArgumentError("changed exchange reference arrays"))
    cell = only(parent.t["checks"])["cell"]
    t["exchange_start"] = _equilibrium_plain((;version=1,result.report...,files,
        U=source["used_U"],mu=start.mu,source_sha256=parent.digest,
        nodes=cell["nodes"],weights=cell["weights"]))
    return result.state
end

function _modular_exchange_match(rec,firstcheck)
    cell = firstcheck["cell"]
    return _modular_pair_identical(rec["nodes"],cell["nodes"]) &&
        _modular_pair_identical(rec["weights"],cell["weights"])
end

function _modular_exchange_finish!(directory,t,plan)
    haskey(t["request"],"start_exchange") || return nothing
    rec = t["exchange_start"]
    firstcheck = first(t["checks"])
    rec["same_rule"] = _modular_exchange_match(rec,firstcheck)
    rec["sheet_error"] = firstcheck["metrics"]["I"]-rec["number"]
    _modular_check_exchange(directory,t,plan)
    return nothing
end

function _modular_exchange_record(t,rec,firstfiles)
    req = t["request"]
    fields = ("version","fraction","number","holes","a","b","delta_n","delta_p",
        "files","U","mu","source_sha256","nodes","weights","same_rule","sheet_error")
    rec isa AbstractDict && keys(rec)==Set(fields) && rec["version"]===1 &&
        rec["files"] isa AbstractDict && keys(rec["files"])==Set(_MODULAR_EXCHANGE_ARRAYS) &&
        rec["fraction"]===req["start_exchange"] &&
        get(t,"restart_mode","")=="used" && get(t,"previous_sha256",nothing)==rec["source_sha256"] &&
        rec["source_sha256"] isa String && occursin(r"^[0-9a-f]{64}$",rec["source_sha256"]) &&
        rec["mu"]===t["mu"] && _modular_pair_identical(rec["U"],firstfiles["used_U"]) &&
        all(k->_modular_cell_real(rec[k]),("fraction","number","holes","a","b","delta_n",
            "delta_p","mu","sheet_error")) ||
        throw(ArgumentError("incomplete exchange start reference"))
    check = first(t["checks"])
    n = length(rec["nodes"])
    op = t["operator"]
    limit = op["cell_level"]
    2<=limit<=8 && 3<=n<=min(t["plan"]["cell"]["max_nodes"],(1<<limit)-1) &&
        _modular_cell_vector(rec["nodes"],n) &&
        _modular_cell_vector(rec["weights"],n) && rec["same_rule"]===_modular_exchange_match(rec,check) &&
        rec["sheet_error"]===check["metrics"]["I"]-rec["number"] ||
        throw(ArgumentError("changed exchange start measure or charge"))
    LinkedCore._modular_cell_rule(rec["nodes"],rec["weights"])
    kind = Symbol(get(op,"cell_rule","fejer2"))
    if kind===:resonance
        panels = (1<<limit)-n
        limit>=5 && isodd(panels) && 3<=panels<=(1<<limit)÷4 ||
            throw(ArgumentError("invalid number of resonance panels at exchange start"))
    else
        ispow2(n+1) || throw(ArgumentError("invalid exchange start rule size"))
        rule = LinkedCore._modular_cell_fejer(trailing_zeros(n+1),kind)
        isequal(rec["nodes"],rule.nodes) && isequal(rec["weights"],rule.weights) ||
            throw(ArgumentError("changed exchange start quadrature"))
    end
    return nothing
end

function _modular_exchange_replay(directory,t,plan)
    r = t["request"]
    root = joinpath(directory,"exchange_start")
    _modular_exchange_cost(t)
    active = haskey(r,"start_exchange")
    ispath(root)==active && !islink(root) ||
        throw(ArgumentError("unexpected exchange start directory"))
    active || return nothing
    _modular_exchange_options(r,_modular_model(r))
    isdir(root) && Set(readdir(root))==Set(k*".bin" for k in _MODULAR_EXCHANGE_ARRAYS) &&
        t["iteration"]["prepare"]=="none" && isempty(t["preparation"]) &&
        t["iteration"]["steps"]===0 && !iszero(t["shift"]) &&
        haskey(t["plan"],"joint_la") && haskey(t["plan"],"la_sampling") ||
        throw(ArgumentError("invalid exchange start layout"))
    rec,files = t["exchange_start"],_modular_phase_first(t)
    _modular_exchange_record(t,rec,files)
    (;nz,ne,nk) = plan
    axes = t["axes"]
    q = (;op=(;nz,ne,nk,wk=collect(Float64,axes["wk"]),step=axes["step"]),
        units=(;spin=axes["spin"],target_dimless=axes["target_dimless"]))
    area = t["iteration"]["free"]==1 ? directory : joinpath(directory,"free_1")
    U = _modular_group_start_read(joinpath(area,"used_U.bin"),rec["U"],Float64,(nz,))
    read_origin(k) = _modular_group_start_read(joinpath(root,k*".bin"),
        rec["files"][k],ComplexF64,(nz,nz,ne,nk))
    x = (;n=read_origin("used_n"),p=read_origin("used_p"),U,mu=rec["mu"])
    result = LinkedCore.linked_modular_exchange_start(q,x,read_origin("L"),read_origin("P");
        fraction=rec["fraction"])
    all(k->getproperty(result.report,k)===rec[String(k)],keys(result.report)) ||
        throw(ArgumentError("exchange coefficients or source integrals do not reproduce"))
    for (name,value) in (("used_n",result.state.n),("used_p",result.state.p))
        path = joinpath(area,name*".bin")
        meta = files[name]
        _modular_group_start_file(path,meta,ComplexF64,(nz,nz,ne,nk))
        bytes2hex(sha256(reinterpret(UInt8,vec(value))))==meta["sha256"]==_linked_file_digest(path) ||
            throw(ArgumentError("exchange start differs from the first free $name"))
    end
    return nothing
end

function _modular_check_exchange(directory,t,plan)
    try
        _modular_exchange_replay(directory,t,plan)
    catch e
        e isa Union{KeyError,BoundsError,TypeError,MethodError,DimensionMismatch} || rethrow()
        throw(ArgumentError("incomplete or malformed exchange start record"))
    end
    return nothing
end
