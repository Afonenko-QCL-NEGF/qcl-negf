# Разные оси дают два измерения одного интеграла. Складывать их нельзя.
# Сумма спектра нормирована на одно кольцо, бюджет строится по каждому k.
function _bdd_probe_range(value,n)
    if value isa Int && 1<=value<=n
        return value:value
    elseif value=="all"
        return 1:n
    elseif value isa AbstractVector && length(value)==2 && all(x->x isa Int,value)
        lo,hi = value
        1<=lo<=hi<=n && return lo:hi
    end
    throw(ArgumentError("expected a BDD index, [first,last] or all"))
end

function _bdd_probes(probes,shape;max_cells=typemax(Int))
    rows = NamedTuple[]
    seen = Set{Tuple{Symbol,Int,Int}}()
    for raw in probes
        a = Dict(Symbol(k)=>v for (k,v) in pairs(raw))
        all(k->k in (:axis,:ring,:j,:method,:order,:max_depth,:max_evaluations,:scan,
            :atol,:rtol),keys(a)) || throw(ArgumentError("unknown probe setting"))
        rings = _bdd_probe_range(get(a,:ring,0),shape[4])
        indices = _bdd_probe_range(get(a,:j,0),shape[3])
        length(rows)+big(length(rings))*length(indices)<=max_cells ||
            throw(ArgumentError("insufficient space for BDD probe list"))
        axis,method = Symbol(get(a,:axis,"k2")),Symbol(get(a,:method,"auto"))
        order,scan = get(a,:order,8),get(a,:scan,4)
        max_depth,max_evaluations = get(a,:max_depth,16),get(a,:max_evaluations,4096)
        abs_tol,rel_tol = get(a,:atol,1e-10),get(a,:rtol,1e-8)
        all(x->x isa Real && !(x isa Bool),(abs_tol,rel_tol)) ||
            throw(ArgumentError("BDD cell probe tolerances must be numbers"))
        atol,rtol = Float64(abs_tol),Float64(rel_tol)
        all(x->x isa Int,(order,scan,max_depth,max_evaluations)) && axis in (:energy,:k2) &&
            method in (:direct,:auto) && 2<=order<=32 && 1<=scan<=1024 &&
            0<=max_depth<=64 && max_evaluations>=0 && isfinite(atol) && atol>0 &&
            0<=rtol<1 || throw(ArgumentError("invalid BDD cell probe"))
        options = (;axis,method,order,scan,max_depth,max_evaluations,atol,rtol)
        for k in rings, j in indices
            (axis,k,j) in seen && throw(ArgumentError("duplicate BDD cell probe"))
            push!(seen,(axis,k,j))
            push!(rows,(;k,j,options))
        end
    end
    return rows
end

_bdd_number(x::Complex) = (;re=real(x),im=imag(x))
_bdd_number(x::AbstractMatrix) = map(col->_bdd_number.(col),eachcol(x))
_bdd_number(x::AbstractVector) = map(_bdd_number,x)
_bdd_number(x::NamedTuple) = map(_bdd_number,x)
_bdd_number(x) = x

# Solver уже включил шаг E и вес кольца wᵏ = ∫κ dκ/(2π). Веса
# записанного правила суммируются в ΔE либо ∫d(κ²)/2 = 2πwᵏ.
# Проверяем меру, но не домножаем результат второй раз.
function _bdd_probe_measure(ctx,q)
    step,wk = ctx.w.step,ctx.p.wk[q.k]
    radial = q.axis===:k2
    expected = radial ? 2π*wk : step
    width = (q.hi-q.lo)/(radial ? 2 : 1)
    tol = 64eps(Float64)*max(abs(q.lo),abs(q.hi),expected)
    step>0 && wk>0 && isfinite(expected) && width>0 && abs(width-expected)<=tol ||
        throw(ArgumentError("BDD probe has inconsistent cell measure"))
    weights = isempty(q.panels) ? nothing : sum(p->sum(p.weights),q.panels)
    if !isnothing(weights)
        abs(weights-width)<=tol+64eps(Float64)*length(q.panels)*width ||
            throw(ArgumentError("BDD probe panel weights do not cover the cell"))
    end
    applied = q.method===:poles ? sum(q.candidate.weights) : weights
    return (;step,wk,rule=radial ? :d_k2_over_2 : :d_energy,expected,weights,applied)
end

# Проецируем и разности, и нормы, в том числе контроль полюсного правила.
# Суммирование, нормы и ранжирование интервалов выполняет сам Solver.
_bdd_additive(x) = isnothing(x) ? nothing : (;x.number,x.profile,x.current,x.power)

function _bdd_additive_integral(q)
    differences(p) = (;p.lo,p.hi,signed=_bdd_additive(p.signed),
        shift=_bdd_additive(p.shift),error=_bdd_additive(p.error))
    candidate = q.method===:poles ? (;error=_bdd_additive(q.candidate.error)) : nothing
    return (;q.axis,q.method,q.accepted,value=_bdd_additive(q.value),
        numerical_error=_bdd_additive(q.numerical_error),differences(q)...,
        panels=map(differences,q.panels),candidate)
end

function _bdd_selected_budget(selected,atol,rtol)
    q = LinkedCore.linked_resonance_budget(selected;atol,rtol)
    influential = [(;p...,p.index...) for p in q.influential]
    return (;q...,influential)
end

function _bdd_probe_budget(rows;across_rings=false)
    atol = minimum(r->r.integral.atol,rows)
    rtol = minimum(r->r.integral.rtol,rows)
    # Не смешиваем номер в файле j и физический индекс ячейки index.
    items = [(;r.ring,r.channel,index=(;r.integral.j,r.integral.index),
        integral=across_rings ? _bdd_additive_integral(r.integral) : r.integral) for r in rows]
    q = _bdd_selected_budget(items,atol,rtol)
    failure = if !isnothing(q.first_failure)
        row = items[q.first_failure]
        (;row.ring,row.channel,row.index...,reason=rows[q.first_failure].integral.reason)
    end
    # Если не хватило даже трёх узлов, полной суммы нет. Показываем
    # достигнутые оценки остальных ячеек отдельно, без решения о допуске.
    partial = if isnothing(q.value)
        available = filter(r->!isnothing(r.integral.value),items)
        if !isempty(available)
            v = _bdd_selected_budget(available,atol,rtol)
            (;count=length(available),v.value,v.error,v.numerical_error,v.influential,v.remainder)
        end
    end
    return (;atol,rtol,count=length(rows),q...,failure,partial)
end

function _bdd_probe_budgets(rows)
    isempty(rows) && throw(ArgumentError("empty BDD probe budget"))
    rings = Dict{Tuple{Symbol,Int,Symbol},Vector{NamedTuple}}()
    axes = Dict{Symbol,Vector{NamedTuple}}()
    seen = Set{Tuple{Symbol,Int,Int,Symbol}}()
    channels = unique(r.channel for r in rows)
    # Для исходного X известна только полная инжекция. Отдельные каналы
    # допустимы только как самостоятельно измеренные аддитивные вклады.
    combined = :total in channels
    if combined
        length(channels)==1 || throw(ArgumentError("cannot add BDD channels to their total"))
    else
        all(c->c in LinkedCore.COLLISION_CHANNELS,channels) ||
            throw(ArgumentError("unknown BDD scattering channel"))
    end
    for row in rows
        (;ring,channel,integral) = row
        (;axis,j) = integral
        axis in (:energy,:k2) && integral.k==ring && ring>0 && j>0 &&
            !((axis,ring,j,channel) in seen) || throw(ArgumentError("invalid or duplicate BDD cell"))
        push!(seen,(axis,ring,j,channel))
        push!(get!(rings,(axis,ring,channel),NamedTuple[]),row)
        push!(get!(axes,axis,NamedTuple[]),row)
    end
    by_axis_and_ring = NamedTuple[]
    for (axis,k,channel) in sort!(collect(keys(rings)))
        q = _bdd_probe_budget(rings[(axis,k,channel)])
        push!(by_axis_and_ring,(;axis,k,channel,q...))
    end
    by_axis = NamedTuple[]
    for axis in sort!(collect(keys(axes)))
        group = axes[axis]
        q = _bdd_probe_budget(group;across_rings=true)
        push!(by_axis,(;axis,channels=sort!(unique(r.channel for r in group)),q...))
    end
    accepted = all(q->q.accepted,by_axis_and_ring) && all(q->q.accepted,by_axis)
    return (;by_axis_and_ring,by_axis,accepted,spectrum_scope=:per_ring,
        channel_scope=combined ? :combined_sources_only : :separate_contributions,
        scope=:selected_cells_at_fixed_sources)
end

function _bdd_probe_report(ctx,rows,probes)
    out = _equilibrium_plain(_bdd_number(_bdd_probe_budgets(rows)))
    entries = Dict{String,Any}[]
    for row in rows
        q,channel = row.integral,row.channel
        k,j = q.k,q.j
        options = probes[(q.axis,k,j)]
        # Фактическое разбиение и веса нужны также при исчерпании бюджета.
        panels = [(;p.lo,p.hi,p.depth,p.nodes,p.weights,p.error,p.numerical_error) for p in q.panels]
        rule = isnothing(q.candidate) ? nothing : (;q.candidate.nodes,q.candidate.weights)
        measure = _bdd_probe_measure(ctx,q)
        push!(entries,_equilibrium_plain(_bdd_number((;k,j,options,q.index,q.energy,q.lo,q.hi,
            q.method,q.rule,q.fallback,q.unresolved,q.poles,q.hints,q.peaks,q.reason,
            q.accepted,q.evaluations,q.value,q.error,q.numerical_error,q.signed,q.shift,
            panels,measure,channel,rule_candidate=rule))))
    end
    out["cells"] = entries
    return out
end

function _bdd_resonance_sink(report,point,root,probes;compare_update=false)
    function sink(ctx,state,lo)
        rows,updated,injections,changes = ntuple(_->NamedTuple[],4)
        requests = Dict((a.options.axis,a.k,a.j)=>a.options for a in probes)
        for (;k,j,options) in probes
            q = if compare_update
                a = LinkedCore.linked_annular_update(ctx,state,lo,k,j;κ=point.g.κ,options...)
                push!(changes,a.changes)
                push!(updated,(;ring=k,channel=:total,integral=a.updated))
                for (channel,integral) in zip(LinkedCore.COLLISION_CHANNELS,a.injections)
                    push!(injections,(;ring=k,channel,integral))
                end
                a.used
            else
                LinkedCore.linked_annular_resolution(ctx,state.used,k,j;κ=point.g.κ,options...)
            end
            push!(rows,(;ring=k,channel=:total,integral=q))
        end
        out = _bdd_probe_report(ctx,rows,requests)
        if compare_update
            after = _bdd_probe_report(ctx,updated,requests)
            parts = _bdd_probe_report(ctx,injections,requests)
            ok = out["accepted"] && after["accepted"] && parts["accepted"]
            out["comparison"] = Dict("scope"=>"one_full_update","accepted"=>ok,
                "updated"=>after,"injections"=>parts,
                "changes"=>_equilibrium_plain(_bdd_number(changes)))
        end
        report["resonances"] = out
        return nothing
    end
end
