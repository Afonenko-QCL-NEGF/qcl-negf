_modular_seal(t) = filter(p->first(p) ∉ ("elapsed_seconds","maxrss_bytes","seal_sha256"),t)

# Начальный участок transfer и действия F, Jv учитываются раздельно.
# Для восстановления берём только полный свободный шаг с исходным μ.
function _modular_check_newton(t)
    it = t["iteration"]
    enabled = it["prepare"]=="transfer_newton"
    enabled==(get(t["request"],"prepare","none")=="transfer_newton")==haskey(t,"newton") ||
        throw(ArgumentError("inconsistent modular Newton strategy"))
    direct = _modular_direct_markers(t)
    enabled || return
    j = t["newton"]
    j isa AbstractDict &&
        all(k->get(j,k,nothing) isa Int && 0<=j[k]<=1050,
            ("warmup","budget","calls","f_calls","jv_calls","accepted")) &&
        get(j,"history",nothing) isa AbstractVector ||
        throw(ArgumentError("missing modular Newton counts"))
    steps = it["steps"]
    warmup = length(t["preparation"])
    calls = j["calls"]
    start = warmup+calls
    reserved = direct ? LinkedCore._MODULAR_TRANSFER_WARMUP : warmup
    it["accelerator"]=="diagonal" && !iszero(t["shift"]) &&
        LinkedCore._modular_la_profile(_modular_model(t["request"])) &&
        t["groups"]["groups"]==t["groups"]["rings"]["groups"]==1 &&
        steps==t["request"]["steps"] && 1<=steps<=1049 &&
        1<=warmup==j["warmup"]<=min(224,steps) &&
        all(r->r["mode"]=="transfer",t["preparation"]) &&
        calls==j["f_calls"]+j["jv_calls"]<=j["budget"]==steps-reserved &&
        j["accepted"]==count(r->r["accepted"]===true,j["history"]) &&
        ((calls==0)==(j["status"] in ("warmup_only","warmup_ready"))) &&
        t["steps"]==start+length(t["checks"])==start+it["free"]<=1050 &&
        all(i->t["checks"][i]["step"]==start+i && t["checks"][i]["mode"]=="free",
            eachindex(t["checks"])) ||
        throw(ArgumentError("invalid modular Newton budget or free step"))
    nf,nj = Int(calls>0),0
    for (i,r) in enumerate(j["history"])
        stopped = i==length(j["history"]) && isempty(r["trials"]) &&
            j["status"] in ("border_cancelled","linear_failure") && !r["accepted"]
        r["outer"]==i && r["f_calls"]>=nf && r["jv_calls"]>=nj &&
            (stopped || nf+nj<r["calls"]) &&
            r["calls"]==r["f_calls"]+r["jv_calls"]<=calls &&
            r["step"]==warmup+r["calls"] ||
            throw(ArgumentError("invalid modular Newton progress"))
        nf,nj = r["f_calls"],r["jv_calls"]
    end
    (nf,nj)==(j["f_calls"],j["jv_calls"]) ||
        throw(ArgumentError("incomplete modular Newton history"))
    direct && _modular_check_direct_newton(t)
    return nothing
end

function _modular_shapes(plan)
    (;nz,ne,nk) = plan
    shapes = Dict{String,Tuple}(
        k=>(ComplexF64,(nz,nz,ne,nk)) for k in ("G","L","P","used_n","used_p","fresh_n","fresh_p"))
    for name in ("used_U","fresh_U","profile")
        shapes[name] = (Float64,(nz,))
    end
    shapes["face_current"] = (Float64,(nz+1,ne,nk))
    shapes["current"] = (Float64,(nz+1,))
    return shapes
end

function _modular_check_arrays(directory,files,plan)
    regular(path) = isfile(path) && !islink(path)
    shapes = _modular_shapes(plan)
    keys(files)==keys(shapes) &&
        Set(filter(f->endswith(f,".bin"),readdir(directory)))==Set(k*".bin" for k in keys(shapes)) ||
        throw(ArgumentError("incorrect modular checkpoint file set"))
    for (name,(T,dims)) in shapes
        meta = files[name]
        file = joinpath(directory,name*".bin")
        meta["shape"]==collect(dims) && meta["element"]==string(T) && regular(file) &&
            filesize(file)==sizeof(T)*prod(dims) && _linked_file_digest(file)==meta["sha256"] ||
            throw(ArgumentError("corrupt modular array $name"))
    end
    return shapes
end

function _modular_parent(directory,report,plan,from;la_input=nothing)
    regular(path) = isfile(path) && !islink(path)
    summary = joinpath(directory,"summary.toml")
    seal = joinpath(directory,"modular.toml")
    isdir(directory) && !islink(directory) && regular(summary) && regular(seal) ||
        throw(ArgumentError("missing modular checkpoint"))
    digest = _linked_file_digest(summary)
    t = TOML.parsefile(summary)
    get(t,"schema","")=="qcl-modular/v1" && get(t,"process","")=="completed" &&
        get(t,"diagnostic_only",nothing)===true && get(t,"physical_validation","")=="pending" &&
        get(t,"mode_endian","")=="little" && get(t,"seal_sha256","")==_linked_file_digest(seal) &&
        isequal(TOML.parsefile(seal),_modular_seal(t)) ||
        throw(ArgumentError("invalid modular checkpoint seal"))
    for key in ("base_sha256","model","configuration","versions","passport","source_identity","operator")
        isequal(get(t,key,nothing),report[key]) || throw(ArgumentError("changed modular $key"))
    end
    _modular_requested_shift(t) &&
        get(t["request"],"dispersion","causal")==t["operator"]["dispersion"] &&
        t["mu"] isa Float64 && isfinite(t["mu"]) && t["shift"] isa Int && -plan.ne<t["shift"]<plan.ne &&
        t["voltage"]==t["shift"]*plan.step &&
        t["axes"]["faces_nm"]==report["passport"]["faces_nm"] &&
        (t["input_sha256"]!=report["input_sha256"] || t["shift"]==plan.shift) ||
        throw(ArgumentError("invalid modular axes, bias or mu"))
    _modular_check_discretization(t)
    _check_centre_parent(t)
    _modular_check_profile(t,plan)
    shapes = _modular_check_arrays(directory,t["mode_files"],plan)
    _modular_check_witness(directory,t)
    _modular_check_newton(t)
    _modular_check_anderson(t)
    _modular_check_steps(directory,t,plan)
    _modular_check_window(directory,t)
    from===:history && _modular_window_link(t,report)
    _modular_check_cells(directory,t)
    _modular_check_exchange(directory,t,plan)
    _modular_check_radial(directory,t)
    _modular_check_offgrid(directory,t,plan,la_input)
    _modular_check_fill_start(directory,t,plan)
    _modular_check_group_start(directory,t,plan)
    _modular_check_phase(directory,t,plan)
    _modular_check_mass(directory,t,plan)
    _modular_check_usage(t)
    _linked_file_digest(summary)==digest || throw(ArgumentError("changed modular parent"))
    report["previous_sha256"] = digest
    report["restart_mode"] = String(from)
    return (;directory,summary,digest,t,shapes,from)
end

function _modular_resume(parent,axes)
    (;t,summary,digest,from,directory,shapes) = parent
    isequal(t["axes"],axes) || throw(ArgumentError("modular axes differ on restart"))
    first_step = from===:history && t["iteration"]["free"]>1
    files = first_step ? first(t["free_files"]) : t["mode_files"]
    area = first_step ? joinpath(directory,"free_1") : directory
    source = from===:history ? :used : from
    function load_array(suffix)
        name = String(source)*"_"*suffix
        T,dims = shapes[name]
        file = joinpath(area,name*".bin")
        a = read!(file,Array{T}(undef,dims))
        bytes2hex(sha256(reinterpret(UInt8,vec(a))))==files[name]["sha256"] &&
            all(isfinite,a) || throw(ArgumentError("invalid restart data for $name"))
        return a
    end
    state = (;n=load_array("n"),p=load_array("p"),U=load_array("U"),mu=t["mu"])
    _linked_file_digest(summary)==digest || throw(ArgumentError("changed restart summary"))
    return state
end

function _modular_save!(directory,report,out,plan;prefix=nothing,la_input=nothing)
    r = out.result
    (;used,fresh,data,profile,metrics,channels,window) = r
    used.mu==fresh.mu || error("mu changed during a free step")
    files = _modular_write_arrays(directory,r,plan)
    merge!(report,_equilibrium_plain((;process="completed",mode_files=files,used.mu,
        metrics,channels,window,out.steps,out.tail,out.preparation,out.checks)))
    hasproperty(out,:newton) && (report["newton"]=_equilibrium_plain(out.newton))
    if !isnothing(prefix)
        report["preparation"] = vcat(prefix,report["preparation"])
    end
    _modular_check_profile(report,plan)
    _modular_exchange_finish!(directory,report,plan)
    _modular_check_window(directory,report)
    _modular_check_newton(report)
    _modular_check_anderson(report)
    _modular_check_radial(directory,report)
    _modular_check_offgrid(directory,report,plan,la_input)
    _modular_check_fill_start(directory,report,plan)
    _modular_check_group_start(directory,report,plan)
    _modular_phase_files!(report)
    _modular_check_phase(directory,report,plan)
    report["method_usage"] = _modular_method_usage(report)
    _equilibrium_publish(directory,report,"modular.toml")
    report["seal_sha256"] = _linked_file_digest(joinpath(directory,"modular.toml"))
    return report
end
