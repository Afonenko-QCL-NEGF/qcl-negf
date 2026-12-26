# Считаем вызовы карты при подготовке. Отклонённая проба занимает
# обращение. Восемь свободных шагов остаются внутри полевого бюджета.
function _bdd_source_control(steps,history,budget,constrained)
    steps isa Int && history isa Int && budget isa Int && 0<=history<=steps<=budget &&
        (steps==0 ? budget==0 : constrained===true && history!=1) ||
        throw(ArgumentError("invalid joint BDD source history or budget"))
    return steps>0
end

function _bdd_source_storage(cfg,z,matrix,positions,steps,history,budget)
    budget<=big(cfg["field_steps"])-cfg["free_steps"] ||
        throw(ArgumentError("BDD source preparation exhausts free steps"))
    # Полные комплексные матрицы на всех позициях. На каждую запись
    # истории нужны обе свежие инжекции и обе разности с пробным входом.
    h = big(history)
    block = big(matrix)*positions
    log = 2big(steps)*(8192+256big(z)+64h)
    buffers = (34+4h)*block+8*(h^2+(2h+10)*z)+log
    return (;source_buffers=buffers,source_input=2block,source_log=log)
end

function _bdd_source_row(row,prev,retained,limit,depth,z,cells)
    norms = ("score","change","rejected_score","raw_n","raw_p","raw_width",
        "input_n","input_p","wn","wp","width","rP","dU","L1","spread")
    signed = ("before","alpha","lambda","I","H","psd","signed","field_plus_fresh","field_plus_used")
    keys = (norms...,signed...,"j","trials","accepted","rejected","coefficients",
        "count","input","output","current")
    row isa AbstractDict && length(row)==length(keys) && all(k->haskey(row,k),keys) &&
        row["coefficients"] isa AbstractVector || throw(ArgumentError("invalid BDD source record"))
    coefficients = row["coefficients"]
    valid(a,m) = a isa AbstractVector && length(a)==m &&
        all(x->x isa Float64 && isfinite(x),a)
    accelerated = length(coefficients)>1
    accepted = row["accepted"]
    rejection = row["rejected"]
    rejected = rejection!="none"
    trials = isnothing(prev) ? 0 : prev["trials"]
    prior = isnothing(prev) ? Inf : prev["score"]
    valid(coefficients,length(coefficients)) && !isempty(coefficients) &&
        abs(sum(coefficients)-1.)<=1.e-10 && sum(abs,coefficients)<=16+1.e-10 &&
        (!accelerated || (length(coefficients)==retained && trials+2<=limit)) &&
        rejection in ("none","score","range") && accepted===(accelerated && !rejected) &&
        (!rejected || accelerated) && row["trials"]===trials+1+rejected &&
        row["trials"]<=limit && prior>1.e-11 &&
        valid(row["input"],z) && valid(row["output"],z) && valid(row["current"],z+1) &&
        row["count"] isa Int && 0<=row["count"]<=cells ||
        throw(ArgumentError("invalid BDD source trajectory"))
    all(k->row[k] isa Float64 && isfinite(row[k]),(norms...,signed...)) &&
        all(k->row[k]>=0.,norms) && (!accepted || row["score"]<prior) &&
        (rejection=="score" ? row["rejected_score"]>=prior : row["rejected_score"]==0.) &&
        (accelerated || (row["count"]==0 && row["change"]==0.)) &&
        abs(row["I"]-1.)<=1.e-10 && abs(row["alpha"])<=1. && row["psd"]>=-1.e-10 &&
        abs(norm(row["input"]-row["output"],Inf)-row["dU"])<=1.e-10 &&
        abs(maximum(row["current"])-minimum(row["current"])-row["spread"])<=1.e-8 &&
        (isnothing(prev) || accepted || row["input"]==prev["output"]) ||
        throw(ArgumentError("inconsistent BDD source observables"))
    return min(depth,rejected ? 1 : retained+1)
end

function _bdd_source_report(t)
    op = t["causal"]
    fields = ("source_steps","source_history","source_budget")
    enabled = haskey(op,first(fields))
    all(k->haskey(op,k)==enabled,fields) && haskey(t,"source_preparation")==enabled ||
        throw(ArgumentError("missing or unexpected BDD source preparation"))
    enabled || return false
    steps,depth,budget = (op[k] for k in fields)
    _bdd_source_control(steps,depth,budget,get(op,"prepare_constrained",false)) ||
        throw(ArgumentError("disabled BDD source preparation"))
    cfg = t["configuration"]
    z = sum(cfg["cells"])
    cells = big(t["rule"]["length"])*cfg["rings"]*length(t["nodes"])
    outcome = t["source_preparation"]
    outcome isa AbstractDict && length(outcome)==4 &&
        all(k->haskey(outcome,k),("log","initial_U","initial_mu","reason")) &&
        outcome["log"] isa AbstractVector && outcome["initial_U"] isa AbstractVector &&
        all(x->x isa Float64 && isfinite(x),outcome["initial_U"]) &&
        outcome["initial_mu"] isa Float64 && isfinite(outcome["initial_mu"]) ||
        throw(ArgumentError("invalid BDD source report"))
    rows = outcome["log"]
    budget<=big(cfg["field_steps"])-cfg["free_steps"] && 1<=length(rows)<=steps &&
        outcome["initial_mu"]===t["used_mu"] ||
        throw(ArgumentError("invalid BDD source preparation start"))
    prev,retained = nothing,0
    for (j,row) in enumerate(rows)
        retained = _bdd_source_row(row,prev,retained,budget,depth,z,cells)
        row["j"]===j || throw(ArgumentError("invalid BDD source step"))
        prev = row
    end
    reason = prev["score"]<=1.e-11 ? "residual" : length(rows)==steps ? "steps" : "budget"
    q = t["transfer"]["constrained"]
    outcome["initial_U"]==first(rows)["input"] &&
        (reason!="budget" || prev["trials"]==budget) && reason==outcome["reason"] &&
        all(k->abs(prev[k]-q[k])<=1.e-10,("before","alpha","lambda","raw_n","raw_p",
            "raw_width","input_n","input_p","signed")) &&
        all(k->abs(prev[k]-t["metrics"][k])<=1.e-10,("I","H","L1","wn","wp","width","rP","dU","psd")) &&
        all(k->abs(prev[k]-t["currents"]["balance"][k])<=1.e-8,
            ("spread","field_plus_used","field_plus_fresh")) &&
        norm(prev["current"]-t["currents"]["current"],Inf)<=1.e-8 ||
        throw(ArgumentError("invalid BDD source preparation end"))
    return true
end

function _bdd_source_save!(t,root,result)
    if hasproperty(result,:source_preparation)
        step = result.source_preparation
        step.input.U==result.used.U && step.input.mu==result.used_mu &&
            norm(last(step.report.log).output-result.fresh.U,Inf)<=1.e-10 ||
            error("changed BDD source preparation state")
        for key in (:n,:p)
            name = "bdd_candidate_"*String(key)
            t["mode_files"][name] = _equilibrium_binary(root,name,step.input[key])
        end
        t["source_preparation"] = _equilibrium_plain(step.report)
    end
    _bdd_source_report(t)
end
