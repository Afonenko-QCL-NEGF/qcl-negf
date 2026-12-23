# Подготовка принадлежит одной подстановке. Следующий вызов начинает
# новую историю с обеих fresh-инжекций предыдущего полного шага.
function _bdd_width_control(steps,depth,order,rule,mode=:neutral,mix=1.,refine=false)
    steps isa Int && depth isa Int && 0<=depth<=steps &&
        (steps==0 || (order>0 && rule===:midpoint && mode===:neutral && mix==1. && !refine)) ||
        throw(ArgumentError("invalid BDD width preparation"))
end

function _bdd_width_storage(n,q,r,k,z,threads,steps,history)
    h=big(history)
    b=r*(r+1)÷2
    width=8n*q*b*k
    # Γ, пробный выход, кандидат и пары Float32 в скользящей истории.
    # Рабочие матрицы одной позиции и свёртка уже входят в work.
    states=(2+(h>0)+h)*width+8h*(z+4h)
    derivatives=8min(threads,k)*(n*q*(2b+6)+4+r^2)
    transform=8n*q*(z+24)
    log=2big(steps)*(4096+128z+64h)
    return (;prepare_triangle=width,prepare_log=log,
        prepare_buffers=states+derivatives+transform+log)
end

function _bdd_width_observer(initial)
    rows=Dict{String,Any}[]
    mu=Ref(initial.mu)
    potential=Ref(copy(initial.U))
    function observe(event)
        (;row,previous,state,out)=event
        previous.mu===mu[] && previous.U==potential[] && row.j===length(rows)+1 &&
            row.mu_in===previous.mu && row.mu===state.mu ||
            error("changed BDD preparation input")
        # Буферы Solver изменяются на следующем шаге.
        push!(rows,_equilibrium_plain((;row...,profile=copy(out.profile),raw_U=copy(out.U),U=copy(state.U))))
        mu[]=state.mu
        potential[]=copy(state.U)
    end
    return (;observe,rows,initial_mu=initial.mu,initial_U=copy(initial.U))
end

function _bdd_width_report(t)
    op=t["causal"]
    enabled=haskey(op,"prepare_steps")
    enabled==haskey(op,"prepare_history")==haskey(t,"preparation") ||
        throw(ArgumentError("missing or unexpected BDD preparation"))
    enabled || return false
    steps,depth=op["prepare_steps"],op["prepare_history"]
    p=t["preparation"]
    cfg=t["configuration"]
    z=sum(cfg["cells"])
    points=t["rule"]["length"]*length(t["nodes"])*cfg["rings"]
    finite(x)=x isa Float64 && isfinite(x)
    values_ok(a,n)=a isa AbstractVector && length(a)==n && all(finite,a)
    mu=p["initial_mu"]
    steps isa Int && depth isa Int && 0<=depth<=steps && steps>0 &&
        length(p["log"])==steps && finite(mu) && values_ok(p["initial_U"],z) ||
        throw(ArgumentError("invalid BDD preparation log"))
    for (j,row) in enumerate(p["log"])
        c=row["c"]
        m=max(1,min(j,depth))
        accepted=row["accepted"]
        row["j"]===j && row["mu_in"]===mu &&
            all(k->finite(row[k]),("mu","Iold","I","rP","residual","psd","check")) &&
            abs(row["I"]-1)<=1e-10 && row["psd"]>=-1e-10 && 0<=row["check"]<=1e-10 &&
            row["rP"]>=0 && row["residual"]>=0 && row["limited"] isa Int &&
            0<=row["limited"]<=points && values_ok(row["profile"],z) &&
            abs(sum(row["profile"])-row["I"])<=1e-10 && values_ok(row["raw_U"],z) && values_ok(row["U"],z) &&
            accepted isa Bool && row["extra"] isa Bool && (!row["extra"] || m>1) &&
            values_ok(c,m) && abs(sum(c)-1)<=1e-10 && sum(abs,c)<=16+1e-10 &&
            (accepted ? row["extra"] && any(!iszero,c[1:end-1]) :
                all(iszero,c[1:end-1]) && last(c)==1.) ||
            throw(ArgumentError("invalid BDD preparation step $j"))
        mu=row["mu"]
    end
    return true
end

function _bdd_width_save!(report,root,result,observations)
    enabled=haskey(report["causal"],"prepare_steps")
    enabled==hasproperty(result,:preparation)==!isnothing(observations) ||
        error("different applied BDD preparation")
    enabled || return
    (;state,log)=result.preparation
    (;rows,initial_mu,initial_U)=observations
    length(rows)==length(log) && !isempty(rows) && last(rows)["U"]==state.U &&
        last(rows)["mu"]===state.mu && all(zip(rows,log)) do (row,event)
            all(row[k]==v for (k,v) in _equilibrium_plain(event))
        end || error("different observed BDD preparation")
    report["preparation"]=_equilibrium_plain((;initial_mu,initial_U,log=rows))
    _bdd_width_report(report)
    r=report["configuration"]["rank"]
    size(state.width)==(report["rule"]["length"]*length(report["nodes"]),r*(r+1)÷2,
        report["configuration"]["rings"]) && eltype(state.width)===Float64 && all(isfinite,state.width) ||
        error("invalid BDD prepared width")
    report["mode_files"]["bdd_width"]=_equilibrium_binary(root,"bdd_width",state.width)
end
