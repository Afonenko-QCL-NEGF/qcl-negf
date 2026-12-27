# Проверяем формат каждого класса и его связь с планом и решением о
# продолжении. Самостоятельная сверка инерций с G и Σ живёт в Analysis.
const _MODULAR_INERTIA_KEYS = (:classes,:ambiguous,:finite_width,:hits,:poles,:zero_hits)

function _modular_inertia_info(info,plan,nk,free)
    enabled = get(plan,:radial_inertia,false)
    enabled==haskey(info,"inertia") || throw(ArgumentError("missing or unexpected inertia history"))
    enabled || return nothing
    counts = info["inertia"]
    a = NamedTuple{_MODULAR_INERTIA_KEYS}(Tuple(counts[String(k)] for k in _MODULAR_INERTIA_KEYS))
    all(v->v isa Int && v>=0,a) && a.classes==big(nk)*plan.classes &&
        a.ambiguous<=a.classes && a.finite_width<=a.classes &&
        a.zero_hits<=a.classes-a.finite_width && a.hits<=a.classes-a.ambiguous &&
        a.zero_hits<=a.hits && a.hits-a.zero_hits<=a.finite_width &&
        a.hits<=a.poles<=big(a.hits)*plan.rank ||
        throw(ArgumentError("inconsistent inertia summary"))
    return (;a...,change=_modular_cell_distance_record(counts["change"],!free))
end

function _modular_inertia_entry(c,rank,limited)
    reason,low,high,n,zero = (c[key] for key in ("reason","low","high","count","zero"))
    reason in ("ok","rank","nonfinite","ambiguous","noncausal","slope") &&
        (reason=="rank")==limited && zero isa Bool &&
        all(v->v isa Int,(low,high,n)) &&
        (reason=="ok" ? (0<=high<=low<=rank && low-high==n) : (low==high==n== -1)) ||
        throw(ArgumentError("invalid inertia on radial faces"))
    return (;reason=Symbol(reason),low,high,count=n,zero)
end

function _modular_inertia_ring(r,l,h,axes,plan)
    enabled = get(plan,:radial_inertia,false)
    haskey(r,"inertia")==enabled==haskey(r,"subdivided") ||
        throw(ArgumentError("inconsistent inertia witness"))
    enabled || return nothing
    v = r["inertia"]
    v isa AbstractVector && length(v)==plan.classes ||
        throw(ArgumentError("missing radial classes"))
    s = r["subdivided"]
    ref = LinkedCore._modular_radial_subdivided(l,h,plan.radial_order)
    for k in (:nodes,:weights)
        a,b = s[String(k)],ref[k]
        _modular_cell_vector(a,plan.subdivided_order) &&
            all(isapprox.(a,b;rtol=1.e-12,atol=0.)) ||
            throw(ArgumentError("incorrect subdivided radial rule"))
    end
    all(>(0),s["weights"]) && abs(sum(s["weights"])-1)<=2.e-13 ||
        throw(ArgumentError("incorrect subdivided radial weights"))
    width = iszero(axes.modes) ? axes.nz : axes.modes
    inertia = map(1:plan.classes) do j
        rank = width*(cld(axes.ne-j+1,plan.classes)+axes.periods-1)
        _modular_inertia_entry(v[j],rank,axes.modes>0 && rank>plan.radial_rank)
    end
    return (;inertia)
end

function _modular_inertia_summary(rows,info)
    counts = LinkedCore._modular_radial_inspection(rows,nothing)
    all(k->counts[k]===info["inertia"][String(k)],_MODULAR_INERTIA_KEYS) ||
        throw(ArgumentError("radial inertia summary differs from class counts"))
end
