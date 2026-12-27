# Каждый множитель соединяет два прямых решения по μ. Первое
# обновление полное. При отсутствии смешивания поле не записывается.
function _bdd_potential_factors(row,metrics=row)
    haskey(row,"potential_factors") || return nothing
    haskey(row,"potential_trace") && throw(ArgumentError("conflicting BDD potential histories"))
    a=row["potential_factors"]
    n=get(metrics,"roots",nothing)
    n isa Int && 3<=n<=20 && a isa AbstractVector && length(a)==n-1 &&
        first(a)===1. && all(x->x isa Float64 && .05<=x<=1.,a) && any(<(1.),a) ||
        throw(ArgumentError("invalid BDD potential factors"))
    return a
end

# Протокол Solver описывает приход к каждой прямой оценке. Runner
# проверяет размеры и связь с принятой точкой. Независимое восстановление
# уравнения Пуассона и секущих выполняет Analysis.
function _bdd_potential_trace(row,metrics,z,mu)
    haskey(row,"potential_trace") || return nothing
    trace=row["potential_trace"]
    n=get(metrics,"roots",nothing)
    !haskey(row,"potential_factors") && n isa Int && 3<=n<=20 &&
        trace isa AbstractVector && length(trace)==n && z isa Int && z>0 ||
        throw(ArgumentError("invalid BDD potential trace"))
    finite(x)=x isa Float64 && isfinite(x)
    vector(x)=x isa AbstractVector && length(x)==z && all(finite,x)
    for (j,r) in enumerate(trace)
        r isa AbstractDict && length(r)==11 && get(r,"j",nothing)===j &&
            all(k->vector(get(r,k,nothing)),("U","D","profile")) &&
            all(k->finite(get(r,k,nothing)),("mu","rP","mean","delta_U","factor")) &&
            get(r,"rank",nothing) isa Int && get(r,"move",nothing) isa String ||
            throw(ArgumentError("invalid BDD potential evaluation $j"))
        move,rank,f=r["move"],r["rank"],r["factor"]
        ((move==(j==1 ? "initial" : "direct") && rank==0 && f==1.) ||
            (j>=3 && move=="scalar" && rank==0 && .05<=f<1.) ||
            (j>=3 && move=="vector" && 1<=rank<=min(j-2,z,5) && 0<f<=1.)) &&
            r["rP"]>=0 && r["delta_U"]==maximum(abs,r["D"]) &&
            abs(sum(r["profile"])-1)<=1e-10 &&
            (max(r["rP"],abs(r["mean"]),r["delta_U"])<=1e-10)==(j==n) ||
            throw(ArgumentError("invalid BDD potential move $j"))
    end
    any(r->r["move"]=="vector",trace) && last(trace)["mu"]===mu ||
        throw(ArgumentError("different final BDD potential"))
    return trace
end

# Число шагов ограничивает принятые обновления. Первая строка содержит
# внутренний корень исходной Γ, при стагнации последняя повторяет его
# для последней принятой Γ. Все четыре проверки независимы от смешивания.
function _bdd_root_report(t,steps,depth,z)
    p=t["preparation"]
    rows=p["log"]
    finite(x)=x isa Float64 && isfinite(x)
    vector(a,n)=a isa AbstractVector && length(a)==n && all(finite,a)
    steps isa Int && steps>=3 && depth===3 && !haskey(t["causal"],"thermal_scattering") &&
        1<=length(rows)<=steps+1 && finite(p["initial_mu"]) && vector(p["initial_U"],z) ||
        throw(ArgumentError("invalid BDD root preparation"))
    mu=p["initial_mu"]
    score=Inf
    fields=("I","rP","wn","wp","width","psd","kms","jump","L1","roots")
    for (j,row) in enumerate(rows)
        move=row["direction"]
        factors=_bdd_potential_factors(row)
        trace=_bdd_potential_trace(row,row,z,row["mu"])
        if move=="stalled"
            j>1 && factors==get(rows[j-1],"potential_factors",nothing) &&
                isequal(trace,get(rows[j-1],"potential_trace",nothing)) ||
                throw(ArgumentError("changed BDD restored potential history"))
        end
        c=row["c"]
        row["j"]===j && row["mu_in"]===mu && finite(row["mu"]) &&
            all(k->finite(row[k]) && row[k]>=0,("wn","wp","width","L1","area","rP","kms","jump")) &&
            finite(row["I"]) && abs(row["I"]-1)<=1e-10 && finite(row["psd"]) && row["psd"]>=-1e-10 &&
            row["rP"]<=1e-9 && max(row["kms"],row["jump"])<=1e-10 &&
            row["roots"] isa Int && 1<=row["roots"]<=20 &&
            all(k->vector(row[k],z),("U","raw_U","profile")) &&
            abs(sum(row["profile"])-row["I"])<=1e-10 &&
            row["reset"] isa Bool && row["halvings"] isa Int && 0<=row["halvings"]<=4 &&
            move in ("initial","anderson","direct","stalled") && (move=="initial")===(j==1) &&
            (!row["reset"] || (j>=3 && move in ("direct","stalled"))) &&
            (j!=1 || row["halvings"]==0) &&
            (move!="stalled" || row["halvings"]==4) &&
            vector(c,length(c)) && abs(sum(c)-1)<=1e-10 && sum(abs,c)<=16+1e-10 &&
            (move=="anderson" ? 2<=length(c)<=min(j-1,depth) && any(!iszero,c[1:end-1]) : c==[1.]) ||
            throw(ArgumentError("invalid BDD root step $j"))
        if !isnothing(trace)
            isequal(last(trace)["U"],row["U"]) &&
                sum(abs,last(trace)["profile"]-row["profile"])<=1e-10 ||
                throw(ArgumentError("different BDD potential endpoint $j"))
        end
        next=max(row["wn"],row["wp"],row["width"])
        status=move=="stalled" ? "stalled" : next<=1e-8 ? "sources" :
            j>steps ? "limit" : "continue"
        (move=="stalled" ? next==score : next<score) &&
            row["status"]==status && (j==length(rows))==(status!="continue") ||
            throw(ArgumentError("invalid BDD root decision $j"))
        score=next
        mu=row["mu"]
    end
    mu===t["used_mu"] && all(k->last(rows)[k]===t["metrics"][k],fields) &&
        get(last(rows),"potential_factors",nothing)==_bdd_potential_factors(t,t["metrics"]) &&
        isequal(get(last(rows),"potential_trace",nothing),get(t,"potential_trace",nothing)) ||
        throw(ArgumentError("different final BDD root"))
    return true
end

function _bdd_frozen_report(t)
    op=t["causal"]
    haskey(op,"compare_refinement")==haskey(t,"frozen") ||
        throw(ArgumentError("missing or unexpected BDD refinement comparison"))
    haskey(t,"frozen") || return
    f=t["frozen"]
    z=sum(t["configuration"]["cells"])
    op["compare_refinement"]===true && get(op,"area_refine",false)===true &&
        length(f)==5 && f["mu"] isa Float64 && isfinite(f["mu"]) &&
        all(k->length(f[k])==z && all(x->x isa Float64 && isfinite(x),f[k]),("U","coarse","fine")) &&
        f["L1"] isa Float64 && isfinite(f["L1"]) && f["L1"]>=0 &&
        abs(sum(abs,f["fine"]-f["coarse"])-f["L1"])<=1e-12 ||
        throw(ArgumentError("invalid BDD refinement comparison"))
end
