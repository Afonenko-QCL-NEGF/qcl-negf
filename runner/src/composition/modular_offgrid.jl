# Сетка подцентров задаёт состояние. Внутренние узлы интегрирования
# переопределяются на каждом шаге и не становятся узлами следующего входа.
function _modular_subcell_options(r,model)
    free = get(r,"free",1)
    r["offgrid"] isa Int && r["offgrid"] in (3,5) &&
        r["quadrature"]=="adaptive" && get(r,"backend","band")=="band" &&
        model.id in (:M3,:M4,:M5,:M6,:M7,:M8) && model.representation===:bdd_coordinates &&
        get(r,"accelerator","none") in ("none","diagonal") && get(r,"history",0)===0 &&
        free isa Int && 1<=free<=1050 && (free==1 || get(r,"save_free",false)===true) &&
        !any(k->haskey(r,k),("phase_power","phase_start","group_start",
            "start_fraction","anderson","save_history","radial_rule")) ||
        throw(ArgumentError("adaptive offgrid needs 3 or 5 subcells, BDD M3…M8, band, no history and all free steps saved"))
    return nothing
end

function _modular_requested_shift(t)
    h = get(t["request"],"shift",nothing)
    s = get(t["request"],"offgrid",1)
    return h isa Int && s isa Int && (s==1 || s in 3:2:15) &&
        t["shift"] isa Int && big(h)*s==t["shift"]
end

function _modular_offgrid_controls(plan)
    hasproperty(plan,:la_sampling) || return (:centres,:transfer)
    old = (:centres,:transfer,:rebuilt,:retained)
    return hasproperty(plan,:joint_la) ? (old...,:held) : old
end

function _modular_save_offgrid!(directory,t,control,plan)
    root = mkdir(joinpath(directory,"offgrid"))
    files = Dict{String,Any}()
    measurements = Dict{String,Any}()
    names = _modular_offgrid_controls(plan)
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
    adaptive = op["quadrature"]=="adaptive"
    op["quadrature"]==get(req,"quadrature","centres") &&
        (adaptive || op["quadrature"]=="centres") && haskey(t,"cell_files")==adaptive &&
        haskey(t["plan"],"cell")==adaptive &&
        it["prepare"]!="transfer_newton" && op["dispersion"]=="causal" &&
        it["check_pairs"]===get(req,"check_pairs",true)===true &&
        !any(k->haskey(t,k),("radial_files","mass","offset","newton")) &&
        get(req,"offset",false)===false && get(req,"mass_order",0)===0 ||
        throw(ArgumentError("incompatible offgrid checkpoint"))
    _modular_offgrid_check_grid(t,plan)
    if adaptive
        _modular_subcell_options(req,LinkedCore.linked_modular_model(req["model"]))
        t["model"]["id"]==req["model"] && t["model"]["representation"]=="bdd_coordinates" &&
            t["plan"]["history"]===0 && op["backend"]=="band" &&
            it["quadrature"]=="adaptive" && it["free"]===get(req,"free",1) &&
            get(it,"accelerator","none")==get(req,"accelerator","none") &&
            all(k->!haskey(t["plan"],k),("anderson","history_window")) ||
            throw(ArgumentError("inconsistent adaptive subcell configuration"))
    end
    files,controls = t["offgrid_files"],t["offgrid_controls"]
    names = String.(_modular_offgrid_controls(plan))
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
        adaptive ? ("integral","sources","within") : ("integral","sources")
    if adaptive && resolved
        gaps = (gaps...,"within","within_inherited","exchange_integrated")
    end
    keys(info)==Set(("dispersion",gaps...)) && 0<=info["dispersion"]<Inf ||
        throw(ArgumentError("invalid offgrid dispersion"))
    for key in gaps
        r = info[key]
        keys(r)==Set(["number","profile","current","power","potential","G","L","P",
            "used_n","used_p","fresh_n","fresh_p"]) &&
            all(k->r[k] isa Float64 && isfinite(r[k]) && (k=="number" || r[k]>=0),keys(r)) ||
            throw(ArgumentError("incomplete offgrid comparison"))
    end
    if adaptive
        # Эти разности доступны и без повторного чтения тяжёлых матриц.
        centre = last(t["cell_files"])
        fixed = centre["mode_files"]
        fine = centre["metrics"]
        x = controls["centres"]["metrics"]
        y = controls["transfer"]["metrics"]
        all(k->fixed[k]==t["mode_files"][k],("used_n","used_p","used_U")) &&
            centre["step"]===it["free"] && info["within"]["used_n"]===0.0 &&
            info["within"]["used_p"]===0.0 ||
            throw(ArgumentError("different inputs for the subcell centre and integral"))
        function gap(name,a,b)
            info[name]["number"]===b["I"]-a["I"] &&
                info[name]["power"]===abs(b["fresh"]-a["fresh"]) ||
                throw(ArgumentError("changed subcell reference for $name"))
        end
        gap("integral",x,y)
        gap("within",fine,t["metrics"])
        if resolved
            z = controls["rebuilt"]["metrics"]
            u = controls["retained"]["metrics"]
            v = controls["held"]["metrics"]
            all(k->info["within_inherited"][k]===0.0,("used_n","used_p")) ||
                throw(ArgumentError("inherited subcell inputs differ"))
            gap("exchange",y,z)
            gap("exchange_actual",u,fine)
            gap("exchange_integrated",v,t["metrics"])
            gap("within_inherited",u,v)
            gap("sources",z,fine)
            gap("sources_inherited",y,u)
        else
            gap("sources",y,fine)
        end
    end
    resolved && _modular_check_la_gaps(t)
    return nothing
end
