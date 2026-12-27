function _modular_radial_options(r)
    if !haskey(r,"radial_rule")
        any(k->haskey(r,k),("radial_order","radial_nodes","radial_rank","radial_inertia")) &&
            throw(ArgumentError("radial parameters require radial_rule"))
        return nothing
    end
    rule = r["radial_rule"]
    order,nodes,rank = get(r,"radial_order",8),get(r,"radial_nodes",256),get(r,"radial_rank",256)
    rule in ("gauss","rational") && all(v->v isa Int,(order,nodes,rank)) &&
        2<=order<=32 && order<=nodes<=1024 && 1<=rank<=4096 ||
        throw(ArgumentError("invalid radial_rule, radial_order, radial_nodes or radial_rank"))
    options = (;radial_rule=Symbol(rule),radial_order=order,radial_nodes=nodes,radial_rank=rank)
    haskey(r,"radial_inertia") || return options
    r["radial_inertia"]===true || throw(ArgumentError("expected radial_inertia = true or omission"))
    return (;options...,radial_inertia=true)
end

# TOML не содержит комплексных чисел. Записываем пары в единицах t=(k∥ L₀)².
_modular_pole_list(poles) = [[real(z),imag(z)] for z in poles]

function _modular_radial_table(r)
    panels = [(;p...,poles=_modular_pole_list(p.poles)) for p in r.panels]
    return (;r...,poles=_modular_pole_list(r.poles),panels)
end

function _modular_write_radial(base,i,result,plan)
    area = mkdir(joinpath(base,"radial"))
    (;original,control,rings) = result.radial
    function direct(name,r)
        r.used===result.used && r.fresh.mu===r.used.mu ||
            throw(ArgumentError("radial comparison changed its sources"))
        mode_files = _modular_write_arrays(mkdir(joinpath(area,name)),r,plan)
        return (;mode_files,r.metrics,r.channels,r.window)
    end
    enabled = get(plan.radial,:radial_inertia,false)
    tables = map(rings) do r
        row = (;r.search,rule=_modular_radial_table(r.rule),control=_modular_radial_table(r.control))
        enabled ? (;row...,r.inertia,r.subdivided) : row
    end
    record = (;step=i,rings=tables,original=direct("original",original),control=direct("control",control))
    if enabled
        record = (;record...,subdivided=direct("subdivided",result.radial.subdivided))
    end
    return _equilibrium_plain(record)
end

function _modular_read_poles(list,limit)
    list isa AbstractVector && length(list)<=limit &&
        all(z->_modular_cell_vector(z,2) && last(z)>0,list) ||
        throw(ArgumentError("invalid radial poles"))
    return ComplexF64[complex(first(z),last(z)) for z in list]
end

# Проверяем воспроизводимость заявленного правила на каждой панели.
# Учет возможных пропусков относится к новому поиску в каждом шаге.
function _modular_check_radial_rule(r,l,h,order,cap,method,complete)
    panels = r["panels"]
    panels isa AbstractVector && 1<=length(panels)<=cap÷order ||
        throw(ArgumentError("invalid radial panels"))
    n = order*length(panels)
    nodes,weights = r["nodes"],r["weights"]
    _modular_cell_vector(nodes,n) && _modular_cell_vector(weights,n) &&
        all(>(0),weights) && abs(sum(weights)-1.)<=2.e-13 && all(>(0),diff(nodes)) ||
        throw(ArgumentError("invalid radial nodes or weights"))
    poles = _modular_read_poles(r["poles"],n)
    mode,reason = r["mode"],r["reason"]
    plain = mode=="direct" || method===:gauss
    ok = method===:gauss ? (mode=="gauss" && reason=="requested") :
        !complete ? (mode=="direct" && reason=="incomplete_poles") :
        mode=="direct" ? reason in ("budget","moments","invalid_poles","resolution") :
        isempty(poles) ? (mode=="gauss" && reason=="no_poles") : (mode=="rational" && reason=="ok")
    ok && (!plain || (length(panels)==1 && isempty(poles))) ||
        throw(ArgumentError("invalid radial fallback"))
    a = l
    start = 1
    err = 0.
    for (j,p) in enumerate(panels)
        b = p["hi"]
        local_poles = _modular_read_poles(p["poles"],order-1)
        cuts = start:start+length(local_poles)-1
        idx = (j-1)*order+1:j*order
        p["lo"]===a && _modular_cell_real(b) && a<b<=h &&
            p["first"]===first(idx) && p["last"]===last(idx) &&
            p["degree"]===2(order-length(local_poles))-1 && last(cuts)<=length(poles) &&
            local_poles==poles[cuts] || throw(ArgumentError("invalid radial panel"))
        calc = LinkedCore._modular_radial_panel(a,b,h-l,local_poles,order,(j-1)*order)
        _modular_cell_real(p["check"]) && 0<=p["check"]<=1.e-9 &&
            all(isapprox.(nodes[idx],calc.nodes;rtol=1.e-12,atol=0.)) &&
            all(isapprox.(weights[idx],calc.weights;rtol=1.e-10,atol=0.)) &&
            isapprox(p["check"],calc.panel.check;rtol=1.e-6,atol=1.e-12) ||
            throw(ArgumentError("inconsistent radial panel measure"))
        err = max(err,p["check"])
        start += length(local_poles)
        a = b
    end
    a===h && start==length(poles)+1 && r["check"]===err ||
        throw(ArgumentError("incomplete radial measure"))
    return n
end

function _modular_radial_ring(ring,l,h,plan)
    s = ring["search"]
    method = plan.radial_rule
    s["measured"] isa Bool && s["complete"] isa Bool && s["count"] isa Int &&
        s["maximum_rank"]===plan.rank && _modular_cell_real(s["residual"]) &&
        s["residual"]>=0 && (s["measured"] || s["residual"]==0.) ||
        throw(ArgumentError("invalid radial search record"))
    if s["complete"]
        plan.use_poles && s["reason"]=="ok" && s["count"]==plan.candidates &&
            s["measured"] && s["residual"]<=1.e-11 ||
            throw(ArgumentError("unsupported radial completeness claim"))
    else
        allowed = method===:gauss ? ("disabled",) : !plan.use_poles ? ("rank",) :
            ("memory","sources","coverage","slope","nonfinite","spectrum","residual",
             "defective","noncausal","unresolved")
        s["count"]==0 && s["reason"] in allowed || throw(ArgumentError("invalid radial rejection"))
    end
    _modular_check_radial_rule(ring["control"],l,h,plan.control_order,plan.control_order,:gauss,false)
    return _modular_check_radial_rule(ring["rule"],l,h,plan.radial_order,plan.radial_nodes,
        method,s["complete"])
end

function _modular_radial_record(base,record,axes,main,row,plan,i)
    area = joinpath(base,"radial")
    enabled = get(plan,:radial_inertia,false)
    names = enabled ? ("original","control","subdivided") : ("original","control")
    _modular_cell_dir(area) && record["step"]===i && Set(readdir(area))==Set(names) &&
        haskey(record,"subdivided")==enabled ||
        throw(ArgumentError("missing radial support"))
    for name in names
        dir = joinpath(area,name)
        files = record[name]["mode_files"]
        _modular_cell_dir(dir) && all(k->files[k]==main[k],("used_n","used_p","used_U")) ||
            throw(ArgumentError("radial comparison sources differ"))
        _modular_check_arrays(dir,files,axes)
    end
    rings = record["rings"]
    rings isa AbstractVector && length(rings)==axes.nk || throw(ArgumentError("missing radial rings"))
    points = 0
    rows = NamedTuple[]
    for (k,r) in enumerate(rings)
        a,b = axes.faces[k],axes.faces[k+1]
        points = max(points,_modular_radial_ring(r,a,b,plan))
        classes = _modular_inertia_ring(r,a,b,axes,plan)
        enabled && push!(rows,classes)
    end
    info = row["radial"]
    enabled && _modular_inertia_summary(rows,info)
    count(r->r["rule"]["mode"]=="direct",rings)==info["fallback"] &&
        1+points+plan.control_order+get(plan,:subdivided_order,0)==info["evaluations"] ||
        throw(ArgumentError("inconsistent radial effort"))
    return nothing
end

function _modular_radial_info(row,plan,nk,free)
    info = row["radial"]
    fallback = info["fallback"]
    effort = 3plan.radial_order+free+get(plan,:subdivided_order,0)
    info["coverage_verified"]===false && fallback isa Int && 0<=fallback<=nk &&
        (plan.radial_rule===:rational || iszero(fallback)) &&
        (plan.radial_rule===:gauss || plan.use_poles || fallback==nk) &&
        info["evaluations"] isa Int &&
        effort<=info["evaluations"]<=plan.max_real-1+free &&
        iszero(mod(info["evaluations"]-free,plan.radial_order)) &&
        (fallback!=nk || info["evaluations"]==effort) ||
        throw(ArgumentError("invalid radial history"))
    change = _modular_cell_distance_record(info["change"],!free)
    inertia = _modular_inertia_info(info,plan,nk,free)
    gates = LinkedCore._modular_radial_gates(plan.radial_rule,fallback,change,inertia)
    info["gates"]==String.(gates) || throw(ArgumentError("inconsistent radial criteria"))
    if free
        _modular_cell_distance_record(info["direct"],false)
        all(k->(String(k) in row["failures"])==(k in gates),
            (:radial_fallback,:radial_order,:radial_inertia,:radial_subdivided)) ||
            throw(ArgumentError("radial failure ignored"))
    end
    return nothing
end

function _modular_check_radial(directory,t)
    try
        _modular_check_radial_records(directory,t)
    catch e
        e isa Union{KeyError,BoundsError,TypeError,MethodError,DimensionMismatch} || rethrow()
        throw(ArgumentError("incomplete or malformed radial checkpoint"))
    end
end

function _modular_check_radial_records(directory,t)
    req,op,it = t["request"],t["operator"],t["iteration"]
    opts = _modular_radial_options(req)
    all(r->_modular_radial_options(r)===opts,(op,it)) ||
        throw(ArgumentError("inconsistent radial options"))
    if isnothing(opts)
        !haskey(t,"radial_files") && !haskey(t,"radial_faces") && !haskey(t["plan"],"radial") &&
            all(r->!haskey(r,"radial"),t["preparation"]) && all(r->!haskey(r,"radial"),t["checks"]) &&
            !ispath(joinpath(directory,"radial")) && !islink(joinpath(directory,"radial")) ||
            throw(ArgumentError("unexpected radial witness"))
        return nothing
    end
    op["quadrature"]=="centres" && get(it,"accelerator","none")=="none" &&
        it["prepare"]!="transfer_newton" && !haskey(t,"mass") && !haskey(t,"offset") &&
        all(k->haskey(op,String(k)) && haskey(it,String(k)),keys(opts)) ||
        throw(ArgumentError("incompatible radial checkpoint"))
    p,a = t["plan"],t["axes"]
    nz,ne,nk = a["nz"],a["ne"],a["nk"]
    p["periods"]===op["periods"] && p["shift"]===t["shift"] &&
        nz===p["nz"] && ne===p["ne"] && nk===p["nk"] &&
        _modular_cell_vector(a["wk"],nk) && all(>(0),a["wk"]) ||
        throw(ArgumentError("invalid radial parent axes"))
    plan = LinkedCore.linked_modular_radial_plan(nz,ne,nk,p["modes"],p["periods"],t["shift"];opts...)
    isequal(p["radial"],_equilibrium_plain(plan)) &&
        p["required_bytes"]>=big(t["storage"]["required_bytes"])+plan.extra_bytes ||
        throw(ArgumentError("invalid radial resource plan"))
    faces = t["radial_faces"]
    _modular_cell_vector(faces,nk+1) && iszero(first(faces)) &&
        all(>(0),diff(faces)) && all(isapprox.(diff(faces),4π.*a["wk"];rtol=1.e-11,atol=0.)) ||
        throw(ArgumentError("invalid radial faces"))
    axes = (;nz,ne,nk,faces,modes=p["modes"],periods=p["periods"])
    for row in t["preparation"]
        _modular_radial_info(row,plan,nk,false)
    end
    for row in t["checks"]
        _modular_radial_info(row,plan,nk,true)
    end
    free = it["free"]
    expected = get(req,"save_free",false) ? (1:free) : (free:free)
    records = t["radial_files"]
    length(t["checks"])==free && records isa AbstractVector && length(records)==length(expected) ||
        throw(ArgumentError("incomplete radial record list"))
    for (i,rec) in zip(expected,records)
        base = i==free ? directory : joinpath(directory,"free_"*string(i))
        main = i==free ? t["mode_files"] : t["free_files"][i]
        _modular_radial_record(base,rec,axes,main,t["checks"][i],plan,i)
    end
    return nothing
end
