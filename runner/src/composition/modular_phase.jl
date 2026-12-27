# Однократный выбор исходных инжекций для прямого свободного шага.
# В operator эти ключи не попадают, повтор :used не усредняет данные.
function _modular_phase_options(r,model)
    active = haskey(r,"phase_power")
    active || !haskey(r,"phase_start") || throw(ArgumentError("phase_start needs phase_power"))
    active || return nothing
    free = get(r,"free",1)
    r["phase_power"]===true &&
        get(r,"phase_start","resolved") in ("resolved","mean","mean_n","mean_p") &&
        model.id in (:M3,:M4,:M5,:M6,:M7,:M8) && model.representation===:bdd_coordinates &&
        get(r,"offgrid",nothing) isa Int && r["offgrid"] in 3:2:15 &&
        r["shift"] isa Int && !iszero(r["shift"]) &&
        get(r,"dispersion","causal")=="causal" && get(r,"backend","band")=="band" &&
        get(r,"quadrature","centres")=="centres" && get(r,"check_pairs",true)===true &&
        get(r,"accelerator","none") in ("none","diagonal") &&
        get(r,"prepare","none")=="none" && get(r,"steps",0)===0 &&
        free isa Int && 1<=free<=1050 && (free==1 || get(r,"save_free",false)===true) &&
        get(r,"mass_order",0)===0 && get(r,"offset",false)===false &&
        !any(k->haskey(r,k),("start_fraction","group_start","save_history","radial_rule")) ||
        throw(ArgumentError("phase diagnostics require paired free offgrid field steps on BDD M3…M8"))
    return nothing
end

_modular_phase_subset(files,prefix) = Dict(prefix*k=>files[prefix*k] for k in ("n","p","U"))
_modular_phase_first(t) = t["iteration"]["free"]==1 ? t["mode_files"] : first(t["free_files"])

function _modular_phase_start!(t,parent,q,start)
    mode = t["request"]["phase_start"]
    transfer = LinkedCore.linked_modular_phase_start(q,start;mode=Symbol(mode))
    source = _modular_phase_subset(parent.t["mode_files"],"fresh_")
    t["phase_start"] = _equilibrium_plain((;mode,q.offgrid.factor,q.op.ne,q.line.shift,
        source,transfer.changes))
    return transfer.state
end

function _modular_phase_files!(t)
    haskey(t,"phase_start") || return
    t["phase_start"]["files"] = _modular_phase_subset(_modular_phase_first(t),"used_")
end

function _modular_phase_layout(t,plan)
    r,p,it,op,env = t["request"],t["plan"],t["iteration"],t["operator"],t["environment"]
    model = LinkedCore.linked_modular_model(r["model"])
    _modular_phase_options(r,model)
    free,save = get(r,"free",1),get(r,"save_free",false)
    s = r["offgrid"]
    hasproperty(plan,:offgrid) && s===plan.offgrid.factor && s===p["offgrid"]["factor"] &&
        isequal(t["model"],_equilibrium_plain(model)) && _modular_requested_shift(t) &&
        op["backend"]=="band" && get(it,"accelerator","none")==get(r,"accelerator","none") &&
        it["steps"]===0 && it["prepare"]=="none" && isempty(t["preparation"]) &&
        save isa Bool && free===it["free"]===t["steps"]===length(t["checks"]) &&
        all(i->t["checks"][i]["step"]===i && t["checks"][i]["mode"]=="free",1:free) ||
        throw(ArgumentError("changed phase model, field or free steps"))
    cost = LinkedCore.linked_modular_phase_plan(plan.nz,plan.ne,plan.nk,s)
    disk = _modular_base_disk(p,0,free,save)+cost.disk_bytes
    haskey(p,"anderson") && (disk += 2big(p["anderson"]["log_bytes"]))
    isequal(_equilibrium_plain(cost),p["phase_power"]) &&
        p["required_bytes"] isa Int && p["required_bytes"]>=t["storage"]["required_bytes"]>0 &&
        env["required_memory_bytes"] isa Int &&
        big(p["required_bytes"])+cost.extra_bytes==env["required_memory_bytes"]<=env["additional_safe_bytes"] &&
        env["required_disk_bytes"] isa Int && disk==env["required_disk_bytes"] ||
        throw(ArgumentError("changed phase resource plan"))
    return s
end

function _modular_phase_changes(d)
    d isa AbstractDict && keys(d)==Set(("n","p","width")) &&
        all(x->_modular_cell_real(x) && 0. <= x <= 2.,values(d)) ||
        throw(ArgumentError("invalid phase differences"))
end

function _modular_phase_origin(directory,t,plan,s)
    rec = t["phase_start"]
    mode = rec["mode"]
    source,files,changes = rec["source"],rec["files"],rec["changes"]
    keys(rec)==Set(("mode","ne","factor","shift","source","files","changes")) &&
        mode==t["request"]["phase_start"] && rec["ne"]===plan.ne &&
        rec["shift"]===t["shift"] && rec["factor"]===s &&
        t["restart_mode"]=="fresh" && t["previous_sha256"] isa String &&
        occursin(r"^[0-9a-f]{64}$",t["previous_sha256"]) &&
        keys(source)==Set(("fresh_n","fresh_p","fresh_U")) &&
        isequal(files,_modular_phase_subset(_modular_phase_first(t),"used_")) &&
        isequal(files["used_U"],source["fresh_U"]) ||
        throw(ArgumentError("phase start differs from the first input or source"))
    _modular_phase_changes(changes)
    mode!="resolved" || iszero(changes["width"]) ||
        throw(ArgumentError("width changed in resolved phase start"))
    area = t["iteration"]["free"]==1 ? directory : joinpath(directory,"free_1")
    _modular_cell_dir(area) || throw(ArgumentError("missing first phase response"))
    for name in ("n","p")
        src,dest = source["fresh_"*name],files["used_"*name]
        keys(src)==Set(("shape","element","sha256")) && isequal(src["shape"],dest["shape"]) &&
            src["element"]==dest["element"] && src["sha256"] isa String &&
            occursin(r"^[0-9a-f]{64}$",src["sha256"]) ||
            throw(ArgumentError("incorrect phase source metadata"))
        if mode in ("mean","mean_"*name)
            a = _modular_group_start_diagonal(joinpath(area,"used_"*name*".bin"),dest,plan)
            for k in axes(a,3), e in 1:s:plan.ne, j in 1:s-1, i in axes(a,1)
                a[i,e,k]==a[i,e+j,k] ||
                    throw(ArgumentError("phase start is not constant inside the source cell"))
            end
        else
            iszero(changes[name]) && isequal(src,dest) ||
                throw(ArgumentError("unselected phase source changed"))
        end
    end
    return nothing
end

function _modular_phase_close(a,b,atol=1.e-9,scale=0.)
    _modular_cell_real(a) && _modular_cell_real(b) && _modular_cell_real(scale) &&
        abs(a-b)<=atol+1.e-10*max(abs(a),abs(b),abs(scale)) ||
        throw(ArgumentError("changed phase measurement"))
end

function _modular_phase_delta(d,a,b)
    for k in ("delta","coordinate","covariance_n","covariance_p","remainder")
        _modular_cell_real(d[k]) || throw(ArgumentError("nonfinite phase contrast"))
    end
    _modular_phase_close(d["delta"],a-b)
    _modular_phase_close(d["delta"],d["coordinate"]+d["covariance_n"]+d["covariance_p"]+d["remainder"])
end

function _modular_phase_power(directory,t,plan,s)
    d,m = t["phase_power"],t["metrics"]
    keys(d)==Set(("ne","shift","factor","field","left_current","channels",
        "resolved","mean","used","fresh","commute")) &&
        d["factor"]===s && d["ne"]===plan.ne && d["shift"]===t["shift"] &&
        keys(d["channels"])==keys(t["channels"]) ||
        throw(ArgumentError("invalid phase power grid or channels"))
    current = _modular_group_start_read(joinpath(directory,"current.bin"),
        t["mode_files"]["current"],Float64,(plan.nz+1,))
    _modular_phase_close(d["left_current"],first(current),1.e-6)
    _modular_phase_close(d["field"],m["field"])
    _modular_phase_close(d["field"],t["voltage"]*t["axes"]["energy_scale_eV"]*first(current))
    stats = ("collision_used","collision_fresh","used","fresh","field_plus_used","field_plus_fresh")
    for mode in ("resolved","mean")
        p = d[mode]
        keys(p)==Set(stats) && all(_modular_cell_real,values(p)) ||
            throw(ArgumentError("incomplete phase power balance"))
        if mode=="resolved"
            for k in stats
                _modular_phase_close(p[k],m[k],startswith(k,"collision") ? 1.e-6 : 1.e-9)
            end
        end
        for k in ("used","fresh")
            _modular_phase_close(p["field_plus_"*k],p[k]+d["field"])
        end
    end
    for k in ("used","fresh")
        _modular_phase_delta(d[k],d["resolved"][k],d["mean"][k])
    end
    for r in (d,values(d["channels"])...)
        _modular_phase_changes(r["commute"])
        maximum(values(r["commute"]))<=1.e-10 || throw(ArgumentError("inconsistent phase averages"))
    end
    parts = ("gain","loss","collision","power","elastic","absorption","emission",
        "absorption_power","emission_power","pair_power")
    for mode in ("resolved","mean")
        _modular_phase_close(d[mode]["fresh"],sum(a->a[mode]["power"],values(d["channels"])))
        _modular_phase_close(d[mode]["collision_fresh"],sum(a->a[mode]["collision"],values(d["channels"])),1.e-6)
    end
    # Прямая и парная формы вычитают встречные потоки. Сравнение
    # арифметики в масштабе этих потоков совпадает с проверкой Solver.
    # Порог физического баланса на свободном шаге от них не зависит.
    energy = t["axes"]["energy_scale_eV"]*(maximum(abs,t["axes"]["en"])+abs(t["voltage"])/2)
    for (name,row) in d["channels"]
        _modular_phase_delta(row,row["resolved"]["power"],row["mean"]["power"])
        for mode in ("resolved","mean")
            a = row[mode]
            keys(a)==Set(parts) && all(_modular_cell_real,values(a)) ||
                throw(ArgumentError("changed phase channel"))
            _modular_phase_close(a["pair_power"],a["absorption_power"]-a["emission_power"])
            _modular_phase_close(a["power"],a["pair_power"],1.e-9,energy*max(a["gain"],a["loss"]))
            mode=="resolved" || continue
            b = t["channels"][name]
            for k in parts
                reference = k in ("gain","loss","collision","power") ? b[k] :
                    b["pairs"][k=="pair_power" ? "power" : k]
                _modular_phase_close(a[k],reference,occursin("power",k) ? 1.e-9 : 1.e-6)
            end
        end
    end
    return nothing
end

function _modular_check_phase(directory,t,plan)
    try
        for k in ("phase_start","phase_power")
            !haskey(t["operator"],k) && !haskey(t["iteration"],k) &&
                haskey(t["request"],k)==haskey(t,k) ||
                throw(ArgumentError("unexpected persistent phase options"))
        end
        haskey(t,"phase_power")==haskey(t["plan"],"phase_power") &&
            !haskey(t["plan"],"phase_start") && (!haskey(t,"phase_start") || haskey(t,"phase_power")) ||
            throw(ArgumentError("inconsistent phase reports"))
        haskey(t,"phase_power") || return nothing
        s = _modular_phase_layout(t,plan)
        haskey(t,"phase_start") && _modular_phase_origin(directory,t,plan,s)
        _modular_phase_power(directory,t,plan,s)
    catch e
        e isa Union{KeyError,BoundsError,DimensionMismatch,InexactError,TypeError,
            MethodError,OverflowError,EOFError} || rethrow()
        throw(ArgumentError("incomplete phase checkpoint"))
    end
    return nothing
end
