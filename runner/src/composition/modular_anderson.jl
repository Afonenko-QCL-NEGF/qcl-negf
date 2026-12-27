# При смене поля переносится физическое состояние. История прошлого
# вызова проверяется, но её векторы для нового окна не используются.
function _modular_check_anderson(t)
    try
        return _modular_anderson_records(t)
    catch e
        e isa Union{KeyError,BoundsError,DimensionMismatch,InexactError,TypeError,MethodError} || rethrow()
        throw(ArgumentError("malformed Anderson history"))
    end
end

function _modular_anderson_records(t)
    req,it,plan = t["request"],t["iteration"],t["plan"]
    rows = t["preparation"]
    selected = haskey(req,"anderson")
    selected==haskey(it,"anderson")==haskey(plan,"anderson") &&
        all(row->haskey(row["mixing"],"joint")==selected,rows) ||
        throw(ArgumentError("inconsistent Anderson selection"))
    selected || return nothing
    nz,ne,nk = (t["axes"][x] for x in ("nz","ne","nk"))
    kT = t["axes"]["kT"]
    h,steps = req["history"],req["steps"]
    req["anderson"]==it["anderson"] && it["anderson"] in ("joint","joint_floor") &&
        h isa Int && h===plan["history"]===t["storage"]["history"] &&
        steps isa Int && steps===it["steps"] && nz===plan["nz"] && ne===plan["ne"] && nk===plan["nk"] &&
        0<kT<Inf && (iszero(steps)==isempty(rows)) && length(rows)<=steps ||
        throw(ArgumentError("inconsistent Anderson controls"))
    metric = Symbol(req["anderson"])
    cost = LinkedCore.linked_modular_anderson_plan(nz,ne,nk,h,steps,metric)
    isequal(_equilibrium_plain(cost),plan["anderson"]) &&
        big(plan["required_bytes"])>=big(t["storage"]["required_bytes"])+cost.extra_bytes &&
        t["environment"]["required_memory_bytes"]>=plan["required_bytes"] &&
        t["environment"]["required_disk_bytes"]>=2cost.log_bytes ||
        throw(ArgumentError("inconsistent Anderson budget"))
    state = (;metric,kT,nz,raw=zeros(h,h,6),gram=zeros(h,h),defects=NamedTuple[])
    for (i,row) in enumerate(rows)
        _modular_anderson_row(state,row,i,min(i,h),nz)
    end
    return nothing
end

function _modular_anderson_row(state,row,i,m,nz)
    finite(x) = x isa Float64 && isfinite(x)
    vec(v,n) = v isa Vector && length(v)==n && all(finite,v)
    mix = row["mixing"]
    j = mix["joint"]
    metrics = row["metrics"]
    keys(mix)==Set(("peak","coeff","amount","clipped","joint")) &&
        setdiff(keys(j),("failure",))==Set(("width","n","p","dU","profile","number","denominators","limited","ridge")) &&
        (!haskey(j,"failure") || j["failure"]===true) &&
        row["step"]===i && all(k->vec(j[k],m),("width","n","p")) &&
        all(k->vec(j[k],nz),("dU","profile")) && finite(j["number"]) &&
        vec(j["denominators"],6) && all(>=(0.),j["denominators"]) &&
        j["limited"] isa Vector && length(j["limited"])==3 && all(v->v isa Bool,j["limited"]) &&
        finite(j["ridge"]) && finite(mix["peak"]) && vec(mix["coeff"],m) &&
        mix["clipped"] isa Int && mix["clipped"]>=0 && finite(mix["amount"]) && mix["amount"]>=0 &&
        (row["mode"]=="thermal")==haskey(metrics,"before") &&
        j["number"]==get(metrics,"before",metrics["I"])-1. && maximum(abs,j["dU"])==metrics["dU"] ||
        throw(ArgumentError("invalid Anderson row $i"))
    d = (;dU=Vector{Float64}(j["dU"]),profile=Vector{Float64}(j["profile"]),number=j["number"])
    columns = (j["width"],j["n"],j["p"])
    calculated = LinkedCore._modular_anderson_replay!(state,columns,d,i)
    calculated.denominators==j["denominators"] && calculated.limited==j["limited"] &&
        get(calculated,:failure,false)===get(j,"failure",false) &&
        calculated.ridge==j["ridge"] && calculated.peak==mix["peak"] && calculated.coeff==mix["coeff"] ||
        throw(ArgumentError("changed Anderson normalization or coefficients at step $i"))
    return nothing
end
