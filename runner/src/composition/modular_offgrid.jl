function _modular_requested_shift(t)
    h = get(t["request"],"shift",nothing)
    s = get(t["request"],"offgrid",1)
    return h isa Int && s isa Int && (s==1 || s in 3:2:15) &&
        t["shift"] isa Int && big(h)*s==t["shift"]
end

function _modular_save_offgrid!(directory,t,control,plan)
    root = mkdir(joinpath(directory,"offgrid"))
    files = Dict{String,Any}()
    measurements = Dict{String,Any}()
    names = hasproperty(plan,:la_sampling) ? (:centres,:transfer,:rebuilt,:retained) : (:centres,:transfer)
    for key in names
        name = String(key)
        r = control[key]
        dims = key===:centres ? (;plan.nz,ne=plan.offgrid.ne,plan.nk) : plan
        files[name] = _modular_write_arrays(mkdir(joinpath(root,name)),r,dims)
        measurements[name] = _equilibrium_plain((;r.metrics,r.channels,r.window))
    end
    t["offgrid_files"] = files
    t["offgrid_controls"] = measurements
    t["offgrid"] = _equilibrium_plain(control.info)
    return nothing
end

function _modular_offgrid_check_grid(t,plan)
    a,p,op,req = t["axes"],t["plan"],t["operator"],t["request"]
    base = t["passport"]
    coarse = p["offgrid"]
    s = req["offgrid"]
    h = req["shift"]
    n = length(base["energy_meV"])
    m = plan.offgrid
    d = iszero(h) ? n : abs(h)
    pad = p["periods"]÷2*abs(h)
    s isa Int && s in 3:2:15 && s===op["offgrid"]===m.factor===coarse["factor"] &&
        _modular_requested_shift(t) && -n<h<n && m.ne===n===coarse["ne"] &&
        coarse["shift"]===h && coarse["step"]===m.step &&
        coarse["classes"]===d && coarse["pad"]===pad && coarse["matrix"]===m.matrix &&
        coarse["extra_bytes"]===m.extra_bytes &&
        p["shift"]===t["shift"] && p["voltage"]==t["voltage"] &&
        p["classes"]===s*d && p["periods"]===op["periods"] &&
        p["pad"]===pad*s && p["ne"]===a["ne"]===plan.ne===n*s &&
        p["nz"]===a["nz"]===plan.nz && p["nk"]===a["nk"]===plan.nk &&
        p["matrix"]===plan.matrix && p["step"]===a["step"]===m.step/s &&
        p["required_bytes"]>=t["storage"]["required_bytes"]>=m.extra_bytes ||
        throw(ArgumentError("changed offgrid axes, partner shifts or budget"))
    k = base["E0_eV"]*1.e3
    for e in 1:n,j in 1:s
        value = base["energy_meV"][e]/k+(j-1-s÷2)*a["step"]
        actual = a["en"][(e-1)*s+j]
        isfinite(actual) && abs(actual-value)<=128eps(Float64)*max(1.,abs(value)) ||
            throw(ArgumentError("changed offgrid energy axis"))
    end
    for (name,kernel) in get(t,"inherited_kernels",t["kernel_witness"])
        shifts = name=="LO" ? [s*base["lo_steps"]] :
            name=="acoustic" && t["model"]["la"]=="inelastic_paired" ?
            [s*j for j in 0:base["acoustic"]["shifts"]] : [0]
        kernel["shifts"]==shifts && all(v->v isa Int,kernel["shifts"]) ||
            throw(ArgumentError("changed offgrid $name partners"))
    end
    return nothing
end

function _modular_check_offgrid(directory,t,plan,la_input=nothing)
    try
        _modular_check_offgrid_records(directory,t,plan,la_input)
    catch e
        e isa Union{KeyError,BoundsError,TypeError,MethodError,DimensionMismatch} || rethrow()
        throw(ArgumentError("incomplete or malformed offgrid checkpoint"))
    end
    return nothing
end

function _modular_check_offgrid_records(directory,t,plan,la_input)
    root = joinpath(directory,"offgrid")
    op,it,req = t["operator"],t["iteration"],t["request"]
    enabled = hasproperty(plan,:offgrid)
    enabled==haskey(req,"offgrid")==haskey(op,"offgrid")==haskey(t["plan"],"offgrid") &&
        !haskey(it,"offgrid") &&
        all(k->haskey(t,k)==enabled,("offgrid","offgrid_files","offgrid_controls","offgrid_resources")) &&
        ispath(root)==enabled && !islink(root) ||
        throw(ArgumentError("incorrect offgrid witness set"))
    resolved = _modular_check_la_sampling(directory,t,plan,la_input)
    enabled || return nothing
    op["quadrature"]==get(req,"quadrature","centres")=="centres" &&
        it["prepare"]!="transfer_newton" && op["dispersion"]=="causal" &&
        it["check_pairs"]===get(req,"check_pairs",true)===true &&
        !any(k->haskey(t,k),("cell_files","radial_files","mass","offset","newton")) &&
        get(req,"offset",false)===false && get(req,"mass_order",0)===0 ||
        throw(ArgumentError("incompatible offgrid checkpoint"))
    _modular_offgrid_check_grid(t,plan)
    files,controls = t["offgrid_files"],t["offgrid_controls"]
    names = resolved ? ("centres","transfer","rebuilt","retained") : ("centres","transfer")
    isdir(root) && keys(files)==keys(controls)==Set(names)==Set(readdir(root)) ||
        throw(ArgumentError("missing offgrid controls"))
    for name in names
        path = joinpath(root,name)
        isdir(path) && !islink(path) && files[name]["used_U"]==t["mode_files"]["used_U"] &&
            keys(controls[name]["channels"])==keys(t["channels"]) &&
            keys(controls[name]["metrics"])==keys(t["metrics"]) &&
            all(isfinite,values(controls[name]["metrics"])) ||
            throw(ArgumentError("changed offgrid control inputs or channels"))
        dims = name=="centres" ? (;plan.nz,ne=plan.offgrid.ne,plan.nk) : plan
        _modular_check_arrays(path,files[name],dims)
    end
    info = t["offgrid"]
    gaps = resolved ? ("integral","exchange","sources","exchange_actual","sources_inherited") :
        ("integral","sources")
    keys(info)==Set(("dispersion",gaps...)) && 0<=info["dispersion"]<Inf ||
        throw(ArgumentError("invalid offgrid dispersion"))
    for key in gaps
        r = info[key]
        keys(r)==Set(["number","profile","current","power","potential","G","L","P",
            "used_n","used_p","fresh_n","fresh_p"]) &&
            all(k->r[k] isa Float64 && isfinite(r[k]) && (k=="number" || r[k]>=0),keys(r)) ||
            throw(ArgumentError("incomplete offgrid comparison"))
    end
    resolved && _modular_check_la_gaps(t)
    return nothing
end
