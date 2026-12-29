# Номер в описи относится к свободной части. Последний шаг хранится
# в корне, как и для обычных файлов. Пути из TOML не исполняются.
function _modular_write_cell(root,folder,i,result)
    i isa Int && 1<=i<=1050 && (folder=="" || folder=="free_"*string(i)) ||
        throw(ArgumentError("invalid modular cell folder"))
    base = isempty(folder) ? root : joinpath(root,folder)
    isdir(root) && !islink(root) && isdir(base) && !islink(base) ||
        throw(ArgumentError("missing modular cell base"))
    (;direct,low,high) = result.cells
    d,x = direct.used,result.used
    all(k->isequal(d[k],x[k]),(:n,:p,:U,:mu)) && direct.fresh.mu===d.mu===result.fresh.mu ||
        throw(ArgumentError("modular centre and cell inputs differ"))
    nz,m,ne,nk = size(x.n)
    nz==m && all(a->a isa Array{ComplexF64,4} && size(a)==size(x.n) && all(isfinite,a),
        (low,high)) || throw(ArgumentError("invalid modular cell mass matrices"))
    area = mkdir(joinpath(base,"cell"))
    centres = mkdir(joinpath(area,"centres"))
    mode_files = _modular_write_arrays(centres,direct,(;nz,ne,nk))
    table = (;step=i,mode_files,direct.metrics,direct.channels,direct.window,
        low=_equilibrium_binary(area,"low",low),high=_equilibrium_binary(area,"high",high))
    if hasproperty(result.cells,:moments)
        moments = _modular_write_moments(area,result.cells.moments,nz,ne,nk)
        table = (;table...,moments)
    end
    if hasproperty(result.cells,:support)
        support = _modular_write_envelope(area,result.cells.support,nz,ne,nk)
        table = (;table...,support)
    end
    if hasproperty(result.cells,:pilot)
        pilot = _modular_write_pilot(area,result.cells.pilot,result.cells.info,nz,ne,nk)
        table = (;table...,pilot)
    end
    return _equilibrium_plain(table)
end

_modular_cell_real(v) = v isa Float64 && isfinite(v)
_modular_cell_vector(v,n) = v isa AbstractVector && length(v)==n && all(_modular_cell_real,v)
_modular_cell_dir(path) = isdir(path) && !islink(path)

# Переводим проверенные числа в формат Solver, чтобы повторно применить
# его же критерии. Восстановление не меняет ни одного допуска.
function _modular_cell_numbers(data,fields;positive=false)
    data isa AbstractDict &&
        all(k->_modular_cell_real(get(data,String(k),nothing)) &&
            (!positive || data[String(k)]>=0),fields) ||
        throw(ArgumentError("invalid modular cell measurements"))
    return NamedTuple{fields}(Tuple(data[String(k)] for k in fields))
end

function _modular_cell_axes(t)
    a,plan = t["axes"],t["plan"]
    nz,ne,nk,step = a["nz"],a["ne"],a["nk"],a["step"]
    shift,periods = t["shift"],t["operator"]["periods"]
    all(x->x isa Int,(nz,ne,nk,periods,shift)) && nz>=2 && ne>=2 && nk>=1 &&
        -ne<shift<ne && periods>=3 && isodd(periods) && _modular_cell_real(step) && step>0 &&
        all(k->a[k]===plan[k],("nz","ne","nk","step")) &&
        plan["shift"]===shift && _modular_requested_shift(t) &&
        plan["voltage"]===t["voltage"]===step*shift &&
        plan["periods"]===periods && plan["pad"]==big(periods÷2)*abs(shift) &&
        plan["matrix"]==16big(nz)^2*ne*nk && plan["matrix"]<=typemax(Int) &&
        _modular_cell_vector(a["en"],ne) && _modular_cell_vector(a["wk"],nk) &&
        all(>(0),a["wk"]) && all(>(0),diff(a["en"])) &&
        maximum(abs,diff(a["en"]).-step)<=128eps(Float64)*max(maximum(abs,a["en"]),step) ||
        throw(ArgumentError("invalid modular cell parent axes"))
    return (;nz,ne,nk,step)
end

function _modular_cell_peak(mass,axes,compact)
    fields = compact ? (:mass_error,) : (:mass_error,:green_error)
    values = _modular_cell_numbers(mass,fields;positive=true)
    peak = mass["peak"]
    peak["e"] isa Int && 1<=peak["e"]<=axes.ne &&
        peak["k"] isa Int && 1<=peak["k"]<=axes.nk &&
        _modular_cell_real(peak["value"]) && 0<=peak["value"]<=values.mass_error &&
        haskey(mass,"green_error")==!compact ||
        throw(ArgumentError("invalid modular cell peak"))
    return values
end

function _modular_cell_distance_record(record,compact)
    common = (:profile,:L,:P,:wn,:wp,:width)
    fields = compact ? common : (common...,:current,:power,:channel)
    return _modular_cell_numbers(record,fields;positive=true)
end

function _modular_cell_history(info,axes,operator,plan;free)
    level,compact = info["level"],info["compact"]
    limit = operator["cell_level"]
    history,g = info["history"],info["guard"]
    resonance = plan.rule===:resonance
    support = hasproperty(plan,:cell_support)
    refine = get(plan,:cell_support,:none)===:refine
    haskey(info,"refinement")==refine || throw(ArgumentError("missing or unexpected pilot rule"))
    haskey(info,"support")==support || throw(ArgumentError("missing or unexpected support check"))
    level isa Int && 2<=level<=limit && compact isa Bool && (!free || !compact) &&
        info["coverage_verified"]===false && history isa AbstractVector && haskey(info,"panels")==resonance &&
        (resonance ? (level==limit && length(history)==1) : length(history)==level-1) &&
        g["points"]===6operator["guard_order"] && g["weak"] isa Int &&
        0<=g["weak"]<=axes.ne*axes.nk && g["empty_rings"] isa Int &&
        0<=g["empty_rings"]<=axes.nk && _modular_cell_real(g["minimum_psd"]) ||
        throw(ArgumentError("invalid modular cell guard and history"))
    stats = _modular_cell_numbers(g,(:guard_error,:hermitian_error,:dyson,:scale);positive=true)
    stats.scale>0 || throw(ArgumentError("zero modular cell projector"))
    guard = (;stats...,minimum_psd=g["minimum_psd"],weak=g["weak"],empty_rings=g["empty_rings"])
    _modular_cell_peak(info["centre_mass"],axes,compact)
    _modular_cell_distance_record(info["direct"],compact)
    split = resonance ? _check_modular_cell_panels(info,plan,axes.ne,axes.nk,axes.nz,axes.step) : nothing
    refine && (split = _modular_pilot_history(info,axes,plan,split))
    count = 1
    for (j,h) in enumerate(history)
        n = resonance ? level : j+1
        count = resonance ? split.max_real : count+(1<<(n+1))-2
        h["level"]===n && h["count"]===count ||
            throw(ArgumentError("nonconsecutive modular cell rule"))
        mass = _modular_cell_peak(h["mass"],axes,compact)
        failed = LinkedCore._modular_cell_gates(guard,mass)
        _modular_moment_history!(failed,h,axes,operator)
        for (key,reason) in (("change",:nested),("shifted",:shifted))
            distance = _modular_cell_distance_record(h[key],compact)
            LinkedCore._modular_cell_agree(distance) || push!(failed,reason)
        end
        if resonance
            panels = info["panels"]
            if !iszero(panels["summary"]["status"]) || panels["reason"]!="planned"
                push!(failed,:panel_resolution)
            end
        end
        if support
            envelope = _modular_support_record(info["support"],axes,split)
            append!(failed,LinkedCore._modular_envelope_failures(envelope))
            if refine
                action = Symbol(info["refinement"]["decision"]["action"])
                append!(failed,LinkedCore._modular_cell_refine_failures(action))
            end
        end
        h["failures"]==String.(failed) && (n==level || !isempty(failed)) ||
            throw(ArgumentError("inconsistent modular cell history"))
    end
    ok = isempty(last(history)["failures"])
    info["count"]===count && (ok || level==limit) &&
        info["reason"]==(ok ? "consistent" : "level_limit") ||
        throw(ArgumentError("invalid modular cell stopping reason"))
    return ok,split
end

const _MODULAR_CELL_BALANCE = (:spread,:seam_L1,:continuity_L1,:collision_used,:collision_fresh,
    :energy_continuity,:seam_power,:field,:used,:fresh,:field_plus_used,:field_plus_fresh)

function _modular_cell_energy_record(info,axes,channels,consistent,operator,split)
    # Узлы и веса заданы уровнем и заменой переменной. Сверяем каждую
    # запись, чтобы перестановка фаз с прежней суммой не прошла проверку.
    rule = isnothing(split) ?
        LinkedCore._modular_cell_fejer(info["level"],Symbol(get(operator,"cell_rule","fejer2"))) : split.high
    rows = info["rows"]
    n = length(rule.nodes)
    _modular_cell_vector(info["nodes"],n) && isequal(info["nodes"],rule.nodes) &&
        _modular_cell_vector(info["weights"],n) && isequal(info["weights"],rule.weights) &&
        rows isa AbstractVector && length(rows)==n &&
        _modular_cell_real(info["roundoff"]) && info["roundoff"]>=0 ||
        throw(ArgumentError("invalid modular cell rule or phase count"))
    for (j,r) in enumerate(rows)
        r["phase"]===rule.nodes[j] && r["weight"]===rule.weights[j] &&
            _modular_cell_vector(r["profile"],axes.nz) &&
            _modular_cell_vector(r["current"],axes.nz+1) &&
            _modular_cell_real(r["dyson"]) && r["dyson"]>=0 &&
            _modular_cell_real(r["pair_error"]) && r["pair_error"]>=0 &&
            keys(r["powers"])==keys(channels) && all(_modular_cell_real,values(r["powers"])) ||
            throw(ArgumentError("invalid modular cell phase $j"))
        _modular_cell_numbers(r["balance"],_MODULAR_CELL_BALANCE)
    end
    energy = info["energy"]
    balance = _modular_cell_numbers(energy["balance"],_MODULAR_CELL_BALANCE)
    errors = _modular_cell_numbers(energy,(:channel_gap,:pair_error);positive=true)
    powers = energy["powers"]
    keys(powers)==keys(channels) && all(_modular_cell_real,values(powers)) &&
        errors.pair_error===maximum(r["pair_error"] for r in rows) ||
        throw(ArgumentError("invalid modular cell channel list or pair error"))
    for field in ("powers","balance"), key in keys(energy[field])
        vals = [r["weight"]*r[field][key] for r in rows]
        abs(energy[field][key]-sum(vals))<=8n*eps(Float64)*sum(abs,vals) ||
            throw(ArgumentError("inconsistent modular cell phase average $key"))
    end
    abs(errors.channel_gap-abs(sum(values(powers))-balance.fresh))<=
        64eps(Float64)*(sum(abs,values(powers))+abs(balance.fresh)) ||
        throw(ArgumentError("inconsistent modular cell channel gap"))
    gates = LinkedCore._modular_cell_balance_failures((;balance,powers=values(powers),errors...))
    consistent || pushfirst!(gates,:quadrature)
    info["gates"]==String.(gates) || throw(ArgumentError("invalid modular cell balance gates"))
    return gates
end

function _modular_cell_log(t,axes,operator,plan)
    it,req,prep,checks = t["iteration"],t["request"],t["preparation"],t["checks"]
    free,steps,mode = it["free"],it["steps"],it["prepare"]
    accel = get(it,"accelerator","none")
    steps isa Int && 0<=steps<=1049 && free isa Int && 1<=free<=1050-steps &&
        mode in ("none","damped","thermal","charge","transfer") &&
        accel in ("none","diagonal") && accel==get(req,"accelerator","none") &&
        mode==get(req,"prepare","none") && free===get(req,"free",1) && steps===get(req,"steps",0) &&
        prep isa AbstractVector && length(prep)<=steps &&
        (mode=="none")==iszero(steps)==isempty(prep) && checks isa AbstractVector &&
        length(checks)==free && t["steps"]===length(prep)+free && _modular_cell_real(t["mu"]) ||
        throw(ArgumentError("invalid modular cell iteration schedule"))
    for (i,r) in enumerate(prep)
        cell = r["cell"]
        r["step"]===i && r["mode"]==mode && cell["compact"]===(accel=="diagonal") &&
            _modular_cell_real(r["mu"]) && (mode=="thermal" && i<length(prep) || r["mu"]===t["mu"]) ||
            throw(ArgumentError("invalid modular cell preparation index or source"))
        consistent,_ = _modular_cell_history(cell,axes,operator,plan;free=false)
        m = r["metrics"]
        fields = (:wn,:wp,:width,:dU,:rP,:I)
        metrics = _modular_cell_numbers(m,haskey(m,"dmu") ? (fields...,:dmu) : fields)
        (i==length(prep))==(i==steps || consistent && LinkedCore._modular_preready(metrics)) ||
            throw(ArgumentError("inconsistent modular cell preparation stop"))
    end
    tail = 0
    fields = (:I,:rP,:mean,:dU,:wn,:wp,:width,:dyson,:psd_relative,:jump,:spread,:seam_L1,
        :continuity_L1,:collision_used,:collision_fresh,:continuity_max,:field_plus_used,
        :field_plus_fresh,:energy_continuity,:seam_power,:window)
    for (i,r) in enumerate(checks)
        r["step"]===length(prep)+i && r["mode"]=="free" && r["mu"]===t["mu"] &&
            _modular_cell_vector(r["current"],axes.nz+1) && _modular_cell_vector(r["profile"],axes.nz) &&
            haskey(r["metrics"],"kms")==iszero(t["shift"]) ||
            throw(ArgumentError("invalid modular cell free step"))
        consistent,split = _modular_cell_history(r["cell"],axes,operator,plan;free=true)
        gates = _modular_cell_energy_record(r["cell"],axes,t["channels"],consistent,operator,split)
        m = _modular_cell_numbers(r["metrics"],iszero(t["shift"]) ? (fields...,:kms,:maximum_current) : fields)
        if iszero(t["shift"])
            m.maximum_current==maximum(abs,r["current"]) ||
                throw(ArgumentError("inconsistent modular cell maximum current"))
        end
        failed = append!(LinkedCore.linked_modular_failures(m,t["shift"]),gates)
        tail = isempty(failed) ? tail+1 : 0
        r["tail"]===tail && r["failures"]==String.(failed) ||
            throw(ArgumentError("inconsistent modular cell failures or tail"))
    end
    t["tail"]===tail && isequal(last(checks)["metrics"],t["metrics"]) ||
        throw(ArgumentError("inconsistent modular cell final step"))
    return free
end

function _modular_cell_files(base,record,axes,main,check,t,i)
    (;nz,ne,nk) = axes
    area = joinpath(base,"cell")
    centre = joinpath(area,"centres")
    enabled = get(t["operator"],"cell_moments",false)
    fields = Set(("step","mode_files","metrics","channels","window","low","high"))
    enabled && push!(fields,"moments")
    support = haskey(t["operator"],"cell_support")
    support && push!(fields,"support")
    refine = get(t["operator"],"cell_support","")=="refine"
    refine && push!(fields,"pilot")
    record isa AbstractDict && keys(record)==fields &&
        record["step"]===i && _modular_cell_dir(base) && _modular_cell_dir(area) &&
        _modular_cell_dir(centre) ||
        throw(ArgumentError("missing modular cell directories or metadata at step $i"))
    names = _modular_check_moment_files(area,record,axes,enabled)
    support && union!(names,_MODULAR_ENVELOPE_FILES)
    refine && union!(names,_MODULAR_PILOT_FILES)
    Set(readdir(area))==names ||
        throw(ArgumentError("missing or misplaced modular cell files at step $i"))
    files = record["mode_files"]
    shapes = _modular_check_arrays(centre,files,axes)
    Set(readdir(centre))==Set(k*".bin" for k in keys(shapes)) &&
        all(k->isequal(files[k],main[k]),("used_n","used_p","used_U")) ||
        throw(ArgumentError("different modular cell and centre inputs at step $i"))
    for k in ("current","profile")
        values = Float64.(check[k])
        main[k]["sha256"]==bytes2hex(sha256(reinterpret(UInt8,values))) ||
            throw(ArgumentError("modular cell $k differs from step $i"))
    end
    for name in ("low","high")
        meta = record[name]
        file = joinpath(area,name*".bin")
        meta isa AbstractDict && keys(meta)==Set(("shape","element","sha256")) &&
            meta["shape"] isa AbstractVector && all(x->x isa Int,meta["shape"]) &&
            meta["shape"]==[nz,nz,ne,nk] && meta["element"]=="ComplexF64" &&
            isfile(file) && !islink(file) && filesize(file)==16big(nz)^2*ne*nk &&
            _linked_file_digest(file)==meta["sha256"] ||
            throw(ArgumentError("corrupt modular cell mass $name at step $i"))
    end
    support && _modular_check_envelope(area,record,axes,check["cell"],t["plan"]["cell"])
    m,window,channels = record["metrics"],record["window"],record["channels"]
    keys(m)==keys(t["metrics"]) && all(_modular_cell_real,Base.values(m)) &&
        keys(window)==keys(t["window"]) && _modular_cell_vector(window["by_ring"],nk) &&
        maximum(window["by_ring"])===m["window"] && _modular_cell_real(window["trace"]) &&
        _modular_cell_real(window["variation"]) && keys(channels)==keys(t["channels"]) ||
        throw(ArgumentError("invalid modular centre summary"))
    for (name,data) in channels
        expected = t["channels"][name]
        keys(data)==keys(expected) && all(k->k=="pairs" ?
            (keys(data[k])==keys(expected[k]) && all(_modular_cell_real,Base.values(data[k]))) :
            _modular_cell_real(data[k]),keys(expected)) ||
            throw(ArgumentError("invalid modular centre channel $name"))
    end
    return nothing
end

# Проверки обычных массивов и переходов fresh → used выполняются в
# _modular_parent до этого вызова. Здесь дополнительно привязываем
# к каждому из них центр, два контура и историю выбора общей меры.
function _modular_check_cells(directory,t)
    try
        return _modular_check_cell_records(directory,t)
    catch e
        e isa Union{KeyError,BoundsError,TypeError,MethodError,DimensionMismatch} || rethrow()
        throw(ArgumentError("incomplete or malformed modular cell checkpoint"))
    end
end

function _modular_check_cell_records(directory,t)
    req,op,it = t["request"],t["operator"],t["iteration"]
    mode = get(op,"quadrature","centres")
    _modular_cell_dir(directory) || throw(ArgumentError("missing modular cell checkpoint"))
    area = joinpath(directory,"cell")
    if mode=="centres"
        !haskey(t,"cell_files") && !ispath(area) && !islink(area) &&
            all(r->!haskey(r,"cell"),t["preparation"]) && all(r->!haskey(r,"cell"),t["checks"]) &&
            all(r->get(r,"quadrature","centres")=="centres" &&
                !haskey(r,"cell_level") && !haskey(r,"guard_order") && !haskey(r,"cell_rule") &&
                !haskey(r,"cell_moments") && !haskey(r,"cell_support") &&
                !haskey(r,"cell_candidate_limit"),(op,it,req)) ||
            throw(ArgumentError("unexpected modular cell records"))
        return nothing
    end
    level,order,save = op["cell_level"],op["guard_order"],get(req,"save_free",false)
    rule = get(op,"cell_rule","fejer2")
    cell_moments = haskey(op,"cell_moments")
    support = haskey(op,"cell_support")
    policy = get(op,"cell_support","none")
    specified = haskey(op,"cell_candidate_limit")
    limit = _modular_candidate_limit(get(op,"cell_candidate_limit",4096))
    (!specified || rule=="resonance" && cell_moments) &&
        all(r->haskey(r,"cell_candidate_limit")==specified &&
            _modular_candidate_limit(get(r,"cell_candidate_limit",4096))===limit,(it,req)) ||
        throw(ArgumentError("inconsistent modular cell candidate limit"))
    all(r->haskey(r,"cell_support")==support &&
        (!support || r["cell_support"]==policy && policy in ("audit","refine")),(op,it,req)) &&
        (!support || cell_moments && rule=="resonance") ||
        throw(ArgumentError("inconsistent modular cell support option"))
    all(r->haskey(r,"cell_moments")==cell_moments && get(r,"cell_moments",false)===cell_moments,
        (op,it,req)) || throw(ArgumentError("inconsistent modular cell moments"))
    mode=="adaptive" && op["dispersion"]==get(req,"dispersion","causal")=="causal" &&
        level isa Int && 2<=level<=8 && order isa Int && 2<=order<=64 && save isa Bool &&
        all(r->get(r,"quadrature","centres")==mode && get(r,"cell_level",4)===level &&
            get(r,"guard_order",8)===order && get(r,"cell_rule","fejer2")==rule &&
            haskey(r,"cell_rule")==haskey(op,"cell_rule"),(it,req)) &&
        rule in ("fejer2","edge_cubic","resonance") ||
        throw(ArgumentError("inconsistent modular cell options"))
    get(req,"offset",false)===false && get(req,"mass_order",0)===0 &&
        !haskey(t,"offset") && !haskey(t,"mass") ||
        throw(ArgumentError("incompatible adaptive checkpoint diagnostics"))
    axes = _modular_cell_axes(t)
    workers,plan = t["environment"]["julia_threads"],t["plan"]
    actual = LinkedCore.linked_modular_cell_plan(axes.nz,axes.ne,axes.nk,plan["pad"],workers;
        level,guard_order=order,cell_rule=Symbol(rule),cell_moments,cell_support=Symbol(policy),
        cell_candidate_limit=limit)
    isequal(plan["cell"],_equilibrium_plain(actual)) &&
        plan["required_bytes"]>=big(t["storage"]["required_bytes"])+actual.extra_bytes ||
        throw(ArgumentError("invalid modular cell resource plan"))
    free = _modular_cell_log(t,axes,op,actual)
    (support || haskey(plan,"offgrid")) && _modular_envelope_cost(t,actual,free,save)
    records = t["cell_files"]
    expected = save ? (1:free) : (free:free)
    records isa AbstractVector && length(records)==length(expected) &&
        haskey(t,"free_files")==save && (!save || length(t["free_files"])==free-1) &&
        Set(filter(s->startswith(s,"free_"),readdir(directory)))==
            Set("free_"*string(i) for i in expected if i<free) ||
        throw(ArgumentError("incomplete modular cell file list"))
    for (i,record) in zip(expected,records)
        base = i==free ? directory : joinpath(directory,"free_"*string(i))
        main = i==free ? t["mode_files"] : t["free_files"][i]
        _modular_cell_files(base,record,axes,main,t["checks"][i],t,i)
    end
    return nothing
end
