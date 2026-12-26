# Сохраняются отклики на каждой позиции и один полный след. Дополнительные
# направления в контактах включены в thread_contacts основной сметы.
function _bdd_constraint_storage(n,full,k,z,r,positions,matrix,copies)
    channels = 2copies*full*k*(16r^2+8*(2z+1))
    live = 8positions*(n*k+4z*k+64z+128)
    log = 2*(8192+1024positions)
    return (;constrained_buffers=channels+8matrix+live,constrained_log=log)
end

function _bdd_constraint_report(t)
    op,tr = t["causal"],get(t,"transfer",nothing)
    op["prepare_constrained"]===true && op["mode"]=="driven" &&
        get(op,"drive_boundary",nothing)=="shared_paired" && get(op,"limiter",nothing)=="continuous" &&
        get(op,"verify_transfer",false)===true && tr isa AbstractDict &&
        get(tr,"correction",false)===true && get(tr,"passed",false)===true &&
        get(tr,"stride",nothing)===op["drive_shift"] && !iszero(op["drive_shift"]) &&
        haskey(tr,"constrained") && !haskey(tr,"kinetic") && !haskey(tr,"charge") ||
        throw(ArgumentError("missing constrained BDD preparation"))
    q = tr["constrained"]
    fields = ("before","loss","gain","response","alpha","scale","reference","lambda","gap",
        "absolute","raw_n","raw_p","raw_width","width_change","input_n","input_p","rhs","signed","max_trace")
    numbers(record,ks) = record isa AbstractDict &&
        all(k->get(record,k,nothing) isa Float64 && isfinite(record[k]),ks)
    numbers(q,fields) && length(q)==length(fields)+2 && haskey(q,"key") && haskey(q,"positions") &&
        all(k->q[k]>=0.,("absolute","raw_n","raw_p","raw_width","width_change","input_n","input_p","rhs","max_trace")) &&
        q["before"]>=-1. - 1.e-10 && min(q["gain"],q["loss"])>=-1.e-10 &&
        q["response"]>1.e-12 && q["scale"]>eps()*q["reference"]>0. &&
        abs(q["alpha"])<=1. && q["width_change"]<=1.e-10 && abs(q["gap"])<=1.e-6 &&
        abs(t["metrics"]["I"]-1.)<=1.e-10 && t["metrics"]["psd"]>=-1.e-10 ||
        throw(ArgumentError("invalid constrained BDD response"))
    rows,nodes = q["positions"],t["nodes"]
    parts = ("direct","thermal","vacancy","raw_n","raw_p","raw_width")
    rows isa AbstractVector && length(rows)==length(nodes)>0 &&
        all(row->numbers(row,parts) && length(row)==length(parts) &&
            min(row["direct"],row["vacancy"],row["thermal"])>=-1.e-10 &&
            min(row["raw_n"],row["raw_p"],row["raw_width"])>=0.,rows) ||
        throw(ArgumentError("invalid constrained BDD positions"))
    total(k) = sum(a["weight"]*b[k] for (a,b) in zip(nodes,rows))
    loss = q["before"]>=0.
    q["key"]==(loss ? "vacancy" : "thermal") && q["response"]==q[loss ? "loss" : "gain"] &&
        q["alpha"]==q["before"]/q["response"] && q["lambda"]==q["signed"]/q["scale"] &&
        abs(q["signed"])<=q["absolute"]+1.e-8 &&
        abs(total("direct")-1.0-q["before"])<=1.e-10 &&
        abs(total("vacancy")-q["loss"])<=1.e-10 && abs(total("thermal")-q["gain"])<=1.e-10 &&
        all(k->q[k]==maximum(a->a[k],rows),("raw_n","raw_p","raw_width")) ||
        throw(ArgumentError("inconsistent constrained BDD preparation"))
    return true
end
