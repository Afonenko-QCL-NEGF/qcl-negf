# Каждый множитель соединяет два прямых решения по μ. Первое
# обновление полное. При отсутствии смешивания поле не записывается.
function _bdd_potential_factors(row,metrics=row)
    haskey(row,"potential_factors") || return nothing
    a=row["potential_factors"]
    n=get(metrics,"roots",nothing)
    n isa Int && 3<=n<=20 && a isa AbstractVector && length(a)==n-1 &&
        first(a)===1. && all(x->x isa Float64 && .05<=x<=1.,a) && any(<(1.),a) ||
        throw(ArgumentError("invalid BDD potential factors"))
    return a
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
        if move=="stalled"
            j>1 && factors==get(rows[j-1],"potential_factors",nothing) ||
                throw(ArgumentError("changed BDD restored potential factors"))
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
        get(last(rows),"potential_factors",nothing)==_bdd_potential_factors(t,t["metrics"]) ||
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
