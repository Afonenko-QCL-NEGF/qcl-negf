# Исходная геометрия хранится в panels, окончательная в decision.
# Вспомогательные файлы принадлежат только записанным свободным шагам.
const _MODULAR_PILOT_FILES = Set(("pilot_values.bin","pilot_candidates.bin"))
const _MODULAR_PILOT_KINDS = (:line,:split,:edge)

function _modular_pilot_matrix(candidates)
    out = Matrix{Float64}(undef,6,length(candidates))
    for (i,c) in enumerate(candidates)
        kind = findfirst(==(c.kind),_MODULAR_PILOT_KINDS)
        isnothing(kind) && throw(ArgumentError("unknown probe candidate kind"))
        out[:,i] .= (c.phase,c.spread,c.score,c.e,c.k,kind)
        out[4,i]==c.e && out[5,i]==c.k || throw(ArgumentError("unrepresentable probe index"))
    end
    return out
end

function _modular_write_pilot(area,pilot,info,nz,ne,nk)
    (;values,candidates) = pilot
    values isa Array{Float64,4} &&
        size(values)==(nz+1,ne,nk,length(info.refinement.limits)) && all(isfinite,values) &&
        length(candidates)==info.panels.summary.retained ||
        throw(ArgumentError("inconsistent pilot observations"))
    return (;values=_equilibrium_binary(area,"pilot_values",values),
        candidates=_equilibrium_binary(area,"pilot_candidates",_modular_pilot_matrix(candidates)))
end

function _modular_pilot_index(x,axes)
    e,k,z = x["e"],x["k"],x["component"]
    e isa Int && k isa Int && z isa Int && 1<=e<=axes.ne && 1<=k<=axes.nk && 0<=z<=axes.nz ||
        throw(ArgumentError("invalid pilot component or indices"))
    return (;e,k,component=z)
end

function _modular_pilot_stats(data,axes,p)
    data isa AbstractDict && keys(data)==Set(("limits","gap","invalid","decision")) &&
        data["invalid"] isa Int && 0<=data["invalid"]<=(axes.nz+1)*axes.ne*axes.nk &&
        data["limits"] isa AbstractVector && length(data["limits"])==length(p.low.nodes) ||
        throw(ArgumentError("invalid pilot phase record"))
    limits = map(data["limits"]) do r
        r isa AbstractDict && keys(r)==Set(("e","k","component","value","cap")) &&
            _modular_cell_real(r["cap"]) && _modular_cell_real(r["value"]) &&
            (r["cap"]<1 || (r["e"],r["k"],r["component"])==(1,1,1)) ||
            throw(ArgumentError("invalid pilot weight record"))
        return (;cap=r["cap"],_modular_pilot_index(r,axes)...,value=r["value"])
    end
    g = data["gap"]
    g isa AbstractDict && keys(g)==Set(("flag","e","k","component","left","right","phase","lower")) &&
        g["flag"] isa Bool && (g["flag"] || (g["e"],g["k"],g["component"])==(1,1,1)) ||
        throw(ArgumentError("invalid pilot gap record"))
    gap = (;flag=g["flag"],_modular_pilot_index(g,axes)...,
        _modular_cell_numbers(g,(:left,:right,:phase,:lower))...)
    return (;limits,gap,invalid=data["invalid"])
end

function _modular_pilot_decision(r,p)
    ints = (:panel,:index,:halves,:donor,:receiver,:count,:distinct)
    r isa AbstractDict && keys(r)==Set(String.((:action,ints...,:bounds,:orders,:changed,:coverage_verified))) &&
        r["action"] in ("shrink","redistribute","blocked","invalid","kept") &&
        all(k->r[String(k)] isa Int && r[String(k)]>=0,ints) &&
        r["orders"] isa AbstractVector && length(r["orders"])==length(p.orders) &&
        all(i->i isa Int,r["orders"]) && _modular_cell_vector(r["bounds"],length(p.bounds)) &&
        r["count"]===p.max_real && r["distinct"]===p.count && r["changed"] isa Bool &&
        r["coverage_verified"]===false ||
        throw(ArgumentError("invalid pilot geometry or charge"))
    return (;action=Symbol(r["action"]),panel=r["panel"],index=r["index"],halves=r["halves"],
        donor=r["donor"],receiver=r["receiver"],bounds=r["bounds"],orders=r["orders"],
        count=r["count"],distinct=r["distinct"],changed=r["changed"],coverage_verified=false)
end

function _modular_pilot_history(info,axes,plan,p)
    r = info["refinement"]
    stats = _modular_pilot_stats(r,axes,p)
    d = _modular_pilot_decision(r["decision"],p)
    a = info["panels"]
    s = _modular_panel_summary(a["summary"],plan.candidate_capacity,axes.ne,axes.nk,axes.nz)
    records = _modular_panel_known(s,a["chosen"],axes.ne,axes.nk,axes.nz)
    final = LinkedCore._modular_refinement_replay(records.known,s.retained,stats,d;max_nodes=plan.max_nodes)
    # max_real у возвращённой геометрии относится к трём раздельным
    # проходам. В этом режиме проба сделана на предыдущей геометрии.
    return (;final...,max_real=d.count)
end

function _modular_pilot_file(area,meta,name,dims)
    file = joinpath(area,"pilot_"*name*".bin")
    meta isa AbstractDict && keys(meta)==Set(("shape","element","sha256")) &&
        _modular_pair_identical(meta["shape"],collect(dims)) && meta["element"]=="Float64" &&
        isfile(file) && !islink(file) && filesize(file)==8prod(big,dims) ||
        throw(ArgumentError("invalid pilot file $name"))
    a = read!(file,Array{Float64}(undef,dims))
    all(isfinite,a) && bytes2hex(sha256(reinterpret(UInt8,vec(a))))==meta["sha256"] ||
        throw(ArgumentError("invalid data or digest in pilot file $name"))
    return a
end

function _modular_check_pilot(area,saved,axes,plan,info,low,high)
    (;nz,ne,nk) = axes
    max_nodes = plan["max_nodes"]
    saved isa AbstractDict && keys(saved)==Set(("values","candidates")) ||
        throw(ArgumentError("unexpected pilot files"))
    r = info["panels"]
    n = r["summary"]["retained"]
    0<=n<=plan["candidate_capacity"] || throw(ArgumentError("too many pilot candidates"))
    table = _modular_pilot_file(area,saved["candidates"],"candidates",(6,n))
    # В отличие от краткого журнала, здесь есть две полные дуги и обе
    # граничные таблицы. Повторяем выбор перед использованием пилота.
    edge = only(info["history"])["moments"]["edge"]
    function arc(a,name)
        e = read!(joinpath(area,name*"_edge.bin"),Array{Float64}(undef,ne,nk))
        return (;a...,edge=e,edge_height=edge[name*"_height"])
    end
    scale = info["guard"]["scale"]
    control = (;low=arc(low,"low"),high=arc(high,"high"),guard=(;scale))
    result = LinkedCore._modular_cell_candidates((;op=axes),control;
        cell_candidate_limit=plan["candidate_capacity"])
    _modular_pair_identical(_equilibrium_plain(result.summary),r["summary"]) &&
        isequal(_modular_pilot_matrix(result.candidates),table) ||
        throw(ArgumentError("initial candidates differ from contour data"))
    p = LinkedCore._modular_cell_panels(result.candidates;max_nodes)
    isequal(p.bounds,r["bounds"]) && p.orders==r["orders"] && p.count===r["distinct"] &&
        length(p.omitted)==r["omitted"] && length(p.unresolved)==r["unresolved"] &&
        String(p.reason)==r["reason"] &&
        _modular_pair_identical(_equilibrium_plain(result.candidates[p.chosen]),r["chosen"]) ||
        throw(ArgumentError("initial pilot rule differs from saved candidates"))
    dims = (nz+1,ne,nk,length(p.low.nodes))
    data = _modular_pilot_file(area,saved["values"],"values",dims)
    stats = LinkedCore.linked_modular_cell_limits(low,high,scale,p,data)
    updated = LinkedCore.linked_modular_cell_reselect(p,result.candidates,stats;max_nodes)
    _modular_pair_identical(info["refinement"],_equilibrium_plain((;stats...,decision=updated.report))) ||
        throw(ArgumentError("pilot limits or decision differ from observed values"))
    return nothing
end
