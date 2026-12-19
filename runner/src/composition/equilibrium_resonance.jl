# Разные оси дают два измерения одного интеграла. Складывать их нельзя.
# Сумма спектра нормирована на одно кольцо, бюджет строится по каждому k.
function _bdd_probes(probes,shape)
    rows = NamedTuple[]
    seen = Set{Tuple{Symbol,Int,Int}}()
    for raw in probes
        a = Dict(Symbol(k)=>v for (k,v) in pairs(raw))
        all(k->k in (:axis,:ring,:j,:method,:order,:max_depth,:max_evaluations,:scan,
            :atol,:rtol),keys(a)) || throw(ArgumentError("unknown probe setting"))
        k,j = get(a,:ring,0),get(a,:j,0)
        axis,method = Symbol(get(a,:axis,"k2")),Symbol(get(a,:method,"auto"))
        order,scan = get(a,:order,8),get(a,:scan,4)
        max_depth,max_evaluations = get(a,:max_depth,16),get(a,:max_evaluations,4096)
        atol,rtol = Float64(get(a,:atol,1e-10)),Float64(get(a,:rtol,1e-8))
        all(x->x isa Int,(k,j,order,scan,max_depth,max_evaluations)) &&
            1<=k<=shape[4] && 1<=j<=shape[3] && axis in (:energy,:k2) &&
            method in (:direct,:auto) && 2<=order<=32 && 1<=scan<=1024 &&
            0<=max_depth<=64 && max_evaluations>=0 && isfinite(atol) && atol>0 &&
            0<=rtol<1 && !((axis,k,j) in seen) ||
            throw(ArgumentError("invalid or duplicate BDD cell probe"))
        push!(seen,(axis,k,j))
        options = (;axis,method,order,scan,max_depth,max_evaluations,atol,rtol)
        push!(rows,(;k,j,options))
    end
    return rows
end

_bdd_number(x::Complex) = (;re=real(x),im=imag(x))
_bdd_number(x::AbstractMatrix) = map(col->_bdd_number.(col),eachcol(x))
_bdd_number(x::AbstractVector) = map(_bdd_number,x)
_bdd_number(x::NamedTuple) = map(_bdd_number,x)
_bdd_number(x) = x

function _bdd_resonance_sink(report,point,root,probes)
    function sink(ctx,state,lo)
        groups = Dict{Tuple{Symbol,Int},Vector{NamedTuple}}()
        entries = Dict{String,Any}[]
        for (;k,j,options) in probes
            q = LinkedCore.linked_annular_resolution(ctx,state.used,k,j;κ=point.g.κ,options...)
            # Фактическое разбиение и веса нужны также при исчерпании бюджета.
            panels = [(;p.lo,p.hi,p.depth,p.nodes,p.weights,p.error) for p in q.panels]
            rule = isnothing(q.candidate) ? nothing : (;q.candidate.nodes,q.candidate.weights)
            push!(entries,_equilibrium_plain(_bdd_number((;k,j,options,q.index,q.energy,
                q.method,q.rule,q.fallback,q.unresolved,q.poles,q.hints,q.peaks,q.reason,
                q.accepted,q.evaluations,q.value,q.error,q.numerical_error,panels,rule_candidate=rule))))
            group = get!(groups,(options.axis,k),NamedTuple[])
            push!(group,(;ring=k,channel=:total,integral=q))
        end
        budgets = Dict{String,Any}[]
        for ((axis,k),rows) in sort!(collect(groups);by=first)
            atol = minimum(r->r.integral.atol,rows)
            rtol = minimum(r->r.integral.rtol,rows)
            q = LinkedCore.linked_resonance_budget(rows;atol,rtol)
            push!(budgets,_equilibrium_plain(_bdd_number((;axis,k,atol,rtol,q...))))
        end
        report["resonances"] = Dict("cells"=>entries,"by_axis_and_ring"=>budgets,
            "accepted"=>all(r->r["accepted"],budgets),"scope"=>"selected_cells_at_fixed_sources")
        return nothing
    end
end
