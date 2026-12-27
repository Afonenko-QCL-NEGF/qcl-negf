# Проверяем всю опору только у сохранённых шагов. В кратких записях
# нет матриц, но известны границы, индексы и счётчики отказов.
const _MODULAR_ENVELOPE_FIELDS = (:high_min,:high_max,:union_min,:union_max)
const _MODULAR_ENVELOPE_FILES = Set(String(k)*".bin" for k in _MODULAR_ENVELOPE_FIELDS)

function _modular_write_envelope(area,arrays,nz,ne,nk)
    Set(keys(arrays))==Set(_MODULAR_ENVELOPE_FIELDS) &&
        all(a->a isa Array{Float64,3} && size(a)==(nz+1,ne,nk),arrays) ||
        throw(ArgumentError("invalid spectral envelope shape"))
    (;high_min,high_max,union_min,union_max) = arrays
    all(i->-Inf<union_min[i]<=high_min[i]<=high_max[i]<=union_max[i]<Inf,eachindex(high_min)) ||
        throw(ArgumentError("invalid spectral envelope nesting"))
    return Dict(String(k)=>_equilibrium_binary(area,String(k),arrays[k]) for k in _MODULAR_ENVELOPE_FIELDS)
end

function _modular_support_peak(peak,axes,bounds,gap,flag,invalid)
    common = ("e","k","component","flag","value","uncertainty","lower")
    more = gap ? ("left","right") : ("minimum","maximum","side")
    peak isa AbstractDict && keys(peak)==Set((common...,more...)) &&
        all(k->_modular_cell_real(peak[k]),("value","uncertainty","lower",more[1],more[2])) &&
        all(k->peak[k] isa Int,("e","k","component")) ||
        throw(ArgumentError("incomplete spectral support peak"))
    loc = (peak["e"],peak["k"],peak["component"])
    x,d,y = peak["value"],peak["uncertainty"],peak["lower"]
    1<=loc[1]<=axes.ne && 1<=loc[2]<=axes.nk && 0<=loc[3]<=axes.nz &&
        peak["flag"]===flag && d>=0 && y>=0 &&
        (flag ? x>d : loc==(1,1,1) && iszero(y) && (invalid || x<=d)) ||
        throw(ArgumentError("invalid spectral support signal"))
    if gap
        a,b = peak["left"],peak["right"]
        j = searchsortedfirst(bounds,b)
        2<=j<=length(bounds) && bounds[j-1]===a && bounds[j]===b ||
            throw(ArgumentError("spectral support gap is not between adjacent nodes"))
    else
        peak["minimum"]<=peak["maximum"] &&
            peak["side"] in (flag ? ("below","above") : ("none",)) ||
            throw(ArgumentError("invalid spectral mass interval"))
    end
    return loc
end

function _modular_support_summary(row,axes,bounds)
    counts = (:invalid_low,:invalid_high,:invalid_values,:gaps,:unreachable)
    fields = Set(String.((counts...,:components,:nodes,:gap,:mass,:coverage_verified)))
    n = (axes.nz+1)*axes.ne*axes.nk
    row isa AbstractDict && keys(row)==fields && row["components"]===n &&
        row["nodes"]===length(bounds)-2 && row["coverage_verified"]===false &&
        all(k->row[String(k)] isa Int && 0<=row[String(k)]<=n,counts) ||
        throw(ArgumentError("invalid spectral support counts"))
    record = NamedTuple{counts}(Tuple(row[String(k)] for k in counts))
    invalid = max(record.invalid_low,record.invalid_high,record.invalid_values)
    max(record.gaps,record.unreachable)<=n-invalid ||
        throw(ArgumentError("incompatible spectral support counts"))
    g = _modular_support_peak(row["gap"],axes,bounds,true,record.gaps>0,invalid>0)
    m = _modular_support_peak(row["mass"],axes,bounds,false,record.unreachable>0,invalid>0)
    return (;record...,g,m)
end

function _modular_support_record(data,axes,split)
    data isa AbstractDict && keys(data)==Set(("high","combined")) ||
        throw(ArgumentError("missing spectral support summaries"))
    a,b = data["high"],data["combined"]
    main = LinkedCore.linked_modular_cell_support_plan(split.high).bounds
    other = LinkedCore.linked_modular_cell_support_plan(split.shifted).bounds
    high = _modular_support_summary(a,axes,main)
    combined = _modular_support_summary(b,axes,unique!(sort!([main;other;0.])))
    high.invalid_low==combined.invalid_low && high.invalid_high==combined.invalid_high &&
        high.invalid_values<=combined.invalid_values &&
        (high.g!=combined.g || b["gap"]["left"]>=a["gap"]["left"] &&
            b["gap"]["right"]<=a["gap"]["right"]) &&
        (high.m!=combined.m || b["mass"]["minimum"]<=a["mass"]["minimum"] &&
            b["mass"]["maximum"]>=a["mass"]["maximum"]) ||
        throw(ArgumentError("inconsistent main and combined spectral support"))
    return (;high,combined)
end

function _modular_check_envelope(area,record,axes,info,plan)
    (;nz,ne,nk) = axes
    group = record["support"]
    group isa AbstractDict && keys(group)==Set(String.(_MODULAR_ENVELOPE_FIELDS)) ||
        throw(ArgumentError("incomplete spectral envelope files"))
    dims = (nz+1,ne,nk)
    function extrema_file(k)
        meta = group[String(k)]
        file = joinpath(area,String(k)*".bin")
        meta isa AbstractDict && keys(meta)==Set(("shape","element","sha256")) &&
            _modular_pair_identical(meta["shape"],collect(dims)) && meta["element"]=="Float64" &&
            isfile(file) && !islink(file) && filesize(file)==8prod(big,dims) ||
            throw(ArgumentError("invalid spectral envelope file $k"))
        a = read!(file,Array{Float64}(undef,dims))
        bytes2hex(sha256(reinterpret(UInt8,vec(a))))==meta["sha256"] ||
            throw(ArgumentError("corrupt spectral envelope $k"))
        return a
    end
    arrays = NamedTuple{_MODULAR_ENVELOPE_FIELDS}(map(extrema_file,_MODULAR_ENVELOPE_FIELDS))
    # Форма, тип, путь и подписи дуг проверены до чтения.
    matrix(k) = read!(joinpath(area,k*".bin"),Array{ComplexF64}(undef,nz,nz,ne,nk))
    arc(k) = (;mass=matrix(k),m1=matrix(k*"_m1"),m2=matrix(k*"_m2"))
    low,high = arc("low"),arc("high")
    r = info["panels"]
    if haskey(info,"refinement")
        _modular_check_pilot(area,record["pilot"],axes,plan,info,low,high)
        r = info["refinement"]["decision"]
    end
    split = LinkedCore._modular_cell_panels(r["bounds"],r["orders"];max_nodes=plan["max_nodes"])
    replay = LinkedCore.linked_modular_cell_envelope(low,high,info["guard"]["scale"],
        split.high,split.shifted,arrays)
    _modular_pair_identical(info["support"],_equilibrium_plain(replay)) ||
        throw(ArgumentError("spectral support differs from saved contours and extrema"))
    return nothing
end

function _modular_envelope_cost(t,actual,free,save)
    p,s,env = t["plan"],t["storage"],t["environment"]
    cfg,req,it = t["configuration"],t["request"],t["iteration"]
    nz,ne,nk,steps = p["nz"],p["ne"],p["nk"],it["steps"]
    all(x->x isa Int && x>0,(p["chain_bytes"],p["kernel_bytes"],s["kernel_bytes"],cfg["periods"],
        cfg["qz_nodes"],s["required_bytes"],p["required_bytes"],env["required_memory_bytes"],
        env["required_disk_bytes"],env["available_disk_bytes"],env["additional_safe_bytes"])) &&
        p["history"] isa Int && 0<=p["history"]<=24 && s["history"]===p["history"] &&
        p["matrix"]===s["matrix"] && steps===get(req,"steps",0) && free===get(req,"free",1) ||
        throw(ArgumentError("invalid spectral support resource record"))
    base = LinkedCore._modular_storage(nz,ne,nk,p["pad"],length(t["kernel_witness"]),p["history"])
    # К памяти новой оси добавляются исходная сетка и оба прямых контроля.
    extra = haskey(p,"offgrid") ? p["offgrid"]["extra_bytes"] : 0
    extra isa Int && extra>=0 || throw(ArgumentError("invalid subcell storage cost"))
    arrays = base.bytes+p["chain_bytes"]+big(extra)
    memory = arrays+p["kernel_bytes"]+LinkedCore._modular_plan_overhead(nz,cfg["periods"]÷2,cfg["qz_nodes"])
    s["required_bytes"]==arrays+s["kernel_bytes"]<=memory ||
        throw(ArgumentError("changed modular storage cost"))
    cost = _modular_cell_cost(p,actual,steps,free,save)
    memory += cost.memory
    disk = _modular_base_disk(p,steps,free,save)+cost.disk
    if haskey(p,"anderson")
        memory += p["anderson"]["extra_bytes"]
        disk += 2big(p["anderson"]["log_bytes"])
    end
    if haskey(p,"history_window")
        memory += p["history_window"]["extra_bytes"]
        disk += p["history_window"]["disk_bytes"]
    end
    memory==p["required_bytes"] || throw(ArgumentError("changed spectral support memory plan"))
    if haskey(req,"start_fraction")
        extra = LinkedCore._modular_fill_start_bytes(nz,ne,nk)
        memory += extra
        disk += extra+2^16
    end
    exchange = _modular_exchange_cost(t)
    memory += exchange.extra_bytes
    disk += exchange.disk_bytes
    if haskey(p,"joint_la")
        memory += p["la_sampling"]["extra_bytes"]+big(p["joint_la"]["extra_bytes"])
        disk += 3*_modular_record_bytes(p)+p["la_sampling"]["disk_bytes"]+2^20
    end
    memory==env["required_memory_bytes"]<=env["additional_safe_bytes"] &&
        disk==env["required_disk_bytes"]<=env["available_disk_bytes"] ||
        throw(ArgumentError("incorrect spectral support memory or disk budget"))
    return nothing
end
