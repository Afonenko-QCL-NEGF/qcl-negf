# Явную стадию подготовки нельзя засчитать за свободное продолжение.
# Проверяем запись при публикации и повторно при чтении прошлого шага.
function _bdd_charge_report(t)
    op=t["causal"]
    tr=get(t,"transfer",nothing)
    requested=haskey(op,"prepare_charge")
    if haskey(op,"prepare_constrained")
        (requested || haskey(op,"prepare_kinetic")) && throw(ArgumentError("conflicting BDD preparation controls"))
        return _bdd_constraint_report(t)
    end
    tr isa AbstractDict && haskey(tr,"constrained") && throw(ArgumentError("unexpected constrained BDD correction"))
    if haskey(op,"prepare_kinetic")
        requested && throw(ArgumentError("conflicting BDD preparation controls"))
        return _bdd_kinetic_report(t)
    end
    tr isa AbstractDict && haskey(tr,"kinetic") && throw(ArgumentError("unexpected BDD kinetic correction"))
    if !requested
        isnothing(tr) || (get(tr,"correction",nothing)===false && !haskey(tr,"charge")) ||
            throw(ArgumentError("unexpected BDD charge correction"))
        return false
    end
    op["prepare_charge"]===true && op["mode"]=="driven" && get(op,"verify_transfer",false)===true &&
        tr isa AbstractDict && get(tr,"correction",false)===true &&
        get(tr,"stride",nothing)===op["drive_shift"] && haskey(tr,"charge") ||
        throw(ArgumentError("missing BDD charge preparation"))
    q=tr["charge"]
    fields=("before","thermal","response","amount","raw_n","raw_p","delta_n","delta_p")
    q isa AbstractDict && length(q)==length(fields)+1 && haskey(q,"channel") &&
        all(k->get(q,k,nothing) isa Float64 && isfinite(q[k]),fields) &&
        all(k->q[k]>=0,("raw_n","raw_p","delta_n","delta_p")) &&
        q["thermal"]>=-1.e-10 && q["before"]>=-1. - 1.e-10 && abs(q["amount"])<=1. ||
        throw(ArgumentError("invalid BDD charge response"))
    b=q["before"]
    channel=abs(b)<=1.e-14 ? "none" : b>0 ? "occupied" : "thermal"
    response=channel=="none" ? 0. : b>0 ? 1. + b : q["thermal"]
    amount=channel=="none" ? 0. : -b/response
    q["channel"]==channel && q["response"]==response && q["amount"]==amount &&
        (channel=="none" ? q["delta_n"]==q["delta_p"]==0. : response>1.e-12) && abs(t["metrics"]["I"]-1.)<=1.e-10 ||
        throw(ArgumentError("inconsistent BDD charge preparation"))
    return true
end
